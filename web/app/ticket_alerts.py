"""Reconcile a complete carrier response with a passenger's previous departures."""

import asyncio
import hashlib
import json
import logging
from datetime import datetime
from uuid import uuid4

from aiogram.fsm.storage.base import StorageKey

from .itinerary import ticket_time
from .utils import dbworker as db
from .utils.data_requests import AccessDenied, Ticket, vehicle_name
from .utils.date_strings import MINSK, now
from .utils.traffic import CarrierBusy

log = logging.getLogger(__name__)
LEADS = (1440, 180, 60, 30)
CONFIRMED = (2, 3)


def snapshot(t: Ticket):
    clock = ticket_time(t)
    if not clock:
        return None
    start = datetime.fromisoformat(f"{t.date}T{clock}").replace(tzinfo=MINSK)
    driver = t.driver or {}
    identity = driver.get("id") or driver.get("name")
    pickup = (t.station_1 or {}).get("name")
    return {
        "start": int(start.timestamp()),
        "route": f"{t.city_1} → {t.city_2}",
        "pickup": pickup if isinstance(pickup, str) else "",
        "vehicle": vehicle_name(t.car),
        "driver": hashlib.sha256(str(identity).encode()).hexdigest() if identity else "",
        "status": t.status,
        "reserve": t.status == 5,
        "sent": [],
    }


def describe(row):
    start = datetime.fromtimestamp(row["start"], MINSK)
    return f"{row['route']}\n{start:%d.%m.%Y в %H:%M} (Минск)"


def changes(old, row):
    if old["status"] not in CONFIRMED and row["status"] in CONFIRMED:
        yield "confirmation", "Резерв подтверждён" if old["reserve"] else "Поездка подтверждена"
    if old["start"] != row["start"]:
        prev = datetime.fromtimestamp(old["start"], MINSK)
        yield "reschedule", f"Изменилось время отправления. Ранее — {prev:%d.%m в %H:%M}"
    if row["vehicle"] and old["vehicle"] != row["vehicle"]:
        title = "Автомобиль изменился" if old["vehicle"] else "Назначен автомобиль"
        yield "vehicle", title + " · " + row["vehicle"]
    if row["driver"] and old["driver"] and old["driver"] != row["driver"]:
        yield "driver", "Водитель изменился"


def reconcile(uid, previous, tickets, timestamp):
    """None means no fresh data. An omitted ticket never proves a cancellation."""
    settings = db.options(uid)
    result = {}

    def clear(key):
        db.Alert.delete().where(db.Alert.user_id == uid, db.Alert.ticket == int(key)).execute()

    def queue(key, kind, title, row, expires):
        if settings[kind]:
            same = (
                (db.Alert.user_id == uid) & (db.Alert.ticket == int(key)) & (db.Alert.kind == kind)
            )
            if kind.startswith("before_"):
                if db.Alert.select().where(same, db.Alert.expires == expires).exists():
                    return
            else:
                # Supersede an earlier undelivered vehicle or time change.
                db.Alert.delete().where(same).execute()
            db.Alert.create(
                user_id=uid,
                ticket=int(key),
                kind=kind,
                message=title + "\n" + describe(row),
                reserve=row["status"] == 5,
                expires=expires,
            )

    if tickets is None:
        result = previous
    else:
        for ticket in tickets:
            key = str(ticket.id)
            old = previous.get(key)
            if ticket.status == 0:
                if old:
                    clear(key)
                    if old["start"] > timestamp:
                        queue(key, "cancellation", "Поездка отменена", old, old["start"])
                continue
            if ticket.closed or ticket.status not in (1, 2, 3, 5):
                continue
            row = snapshot(ticket)
            if not row or row["start"] <= timestamp:
                continue
            if old:
                row["reserve"] |= old["reserve"]
                if row["start"] == old["start"] and (row["status"] == 5) == (old["status"] == 5):
                    row["sent"] = old["sent"]
                else:
                    clear(key)
                for kind, title in changes(old, row):
                    queue(key, kind, title, row, row["start"])
            result[key] = row
        for key in previous.keys() - result.keys():
            db.Alert.delete().where(
                db.Alert.user_id == uid,
                db.Alert.ticket == int(key),
                db.Alert.kind != "cancellation",
            ).execute()

    for key, row in list(result.items()):
        left = row["start"] - timestamp
        if left <= 0:
            del result[key]
            continue
        if row["status"] == 5:
            continue
        for minutes in LEADS:
            # Small catch-up window after a restart. Never send a backlog of reminders.
            if minutes in row["sent"] or not 0 <= minutes * 60 - left < 600:
                continue
            row["sent"].append(minutes)
            title = {
                1440: "Поездка через сутки",
                180: "Поездка через 3 часа",
                60: "Поездка через час",
                30: "Поездка через 30 минут",
            }[minutes]
            if tickets is None:
                title += " по сохранённым данным. Проверьте статус в /account."
            elif row["status"] == 1:
                title += " · ожидает подтверждения"
            if row["pickup"]:
                title += "\nПосадка · " + row["pickup"]
            if row["vehicle"]:
                title += "\n" + row["vehicle"]
            queue(
                key,
                f"before_{minutes}",
                title,
                row,
                min(row["start"], row["start"] - minutes * 60 + 600),
            )
    return result


@db.query
def accounts(timestamp):
    db.Alert.delete().where(db.Alert.expires <= timestamp).execute()
    return list(db.Monitor.select().where(db.Monitor.retry_at <= timestamp))


@db.query
def record(account, tickets, timestamp, *, signed_out=False, denied=False):
    # A cancellation, login or logout can invalidate an in-flight network read.
    with db.database.atomic("IMMEDIATE"):
        current = db.Monitor.get_or_none(user_id=account.user_id, version=account.version)
        if not current:
            return
        updated = reconcile(account.user_id, json.loads(current.snapshot), tickets, timestamp)
        if signed_out and not updated:
            current.delete_instance()
            return
        if tickets is not None:
            current.checked_at = timestamp
        current.denied = denied
        current.snapshot = json.dumps(updated, ensure_ascii=False)
        current.version = uuid4().hex
        current.retry_at = timestamp + (60 if tickets is None else 180)
        current.save()


async def monitor(api, storage, bot_id):
    """Read each session once without writing it back or extending Redis TTL."""
    timestamp = int(now().timestamp())
    limit = asyncio.Semaphore(3)

    async def check(account):
        uid = account.user_id
        async with limit:
            try:
                key = StorageKey(bot_id=bot_id, chat_id=uid, user_id=uid)
                token = (await storage.get_data(key)).get("token")
                tickets = None
                denied = account.denied
                if token and not denied:
                    try:
                        tickets = await api.all_tickets(token)
                    except CarrierBusy:
                        pass  # Keep local reminders available during a shared pause.
                    except AccessDenied:
                        denied = True
                        log.info("Carrier session rejected")
                    except Exception as exc:  # noqa: BLE001 - never log carrier details
                        log.warning("Ticket refresh failed (%s)", type(exc).__name__)
                await record(
                    account, tickets, int(now().timestamp()), signed_out=not token, denied=denied
                )
            except Exception as exc:  # noqa: BLE001 - isolate accounts
                log.warning("Account monitoring failed (%s)", type(exc).__name__)

    users = await accounts(timestamp)
    await asyncio.gather(*(check(user) for user in users))


@db.query
def alerts(timestamp):
    return list(
        db.Alert.select()
        .where(
            db.Alert.delivered == 0, db.Alert.expires > timestamp, db.Alert.retry_at <= timestamp
        )
        .order_by(db.Alert.expires)
        .limit(100)
    )


@db.query
def pending(alert_id):
    return (
        db.Alert.select()
        .where(
            db.Alert.id == alert_id,
            db.Alert.delivered == 0,
            db.Alert.expires > int(now().timestamp()),
        )
        .exists()
    )


@db.query
def finish(alert_id, retry=None):
    if retry is None:
        # Keep a text-free receipt until the ten-minute window ends, even across a new login.
        marked = (
            db.Alert.update(delivered=True, message="")
            .where(db.Alert.id == alert_id, db.Alert.kind.startswith("before_"))
            .execute()
        )
        if not marked:
            db.Alert.delete().where(db.Alert.id == alert_id).execute()
    else:
        db.Alert.update(attempts=db.Alert.attempts + 1, retry_at=retry).where(
            db.Alert.id == alert_id
        ).execute()

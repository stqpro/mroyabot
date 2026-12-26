"""One row per active subscription. A pending notification lives in that same row."""

import asyncio
import json
import logging
import time
from functools import wraps
from pathlib import Path
from uuid import uuid4

from peewee import (
    BigIntegerField,
    BooleanField,
    IntegerField,
    Model,
    PeeweeException,
    SqliteDatabase,
    TextField,
    fn,
)

from .data_requests import ApiError, Journey, RangeJourney, Trip
from .date_strings import expired, now

FOLLOW_LIMIT = "Лимит — семь подписок на места (рейсы и диапазоны) и три на открытие продаж."

database = SqliteDatabase(None, pragmas={"journal_mode": "wal", "busy_timeout": 5000})


class Subscription(Model):
    id = TextField(primary_key=True, default=lambda: uuid4().hex)
    user_id = BigIntegerField(index=True)
    departure = TextField()
    destination = TextField()
    day = TextField()
    time = TextField()  # empty for a date opening
    places = IntegerField()
    until = TextField(default="")  # inclusive end for a range, empty for an exact time
    available = TextField(default="[]")  # last matching times, also used to resume a watch
    # NULL means watching, 0 a date or range notification, otherwise an exact trip ID.
    pending = BigIntegerField(null=True)
    attempts = IntegerField(default=0)
    retry_at = BigIntegerField(default=0)
    paused = BooleanField(default=False)
    checked_at = BigIntegerField(null=True)

    class Meta:
        database = database
        indexes = ((("user_id", "departure", "destination", "day", "time", "until"), True),)

    def journey(self):
        if self.until:
            return RangeJourney(
                departure=self.departure,
                destination=self.destination,
                date=self.day,
                time=self.time,
                until=self.until,
                places=self.places,
                available=json.loads(self.available),
            )
        return Journey(
            departure=self.departure,
            destination=self.destination,
            date=self.day,
            time=self.time,
            places=self.places,
            trip_id=self.pending,
        )


class Preference(Model):
    user_id = BigIntegerField(primary_key=True)
    seats = BooleanField(default=True)
    dates = BooleanField(default=True)
    options = TextField(default="{}")

    class Meta:
        database = database


class Monitor(Model):
    user_id = BigIntegerField(primary_key=True)
    version = TextField(default=lambda: uuid4().hex)
    snapshot = TextField(default="{}")
    denied = BooleanField(default=False)
    checked_at = BigIntegerField(default=0)
    retry_at = BigIntegerField(default=0)

    class Meta:
        database = database


class Alert(Model):
    id = TextField(primary_key=True, default=lambda: uuid4().hex)
    user_id = BigIntegerField(index=True)
    ticket = BigIntegerField()
    kind = TextField()
    message = TextField()
    delivered = BooleanField(default=False)
    reserve = BooleanField(default=False)
    expires = BigIntegerField()
    attempts = IntegerField(default=0)
    retry_at = BigIntegerField(default=0)

    class Meta:
        database = database


class SavedRoute(Model):
    user_id = BigIntegerField()
    departure = TextField()
    destination = TextField()
    favorite = BooleanField(default=False)
    last_used = BigIntegerField(default=0)

    class Meta:
        database = database
        indexes = ((("user_id", "departure", "destination"), True),)


def query(func):
    """Keep the entire query and its connection on the same worker thread."""

    @wraps(func)
    async def run(*args, **kwargs):
        def execute():
            with database.connection_context():
                return func(*args, **kwargs)

        return await asyncio.to_thread(execute)

    return run


async def initialize(path: str):
    def setup():
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        database.init(path)
        # Both containers may start together. Acquire the write lock before inspecting columns.
        with database.connection_context(), database.atomic("IMMEDIATE"):
            # Install new columns before Peewee builds the expanded unique index.
            if not database.table_exists("subscription"):
                Subscription.create_table()
            columns = {c.name for c in database.get_columns("subscription")}
            if "paused" not in columns:
                database.execute_sql(
                    "ALTER TABLE subscription ADD COLUMN paused INTEGER NOT NULL DEFAULT 0"
                )
            if "checked_at" not in columns:
                database.execute_sql("ALTER TABLE subscription ADD COLUMN checked_at INTEGER")

            if "until" not in columns:
                database.execute_sql(
                    "ALTER TABLE subscription ADD COLUMN until TEXT NOT NULL DEFAULT ''"
                )
            if "available" not in columns:
                database.execute_sql(
                    "ALTER TABLE subscription ADD COLUMN available TEXT NOT NULL DEFAULT '[]'"
                )
            for index in database.get_indexes("subscription"):
                if index.unique and index.columns == [
                    "user_id",
                    "departure",
                    "destination",
                    "day",
                    "time",
                ]:
                    name = index.name.replace('"', '""')
                    database.execute_sql(f'DROP INDEX "{name}"')
            database.create_tables(
                [Subscription, SavedRoute, Preference, Monitor, Alert], safe=True
            )

    await asyncio.to_thread(setup)


@query
def follow(user_id: int, journey: Journey) -> str:
    fields = {
        "user_id": user_id,
        "departure": journey.departure,
        "destination": journey.destination,
        "day": journey.date,
        "time": journey.time,
        "until": journey.until if isinstance(journey, RangeJourney) else "",
    }
    with database.atomic("IMMEDIATE"):
        muted = not options(user_id)["seats" if journey.time else "dates"]
        notice = "Подписка сохранена. Включите уведомления в профиле."
        existing = Subscription.get_or_none(**fields)
        if existing:
            if existing.places == journey.places and not existing.paused:
                return notice if muted else "Уже отслеживается."
            # A new identity prevents an in-flight delivery from closing a new subscription.
            existing.delete_instance()
        kind = (Subscription.time != "") if journey.time else (Subscription.time == "")
        count = Subscription.select().where(Subscription.user_id == user_id, kind).count()
        if count >= (7 if journey.time else 3):
            return FOLLOW_LIMIT
        Subscription.create(
            **fields,
            places=journey.places,
            available=json.dumps(journey.available) if isinstance(journey, RangeJourney) else "[]",
        )
    return notice if muted else "Отслеживание включено."


@query
def subscriptions(user_id: int):
    return list(
        Subscription.select()
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.day, Subscription.time)
    )


@query
def remove(user_id: int, key: str, is_date: bool):
    kind = (Subscription.time == "") if is_date else (Subscription.time != "")
    return (
        Subscription.delete()
        .where(Subscription.user_id == user_id, Subscription.id == key, kind)
        .execute()
    )


@query
def ready():
    database.execute_sql("SELECT id, until, available FROM subscription LIMIT 1").fetchone()
    return True


@query
def stats():
    return (
        Subscription.select(Subscription.user_id).distinct().count(),
        Subscription.select().where(Subscription.time != "").count(),
    )


@query
def subscription_details():
    return (
        Subscription.select().where(Subscription.until != "").count(),
        Subscription.select().where(Subscription.time == "").count(),
        Subscription.select().where(Subscription.pending.is_null(False)).count(),
    )


@query
def clear_expired():
    current = now()
    day = current.date().isoformat()
    Subscription.delete().where(
        (Subscription.day < day)
        | (
            (Subscription.day == day)
            & (Subscription.time != "")
            & (fn.MAX(Subscription.time, Subscription.until) <= current.strftime("%H:%M"))
        )
    ).execute()


DEFAULTS = {
    "seats": True,
    "dates": True,
    "before_1440": True,
    "before_180": False,
    "before_60": True,
    "before_30": False,
    "confirmation": True,
    "cancellation": True,
    "reschedule": True,
    "vehicle": False,
    "driver": False,
}


def options(uid):
    row = Preference.get_or_none(Preference.user_id == uid)
    if row is None:
        return DEFAULTS.copy()
    return {**DEFAULTS, **json.loads(row.options), "seats": row.seats, "dates": row.dates}


def tracks_tickets(values):
    return any(enabled for key, enabled in values.items() if key not in ("seats", "dates"))


@query
def preferences(uid, update=None):
    if not update:
        return options(uid)
    with database.atomic("IMMEDIATE"):
        row = Preference.get_or_none(user_id=uid)
        previous = options(uid)
        values = previous | update
        Preference.replace(
            user_id=uid,
            seats=values["seats"],
            dates=values["dates"],
            options=json.dumps(
                (json.loads(row.options) if row else {})
                | {k: v for k, v in update.items() if k not in ("seats", "dates")}
            ),
        ).execute()
        for key, enabled in update.items():
            if enabled:
                continue
            if key in ("dates", "seats"):
                kind = Subscription.time == "" if key == "dates" else Subscription.time != ""
                Subscription.update(pending=None, attempts=0, retry_at=0).where(
                    Subscription.user_id == uid, kind
                ).execute()
            else:
                Alert.delete().where(Alert.user_id == uid, Alert.kind == key).execute()
        if not tracks_tickets(values):
            Monitor.delete().where(Monitor.user_id == uid).execute()
        elif not tracks_tickets(previous):
            # The worker discards empty registrations if there is no active session.
            Monitor.insert(user_id=uid).on_conflict_ignore().execute()
        return values


@query
def edit_subscription(uid, key, places=None, paused=None, start=None, until=None):
    with database.atomic("IMMEDIATE"):
        row = Subscription.get_or_none(user_id=uid, id=key)
        if not row or (places is not None and not row.time):
            return False
        if start is not None:
            if not row.until or not until or until < start:
                return False
            if (
                Subscription.select()
                .where(
                    Subscription.user_id == uid,
                    Subscription.day == row.day,
                    Subscription.departure == row.departure,
                    Subscription.destination == row.destination,
                    Subscription.time == start,
                    Subscription.until == until,
                    Subscription.id != key,
                )
                .exists()
            ):
                raise ApiError("Такой диапазон уже отслеживается.")
            if expired(row.day, until):
                raise ApiError("Время отправления уже прошло.")
            if (start, until) != (row.time, row.until):
                row.available = "[]"
            row.time, row.until = start, until
        if places is not None:
            if places != row.places:
                row.available = "[]"
            row.places = places
        if paused is not None:
            row.paused = paused
        row.pending = None
        row.attempts = row.retry_at = 0
        row.save()
        return True


def enabled(dates=True, seats=True):
    def allowed(field):
        return Subscription.user_id.not_in(Preference.select(Preference.user_id).where(field == 0))

    date_condition = (Subscription.time == "") & allowed(Preference.dates)
    seat_condition = (Subscription.time != "") & allowed(Preference.seats)
    kind = (
        (date_condition | seat_condition)
        if dates and seats
        else date_condition
        if dates
        else seat_condition
    )
    return (Subscription.paused == 0) & kind


@query
def routes(include_dates: bool, include_seats=True):
    fields = (Subscription.day, Subscription.departure, Subscription.destination)
    oldest = fn.MIN(fn.COALESCE(Subscription.checked_at, 0))
    rows = (
        Subscription.select(*fields)
        .where(Subscription.pending.is_null(), enabled(include_dates, include_seats))
        .group_by(*fields)
        .order_by(oldest, *fields)
    )
    return list(rows.tuples())


@query
def enqueue(
    day, departure, destination, trips: list[Trip], include_dates: bool, include_seats=True
):
    match = (
        (Subscription.day == day)
        & (Subscription.departure == departure)
        & (Subscription.destination == destination)
        & Subscription.pending.is_null()
        & enabled(include_dates, include_seats)
    )
    with database.atomic("IMMEDIATE"):
        Subscription.update(checked_at=int(time.time())).where(match).execute()
        if include_dates and trips:
            Subscription.update(pending=0).where(match, Subscription.time == "").execute()
        if include_seats:
            for item in Subscription.select().where(match, Subscription.until != ""):
                watch = item.journey()
                available = watch.departures(trips)
                if available != watch.available:
                    item.available = json.dumps(available)
                    if set(available) - set(watch.available):
                        item.pending = 0
                    item.save()
            for trip in trips:
                if trip.date == day and trip.free_places > 0:
                    Subscription.update(pending=trip.id).where(
                        match,
                        Subscription.until == "",
                        Subscription.time == trip.time,
                        Subscription.places <= trip.free_places,
                    ).execute()


@query
def due(timestamp: int):
    return list(
        Subscription.select()
        .where(enabled(), Subscription.pending.is_null(False), Subscription.retry_at <= timestamp)
        .order_by(Subscription.retry_at, Subscription.id)
        .limit(100)
    )


def pending_match(item):
    return (
        enabled()
        & (Subscription.id == item.id)
        & (Subscription.pending == item.pending)
        & (Subscription.places == item.places)
        & (Subscription.time == item.time)
        & (Subscription.until == item.until)
        & (Subscription.available == item.available)
    )


@query
def still_pending(item):
    return Subscription.select().where(pending_match(item)).exists()


@query
def reset_range(item):
    Subscription.update(pending=None, available="[]", attempts=0, retry_at=0).where(
        pending_match(item)
    ).execute()


@query
def finish_delivery(item, retry=None):
    # A user can pause or edit the subscription while Telegram is answering.
    if retry is None:
        Subscription.delete().where(pending_match(item)).execute()
    else:
        Subscription.update(attempts=Subscription.attempts + 1, retry_at=retry).where(
            pending_match(item)
        ).execute()


@query
def route_lists(uid: int):
    rows = (
        SavedRoute.select().where(SavedRoute.user_id == uid).order_by(SavedRoute.last_used.desc())
    )
    items = list(rows)
    return {
        "favorites": [(r.departure, r.destination) for r in items if r.favorite],
        "recent": [(r.departure, r.destination) for r in items if r.last_used],
    }


@query
def update_route(uid: int, departure: str, destination: str, favorite: bool | None = None):
    with database.atomic("IMMEDIATE"):
        row, _ = SavedRoute.get_or_create(user_id=uid, departure=departure, destination=destination)
        if favorite is None:
            row.last_used = time.time_ns()
        else:
            row.favorite = favorite
        row.save()
        owner = SavedRoute.user_id == uid
        recent = (
            SavedRoute.select(SavedRoute.id)
            .where(owner)
            .order_by(SavedRoute.last_used.desc())
            .limit(6)
        )
        SavedRoute.update(last_used=0).where(owner, SavedRoute.id.not_in(recent)).execute()
        SavedRoute.delete().where(owner, ~SavedRoute.favorite, SavedRoute.last_used == 0).execute()


@query
def clear_history(uid: int):
    with database.atomic("IMMEDIATE"):
        SavedRoute.delete().where(SavedRoute.user_id == uid, ~SavedRoute.favorite).execute()
        SavedRoute.update(last_used=0).where(SavedRoute.user_id == uid).execute()


@query
def watch(uid, *, reset=False, refresh=False):
    """No carrier credentials are copied out of the existing Redis session."""
    with database.atomic("IMMEDIATE"):
        if reset:
            Alert.delete().where(Alert.user_id == uid, Alert.delivered == 0).execute()
            Monitor.delete().where(Monitor.user_id == uid).execute()
        if not tracks_tickets(options(uid)):
            return
        Monitor.insert(user_id=uid).on_conflict_ignore().execute()
        if refresh:
            Monitor.update(version=uuid4().hex, retry_at=0).where(Monitor.user_id == uid).execute()


@query
def forget(uid, ticket=None):
    with database.atomic("IMMEDIATE"):
        if ticket is None:
            Alert.delete().where(Alert.user_id == uid).execute()
            Monitor.delete().where(Monitor.user_id == uid).execute()
            return
        Alert.delete().where(Alert.user_id == uid, Alert.ticket == ticket).execute()
        row = Monitor.get_or_none(user_id=uid)
        if row:
            snapshot = json.loads(row.snapshot)
            snapshot.pop(str(ticket), None)
            row.snapshot = json.dumps(snapshot)
            row.version = uuid4().hex
            row.save()


async def after_order(uid, cancelled=None):
    """A local monitoring failure must not mask a completed carrier transaction."""
    try:
        if cancelled is None:
            await watch(uid, refresh=True)
        else:
            await forget(uid, cancelled)
    except PeeweeException as exc:
        logging.getLogger(__name__).warning(
            "Ticket tracking update failed (%s)", type(exc).__name__
        )

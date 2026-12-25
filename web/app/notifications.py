import asyncio
import contextlib
import logging
import time
from secrets import token_urlsafe

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from . import ticket_alerts
from .messages.formatter import notification
from .utils import dbworker as db
from .utils.date_strings import expired
from .utils.traffic import CarrierBusy

log = logging.getLogger(__name__)


class PollSchedule:
    """Track independent minute boundaries even after a delayed scheduler tick."""

    def __init__(self, intervals):
        self.intervals = intervals
        self.last = -1

    def due(self, minute):
        prior = self.last
        self.last = minute
        return tuple(
            minute // interval > prior // interval
            for interval in (self.intervals.seats, self.intervals.dates)
        )


async def scan(api, include_dates=False, include_seats=True, *, guard=None, missed=0, spread=0):
    if not (include_dates or include_seats):
        return
    started = time.monotonic()
    await db.clear_expired()
    routes = await db.routes(include_dates, include_seats)
    # For small queues aim for two starts per second, leaving room for interactive calls.
    spread = min(spread, len(routes) * 0.5)
    tasks = iter(enumerate(routes))
    stop = asyncio.Event()
    successful = failed = 0

    async def worker():
        nonlocal successful, failed
        for index, (day, departure, destination) in tasks:
            # Three workers share one timeline. No queue of sleeping tasks per route.
            delay = started + spread * index / len(routes) - time.monotonic()
            if delay > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), delay)
            if stop.is_set():
                return
            try:
                schedule = await api.schedule(day, departure, destination, availability_only=True)
                await db.enqueue(
                    day, departure, destination, schedule.trips, include_dates, include_seats
                )
                successful += 1
            except CarrierBusy:
                stop.set()
                return
            except Exception as exc:  # noqa: BLE001 - isolate individual recipients and routes
                failed += 1
                log.warning("Schedule check failed (%s)", type(exc).__name__)

    # Leave headroom for the next minute. Unchecked groups retain their old
    # timestamps and go first next time. The scan has no carrier writes.
    try:
        async with asyncio.timeout(56):
            await asyncio.gather(*(worker() for _ in range(min(3, len(routes)))))
    except TimeoutError:
        log.warning("Schedule scan exceeded its time budget")
    elapsed = time.monotonic() - started
    log.info(
        "Schedule scan seats=%s dates=%s routes=%d successful=%d failed=%d skipped=%d elapsed=%.2fs missed=%d",
        include_seats,
        include_dates,
        len(routes),
        successful,
        failed,
        len(routes) - successful - failed,
        elapsed,
        missed,
    )
    if guard:
        await guard.record_scan(len(routes), successful, failed, elapsed, missed)


def retry_delay(exc, attempts):
    return (
        exc.retry_after
        if isinstance(exc, TelegramRetryAfter)
        else min(1800, 30 * 2 ** min(6, attempts))
    )


async def deliver_alerts(bot, actions, webapp_url):
    for alert in await ticket_alerts.alerts(int(time.time())):
        try:
            markup = None
            if webapp_url and alert.kind != "cancellation":
                ref = token_urlsafe(9)
                await actions.redis.set(
                    f"{actions.prefix}:{alert.user_id}:ticket:{ref}", str(alert.ticket), ex=86400
                )
                markup = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="Открыть поездку",
                                web_app=WebAppInfo(
                                    url=webapp_url.rstrip("/")
                                    + "/?ticket="
                                    + ref
                                    + ("&mode=reserve" if alert.reserve else "")
                                ),
                            )
                        ]
                    ]
                )
            if not await ticket_alerts.pending(alert.id):
                continue
            await bot.send_message(
                alert.user_id,
                alert.message,
                parse_mode=None,
                reply_markup=markup,
                request_timeout=10,
            )
        except TelegramForbiddenError:
            log.info("Ticket alert recipient unavailable")
            await db.forget(alert.user_id)
        except Exception as exc:  # noqa: BLE001 - isolate delivery failures
            delay = retry_delay(exc, alert.attempts)
            await ticket_alerts.finish(alert.id, int(time.time()) + delay)
            log.warning("Ticket alert deferred (%s)", type(exc).__name__)
        else:
            await ticket_alerts.finish(alert.id)


async def deliver(bot, actions, webapp_url=None):
    """Single scheduler instance. Only acknowledge the subscription after Telegram accepts the send."""
    await deliver_alerts(bot, actions, webapp_url)
    for item in await db.due(int(time.time())):
        if expired(item.day, item.until or item.time):
            await db.finish_delivery(item)
            continue
        try:
            journey = item.journey()
            if item.until:
                journey.available = [t for t in journey.available if not expired(item.day, t)]
                if not journey.available:
                    await db.reset_range(item)
                    continue
            ref = await actions.save(item.user_id, journey) if item.time or webapp_url else ""
            text, markup = notification(journey, ref, webapp_url)
            # The user may have unsubscribed while earlier items were sent.
            if not await db.still_pending(item):
                continue
            await bot.send_message(item.user_id, text, reply_markup=markup, request_timeout=10)
        except TelegramForbiddenError:
            log.info("Notification recipient unavailable")
        except Exception as exc:  # noqa: BLE001 - isolate individual recipients and routes
            delay = retry_delay(exc, item.attempts)
            await db.finish_delivery(item, int(time.time()) + delay)
            log.warning("Notification deferred (%s), retry in %ss", type(exc).__name__, delay)
            continue
        else:
            log.info("Notification delivered after %s retries", item.attempts)
        await db.finish_delivery(item)

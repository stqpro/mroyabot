import asyncio
import logging
import time
from secrets import token_urlsafe

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from . import ticket_alerts
from .messages.formatter import notification
from .utils import dbworker as db
from .utils.date_strings import expired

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


async def scan(api, include_dates=False, include_seats=True):
    if not (include_dates or include_seats):
        return
    await db.clear_expired()
    limit = asyncio.Semaphore(3)

    async def check(day, departure, destination):
        async with limit:
            try:
                schedule = await api.schedule(day, departure, destination)
                await db.enqueue(
                    day, departure, destination, schedule.trips, include_dates, include_seats
                )
                return True
            except Exception as exc:  # noqa: BLE001 - isolate individual recipients and routes
                log.warning("Schedule check failed (%s)", type(exc).__name__)
                return False

    routes = await db.routes(include_dates, include_seats)
    results = await asyncio.gather(*(check(*args) for args in routes))
    log.info(
        "Schedule scan seats=%s dates=%s routes=%d successful=%d",
        include_seats,
        include_dates,
        len(routes),
        sum(results),
    )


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
        if expired(item.day, item.time):
            await db.finish_delivery(item)
            continue
        try:
            journey = item.journey()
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

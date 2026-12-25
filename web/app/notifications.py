import asyncio
import logging
import time

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

from .messages.formatter import notification
from .utils import dbworker as db
from .utils.date_strings import expired

log = logging.getLogger(__name__)


async def scan(api, include_dates=False):
    await db.clear_expired()
    limit = asyncio.Semaphore(3)

    async def check(day, departure, destination):
        async with limit:
            try:
                schedule = await api.schedule(day, departure, destination)
                await db.enqueue(day, departure, destination, schedule.trips, include_dates)
            except Exception as exc:  # noqa: BLE001 - isolate individual recipients and routes
                log.warning("Schedule check failed (%s)", type(exc).__name__)

    await asyncio.gather(*(check(*args) for args in await db.routes(include_dates)))


async def deliver(bot, actions, webapp_url=None):
    """Single scheduler instance. Only acknowledge the subscription after Telegram accepts the send."""
    for item in await db.due(int(time.time())):
        if expired(item.day, item.time):
            await db.remove(item.user_id, item.id, not item.time)
            continue
        try:
            journey = item.journey()
            ref = await actions.save(item.user_id, journey) if item.time or webapp_url else ""
            text, markup = notification(journey, ref, webapp_url)
            # The user may have unsubscribed while earlier items were sent.
            if not await db.still_pending(item.id):
                continue
            await bot.send_message(item.user_id, text, reply_markup=markup, request_timeout=10)
        except TelegramForbiddenError:
            log.info("Notification recipient unavailable")
        except Exception as exc:  # noqa: BLE001 - isolate individual recipients and routes
            delay = (
                exc.retry_after
                if isinstance(exc, TelegramRetryAfter)
                else min(1800, 30 * 2 ** min(6, item.attempts))
            )
            await db.defer(item.id, int(time.time()) + delay)
            log.warning("Notification deferred (%s), retry in %ss", type(exc).__name__, delay)
            continue
        else:
            log.info("Notification delivered after %s retries", item.attempts)
        await db.remove(item.user_id, item.id, not item.time)

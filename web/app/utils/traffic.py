"""One request budget for every prosta.by client using the same Redis database."""

import asyncio
import contextlib
import logging
import math
import time
from collections import Counter
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)


class ApiError(Exception):
    """Safe, user-facing message."""


class CarrierBusy(ApiError):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"Сервис временно перегружен. Повторите через {seconds} с.")


def retry_seconds(value, now=None):
    value = (value or "").strip()
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return max(1, int(value))
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        return max(1, math.ceil((until - (now or datetime.now(UTC))).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return 60


# Redis TTLs avoid depending on the two processes having identical clocks.
# No future permits are reserved: every waiter rechecks the pause before sending.
_ADMIT = """
local pause = redis.call('pttl', KEYS[1])
if pause > 0 then return -pause end
local wait = redis.call('pttl', KEYS[2])
if wait > 0 then return wait end
redis.call('set', KEYS[2], 1, 'PX', ARGV[1])
redis.call('hincrby', KEYS[3], 'requests', 1)
return 0
"""

# Only transport/server failures count towards the breaker. A late successful
# response must never undo a pause imposed by another in-flight request.
_RESULT = """
local function pause(seconds)
    redis.call('set', KEYS[5], ARGV[3], 'NX')
    redis.call('expire', KEYS[5], math.max(seconds+300, 1800, redis.call('ttl',KEYS[5])))
    if redis.call('pttl', KEYS[1]) < seconds * 1000 then
        redis.call('set', KEYS[1], 1, 'EX', seconds)
    end
end
if ARGV[1] == 'limited' then
    redis.call('hincrby', KEYS[4], 'limited', 1)
    pause(tonumber(ARGV[2]))
elseif ARGV[1] == 'failure' then
    redis.call('hincrby', KEYS[4], 'errors', 1)
    if redis.call('exists', KEYS[1]) == 0 then
        local n = redis.call('incr', KEYS[2])
        redis.call('expire', KEYS[2], 300)
        if n >= 5 then
            local level = redis.call('incr', KEYS[3])
            redis.call('expire', KEYS[3], 1800)
            redis.call('del', KEYS[2])
            redis.call('hincrby', KEYS[4], 'breaks', 1)
            pause(math.min(900, 120 * 2 ^ math.min(level - 1, 3)))
        end
    end
elseif ARGV[1] == 'ok' and redis.call('exists', KEYS[1]) == 0 then
    redis.call('del', KEYS[2], KEYS[3], KEYS[5])
end
return redis.call('ttl', KEYS[1])
"""


class CarrierGuard:
    def __init__(self, redis: Redis, rate=4, *, prefix="mroya:prosta:v1"):
        self.redis = redis
        self.prefix = prefix
        self.pause = prefix + ":pause"
        self.metrics = prefix + ":metrics"
        self.outage = prefix + ":outage"
        self.spacing = math.ceil(1000 / rate)
        self.lock = asyncio.Lock()
        self.local_pause_until = 0.0

    async def acquire(self):
        try:
            async with asyncio.timeout(4), self.lock:
                while True:
                    remaining = self.local_pause_until - time.monotonic()
                    if remaining > 0:
                        raise CarrierBusy(math.ceil(remaining))
                    wait = await self.redis.eval(
                        _ADMIT, 3, self.pause, self.prefix + ":slot", self.metrics, self.spacing
                    )
                    if wait < 0:
                        raise CarrierBusy(math.ceil(-wait / 1000))
                    if not wait:
                        return
                    await asyncio.sleep(wait / 1000)
        except (RedisError, TimeoutError):
            # Do not bypass the shared budget if the coordinator is unavailable.
            raise CarrierBusy(5) from None

    def hour(self, offset=0):
        return f"{self.prefix}:hour:{int(time.time() // 3600) - offset}"

    def add_counts(self, pipe, values):
        key = self.hour()
        for name, count in values.items():
            pipe.hincrby(key, name, count)
        pipe.expire(key, 7 * 86400)

    async def cache_lookup(self, hit):
        with contextlib.suppress(RedisError):
            async with self.redis.pipeline(transaction=False) as pipe:
                self.add_counts(pipe, {"hit" if hit else "miss": 1})
                await pipe.execute()

    async def report(self, outcome, delay=0, *, started=None):
        try:
            pipe = self.redis.pipeline(transaction=False)
            pipe.eval(
                _RESULT,
                5,
                self.pause,
                self.prefix + ":errors",
                self.prefix + ":level",
                self.metrics,
                self.outage,
                outcome,
                delay,
                int(time.time()),
            )
            if started is not None:
                ms = max(1, math.ceil((time.monotonic() - started) * 1000))
                bucket = math.ceil(ms / 100) * 100
                self.add_counts(pipe, {"requests": 1, "ms": ms, outcome: 1, f"le:{bucket}": 1})
            remaining = (await pipe.execute())[0]
            if remaining > 0 and outcome != "ok":
                log.warning("Carrier paused for %ds (%s)", remaining, outcome)
        except RedisError:
            # Honor a 429 locally even if Redis went down during the HTTP call.
            if outcome == "limited":
                self.local_pause_until = max(self.local_pause_until, time.monotonic() + delay)
            # Never mask a completed write or turn it into a retry.
            log.warning("Could not save carrier response statistics")

    async def record_scan(self, total, successful, failed, elapsed, missed):
        async with self.redis.pipeline() as pipe:
            pipe.hset(
                self.metrics,
                mapping={
                    "routes": total,
                    "successful": successful,
                    "failed": failed,
                    "elapsed_ms": round(elapsed * 1000),
                },
            )
            self.add_counts(
                pipe,
                {
                    "scans": 1,
                    "missed": missed,
                    "skipped": total - successful - failed,
                    "total": total,
                    "failed": failed,
                    "scan_ms": round(elapsed * 1000),
                },
            )
            pipe.hincrby(self.metrics, "scans", 1)
            pipe.hincrby(self.metrics, "missed", missed)
            pipe.hincrby(self.metrics, "skipped", total - successful - failed)
            await pipe.execute()

    async def warn_admin(self, bot, admin_id):
        since = await self.redis.get(self.outage)
        if not since or time.time() - int(since) < 600 or await self.redis.pttl(self.pause) <= 0:
            return
        key = f"{self.outage}:warned:{int(since)}"
        if await self.redis.set(key, 1, nx=True, ex=86400):
            try:
                await bot.send_message(
                    admin_id,
                    "Запросы к prosta.by ограничены уже более 10 минут. Проверки могут задерживаться. Подробности в /stats.",
                    request_timeout=10,
                )
            except Exception as exc:  # noqa: BLE001 - avoid logging Telegram request details
                await self.redis.expire(key, 300)
                log.warning("Admin notification deferred (%s)", type(exc).__name__)

    async def summary(self):
        async with self.redis.pipeline() as pipe:
            pipe.hgetall(self.metrics)
            pipe.pttl(self.pause)
            current_hour = int(time.time() // 3600)
            for offset in range(168):
                pipe.hgetall(f"{self.prefix}:hour:{current_hour - offset}")
            raw, pause, *hours = await pipe.execute()
        windows = ""
        totals = Counter()
        for n, hour in enumerate(hours, 1):
            totals.update(
                {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in hour.items()}
            )
            if n in (24, 168):
                windows += window_text("24 часа" if n == 24 else "7 дней", totals)
        counts = {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in raw.items()}

        def count(key):
            return counts.get(key, 0)

        return (
            f"\n\nПоследний цикл — {count('elapsed_ms') / 1000:.1f} с"
            f"\nПроверено групп — {count('successful')} из {count('routes')}, ошибок — {count('failed')}"
            f"\n\nВсего циклов — {count('scans')}, пропущено запусков — {count('missed')}"
            f"\nОтложено проверок групп — {count('skipped')}"
            f"\nЗапросов к prosta.by — {count('requests')}"
            f"\nСбоев — {count('errors')}, HTTP 429 — {count('limited')}"
            f"\nПауз после сбоев — {count('breaks')}"
            f"\nОсталось до возобновления — {max(0, math.ceil(pause / 1000))} с"
        ) + windows


def window_text(label, counts):
    requests = counts["requests"]
    lookups = counts["hit"] + counts["miss"]
    heading = (
        f"\n\n{label} · запросов {requests}, сбоев {counts['failure']}, 429 — {counts['limited']}"
    )
    if requests:
        remaining = math.ceil(requests * 0.95)
        for upper, n in sorted((int(k[3:]), v) for k, v in counts.items() if k.startswith("le:")):
            remaining -= n
            if remaining <= 0:
                heading += (
                    f"\nОтвет API · среднее {counts['ms'] / requests:.0f} мс, p95 ≤ {upper} мс"
                )
                break
    if counts["scans"]:
        heading += f"\nЦиклов {counts['scans']} · в среднем {counts['scan_ms'] / counts['scans'] / 1000:.1f} с"
        heading += f"\nПроверок групп {counts['total']}, ошибок {counts['failed']}, отложено {counts['skipped']}, пропущено запусков {counts['missed']}"
    if lookups:
        heading += f"\nОбщий кеш · {counts['hit']}/{lookups} ({counts['hit'] / lookups:.0%})"
    return heading

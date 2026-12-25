"""Use an isolated Redis prefix and a local carrier. Never contact prosta.by."""

import asyncio
import os
import secrets
import time
from datetime import UTC, datetime
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.notifications import PollSchedule, scan
from app.utils.config_reader import ConfigurationError, Intervals
from app.utils.data_requests import ApiError, Journey, Prosta, Schedule
from app.utils.traffic import CarrierBusy, CarrierGuard, retry_seconds


class Defaults(TestCase):
    def test_intervals_and_rate(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Intervals.load(), Intervals(1, 5, 20, 4))
            poll = PollSchedule(Intervals.load())
            self.assertEqual(
                [poll.due(m) for m in range(6)],
                [(True, True)] + [(True, False)] * 4 + [(True, True)],
            )
            os.environ["PROSTA_REQUESTS_PER_SECOND"] = "2"
            self.assertEqual(Intervals.load().requests_per_second, 2)
            for raw in ["0", "21", "1.5"]:
                os.environ["PROSTA_REQUESTS_PER_SECOND"] = raw
                with self.assertRaises(ConfigurationError):
                    Intervals.load()

    def test_retry_after(self):
        now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
        self.assertEqual(retry_seconds("Fri, 01 Jan 2027 00:01:00 GMT", now), 61)
        self.assertEqual(retry_seconds("Thu, 31 Dec 2026 23:59:00 GMT", now), 1)
        self.assertEqual(retry_seconds(" 120 "), 120)
        for header in (None, "bad", "-2"):
            self.assertEqual(retry_seconds(header), 60)


@skipUnless(os.getenv("TEST_REDIS_URL"), "requires Redis")
class Traffic(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.prefix = "test:traffic:" + secrets.token_hex(8)
        self.redis = Redis.from_url(os.environ["TEST_REDIS_URL"])
        other = Redis.from_url(os.environ["TEST_REDIS_URL"])
        self.addAsyncCleanup(self.redis.aclose)
        self.addAsyncCleanup(other.aclose)
        self.addAsyncCleanup(self.clear)
        self.guard = CarrierGuard(self.redis, prefix=self.prefix)
        self.peer = CarrierGuard(other, prefix=self.prefix)
        self.calls = []
        self.status = 200
        self.free = 2
        self.route = ("2032-01-03", "Минск", "Слоним")
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.respond)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        session = aiohttp.ClientSession()
        self.addAsyncCleanup(session.close)
        url = str(server.make_url("/")).rstrip("/")
        self.bot = Prosta(session, url, guard=self.guard)
        self.web = Prosta(session, url, guard=self.peer)

    async def clear(self):
        keys = [k async for k in self.redis.scan_iter(match=self.prefix + ":*")]
        if keys:
            await self.redis.delete(*keys)

    async def respond(self, request):
        self.calls.append((time.monotonic(), request.method))
        if self.status != 200:
            return web.Response(status=self.status, headers={"Retry-After": "75"})
        return web.json_response(
            {
                "status": "ok",
                "cities": [],
                "trips": [
                    {
                        "id": 7,
                        "time": "10:00",
                        "date": self.route[0],
                        "free_places": self.free,
                        "car": {"number": "private"},
                    }
                ],
                "stations_1": [{"id": 8, "name": "private"}],
            }
        )

    async def test_hourly_metrics_expire_and_do_not_mix_windows(self):
        await self.redis.hset(self.guard.hour(25), mapping={"requests": 4, "ms": 2000, "le:500": 4})
        await self.guard.cache_lookup(False)
        await self.guard.cache_lookup(True)
        await self.guard.report("ok", started=time.monotonic() - 0.17)
        summary = await self.peer.summary()
        self.assertIn("24 часа · запросов 1", summary)
        self.assertIn("7 дней · запросов 5", summary)
        self.assertIn("p95 ≤ 500 мс", summary)
        self.assertIn("1/2 (50%)", summary)
        self.assertLessEqual(await self.redis.ttl(self.guard.hour()), 7 * 86400)

    async def test_long_pause_warns_admin_once_and_resets(self):
        bot = AsyncMock()
        await self.guard.report("limited", 900)
        await self.guard.warn_admin(bot, 42)
        bot.send_message.assert_not_called()
        await self.redis.set(self.guard.outage, int(time.time()) - 610)
        await self.guard.warn_admin(bot, 42)
        await self.peer.warn_admin(bot, 42)
        bot.send_message.assert_awaited_once()
        await self.redis.delete(self.guard.pause)
        await self.guard.report("ok")
        self.assertFalse(await self.redis.exists(self.guard.outage))

    async def test_shared_rate_across_clients(self):
        await asyncio.gather(self.bot.directions(), self.web.directions(), self.bot.directions())
        self.assertEqual(len(self.calls), 3)
        self.assertGreaterEqual(self.calls[-1][0] - self.calls[0][0], 0.43)
        self.assertIn("Запросов к prosta.by — 3", await self.peer.summary())

    async def test_throttle_stops_waiters_and_does_not_repeat_post(self):
        self.status = 429
        with self.assertRaises(CarrierBusy) as limited:
            await self.bot.send_code("dummy")
        self.assertEqual(limited.exception.seconds, 75)
        await self.peer.report("limited", 2)
        await self.peer.report("ok")
        self.assertGreater(await self.redis.ttl(self.guard.pause), 70)
        with self.assertRaises(CarrierBusy):
            await self.web.directions()
        self.assertEqual([method for _, method in self.calls], ["POST"])
        self.assertIn("HTTP 429 — 2", await self.guard.summary())
        await self.redis.delete(self.guard.pause)
        self.status = 200
        await self.web.directions()
        self.assertEqual(len(self.calls), 2)

    async def test_waiter_checks_pause_before_sending(self):
        await self.guard.acquire()
        call = asyncio.create_task(self.web.directions())
        await asyncio.sleep(0.02)
        await self.guard.report("limited", 90)
        with self.assertRaises(CarrierBusy):
            await call
        self.assertFalse(self.calls)

    async def test_shared_breaker_covers_retries_and_recovers(self):
        self.status = 503
        for client in (self.bot, self.web):
            with self.assertRaises(ApiError):
                await client.directions()
        with self.assertRaises(CarrierBusy):
            await self.bot.directions()
        self.assertEqual(len(self.calls), 5)
        self.assertGreater(await self.redis.ttl(self.guard.pause), 115)
        for expected in [240, 480, 900, 900]:
            await self.redis.delete(self.guard.pause)
            for _ in range(5):
                await self.peer.report("failure")
            self.assertAlmostEqual(await self.redis.ttl(self.guard.pause), expected, delta=2)
        await self.redis.delete(self.guard.pause)
        self.status = 200
        await self.web.directions()
        for _ in range(5):
            await self.guard.report("failure")
        self.assertAlmostEqual(await self.redis.ttl(self.guard.pause), 120, delta=2)

    async def test_cache_is_public_and_booking_is_fresh(self):
        await self.web.schedule(*self.route)
        self.free = 0
        result = await self.bot.schedule(*self.route, availability_only=True)
        self.assertEqual(result.trips[0].free_places, 2)
        self.assertFalse(result.stations_1)
        self.assertIsNone(result.trips[0].car)
        self.assertEqual(len(self.calls), 1)
        (key,) = [k async for k in self.redis.scan_iter(match=self.prefix + ":availability:*")]
        self.assertNotIn(b"private", await self.redis.get(key))
        self.assertTrue(0 < await self.redis.ttl(key) <= 10)
        trip = Journey(
            departure="Минск", destination="Слоним", date=self.route[0], time="10:00", trip_id=7
        )
        with self.assertRaisesRegex(ApiError, "изменилось"):
            await self.bot.check_trip(trip)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(
            (await self.web.schedule(*self.route, availability_only=True)).trips[0].free_places, 0
        )
        await self.redis.delete(key)
        await self.web.schedule(*self.route, availability_only=True)
        self.assertEqual(len(self.calls), 3)

    async def test_small_scan_does_not_span_the_entire_spread(self):
        starts = []

        async def schedule(*args, **kwargs):
            starts.append(time.monotonic())
            return Schedule(trips=[])

        api = AsyncMock()
        api.schedule.side_effect = schedule
        with patch("app.notifications.db") as db:
            db.clear_expired = AsyncMock()
            db.routes = AsyncMock(return_value=[("2032-01-01", str(i), "B") for i in range(3)])
            db.enqueue = AsyncMock()
            async with asyncio.timeout(5):
                await scan(api, include_dates=True, spread=45)
        self.assertEqual(len(starts), 3)
        self.assertGreaterEqual(starts[-1] - starts[0], 0.9)

    async def test_scan_spreads_requests_and_tracks_skips(self):
        groups = [("2032-01-01", str(i), "B") for i in range(4)]
        calls = []

        async def schedule(*args, **kwargs):
            calls.append(time.monotonic())
            if len(calls) == 2:
                raise CarrierBusy(90)
            return Schedule(trips=[])

        api = AsyncMock()
        api.schedule.side_effect = schedule
        with patch("app.notifications.db") as db:
            db.clear_expired = AsyncMock()
            db.routes = AsyncMock(return_value=groups)
            db.enqueue = AsyncMock()
            await scan(api, guard=self.guard, missed=2, spread=0.4)
            db.enqueue.assert_awaited_once()
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(calls[1] - calls[0], 0.07)
        report = await self.peer.summary()
        self.assertIn("пропущено запусков — 2", report)
        self.assertIn("Отложено проверок групп — 3", report)

    async def test_redis_failure_after_429_still_blocks_local_requests(self):
        with patch.object(self.redis, "pipeline", side_effect=RedisConnectionError()):
            await self.guard.report("limited", 120)
        with self.assertRaises(CarrierBusy):
            await self.bot.directions()
        self.assertFalse(self.calls)

    async def test_redis_failure_prevents_unlimited_traffic(self):
        with (
            patch.object(self.redis, "eval", side_effect=RedisConnectionError()),
            self.assertRaises(CarrierBusy),
        ):
            await self.bot.directions()
        self.assertFalse(self.calls)

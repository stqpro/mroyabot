import asyncio
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from app import health
from app.notifications import deliver, scan
from app.utils import dbworker as db
from app.utils.data_requests import ApiError, Journey, RangeJourney, Schedule, Trip
from app.utils.date_strings import expired, now, parse_date_string


class Dates(TestCase):
    def test_calendar(self):
        day = date(2027, 12, 31)
        self.assertEqual(parse_date_string("завтра", day), "2028-01-01")
        self.assertEqual(parse_date_string("1.1", day), "2028-01-01")
        self.assertEqual(parse_date_string("30/01/28", day), "2028-01-30")
        self.assertIsNone(parse_date_string("31.01.2028", day))
        self.assertIsNone(parse_date_string("30-12-27", day))
        self.assertEqual(parse_date_string("29.02", date(2028, 2, 1)), "2028-02-29")

    def test_minsk_midnight(self):
        instant = datetime(2026, 12, 31, 21, 5, tzinfo=UTC)
        self.assertTrue(expired("2026-12-31", at=instant))
        self.assertTrue(expired("2027-01-01", "00:05", instant))
        self.assertFalse(expired("2027-01-01", "00:06", instant))


class Subscriptions(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "data" / "bot.db")
        await db.initialize(self.path)
        self.day = (now().date() + timedelta(days=1)).isoformat()
        self.j = Journey(departure="А", destination="Б", date=self.day, time="08:30", places=2)
        self.trip = Trip(id=123, time="08:30", date=self.day, free_places=2)
        self.api = AsyncMock()
        self.api.schedule.return_value = Schedule(trips=[self.trip])
        self.actions = AsyncMock()
        self.actions.save.return_value = "ref"

    async def test_limits_owner_and_concurrent_duplicate(self):
        await asyncio.gather(*(db.follow(1, self.j) for _ in range(5)))
        (row,) = await db.subscriptions(1)
        self.assertEqual(await db.remove(2, row.id, False), 0)
        self.assertEqual(await db.remove(1, row.id, True), 0)
        for i in range(8):
            await db.follow(1, self.j.model_copy(update={"time": f"1{i}:00"}))
        self.assertEqual(await db.stats(), (1, 7))
        self.assertEqual(await db.remove(1, row.id, False), 1)
        for i in range(4):
            await db.follow(2, self.j.model_copy(update={"time": "", "departure": str(i)}))
        self.assertEqual(len(await db.subscriptions(2)), 3)
        self.assertEqual(await db.subscription_details(), (0, 3, 0))

    async def test_range_joins_exact_watches_and_skips_prior_matches(self):
        watch = RangeJourney(**self.j.model_dump(), until="11:00", available=["08:30"])
        await db.follow(42, watch)
        await db.follow(42, self.j.model_copy(update={"places": 4}))
        self.assertEqual(len(await db.subscriptions(42)), 2)
        self.assertEqual(await db.subscription_details(), (1, 0, 0))
        self.api.schedule.return_value.trips += [
            self.trip.model_copy(update={"time": "08:29"}),
            self.trip.model_copy(update={"time": "11:01"}),
            self.trip.model_copy(update={"time": "10:00", "free_places": 1}),
        ]
        await scan(self.api)
        self.api.schedule.assert_awaited_once()
        self.assertFalse(await db.due(int(time.time())))
        self.api.schedule.return_value.trips.append(self.trip.model_copy(update={"time": "11:00"}))
        await scan(self.api)
        await db.initialize(self.path)
        sender = AsyncMock()
        await deliver(sender, self.actions, "https://test.invalid")
        sender.send_message.assert_awaited_once()
        message = sender.send_message.await_args
        self.assertIn("08:30, 11:00", message.args[1])
        self.assertNotIn("10:00", message.args[1])
        buttons = message.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(buttons[0][0].text, "Открыть расписание")
        self.assertEqual(buttons[1][0].text, "Продолжить отслеживание")
        await db.follow(42, self.actions.save.await_args.args[1])
        await scan(self.api)
        self.assertFalse(await db.due(int(time.time())))
        self.api.schedule.return_value.trips = []
        await scan(self.api)
        self.api.schedule.return_value.trips = [self.trip]
        await scan(self.api)
        (again,) = await db.due(int(time.time()))
        self.assertEqual(again.journey().available, ["08:30"])

    async def test_range_expires_at_end(self):
        watch = RangeJourney(**self.j.model_dump(), until="11:00")
        await db.follow(42, watch)
        with patch(
            "app.utils.dbworker.now", return_value=datetime.fromisoformat(self.day + "T10:59")
        ):
            await db.clear_expired()
            self.assertTrue(await db.subscriptions(42))
        with patch(
            "app.utils.dbworker.now", return_value=datetime.fromisoformat(self.day + "T11:00")
        ):
            await db.clear_expired()
            self.assertFalse(await db.subscriptions(42))

    async def test_bot_heartbeat_detects_failure(self):
        path = Path(self.temp.name) / "pulse"
        redis = AsyncMock()
        redis.ping.return_value = True
        await health.pulse(redis, path)
        self.assertTrue(health.alive(path))
        with patch("app.health.time.time", return_value=path.stat().st_mtime + 70):
            self.assertFalse(health.alive(path))
        redis.ping.side_effect = TimeoutError()
        await health.pulse(redis, path)
        self.assertFalse(health.alive(path))

    async def verify_retry(self, journey):
        for uid in (42, 43):
            await db.follow(uid, journey)
        await scan(self.api, include_dates=True)
        self.api.schedule.assert_awaited_once()
        sender = AsyncMock()
        sender.send_message.side_effect = [TimeoutError(), True]
        await deliver(sender, self.actions)
        self.assertEqual(sender.send_message.await_count, 2)
        failed, success = [call.args[0] for call in sender.send_message.await_args_list]
        self.assertEqual(await db.subscriptions(success), [])
        await db.initialize(self.path)
        (pending,) = await db.subscriptions(failed)
        self.assertEqual(pending.attempts, 1)
        self.assertEqual(pending.pending, 123 if journey.time else 0)
        self.assertFalse(await db.due(int(time.time())))
        sender.reset_mock(side_effect=True)
        with patch("app.notifications.time.time", return_value=pending.retry_at + 1):
            await deliver(sender, self.actions)
            await deliver(sender, self.actions)
        sender.send_message.assert_awaited_once()
        self.assertEqual(sender.send_message.await_args.args[0], failed)
        self.assertEqual(await db.stats(), (0, 0))

    async def test_seats_delivery_retry_after_restart(self):
        await self.verify_retry(self.j)

    async def test_date_delivery_retry_after_restart(self):
        await self.verify_retry(self.j.model_copy(update={"time": ""}))

    async def test_insufficient_seats_and_api_failure(self):
        await db.follow(42, self.j)
        self.trip.free_places = 1
        await scan(self.api)
        self.api.schedule.side_effect = ApiError("offline")
        await scan(self.api)
        self.assertFalse(await db.due(int(time.time())))
        self.assertEqual(await db.stats(), (1, 1))

    async def test_edit_during_delivery_preserves_new_watch(self):
        await db.preferences(42, {"seats": False})
        self.assertIn("профиле", await db.follow(42, self.j))
        await db.preferences(42, {"seats": True})
        await scan(self.api)
        (item,) = await db.subscriptions(42)

        async def edit(*args, **kwargs):
            await db.edit_subscription(42, item.id, places=3, paused=True)

        sender = AsyncMock()
        sender.send_message.side_effect = edit
        await deliver(sender, self.actions)
        sender.send_message.assert_awaited_once()
        (changed,) = await db.subscriptions(42)
        self.assertEqual(changed.places, 3)
        self.assertTrue(changed.paused)
        self.assertIsNone(changed.pending)
        self.assertEqual(changed.checked_at, item.checked_at)

    async def test_missed_groups_get_priority_without_splitting_a_route(self):
        await db.follow(42, self.j)
        await db.follow(43, self.j.model_copy(update={"time": "09:30"}))
        await db.follow(44, self.j.model_copy(update={"destination": "В"}))
        await db.enqueue(self.day, "А", "Б", [], False)
        self.assertEqual(await db.routes(False), [(self.day, "А", "В"), (self.day, "А", "Б")])

    async def test_unsubscribe_before_delivery(self):
        await db.follow(42, self.j)
        await scan(self.api)
        (row,) = await db.subscriptions(42)

        async def unsubscribe(*args):
            await db.remove(42, row.id, False)
            return "ref"

        self.actions.save.side_effect = unsubscribe
        sender = AsyncMock()
        await deliver(sender, self.actions)
        sender.send_message.assert_not_awaited()

    async def test_notification_webapp_links_and_chat_actions(self):
        for journey in (self.j, self.j.model_copy(update={"time": ""})):
            await db.follow(42, journey)
            await scan(self.api, include_dates=True)
            sender = AsyncMock()
            await deliver(sender, self.actions, "https://bot.example.com/")
            keyboard = sender.send_message.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(keyboard[0][0].web_app.url, "https://bot.example.com/?trip=ref")
            self.assertEqual(len(keyboard), 3 if journey.time else 1)
            saved = self.actions.save.await_args.args[1]
            self.assertEqual(saved.trip_id, 123 if journey.time else 0)

    async def test_blocked_chat(self):
        await db.follow(42, self.j)
        await scan(self.api)
        sender = AsyncMock()
        sender.send_message.side_effect = TelegramForbiddenError(
            method=SendMessage(chat_id=42, text="test"), message="blocked"
        )
        await deliver(sender, self.actions)
        self.assertFalse(await db.subscriptions(42))

import os
import sqlite3
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from app import ticket_alerts as alerts
from app.notifications import PollSchedule, deliver, scan
from app.utils import dbworker as db
from app.utils.config_reader import ConfigurationError, Intervals
from app.utils.data_requests import AccessDenied, Journey, Schedule, Ticket, Trip
from app.utils.date_strings import MINSK, now


class Cadence(TestCase):
    def test_independent_ticks(self):
        poll = PollSchedule(Intervals(seats=3))
        ticks = [poll.due(i) for i in range(16)]
        self.assertEqual([i for i, (s, _) in enumerate(ticks) if s], [0, 3, 6, 9, 12, 15])
        self.assertEqual([i for i, (_, d) in enumerate(ticks) if d], [0, 5, 10, 15])
        self.assertEqual(poll.due(15), (False, False))
        self.assertEqual(poll.due(22), (True, True))

    def test_override(self):
        with patch.dict(
            os.environ, DATE_CHECK_MINUTES="9", SEAT_CHECK_MINUTES="4", DELIVERY_SECONDS="21"
        ):
            self.assertEqual(Intervals.load(), Intervals(4, 9, 21))
            os.environ["DATE_CHECK_MINUTES"] = "0"
            with self.assertRaises(ConfigurationError):
                Intervals.load()


class Alerts(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "test.db")
        await db.initialize(self.path)
        self.base = int(time.time())
        start = now().replace(second=0, microsecond=0) + timedelta(days=2)
        self.start = int(start.timestamp())
        self.ticket = Ticket(
            id=7,
            date=start.date().isoformat(),
            time=start.strftime("%H:%M"),
            city_1="Минск",
            city_2="Слоним",
            status=2,
            closed=0,
            driver={"id": 123, "name": "private", "phone": "secret"},
            station_1={"name": "Вокзал"},
        )
        await db.watch(42)

    async def sync(self, tickets, at=None):
        at = at or self.base
        await db.watch(42, refresh=True)
        (account,) = await alerts.accounts(at)
        await alerts.record(account, tickets, at)
        return await alerts.alerts(at)

    async def test_migration_preserves_pending(self):
        path = self.path + ".legacy"
        con = sqlite3.connect(path)
        with con:
            con.execute("""CREATE TABLE subscription (id TEXT PRIMARY KEY,user_id INTEGER,
                departure TEXT,destination TEXT,day TEXT,time TEXT,places INTEGER,
                pending INTEGER,attempts INTEGER,retry_at INTEGER)""")
            con.execute(
                "CREATE UNIQUE INDEX old_watch ON subscription(user_id,departure,destination,day,time)"
            )
            con.execute(
                "INSERT INTO subscription VALUES('one',42,'A','B','2031-02-01','08:20',2,14,2,12)"
            )
        con.close()
        await db.initialize(path)
        await db.initialize(path)
        with db.database.connection_context():
            self.assertNotIn("old_watch", [i.name for i in db.database.get_indexes("subscription")])
        (item,) = await db.due(13)
        self.assertEqual(
            (item.id, item.pending, item.attempts, item.paused, item.checked_at),
            ("one", 14, 2, False, None),
        )

    async def test_shared_schedule_separate_categories_and_pause(self):
        day = self.ticket.date
        journey = Journey(departure="A", destination="B", date=day, time="08:30")
        await db.follow(42, journey)
        await db.follow(42, journey.model_copy(update={"time": ""}))
        api = AsyncMock()
        api.schedule.return_value = Schedule(
            trips=[Trip(date=day, time="08:30", id=4, free_places=2)]
        )
        await scan(api, include_dates=True, include_seats=False)
        date, seat = await db.subscriptions(42)
        self.assertTrue(date.checked_at)
        self.assertIsNone(seat.checked_at)
        self.assertEqual(date.pending, 0)
        await db.preferences(42, {"dates": False})
        await db.edit_subscription(42, seat.id, paused=True)
        await scan(api, include_dates=True)
        self.assertFalse(await db.due(self.base))
        api.schedule.assert_awaited_once()
        await db.preferences(42, {"dates": True})
        await db.edit_subscription(42, seat.id, paused=False, places=3)
        await scan(api, include_dates=True)
        self.assertEqual(api.schedule.await_count, 2)
        date, seat = await db.subscriptions(42)
        self.assertTrue(seat.checked_at)
        self.assertIsNone(seat.pending)
        self.assertEqual(date.pending, 0)
        await db.edit_subscription(42, date.id, paused=True)
        await deliver(api, AsyncMock())
        api.send_message.assert_not_called()

    async def test_reserve_waits_for_confirmed_status(self):
        self.ticket.status = 5
        self.assertFalse(await self.sync([self.ticket]))
        self.ticket.status = 1
        self.assertFalse(await self.sync([self.ticket]))
        self.ticket.status = 3
        (event,) = await self.sync([self.ticket])
        self.assertIn("Резерв подтверждён", event.message)
        await db.initialize(self.path)
        (event2,) = await self.sync([self.ticket])
        self.assertEqual(event.id, event2.id)
        self.ticket.status = 0
        self.ticket.closed = 1
        (event,) = await self.sync([self.ticket])
        self.assertEqual(event.kind, "cancellation")
        await alerts.finish(event.id)
        self.assertFalse(await self.sync([self.ticket]))

    async def test_disable_all_trip_events_stops_carrier_polling(self):
        await self.sync([self.ticket])
        await db.preferences(42, {k: False for k in db.DEFAULTS if k not in ("seats", "dates")})
        await db.watch(42, refresh=True)
        self.assertFalse(await alerts.accounts(self.start))
        await db.preferences(42, {"before_60": True})
        (account,) = await alerts.accounts(self.start)
        self.assertEqual(account.snapshot, "{}")

    async def test_missing_ticket_not_a_cancellation(self):
        await self.sync([self.ticket])
        self.assertFalse(await self.sync([]))
        self.assertFalse(await self.sync(None, self.start - 3600))

    async def test_driver_is_opt_in(self):
        await db.preferences(42, {"dates": False})
        await self.sync([self.ticket])
        self.ticket.driver = {"id": 555}
        self.assertFalse(await self.sync([self.ticket]))
        await db.preferences(42, {"driver": True})
        await db.preferences(42, {"seats": False})
        self.assertTrue((await db.preferences(42))["driver"])
        self.ticket.driver = {"id": 556}
        (event,) = await self.sync([self.ticket])
        self.assertEqual(event.kind, "driver")

    async def test_vehicle_assignment_and_change_are_opt_in(self):
        self.assertFalse((await db.preferences(42))["vehicle"])
        await self.sync([self.ticket])
        self.ticket.car = {"mark": "Ford"}
        self.assertFalse(await self.sync([self.ticket]))
        await db.preferences(42, {"dates": False})
        self.ticket.car = {"mark": "Mercedes"}
        self.assertFalse(await self.sync([self.ticket]))

        await db.preferences(42, {"vehicle": True})
        await db.initialize(self.path)
        self.ticket.car = {"mark": "Fiat"}
        (event,) = await self.sync([self.ticket])
        self.assertEqual(event.kind, "vehicle")

    async def test_changes_respect_settings_and_clear_on_logout(self):
        await self.sync([self.ticket])
        self.assertFalse((await db.preferences(42))["driver"])
        await db.preferences(42, {"driver": True, "vehicle": True})
        self.ticket.driver = {"id": 456}
        self.ticket.car = {"mark": "Ford"}
        self.ticket.date = (now().date() + timedelta(days=3)).isoformat()
        queued = await self.sync([self.ticket])
        self.assertEqual({q.kind for q in queued}, {"driver", "vehicle", "reschedule"})
        await db.preferences(42, {"vehicle": False})
        self.assertEqual(len(await alerts.alerts(self.base)), 2)
        await db.forget(42)
        self.assertFalse(await alerts.alerts(self.base))
        self.assertFalse(await alerts.accounts(self.start))
        self.assertFalse((await db.preferences(42))["vehicle"])

    async def test_expired_session_and_reminder_deduplication(self):
        await self.sync([self.ticket])
        storage = AsyncMock()
        storage.get_data.return_value = {}
        api = AsyncMock()
        due = self.start - 86400
        with patch("app.ticket_alerts.now", return_value=datetime.fromtimestamp(due, MINSK)):
            await alerts.monitor(api, storage, 77)
        api.all_tickets.assert_not_awaited()
        storage.set_data.assert_not_awaited()
        (alert,) = await alerts.alerts(due)
        self.assertIn("сохранённым", alert.message)
        await alerts.finish(alert.id)
        await db.initialize(self.path)
        self.assertFalse(await self.sync(None, due + 150))
        self.assertFalse(await self.sync(None, self.start - 10800))
        (alert,) = await self.sync(None, self.start - 3600)
        self.assertEqual(alert.kind, "before_60")
        self.assertFalse(await self.sync(None, self.start))
        (account,) = await alerts.accounts(self.start + 300)
        self.assertEqual(account.snapshot, "{}")

    async def test_login_does_not_repeat_recent_reminder(self):
        due = self.start - 3600
        (alert,) = await self.sync([self.ticket], due)
        await alerts.finish(alert.id)
        await db.watch(42, reset=True)
        self.assertFalse(await self.sync([self.ticket], due + 120))
        self.assertFalse(await alerts.pending(alert.id))

    async def test_unchanged_reserve_keeps_latest_vehicle_alert(self):
        await db.preferences(42, {"vehicle": True})
        self.ticket.status = 5
        await self.sync([self.ticket])
        self.ticket.car = {"mark": "Ford"}
        await self.sync([self.ticket])
        self.ticket.car = {"mark": "Mercedes"}
        (latest,) = await self.sync([self.ticket])
        self.assertIn("Mercedes", latest.message)
        (same,) = await self.sync([self.ticket])
        self.assertEqual(same.id, latest.id)

    async def test_retry_ownership_and_link(self):
        self.ticket.status = 5
        await self.sync([self.ticket])
        self.ticket.status = 2
        await self.sync([self.ticket])
        sender = AsyncMock()
        sender.send_message.side_effect = [TimeoutError(), True]
        actions = AsyncMock(prefix="bot")
        await deliver(sender, actions, "https://test.invalid")
        self.assertFalse(await alerts.alerts(self.base))
        await db.initialize(self.path)
        with patch("app.notifications.time.time", return_value=self.base + 90):
            await deliver(sender, actions, "https://test.invalid")
            await deliver(sender, actions, "https://test.invalid")
        self.assertEqual(sender.send_message.await_count, 2)
        args = sender.send_message.await_args
        self.assertEqual(args.args[0], 42)
        url = args.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url
        self.assertRegex(url, r"^https://test\.invalid/\?ticket=[a-zA-Z0-9_-]{12}$")
        self.assertNotIn("secret", args.args[1])
        self.assertIn(":42:ticket:", actions.redis.set.await_args.args[0])

    async def test_access_denied_and_concurrent_cancellation(self):
        await self.sync([self.ticket])
        (account,) = await alerts.accounts(self.start)
        self.assertNotIn("secret", account.snapshot)
        self.assertNotIn("private", account.snapshot)
        storage = AsyncMock()
        storage.get_data.return_value = {"token": "token"}
        api = AsyncMock()
        api.all_tickets.side_effect = AccessDenied()
        when = self.start - 3600
        with patch("app.ticket_alerts.now", return_value=datetime.fromtimestamp(when, MINSK)):
            await alerts.monitor(api, storage, 77)
        (event,) = await alerts.alerts(when)
        self.assertIn("сохранённым", event.message)
        with patch("app.ticket_alerts.now", return_value=datetime.fromtimestamp(when + 75, MINSK)):
            await alerts.monitor(api, storage, 77)
        api.all_tickets.assert_awaited_once()
        (stale,) = await alerts.accounts(when + 155)
        await db.forget(42, 7)
        await alerts.record(stale, [self.ticket], when + 90)
        self.assertFalse(await alerts.alerts(when + 90))

    async def test_optional_leads_and_reserve_skip(self):
        await db.preferences(42, {"before_30": True, "before_180": True, "before_60": False})
        self.ticket.status = 5
        self.assertFalse(await self.sync([self.ticket], self.start - 86400))
        self.ticket.status = 2
        events = await self.sync([self.ticket], self.start - 10800)
        self.assertEqual({e.kind for e in events}, {"confirmation", "before_180"})
        for event in events:
            await alerts.finish(event.id)
        self.assertFalse(await self.sync([self.ticket], self.start - 3600))
        (event,) = await self.sync([self.ticket], self.start - 1800)
        self.assertEqual(event.kind, "before_30")

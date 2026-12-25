"""Exercise the HTTP boundary with signed Telegram fixtures and a real SQLite database."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import socket
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlencode

import aiohttp
import uvicorn
from aiogram.fsm.storage.base import StorageKey

from app.miniapp import create_app
from app.notifications import deliver
from app.ticket_alerts import monitor
from app.utils import dbworker as db
from app.utils.actions import Actions
from app.utils.config_reader import ConfigurationError, load_config
from app.utils.data_requests import (
    ApiError,
    Journey,
    RangeJourney,
    Schedule,
    Station,
    Ticket,
    Trip,
    UncertainResult,
    User,
)
from app.utils.date_strings import now
from app.utils.traffic import CarrierBusy
from config.storage import create_storage

TOKEN = "1234:test"


def signed(uid=42, offset=0):
    fields = {
        "auth_date": str(int(time.time()) + offset),
        "user": json.dumps({"id": uid, "first_name": "Алексей"}, ensure_ascii=False),
    }
    data = "\n".join(f"{key}={value}" for key, value in fields.items())
    key = hmac.digest(b"WebAppData", TOKEN.encode(), hashlib.sha256)
    fields["hash"] = hmac.digest(key, data.encode(), hashlib.sha256).hex()
    return "tma " + urlencode(fields)


class MiniAppCase(IsolatedAsyncioTestCase):
    def setup_storage(self):
        self.storage = Mock()

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        await db.initialize(str(root / "subscriptions.db"))
        static = root / "dist"
        static.mkdir()
        (static / "index.html").write_text("miniapp")
        (static / "assets").mkdir()
        (static / "assets" / "app.js").write_text("test")
        self.bot = AsyncMock(token=TOKEN)
        self.actions = AsyncMock(prefix="test")
        self.actions.save.return_value = "choice"
        self.api = AsyncMock()
        self.api.directions.return_value = {"Минск – Слоним": ("Минск", "Слоним")}
        self.day = (now().date() + timedelta(days=1)).isoformat()
        self.search = {"departure": "Минск", "destination": "Слоним", "date": self.day}
        self.selection = {**self.search, "time": "10:00", "trip_id": 7, "places": 2}
        self.trip = Trip(id=7, time="10:00", date=self.day, free_places=-1)
        self.api.schedule.return_value = Schedule(trips=[self.trip])
        self.setup_storage()
        app = create_app(self.bot, self.api, self.actions, self.storage, static)
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        task = asyncio.create_task(server.serve(sockets=[sock]))

        async def shutdown():
            server.should_exit = True
            await task
            sock.close()

        self.addAsyncCleanup(shutdown)
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        self.http = aiohttp.ClientSession(base_url=f"http://127.0.0.1:{port}")
        self.addAsyncCleanup(self.http.close)

    async def call(self, path, status=200, *, auth=None, method="GET", **kwargs):
        headers = {"Authorization": signed() if auth is None else auth}
        async with self.http.request(method, "/api/" + path, headers=headers, **kwargs) as result:
            self.assertEqual(result.status, status, await result.text())
            self.assertEqual(result.headers["Cache-Control"], "no-store")
            return await result.json()


class MiniAppTests(MiniAppCase):
    async def test_saved_routes(self):
        route = {"departure": "Минск", "destination": "Слоним"}
        await self.call("routes", 422, method="POST", json={**route, "user_id": 43})
        await self.call("routes", 422, method="POST", json={**route, "destination": "X"})
        result = await self.call("routes", method="POST", json=route)
        self.assertEqual(result["recent"], [["Минск", "Слоним"]])
        await self.call("routes", method="POST", json={**route, "favorite": True})
        self.assertFalse((await self.call("routes", auth=signed(43)))["favorites"])
        for n in range(7):
            await db.update_route(42, "Минск", str(n))
        saved = await db.route_lists(42)
        self.assertEqual([b for a, b in saved["recent"]], list("654321"))
        self.assertEqual(saved["favorites"], [("Минск", "Слоним")])
        result = await self.call("routes/history", method="DELETE")
        self.assertEqual(result, {"favorites": [["Минск", "Слоним"]], "recent": []})
        result = await self.call("routes", method="POST", json={**route, "favorite": False})
        self.assertFalse(result["favorites"])

    async def test_authentication(self):
        async with self.http.get("/") as response:
            self.assertEqual(await response.text(), "miniapp")
        for auth in ("", "tma broken", signed() + "1", signed(offset=-3700), signed(offset=120)):
            await self.call("routes", 401, auth=auth)
        self.api.directions.assert_not_called()
        result = await self.call("routes")
        self.assertEqual(result["routes"], [["Минск", "Слоним"]])

    async def test_schedule_and_validation(self):
        await self.call("trips", 422, params={**self.search, "destination": "X"})
        far = (now().date() + timedelta(days=31)).isoformat()
        await self.call("trips", 422, params={**self.search, "date": far})
        self.api.schedule.assert_not_called()
        result = await self.call("trips", params=self.search)
        self.assertEqual(result["trips"][0]["free_places"], 0)
        self.assertFalse(result["can_follow_date"])
        self.api.schedule.side_effect = ApiError("Расписание недоступно.")
        await self.call("trips", 502, params=self.search)

    async def test_upstream_pause_exposes_retry_after(self):
        self.api.schedule.side_effect = CarrierBusy(81)
        async with self.http.get(
            "/api/trips", params=self.search, headers={"Authorization": signed()}
        ) as response:
            self.assertEqual(response.status, 503)
            self.assertEqual(response.headers["Retry-After"], "81")
            self.assertIn("81", (await response.json())["detail"])

    async def test_fares_and_durations_are_optional(self):
        for price, duration, expected in [
            (30, 180, (30, 180)),
            ("18,50", "90", (18.5, 90)),
            (0, 0, (0, None)),
            (-1, -60, (None, None)),
            ({"price": 25}, "bad", (None, None)),
        ]:
            with self.subTest(price=price):
                trip = Trip(
                    **self.trip.model_dump(exclude={"price", "duration"}),
                    price=price,
                    duration=duration,
                )
                self.api.schedule.return_value = Schedule(trips=[trip])
                result = await self.call("trips", params=self.search)
                item = result["trips"][0]
                self.assertEqual((item["price"], item["duration"]), expected)
                self.assertTrue(result["updated_at"].endswith("+03:00"))

    async def test_filtered_calendar_reuses_public_schedule(self):
        self.api.schedule.return_value = Schedule(
            trips=[
                Trip(id=1, date=self.day, time="08:30", free_places=3),
                Trip(id=2, date=self.day, time="18:00", free_places=1),
            ]
        )
        search = {**self.search, "days": 1}
        (morning,) = await self.call("calendar", params={**search, "latest": "11:59"})
        (evening,) = await self.call("calendar", params={**search, "earliest": "18:00"})
        self.assertEqual((morning["max_places"], evening["max_places"]), (3, 1))
        self.api.schedule.assert_awaited_once()
        for invalid in [
            {"days": 8},
            {"days": 0},
            {"earliest": "24:00"},
            {"earliest": "12:00", "latest": "11:00"},
        ]:
            await self.call("calendar", 422, params={**search, **invalid})

    async def test_calendar_boundaries_and_partial_failures(self):
        day = now().date()

        async def schedule(value, *args, **kwargs):
            offset = (date.fromisoformat(value) - day).days
            if offset == 3:
                raise ApiError("Нет связи.")
            if offset == 4:
                return Schedule(trips=[])
            return Schedule(
                trips=[Trip(id=offset, date=value, time="10:00", free_places=2 - offset)]
            )

        self.api.schedule.side_effect = schedule
        await self.call("calendar", 401, params=self.search, auth="")
        await self.call("calendar", 422, params={**self.search, "destination": "X"})
        await self.call(
            "calendar", 422, params={**self.search, "date": (day + timedelta(days=31)).isoformat()}
        )
        self.api.schedule.assert_not_awaited()
        await self.call("trips", params=self.search)
        items = await self.call("calendar", params=self.search)
        self.assertEqual(len(items), 7)
        self.assertEqual(
            [it["status"] for it in items[:4]], ["available", "full", "unknown", "empty"]
        )
        self.assertEqual(items[0]["max_places"], 1)
        self.assertEqual(self.api.schedule.await_count, 7)
        await self.call("calendar", params=self.search)
        self.assertEqual(self.api.schedule.await_count, 8)  # Only the failed day retries.
        await self.call("trips", params=self.search)
        self.assertEqual(self.api.schedule.await_count, 9)
        last = (day + timedelta(days=30)).isoformat()
        result = await self.call("calendar", params={**self.search, "date": last})
        self.assertEqual([d["date"] for d in result], [last])

    async def test_simultaneous_calendars_share_bounded_requests(self):
        running = peak = 0

        async def schedule(*args, **kwargs):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.02)
            running -= 1
            return Schedule(trips=[])

        self.api.schedule.side_effect = schedule
        first, second = await asyncio.gather(
            self.call("calendar", params=self.search),
            self.call("calendar", params=self.search, auth=signed(43)),
        )
        self.assertEqual(first, second)
        self.assertEqual(self.api.schedule.await_count, 7)
        self.assertEqual(peak, 3)

    async def test_subscription_owner_and_revalidation(self):
        for invalid in ({"places": 5}, {"user_id": 43}, {"date": "2026-02-31"}):
            await self.call("subscriptions", 422, method="POST", json={**self.selection, **invalid})
        await self.call("subscriptions", 409, method="POST", json={**self.selection, "trip_id": 2})
        for _ in range(2):
            await self.call("subscriptions", method="POST", json=self.selection)
        (item,) = await self.call("subscriptions")
        self.assertEqual(item["places"], 2)
        self.assertEqual((await db.subscriptions(42))[0].id, item["id"])
        self.assertEqual(await self.call("subscriptions", auth=signed(43)), [])
        path = f"subscriptions/{item['id']}?is_date=false"
        await self.call(path, 404, auth=signed(43), method="DELETE")
        await self.call(path, method="DELETE")
        self.assertEqual(await db.subscriptions(42), [])

    async def test_edit_pause_and_preferences(self):
        await self.call("subscriptions", method="POST", json=self.selection)
        (item,) = await self.call("subscriptions")
        path = "subscriptions/" + item["id"]
        self.assertEqual(item["interval"], 1)
        await self.call(path, 404, auth=signed(43), method="PATCH", json={"places": 3})
        for invalid in [{"places": 0}, {"places": 5}, {"places": True}, {"user_id": 42}, {}]:
            await self.call(path, 422, method="PATCH", json=invalid)
        await self.call(path, method="PATCH", json={"places": 3, "paused": True})
        (updated,) = await self.call("subscriptions")
        self.assertTrue(updated["paused"])
        self.assertEqual((updated["id"], updated["places"]), (item["id"], 3))
        await self.call("preferences", 401, auth="")
        for invalid in [{"dates": 1}, {"invalid": False}, {}]:
            await self.call("preferences", 422, method="PATCH", json=invalid)
        await self.call("preferences", method="PATCH", json={"seats": False})
        (muted,) = await self.call("subscriptions")
        self.assertTrue(muted["muted"])
        self.assertTrue((await self.call("preferences", auth=signed(43)))["seats"])
        await self.call(path, method="PATCH", json={"paused": False})
        self.assertFalse((await self.call("subscriptions"))[0]["paused"])

    async def test_range_validation_owner_edit_and_conflicts(self):
        payload = {**self.search, "time": "10:00", "until": "12:30", "places": 2}
        for invalid in [
            {"time": "13:00"},
            {"until": "24:00"},
            {"places": 5},
            {"places": True},
            {"trip_id": 1},
        ]:
            await self.call("subscriptions/range", 422, method="POST", json=payload | invalid)
        for end in ("12:30", "12:30", "13:00"):
            await self.call("subscriptions/range", method="POST", json=payload | {"until": end})
        rows = await self.call("subscriptions")
        self.assertEqual(len(rows), 2)
        item = next(i for i in rows if i["until"] == "12:30")
        url = "subscriptions/" + item["id"]
        update = {"time": "11:10", "until": "13:00", "places": 4}
        await self.call(url, 404, method="PATCH", json=update, auth=signed(43))
        await self.call(url, 422, method="PATCH", json={"until": "14:00"})
        await self.call(url, 409, method="PATCH", json=update | {"time": "10:00"})
        await self.call(url, method="PATCH", json=update)
        updated = next(i for i in await self.call("subscriptions") if i["id"] == item["id"])
        self.assertEqual({k: updated[k] for k in update}, update)

    async def test_health_is_independent_of_dependencies(self):
        self.storage.redis.ping = AsyncMock(side_effect=TimeoutError("secret"))
        async with self.http.get("/health") as response:
            self.assertEqual(response.status, 200)
        async with self.http.get("/ready") as response:
            self.assertEqual(response.status, 503)
            self.assertNotIn("secret", await response.text())
        self.api.directions.assert_not_awaited()

    async def test_follow_date(self):
        await self.call("subscriptions", 409, method="POST", json=self.search)
        self.api.schedule.return_value = Schedule(trips=[])
        self.assertTrue((await self.call("trips", params=self.search))["can_follow_date"])
        await self.call("subscriptions", method="POST", json=self.search)
        (item,) = await self.call("subscriptions")
        self.assertEqual(item["time"], "")
        self.assertEqual(item["interval"], 5)
        await self.call("subscriptions/" + item["id"], 404, method="PATCH", json={"places": 1})
        await self.call(f"subscriptions/{item['id']}?is_date=true", method="DELETE")
        today = {**self.search, "date": now().date().isoformat()}
        await self.call("subscriptions", 409, method="POST", json=today)

    async def test_handoff_does_not_book(self):
        await self.call("chat", 409, method="POST", json=self.selection)
        self.bot.send_message.assert_not_called()
        self.trip.free_places = 2
        await self.call("subscriptions", 409, method="POST", json=self.selection)
        await self.call("chat", method="POST", json=self.selection)
        self.assertEqual(self.bot.send_message.await_args.args[0], 42)
        self.assertEqual(self.actions.save.await_args.args[1].trip_id, 7)
        self.actions.redis.set.return_value = False
        await self.call("chat", 429, method="POST", json=self.selection)
        self.api.create.assert_not_called()
        self.bot.send_message.assert_awaited_once()

    def test_https_is_required(self):
        with patch.dict(
            os.environ, {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_ADMIN_ID": "42"}, clear=True
        ):
            self.assertIsNone(load_config().webapp_url)
            os.environ["WEBAPP_URL"] = "https://bot.example.com"
            self.assertEqual(load_config().webapp_url, "https://bot.example.com")
            for url in ("http://bot.example.com", "https://", "https://bot.example.com/path"):
                os.environ["WEBAPP_URL"] = url
                with self.assertRaises(ConfigurationError):
                    load_config()


@skipUnless(os.getenv("TEST_REDIS_URL"), "requires Redis")
class AccountTests(MiniAppCase):
    def setup_storage(self):
        self.bot.id = secrets.randbelow(10**12) + 1000
        self.storage = create_storage(os.environ["TEST_REDIS_URL"])
        self.actions = Actions(self.storage.redis, self.bot.id)
        self.key = StorageKey(bot_id=self.bot.id, user_id=42, chat_id=42)
        self.api.user.return_value = User(client_id=7, fio="Иванов")
        self.api.send_code.return_value = 48
        self.api.check_code.return_value = "private-token"
        self.addAsyncCleanup(self.storage.close)
        self.addAsyncCleanup(self.clear_keys)

    async def clear_keys(self):
        redis = self.storage.redis
        keys = [k async for k in redis.scan_iter(match=self.actions.prefix + ":*")]
        if keys:
            await redis.delete(*keys)

    async def login(self):
        await self.storage.set_data(self.key, {"token": "private-token"})

    async def test_login_monitor_deliver_and_open_without_extending_session(self):
        await self.call("auth/sms", method="POST", json={"phone": "375291234567"})
        await self.call("auth/verify", method="POST", json={"code": "0012"})
        key = self.storage.key_builder.build(self.key, "data")
        await self.storage.redis.expire(key, 120)
        due = now() + timedelta(hours=1)
        ticket = Ticket(
            id=77,
            city_1="Минск",
            city_2="Слоним",
            date=due.date().isoformat(),
            time=due.strftime("%H:%M"),
            status=2,
            closed=0,
        )
        self.api.all_tickets.return_value = [ticket]
        await monitor(self.api, self.storage, self.bot.id)
        self.api.all_tickets.assert_awaited_once_with("private-token")
        self.assertLessEqual(await self.storage.redis.ttl(key), 120)
        for _ in range(2):
            await deliver(self.bot, self.actions, "https://test.invalid")
        self.bot.send_message.assert_awaited_once()
        sent = self.bot.send_message.await_args
        self.assertIn("через час", sent.args[1])
        link = sent.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url
        self.api.tickets.return_value = [ticket]
        (row,) = await self.call("tickets?mode=booking&ref=" + link.split("ticket=")[1])
        self.assertTrue(row["highlight"])
        await self.call("auth/logout", method="POST")

    async def test_sms_shared_with_chat(self):
        self.assertEqual(await self.call("profile"), {"authenticated": False})
        await self.call("auth/sms", 422, method="POST", json={"phone": "bad"})
        phone = {"phone": "+375291234567"}
        await self.call("auth/sms", method="POST", json=phone)
        await self.call("auth/sms", 429, method="POST", json=phone)
        await self.call(
            "auth/sms", 429, method="POST", auth=signed(43), json={"phone": "375291234567"}
        )
        self.api.send_code.assert_awaited_once_with("375291234567")
        code = {"code": "0012"}
        await self.call("auth/verify", 409, auth=signed(43), method="POST", json=code)
        response = await self.call("auth/verify", method="POST", json=code)
        self.assertEqual(response, {"authenticated": True})
        self.api.check_code.assert_awaited_once_with(48, "0012")
        self.assertEqual(await self.storage.get_data(self.key), {"token": "private-token"})
        await self.call("auth/verify", 409, method="POST", json=code)
        self.assertEqual(
            await self.call("profile"), {"authenticated": True, "client_id": "7", "fio": "Иванов"}
        )
        await self.call("profile", 422, method="PUT", json={"fio": "123"})
        await self.call("profile", method="PUT", json={"fio": "Іваноў"})
        self.api.update_last_name.assert_awaited_once_with("private-token", "Іваноў")
        await self.call("auth/logout", method="POST")
        self.assertEqual(await self.storage.get_data(self.key), {})
        await self.call("tickets?mode=booking", 403)

    async def test_sms_attempts_limited(self):
        self.api.check_code.side_effect = ApiError("Неверный код.")
        await self.call("auth/sms", method="POST", json={"phone": "375291234567"})
        for n in range(6):
            await self.call(
                "auth/verify", 502 if n < 5 else 409, method="POST", json={"code": "1234"}
            )
        self.assertEqual(self.api.check_code.await_count, 5)
        self.assertEqual(await self.storage.get_data(self.key), {})

    async def test_ready_with_storage(self):
        async with self.http.get("/ready") as response:
            self.assertEqual(response.status, 200)

    async def test_archive_phone_requires_separate_owner_request(self):
        await self.login()
        self.api.tickets.return_value = [
            Ticket(
                id=99,
                city_1="Минск",
                city_2="Слоним",
                date=self.day,
                time="08:30",
                status=3,
                closed=1,
                driver={"phone": "375290000000", "name": "Тест"},
            )
        ]
        (row,) = await self.call("tickets?mode=archive")
        self.assertTrue(row["has_phone"])
        self.assertNotIn("375290000000", str(row))
        path = "tickets/archive/99/phone"
        await self.call(path, 403, auth=signed(43))
        self.assertEqual((await self.call(path))["phone"], "+375290000000")
        self.api.tickets.return_value = []
        await self.call(path, 404)

    async def test_tickets_and_cancel(self):
        await self.login()
        self.api.tickets.return_value = [
            Ticket(
                id=9,
                city_1="Минск",
                city_2="Слоним",
                date=self.day,
                time="10:00",
                status=1,
                closed=0,
                driver={"phone": "375290000000", "other": "private"},
                car={"mark": "Ford"},
            )
        ]
        (ticket,) = await self.call("tickets?mode=booking")
        self.assertEqual(ticket["vehicle"], "Ford")
        ref = "a1b2c3d4e5f6"
        path = "tickets?mode=booking&ref=" + ref
        await self.storage.redis.set(f"{self.actions.prefix}:43:ticket:{ref}", "9", ex=300)
        self.assertFalse((await self.call(path))[0].get("highlight"))
        await self.storage.redis.set(f"{self.actions.prefix}:42:ticket:{ref}", "9", ex=300)
        self.assertTrue((await self.call(path))[0]["highlight"])
        self.assertEqual(ticket["phone"], "+375290000000")
        self.assertNotIn("private", str(ticket))
        await self.call("tickets/archive/9", 422, method="DELETE")
        await self.call("tickets/booking/10", 404, method="DELETE")
        await self.call("tickets/booking/9", 403, method="DELETE", auth=signed(43))
        self.api.cancel.assert_not_called()
        await self.call("tickets/booking/9", method="DELETE")
        await self.call("tickets/booking/9", 502, method="DELETE")
        self.api.cancel.assert_awaited_once_with("private-token", "booking", 9)

    async def preview(self, mode="booking", status=200):
        return await self.call(
            "orders/preview", status, method="POST", json={**self.selection, "mode": mode}
        )

    async def test_booking_single_use(self):
        await self.preview(status=403)
        await self.login()
        await self.preview(status=409)
        self.trip.free_places = 2
        await self.preview(mode="reserve", status=409)
        await self.preview(status=409)
        self.api.schedule.return_value.stations_1 = [Station(id=5, name="Вокзал")]
        invalid = await self.preview()
        await self.call(
            "orders/confirm", 422, method="POST", json={"ref": invalid["ref"], "station_id": 6}
        )
        preview = await self.preview()
        self.assertEqual(preview["stations"], [{"id": 5, "name": "Вокзал"}])
        self.api.create.assert_not_called()
        body = {"ref": preview["ref"], "station_id": 5}
        await self.storage.set_data(self.key, {"token": "another"})
        await self.call("orders/confirm", 409, method="POST", json=body)
        await self.login()
        await self.call("orders/confirm", method="POST", json=body)
        await self.call("orders/confirm", 409, method="POST", json=body)
        self.api.create.assert_awaited_once()
        token, journey, station = self.api.create.await_args.args
        self.assertEqual(
            (token, journey.places, journey.trip_id, station), ("private-token", 2, 7, 5)
        )

    async def test_reserve_and_uncertain_write(self):
        await self.login()
        self.api.create.side_effect = UncertainResult("Проверьте поездки.")
        for attempt in range(2):
            preview = await self.preview("reserve")
            self.assertFalse(preview["stations"])
            result = await self.call(
                "orders/confirm", 502, method="POST", json={"ref": preview["ref"]}
            )
            if not attempt:
                self.assertTrue(result["uncertain"])
        self.api.create.assert_awaited_once()
        self.assertIsNone(self.api.create.await_args.args[2])

    async def test_reserve_cannot_be_submitted_again_in_chat(self):
        await self.login()
        preview = await self.preview("reserve")
        body = {"ref": preview["ref"]}
        await self.call("orders/confirm", method="POST", json=body)
        journey = self.api.create.await_args.args[1]
        with self.assertRaises(ApiError):
            await self.actions.create_order(self.api, 42, "private-token", journey)
        self.api.create.assert_awaited_once()

    async def test_expired_preview_and_changed_user(self):
        await self.login()
        self.api.user.return_value.fio = None
        await self.preview("reserve", status=409)
        self.api.user.return_value.fio = "Иванов"
        preview = await self.preview("reserve")
        body = {"ref": preview["ref"]}
        await self.storage.set_data(
            StorageKey(bot_id=self.bot.id, user_id=43, chat_id=43), {"token": "private-token"}
        )
        await self.call("orders/confirm", 409, auth=signed(43), method="POST", json=body)
        redis = self.storage.redis
        keys = [key async for key in redis.scan_iter(match=self.actions.prefix + ":42:order:*")]
        (key,) = keys
        self.assertTrue(0 < await redis.ttl(key) <= 300)
        await redis.delete(key)
        await self.call("orders/confirm", 409, method="POST", json=body)
        self.api.create.assert_not_called()

    async def test_notification_reference_is_scoped_to_telegram_user(self):
        ref = await self.actions.save(42, Journey(**self.selection))
        path = "notifications/" + ref
        await self.call(path, 401, auth="")
        await self.call(path, 410, auth=signed(43))
        await self.call("notifications/bad", 410)
        self.assertEqual(await self.call(path), self.selection)
        window = RangeJourney(**self.search, time="08:30", until="13:00", places=2)
        link = "notifications/" + await self.actions.save(42, window)
        await self.call(link, 410, auth=signed(43))
        self.assertEqual((await self.call(link))["until"], "13:00")
        expired = Journey(**{**self.selection, "date": "2020-01-01"})
        await self.call("notifications/" + await self.actions.save(42, expired), 410)
        self.api.create.assert_not_awaited()

    async def test_next_ticket_is_private_and_future_only(self):
        self.assertEqual(await self.call("tickets/next"), {"ticket": None})
        self.api.tickets.assert_not_awaited()
        await self.login()
        base = Ticket(
            id=7,
            date=self.day,
            time="9:15:00",
            city_1="Минск",
            city_2="Слоним",
            closed=0,
            status=1,
            driver={"phone": "375000000000"},
            station_1={"name": "Вокзал"},
        )
        self.api.tickets.return_value = [
            base.model_copy(update=change)
            for change in (
                {"time": "11:10"},
                {"time": "07:00", "closed": 1},
                {"date": "2020-01-01"},
                {"time": "08:20", "status": 0},
                {"time": "08:30", "status": 5},
                {"time": "bad"},
                {},
            )
        ]
        self.assertEqual(
            await self.call("tickets/next"),
            {"ticket": {**self.search, "time": "09:15", "pickup": "Вокзал"}},
        )
        self.api.tickets.assert_awaited_once_with("private-token", "booking")
        self.assertEqual(await self.call("tickets/next", auth=signed(43)), {"ticket": None})

    async def test_calendar_file_only_sent_to_booking_owner(self):
        await self.login()
        path = "tickets/7/calendar"
        ticket = Ticket(
            id=7,
            date="2031-01-01",
            time="1:10:00",
            city_1="Минск",
            city_2="Слоним",
            closed=0,
            status=1,
            driver={"phone": "private"},
            station_1={"name": "Вокзал, платформа; 2\r\nATTENDEE:пример " + "Я" * 80},
        )
        await self.call(path, 403, auth=signed(43), method="POST")
        for changed in [
            {"id": 8},
            {"closed": 1},
            {"status": 5},
            {"date": "2000-01-01"},
            {"time": "25:00"},
        ]:
            self.api.tickets.return_value = [ticket.model_copy(update=changed)]
            await self.call(path, 404, method="POST")
        self.bot.send_document.assert_not_awaited()
        self.api.tickets.return_value = [ticket]
        await self.call(path, method="POST")
        await self.call(path, 429, method="POST")
        self.bot.send_document.assert_awaited_once()
        uid, doc = self.bot.send_document.await_args.args
        self.assertEqual(uid, 42)
        self.assertTrue(doc.filename.endswith(".ics"))
        self.assertTrue(all(len(line) <= 75 for line in doc.data.split(b"\r\n")))
        content = doc.data.decode().replace("\r\n ", "")
        self.assertIn("DTSTART:20301231T221000Z", content)
        self.assertIn(r"LOCATION:Вокзал\, платформа\; 2\nATTENDEE", content)
        self.assertNotIn("private", content)
        self.assertNotIn("\r\nATTENDEE", content)

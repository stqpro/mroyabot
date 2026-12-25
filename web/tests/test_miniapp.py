"""Exercise the HTTP boundary with signed Telegram fixtures and a real SQLite database."""

import asyncio
import hashlib
import hmac
import json
import os
import socket
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import aiohttp
import uvicorn

from app.miniapp import create_app
from app.utils import dbworker as db
from app.utils.config_reader import ConfigurationError, load_config
from app.utils.data_requests import ApiError, Schedule, Trip
from app.utils.date_strings import now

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


class MiniAppTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        await db.initialize(str(root / "subscriptions.db"))
        static = root / "dist"
        static.mkdir()
        (static / "index.html").write_text("miniapp")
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
        app = create_app(self.bot, self.api, self.actions, static)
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

    async def test_follow_date(self):
        await self.call("subscriptions", 409, method="POST", json=self.search)
        self.api.schedule.return_value = Schedule(trips=[])
        self.assertTrue((await self.call("trips", params=self.search))["can_follow_date"])
        await self.call("subscriptions", method="POST", json=self.search)
        (item,) = await self.call("subscriptions")
        self.assertEqual(item["time"], "")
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

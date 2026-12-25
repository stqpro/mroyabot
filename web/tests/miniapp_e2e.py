"""Local-only backend for browser tests. No production credentials or network clients."""

import asyncio
import os
import secrets
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import uvicorn
from fastapi import FastAPI

from app.messages.formatter import notification
from app.miniapp import create_app
from app.utils import dbworker as db
from app.utils.actions import Actions
from app.utils.data_requests import ApiError, Journey, Prosta
from app.utils.date_strings import now
from config.storage import create_storage
from tests.test_miniapp import TOKEN, signed


class Carrier(Prosta):
    """Only replace transport so the normal validation and order checks run."""

    def __init__(self):
        self.guard = None
        self.items = defaultdict(list)

    async def _request(self, path, *, params=None, json=None, **kwargs):
        if path == "/cities.get":
            return {
                "cities": [
                    {"name": "Минск", "cities": ["Слоним", "Брест"]},
                    {"name": "Слоним", "cities": ["Минск"]},
                ]
            }
        if path == "/trips.get":
            day = params["date"]
            offset = (date.fromisoformat(day) - now().date()).days
            if offset == 4:
                raise ApiError("Расписание недоступно.")
            rows = [("07:30", 4), ("09:00", 2), ("10:45", 0), ("14:30", 3), ("18:00", 1)]
            return {
                "trips": [
                    {
                        "id": i,
                        "time": time,
                        "duration": 180 if i != 4 else None,
                        "price": "30,50" if i != 4 else None,
                        "date": day,
                        "free_places": 0 if offset == 2 else n,
                        "car": {"mark": "Mercedes-Benz", "model": "Sprinter"},
                    }
                    for i, (time, n) in enumerate(rows, 1)
                ]
                if offset != 3
                else [],
                "stations_1": [{"name": "Автовокзал Центральный", "id": 5}],
            }
        if path == "/api/confirm.send":
            return {"confirm_id": 42}
        if path == "/api/confirm.check" and json["code"] == "0012":
            return {"user": {"personal_token": secrets.token_hex(16)}}
        if path == "/api/user.check":
            return {"user": {"client_id": 42, "fio": "Иванов"}}
        if path == "/api/tickets.get":
            return {"tickets": self.items[params["personal_token"]]}
        if path in ("/api/ticket.create", "/api/reserve.create"):
            reserve = path == "/api/reserve.create"
            self.items[json["personal_token"]].append(
                {
                    "id": json["trip_id"],
                    "city_1": json.get("city_1", "Минск"),
                    "city_2": json.get("city_2", "Слоним"),
                    "time": json.get("time", "10:45"),
                    "date": json.get("date", tomorrow()),
                    "station_1": {"name": "Автовокзал Центральный"},
                    "closed": 0,
                    "status": 5 if reserve else 1,
                }
            )
            return {}
        if path in ("/api/ticket.cancel", "/api/reserve.cancel"):
            ticket = next(
                t for t in self.items[params["personal_token"]] if t["id"] == params["ticket_id"]
            )
            ticket.update(status=0, closed=1, driver={"name": "Тест", "phone": "375290000000"})
            return {}
        raise AssertionError(path)


def tomorrow():
    return (now().date() + timedelta(days=1)).isoformat()


async def serve():
    storage = create_storage(os.environ["TEST_REDIS_URL"])
    bot = AsyncMock(token=TOKEN, id=secrets.randbelow(10**12) + 1000)
    actions = Actions(storage.redis, bot.id)
    app = FastAPI()
    with tempfile.TemporaryDirectory() as root:
        await db.initialize(str(Path(root) / "test.db"))

        @app.get("/fixture")
        async def fixture():
            uid = secrets.randbelow(10**9) + 1
            journey = Journey(
                departure="Минск",
                destination="Слоним",
                date=tomorrow(),
                time="09:00",
                places=2,
                trip_id=2,
            )
            result = {"init": signed(uid)[4:], "day": journey.date}
            for key, trip in [
                ("trip", journey),
                ("full", journey.model_copy(update={"trip_id": 3, "time": "10:45"})),
                ("changed", journey.model_copy(update={"trip_id": 99})),
                ("date", journey.model_copy(update={"trip_id": 0, "time": ""})),
            ]:
                ref = await actions.save(uid, trip)
                _, markup = notification(trip, ref, "https://example.invalid")
                result[key] = markup.inline_keyboard[0][0].web_app.url.split("?", 1)[1]
            ticket = secrets.token_urlsafe(9)
            await storage.redis.set(f"{actions.prefix}:{uid}:ticket:{ticket}", "2", ex=300)
            result["ticket"] = "ticket=" + ticket
            return result

        app.mount("/", create_app(bot, Carrier(), actions, storage))
        try:
            await uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=8765, access_log=False)
            ).serve()
        finally:
            await storage.close()


if __name__ == "__main__":
    asyncio.run(serve())

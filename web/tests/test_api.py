import asyncio
from unittest import IsolatedAsyncioTestCase

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.utils.data_requests import (
    ApiError,
    BookingDetails,
    Journey,
    Prosta,
    Station,
    UncertainResult,
)


class ApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.free = 2
        self.station = 9
        self.reply = {"status": "ok"}
        self.offline = False
        self.tickets = None
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.respond)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        session = aiohttp.ClientSession()
        self.addAsyncCleanup(session.close)
        self.api = Prosta(session, str(self.server.make_url("/")).rstrip("/"))
        self.j = Journey(
            departure="А", destination="Б", date="2032-01-01", time="12:30", trip_id=52, places=2
        )

    async def respond(self, request):
        body = await request.json() if request.can_read_body else None
        self.requests.append((request.path, dict(request.query), body))
        if self.offline:
            return web.Response(status=500, text="error")
        if request.path == "/trips.get":
            if "date" not in request.query:
                return web.Response(status=500)
            return web.json_response(
                {
                    "status": "ok",
                    "trips": [
                        {
                            "id": 52,
                            "time": "12:30",
                            "date": request.query["date"],
                            "free_places": self.free,
                        }
                    ],
                    "stations_1": [{"name": "Вокзал", "id": self.station}],
                }
            )
        if request.path == "/api/user.check":
            return web.json_response({"status": "ok", "user": {"client_id": 42, "fio": "Иванов"}})
        if request.path == "/api/tickets.get" and self.tickets is not None:
            return web.json_response({"status": "ok", "tickets": self.tickets})
        if self.reply is None:
            return web.Response(text="<html>bad response</html>")
        return web.json_response(self.reply)

    async def test_schedule_clamps_negative_free_places(self):
        for raw, expected in [(-4, 0), ("-1", 0), (0, 0), (3, 3)]:
            with self.subTest(raw=raw):
                self.free = raw
                schedule = await self.api.schedule("2026-12-31", "Минск", "Слоним")
                self.assertEqual([trip.free_places for trip in schedule.trips], [expected])

    async def test_schedule_rejects_invalid_free_places(self):
        self.free = "unknown"
        with self.assertRaises(ApiError):
            await self.api.schedule("2026-12-31", "Минск", "Слоним")

    async def test_stations_use_date_and_recheck(self):
        schedule = await self.api.check_trip(self.j)
        self.assertEqual(schedule.stations_1[0].id, 9)
        await self.api.create("dummy", self.j, 9)
        reads = [q for path, q, _ in self.requests if path == "/trips.get"]
        self.assertEqual(reads, [{"city_1": "А", "city_2": "Б", "date": self.j.date}] * 2)
        path, _, body = self.requests[-1]
        self.assertEqual(path, "/api/ticket.create")
        self.assertEqual((body["station_id"], body["places"], body["trip_id"]), (9, 2, 52))

    async def test_changed_confirmation_details_prevent_booking(self):
        reviewed = BookingDetails(fio="Иванов", vehicle="", stations=[Station(id=9, name="Вокзал")])
        for changed in (
            {"fio": "Петров"},
            {"vehicle": "Sprinter"},
            {"price": 25},
            {"stations": [Station(id=9, name="Площадь")]},
        ):
            with self.subTest(changed=changed), self.assertRaises(ApiError):
                await self.api.create(
                    "dummy", self.j, 9, reviewed=reviewed.model_copy(update=changed)
                )
        self.assertFalse(any(path.endswith(".create") for path, _, _ in self.requests))
        await self.api.create("dummy", self.j, 9, reviewed=reviewed)
        self.assertEqual(self.requests[-1][0], "/api/ticket.create")

    async def test_changed_schedule_prevents_booking(self):
        self.station = 55
        with self.assertRaises(ApiError):
            await self.api.create("dummy", self.j, 9)
        self.free = 1
        with self.assertRaises(ApiError):
            await self.api.create("dummy", self.j, 55)
        self.assertFalse(any(path.endswith(".create") for path, _, _ in self.requests))
        await self.api.create("dummy", self.j)
        self.assertEqual(self.requests[-1][0], "/api/reserve.create")

    async def test_post_not_retried_and_success_is_explicit(self):
        for reply in [None, {"status": "unknown"}, {"status": "false"}, {}]:
            self.reply = reply
            with self.assertRaises(ApiError):
                await self.api.cancel("dummy", "booking", 7)
        self.offline = True
        with self.assertRaises(UncertainResult):
            await self.api.cancel("dummy", "reserve", 42)
        self.assertEqual(sum(p.endswith(".cancel") for p, _, _ in self.requests), 5)

    async def test_unconfirmed_booking_checks_without_resubmitting(self):
        self.tickets = [
            {
                "id": 3,
                "city_1": "А",
                "city_2": "Б",
                "date": self.j.date,
                "time": self.j.time,
                "status": 1,
                "closed": 0,
            }
        ]
        self.reply = None
        with self.assertRaisesRegex(UncertainResult, "похожая заявка"):
            await self.api.create("dummy", self.j, 9)
        self.assertEqual(
            [p for p, _, _ in self.requests],
            ["/api/user.check", "/trips.get", "/api/ticket.create", "/api/tickets.get"],
        )

    async def test_unconfirmed_cancel_reports_current_state(self):
        self.tickets = []
        self.reply = {}
        with self.assertRaisesRegex(UncertainResult, "нет в списке"):
            await self.api.cancel("dummy", "booking", 7)
        self.assertEqual(
            [p for p, _, _ in self.requests], ["/api/ticket.cancel", "/api/tickets.get"]
        )

    async def test_get_retries_and_yields(self):
        self.offline = True
        task = asyncio.create_task(self.api.directions())
        await asyncio.sleep(0.05)
        self.assertFalse(task.done())
        with self.assertRaises(ApiError):
            await task
        self.assertEqual(len(self.requests), 2)

    async def test_booking_reserve_and_archive_statuses(self):
        self.tickets = [
            {
                "id": n,
                "city_1": "A",
                "city_2": "B",
                "date": "2027-01-03",
                "time": "09:00",
                "status": status,
                "closed": closed,
            }
            for n, (status, closed) in enumerate([(1, 0), (2, 0), (3, 0), (5, 0), (0, 1), (3, 1)])
        ]
        for mode, ids in [("booking", [0, 1, 2]), ("reserve", [3]), ("archive", [4, 5])]:
            self.assertEqual([t.id for t in await self.api.tickets("dummy", mode)], ids)

    async def test_invalid_archive(self):
        with self.assertRaises(ApiError):
            await self.api.tickets("dummy", "archive")

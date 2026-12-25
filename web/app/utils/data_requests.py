"""Async prosta.by client. Never log URLs, bodies or exceptions containing personal data."""

import asyncio
import contextlib
import hashlib
import json
import re
import time
from datetime import date
from typing import Annotated, Literal

import aiohttp
from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, ValidationError, field_validator
from redis.exceptions import RedisError

from .date_strings import expired, now
from .traffic import ApiError, CarrierBusy, CarrierGuard, retry_seconds

BASE_URL = "https://prosta.by"
Name = Annotated[str, Field(min_length=1)]
Day = Annotated[
    str,
    Field(pattern=r"^\d{4}-\d{2}-\d{2}$"),
    AfterValidator(lambda value: date.fromisoformat(value).isoformat()),
]
Time = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class AccessDenied(ApiError):
    """The carrier rejected authorization."""


class UncertainResult(ApiError):
    """A write may have reached the server."""


class City(BaseModel):
    name: Name
    cities: list[Name]


class Station(BaseModel):
    id: int
    name: Name


class Trip(BaseModel):
    id: int
    time: Time
    date: Day
    # prosta.by can report negative availability for fully booked trips.
    free_places: Annotated[int, AfterValidator(lambda value: max(0, value))]
    car: dict | None = None
    price: float | None = None
    duration: int | None = None

    # Optional display data must never make the entire schedule unusable.
    @field_validator("price", mode="before")
    @classmethod
    def fare(cls, raw):
        value = str(raw).strip().replace(",", ".")
        if re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,2})?", value):
            return float(value)
        return None

    @field_validator("duration", mode="before")
    @classmethod
    def minutes(cls, raw):
        value = str(raw).strip()
        if re.fullmatch(r"[0-9]{1,4}(?:\.0+)?", value) and 0 < float(value) <= 1440:
            return int(float(value))
        return None


class Schedule(BaseModel):
    trips: list[Trip]
    stations_1: list[Station] = Field(default_factory=list)

    def upcoming(self):
        current = now()
        return sorted(
            (trip for trip in self.trips if not expired(trip.date, trip.time, current)),
            key=lambda trip: trip.time,
        )


def vehicle_name(car: dict | None) -> str:
    return " ".join(
        str(car[k])
        for k in ("color", "mark", "model", "number")
        if car and isinstance(car.get(k), (str, int)) and car[k]
    )


class BookingDetails(BaseModel):
    """Details shown to the passenger before final confirmation."""

    fio: str
    vehicle: str
    stations: list[Station]
    price: float | None = None


class User(BaseModel):
    client_id: int | str
    fio: str | None = None


class Ticket(BaseModel):
    id: int
    city_1: Name
    city_2: Name
    date: Day
    time: str
    status: int
    closed: int
    price: int | float | str | None = None
    station_1: dict | None = None
    station_2: dict | None = None
    car: dict | None = None
    driver: dict | None = None


def driver_phone(ticket: Ticket) -> str:
    phone = str((ticket.driver or {}).get("phone") or "").lstrip("+")
    return "+" + phone if re.fullmatch(r"[0-9]{7,15}", phone) else ""


class Journey(BaseModel):
    departure: Name
    destination: Name
    date: Day
    time: Time | Literal[""] = ""
    trip_id: int | None = None
    places: int = Field(default=1, ge=1, le=4)

    def matches(self, trip: Trip) -> bool:
        return trip.id == self.trip_id and trip.time == self.time and trip.date == self.date


class RangeJourney(Journey):
    time: Time
    until: Time
    available: list[Time] = Field(default_factory=list)

    def departures(self, trips):
        current = now()
        return sorted(
            {
                t.time
                for t in trips
                if t.date == self.date
                and self.time <= t.time <= self.until
                and t.free_places >= self.places
                and not expired(self.date, t.time, current)
            }
        )


class Prosta:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url=BASE_URL,
        *,
        guard: CarrierGuard | None = None,
    ):
        self.guard = guard
        self.session = session
        self.base_url = base_url

    async def _request(self, path, *, post=False, **kwargs):
        # Only safe reads are retried. Never follow redirects with credentials.
        for attempt in range(1 if post else 2):
            if self.guard:
                await self.guard.acquire()
            started = time.monotonic()
            try:
                async with self.session.request(
                    "POST" if post else "GET",
                    self.base_url + path,
                    timeout=aiohttp.ClientTimeout(total=8, connect=3, sock_read=5),
                    allow_redirects=False,
                    **kwargs,
                ) as response:
                    if response.status == 429:
                        delay = retry_seconds(response.headers.get("Retry-After"))
                        if self.guard:
                            await self.guard.report("limited", delay, started=started)
                        raise CarrierBusy(delay)
                    if self.guard and response.status != 200 and response.status < 500:
                        await self.guard.report("rejected", started=started)
                    if response.status in (401, 403):
                        raise AccessDenied(
                            "Доступ отклонён. Выйди через /logout и войди заново через /account."
                        )
                    if response.status != 200:
                        if 500 <= response.status < 600 and self.guard:
                            await self.guard.report("failure", started=started)
                        if 500 <= response.status < 600 and not post and attempt == 0:
                            await asyncio.sleep(0.3)
                            continue
                        break
                    data = await response.json()
            except (aiohttp.ClientError, TimeoutError, ValueError):
                if self.guard:
                    await self.guard.report("failure", started=started)
                if not post and attempt == 0:
                    await asyncio.sleep(0.3)
                    continue
                break
            if self.guard:
                await self.guard.report(
                    "ok" if isinstance(data, dict) else "failure", started=started
                )
            if isinstance(data, dict):
                if data.get("status") == "ok":
                    return data
                if data.get("status") in ("false", False, "error"):
                    raise ApiError(
                        "Сервис отклонил запрос. Проверь данные. Для повторного входа используй /logout и /account."
                    )
            break
        if post:
            raise UncertainResult(
                "Нет подтверждения от сервиса. Проверь результат в /account перед повтором."
            )
        raise ApiError("Не удалось загрузить данные. Попробуй ещё раз чуть позже.")

    @staticmethod
    def _parse(schema, data):
        try:
            return TypeAdapter(schema).validate_python(data)
        except ValidationError:
            raise ApiError("Сервис вернул неожиданные данные. Попробуй позже.") from None

    async def directions(self) -> dict[str, tuple[str, str]]:
        data = await self._request("/cities.get")
        cities = self._parse(list[City], data.get("cities"))
        pairs = [(city.name, dest) for city in cities for dest in city.cities]
        routes = {}
        for a, b in pairs:
            routes[f"{a} – {b}"] = (a, b)
            if (b, a) in pairs:
                routes[f"{b} – {a}"] = (b, a)
        return routes

    async def schedule(
        self, day: str, departure: str, destination: str, *, availability_only=False
    ) -> Schedule:
        # Only the calendar and background watches may consume this short-lived projection.
        if self.guard:
            route = json.dumps([day, departure, destination]).encode()
            key = self.guard.prefix + ":availability:" + hashlib.sha256(route).hexdigest()
            if availability_only:
                try:
                    raw = await self.guard.redis.get(key)
                    if raw:
                        cached = Schedule.model_validate_json(raw)
                        if all(t.date == day for t in cached.trips):
                            await self.guard.cache_lookup(True)
                            return cached
                except (RedisError, ValidationError):
                    pass
                await self.guard.cache_lookup(False)
        data = await self._request(
            "/trips.get",
            params={
                "date": day,
                "city_1": departure,
                "city_2": destination,
            },
        )
        result = self._parse(Schedule, data)
        if any(t.date != day for t in result.trips):
            raise ApiError("Сервис вернул расписание на другую дату.")
        if self.guard:
            public = result.model_dump_json(
                include={"trips": {"__all__": {"id", "time", "date", "free_places"}}}
            )
            with contextlib.suppress(RedisError):
                await self.guard.redis.set(key, public, ex=10)
        return result

    async def check_trip(self, journey: Journey, *, reserve=False) -> Schedule:
        schedule = await self.schedule(journey.date, journey.departure, journey.destination)
        trip = next((t for t in schedule.trips if journey.matches(t)), None)
        if (
            trip is None
            or (reserve and trip.free_places >= journey.places)
            or (not reserve and trip.free_places < journey.places)
        ):
            raise ApiError("Расписание или число свободных мест изменилось. Повтори поиск /find.")
        return schedule

    async def send_code(self, phone):
        data = await self._request("/api/confirm.send", post=True, json={"phone": phone})
        return self._parse(int | Name, data.get("confirm_id"))

    async def check_code(self, confirm_id, code) -> str:
        data = await self._request(
            "/api/confirm.check", post=True, json={"confirm_id": confirm_id, "code": code}
        )
        user = data.get("user")
        return self._parse(Name, user.get("personal_token") if isinstance(user, dict) else None)

    async def user(self, token) -> User:
        data = await self._request("/api/user.check", params={"personal_token": token})
        return self._parse(User, data.get("user"))

    async def all_tickets(self, token) -> list[Ticket]:
        data = await self._request("/api/tickets.get", params={"personal_token": token})
        return self._parse(list[Ticket], data.get("tickets"))

    async def tickets(self, token, mode) -> list[Ticket]:
        tickets = await self.all_tickets(token)
        if mode == "archive":
            return [t for t in tickets if t.closed == 1]
        statuses = {"booking": (1, 2, 3), "reserve": (5,)}[mode]
        return [t for t in tickets if t.closed == 0 and t.status in statuses]

    async def _change_ticket(self, token, mode, path, *, journey=None, ticket_id=None, **kwargs):
        try:
            await self._request(path, post=True, **kwargs)
        except UncertainResult as original:
            # A matching ticket might predate this request. Report what we can
            # observe without claiming the operation succeeded or replaying it.
            try:
                tickets = await self.tickets(token, mode)
            except ApiError:
                raise original from None
            if journey is None:
                found = any(t.id == ticket_id for t in tickets)
                detail = "Заявка пока активна." if found else "Заявки уже нет в списке активных."
            else:
                found = any(
                    (t.city_1, t.city_2, t.date, t.time)
                    == (journey.departure, journey.destination, journey.date, journey.time)
                    for t in tickets
                )
                detail = "В списке есть похожая заявка." if found else "Похожей заявки пока нет."
            raise UncertainResult(
                f"Сервис не подтвердил операцию. {detail} Проверь /account перед повтором."
            ) from None

    async def cancel(self, token, mode, ticket_id):
        path = {"booking": "/api/ticket.cancel", "reserve": "/api/reserve.cancel"}[mode]
        await self._change_ticket(
            token,
            mode,
            path,
            ticket_id=ticket_id,
            params={"personal_token": token, "ticket_id": ticket_id},
        )

    async def update_last_name(self, token, name):
        await self._request(
            "/api/user.update", post=True, params={"fio": name, "personal_token": token}
        )

    async def create(
        self,
        token,
        journey: Journey,
        station_id: int | None = None,
        *,
        reviewed: BookingDetails | None = None,
    ):
        user = await self.user(token)
        if not user.fio:
            raise ApiError("Укажи фамилию в личном кабинете /account.")
        schedule = await self.check_trip(journey, reserve=station_id is None)
        if reviewed:
            trip = next(t for t in schedule.trips if journey.matches(t))

            def pickup(stations):
                return next((s for s in stations if s.id == station_id), None)

            if (
                user.fio != reviewed.fio
                or trip.price != reviewed.price
                or vehicle_name(trip.car) != reviewed.vehicle
                or pickup(reviewed.stations) != pickup(schedule.stations_1)
            ):
                raise ApiError("Данные поездки изменились. Проверьте рейс и подтвердите заново.")
        payload = {
            "personal_token": token,
            "trip_id": journey.trip_id,
            "places": journey.places,
            "fio": user.fio,
        }
        if station_id is None:
            await self._change_ticket(
                token, "reserve", "/api/reserve.create", journey=journey, json=payload
            )
            return
        if not any(s.id == station_id for s in schedule.stations_1):
            raise ApiError("Остановка больше недоступна. Повтори поиск /find.")
        payload.update(
            city_1=journey.departure,
            city_2=journey.destination,
            date=journey.date,
            time=journey.time,
            station_id=station_id,
        )
        await self._change_ticket(
            token, "booking", "/api/ticket.create", journey=journey, json=payload
        )

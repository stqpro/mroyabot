"""Telegram Mini App. The HTTP process never polls Telegram or runs notification jobs."""

import asyncio
import logging
import re
import time
from datetime import date as Date
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import aiohttp
import uvicorn
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.utils.web_app import safe_parse_webapp_init_data
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ConfigDict, Field, StrictBool

from app import __version__, health
from app.availability import Availability
from app.messages.formatter import trip_buttons, trip_card
from app.utils import dbworker as db
from app.utils.actions import Actions
from app.utils.config_reader import ConfigurationError, Intervals, load_config
from app.utils.data_requests import (
    AccessDenied,
    ApiError,
    Day,
    Journey,
    Prosta,
    RangeJourney,
    Time,
    UncertainResult,
)
from app.utils.date_strings import expired, now
from app.utils.traffic import CarrierBusy, CarrierGuard
from app.web_account import Form, account_router
from config.storage import create_storage

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class RouteChange(Form):
    departure: str
    destination: str
    favorite: bool | None = None


class WatchRange(Form):
    departure: str
    destination: str
    date: Day
    time: Time
    until: Time
    places: int = Field(ge=1, le=4)


class EditSubscription(Form):
    time: Time | None = None
    until: Time | None = None
    places: int | None = Field(default=None, ge=1, le=4)
    paused: bool | None = None


class Selection(Journey):
    model_config = ConfigDict(extra="forbid", strict=True)


def telegram_user(token: str, authorization: str) -> int:
    scheme, _, data = authorization.partition(" ")
    if scheme == "tma" and len(data) <= 8192:
        try:
            init = safe_parse_webapp_init_data(token, data)
        except (ValueError, TypeError, RecursionError):
            pass
        else:
            age = time.time() - init.auth_date.timestamp()
            if init.user and init.user.id > 0 and not init.user.is_bot and -30 <= age <= 3600:
                return init.user.id
    raise HTTPException(401, "Откройте приложение заново через меню бота.")


def create_app(
    bot: Bot,
    api: Prosta,
    actions: Actions,
    storage: RedisStorage,
    dist: Path = DIST,
    intervals: Intervals | None = None,
):
    intervals = intervals or Intervals()
    app = FastAPI(openapi_url=None)
    availability = Availability(api)
    routes = {}
    refresh_at = 0

    async def user(authorization: Annotated[str, Header()] = "") -> int:
        return telegram_user(bot.token, authorization)

    UserID = Annotated[int, Depends(user)]

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "base-uri 'none'; form-action 'none'; object-src 'none'"
        )
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    readiness_lock = asyncio.Lock()
    ready_until = 0.0
    is_ready = False

    @app.get("/health")
    async def healthcheck():
        return {"status": "ok"}

    @app.get("/ready")
    async def readiness():
        nonlocal is_ready, ready_until
        async with readiness_lock:
            if time.monotonic() >= ready_until:
                is_ready = (
                    (dist / "index.html").is_file()
                    and any((dist / "assets").glob("*.js"))
                    and await health.ready(storage.redis)
                )
                ready_until = time.monotonic() + 2
        if not is_ready:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    @app.exception_handler(ApiError)
    async def upstream_error(request, exc):
        if isinstance(exc, CarrierBusy):
            return JSONResponse(
                {"detail": str(exc)}, status_code=503, headers={"Retry-After": str(exc.seconds)}
            )
        if request.url.path == "/api/auth/verify":
            return JSONResponse(
                {"detail": "Не удалось войти. Проверьте код или запросите новый через минуту."},
                status_code=502,
            )
        if isinstance(exc, AccessDenied):
            return JSONResponse(
                {"detail": "Выйдите из профиля и войдите повторно."}, status_code=403
            )
        if isinstance(exc, UncertainResult):
            return JSONResponse({"detail": str(exc), "uncertain": True}, status_code=502)
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        messages = {
            "/api/auth/sms": "Введите номер в международном формате, например +375291234567.",
            "/api/auth/verify": "Введите от 3 до 10 цифр из SMS.",
            "/api/profile": "Укажите фамилию кириллицей. Допустимы пробел и дефис.",
        }
        return JSONResponse(
            {"detail": messages.get(request.url.path, "Проверьте параметры поездки.")},
            status_code=422,
        )

    async def directions():
        nonlocal routes, refresh_at
        if time.monotonic() >= refresh_at:
            routes = await api.directions()
            refresh_at = time.monotonic() + 300
        return list(routes.values())

    async def validate_route(departure: str, destination: str, date: Date):
        today = now().date()
        if not 0 <= (date - today).days <= 30:
            raise HTTPException(422, "Выберите дату в пределах ближайших 30 дней.")
        if (departure, destination) not in await directions():
            raise HTTPException(422, "Выберите маршрут из списка.")
        return today + timedelta(days=30)

    async def schedule(departure: str, destination: str, date: str):
        await validate_route(departure, destination, Date.fromisoformat(date))
        result = await api.schedule(date, departure, destination)
        availability.remember(date, departure, destination, result)
        return result

    @app.get("/api/calendar")
    async def calendar(
        uid: UserID,
        departure: str,
        destination: str,
        date: Date,
        days: Annotated[int, Query(ge=1, le=7)] = 7,
        earliest: Time = "00:00",
        latest: Time = "23:59",
    ):
        if earliest > latest:
            raise HTTPException(422, "Проверьте интервал отправления.")
        last = await validate_route(departure, destination, date)
        return await availability.week(
            date,
            min(last, date + timedelta(days=days - 1)),
            departure,
            destination,
            earliest,
            latest,
        )

    @app.get("/api/notifications/{ref}")
    async def open_notification(uid: UserID, ref: str):
        stale = HTTPException(410, "Ссылка устарела. Выберите рейс в расписании.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{12}", ref):
            raise stale
        try:
            journey = await actions.load(uid, ref)
        except ApiError:
            raise stale from None
        if expired(
            journey.date, journey.until if isinstance(journey, RangeJourney) else journey.time
        ):
            raise stale
        return journey

    @app.get("/api/routes")
    async def get_routes(uid: UserID):
        today = now().date()
        routes = await directions()
        lists = await db.route_lists(uid)
        return {
            "routes": routes,
            **{name: [pair for pair in pairs if pair in routes] for name, pairs in lists.items()},
            "today": today,
            "last_day": today + timedelta(days=30),
            "version": __version__,
        }

    @app.post("/api/routes")
    async def save_route(uid: UserID, change: RouteChange):
        if (change.departure, change.destination) not in await directions():
            raise HTTPException(422, "Выберите маршрут из списка.")
        await db.update_route(uid, change.departure, change.destination, change.favorite)
        return await db.route_lists(uid)

    @app.delete("/api/routes/history")
    async def forget_routes(uid: UserID):
        await db.clear_history(uid)
        return await db.route_lists(uid)

    @app.get("/api/trips")
    async def trips(uid: UserID, departure: str, destination: str, date: Date):
        result = await schedule(departure, destination, date.isoformat())
        return {
            "updated_at": now().isoformat(),
            "trips": [
                {
                    "id": t.id,
                    "time": t.time,
                    "free_places": t.free_places,
                    "price": t.price,
                    "duration": t.duration,
                    "vehicle": " ".join(
                        str(t.car[k]) for k in ("mark", "model") if t.car and t.car.get(k)
                    ),
                }
                for t in result.upcoming()
            ],
            "can_follow_date": not result.trips and date > now().date(),
        }

    @app.get("/api/preferences")
    async def get_preferences(uid: UserID):
        return await db.preferences(uid)

    @app.patch("/api/preferences")
    async def change_preferences(uid: UserID, body: dict[str, StrictBool]):
        if not body or body.keys() - db.DEFAULTS.keys():
            raise HTTPException(422, "Проверьте настройки уведомлений.")
        return await db.preferences(uid, body)

    @app.post("/api/subscriptions/range")
    async def follow_range(uid: UserID, body: WatchRange):
        if body.time > body.until or expired(body.date, body.until):
            raise HTTPException(422, "Проверьте время начала и окончания.")
        result = await schedule(body.departure, body.destination, body.date)
        journey = RangeJourney(**body.model_dump())
        journey.available = journey.departures(result.trips)
        await db.clear_expired()
        message = await db.follow(uid, journey)
        if message == db.FOLLOW_LIMIT:
            raise HTTPException(409, message)
        return {"message": message}

    @app.patch("/api/subscriptions/{key}")
    async def change_subscription(uid: UserID, key: str, body: EditSubscription):
        if (body.time is None) != (body.until is None) or (body.time and body.time > body.until):
            raise HTTPException(422, "Укажите корректные границы диапазона.")
        if body.places is None and body.paused is None and body.time is None:
            raise HTTPException(422, "Укажите число мест или состояние подписки.")
        try:
            edited = await db.edit_subscription(
                uid, key, body.places, body.paused, body.time, body.until
            )
        except ApiError as exc:
            raise HTTPException(409, str(exc)) from None
        if not edited:
            raise HTTPException(404, "Подписка недоступна для изменения.")
        return {"message": "Подписка обновлена."}

    @app.get("/api/subscriptions")
    async def subscriptions(uid: UserID):
        await db.clear_expired()
        prefs = await db.preferences(uid)
        return [
            {
                "id": item.id,
                "departure": item.departure,
                "destination": item.destination,
                "date": item.day,
                "time": item.time,
                "until": item.until,
                "places": item.places,
                "paused": item.paused,
                "muted": not prefs["seats" if item.time else "dates"],
                "checked_at": item.checked_at,
                "interval": intervals.seats if item.time else intervals.dates,
            }
            for item in await db.subscriptions(uid)
        ]

    async def current_trip(journey: Selection):
        day = Date.fromisoformat(journey.date)
        result = await schedule(journey.departure, journey.destination, journey.date)
        if not journey.time and journey.trip_id is None and not result.trips and day > now().date():
            return None
        for trip in result.upcoming():
            if journey.matches(trip):
                return trip
        raise HTTPException(409, "Расписание изменилось. Обновите поиск.")

    @app.post("/api/subscriptions")
    async def follow(uid: UserID, journey: Selection):
        trip = await current_trip(journey)
        if trip and trip.free_places >= journey.places:
            raise HTTPException(409, "Места уже доступны. Обновите поиск.")
        if not trip:
            journey.places = 1
        await db.clear_expired()
        message = await db.follow(uid, journey)
        if message == db.FOLLOW_LIMIT:
            raise HTTPException(409, message)
        return {"message": message}

    @app.delete("/api/subscriptions/{key}")
    async def remove(uid: UserID, key: str, is_date: bool):
        if not await db.remove(uid, key, is_date):
            raise HTTPException(404, "Подписка уже недоступна.")
        return {"message": "Подписка удалена."}

    @app.post("/api/chat")
    async def send_trip(uid: UserID, journey: Selection):
        trip = await current_trip(journey)
        if not trip or trip.free_places < journey.places:
            raise HTTPException(409, "Недостаточно мест. Обновите поиск.")
        if not await actions.redis.set(f"{actions.prefix}:{uid}:miniapp:send", "1", nx=True, ex=5):
            raise HTTPException(429, "Подождите несколько секунд перед повтором.")
        ref = await actions.save(uid, journey)
        try:
            await bot.send_message(
                uid,
                trip_card(journey, trip),
                parse_mode="HTML",
                reply_markup=trip_buttons(ref, trip.free_places),
            )
        except TelegramAPIError:
            raise HTTPException(502, "Не удалось подтвердить отправку. Проверьте чат.") from None
        return {"message": "Рейс отправлен в чат."}

    app.include_router(account_router(bot, api, actions, storage, user, schedule))
    app.mount("/", StaticFiles(directory=dist, html=True))
    return app


async def main():
    config = load_config()
    if config.proxy_token:
        raise ConfigurationError("Для проверки подписи нужен токен Telegram.")
    await db.initialize(config.database_path)
    storage = create_storage(config.redis_url)
    try:
        await storage.redis.ping()
        async with (
            Bot(config.token) as bot,
            aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=12), trust_env=True) as http,
        ):
            app = create_app(
                bot,
                Prosta(
                    http, guard=CarrierGuard(storage.redis, config.intervals.requests_per_second)
                ),
                Actions(storage.redis, bot.id),
                storage,
                intervals=config.intervals,
            )
            server = uvicorn.Server(
                uvicorn.Config(
                    app, host="0.0.0.0", port=8080, access_log=False, proxy_headers=False
                )
            )
            await server.serve()
    finally:
        await storage.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

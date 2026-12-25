"""Carrier account and orders for a signed Telegram user."""

import hashlib
import hmac
import json
import re
from contextlib import asynccontextmanager
from secrets import token_urlsafe
from typing import Annotated, Literal

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import BufferedInputFile
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .itinerary import calendar_file, ticket_time
from .utils import dbworker as db
from .utils.actions import Actions
from .utils.data_requests import (
    BookingDetails,
    Journey,
    Prosta,
    Ticket,
    Time,
    driver_phone,
    vehicle_name,
)
from .utils.date_strings import expired, now


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Phone(Form):
    phone: str = Field(pattern=r"^\+?[1-9][0-9]{6,14}$")


class Code(Form):
    code: str = Field(pattern=r"^[0-9]{3,10}$")


class Name(Form):
    fio: str = Field(max_length=80, pattern=r"^[А-Яа-яЁёІіЎў]+(?:[ -][А-Яа-яЁёІіЎў]+)*$")


class Order(Journey):
    model_config = ConfigDict(extra="forbid", strict=True)
    time: Time
    trip_id: int
    mode: Literal["booking", "reserve"]


class PendingOrder(Form):
    order: Order
    details: BookingDetails


class Confirmation(Form):
    ref: str = Field(pattern=r"^[a-zA-Z0-9_-]{24}$")
    station_id: int | None = None


def display_ticket(t: Ticket):
    # Return only fields used by the UI. Raw carrier responses may include personal data.
    def text(data, field):
        value = (data or {}).get(field)
        return str(value) if isinstance(value, (str, int)) else ""

    phone = driver_phone(t)
    return {
        "id": t.id,
        "departure": t.city_1,
        "destination": t.city_2,
        "date": t.date,
        "time": ticket_time(t) or t.time,
        "cancelled": t.status == 0,
        "awaiting": t.status == 1,
        "price": t.price,
        "pickup": text(t.station_1, "name"),
        "dropoff": text(t.station_2, "name"),
        "vehicle": vehicle_name(t.car),
        "driver": text(t.driver, "name"),
        "phone": phone,
    }


def account_router(bot, api: Prosta, actions: Actions, storage: RedisStorage, user, schedule):
    router = APIRouter(prefix="/api")
    redis = actions.redis
    isolation = storage.create_isolation(lock_kwargs={"timeout": 120})
    UserID = Annotated[int, Depends(user)]

    def context(uid):
        return FSMContext(storage, StorageKey(bot_id=bot.id, chat_id=uid, user_id=uid))

    @asynccontextmanager
    async def session(uid):
        # Serialize mutations with the aiogram dispatcher, including /logout.
        state = context(uid)
        async with isolation.lock(state.key):
            yield state

    async def token_for(state):
        token = (await state.get_data()).get("token")
        if not token:
            raise HTTPException(403, "Войдите в профиль по SMS.")
        return token

    def sms_key(uid):
        return f"{actions.prefix}:{uid}:sms"

    @router.post("/auth/sms")
    async def send_sms(uid: UserID, body: Phone):
        phone = body.phone.lstrip("+")
        async with session(uid) as state:
            if (await state.get_data()).get("token"):
                raise HTTPException(409, "Вы уже вошли. Обновите профиль.")
            # Keep phone numbers out of keys. Limit requests per user and per number.
            digest = hmac.digest(bot.token.encode(), phone.encode(), "sha256").hex()
            for key in (sms_key(uid) + ":sent", f"{actions.prefix}:sms:phone:{digest}"):
                if not await redis.set(key, "1", nx=True, ex=60):
                    raise HTTPException(429, "Подождите минуту перед повторной отправкой SMS.")
            confirm_id = await api.send_code(phone)
            await redis.set(sms_key(uid), json.dumps([confirm_id, 5]), ex=300)
        return {"expires_in": 300}

    @router.post("/auth/verify")
    async def verify(uid: UserID, body: Code):
        async with session(uid) as state:
            key = sms_key(uid)
            raw = await redis.get(key)
            if not raw or (await state.get_data()).get("token"):
                raise HTTPException(
                    409, "Код устарел. Обновите профиль или запросите новый SMS-код."
                )
            confirm_id, attempts = json.loads(raw)
            if attempts <= 1:
                await redis.delete(key)
            elif not await redis.set(
                key, json.dumps([confirm_id, attempts - 1]), xx=True, keepttl=True
            ):
                raise HTTPException(409, "Запросите новый SMS-код.")
            token = await api.check_code(confirm_id, body.code)
            await redis.delete(key)
            await state.set_state(None)
            await db.watch(uid, reset=True)
            await state.set_data({"token": token})
        return {"authenticated": True}

    @router.post("/auth/logout")
    async def logout(uid: UserID):
        async with session(uid) as state:
            await db.forget(uid)
            await state.clear()
            await redis.delete(sms_key(uid))
        return {"authenticated": False}

    @router.get("/profile")
    async def profile(uid: UserID):
        token = (await context(uid).get_data()).get("token")
        if not token:
            return {"authenticated": False}
        info = await api.user(token)
        return {"authenticated": True, "client_id": str(info.client_id), "fio": info.fio}

    @router.put("/profile")
    async def rename(uid: UserID, body: Name):
        async with session(uid) as state:
            await api.update_last_name(await token_for(state), body.fio)
        return {"message": "Фамилия сохранена."}

    @router.get("/tickets/next")
    async def next_ticket(uid: UserID):
        token = (await context(uid).get_data()).get("token")
        if not token:
            return {"ticket": None}
        await db.watch(uid)
        items = await api.tickets(token, "booking")
        current = now()
        upcoming = []
        for t in items:
            if t.closed or t.status not in (1, 2, 3):
                continue
            departure_time = ticket_time(t)
            if departure_time and not expired(t.date, departure_time, current):
                upcoming.append((t.date, departure_time, t))
        if not upcoming:
            return {"ticket": None}
        day, departure_time, ticket = min(upcoming, key=lambda row: row[:2])
        return {
            "ticket": {
                "departure": ticket.city_1,
                "destination": ticket.city_2,
                "date": day,
                "time": departure_time,
                "pickup": display_ticket(ticket)["pickup"],
            }
        }

    @router.get("/tickets")
    async def tickets(uid: UserID, mode: Literal["booking", "reserve", "archive"], ref: str = ""):
        items = await api.tickets(await token_for(context(uid)), mode)
        await db.watch(uid)
        items.sort(key=lambda t: (t.date, ticket_time(t) or t.time), reverse=mode == "archive")
        result = [display_ticket(t) for t in items]
        if mode == "archive":
            for item in result:
                item["has_phone"] = bool(item.pop("phone"))
        if re.fullmatch(r"[a-zA-Z0-9_-]{12}", ref):
            value = await redis.get(f"{actions.prefix}:{uid}:ticket:{ref}")
            if value:
                for ticket in result:
                    ticket["highlight"] = ticket["id"] == int(value)
                result.sort(key=lambda t: not t["highlight"])
        return result

    @router.get("/tickets/archive/{ticket_id}/phone")
    async def archive_phone(uid: UserID, ticket_id: int):
        tickets = await api.tickets(await token_for(context(uid)), "archive")
        ticket = next((t for t in tickets if t.id == ticket_id and t.closed), None)
        phone = driver_phone(ticket) if ticket else ""
        if not phone:
            raise HTTPException(404, "Телефон водителя недоступен.")
        return {"phone": phone}

    @router.post("/tickets/{ticket_id}/calendar")
    async def send_calendar(uid: UserID, ticket_id: int):
        # A WebView may block file downloads. Deliver directly to the owner's chat.
        token = await token_for(context(uid))
        items = await api.tickets(token, "booking")
        ticket = next(
            (t for t in items if t.id == ticket_id and not t.closed and t.status in (1, 2, 3)), None
        )
        departure = ticket_time(ticket) if ticket else None
        if not ticket or not departure or expired(ticket.date, departure):
            raise HTTPException(404, "Поездка недоступна. Обновите список поездок.")
        if not await redis.set(f"{actions.prefix}:{uid}:miniapp:calendar", "1", nx=True, ex=5):
            raise HTTPException(429, "Подождите несколько секунд перед повтором.")
        content = calendar_file(ticket, departure, display_ticket(ticket)["pickup"])
        try:
            await bot.send_document(
                uid, BufferedInputFile(content, filename=f"mroyabot-{ticket.date}.ics")
            )
        except TelegramAPIError:
            raise HTTPException(502, "Не удалось подтвердить отправку. Проверьте чат.") from None
        return {
            "message": "Файл .ics отправлен в чат с ботом. Откройте его, чтобы добавить поездку в календарь."
        }

    @router.delete("/tickets/{mode}/{ticket_id}")
    async def cancel(uid: UserID, mode: Literal["booking", "reserve"], ticket_id: int):
        async with session(uid) as state:
            token = await token_for(state)
            items = await api.tickets(token, mode)
            if not any(t.id == ticket_id and t.status != 0 and not t.closed for t in items):
                raise HTTPException(404, "Заявка больше недоступна. Обновите поездки.")
            async with actions.once(uid, f"cancel:{mode}:{ticket_id}"):
                await api.cancel(token, mode, ticket_id)
                await db.after_order(uid, cancelled=ticket_id)
        return {"message": "Заявка отменена."}

    def order_key(uid, token, ref):
        # A confirmation cannot be used from another account after a session change.
        fingerprint = hashlib.sha256(token.encode()).hexdigest()
        return f"{actions.prefix}:{uid}:order:{fingerprint}:{ref}"

    @router.post("/orders/preview")
    async def preview(uid: UserID, order: Order):
        token = await token_for(context(uid))
        info = await api.user(token)
        if not info.fio:
            raise HTTPException(409, "Укажите фамилию в профиле.")
        result = await schedule(order.departure, order.destination, order.date)
        trip = next((t for t in result.upcoming() if order.matches(t)), None)
        reserve = order.mode == "reserve"
        if not trip or (trip.free_places < order.places) != reserve:
            raise HTTPException(409, "Наличие мест изменилось. Обновите расписание.")
        stations = [] if reserve else result.stations_1
        if not reserve and not stations:
            raise HTTPException(409, "Список остановок пока недоступен.")
        ref = token_urlsafe(18)
        details = BookingDetails(
            fio=info.fio, vehicle=vehicle_name(trip.car), stations=stations, price=trip.price
        )
        payload = PendingOrder(order=order, details=details)
        await redis.set(order_key(uid, token, ref), payload.model_dump_json(), ex=300)
        return {"ref": ref, **details.model_dump()}

    @router.post("/orders/confirm")
    async def confirm(uid: UserID, body: Confirmation):
        async with session(uid) as state:
            token = await token_for(state)
            raw = await redis.getdel(order_key(uid, token, body.ref))
            if not raw:
                raise HTTPException(
                    409, "Подтверждение устарело или уже использовано. Проверьте поездки."
                )
            pending = PendingOrder.model_validate_json(raw)
            order = pending.order
            stations = {s.id for s in pending.details.stations}
            if (order.mode == "booking" and body.station_id not in stations) or (
                order.mode == "reserve" and body.station_id is not None
            ):
                raise HTTPException(422, "Проверьте остановку и выберите рейс заново.")
            await actions.create_order(
                api, uid, token, order, body.station_id, reviewed=pending.details
            )
        return {
            "message": "Бронь оформлена."
            if order.mode == "booking"
            else "Заявка на резерв создана."
        }

    return router

"""Keep route details out of Telegram's 64-byte callback payload."""

from contextlib import asynccontextmanager
from secrets import token_urlsafe
from typing import Literal

from aiogram.filters.callback_data import CallbackData
from redis.asyncio import Redis

from .data_requests import ApiError, Journey, UncertainResult


class Choice(CallbackData, prefix="go"):
    ref: str
    action: Literal["book", "reserve", "follow", "date", "back"]
    places: int = 0


class Remove(CallbackData, prefix="del"):
    key: str
    is_date: bool
    step: Literal["ask", "yes", "no"] = "ask"


class Cancel(CallbackData, prefix="cancel3"):
    mode: Literal["booking", "reserve"]
    ticket_id: int
    step: Literal["ask", "yes", "no"] = "ask"


class Actions:
    def __init__(self, redis: Redis, bot_id: int):
        self.redis = redis
        self.prefix = f"mb3:{bot_id}"

    async def save(self, uid: int, journey: Journey) -> str:
        ref = token_urlsafe(9)
        await self.redis.set(
            f"{self.prefix}:{uid}:choice:{ref}", journey.model_dump_json(), ex=86400
        )
        return ref

    async def load(self, uid: int, ref: str) -> Journey:
        value = await self.redis.get(f"{self.prefix}:{uid}:choice:{ref}")
        if not value:
            raise ApiError("Кнопка устарела. Повтори поиск /find.")
        return Journey.model_validate_json(value)

    @asynccontextmanager
    async def once(self, uid: int, operation: str):
        key = f"{self.prefix}:{uid}:sent:{operation}"
        if not await self.redis.set(key, "1", nx=True, ex=86400):
            raise ApiError("Запрос уже отправлен. Проверь заявки в /account.")
        try:
            yield
        except UncertainResult:
            # The carrier may have accepted the request. Don't submit it again.
            raise
        except ApiError:
            await self.redis.delete(key)
            raise

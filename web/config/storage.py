from aiogram.fsm.storage.base import DefaultKeyBuilder
from aiogram.fsm.storage.redis import RedisStorage


def create_storage(url):
    return RedisStorage.from_url(
        url,
        connection_kwargs={"socket_connect_timeout": 3, "socket_timeout": 5},
        key_builder=DefaultKeyBuilder(prefix="mb3", with_bot_id=True),
        state_ttl=86400,
        data_ttl=86400,
    )

import asyncio
import logging
from datetime import datetime, timedelta

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.types import BotCommand, Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app import __version__, health
from app.handlers import cabinet, common, trip_search
from app.notifications import PollSchedule, deliver, scan
from app.ticket_alerts import monitor
from app.utils import dbworker as db
from app.utils.actions import Actions
from app.utils.config_reader import Config, ConfigurationError, load_config
from app.utils.data_requests import Prosta
from app.utils.date_strings import MINSK
from app.utils.traffic import CarrierGuard
from config.storage import create_storage

COMMANDS = [
    BotCommand(command=cmd, description=label)
    for cmd, label in (
        ("start", "главное меню"),
        ("find", "поиск рейсов"),
        ("following", "отслеживаемые рейсы"),
        ("account", "личный кабинет"),
        ("logout", "завершить сессию"),
        ("version", "версия бота"),
    )
]


class TelegramSession(AiohttpSession):
    """Use the host CA store and HTTPS_PROXY when configured."""

    async def create_session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(trust_env=True)
        return self._session


async def create_bot(config: Config):
    token = config.token
    session = TelegramSession()
    if config.proxy_token:
        # Some managed proxies substitute the secret in the URL. aiogram still
        # needs the actual numeric bot ID to build per-bot storage keys.
        root = "https://api.telegram.org"
        async with (
            aiohttp.ClientSession(
                trust_env=True, timeout=aiohttp.ClientTimeout(total=10)
            ) as client,
            client.get(f"{root}/bot{token}/getMe", allow_redirects=False) as response,
        ):
            data = await response.json()
            if not data.get("ok") or not data["result"].get("is_bot"):
                raise RuntimeError("Telegram getMe failed")
            identity = int(data["result"]["id"])
        placeholder = token.replace("{", "{{").replace("}", "}}")
        session.api = TelegramAPIServer(
            base=root + "/bot" + placeholder + "/{method}",
            file=root + "/file/bot" + placeholder + "/{path}",
        )
        token = f"{identity}:proxy"
    return Bot(token, session=session, default=DefaultBotProperties(parse_mode="HTML"))


def dispatcher(admin_id, storage, api, actions, webapp_url=None):
    dp = Dispatcher(
        storage=storage,
        events_isolation=storage.create_isolation(lock_kwargs={"timeout": 120}),
        api=api,
        actions=actions,
        webapp_url=webapp_url,
    )
    router = Router()
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(
        F.message.func(lambda m: isinstance(m, Message)),
        F.message.chat.type == "private",
        lambda q: q.message.chat.id == q.from_user.id,
    )
    common.register(router, admin_id)
    cabinet.register_commands(router)
    trip_search.register(router)
    cabinet.register(router)
    router.message.register(common.start, F.text)
    router.callback_query.register(common.stale)
    dp.include_router(router)
    dp.errors.register(common.error)
    return dp


def scheduler_for(bot, api, actions, storage, config):
    scheduler = AsyncIOScheduler(
        timezone=MINSK,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
    )
    intervals = config.intervals
    polls = PollSchedule(intervals)
    start = datetime.now(MINSK) + timedelta(seconds=2)

    async def check_routes():
        elapsed = (datetime.now(MINSK) - start).total_seconds()
        minute = max(0, int(elapsed // 60))
        missed = max(0, minute - polls.last - 1)
        seats, dates = polls.due(minute)
        await scan(
            api, include_dates=dates, include_seats=seats, guard=api.guard, missed=missed, spread=45
        )

    scheduler.add_job(
        api.guard.warn_admin,
        "interval",
        args=(bot, config.admin_id),
        minutes=1,
        next_run_time=start,
    )
    scheduler.add_job(
        health.pulse, "interval", args=(storage.redis,), seconds=20, next_run_time=start
    )
    scheduler.add_job(check_routes, "interval", minutes=1, next_run_time=start)
    scheduler.add_job(
        monitor, "interval", args=(api, storage, bot.id), minutes=1, next_run_time=start
    )
    scheduler.add_job(
        deliver,
        "interval",
        args=(bot, actions, config.webapp_url),
        seconds=intervals.delivery,
        next_run_time=start,
    )
    return scheduler


async def main():
    logging.getLogger(__name__).info("Запуск MROYABOT %s", __version__)
    health.HEARTBEAT.unlink(missing_ok=True)
    config = load_config()
    await db.initialize(config.database_path)
    storage = create_storage(config.redis_url)
    try:
        await storage.redis.ping()
        async with (
            await create_bot(config) as bot,
            aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=12), trust_env=True) as http,
        ):
            api = Prosta(
                http, guard=CarrierGuard(storage.redis, config.intervals.requests_per_second)
            )
            actions = Actions(storage.redis, bot.id)
            dp = dispatcher(config.admin_id, storage, api, actions, config.webapp_url)
            await bot.set_my_commands(COMMANDS)
            scheduler = scheduler_for(bot, api, actions, storage, config)
            scheduler.start()
            try:
                await dp.start_polling(
                    bot,
                    close_bot_session=False,
                    tasks_concurrency_limit=32,
                    tasks_shutdown_timeout=30,
                )
            finally:
                scheduler.shutdown(wait=False)
                health.HEARTBEAT.unlink(missing_ok=True)
                await asyncio.sleep(0)
    finally:
        await storage.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except ConfigurationError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:  # noqa: BLE001 - avoid exposing request URLs on startup
        raise SystemExit(
            f"Ошибка запуска ({type(exc).__name__}). Проверьте конфигурацию, Redis и Telegram."
        ) from None

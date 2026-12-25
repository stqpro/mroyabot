"""Run the actual aiogram filters, state transitions and Redis locks, without Telegram."""

import os
import secrets
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import Update

import bot
from app.messages.formatter import notification
from app.utils import dbworker as db
from app.utils.actions import Actions
from app.utils.data_requests import (
    ApiError,
    RangeJourney,
    Schedule,
    Station,
    Ticket,
    Trip,
    UncertainResult,
    User,
)
from app.utils.date_strings import parse_date_string
from config.storage import create_storage


@skipUnless(os.getenv("TEST_REDIS_URL"), "Set TEST_REDIS_URL to an isolated Redis database")
class Dialogs(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        await db.initialize(str(Path(temp.name) / "test.db"))
        self.uid = 42
        self.client = Bot(f"{secrets.randbelow(10**12) + 1000}:test")
        self.addAsyncCleanup(self.client.session.close)
        self.sent = []

        async def send(bot, method, **kwargs):
            self.sent.append(method)
            return True

        self.client.session.make_request = send
        self.storage = create_storage(os.environ["TEST_REDIS_URL"])
        self.addAsyncCleanup(self.storage.close)
        self.addAsyncCleanup(self.remove_keys)
        self.actions = Actions(self.storage.redis, self.client.id)
        self.api = AsyncMock()
        self.api.directions.return_value = {"А – Б": ("А", "Б")}
        day = parse_date_string("завтра")
        trip = Trip(id=1, date=day, time="08:30", free_places=2)
        schedule = Schedule(trips=[trip], stations_1=[Station(id=12, name="Вокзал")])
        self.api.schedule.return_value = schedule
        self.api.check_trip.return_value = schedule
        self.api.user.return_value = User(client_id=9, fio="А<Б")
        self.api.send_code.return_value = 52
        self.api.check_code.return_value = "dummy"
        self.dp = bot.dispatcher(42, self.storage, self.api, self.actions)
        self.state = self.dp.fsm.get_context(bot=self.client, chat_id=42, user_id=42)

    async def remove_keys(self):
        async for key in self.storage.redis.scan_iter(match=f"{self.actions.prefix}:*"):
            await self.storage.redis.delete(key)

    async def feed(self, text=None, *, callback=None, contact=None, private=True):
        user = {"id": self.uid, "first_name": "test", "is_bot": False}
        message = {
            "message_id": 12,
            "date": 1700000000,
            "from": user,
            "chat": {"id": self.uid, "type": "private" if private else "group"},
        }
        if text:
            message["text"] = text
        if contact:
            message["contact"] = {
                "user_id": contact,
                "first_name": "test",
                "phone_number": "+1234567",
            }
        fields = {"message": message}
        if callback:
            fields = {
                "callback_query": {
                    "id": "a",
                    "from": user,
                    "message": message,
                    "data": callback,
                    "chat_instance": "test",
                }
            }
        self.sent.clear()
        await self.dp.feed_update(self.client, Update(update_id=12, **fields))
        return self.sent[-1] if self.sent else None

    def button(self, label):
        markup = self.sent[-1].reply_markup
        return next(
            b.callback_data for row in markup.inline_keyboard for b in row if b.text == label
        )

    async def test_optional_miniapp_button(self):
        await self.feed("/start")
        self.assertEqual(len(self.sent), 1)
        self.dp["webapp_url"] = "https://bot.example.com"
        answer = await self.feed("/start")
        self.assertEqual(len(self.sent), 2)
        button = answer.reply_markup.inline_keyboard[0][0]
        self.assertEqual(button.web_app.url, "https://bot.example.com")
        self.assertIsNone(await self.feed("/start", private=False))

    async def search(self):
        for text in ("/find", "А – Б", "завтра", "08:30"):
            await self.feed(text)
        self.assertIn("Свободных мест", self.sent[-1].text)

    async def test_login_booking_and_logout(self):
        await self.feed("/account")
        await self.feed(contact=11)
        self.api.send_code.assert_not_awaited()
        await self.feed(contact=42)
        reply = await self.feed("1234")
        self.assertIn("А&lt;Б", reply.text)
        self.assertEqual(await self.state.get_data(), {"token": "dummy"})
        await self.search()
        await self.feed(callback=self.button("Забронировать"))
        choice = self.button("2")
        reply = await self.feed(callback=choice)
        self.assertIn("место посадки", reply.text)
        await self.feed("Вокзал")
        self.assertIn("создано", self.sent[-1].text)
        self.assertEqual(self.api.create.await_args.args[2], 12)
        await self.feed(callback=choice)
        await self.feed("Вокзал")
        self.api.create.assert_awaited_once()
        await self.feed("/logout")
        self.assertFalse(await self.state.get_data())

    async def test_sold_out_trip_prioritizes_tracking(self):
        self.api.schedule.return_value.trips[0].free_places = 0
        await self.search()
        follow, reserve = self.sent[-1].reply_markup.inline_keyboard[0]
        self.assertEqual((follow.text, follow.style), ("Отслеживать", "primary"))
        self.assertEqual((reserve.text, reserve.style), ("Резерв", None))

    async def test_reserve_timeout_blocks_repeat(self):
        await self.state.set_data({"token": "dummy"})
        await self.search()
        await self.feed(callback=self.button("Резерв"))
        choice = self.button("3")
        self.api.create.side_effect = UncertainResult("Проверь /account")
        self.assertIn("/account", (await self.feed(callback=choice)).text)
        self.assertIn("уже", (await self.feed(callback=choice)).text)
        self.api.create.assert_awaited_once()

    async def test_subscribe_and_unsubscribe(self):
        await self.search()
        await self.feed(callback=self.button("Отслеживать"))
        await self.feed(callback=self.button("3"))
        self.assertEqual(await db.stats(), (1, 1))
        await self.feed("/following")
        await self.feed(callback=self.button("Удалить"))
        await self.feed(callback=self.button("Да, удалить"))
        self.assertEqual(await db.stats(), (0, 0))

    async def test_resume_range_from_notification(self):
        journey = RangeJourney(
            departure="А",
            destination="Б",
            date=parse_date_string("завтра"),
            time="08:30",
            until="12:00",
            available=["08:30"],
            places=2,
        )
        ref = await self.actions.save(42, journey)
        _, markup = notification(journey, ref, None)
        resume = markup.inline_keyboard[0][0].callback_data
        self.uid = 77
        self.assertIn("устарела", (await self.feed(callback=resume)).text)
        self.uid = 42
        self.assertIn("включено", (await self.feed(callback=resume)).text)
        self.assertIn("08:30–12:00", (await self.feed("/following")).text)
        self.assertIn("на диапазон — 1", (await self.feed("/stats")).text)
        (item,) = await db.subscriptions(42)
        self.assertEqual(item.journey(), journey)

    async def test_date_and_stale_buttons(self):
        self.api.schedule.return_value = Schedule(trips=[])
        for text in ("/find", "А – Б", "завтра"):
            await self.feed(text)
        choice = self.button("Отслеживать дату")
        self.uid = 77
        self.assertIn("устарела", (await self.feed(callback=choice)).text)
        self.uid = 42
        await self.feed(callback=choice)
        self.assertEqual(len(await db.subscriptions(42)), 1)
        self.assertIn("устарела", (await self.feed(callback="do|old")).text)

    async def test_cancellation_and_archive(self):
        await self.state.set_data({"token": "dummy"})
        t = Ticket(
            id=101, city_1="А", city_2="Б", date="2030-01-03", time="08:30", status=1, closed=0
        )
        self.api.tickets.return_value = [t]
        await self.feed("/account")
        await self.feed("Активные поездки")
        await self.feed(callback=self.button("Отменить"))
        await self.feed(callback=self.button("Да, отменить"))
        self.api.cancel.assert_awaited_once_with("dummy", "booking", 101)
        t.closed = 1
        t.driver = {"phone": "375290000000", "name": "Тест"}
        await self.feed("Архив поездок")
        self.assertIn("03.01.2030", (await self.feed("январь 2030 (1)")).text)

        self.assertNotIn("375290000000", self.sent[-1].text)
        phone = self.button("Показать номер")
        self.assertEqual((await self.feed(callback=phone)).text, "+375290000000")

    async def test_version_in_menu_and_during_search(self):
        self.assertIn("version", [cmd.command for cmd in bot.COMMANDS])
        self.assertIn(bot.__version__, (await self.feed("Информация о боте")).text)
        await self.feed("/find")
        previous = await self.state.get_state()
        self.assertEqual((await self.feed("/version")).text, f"MROYABOT {bot.__version__}")
        self.assertEqual(await self.state.get_state(), previous)

    async def test_private_commands_and_failure(self):
        self.assertIsNone(await self.feed("/start", private=False))
        self.assertIn("меню", (await self.feed("/start")).text)
        stats = (await self.feed("/stats")).text
        self.assertIn("Подписок на места", stats)
        self.assertIn("Подписок на открытие продаж", stats)
        self.assertIn("24 часа", stats)
        self.assertIn("7 дней", stats)
        self.assertIn("HTTP 429", stats)
        self.assertIn("Последний цикл", stats)
        self.api.directions.side_effect = ApiError("Нет связи")
        self.assertEqual((await self.feed("/find")).text, "Нет связи")

    async def test_session_ttl_and_confirmation_cleanup(self):
        await self.feed("/account")
        await self.feed(contact=42)
        await self.feed("Назад")
        self.assertNotIn("confirm_id", await self.state.get_data())
        await self.feed(contact=42)
        await self.feed("1234")
        key = self.storage.key_builder.build(self.state.key, "data")
        ttl = await self.storage.redis.ttl(key)
        self.assertTrue(0 < ttl <= 86400)
        await self.feed("/logout")
        self.assertEqual(await self.storage.redis.exists(key), 0)

    async def test_startup(self):
        config = bot.Config(
            "1234:dummy", 42, os.environ["TEST_REDIS_URL"], db.database.database, False
        )
        with (
            patch.object(bot, "load_config", return_value=config),
            patch.object(bot.Bot, "set_my_commands", new_callable=AsyncMock) as commands,
            patch.object(bot.Dispatcher, "start_polling", new_callable=AsyncMock) as polling,
        ):
            await bot.main()
        commands.assert_awaited_once()
        polling.assert_awaited_once()

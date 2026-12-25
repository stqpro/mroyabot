import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ErrorEvent, InlineKeyboardButton, Message, WebAppInfo

from .. import __version__
from ..messages.formatter import button, inline, keyboard, route
from ..utils import dbworker as db
from ..utils.actions import Remove
from ..utils.data_requests import ApiError
from ..utils.traffic import CarrierGuard

log = logging.getLogger(__name__)


async def reset(state: FSMContext):
    token = (await state.get_data()).get("token")
    await state.set_state(None)
    await state.set_data({"token": token} if token else {})


async def authorized(state):
    token = (await state.get_data()).get("token")
    if not token:
        raise ApiError("Сначала авторизуйся в личном кабинете /account.")
    return token


async def start(message: Message, state: FSMContext, webapp_url: str | None = None):
    await reset(state)
    await message.answer(
        "Выбери нужный пункт меню.",
        reply_markup=keyboard(
            "Поиск рейсов", "Отслеживание", "Личный кабинет", "Информация о боте"
        ),
    )

    if webapp_url:
        await message.answer(
            "Расписание и подписки в мини-приложении",
            reply_markup=inline(
                [
                    InlineKeyboardButton(
                        text="Открыть приложение", web_app=WebAppInfo(url=webapp_url)
                    )
                ]
            ),
        )


async def version(message: Message):
    await message.answer(f"MROYABOT {__version__}", parse_mode=None)


async def info(message: Message):
    await message.answer(
        f"<b>MROYABOT {escape(__version__)}</b>\n"
        "Бот ищет рейсы prosta.by, отслеживает места и помогает управлять заявками.\n"
        "/find — поиск\n/following — подписки\n/account — личный кабинет\n/logout — выход\n"
        "Время указано по Минску. Бот независим от перевозчика."
    )


async def following(message: Message):
    await db.clear_expired()
    items = await db.subscriptions(message.chat.id)
    if not items:
        await message.answer("Отслеживаемые рейсы и даты не найдены.")
    preferences = await db.preferences(message.chat.id)
    for item in items:
        title = f"Нужно мест — {item.places}" if item.time else "Ожидается открытие бронирования"
        if item.paused or not preferences["seats" if item.time else "dates"]:
            title += " · На паузе"
        action = Remove(key=item.id, is_date=not item.time)
        await message.answer(
            f"{route(item.journey())}\n{title}", reply_markup=inline([button("Удалить", action)])
        )


async def confirm(query, data, label):
    if data.step == "yes":
        return True
    if data.step == "ask":
        row = [
            button(f"Да, {label.lower()}", data.model_copy(update={"step": "yes"})),
            button("Нет", data.model_copy(update={"step": "no"})),
        ]
    else:
        row = [button(label, data.model_copy(update={"step": "ask"}))]
    await query.message.edit_reply_markup(reply_markup=inline(row))
    return False


async def unfollow(query: CallbackQuery, callback_data: Remove):
    await query.answer()
    if await confirm(query, callback_data, "Удалить"):
        deleted = await db.remove(query.from_user.id, callback_data.key, callback_data.is_date)
        await query.message.edit_text(
            "Отслеживание удалено." if deleted else "Подписка уже недоступна."
        )


async def stats(message: Message, actions):
    await db.clear_expired()
    users, total = await db.stats()
    ranges, dates, queued = await db.subscription_details()
    summary = await CarrierGuard(actions.redis).summary()
    await message.answer(
        f"Пользователей с подписками — {users}"
        f"\nПодписок на места — {total}, из них на диапазон — {ranges}"
        f"\nПодписок на открытие продаж — {dates}"
        f"\nУведомлений по подпискам в очереди — {queued}" + summary
    )


async def stale(query: CallbackQuery):
    await query.answer("Эта кнопка устарела. Начни заново с /start.", show_alert=True)


async def error(event: ErrorEvent):
    exc = event.exception
    if isinstance(exc, ApiError):
        text = str(exc)
    else:
        log.error("Update failed (%s)", type(exc).__name__)
        text = "Не удалось выполнить действие. Проверь /account или вернись в /start."
    query = event.update.callback_query
    message = query.message if query else event.update.message
    if isinstance(message, Message) and message.chat.type == "private":
        await message.answer(text, parse_mode=None)
    return True


def register(router: Router, admin_id: int):
    router.message.register(start, Command("start"))
    router.message.register(version, Command("version"))
    router.message.register(info, F.text == "Информация о боте")
    router.message.register(following, Command("following"))
    router.message.register(following, F.text == "Отслеживание")
    router.message.register(stats, Command("stats"), F.from_user.id == admin_id)
    router.callback_query.register(unfollow, Remove.filter())

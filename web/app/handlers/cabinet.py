import re
import time
from collections import Counter
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup

from ..messages.formatter import button, inline, keyboard, ticket_text
from ..utils import dbworker as db
from ..utils.actions import Actions, Cancel
from ..utils.data_requests import ApiError, Prosta, driver_phone
from .common import authorized, confirm, reset, start

MONTHS = [
    "январь",
    "февраль",
    "март",
    "апрель",
    "май",
    "июнь",
    "июль",
    "август",
    "сентябрь",
    "октябрь",
    "ноябрь",
    "декабрь",
]
MODES = {"Активные поездки": "booking", "Резерв": "reserve", "Архив поездок": "archive"}


class ShowPhone(CallbackData, prefix="phone"):
    ticket_id: int


class Cabinet(StatesGroup):
    contact = State()
    code = State()
    menu = State()
    archive = State()
    last_name = State()


async def cabinet_start(message: Message, state: FSMContext, api: Prosta):
    await reset(state)
    token = (await state.get_data()).get("token")
    if not token:
        await state.set_state(Cabinet.contact)
        await message.answer(
            "Для входа и управления заявками отправь свой номер. Бот передаст его prosta.by для отправки SMS. "
            "Данные сессии, включая токен, хранятся в Redis до суток после обновления. "
            "Для выхода используй /logout. Telegram ID и подписки хранятся в SQLite до срабатывания, "
            "удаления или окончания поездки. Управление подписками — /following. "
            "Для напоминаний бот сохраняет сведения о поездке до отправления. /logout удаляет их.",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="Отправить контакт", request_contact=True)]],
                resize_keyboard=True,
            ),
        )
        return
    user = await api.user(token)
    await db.watch(message.chat.id)
    name = escape(user.fio) if user.fio else "не задана. Укажи её для бронирования."
    await state.set_state(Cabinet.menu)
    await message.answer(
        f"<b>Личный кабинет</b>\nID — {escape(str(user.client_id))}\nФамилия — {name}",
        reply_markup=keyboard(*MODES, "Изменить фамилию", "Выход из профиля"),
    )


async def logout(message: Message, state: FSMContext):
    await db.forget(message.chat.id)
    await state.clear()
    await message.answer("Сессия завершена. Подписки можно удалить через /following.")
    await start(message, state)


async def contact_sent(message: Message, state: FSMContext, api: Prosta):
    if message.contact.user_id != message.from_user.id:
        raise ApiError("Отправь свой контакт кнопкой ниже.")
    confirm_id = await api.send_code(message.contact.phone_number.lstrip("+"))
    await state.set_data({"confirm_id": confirm_id, "expires": int(time.time()) + 300})
    await state.set_state(Cabinet.code)
    await message.answer("Введи код из SMS в течение пяти минут.", reply_markup=keyboard("Назад"))


async def code_sent(message: Message, state: FSMContext, api: Prosta):
    data = await state.get_data()
    if message.text == "Назад" or time.time() >= data.get("expires", 0):
        return await cabinet_start(message, state, api)
    code = message.text.strip()
    if not re.fullmatch(r"[0-9]{3,10}", code):
        raise ApiError("Введи цифры из SMS.")
    token = await api.check_code(data["confirm_id"], code)
    await db.watch(message.chat.id, reset=True)
    await state.set_data({"token": token})
    await cabinet_start(message, state, api)


async def menu(message: Message, state: FSMContext, api: Prosta):
    if message.text == "Изменить фамилию":
        await state.set_state(Cabinet.last_name)
        await message.answer("Введи новую фамилию.", reply_markup=keyboard("Отменить"))
        return
    mode = MODES.get(message.text)
    if not mode:
        raise ApiError("Выбери действие из меню личного кабинета.")
    tickets = await api.tickets(await authorized(state), mode)
    if not tickets:
        await message.answer("Заявки не найдены.")
        return
    if mode == "archive":
        counts = Counter(t.date[:7] for t in tickets)
        months = {
            f"{MONTHS[int(key[5:]) - 1]} {key[:4]} ({counts[key]})": key
            for key in sorted(counts, reverse=True)
        }
        await state.update_data(months=months)
        await state.set_state(Cabinet.archive)
        await message.answer(
            f"Поездок в архиве — {len(tickets)}. Выбери месяц.",
            reply_markup=keyboard(*months, "Назад"),
        )
        return
    for ticket in sorted(tickets, key=lambda t: (t.date, t.time)):
        action = Cancel(mode=mode, ticket_id=ticket.id)
        await message.answer(ticket_text(ticket), reply_markup=inline([button("Отменить", action)]))


async def archive(message: Message, state: FSMContext, api: Prosta):
    if message.text == "Назад":
        return await cabinet_start(message, state, api)
    month = (await state.get_data()).get("months", {}).get(message.text)
    if not month:
        raise ApiError("Выбери месяц из списка.")
    tickets = await api.tickets(await authorized(state), "archive")
    selected = [t for t in tickets if t.date.startswith(month)]
    if not selected:
        await message.answer("В этом месяце поездок нет.")
    for ticket in sorted(selected, key=lambda t: (t.date, t.time)):
        markup = None
        if driver_phone(ticket):
            markup = inline([button("Показать номер", ShowPhone(ticket_id=ticket.id))])
        await message.answer(ticket_text(ticket, archive=True), reply_markup=markup)


async def archive_phone(
    query: CallbackQuery, callback_data: ShowPhone, state: FSMContext, api: Prosta
):
    tickets = await api.tickets(await authorized(state), "archive")
    ticket = next((t for t in tickets if t.id == callback_data.ticket_id and t.closed), None)
    phone = driver_phone(ticket) if ticket else ""
    await query.answer(phone or "Телефон водителя недоступен.", show_alert=True)


async def last_name(message: Message, state: FSMContext, api: Prosta):
    if message.text != "Отменить":
        name = message.text.strip()
        if not re.fullmatch(r"[А-Яа-яЁёІіЎў]+(?:[ -][А-Яа-яЁёІіЎў]+)*", name):
            raise ApiError("Введи фамилию кириллицей.")
        await api.update_last_name(await authorized(state), name)
        await message.answer("Фамилия изменена.")
    await cabinet_start(message, state, api)


async def cancel_ticket(
    query: CallbackQuery, callback_data: Cancel, state: FSMContext, api: Prosta, actions: Actions
):
    await query.answer()
    token = await authorized(state)
    if not await confirm(query, callback_data, "Отменить"):
        return
    mode, key = callback_data.mode, callback_data.ticket_id
    tickets = await api.tickets(token, mode)
    if not any(t.id == key for t in tickets):
        raise ApiError("Заявка больше недоступна. Обнови список в /account.")
    async with actions.once(query.from_user.id, f"cancel:{mode}:{key}"):
        await api.cancel(token, mode, key)
        await db.after_order(query.from_user.id, cancelled=key)
    await query.message.edit_text("Заявка отменена.")


def register_commands(router: Router):
    router.message.register(cabinet_start, Command("account"))
    router.message.register(cabinet_start, F.text == "Личный кабинет")
    router.message.register(logout, Command("logout"))
    router.message.register(logout, F.text == "Выход из профиля")


def register(router: Router):
    router.message.register(contact_sent, Cabinet.contact, F.contact)
    router.message.register(code_sent, Cabinet.code, F.text)
    router.message.register(menu, Cabinet.menu, F.text)
    router.message.register(archive, Cabinet.archive, F.text)
    router.message.register(last_name, Cabinet.last_name, F.text)
    router.callback_query.register(archive_phone, ShowPhone.filter())
    router.callback_query.register(cancel_ticket, Cancel.filter())

import re

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from ..messages.formatter import button, inline, keyboard, route, trip_buttons, trip_card
from ..utils import dbworker as db
from ..utils.actions import Actions, Choice
from ..utils.data_requests import ApiError, Journey, Prosta, RangeJourney, UncertainResult
from ..utils.date_strings import expired, generate_date_strings, parse_date_string
from .common import authorized, reset


class TripSearch(StatesGroup):
    direction = State()
    date = State()
    time = State()
    station = State()


async def start_trip_search(message: Message, state: FSMContext, api: Prosta):
    routes = await api.directions()
    if not routes:
        raise ApiError("Сейчас нет доступных маршрутов. Попробуй /find позже.")
    await reset(state)
    await state.update_data(routes=routes)
    await state.set_state(TripSearch.direction)
    await message.answer("Выбери интересующий маршрут.", reply_markup=keyboard(*routes))


async def ask_date(message, state):
    await state.set_state(TripSearch.date)
    await message.answer(
        "Выбери дату или введи её в формате ДД.ММ.ГГГГ. Можно отслеживать даты на 30 дней вперёд.",
        reply_markup=keyboard("сегодня", "завтра", *generate_date_strings(), "Назад"),
    )


async def direction_chosen(message: Message, state: FSMContext):
    routes = (await state.get_data()).get("routes", {})
    if message.text not in routes:
        raise ApiError("Выбери маршрут из списка или повтори поиск /find.")
    departure, destination = routes[message.text]
    await state.update_data(departure=departure, destination=destination)
    await ask_date(message, state)


async def date_chosen(message: Message, state: FSMContext, api: Prosta, actions: Actions):
    if message.text.lower() == "назад":
        return await start_trip_search(message, state, api)
    day = parse_date_string(message.text)
    if not day:
        raise ApiError("Проверь дату. Введи ДД.ММ.ГГГГ в пределах ближайших 30 дней.")
    data = await state.get_data()
    j = Journey(departure=data["departure"], destination=data["destination"], date=day)
    schedule = await api.schedule(day, j.departure, j.destination)
    if not schedule.trips:
        if expired(day) or day == parse_date_string("сегодня"):
            await message.answer("На сегодня рейсы не найдены. Выбери другую дату.")
            return
        ref = await actions.save(message.chat.id, j)
        await message.answer(
            "В выбранный день рейсы не найдены.",
            reply_markup=inline([button("Отслеживать дату", Choice(ref=ref, action="date"))]),
        )
        return
    times = {}
    for trip in schedule.upcoming():
        times[trip.time] = times.get(trip.time, 0) + trip.free_places
    if not times:
        await message.answer("Все рейсы уже отправились. Выбери другую дату.")
        return
    await state.update_data(date=day)
    await state.set_state(TripSearch.time)
    await message.answer(
        "Выбери время поездки.",
        reply_markup=keyboard(*(f"{t} (мест: {n})" for t, n in sorted(times.items())), "Назад"),
    )


async def time_chosen(message: Message, state: FSMContext, api: Prosta, actions: Actions):
    if message.text.lower() == "назад":
        return await ask_date(message, state)
    time = message.text.split(" ", 1)[0]
    if not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", time):
        raise ApiError("Выбери время или введи его в формате ЧЧ:ММ.")
    time = time.zfill(5)
    data = await state.get_data()
    day, a, b = data["date"], data["departure"], data["destination"]
    if expired(day, time):
        raise ApiError("Этот рейс уже отправился. Выбери другое время.")
    schedule = await api.schedule(day, a, b)
    trips = [t for t in schedule.trips if t.time == time]
    if not trips:
        raise ApiError("На это время рейсы не найдены. Выбери другое время.")
    for t in trips:
        j = Journey(departure=a, destination=b, date=day, time=time, trip_id=t.id)
        ref = await actions.save(message.chat.id, j)
        await message.answer(
            trip_card(j, t),
            reply_markup=trip_buttons(ref, t.free_places),
        )


async def choose_places(query, choice, journey, api):
    schedule = await api.schedule(journey.date, journey.departure, journey.destination)
    trip = next((t for t in schedule.trips if journey.matches(t)), None)
    if trip is None:
        raise ApiError("Рейс больше не найден. Повтори поиск /find.")
    if choice.action == "back":
        markup = trip_buttons(choice.ref, trip.free_places)
    else:
        options = (
            range(1, min(4, trip.free_places) + 1)
            if choice.action == "book"
            else range(trip.free_places + 1, 5)
        )
        if not options:
            raise ApiError("Количество мест изменилось. Повтори поиск /find.")
        markup = inline(
            [button(str(n), choice.model_copy(update={"places": n})) for n in options],
            [button("Отмена", Choice(ref=choice.ref, action="back"))],
        )
    await query.message.edit_reply_markup(reply_markup=markup)


async def choose(
    query: CallbackQuery, callback_data: Choice, state: FSMContext, api: Prosta, actions: Actions
):
    choice = callback_data
    await query.answer(
        "Укажи число мест."
        if not choice.places and choice.action in ("book", "follow", "reserve")
        else None
    )
    uid = query.from_user.id
    journey = await actions.load(uid, choice.ref)
    if isinstance(journey, RangeJourney):
        if choice.action != "follow" or expired(journey.date, journey.until):
            raise ApiError("Диапазон недоступен. Повтори поиск /find.")
        await db.clear_expired()
        await query.message.answer(await db.follow(uid, journey))
        return
    if expired(journey.date, journey.time) or (choice.action == "date") != (not journey.time):
        raise ApiError("Выбор устарел. Повтори поиск /find.")
    if choice.action == "date":
        await query.message.answer(await db.follow(uid, journey))
        return
    if choice.places == 0:
        return await choose_places(query, choice, journey, api)
    if not 1 <= choice.places <= 4:
        raise ApiError("Можно выбрать от одного до четырёх мест.")
    journey.places = choice.places
    if choice.action == "follow":
        await query.message.answer(await db.follow(uid, journey))
        return
    token = await authorized(state)
    if choice.action == "reserve":
        async with actions.once(uid, f"reserve:{choice.ref}"):
            await actions.create_order(api, uid, token, journey)
        await query.message.answer("Резервирование создано. Проверь заявку в /account.")
    elif choice.action == "book":
        schedule = await api.check_trip(journey)
        if not schedule.stations_1:
            raise ApiError("Список остановок пока недоступен. Повтори выбор рейса.")
        stations = {s.name: s.id for s in schedule.stations_1}
        await reset(state)
        await state.update_data(journey=journey.model_dump(), ref=choice.ref, stations=stations)
        await state.set_state(TripSearch.station)
        await query.message.answer(
            f"{route(journey)}\nМест — {journey.places}\n"
            "Выбери место посадки для подтверждения бронирования.",
            reply_markup=keyboard(*stations, "Отменить", width=1),
        )


async def station_chosen(message: Message, state: FSMContext, api: Prosta, actions: Actions):
    if message.text.lower() == "отменить":
        await reset(state)
        await message.answer(
            "Бронирование отменено.", reply_markup=keyboard("Поиск рейсов", "Личный кабинет")
        )
        return
    token = await authorized(state)
    data = await state.get_data()
    journey = Journey.model_validate(data["journey"])
    if expired(journey.date, journey.time):
        raise ApiError("Рейс уже отправился. Повтори поиск /find.")
    station_id = data["stations"].get(message.text)
    if station_id is None:
        raise ApiError("Выбери остановку из списка.")
    try:
        async with actions.once(message.chat.id, f"book:{data['ref']}"):
            await actions.create_order(api, message.chat.id, token, journey, station_id)
    except UncertainResult:
        await reset(state)
        raise
    await reset(state)
    await message.answer(
        "Бронирование создано. Проверь поездку в /account.",
        reply_markup=keyboard("Поиск рейсов", "Личный кабинет"),
    )


def register(router: Router):
    router.message.register(start_trip_search, Command("find"))
    router.message.register(start_trip_search, F.text == "Поиск рейсов")
    router.message.register(direction_chosen, TripSearch.direction, F.text)
    router.message.register(date_chosen, TripSearch.date, F.text)
    router.message.register(time_chosen, TripSearch.time, F.text)
    router.message.register(station_chosen, TripSearch.station, F.text)
    router.callback_query.register(choose, Choice.filter())

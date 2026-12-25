from datetime import date
from html import escape

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from ..utils.actions import Choice
from ..utils.data_requests import Journey, RangeJourney, Ticket, Trip


def keyboard(*labels: str, width=2):
    buttons = [KeyboardButton(text=label) for label in labels]
    return ReplyKeyboardMarkup(
        keyboard=[buttons[i : i + width] for i in range(0, len(buttons), width)],
        resize_keyboard=True,
    )


def button(text, data, *, style=None):
    return InlineKeyboardButton(text=text, callback_data=data.pack(), style=style)


def inline(*rows):
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def route(j: Journey):
    day = date.fromisoformat(j.date)
    times = f"{j.time}–{j.until}" if isinstance(j, RangeJourney) else j.time
    return f"<b>{escape(j.departure)} – {escape(j.destination)}</b>\n{day:%d.%m.%Y} {times}".strip()


def car_info(car):
    if not car:
        return "Автомобиль не назначен"
    return "Автомобиль — " + " ".join(
        escape(str(car[k])) for k in ("color", "mark", "model", "number") if car.get(k)
    )


def trip_card(journey: Journey, trip: Trip):
    return f"{route(journey)}\nСвободных мест — {trip.free_places}\n{car_info(trip.car)}"


def ticket_text(t: Ticket, *, archive=False):
    lines = [
        f"<b>{escape(t.city_1)} – {escape(t.city_2)}</b>",
        f"{date.fromisoformat(t.date):%d.%m.%Y} {escape(t.time)}",
    ]
    if t.status == 0:
        return "\n".join(lines + ["Поездка отменена."])
    if not t.closed and t.status == 1:
        lines.append("Ожидает подтверждения.")
    if t.price is not None:
        lines.append(f"Стоимость — {escape(str(t.price))} BYN")
    for label, station in (("Посадка", t.station_1), ("Высадка", t.station_2)):
        if station and station.get("name"):
            lines.append(f"{label} — {escape(str(station['name']))}")
    lines.append(car_info(t.car))
    if t.driver:
        driver = escape(str(t.driver.get("name") or ""))
        phone = "" if archive or t.closed else escape(str(t.driver.get("phone") or "")).lstrip("+")
        lines.append(f"Водитель — {driver}" + (f" +{phone}" if phone else ""))
    return "\n".join(lines)


def trip_buttons(ref, free):
    rows = []
    if free < 4:
        rows.append(
            [
                button(
                    "Отслеживать",
                    Choice(ref=ref, action="follow"),
                    style="primary" if not free else None,
                ),
                button("Резерв", Choice(ref=ref, action="reserve")),
            ]
        )
    if free:
        rows.append([button("Забронировать", Choice(ref=ref, action="book"))])
    return inline(*rows)


def notification(j: Journey, ref: str, webapp_url: str | None = None):
    rows = []
    if webapp_url:
        # Keep itinerary and credentials out of the URL. The API resolves this
        # short-lived reference only for the signed Telegram recipient.
        url = webapp_url.rstrip("/") + "/?trip=" + ref
        label = (
            "Открыть рейс" if j.time and not isinstance(j, RangeJourney) else "Открыть расписание"
        )
        rows.append([InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))])
    if isinstance(j, RangeJourney):
        times = ", ".join(j.available[:40])
        if len(j.available) > 40:
            times += f" и ещё {len(j.available) - 40}"
        rows.append(
            [button("Продолжить отслеживание", Choice(ref=ref, action="follow", places=j.places))]
        )
        return (
            f"Появились места\n{route(j)}\nНужно мест — {j.places}\nОтправления — {times}",
            inline(*rows),
        )
    if not j.time:
        return f"Открыто бронирование\n{route(j)}", inline(*rows) if rows else None
    rows.extend(
        [
            [button("Забронировать", Choice(ref=ref, action="book", places=j.places))],
            [button("Продолжить отслеживание", Choice(ref=ref, action="follow", places=j.places))],
        ]
    )
    return f"Появились места\n{route(j)}\nНужно мест — {j.places}", inline(*rows)

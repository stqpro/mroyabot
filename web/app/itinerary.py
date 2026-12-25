"""Calendar export for a confirmed booking. Never include passenger or driver data."""

import re
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from .utils.data_requests import Ticket
from .utils.date_strings import MINSK, now


def ticket_time(ticket: Ticket) -> str | None:
    if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", ticket.time):
        return None
    hour, minute, *_ = ticket.time.split(":")
    return f"{hour.zfill(2)}:{minute}"


def _text(value: str) -> str:
    value = value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
    return "\\n".join(value.splitlines())


def _fold(line: str) -> str:
    # RFC 5545 limits a content line to 75 octets, including continuation spaces.
    parts = []
    size = 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            parts.append("\r\n ")
            size = 1
        parts.append(char)
        size += width
    return "".join(parts)


def calendar_file(ticket: Ticket, departure: str, pickup: str) -> bytes:
    start = datetime.fromisoformat(f"{ticket.date}T{departure}").replace(tzinfo=MINSK)
    uid = uuid5(NAMESPACE_URL, f"https://prosta.by/tickets/{ticket.id}/{ticket.date}")
    # Tickets only guarantee the departure time. Do not invent an end time.
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//MroyaBot//Trips//RU",
        "BEGIN:VEVENT",
        f"UID:{uid}@mroyabot",
        f"DTSTAMP:{now().astimezone(UTC):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{start.astimezone(UTC):%Y%m%dT%H%M%SZ}",
        f"SUMMARY:{_text(ticket.city_1)} → {_text(ticket.city_2)}",
        f"LOCATION:{_text(pickup or ticket.city_1)}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return ("\r\n".join(map(_fold, lines)) + "\r\n").encode()

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

MINSK = ZoneInfo("Europe/Minsk")
WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
RELATIVE = ("сегодня", "завтра", "послезавтра")


def now() -> datetime:
    return datetime.now(MINSK)


def readable(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day.day} {MONTHS[day.month - 1]}"


def generate_date_strings(offset=2, length=13, today=None):
    today = today or now().date()
    return [readable(today + timedelta(days=i)) for i in range(offset, offset + length)]


def parse_date_string(date_string: str, today=None) -> str | None:
    today = today or now().date()
    text = date_string.strip().lower()
    if text in RELATIVE:
        return (today + timedelta(days=RELATIVE.index(text))).isoformat()
    # Enumerating calendar dates handles year boundaries and leap days without a dummy year.
    for offset in range(31):
        day = today + timedelta(days=offset)
        if text == readable(day):
            return day.isoformat()
    text = text.replace("/", ".").replace("-", ".")
    for candidate in (
        [f"{text}.{year}" for year in (today.year, today.year + 1)]
        if text.count(".") == 1
        else [text]
    ):
        try:
            fmt = "%d.%m.%y" if len(candidate.split(".")[-1]) == 2 else "%d.%m.%Y"
            day = datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
        if 0 <= (day - today).days <= 30:
            return day.isoformat()
    return None


def expired(day: str, time: str = "", at: datetime | None = None) -> bool:
    current = (at or now()).astimezone(MINSK)
    if not time:
        return day < current.date().isoformat()
    return f"{day} {time}" <= current.strftime("%Y-%m-%d %H:%M")

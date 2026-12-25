import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from aiogram.utils.token import TokenValidationError, validate_token


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class Intervals:
    seats: int = 1
    dates: int = 5
    delivery: int = 20
    requests_per_second: int = 4

    @classmethod
    def load(cls):
        def read(name, default, limit):
            raw = os.getenv(name, str(default))
            if not raw.isdecimal() or len(raw) > 5 or not 1 <= int(raw) <= limit:
                raise ConfigurationError(f"Задайте {name} от 1 до {limit}.")
            return int(raw)

        return cls(
            read("SEAT_CHECK_MINUTES", cls.seats, 1440),
            read("DATE_CHECK_MINUTES", cls.dates, 1440),
            read("DELIVERY_SECONDS", cls.delivery, 300),
            read("PROSTA_REQUESTS_PER_SECOND", cls.requests_per_second, 20),
        )


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    admin_id: int
    redis_url: str = field(repr=False)
    database_path: str
    proxy_token: bool
    webapp_url: str | None = None
    intervals: Intervals = Intervals()


def load_config() -> Config:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    admin = os.environ.get("TELEGRAM_ADMIN_ID", "").strip()
    proxy_token = os.environ.get("TELEGRAM_TOKEN_VIA_PROXY") == "1"
    if not token:
        raise ConfigurationError("Задайте TELEGRAM_BOT_TOKEN.")
    if not proxy_token:
        try:
            validate_token(token)
        except TokenValidationError:
            raise ConfigurationError("Проверьте TELEGRAM_BOT_TOKEN.") from None
    if not admin.isdecimal() or int(admin) < 1:
        raise ConfigurationError("Задайте числовой TELEGRAM_ADMIN_ID.")
    webapp_url = os.environ.get("WEBAPP_URL", "").strip() or None
    if webapp_url:
        if proxy_token:
            raise ConfigurationError("Для WebApp нужен настоящий токен Telegram.")
        try:
            url = urlsplit(webapp_url)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.path not in ("", "/")
                or url.query
                or url.fragment
                or any(c.isspace() for c in webapp_url)
                or url.port == 0
            ):
                raise ValueError
        except ValueError:
            raise ConfigurationError(
                "Задайте WEBAPP_URL в формате https://bot.example.com."
            ) from None
    return Config(
        token,
        int(admin),
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        os.environ.get("DATABASE_PATH", "data/bot.db"),
        proxy_token,
        webapp_url,
        Intervals.load(),
    )

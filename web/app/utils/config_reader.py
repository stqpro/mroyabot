import os
from dataclasses import dataclass, field

from aiogram.utils.token import TokenValidationError, validate_token


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    token: str = field(repr=False)
    admin_id: int
    redis_url: str = field(repr=False)
    database_path: str
    proxy_token: bool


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
    return Config(
        token,
        int(admin),
        os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        os.environ.get("DATABASE_PATH", "data/bot.db"),
        proxy_token,
    )

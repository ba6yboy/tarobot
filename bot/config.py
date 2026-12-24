"""Налаштування з .env."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
JAR_PREFIX = "https://send.monobank.ua/jar/"


class ConfigError(Exception):
    """Помилка в .env, яку має виправити власник бота."""


@dataclass(frozen=True)
class Config:
    token: str
    reader_id: int | None
    admin_id: int | None
    jar_url: str

    @property
    def staff_ids(self) -> tuple[int, ...]:
        ids = (self.reader_id, self.admin_id)
        return tuple(dict.fromkeys(i for i in ids if i is not None))

    @property
    def missing(self) -> list[str]:
        """Що ще треба заповнити, щоб бот почав приймати замовлення."""
        values = {
            "READER_ID": self.reader_id,
            "ADMIN_ID": self.admin_id,
            "JAR_URL": self.jar_url,
        }
        return [name for name, value in values.items() if not value]


def _read_id(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise ConfigError(f"{name} має бути числом. Дізнайся його командою /id у боті.")
    return int(raw)


def load_config() -> Config:
    load_dotenv(ROOT / ".env")
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise ConfigError("Не вказано BOT_TOKEN. Скопіюй .env.example у .env і встав токен.")
    jar_url = os.getenv("JAR_URL", "").strip().split("?")[0]
    if jar_url and not jar_url.startswith(JAR_PREFIX):
        raise ConfigError(f"JAR_URL має починатися з {JAR_PREFIX}")
    return Config(token, _read_id("READER_ID"), _read_id("ADMIN_ID"), jar_url)

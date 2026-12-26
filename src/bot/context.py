"""Те, що потрібно кожному обробнику: налаштування, Telegram, база, каталог."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .catalog import Catalog
from .db import Db

JAR_PREFIX = "https://send.monobank.ua/jar/"


class ConfigError(Exception):
    """Помилка у змінних, яку має виправити власник бота."""


class TelegramError(Exception):
    def __init__(self, code: int, description: str):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


@dataclass(frozen=True)
class Config:
    token: str
    reader_id: int | None
    admin_id: int | None
    jar_url: str
    payments: bool = True

    @property
    def staff_ids(self) -> tuple[int, ...]:
        ids = (self.reader_id, self.admin_id)
        return tuple(dict.fromkeys(i for i in ids if i is not None))

    def role(self, tg_id: int) -> str:
        """Позначка для списку клієнтів: адмін і таролог теж можуть замовляти."""
        roles = {"таролог": self.reader_id, "адмін": self.admin_id}
        names = [name for name, staff_id in roles.items() if staff_id == tg_id]
        return f" ({', '.join(names)})" if names else ""

    @property
    def missing(self) -> list[str]:
        """Що ще треба заповнити, щоб бот почав приймати замовлення."""
        values = {"READER_ID": self.reader_id, "ADMIN_ID": self.admin_id}
        if self.payments:
            values["JAR_URL"] = self.jar_url
        return [name for name, value in values.items() if not value]

    @property
    def webhook_secret(self) -> str:
        """Підпис, за яким бот відрізняє запити Telegram від чужих."""
        return hashlib.sha256(f"webhook:{self.token}".encode()).hexdigest()


def read_config(get: Callable[[str], str | None]) -> Config:
    values = {
        name: (get(name) or "").strip()
        for name in ("BOT_TOKEN", "READER_ID", "ADMIN_ID", "JAR_URL")
    }
    if not values["BOT_TOKEN"]:
        raise ConfigError("Не вказано BOT_TOKEN.")
    ids = []
    for name in ("READER_ID", "ADMIN_ID"):
        if values[name] and not values[name].isdigit():
            raise ConfigError(f"{name} має бути числом. Дізнайся його командою /id у боті.")
        ids.append(int(values[name]) if values[name] else None)
    jar_url = values["JAR_URL"].split("?")[0]
    if jar_url and not jar_url.startswith(JAR_PREFIX):
        raise ConfigError(f"JAR_URL має починатися з {JAR_PREFIX}")
    payments = (get("PAYMENTS") or "on").strip().lower()
    if payments not in ("on", "off"):
        raise ConfigError("PAYMENTS має бути on або off.")
    return Config(values["BOT_TOKEN"], *ids, jar_url, payments == "on")


# Надсилає JSON методу Telegram і повертає текст відповіді.
Transport = Callable[[str, str], Awaitable[str]]


class Telegram:
    def __init__(self, transport: Transport):
        self._transport = transport

    async def call(self, method: str, **params):
        body = json.dumps({k: v for k, v in params.items() if v is not None}, ensure_ascii=False)
        answer = json.loads(await self._transport(method, body))
        if not answer.get("ok"):
            raise TelegramError(answer.get("error_code", 0), answer.get("description", ""))
        return answer["result"]

    async def send(self, chat_id: int, text: str, markup: dict | None = None):
        return await self.call(
            "sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=markup
        )

    async def answer(self, call: dict, text: str | None = None, alert: bool = False) -> None:
        try:
            await self.call(
                "answerCallbackQuery",
                callback_query_id=call["id"],
                text=text,
                show_alert=alert or None,
            )
        except TelegramError as error:
            # Натискання застаріло: спливного вікна вже не буде, але дію виконуємо.
            if error.code != 400:
                raise


@dataclass(frozen=True)
class Context:
    config: Config
    tg: Telegram
    db: Db
    catalog: Catalog
    site: str  # адреса, з якої Telegram завантажує зображення карток
    user: dict

    @property
    def me(self) -> int:
        return self.user["tg_id"]

    @property
    def is_staff(self) -> bool:
        return self.me in self.config.staff_ids

    @property
    def is_reader(self) -> bool:
        return self.me == self.config.reader_id

    @property
    def state(self) -> dict:
        """Крок розмови: {"step": ..., дані}. Порожній, якщо розмова не триває."""
        return json.loads(self.user["state"] or "{}")

    async def set_state(self, step: str | None = None, **data) -> None:
        state = json.dumps({"step": step, **data}, ensure_ascii=False) if step else None
        self.user["state"] = state
        await self.db.set_state(self.user["id"], state)

    async def reply(self, text: str, markup: dict | None = None):
        return await self.tg.send(self.me, text, markup)

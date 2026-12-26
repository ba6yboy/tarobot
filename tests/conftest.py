"""Фальшивий Telegram і SQLite замість D1: логіка бота справжня, запити нікуди не йдуть."""

import json
import re
import sqlite3

import pytest

from bot.app import handle_update, setup
from bot.catalog_data import CATALOG
from bot.context import Config, Telegram
from bot.db import SCHEMA, Db

CLIENT, READER, ADMIN = 100, 200, 300
SITE = "https://bot.test"


def photo(file_id: str) -> list[dict]:
    return [{"file_id": file_id, "file_unique_id": file_id, "width": 1, "height": 1}]


def sqlite_db(legacy=False) -> Db:
    connection = sqlite3.connect(":memory:", isolation_level=None)
    if legacy:  # таблиця, яку створила версія бота без ніків
        connection.execute(re.sub(r"\n\s+nick TEXT[^\n]*", "", SCHEMA[0]))
    connection.row_factory = sqlite3.Row

    async def query(sql, args):
        return [dict(row) for row in connection.execute(sql, args).fetchall()]

    return Db(query)


class FakeTelegram:
    """Діє від імені користувачів і читає, що їм надіслав бот."""

    def __init__(self):
        self.calls, self.dead_chats = [], set()
        self.nicks = {CLIENT: "olena_k"}
        self.config = Config("1:TEST", READER, ADMIN, "https://send.monobank.ua/jar/TEST")
        self.catalog = CATALOG
        self.db = sqlite_db()
        self.api = Telegram(self._transport)
        self._n = 0

    async def _transport(self, method, body):
        params = json.loads(body)
        if params.get("chat_id") in self.dead_chats:
            error = {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked"}
            return json.dumps(error)
        if method == "getChat":
            chat = {"id": params["chat_id"], "type": "private"}
            if nick := self.nicks.get(params["chat_id"]):
                chat["username"] = nick
            return json.dumps({"ok": True, "result": chat})
        self.calls.append({"method": method, **params})
        result = {"message_id": 1000 + len(self.calls), "username": "test_bot"}
        if method == "copyMessages":
            result = [{"message_id": i} for i in params["message_ids"]]
        return json.dumps({"ok": True, "result": result})

    def _author(self, who):
        author = {"id": who, "first_name": "Секретне Ім'я"}
        return author | ({"username": self.nicks[who]} if who in self.nicks else {})

    def _message(self, who, **content):
        self._n += 1
        return {
            "message_id": self._n,
            "chat": {"id": who, "type": "private"},
            "from": self._author(who),
            **{k: v for k, v in content.items() if v is not None},
        }

    async def _handle(self, **update):
        await handle_update(update, self.config, self.api, self.db, self.catalog, SITE)

    async def setup(self):
        return await setup(self.config, self.api, self.db, SITE)

    async def send(self, who, text=None, **content):
        message = self._message(who, text=text, **content)
        await self._handle(message=message)
        return message["message_id"]

    async def press(self, who, data):
        """Натискає кнопку на останньому повідомленні, де вона є."""
        shown = next((m for m in reversed(self.to(who)) if data in self.buttons(m)), None)
        assert shown, f"Кнопки {data} немає в жодному повідомленні для {who}"
        await self.forge(who, data, reply_markup=shown["reply_markup"])

    async def forge(self, who, data, **content):
        """Надсилає натискання, навіть якщо такої кнопки користувачу не показували."""
        message = self._message(who, text="x", **content)
        call = {"id": "1", "from": message["from"], "message": message, "data": data}
        await self._handle(callback_query=call)

    def to(self, who):
        return [c for c in self.calls if c.get("chat_id") == who]

    @staticmethod
    def buttons(call) -> list[str]:
        rows = (call.get("reply_markup") or {}).get("inline_keyboard", [])
        return [b.get("callback_data") or b["url"] for row in rows for b in row]

    def texts(self, who) -> str:
        sources = [s for c in self.to(who) for s in (c, c.get("media", {}))]
        return "\n".join(s[k] for s in sources for k in ("text", "caption") if s.get(k))

    def clear(self):
        self.calls.clear()


@pytest.fixture(scope="session")
def catalog():
    return CATALOG


@pytest.fixture
async def tg():
    fake = FakeTelegram()
    await fake.db.create_schema()
    return fake

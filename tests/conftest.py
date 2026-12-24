"""Фальшивий Telegram: справжній диспетчер бота, але запити нікуди не йдуть."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import CopyMessage, CopyMessages, EditMessageMedia, SendMessage, SendPhoto
from aiogram.types import CallbackQuery, Chat, Message, MessageId, PhotoSize, Update, User

from bot import client
from bot.app import build_dispatcher
from bot.catalog import load_catalog
from bot.config import Config
from bot.db import Db

CLIENT, READER, ADMIN = 100, 200, 300
ROOT = Path(__file__).resolve().parent.parent


def photo(file_id: str) -> list[PhotoSize]:
    return [PhotoSize(file_id=file_id, file_unique_id=file_id, width=1, height=1)]


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.dead_chats = set()
        self.next_id = 1000

    async def make_request(self, bot, method, timeout=None):
        if getattr(method, "chat_id", None) in self.dead_chats:
            raise TelegramForbiddenError(method, "Forbidden: bot was blocked by the user")
        self.calls.append(method)
        self.next_id += 1
        if isinstance(method, CopyMessages):
            return [MessageId(message_id=i) for i in method.message_ids]
        if isinstance(method, CopyMessage):
            return MessageId(message_id=self.next_id)
        if isinstance(method, SendMessage | SendPhoto | EditMessageMedia):
            has_photo = not isinstance(method, SendMessage)
            return Message(
                message_id=self.next_id,
                date=datetime.now(UTC),
                chat=Chat(id=method.chat_id, type="private"),
                text=None if has_photo else method.text,
                photo=photo(f"card{self.next_id}") if has_photo else None,
            )
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def close(self):
        pass


class Telegram:
    """Діє від імені користувачів і читає, що їм надіслав бот."""

    def __init__(self, dp, bot, session, db):
        self.dp, self.bot, self.session, self.db = dp, bot, session, db
        self._n = 0

    def _message(self, who, **content):
        self._n += 1
        return Message(
            message_id=self._n,
            date=datetime.now(UTC),
            chat=Chat(id=who, type="private"),
            from_user=User(id=who, is_bot=False, first_name="Секретне Ім'я", username="secret"),
            **content,
        )

    async def send(self, who, text=None, **content):
        message = self._message(who, text=text, **content)
        await self.dp.feed_update(self.bot, Update(update_id=self._n, message=message))
        return message.message_id

    async def press(self, who, data):
        """Натискає кнопку на останньому повідомленні, де вона є."""
        shown = next(
            (m for m in reversed(self.to(who)) if data in self.buttons(m)),
            None,
        )
        assert shown, f"Кнопки {data} немає в жодному повідомленні для {who}"
        message = self._message(who, text="x", reply_markup=shown.reply_markup)
        call = CallbackQuery(
            id="1", from_user=message.from_user, chat_instance="1", message=message, data=data
        )
        await self.dp.feed_update(self.bot, Update(update_id=self._n, callback_query=call))

    async def forge(self, who, data):
        """Надсилає callback, якого користувачу не показували."""
        message = self._message(who, text="x")
        call = CallbackQuery(
            id="1", from_user=message.from_user, chat_instance="1", message=message, data=data
        )
        await self.dp.feed_update(self.bot, Update(update_id=self._n, callback_query=call))

    def to(self, who):
        return [c for c in self.session.calls if getattr(c, "chat_id", None) == who]

    @staticmethod
    def buttons(method) -> list[str]:
        rows = getattr(getattr(method, "reply_markup", None), "inline_keyboard", None) or []
        return [b.callback_data or b.url for row in rows for b in row]

    def texts(self, who) -> str:
        parts = []
        for call in self.to(who):
            media = getattr(call, "media", None)
            for source in (call, media):
                parts += [getattr(source, "text", None), getattr(source, "caption", None)]
        return "\n".join(p for p in parts if p)

    def clear(self):
        self.session.calls.clear()


@pytest.fixture(scope="session")
def catalog():
    return load_catalog(ROOT / "data" / "pricelist.xlsx")


@pytest.fixture(scope="session")
def config():
    return Config("1:TEST", READER, ADMIN, "https://send.monobank.ua/jar/TEST")


@pytest.fixture(scope="session")
def dispatcher(config, catalog):
    return build_dispatcher(config, catalog, None)


@pytest.fixture
async def tg(dispatcher, catalog):
    db = Db(":memory:")
    dispatcher.workflow_data.update(db=db, catalog=catalog, images=client.CardImages())
    dispatcher.fsm.storage.storage.clear()
    session = FakeSession()
    bot = Bot("1:TEST", session=session, default=DefaultBotProperties(parse_mode="HTML"))
    yield Telegram(dispatcher, bot, session, db)
    db.close()

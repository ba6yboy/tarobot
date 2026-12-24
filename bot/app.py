"""Збирання бота з частин."""

from aiogram import Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.types import Message

from . import client, staff
from .access import UserMiddleware
from .catalog import Catalog
from .config import Config
from .db import Db


async def show_id(message: Message):
    await message.answer(f"Твій Telegram ID: <code>{message.from_user.id}</code>")


async def not_ready(message: Message):
    await message.answer("Бот ще налаштовується. Команда /id покаже твій Telegram ID.")


def build_dispatcher(config: Config, catalog: Catalog, db: Db) -> Dispatcher:
    dp = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
        config=config,
        catalog=catalog,
        db=db,
        images=client.CardImages(),
    )
    dp.message.filter(F.chat.type == "private")
    common = Router(name="common")
    common.message.register(show_id, Command("id"))
    dp.include_router(common)
    if config.missing:
        common.message.register(not_ready)
        return dp
    dp.message.outer_middleware(UserMiddleware())
    dp.callback_query.outer_middleware(UserMiddleware())
    dp.include_routers(staff.router, client.router)
    return dp

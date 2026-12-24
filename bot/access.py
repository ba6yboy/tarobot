"""Хто пише боту: клієнт, таролог, адміністратор чи заблокований користувач."""

from aiogram import BaseMiddleware
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message, TelegramObject

from .config import Config

BLOCKED_TEXT = "Доступ до бота обмежено."


class UserMiddleware(BaseMiddleware):
    """Записує кожного користувача в базу та зупиняє заблокованих."""

    async def __call__(self, handler, event: TelegramObject, data: dict):
        db, config = data["db"], data["config"]
        user = db.ensure_user(event.from_user.id)
        if user["blocked"] and event.from_user.id not in config.staff_ids:
            if isinstance(event, CallbackQuery):
                await event.answer(BLOCKED_TEXT, show_alert=True)
            elif isinstance(event, Message) and event.text == "/start":
                await event.answer(BLOCKED_TEXT)
            return None
        data["user"] = user
        return await handler(event, data)


class IsStaff(Filter):
    async def __call__(self, event: Message | CallbackQuery, config: Config) -> bool:
        return event.from_user.id in config.staff_ids


class IsReader(Filter):
    async def __call__(self, event: Message | CallbackQuery, config: Config) -> bool:
        return event.from_user.id == config.reader_id

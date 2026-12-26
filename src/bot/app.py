"""Обробка одного оновлення від Telegram та початкове налаштування."""

from . import client, staff
from .catalog import Catalog
from .context import Config, Context, Telegram, TelegramError
from .db import Db

BLOCKED_TEXT = "Доступ до бота обмежено."


async def handle_update(
    update: dict, config: Config, tg: Telegram, db: Db, catalog: Catalog, site: str
) -> None:
    call = update.get("callback_query")
    message = call.get("message") if call else update.get("message")
    if not message or message["chat"]["type"] != "private":
        return
    author = (call or message)["from"]
    sender = author["id"]
    text = None if call else message.get("text")

    if text == "/id":
        await tg.send(sender, f"Твій Telegram ID: <code>{sender}</code>")
        return
    if config.missing:
        if not call:
            await tg.send(sender, "Бот ще налаштовується. Команда /id покаже твій Telegram ID.")
        return

    user = await db.ensure_user(sender, author.get("username", ""))
    ctx = Context(config, tg, db, catalog, site, user)
    if ctx.user["blocked"] and not ctx.is_staff:
        if call:
            await tg.answer(call, BLOCKED_TEXT, alert=True)
        elif text == "/start":
            await ctx.reply(BLOCKED_TEXT)
    elif call:
        if not (ctx.is_staff and await staff.on_button(ctx, call)):
            await client.on_button(ctx, call)
    elif not (ctx.is_staff and await staff.on_message(ctx, message)):
        await client.on_message(ctx, message)


async def setup(config: Config, tg: Telegram, db: Db, site: str) -> str:
    """Створює таблиці й підключає вебхук. Повторний запуск нічого не псує."""
    await db.create_schema()
    try:
        me = await tg.call("getMe")
        await tg.call(
            "setWebhook",
            url=f"{site}/webhook",
            secret_token=config.webhook_secret,
            allowed_updates=["message", "callback_query"],
            # Оновлення приходять по одному, тож кроки розмови не переплутаються.
            max_connections=1,
        )
        await tg.call(
            "setMyCommands", commands=[{"command": "start", "description": "Головне меню"}]
        )
    except TelegramError as error:
        return f"Telegram відмовив: {error}. Перевір BOT_TOKEN."
    text = f"Бота @{me['username']} підключено."
    if config.missing:
        return (
            f"{text} Ще треба заповнити: {', '.join(config.missing)}. ID покаже команда /id у боті."
        )
    return f"{text} Усе готово, напиши йому /start."

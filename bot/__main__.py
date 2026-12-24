"""Запуск: python -m bot"""

import asyncio
import logging
import sys

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import BotCommand

from .app import build_dispatcher
from .catalog import CatalogError, load_catalog
from .config import ROOT, ConfigError, load_config
from .db import Db


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config()
    catalog = load_catalog(ROOT / "data" / "pricelist.xlsx")
    db = Db(ROOT / "data" / "bot.db")
    if config.missing:
        logging.warning(
            "У .env не заповнено %s. Поки що працює лише команда /id.", ", ".join(config.missing)
        )
    dp = build_dispatcher(config, catalog, db)
    try:
        async with Bot(config.token, default=DefaultBotProperties(parse_mode="HTML")) as bot:
            await bot.set_my_commands([BotCommand(command="start", description="Головне меню")])
            await dp.start_polling(bot)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (ConfigError, CatalogError) as error:
        sys.exit(f"Помилка налаштування: {error}")

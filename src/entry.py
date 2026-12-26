"""Точка входу Cloudflare Worker."""

import hmac
import json
import traceback
from urllib.parse import urlsplit

from pyodide.ffi import jsnull
from workers import Response, WorkerEntrypoint, fetch

from bot.app import handle_update, setup
from bot.catalog_data import CATALOG
from bot.context import ConfigError, Telegram, read_config
from bot.db import Db

TELEGRAM_API = "https://api.telegram.org"


def telegram(token: str, api: str) -> Telegram:
    async def transport(method: str, body: str) -> str:
        response = await fetch(
            f"{api}/bot{token}/{method}",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=body,
        )
        return await response.text()

    return Telegram(transport)


def database(binding) -> Db:
    async def query(sql: str, args: list) -> list[dict]:
        statement = binding.prepare(sql)
        if args:
            statement = statement.bind(*args)
        rows = (await statement.all()).results.to_py()
        # NULL з бази приходить як jsnull, а решта коду чекає None.
        return [{k: None if v is jsnull else v for k, v in row.items()} for row in rows]

    return Db(query)


def reply(text: str, status: int = 200) -> Response:
    return Response(text, status=status, headers={"Content-Type": "text/plain; charset=utf-8"})


class Default(WorkerEntrypoint):
    def setting(self, name: str) -> str | None:
        value = getattr(self.env, name, None)
        return None if value is None else str(value)

    async def fetch(self, request):
        url = urlsplit(str(request.url))
        if url.path not in ("/setup", "/webhook"):
            return reply("Not found", 404)
        try:
            config = read_config(self.setting)
        except ConfigError as error:
            return reply(f"Помилка налаштування: {error}", 500)
        site = f"{url.scheme}://{url.netloc}"
        tg = telegram(config.token, self.setting("TELEGRAM_API") or TELEGRAM_API)
        db = database(self.env.DB)
        if url.path == "/setup":
            return reply(await setup(config, tg, db, site))

        secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
        if not hmac.compare_digest(str(secret).encode(), config.webhook_secret.encode()):
            return reply("Forbidden", 403)
        try:
            await handle_update(json.loads(await request.text()), config, tg, db, CATALOG, site)
        except Exception:
            # Відповідаємо 200, інакше Telegram повторюватиме те саме оновлення.
            traceback.print_exc()
        return reply("ok")

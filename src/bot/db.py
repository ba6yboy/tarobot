"""База клієнтів і замовлень (Cloudflare D1, діалект SQLite)."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from .catalog import Reading

AWAITING, CLAIMED, PAID, DONE = "awaiting_payment", "payment_claimed", "paid", "done"

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tg_id INTEGER NOT NULL UNIQUE,
        nick TEXT,  -- NULL: ще не знаємо, порожній: у клієнта немає ніка
        full_name TEXT,
        birth_date TEXT,
        photo_id TEXT,
        photo_at TEXT,
        blocked INTEGER NOT NULL DEFAULT 0,
        state TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        title TEXT NOT NULL,
        express INTEGER NOT NULL,
        term TEXT NOT NULL,
        price_uah INTEGER NOT NULL,
        price_eur INTEGER,
        full_name TEXT NOT NULL,
        birth_date TEXT NOT NULL,
        photo_id TEXT,
        question TEXT,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        paid_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id)",
    "CREATE INDEX IF NOT EXISTS orders_status ON orders(status)",
)

# Виконує SQL із параметрами й повертає рядки. None у параметрах не передаємо: див. Db._run.
Query = Callable[[str, list], Awaitable[list[dict]]]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Db:
    def __init__(self, query: Query):
        self._query = query

    async def _run(self, sql: str, *args) -> list[dict]:
        # У Workers Python-значення None стає undefined, якого D1 не приймає,
        # тому NULL вписуємо просто в текст запиту.
        parts = sql.split("?")
        text = parts[0]
        for value, tail in zip(args, parts[1:], strict=True):
            text += ("NULL" if value is None else "?") + tail
        return await self._query(text, [a for a in args if a is not None])

    async def _one(self, sql: str, *args) -> dict | None:
        rows = await self._run(sql, *args)
        return rows[0] if rows else None

    async def create_schema(self) -> None:
        for statement in SCHEMA:
            await self._run(statement)

    # --- клієнти ---

    async def ensure_user(self, tg_id: int, nick: str) -> dict:
        user = await self._find_or_create(tg_id)
        if "nick" not in user:
            # База створена до появи ніків: додаємо колонку один раз.
            await self._run("ALTER TABLE users ADD COLUMN nick TEXT")
        if user.get("nick") != nick:
            await self.save_nick(user["id"], nick)
        return user | {"nick": nick}

    async def save_nick(self, user_id: int, nick: str) -> None:
        await self._run("UPDATE users SET nick = ? WHERE id = ?", nick, user_id)

    async def _find_or_create(self, tg_id: int) -> dict:
        return await self._one("SELECT * FROM users WHERE tg_id = ?", tg_id) or await self._one(
            "INSERT INTO users (tg_id, created_at) VALUES (?, ?) "
            "ON CONFLICT (tg_id) DO UPDATE SET tg_id = excluded.tg_id RETURNING *",
            tg_id,
            now(),
        )

    async def user(self, user_id: int) -> dict | None:
        return await self._one("SELECT * FROM users WHERE id = ?", user_id)

    async def set_state(self, user_id: int, state: str | None) -> None:
        await self._run("UPDATE users SET state = ? WHERE id = ?", state, user_id)

    async def save_profile(
        self, user_id: int, full_name: str, birth_date: str, photo_id: str | None
    ) -> None:
        await self._run(
            "UPDATE users SET full_name = ?, birth_date = ?, photo_id = ?, photo_at = ? "
            "WHERE id = ?",
            full_name,
            birth_date,
            photo_id,
            now() if photo_id else None,
            user_id,
        )

    async def set_blocked(self, user_id: int, blocked: bool) -> dict:
        return await self._one(
            "UPDATE users SET blocked = ? WHERE id = ? RETURNING *", int(blocked), user_id
        )

    async def clients(self, limit: int, offset: int) -> list[dict]:
        """Клієнт — це той, хто оформив хоча б одне замовлення."""
        return await self._run(
            "SELECT * FROM users WHERE id IN (SELECT user_id FROM orders) "
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            limit,
            offset,
        )

    # --- замовлення ---

    async def create_order(
        self, user: dict, reading: Reading, express: bool, question: str | None, payments: bool
    ) -> dict:
        """Без оплати замовлення має ціну 0 і одразу йде в роботу."""
        price = reading.express if express else reading.price
        created = now()
        return await self._one(
            "INSERT INTO orders (user_id, title, express, term, price_uah, price_eur, full_name, "
            "birth_date, photo_id, question, status, created_at, paid_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *",
            user["id"],
            reading.title,
            int(express),
            "до 3 годин" if express else reading.term,
            price.uah if payments else 0,
            price.eur if payments else None,
            user["full_name"],
            user["birth_date"],
            user["photo_id"],
            question,
            AWAITING if payments else PAID,
            created,
            None if payments else created,
        )

    async def order(self, order_id: int) -> dict | None:
        return await self._one("SELECT * FROM orders WHERE id = ?", order_id)

    async def move_order(self, order_id: int, old: str, new: str) -> dict | None:
        """Змінює статус, лише якщо він досі `old`. Захищає від подвійних натискань."""
        return await self._one(
            "UPDATE orders SET status = ?, paid_at = CASE WHEN ? = 'paid' THEN ? ELSE paid_at END "
            "WHERE id = ? AND status = ? RETURNING *",
            new,
            new,
            now(),
            order_id,
            old,
        )

    async def active_orders(self, limit: int) -> list[dict]:
        return await self._run(
            "SELECT * FROM orders WHERE status IN (?, ?) ORDER BY id LIMIT ?", CLAIMED, PAID, limit
        )

    async def count_orders(self, user_id: int) -> int:
        row = await self._one("SELECT count(*) AS n FROM orders WHERE user_id = ?", user_id)
        return row["n"]

"""База клієнтів і замовлень (SQLite)."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

AWAITING, CLAIMED, PAID, DONE = "awaiting_payment", "payment_claimed", "paid", "done"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL UNIQUE,
    full_name TEXT,
    birth_date TEXT,
    photo_id TEXT,
    photo_at TEXT,
    blocked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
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
);
CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Db:
    def __init__(self, path: Path | str):
        self._con = sqlite3.connect(path, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")
        self._con.executescript(SCHEMA)

    def close(self) -> None:
        self._con.close()

    def _one(self, sql: str, *args) -> sqlite3.Row | None:
        return self._con.execute(sql, args).fetchone()

    # --- клієнти ---

    def ensure_user(self, tg_id: int) -> sqlite3.Row:
        self._con.execute(
            "INSERT INTO users (tg_id, created_at) VALUES (?, ?) ON CONFLICT (tg_id) DO NOTHING",
            (tg_id, now()),
        )
        return self._one("SELECT * FROM users WHERE tg_id = ?", tg_id)

    def user(self, user_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM users WHERE id = ?", user_id)

    def save_profile(
        self, user_id: int, full_name: str, birth_date: str, photo_id: str | None
    ) -> None:
        self._con.execute(
            "UPDATE users SET full_name = ?, birth_date = ?, photo_id = ?, photo_at = ? "
            "WHERE id = ?",
            (full_name, birth_date, photo_id, now() if photo_id else None, user_id),
        )

    def set_blocked(self, user_id: int, blocked: bool) -> None:
        self._con.execute("UPDATE users SET blocked = ? WHERE id = ?", (blocked, user_id))

    def clients(self, exclude: tuple[int, ...], limit: int, offset: int) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(exclude))
        return self._con.execute(
            f"SELECT * FROM users WHERE tg_id NOT IN ({marks}) ORDER BY id DESC LIMIT ? OFFSET ?",
            (*exclude, limit, offset),
        ).fetchall()

    # --- замовлення ---

    def create_order(self, user: sqlite3.Row, reading, express: bool, question: str | None) -> int:
        price = reading.express if express else reading.price
        return self._con.execute(
            "INSERT INTO orders (user_id, title, express, term, price_uah, price_eur, full_name, "
            "birth_date, photo_id, question, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user["id"],
                reading.title,
                express,
                "до 3 годин" if express else reading.term,
                price.uah,
                price.eur,
                user["full_name"],
                user["birth_date"],
                user["photo_id"],
                question,
                AWAITING,
                now(),
            ),
        ).lastrowid

    def order(self, order_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM orders WHERE id = ?", order_id)

    def move_order(self, order_id: int, old: str, new: str) -> bool:
        """Змінює статус, лише якщо він досі `old`. Захищає від подвійних натискань."""
        cur = self._con.execute(
            "UPDATE orders SET status = ?, paid_at = CASE WHEN ? = 'paid' THEN ? ELSE paid_at END "
            "WHERE id = ? AND status = ?",
            (new, new, now(), order_id, old),
        )
        return cur.rowcount == 1

    def active_orders(self) -> list[sqlite3.Row]:
        return self._con.execute(
            "SELECT * FROM orders WHERE status IN (?, ?) ORDER BY id", (CLAIMED, PAID)
        ).fetchall()

    def count_orders(self, user_id: int) -> int:
        return self._one("SELECT count(*) FROM orders WHERE user_id = ?", user_id)[0]

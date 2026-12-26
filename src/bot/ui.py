"""Клавіатури та оформлення повідомлень."""

from datetime import UTC, datetime, timedelta
from html import escape
from urllib.parse import urlencode

from .catalog import Catalog, Reading
from .db import CLAIMED

STAFF_ORDERS = "📋 Замовлення"
STAFF_CLIENTS = "👥 Клієнти"


def q(text: str) -> str:
    return escape(text, quote=False)


def btn(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def inline(*rows: list[dict]) -> dict:
    return {"inline_keyboard": list(rows)}


# --- клієнт ---


def main_menu(catalog: Catalog, staff: bool, payments: bool) -> dict:
    price, how, readings, ask = ({"text": t} for t in catalog.menu_labels)
    rows = [[readings, price] if payments else [readings], [how], [ask]]
    if staff:
        rows.append([{"text": STAFF_ORDERS}, {"text": STAFF_CLIENTS}])
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


def readings_list(catalog: Catalog, payments: bool) -> str:
    items = [
        f"<b>{r.no}. {q(r.title)}</b>{f' · {r.price}' if payments else ''}\n{q(r.about)}"
        for r in catalog.readings
    ]
    return q(catalog.list.shown(payments)) + "\n\n" + "\n\n".join(items)


def card_caption(r: Reading, payments: bool) -> str:
    points = "\n".join(f"✦ {q(point)}" for point in r.questions)
    text = f"<b>{q(r.title)}</b>\n<i>{q(r.about)}</i>\n\n{points}\n\n"
    text += f"💰 {r.price} · ⏳ {q(r.term)}" if payments else f"⏳ {q(r.term)}"
    if payments and r.express:
        text += f"\n⚡ Експрес до 3 годин: {r.express}"
    return text


def card_keyboard(catalog: Catalog, no: int) -> dict:
    numbers = [r.no for r in catalog.readings]
    i = numbers.index(no)
    return inline(
        [
            btn("◀️", f"card:{numbers[i - 1]}"),
            btn(f"{i + 1} з {len(numbers)}", "noop"),
            btn("▶️", f"card:{numbers[(i + 1) % len(numbers)]}"),
        ],
        [btn("✨ Замовити цей розклад", f"order:{no}")],
    )


CANCEL = btn("✖️ Скасувати", "cancel")


def payment_text(order) -> str:
    return (
        f"🧾 <b>Замовлення №{order['id']}</b>\n"
        f"{q(order['title'])}{' ⚡ експрес' if order['express'] else ''}\n"
        f"Термін: {q(order['term'])} після підтвердження оплати\n\n"
        f"До сплати: <b>{order['price_uah']} грн</b>"
        + (f" (≈ {order['price_eur']} €)" if order["price_eur"] else "")
        + f"\nКоментар до платежу: <code>{payment_code(order['id'])}</code>\n\n"
        "Кнопка нижче відкриє банку Monobank. Перевір, що сума й коментар саме такі: "
        "за коментарем ми знайдемо твою оплату. Після переказу повернись сюди й натисни "
        "«Оплату надіслано»."
    )


def payment_code(order_id: int) -> str:
    return f"TARO-{order_id}"


def payment_keyboard(jar_url: str, order) -> dict:
    query = urlencode({"a": order["price_uah"], "t": payment_code(order["id"])})
    return inline(
        [{"text": "💳 Оплатити на банку", "url": f"{jar_url}?{query}"}],
        [btn("✅ Оплату надіслано", f"claim:{order['id']}")],
    )


# --- таролог та адміністратор ---


def block_button(user) -> dict:
    if user["blocked"]:
        return btn("✅ Розблокувати користувача", f"block:{user['id']}:0")
    return btn("🚫 Заблокувати користувача", f"block:{user['id']}:1")


def with_block_state(markup: dict, user) -> dict:
    """Та сама клавіатура з оновленою кнопкою блокування."""
    return inline(
        *(
            [
                block_button(user) if b.get("callback_data", "").startswith("block:") else b
                for b in row
            ]
            for row in markup["inline_keyboard"]
        )
    )


def time_left(order) -> str:
    allowed = timedelta(hours=3 if order["express"] else 24)
    left = datetime.fromisoformat(order["paid_at"]) + allowed - datetime.now(UTC)
    minutes = round(abs(left).total_seconds() / 60)
    text = f"{minutes // 60} год {minutes % 60} хв"
    return f"⏳ На відповідь лишилось {text}" if left > timedelta() else f"⚠️ Прострочено на {text}"


def tag(*notes: str) -> str:
    """Примітки в дужках після номера клієнта."""
    shown = ", ".join(note for note in notes if note)
    return f" ({shown})" if shown else ""


def order_summary(order, nick: str = "") -> str:
    """Дані замовлення без особистої інформації."""
    lines = [
        f"<b>Замовлення №{order['id']}</b> · клієнт №{order['user_id']}{q(tag(nick))}",
        f"🃏 {q(order['title'])}{' ⚡ експрес' if order['express'] else ''}",
    ]
    if order["price_uah"]:
        code = payment_code(order["id"])
        lines.append(f"💰 {order['price_uah']} грн · коментар <code>{code}</code>")
    if order["paid_at"]:
        lines.append(time_left(order))
    return "\n".join(lines)


def order_details(order, nick: str = "") -> str:
    """Повна картка для таролога."""
    return (
        order_summary(order, nick)
        + f"\n\n👤 {q(order['full_name'])}\n🎂 {order['birth_date']}"
        + f"\n📷 {'фото нижче' if order['photo_id'] else 'без фото'}"
        + (f"\n\n💬 {q(order['question'])}" if order["question"] else "")
    )


def order_keyboard(order, user, is_reader: bool) -> dict:
    rows = []
    if order["status"] == CLAIMED:
        rows.append(
            [
                btn("✅ Оплата є", f"pay:{order['id']}:ok"),
                btn("❌ Оплати немає", f"pay:{order['id']}:no"),
            ]
        )
    elif is_reader:
        rows.append([btn("✍️ Надіслати розклад", f"reply:order:{order['id']}")])
    rows.append([block_button(user)])
    return inline(*rows)


def question_keyboard(user) -> dict:
    return inline([btn("✍️ Відповісти", f"reply:user:{user['id']}")], [block_button(user)])


def clients_keyboard(rows, tags: list[str], page: int, has_more: bool) -> dict:
    keys = [
        [
            btn(
                f"{'🚫 ' if u['blocked'] else ''}Клієнт №{u['id']}{note}",
                f"client:{u['id']}",
            )
        ]
        for u, note in zip(rows, tags, strict=True)
    ]
    nav = []
    if page > 0:
        nav.append(btn("◀️", f"clients:{page - 1}"))
    if has_more:
        nav.append(btn("▶️", f"clients:{page + 1}"))
    return inline(*keys, *([nav] if nav else []))


DRAFT_KEYBOARD = inline(
    [btn("📨 Надіслати клієнту", "draft:send")], [btn("✖️ Скасувати", "draft:no")]
)

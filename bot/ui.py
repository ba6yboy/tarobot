"""Клавіатури та оформлення повідомлень."""

from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.text_decorations import html_decoration

from .catalog import Catalog, Reading
from .db import CLAIMED

KYIV = ZoneInfo("Europe/Kyiv")
STAFF_ORDERS = "📋 Замовлення"
STAFF_CLIENTS = "👥 Клієнти"

q = html_decoration.quote


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def inline(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


# --- клієнт ---


def main_menu(catalog: Catalog, staff: bool) -> ReplyKeyboardMarkup:
    price, how, readings, ask = (KeyboardButton(text=t) for t in catalog.menu_labels)
    rows = [[readings, price], [how], [ask]]
    if staff:
        rows.append([KeyboardButton(text=STAFF_ORDERS), KeyboardButton(text=STAFF_CLIENTS)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


def readings_list(catalog: Catalog) -> str:
    items = [f"<b>{r.no}. {q(r.title)}</b> · {r.price}\n{q(r.about)}" for r in catalog.readings]
    return q(catalog.list.text) + "\n\n" + "\n\n".join(items)


def card_caption(r: Reading) -> str:
    points = "\n".join(f"✦ {q(point)}" for point in r.questions)
    text = f"<b>{q(r.title)}</b>\n<i>{q(r.about)}</i>\n\n{points}\n\n💰 {r.price} · ⏳ {q(r.term)}"
    if r.express:
        text += f"\n⚡ Експрес до 3 годин: {r.express}"
    return text


def card_keyboard(catalog: Catalog, no: int) -> InlineKeyboardMarkup:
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


def payment_keyboard(jar_url: str, order) -> InlineKeyboardMarkup:
    query = urlencode({"a": order["price_uah"], "t": payment_code(order["id"])})
    return inline(
        [InlineKeyboardButton(text="💳 Оплатити на банку", url=f"{jar_url}?{query}")],
        [btn("✅ Оплату надіслано", f"claim:{order['id']}")],
    )


# --- таролог та адміністратор ---


def block_button(user) -> InlineKeyboardButton:
    if user["blocked"]:
        return btn("✅ Розблокувати користувача", f"block:{user['id']}:0")
    return btn("🚫 Заблокувати користувача", f"block:{user['id']}:1")


def with_block_state(markup: InlineKeyboardMarkup, user) -> InlineKeyboardMarkup:
    """Та сама клавіатура з оновленою кнопкою блокування."""
    return inline(
        *(
            [block_button(user) if (b.callback_data or "").startswith("block:") else b for b in row]
            for row in markup.inline_keyboard
        )
    )


def order_summary(order) -> str:
    """Дані замовлення без особистої інформації."""
    lines = [
        f"<b>Замовлення №{order['id']}</b> · клієнт №{order['user_id']}",
        f"🃏 {q(order['title'])}{' ⚡ експрес' if order['express'] else ''}",
        f"💰 {order['price_uah']} грн · коментар <code>{payment_code(order['id'])}</code>",
    ]
    if order["paid_at"]:
        hours = 3 if order["express"] else 24
        due = datetime.fromisoformat(order["paid_at"]) + timedelta(hours=hours)
        lines.append(f"⏳ Відповісти до {due.astimezone(KYIV):%d.%m %H:%M}")
    return "\n".join(lines)


def order_details(order) -> str:
    """Повна картка для таролога."""
    return (
        order_summary(order)
        + f"\n\n👤 {q(order['full_name'])}\n🎂 {order['birth_date']}"
        + f"\n📷 {'фото нижче' if order['photo_id'] else 'без фото'}"
        + (f"\n\n💬 {q(order['question'])}" if order["question"] else "")
    )


def order_keyboard(order, user, is_reader: bool) -> InlineKeyboardMarkup:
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


def question_keyboard(user) -> InlineKeyboardMarkup:
    return inline([btn("✍️ Відповісти", f"reply:user:{user['id']}")], [block_button(user)])


def clients_keyboard(rows, page: int, has_more: bool) -> InlineKeyboardMarkup:
    keys = [
        [btn(f"{'🚫 ' if u['blocked'] else ''}Клієнт №{u['id']}", f"client:{u['id']}")]
        for u in rows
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

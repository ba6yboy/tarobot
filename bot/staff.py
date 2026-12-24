"""Сценарії таролога та адміністратора: оплата, відповіді, блокування."""

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from . import ui
from .access import IsReader, IsStaff
from .catalog import Catalog
from .config import Config
from .db import AWAITING, CLAIMED, DONE, PAID, Db

router = Router(name="staff")
router.message.filter(IsStaff())
router.callback_query.filter(IsStaff())

PAGE = 10
MAX_DRAFT = 100  # обмеження Telegram на одне копіювання


class Reply(StatesGroup):
    draft = State()


# --- чернетка відповіді клієнту ---


@router.callback_query(IsReader(), F.data.startswith("reply:"))
async def reply_start(call: CallbackQuery, state: FSMContext, bot: Bot, db: Db):
    if await state.get_state() == Reply.draft:
        await call.answer("Спершу надішли або скасуй попередню відповідь.", show_alert=True)
        return
    _, kind, raw_id = call.data.split(":")
    if kind == "order":
        order = db.order(int(raw_id))
        user_id, order_id = order["user_id"], order["id"]
        target = f"розклад для замовлення №{order_id}"
    else:
        user_id, order_id = int(raw_id), None
        target = f"відповідь клієнту №{user_id}"
    await call.answer()
    await state.set_state(Reply.draft)
    await state.set_data({"user": user_id, "order": order_id, "ids": []})
    await bot.send_message(
        call.from_user.id,
        f"✍️ Пиши {target}. Можна кілька повідомлень: текст, фото, голосові. "
        "Клієнт нічого не побачить, доки не натиснеш «Надіслати клієнту».",
        reply_markup=ui.inline([ui.btn("✖️ Скасувати", "draft:no")]),
    )


@router.callback_query(Reply.draft, F.data == "draft:no")
async def draft_cancel(call: CallbackQuery, state: FSMContext, bot: Bot):
    await call.answer()
    await state.clear()
    await bot.send_message(call.from_user.id, "Скасовано, клієнту нічого не надіслано.")


@router.callback_query(Reply.draft, F.data == "draft:send")
async def draft_send(call: CallbackQuery, state: FSMContext, bot: Bot, db: Db):
    data = await state.get_data()
    if not data["ids"]:
        await call.answer("Спершу напиши відповідь.", show_alert=True)
        return
    await call.answer()
    me = call.from_user.id
    client = db.user(data["user"])
    order = db.order(data["order"]) if data["order"] else None
    header = (
        f"🔮 Твій розклад «{ui.q(order['title'])}»" if order else "💬 Відповідь на твоє питання"
    )
    try:
        await bot.send_message(client["tg_id"], header)
        sent = await bot.copy_messages(client["tg_id"], me, sorted(data["ids"]))
    except TelegramForbiddenError:
        await state.clear()
        await bot.send_message(me, "Не надіслано: клієнт зупинив бота у своєму Telegram.")
        return
    except TelegramAPIError as e:
        await bot.send_message(
            me,
            f"Не вдалося надіслати: {ui.q(e.message)}\nЧернетка збережена, спробуй ще раз.",
            reply_markup=ui.DRAFT_KEYBOARD,
        )
        return
    await state.clear()
    lost = len(data["ids"]) - len(sent)
    if lost:
        await bot.send_message(
            me,
            f"⚠️ Не дійшло повідомлень: {lost} з {len(data['ids'])}. Такий тип Telegram не копіює. "
            "Надішли їх в іншому вигляді.",
        )
        return
    if order:
        db.move_order(order["id"], PAID, DONE)
    await bot.send_message(me, "✅ Надіслано клієнту.")
    await bot.send_message(
        client["tg_id"],
        "Якщо щось хочеться уточнити, просто напиши сюди 💛",
        reply_markup=ui.inline([ui.btn("💬 Задати питання", "ask")]),
    )


@router.message(Reply.draft)
async def draft_add(message: Message, state: FSMContext, catalog: Catalog):
    menu = (*catalog.menu_labels, ui.STAFF_ORDERS, ui.STAFF_CLIENTS)
    if message.text in menu or await CommandStart()(message, message.bot):
        await message.answer("Спершу надішли або скасуй відповідь.", reply_markup=ui.DRAFT_KEYBOARD)
        return
    ids = (await state.get_data())["ids"]
    if len(ids) >= MAX_DRAFT:
        await message.answer("Забагато повідомлень. Надішли ці, а решту наступною відповіддю.")
        return
    ids = [*ids, message.message_id]
    await state.update_data(ids=ids)
    await message.answer(
        f"Додано повідомлень: {len(ids)}. Надішли ще або заверши.", reply_markup=ui.DRAFT_KEYBOARD
    )


# --- замовлення ---


@router.message(F.text == ui.STAFF_ORDERS)
async def orders(message: Message, state: FSMContext, bot: Bot, db: Db, config: Config):
    await state.clear()
    active = db.active_orders()
    if not active:
        await message.answer("Активних замовлень немає.")
        return
    for order in active:
        await send_order(bot, db, message.from_user.id, order, config)


async def send_order(bot: Bot, db: Db, chat_id: int, order, config: Config):
    """Особисті дані бачить лише таролог і лише після оплати."""
    is_reader = chat_id == config.reader_id
    full = is_reader and order["status"] != CLAIMED
    status = "Очікує підтвердження оплати" if order["status"] == CLAIMED else "Оплачено"
    text = ui.order_details(order) if full else ui.order_summary(order)
    await bot.send_message(
        chat_id,
        f"<b>{status}</b>\n\n{text}",
        reply_markup=ui.order_keyboard(order, db.user(order["user_id"]), is_reader),
    )
    if full and order["photo_id"]:
        await bot.send_photo(
            chat_id, order["photo_id"], caption=f"Фото до замовлення №{order['id']}"
        )


@router.callback_query(F.data.startswith("pay:"))
async def payment(call: CallbackQuery, bot: Bot, db: Db, config: Config):
    _, raw_id, answer = call.data.split(":")
    confirmed = answer == "ok"
    if not db.move_order(int(raw_id), CLAIMED, PAID if confirmed else AWAITING):
        await call.answer("Це замовлення вже опрацьовано.", show_alert=True)
        return
    await call.answer("Оплату підтверджено" if confirmed else "Клієнта повідомлено")
    order = db.order(int(raw_id))
    client = db.user(order["user_id"])
    result = "✅ Оплату підтверджено" if confirmed else "❌ Оплату не знайдено"
    await bot.edit_message_text(
        f"<b>{result}</b>\n\n{ui.order_summary(order)}",
        chat_id=call.from_user.id,
        message_id=call.message.message_id,
        reply_markup=ui.inline([ui.block_button(client)]),
    )
    if confirmed and config.reader_id:
        await send_order(bot, db, config.reader_id, order, config)
    if confirmed:
        text, markup = (
            f"✅ Оплату отримано! Розклад «{ui.q(order['title'])}» вже в роботі. "
            f"Термін: {ui.q(order['term'])}. Відповідь прийде сюди.",
            None,
        )
    else:
        text = (
            f"Поки що не бачимо оплати за замовлення №{order['id']}. Якщо переказ зроблено, "
            "напиши сюди час і суму платежу.\n\n" + ui.payment_text(order)
        )
        markup = ui.payment_keyboard(config.jar_url, order)
    try:
        await bot.send_message(client["tg_id"], text, reply_markup=markup)
    except TelegramForbiddenError:
        await bot.send_message(call.from_user.id, "Клієнт зупинив бота, повідомлення не дійшло.")


# --- клієнти та блокування ---


@router.callback_query(F.data.startswith("block:"))
async def block(call: CallbackQuery, bot: Bot, db: Db):
    _, raw_id, flag = call.data.split(":")
    db.set_blocked(int(raw_id), flag == "1")
    await call.answer(
        f"Клієнта №{raw_id} {'заблоковано' if flag == '1' else 'розблоковано'}", show_alert=True
    )
    if isinstance(call.message, Message) and call.message.reply_markup:
        markup = ui.with_block_state(call.message.reply_markup, db.user(int(raw_id)))
        if markup != call.message.reply_markup:
            await call.message.edit_reply_markup(reply_markup=markup)


def clients_page(db: Db, config: Config, page: int):
    rows = db.clients(config.staff_ids, PAGE + 1, page * PAGE)
    return rows, ui.clients_keyboard(rows[:PAGE], page, len(rows) > PAGE)


@router.message(F.text == ui.STAFF_CLIENTS)
async def clients(message: Message, state: FSMContext, db: Db, config: Config):
    await state.clear()
    rows, markup = clients_page(db, config, 0)
    if not rows:
        await message.answer("Клієнтів ще немає.")
        return
    await message.answer("👥 Клієнти, спершу нові. 🚫 означає «заблоковано».", reply_markup=markup)


@router.callback_query(F.data.startswith("clients:"))
async def clients_turn(call: CallbackQuery, bot: Bot, db: Db, config: Config):
    await call.answer()
    _, markup = clients_page(db, config, int(call.data.split(":")[1]))
    await bot.edit_message_reply_markup(
        chat_id=call.from_user.id, message_id=call.message.message_id, reply_markup=markup
    )


@router.callback_query(F.data.startswith("client:"))
async def client_card(call: CallbackQuery, bot: Bot, db: Db):
    await call.answer()
    user = db.user(int(call.data.split(":")[1]))
    await bot.send_message(
        call.from_user.id,
        f"👤 <b>Клієнт №{user['id']}</b>\nУ боті з {user['created_at'][:10]}\n"
        f"Замовлень: {db.count_orders(user['id'])}",
        reply_markup=ui.inline([ui.block_button(user)]),
    )

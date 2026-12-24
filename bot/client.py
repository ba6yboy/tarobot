"""Сценарії клієнта: меню, карусель, замовлення, питання."""

import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InputMediaPhoto, Message

from . import ui
from .catalog import Catalog, Reading
from .config import ROOT, Config
from .db import AWAITING, CLAIMED, Db

log = logging.getLogger(__name__)
router = Router(name="client")

IMAGES = ROOT / "images"
PHOTO_MAX_AGE = timedelta(days=90)
CAPTION_LIMIT = 1024
QUESTION_LIMIT = 1500
FORWARDABLE = F.text | F.photo | F.voice | F.audio | F.video | F.document


class Order(StatesGroup):
    format = State()
    confirm = State()
    name = State()
    birth = State()
    photo = State()
    question = State()


class Ask(StatesGroup):
    waiting = State()


class CardImages:
    """Зображення карток. Файл вантажимо один раз, далі надсилаємо його file_id."""

    def __init__(self, folder: Path = IMAGES):
        self._folder = folder
        self._ids: dict[int, str] = {}

    def get(self, no: int) -> str | FSInputFile:
        if no in self._ids:
            return self._ids[no]
        path = self._folder / f"{no}.jpg"
        return FSInputFile(path if path.exists() else self._folder / "default.jpg")

    def remember(self, no: int, message: Message | bool) -> None:
        if isinstance(message, Message) and message.photo:
            self._ids[no] = message.photo[-1].file_id


def menu_filter(name: str):
    """Натиснуто кнопку меню з Excel-файлу."""

    async def check(message: Message, catalog: Catalog) -> bool:
        return message.text == getattr(catalog, name).label

    return check


# --- меню ---


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, catalog: Catalog, config: Config):
    await state.clear()
    staff = message.from_user.id in config.staff_ids
    await message.answer(ui.q(catalog.start.text), reply_markup=ui.main_menu(catalog, staff))


@router.message(menu_filter("price"))
async def price(message: Message, state: FSMContext, catalog: Catalog):
    await state.clear()
    await message.answer(
        ui.q(catalog.price.text),
        reply_markup=ui.inline([ui.btn("🃏 Переглянути розклади", "list")]),
    )


@router.message(menu_filter("how"))
async def how(message: Message, state: FSMContext, catalog: Catalog):
    await state.clear()
    await message.answer(
        ui.q(catalog.how.text), reply_markup=ui.inline([ui.btn("🃏 Обрати розклад", "list")])
    )


@router.message(menu_filter("list"))
async def readings(
    message: Message, state: FSMContext, bot: Bot, catalog: Catalog, images: CardImages
):
    await state.clear()
    await show_readings(bot, message.chat.id, catalog, images)


@router.callback_query(F.data == "list")
async def readings_button(call: CallbackQuery, bot: Bot, catalog: Catalog, images: CardImages):
    await call.answer()
    await show_readings(bot, call.from_user.id, catalog, images)


async def show_readings(bot: Bot, chat_id: int, catalog: Catalog, images: CardImages):
    await bot.send_message(chat_id, ui.readings_list(catalog))
    first = catalog.readings[0]
    sent = await bot.send_photo(
        chat_id,
        images.get(first.no),
        caption=ui.card_caption(first),
        reply_markup=ui.card_keyboard(catalog, first.no),
    )
    images.remember(first.no, sent)


@router.callback_query(F.data.startswith("card:"))
async def turn_card(call: CallbackQuery, bot: Bot, catalog: Catalog, images: CardImages):
    reading = catalog.get(int(call.data.split(":")[1]))
    if not reading:
        await call.answer("Цього розкладу вже немає. Відкрий список ще раз.", show_alert=True)
        return
    try:
        sent = await bot.edit_message_media(
            InputMediaPhoto(media=images.get(reading.no), caption=ui.card_caption(reading)),
            chat_id=call.from_user.id,
            message_id=call.message.message_id,
            reply_markup=ui.card_keyboard(catalog, reading.no),
        )
        images.remember(reading.no, sent)
    except TelegramBadRequest as e:
        # Подвійне натискання: ця картка вже на екрані.
        if "not modified" not in e.message:
            raise
    await call.answer()


@router.callback_query(F.data == "noop")
async def noop(call: CallbackQuery):
    await call.answer()


@router.message(menu_filter("ask"))
async def ask(message: Message, state: FSMContext, catalog: Catalog):
    await state.set_state(Ask.waiting)
    await message.answer(ui.q(catalog.ask.text))


@router.callback_query(F.data == "ask")
async def ask_button(call: CallbackQuery, state: FSMContext, bot: Bot, catalog: Catalog):
    await call.answer()
    await state.set_state(Ask.waiting)
    await bot.send_message(call.from_user.id, ui.q(catalog.ask.text))


# --- замовлення ---


@router.callback_query(F.data == "cancel")
async def cancel(call: CallbackQuery, state: FSMContext, bot: Bot):
    await call.answer()
    await state.clear()
    await bot.send_message(call.from_user.id, "Скасовано. Повернутися можна будь-коли через меню.")


@router.callback_query(F.data.startswith("order:"))
async def order_start(call: CallbackQuery, state: FSMContext, bot: Bot, catalog: Catalog, user):
    reading = catalog.get(int(call.data.split(":")[1]))
    if not reading:
        await call.answer("Цього розкладу вже немає. Відкрий список ще раз.", show_alert=True)
        return
    await call.answer()
    await state.clear()
    await state.update_data(reading=reading.no, express=False)
    if reading.express:
        await state.set_state(Order.format)
        await bot.send_message(
            user["tg_id"],
            f"<b>{ui.q(reading.title)}</b>\nОбери формат:",
            reply_markup=ui.inline(
                [ui.btn(f"🃏 Повний, {reading.term} · {reading.price}", "format:full")],
                [ui.btn(f"⚡ Експрес, до 3 годин · {reading.express}", "format:express")],
                [ui.CANCEL],
            ),
        )
        return
    await check_profile(bot, state, reading, user)


@router.callback_query(Order.format, F.data.startswith("format:"))
async def order_format(call: CallbackQuery, state: FSMContext, bot: Bot, catalog: Catalog, user):
    await call.answer()
    await state.update_data(express=call.data == "format:express")
    await check_profile(bot, state, catalog.get((await state.get_data())["reading"]), user)


async def check_profile(bot: Bot, state: FSMContext, reading: Reading, user):
    """Постійного клієнта про дані не розпитуємо, лише просимо підтвердити."""
    if not user["full_name"]:
        await ask_name(bot, state, user["tg_id"], f"Обрано «{ui.q(reading.title)}» ✨\n\n")
        return
    await state.set_state(Order.confirm)
    photo = "без фото"
    if user["photo_id"]:
        age = datetime.now(UTC) - datetime.fromisoformat(user["photo_at"])
        photo = "є"
        if age > PHOTO_MAX_AGE:
            photo += ", але йому понад 3 місяці, краще оновити"
    await bot.send_message(
        user["tg_id"],
        f"Обрано «{ui.q(reading.title)}» ✨\n\nТвої дані:\n👤 {ui.q(user['full_name'])}\n"
        f"🎂 {user['birth_date']}\n📷 Фото: {photo}\n\nУсе правильно?",
        reply_markup=ui.inline(
            [ui.btn("✅ Так, продовжити", "profile:ok")],
            [ui.btn("✏️ Змінити дані", "profile:edit")],
            [ui.CANCEL],
        ),
    )


async def ask_name(bot: Bot, state: FSMContext, chat_id: int, intro: str = ""):
    await state.set_state(Order.name)
    await bot.send_message(
        chat_id, f"{intro}Напиши своє ім'я та прізвище.", reply_markup=ui.inline([ui.CANCEL])
    )


@router.callback_query(Order.confirm, F.data == "profile:edit")
async def profile_edit(call: CallbackQuery, state: FSMContext, bot: Bot):
    await call.answer()
    await ask_name(bot, state, call.from_user.id)


@router.callback_query(Order.confirm, F.data == "profile:ok")
async def profile_ok(call: CallbackQuery, state: FSMContext, bot: Bot):
    await call.answer()
    await ask_question(bot, state, call.from_user.id)


@router.message(Order.name, F.text)
async def got_name(message: Message, state: FSMContext):
    name = " ".join(message.text.split())
    if not re.fullmatch(r"[^\W\d_]+(?:[ '’ʼ.-]+[^\W\d_]+)+\.?", name) or len(name) > 100:
        await message.answer("Потрібні ім'я та прізвище, наприклад: Олена Коваль.")
        return
    await state.update_data(name=name)
    await state.set_state(Order.birth)
    await message.answer(
        "Дата народження? Напиши у форматі ДД.ММ.РРРР, наприклад 07.03.1995.",
        reply_markup=ui.inline([ui.CANCEL]),
    )


def parse_birth_date(text: str) -> str | None:
    match = re.fullmatch(r"(\d{1,2})[./ -](\d{1,2})[./ -](\d{4})", text.strip())
    if not match:
        return None
    day, month, year = map(int, match.groups())
    try:
        born = date(year, month, day)
    except ValueError:
        return None
    if not date(1900, 1, 1) <= born <= date.today():
        return None
    return f"{born:%d.%m.}{born.year}"


@router.message(Order.birth, F.text)
async def got_birth(message: Message, state: FSMContext):
    born = parse_birth_date(message.text)
    if not born:
        await message.answer("Не схоже на дату. Напиши так: 07.03.1995.")
        return
    await state.update_data(birth=born)
    await state.set_state(Order.photo)
    await message.answer(
        "Надішли своє фото: без фільтрів, не старше 3 місяців. Це бажано, але не обов'язково.",
        reply_markup=ui.inline([ui.btn("Продовжити без фото", "photo:skip")], [ui.CANCEL]),
    )


@router.message(Order.photo, F.photo)
async def got_photo(message: Message, state: FSMContext, bot: Bot, db: Db, user):
    await save_profile(bot, state, db, user, message.photo[-1].file_id)


@router.callback_query(Order.photo, F.data == "photo:skip")
async def skip_photo(call: CallbackQuery, state: FSMContext, bot: Bot, db: Db, user):
    await call.answer()
    await save_profile(bot, state, db, user, None)


async def save_profile(bot: Bot, state: FSMContext, db: Db, user, photo_id: str | None):
    data = await state.get_data()
    db.save_profile(user["id"], data["name"], data["birth"], photo_id)
    await ask_question(bot, state, user["tg_id"])


async def ask_question(bot: Bot, state: FSMContext, chat_id: int):
    await state.set_state(Order.question)
    await bot.send_message(
        chat_id,
        "Опиши коротко свою ситуацію або питання. Якщо розклад про конкретну людину, "
        "вкажи її ім'я.",
        reply_markup=ui.inline([ui.btn("Продовжити без опису", "question:skip")], [ui.CANCEL]),
    )


@router.message(Order.question, F.text)
async def got_question(
    message: Message, state: FSMContext, bot: Bot, db: Db, catalog: Catalog, config: Config, user
):
    if len(message.text) > QUESTION_LIMIT:
        await message.answer(f"Задовгий текст. Скороти, будь ласка, до {QUESTION_LIMIT} символів.")
        return
    await create_order(bot, state, db, catalog, config, user, message.text)


@router.callback_query(Order.question, F.data == "question:skip")
async def skip_question(
    call: CallbackQuery, state: FSMContext, bot: Bot, db: Db, catalog: Catalog, config: Config, user
):
    await call.answer()
    await create_order(bot, state, db, catalog, config, user, None)


async def create_order(
    bot: Bot, state: FSMContext, db: Db, catalog: Catalog, config: Config, user, question
):
    data = await state.get_data()
    await state.clear()
    reading = catalog.get(data["reading"])
    order = db.order(db.create_order(user, reading, data["express"], question))
    await bot.send_message(
        user["tg_id"],
        ui.payment_text(order),
        reply_markup=ui.payment_keyboard(config.jar_url, order),
    )


@router.callback_query(F.data.startswith("claim:"))
async def claim_payment(call: CallbackQuery, bot: Bot, db: Db, config: Config, user):
    order = db.order(int(call.data.split(":")[1]))
    if not order or order["user_id"] != user["id"]:
        await call.answer("Замовлення не знайдено.", show_alert=True)
        return
    if not db.move_order(order["id"], AWAITING, CLAIMED):
        await call.answer("Ми вже отримали твоє повідомлення про оплату.", show_alert=True)
        return
    await call.answer()
    order = db.order(order["id"])
    text = f"💳 <b>Клієнт повідомляє про оплату</b>\n\n{ui.order_summary(order)}"
    for staff_id in config.staff_ids:
        markup = ui.order_keyboard(order, user, staff_id == config.reader_id)
        try:
            await bot.send_message(staff_id, text, reply_markup=markup)
        except TelegramAPIError:
            # Замовлення не губиться: воно є в меню «Замовлення».
            log.exception("Не вдалося повідомити %s про замовлення %s", staff_id, order["id"])
    await bot.send_message(
        user["tg_id"],
        "Дякую! 💛 Щойно оплату буде підтверджено, я напишу сюди, і почнеться робота "
        "над твоїм розкладом.",
    )


# --- питання ---


@router.message(StateFilter(Order))
async def wrong_order_input(message: Message):
    await message.answer(
        "Зараз оформлюємо замовлення. Дай відповідь на попереднє повідомлення "
        "або натисни «Скасувати» під ним."
    )


@router.message(FORWARDABLE)
async def question(message: Message, state: FSMContext, bot: Bot, config: Config, user):
    """Будь-яке інше повідомлення клієнта вважаємо питанням до таролога."""
    if message.from_user.id in config.staff_ids and await state.get_state() != Ask.waiting:
        await message.answer("Щоб написати клієнту, натисни «Відповісти» під його питанням.")
        return
    await state.clear()
    header = f"💬 <b>Питання</b> · клієнт №{user['id']}"
    markup = ui.question_keyboard(user)
    try:
        if message.text and len(message.text) < 4000:
            await bot.send_message(
                config.reader_id, f"{header}\n\n{ui.q(message.text)}", reply_markup=markup
            )
        elif message.text or len(message.caption or "") > CAPTION_LIMIT - 100:
            await bot.send_message(config.reader_id, header)
            await message.copy_to(config.reader_id, reply_markup=markup)
        else:
            caption = f"{header}\n\n{ui.q(message.caption or '')}".strip()
            await message.copy_to(config.reader_id, caption=caption, reply_markup=markup)
    except TelegramAPIError:
        log.exception("Не вдалося передати питання клієнта %s", user["id"])
        await message.answer(
            "Не вдалося передати повідомлення. Спробуй, будь ласка, трохи пізніше."
        )
        return
    await message.answer("Передано 💫 Відповідь прийде сюди, у цей чат.")


@router.message()
async def unsupported(message: Message):
    await message.answer("Такі повідомлення я не передаю. Надішли текст, фото або голосове.")


@router.callback_query()
async def stale_button(call: CallbackQuery):
    await call.answer("Ця кнопка вже не активна. Почни ще раз через меню.", show_alert=True)

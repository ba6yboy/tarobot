"""Сценарії клієнта: меню, карусель, замовлення, питання."""

import re
from datetime import UTC, date, datetime, timedelta

from . import staff, ui
from .catalog import Reading
from .context import Context, TelegramError
from .db import AWAITING, CLAIMED

PHOTO_MAX_AGE = timedelta(days=90)
CAPTION_LIMIT = 1024
QUESTION_LIMIT = 1500
FORWARDABLE = ("text", "photo", "voice", "audio", "video", "document")
ORDER_STEPS = ("format", "confirm", "name", "birth", "photo", "question")
GONE = "Цього розкладу вже немає. Відкрий список ще раз."


async def on_message(ctx: Context, message: dict) -> None:
    text = message.get("text")
    menu, payments = ctx.catalog, ctx.config.payments
    if text and text.split()[0] == "/start":
        await ctx.set_state()
        await ctx.reply(ui.q(menu.start.text), ui.main_menu(menu, ctx.is_staff, payments))
    elif text == menu.price.label:
        await ctx.set_state()
        if not payments:
            # Кнопка лишилась на екрані з часу, коли оплату було ввімкнено.
            markup = ui.main_menu(menu, ctx.is_staff, payments)
            await ctx.reply("Зараз розклади безкоштовні 💛 Обирай будь-який у меню.", markup)
            return
        button = ui.btn("🃏 Переглянути розклади", "list")
        await ctx.reply(ui.q(menu.price.text), ui.inline([button]))
    elif text == menu.how.label:
        await ctx.set_state()
        button = ui.btn("🃏 Обрати розклад", "list")
        await ctx.reply(ui.q(menu.how.shown(payments)), ui.inline([button]))
    elif text == menu.list.label:
        await ctx.set_state()
        await show_readings(ctx)
    elif text == menu.ask.label:
        await start_question(ctx)
    elif ctx.state.get("step") in ORDER_STEPS:
        await order_input(ctx, message)
    else:
        await forward_question(ctx, message)


async def on_button(ctx: Context, call: dict) -> None:
    action, _, value = call["data"].partition(":")
    step = ctx.state.get("step")
    if action == "card":
        await turn_card(ctx, call, int(value))
    elif action == "order":
        await order_start(ctx, call, int(value))
    elif action == "claim":
        await claim_payment(ctx, call, int(value))
    elif action == "noop":
        await ctx.tg.answer(call)
    elif action == "list":
        await ctx.tg.answer(call)
        await show_readings(ctx)
    elif action == "ask":
        await ctx.tg.answer(call)
        await start_question(ctx)
    elif action == "cancel":
        await ctx.tg.answer(call)
        await ctx.set_state()
        await ctx.reply("Скасовано. Повернутися можна будь-коли через меню.")
    elif action == "format" and step == "format":
        await ctx.tg.answer(call)
        reading = ctx.catalog.get(ctx.state["reading"])
        await check_profile(ctx, reading, express=value == "express")
    elif action == "profile" and step == "confirm":
        await ctx.tg.answer(call)
        await (ask_name(ctx) if value == "edit" else ask_situation(ctx))
    elif action == "photo" and step == "photo":
        await ctx.tg.answer(call)
        await save_profile(ctx, None)
    elif action == "question" and step == "question":
        await ctx.tg.answer(call)
        await create_order(ctx, None)
    else:
        await ctx.tg.answer(call, "Ця кнопка вже не активна. Почни ще раз через меню.", alert=True)


# --- карусель ---


def card_photo(ctx: Context, reading: Reading) -> str:
    return f"{ctx.site}/images/{reading.image}"


async def show_readings(ctx: Context) -> None:
    await ctx.reply(ui.readings_list(ctx.catalog, ctx.config.payments))
    first = ctx.catalog.readings[0]
    await ctx.tg.call(
        "sendPhoto",
        chat_id=ctx.me,
        photo=card_photo(ctx, first),
        caption=ui.card_caption(first, ctx.config.payments),
        parse_mode="HTML",
        reply_markup=ui.card_keyboard(ctx.catalog, first.no),
    )


async def turn_card(ctx: Context, call: dict, no: int) -> None:
    reading = ctx.catalog.get(no)
    if not reading:
        await ctx.tg.answer(call, GONE, alert=True)
        return
    try:
        await ctx.tg.call(
            "editMessageMedia",
            chat_id=ctx.me,
            message_id=call["message"]["message_id"],
            media={
                "type": "photo",
                "media": card_photo(ctx, reading),
                "caption": ui.card_caption(reading, ctx.config.payments),
                "parse_mode": "HTML",
            },
            reply_markup=ui.card_keyboard(ctx.catalog, no),
        )
    except TelegramError as error:
        # Подвійне натискання: ця картка вже на екрані.
        if "not modified" not in error.description:
            raise
    await ctx.tg.answer(call)


# --- замовлення ---


async def order_start(ctx: Context, call: dict, no: int) -> None:
    reading = ctx.catalog.get(no)
    if not reading:
        await ctx.tg.answer(call, GONE, alert=True)
        return
    await ctx.tg.answer(call)
    if not (ctx.config.payments and reading.express):
        await check_profile(ctx, reading, express=False)
        return
    await ctx.set_state("format", reading=no)
    await ctx.reply(
        f"<b>{ui.q(reading.title)}</b>\nОбери формат:",
        ui.inline(
            [ui.btn(f"🃏 Повний, {reading.term} · {reading.price}", "format:full")],
            [ui.btn(f"⚡ Експрес, до 3 годин · {reading.express}", "format:express")],
            [ui.CANCEL],
        ),
    )


async def next_step(ctx: Context, step: str, **data) -> None:
    """Переходить до кроку, зберігаючи вже зібрані дані замовлення."""
    await ctx.set_state(step, **{k: v for k, v in ctx.state.items() if k != "step"} | data)


async def check_profile(ctx: Context, reading: Reading | None, express: bool) -> None:
    """Постійного клієнта про дані не розпитуємо, лише просимо підтвердити."""
    if not reading:
        await ctx.set_state()
        await ctx.reply(GONE)
        return
    chosen = f"Обрано «{ui.q(reading.title)}» ✨\n\n"
    user = ctx.user
    if not user["full_name"]:
        await ctx.set_state("name", reading=reading.no, express=express)
        await ctx.reply(f"{chosen}Напиши своє ім'я та прізвище.", ui.inline([ui.CANCEL]))
        return
    await ctx.set_state("confirm", reading=reading.no, express=express)
    photo = "без фото"
    if user["photo_id"]:
        photo = "є"
        if datetime.now(UTC) - datetime.fromisoformat(user["photo_at"]) > PHOTO_MAX_AGE:
            photo += ", але йому понад 3 місяці, краще оновити"
    await ctx.reply(
        f"{chosen}Твої дані:\n👤 {ui.q(user['full_name'])}\n🎂 {user['birth_date']}\n"
        f"📷 Фото: {photo}\n\nУсе правильно?",
        ui.inline(
            [ui.btn("✅ Так, продовжити", "profile:ok")],
            [ui.btn("✏️ Змінити дані", "profile:edit")],
            [ui.CANCEL],
        ),
    )


async def ask_name(ctx: Context) -> None:
    await next_step(ctx, "name")
    await ctx.reply("Напиши своє ім'я та прізвище.", ui.inline([ui.CANCEL]))


async def order_input(ctx: Context, message: dict) -> None:
    step, text = ctx.state["step"], message.get("text")
    if step == "name" and text:
        await got_name(ctx, text)
    elif step == "birth" and text:
        await got_birth(ctx, text)
    elif step == "photo" and message.get("photo"):
        await save_profile(ctx, message["photo"][-1]["file_id"])
    elif step == "question" and text:
        if len(text) > QUESTION_LIMIT:
            await ctx.reply(f"Задовгий текст. Скороти, будь ласка, до {QUESTION_LIMIT} символів.")
            return
        await create_order(ctx, text)
    else:
        await ctx.reply(
            "Зараз оформлюємо замовлення. Дай відповідь на попереднє повідомлення "
            "або натисни «Скасувати» під ним."
        )


async def got_name(ctx: Context, text: str) -> None:
    name = " ".join(text.split())
    if not re.fullmatch(r"[^\W\d_]+(?:[ '’ʼ.-]+[^\W\d_]+)+\.?", name) or len(name) > 100:
        await ctx.reply("Потрібні ім'я та прізвище, наприклад: Олена Коваль.")
        return
    await next_step(ctx, "birth", name=name)
    await ctx.reply(
        "Дата народження? Напиши у форматі ДД.ММ.РРРР, наприклад 07.03.1995.",
        ui.inline([ui.CANCEL]),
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
    return f"{day:02}.{month:02}.{year}"


async def got_birth(ctx: Context, text: str) -> None:
    born = parse_birth_date(text)
    if not born:
        await ctx.reply("Не схоже на дату. Напиши так: 07.03.1995.")
        return
    await next_step(ctx, "photo", birth=born)
    await ctx.reply(
        "Надішли своє фото: без фільтрів, не старше 3 місяців. Це бажано, але не обов'язково.",
        ui.inline([ui.btn("Продовжити без фото", "photo:skip")], [ui.CANCEL]),
    )


async def save_profile(ctx: Context, photo_id: str | None) -> None:
    state = ctx.state
    await ctx.db.save_profile(ctx.user["id"], state["name"], state["birth"], photo_id)
    await ask_situation(ctx)


async def ask_situation(ctx: Context) -> None:
    await next_step(ctx, "question")
    await ctx.reply(
        "Опиши коротко свою ситуацію або питання. Якщо розклад про конкретну людину, "
        "вкажи її ім'я.",
        ui.inline([ui.btn("Продовжити без опису", "question:skip")], [ui.CANCEL]),
    )


async def create_order(ctx: Context, question: str | None) -> None:
    state = ctx.state
    reading = ctx.catalog.get(state["reading"])
    await ctx.set_state()
    # Розклад або експрес могли прибрати з прайсу, поки клієнт заповнював дані.
    if not reading or (state["express"] and not reading.express):
        await ctx.reply(GONE)
        return
    payments = ctx.config.payments
    # Експрес обирають за ціною, тож без оплати всі розклади звичайні.
    express = state["express"] and payments
    order = await ctx.db.create_order(ctx.user, reading, express, question, payments)
    if not payments:
        await accept_free_order(ctx, order)
        return
    await ctx.reply(ui.payment_text(order), ui.payment_keyboard(ctx.config.jar_url, order))


async def accept_free_order(ctx: Context, order: dict) -> None:
    for staff_id in ctx.config.staff_ids:
        try:
            await staff.send_order(ctx, staff_id, order, ctx.user)
        except TelegramError as error:
            # Замовлення не губиться: воно є в меню «Замовлення».
            print(f"Не вдалося повідомити {staff_id} про замовлення {order['id']}: {error}")
    await ctx.reply(
        f"✅ Замовлення №{order['id']} прийнято! Розклад «{ui.q(order['title'])}» вже в роботі. "
        f"Термін: {ui.q(order['term'])}. Відповідь прийде сюди."
    )


async def claim_payment(ctx: Context, call: dict, order_id: int) -> None:
    order = await ctx.db.order(order_id)
    if not order or order["user_id"] != ctx.user["id"]:
        await ctx.tg.answer(call, "Замовлення не знайдено.", alert=True)
        return
    order = await ctx.db.move_order(order_id, AWAITING, CLAIMED)
    if not order:
        await ctx.tg.answer(call, "Ми вже отримали твоє повідомлення про оплату.", alert=True)
        return
    await ctx.tg.answer(call)
    text = f"💳 <b>Клієнт повідомляє про оплату</b>\n\n{ui.order_summary(order)}"
    for staff_id in ctx.config.staff_ids:
        markup = ui.order_keyboard(order, ctx.user, staff_id == ctx.config.reader_id)
        try:
            await ctx.tg.send(staff_id, text, markup)
        except TelegramError as error:
            # Замовлення не губиться: воно є в меню «Замовлення».
            print(f"Не вдалося повідомити {staff_id} про замовлення {order_id}: {error}")
    await ctx.reply(
        "Дякую! 💛 Щойно оплату буде підтверджено, я напишу сюди, і почнеться робота "
        "над твоїм розкладом."
    )


# --- питання ---


async def start_question(ctx: Context) -> None:
    await ctx.set_state("ask")
    await ctx.reply(ui.q(ctx.catalog.ask.text))


async def forward_question(ctx: Context, message: dict) -> None:
    """Будь-яке повідомлення клієнта поза замовленням вважаємо питанням до таролога."""
    if ctx.is_staff and ctx.state.get("step") != "ask":
        await ctx.reply("Щоб написати клієнту, натисни «Відповісти» під його питанням.")
        return
    if not any(kind in message for kind in FORWARDABLE):
        await ctx.reply("Такі повідомлення я не передаю. Надішли текст, фото або голосове.")
        return
    if ctx.state:
        await ctx.set_state()
    header = f"💬 <b>Питання</b> · клієнт №{ctx.user['id']}"
    markup = ui.question_keyboard(ctx.user)
    reader = ctx.config.reader_id
    text, caption = message.get("text"), message.get("caption") or ""
    source = {"chat_id": reader, "from_chat_id": ctx.me, "message_id": message["message_id"]}
    try:
        if text and len(text) < 4000:
            await ctx.tg.send(reader, f"{header}\n\n{ui.q(text)}", markup)
        elif text or len(caption) > CAPTION_LIMIT - 100:
            await ctx.tg.send(reader, header)
            await ctx.tg.call("copyMessage", **source, reply_markup=markup)
        else:
            await ctx.tg.call(
                "copyMessage",
                **source,
                caption=f"{header}\n\n{ui.q(caption)}".strip(),
                parse_mode="HTML",
                reply_markup=markup,
            )
    except TelegramError as error:
        print(f"Не вдалося передати питання клієнта {ctx.user['id']}: {error}")
        await ctx.reply("Не вдалося передати повідомлення. Спробуй, будь ласка, трохи пізніше.")
        return
    await ctx.reply("Передано 💫 Відповідь прийде сюди, у цей чат.")

"""Сценарії таролога та адміністратора: оплата, відповіді, блокування."""

from . import ui
from .context import Context, TelegramError
from .db import AWAITING, CLAIMED, DONE, PAID

PAGE = 10
ORDERS_AT_ONCE = 10  # безкоштовний Cloudflare обмежує кількість запитів на одне повідомлення
NICKS_AT_ONCE = 3  # решту дізнаємося під час наступних натискань
UNKNOWN = "?"  # у справжньому ніку такого символу не буває
MAX_DRAFT = 100  # обмеження Telegram на одне копіювання


async def on_message(ctx: Context, message: dict) -> bool:
    """Повертає False, якщо повідомлення не стосується роботи таролога чи адміністратора."""
    if ctx.state.get("step") == "draft":
        await draft_add(ctx, message)
    elif message.get("text") == ui.STAFF_ORDERS:
        await show_orders(ctx)
    elif message.get("text") == ui.STAFF_CLIENTS:
        await show_clients(ctx)
    else:
        return False
    return True


async def on_button(ctx: Context, call: dict) -> bool:
    action, *args = call["data"].split(":")
    if action == "reply" and ctx.is_reader:
        await reply_start(ctx, call, args[0], int(args[1]))
    elif action == "draft" and ctx.state.get("step") == "draft":
        await (draft_send(ctx, call) if args[0] == "send" else draft_cancel(ctx, call))
    elif action == "pay":
        await payment(ctx, call, int(args[0]), confirmed=args[1] == "ok")
    elif action == "block":
        await block(ctx, call, int(args[0]), blocked=args[1] == "1")
    elif action == "clients":
        await turn_clients(ctx, call, int(args[0]))
    elif action == "client":
        await client_card(ctx, call, int(args[0]))
    else:
        return False
    return True


# --- чернетка відповіді клієнту ---


async def reply_start(ctx: Context, call: dict, kind: str, target_id: int) -> None:
    if ctx.state.get("step") == "draft":
        text = "Спершу надішли або скасуй попередню відповідь."
        await ctx.tg.answer(call, text, alert=True)
        return
    await ctx.tg.answer(call)
    if kind == "order":
        order = await ctx.db.order(target_id)
        await ctx.set_state("draft", user=order["user_id"], order=target_id, ids=[])
        target = f"розклад для замовлення №{target_id}"
    else:
        await ctx.set_state("draft", user=target_id, order=None, ids=[])
        target = f"відповідь клієнту №{target_id}"
    await ctx.reply(
        f"✍️ Пиши {target}. Можна кілька повідомлень: текст, фото, голосові. "
        "Клієнт нічого не побачить, доки не натиснеш «Надіслати клієнту».",
        ui.inline([ui.btn("✖️ Скасувати", "draft:no")]),
    )


async def draft_add(ctx: Context, message: dict) -> None:
    text = message.get("text", "")
    menu = (*ctx.catalog.menu_labels, ui.STAFF_ORDERS, ui.STAFF_CLIENTS, "/start")
    if text in menu:
        await ctx.reply("Спершу надішли або скасуй відповідь.", ui.DRAFT_KEYBOARD)
        return
    state = ctx.state
    ids = state["ids"]
    if len(ids) >= MAX_DRAFT:
        await ctx.reply("Забагато повідомлень. Надішли ці, а решту наступною відповіддю.")
        return
    ids.append(message["message_id"])
    await ctx.set_state("draft", user=state["user"], order=state["order"], ids=ids)
    await ctx.reply(f"Додано повідомлень: {len(ids)}. Надішли ще або заверши.", ui.DRAFT_KEYBOARD)


async def draft_cancel(ctx: Context, call: dict) -> None:
    await ctx.tg.answer(call)
    await ctx.set_state()
    await ctx.reply("Скасовано, клієнту нічого не надіслано.")


async def draft_send(ctx: Context, call: dict) -> None:
    state = ctx.state
    ids = sorted(state["ids"])
    if not ids:
        await ctx.tg.answer(call, "Спершу напиши відповідь.", alert=True)
        return
    await ctx.tg.answer(call)
    client = await ctx.db.user(state["user"])
    order = await ctx.db.order(state["order"]) if state["order"] else None
    header = (
        f"🔮 Твій розклад «{ui.q(order['title'])}»" if order else "💬 Відповідь на твоє питання"
    )
    try:
        await ctx.tg.send(client["tg_id"], header)
        sent = await ctx.tg.call(
            "copyMessages", chat_id=client["tg_id"], from_chat_id=ctx.me, message_ids=ids
        )
    except TelegramError as error:
        if error.code == 403:
            await ctx.set_state()
            await ctx.reply("Не надіслано: клієнт зупинив бота у своєму Telegram.")
            return
        await ctx.reply(
            f"Не вдалося надіслати: {ui.q(error.description)}\nЧернетка збережена, спробуй ще раз.",
            ui.DRAFT_KEYBOARD,
        )
        return
    await ctx.set_state()
    if lost := len(ids) - len(sent):
        await ctx.reply(
            f"⚠️ Не дійшло повідомлень: {lost} з {len(ids)}. Такий тип Telegram не копіює. "
            "Надішли їх в іншому вигляді."
        )
        return
    if order:
        await ctx.db.move_order(order["id"], PAID, DONE)
    await ctx.reply("✅ Надіслано клієнту.")
    await ctx.tg.send(
        client["tg_id"],
        "Якщо щось хочеться уточнити, просто напиши сюди 💛",
        ui.inline([ui.btn("💬 Задати питання", "ask")]),
    )


# --- замовлення ---


async def show_orders(ctx: Context) -> None:
    active = await ctx.db.active_orders(ORDERS_AT_ONCE + 1)
    if not active:
        await ctx.reply("Активних замовлень немає.")
        return
    for order in active[:ORDERS_AT_ONCE]:
        await send_order(ctx, ctx.me, order, await ctx.db.user(order["user_id"]))
    if len(active) > ORDERS_AT_ONCE:
        await ctx.reply(
            f"Це {ORDERS_AT_ONCE} найдавніших замовлень. Інші з'являться, коли закриєш ці."
        )


async def load_nicks(ctx: Context, clients: list[dict]) -> None:
    """Дізнається ніки клієнтів, які не писали відтоді, як бот почав їх зберігати."""
    for client in [c for c in clients if c["nick"] is None][:NICKS_AT_ONCE]:
        try:
            chat = await ctx.tg.call("getChat", chat_id=client["tg_id"])
        except TelegramError as error:
            print(f"Не вдалося дізнатися нік клієнта {client['id']}: {error}")
            if error.code not in (400, 403):
                continue
            # Такий клієнт недоступний: більше не питаємо, доки він сам не напише.
            chat = {"username": UNKNOWN}
        client["nick"] = chat.get("username", "")
        await ctx.db.save_nick(client["id"], client["nick"])


def nick_note(client: dict) -> str:
    if client["nick"] in (None, UNKNOWN):
        return "нік невідомий"
    return f"@{client['nick']}" if client["nick"] else "без ніка"


def client_tag(ctx: Context, client: dict, has_orders: bool) -> str:
    """Нік і роль біля номера клієнта.

    Тарологу не показуємо ніки тих, хто лише питав: привітання обіцяє їм анонімність.
    """
    role = ctx.config.role(client["tg_id"])
    hidden = ctx.is_reader and not has_orders and not role
    return ui.tag("" if hidden else nick_note(client), role)


async def send_order(ctx: Context, chat_id: int, order: dict, client: dict) -> None:
    """Особисті дані бачить лише таролог і лише після оплати."""
    is_reader = chat_id == ctx.config.reader_id
    full = is_reader and order["status"] != CLAIMED
    if order["status"] == CLAIMED:
        status = "Очікує підтвердження оплати"
    else:
        status = "Оплачено" if order["price_uah"] else "Замовлення в роботі"
    await load_nicks(ctx, [client])
    nick = nick_note(client)
    text = ui.order_details(order, nick) if full else ui.order_summary(order, nick)
    await ctx.tg.send(
        chat_id, f"<b>{status}</b>\n\n{text}", ui.order_keyboard(order, client, is_reader)
    )
    if full and order["photo_id"]:
        await ctx.tg.call(
            "sendPhoto",
            chat_id=chat_id,
            photo=order["photo_id"],
            caption=f"Фото до замовлення №{order['id']}",
        )


async def payment(ctx: Context, call: dict, order_id: int, confirmed: bool) -> None:
    order = await ctx.db.move_order(order_id, CLAIMED, PAID if confirmed else AWAITING)
    if not order:
        await ctx.tg.answer(call, "Це замовлення вже опрацьовано.", alert=True)
        return
    await ctx.tg.answer(call, "Оплату підтверджено" if confirmed else "Клієнта повідомлено")
    client = await ctx.db.user(order["user_id"])
    result = "✅ Оплату підтверджено" if confirmed else "❌ Оплату не знайдено"
    await ctx.tg.call(
        "editMessageText",
        chat_id=ctx.me,
        message_id=call["message"]["message_id"],
        text=f"<b>{result}</b>\n\n{ui.order_summary(order)}",
        parse_mode="HTML",
        reply_markup=ui.inline([ui.block_button(client)]),
    )
    if confirmed:
        await send_order(ctx, ctx.config.reader_id, order, client)
        text = (
            f"✅ Оплату отримано! Розклад «{ui.q(order['title'])}» вже в роботі. "
            f"Термін: {ui.q(order['term'])}. Відповідь прийде сюди."
        )
        markup = None
    else:
        text = (
            f"Поки що не бачимо оплати за замовлення №{order['id']}. Якщо переказ зроблено, "
            "напиши сюди час і суму платежу.\n\n" + ui.payment_text(order)
        )
        markup = ui.payment_keyboard(ctx.config.jar_url, order)
    try:
        await ctx.tg.send(client["tg_id"], text, markup)
    except TelegramError as error:
        if error.code != 403:
            raise
        await ctx.reply("Клієнт зупинив бота, повідомлення не дійшло.")


# --- клієнти та блокування ---


async def block(ctx: Context, call: dict, user_id: int, blocked: bool) -> None:
    client = await ctx.db.user(user_id)
    if client["tg_id"] in ctx.config.staff_ids:
        await ctx.tg.answer(call, "Адміна й таролога заблокувати не можна.", alert=True)
        return
    client = await ctx.db.set_blocked(user_id, blocked)
    result = "заблоковано" if blocked else "розблоковано"
    await ctx.tg.answer(call, f"Клієнта №{user_id} {result}", alert=True)
    old = call["message"].get("reply_markup")
    new = ui.with_block_state(old, client) if old else None
    if new != old:
        await ctx.tg.call(
            "editMessageReplyMarkup",
            chat_id=ctx.me,
            message_id=call["message"]["message_id"],
            reply_markup=new,
        )


async def clients_page(ctx: Context, page: int) -> dict | None:
    rows = await ctx.db.clients(PAGE + 1, page * PAGE)
    if not rows:
        return None
    shown = rows[:PAGE]
    await load_nicks(ctx, shown)
    tags = [client_tag(ctx, client, has_orders=True) for client in shown]
    return ui.clients_keyboard(shown, tags, page, len(rows) > PAGE)


async def show_clients(ctx: Context) -> None:
    markup = await clients_page(ctx, 0)
    if not markup:
        await ctx.reply("Клієнтів ще немає. Людина з'явиться тут після першого замовлення.")
        return
    await ctx.reply("👥 Клієнти, спершу нові. 🚫 означає «заблоковано».", markup)


async def turn_clients(ctx: Context, call: dict, page: int) -> None:
    await ctx.tg.answer(call)
    markup = await clients_page(ctx, page)
    await ctx.tg.call(
        "editMessageReplyMarkup",
        chat_id=ctx.me,
        message_id=call["message"]["message_id"],
        reply_markup=markup,
    )


async def client_card(ctx: Context, call: dict, user_id: int) -> None:
    await ctx.tg.answer(call)
    client = await ctx.db.user(user_id)
    orders = await ctx.db.count_orders(user_id)
    await load_nicks(ctx, [client])
    tag = client_tag(ctx, client, orders > 0)
    is_staff = client["tg_id"] in ctx.config.staff_ids
    await ctx.reply(
        f"👤 <b>Клієнт №{client['id']}</b>{ui.q(tag)}\nУ боті з {client['created_at'][:10]}\n"
        f"Замовлень: {orders}",
        None if is_staff else ui.inline([ui.block_button(client)]),
    )

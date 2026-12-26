from dataclasses import replace

import pytest
from build_catalog import SOURCE, TARGET, load_catalog, render
from conftest import ADMIN, CLIENT, READER, photo, sqlite_db

from bot import ui
from bot.catalog import Price
from bot.client import parse_birth_date
from bot.context import Config, ConfigError, read_config
from bot.db import AWAITING, DONE, PAID

LIST, ASK = "🃏 Розклади", "💬 Задати питання"


async def place_order(tg, who=CLIENT, question="Його звати <Максим>"):
    await tg.send(who, LIST)
    await tg.press(who, "order:1")
    await tg.send(who, "Олена Коваль")
    await tg.send(who, "7.3.1995")
    await tg.send(who, photo=photo("face"))
    await tg.send(who, question)


async def paid_order(tg):
    await place_order(tg)
    await tg.press(CLIENT, "claim:1")
    await tg.press(READER, "pay:1:ok")


async def test_list_shows_every_reading_and_carousel_turns(tg, catalog):
    await tg.send(CLIENT, LIST)
    text = tg.texts(CLIENT)
    assert all(ui.q(r.title) in text for r in catalog.readings)

    await tg.press(CLIENT, "card:2")
    await tg.press(CLIENT, "card:1")
    await tg.press(CLIENT, "card:6")
    edits = [c for c in tg.to(CLIENT) if c["method"] == "editMessageMedia"]
    assert "Навігатор кохання" in edits[0]["media"]["caption"]
    assert edits[0]["media"]["media"] == "https://bot.test/images/2.jpg"
    assert "Шлях до твого" in edits[2]["media"]["caption"]


def test_cards_fit_telegram_limits(catalog):
    assert len(ui.readings_list(catalog, True)) < 4096
    assert all(len(ui.card_caption(r, True)) <= 1024 for r in catalog.readings)


async def test_order_from_choice_to_answer(tg):
    await place_order(tg)
    pay = tg.to(CLIENT)[-1]
    assert "https://send.monobank.ua/jar/TEST?a=1000&t=TARO-1" in tg.buttons(pay)
    assert not tg.to(READER)

    await tg.press(CLIENT, "claim:1")
    # До оплати особисті дані не показуємо нікому.
    assert "Олена" not in tg.texts(READER) + tg.texts(ADMIN)
    assert "pay:1:ok" in tg.buttons(tg.to(ADMIN)[-1])

    await tg.press(READER, "pay:1:ok")
    assert (await tg.db.order(1))["status"] == PAID
    assert "Олена Коваль" in tg.texts(READER) and "07.03.1995" in tg.texts(READER)
    assert "&lt;Максим&gt;" in tg.texts(READER)
    assert any(c["method"] == "sendPhoto" and c["photo"] == "face" for c in tg.to(READER))
    assert "Олена" not in tg.texts(ADMIN)
    assert "Оплату отримано" in tg.texts(CLIENT)

    tg.clear()
    await tg.forge(READER, "reply:order:1")
    first = await tg.send(READER, "Карти кажуть...")
    second = await tg.send(READER, photo=photo("spread"))
    assert not tg.to(CLIENT)
    await tg.press(READER, "draft:send")
    copied = next(c for c in tg.to(CLIENT) if c["method"] == "copyMessages")
    assert copied["message_ids"] == [first, second]
    assert (await tg.db.order(1))["status"] == DONE


async def test_returning_client_is_not_asked_again(tg):
    await place_order(tg)
    tg.clear()
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "card:2")
    await tg.press(CLIENT, "order:2")
    assert "Олена Коваль" in tg.texts(CLIENT)
    await tg.press(CLIENT, "profile:ok")
    await tg.press(CLIENT, "question:skip")
    order = await tg.db.order(2)
    assert (order["full_name"], order["photo_id"], order["question"]) == (
        "Олена Коваль",
        "face",
        None,
    )


async def test_profile_can_be_changed(tg):
    await place_order(tg)
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "card:2")
    await tg.press(CLIENT, "order:2")
    await tg.press(CLIENT, "profile:edit")
    await tg.send(CLIENT, "Олена")
    await tg.send(CLIENT, "Олена Шевченко-Коваль")
    await tg.send(CLIENT, "31.02.1995")
    await tg.send(CLIENT, "01.02.1995")
    await tg.press(CLIENT, "photo:skip")
    user = await tg.db.user(1)
    assert (user["full_name"], user["birth_date"], user["photo_id"]) == (
        "Олена Шевченко-Коваль",
        "01.02.1995",
        None,
    )


async def test_missing_payment_returns_order_to_client(tg):
    await place_order(tg)
    await tg.press(CLIENT, "claim:1")
    await tg.press(ADMIN, "pay:1:no")
    assert (await tg.db.order(1))["status"] == AWAITING
    # Друга людина натискає стару кнопку: статус не змінюється.
    await tg.press(READER, "pay:1:ok")
    assert (await tg.db.order(1))["status"] == AWAITING
    await tg.press(CLIENT, "claim:1")
    await tg.press(READER, "pay:1:ok")
    assert (await tg.db.order(1))["status"] == PAID


async def test_question_is_anonymous_and_answered(tg):
    await tg.send(CLIENT, "Чи варто міняти роботу?")
    assert "Чи варто міняти роботу?" in tg.texts(READER)
    assert "olena_k" not in tg.texts(READER) and "Секретне" not in tg.texts(READER)
    assert str(CLIENT) not in tg.texts(READER)
    await tg.press(READER, "reply:user:1")
    await tg.send(READER, "Так")
    await tg.press(READER, "draft:send")
    assert any(c["method"] == "copyMessages" for c in tg.to(CLIENT))


async def test_long_and_media_questions_keep_client_number(tg):
    await tg.send(CLIENT, "а" * 4090)
    await tg.send(CLIENT, photo=photo("q"), caption="глянь")
    copies = [c for c in tg.to(READER) if c["method"] == "copyMessage"]
    assert len(copies) == 2
    assert "клієнт №1" in tg.texts(READER)
    assert "клієнт №1" in copies[1]["caption"] and "глянь" in copies[1]["caption"]


@pytest.mark.parametrize("staff", [READER, ADMIN])
async def test_both_staff_can_block_and_unblock(tg, staff):
    await place_order(tg)
    await tg.send(staff, "👥 Клієнти")
    await tg.press(staff, "client:1")
    await tg.press(staff, "block:1:1")
    assert (await tg.db.user(1))["blocked"]
    tg.clear()
    await tg.send(CLIENT, "агов")
    assert not tg.calls

    await tg.forge(staff, "client:1")
    await tg.press(staff, "block:1:0")
    await tg.send(CLIENT, "агов")
    assert "агов" in tg.texts(READER)


async def test_clients_list_includes_staff(tg):
    for who in (READER, CLIENT, ADMIN):
        await place_order(tg, who)
    await tg.send(ADMIN, "👥 Клієнти")
    rows = tg.to(ADMIN)[-1]["reply_markup"]["inline_keyboard"]
    labels = [row[0]["text"] for row in rows]
    assert labels == [
        "Клієнт №3 (без ніка, адмін)",
        "Клієнт №2 (@olena_k)",
        "Клієнт №1 (без ніка, таролог)",
    ]

    await tg.press(ADMIN, "client:1")
    assert not tg.buttons(tg.to(ADMIN)[-1])
    await tg.forge(ADMIN, "block:1:1")
    assert not (await tg.db.user(1))["blocked"]


async def test_client_cannot_use_staff_buttons(tg):
    await place_order(tg)
    await tg.press(CLIENT, "claim:1")
    for data in ("pay:1:ok", "block:1:1", "reply:user:1", "client:1"):
        await tg.forge(CLIENT, data)
    assert (await tg.db.order(1))["status"] == "payment_claimed"
    assert not (await tg.db.user(1))["blocked"]
    await tg.forge(ADMIN, "reply:order:1")
    assert "Пиши розклад" not in tg.texts(ADMIN)


async def test_client_cannot_claim_foreign_order(tg):
    await place_order(tg)
    await tg.forge(101, "claim:1")
    assert (await tg.db.order(1))["status"] == AWAITING


async def test_reader_learns_when_client_left(tg):
    await paid_order(tg)
    await tg.press(READER, "reply:order:1")
    await tg.send(READER, "Розклад")
    tg.dead_chats.add(CLIENT)
    await tg.press(READER, "draft:send")
    assert "Не надіслано" in tg.texts(READER)
    assert (await tg.db.order(1))["status"] == PAID


async def test_express_is_offered_once_priced(tg, catalog):
    first = replace(catalog.readings[0], express=Price(2000, 40))
    tg.catalog = replace(catalog, readings=(first, *catalog.readings[1:]))
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "order:1")
    await tg.press(CLIENT, "format:express")
    await tg.send(CLIENT, "Олена Коваль")
    await tg.send(CLIENT, "07.03.1995")
    await tg.press(CLIENT, "photo:skip")
    await tg.press(CLIENT, "question:skip")
    order = await tg.db.order(1)
    assert (order["price_uah"], order["express"]) == (2000, 1)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("7.3.1995", "07.03.1995"),
        ("07/03/1995", "07.03.1995"),
        ("31.02.1995", None),
        ("07.03.2999", None),
        ("вчора", None),
    ],
)
def test_birth_date(raw, expected):
    assert parse_birth_date(raw) == expected


async def test_unpriced_reading_cannot_be_finished(tg, catalog):
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "order:1")
    tg.catalog = replace(catalog, readings=catalog.readings[1:])
    await tg.send(CLIENT, "Олена Коваль")
    await tg.send(CLIENT, "07.03.1995")
    await tg.press(CLIENT, "photo:skip")
    await tg.press(CLIENT, "question:skip")
    assert "вже немає" in tg.texts(CLIENT)
    assert await tg.db.order(1) is None


async def test_draft_survives_menu_press(tg):
    await tg.send(CLIENT, "Питання")
    await tg.press(READER, "reply:user:1")
    await tg.send(READER, "Перша частина")
    await tg.send(READER, "👥 Клієнти")
    await tg.press(READER, "draft:send")
    copied = next(c for c in tg.to(CLIENT) if c["method"] == "copyMessages")
    assert len(copied["message_ids"]) == 1


async def test_free_order_skips_payment(tg):
    tg.config = Config("1:TEST", READER, ADMIN, "", payments=False)
    assert "Усе готово" in await tg.setup()
    await tg.send(CLIENT, "/start")
    await tg.send(CLIENT, "🔮 Як все відбувається")
    await tg.send(CLIENT, "💰 Прайс")
    await place_order(tg)

    assert (await tg.db.order(1))["status"] == PAID
    seen = tg.texts(CLIENT) + tg.texts(READER) + tg.texts(ADMIN)
    assert not any(word in seen for word in ("грн", "€", "оплат", "Оплат", "Monobank", "TARO"))
    assert "💰 Прайс" not in str([c.get("reply_markup") for c in tg.to(CLIENT)])
    assert "прийнято" in tg.texts(CLIENT)
    assert "Олена Коваль" in tg.texts(READER) and "Олена" not in tg.texts(ADMIN)
    assert "block:1:1" in tg.buttons(tg.to(ADMIN)[-1])

    await tg.press(READER, "reply:order:1")
    await tg.send(READER, "Карти кажуть...")
    await tg.press(READER, "draft:send")
    assert (await tg.db.order(1))["status"] == DONE


async def test_orders_list_shows_client_nick(tg):
    tg.config = Config("1:TEST", READER, ADMIN, "", payments=False)
    await place_order(tg)
    for staff in (READER, ADMIN):
        tg.clear()
        await tg.send(staff, "📋 Замовлення")
        assert "клієнт №1 (@olena_k)" in tg.texts(staff)

    tg.nicks.clear()
    await tg.send(CLIENT, "/start")
    await tg.send(ADMIN, "📋 Замовлення")
    assert "клієнт №1 (без ніка)" in tg.texts(ADMIN)


async def test_old_database_gets_nicks(tg):
    tg.db = sqlite_db(legacy=True)
    await tg.db.create_schema()
    for tg_id in range(CLIENT, CLIENT + 5):
        await tg.db._run("INSERT INTO users (tg_id, created_at) VALUES (?, '2026-12-24')", tg_id)
        user = await tg.db._one("SELECT * FROM users WHERE tg_id = ?", tg_id)
        user |= {"full_name": "Олена Коваль", "birth_date": "07.03.1995"}
        await tg.db.create_order(user, tg.catalog.readings[0], False, None, payments=False)
    tg.nicks[CLIENT + 4] = "ira"
    tg.dead_chats.add(CLIENT + 3)

    await tg.send(ADMIN, "👥 Клієнти")
    first = str(tg.to(ADMIN)[-1])
    assert "№5 (@ira)" in first and "№4 (нік невідомий)" in first and "№3 (без ніка)" in first
    # Решту бот дізнається наступного разу, щоб не перевищити ліміт Cloudflare.
    assert "№1 (нік невідомий)" in first
    await tg.send(ADMIN, "👥 Клієнти")
    second = str(tg.to(ADMIN)[-1])
    assert "№1 (@olena_k)" in second and "№4 (нік невідомий)" in second


async def test_client_is_someone_who_ordered(tg):
    tg.config = Config("1:TEST", READER, ADMIN, "", payments=False)
    await tg.send(CLIENT, "Чи варто міняти роботу?")
    for staff in (READER, ADMIN):
        await tg.send(staff, "👥 Клієнти")
        assert "Клієнтів ще немає" in tg.texts(staff)
        assert "olena_k" not in str(tg.to(staff))

    await place_order(tg)
    for staff in (READER, ADMIN):
        await tg.send(staff, "👥 Клієнти")
        assert tg.buttons(tg.to(staff)[-1]) == ["client:1"]
        await tg.press(staff, "client:1")
        assert "Клієнт №1</b> (@olena_k)" in tg.texts(staff)


async def test_free_mode_ignores_express(tg, catalog):
    tg.config = Config("1:TEST", READER, ADMIN, "", payments=False)
    first = replace(catalog.readings[0], express=Price(2000, 40))
    tg.catalog = replace(catalog, readings=(first, *catalog.readings[1:]))
    await place_order(tg)
    order = await tg.db.order(1)
    assert (order["express"], order["price_uah"], order["term"]) == (0, 0, "1 доба")


async def test_only_id_works_until_configured(tg):
    tg.config = Config("1:TEST", None, None, "")
    await tg.send(CLIENT, "/id")
    assert str(CLIENT) in tg.texts(CLIENT)
    await tg.send(CLIENT, "/start")
    assert "ще налаштовується" in tg.texts(CLIENT)
    assert "READER_ID, ADMIN_ID, JAR_URL" in await tg.setup()


async def test_setup_protects_webhook(tg):
    assert "Усе готово" in await tg.setup()
    hook = next(c for c in tg.calls if c["method"] == "setWebhook")
    assert hook["url"] == "https://bot.test/webhook"
    assert hook["secret_token"] == tg.config.webhook_secret


def test_config_errors_are_explained():
    with pytest.raises(ConfigError):
        read_config({}.get)
    with pytest.raises(ConfigError):
        read_config({"BOT_TOKEN": "1:x", "READER_ID": "@olena"}.get)
    with pytest.raises(ConfigError):
        read_config({"BOT_TOKEN": "1:x", "PAYMENTS": "ні"}.get)
    assert not read_config({"BOT_TOKEN": "1:x", "PAYMENTS": "off"}.get).payments
    with pytest.raises(ConfigError):
        read_config({"BOT_TOKEN": "1:x", "JAR_URL": "https://example.com"}.get)


def test_catalog_file_matches_excel():
    fresh = render(load_catalog(SOURCE))
    assert TARGET.read_text(encoding="utf-8") == fresh, "Запусти python tools/build_catalog.py"

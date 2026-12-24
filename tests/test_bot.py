from dataclasses import replace

import pytest
from aiogram.methods import CopyMessage, CopyMessages, EditMessageMedia, SendPhoto
from aiogram.types import FSInputFile
from conftest import ADMIN, CLIENT, READER, photo

from bot import ui
from bot.catalog import Price
from bot.client import parse_birth_date
from bot.config import ConfigError, load_config
from bot.db import AWAITING, DONE, PAID

LIST, ASK = "🃏 Розклади", "💬 Задати питання"


async def place_order(tg, question="Його звати <Максим>"):
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "order:1")
    await tg.send(CLIENT, "Олена Коваль")
    await tg.send(CLIENT, "7.3.1995")
    await tg.send(CLIENT, photo=photo("face"))
    await tg.send(CLIENT, question)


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
    edits = [c for c in tg.to(CLIENT) if isinstance(c, EditMessageMedia)]
    assert "Навігатор кохання" in edits[0].media.caption
    assert isinstance(edits[0].media.media, FSInputFile)
    # Перша картка вже вантажилась, тому йде за file_id.
    assert isinstance(edits[1].media.media, str)
    assert "Шлях до твого" in edits[2].media.caption


def test_cards_fit_telegram_limits(catalog):
    assert len(ui.readings_list(catalog)) < 4096
    assert all(len(ui.card_caption(r)) <= 1024 for r in catalog.readings)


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
    assert tg.db.order(1)["status"] == PAID
    assert "Олена Коваль" in tg.texts(READER) and "07.03.1995" in tg.texts(READER)
    assert "&lt;Максим&gt;" in tg.texts(READER)
    assert any(isinstance(c, SendPhoto) and c.photo == "face" for c in tg.to(READER))
    assert "Олена" not in tg.texts(ADMIN)
    assert "Оплату отримано" in tg.texts(CLIENT)

    tg.clear()
    await tg.forge(READER, "reply:order:1")
    first = await tg.send(READER, "Карти кажуть...")
    second = await tg.send(READER, photo=photo("spread"))
    assert not tg.to(CLIENT)
    await tg.press(READER, "draft:send")
    copied = next(c for c in tg.to(CLIENT) if isinstance(c, CopyMessages))
    assert copied.message_ids == [first, second]
    assert tg.db.order(1)["status"] == DONE


async def test_returning_client_is_not_asked_again(tg):
    await place_order(tg)
    tg.clear()
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "card:2")
    await tg.press(CLIENT, "order:2")
    assert "Олена Коваль" in tg.texts(CLIENT)
    await tg.press(CLIENT, "profile:ok")
    await tg.press(CLIENT, "question:skip")
    order = tg.db.order(2)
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
    user = tg.db.user(1)
    assert (user["full_name"], user["birth_date"], user["photo_id"]) == (
        "Олена Шевченко-Коваль",
        "01.02.1995",
        None,
    )


async def test_missing_payment_returns_order_to_client(tg):
    await place_order(tg)
    await tg.press(CLIENT, "claim:1")
    await tg.press(ADMIN, "pay:1:no")
    assert tg.db.order(1)["status"] == AWAITING
    # Друга людина натискає стару кнопку: статус не змінюється.
    await tg.press(READER, "pay:1:ok")
    assert tg.db.order(1)["status"] == AWAITING
    await tg.press(CLIENT, "claim:1")
    await tg.press(READER, "pay:1:ok")
    assert tg.db.order(1)["status"] == PAID


async def test_question_is_anonymous_and_answered(tg):
    await tg.send(CLIENT, "Чи варто міняти роботу?")
    assert "Чи варто міняти роботу?" in tg.texts(READER)
    assert "ecret" not in tg.texts(READER) and "Секретне" not in tg.texts(READER)
    assert str(CLIENT) not in tg.texts(READER)
    await tg.press(READER, "reply:user:1")
    await tg.send(READER, "Так")
    await tg.press(READER, "draft:send")
    assert any(isinstance(c, CopyMessages) for c in tg.to(CLIENT))


async def test_long_and_media_questions_keep_client_number(tg):
    await tg.send(CLIENT, "а" * 4090)
    await tg.send(CLIENT, photo=photo("q"), caption="глянь")
    copies = [c for c in tg.to(READER) if isinstance(c, CopyMessage)]
    assert len(copies) == 2
    assert "клієнт №1" in tg.texts(READER)
    assert "клієнт №1" in copies[1].caption and "глянь" in copies[1].caption


@pytest.mark.parametrize("staff", [READER, ADMIN])
async def test_both_staff_can_block_and_unblock(tg, staff):
    await tg.send(CLIENT, "/start")
    await tg.send(staff, "👥 Клієнти")
    await tg.press(staff, "client:1")
    await tg.press(staff, "block:1:1")
    assert tg.db.user(1)["blocked"]
    tg.clear()
    await tg.send(CLIENT, "агов")
    assert not tg.session.calls

    await tg.forge(staff, "client:1")
    await tg.press(staff, "block:1:0")
    await tg.send(CLIENT, "агов")
    assert "агов" in tg.texts(READER)


async def test_client_cannot_use_staff_buttons(tg):
    await place_order(tg)
    await tg.press(CLIENT, "claim:1")
    for data in ("pay:1:ok", "block:1:1", "reply:user:1", "client:1"):
        await tg.forge(CLIENT, data)
    assert tg.db.order(1)["status"] == "payment_claimed"
    assert not tg.db.user(1)["blocked"]
    await tg.forge(ADMIN, "reply:order:1")
    assert "Пиши розклад" not in tg.texts(ADMIN)


async def test_client_cannot_claim_foreign_order(tg):
    await place_order(tg)
    await tg.forge(101, "claim:1")
    assert tg.db.order(1)["status"] == AWAITING


async def test_reader_learns_when_client_left(tg):
    await paid_order(tg)
    await tg.press(READER, "reply:order:1")
    await tg.send(READER, "Розклад")
    tg.session.dead_chats.add(CLIENT)
    await tg.press(READER, "draft:send")
    assert "Не надіслано" in tg.texts(READER)
    assert tg.db.order(1)["status"] == PAID


async def test_express_is_offered_once_priced(tg, catalog):
    first = replace(catalog.readings[0], express=Price(2000, 40))
    tg.dp.workflow_data["catalog"] = replace(catalog, readings=(first, *catalog.readings[1:]))
    await tg.send(CLIENT, LIST)
    await tg.press(CLIENT, "order:1")
    await tg.press(CLIENT, "format:express")
    await tg.send(CLIENT, "Олена Коваль")
    await tg.send(CLIENT, "07.03.1995")
    await tg.press(CLIENT, "photo:skip")
    await tg.press(CLIENT, "question:skip")
    order = tg.db.order(1)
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


def test_db_path_comes_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("BOT_TOKEN", "1:TEST")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "bot.db"))
    assert load_config().db_path == tmp_path / "bot.db"
    monkeypatch.setenv("DB_PATH", str(tmp_path / "missing" / "bot.db"))
    with pytest.raises(ConfigError):
        load_config()

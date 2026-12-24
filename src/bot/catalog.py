"""Структура каталогу. Дані лежать у catalog_data.py, який створює tools/build_catalog.py."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    uah: int
    eur: int | None

    def __str__(self) -> str:
        return f"{self.uah} грн" + (f" ({self.eur} €)" if self.eur else "")


@dataclass(frozen=True)
class Reading:
    no: int
    title: str
    about: str
    questions: tuple[str, ...]
    price: Price
    term: str
    express: Price | None
    image: str


@dataclass(frozen=True)
class Button:
    label: str
    text: str
    free_text: str | None = None  # текст на час, коли оплату вимкнено

    def shown(self, payments: bool) -> str:
        return self.text if payments or not self.free_text else self.free_text


@dataclass(frozen=True)
class Catalog:
    readings: tuple[Reading, ...]
    start: Button
    price: Button
    how: Button
    list: Button
    ask: Button

    def get(self, no: int) -> Reading | None:
        return next((r for r in self.readings if r.no == no), None)

    @property
    def menu_labels(self) -> tuple[str, ...]:
        return (self.price.label, self.how.label, self.list.label, self.ask.label)

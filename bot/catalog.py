"""Розклади, ціни та тексти кнопок з Excel-файлу."""

from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook

READINGS_SHEET = "Розклади"
BUTTONS_SHEET = "Кнопки"

COL_NO = "№ з/п"
COL_TITLE = "Найменування послуги"
COL_ABOUT = "Короткий опис"
COL_QUESTIONS = "На які питання дає відповіді"
COL_UAH = "Ціна грн."
COL_EUR = "Ціна євро"
COL_TERM = "Термін виконання"
COL_EXPRESS_UAH = "Експрес грн."
COL_EXPRESS_EUR = "Експрес євро"
REQUIRED = (COL_NO, COL_TITLE, COL_ABOUT, COL_QUESTIONS, COL_UAH, COL_EUR, COL_TERM)


class CatalogError(Exception):
    """Excel-файл заповнено не так, як очікує бот."""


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


@dataclass(frozen=True)
class Button:
    label: str
    text: str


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


def _amount(value, where: str, required: bool = True) -> int | None:
    if value is None and not required:
        return None
    try:
        number = float(value)
        if number <= 0 or number != int(number):
            raise ValueError
    except (TypeError, ValueError):
        raise CatalogError(f"{where}: ціна має бути цілим числом більше нуля.") from None
    return int(number)


def _load_readings(ws) -> tuple[Reading, ...]:
    rows = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(rows, ())]
    col = {name: i for i, name in enumerate(header) if name}
    if absent := [name for name in REQUIRED if name not in col]:
        raise CatalogError(f"Аркуш «{ws.title}»: немає колонок {', '.join(absent)}.")

    # Розклад займає кілька рядків: номер стоїть лише в першому, далі йдуть питання.
    blocks: list[tuple[dict, list[str]]] = []
    for row in rows:
        cells = {name: row[i] for name, i in col.items()}
        if cells[COL_NO] is not None:
            blocks.append((cells, []))
        if blocks and cells[COL_QUESTIONS]:
            blocks[-1][1].append(str(cells[COL_QUESTIONS]).strip())
    if not blocks:
        raise CatalogError(f"Аркуш «{ws.title}»: немає жодного розкладу.")

    readings = []
    for cells, questions in blocks:
        no = int(cells[COL_NO])
        where = f"Розклад №{no}"
        for name in (COL_TITLE, COL_ABOUT, COL_TERM):
            if not cells[name]:
                raise CatalogError(f"{where}: не заповнено «{name}».")
        express_uah = _amount(cells.get(COL_EXPRESS_UAH), where, required=False)
        express_eur = _amount(cells.get(COL_EXPRESS_EUR), where, required=False)
        readings.append(
            Reading(
                no=no,
                title=str(cells[COL_TITLE]).strip(),
                about=str(cells[COL_ABOUT]).strip(),
                questions=tuple(questions),
                price=Price(
                    _amount(cells[COL_UAH], where),
                    _amount(cells[COL_EUR], where, required=False),
                ),
                term=str(cells[COL_TERM]).strip(),
                express=Price(express_uah, express_eur) if express_uah else None,
            )
        )
    if len({r.no for r in readings}) != len(readings):
        raise CatalogError(f"Аркуш «{ws.title}»: номери розкладів повторюються.")
    return tuple(readings)


def _load_buttons(ws) -> list[Button]:
    buttons = [
        Button(str(label).strip(), str(text).strip())
        for label, text, *_ in ws.iter_rows(min_row=2, values_only=True)
        if label and text
    ]
    if len(buttons) != 5:
        raise CatalogError(
            f"Аркуш «{ws.title}»: має бути 5 рядків у такому порядку: "
            "/start, прайс, як все відбувається, розклади, задати питання."
        )
    return buttons


def load_catalog(path: Path) -> Catalog:
    wb = load_workbook(path, data_only=True)
    for name in (READINGS_SHEET, BUTTONS_SHEET):
        if name not in wb.sheetnames:
            raise CatalogError(f"У файлі {path.name} немає аркуша «{name}».")
    return Catalog(_load_readings(wb[READINGS_SHEET]), *_load_buttons(wb[BUTTONS_SHEET]))

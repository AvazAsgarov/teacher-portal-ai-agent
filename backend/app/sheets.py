"""Read a teacher's Excel score file without trusting it.

The layout is free: `sheet_text` shows the sheet with cell addresses, the model answers
with a `ColumnMap`, and `extract` copies the values from those cells. No value of the
file passes through the model.
"""

import io
import json
import math
import re
import zipfile
from dataclasses import dataclass
from typing import Any, Literal

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from pydantic import BaseModel

MAX_BYTES = 2 * 1024 * 1024
MAX_UNZIPPED = 20 * 1024 * 1024
MAX_ROWS = 500
MAX_COLUMNS = 30
_SHEET_ROWS = 1_048_576  # the most an Excel sheet can have
_MAX_VISITED = 5_000_000  # cells walked through, empty ones included
_CHUNK = 64 * 1024
_MAX_TEXT = 100  # characters of one cell shown to the model
_MAX_SHEET_TEXT = 60_000
_ABSENT = {"", "-", "–", "—", "q/b", "qb", "q.b", "q.b."}
# Parts of a number format that are shown as they are: "text", \x, _x and *x.
_LITERAL = re.compile(r'"[^"]*"|[\\_*].')
_NUMBER = re.compile(r"-?\d+([.,]\d+)?")

_DAMAGED = "Fayl oxunmadı: o, Excel (.xlsx) faylı deyil və ya zədələnib."
_LOCKED = "Bu fayl parolla qorunub və ya köhnə .xls formatındadır. Parolsuz .xlsx kimi saxlayın."


class BadFile(Exception):
    """The file cannot be read. The message is shown to the teacher."""


class ColumnError(ValueError):
    """The columns given by the model do not fit the sheet. The message is for the model."""


@dataclass(frozen=True)
class Cell:
    value: object
    formula: bool = False  # a formula whose result is not stored in the file
    percent: bool = False


@dataclass(frozen=True)
class Table:
    """The non-empty cells of one sheet by (row, column), both counted from 1."""

    sheet: str
    cells: dict[tuple[int, int], Cell]
    other_sheets: tuple[str, ...] = ()  # other visible sheets that are filled; they are not read


class ColumnMap(BaseModel):
    name_col: str
    surname_col: str | None = None
    score_col: str
    note_col: str | None = None
    first_row: int
    last_row: int


@dataclass(frozen=True)
class RawRow:
    row: int
    name: str
    score: float | None
    note: str
    problem: Literal["formula", "out_of_range"] | None
    raw_score: str


def _safe_copy(data: bytes) -> bytes:
    """Unzip into a new archive, counting the bytes really produced.

    The sizes a zip declares may be false, and openpyxl unzips whole entries at once, so it
    is only given this copy.
    """
    if len(data) > MAX_BYTES:
        raise BadFile("Fayl 2 MB-dan böyükdür.")
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise BadFile(_LOCKED)
    copy = io.BytesIO()
    produced = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(copy, "w") as new:
            entries = old.infolist()
            if any(entry.flag_bits & 1 for entry in entries):
                raise BadFile(_LOCKED)
            if len({entry.filename for entry in entries}) != len(entries):
                raise BadFile(_DAMAGED)
            for entry in entries:
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise BadFile(_DAMAGED)
                with old.open(entry) as source, new.open(entry.filename, "w") as target:
                    while chunk := source.read(_CHUNK):
                        produced += len(chunk)
                        if produced > MAX_UNZIPPED:
                            raise BadFile("Fayl açıldıqda 20 MB-dan böyük olur.")
                        target.write(chunk)
    except BadFile:
        raise
    except Exception as error:
        raise BadFile(_DAMAGED) from error
    return copy.getvalue()


def _read_cells(formulas: Any, values: Any) -> dict[tuple[int, int], Cell]:
    # The size a file declares for a sheet may be wrong, so it is ignored.
    formulas.reset_dimensions()
    values.reset_dimensions()
    cells: dict[tuple[int, int], Cell] = {}
    visited = 0
    pairs = zip(formulas.iter_rows(), values.iter_rows(), strict=True)
    for row, (formula_row, value_row) in enumerate(pairs, start=1):
        visited += 1 + len(formula_row)
        if row > _SHEET_ROWS or visited > _MAX_VISITED:
            raise BadFile(_DAMAGED)
        for column, (source, stored) in enumerate(zip(formula_row, value_row, strict=True), 1):
            if source.value is None or source.value == "":
                continue
            if row > MAX_ROWS:
                raise BadFile(f"Faylda {MAX_ROWS}-dən çox sətir var.")
            if column > MAX_COLUMNS:
                raise BadFile(f"Faylda {MAX_COLUMNS}-dan çox sütun var.")
            cells[row, column] = Cell(
                value=stored.value,
                formula=source.data_type == "f" and stored.value is None,
                percent="%" in _LITERAL.sub("", str(stored.number_format)),
            )
    return cells


def _other_filled(others: list[Any]) -> tuple[str, ...]:
    """The names of the sheets with any value. One too large to walk through counts as filled."""
    names: list[str] = []
    visited = 0
    for sheet in others:
        sheet.reset_dimensions()
        for row in sheet.iter_rows():
            visited += 1 + len(row)
            if visited > _MAX_VISITED or any(cell.value not in (None, "") for cell in row):
                names.append(sheet.title)
                break
    return tuple(names)


def read_table(data: bytes) -> Table:
    """Read the sheet that was open when the file was saved, or else the first filled one."""
    data = _safe_copy(data)
    try:
        # Read-only mode does not expand merged ranges, which may be arbitrarily large.
        formulas = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheets = formulas.worksheets
        active = formulas.active
        if active in sheets:
            sheets = [active, *(s for s in sheets if s is not active)]
        visible = [s for s in sheets if s.sheet_state == "visible"]
        for index, sheet in enumerate(visible):
            cells = _read_cells(sheet, values[sheet.title])
            if cells:
                return Table(sheet.title, cells, _other_filled(visible[index + 1 :]))
    except BadFile:
        raise
    except Exception as error:  # openpyxl fails in many ways on a damaged file
        raise BadFile(_DAMAGED) from error
    raise BadFile("Faylda heç bir məlumat yoxdur.")


def _text(cell: Cell | None) -> str:
    """The value on one line, so that a cell cannot look like another line of the sheet."""
    if cell is None or cell.value is None:
        return ""
    value = cell.value
    if isinstance(value, float):
        if cell.percent:
            value = round(value * 100, 6)
        if value.is_integer():
            value = int(value)
    elif cell.percent and type(value) is int:
        value *= 100
    return " ".join(str(value).split())


def sheet_text(table: Table) -> str:
    """Every non-empty cell with its address, one line per row. Text values are quoted."""
    lines: dict[int, list[str]] = {}
    for (row, column), cell in sorted(table.cells.items()):
        if cell.formula:
            shown = "<formula>"
        else:
            text = _text(cell)
            shown = text[:_MAX_TEXT]
            if isinstance(cell.value, str):
                shown = json.dumps(shown, ensure_ascii=False)
            if len(text) > _MAX_TEXT:
                shown += "[cut]"
        lines.setdefault(row, []).append(f"{get_column_letter(column)}{row}={shown}")

    kept: list[str] = []
    length = 0
    for row, parts in lines.items():
        line = " ".join(parts)
        length += len(line) + 1
        if length > _MAX_SHEET_TEXT - 100:  # room for the mark
            kept.append(f"[cut: rows {row} to {max(lines)} are not shown]")
            break
        kept.append(line)
    return "\n".join(kept)


def _column(letters: str) -> int:
    if re.fullmatch(r"[A-Za-z]{1,2}", letters):
        number = column_index_from_string(letters.upper())
        if number <= MAX_COLUMNS:
            return number
    raise ColumnError(f"'{letters}' is not a column of the sheet (A to AD).")


def _score(cell: Cell | None) -> tuple[float | None, Literal["formula", "out_of_range"] | None]:
    if cell is None:
        return None, None
    if cell.formula:
        return None, "formula"
    text = _text(cell)
    if text.lower() in _ABSENT:
        return None, None
    number = text.removesuffix("%").strip()
    if isinstance(cell.value, bool) or not _NUMBER.fullmatch(number):
        return None, "out_of_range"  # unreadable: never a silent blank
    score = float(number.replace(",", "."))
    if math.isfinite(score) and 0 <= score <= 100:
        return score, None
    return score, "out_of_range"


def extract(table: Table, columns: ColumnMap) -> list[RawRow]:
    """Copy the pupils' rows. A row with neither a name nor a score is left out.

    A score with a problem must not be saved as it is, even when `score` holds a number.
    """
    if not 1 <= columns.first_row <= columns.last_row:
        raise ColumnError("first_row must be at least 1 and not after last_row.")
    name_cols = [_column(c) for c in (columns.name_col, columns.surname_col) if c]
    score_col = _column(columns.score_col)
    note_col = _column(columns.note_col) if columns.note_col else None
    if score_col in name_cols:
        raise ColumnError("The name and the score cannot be in the same column.")

    found: list[RawRow] = []
    for row in range(columns.first_row, min(columns.last_row, MAX_ROWS) + 1):
        name_cells = [table.cells.get((row, c)) for c in name_cols]
        name = " ".join(filter(None, map(_text, name_cells)))
        score_cell = table.cells.get((row, score_col))
        score, problem = _score(score_cell)
        if any(cell and cell.formula for cell in name_cells):
            problem = "formula"
        if not name and not _text(score_cell) and problem is None:
            continue
        note = _text(table.cells.get((row, note_col))) if note_col else ""
        found.append(RawRow(row, name, score, note, problem, _text(score_cell)))

    names = [r.name for r in found if r.name]
    if not names and not any(r.problem == "formula" for r in found):
        raise ColumnError("The name column holds no names in these rows.")
    if sum(not any(c.isalpha() for c in name) for name in names) * 2 > len(names):
        raise ColumnError("The name column holds numbers, not names.")
    if names and not any(r.raw_score or r.problem == "formula" for r in found):
        raise ColumnError("The score column is empty in every one of these rows.")
    filled = [r for r in found if r.raw_score.lower() not in _ABSENT or r.problem == "formula"]
    if filled and all(r.score is None and r.problem != "formula" for r in filled):
        raise ColumnError("The score column holds no numbers.")
    return found

import io
import re
import tracemalloc
import zipfile
from datetime import datetime

import pytest
from conftest import CLASS_7B
from openpyxl import Workbook

from app import sheets
from app.sheets import BadFile, ColumnError, ColumnMap, RawRow
from sample_files import make_files

NAMES_7B = [f"{s.first_name} {s.last_name}" for s in CLASS_7B]


def book(rows: list[list[object]]) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    return saved(workbook)


def saved(workbook: Workbook) -> bytes:
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def columns(
    name: str = "A", score: str = "B", first: int = 1, last: int = 500, **kw: str
) -> ColumnMap:
    return ColumnMap(name_col=name, score_col=score, first_row=first, last_row=last, **kw)


def read_rows(data: bytes, mapping: ColumnMap) -> list[RawRow]:
    return sheets.extract(sheets.read_table(data), mapping)


def rezip(data: bytes, change: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            new.writestr(name, change.get(name, old.read(name)))
        for name in change.keys() - set(old.namelist()):
            new.writestr(name, change[name], compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


def test_mixed_file() -> None:
    found = read_rows(make_files.mixed(), columns("B", "C", 2, 17, note_col="D"))
    assert len(found) == 16
    assert [(r.score, r.raw_score, r.problem) for r in found if r.problem] == [
        (105.0, "105", "out_of_range")
    ]
    names = [r.name for r in found]
    assert len([n for n in names if n in NAMES_7B]) == 14  # 13 good and the one with 105
    assert len([n for n in NAMES_7B if n not in names]) == 2  # missing and misspelled
    assert any("təlimat" in r.note for r in found)


def test_clean_and_wrong_class_files() -> None:
    clean = read_rows(make_files.clean(), columns("B", "C", 2, 17))
    assert [r.name for r in clean] == NAMES_7B
    assert not any(r.problem for r in clean)
    other = read_rows(make_files.wrong_class(), columns("B", "C", 2, 17))
    assert not {r.name for r in other} & set(NAMES_7B)


def test_committed_sample_files_are_readable() -> None:
    for name in make_files.SAMPLE_FILES:
        assert sheets.read_table((make_files.FOLDER / name).read_bytes()).cells


def test_title_extra_column_and_comma_decimals() -> None:
    found = read_rows(make_files.titled(), columns("B", "E", 4, 6, surname_col="C"))
    assert found[0] == RawRow(4, "Nihad Süleymanov", 87.5, "", None, "87,5")
    assert [(r.score, r.problem) for r in found[1:]] == [(None, None), (None, None)]


def test_journal_layout() -> None:
    found = read_rows(make_files.journal(), columns("B", "H", 5, 8, note_col="I"))
    assert [r.name for r in found][0] == "Süleymanov Nihad"
    assert [r.score for r in found] == [92.0, None, None, 0.0]
    assert [r.raw_score for r in found] == ["92", "q/b", "-", "0"]


def test_offset_table_with_percent_cells() -> None:
    found = read_rows(make_files.offset(), columns("E", "F", 6, 7, surname_col="D"))
    assert [(r.name, r.score) for r in found] == [
        ("Nihad Süleymanov", 76.0),
        ("Leyla Qasımova", 100.0),
    ]


def test_sheet_text_has_addresses_and_one_line_per_row() -> None:
    text = sheets.sheet_text(sheets.read_table(make_files.offset()))
    assert 'D5="Soyad"' in text and 'E6="Nihad"' in text and "F6=76" in text
    injected = sheets.sheet_text(sheets.read_table(book([["a\nB9=100", 87.5]])))
    assert injected == 'A1="a B9=100" B1=87.5'


@pytest.mark.parametrize("value", ["abc", -1, "1e2", True, datetime(2027, 1, 1), "101"])
def test_unreadable_or_impossible_score_is_not_a_blank(value: object) -> None:
    found = read_rows(book([["Ad Bir", 50], ["Ad İki", value]]), columns())
    assert found[1].problem == "out_of_range" and found[1].raw_score


def test_formula_with_and_without_a_stored_result() -> None:
    data = book([["Ad Bir", "=40+2"]])
    (row,) = read_rows(data, columns())
    assert (row.score, row.problem) == (None, "formula")
    assert "B1=<formula>" in sheets.sheet_text(sheets.read_table(data))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("xl/worksheets/sheet1.xml")
    xml, count = re.subn(rb"<v\s*/>|<v></v>", b"<v>42</v>", xml)
    assert count == 1
    (row,) = read_rows(rezip(data, {"xl/worksheets/sheet1.xml": xml}), columns())
    assert (row.score, row.problem) == (42.0, None)


def test_name_formula_and_nameless_score_are_kept() -> None:
    found = read_rows(book([["=C1", 50], [None, 60], [None, None], ["Ad Bir", 70]]), columns())
    assert [(r.row, r.name, r.problem) for r in found] == [
        (1, "", "formula"),
        (2, "", None),
        (4, "Ad Bir", None),
    ]


@pytest.mark.parametrize(
    "mapping",
    [
        columns("B", "A"),  # swapped
        columns("A", "A"),
        columns("A", "AE"),
        columns("1", "B"),
        columns(first=3, last=2),
        columns("C", "B"),  # no names there
    ],
)
def test_wrong_columns(mapping: ColumnMap) -> None:
    with pytest.raises(ColumnError):
        read_rows(book([["Ad Bir", 50], ["Ad İki", 60]]), mapping)


def test_limits_on_rows_and_columns() -> None:
    assert sheets.read_table(book([["x"] * 30] * 500)).cells
    with pytest.raises(BadFile, match="500"):
        sheets.read_table(book([["x"]] * 501))
    with pytest.raises(BadFile, match="30"):
        sheets.read_table(book([["x"] * 31]))


def test_formatting_and_huge_merges_far_away_do_not_count() -> None:
    workbook = Workbook()
    workbook.active.append(["x"])
    workbook.active["AZ900"].number_format = "0.00"
    assert len(sheets.read_table(saved(workbook)).cells) == 1
    data = book([["x"]])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("xl/worksheets/sheet1.xml")
    xml = xml.replace(
        b"</sheetData>", b'</sheetData><mergeCells><mergeCell ref="A1:XFD1048576"/></mergeCells>'
    )
    assert sheets.read_table(rezip(data, {"xl/worksheets/sheet1.xml": xml})).cells


def _encrypted_flag(data: bytes) -> bytes:
    at = data.index(b"PK\x01\x02") + 8
    return data[:at] + bytes([data[at] | 1]) + data[at + 1 :]


@pytest.mark.parametrize(
    "data",
    [
        b"Nihad 90",  # a renamed .txt
        b"",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512,  # password protected
        _encrypted_flag(book([["x"]])),
        book([["x"]])[:-200],
        rezip(book([["x"]]), {"xl/worksheets/sheet1.xml": b"<worksheet><sheetData><row>"}),
        rezip(book([["x"]]), {"xl/big.bin": b"0" * (21 * 1024 * 1024)}),
        b"PK" + b"0" * (2 * 1024 * 1024),
        book([]),
    ],
)
def test_bad_files(data: bytes) -> None:
    with pytest.raises(BadFile) as caught:
        sheets.read_table(data)
    assert str(caught.value).startswith(("Fayl", "Bu fayl"))


@pytest.mark.parametrize("row", [b"2000000000", b"1048576"])
def test_a_cell_far_below_does_not_hang_the_reader(row: bytes) -> None:
    xml_name = "xl/worksheets/sheet1.xml"
    data = book([["x"]])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read(xml_name)
    far = b'<row r="' + row + b'"><c r="XFD' + row + b'"><v>1</v></c></row></sheetData>'
    with pytest.raises(BadFile):
        sheets.read_table(rezip(data, {xml_name: xml.replace(b"</sheetData>", far)}))


@pytest.mark.parametrize(
    ("number_format", "value", "score"),
    [('0"%"', 87, 87.0), (r"0\%", 87, 87.0), ('0.00" %"', 87, 87.0), ("0.0%", 0.87, 87.0)],
)
def test_only_a_real_percent_format_multiplies(
    number_format: str, value: float, score: float
) -> None:
    workbook = Workbook()
    workbook.active.append(["Ad Bir", value])
    workbook.active["B1"].number_format = number_format
    (row,) = read_rows(saved(workbook), columns())
    assert (row.score, row.problem) == (score, None)


def test_a_score_column_that_is_empty_everywhere_is_wrong() -> None:
    data = book([["Ad Bir", 50], ["Ad İki", 60]])
    with pytest.raises(ColumnError, match="empty"):
        read_rows(data, columns("A", "C"))
    found = read_rows(book([["Ad Bir", "q/b"], ["Ad İki", "-"]]), columns())
    assert [r.score for r in found] == [None, None]


def _lying(data: bytes, name: str, size: int) -> bytes:
    """Declare another unzipped size for one entry, in both of its zip headers."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        local = archive.getinfo(name).header_offset
    raw = bytearray(data)
    central = raw.rindex(name.encode()) - 46
    for at in (local + 22, central + 24):
        raw[at : at + 4] = size.to_bytes(4, "little")
    return bytes(raw)


def test_a_header_that_lies_about_the_size_costs_little_memory() -> None:
    with zipfile.ZipFile(io.BytesIO(book([["x"]]))) as archive:
        xml = archive.read("xl/workbook.xml")
    padded = io.BytesIO()
    with zipfile.ZipFile(padded, "w", zipfile.ZIP_DEFLATED) as new:
        with zipfile.ZipFile(io.BytesIO(book([["x"]]))) as old:
            for name in old.namelist():
                big = name == "xl/workbook.xml"
                new.writestr(name, xml + b" " * (60 * 1024 * 1024) if big else old.read(name))
    data = _lying(padded.getvalue(), "xl/workbook.xml", len(xml))
    tracemalloc.start()
    try:
        with pytest.raises(BadFile):
            sheets.read_table(data)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 30 * 1024 * 1024


def test_only_stored_and_deflated_entries_are_accepted() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book([["x"]]))) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            new.writestr(name, old.read(name), compress_type=zipfile.ZIP_BZIP2)
    with pytest.raises(BadFile):
        sheets.read_table(out.getvalue())


def test_other_filled_sheets_are_named() -> None:
    workbook = Workbook()
    workbook.active.title = "7B"
    workbook.active.append(["x"])
    workbook.create_sheet("7A").append(["y"])
    workbook.create_sheet("Boş")
    hidden = workbook.create_sheet("Gizli")
    hidden.append(["z"])
    hidden.sheet_state = "hidden"
    table = sheets.read_table(saved(workbook))
    assert (table.sheet, table.other_sheets) == ("7B", ("7A",))


def test_long_cells_and_long_sheets_are_cut_and_marked() -> None:
    text = sheets.sheet_text(sheets.read_table(book([["a" * 300, "b"]])))
    assert text == 'A1="' + "a" * 100 + '"[cut] B1="b"'
    full = sheets.sheet_text(sheets.read_table(book([["a" * 100] * 30] * 500)))
    assert len(full) <= 60_000
    assert full.splitlines()[-1].startswith("[cut: rows ")

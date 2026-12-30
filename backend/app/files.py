"""Uploaded score files: who sent which, and reading them again."""

import secrets
import sqlite3
from dataclasses import dataclass

from app import clock, portal, proposals, sheets

_MAX_NAME = 200
# db.py has no table for uploads yet, so it is made here when first needed.
_TABLE = """create table if not exists uploaded_files (
    id text primary key,
    teacher_id integer not null,
    name text not null,
    data blob not null,
    created_at text not null)"""


@dataclass(frozen=True)
class FileInfo:
    file_id: str
    name: str
    sheet: str
    other_sheets: list[str]  # filled sheets that are not read
    rows: int  # rows of the read sheet that hold anything


def save(conn: sqlite3.Connection, teacher_id: int, name: str, data: bytes) -> FileInfo:
    """Keep a file that can be read; `sheets.BadFile` otherwise."""
    table = sheets.read_table(data)
    info = FileInfo(
        file_id=secrets.token_urlsafe(16),
        name=name.strip()[:_MAX_NAME] or "fayl.xlsx",
        sheet=table.sheet,
        other_sheets=list(table.other_sheets),
        rows=len({row for row, _ in table.cells}),
    )
    with proposals.transaction(conn):
        conn.execute(_TABLE)
        conn.execute(
            "insert into uploaded_files (id, teacher_id, name, data, created_at)"
            " values (?, ?, ?, ?, ?)",
            (info.file_id, teacher_id, info.name, data, clock.utc().isoformat()),
        )
    return info


def get(conn: sqlite3.Connection, teacher_id: int, file_id: str) -> sheets.Table:
    """The teacher's own file. A foreign and an unknown id are refused alike."""
    with proposals.transaction(conn):
        conn.execute(_TABLE)
        row = conn.execute(
            "select data from uploaded_files where id = ? and teacher_id = ?",
            (file_id, teacher_id),
        ).fetchone()
    if row is None:
        raise portal.NotAllowed("Belə bir fayl tapılmadı.")
    return sheets.read_table(row["data"])

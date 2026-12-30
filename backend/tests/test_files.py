import asyncio
import sqlite3
from collections.abc import AsyncIterator, Iterator
from typing import cast

import pytest
from conftest import T, rows
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app import db, files, seed, sheets
from app.deps import get_conn
from app.main import app
from app.portal import NotAllowed
from app.routes.files import _read_file
from sample_files import make_files


def test_a_saved_file_is_read_again_for_its_teacher(conn: sqlite3.Connection) -> None:
    info = files.save(conn, T, "ballar.xlsx", make_files.mixed())
    assert (info.name, info.sheet, info.other_sheets, info.rows) == (
        "ballar.xlsx",
        "Ballar",
        [],
        17,
    )
    assert files.get(conn, T, info.file_id) == sheets.read_table(make_files.mixed())


def test_file_ids_are_random(conn: sqlite3.Connection) -> None:
    first = files.save(conn, T, "a.xlsx", make_files.mixed())
    second = files.save(conn, T, "a.xlsx", make_files.mixed())
    assert first.file_id != second.file_id
    assert len(first.file_id) >= 16


@pytest.mark.parametrize(("teacher", "own"), [(2, True), (T, False)])
def test_a_foreign_and_an_unknown_file_are_refused_alike(
    conn: sqlite3.Connection, teacher: int, own: bool
) -> None:
    info = files.save(conn, T, "a.xlsx", make_files.mixed())
    with pytest.raises(NotAllowed, match="Belə bir fayl tapılmadı."):
        files.get(conn, teacher, info.file_id if own else "nope")


def test_a_reset_forgets_uploads(conn: sqlite3.Connection) -> None:
    files.save(conn, T, "a.xlsx", make_files.mixed())
    seed.reset(conn)
    assert rows(conn, "uploaded_files") == 0


def test_a_damaged_file_is_not_stored(conn: sqlite3.Connection) -> None:
    with pytest.raises(sheets.BadFile):
        files.save(conn, T, "a.xlsx", b"plain text")
    files.save(conn, T, "a.xlsx", make_files.mixed())
    assert rows(conn, "uploaded_files") == 1


@pytest.fixture
def client() -> Iterator[TestClient]:
    connection = db.connect(":memory:")
    seed.reset(connection)
    app.dependency_overrides[get_conn] = lambda: connection
    yield TestClient(app)
    app.dependency_overrides.clear()
    connection.close()


def test_upload(client: TestClient) -> None:
    sent = client.post("/api/files", params={"name": "ballar.xlsx"}, content=make_files.mixed())
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert set(body) == {"file_id", "name", "sheet", "other_sheets", "rows"}
    assert (body["name"], body["rows"]) == ("ballar.xlsx", 17)


def test_upload_refuses_what_is_not_excel(client: TestClient) -> None:
    sent = client.post("/api/files", params={"name": "a.xlsx"}, content=b"not a zip")
    assert sent.status_code == 422
    assert sent.json()["detail"]["code"] == "bad_file"
    assert "Excel" in sent.json()["detail"]["message"]


def test_reading_stops_at_the_limit() -> None:
    consumed = 0

    class Endless:
        async def stream(self) -> AsyncIterator[bytes]:
            nonlocal consumed
            for _ in range(100):
                consumed += 1
                yield b"x" * (1024 * 1024)

    with pytest.raises(HTTPException) as refused:
        asyncio.run(_read_file(cast(Request, Endless())))
    assert refused.value.status_code == 413
    assert refused.value.detail == {"code": "too_large", "message": "Fayl 2 MB-dan böyükdür."}
    assert consumed == 3  # the chunk that passed 2 MB was the last one taken


def test_upload_past_the_limit_is_413(client: TestClient) -> None:
    content = b"x" * (sheets.MAX_BYTES + 1)
    assert client.post("/api/files", params={"name": "a.xlsx"}, content=content).status_code == 413

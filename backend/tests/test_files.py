import sqlite3
from collections.abc import Iterator

import pytest
from conftest import T, rows
from fastapi.testclient import TestClient

from app import db, files, seed, sheets
from app.deps import get_conn
from app.main import app
from app.portal import NotAllowed
from demo_files import make_files


def test_a_saved_file_is_read_again_for_its_teacher(conn: sqlite3.Connection) -> None:
    info = files.save(conn, T, "ballar.xlsx", make_files.demo())
    assert (info.name, info.sheet, info.other_sheets, info.rows) == (
        "ballar.xlsx",
        "Ballar",
        [],
        17,
    )
    assert files.get(conn, T, info.file_id) == sheets.read_table(make_files.demo())


def test_file_ids_are_random(conn: sqlite3.Connection) -> None:
    first = files.save(conn, T, "a.xlsx", make_files.demo())
    second = files.save(conn, T, "a.xlsx", make_files.demo())
    assert first.file_id != second.file_id
    assert len(first.file_id) >= 16


@pytest.mark.parametrize(("teacher", "own"), [(2, True), (T, False)])
def test_a_foreign_and_an_unknown_file_are_refused_alike(
    conn: sqlite3.Connection, teacher: int, own: bool
) -> None:
    info = files.save(conn, T, "a.xlsx", make_files.demo())
    with pytest.raises(NotAllowed, match="Belə bir fayl tapılmadı."):
        files.get(conn, teacher, info.file_id if own else "nope")


def test_a_reset_forgets_uploads(conn: sqlite3.Connection) -> None:
    files.save(conn, T, "a.xlsx", make_files.demo())
    seed.reset(conn)
    assert rows(conn, "uploaded_files") == 0


def test_a_damaged_file_is_not_stored(conn: sqlite3.Connection) -> None:
    with pytest.raises(sheets.BadFile):
        files.save(conn, T, "a.xlsx", b"plain text")
    files.save(conn, T, "a.xlsx", make_files.demo())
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
    sent = client.post("/api/files", params={"name": "ballar.xlsx"}, content=make_files.demo())
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert set(body) == {"file_id", "name", "sheet", "other_sheets", "rows"}
    assert (body["name"], body["rows"]) == ("ballar.xlsx", 17)


def test_upload_refuses_what_is_not_excel(client: TestClient) -> None:
    sent = client.post("/api/files", params={"name": "a.xlsx"}, content=b"not a zip")
    assert sent.status_code == 422
    assert sent.json()["detail"]["code"] == "bad_file"
    assert "Excel" in sent.json()["detail"]["message"]


def test_upload_stops_reading_past_the_limit(client: TestClient) -> None:
    sent_chunks = 0

    def body() -> Iterator[bytes]:
        nonlocal sent_chunks
        for _ in range(100):
            sent_chunks += 1
            yield b"x" * (1024 * 1024)

    sent = client.post("/api/files", params={"name": "a.xlsx"}, content=body())
    assert sent.status_code == 413
    assert sent.json()["detail"] == {"code": "too_large", "message": "Fayl 2 MB-dan böyükdür."}

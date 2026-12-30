import os
import platform
import sqlite3
import sys
from collections.abc import Iterator
from datetime import date

import pytest


def _no_wmi(*_keys: object) -> None:
    raise OSError("WMI is not asked")


# pytest-xdist asks for the platform when a worker starts, and on some Windows machines the
# WMI query behind it never returns. After an OSError Python finds the version another way.
if sys.platform == "win32":
    platform._wmi_query = _no_wmi  # type: ignore[attr-defined]

# Tests never call a paid API: an empty value here wins over a real key in .env.
for _key in ("LLM_API_KEY", "LLM_BACKUP_KEY", "ELEVENLABS_API_KEY"):
    os.environ[_key] = ""
os.environ["LLM_MODE"] = "offline"

from app import db, seed  # noqa: E402

T = seed.DEMO_TEACHER_ID
TUE = date(2027, 2, 2)


def _students(class_name: str) -> list[db.Student]:
    conn = db.connect(":memory:")
    seed.reset(conn)
    found = conn.execute(
        "select s.id, c.name, s.first_name, s.last_name from students s"
        " join classes c on c.id = s.class_id where c.name = ? order by s.id",
        (class_name,),
    ).fetchall()
    conn.close()
    return [db.Student(*row) for row in found]


CLASS_7A = _students("7A")
CLASS_7B = _students("7B")


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    connection = db.connect(":memory:")
    seed.reset(connection)
    yield connection
    connection.close()


def ca(class_name: str, absent: list[str], periods: list[int] | None = None) -> dict[str, object]:
    """One class entry of an attendance request."""
    return {
        "class_name": class_name,
        "periods": periods,
        "others": "unspecified",
        "exceptions": [{"name": n, "status": "absent", "note": None} for n in absent],
    }


def rows(conn: sqlite3.Connection, table: str, day: date | None = None) -> int:
    """Count the rows of a table, optionally only those dated `day`."""
    if day is None:
        return conn.execute(f"select count(*) from {table}").fetchone()[0]
    sql = f"select count(*) from {table} where date = ?"
    return conn.execute(sql, (day.isoformat(),)).fetchone()[0]


def dump(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every table's content, for comparing the database before and after."""
    tables = conn.execute(
        "select name from sqlite_master where type = 'table' and name not like 'sqlite_%'"
        " order by name"
    ).fetchall()
    return {
        name: sorted((tuple(row) for row in conn.execute(f"select * from {name}")), key=repr)
        for (name,) in tables
    }

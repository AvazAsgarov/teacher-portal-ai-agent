"""FastAPI dependencies. The server, never the model or the browser, owns identity."""

import sqlite3
from collections.abc import Iterator

from app import db, seed


def current_teacher() -> int:
    """The signed-in teacher: the prototype has exactly one and no sign-in page."""
    return seed.TEACHER_ID


def get_conn() -> Iterator[sqlite3.Connection]:
    """One connection per request."""
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()

"""Approval flow. A proposed change is saved once, only by its teacher's click, and journalled.

Each action registers itself here; its rules live in its own module.
"""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel

from app import clock
from app.contracts import AttendanceCard, Question, ScoresCard, SubstitutionCard
from app.portal import NotAllowed

Card = AttendanceCard | SubstitutionCard | ScoresCard

MAX_AGE = timedelta(minutes=15)


@dataclass(frozen=True)
class Ready:
    card: Card


@dataclass(frozen=True)
class NeedsChoice:
    questions: list[Question]
    resume: dict[str, Any]  # stays on the server


@dataclass(frozen=True)
class Refused:
    code: str
    message: str


Outcome = Ready | NeedsChoice | Refused


class ProposalError(Exception):
    """The proposal cannot be saved. The text is for the teacher."""

    code = "refused"
    message = "Əməliyyat mümkün olmadı."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class Stale(ProposalError):
    code = "stale"
    message = "Məlumat bu arada dəyişib. Yeni kart hazırlayın."


class Expired(ProposalError):
    code = "expired"
    message = "Kartın vaxtı bitib. Yeni kart hazırlayın."


class Superseded(ProposalError):
    code = "superseded"
    message = "Bu kart yenisi ilə əvəz olunub."


class Closed(ProposalError):
    code = "closed"
    message = "Bu kart artıq bağlanıb."


class InvalidEdits(ProposalError):
    code = "invalid_edits"
    message = "Kartdakı düzəliş qəbul edilmədi."


class NoUndo(ProposalError):
    code = "no_undo"
    message = "Bu əməliyyatı geri qaytarmaq olmur."


@dataclass(frozen=True)
class Applied:
    """What an action saved. `before` and `after` go to the journal as JSON."""

    before: Any
    after: Any
    message: str


# (conn, teacher_id, payload) -> the JSON value that must not change until approval
SnapshotFn = Callable[[sqlite3.Connection, int, Any], Any]
# (conn, teacher_id, payload, card, edits) -> what was saved
ApplyFn = Callable[[sqlite3.Connection, int, Any, Any, Any], Applied]
# (conn, teacher_id, before, after); raises Stale if the data changed since
UndoFn = Callable[[sqlite3.Connection, int, Any, Any], None]


@dataclass(frozen=True)
class _Action:
    snapshot: SnapshotFn
    apply: ApplyFn
    undo: UndoFn | None


_actions: dict[str, _Action] = {}


def register(
    kind: str, snapshot_fn: SnapshotFn, apply_fn: ApplyFn, undo_fn: UndoFn | None = None
) -> None:
    """An action without `undo_fn` cannot be undone."""
    _actions[kind] = _Action(snapshot_fn, apply_fn, undo_fn)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """One BEGIN IMMEDIATE transaction. Inside another one it simply joins it."""
    if conn.in_transaction:
        yield
        return
    conn.execute("begin immediate")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def create(
    conn: sqlite3.Connection,
    teacher_id: int,
    conversation_id: str | None,
    kind: str,
    payload: Any,
    card: Card,
    utterance: str,
    run_id: int | None,
) -> int:
    """Store an open proposal. The stored card carries the new id."""
    with transaction(conn):
        # Without a conversation nothing matches: null equals nothing in SQL.
        conn.execute(
            "update proposals set status = 'superseded' where teacher_id = ?"
            " and conversation_id = ? and kind = ? and status = 'open'",
            (teacher_id, conversation_id, kind),
        )
        cursor = conn.execute(
            "insert into proposals"
            " (teacher_id, conversation_id, kind, payload, card, snapshot, status, created_at)"
            " values (?, ?, ?, ?, '', ?, 'open', ?)",
            (
                teacher_id,
                conversation_id,
                kind,
                _json({"data": payload, "utterance": utterance, "run_id": run_id}),
                _json(_actions[kind].snapshot(conn, teacher_id, payload)),
                clock.utc().isoformat(),  # real time: only the card's age is read from it
            ),
        )
        proposal_id = cursor.lastrowid
        assert proposal_id is not None
        stored = card.model_copy(update={"proposal_id": proposal_id})
        conn.execute(
            "update proposals set card = ? where id = ?", (stored.model_dump_json(), proposal_id)
        )
    return proposal_id


def _owned(conn: sqlite3.Connection, table: str, teacher_id: int, row_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        f"select * from {table} where id = ? and teacher_id = ?", (row_id, teacher_id)
    ).fetchone()
    if row is None:
        raise NotAllowed("Belə bir qeyd tapılmadı.")
    return row


def _set_status(conn: sqlite3.Connection, proposal_id: int, status: str) -> None:
    conn.execute("update proposals set status = ? where id = ?", (status, proposal_id))


def is_old(row: sqlite3.Row) -> bool:
    """Whether an open proposal has passed its time limit."""
    return clock.utc() - datetime.fromisoformat(row["created_at"]) > MAX_AGE


def confirm(
    conn: sqlite3.Connection,
    teacher_id: int,
    proposal_id: int,
    edits: BaseModel | dict[str, Any] | None,
) -> dict[str, Any]:
    """Save the proposal. A second approval returns the first one's result."""
    with transaction(conn):
        row = _owned(conn, "proposals", teacher_id, proposal_id)
        if row["status"] == "confirmed":
            stored: dict[str, Any] = json.loads(row["result"])
            return stored
        if row["status"] == "superseded":
            raise Superseded
        if row["status"] in ("cancelled", "undone"):
            raise Closed
        expired = row["status"] == "expired" or is_old(row)
        if expired:
            _set_status(conn, proposal_id, "expired")
        else:
            return _save(conn, teacher_id, row, edits)
    raise Expired  # outside the transaction, so that the new status is kept


def _save(
    conn: sqlite3.Connection,
    teacher_id: int,
    row: sqlite3.Row,
    edits: BaseModel | dict[str, Any] | None,
) -> dict[str, Any]:
    action = _actions[row["kind"]]
    request = json.loads(row["payload"])
    if _json(action.snapshot(conn, teacher_id, request["data"])) != row["snapshot"]:
        raise Stale
    if isinstance(edits, BaseModel):
        edits = edits.model_dump(mode="json")
    applied = action.apply(conn, teacher_id, request["data"], json.loads(row["card"]), edits)
    journal_id = None
    if applied.before != applied.after:  # saving what is already there is not an event
        cursor = conn.execute(
            "insert into journal"
            " (teacher_id, proposal_id, run_id, kind, utterance, before, after, created_at)"
            " values (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                teacher_id,
                row["id"],
                request["run_id"],
                row["kind"],
                request["utterance"],
                _json(applied.before),
                _json(applied.after),
                clock.now().isoformat(),
            ),
        )
        journal_id = cursor.lastrowid
    result = {
        "proposal_id": row["id"],
        "journal_id": journal_id,
        "can_undo": journal_id is not None and action.undo is not None,
        "kind": row["kind"],
        "status": "confirmed",
        "message": applied.message,
    }
    conn.execute(
        "update proposals set status = 'confirmed', result = ? where id = ?",
        (_json(result), row["id"]),
    )
    return result


def cancel(conn: sqlite3.Connection, teacher_id: int, proposal_id: int) -> dict[str, Any]:
    with transaction(conn):
        row = _owned(conn, "proposals", teacher_id, proposal_id)
        if row["status"] not in ("open", "cancelled"):
            raise Closed
        _set_status(conn, proposal_id, "cancelled")
    return {"proposal_id": proposal_id, "status": "cancelled"}


def undo(conn: sqlite3.Connection, teacher_id: int, journal_id: int) -> dict[str, Any]:
    """Put back what the journal entry changed. A second undo changes nothing."""
    with transaction(conn):
        entry = _owned(conn, "journal", teacher_id, journal_id)
        undo_fn = _actions[entry["kind"]].undo
        if undo_fn is None:
            raise NoUndo
        if entry["undone_at"] is None:
            undo_fn(conn, teacher_id, json.loads(entry["before"]), json.loads(entry["after"]))
            conn.execute(
                "update journal set undone_at = ? where id = ?",
                (clock.now().isoformat(), journal_id),
            )
            _set_status(conn, entry["proposal_id"], "undone")
    return {"journal_id": journal_id, "status": "undone", "message": "Geri qaytarıldı."}

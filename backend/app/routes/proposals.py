"""Approving, cancelling and undoing, and the manual attendance form."""

import sqlite3
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Path
from pydantic import BaseModel

from app import attendance, proposals
from app.contracts import Kind, Status
from app.deps import current_teacher, get_conn

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Teacher = Annotated[int, Depends(current_teacher)]
RowId = Annotated[int, Path(le=2**63 - 1)]  # SQLite holds nothing larger


class ManualRow(BaseModel):
    student_id: int
    status: Status
    note: str | None = None  # null keeps the saved note, "" clears it


class ManualAttendance(BaseModel):
    date: date
    class_name: str
    periods: list[int]
    rows: list[ManualRow]


class Applied(BaseModel):
    """What a button did. `journal_id` is null when nothing differed from the saved data."""

    proposal_id: int
    journal_id: int | None
    kind: Kind
    status: Literal["confirmed", "undone"]
    message: str
    can_undo: bool


class Cancelled(BaseModel):
    proposal_id: int
    status: Literal["cancelled"]


@router.post("/proposals/{proposal_id}/confirm")
def confirm(
    proposal_id: RowId,
    conn: Conn,
    teacher_id: Teacher,
    edits: Annotated[dict[str, Any] | None, Body()] = None,
) -> Applied:
    """The body is the card kind's edits, or nothing to save the card as shown."""
    return Applied.model_validate(proposals.confirm(conn, teacher_id, proposal_id, edits))


@router.post("/proposals/{proposal_id}/cancel")
def cancel(proposal_id: RowId, conn: Conn, teacher_id: Teacher) -> Cancelled:
    return Cancelled.model_validate(proposals.cancel(conn, teacher_id, proposal_id))


@router.post("/journal/{journal_id}/undo")
def undo(journal_id: RowId, conn: Conn, teacher_id: Teacher) -> Applied:
    done = proposals.undo(conn, teacher_id, journal_id)
    entry = conn.execute(
        "select proposal_id, kind from journal where id = ?", (journal_id,)
    ).fetchone()
    return Applied.model_validate({**done, **dict(entry), "can_undo": False})


@router.post("/manual/attendance")
def manual_attendance(body: ManualAttendance, conn: Conn, teacher_id: Teacher) -> Applied:
    """The form is its own approval: it creates a proposal and confirms it."""
    statuses = [
        attendance.ManualStatus.model_validate(row.model_dump(exclude_unset=True))
        for row in body.rows
    ]
    with proposals.transaction(conn):
        outcome = attendance.propose_manual(
            conn, teacher_id, body.date, body.class_name, body.periods, statuses
        )
        if isinstance(outcome, proposals.Refused):
            raise HTTPException(422, {"code": outcome.code, "message": outcome.message})
        saved = proposals.confirm(conn, teacher_id, outcome.card.proposal_id, None)
    return Applied.model_validate(saved)

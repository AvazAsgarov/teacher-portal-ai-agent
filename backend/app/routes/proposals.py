"""Approving, cancelling and undoing, and the manual attendance form."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Path
from pydantic import BaseModel

from app import attendance, proposals
from app.deps import current_teacher, get_conn
from app.portal import NotAllowed

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Teacher = Annotated[int, Depends(current_teacher)]
RowId = Annotated[int, Path(le=2**63 - 1)]  # SQLite holds nothing larger


class ManualAttendance(BaseModel):
    date: date
    class_name: str
    periods: list[int] | None = None
    statuses: list[attendance.ManualStatus]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except NotAllowed as error:
        raise _error(403, "not_allowed", str(error)) from error
    except proposals.InvalidEdits as error:
        raise _error(422, error.code, str(error)) from error
    except proposals.ProposalError as error:
        raise _error(409, error.code, str(error)) from error


@router.post("/proposals/{proposal_id}/confirm")
def confirm(
    proposal_id: RowId,
    conn: Conn,
    teacher_id: Teacher,
    edits: Annotated[dict[str, Any] | None, Body()] = None,
) -> dict[str, Any]:
    """The body is the card kind's edits, or nothing to save the card as shown."""
    with _http_errors():
        return proposals.confirm(conn, teacher_id, proposal_id, edits)


@router.post("/proposals/{proposal_id}/cancel")
def cancel(proposal_id: RowId, conn: Conn, teacher_id: Teacher) -> dict[str, Any]:
    with _http_errors():
        return proposals.cancel(conn, teacher_id, proposal_id)


@router.post("/journal/{journal_id}/undo")
def undo(journal_id: RowId, conn: Conn, teacher_id: Teacher) -> dict[str, Any]:
    with _http_errors():
        return proposals.undo(conn, teacher_id, journal_id)


@router.post("/manual/attendance")
def manual_attendance(body: ManualAttendance, conn: Conn, teacher_id: Teacher) -> dict[str, Any]:
    """The form is its own approval: it creates a proposal and confirms it."""
    with _http_errors():
        outcome = attendance.propose_manual(
            conn, teacher_id, body.date, body.class_name, body.periods, body.statuses
        )
        if isinstance(outcome, proposals.Refused):
            raise _error(422, outcome.code, outcome.message)
        return proposals.confirm(conn, teacher_id, outcome.card.proposal_id, None)

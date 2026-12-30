"""Portal pages: timetable, attendance, scores, substitutions, journal."""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app import clock, deps, portal, proposals, substitution

router = APIRouter()

Conn = Annotated[sqlite3.Connection, Depends(deps.get_conn)]
Teacher = Annotated[int, Depends(deps.current_teacher)]


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except portal.NotAllowed as error:
        raise HTTPException(403, str(error)) from error
    except portal.NotFound as error:
        raise HTTPException(404, str(error)) from error


_BAD_DATE = "Tarix düzgün deyil. Nümunə: 2027-02-02."


def _day(value: str | None) -> date:
    """A query date written as YYYY-MM-DD; the demo date when there is none."""
    if value is None:
        return clock.today()
    # FastAPI would read a number as a timestamp and answer errors in English.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise HTTPException(422, _BAD_DATE)


@router.get("/timetable")
def timetable(conn: Conn, teacher_id: Teacher, week: str | None = None) -> list[portal.Lesson]:
    return portal.week_timetable(conn, teacher_id, _day(week))


@router.get("/classes/{name}/attendance")
def attendance(
    name: str,
    conn: Conn,
    teacher_id: Teacher,
    text: Annotated[str | None, Query(alias="date")] = None,
) -> dict[str, Any]:
    day = _day(text)
    with _http_errors():
        name = portal.class_for(conn, teacher_id, name)["name"]
        students = portal.pupils(conn, teacher_id, name)
        saved = portal.attendance(conn, teacher_id, name, day)
        notes = portal.attendance_notes(conn, teacher_id, name, day)
    lessons = [
        {
            "lesson_id": lesson.id,
            "period": lesson.period,
            "records": {
                student_id: {"status": status, "note": notes.get((lesson.period, student_id))}
                for student_id, status in saved[lesson.period].items()
            }
            if lesson.period in saved
            else None,
        }
        for lesson in portal.timetable(conn, teacher_id, day)
        if lesson.class_name == name
    ]
    return {
        "class_name": name,
        "date": day,
        "students": [dict(row) for row in students],
        "lessons": lessons,
    }


@router.get("/classes/{name}/scores")
def scores(name: str, conn: Conn, teacher_id: Teacher, title: str | None = None) -> dict[str, Any]:
    with _http_errors():
        summary = portal.score_summary(conn, teacher_id, name, title, None)
        sheet = portal.score_sheet(conn, teacher_id, name, summary.title)
    return {
        "title": summary.title,
        "average": summary.average,
        "counted": summary.counted,
        "missing": summary.missing,
        "rows": sheet,
    }


@router.get("/journal")
def journal(conn: Conn, teacher_id: Teacher) -> list[dict[str, Any]]:
    return portal.journal(conn, teacher_id)


class ManualSubstitution(BaseModel):
    date: str
    periods: list[int] | None = None
    reason: str


@router.get("/substitutions")
def substitutions(conn: Conn, teacher_id: Teacher) -> list[dict[str, Any]]:
    return substitution.requests(conn, teacher_id)


@router.post("/manual/substitutions")
def manual_substitution(
    body: ManualSubstitution, conn: Conn, teacher_id: Teacher
) -> dict[str, Any]:
    """The form is its own approval: it creates a proposal and confirms it."""
    day = _day(body.date)
    if not body.reason.strip():
        raise HTTPException(422, {"code": "no_reason", "message": "Səbəbi yazın."})
    outcome = substitution.propose(
        conn, teacher_id, day, body.periods, body.reason, "Əvəzetmə forması"
    )
    if not isinstance(outcome, proposals.Ready):
        assert isinstance(outcome, proposals.Refused)
        raise HTTPException(422, {"code": outcome.code, "message": outcome.message})
    try:
        return proposals.confirm(conn, teacher_id, outcome.card.proposal_id, None)
    except proposals.ProposalError as error:
        status = 422 if isinstance(error, proposals.InvalidEdits) else 409
        raise HTTPException(status, {"code": error.code, "message": str(error)}) from error

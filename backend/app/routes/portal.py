"""Portal pages: timetable, attendance, scores, journal."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app import clock, deps, portal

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


@router.get("/timetable")
def timetable(conn: Conn, teacher_id: Teacher, week: date | None = None) -> list[portal.Lesson]:
    return portal.week_timetable(conn, teacher_id, week or clock.today())


@router.get("/classes/{name}/attendance")
def attendance(
    name: str,
    conn: Conn,
    teacher_id: Teacher,
    day: Annotated[date | None, Query(alias="date")] = None,
) -> dict[str, Any]:
    day = day or clock.today()
    with _http_errors():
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

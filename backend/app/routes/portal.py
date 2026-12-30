"""Portal pages: timetable, attendance, scores, substitutions, journal."""

import re
import sqlite3
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel

from app import clock, config, deps, errors, portal, proposals, substitution
from app.contracts import Kind, Status
from app.routes.proposals import Applied

router = APIRouter()

Conn = Annotated[sqlite3.Connection, Depends(deps.get_conn)]
TeacherId = Annotated[int, Depends(deps.current_teacher)]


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
    raise HTTPException(422, {"code": "bad_date", "message": errors.BAD_DATE})


class Teacher(BaseModel):
    name: str


class Session(BaseModel):
    teacher: Teacher
    today: date
    classes: list[str]
    mode: Literal["live", "replay", "offline"]
    speech: bool


@router.get("/session")
def session(conn: Conn, teacher_id: TeacherId) -> Session:
    return Session(
        teacher=Teacher(name=portal.teacher_name(conn, teacher_id)),
        today=clock.today(),
        classes=portal.class_names(conn, teacher_id),
        # Without a model key the rule-based stand-in answers.
        mode="live" if config.LLM_API_KEY else "offline",
        speech=bool(config.ELEVENLABS_API_KEY),
    )


class TimetableLesson(BaseModel):
    lesson_id: int
    class_name: str
    period: int
    date: date
    starts_at: str
    ends_at: str
    attendance_saved: bool


class Timetable(BaseModel):
    today: date
    week_start: date
    lessons: list[TimetableLesson]


@router.get("/timetable")
def timetable(conn: Conn, teacher_id: TeacherId, week: str | None = None) -> Timetable:
    day = _day(week)
    lessons = portal.week_timetable(conn, teacher_id, day)
    saved = {
        when: portal.saved_lessons(conn, teacher_id, when)
        for when in {lesson.date for lesson in lessons}
    }
    return Timetable(
        today=clock.today(),
        week_start=day - timedelta(days=day.weekday()),
        lessons=[
            TimetableLesson(
                lesson_id=lesson.id,
                class_name=lesson.class_name,
                period=lesson.period,
                date=lesson.date,
                starts_at=portal.bell(lesson.period)[0],
                ends_at=portal.bell(lesson.period)[1],
                attendance_saved=lesson.id in saved[lesson.date],
            )
            for lesson in lessons
        ],
    )


class SheetPupil(BaseModel):
    student_id: int
    name: str
    status: Status
    note: str | None


class SheetLesson(BaseModel):
    lesson_id: int
    period: int
    saved: bool
    rows: list[SheetPupil]


class AttendanceSheet(BaseModel):
    class_name: str
    date: date
    lessons: list[SheetLesson]


@router.get("/classes/{name}/attendance")
def attendance(
    name: str,
    conn: Conn,
    teacher_id: TeacherId,
    text: Annotated[str | None, Query(alias="date")] = None,
) -> AttendanceSheet:
    day = _day(text)
    name = portal.class_for(conn, teacher_id, name)["name"]
    students = portal.pupils(conn, teacher_id, name)
    saved = portal.attendance(conn, teacher_id, name, day)
    notes = portal.attendance_notes(conn, teacher_id, name, day)
    lessons = [
        SheetLesson(
            lesson_id=lesson.id,
            period=lesson.period,
            saved=lesson.period in saved,
            rows=[
                SheetPupil(
                    student_id=pupil["id"],
                    name=pupil["name"],
                    # Nothing saved means present.
                    status=saved.get(lesson.period, {}).get(pupil["id"], "present"),
                    note=notes.get((lesson.period, pupil["id"])),
                )
                for pupil in students
            ],
        )
        for lesson in portal.timetable(conn, teacher_id, day)
        if lesson.class_name == name
    ]
    return AttendanceSheet(class_name=name, date=day, lessons=lessons)


class SheetScore(BaseModel):
    student_id: int
    name: str
    score: float | None
    note: str | None


class AssessmentSheet(BaseModel):
    id: int
    title: str
    average: float | None
    rows: list[SheetScore]


class ClassScores(BaseModel):
    class_name: str
    assessments: list[AssessmentSheet]


@router.get("/classes/{name}/scores")
def scores(name: str, conn: Conn, teacher_id: TeacherId) -> ClassScores:
    name = portal.class_for(conn, teacher_id, name)["name"]
    sheets = [
        AssessmentSheet(
            id=assessment["id"],
            title=assessment["title"],
            average=portal.score_summary(conn, teacher_id, name, assessment["title"], None).average,
            rows=[
                SheetScore.model_validate(row)
                for row in portal.score_sheet(conn, teacher_id, name, assessment["title"])
            ],
        )
        for assessment in portal.assessments(conn, teacher_id, name)
    ]
    return ClassScores(class_name=name, assessments=sheets)


class JournalChange(BaseModel):
    name: str
    before: str | None
    after: str | None


class JournalEntry(BaseModel):
    id: int
    kind: Kind
    title: str
    utterance: str | None
    changes: list[JournalChange]
    created_at: AwareDatetime
    undone_at: AwareDatetime | None
    can_undo: bool


@router.get("/journal")
def journal(conn: Conn, teacher_id: TeacherId) -> list[JournalEntry]:
    return [JournalEntry.model_validate(entry) for entry in portal.journal(conn, teacher_id)]


class SubstitutionRequest(BaseModel):
    id: int
    date: date
    class_name: str
    period: int
    reason: str
    status: str


@router.get("/substitutions")
def substitutions(conn: Conn, teacher_id: TeacherId) -> list[SubstitutionRequest]:
    found = substitution.requests(conn, teacher_id)
    return [SubstitutionRequest.model_validate(row) for row in found]


class ManualSubstitution(BaseModel):
    date: date
    periods: list[int] | None = None  # none means every lesson of the day
    reason: str


@router.post("/manual/substitutions")
def manual_substitution(body: ManualSubstitution, conn: Conn, teacher_id: TeacherId) -> Applied:
    """The form is its own approval: it creates a proposal and confirms it."""
    if not body.reason.strip():
        raise HTTPException(422, {"code": "no_reason", "message": "Səbəbi yazın."})
    with proposals.transaction(conn):
        outcome = substitution.propose(
            conn, teacher_id, body.date, body.periods, body.reason, "Əvəzetmə forması"
        )
        if not isinstance(outcome, proposals.Ready):
            assert isinstance(outcome, proposals.Refused)
            raise HTTPException(422, {"code": outcome.code, "message": outcome.message})
        saved = proposals.confirm(conn, teacher_id, outcome.card.proposal_id, None)
    return Applied.model_validate(saved)

"""Portal reads. This module alone decides what a teacher may see."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

_FOREIGN_CLASS = "Bu sinif sizin sinifləriniz arasında deyil."
_NO_ASSESSMENT = "Qiymətləndirmə tapılmadı."
# Start of each period. Replace with `bells.PERIODS` once app/bells.py is merged.
_BELLS = ("08:40", "09:25", "10:15", "11:00", "11:45", "12:30", "13:15")
_LESSON = timedelta(minutes=40)


class NotAllowed(Exception):
    pass


class NotFound(Exception):
    pass


@dataclass(frozen=True)
class Lesson:
    id: int
    class_name: str
    period: int
    date: date


@dataclass(frozen=True)
class ScoreLine:
    student_id: int
    name: str
    score: float


@dataclass(frozen=True)
class ScoreSummary:
    title: str
    average: float | None
    counted: int
    missing: list[str]
    rows: list[ScoreLine]


def _named(rows: Iterable[sqlite3.Row], column: str, wanted: str) -> sqlite3.Row | None:
    """The row with that name, ignoring letter case and outer spaces."""
    key = wanted.strip().casefold()
    return next((row for row in rows if row[column].casefold() == key), None)


def class_for(conn: sqlite3.Connection, teacher_id: int, class_name: str) -> sqlite3.Row:
    """The teacher's class. A foreign and an unknown class are refused alike."""
    own = conn.execute("select * from classes where teacher_id = ?", (teacher_id,))
    row = _named(own, "name", class_name)
    if row is None:
        raise NotAllowed(_FOREIGN_CLASS)
    return row


def timetable(conn: sqlite3.Connection, teacher_id: int, day: date) -> list[Lesson]:
    """The teacher's lessons on that day, by period."""
    found = conn.execute(
        "select l.id, c.name, l.period from lessons l join classes c on c.id = l.class_id"
        " where c.teacher_id = ? and l.weekday = ? order by l.period, c.name",
        (teacher_id, day.isoweekday()),
    )
    return [Lesson(row["id"], row["name"], row["period"], day) for row in found]


def week_timetable(conn: sqlite3.Connection, teacher_id: int, day: date) -> list[Lesson]:
    """Monday to Friday of the week that holds `day`."""
    monday = day - timedelta(days=day.weekday())
    return [
        lesson
        for offset in range(5)
        for lesson in timetable(conn, teacher_id, monday + timedelta(days=offset))
    ]


def bell(period: int) -> tuple[str, str]:
    """When a lesson of that period starts and ends, as "08:40"."""
    start = datetime.combine(date.min, time.fromisoformat(_BELLS[period - 1]))
    return _BELLS[period - 1], f"{start + _LESSON:%H:%M}"


def teacher_name(conn: sqlite3.Connection, teacher_id: int) -> str:
    row = conn.execute("select name from teachers where id = ?", (teacher_id,)).fetchone()
    name: str = row["name"]
    return name


def class_names(conn: sqlite3.Connection, teacher_id: int) -> list[str]:
    found = conn.execute(
        "select name from classes where teacher_id = ? order by name", (teacher_id,)
    )
    return [row["name"] for row in found]


def assessments(conn: sqlite3.Connection, teacher_id: int, class_name: str) -> list[sqlite3.Row]:
    """The class's assessments (id, title), oldest first."""
    class_id = class_for(conn, teacher_id, class_name)["id"]
    return conn.execute(
        "select id, title from assessments where class_id = ? order by date, id", (class_id,)
    ).fetchall()


def saved_lessons(conn: sqlite3.Connection, teacher_id: int, day: date) -> set[int]:
    """The teacher's lessons of that day which have saved attendance."""
    found = conn.execute(
        "select distinct a.lesson_id from attendance a join lessons l on l.id = a.lesson_id"
        " join classes c on c.id = l.class_id where c.teacher_id = ? and a.date = ?",
        (teacher_id, day.isoformat()),
    )
    return {row["lesson_id"] for row in found}


def pupils(conn: sqlite3.Connection, teacher_id: int, class_name: str) -> list[sqlite3.Row]:
    """The class's pupils (id, name) in class list order."""
    class_id = class_for(conn, teacher_id, class_name)["id"]
    return conn.execute(
        "select id, first_name || ' ' || last_name as name from students"
        " where class_id = ? order by id",
        (class_id,),
    ).fetchall()


def _saved(
    conn: sqlite3.Connection, teacher_id: int, class_name: str, day: date
) -> list[sqlite3.Row]:
    class_id = class_for(conn, teacher_id, class_name)["id"]
    return conn.execute(
        "select l.period, a.student_id, a.status, a.note from attendance a"
        " join lessons l on l.id = a.lesson_id"
        " where l.class_id = ? and a.date = ? order by l.period, a.student_id",
        (class_id, day.isoformat()),
    ).fetchall()


def attendance(
    conn: sqlite3.Connection, teacher_id: int, class_name: str, day: date
) -> dict[int, dict[int, str]]:
    """Saved statuses by period and pupil; a period with nothing saved is absent."""
    found: dict[int, dict[int, str]] = {}
    for row in _saved(conn, teacher_id, class_name, day):
        found.setdefault(row["period"], {})[row["student_id"]] = row["status"]
    return found


def attendance_notes(
    conn: sqlite3.Connection, teacher_id: int, class_name: str, day: date
) -> dict[tuple[int, int], str]:
    """Saved notes by (period, pupil), for the teacher's own page."""
    return {
        (row["period"], row["student_id"]): row["note"]
        for row in _saved(conn, teacher_id, class_name, day)
        if row["note"] is not None
    }


def _assessment(conn: sqlite3.Connection, class_id: int, title: str | None) -> sqlite3.Row:
    """The named assessment, or else the latest one that has scores."""
    if title is None:
        row = conn.execute(
            "select a.id, a.title from assessments a where a.class_id = ? and exists"
            " (select 1 from scores s where s.assessment_id = a.id and s.score is not null)"
            " order by a.date desc, a.id desc limit 1",
            (class_id,),
        ).fetchone()
    else:
        all_of_class = conn.execute(
            "select id, title from assessments where class_id = ?", (class_id,)
        )
        row = _named(all_of_class, "title", title)
    if row is None:
        raise NotFound(_NO_ASSESSMENT)
    found: sqlite3.Row = row
    return found


def score_summary(
    conn: sqlite3.Connection,
    teacher_id: int,
    class_name: str,
    title: str | None,
    below: int | None,
) -> ScoreSummary:
    """Average of the entered scores. `below` filters the rows only. Never holds notes."""
    class_id = class_for(conn, teacher_id, class_name)["id"]
    assessment = _assessment(conn, class_id, title)
    found = conn.execute(
        "select p.id, p.first_name || ' ' || p.last_name as name, s.score from students p"
        " left join scores s on s.student_id = p.id and s.assessment_id = ?"
        " where p.class_id = ? order by p.id",
        (assessment["id"], class_id),
    ).fetchall()
    entered = [
        ScoreLine(row["id"], row["name"], row["score"]) for row in found if row["score"] is not None
    ]
    return ScoreSummary(
        title=assessment["title"],
        average=sum(line.score for line in entered) / len(entered) if entered else None,
        counted=len(entered),
        missing=[row["name"] for row in found if row["score"] is None],
        rows=[line for line in entered if below is None or line.score < below],
    )


def score_sheet(
    conn: sqlite3.Connection, teacher_id: int, class_name: str, title: str
) -> list[dict[str, Any]]:
    """Every pupil with score and note, for the teacher's own scores page only."""
    class_id = class_for(conn, teacher_id, class_name)["id"]
    found = conn.execute(
        "select p.id as student_id, p.first_name || ' ' || p.last_name as name,"
        " s.score, s.note from students p"
        " left join scores s on s.student_id = p.id and s.assessment_id = ?"
        " where p.class_id = ? order by p.id",
        (_assessment(conn, class_id, title)["id"], class_id),
    )
    return [dict(row) for row in found]


def journal(conn: sqlite3.Connection, teacher_id: int) -> list[dict[str, Any]]:
    """The teacher's own changes, newest first."""
    found = conn.execute(
        "select id, proposal_id, run_id, kind, utterance, before, after, created_at, undone_at"
        " from journal where teacher_id = ? order by created_at desc, id desc",
        (teacher_id,),
    )
    entries = [dict(row) for row in found]
    for entry in entries:
        for key in ("before", "after"):
            if entry[key] is not None:
                entry[key] = json.loads(entry[key])
    return entries

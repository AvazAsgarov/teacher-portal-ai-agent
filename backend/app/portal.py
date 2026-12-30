"""Portal reads. This module alone decides what a teacher may see."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.bells import PERIODS
from app.text import ordinal

_FOREIGN_CLASS = "Bu sinif sizin sinifləriniz arasında deyil."
_NO_ASSESSMENT = "Qiymətləndirmə tapılmadı."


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
    start, end = PERIODS[period]
    return f"{start:%H:%M}", f"{end:%H:%M}"


def teacher(conn: sqlite3.Connection, teacher_id: int) -> sqlite3.Row:
    """The name, and the form of address."""
    row: sqlite3.Row = conn.execute(
        "select name, address from teachers where id = ?", (teacher_id,)
    ).fetchone()
    return row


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


_STATUS = {"present": "İştirak edib", "absent": "Yoxdur", "late": "Gecikib", "excused": "Üzrlü"}
_MONTHS = ("yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr").split()

Change = dict[str, str | None]  # name, before, after
Titled = tuple[str, list[Change]]


def _day_and_month(value: str) -> str:
    day = date.fromisoformat(value)
    return f"{day.day} {_MONTHS[day.month - 1]}"


def _full_names(conn: sqlite3.Connection) -> dict[int, str]:
    found = conn.execute("select id, first_name || ' ' || last_name as name from students")
    return {row["id"]: row["name"] for row in found}


def _marked(row: dict[str, Any] | None) -> str | None:
    """A saved attendance value in words, with its note."""
    if row is None or row["status"] is None:
        return None
    label = _STATUS[row["status"]]
    return f"{label} (qeyd: {row['note']})" if row["note"] else label


def _numbers(periods: set[int]) -> str:
    """`(1-ci dərs)`: which lessons of the day are meant."""
    return f"({', '.join(ordinal(period) for period in sorted(periods))} dərs)"


def attendance_changes(
    conn: sqlite3.Connection, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> Titled:
    """Pupils newly saved as present are only counted; everyone else is named.

    One line covers all lessons with the same change. The title names the lessons when the
    entry leaves out one of the class's lessons that day, and a line names them when it
    holds for only some of the entry's lessons.
    """
    day = after[0]["date"]
    lessons: dict[int, tuple[str, int]] = {}
    that_day: dict[str, set[int]] = {}  # class -> its periods on that weekday
    for row in conn.execute(
        "select l.id, c.name, l.period, l.weekday from lessons l"
        " join classes c on c.id = l.class_id"
    ):
        lessons[row["id"]] = (row["name"], row["period"])
        if row["weekday"] == date.fromisoformat(day).isoweekday():
            that_day.setdefault(row["name"], set()).add(row["period"])
    covered: dict[str, set[int]] = {}  # class -> periods this entry holds
    for row in after:
        class_name, period = lessons[row["lesson_id"]]
        covered.setdefault(class_name, set()).add(period)
    class_of: dict[int, str] = {}  # pupil -> class
    old = {(row["lesson_id"], row["student_id"]): row for row in before}
    changed: dict[int, dict[tuple[str | None, str | None], list[int]]] = {}
    unchanged_default: set[int] = set()
    for row in after:
        was = old.get((row["lesson_id"], row["student_id"]))
        class_of[row["student_id"]] = lessons[row["lesson_id"]][0]
        words = (_marked(was), _marked(row))
        if words == (None, _STATUS["present"]):
            unchanged_default.add(row["student_id"])
            continue
        periods = changed.setdefault(row["student_id"], {}).setdefault(words, [])
        periods.append(lessons[row["lesson_id"]][1])

    names = _full_names(conn)
    changes: list[Change] = []
    for student_id, variants in sorted(changed.items()):
        for (was_words, now_words), periods in variants.items():
            name = names[student_id]
            if len(variants) > 1 or set(periods) != covered[class_of[student_id]]:
                name = f"{name} {_numbers(set(periods))}"
            changes.append({"name": name, "before": was_words, "after": now_words})
    rest = len(unchanged_default - set(changed))
    if rest:
        changes.append({"name": f"{rest} şagird", "before": None, "after": _STATUS["present"]})
    classes = [
        name if periods >= that_day.get(name, set()) else f"{name} {_numbers(periods)}"
        for name, periods in sorted(covered.items())
    ]
    title = f"Davamiyyət: {', '.join(classes)} · {_day_and_month(day)}"
    return title, changes


def substitution_changes(
    conn: sqlite3.Connection, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> Titled:
    changes: list[Change] = [
        {
            "name": f"{row['class_name']}, {ordinal(row['period'])} dərs",
            "before": None,
            "after": "Sorğu göndərildi",
        }
        for row in after
    ]
    return f"Əvəzetmə sorğusu: {_day_and_month(after[0]['date'])}", changes


def _score(row: dict[str, Any] | None) -> str | None:
    """A saved score as it is written here, "87,5", with its note."""
    if row is None:
        return None
    score, note = row.get("score"), row.get("note")
    text = None if score is None else f"{score:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    if note:
        return f"{text or 'bal yoxdur'} (qeyd: {note})"
    return text


def scores_changes(
    conn: sqlite3.Connection, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> Titled:
    """Rows are {assessment_id, student_id, score, note}."""
    old = {(row["assessment_id"], row["student_id"]): row for row in before}
    names = _full_names(conn)
    changes: list[Change] = [
        {
            "name": names[row["student_id"]],
            "before": _score(old.get((row["assessment_id"], row["student_id"]))),
            "after": _score(row) or "bal yoxdur",  # cleared
        }
        for row in after
    ]
    found = conn.execute(
        "select c.name, a.title from assessments a join classes c on c.id = a.class_id"
        " where a.id = ?",
        (after[0]["assessment_id"],),
    ).fetchone()
    return f"Ballar: {found['name']}, {found['title']}", changes


_CHANGES = {
    "attendance": attendance_changes,
    "substitution": substitution_changes,
    "scores": scores_changes,
}


def _still_saved(conn: sqlite3.Connection, after: list[dict[str, Any]]) -> bool:
    """Whether every attendance row is still as that entry left it; undo requires it."""
    for row in after:
        now = conn.execute(
            "select status, note from attendance"
            " where lesson_id = ? and date = ? and student_id = ?",
            (row["lesson_id"], row["date"], row["student_id"]),
        ).fetchone()
        if (tuple(now) if now else (None, None)) != (row["status"], row["note"]):
            return False
    return True


def journal(conn: sqlite3.Connection, teacher_id: int) -> list[dict[str, Any]]:
    """The teacher's own changes, newest first, in words."""
    found = conn.execute(
        "select j.id, j.kind, j.utterance, j.before, j.after, j.created_at, j.undone_at,"
        " p.conversation_id from journal j left join proposals p on p.id = j.proposal_id"
        " where j.teacher_id = ? order by j.id desc",
        (teacher_id,),
    )
    entries = []
    for row in found:
        after = json.loads(row["after"])
        title, changes = _CHANGES[row["kind"]](conn, json.loads(row["before"]), after)
        entries.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "title": title,
                # A form has no conversation: the change was made by hand.
                "utterance": row["utterance"] if row["conversation_id"] else None,
                "changes": changes,
                "created_at": row["created_at"],
                "undone_at": row["undone_at"],
                "can_undo": row["kind"] == "attendance"
                and row["undone_at"] is None
                and _still_saved(conn, after),
            }
        )
    return entries

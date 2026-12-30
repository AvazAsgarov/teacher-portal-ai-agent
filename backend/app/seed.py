"""Invented school data. `uv run python -m app.seed` puts the database back to it."""

import sqlite3
from datetime import timedelta

from app import clock, config, db

DEMO_TEACHER_ID = 1
_TEACHERS = {  # name, and how the portal addresses the teacher
    DEMO_TEACHER_ID: ("Əvəz Əsgərov", "Əvəz müəllim"),
    2: ("Tofiq Hacızadə", "Tofiq müəllim"),
}
_CLASSES = {"7A": DEMO_TEACHER_ID, "7B": DEMO_TEACHER_ID, "7C": 2}

_PUPILS = {
    "7A": (
        "Aysu Kərimli, Aysu Vəliyeva, Tunar Məmmədov, Elçin Quliyev, Günel Hüseynova,"
        " Kamran Abbasov, Səbinə Rzayeva, Orxan İsmayılov, Nigar Cəfərova, Rəşad Nəbiyev,"
        " Fidan Şükürova, İlkin Babayev, Zəhra Mustafayeva, Anar Əhmədli, Ülviyyə Sadıqova"
    ),
    "7B": (
        "Nihad Süleymanov, Leyla Qasımova, Nərgiz Əliyeva, Ayxan Rəhimov, Çinarə Yusifova,"
        " Emil Hacıyev, Lalə Mehdiyeva, Samir Bağırov, Aytac Nağıyeva, Vüsal Ağayev,"
        " Türkan Salmanova, Elvin Tağıyev, Könül İbrahimova, Rauf Səfərov, Şəbnəm Orucova,"
        " Yusif Zeynalov"
    ),
    "7C": (
        "Fərid Axundov, Aydan Kazımova, Toğrul Vahabov, Sevda Mirzəyeva, Nicat Hüseynli,"
        " Mələk Cavadova, Kənan Pənahov, Ləman Şirinova, Ramin Eyvazov, Gülşən Fətullayeva,"
        " Ruslan Xəlilov, Xədicə Muradova"
    ),
}

# (ISO weekday, period) of each class. Tuesday and Wednesday are alike.
_TIMETABLE = {
    "7B": [(day, period) for day in (2, 3) for period in (1, 2)],
    "7A": [(day, period) for day in (2, 3) for period in (3, 4)],
    "7C": [(day, period) for day in (2, 3) for period in (5, 6)],
}

# Days before the demo date: Tuesday and Wednesday of the two earlier weeks.
_HISTORY = (14, 13, 7, 6)
# (days before, class, place in the class list) -> status; everyone else is present.
_EXCEPTIONS = {
    (14, "7A", 4): "absent",
    (14, "7B", 6): "late",
    (13, "7B", 9): "excused",
    (13, "7C", 2): "absent",
    (7, "7A", 8): "late",
    (7, "7B", 3): "absent",
    (6, "7A", 12): "excused",
    (6, "7B", 14): "absent",
}

# KSQ-1 in class list order; None is a pupil who has no score.
_KSQ1: dict[str, tuple[int | None, ...]] = {
    "7A": (88, 92, 75, 64, 95, 58, 81, 70, 86, 47, 90, 73, 79, 66, 84),
    "7B": (72, 91, 85, 55, 78, 63, 94, 48, 82, None, 69, 57, 88, 76, 93, 61),
    "7C": (80, 67, 52, 89, 74, 96, 59, 71, 83, 65, 90, 77),
}
_KSQ_DAYS_BEFORE = {"KSQ-1": 14, "KSQ-2": 4}


def _ago(days: int) -> str:
    return (clock.today() - timedelta(days=days)).isoformat()


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    columns = ", ".join(values)
    marks = ", ".join("?" * len(values))
    cursor = conn.execute(
        f"insert into {table} ({columns}) values ({marks})", tuple(values.values())
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _fill(conn: sqlite3.Connection) -> None:
    for teacher_id, (name, address) in _TEACHERS.items():
        _insert(conn, "teachers", id=teacher_id, name=name, address=address)

    lesson_ids: dict[str, list[tuple[int, int, int]]] = {}  # (lesson id, weekday, period)
    pupil_ids: dict[str, list[int]] = {}
    for class_name, teacher_id in _CLASSES.items():
        class_id = _insert(conn, "classes", name=class_name, teacher_id=teacher_id)
        pupil_ids[class_name] = []
        for full_name in _PUPILS[class_name].split(", "):
            first, last = full_name.split(" ")
            pupil_ids[class_name].append(
                _insert(conn, "students", class_id=class_id, first_name=first, last_name=last)
            )
        lesson_ids[class_name] = [
            (_insert(conn, "lessons", class_id=class_id, weekday=day, period=period), day, period)
            for day, period in _TIMETABLE[class_name]
        ]
        for title, days_before in _KSQ_DAYS_BEFORE.items():
            assessment_id = _insert(
                conn, "assessments", class_id=class_id, title=title, date=_ago(days_before)
            )
            if title != "KSQ-1":
                continue
            for pupil_id, score in zip(pupil_ids[class_name], _KSQ1[class_name], strict=True):
                if score is not None:
                    _insert(
                        conn,
                        "scores",
                        assessment_id=assessment_id,
                        student_id=pupil_id,
                        score=score,
                    )

    for days_before in _HISTORY:
        day = clock.today() - timedelta(days=days_before)
        for class_name, lessons in lesson_ids.items():
            todays = [(i, p) for i, weekday, p in lessons if weekday == day.isoweekday()]
            first_period = min(p for _, p in todays)
            for lesson_id, period in todays:
                for place, pupil_id in enumerate(pupil_ids[class_name]):
                    status = _EXCEPTIONS.get((days_before, class_name, place), "present")
                    if status == "late" and period != first_period:
                        status = "present"
                    _insert(
                        conn,
                        "attendance",
                        lesson_id=lesson_id,
                        date=day.isoformat(),
                        student_id=pupil_id,
                        status=status,
                    )

    # One request already sent: 7A, third period, the Wednesday of the next week.
    lesson_id = next(i for i, day, period in lesson_ids["7A"] if (day, period) == (3, 3))
    _insert(
        conn,
        "substitutions",
        lesson_id=lesson_id,
        date=_ago(-8),
        reason="Seminarda iştirak",
        status="sent",
    )


def _last_proposal_id(conn: sqlite3.Connection) -> int:
    if not conn.execute("select 1 from sqlite_master where name = 'sqlite_sequence'").fetchone():
        return 0
    row = conn.execute("select seq from sqlite_sequence where name = 'proposals'").fetchone()
    return row[0] if row else 0


def reset(conn: sqlite3.Connection) -> None:
    """Recreate the school data in one transaction.

    The request log is kept, and proposal ids carry on, so that a card left open in an old
    browser tab can never approve a different proposal.
    """
    with conn:
        conn.execute("begin")
        last_id = _last_proposal_id(conn)
        for table in reversed(db.SCHEMA):
            if table not in db.LOG_TABLES:
                conn.execute(f"drop table if exists {table}")
        for table, columns in db.SCHEMA.items():
            conn.execute(f"create table if not exists {table} ({columns})")
        _fill(conn)
        if last_id:
            _insert(conn, "sqlite_sequence", name="proposals", seq=last_id)


def main() -> None:
    conn = db.connect()
    reset(conn)
    conn.close()
    print(f"Demo data written to {config.DB_PATH}")


if __name__ == "__main__":
    main()

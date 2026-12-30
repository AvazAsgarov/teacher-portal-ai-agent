import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from conftest import TUE, T, ca, dump, rows

from app import attendance, proposals, seed
from app.attendance import ClassAttendance
from app.contracts import AttendanceCard, AttendanceEdits
from app.db import connect
from app.portal import NotAllowed
from app.proposals import (
    InvalidEdits,
    Outcome,
    Ready,
    Refused,
    Stale,
    confirm,
)

WED_BEFORE = date(2027, 1, 27)


def entry(
    class_name: str | None,
    status: str,
    pupils: list[str],
    periods: list[int] | None = None,
    others: str = "unspecified",
) -> dict[str, Any]:
    return {
        "class_name": class_name,
        "periods": periods,
        "others": others,
        "exceptions": [{"name": name, "status": status, "note": None} for name in pupils],
    }


def late(class_name: str | None, *pupils: str) -> dict[str, Any]:
    return entry(class_name, "late", list(pupils))


def outcome(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    classes: list[dict[str, Any]],
    utterance: str = "…",
    **more: Any,
) -> Outcome:
    """`…` stands for a sentence that names exactly the pupils of the request."""
    wanted = [ClassAttendance.model_validate(c) for c in classes]
    if utterance == "…":
        utterance = ", ".join(e.name for c in wanted for e in c.exceptions)
    return attendance.propose(conn, teacher_id, day, wanted, utterance, **more)


def propose(*args: Any, **more: Any) -> Ready:
    found = outcome(*args, **more)
    assert isinstance(found, Ready), found
    return found


def card_of(ready_: Ready) -> AttendanceCard:
    assert isinstance(ready_.card, AttendanceCard)
    return ready_.card


def save(conn: sqlite3.Connection, *classes: dict[str, Any]) -> dict[str, Any]:
    return confirm(conn, T, propose(conn, T, TUE, list(classes)).card.proposal_id, None)


def ready(conn: sqlite3.Connection) -> int:
    return propose(conn, T, TUE, [ca("7B", ["Nihad"])]).card.proposal_id


def new_status(card: Any, first_name: str, period: int) -> str:
    [found] = [
        row.new
        for lesson in card.lessons
        if lesson.period == period
        for row in lesson.rows
        if row.name.split()[0] == first_name
    ]
    return str(found)


def saved_status(conn: sqlite3.Connection, first_name: str, period: int) -> str | None:
    row = conn.execute(
        "select a.status from attendance a join lessons l on l.id = a.lesson_id"
        " join students s on s.id = a.student_id"
        " where a.date = ? and l.period = ? and s.first_name = ?",
        (TUE.isoformat(), period, first_name),
    ).fetchone()
    return row and row["status"]


def in_two_threads(work: Callable[[], Any]) -> list[Any]:
    barrier = Barrier(2)

    def run() -> Any:
        barrier.wait()
        return work()

    with ThreadPoolExecutor(2) as pool:
        return [f.result() for f in [pool.submit(run), pool.submit(run)]]


@pytest.fixture
def tmp_db(tmp_path: Path) -> str:
    path = str(tmp_path / "school.db")
    conn = connect(path)
    seed.reset(conn)
    conn.close()
    return path


# --- A new card


def test_whole_day_is_one_card(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"]), ca("7A", ["Aysu Kərimli"])]).card
    assert [(b.class_name, b.period) for b in card.lessons] == [
        ("7B", 1),
        ("7B", 2),
        ("7A", 3),
        ("7A", 4),
    ]
    assert card.lessons[0].present_count == 14 and rows(conn, "attendance", TUE) == 0
    assert card.weekday == "çərşənbə axşamı" and card.warnings == []


def test_late_applies_to_first_period_only(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [late("7B", "Leyla")]).card
    assert [new_status(card, "Leyla", p) for p in (1, 2)] == ["late", "present"]


def test_absent_in_second_period_only(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"], periods=[2])]).card
    assert [b.period for b in card.lessons] == [2]
    assert new_status(card, "Nihad", 2) == "absent"


def test_class_found_from_todays_lessons(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [entry(None, "absent", ["Tunar"])], "Tunar bu gün yoxdur").card
    assert {b.class_name for b in card.lessons} == {"7A"}


def test_future_date_refused(conn: sqlite3.Connection) -> None:
    found = outcome(conn, T, TUE + timedelta(days=1), [ca("7B", ["Nihad"])])
    assert isinstance(found, Refused) and found.code == "future_date"


def test_name_not_in_sentence_is_refused(conn: sqlite3.Connection) -> None:
    found = outcome(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"])], "Nihad yoxdur")
    assert isinstance(found, Refused) and found.code == "name_not_in_sentence"
    assert rows(conn, "proposals") == 0


def test_foreign_class_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(NotAllowed):
        outcome(conn, T, TUE, [ca("7C", ["Fərid"])])


# --- Saving


def test_confirm_saves_and_journals(conn: sqlite3.Connection) -> None:
    result = save(conn, ca("7B", ["Nihad"]))
    assert rows(conn, "attendance", TUE) == 32 and saved_status(conn, "Nihad", 2) == "absent"
    line = conn.execute("select * from journal").fetchone()
    assert line["id"] == result["journal_id"] and line["utterance"] == "Nihad"


def test_double_confirm_returns_the_stored_result(conn: sqlite3.Connection) -> None:
    pid = ready(conn)
    assert confirm(conn, T, pid, None) == confirm(conn, T, pid, None)
    assert rows(conn, "journal") == 1


def test_two_tabs_save_once(tmp_db: str) -> None:
    pid = ready(connect(tmp_db))
    a, b = in_two_threads(lambda: confirm(connect(tmp_db), T, pid, None))
    assert a == b and rows(connect(tmp_db), "journal") == 1


def test_changed_data_is_refused(conn: sqlite3.Connection) -> None:
    pid = ready(conn)
    save(conn, ca("7B", ["Leyla"]))
    with pytest.raises(Stale):
        confirm(conn, T, pid, None)


def test_changed_class_list_is_refused(conn: sqlite3.Connection) -> None:
    pid = ready(conn)
    conn.execute("update students set class_id = 1 where first_name = 'Yusif'")
    conn.commit()
    with pytest.raises(Stale):
        confirm(conn, T, pid, None)


def test_other_teacher_cannot_confirm(conn: sqlite3.Connection) -> None:
    pid = ready(conn)
    before = dump(conn)
    with pytest.raises(NotAllowed):
        confirm(conn, 2, pid, None)
    with pytest.raises(NotAllowed):
        proposals.cancel(conn, 2, pid)
    assert dump(conn) == before


def test_edits_are_saved(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"])]).card
    first, row = card.lessons[0], card.lessons[0].rows[0]
    edits = AttendanceEdits(selected_lessons=[first.lesson_id], statuses={row.row_id: "excused"})
    confirm(conn, T, card.proposal_id, edits)
    assert saved_status(conn, "Nihad", 1) == "excused" and rows(conn, "attendance", TUE) == 16


def test_edits_outside_the_card_are_refused(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"])]).card
    ids = [b.lesson_id for b in card.lessons]
    foreign = conn.execute("select max(id) from lessons").fetchone()[0]
    both = {b.rows[0].row_id: "late" for b in card.lessons}
    for edits in (
        {"selected_lessons": [foreign], "statuses": {}},
        {"selected_lessons": ids, "statuses": {f"{ids[0]}-1": "absent"}},
        {"selected_lessons": ids, "statuses": {card.lessons[0].rows[0].row_id: "ill"}},
        {"selected_lessons": ids, "statuses": both},
        {"selected_lessons": [], "statuses": {}},
    ):
        with pytest.raises(InvalidEdits):
            confirm(conn, T, card.proposal_id, edits)
    assert rows(conn, "attendance", TUE) == 0 and rows(conn, "journal") == 0

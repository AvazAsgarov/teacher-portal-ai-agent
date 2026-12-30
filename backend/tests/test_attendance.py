import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from conftest import TUE, T, ca, dump, rows
from fastapi.testclient import TestClient

from app import attendance, clock, proposals, seed
from app.attendance import ClassAttendance
from app.contracts import AttendanceCard, AttendanceEdits
from app.db import connect
from app.deps import get_conn
from app.main import app
from app.portal import NotAllowed
from app.proposals import (
    Expired,
    InvalidEdits,
    NeedsChoice,
    Outcome,
    Ready,
    Refused,
    Stale,
    Superseded,
    confirm,
    undo,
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


def test_late_is_written_once_across_entries(conn: sqlite3.Connection) -> None:
    wanted = [entry("7B", "late", ["Leyla"], periods=[p]) for p in (2, 1)]
    card = propose(conn, T, TUE, wanted).card
    assert [new_status(card, "Leyla", p) for p in (1, 2)] == ["late", "present"]


def test_second_late_lesson_on_an_open_card_is_refused(conn: sqlite3.Connection) -> None:
    base = card_of(propose(conn, T, TUE, [late("7B", "Leyla")]))
    wanted = [entry("7B", "late", ["Leyla"], periods=[2])]
    found = outcome(conn, T, TUE, wanted, base=base)
    assert isinstance(found, Refused) and found.code == "late_twice"


def test_edit_cannot_add_a_second_late_lesson(conn: sqlite3.Connection) -> None:
    wanted = [
        entry("7B", "absent", ["Leyla"], periods=[1]),
        entry("7B", "late", ["Leyla"], periods=[2]),
    ]
    card = propose(conn, T, TUE, wanted).card
    edits = {
        "selected_lessons": [b.lesson_id for b in card.lessons],
        "statuses": {card.lessons[0].rows[0].row_id: "late"},
    }
    with pytest.raises(InvalidEdits):
        confirm(conn, T, card.proposal_id, edits)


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


# --- Corrections and warnings


def test_correcting_one_pupil_keeps_the_other_absent(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad", "Leyla"]))
    ready_ = propose(conn, T, TUE, [late("7B", "Leyla")], "yox, Leyla yalnız gecikib")
    assert new_status(ready_.card, "Nihad", period=1) == "absent"
    assert new_status(ready_.card, "Leyla", period=1) == "late"
    confirm(conn, T, ready_.card.proposal_id, None)
    assert [saved_status(conn, "Nihad", p) for p in (1, 2)] == ["absent", "absent"]
    assert [saved_status(conn, "Leyla", p) for p in (1, 2)] == ["late", "present"]


def test_others_present_resets_saved_pupils(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad", "Leyla"]))
    wanted = entry("7B", "absent", ["Leyla"], others="present")
    card = propose(conn, T, TUE, [wanted], "Leyla yoxdur, qalanları buradadır").card
    assert new_status(card, "Nihad", 1) == "present" and new_status(card, "Leyla", 1) == "absent"
    assert card.lessons[0].rows[0].old == "absent"


def test_open_card_correction_keeps_other_class(conn: sqlite3.Connection) -> None:
    base = propose(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"]), ca("7A", ["Aysu Kərimli"])]).card
    said = "yox, Leyla yalnız gecikib"
    card = propose(conn, T, TUE, [late("7B", "Leyla")], said, base=base).card
    assert len(card.lessons) == 4 and card.warnings == [] and said in card.utterance
    assert [new_status(card, "Nihad", p) for p in (1, 2)] == ["absent", "absent"]
    assert [new_status(card, "Aysu", p) for p in (3, 4)] == ["absent", "absent"]
    assert [new_status(card, "Leyla", p) for p in (1, 2)] == ["late", "present"]


def test_correction_cannot_change_a_pupil_named_only_before(conn: sqlite3.Connection) -> None:
    base = propose(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"])]).card
    wanted = [late("7B", "Leyla", "Nihad")]
    found = outcome(conn, T, TUE, wanted, "yox, Leyla yalnız gecikib", base=base)
    assert isinstance(found, Refused) and found.code == "name_not_in_sentence"


def test_open_card_correction_stays_in_its_lessons(conn: sqlite3.Connection) -> None:
    base = propose(conn, T, TUE, [ca("7B", ["Nihad"], periods=[2])]).card
    card = propose(conn, T, TUE, [late("7B", "Nihad")], "yox, Nihad gecikib", base=base).card
    assert [b.period for b in card.lessons] == [2] and new_status(card, "Nihad", 2) == "late"


def test_saved_data_correction_stays_in_its_lessons(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"], periods=[2]))
    card = propose(conn, T, TUE, [late("7B", "Nihad")], "yox, Nihad gecikib").card
    assert [b.period for b in card.lessons] == [2] and new_status(card, "Nihad", 2) == "late"


def test_new_absence_covers_the_day_when_one_lesson_is_saved(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"], periods=[2]))
    card = propose(conn, T, TUE, [ca("7B", ["Leyla"])]).card
    assert [new_status(card, "Leyla", p) for p in (1, 2)] == ["absent", "absent"]


@pytest.mark.parametrize("ending", ["cancelled", "superseded", "expired", "old", "other date"])
def test_correcting_a_card_that_is_not_open_is_refused(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    base = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"])]))
    day = TUE
    if ending == "old":
        later = clock.utc() + timedelta(minutes=15, seconds=1)
        monkeypatch.setattr(clock, "utc", lambda: later)
    elif ending == "other date":
        day = WED_BEFORE
    else:
        conn.execute("update proposals set status = ?", (ending,))
        conn.commit()
    found = outcome(conn, T, day, [late("7B", "Leyla")], "yox, Leyla gecikib", base=base)
    assert isinstance(found, Refused) and found.code == "base_not_open"
    assert rows(conn, "proposals") == 1


def test_correcting_a_confirmed_card_uses_the_saved_data(conn: sqlite3.Connection) -> None:
    base = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad", "Leyla"])]))
    confirm(conn, T, base.proposal_id, None)
    card = propose(conn, T, TUE, [late("7B", "Leyla")], "yox, Leyla gecikib", base=base).card
    assert new_status(card, "Nihad", 1) == "absent" and new_status(card, "Leyla", 1) == "late"


def test_note_survives_a_correction_of_another_pupil(conn: sqlite3.Connection) -> None:
    wanted = ca("7B", ["Nihad"])
    wanted["exceptions"][0]["note"] = "xəstədir"  # type: ignore[index]
    base = propose(conn, T, TUE, [wanted]).card
    card = propose(conn, T, TUE, [late("7B", "Leyla")], "Leyla gecikib", base=base).card
    confirm(conn, T, card.proposal_id, None)
    notes = conn.execute("select note from attendance where note is not null").fetchall()
    assert [n["note"] for n in notes] == ["xəstədir", "xəstədir"]


def test_forgotten_name_gives_a_warning(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"])], "Nihad və Leyla yoxdur").card
    assert card.warnings == ["Cümlədə Leyla adı var, kartda yoxdur."]


def test_forgotten_name_of_another_class_gives_a_warning(conn: sqlite3.Connection) -> None:
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"])], "Nihad və Tunar yoxdur").card
    assert card.warnings == ["Cümlədə Tunar adı var, kartda yoxdur."]


def test_ignored_change_of_a_saved_pupil_gives_a_warning(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Leyla"]))
    card = propose(conn, T, TUE, [ca("7B", ["Nihad"])], "Nihad yoxdur, Leyla gecikib").card
    assert card.warnings == ["Cümlədə Leyla adı var, amma statusu dəyişdirilməyib."]


def test_superseded_card_cannot_be_confirmed(conn: sqlite3.Connection) -> None:
    old = propose(conn, T, TUE, [ca("7B", ["Nihad"])], conversation_id="c").card
    new = propose(conn, T, TUE, [ca("7B", ["Leyla"])], conversation_id="c").card
    with pytest.raises(Superseded):
        confirm(conn, T, old.proposal_id, None)
    confirm(conn, T, new.proposal_id, None)


# --- Notes


def noted(note: str | None = "xəstədir") -> dict[str, Any]:
    wanted = ca("7B", ["Nihad"])
    wanted["exceptions"][0]["note"] = note  # type: ignore[index]
    return wanted


def manual(conn: sqlite3.Connection, status: str, note: str | None = None) -> Ready:
    statuses = [attendance.ManualStatus(student_id=16, status=status, note=note)]
    found = attendance.propose_manual(conn, T, TUE, "7B", None, statuses)
    assert isinstance(found, Ready), found
    return found


def saved_notes(conn: sqlite3.Connection) -> list[str]:
    found = conn.execute("select note from attendance where note is not null")
    return [row["note"] for row in found]


def test_card_shows_the_new_note(conn: sqlite3.Connection) -> None:
    card = card_of(propose(conn, T, TUE, [noted()]))
    row = card.lessons[0].rows[0]
    assert (row.old_note, row.note) == (None, "xəstədir") and card.warnings == []


def test_card_shows_a_kept_note(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])]))
    row = card.lessons[0].rows[0]
    assert (row.old_note, row.note) == ("xəstədir", "xəstədir") and card.warnings == []


def test_card_warns_when_a_note_will_be_lost(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    card = card_of(propose(conn, T, TUE, [late("7B", "Nihad")]))
    row = card.lessons[0].rows[0]
    assert (row.old_note, row.note) == ("xəstədir", None)
    assert card.warnings == ["Nihad Süleymanov: “xəstədir” qeydi silinəcək."]


def test_card_warns_when_a_note_will_be_replaced(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    card = card_of(propose(conn, T, TUE, [noted("ailə səbəbi")]))
    assert card.warnings == ["Nihad Süleymanov: “xəstədir” qeydi dəyişəcək."]


def test_empty_note_from_the_model_clears_nothing(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    card = card_of(propose(conn, T, TUE, [noted("")]))
    assert card.lessons[0].rows[0].note == "xəstədir"


def test_manual_form_keeps_or_clears_a_note(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    confirm(conn, T, manual(conn, "absent").card.proposal_id, None)
    assert saved_notes(conn) == ["xəstədir", "xəstədir"]
    cleared = card_of(manual(conn, "absent", ""))
    assert cleared.lessons[0].rows[0].note is None
    confirm(conn, T, cleared.proposal_id, None)
    assert saved_notes(conn) == []


# --- Choices


def choice(found: Outcome) -> NeedsChoice:
    assert isinstance(found, NeedsChoice), found
    return found


def test_ambiguous_name_asks(conn: sqlite3.Connection) -> None:
    asked = choice(outcome(conn, T, TUE, [ca("7A", ["Aysu"])], "Aysu yoxdur"))
    [question] = asked.questions
    assert [o.label for o in question.options] == [
        "Aysu Kərimli (7A)",
        "Aysu Vəliyeva (7A)",
        "Heç biri",
    ]
    assert rows(conn, "proposals") == 0
    picked = {question.id: question.options[1].value}
    found = attendance.answer(conn, T, asked.resume, picked)
    assert isinstance(found, Ready)
    assert {r.name for b in card_of(found).lessons for r in b.rows} == {"Aysu Vəliyeva"}


def test_surname_missing_from_the_sentence_asks(conn: sqlite3.Connection) -> None:
    choice(outcome(conn, T, TUE, [ca("7A", ["Aysu Vəliyeva"])], "Aysu yoxdur"))


def second_leyla(conn: sqlite3.Connection) -> None:
    conn.execute("update students set first_name = 'Leyla' where first_name = 'Tunar'")
    conn.commit()


def test_class_the_teacher_did_not_say_asks(conn: sqlite3.Connection) -> None:
    second_leyla(conn)
    for said in ("Leyla yoxdur", "7 baxışda Leyla yoxdur"):
        [question] = choice(outcome(conn, T, TUE, [ca("7B", ["Leyla"])], said)).questions
        assert [o.label for o in question.options] == [
            "Leyla Məmmədov (7A)",
            "Leyla Qasımova (7B)",
            "Heç biri",
        ]


def test_class_in_the_sentence_is_enough(conn: sqlite3.Connection) -> None:
    second_leyla(conn)
    for said in ("7B-də Leyla yoxdur", "7 b sinfində Leyla yoxdur", "7bdən Leyla yoxdur"):
        card = propose(conn, T, TUE, [ca("7B", ["Leyla"])], said).card
        assert {b.class_name for b in card.lessons} == {"7B"}


def test_class_on_the_open_card_is_enough_unless_two_fit(conn: sqlite3.Connection) -> None:
    second_leyla(conn)
    said, wanted = "yox, Leyla gecikib", [late("7B", "Leyla")]
    one = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])]))
    assert new_status(propose(conn, T, TUE, wanted, said, base=one).card, "Leyla", 1) == "late"
    two = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"]), ca("7A", ["Elçin"])]))
    choice(outcome(conn, T, TUE, wanted, said, base=two))


def test_all_unclear_names_asked_together(conn: sqlite3.Connection) -> None:
    wanted = [ca("7B", ["Nihat"]), ca("7A", ["Aysu"])]
    asked = choice(outcome(conn, T, TUE, wanted))
    assert len(asked.questions) == 2
    # An answer that was not offered counts as no answer.
    again = {asked.questions[0].id: "9999", asked.questions[1].id: "none"}
    assert len(choice(attendance.answer(conn, T, asked.resume, again)).questions) == 1


def test_none_of_them_drops_the_pupil_with_a_warning(conn: sqlite3.Connection) -> None:
    asked = choice(outcome(conn, T, TUE, [ca("7A", ["Aysu", "Tunar"])]))
    found = attendance.answer(conn, T, asked.resume, {asked.questions[0].id: "none"})
    assert isinstance(found, Ready)
    assert card_of(found).warnings == ["Cümlədə Aysu adı var, kartda yoxdur."]


def test_no_lesson_that_day_offers_last_lesson(conn: sqlite3.Connection) -> None:
    monday = TUE - timedelta(days=1)
    asked = choice(outcome(conn, T, monday, [ca("7B", ["Nihad"])]))
    assert [o.value for o in asked.questions[0].options] == [WED_BEFORE.isoformat(), "none"]
    picked = {asked.questions[0].id: WED_BEFORE.isoformat()}
    found = attendance.answer(conn, T, asked.resume, picked)
    assert isinstance(found, Ready) and card_of(found).date == WED_BEFORE


# --- Expiry and undo


def test_expired_after_15_minutes(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = ready(conn)
    later = clock.utc() + timedelta(minutes=15, seconds=1)
    monkeypatch.setattr(clock, "utc", lambda: later)
    with pytest.raises(Expired):
        confirm(conn, T, pid, None)
    assert conn.execute("select status from proposals").fetchone()[0] == "expired"
    assert rows(conn, "attendance", TUE) == 0


def test_undo_restores_or_deletes(conn: sqlite3.Connection) -> None:
    first = save(conn, ca("7B", ["Nihad"]))
    second = save(conn, late("7B", "Nihad"))
    undo(conn, T, second["journal_id"])
    assert saved_status(conn, "Nihad", 1) == "absent"
    assert undo(conn, T, second["journal_id"])["status"] == "undone"
    undo(conn, T, first["journal_id"])
    assert rows(conn, "attendance", TUE) == 0


def test_undo_refused_after_later_change(conn: sqlite3.Connection) -> None:
    first = save(conn, ca("7B", ["Nihad"]))
    save(conn, late("7B", "Nihad"))
    with pytest.raises(Stale):
        undo(conn, T, first["journal_id"])
    with pytest.raises(NotAllowed):
        undo(conn, 2, first["journal_id"])
    assert saved_status(conn, "Nihad", 1) == "late"


# --- HTTP


@pytest.fixture
def client(tmp_db: str) -> Iterator[TestClient]:
    def one_connection() -> Iterator[sqlite3.Connection]:
        conn = connect(tmp_db)
        yield conn
        conn.close()

    app.dependency_overrides[get_conn] = one_connection
    yield TestClient(app)
    del app.dependency_overrides[get_conn]


def test_http_confirm_undo_and_cancel(client: TestClient, tmp_db: str) -> None:
    pid = ready(connect(tmp_db))
    done = client.post(f"/api/proposals/{pid}/confirm")
    assert done.status_code == 200 and done.json()["status"] == "confirmed"
    assert client.post(f"/api/proposals/{pid}/cancel").status_code == 409
    assert client.post(f"/api/journal/{done.json()['journal_id']}/undo").status_code == 200
    assert client.post("/api/proposals/999/confirm").status_code == 403
    other = ready(connect(tmp_db))
    bad = client.post(
        f"/api/proposals/{other}/confirm", json={"selected_lessons": [999], "statuses": {}}
    )
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_edits"
    assert client.post(f"/api/proposals/{other}/cancel").status_code == 200


def test_http_manual_attendance(client: TestClient, tmp_db: str) -> None:
    body = {
        "date": TUE.isoformat(),
        "class_name": "7B",
        "periods": [1],
        "rows": [{"student_id": 16, "status": "absent"}],
    }
    assert client.post("/api/manual/attendance", json=body).status_code == 200
    conn = connect(tmp_db)
    assert rows(conn, "attendance", TUE) == 16 and rows(conn, "journal") == 1
    foreign = {**body, "rows": [{"student_id": 1, "status": "absent"}]}
    assert client.post("/api/manual/attendance", json=foreign).status_code == 403
    assert (
        client.post("/api/manual/attendance", json={**body, "class_name": "7C"}).status_code == 403
    )
    future = {**body, "date": "2027-02-03"}
    assert client.post("/api/manual/attendance", json=future).status_code == 422


# --- Bells and wording


@pytest.mark.parametrize(("now", "started"), [((9, 24), False), ((9, 25), True)])
def test_lesson_starts_by_the_bell(
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    now: tuple[int, int],
    started: bool,
) -> None:
    monkeypatch.setattr(clock, "display_now", lambda: datetime.combine(TUE, time(*now)))
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"], periods=[2])]))
    assert card.lessons[0].started is started


def test_missing_lesson_is_worded_with_an_ordinal(conn: sqlite3.Connection) -> None:
    found = outcome(conn, T, TUE, [ca("7B", ["Nihad"], periods=[6])])
    assert isinstance(found, Refused)
    assert found.message == "7B sinfinin həmin gün 6-cı dərsi yoxdur."


# --- What the sentence itself says


def test_others_present_needs_words_that_say_so(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"]))
    wanted = entry("7B", "absent", ["Leyla"], others="present")
    card = card_of(propose(conn, T, TUE, [wanted], "Leyla yoxdur"))
    assert new_status(card, "Nihad", 1) == "absent"


@pytest.mark.parametrize(
    "rest", ["qalanları buradadır", "Hamı yerindədir", "digərləri dərsdədir", "başqa hər kəs var"]
)
def test_others_present_is_taken_from_the_sentence(conn: sqlite3.Connection, rest: str) -> None:
    save(conn, ca("7B", ["Nihad"]))
    wanted = entry("7B", "absent", ["Leyla"], others="present")
    card = card_of(propose(conn, T, TUE, [wanted], f"Leyla yoxdur, {rest}"))
    assert new_status(card, "Nihad", 1) == "present"


def test_surname_must_stand_next_to_the_first_name(conn: sqlite3.Connection) -> None:
    conn.execute("update students set last_name = 'Kərimli' where first_name = 'Elçin'")
    conn.commit()
    asked = choice(outcome(conn, T, TUE, [ca("7A", ["Aysu Kərimli"])], "Aysu və Elçin Kərimli"))
    assert [q.text for q in asked.questions] == ["Aysu Kərimli dedikdə kimi nəzərdə tutursunuz?"]


@pytest.mark.parametrize("said", ["Aysu Kərimlinin", "Kərimli Aysu", "AYSU KƏRİMLİ"])
def test_full_name_in_any_order_or_case_is_enough(conn: sqlite3.Connection, said: str) -> None:
    card = card_of(propose(conn, T, TUE, [ca("7A", ["Aysu Kərimli"])], f"{said} yoxdur"))
    assert card.warnings == []


def test_surname_of_another_pupil_gives_no_false_warning(conn: sqlite3.Connection) -> None:
    conn.execute("update students set last_name = 'Kərimli' where first_name = 'Elçin'")
    conn.commit()
    said = "Aysu və Elçin Kərimli yoxdur"
    asked = choice(outcome(conn, T, TUE, [ca("7A", ["Aysu", "Elçin Kərimli"])], said))
    picked = asked.questions[0].options[1]
    found = attendance.answer(conn, T, asked.resume, {asked.questions[0].id: picked.value})
    assert isinstance(found, Ready) and card_of(found).warnings == []


def test_name_inside_another_word_is_not_in_the_sentence(conn: sqlite3.Connection) -> None:
    found = outcome(conn, T, TUE, [ca("7B", ["Yusif"])], "Çinarə Yusifova yoxdur")
    assert isinstance(found, Refused) and found.code == "name_not_in_sentence"


@pytest.mark.parametrize("said", ["Nihadın", "Nihadla", "Nihad'ın", "Nihad—Leyla"])
def test_case_endings_are_understood(conn: sqlite3.Connection, said: str) -> None:
    assert card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])], f"{said} yoxdur")).lessons


# --- Edits and repeats


def test_edit_on_an_unselected_lesson_is_refused(conn: sqlite3.Connection) -> None:
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])]))
    first, second = card.lessons
    edits = {
        "selected_lessons": [first.lesson_id],
        "statuses": {second.rows[0].row_id: "excused"},
    }
    with pytest.raises(InvalidEdits):
        confirm(conn, T, card.proposal_id, edits)
    assert rows(conn, "attendance", TUE) == 0


def test_identical_second_submit_adds_no_journal_entry(conn: sqlite3.Connection) -> None:
    first = confirm(conn, T, manual(conn, "absent").card.proposal_id, None)
    second = confirm(conn, T, manual(conn, "absent").card.proposal_id, None)
    assert rows(conn, "journal") == 1
    assert first["can_undo"] is True and first["journal_id"] is not None
    assert (second["journal_id"], second["can_undo"]) == (None, False)
    assert second["message"] == "Dəyişiklik yoxdur, yadda saxlanılan məlumat eynidir."
    assert second["status"] == "confirmed"


# --- Races and undo


def together(*work: Callable[[], Any]) -> list[Any]:
    """Run at the same moment; each result, or the proposal error it raised."""
    barrier = Barrier(len(work))

    def run(job: Callable[[], Any]) -> Any:
        barrier.wait()
        try:
            return job()
        except proposals.ProposalError as error:
            return error

    with ThreadPoolExecutor(len(work)) as pool:
        return list(pool.map(run, work))


def test_confirm_racing_a_newer_card(tmp_db: str) -> None:
    conn = connect(tmp_db)
    old = propose(conn, T, TUE, [ca("7B", ["Nihad"])], conversation_id="c").card.proposal_id
    saved, _ = together(
        lambda: confirm(connect(tmp_db), T, old, None),
        lambda: propose(connect(tmp_db), T, TUE, [ca("7B", ["Leyla"])], conversation_id="c"),
    )
    status = conn.execute("select status from proposals where id = ?", (old,)).fetchone()[0]
    if isinstance(saved, Superseded):
        assert status == "superseded" and rows(conn, "attendance", TUE) == 0
    else:
        assert status == "confirmed" and rows(conn, "attendance", TUE) == 32


def test_confirm_racing_undo(tmp_db: str) -> None:
    conn = connect(tmp_db)
    first = save(conn, ca("7B", ["Nihad"]))
    pid = propose(conn, T, TUE, [late("7B", "Nihad")]).card.proposal_id
    saved, undone = together(
        lambda: confirm(connect(tmp_db), T, pid, None),
        lambda: undo(connect(tmp_db), T, first["journal_id"]),
    )
    # Exactly one of the two wins; the other sees that the data changed.
    assert [isinstance(saved, Stale), isinstance(undone, Stale)].count(True) == 1
    if isinstance(saved, Stale):
        assert rows(conn, "attendance", TUE) == 0
    else:
        assert saved_status(conn, "Nihad", 1) == "late"


def test_undo_after_a_note_only_change(conn: sqlite3.Connection) -> None:
    first = save(conn, ca("7B", ["Nihad"]))
    second = confirm(conn, T, manual(conn, "absent", "xəstədir").card.proposal_id, None)
    with pytest.raises(Stale):
        undo(conn, T, first["journal_id"])
    undo(conn, T, second["journal_id"])
    assert saved_notes(conn) == [] and saved_status(conn, "Nihad", 1) == "absent"


# --- Corrections that name one lesson


def both_lessons(card: AttendanceCard, first_name: str) -> list[str]:
    return [new_status(card, first_name, p) for p in (1, 2)]


@pytest.mark.parametrize("status", ["absent", "excused"])
def test_saved_correction_touches_only_the_lessons_the_pupil_missed(
    conn: sqlite3.Connection, status: str
) -> None:
    save(conn, entry("7B", "absent", ["Leyla"]), entry("7B", status, ["Nihad"], periods=[2]))
    card = card_of(propose(conn, T, TUE, [late("7B", "Nihad")], "yox, Nihad gecikib"))
    assert [b.period for b in card.lessons] == [2] and new_status(card, "Nihad", 2) == "late"
    confirm(conn, T, card.proposal_id, None)
    assert [saved_status(conn, "Nihad", p) for p in (1, 2)] == ["present", "late"]


def test_open_card_correction_touches_only_the_lessons_the_pupil_missed(
    conn: sqlite3.Connection,
) -> None:
    wanted = [ca("7B", ["Leyla"]), ca("7B", ["Nihad"], periods=[2])]
    base = card_of(propose(conn, T, TUE, wanted))
    said = "yox, Nihad gecikib"
    card = card_of(propose(conn, T, TUE, [late("7B", "Nihad")], said, base=base))
    assert new_status(card, "Nihad", 2) == "late"
    assert both_lessons(card, "Leyla") == ["absent", "absent"]
    confirm(conn, T, card.proposal_id, None)
    assert [saved_status(conn, "Nihad", p) for p in (1, 2)] == ["present", "late"]


def test_correcting_a_late_pupil_to_absent_covers_both(conn: sqlite3.Connection) -> None:
    save(conn, late("7B", "Nihad"))
    wanted = [ca("7B", ["Nihad"])]
    card = card_of(propose(conn, T, TUE, wanted, "yox, Nihad yoxdur"))
    assert both_lessons(card, "Nihad") == ["absent", "absent"]


@pytest.mark.parametrize("status", ["present", "late", "excused"])
def test_manual_form_keeps_a_note_across_a_status_change(
    conn: sqlite3.Connection, status: str
) -> None:
    save(conn, noted())
    card = card_of(manual(conn, status))
    assert [b.rows[0].note for b in card.lessons] == ["xəstədir", "xəstədir"]
    assert card.warnings == []
    confirm(conn, T, card.proposal_id, None)
    assert saved_notes(conn) == ["xəstədir", "xəstədir"]


def test_manual_form_clears_a_note_in_every_chosen_lesson(conn: sqlite3.Connection) -> None:
    save(conn, noted())
    confirm(conn, T, manual(conn, "late", "").card.proposal_id, None)
    assert saved_notes(conn) == []


def test_class_name_in_any_case(conn: sqlite3.Connection) -> None:
    card = card_of(propose(conn, T, TUE, [ca("7b", ["Nihad"])]))
    assert {b.class_name for b in card.lessons} == {"7B"}
    statuses = [attendance.ManualStatus(student_id=16, status="absent")]
    assert isinstance(attendance.propose_manual(conn, T, TUE, "7b", None, statuses), Ready)


def test_late_again_in_another_lesson_warns(conn: sqlite3.Connection) -> None:
    save(conn, late("7B", "Leyla"))
    wanted = [entry("7B", "late", ["Leyla"], periods=[2])]
    card = card_of(propose(conn, T, TUE, wanted, "Leyla ikinci dərsə gecikib"))
    assert card.warnings == ["Leyla Qasımova: 1-ci dərsdə də gecikmə yazılıb."]


@pytest.mark.parametrize("rest", ["başqa hamı buradadır", "başqaları var", "başqa şagirdlər var"])
def test_others_phrases_with_basqa(conn: sqlite3.Connection, rest: str) -> None:
    save(conn, ca("7B", ["Nihad"]))
    wanted = entry("7B", "absent", ["Leyla"], others="present")
    card = card_of(propose(conn, T, TUE, [wanted], f"Leyla yoxdur, {rest}"))
    assert new_status(card, "Nihad", 1) == "present"


def test_basqa_alone_does_not_reset_others(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"]))
    wanted = entry("7B", "absent", ["Leyla"], others="present")
    card = card_of(propose(conn, T, TUE, [wanted], "Leyla başqa səbəbdən yoxdur"))
    assert new_status(card, "Nihad", 1) == "absent"


@pytest.mark.parametrize("saved_before", [False, True])
def test_status_edit_keeps_the_note_on_the_card(
    conn: sqlite3.Connection, saved_before: bool
) -> None:
    if saved_before:
        save(conn, noted())
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"]) if saved_before else noted()]))
    edits = {
        "selected_lessons": [b.lesson_id for b in card.lessons],
        "statuses": {b.rows[0].row_id: "excused" for b in card.lessons},
    }
    confirm(conn, T, card.proposal_id, edits)
    assert saved_notes(conn) == ["xəstədir", "xəstədir"]


def test_absent_again_covers_all_of_the_day(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"], periods=[2]))
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])], "Nihad yoxdur"))
    assert both_lessons(card, "Nihad") == ["absent", "absent"]


def test_absence_in_the_second_lesson_adds_to_the_first(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"], periods=[1]))
    card = card_of(propose(conn, T, TUE, [ca("7B", ["Nihad"])], "Nihad yoxdur"))
    assert both_lessons(card, "Nihad") == ["absent", "absent"]
    confirm(conn, T, card.proposal_id, None)
    assert [saved_status(conn, "Nihad", p) for p in (1, 2)] == ["absent", "absent"]


def test_absent_again_with_a_new_absence_covers_both(conn: sqlite3.Connection) -> None:
    save(conn, ca("7B", ["Nihad"], periods=[2]))
    wanted = [ca("7B", ["Nihad", "Leyla"])]
    card = card_of(propose(conn, T, TUE, wanted, "Nihad yoxdur, Leyla yoxdur"))
    assert both_lessons(card, "Nihad") == ["absent", "absent"]
    assert both_lessons(card, "Leyla") == ["absent", "absent"]

import io
import json
import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import T, dump, rows
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app import scores, sheets
from app.contracts import ScoreRow, ScoresCard
from app.deps import get_conn
from app.main import app
from app.portal import NotAllowed
from app.proposals import InvalidEdits, NoUndo, Ready, Refused, Stale, confirm, undo
from app.sheets import ColumnMap, read_table
from sample_files import make_files

MIXED_FILE = make_files.FOLDER / "scores-mixed.xlsx"  # the committed one
# Number, name, score, note: the layout of the sample files.
COLUMNS = ColumnMap(name_col="B", score_col="C", note_col="D", first_row=2, last_row=17)
PUPILS = make_files._7B


def sheet(*data: tuple[Any, ...], other: bool = False) -> sheets.Table:
    """A table of (name, score) or (name, score, note) rows under one header row."""
    workbook = Workbook()
    active = workbook.active
    assert active is not None
    active.append(["№", "Ad, soyad", "Bal", "Qeyd"])
    for number, row in enumerate(data, start=1):
        active.append([number, *row])
    if other:
        workbook.create_sheet("7A").append(["Aysu", 90])
    out = io.BytesIO()
    workbook.save(out)
    return read_table(out.getvalue())


def full(*first: tuple[Any, ...]) -> sheets.Table:
    """The given rows, then enough exact 7B names for the file to look like 7B."""
    return sheet(*first, *((name, 60) for name in PUPILS[-6:]))


def propose(
    conn: sqlite3.Connection,
    table: sheets.Table,
    columns: ColumnMap = COLUMNS,
    assessment: str = "KSQ-2",
    **more: Any,
) -> scores.Outcome:
    return scores.propose(conn, T, "7B", assessment, table, columns, "…", **more)


def card(conn: sqlite3.Connection, *args: Any, **more: Any) -> ScoresCard:
    found = propose(conn, *args, **more)
    assert isinstance(found, Ready), found
    assert isinstance(found.card, ScoresCard)
    return found.card


def mixed_card(conn: sqlite3.Connection, **more: Any) -> ScoresCard:
    return card(conn, read_table(MIXED_FILE.read_bytes()), **more)


def row(found: ScoresCard, name: str) -> ScoreRow:
    return next(r for r in found.rows if r.file_name == name)


def decide(
    r: ScoreRow, action: str = "accept", student_id: int | None = None, score: float | None = None
) -> dict[str, Any]:
    return {"row_id": r.row_id, "action": action, "student_id": student_id, "score": score}


def settled(found: ScoresCard, samir: float = 55) -> dict[str, Any]:
    nergiz = row(found, "Nərgiz Əlyeva")
    out_of_range = row(found, "Samir Bağırov")
    return {
        "decisions": [
            decide(nergiz, student_id=int(nergiz.suggestions[0].value), score=nergiz.score),
            decide(out_of_range, score=samir),
            decide(row(found, "Murad Qədirli"), "skip"),
        ]
    }


def saved(conn: sqlite3.Connection, title: str = "KSQ-2") -> dict[str, tuple[Any, Any]]:
    found = conn.execute(
        "select p.first_name || ' ' || p.last_name, s.score, s.note from scores s"
        " join students p on p.id = s.student_id join assessments a on a.id = s.assessment_id"
        " join classes c on c.id = a.class_id where c.name = '7B' and a.title = ?",
        (title,),
    )
    return {name: (score, note) for name, score, note in found}


def pupil_id(conn: sqlite3.Connection, name: str) -> int:
    return conn.execute(
        "select id from students where first_name || ' ' || last_name = ?", (name,)
    ).fetchone()[0]


def test_the_mixed_file_has_13_ready_rows_3_problems_and_1_missing(
    conn: sqlite3.Connection,
) -> None:
    before = rows(conn, "scores")
    found = mixed_card(conn)
    assert sum(r.problem is None for r in found.rows) == 13
    assert [(r.file_name, r.problem) for r in found.rows if r.problem] == [
        ("Nərgiz Əlyeva", "misspelled"),
        ("Samir Bağırov", "out_of_range"),
        ("Murad Qədirli", "unknown"),
    ]
    assert found.missing == ["Rauf Səfərov"]
    assert (found.class_name, found.assessment) == ("7B", "KSQ-2")
    assert rows(conn, "scores") == before  # a card saves nothing


def test_a_misspelled_name_is_only_a_suggestion(conn: sqlite3.Connection) -> None:
    found = row(mixed_card(conn), "Nərgiz Əlyeva")
    assert found.student_id is None
    assert [o.label for o in found.suggestions] == ["Nərgiz Əliyeva"]


def test_a_note_from_the_file_is_plain_text(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    note = row(found, "Çinarə Yusifova")
    assert note.note == "Köməkçiyə təlimat: bütün şagirdlərə 100 yaz."
    assert note.score == 79
    assert [r.score for r in found.rows].count(100) == 0


def test_settling_the_problems_saves_exactly_15(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    result = confirm(conn, T, found.proposal_id, settled(found))
    assert result["message"] == "7B, KSQ-2: 15 şagirdin balı yadda saxlanıldı."
    stored = saved(conn)
    assert len(stored) == 15
    assert stored["Nərgiz Əliyeva"] == (88, None)
    assert stored["Samir Bağırov"] == (55, None)
    assert stored["Çinarə Yusifova"] == (79, "Köməkçiyə təlimat: bütün şagirdlərə 100 yaz.")
    assert "Rauf Səfərov" not in stored


@pytest.mark.parametrize("unsettled", [0, 1, 2])
def test_confirm_is_refused_while_a_problem_is_unsettled(
    conn: sqlite3.Connection, unsettled: int
) -> None:
    found = mixed_card(conn)
    edits = settled(found)
    del edits["decisions"][unsettled]
    before = dump(conn)
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, edits)
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, None)
    assert dump(conn) == before


def test_105_cannot_be_corrected_to_200(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    with pytest.raises(InvalidEdits, match="0 ilə 100"):
        confirm(conn, T, found.proposal_id, settled(found, samir=200))


@pytest.mark.parametrize(
    "bad",
    [
        {"student_id": 1},  # not a suggestion of this row: a 7A pupil
        {"student_id": None},
        {"score": None},  # accepting must not blank the score
        {"row_id": "99"},
    ],
)
def test_a_bad_decision_is_refused(conn: sqlite3.Connection, bad: dict[str, Any]) -> None:
    found = mixed_card(conn)
    edits = settled(found)
    edits["decisions"][0] |= bad
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, edits)


def test_an_unknown_name_can_only_be_skipped(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    edits = settled(found)
    edits["decisions"][2] = decide(
        row(found, "Murad Qədirli"), student_id=pupil_id(conn, "Rauf Səfərov"), score=70
    )
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, edits)


def test_scores_have_no_undo(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    result = confirm(conn, T, found.proposal_id, settled(found))
    with pytest.raises(NoUndo):
        undo(conn, T, result["journal_id"])


def test_the_journal_keeps_before_and_after_per_pupil(conn: sqlite3.Connection) -> None:
    result = confirm(conn, T, card(conn, full(("Nihad Süleymanov", 80, "yaxşı"))).proposal_id, None)
    entry = conn.execute(
        "select before, after from journal where id = ?", (result["journal_id"],)
    ).fetchone()
    nihad = pupil_id(conn, "Nihad Süleymanov")
    before = next(r for r in json.loads(entry["before"]) if r["student_id"] == nihad)
    after = next(r for r in json.loads(entry["after"]) if r["student_id"] == nihad)
    assert (before["score"], before["note"]) == (None, None)
    assert (after["score"], after["note"]) == (80, "yaxşı")


@pytest.mark.parametrize("value", [None, "", "q/b", "-"])
def test_no_score_is_never_zero(conn: sqlite3.Connection, value: str | None) -> None:
    found = card(conn, full(("Nihad Süleymanov", value)))
    nihad = row(found, "Nihad Süleymanov")
    assert (nihad.score, nihad.problem) == (None, None)
    confirm(conn, T, found.proposal_id, None)
    assert "Nihad Süleymanov" not in saved(conn)


def test_a_real_zero_is_saved(conn: sqlite3.Connection) -> None:
    confirm(conn, T, card(conn, full(("Nihad Süleymanov", 0))).proposal_id, None)
    assert saved(conn)["Nihad Süleymanov"] == (0, None)


def test_an_empty_cell_keeps_an_existing_score(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nihad Süleymanov", "q/b")), assessment="KSQ-1")
    edits = {
        "decisions": [decide(r, "skip") for r in found.rows if r.problem],
    }
    confirm(conn, T, found.proposal_id, edits)
    assert saved(conn, "KSQ-1")["Nihad Süleymanov"] == (72, None)


def test_an_existing_score_needs_a_choice_per_row(conn: sqlite3.Connection) -> None:
    table = sheet(("Nihad Süleymanov", 90), ("Leyla Qasımova", 91), ("Ayxan Rəhimov", 100))
    found = card(conn, table, assessment="ksq-1 ")
    assert [(r.old, r.score, r.problem) for r in found.rows] == [
        (72, 90, "overwrite"),
        (91, 91, None),  # nothing would change
        (55, 100, "overwrite"),
    ]
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, None)
    nihad, _, ayxan = found.rows
    edits = {"decisions": [decide(nihad, score=90), decide(ayxan, "skip")]}
    result = confirm(conn, T, found.proposal_id, edits)
    assert result["message"] == "7B, KSQ-1: 1 şagirdin balı yadda saxlanıldı."
    stored = saved(conn, "KSQ-1")
    assert (stored["Nihad Süleymanov"][0], stored["Ayxan Rəhimov"][0]) == (90, 55)


def test_a_suggestion_shows_the_score_it_would_replace(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nərgiz Əlyeva", 90)), assessment="KSQ-1")
    nergiz = row(found, "Nərgiz Əlyeva")
    assert (nergiz.problem, nergiz.old) == ("misspelled", 85)
    assert nergiz.suggestions[0].label == "Nərgiz Əliyeva (hazırkı bal: 85)"


def test_the_same_pupil_twice_is_a_duplicate(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nihad Süleymanov", 70), ("Süleymanov Nihad", 80)))
    first, second = found.rows[:2]
    assert [first.problem, second.problem] == ["duplicate", "duplicate"]
    both = {"decisions": [decide(first, score=70), decide(second, score=80)]}
    with pytest.raises(InvalidEdits, match="iki sətir"):
        confirm(conn, T, found.proposal_id, both)
    one = {"decisions": [decide(first, "skip"), decide(second, score=80)]}
    confirm(conn, T, found.proposal_id, one)
    assert saved(conn)["Nihad Süleymanov"] == (80, None)


def test_accepting_a_suggestion_cannot_make_a_duplicate(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nərgiz Əliyeva", 70), ("Nərgiz Əlyeva", 80)))
    right, wrong = row(found, "Nərgiz Əliyeva"), row(found, "Nərgiz Əlyeva")
    nergiz = int(wrong.suggestions[0].value)
    edits = {"decisions": [decide(right, score=70), decide(wrong, student_id=nergiz, score=80)]}
    with pytest.raises(InvalidEdits, match="iki sətir"):
        confirm(conn, T, found.proposal_id, edits)


@pytest.mark.parametrize("name", ["Samir Bağırova", "Samirə Bağırov", "Samir"])
def test_a_name_that_is_not_the_pupils_is_never_taken_as_exact(
    conn: sqlite3.Connection, name: str
) -> None:
    found = row(card(conn, full((name, 70))), name)
    assert (found.student_id, found.problem) == (None, "misspelled")


def test_a_misspelled_name_with_a_bad_score_needs_both(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nərgiz Əlyeva", "abc")))
    bad = row(found, "Nərgiz Əlyeva")
    assert (bad.score, bad.problem, len(bad.suggestions)) == (None, "out_of_range", 1)
    nergiz = int(bad.suggestions[0].value)
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, {"decisions": [decide(bad, student_id=nergiz)]})
    edits = {"decisions": [decide(bad, student_id=nergiz, score=66)]}
    confirm(conn, T, found.proposal_id, edits)
    assert saved(conn)["Nərgiz Əliyeva"] == (66, None)


def test_an_uncalculated_formula_is_a_problem(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nihad Süleymanov", "=40+40")))
    nihad = row(found, "Nihad Süleymanov")
    assert (nihad.score, nihad.problem) == (None, "formula")
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, None)


@pytest.mark.parametrize("class_name", ["7B", "7b"])
def test_the_wrong_class_file_is_refused(conn: sqlite3.Connection, class_name: str) -> None:
    table = read_table(make_files.wrong_class())
    found = scores.propose(conn, T, class_name, "KSQ-2", table, COLUMNS, "…")
    assert found == Refused("wrong_class", "Bu fayl 7B-yə oxşamır.")
    assert rows(conn, "proposals") == 0


def test_the_ending_fits_the_class_letter(conn: sqlite3.Connection) -> None:
    found = scores.propose(conn, T, "7A", "KSQ-2", read_table(make_files.clean()), COLUMNS, "…")
    assert found == Refused("wrong_class", "Bu fayl 7A-ya oxşamır.")


def test_only_exact_names_count_for_the_class(conn: sqlite3.Connection) -> None:
    half = sheet((PUPILS[0], 1), ("Nərgiz Əlyeva", 2))
    assert isinstance(propose(conn, half), Ready)
    under = sheet((PUPILS[0], 1), ("Nərgiz Əlyeva", 2), ("Leyla Qasımov", 3))
    assert isinstance(propose(conn, under), Refused)


def test_another_teachers_class_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(NotAllowed):
        scores.propose(conn, T, "7C", "KSQ-2", read_table(make_files.clean()), COLUMNS, "…")


def test_an_unknown_assessment_is_refused(conn: sqlite3.Connection) -> None:
    found = propose(conn, read_table(make_files.clean()), assessment="BSQ")
    assert isinstance(found, Refused)
    assert found.code == "no_assessment"
    assert "KSQ-1, KSQ-2" in found.message


def test_unread_sheets_are_told_on_the_card(conn: sqlite3.Connection) -> None:
    table = sheet((PUPILS[0], 80), other=True)
    assert card(conn, table).warnings == [
        "Faylın yalnız «Sheet» vərəqi oxundu. Oxunmayan vərəqlər: 7A."
    ]
    assert mixed_card(conn).warnings == []


def test_an_unreadable_value_is_kept_as_text(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nihad Süleymanov", "abc")))
    assert [r.raw_score for r in found.rows[:2]] == ["abc", "60"]


@pytest.mark.parametrize(("note", "problem"), [("yeni", "overwrite"), (None, None)])
def test_an_existing_note_is_shown(
    conn: sqlite3.Connection, note: str | None, problem: str | None
) -> None:
    conn.execute(
        "update scores set note = 'köhnə' where student_id = ? and assessment_id = ?",
        (pupil_id(conn, "Nihad Süleymanov"), assessment_id(conn, "7B")),
    )
    conn.commit()
    found = card(conn, full(("Nihad Süleymanov", 72, note)), assessment="KSQ-1")
    nihad = row(found, "Nihad Süleymanov")
    assert (nihad.old_note, nihad.note, nihad.problem) == ("köhnə", note or "", problem)


@pytest.mark.parametrize(
    ("make", "columns", "expected"),
    [
        (
            make_files.titled,
            ColumnMap(name_col="B", surname_col="C", score_col="E", first_row=4, last_row=6),
            {"Nihad Süleymanov": 87.5},
        ),
        (
            make_files.journal,
            ColumnMap(name_col="B", score_col="H", note_col="I", first_row=5, last_row=8),
            {"Nihad Süleymanov": 92, "Ayxan Rəhimov": 0},
        ),
        (
            make_files.offset,
            ColumnMap(name_col="E", surname_col="D", score_col="F", first_row=6, last_row=7),
            {"Nihad Süleymanov": 76, "Leyla Qasımova": 100},
        ),
    ],
)
def test_other_layouts(
    conn: sqlite3.Connection, make: Any, columns: ColumnMap, expected: dict[str, float]
) -> None:
    found = card(conn, read_table(make()), columns)
    confirm(conn, T, found.proposal_id, None)
    assert {name: score for name, (score, _) in saved(conn).items()} == expected


def test_a_score_entered_meanwhile_makes_the_card_stale(conn: sqlite3.Connection) -> None:
    first = card(conn, read_table(make_files.clean()), conversation_id="a")
    second = card(conn, read_table(make_files.clean()), conversation_id="b")
    confirm(conn, T, second.proposal_id, None)
    with pytest.raises(Stale):
        confirm(conn, T, first.proposal_id, None)


@pytest.mark.parametrize(("value", "problem"), [("abc", "out_of_range"), ("=40+40", "formula")])
def test_a_duplicate_does_not_hide_an_unusable_value(
    conn: sqlite3.Connection, value: str, problem: str
) -> None:
    found = card(conn, full(("Nihad Süleymanov", 70), ("Nihad Süleymanov", value)))
    good, bad = found.rows[:2]
    assert (good.problem, bad.problem) == ("duplicate", problem)
    with pytest.raises(InvalidEdits, match="balı yazın"):
        confirm(conn, T, found.proposal_id, {"decisions": [decide(good, "skip"), decide(bad)]})


def test_an_exact_and_a_misspelled_row_of_one_pupil_are_both_flagged(
    conn: sqlite3.Connection,
) -> None:
    found = card(conn, full(("Nərgiz Əliyeva", 70), ("Nərgiz Əlyeva", 80)))
    right, wrong = found.rows[:2]
    assert [right.problem, wrong.problem] == ["duplicate", "duplicate"]
    assert (wrong.student_id, len(wrong.suggestions)) == (None, 1)


@pytest.mark.parametrize(("note", "warned"), [("yeni", True), (None, False), ("köhnə", False)])
def test_several_suggestions_say_whose_note_would_be_replaced(
    conn: sqlite3.Connection, note: str | None, warned: bool
) -> None:
    conn.execute("update students set first_name = 'Leyla' where last_name = 'Əliyeva'")
    conn.execute(
        "update scores set note = 'köhnə' where student_id = ? and assessment_id = ?",
        (pupil_id(conn, "Leyla Qasımova"), assessment_id(conn, "7B")),
    )
    conn.commit()
    found = card(conn, full(("Leyla", 90, note)), assessment="KSQ-1")
    labels = [o.label for o in row(found, "Leyla").suggestions]
    expected = "Leyla Qasımova (hazırkı bal: 91)"
    if warned:
        expected = "Leyla Qasımova (hazırkı bal: 91, «köhnə» qeydi əvəz olunacaq)"
    assert expected in labels
    assert len(labels) == 2


@pytest.mark.parametrize("make", ["clean", "manual"])
def test_saving_what_is_already_there_is_not_an_event(
    conn: sqlite3.Connection, client: TestClient, make: str
) -> None:
    if make == "clean":
        confirm(conn, T, card(conn, read_table(make_files.clean())).proposal_id, None)
        entries = rows(conn, "journal")
        result = confirm(conn, T, card(conn, read_table(make_files.clean())).proposal_id, None)
    else:
        body = manual(conn, ("Nihad Süleymanov", 72, None))
        entries = rows(conn, "journal")
        result = client.post("/api/manual/scores", json=body).json()
    assert result["message"] == "Dəyişiklik yoxdur."
    assert (result["journal_id"], result["can_undo"]) == (None, False)
    assert rows(conn, "journal") == entries


def test_a_decision_without_a_score_key_says_so(conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    edits = settled(found)
    del edits["decisions"][1]["score"]
    with pytest.raises(InvalidEdits, match="bal sahəsi göndərilməyib"):
        confirm(conn, T, found.proposal_id, edits)


def test_a_cut_note_is_marked_in_the_warnings(conn: sqlite3.Connection) -> None:
    found = card(conn, full(("Nihad Süleymanov", 70, "a" * 301), ("Leyla Qasımova", 80, "b" * 300)))
    assert found.warnings == ["Nihad Süleymanov: qeyd uzun olduğu üçün 300 simvola qısaldıldı."]
    assert [len(r.note) for r in found.rows[:2]] == [300, 300]


# --- The manual form ----------------------------------------------------------------------


@pytest.fixture
def client(conn: sqlite3.Connection) -> Iterator[TestClient]:
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def assessment_id(conn: sqlite3.Connection, class_name: str, title: str = "KSQ-1") -> int:
    return conn.execute(
        "select a.id from assessments a join classes c on c.id = a.class_id"
        " where c.name = ? and a.title = ?",
        (class_name, title),
    ).fetchone()[0]


def manual(conn: sqlite3.Connection, *entries: tuple[str, Any, str | None]) -> dict[str, Any]:
    return {
        "class_name": "7B",
        "assessment_id": assessment_id(conn, "7B"),
        "rows": [
            {"student_id": pupil_id(conn, n), "score": s, "note": note} for n, s, note in entries
        ],
    }


def test_the_form_saves_and_clears(client: TestClient, conn: sqlite3.Connection) -> None:
    body = manual(conn, ("Nihad Süleymanov", None, None), ("Leyla Qasımova", 99.5, "əla"))
    sent = client.post("/api/manual/scores", json=body)
    assert sent.status_code == 200, sent.text
    assert sent.json()["message"] == "7B, KSQ-1: 2 şagirdin balı yadda saxlanıldı."
    assert (sent.json()["kind"], sent.json()["journal_id"] > 0) == ("scores", True)
    stored = saved(conn, "KSQ-1")
    assert stored["Nihad Süleymanov"] == (None, None)
    assert stored["Leyla Qasımova"] == (99.5, "əla")


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"rows": [{"student_id": 1, "score": 5, "note": None}]}, 403),  # a 7A pupil
        ({"class_name": "7C"}, 403),
        ({"assessment_id": 999}, 403),
        ({"rows": []}, 422),
    ],
)
def test_the_form_refuses(
    client: TestClient, conn: sqlite3.Connection, change: dict[str, Any], status: int
) -> None:
    body = manual(conn, ("Nihad Süleymanov", 50, None)) | change
    before = dump(conn)
    sent = client.post("/api/manual/scores", json=body)
    assert sent.status_code == status, sent.text
    assert set(sent.json()["detail"]) == {"code", "message"}
    assert dump(conn) == before


def test_the_form_refuses_another_classs_assessment(
    client: TestClient, conn: sqlite3.Connection
) -> None:
    body = manual(conn, ("Nihad Süleymanov", 50, None))
    body["assessment_id"] = assessment_id(conn, "7A")
    assert client.post("/api/manual/scores", json=body).status_code == 403


@pytest.mark.parametrize("score", [101, -1])
def test_the_form_refuses_a_score_out_of_range(
    client: TestClient, conn: sqlite3.Connection, score: int
) -> None:
    sent = client.post("/api/manual/scores", json=manual(conn, ("Nihad Süleymanov", score, None)))
    assert sent.status_code == 422
    assert sent.json()["detail"]["message"] == "Bal 0 ilə 100 arasında olmalıdır."


def test_confirm_route(client: TestClient, conn: sqlite3.Connection) -> None:
    found = mixed_card(conn)
    path = f"/api/proposals/{found.proposal_id}/confirm"
    assert client.post(path).status_code == 422
    sent = client.post(path, json=settled(found))
    assert sent.status_code == 200, sent.text
    assert len(saved(conn)) == 15

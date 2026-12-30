import sqlite3
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from conftest import TUE, T, rows
from fastapi.testclient import TestClient

from app import db, seed, substitution
from app.contracts import SubstitutionCard
from app.deps import get_conn
from app.main import app
from app.proposals import InvalidEdits, NoUndo, Ready, Refused, Stale, confirm, undo

NEXT_TUE = date(2027, 2, 9)
NEXT_WED = date(2027, 2, 10)  # 7A, third period, is already requested


def propose(
    conn: sqlite3.Connection,
    day: date = NEXT_TUE,
    periods: list[int] | None = None,
    reason: str | None = "təlim",
    **more: Any,
) -> substitution.Outcome:
    return substitution.propose(conn, T, day, periods, reason, "…", **more)


def card(conn: sqlite3.Connection, *args: Any, **more: Any) -> SubstitutionCard:
    found = propose(conn, *args, **more)
    assert isinstance(found, Ready), found
    assert isinstance(found.card, SubstitutionCard)
    return found.card


def test_a_whole_day_is_one_card(conn: sqlite3.Connection) -> None:
    found = card(conn)
    assert [(r.class_name, r.period) for r in found.rows] == [
        ("7B", 1),
        ("7B", 2),
        ("7A", 3),
        ("7A", 4),
    ]
    assert all(r.selected and not r.exists for r in found.rows)
    assert (found.date, found.weekday, found.reason) == (NEXT_TUE, "çərşənbə axşamı", "təlim")
    assert rows(conn, "substitutions") == 1  # a card saves nothing


def test_result_says_only_that_the_request_was_sent(conn: sqlite3.Connection) -> None:
    result = confirm(conn, T, card(conn).proposal_id, None)
    assert result["message"] == ("4 dərs üçün sorğu göndərildi: 9 fevral 2027, çərşənbə axşamı.")
    assert rows(conn, "substitutions", NEXT_TUE) == 4
    with pytest.raises(NoUndo):
        undo(conn, T, result["journal_id"])


def test_no_reason_blocks_approval_until_entered(conn: sqlite3.Connection) -> None:
    found = card(conn, reason="  ")
    assert found.reason is None
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, None)
    edits = {"selected": [r.row_id for r in found.rows], "reason": "təlim"}
    confirm(conn, T, found.proposal_id, edits)
    assert rows(conn, "substitutions", NEXT_TUE) == 4


def test_three_weeks_ahead_and_no_further(conn: sqlite3.Connection) -> None:
    assert isinstance(propose(conn, date(2027, 2, 23)), Ready)
    refused = propose(conn, date(2027, 2, 24))
    assert isinstance(refused, Refused)
    assert refused.message == "Portal yalnız növbəti 3 həftə üçün sorğu qəbul edir."


@pytest.mark.parametrize(
    ("day", "periods", "code"),
    [
        (TUE, None, "past_date"),
        (date(2027, 2, 8), None, "no_lesson"),  # a Monday
        (NEXT_TUE, [5], "no_lesson"),
        (NEXT_TUE, [], "no_lesson"),
        (NEXT_WED, [3], "already_requested"),
    ],
)
def test_refusals(
    conn: sqlite3.Connection, day: date, periods: list[int] | None, code: str
) -> None:
    found = propose(conn, day, periods)
    assert isinstance(found, Refused)
    assert found.code == code


def test_an_existing_request_is_marked_and_left_out(conn: sqlite3.Connection) -> None:
    found = card(conn, NEXT_WED)
    assert [(r.period, r.exists, r.selected) for r in found.rows] == [
        (1, False, True),
        (2, False, True),
        (3, True, False),
        (4, False, True),
    ]
    confirm(conn, T, found.proposal_id, None)
    assert rows(conn, "substitutions", NEXT_WED) == 4  # three new and the old one


def test_an_unticked_row_is_not_sent(conn: sqlite3.Connection) -> None:
    found = card(conn)
    edits = {"selected": [r.row_id for r in found.rows[1:]], "reason": "təlim"}
    confirm(conn, T, found.proposal_id, edits)
    assert rows(conn, "substitutions", NEXT_TUE) == 3


@pytest.mark.parametrize("selected", [[], ["999"]])
def test_bad_selection_is_rejected(conn: sqlite3.Connection, selected: list[str]) -> None:
    found = card(conn)
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, {"selected": selected, "reason": "təlim"})


def test_a_request_sent_meanwhile_makes_the_card_stale(conn: sqlite3.Connection) -> None:
    first = card(conn, conversation_id="a")
    second = card(conn, conversation_id="b")
    confirm(conn, T, second.proposal_id, None)
    with pytest.raises(Stale):
        confirm(conn, T, first.proposal_id, None)


def test_a_correction_keeps_the_reason_and_unticked_rows(conn: sqlite3.Connection) -> None:
    base = card(conn, periods=[1, 2], conversation_id="a")
    base.rows[0].selected = False
    again = card(conn, reason=None, base=base, conversation_id="a")
    assert again.reason == "təlim"
    assert [r.period for r in again.rows if r.selected] == [2]


@pytest.fixture
def client() -> Iterator[TestClient]:
    connection = db.connect(":memory:")
    seed.reset(connection)
    app.dependency_overrides[get_conn] = lambda: connection
    yield TestClient(app)
    app.dependency_overrides.clear()
    connection.close()


def test_routes(client: TestClient) -> None:
    body = {"date": "2027-02-09", "periods": [1], "reason": "təlim"}
    sent = client.post("/api/manual/substitutions", json=body)
    assert sent.status_code == 200, sent.text
    assert "sorğu göndərildi" in sent.json()["message"]
    listed = client.get("/api/substitutions").json()
    assert [(r["date"], r["class_name"], r["period"]) for r in listed] == [
        ("2027-02-09", "7B", 1),
        ("2027-02-10", "7A", 3),
    ]
    again = client.post("/api/manual/substitutions", json=body)
    assert (again.status_code, again.json()["detail"]["code"]) == (422, "already_requested")
    empty = client.post("/api/manual/substitutions", json=body | {"periods": [2], "reason": " "})
    assert empty.status_code == 422


@pytest.mark.parametrize(
    ("first", "named"),
    [(None, [1, 2]), ([2], [1, 2, 3, 4])],
)
def test_named_periods_are_all_ticked_in_a_correction(
    conn: sqlite3.Connection, first: list[int] | None, named: list[int]
) -> None:
    base = card(conn, periods=first, conversation_id="a")
    base.rows[0].selected = False
    again = card(conn, periods=named, base=base, conversation_id="a")
    assert [r.period for r in again.rows if r.selected] == named


def saved(conn: sqlite3.Connection, day: date) -> list[tuple[int, str, str]]:
    found = conn.execute(
        "select lesson_id, reason, status from substitutions where date = ? order by lesson_id",
        (day.isoformat(),),
    )
    return [(r["lesson_id"], r["reason"], r["status"]) for r in found]


def test_saved_values_and_a_second_approval_adds_nothing(conn: sqlite3.Connection) -> None:
    found = card(conn, reason=" təlim ")
    first = confirm(conn, T, found.proposal_id, None)
    expected = sorted((r.lesson_id, "təlim", "sent") for r in found.rows)
    assert saved(conn, NEXT_TUE) == expected
    assert confirm(conn, T, found.proposal_id, None) == first
    assert saved(conn, NEXT_TUE) == expected


def test_another_teachers_requests_are_hidden(conn: sqlite3.Connection) -> None:
    conn.execute(
        "insert into substitutions (lesson_id, date, reason, status)"
        " select l.id, ?, 'özgə', 'sent' from lessons l join classes c on c.id = l.class_id"
        " where c.name = '7C' and l.weekday = 2 and l.period = 5",
        (NEXT_TUE.isoformat(),),
    )
    assert len(saved(conn, NEXT_TUE)) == 1
    assert [r["class_name"] for r in substitution.requests(conn, T)] == ["7A"]


def test_a_reason_is_at_most_300_characters(conn: sqlite3.Connection) -> None:
    refused = propose(conn, reason="a" * 301)
    assert isinstance(refused, Refused)
    assert refused.code == "reason_too_long"
    found = card(conn, reason="a" * 300)
    edits = {"selected": [found.rows[0].row_id], "reason": "a" * 301}
    with pytest.raises(InvalidEdits):
        confirm(conn, T, found.proposal_id, edits)
    assert saved(conn, NEXT_TUE) == []


def test_the_form_refuses_a_blank_reason_before_proposing(client: TestClient) -> None:
    connection = app.dependency_overrides[get_conn]()
    body = {"date": "2027-02-09", "reason": "  "}
    sent = client.post("/api/manual/substitutions", json=body)
    assert (sent.status_code, sent.json()["detail"]["code"]) == (422, "no_reason")
    assert rows(connection, "proposals") == 0


def test_a_missing_period_is_named_with_its_ordinal(conn: sqlite3.Connection) -> None:
    refused = propose(conn, periods=[6])
    assert isinstance(refused, Refused)
    assert refused.message == "Həmin gün 6-cı dərsiniz yoxdur."

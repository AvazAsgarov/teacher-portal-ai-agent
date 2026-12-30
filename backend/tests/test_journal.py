"""The journal as the teacher reads it: names and Azerbaijani words, never ids."""

import json
import sqlite3
from collections.abc import Iterator

import pytest
from conftest import CLASS_7A, CLASS_7B, TUE, T, dump
from fastapi.testclient import TestClient

from app import attendance, deps, portal
from app.main import app


@pytest.fixture
def client(conn: sqlite3.Connection) -> Iterator[TestClient]:
    app.dependency_overrides[deps.get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def lesson(conn: sqlite3.Connection, class_name: str, period: int) -> int:
    found = portal.timetable(conn, T, TUE)
    return next(x.id for x in found if (x.class_name, x.period) == (class_name, period))


def mark(lesson_id: int, student_id: int, status: str | None, note: str | None = None):
    return {
        "lesson_id": lesson_id,
        "date": TUE.isoformat(),
        "student_id": student_id,
        "status": status,
        "note": note,
    }


def first_save(lesson_id: int, pupils, special: dict[int, str]):
    after = [mark(lesson_id, p.id, special.get(p.id, "present")) for p in pupils]
    before = [{**row, "status": None} for row in after]
    return before, after


def test_attendance_names_the_exceptions_and_counts_the_rest(conn):
    nihad = CLASS_7B[0]
    before, after = first_save(lesson(conn, "7B", 1), CLASS_7B, {nihad.id: "absent"})
    title, changes = portal.attendance_changes(conn, before, after)
    assert title == "Davamiyyət: 7B (1-ci dərs) · 2 fevral"  # 7B has two that day
    assert changes == [
        {"name": "Nihad Süleymanov", "before": None, "after": "Yoxdur"},
        {"name": "15 şagird", "before": None, "after": "İştirak edib"},
    ]


def test_the_same_change_in_two_lessons_is_one_line_and_pupils_are_counted_once(conn):
    aysu = CLASS_7A[0]
    before, after = [], []
    for period in (3, 4):
        old, new = first_save(lesson(conn, "7A", period), CLASS_7A, {aysu.id: "excused"})
        before, after = before + old, after + new
    title, changes = portal.attendance_changes(conn, before, after)
    assert title == "Davamiyyət: 7A · 2 fevral"
    assert changes == [
        {"name": "Aysu Kərimli", "before": None, "after": "Üzrlü"},
        {"name": "14 şagird", "before": None, "after": "İştirak edib"},
    ]


def test_late_in_the_first_lesson_only_names_that_lesson(conn):
    late = CLASS_7B[1]
    first, second = lesson(conn, "7B", 1), lesson(conn, "7B", 2)
    before, after = first_save(first, CLASS_7B, {late.id: "late"})
    old, new = first_save(second, CLASS_7B, {})
    title, changes = portal.attendance_changes(conn, before + old, after + new)
    assert title == "Davamiyyət: 7B · 2 fevral"
    assert changes == [
        {"name": "Leyla Qasımova (1-ci dərs)", "before": None, "after": "Gecikib"},
        {"name": "15 şagird", "before": None, "after": "İştirak edib"},
    ]


def test_different_changes_of_one_pupil_name_the_lesson(conn):
    pupil = CLASS_7B[1].id
    first, second = lesson(conn, "7B", 1), lesson(conn, "7B", 2)
    before = [mark(first, pupil, "absent"), mark(second, pupil, "absent")]
    after = [mark(first, pupil, "late"), mark(second, pupil, "present")]
    _, changes = portal.attendance_changes(conn, before, after)
    assert changes == [
        {"name": "Leyla Qasımova (1-ci dərs)", "before": "Yoxdur", "after": "Gecikib"},
        {"name": "Leyla Qasımova (2-ci dərs)", "before": "Yoxdur", "after": "İştirak edib"},
    ]


def test_a_note_is_shown_with_its_status(conn):
    pupil, first = CLASS_7B[0].id, lesson(conn, "7B", 1)
    before = [mark(first, pupil, "present", "avtobus")]
    after = [mark(first, pupil, "present")]
    _, changes = portal.attendance_changes(conn, before, after)
    assert changes == [
        {
            "name": "Nihad Süleymanov",
            "before": "İştirak edib (qeyd: avtobus)",
            "after": "İştirak edib",
        }
    ]


def test_substitutions_name_class_and_lesson(conn):
    sent = [
        {"class_name": "7B", "period": p, "date": "2027-02-09", "reason": "təlim"} for p in (1, 2)
    ]
    title, changes = portal.substitution_changes(conn, [], sent)
    assert title == "Əvəzetmə sorğusu: 9 fevral"
    assert changes == [
        {"name": "7B, 1-ci dərs", "before": None, "after": "Sorğu göndərildi"},
        {"name": "7B, 2-ci dərs", "before": None, "after": "Sorğu göndərildi"},
    ]


def test_scores_are_written_with_a_comma(conn):
    assessment = portal.assessments(conn, T, "7B")[1]["id"]
    old = [{"assessment_id": assessment, "student_id": CLASS_7B[0].id, "score": 45.0, "note": None}]
    new = [{**old[0], "score": 87.5}]
    old.append({**old[0], "student_id": CLASS_7B[1].id, "score": None})
    new.append({**old[1], "score": 100.0})
    title, changes = portal.scores_changes(conn, old, new)
    assert title == "Ballar: 7B, KSQ-2"
    assert changes == [
        {"name": "Nihad Süleymanov", "before": "45", "after": "87,5"},
        {"name": "Leyla Qasımova", "before": None, "after": "100"},
    ]


def test_a_cleared_score_is_said_in_words(conn):
    assessment = portal.assessments(conn, T, "7B")[0]["id"]
    old = {"assessment_id": assessment, "student_id": CLASS_7B[0].id, "score": 72.0, "note": None}
    _, changes = portal.scores_changes(conn, [old], [{**old, "score": None}])
    assert changes == [{"name": "Nihad Süleymanov", "before": "72", "after": "bal yoxdur"}]


def test_http_journal_shows_who_said_what_and_what_can_be_undone(client, conn):
    said = attendance.ClassAttendance(
        class_name="7B",
        periods=[1],
        others="unspecified",
        exceptions=[attendance.PupilStatus(name="Nihad", status="absent")],
    )
    conn.execute("insert into conversations (id, teacher_id) values ('c', ?)", (T,))
    found = attendance.propose(conn, T, TUE, [said], "7B-də Nihad yoxdur", conversation_id="c")
    client.post(f"/api/proposals/{found.card.proposal_id}/confirm")
    by_hand = {"date": "2027-02-09", "periods": [1], "reason": "təlim"}
    client.post("/api/manual/substitutions", json=by_hand)
    before = dump(conn)

    sent, marked = client.get("/api/journal").json()
    assert dump(conn) == before
    assert (sent["kind"], sent["utterance"], sent["can_undo"]) == ("substitution", None, False)
    assert (marked["utterance"], marked["can_undo"]) == ("7B-də Nihad yoxdur", True)
    assert marked["title"] == "Davamiyyət: 7B (1-ci dərs) · 2 fevral"
    assert marked["changes"][0]["name"] == "Nihad Süleymanov"
    assert marked["created_at"].endswith(("Z", "+00:00"))
    assert marked["undone_at"] is None

    client.post(f"/api/journal/{marked['id']}/undo")
    again = client.get("/api/journal").json()[1]
    assert again["can_undo"] is False and again["undone_at"]


def test_another_teachers_entries_stay_hidden(client, conn):
    sql = (
        "insert into journal (teacher_id, kind, before, after, created_at)"
        " values (2, 'attendance', ?, ?, '2027-02-02T10:00:00+00:00')"
    )
    conn.execute(sql, (json.dumps([]), json.dumps([])))
    assert client.get("/api/journal").json() == []


def test_undo_is_offered_only_while_the_saved_rows_are_unchanged(client):
    def save(status: str) -> int:
        rows = [{"student_id": CLASS_7B[0].id, "status": status}]
        body = {"date": TUE.isoformat(), "class_name": "7B", "periods": [1], "rows": rows}
        return client.post("/api/manual/attendance", json=body).json()["journal_id"]

    def offered() -> dict[int, bool]:
        return {e["id"]: e["can_undo"] for e in client.get("/api/journal").json()}

    first, second = save("late"), save("absent")
    assert offered() == {first: False, second: True}
    stale = client.post(f"/api/journal/{first}/undo")
    assert stale.json()["detail"]["code"] == "stale"

    client.post(f"/api/journal/{second}/undo")
    assert offered() == {first: True, second: False}
    assert client.post(f"/api/journal/{first}/undo").status_code == 200
    assert offered() == {first: False, second: False}


# --- The buttons' replies ---------------------------------------------------------------

FORM = {"date": TUE.isoformat(), "class_name": "7B", "periods": [1, 2]}


def test_http_manual_attendance_replies_and_undo_replies_alike(client, conn):
    body = {**FORM, "rows": [{"student_id": CLASS_7B[0].id, "status": "absent", "note": None}]}
    saved = client.post("/api/manual/attendance", json=body).json()
    assert set(saved) == {"proposal_id", "journal_id", "kind", "status", "message", "can_undo"}
    assert (saved["kind"], saved["status"], saved["can_undo"]) == ("attendance", "confirmed", True)

    undone = client.post(f"/api/journal/{saved['journal_id']}/undo").json()
    assert undone == {
        **saved,
        "status": "undone",
        "message": "Geri qaytarıldı.",
        "can_undo": False,
    }


def test_http_a_save_that_changes_nothing_has_no_journal_entry(client):
    body = {**FORM, "rows": [{"student_id": CLASS_7B[0].id, "status": "absent"}]}
    client.post("/api/manual/attendance", json=body)
    again = client.post("/api/manual/attendance", json=body).json()
    assert (again["journal_id"], again["can_undo"]) == (None, False)
    assert len(client.get("/api/journal").json()) == 1


def test_http_manual_note_is_kept_unless_cleared(client):
    row = {"student_id": CLASS_7B[0].id, "status": "absent"}
    url = "/api/classes/7B/attendance"
    for note, shown in (("xəstə", "xəstə"), (None, "xəstə"), ("", None)):
        client.post("/api/manual/attendance", json={**FORM, "rows": [{**row, "note": note}]})
        assert client.get(url).json()["lessons"][0]["rows"][0]["note"] == shown


def test_http_cancel_reply(client, conn):
    said = attendance.ClassAttendance(
        class_name="7B", periods=None, others="present", exceptions=[]
    )
    found = attendance.propose(conn, T, TUE, [said], "7B-də hamı buradadır")
    pid = found.card.proposal_id
    reply = client.post(f"/api/proposals/{pid}/cancel")
    assert reply.json() == {"proposal_id": pid, "status": "cancelled"}


def test_openapi_has_a_named_reply_for_every_route(client):
    spec = client.get("/openapi.json").json()
    mine = ("/api/session", "/api/timetable", "/api/classes", "/api/journal", "/api/proposals")
    mine += ("/api/substitutions", "/api/manual/attendance", "/api/manual/substitutions")
    mine += ("/api/help", "/api/health", "/api/files", "/api/manual/scores", "/api/transcribe")
    checked = 0
    for path, methods in spec["paths"].items():
        if not path.startswith(mine):
            continue
        for operation in methods.values():
            schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
            assert "$ref" in schema or "$ref" in schema.get("items", {}), path
            checked += 1
    assert checked == 16


def test_http_a_saved_score_form_is_journalled_in_words(client, conn):
    assessment = portal.assessments(conn, T, "7B")[0]["id"]
    body = {
        "class_name": "7B",
        "assessment_id": assessment,
        "rows": [{"student_id": CLASS_7B[0].id, "score": 87.5, "note": None}],
    }
    saved = client.post("/api/manual/scores", json=body)
    assert saved.status_code == 200, saved.text

    (entry,) = client.get("/api/journal").json()
    assert (entry["kind"], entry["utterance"], entry["can_undo"]) == ("scores", None, False)
    assert entry["title"] == "Ballar: 7B, KSQ-1"
    assert entry["changes"] == [{"name": "Nihad Süleymanov", "before": "72", "after": "87,5"}]
    refused = client.post(f"/api/journal/{entry['id']}/undo")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "no_undo")

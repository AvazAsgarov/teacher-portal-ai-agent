import sqlite3
from collections.abc import Iterator
from datetime import date

import pytest
from conftest import CLASS_7A, CLASS_7B, TUE, T
from fastapi.testclient import TestClient

from app import deps, portal
from app.main import app

FOREIGN = "Bu sinif sizin sinifləriniz arasında deyil."
LAST_TUE = date(2027, 1, 26)


@pytest.fixture
def client(conn: sqlite3.Connection) -> Iterator[TestClient]:
    app.dependency_overrides[deps.get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_timetable_lists_the_teachers_lessons_of_the_day_by_period(conn):
    lessons = portal.timetable(conn, T, TUE)
    assert [(x.class_name, x.period) for x in lessons] == [
        ("7B", 1),
        ("7B", 2),
        ("7A", 3),
        ("7A", 4),
    ]
    assert {x.date for x in lessons} == {TUE}
    assert portal.timetable(conn, T, date(2027, 2, 1)) == []


def test_class_for_returns_the_teachers_own_class(conn):
    assert portal.class_for(conn, T, "7A")["name"] == "7A"


@pytest.mark.parametrize("name", ["7a", " 7A "])
def test_class_names_ignore_case_and_outer_spaces(conn, name):
    assert portal.class_for(conn, T, name)["name"] == "7A"


def test_assessment_titles_ignore_case_and_outer_spaces(conn):
    assert portal.score_summary(conn, T, "7a", " ksq-1 ", None).title == "KSQ-1"
    assert len(portal.score_sheet(conn, T, "7a", "ksq-1")) == len(CLASS_7A)


def test_a_foreign_and_an_unknown_class_are_refused_alike(conn):
    messages = []
    for name in ("7C", "9Z"):
        with pytest.raises(portal.NotAllowed) as refusal:
            portal.class_for(conn, T, name)
        messages.append(str(refusal.value))
    assert messages == [FOREIGN, FOREIGN]


def test_every_class_read_checks_the_teacher(conn):
    with pytest.raises(portal.NotAllowed):
        portal.attendance(conn, T, "7C", LAST_TUE)
    with pytest.raises(portal.NotAllowed):
        portal.score_summary(conn, T, "7C", None, None)
    with pytest.raises(portal.NotAllowed):
        portal.score_sheet(conn, T, "7C", "KSQ-1")
    with pytest.raises(portal.NotAllowed):
        portal.pupils(conn, T, "7C")
    with pytest.raises(portal.NotAllowed):
        portal.attendance_notes(conn, T, "7C", LAST_TUE)


def test_attendance_is_by_period_and_pupil(conn):
    saved = portal.attendance(conn, T, "7A", LAST_TUE)
    late = CLASS_7A[8].id
    assert sorted(saved) == [3, 4]
    assert set(saved[3]) == {pupil.id for pupil in CLASS_7A}
    assert (saved[3][late], saved[4][late]) == ("late", "present")


def test_unsaved_attendance_is_empty(conn):
    assert portal.attendance(conn, T, "7A", TUE) == {}


def test_score_summary_averages_entered_scores_and_names_the_missing(conn):
    found = portal.score_summary(conn, T, "7B", None, None)
    assert found.title == "KSQ-1"  # KSQ-2 is newer but has no scores
    assert found.counted == 15
    assert found.average == pytest.approx(1112 / 15)
    assert found.missing == ["Vüsal Ağayev"]
    assert [row.student_id for row in found.rows] == [
        pupil.id for pupil in CLASS_7B if pupil.id != CLASS_7B[9].id
    ]


def test_below_filters_the_rows_but_not_the_average(conn):
    found = portal.score_summary(conn, T, "7B", "KSQ-1", 57)
    assert [row.score for row in found.rows] == [55, 48]
    assert found.counted == 15
    assert found.average == pytest.approx(1112 / 15)


def test_score_summary_never_returns_notes(conn):
    conn.execute("update scores set note = 'private remark'")
    assert "private remark" not in repr(portal.score_summary(conn, T, "7B", None, None))


def test_an_assessment_without_scores_has_no_average(conn):
    found = portal.score_summary(conn, T, "7A", "KSQ-2", None)
    assert (found.average, found.counted, found.rows) == (None, 0, [])
    assert len(found.missing) == len(CLASS_7A)


def test_an_unknown_assessment_is_not_found(conn):
    with pytest.raises(portal.NotFound):
        portal.score_summary(conn, T, "7A", "KSQ-9", None)
    conn.execute("delete from scores")
    with pytest.raises(portal.NotFound):
        portal.score_summary(conn, T, "7A", None, None)


def test_http_session_names_the_teacher_and_the_classes(client, monkeypatch):
    monkeypatch.setattr("app.config.LLM_MODE", "offline")
    monkeypatch.setattr("app.config.ELEVENLABS_API_KEY", "")
    assert client.get("/api/session").json() == {
        "teacher": {"name": "Əvəz Əsgərov", "address": "Əvəz müəllim"},
        "today": "2027-02-02",
        "classes": ["7A", "7B"],
        "mode": "offline",
        "speech": False,
    }
    monkeypatch.setattr("app.config.LLM_MODE", "live")
    monkeypatch.setattr("app.config.ELEVENLABS_API_KEY", "x")
    body = client.get("/api/session").json()
    assert (body["mode"], body["speech"]) == ("live", True)


def test_http_timetable_covers_monday_to_friday(client, conn):
    body = client.get("/api/timetable", params={"week": "2027-02-06"}).json()
    assert (body["today"], body["week_start"]) == ("2027-02-02", "2027-02-01")
    lessons = body["lessons"]
    assert [x["date"] for x in lessons] == ["2027-02-02"] * 4 + ["2027-02-03"] * 4
    assert lessons[0] == {
        "lesson_id": lessons[0]["lesson_id"],
        "class_name": "7B",
        "period": 1,
        "date": "2027-02-02",
        "starts_at": "08:40",
        "ends_at": "09:20",
        "attendance_saved": False,
    }
    assert [x["starts_at"] for x in lessons[:4]] == ["08:40", "09:25", "10:15", "11:00"]


def test_http_timetable_marks_saved_attendance(client):
    body = client.get("/api/timetable", params={"week": "2027-01-26"}).json()
    assert [x["attendance_saved"] for x in body["lessons"]] == [True] * 8


def test_bell_times():
    assert [portal.bell(period) for period in range(1, 8)] == [
        ("08:40", "09:20"),
        ("09:25", "10:05"),
        ("10:15", "10:55"),
        ("11:00", "11:40"),
        ("11:45", "12:25"),
        ("12:30", "13:10"),
        ("13:15", "13:55"),
    ]


def test_http_attendance_has_a_row_for_every_pupil(client, conn):
    conn.execute("update attendance set note = 'bus' where student_id = ?", (CLASS_7A[8].id,))
    url = "/api/classes/7A/attendance"
    saved = client.get(url, params={"date": LAST_TUE.isoformat()}).json()
    assert [(x["period"], x["saved"]) for x in saved["lessons"]] == [(3, True), (4, True)]
    rows = saved["lessons"][0]["rows"]
    assert [r["student_id"] for r in rows] == [p.id for p in CLASS_7A]
    assert rows[8] == {
        "student_id": CLASS_7A[8].id,
        "name": "Nigar Cəfərova",
        "status": "late",
        "note": "bus",
    }

    today = client.get(url).json()
    assert today["date"] == TUE.isoformat()
    assert [x["saved"] for x in today["lessons"]] == [False, False]
    for lesson in today["lessons"]:
        assert {(r["status"], r["note"]) for r in lesson["rows"]} == {("present", None)}
        assert len(lesson["rows"]) == len(CLASS_7A)


def test_http_scores_list_every_assessment_with_all_pupils(client, conn):
    conn.execute("update scores set note = 'good' where student_id = ?", (CLASS_7B[0].id,))
    body = client.get("/api/classes/7b/scores").json()
    assert body["class_name"] == "7B"
    first, second = body["assessments"]
    assert [first["title"], second["title"]] == ["KSQ-1", "KSQ-2"]
    assert first["average"] == pytest.approx(1112 / 15)
    assert [row["student_id"] for row in first["rows"]] == [p.id for p in CLASS_7B]
    assert first["rows"][0] == {
        "student_id": CLASS_7B[0].id,
        "name": "Nihad Süleymanov",
        "score": 72,
        "note": "good",
    }
    assert first["rows"][9]["score"] is None
    assert second["average"] is None
    assert {row["score"] for row in second["rows"]} == {None}


@pytest.mark.parametrize("page", ["attendance", "scores"])
@pytest.mark.parametrize("name", ["7C", "9Z"])
def test_http_refuses_other_classes(client, page, name):
    response = client.get(f"/api/classes/{name}/{page}")
    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "not_allowed", "message": FOREIGN}}


def test_http_help_article(client):
    body = client.get("/api/help/record-attendance").json()
    assert body["id"] == "record-attendance"
    assert body["title"] == "Davamiyyəti qeyd etmək"
    assert (body["page"], body["target"]) == ("/attendance/:class", "attendance-save")
    assert len(body["steps"]) == 4 and body["example"].startswith("Bu gün 7B-də")
    assert "asks" not in body
    missing = client.get("/api/help/nothing")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"


def test_http_attendance_uses_the_stored_class_name(client):
    body = client.get("/api/classes/ 7a /attendance", params={"date": "2027-01-26"}).json()
    assert body["class_name"] == "7A"
    assert [x["period"] for x in body["lessons"]] == [3, 4]


@pytest.mark.parametrize("value", ["1", "1800000000", "20270202", "2027-02-30", "sabah", ""])
@pytest.mark.parametrize(
    ("url", "key"), [("/api/timetable", "week"), ("/api/classes/7A/attendance", "date")]
)
def test_http_refuses_a_bad_date(client, url, key, value):
    response = client.get(url, params={key: value})
    assert response.status_code == 422
    message = "Tarix düzgün deyil. Nümunə: 2027-02-02."
    assert response.json() == {"detail": {"code": "bad_date", "message": message}}

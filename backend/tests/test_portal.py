import sqlite3
from collections.abc import Iterator
from datetime import date

import pytest
from conftest import CLASS_7A, CLASS_7B, TUE, T, dump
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


def test_http_timetable_covers_monday_to_friday(client):
    lessons = client.get("/api/timetable", params={"week": "2027-02-06"}).json()
    assert len(lessons) == 8
    assert lessons[0] == {
        "id": lessons[0]["id"],
        "class_name": "7B",
        "period": 1,
        "date": "2027-02-02",
    }
    assert [x["date"] for x in lessons] == ["2027-02-02"] * 4 + ["2027-02-03"] * 4


def test_http_attendance_has_pupils_and_saved_records_or_null(client, conn):
    conn.execute("update attendance set note = 'bus' where student_id = ?", (CLASS_7A[8].id,))
    url = "/api/classes/7A/attendance"
    saved = client.get(url, params={"date": LAST_TUE.isoformat()}).json()
    assert [p["id"] for p in saved["students"]] == [p.id for p in CLASS_7A]
    assert [x["period"] for x in saved["lessons"]] == [3, 4]
    record = saved["lessons"][0]["records"][str(CLASS_7A[8].id)]
    assert record == {"status": "late", "note": "bus"}

    today = client.get(url).json()
    assert today["date"] == TUE.isoformat()
    assert [x["records"] for x in today["lessons"]] == [None, None]


def test_http_scores_include_notes_and_pupils_without_a_score(client, conn):
    conn.execute("update scores set note = 'good' where student_id = ?", (CLASS_7B[0].id,))
    body = client.get("/api/classes/7B/scores").json()
    assert (body["title"], body["counted"]) == ("KSQ-1", 15)
    assert body["missing"] == ["Vüsal Ağayev"]
    assert [row["student_id"] for row in body["rows"]] == [p.id for p in CLASS_7B]
    assert body["rows"][0] == {
        "student_id": CLASS_7B[0].id,
        "name": "Nihad Süleymanov",
        "score": 72,
        "note": "good",
    }
    assert body["rows"][9]["score"] is None
    assert client.get("/api/classes/7B/scores", params={"title": "KSQ-9"}).status_code == 404


@pytest.mark.parametrize("page", ["attendance", "scores"])
@pytest.mark.parametrize("name", ["7C", "9Z"])
def test_http_refuses_other_classes(client, page, name):
    response = client.get(f"/api/classes/{name}/{page}")
    assert response.status_code == 403
    assert response.json() == {"detail": FOREIGN}


def test_http_journal_lists_only_the_teachers_entries_newest_first(client, conn):
    sql = "insert into journal (teacher_id, kind, after, created_at) values (?, ?, ?, ?)"
    conn.execute(sql, (T, "scores", '{"n": 1}', "2027-02-02T09:00:00"))
    conn.execute(sql, (2, "scores", None, "2027-02-02T10:00:00"))
    conn.execute(sql, (T, "attendance", None, "2027-02-02T11:00:00"))
    before = dump(conn)
    entries = client.get("/api/journal").json()
    assert [(e["kind"], e["before"], e["after"]) for e in entries] == [
        ("attendance", None, None),
        ("scores", None, {"n": 1}),
    ]
    assert dump(conn) == before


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
    assert response.json() == {"detail": "Tarix düzgün deyil. Nümunə: 2027-02-02."}

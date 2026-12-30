import sqlite3
from datetime import date

import pytest
from conftest import CLASS_7A, CLASS_7B, TUE, T, ca, dump, rows

from app import clock, db, seed


def first_names(conn, class_name):
    sql = "select first_name from students s join classes c on c.id = s.class_id where c.name = ?"
    return [r[0] for r in conn.execute(sql, (class_name,))]


def lessons_on(conn, teacher_id, weekday):
    sql = (
        "select c.name, l.period from lessons l join classes c on c.id = l.class_id"
        " where c.teacher_id = ? and l.weekday = ? order by l.period"
    )
    return [tuple(r) for r in conn.execute(sql, (teacher_id, weekday))]


def test_seed_holds_the_expected_classes(conn):
    a, b = first_names(conn, "7A"), first_names(conn, "7B")
    assert (len(a), len(b)) == (15, 16)
    assert a.count("Aysu") == 2 and "Tunar" in a and "Tural" not in a
    assert b.count("Nihad") == 1 and b.count("Leyla") == 1


def test_fixed_pupils(conn):
    full = {f"{s.first_name} {s.last_name}" for s in CLASS_7A}
    assert {"Aysu Kərimli", "Aysu Vəliyeva"} <= full
    assert "Nərgiz Əliyeva" in {f"{s.first_name} {s.last_name}" for s in CLASS_7B}
    everyone = [r[0] for r in conn.execute("select first_name || ' ' || last_name from students")]
    assert len(set(everyone)) == len(everyone)
    assert any(name.startswith("Elçin ") for name in everyone)
    assert set("əşğıöüç") <= set("".join(everyone).lower())


def test_timetable(conn):
    expected = [("7B", 1), ("7B", 2), ("7A", 3), ("7A", 4)]
    assert lessons_on(conn, T, 2) == expected
    assert lessons_on(conn, T, 3) == expected


def test_7c_belongs_to_another_teacher_with_its_own_data(conn):
    owners = dict(conn.execute("select name, teacher_id from classes").fetchall())
    assert owners["7A"] == owners["7B"] == T
    assert owners["7C"] != T
    assert first_names(conn, "7C")
    assert conn.execute(
        "select count(*) from lessons l join classes c on c.id = l.class_id where c.name = '7C'"
    ).fetchone()[0]
    assert conn.execute(
        "select count(*) from scores s join assessments a on a.id = s.assessment_id"
        " join classes c on c.id = a.class_id where c.name = '7C'"
    ).fetchone()[0]


def test_ksq1_has_scores_and_ksq2_is_empty(conn):
    def count(class_name, title):
        return conn.execute(
            "select count(s.score) from assessments a join classes c on c.id = a.class_id"
            " left join scores s on s.assessment_id = a.id where c.name = ? and a.title = ?",
            (class_name, title),
        ).fetchone()[0]

    assert count("7A", "KSQ-1") == 15
    assert count("7B", "KSQ-1") == 15  # one pupil has no score: missing is not 0
    assert count("7A", "KSQ-2") == count("7B", "KSQ-2") == 0
    assert conn.execute("select count(*) from scores where score < 60").fetchone()[0] > 0


def test_attendance_history_covers_two_earlier_weeks(conn):
    days = [r[0] for r in conn.execute("select distinct date from attendance order by date")]
    assert days == ["2027-01-19", "2027-01-20", "2027-01-26", "2027-01-27"]
    assert rows(conn, "attendance", TUE) == 0
    # Every lesson of every earlier day has a row for every pupil of its class.
    expected = conn.execute(
        "select count(*) from lessons l join students s on s.class_id = l.class_id"
    ).fetchone()[0]
    assert rows(conn, "attendance") == expected * 2


def test_late_counts_for_the_first_period_only(conn):
    sql = (
        "select l.period from attendance a join lessons l on l.id = a.lesson_id"
        " where a.status = 'late'"
    )
    periods = [r[0] for r in conn.execute(sql)]
    assert periods and all(p in (1, 3) for p in periods)


def test_one_existing_substitution(conn):
    assert rows(conn, "substitutions") == 1
    assert rows(conn, "substitutions", date(2027, 2, 10)) == 1
    weekday = conn.execute(
        "select l.weekday from substitutions s join lessons l on l.id = s.lesson_id"
    ).fetchone()[0]
    assert weekday == date(2027, 2, 10).isoweekday()


def test_reset_is_repeatable(conn):
    a = dump(conn)
    seed.reset(conn)
    assert dump(conn) == a


def test_reset_discards_changes_but_keeps_the_log(conn):
    before = dump(conn)
    conn.execute("insert into runs (id, utterance) values (1, 'sınaq')")
    conn.execute("insert into steps (run_id, n, tool) values (1, 1, 'get_scores')")
    conn.execute("delete from attendance")
    conn.commit()
    seed.reset(conn)
    after = dump(conn)
    assert after["attendance"] == before["attendance"]
    assert rows(conn, "runs") == 1 and rows(conn, "steps") == 1


def test_connection_uses_named_rows_and_foreign_keys(conn):
    assert conn.execute("select name from classes where id = 1").fetchone()["name"] == "7A"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("insert into students (class_id, first_name, last_name) values (99, 'a', 'b')")


def test_score_outside_0_100_is_rejected(conn):
    ksq2 = conn.execute("select id from assessments where title = 'KSQ-2'").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "insert into scores (assessment_id, student_id, score) values (?, 1, 105)", (ksq2,)
        )


def test_seed_command_writes_the_configured_database(tmp_path, monkeypatch, capsys):
    path = tmp_path / "portal.db"
    monkeypatch.setattr("app.config.DB_PATH", str(path))
    seed.main()
    assert rows(db.connect(), "classes") == 3
    assert str(path) in capsys.readouterr().out


def test_fixed_date_is_tuesday():
    assert clock.today() == date(2027, 2, 2) and clock.today().isoweekday() == 2


def test_proposal_ids_do_not_restart_after_a_reset(conn):
    def propose():
        return conn.execute(
            "insert into proposals (teacher_id, kind, payload, card, snapshot, status, created_at)"
            " values (?, 'scores', '{}', '{}', '{}', 'open', '')",
            (T,),
        ).lastrowid

    first = propose()
    conn.commit()
    seed.reset(conn)
    seed.reset(conn)
    assert propose() > first


def test_attendance_request_helper():
    assert ca("7A", ["Aysu"], [3]) == {
        "class_name": "7A",
        "periods": [3],
        "others": "unspecified",
        "exceptions": [{"name": "Aysu", "status": "absent", "note": None}],
    }

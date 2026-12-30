from datetime import UTC, date, datetime, timedelta

from conftest import T
from fastapi.testclient import TestClient

from app import clock, config, deps
from app.main import app

client = TestClient(app)


def test_display_time_is_the_demo_date_with_the_real_time_of_day():
    before = datetime.now()
    shown = clock.display_now()
    after = datetime.now()
    assert shown.date() == date(2027, 2, 2)
    real = datetime.combine(before.date(), shown.time())
    assert before <= real <= after or before.date() != after.date()


def test_utc_is_the_real_time():
    assert abs(clock.utc() - datetime.now(UTC)) < timedelta(seconds=5)


def test_health():
    assert client.get("/api/health").json() == {"ok": True}


def test_server_binds_to_this_machine_only():
    assert config.HOST == "127.0.0.1"


def test_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.DB_PATH", str(tmp_path / "portal.db"))
    assert deps.current_teacher() == T
    dependency = deps.get_conn()
    conn = next(dependency)
    assert conn.execute("pragma foreign_keys").fetchone()[0] == 1
    dependency.close()

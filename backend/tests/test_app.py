from datetime import UTC, datetime, timedelta

from conftest import T
from fastapi.testclient import TestClient

from app import clock, config, deps
from app.main import app

client = TestClient(app)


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

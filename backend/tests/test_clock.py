"""One clock: people see the fixed date, durations are measured in real time."""

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import TUE, T, ca

from app import attendance, clock, portal, proposals

# 23:59 in Baku on 30 December 2026.
BEFORE_MIDNIGHT = datetime(2026, 12, 30, 19, 59, tzinfo=UTC)
AFTER_MIDNIGHT = BEFORE_MIDNIGHT + timedelta(minutes=2)


@pytest.fixture
def at(monkeypatch):
    """Set the real time."""

    def set_to(moment: datetime) -> None:
        monkeypatch.setattr(clock, "utc", lambda: moment)

    return set_to


def card(conn: sqlite3.Connection, name: str = "Nihad") -> int:
    said = attendance.ClassAttendance.model_validate(ca("7B", [name], [1]))
    found = attendance.propose(conn, T, TUE, [said], f"7B-də {name} yoxdur")
    return found.card.proposal_id


@pytest.mark.parametrize(
    ("real", "shown"),
    [
        # The fixed day with the Baku time of day, written in UTC.
        (BEFORE_MIDNIGHT, datetime(2027, 2, 2, 19, 59, tzinfo=UTC)),
        # 00:01 in Baku is still 2 February there, so 1 February in UTC.
        (AFTER_MIDNIGHT, datetime(2027, 2, 1, 20, 1, tzinfo=UTC)),
    ],
)
def test_now_is_the_fixed_day_at_the_baku_time(at, real, shown):
    at(real)
    assert clock.now() == shown
    assert clock.now().utcoffset() == timedelta(0)
    assert clock.display_now().date() == clock.today() == date(2027, 2, 2)


def test_without_a_fixed_date_it_is_the_real_time(at, monkeypatch):
    monkeypatch.setattr(clock, "FIXED_DATE", None)
    at(BEFORE_MIDNIGHT)
    assert clock.now() == BEFORE_MIDNIGHT
    assert clock.today() == date(2026, 12, 30)
    at(AFTER_MIDNIGHT)
    assert clock.today() == date(2026, 12, 31)  # the Baku day, not the UTC one
    assert clock.display_now() == datetime(2026, 12, 31, 0, 1)


@pytest.mark.parametrize("fixed", [date(2027, 2, 2), None, date(2027, 3, 9)])
@pytest.mark.parametrize(("minutes", "expired"), [(2, False), (15, False), (16, True)])
def test_a_card_expires_by_real_time_across_midnight(
    conn, at, monkeypatch, fixed, minutes, expired
):
    at(BEFORE_MIDNIGHT)
    proposal_id = card(conn)
    monkeypatch.setattr(clock, "FIXED_DATE", fixed)  # changed while the card is open
    at(BEFORE_MIDNIGHT + timedelta(minutes=minutes))
    row = conn.execute("select * from proposals where id = ?", (proposal_id,)).fetchone()
    assert proposals.is_old(row) is expired


def test_the_journal_shows_the_fixed_day_and_keeps_its_order_across_midnight(conn, at):
    at(BEFORE_MIDNIGHT)
    first = proposals.confirm(conn, T, card(conn), None)
    at(AFTER_MIDNIGHT)
    second = proposals.confirm(conn, T, card(conn, "Leyla"), None)
    proposals.undo(conn, T, second["journal_id"])

    newest, older = portal.journal(conn, T)
    assert [newest["id"], older["id"]] == [second["journal_id"], first["journal_id"]]
    assert newest["created_at"] == "2027-02-01T20:01:00+00:00"
    assert newest["undone_at"] == "2027-02-01T20:01:00+00:00"
    assert older["created_at"] == "2027-02-02T19:59:00+00:00"

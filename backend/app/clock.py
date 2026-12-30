"""The only source of dates and times.

Two kinds of time, never to be mixed:
- `now()` and `today()` are what people see and what is stored for them to see. With a fixed
  date they show that day with the real time of day in Baku.
- `utc()` is the real moment, for expiry and other durations. A fixed-day moment goes back a day
  at midnight and jumps when the fixed date changes, so it can be neither subtracted nor sorted.
"""

from datetime import UTC, date, datetime, timedelta, timezone

FIXED_DATE: date | None = date(2027, 2, 2)  # a Tuesday; None means the real date
_BAKU = timezone(timedelta(hours=4))  # no summer time


def utc() -> datetime:
    """The real time."""
    return datetime.now(UTC)


def now() -> datetime:
    """The time to show and to store for people, in UTC."""
    real = utc()
    if FIXED_DATE is None:
        return real
    return datetime.combine(FIXED_DATE, real.astimezone(_BAKU).time(), _BAKU).astimezone(UTC)


def display_now() -> datetime:
    """`now()` as a Baku wall clock, to compare with bell times."""
    return now().astimezone(_BAKU).replace(tzinfo=None)


def today() -> date:
    return display_now().date()

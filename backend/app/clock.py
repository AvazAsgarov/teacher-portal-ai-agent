"""The only source of dates and times. The demo always runs on the same day."""

from datetime import UTC, date, datetime

_DEMO_DATE = date(2027, 2, 2)  # a Tuesday


def today() -> date:
    return _DEMO_DATE


def display_now() -> datetime:
    """What the interface shows: the demo date with the real time of day."""
    return datetime.combine(today(), datetime.now().time())


def utc() -> datetime:
    """The real time, for expiry."""
    return datetime.now(UTC)

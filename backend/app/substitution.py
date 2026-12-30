"""Substitution requests: one card with a request per lesson of one coming day.

A request only reaches the portal. Nothing here says that a colleague agreed to take a lesson.
"""

import sqlite3
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from app import clock, portal, proposals
from app.contracts import SubstitutionCard, SubstitutionEdits, SubstitutionRow
from app.proposals import Applied, InvalidEdits, Outcome, Ready, Refused
from app.text import ordinal

_DAYS_AHEAD = 21
_MAX_REASON = 300
_LONG_REASON = f"Səbəb ən çox {_MAX_REASON} simvol ola bilər."
_WEEKDAYS = (
    "bazar ertəsi",
    "çərşənbə axşamı",
    "çərşənbə",
    "cümə axşamı",
    "cümə",
    "şənbə",
    "bazar",
)
_MONTHS = (
    "yanvar",
    "fevral",
    "mart",
    "aprel",
    "may",
    "iyun",
    "iyul",
    "avqust",
    "sentyabr",
    "oktyabr",
    "noyabr",
    "dekabr",
)


def _weekday(day: date) -> str:
    return _WEEKDAYS[day.weekday()]


def _date_text(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}, {_weekday(day)}"


def _requested(conn: sqlite3.Connection, teacher_id: int, day: date) -> list[int]:
    """The teacher's lessons of that day which already have a request."""
    found = conn.execute(
        "select s.lesson_id from substitutions s join lessons l on l.id = s.lesson_id"
        " join classes c on c.id = l.class_id where c.teacher_id = ? and s.date = ?"
        " order by s.lesson_id",
        (teacher_id, day.isoformat()),
    )
    return [row["lesson_id"] for row in found]


def _is_open(conn: sqlite3.Connection, teacher_id: int, base: SubstitutionCard) -> bool:
    return (
        conn.execute(
            "select 1 from proposals where id = ? and teacher_id = ? and status = 'open'",
            (base.proposal_id, teacher_id),
        ).fetchone()
        is not None
    )


def propose(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    periods: list[int] | None,
    reason: str | None,
    utterance: str,
    base: SubstitutionCard | None = None,
    conversation_id: str | None = None,
    run_id: int | None = None,
) -> Outcome:
    """A card for the day's lessons, or why there is none.

    Without `base`, `periods` None is the whole day. `base` is the open card being corrected: it
    lends its reason and, on the same day with `periods` None, its lessons and unticked rows.
    So a correction asks for the whole day by naming all its periods. A named lesson is ticked.
    """
    if day <= clock.today():
        return Refused("past_date", "Əvəzetmə sorğusu yalnız gələcək gün üçün göndərilir.")
    if day > clock.today() + timedelta(days=_DAYS_AHEAD):
        return Refused("too_far", "Portal yalnız növbəti 3 həftə üçün sorğu qəbul edir.")
    with proposals.transaction(conn):
        taught = portal.timetable(conn, teacher_id, day)
        if not taught:
            return Refused("no_lesson", "Həmin gün dərsiniz yoxdur.")
        reason = (reason or "").strip() or None
        unticked: set[int] = set()
        if base is not None and _is_open(conn, teacher_id, base):
            reason = reason or base.reason
            if base.date == day and periods is None:
                unticked = {r.lesson_id for r in base.rows if not r.selected and not r.exists}
                periods = [r.period for r in base.rows]
        if periods == []:
            return Refused("no_lesson", "Heç bir dərs seçilməyib.")
        if periods is not None:
            missing = sorted(set(periods) - {lesson.period for lesson in taught})
            if missing:
                return Refused("no_lesson", f"Həmin gün {ordinal(missing[0])} dərsiniz yoxdur.")
            taught = [lesson for lesson in taught if lesson.period in periods]
        if reason and len(reason) > _MAX_REASON:
            return Refused("reason_too_long", _LONG_REASON)
        requested = set(_requested(conn, teacher_id, day))
        if all(lesson.id in requested for lesson in taught):
            return Refused("already_requested", "Bu dərslər üçün sorğu artıq göndərilib.")
        card = SubstitutionCard(
            proposal_id=0,
            date=day,
            weekday=_weekday(day),
            utterance=utterance,
            reason=reason,
            rows=[
                SubstitutionRow(
                    row_id=str(lesson.id),
                    lesson_id=lesson.id,
                    class_name=lesson.class_name,
                    period=lesson.period,
                    exists=lesson.id in requested,
                    selected=lesson.id not in requested | unticked,
                )
                for lesson in taught
            ],
        )
        proposal_id = proposals.create(
            conn,
            teacher_id,
            conversation_id,
            "substitution",
            {"date": day.isoformat()},
            card,
            utterance,
            run_id,
        )
    return Ready(card.model_copy(update={"proposal_id": proposal_id}))


def requests(conn: sqlite3.Connection, teacher_id: int) -> list[dict[str, Any]]:
    """The teacher's own requests, by date and period."""
    found = conn.execute(
        "select s.id, s.date, c.name as class_name, l.period, s.reason, s.status"
        " from substitutions s join lessons l on l.id = s.lesson_id"
        " join classes c on c.id = l.class_id where c.teacher_id = ?"
        " order by s.date, l.period",
        (teacher_id,),
    )
    return [dict(row) for row in found]


def _snapshot(conn: sqlite3.Connection, teacher_id: int, payload: Any) -> Any:
    return _requested(conn, teacher_id, date.fromisoformat(payload["date"]))


def _apply(
    conn: sqlite3.Connection, teacher_id: int, payload: Any, card: Any, edits: Any
) -> Applied:
    shown = SubstitutionCard.model_validate(card)
    if edits is None:
        selected = [row.row_id for row in shown.rows if row.selected]
        reason = shown.reason or ""
    else:
        try:
            checked = SubstitutionEdits.model_validate(edits)
        except ValidationError as error:
            raise InvalidEdits from error
        selected, reason = checked.selected, checked.reason
    reason = reason.strip()
    if not reason:
        raise InvalidEdits("Səbəbi yazın.")
    if len(reason) > _MAX_REASON:
        raise InvalidEdits(_LONG_REASON)
    open_rows = {row.row_id: row for row in shown.rows if not row.exists}
    if not selected:
        raise InvalidEdits("Heç bir dərs seçilməyib.")
    if not set(selected) <= set(open_rows):
        raise InvalidEdits
    sent = []
    for row_id, row in open_rows.items():
        if row_id not in selected:
            continue
        conn.execute(
            "insert into substitutions (lesson_id, date, reason, status) values (?, ?, ?, 'sent')",
            (row.lesson_id, payload["date"], reason),
        )
        sent.append(
            {
                "lesson_id": row.lesson_id,
                "class_name": row.class_name,
                "period": row.period,
                "date": payload["date"],
                "reason": reason,
            }
        )
    day = date.fromisoformat(payload["date"])
    return Applied([], sent, f"{len(sent)} dərs üçün sorğu göndərildi: {_date_text(day)}.")


proposals.register("substitution", _snapshot, _apply)

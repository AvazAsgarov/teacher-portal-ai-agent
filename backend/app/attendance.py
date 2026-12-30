"""Attendance: from what the teacher said to a card, and from an approved card to saved rows."""

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from app import clock, names, portal, proposals
from app.bells import PERIODS
from app.contracts import (
    AttendanceCard,
    AttendanceEdits,
    AttendanceRow,
    LessonBlock,
    Option,
    Question,
    Status,
)
from app.db import Student
from app.proposals import Applied, InvalidEdits, NeedsChoice, Outcome, Ready, Refused, Stale
from app.text import ordinal

_WEEKDAYS = (
    "bazar ertəsi",
    "çərşənbə axşamı",
    "çərşənbə",
    "cümə axşamı",
    "cümə",
    "şənbə",
    "bazar",
)
_NONE = Option(value="none", label="Heç biri")
_DATE_QUESTION = "date"
_PHRASE_BREAK = re.compile(r"[.,;:!?\"()«»“”—–\n]+")  # a name does not run across these
# "qalanları", "hamı", "digərləri", "hər kəs", "başqaları", "başqa şagirdlər", as
# names.normalize writes them. "başqa" alone also means "another" ("başqa səbəbdən").
_THE_REST = re.compile(r"(?<!\w)(?:qalan|hami|diger|her kes|basqalar|basqa (?:hami|sagirdler))")


class PupilStatus(BaseModel):
    name: str
    status: Status
    note: str | None = None


class ClassAttendance(BaseModel):
    class_name: str | None
    periods: list[int] | None
    others: Literal["present", "unspecified"]
    exceptions: list[PupilStatus]


class ManualStatus(BaseModel):
    student_id: int
    status: Status
    note: str | None = None  # None keeps the saved note; "" clears it


class _Refusal(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.outcome = Refused(code, message)


@dataclass
class _Entry:
    """One class entry after its pupils are known."""

    class_name: str
    periods: list[int] | None
    others: str
    exceptions: list[tuple[int, Status, str | None]] = field(default_factory=list)


@dataclass
class _Draft:
    lessons: list[LessonBlock]
    explicit: set[int]
    notes: dict[str, str]
    warnings: list[str]
    keep_notes: bool = False  # the manual form: only "" removes a saved note


def _students(conn: sqlite3.Connection, teacher_id: int, class_names: set[str]) -> list[Student]:
    found: list[Student] = []
    for class_name in sorted(class_names):
        class_id = portal.class_for(conn, teacher_id, class_name)["id"]
        rows = conn.execute(
            "select id, first_name, last_name from students where class_id = ? order by id",
            (class_id,),
        )
        found += [Student(r["id"], class_name, r["first_name"], r["last_name"]) for r in rows]
    return found


def _full_name(student: Student) -> str:
    return f"{student.first_name} {student.last_name}"


def _row_id(lesson_id: int, student_id: int) -> str:
    return f"{lesson_id}-{student_id}"


# --- From names to pupils ---------------------------------------------------------------


def _spoken(name: str, text: str) -> bool:
    """Whether the sentence has `name` as whole words side by side, case endings allowed."""
    wanted = [Student(0, "", name, "")]  # only the name is matched
    length = len(name.replace("-", " ").split())
    for phrase in _PHRASE_BREAK.split(text):
        words = phrase.replace("-", " ").split()
        for i in range(len(words) - length + 1):
            if names.match(" ".join(words[i : i + length]), wanted).kind == "exact":
                return True
    return False


def _full_name_spoken(student: Student, text: str) -> bool:
    first, last = student.first_name, student.last_name
    return _spoken(f"{first} {last}", text) or _spoken(f"{last} {first}", text)


def _find(said: str, text: str, students: list[Student]) -> names.Match:
    """Match a name against the class, but never trust more than the sentence says."""
    found = names.match(said, students)
    if found.kind == "exact":
        # A surname the teacher did not say is a guess between two pupils.
        pupil = found.students[0]
        if not _full_name_spoken(pupil, text):
            found = names.match(pupil.first_name, students)
    if found.kind == "none":
        raise _Refusal("unknown_name", f"{said} adlı şagird tapılmadı.")
    heard = {s.id for s in names.mentions(text, students)}
    in_sentence = _spoken(said, text)
    if not in_sentence and not any(s.id in heard for s in found.students):
        raise _Refusal("name_not_in_sentence", f"Cümlədə {said} adı yoxdur.")
    return found


def _says_class(text: str, class_name: str) -> bool:
    """Whether the sentence names the class: "7B-də", "7 b", "7bdən"."""
    grade, letter = names.normalize(class_name[:-1]), names.normalize(class_name[-1])
    ending = r"(?:d[ea]n?|n?[iu]n|n?[iu]|y?[ea])?"
    pattern = rf"(?<!\w){re.escape(grade)}\W*{re.escape(letter)}{ending}(?!\w)"
    return re.search(pattern, names.normalize(text)) is not None


def _scope(class_name: str | None, text: str, todays: set[str], on_card: set[str]) -> set[str]:
    """Classes to look for a pupil in. A class only the model named is not trusted."""
    if class_name and _says_class(text, class_name):
        return {class_name}
    return on_card if class_name in on_card else todays


def _resolve(
    conn: sqlite3.Connection,
    teacher_id: int,
    taught: list[portal.Lesson],
    classes: list[ClassAttendance],
    text: str,
    answers: dict[str, str],
    on_card: set[str],
) -> tuple[list[_Entry], list[Question], list[str]]:
    """Entries with pupil ids, all open questions together, and names the teacher dropped."""
    entries: list[_Entry] = []
    questions: list[Question] = []
    dropped: list[str] = []
    todays = {lesson.class_name for lesson in taught}
    for i, wanted in enumerate(classes):
        scope = _scope(wanted.class_name, text, todays, on_card)
        if wanted.class_name and not wanted.exceptions:
            scope = {wanted.class_name}
        students = _students(conn, teacher_id, scope)
        by_class: dict[str, _Entry] = {}
        if len(scope) == 1 or not wanted.exceptions:
            for name in sorted(scope):
                by_class[name] = _Entry(name, wanted.periods, wanted.others)
        for j, said in enumerate(wanted.exceptions):
            found = _find(said.name, text, students)
            pupil = found.students[0]
            if found.kind != "exact":
                question = Question(
                    id=f"{i}.{j}",
                    text=f"{said.name} dedikdə kimi nəzərdə tutursunuz?",
                    options=[
                        Option(value=str(s.id), label=f"{_full_name(s)} ({s.class_name})")
                        for s in found.students
                    ]
                    + [_NONE],
                )
                chosen = answers.get(question.id)
                if chosen == _NONE.value:
                    dropped.append(said.name)
                    continue
                picked = [s for s in found.students if str(s.id) == chosen]
                if not picked:
                    questions.append(question)
                    continue
                pupil = picked[0]
            entry = by_class.setdefault(
                pupil.class_name, _Entry(pupil.class_name, wanted.periods, wanted.others)
            )
            # Only the manual form may clear a note: an empty one here means "no note".
            note = (said.note or "").strip() or None
            entry.exceptions.append((pupil.id, said.status, note))
        entries += by_class.values()
    return entries, questions, dropped


# --- From pupils to a card --------------------------------------------------------------


def _lessons_of(entry: _Entry, taught: list[portal.Lesson]) -> list[portal.Lesson]:
    lessons = [t for t in taught if t.class_name == entry.class_name]
    if entry.periods is not None:
        missing = sorted(set(entry.periods) - {t.period for t in lessons})
        if missing:
            raise _Refusal(
                "no_lesson",
                f"{entry.class_name} sinfinin həmin gün {ordinal(missing[0])} dərsi yoxdur.",
            )
        lessons = [t for t in lessons if t.period in entry.periods]
    if not lessons:
        raise _Refusal("no_lesson", f"{entry.class_name} sinfi ilə həmin gün dərsiniz yoxdur.")
    return lessons


def _corrected_lessons(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    entry: _Entry,
    own: list[portal.Lesson],
    base_blocks: dict[int, LessonBlock],
) -> tuple[list[portal.Lesson], dict[int, list[portal.Lesson]]]:
    """The entry's lessons, and the lessons of each pupil it names.

    Without periods, a correction stays in the lessons that hold what it corrects.
    """
    named = {student_id: status for student_id, status, _ in entry.exceptions}
    if entry.periods is not None:
        return own, dict.fromkeys(named, own)
    saved = portal.attendance(conn, teacher_id, entry.class_name, day)
    # What each lesson says now: the open card first, then the saved data.
    now = {lesson.id: dict(saved.get(lesson.period, {})) for lesson in own}
    for lesson in own:
        if lesson.id in base_blocks:
            now[lesson.id] = {row.student_id: row.new for row in base_blocks[lesson.id].rows}

    def differs(lesson: portal.Lesson, student_id: int) -> bool:
        there = now[lesson.id].get(student_id, "present")
        return there != "present" and there != named[student_id]

    lessons = [lesson for lesson in own if lesson.id in base_blocks]
    if not lessons:
        # Saying again what is saved corrects nothing: it is news about the whole day.
        corrects = any(differs(lesson, student_id) for lesson in own for student_id in named)
        lessons = [lesson for lesson in own if lesson.period in saved] if corrects else own
    pupils = {}
    for student_id in named:
        missed = [
            lesson
            for lesson in lessons
            if differs(lesson, student_id) and now[lesson.id][student_id] != "late"
        ]
        pupils[student_id] = missed or lessons
    return lessons, pupils


def _started(lesson: portal.Lesson) -> bool:
    bell = datetime.combine(lesson.date, PERIODS[lesson.period][0])
    return clock.display_now() >= bell


def _late_twice(lates: list[int], touched: set[int]) -> bool:
    """Whether a pupil in `touched` is late to more than one lesson."""
    return any(lates.count(student_id) > 1 for student_id in touched)


def _draft(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    entries: list[_Entry],
    base: AttendanceCard | None,
) -> _Draft:
    """Statuses start from the open card or the saved data; entries change what they name."""
    taught = portal.timetable(conn, teacher_id, day)
    base_blocks = {block.lesson_id: block for block in base.lessons} if base else {}
    planned = [
        (
            entry,
            *_corrected_lessons(
                conn, teacher_id, day, entry, _lessons_of(entry, taught), base_blocks
            ),
        )
        for entry in entries
    ]
    wanted = set(base_blocks)
    for entry, own, pupils in planned:
        if entry.others == "present" or not pupils:
            wanted |= {lesson.id for lesson in own}
        wanted |= {lesson.id for lessons in pupils.values() for lesson in lessons}
    lessons = [lesson for lesson in taught if lesson.id in wanted]

    students = {
        name: _students(conn, teacher_id, {name}) for name in {t.class_name for t in lessons}
    }
    old: dict[int, dict[int, str]] = {}
    new: dict[int, dict[int, Status]] = {}
    for lesson in lessons:
        saved = portal.attendance(conn, teacher_id, lesson.class_name, day)
        old[lesson.id] = saved.get(lesson.period, {})
        new[lesson.id] = {
            s.id: old[lesson.id].get(s.id, "present")  # type: ignore[misc]
            for s in students[lesson.class_name]
        }
        if lesson.id in base_blocks:
            for row in base_blocks[lesson.id].rows:
                new[lesson.id][row.student_id] = row.new

    for entry, own, _ in planned:
        if entry.others == "present":
            for lesson in own:
                new[lesson.id] = dict.fromkeys(new[lesson.id], "present")
    first_late: dict[int, int] = {}  # pupil -> first period of all entries that say late
    for entry, _, pupils in planned:
        for student_id, status, _ in entry.exceptions:
            if status == "late":
                periods = [lesson.period for lesson in pupils[student_id]]
                first_late[student_id] = min(periods + [first_late.get(student_id, periods[0])])
    said: dict[tuple[int, int], Status] = {}
    notes: dict[str, str] = {}
    for entry, _, pupils in planned:
        for student_id, status, note in entry.exceptions:
            for lesson in pupils[student_id]:
                if student_id not in new[lesson.id]:
                    raise portal.NotAllowed("Bu şagird həmin sinifdə deyil.")
                # A pupil is late to the first lesson only, and present after it.
                is_later = status == "late" and lesson.period != first_late[student_id]
                here: Status = "present" if is_later else status
                if said.setdefault((lesson.id, student_id), here) != here:
                    raise _Refusal("conflict", "Eyni şagird üçün iki fərqli status deyilib.")
                new[lesson.id][student_id] = here
                if note is not None and (here == status or not note.strip()):
                    notes[_row_id(lesson.id, student_id)] = note.strip()

    explicit = {student_id for _, student_id in said}
    lates = [i for statuses in new.values() for i, status in statuses.items() if status == "late"]
    if _late_twice(lates, explicit):
        raise _Refusal("late_twice", "Gecikmə yalnız bir dərsə yazılır. Digər dərsi də deyin.")
    warnings = []
    shown = {(lesson.class_name, lesson.period) for lesson in lessons}
    for lesson in lessons:
        saved = portal.attendance(conn, teacher_id, lesson.class_name, day)
        for s in students[lesson.class_name]:
            if said.get((lesson.id, s.id)) != "late":
                continue
            warnings += [
                f"{_full_name(s)}: {ordinal(period)} dərsdə də gecikmə yazılıb."
                for period, statuses in saved.items()
                if statuses.get(s.id) == "late" and (lesson.class_name, period) not in shown
            ]
    blocks = []
    for lesson in lessons:
        statuses = new[lesson.id]
        rows = []
        for s in students[lesson.class_name]:
            before, after = old[lesson.id].get(s.id), statuses[s.id]
            if after != "present" or before not in (None, "present") or s.id in explicit:
                rows.append(
                    AttendanceRow(
                        row_id=_row_id(lesson.id, s.id),
                        student_id=s.id,
                        name=_full_name(s),
                        old=before,
                        new=after,
                    )
                )
        blocks.append(
            LessonBlock(
                lesson_id=lesson.id,
                class_name=lesson.class_name,
                period=lesson.period,
                rows=rows,
                present_count=sum(status == "present" for status in statuses.values()),
                started=_started(lesson),
                selected=True,
            )
        )
    return _Draft(blocks, explicit, notes, list(dict.fromkeys(warnings)))


def _show_notes(conn: sqlite3.Connection, teacher_id: int, day: date, draft: _Draft) -> None:
    """Put on each row the saved note and the note that approval will leave."""
    for block in draft.lessons:
        saved = portal.attendance_notes(conn, teacher_id, block.class_name, day)
        for row in block.rows:
            row.old_note = saved.get((block.period, row.student_id))
            note = draft.notes.get(row.row_id)
            if note is None and (draft.keep_notes or row.new == row.old):
                note = row.old_note
            row.note = note or None


def _lost_notes(lessons: list[LessonBlock]) -> list[str]:
    warnings = [
        f"{row.name}: “{row.old_note}” qeydi {'dəyişəcək' if row.note else 'silinəcək'}."
        for block in lessons
        for row in block.rows
        if row.old_note and row.note != row.old_note
    ]
    return list(dict.fromkeys(warnings))


def _missing(text: str, students: list[Student], shown: set[int]) -> list[str]:
    """Names in the sentence that `shown` does not cover."""
    found = []
    shown_names = {names.normalize(s.first_name) for s in students if s.id in shown}
    for s in names.mentions(text, students):
        if s.id in shown:
            continue
        if names.normalize(s.first_name) not in shown_names:
            found.append(s.first_name)
        elif _full_name_spoken(s, text):
            found.append(_full_name(s))
    return found


def _warnings(
    students: list[Student],
    draft: _Draft,
    utterance: str,
    base: AttendanceCard | None,
    dropped: list[str],
) -> list[str]:
    on_card = {row.student_id for block in draft.lessons for row in block.rows}
    absent = dropped + _missing(utterance, students, on_card)
    if base:
        absent += _missing(base.utterance, students, on_card)
    warnings = [f"Cümlədə {name} adı var, kartda yoxdur." for name in absent]
    # On the card only because of saved or earlier data: the sentence itself was not followed.
    for name in _missing(utterance, students, draft.explicit):
        if name not in absent:
            warnings.append(f"Cümlədə {name} adı var, amma statusu dəyişdirilməyib.")
    return list(dict.fromkeys(warnings))


# --- Proposing --------------------------------------------------------------------------


def _store(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    draft: _Draft,
    utterance: str,
    warnings: list[str],
    conversation_id: str | None,
    run_id: int | None,
) -> AttendanceCard:
    card = AttendanceCard(
        proposal_id=0,
        date=day,
        weekday=_WEEKDAYS[day.weekday()],
        utterance=utterance,
        warnings=warnings,
        lessons=draft.lessons,
    )
    payload = {
        "date": day.isoformat(),
        "lesson_ids": [block.lesson_id for block in draft.lessons],
        "notes": draft.notes,
        "keep_notes": draft.keep_notes,
    }
    proposal_id = proposals.create(
        conn, teacher_id, conversation_id, "attendance", payload, card, utterance, run_id
    )
    return card.model_copy(update={"proposal_id": proposal_id})


def _check_date(day: date) -> None:
    if day > clock.today():
        raise _Refusal("future_date", "Gələcək tarix üçün davamiyyət qeyd etmək olmaz.")


def _checked_base(
    conn: sqlite3.Connection, teacher_id: int, day: date, base: AttendanceCard
) -> AttendanceCard | None:
    """The open card to correct, or None if it is already saved: then the saved data counts."""
    row = conn.execute(
        "select status, created_at from proposals where id = ? and teacher_id = ?",
        (base.proposal_id, teacher_id),
    ).fetchone()
    if row is not None and row["status"] == "confirmed":
        return None
    if row is None or row["status"] != "open" or proposals.is_old(row):
        raise _Refusal(
            "base_not_open", "Düzəliş etdiyiniz kart artıq açıq deyil. Bütün qeydi yenidən deyin."
        )
    if base.date != day:
        raise _Refusal(
            "base_not_open", "Açıq kart başqa tarix üçündür. Bu tarix üçün bütün qeydi deyin."
        )
    return base


def _last_lesson_day(
    conn: sqlite3.Connection, teacher_id: int, day: date, class_names: set[str]
) -> date | None:
    for back in range(1, 8):
        earlier = day - timedelta(days=back)
        taught = {t.class_name for t in portal.timetable(conn, teacher_id, earlier)}
        if taught & class_names or (taught and not class_names):
            return earlier
    return None


def propose(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    classes: list[ClassAttendance],
    utterance: str,
    base: AttendanceCard | None = None,
    conversation_id: str | None = None,
    run_id: int | None = None,
    answers: dict[str, str] | None = None,
) -> Outcome:
    """`answers` holds the teacher's choices by question id; see `answer`."""
    try:
        # One transaction: the card and its snapshot describe the same data.
        with proposals.transaction(conn):
            return _propose(
                conn,
                teacher_id,
                day,
                classes,
                utterance,
                base,
                conversation_id,
                run_id,
                answers or {},
            )
    except _Refusal as refusal:
        return refusal.outcome


def _propose(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    classes: list[ClassAttendance],
    utterance: str,
    base: AttendanceCard | None,
    conversation_id: str | None,
    run_id: int | None,
    answers: dict[str, str],
) -> Outcome:
    # "7b" is 7B; a foreign class is refused here.
    classes = [
        c.model_copy(
            update={"class_name": portal.class_for(conn, teacher_id, c.class_name)["name"]}
        )
        if c.class_name
        else c
        for c in classes
    ]
    resume = {
        "day": day.isoformat(),
        "classes": [c.model_dump(mode="json") for c in classes],
        "utterance": utterance,
        "base": base.model_dump(mode="json") if base else None,
        "answers": answers,
    }
    _check_date(day)
    if not classes:
        raise _Refusal("nothing_to_do", "Hansı sinif və ya şagird olduğunu yazın.")
    if base:
        base = _checked_base(conn, teacher_id, day, base)
    named = {c.class_name for c in classes if c.class_name}

    taught = portal.timetable(conn, teacher_id, day)
    todays = {t.class_name for t in taught}
    if not todays or (named and all(c.class_name for c in classes) and not named & todays):
        last = _last_lesson_day(conn, teacher_id, day, named)
        if last is None or answers.get(_DATE_QUESTION) == _NONE.value:
            raise _Refusal("no_lesson", "Həmin gün dərsiniz yoxdur.")
        label = f"{last:%d.%m.%Y}, {_WEEKDAYS[last.weekday()]}"
        question = Question(
            id=_DATE_QUESTION,
            text="Həmin gün dərsiniz yoxdur. Son dərs günü üçün qeyd edim?",
            options=[Option(value=last.isoformat(), label=label), _NONE],
        )
        return NeedsChoice([question], resume)

    # The rest of the class is reset only on the teacher's word, not on the model's.
    if not _THE_REST.search(names.normalize(utterance)):
        classes = [c.model_copy(update={"others": "unspecified"}) for c in classes]
    text = f"{base.utterance}\n{utterance}" if base else utterance
    on_card = {block.class_name for block in base.lessons} if base else set()
    entries, questions, dropped = _resolve(
        conn, teacher_id, taught, classes, utterance, answers, on_card
    )
    if questions:
        return NeedsChoice(questions, resume)
    if not entries:
        raise _Refusal("nothing_to_do", "Qeyd ediləcək şagird qalmadı.")
    draft = _draft(conn, teacher_id, day, entries, base)
    if base:
        draft.notes = {**_kept_notes(conn, base, draft), **draft.notes}
    _show_notes(conn, teacher_id, day, draft)
    students = _students(conn, teacher_id, todays)
    warnings = _warnings(students, draft, utterance, base, dropped)
    warnings += draft.warnings + _lost_notes(draft.lessons)
    return Ready(_store(conn, teacher_id, day, draft, text, warnings, conversation_id, run_id))


def _kept_notes(conn: sqlite3.Connection, base: AttendanceCard, draft: _Draft) -> dict[str, str]:
    """Notes of the corrected card, for the rows whose status stays the same."""
    row = conn.execute(
        "select json_extract(payload, '$.data.notes') as notes from proposals where id = ?",
        (base.proposal_id,),
    ).fetchone()
    old = {r.row_id: r.new for block in base.lessons for r in block.rows}
    new = {r.row_id: r.new for block in draft.lessons for r in block.rows}
    notes: dict[str, str] = json.loads(row["notes"])
    return {key: note for key, note in notes.items() if old.get(key) == new.get(key)}


def answer(
    conn: sqlite3.Connection,
    teacher_id: int,
    resume: dict[str, Any],
    answers: dict[str, str],
    conversation_id: str | None = None,
    run_id: int | None = None,
) -> Outcome:
    """Continue a `NeedsChoice` with the teacher's choices, by question id."""
    merged = {**resume["answers"], **answers}
    day = date.fromisoformat(resume["day"])
    chosen_day = merged.get(_DATE_QUESTION)
    if chosen_day and chosen_day != _NONE.value:
        named = {c["class_name"] for c in resume["classes"] if c["class_name"]}
        last = _last_lesson_day(conn, teacher_id, day, named)
        if last and last.isoformat() == chosen_day:
            day = last
        del merged[_DATE_QUESTION]
    base = resume["base"]
    return propose(
        conn,
        teacher_id,
        day,
        [ClassAttendance.model_validate(c) for c in resume["classes"]],
        resume["utterance"],
        AttendanceCard.model_validate(base) if base else None,
        conversation_id,
        run_id,
        merged,
    )


def propose_manual(
    conn: sqlite3.Connection,
    teacher_id: int,
    day: date,
    class_name: str,
    periods: list[int] | None,
    statuses: list[ManualStatus],
) -> Ready | Refused:
    """The attendance form: pupils come as ids, all other rules are the same."""
    try:
        with proposals.transaction(conn):
            _check_date(day)
            class_name = portal.class_for(conn, teacher_id, class_name)["name"]
            exceptions = [(s.student_id, s.status, s.note) for s in statuses]
            entry = _Entry(class_name, periods, "unspecified", exceptions)
            draft = _draft(conn, teacher_id, day, [entry], None)
            draft.keep_notes = True
            _show_notes(conn, teacher_id, day, draft)
            said = "Əl ilə daxil edilib"
            warnings = draft.warnings + _lost_notes(draft.lessons)
            return Ready(_store(conn, teacher_id, day, draft, said, warnings, None, None))
    except _Refusal as refusal:
        return refusal.outcome


# --- Saving -----------------------------------------------------------------------------


def _snapshot(conn: sqlite3.Connection, teacher_id: int, payload: Any) -> Any:
    """Lessons, class lists and saved rows that the card was built from."""
    day = date.fromisoformat(payload["date"])
    lessons = [t for t in portal.timetable(conn, teacher_id, day) if t.id in payload["lesson_ids"]]
    pupils = _students(conn, teacher_id, {t.class_name for t in lessons})
    return {
        "lessons": [[t.id, t.class_name, t.period] for t in lessons],
        "pupils": [[s.id, s.class_name, s.first_name, s.last_name] for s in pupils],
        "saved": [
            [t.id, s.id, *_saved(conn, t.id, payload["date"], s.id)]
            for t in lessons
            for s in pupils
            if s.class_name == t.class_name
        ],
    }


def _saved(
    conn: sqlite3.Connection, lesson_id: int, day: str, student_id: int
) -> tuple[str | None, str | None]:
    row = conn.execute(
        "select status, note from attendance where lesson_id = ? and date = ? and student_id = ?",
        (lesson_id, day, student_id),
    ).fetchone()
    return (row["status"], row["note"]) if row else (None, None)


def _write(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    if row["status"] is None:
        conn.execute(
            "delete from attendance where lesson_id = ? and date = ? and student_id = ?",
            (row["lesson_id"], row["date"], row["student_id"]),
        )
        return
    conn.execute(
        "insert into attendance (lesson_id, date, student_id, status, note)"
        " values (:lesson_id, :date, :student_id, :status, :note)"
        " on conflict do update set status = excluded.status, note = excluded.note",
        row,
    )


def _checked(card: AttendanceCard, edits: Any) -> AttendanceEdits:
    """The teacher's edits, or the card as it stands."""
    if edits is None:
        selected = [block.lesson_id for block in card.lessons if block.selected]
        return AttendanceEdits(selected_lessons=selected, statuses={})
    try:
        checked = AttendanceEdits.model_validate(edits)
    except ValidationError as error:
        raise InvalidEdits from error
    row_ids = {row.row_id for block in card.lessons for row in block.rows}
    if not set(checked.selected_lessons) <= {block.lesson_id for block in card.lessons}:
        raise InvalidEdits("Dərs bu kartda yoxdur.")
    if not set(checked.statuses) <= row_ids:
        raise InvalidEdits("Şagird bu kartda yoxdur.")
    unselected = {
        row.row_id
        for block in card.lessons
        if block.lesson_id not in checked.selected_lessons
        for row in block.rows
    }
    if unselected & set(checked.statuses):
        raise InvalidEdits("Seçilməmiş dərsdə dəyişiklik edilib.")
    if not checked.selected_lessons:
        raise InvalidEdits("Ən azı bir dərs seçin.")
    chosen = [
        row
        for block in card.lessons
        if block.lesson_id in checked.selected_lessons
        for row in block.rows
    ]
    lates = [r.student_id for r in chosen if checked.statuses.get(r.row_id, r.new) == "late"]
    if _late_twice(lates, {r.student_id for r in chosen if r.row_id in checked.statuses}):
        raise InvalidEdits("Gecikmə yalnız bir dərsə yazılır.")
    return checked


def _apply(
    conn: sqlite3.Connection, teacher_id: int, payload: Any, card_data: Any, edits: Any
) -> Applied:
    card = AttendanceCard.model_validate(card_data)
    if card.date > clock.today():
        raise InvalidEdits("Gələcək tarix üçün davamiyyət qeyd etmək olmaz.")
    checked = _checked(card, edits)
    day = payload["date"]
    before, after = [], []
    blocks = [b for b in card.lessons if b.lesson_id in checked.selected_lessons]
    for block in blocks:
        proposed = {row.student_id: row for row in block.rows}
        for student in _students(conn, teacher_id, {block.class_name}):
            old_status, old_note = _saved(conn, block.lesson_id, day, student.id)
            # A pupil without a row is present; the snapshot check has proved it is still so.
            row = proposed.get(student.id)
            status: str = "present"
            note = None
            if row:
                status = checked.statuses.get(row.row_id, row.new)
                # A status edit keeps the note the card showed.
                note = payload["notes"].get(row.row_id, row.note)
            if note is None and (status == old_status or payload["keep_notes"]):
                note = old_note
            note = note or None  # "" is a note cleared on purpose
            if (status, note) == (old_status, old_note):
                continue
            key = {"lesson_id": block.lesson_id, "date": day, "student_id": student.id}
            before.append({**key, "status": old_status, "note": old_note})
            after.append({**key, "status": status, "note": note})
            _write(conn, after[-1])
    if not after:
        return Applied(before, after, "Dəyişiklik yoxdur, yadda saxlanılan məlumat eynidir.")
    return Applied(before, after, f"Davamiyyət yadda saxlanıldı: {len(blocks)} dərs.")


def _undo(conn: sqlite3.Connection, teacher_id: int, before: Any, after: Any) -> None:
    for row in after:
        now = _saved(conn, row["lesson_id"], row["date"], row["student_id"])
        if now != (row["status"], row["note"]):
            raise Stale("Bu qeydlər sonradan dəyişib, geri qaytarmaq olmur.")
    for row in before:
        _write(conn, row)


proposals.register("attendance", _snapshot, _apply, _undo)

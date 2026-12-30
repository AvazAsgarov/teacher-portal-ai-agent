"""The agent's tools. They read, or they prepare a card: none of them can save.

The model's arguments are checked here, and every fact in an answer comes from the database.
"""

import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from rapidfuzz import fuzz

from app import (
    attendance,
    bells,
    files,
    help,
    names,
    portal,
    proposals,
    scores,
    sheets,
    substitution,
)
from app.agent.conversation import LastCard
from app.agent.llm import ToolCall
from app.agent.prompt import WEEKDAYS
from app.agent.words import lessons_said, spoken, status_of
from app.contracts import (
    AnswerEvent,
    AttendanceCard,
    CardEvent,
    ChoiceEvent,
    Event,
    GuideEvent,
    Kind,
    Option,
    Question,
    ScoresCard,
    Status,
    SubstitutionCard,
    TextEvent,
)
from app.db import Student
from app.text import ordinal

# --- What the model sees -----------------------------------------------------------------------

_NULL = {"type": "null"}
_STRING = {"type": "string"}
_INTEGER = {"type": "integer"}
_PERIODS = {"type": "array", "items": _INTEGER}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _said(kind: dict[str, Any], description: str) -> dict[str, Any]:
    return {**kind, "description": description}


def _optional(kind: dict[str, Any], description: str) -> dict[str, Any]:
    return {"anyOf": [kind, _NULL], "description": f"{description} null if not said."}


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "strict": True,
            "parameters": _object(properties),
        },
    }


_DATE = _said(_STRING, "YYYY-MM-DD, copied from the calendar.")
_CLASS = _said(_STRING, "The class as the teacher said it, for example 7B.")
_CORRECTS = _said(
    {"type": "boolean"}, "true only if the sentence corrects the newest card of this kind."
)

SCHEMAS: list[dict[str, Any]] = [
    _tool(
        "get_timetable",
        "Show the teacher's own lessons from first_date to last_date (one day: the same date).",
        {"first_date": _DATE, "last_date": _DATE},
    ),
    _tool(
        "get_attendance",
        "Show the saved attendance of one class on one day: who was absent, late or excused.",
        {"class_name": _CLASS, "date": _DATE},
    ),
    _tool(
        "get_scores",
        "Show saved scores of one class with the average, or of one pupil.",
        {
            "class_name": _optional(
                _STRING, "The class as said. The portal finds a pupil's class."
            ),
            "assessment": _optional(_STRING, "Assessment title, for example KSQ-1."),
            "below": _optional(_INTEGER, "Only scores strictly below this number."),
            "above": _optional(_INTEGER, "Only scores strictly above this number."),
            "pupil": _optional(_STRING, "Only this pupil, name in dictionary form."),
        },
    ),
    _tool(
        "get_help",
        "Show the help article for a question about how or where something is done in the portal.",
        {"article": {"type": "string", "enum": list(help.load())}},
    ),
    _tool(
        "propose_attendance",
        "Prepare an attendance card for one day. Saves nothing. One call holds every class and"
        " pupil of the sentence. Lessons with different statuses are separate entries of classes:"
        " “Elvin 2-ci dərsdə yox idi, 1-cidə var idi” is one entry with periods [2] and absent,"
        " and one with periods [1] and present.",
        {
            "date": _DATE,
            "corrects_card": _CORRECTS,
            "classes": {
                "type": "array",
                "items": _object(
                    {
                        "class_name": _optional(_STRING, "The class as said."),
                        "periods": _optional(
                            _PERIODS, "Lesson periods this entry is about, only if named."
                        ),
                        "others": _said(
                            {"type": "string", "enum": ["present", "unspecified"]},
                            "present ONLY if the teacher said that the rest are here"
                            " (qalanları buradadır, hamı buradadır); otherwise unspecified.",
                        ),
                        "exceptions": {
                            "type": "array",
                            "items": _object(
                                {
                                    "name": _said(
                                        _STRING,
                                        "The pupil as named, dictionary form, no case ending.",
                                    ),
                                    "status": _said(
                                        {
                                            "type": "string",
                                            "enum": ["present", "absent", "late", "excused"],
                                        },
                                        "absent: yoxdur, gəlməyib. late: gecikib. excused:"
                                        " üzrlü, xəstədir, icazəlidir. present: buradadır.",
                                    ),
                                    "note": _optional(_STRING, "A note the teacher dictated."),
                                }
                            ),
                        },
                    }
                ),
            },
        },
    ),
    _tool(
        "propose_substitution",
        "Prepare a card that asks for a substitute for the teacher's own lessons on one coming"
        " day. Saves and sends nothing.",
        {
            "date": _DATE,
            "periods": _optional(
                _PERIODS,
                "Lesson periods. For a new request null means all lessons of the day. In a"
                " correction null keeps the card's lessons: name every period of the calendar"
                " to ask for the whole day.",
            ),
            "reason": _optional(_STRING, "Why the teacher is away, as said. Never invent it."),
            "corrects_card": _CORRECTS,
        },
    ),
    _tool(
        "propose_scores",
        "Prepare a card with the scores of the attached Excel sheet. The portal copies the values"
        " from the cells you point to. Saves nothing.",
        {
            "class_name": _CLASS,
            "assessment": _said(_STRING, "Assessment title from the teacher's class list."),
            "name_col": _said(_STRING, "Column letter of the pupils' names."),
            "surname_col": _optional(_STRING, "Column letter, only if surnames stand apart."),
            "score_col": _said(_STRING, "Column letter of the scores."),
            "note_col": _optional(_STRING, "Column letter of notes."),
            "first_row": _said(_INTEGER, "Row of the first pupil, after the header."),
            "last_row": _said(_INTEGER, "Row of the last pupil, before any total."),
        },
    ),
]


# --- What the code accepts ---------------------------------------------------------------------


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Timetable(_Arguments):
    first_date: date
    last_date: date


class _Attendance(_Arguments):
    class_name: str
    date: date


class _Scores(_Arguments):
    class_name: str | None
    assessment: str | None
    below: int | None
    above: int | None
    pupil: str | None


class _Help(_Arguments):
    article: str


class _ProposeAttendance(_Arguments):
    date: date
    corrects_card: bool
    classes: list[attendance.ClassAttendance] = Field(min_length=1)


class _ProposeSubstitution(_Arguments):
    date: date
    periods: list[int] | None
    reason: str | None
    corrects_card: bool


class _ProposeScores(_Arguments):
    class_name: str
    assessment: str
    name_col: str
    surname_col: str | None
    score_col: str
    note_col: str | None
    first_row: int
    last_row: int


@dataclass
class Context:
    """What a tool may know besides the model's arguments. All of it comes from the server."""

    teacher_id: int
    conversation_id: str | None
    run_id: int | None
    utterance: str
    cards: dict[str, LastCard] = field(default_factory=dict)
    last_pupils: list[Student] = field(default_factory=list)
    table: sheets.Table | None = None
    told: set[str] = field(default_factory=set)  # mistakes the model was already told about


@dataclass(frozen=True)
class ToolResult:
    for_model: str
    event: Event | None = None
    stop: bool = False
    note: str = ""  # one more sentence under the card
    pending: dict[str, Any] | None = None  # how to go on after the teacher's choice
    failed: bool = False  # nothing was shown: the model has to try again


def error(text: str) -> ToolResult:
    """Something the model can correct by itself."""
    return ToolResult(f"Error: {text}", failed=True)


def _refusal(message: str) -> ToolResult:
    return ToolResult(
        f"Refused, and the teacher was told: {message}", TextEvent(text=message), True
    )


# --- Wording -----------------------------------------------------------------------------------

STATUS_NAMES: dict[str, str] = {
    "present": "İştirak edib",
    "absent": "Yoxdur",
    "late": "Gecikib",
    "excused": "Üzrlü",
}
_MONTHS = "yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr".split()


def _day(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]}, {WEEKDAYS[day.weekday()]}"


def _bell(period: int) -> str:
    starts, ends = bells.PERIODS[period]
    return f"{starts:%H:%M}–{ends:%H:%M}"


def _number(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0").replace(".", ",")


# --- Classes as they are spoken ----------------------------------------------------------------

_GRADES = {"beş": 5, "altı": 6, "yeddi": 7, "səkkiz": 8, "doqquz": 9, "on": 10, "on bir": 11}
_CLASS_IN_WORDS = re.compile(
    rf"\b({'|'.join(sorted(_GRADES, key=len, reverse=True))})[\s\-]+([abc])(?:e(?!\w)|e(?=[-'’]))?"
    r"(?=(?:də|da|nin|nın|dən|dan|yə|ya|ni|nı)?(?!\w))",
    re.IGNORECASE,
)


def with_digits(text: str) -> str:
    """ "yeddi B-də" becomes "7B-də": speech arrives in words."""
    return _CLASS_IN_WORDS.sub(lambda m: f"{_GRADES[m[1].lower()]}{m[2].upper()}", text)


def _says_class(text: str, class_name: str) -> bool:
    grade, letter = class_name[:-1], names.normalize(class_name[-1])
    said = names.normalize(with_digits(text))
    return re.search(rf"(?<!\w){grade}\W{{0,2}}{letter}(?!\w{{5}})", said) is not None


def _own_class(conn: sqlite3.Connection, ctx: Context, said: str) -> str:
    """The teacher's class, whatever spaces and dashes it was said with. Refused if foreign."""
    wanted = re.sub(r"[\s\-–]", "", with_digits(said))
    name: str = portal.class_for(conn, ctx.teacher_id, wanted)["name"]
    return name


# --- Reading -----------------------------------------------------------------------------------


def _answer(text: str, columns: list[str], rows: list[list[Any]], source: str) -> ToolResult:
    event = AnswerEvent(text=text, columns=columns, rows=rows, source=source)
    data = json.dumps(rows, ensure_ascii=False)
    return ToolResult(f"Shown to the teacher: {text} {columns} {data}", event, stop=True)


def _get_timetable(conn: sqlite3.Connection, ctx: Context, args: _Timetable) -> ToolResult:
    days = (args.last_date - args.first_date).days
    if not 0 <= days <= 31:
        return error("last_date must not be before first_date, and at most 31 days after it.")
    lessons = [
        lesson
        for offset in range(days + 1)
        for lesson in portal.timetable(
            conn, ctx.teacher_id, args.first_date + timedelta(days=offset)
        )
    ]
    when = _day(args.first_date)
    if days:
        when += f" – {_day(args.last_date)}"
    text = f"{when}: {len(lessons)} dərsiniz var." if lessons else f"{when}: dərsiniz yoxdur."
    rows = [[_day(t.date), t.period, _bell(t.period), t.class_name] for t in lessons]
    return _answer(text, ["Gün", "Dərs", "Saat", "Sinif"], rows, "Dərs cədvəli")


def _get_attendance(conn: sqlite3.Connection, ctx: Context, args: _Attendance) -> ToolResult:
    class_name = _own_class(conn, ctx, args.class_name)
    saved = portal.attendance(conn, ctx.teacher_id, class_name, args.date)
    head = f"{class_name}, {_day(args.date)}"
    columns = ["Dərs", "Şagird", "Status"]
    source = f"Davamiyyət, {class_name}"
    if not saved:
        taught = portal.timetable(conn, ctx.teacher_id, args.date)
        has_lesson = any(t.class_name == class_name for t in taught)
        why = "davamiyyət hələ qeyd olunmayıb" if has_lesson else "bu siniflə dərsiniz yoxdur"
        return _answer(f"{head}: {why}.", columns, [], source)
    pupils = {row["id"]: row["name"] for row in portal.pupils(conn, ctx.teacher_id, class_name)}
    rows: list[list[Any]] = [
        [period, pupils[student_id], STATUS_NAMES[status]]
        for period, statuses in sorted(saved.items())
        for student_id, status in statuses.items()
        if status != "present"
    ]
    who = {row[1] for row in rows}
    text = f"{head}: {len(who)} şagirdin qeydi var." if who else f"{head}: hamı iştirak edib."
    return _answer(text, columns, rows, source)


def _get_scores(conn: sqlite3.Connection, ctx: Context, args: _Scores) -> ToolResult:
    class_name = _own_class(conn, ctx, args.class_name) if args.class_name else None
    pupil: Student | None = None
    if args.pupil:
        # A class the sentence does not name is the model's guess.
        named = class_name if class_name and _says_class(ctx.utterance, class_name) else None
        found_pupil = _one_pupil(conn, ctx, args, named)
        if isinstance(found_pupil, ToolResult):
            return found_pupil
        pupil = found_pupil
        class_name = pupil.class_name
    if class_name is None:
        return _refusal("Hansı sinif? Sinfin adını yazın, məsələn: “7B-nin ballarını göstər.”")
    found = portal.score_summary(conn, ctx.teacher_id, class_name, args.assessment, args.below)
    rows = [line for line in found.rows if args.above is None or line.score > args.above]
    head = f"{class_name}, {found.title}"
    if pupil:
        rows = [line for line in rows if line.student_id == pupil.id]
        if rows:
            text = f"{head}: {rows[0].name} {_number(rows[0].score)} bal alıb."
        else:
            text = f"{head}: {_full_name(pupil)} üçün uyğun bal yoxdur."
    elif found.average is None:
        text = f"{head}: hələ bal daxil edilməyib."
    elif args.below is not None or args.above is not None:
        limits = [f"{args.above} baldan yuxarı"] if args.above is not None else []
        limits += [f"{args.below} baldan aşağı"] if args.below is not None else []
        count = f"{len(rows)} şagird" if rows else "heç bir şagird"
        text = f"{head}, {' və '.join(limits)}: {count}."
    else:
        text = f"{head}: orta bal {_number(found.average)}, balı olan {found.counted} şagird."
        if found.missing:
            text += f" Balı yoxdur: {', '.join(found.missing)}."
    shown: list[list[Any]] = [[line.name, line.score] for line in rows]
    return _answer(text, ["Şagird", "Bal"], shown, f"Ballar, {head}")


def _one_pupil(
    conn: sqlite3.Connection, ctx: Context, args: _Scores, class_name: str | None
) -> Student | ToolResult:
    """The pupil a score question is about, or a question to the teacher."""
    own = students(conn, ctx.teacher_id, class_name)
    if names.normalize(str(args.pupil)) in _THAT_PUPIL:
        fits, sure = ctx.last_pupils, True
        if not fits:
            return _refusal("Kimi nəzərdə tutursunuz? Şagirdin adını yazın.")
    else:
        match = names.match(str(args.pupil), own)
        fits, sure = match.students, match.kind != "suggest"
        if not fits:
            where = f"{class_name} sinfində " if class_name else ""
            return _refusal(f"{where}{args.pupil} adlı şagird tapılmadı.")
    if len(fits) == 1 and sure:
        return fits[0]
    return _ask_pupil(_SCORES_OF, "Hansı şagirdin balını göstərim?", fits, args, ctx.utterance)


def _get_help(conn: sqlite3.Connection, ctx: Context, args: _Help) -> ToolResult:
    article = help.load().get(args.article)
    if article is None:
        return error(f"there is no article {args.article!r}.")
    shown = f"The teacher sees the article: {article.title}. " + " ".join(article.steps)
    return ToolResult(shown, GuideEvent(article=article.id), stop=True)


# --- Preparing cards ---------------------------------------------------------------------------

_THAT_PUPIL = {"o", "onu", "onun", "ona", "hemin", "hemin sagird"}
_NOBODY = Option(value="none", label="Heç biri")
_WHO = "who"
_SCORES_OF = "scores_of"
_ASSESSMENT = "assessment"
_OWED = "owed"  # no question any more, only pupils of a request that was left behind
_MIN_LIKENESS = 60  # as for the suggestions of app.names


def students(
    conn: sqlite3.Connection, teacher_id: int, class_name: str | None = None
) -> list[Student]:
    """The pupils of the teacher's own classes, or of one of them."""
    found = conn.execute(
        "select s.id, c.name, s.first_name, s.last_name from students s"
        " join classes c on c.id = s.class_id"
        " where c.teacher_id = ? and (? is null or c.name = ?) order by s.id",
        (teacher_id, class_name, class_name),
    )
    return [Student(*row) for row in found]


def _full_name(student: Student) -> str:
    return f"{student.first_name} {student.last_name}"


def _ask_pupil(
    kind: str, text: str, fits: list[Student], args: _Arguments, utterance: str
) -> ToolResult:
    options = [Option(value=str(s.id), label=f"{_full_name(s)} ({s.class_name})") for s in fits]
    return ToolResult(
        f"The teacher was asked: {text}",
        ChoiceEvent(questions=[Question(id=kind, text=text, options=[*options, _NOBODY])]),
        stop=True,
        pending={"kind": kind, "args": args.model_dump(mode="json"), "utterance": utterance},
    )


def _outcome(kind: Kind, outcome: proposals.Outcome) -> ToolResult:
    if isinstance(outcome, proposals.Refused):
        return _refusal(outcome.message)
    if isinstance(outcome, proposals.NeedsChoice):
        return ToolResult(
            "The teacher was asked: " + " ".join(q.text for q in outcome.questions),
            ChoiceEvent(questions=outcome.questions),
            stop=True,
            pending={"kind": kind, "resume": outcome.resume},
        )
    return ToolResult(
        "A card was shown to the teacher. Nothing is saved until the teacher presses its button.",
        CardEvent(kind=kind, card=outcome.card),
        stop=True,
    )


def _name_that_pupil(
    conn: sqlite3.Connection, ctx: Context, args: _ProposeAttendance
) -> ToolResult | None:
    """Put the pupil mentioned last in the place of "o". None when the name is clear."""
    mentioned = names.mentions(ctx.utterance, students(conn, ctx.teacher_id))
    spoken = names.normalize(ctx.utterance).replace(",", " ").replace(".", " ").split()
    says_that = not mentioned and not _THAT_PUPIL.isdisjoint(spoken)
    for entry in args.classes:
        for said in entry.exceptions:
            # "Səbinənin icazəsi var, onu üzrlü say": first those of the sentence itself.
            fits = mentioned or ctx.last_pupils
            if names.normalize(said.name) not in _THAT_PUPIL:
                if not says_that:
                    continue
                # The model has put a name there by itself: it must be one that was mentioned.
                fits = names.match(said.name, fits).students
            if not fits:
                return _refusal("Kimi nəzərdə tutursunuz? Şagirdin adını yazın.")
            if len(fits) > 1:
                text = "Hansı şagirdi nəzərdə tutursunuz?"
                return _ask_pupil(_WHO, text, fits, args, ctx.utterance)
            said.name = _full_name(fits[0])
            if said.name not in ctx.utterance:
                ctx.utterance += f" ({said.name})"  # the card shows who was meant
    return None


# "qalanları", "hamı", "digərləri", "başqaları", "hər kəs", "7B tam", "bütün sinif".
_EVERYONE = re.compile(r"(?<!\w)(?:qalan|hami|diger|basqa|her kes|tam|butun)")
_ASK_WHO = "Kim yoxdur və ya gecikib? Adları yazın və ya “hamı buradadır” deyin."


_NOT_THIS_ONE = re.compile(r"(\w+) yox\W+(?:\w+ ){0,2}?(\w+) (?:yoxdu|gelmeyib|gelmedi)")
UNCLEAR = (
    "Cümləni dəqiq başa düşmədim. Hər şagirdin adını və statusunu ayrıca yazın, məsələn:"
    " “7B-də Nihad yoxdur, Leyla gecikib.”"
)


WHICH_LESSON = (
    "Hansı dərsdə hansı status olduğunu dəqiq başa düşmədim. Hər dərsi ayrıca yazın, məsələn:"
    " “Elvin 1-ci dərsdə buradadır, 2-ci dərsdə yoxdur.”"
)


def _lessons_differ(ctx: Context, args: _ProposeAttendance) -> bool:
    """Whether the entries say something else about a lesson than the sentence does."""
    said = lessons_said(ctx.utterance)
    several = len({status for status in said.values() if status}) > 1
    for period, status in said.items():
        about = [e for e in args.classes if e.periods is None or period in e.periods]
        given = {pupil.status for entry in about for pupil in entry.exceptions}
        if status == "present":  # may be left out, but not turned into something else
            if given and "present" not in given:
                return True
        elif not any(e.periods for e in about) or (several and status and status not in given):
            return True
    return False


def _is_unclear(conn: sqlite3.Connection, ctx: Context) -> bool:
    """ "Leyla yox, Lalə yoxdur": are both absent, or is it Lalə and not Leyla?"""
    found = _NOT_THIS_ONE.search(names.normalize(ctx.utterance))
    own = students(conn, ctx.teacher_id)
    return found is not None and all(names.mentions(word, own) for word in found.groups())


def _names_as_spoken(conn: sqlite3.Connection, ctx: Context, args: _ProposeAttendance) -> list[str]:
    """Put the sentence's own word in the place of a name the model has changed.

    The model writes "Aysun" for "Aysunun" (of Aysu) and may turn a misheard "Nəciz" into a
    pupil's name. What was said decides: a pupil it names, or else a question. Returns the names
    that have nothing like them in the sentence.
    """
    own = students(conn, ctx.teacher_id)
    mentioned = {s.id for s in names.mentions(ctx.utterance, own)}
    words = re.findall(r"[^\W\d_]+(?:['’ʼ][^\W\d_]+)?", ctx.utterance)
    exceptions = [said for entry in args.classes for said in entry.exceptions]

    def is_said(name: str) -> bool:
        found = names.match(name, own)
        sure = found.kind in ("exact", "ambiguous")
        return sure and any(s.id in mentioned for s in found.students)

    taken = [names.normalize(e.name).split()[0] for e in exceptions if is_said(e.name)]
    free = [w for w in words if not any(names.normalize(w).startswith(t) for t in taken)]
    missing = []
    for said in exceptions:
        wanted = names.normalize(said.name)
        if is_said(said.name) or (" " in wanted and wanted in names.normalize(ctx.utterance)):
            continue
        close = max(free, key=lambda w: fuzz.ratio(names.normalize(w), wanted), default="")
        if fuzz.ratio(names.normalize(close), wanted) < _MIN_LIKENESS:
            missing.append(said.name)
            continue
        found = names.match(close, own)
        first = {s.first_name for s in found.students}
        is_name = found.kind in ("exact", "ambiguous") and len(first) == 1
        said.name = first.pop() if is_name else close
    return missing


def _fit_periods(conn: sqlite3.Connection, ctx: Context, args: _ProposeAttendance) -> str:
    """ "The first lesson" of a class that comes third in the day is its third period.

    Only when the class has no lesson at the period said. Returns what to tell the teacher.
    """
    taught = portal.timetable(conn, ctx.teacher_id, args.date)
    own = students(conn, ctx.teacher_id)
    notes = []
    for entry in args.classes:
        found = {s.class_name for e in entry.exceptions for s in names.match(e.name, own).students}
        classes = {entry.class_name} if entry.class_name else found
        has = [t.period for t in taught if t.class_name in classes]
        said = entry.periods or []
        if len(classes) != 1 or set(said) <= set(has) or not all(0 < p <= len(has) for p in said):
            continue
        entry.periods = [has[p - 1] for p in said]
        notes += [
            f"{next(iter(classes))} ilə {ordinal(before)} dərsiniz cədvəldə {ordinal(after)}"
            " dərsdir."
            for before, after in zip(said, entry.periods, strict=True)
        ]
    return " ".join(dict.fromkeys(notes))


def _propose_attendance(
    conn: sqlite3.Connection, ctx: Context, args: _ProposeAttendance
) -> ToolResult:
    for entry in args.classes:
        if entry.class_name:
            entry.class_name = _own_class(conn, ctx, entry.class_name)
    # A card on which everyone is present needs the teacher's word for it.
    named = any(entry.exceptions for entry in args.classes)
    if not named and not _EVERYONE.search(names.normalize(ctx.utterance)):
        return _refusal(_ASK_WHO)
    if not args.corrects_card and _is_unclear(conn, ctx):
        return _refusal(UNCLEAR)
    if _lessons_differ(ctx, args):
        if "lessons" in ctx.told:
            return _refusal(WHICH_LESSON)
        ctx.told.add("lessons")
        return error(
            "the sentence gives lessons their own statuses. Send one entry of classes for each"
            " lesson, with its periods and the status said for that lesson."
        )
    ctx = replace(ctx)  # the sentence may be completed below; what was told is shared
    if unclear := _name_that_pupil(conn, ctx, args):
        return unclear
    if (missing := _names_as_spoken(conn, ctx, args)) and "names" not in ctx.told:
        ctx.told.add("names")
        return error(f"the sentence does not name {', '.join(missing)}. Send only whom it names.")
    note = _fit_periods(conn, ctx, args)
    last = ctx.cards.get("attendance")
    base = last.card if last and args.corrects_card else None
    assert base is None or isinstance(base, AttendanceCard)
    result = _outcome(
        "attendance",
        attendance.propose(
            conn,
            ctx.teacher_id,
            args.date,
            args.classes,
            ctx.utterance,
            base=base,
            conversation_id=ctx.conversation_id,
            run_id=ctx.run_id,
        ),
    )
    return replace(result, note=note)


def _propose_substitution(
    conn: sqlite3.Connection, ctx: Context, args: _ProposeSubstitution
) -> ToolResult:
    last = ctx.cards.get("substitution")
    base = last.card if last and args.corrects_card else None
    assert base is None or isinstance(base, SubstitutionCard)
    return _outcome(
        "substitution",
        substitution.propose(
            conn,
            ctx.teacher_id,
            args.date,
            args.periods,
            args.reason,
            ctx.utterance,
            base=base,
            conversation_id=ctx.conversation_id,
            run_id=ctx.run_id,
        ),
    )


def _says_title(text: str, title: str) -> bool:
    """Whether the sentence has the title: "KSQ-2", "ksq2", "2-ci KSQ", "ikinci KSQ"."""
    name, _, number = names.normalize(title).partition("-")
    said = names.normalize(text)
    for word, digit in (("birinci", "1"), ("ikinci", "2"), ("ucuncu", "3"), ("dorduncu", "4")):
        said = said.replace(word, digit)
    before = rf"(?<!\d){number}\W{{0,2}}(?:c[iu])?\W{{0,2}}{name}(?!\W{{0,2}}\d)"
    after = rf"{name}\w{{0,3}}\W{{0,3}}{number}(?!\d)"
    return re.search(rf"{after}|{before}", said) is not None


def _which_assessment(
    conn: sqlite3.Connection, ctx: Context, class_name: str, args: _ProposeScores
) -> ToolResult | None:
    """Ask when the sentence does not name both the class and the assessment.

    A misheard title is not guessed, nor is a class that only the model has named.
    """
    found = conn.execute(
        "select c.name, a.title from assessments a join classes c on c.id = a.class_id"
        " where c.teacher_id = ? order by c.name, a.date, a.id",
        (ctx.teacher_id,),
    ).fetchall()
    says_class = _says_class(ctx.utterance, class_name)
    titles = [row["title"] for row in found if row["name"] == class_name]
    if says_class and args.assessment in titles and _says_title(ctx.utterance, args.assessment):
        return None
    options = [
        Option(value=f"{row['name']}|{row['title']}", label=f"{row['name']}, {row['title']}")
        for row in found
        if row["name"] == class_name or not says_class
    ]
    question = Question(
        id=_ASSESSMENT,
        text="Ballar hansı qiymətləndirməyə köçürülsün?",
        options=[*options, _NOBODY],
    )
    return ToolResult(
        f"The teacher was asked: {question.text}",
        ChoiceEvent(questions=[question]),
        stop=True,
        pending={
            "kind": _ASSESSMENT,
            "args": args.model_dump(mode="json"),
            "utterance": ctx.utterance,
        },
    )


_FROM_FILE = re.compile(r"(?<!\w)(?:kocur|excel|fayl|cedvel)")


def _type_the_score(ctx: Context, named: list[Student]) -> str:
    """ "Samirin balı 95 olsun": one score is typed by the teacher, never by the agent."""
    last = ctx.cards.get("scores")
    if last and last.state == "open":
        who = _full_name(named[0]) if len(named) == 1 else "şagird"
        return f"Bu balı açıq kartda özünüz yazın: {who} olan sətirdəki bal xanasında."
    return "Bir balı özünüz bal səhifəsində dəyişin. Mən balları yalnız Excel faylından köçürürəm."


def _propose_scores(conn: sqlite3.Connection, ctx: Context, args: _ProposeScores) -> ToolResult:
    named = names.mentions(ctx.utterance, students(conn, ctx.teacher_id))
    if named and not _FROM_FILE.search(names.normalize(ctx.utterance)):
        return _refusal(_type_the_score(ctx, named))
    if ctx.table is None:
        return _refusal("Əvvəlcə balların olduğu Excel faylını əlavə edin.")
    class_name = _own_class(conn, ctx, args.class_name)
    if unclear := _which_assessment(conn, ctx, class_name, args):
        return unclear
    columns = sheets.ColumnMap(**args.model_dump(exclude={"class_name", "assessment"}))
    try:
        outcome = scores.propose(
            conn,
            ctx.teacher_id,
            class_name,
            args.assessment,
            ctx.table,
            columns,
            ctx.utterance,
            conversation_id=ctx.conversation_id,
            run_id=ctx.run_id,
        )
    except sheets.ColumnError as wrong:
        return error(str(wrong))
    return _outcome("scores", outcome)


def table(conn: sqlite3.Connection, teacher_id: int, file_id: str | None) -> sheets.Table | None:
    """The attached sheet. A file that cannot be found is refused by `app.files`."""
    return files.get(conn, teacher_id, file_id) if file_id else None


# --- Running -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Tool:
    arguments: type[_Arguments]
    run: Callable[[sqlite3.Connection, Context, Any], ToolResult]
    label: str  # shown to the teacher while the tool works


_TOOLS = {
    "get_timetable": _Tool(_Timetable, _get_timetable, "Dərs cədvəlinə baxıram"),
    "get_attendance": _Tool(_Attendance, _get_attendance, "Davamiyyətə baxıram"),
    "get_scores": _Tool(_Scores, _get_scores, "Ballara baxıram"),
    "get_help": _Tool(_Help, _get_help, "Bələdçidə axtarıram"),
    "propose_attendance": _Tool(_ProposeAttendance, _propose_attendance, "Şagirdləri tapıram"),
    "propose_substitution": _Tool(
        _ProposeSubstitution, _propose_substitution, "Dərs cədvəlinə baxıram"
    ),
    "propose_scores": _Tool(_ProposeScores, _propose_scores, "Excel faylını oxuyuram"),
}


def label(name: str) -> str | None:
    return _TOOLS[name].label if name in _TOOLS else None


_PARTS = {
    "get_timetable": "dərs cədvəli",
    "get_attendance": "davamiyyət məlumatı",
    "get_scores": "ballar",
    "get_help": "bələdçi",
    "propose_attendance": "davamiyyət kartı",
    "propose_substitution": "əvəzetmə sorğusu",
    "propose_scores": "balların köçürülməsi",
}


def not_prepared(tools: list[str]) -> str:
    """Tells the teacher which part of a request is missing."""
    parts = dict.fromkeys(_PARTS.get(name, "sorğunun qalan hissəsi") for name in tools)
    return f"Bir hissə hazırlanmadı: {', '.join(parts)}. Onu ayrıca yazın."


def _parse(name: str, arguments: str) -> _Arguments | ToolResult:
    if name not in _TOOLS:
        return error(f"there is no tool {name!r}.")
    try:
        return _TOOLS[name].arguments.model_validate_json(arguments)
    except ValidationError as wrong:
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in wrong.errors()]
        return error("invalid arguments. " + "; ".join(problems))


def is_valid(call: ToolCall) -> bool:
    return isinstance(_parse(call.name, call.arguments), _Arguments)


def run(conn: sqlite3.Connection, ctx: Context, name: str, arguments: str) -> ToolResult:
    """`arguments` is the model's JSON. Whatever is wrong with it comes back as a result."""
    parsed = _parse(name, arguments)
    if isinstance(parsed, ToolResult):
        return parsed
    try:
        return _TOOLS[name].run(conn, ctx, parsed)
    except (portal.NotAllowed, portal.NotFound) as refused:
        return _refusal(str(refused))


_ONE_CARD = (
    "Bir kartda yalnız bir gün (və ya bir qiymətləndirmə) ola bilər. Hər birini ayrıca yazın."
)


def merge(calls: list[ToolCall]) -> list[ToolCall | ToolResult]:
    """One entry for each call, in order, with at most one call of each `propose_*` tool.

    A second card of a kind would silently replace the first, so calls for the same day become
    one, and the rest are given back to the teacher.
    """
    done: list[ToolCall | ToolResult] = list(calls)
    for name in ("propose_attendance", "propose_substitution", "propose_scores"):
        same = [i for i, call in enumerate(calls) if call.name == name and is_valid(call)]
        if len(same) < 2:
            continue
        data = [json.loads(calls[i].arguments) for i in same]
        joined = dict(data[0])
        if name == "propose_attendance":
            joined["classes"] = [entry for d in data for entry in d["classes"]]
        elif name == "propose_substitution":
            periods = [d["periods"] for d in data]
            whole_day = any(p is None for p in periods)
            joined["periods"] = None if whole_day else sorted({p for ps in periods for p in ps})
            joined["reason"] = next((d["reason"] for d in data if d["reason"]), None)
        fits = name != "propose_scores" and all(
            (d["date"], d["corrects_card"]) == (joined["date"], joined["corrects_card"])
            for d in data
        )
        first = calls[same[0]]
        done[same[0]] = (
            replace(first, arguments=json.dumps(joined, ensure_ascii=False))
            if fits
            else _refusal(_ONE_CARD)
        )
        for i in same[1:]:
            done[i] = ToolResult("Handled together with the call before it.")
    return done


def questions(pending: dict[str, Any]) -> list[Question]:
    return [Question.model_validate(q) for q in pending["questions"]]


_FILLERS = set(
    "beli he secirem olan o odur adli sinif sinfinden sinfinde ise bu gun dersde idi".split()
)


def typed_answer(pending: dict[str, Any], text: str) -> tuple[dict[str, str], Status | None] | None:
    """The answer to a question when the teacher typed or said it, and a status said with it.

    None when it does not pick exactly one option: then the model reads the sentence.
    """
    if len(asked := questions(pending)) != 1:
        return None
    takes_status = pending["kind"] in ("attendance", _WHO)
    picked: list[tuple[str, Status | None]] = []
    for clause in re.split(r"[.,;!?]+", spoken(text)):
        said = [w for w in re.findall(r"\w+", clause) if w not in _FILLERS]
        statuses = {status for w in said if (status := status_of(w))}
        words = [w for w in said if not status_of(w)]
        if not said or (said == ["yox"] and not picked):
            continue  # the end of the sentence, or "Yox, ..."
        if len(statuses) > 1 or (statuses and not takes_status):
            return None
        fits = [o.value for o in asked[0].options if words and _is_label(words, o.label)]
        if len(fits) != 1:
            return None
        picked.append((fits[0], next(iter(statuses), None)))
    # "Kərimli yoxdur, Vəliyeva buradadır": who is present is not the one asked about.
    chosen = [p for p in picked if p[1] != "present"] if len(picked) > 1 else picked
    if len(chosen) != 1:
        return None
    return {asked[0].id: chosen[0][0]}, chosen[0][1]


def _is_label(words: list[str], label: str) -> bool:
    parts = re.findall(r"\w+", names.normalize(label))
    return all(
        any(w == p or (len(p) > 3 and w.startswith(p) and len(w) - len(p) <= 3) for p in parts)
        for w in words
    )


def with_status(pending: dict[str, Any], choices: dict[str, str], status: Status) -> dict[str, Any]:
    """The stored request, with the status that the teacher gave together with the choice."""
    changed: dict[str, Any] = json.loads(json.dumps(pending))
    if pending["kind"] == _WHO:
        for entry in changed["args"]["classes"]:
            for said in entry["exceptions"]:
                if names.normalize(said["name"]) in _THAT_PUPIL:
                    said["status"] = status
    else:
        for question_id in choices:
            if re.fullmatch(r"\d+\.\d+", question_id):
                i, j = map(int, question_id.split("."))
                changed["resume"]["classes"][i]["exceptions"][j]["status"] = status
    return changed


# A question that is not answered must not take its request along silently.


def owed(pending: dict[str, Any] | None) -> list[str]:
    """Names of the request behind an unanswered question, and of those before it."""
    if not pending:
        return []
    request = {"attendance": pending.get("resume"), _WHO: pending.get("args")}.get(pending["kind"])
    said = [e["name"] for c in (request or {}).get("classes", []) for e in c["exceptions"]]
    said = [name for name in said if names.normalize(name) not in _THAT_PUPIL]
    return list(dict.fromkeys(said + pending.get("owed", [])))


def only_owed(names_left: list[str]) -> dict[str, Any] | None:
    return {"kind": _OWED, "questions": [], "owed": names_left} if names_left else None


def is_about_attendance(pending: dict[str, Any]) -> bool:
    return pending["kind"] in ("attendance", _WHO, _OWED)


def warn_about(
    conn: sqlite3.Connection, teacher_id: int, card: AttendanceCard, left: list[str]
) -> AttendanceCard:
    """The card with a warning for every name of `left` that it does not have."""
    on_card = {row.student_id for block in card.lessons for row in block.rows}
    there = [s for s in students(conn, teacher_id) if s.id in on_card]
    missing = [n for n in left if names.match(n, there).kind not in ("exact", "ambiguous")]
    if not missing:
        return card
    new = [f"Əvvəlki cümlədə {name} adı var idi, bu kartda yoxdur." for name in missing]
    card = card.model_copy(update={"warnings": [*card.warnings, *new]})
    with proposals.transaction(conn):
        conn.execute(
            "update proposals set card = ? where id = ?",
            (card.model_dump_json(), card.proposal_id),
        )
    return card


def replaced(cards: dict[str, LastCard], event: CardEvent) -> str:
    """One sentence when the new card took the place of an unsaved one about something else."""
    last = cards.get(event.kind)
    if last is None or last.state != "open":
        return ""
    before, after = _subject(last.card), _subject(event.card)
    if not before - after:
        return ""
    return f"{', '.join(sorted(before - after))} üçün əvvəlki kart yadda saxlanmadı."


def _subject(card: proposals.Card) -> set[str]:
    if isinstance(card, AttendanceCard):
        return {block.class_name for block in card.lessons}
    if isinstance(card, ScoresCard):
        return {f"{card.class_name}, {card.assessment}"}
    return set()


def answer(
    conn: sqlite3.Connection, ctx: Context, pending: dict[str, Any], choices: dict[str, str]
) -> ToolResult:
    """Go on with a request after the teacher's choice. No model is asked."""
    if pending["kind"] == _SCORES_OF:
        chosen = [s for s in students(conn, ctx.teacher_id) if str(s.id) == choices[_SCORES_OF]]
        if not chosen:
            return _refusal("Onda şagirdin adını yazın.")
        ctx = replace(ctx, utterance=pending["utterance"], last_pupils=chosen)
        return run(conn, ctx, "get_scores", json.dumps({**pending["args"], "pupil": "o"}))
    if pending["kind"] == _WHO:
        if choices[_WHO] == _NOBODY.value:
            return _refusal("Onda şagirdin adını yazın.")
        chosen = [s for s in students(conn, ctx.teacher_id) if str(s.id) == choices[_WHO]]
        ctx = replace(ctx, utterance=pending["utterance"], last_pupils=chosen)
        return run(conn, ctx, "propose_attendance", json.dumps(pending["args"]))
    if pending["kind"] == _ASSESSMENT:
        if choices[_ASSESSMENT] == _NOBODY.value:
            return _refusal("Onda ballar köçürülmədi. Sinfi və qiymətləndirməni yazın.")
        class_name, title = choices[_ASSESSMENT].split("|")
        # The card shows what was chosen.
        ctx = replace(ctx, utterance=f"{pending['utterance']} ({class_name}, {title})")
        chosen_args = {**pending["args"], "class_name": class_name, "assessment": title}
        return run(conn, ctx, "propose_scores", json.dumps(chosen_args))
    try:
        outcome = attendance.answer(
            conn, ctx.teacher_id, pending["resume"], choices, ctx.conversation_id, ctx.run_id
        )
    except (portal.NotAllowed, portal.NotFound) as refused:
        return _refusal(str(refused))
    return _outcome("attendance", outcome)

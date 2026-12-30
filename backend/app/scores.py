"""Scores: from a teacher's file or form to a card, and from an approved card to saved rows.

A name that is not exactly a pupil's is only ever a suggestion, an empty cell is no score
and never 0, and an existing score is replaced only by the teacher's choice. No undo.
"""

import re
import sqlite3
from collections import Counter
from typing import Any

from pydantic import BaseModel, ValidationError

from app import names, portal, proposals, sheets
from app.contracts import Option, RowDecision, ScoreRow, ScoresCard, ScoresEdits
from app.db import Student
from app.proposals import Applied, InvalidEdits, Outcome, Ready, Refused

_MAX_NAME = 100
_MAX_NOTE = 300
_MAX_RAW = 100
_MANUAL = "Əl ilə daxil edilib"
_RANGE = "Bal 0 ilə 100 arasında olmalıdır."
_APOSTROPHES = str.maketrans("", "", "'’‘ʼ")
_UNREADABLE = ("out_of_range", "formula")  # the file holds something, but no usable score


class ManualScore(BaseModel):
    student_id: int
    score: float | None
    note: str | None = None


def _students(conn: sqlite3.Connection, teacher_id: int, class_name: str) -> list[Student]:
    class_id = portal.class_for(conn, teacher_id, class_name)["id"]
    found = conn.execute(
        "select id, first_name, last_name from students where class_id = ? order by id",
        (class_id,),
    )
    return [Student(r["id"], class_name, r["first_name"], r["last_name"]) for r in found]


def _full_name(student: Student) -> str:
    return f"{student.first_name} {student.last_name}"


def _saved(
    conn: sqlite3.Connection, assessment_id: int, student_id: int
) -> tuple[float | None, str | None]:
    row = conn.execute(
        "select score, note from scores where assessment_id = ? and student_id = ?",
        (assessment_id, student_id),
    ).fetchone()
    return (row["score"], row["note"]) if row else (None, None)


# --- Reading the file against the class ----------------------------------------------------


def _key(name: str) -> str:
    return " ".join(re.findall(r"\w+", names.normalize(name.translate(_APOSTROPHES))))


def _exact(name: str, students: list[Student]) -> list[Student]:
    """Pupils whose whole name this is, in either order. No endings and no near misses."""
    key = _key(name)
    return [
        s
        for s in students
        if key in (_key(f"{s.first_name} {s.last_name}"), _key(f"{s.last_name} {s.first_name}"))
    ]


def _class_dative(class_name: str) -> str:
    """`7B` becomes `7B-yə`: the ending follows how the class letter is said."""
    return f"{class_name}-{'ya' if class_name[-1].upper() in 'AIOU' else 'yə'}"


def _option(conn: sqlite3.Connection, assessment_id: int, student: Student, note: str) -> Option:
    """A pupil to choose, with what choosing them would replace."""
    old, old_note = _saved(conn, assessment_id, student.id)
    shown = [] if old is None else [f"hazırkı bal: {old:g}"]
    if note and old_note and note != old_note:
        shown.append(f"«{old_note}» qeydi əvəz olunacaq")
    label = _full_name(student)
    if shown:
        label += f" ({', '.join(shown)})"
    return Option(value=str(student.id), label=label)


def _score_rows(
    conn: sqlite3.Connection,
    assessment_id: int,
    students: list[Student],
    raw: list[sheets.RawRow],
) -> tuple[list[ScoreRow], set[int]]:
    """The card's rows, and every pupil that some row is or may be about."""
    exact = [_exact(r.name, students) for r in raw]
    # Each row's pupils: the one it names, or else those it may mean.
    meant = [
        found if len(found) == 1 else found or names.match(line.name, students).students
        for line, found in zip(raw, exact, strict=True)
    ]
    # A row with a single suggestion counts too: accepting it would clash.
    times = Counter(close[0].id for close in meant if len(close) == 1)
    rows: list[ScoreRow] = []
    covered: set[int] = set()
    for line, found, may_be in zip(raw, exact, meant, strict=True):
        pupil = found[0] if len(found) == 1 else None
        close = [] if pupil else may_be
        covered |= {s.id for s in may_be}
        likely = may_be[0] if len(may_be) == 1 else None
        old, old_note = _saved(conn, assessment_id, likely.id) if likely else (None, None)
        note = line.note[:_MAX_NOTE]
        replaces = (line.score is not None and old is not None and line.score != old) or bool(
            note and old_note and note != old_note
        )
        # One problem per row. An unusable value goes before a clash, which must not hide it.
        problem: str | None
        if not pupil and not close:
            problem = "formula" if line.problem == "formula" else "unknown"
        elif line.problem:
            problem = line.problem
        elif likely and times[likely.id] > 1:
            problem = "duplicate"
        elif not pupil:
            problem = "misspelled"
        else:
            problem = "overwrite" if replaces else None
        rows.append(
            ScoreRow(
                row_id=str(line.row),
                file_name=line.name[:_MAX_NAME],
                raw_score=line.raw_score[:_MAX_RAW],
                student_id=pupil.id if pupil else None,
                name=_full_name(pupil) if pupil else line.name[:_MAX_NAME],
                score=line.score,
                old=old,
                note=note,
                old_note=old_note,
                problem=problem,
                suggestions=[_option(conn, assessment_id, s, note) for s in close],
            )
        )
    return rows, covered


# --- Proposing -------------------------------------------------------------------------------


def sheets_note(table: sheets.Table) -> str | None:
    """What the teacher must be told when the file has filled sheets that were not read."""
    if not table.other_sheets:
        return None
    others = ", ".join(table.other_sheets)
    return f"Faylın yalnız «{table.sheet}» vərəqi oxundu. Oxunmayan vərəqlər: {others}."


def _store(
    conn: sqlite3.Connection,
    teacher_id: int,
    card: ScoresCard,
    payload: dict[str, Any],
    conversation_id: str | None,
    run_id: int | None,
) -> Ready:
    proposal_id = proposals.create(
        conn, teacher_id, conversation_id, "scores", payload, card, card.utterance, run_id
    )
    return Ready(card.model_copy(update={"proposal_id": proposal_id}))


def propose(
    conn: sqlite3.Connection,
    teacher_id: int,
    class_name: str,
    assessment: str,
    table: sheets.Table,
    columns: sheets.ColumnMap,
    utterance: str,
    *,
    conversation_id: str | None = None,
    run_id: int | None = None,
) -> Outcome:
    """A card for the file's scores, or why there is none.

    Raises `sheets.ColumnError` when `columns` do not fit the sheet: that text is for the model.
    """
    with proposals.transaction(conn):
        found_class = portal.class_for(conn, teacher_id, class_name)
        class_name = found_class["name"]
        assessments = conn.execute(
            "select id, title from assessments where class_id = ? order by date, id",
            (found_class["id"],),
        ).fetchall()
        wanted = assessment.strip().casefold()
        target = next((a for a in assessments if a["title"].casefold() == wanted), None)
        if target is None:
            titles = ", ".join(a["title"] for a in assessments)
            return Refused(
                "no_assessment",
                f"{class_name} sinfində belə qiymətləndirmə yoxdur. Mövcud olanlar: {titles}.",
            )
        raw = sheets.extract(table, columns)
        students = _students(conn, teacher_id, class_name)
        named = [r.name for r in raw if r.name]
        if not named:
            return Refused(
                "no_names", "Faylda adlar oxunmadı. Faylı Excel-də açıb yenidən yadda saxlayın."
            )
        if sum(len(_exact(n, students)) == 1 for n in named) * 2 < len(named):
            return Refused("wrong_class", f"Bu fayl {_class_dative(class_name)} oxşamır.")
        rows, covered = _score_rows(conn, target["id"], students, raw)
        warnings = [w for w in [sheets_note(table)] if w]
        long_notes = {str(r.row) for r in raw if len(r.note) > _MAX_NOTE}
        warnings += [
            f"{r.name}: qeyd uzun olduğu üçün {_MAX_NOTE} simvola qısaldıldı."
            for r in rows
            if r.row_id in long_notes
        ]
        card = ScoresCard(
            proposal_id=0,
            class_name=class_name,
            assessment=target["title"],
            utterance=utterance,
            warnings=warnings,
            rows=rows,
            missing=[_full_name(s) for s in students if s.id not in covered],
        )
        payload = {"class_name": class_name, "assessment_id": target["id"], "manual": False}
        return _store(conn, teacher_id, card, payload, conversation_id, run_id)


def propose_manual(
    conn: sqlite3.Connection,
    teacher_id: int,
    class_name: str,
    assessment_id: int,
    entries: list[ManualScore],
) -> Ready | Refused:
    """The scores form. What it sends is what is saved, an empty score included."""
    with proposals.transaction(conn):
        found_class = portal.class_for(conn, teacher_id, class_name)
        class_name = found_class["name"]
        target = conn.execute(
            "select id, title from assessments where id = ? and class_id = ?",
            (assessment_id, found_class["id"]),
        ).fetchone()
        if target is None:
            raise portal.NotAllowed("Qiymətləndirmə tapılmadı.")
        students = {s.id: s for s in _students(conn, teacher_id, class_name)}
        ids = [e.student_id for e in entries]
        if not set(ids) <= set(students):
            raise portal.NotAllowed("Bu şagird həmin sinifdə deyil.")
        if not entries:
            return Refused("nothing_to_do", "Yadda saxlanılacaq bal yoxdur.")
        if len(set(ids)) != len(ids):
            return Refused("duplicate", "Eyni şagird iki dəfə göndərilib.")
        if any(e.score is not None and not 0 <= e.score <= 100 for e in entries):
            return Refused("out_of_range", _RANGE)
        if any(e.note and len(e.note) > _MAX_NOTE for e in entries):
            return Refused("note_too_long", f"Qeyd ən çox {_MAX_NOTE} simvol ola bilər.")
        card = ScoresCard(
            proposal_id=0,
            class_name=class_name,
            assessment=target["title"],
            utterance=_MANUAL,
            warnings=[],
            rows=[
                ScoreRow(
                    row_id=str(e.student_id),
                    file_name="",
                    raw_score="",
                    student_id=e.student_id,
                    name=_full_name(students[e.student_id]),
                    score=e.score,
                    old=_saved(conn, target["id"], e.student_id)[0],
                    old_note=_saved(conn, target["id"], e.student_id)[1],
                    note=(e.note or "").strip(),
                    problem=None,
                    suggestions=[],
                )
                for e in entries
            ],
            missing=[],
        )
        payload = {"class_name": class_name, "assessment_id": target["id"], "manual": True}
        return _store(conn, teacher_id, card, payload, None, None)


# --- Saving ----------------------------------------------------------------------------------


def _snapshot(conn: sqlite3.Connection, teacher_id: int, payload: Any) -> Any:
    """The class list, the assessment and its saved rows that the card was built from."""
    pupils = _students(conn, teacher_id, payload["class_name"])
    title = conn.execute(
        "select title from assessments where id = ?", (payload["assessment_id"],)
    ).fetchone()
    return {
        "title": title["title"] if title else None,
        "pupils": [[s.id, s.first_name, s.last_name] for s in pupils],
        "saved": [[s.id, *_saved(conn, payload["assessment_id"], s.id)] for s in pupils],
    }


def _decisions(card: ScoresCard, edits: Any) -> dict[str, RowDecision]:
    if edits is None:
        return {}
    try:
        checked = ScoresEdits.model_validate(edits)
    except ValidationError as error:
        wrong = {e["type"] for e in error.errors() if e["loc"][-1] == "score"}
        if "missing" in wrong:
            raise InvalidEdits("Sətrin qərarında bal sahəsi göndərilməyib.") from error
        raise InvalidEdits(_RANGE if wrong else None) from error
    found = {d.row_id: d for d in checked.decisions}
    if len(found) != len(checked.decisions) or not set(found) <= {r.row_id for r in card.rows}:
        raise InvalidEdits
    return found


def _chosen(row: ScoreRow, decision: RowDecision | None) -> tuple[int, float | None] | None:
    """The pupil and score to save for this row, or None to leave it out."""
    if decision is None:
        if row.problem or row.student_id is None:
            raise InvalidEdits("Əvvəlcə bütün problemli sətirləri həll edin.")
        return row.student_id, row.score
    if decision.action == "skip":
        return None
    student_id = decision.student_id or row.student_id
    allowed = {row.student_id} if row.student_id else {int(o.value) for o in row.suggestions}
    if student_id is None or student_id not in allowed:
        raise InvalidEdits(f"«{row.file_name}» sətri üçün şagirdi seçin və ya sətri buraxın.")
    needs_score = row.score is not None or row.problem in _UNREADABLE
    if decision.score is None and needs_score:
        raise InvalidEdits(f"«{row.file_name}» sətri üçün balı yazın və ya sətri buraxın.")
    return student_id, decision.score


def _apply(
    conn: sqlite3.Connection, teacher_id: int, payload: Any, card_data: Any, edits: Any
) -> Applied:
    card = ScoresCard.model_validate(card_data)
    decisions = _decisions(card, edits)
    chosen = []
    for row in card.rows:
        if picked := _chosen(row, decisions.get(row.row_id)):
            chosen.append((*picked, row.note or None))
    if not chosen:
        raise InvalidEdits("Yadda saxlanılacaq bal yoxdur.")
    if len({student_id for student_id, _, _ in chosen}) != len(chosen):
        raise InvalidEdits("Eyni şagird üçün iki sətir seçilib. Birini buraxın.")

    assessment_id = payload["assessment_id"]
    before, after = [], []
    for student_id, score, note in chosen:
        old_score, old_note = _saved(conn, assessment_id, student_id)
        if not payload["manual"]:  # an empty cell of a file erases nothing
            score = old_score if score is None else score
            note = note or old_note
        if (score, note) == (old_score, old_note):
            continue
        key = {"assessment_id": assessment_id, "student_id": student_id}
        before.append({**key, "score": old_score, "note": old_note})
        after.append({**key, "score": score, "note": note})
        conn.execute(
            "insert into scores (assessment_id, student_id, score, note)"
            " values (:assessment_id, :student_id, :score, :note)"
            " on conflict do update set score = excluded.score, note = excluded.note",
            after[-1],
        )
    message = f"{card.class_name}, {card.assessment}: {len(after)} şagirdin balı yadda saxlanıldı."
    if not after:
        message = "Dəyişiklik yoxdur."
    return Applied(before, after, message)


proposals.register("scores", _snapshot, _apply)

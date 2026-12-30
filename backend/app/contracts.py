"""Shapes shared with the browser. TypeScript types are generated from them."""

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Status = Literal["present", "absent", "late", "excused"]
Kind = Literal["attendance", "substitution", "scores"]
ProposalStatus = Literal["open", "superseded", "cancelled", "expired", "confirmed", "undone"]


class Option(BaseModel):
    value: str
    label: str


class Question(BaseModel):
    id: str
    text: str
    options: list[Option]


class AttendanceRow(BaseModel):
    row_id: str
    student_id: int
    name: str
    old: Status | None
    new: Status
    old_note: str | None = None
    note: str | None = None  # what approval will save


class LessonBlock(BaseModel):
    lesson_id: int
    class_name: str
    period: int
    rows: list[AttendanceRow]
    present_count: int
    started: bool
    selected: bool


class AttendanceCard(BaseModel):
    proposal_id: int
    date: dt.date
    weekday: str
    utterance: str
    warnings: list[str]
    lessons: list[LessonBlock]


class _Edit(BaseModel):
    """What the browser sends back: nothing beyond the listed fields."""

    model_config = ConfigDict(extra="forbid")


class AttendanceEdits(_Edit):
    selected_lessons: list[int]
    statuses: dict[str, Status]  # by row_id


class SubstitutionRow(BaseModel):
    row_id: str
    lesson_id: int
    class_name: str
    period: int
    exists: bool
    selected: bool


class SubstitutionCard(BaseModel):
    proposal_id: int
    date: dt.date
    weekday: str
    utterance: str
    reason: str | None
    rows: list[SubstitutionRow]


class SubstitutionEdits(_Edit):
    selected: list[str]  # row_ids
    reason: str


class ScoreRow(BaseModel):
    row_id: str
    file_name: str
    raw_score: str  # the file's cell as text
    student_id: int | None
    name: str
    score: float | None
    old: float | None
    note: str
    old_note: str | None
    problem: (
        Literal["misspelled", "unknown", "out_of_range", "duplicate", "formula", "overwrite"] | None
    )
    suggestions: list[Option]


class ScoresCard(BaseModel):
    proposal_id: int
    class_name: str
    assessment: str
    utterance: str
    warnings: list[str]
    rows: list[ScoreRow]
    missing: list[str]


class RowDecision(_Edit):
    row_id: str
    action: Literal["accept", "skip"]
    student_id: int | None
    score: float | None = Field(ge=0, le=100, allow_inf_nan=False)


class ScoresEdits(_Edit):
    decisions: list[RowDecision]


class _Event(BaseModel):
    # "type" has a default, yet must be required in OpenAPI, or TypeScript cannot narrow the union.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class StepEvent(_Event):
    type: Literal["step"] = "step"
    label: str


class TextEvent(_Event):
    type: Literal["text"] = "text"
    text: str


class AnswerEvent(_Event):
    type: Literal["answer"] = "answer"
    text: str
    columns: list[str]
    rows: list[list[str | int | float | None]]
    source: str


class ChoiceEvent(_Event):
    type: Literal["choice"] = "choice"
    questions: list[Question]


_CARDS: dict[str, type[BaseModel]] = {
    "attendance": AttendanceCard,
    "substitution": SubstitutionCard,
    "scores": ScoresCard,
}


class CardEvent(_Event):
    type: Literal["card"] = "card"
    kind: Kind
    card: AttendanceCard | SubstitutionCard | ScoresCard

    @model_validator(mode="after")
    def kind_matches_card(self) -> "CardEvent":
        if not isinstance(self.card, _CARDS[self.kind]):
            raise ValueError(f"a {self.kind} card was expected")
        return self


class GuideEvent(_Event):
    type: Literal["guide"] = "guide"
    article: str  # id of a help article


class ErrorEvent(_Event):
    type: Literal["error"] = "error"
    code: str
    message: str


class DoneEvent(_Event):
    type: Literal["done"] = "done"
    run_id: int


Event = Annotated[
    StepEvent
    | TextEvent
    | AnswerEvent
    | ChoiceEvent
    | CardEvent
    | GuideEvent
    | ErrorEvent
    | DoneEvent,
    Field(discriminator="type"),
]


class Contracts(BaseModel):
    """Lists the contracts in the OpenAPI schema. Every field is always empty."""

    event: Event | None = None
    proposal_status: ProposalStatus | None = None
    attendance_edits: AttendanceEdits | None = None
    substitution_edits: SubstitutionEdits | None = None
    scores_edits: ScoresEdits | None = None

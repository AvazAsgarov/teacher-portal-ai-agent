from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from app import contracts as c
from app.main import app

option = c.Option(value="3", label="Aysu Kərimli")
question = c.Question(id="q1", text="Hansı Aysu?", options=[option])
attendance_card = c.AttendanceCard(
    proposal_id=1,
    date=date(2027, 2, 2),
    weekday="çərşənbə axşamı",
    utterance="Aysu yoxdur",
    warnings=["Cümlədə Leyla adı var, kartda yoxdur."],
    lessons=[
        c.LessonBlock(
            lesson_id=3,
            class_name="7A",
            period=3,
            rows=[
                c.AttendanceRow(
                    row_id="3:1", student_id=1, name="Aysu Kərimli", old=None, new="absent"
                )
            ],
            present_count=14,
            started=True,
            selected=True,
        )
    ],
)
substitution_card = c.SubstitutionCard(
    proposal_id=2,
    date=date(2027, 2, 9),
    weekday="çərşənbə axşamı",
    utterance="Təlimdəyəm",
    reason=None,
    rows=[
        c.SubstitutionRow(
            row_id="1", lesson_id=1, class_name="7B", period=1, exists=False, selected=True
        )
    ],
)
scores_card = c.ScoresCard(
    proposal_id=3,
    class_name="7B",
    assessment="KSQ-2",
    utterance="Balları köçür",
    warnings=[],
    rows=[
        c.ScoreRow(
            row_id="r1",
            file_name="Nihat",
            raw_score="105",
            student_id=None,
            name="Nihat",
            score=105,
            old=None,
            note="",
            old_note=None,
            problem="misspelled",
            suggestions=[option],
        )
    ],
    missing=["Leyla Qasımova"],
)
events = [
    c.StepEvent(label="Cədvələ baxılır"),
    c.TextEvent(text="Salam"),
    c.AnswerEvent(text="4 dərs", columns=["Sinif", "Saat"], rows=[["7B", 1]], source="Cədvəl"),
    c.ChoiceEvent(questions=[question]),
    c.CardEvent(kind="attendance", card=attendance_card),
    c.CardEvent(kind="substitution", card=substitution_card),
    c.CardEvent(kind="scores", card=scores_card),
    c.GuideEvent(article="attendance"),
    c.ErrorEvent(code="timeout", message="Cavab gecikdi."),
    c.DoneEvent(run_id=7),
]
models = [
    option,
    question,
    attendance_card,
    attendance_card.lessons[0],
    attendance_card.lessons[0].rows[0],
    c.AttendanceEdits(selected_lessons=[3], statuses={"3:1": "late"}),
    substitution_card,
    substitution_card.rows[0],
    c.SubstitutionEdits(selected=["1"], reason="Təlim"),
    scores_card,
    scores_card.rows[0],
    c.RowDecision(row_id="r1", action="accept", student_id=16, score=None),
    c.ScoresEdits(decisions=[c.RowDecision(row_id="r1", action="skip", student_id=None, score=0)]),
    *events,
]


@pytest.mark.parametrize("model", models, ids=lambda m: type(m).__name__)
def test_json_round_trip(model):
    assert type(model).model_validate_json(model.model_dump_json()) == model


@pytest.mark.parametrize("event", events, ids=lambda e: e.type)
def test_event_union_is_told_apart_by_type(event):
    adapter = TypeAdapter(c.Event)
    parsed = adapter.validate_json(adapter.dump_json(event))
    assert type(parsed) is type(event) and parsed == event


def test_event_types():
    assert {e.type for e in events} == {
        "step", "text", "answer", "choice", "card", "guide", "error", "done"
    }  # fmt: skip


def test_card_kind_must_match_the_card():
    with pytest.raises(ValidationError):
        c.CardEvent(kind="scores", card=attendance_card)


def test_unknown_status_is_rejected():
    with pytest.raises(ValidationError):
        c.AttendanceEdits(selected_lessons=[], statuses={"3:1": "sick"})


def test_contracts_appear_in_openapi():
    client = TestClient(app)
    assert client.get("/api/contracts").status_code == 200
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for model in models:
        assert type(model).__name__ in schemas


@pytest.mark.parametrize("name", sorted({type(e).__name__ for e in events}))
def test_event_type_is_required_in_openapi(name):
    schemas = TestClient(app).get("/openapi.json").json()["components"]["schemas"]
    assert "type" in schemas[name]["required"]


@pytest.mark.parametrize("score", [-1, 100.5, float("nan"), float("inf")])
def test_decided_score_must_be_within_0_100(score):
    with pytest.raises(ValidationError):
        c.RowDecision(row_id="r1", action="accept", student_id=1, score=score)


@pytest.mark.parametrize(
    "model",
    [m for m in models if type(m).__name__.endswith(("Edits", "Decision"))],
    ids=lambda m: type(m).__name__,
)
def test_edits_reject_unknown_fields(model):
    with pytest.raises(ValidationError):
        type(model).model_validate({**model.model_dump(), "teacher_id": 2})

"""Natural sentences that once lost or changed a part of the request."""

import asyncio
import json

import pytest
from conftest import T
from test_agent import (
    ATTENDANCE,
    ATTENDANCE_CALL,
    KSQ2,
    TIMETABLE,
    VALID,
    attendance,
    call,
    only,
    pupils,
    replies,
    sample_file,
    statuses,
    substitution,
    talk,  # noqa: F401  the fixture
    texts,
)

from app import files, names, proposals
from app.agent import conversation, llm, loop, tools
from app.agent.llm import LLMUnavailable, Reply, ToolCall

BOTH_7B = {(p, n): "absent" for p in (1, 2) for n in ("Nihad Süleymanov", "Leyla Qasımova")}


def on(class_name, periods, status, *who):
    return {**pupils(class_name, status, *who), "periods": periods}


def warnings(event) -> str:
    return " ".join(event.card.warnings)


# --- 1. A typed answer keeps the rest of the request -------------------------------------------


@pytest.mark.parametrize(
    ("said", "pupil", "third", "fourth"),
    [
        ("Aysu Kərimli yoxdur", "Aysu Kərimli", "absent", "absent"),
        ("Aysu Vəliyeva gecikib", "Aysu Vəliyeva", "late", "present"),
        ("Vəliyeva yoxdur", "Aysu Vəliyeva", "absent", "absent"),
        ("Vəliyeva gəlməyib.", "Aysu Vəliyeva", "absent", "absent"),
        ("Aysu Kərimli xəstədir", "Aysu Kərimli", "excused", "excused"),
        ("Kərimli olan yoxdur, Vəliyeva buradadır", "Aysu Kərimli", "absent", "absent"),
    ],
)
def test_a_typed_answer_keeps_the_other_pupils(talk, said, pupil, third, fourth):  # noqa: F811
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    card = only(talk.say(said), "card")
    assert talk.client.asked == []
    assert statuses(card) == BOTH_7B | {(3, pupil): third, (4, pupil): fourth}
    assert card.card.warnings == []


@pytest.mark.parametrize(
    "said", ["Kərimli yox, Vəliyeva", "Aysu gecikib", "Kərimli yoxdur, Vəliyeva da yoxdur"]
)
def test_an_answer_that_fits_no_single_option_is_not_guessed(talk, said):  # noqa: F811
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    talk.say(said, Reply(text="Hansı Aysu?"))
    assert len(talk.client.asked) == 1


def test_a_card_that_replaces_a_question_names_whom_it_lacks(conn, talk):  # noqa: F811
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    card = only(
        talk.say("7B-də Leyla gecikib", replies(attendance(pupils("7B", "late", "Leyla")))), "card"
    )
    assert "Nihad" in warnings(card) and "Aysu" in warnings(card)
    assert "Leyla" not in warnings(card)
    kept = conn.execute(
        "select card from proposals where id = ?", (card.card.proposal_id,)
    ).fetchone()
    assert json.loads(kept["card"])["warnings"] == card.card.warnings
    assert proposals.confirm(conn, T, card.card.proposal_id, None)["status"] == "confirmed"


def test_other_questions_do_not_make_it_forget(talk):  # noqa: F811
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    again = replies(attendance(pupils(None, "late", "Aysu")))
    question = only(talk.say("Aysu gecikib", again), "choice").questions[0]
    card = only(talk.choose(**{question.id: question.options[0].value}), "card")
    assert "Nihad" in warnings(card) and "Leyla" in warnings(card)


# --- 2. A status for each lesson ---------------------------------------------------------------


def test_each_lesson_has_its_own_status(talk):  # noqa: F811
    said = "7A-da Tunar üçüncü dərsə gecikdi, dördüncü dərsdə yox idi"
    calls = attendance(on("7A", [3], "late", "Tunar"), on("7A", [4], "absent", "Tunar"))
    card = only(talk.say(said, replies(calls)), "card")
    assert statuses(card) == {(3, "Tunar Məmmədov"): "late", (4, "Tunar Məmmədov"): "absent"}


@pytest.mark.parametrize(
    ("said", "wrong", "right"),
    [
        (
            "Bu gün 7B-də ikinci dərsdə Elvin yox idi, birincidə var idi",
            [pupils("7B", "absent", "Elvin")],
            [on("7B", [2], "absent", "Elvin")],
        ),
        (
            "Bu gün 7B-də ikinci dərsdə Elvin yox idi, birincidə var idi",
            [on("7B", [1, 2], "absent", "Elvin")],
            [on("7B", [2], "absent", "Elvin"), on("7B", [1], "present", "Elvin")],
        ),
        (
            "7B-də Emil 1-ci dərsə gecikib, 2-ci dərsdə yoxdur",
            [on("7B", [1, 2], "late", "Emil")],
            [on("7B", [1], "late", "Emil"), on("7B", [2], "absent", "Emil")],
        ),
    ],
)
def test_lessons_that_the_model_mixed_up(talk, said, wrong, right):  # noqa: F811
    events = talk.say(said, replies(attendance(*wrong)), replies(attendance(*right)))
    assert statuses(only(events, "card"))[2, next(iter(statuses(only(events, "card"))))[1]] == (
        "absent"
    )
    asked = talk.say(said, replies(attendance(*wrong)), replies(attendance(*wrong)))
    assert only(asked, "text").text == tools.WHICH_LESSON


@pytest.mark.parametrize(
    "said",
    [
        "7B-də Emil ikinci dəfə gecikib",
        "7B-də Emil gecikib, birinci dərsə",
        "7B-də birinci dərsə Emil gecikib",
    ],
)
def test_one_lesson_or_none_is_no_trouble(talk, said):  # noqa: F811
    events = talk.say(said, replies(attendance(on("7B", [1], "late", "Emil"))))
    assert only(events, "card")


# --- 3. No part vanishes -----------------------------------------------------------------------

BROKEN = ToolCall("broken", "propose_substitution", '{"date": "sabah"}')
NIHAD = attendance(pupils("7B", "absent", "Nihad"))
TWO = "7B-də Nihad yoxdur, sabah üçün də əvəzetmə hazırla"


def test_the_failed_part_gets_a_second_turn(talk):  # noqa: F811
    # The second answer repeats the card that is already there: only the failed part counts.
    events = talk.say(TWO, replies(NIHAD, BROKEN), replies(NIHAD, substitution("2027-02-03")))
    assert [e.kind for e in events if e.type == "card"] == ["attendance", "substitution"]


@pytest.mark.parametrize(
    "second", [replies(BROKEN), Reply(text="Hazırdır."), Reply(), LLMUnavailable("HTTP 500")]
)
def test_or_the_teacher_is_told_what_is_missing(talk, second):  # noqa: F811
    events = talk.say(TWO, replies(NIHAD, BROKEN), second)
    assert only(events, "card").kind == "attendance"
    assert "hazırlanmadı: əvəzetmə sorğusu" in texts(events)
    assert not [e for e in events if e.type == "error"]
    assert only(talk.say("sabah neçə dərsim var?", replies(TIMETABLE)), "answer")


# --- 4. Scores without a class -----------------------------------------------------------------


def score_call(pupil=None, class_name=None, assessment=None):
    return call(
        "get_scores",
        class_name=class_name,
        assessment=assessment,
        below=None,
        above=None,
        pupil=pupil,
    )


@pytest.mark.parametrize("class_name", [None, "7A"])
@pytest.mark.parametrize(
    ("said", "pupil", "full"),
    [
        ("Nərgizin balı neçədir?", "Nərgiz", "7B, KSQ-1: Nərgiz Əliyeva"),
        ("Leylanın balı neçədir?", "Leyla", "7B, KSQ-1: Leyla Qasımova"),
        ("Tunarın balı neçədir?", "Tunar", "7A, KSQ-1: Tunar Məmmədov"),
    ],
)
def test_a_pupil_is_found_in_every_class(talk, class_name, said, pupil, full):  # noqa: F811
    found = only(talk.say(said, replies(score_call(pupil, class_name))), "answer")
    assert found.text.startswith(full)


def test_two_pupils_are_asked_about(talk):  # noqa: F811
    events = talk.say("Aysunun balı neçədir?", replies(score_call("Aysu")))
    question = only(events, "choice").questions[0]
    assert [o.label for o in question.options][:2] == ["Aysu Kərimli (7A)", "Aysu Vəliyeva (7A)"]
    found = only(talk.choose(**{question.id: question.options[1].value}), "answer")
    assert found.text == "7A, KSQ-1: Aysu Vəliyeva 92 bal alıb."


def test_scores_without_a_class_or_a_pupil(talk):  # noqa: F811
    assert "Hansı sinif" in only(talk.say("balları göstər", replies(score_call())), "text").text


def test_a_foreign_class_is_refused_even_with_a_known_name(talk):  # noqa: F811
    events = talk.say("7C-də Leylanın balı neçədir?", replies(score_call("Leyla", "7C")))
    assert only(events, "text").text == "Bu sinif sizin sinifləriniz arasında deyil."


# --- 5. One score is typed on the card ---------------------------------------------------------


def test_one_score_is_not_a_new_card(conn, talk):  # noqa: F811
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    first = only(talk.say(KSQ2, replies(VALID["propose_scores"]), file_id=file_id), "card")
    events = talk.say("Samirin balı 95 olsun", replies(VALID["propose_scores"]))
    assert "Samir Bağırov" in only(events, "text").text and "kart" in only(events, "text").text
    row = conn.execute(
        "select status from proposals where id = ?", (first.card.proposal_id,)
    ).fetchone()
    assert row["status"] == "open"


# --- 6. Two messages at once -------------------------------------------------------------------


def test_two_messages_at_once_wait_for_each_other(conn):
    talk_id = conversation.create(conn, T)

    class Slow(llm.Fake):
        async def complete(self, messages, tools):
            await asyncio.sleep(0.05)
            return await super().complete(messages, tools)

    async def send(text, *model_replies):
        client = Slow(list(model_replies))
        return [e async for e in loop.run(conn, client, T, talk_id, text)]

    async def both():
        corrected = attendance(pupils("7B", "late", "Leyla"), corrects=True)
        return await asyncio.gather(
            send("7B-də Nihad yoxdur", replies(NIHAD)),
            send("Leyla da gecikib", replies(corrected)),
        )

    _, second = asyncio.run(both())
    assert {n for _, n in statuses(only(second, "card"))} == {"Nihad Süleymanov", "Leyla Qasımova"}
    assert (
        len([m for m in conversation.load(conn, T, talk_id).messages if m["role"] == "user"]) == 2
    )


# --- 7. Claims ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "claim",
    [
        "Qeydə alındı.",
        "Davamiyyəti yazdım.",
        "Statusu dəyişdim.",
        "Ballar daxil edildi.",
        "Sorğu göndərilmişdir.",
        "Təsdiqlənmişdir.",
        "Qeyd etmişəm.",
        "Nihadı yoxdur kimi qeyd etdim.",
        "Ballar bazaya yazıldı.",
        "Status dəyişdirilmişdir.",
        "Yadda saxlanılıb.",
        "Sorğunu göndərmişəm. Başqa nə lazımdır?",
        "Qeydi sildim.",
        "Kart ləğv olundu.",
    ],
)
def test_claims(claim):
    assert loop._checked(claim) == loop._CLAIM_ANSWER


@pytest.mark.parametrize(
    "honest",
    [
        "Kartı təsdiqlədikdən sonra davamiyyət yadda saxlanır.",
        "Düyməni basdıqda sorğu göndəriləcək.",
        "Səhv yazdığınız statusu kartda dəyişə bilərsiniz.",
        "Davamiyyət artıq qeyd edilib?",
        "Hansı şagirdi qeyd etdiniz?",
        "Hələ heç nə yadda saxlanmayıb.",
        "Bal daxil edilmədi, çünki fayl yoxdur.",
        "Yadda saxlanmış davamiyyəti jurnaldan geri qaytarmaq olar.",
        "7B KSQ-1-i daha yaxşı yazıb.",
        "Balları yazmaq üçün Excel faylını əlavə edin.",
    ],
)
def test_no_claims(honest):
    assert loop._checked(honest) == honest


# --- Minor -------------------------------------------------------------------------------------


def test_an_unsaved_card_of_another_class_is_mentioned(talk):  # noqa: F811
    talk.say("7B-də Nihad yoxdur", replies(NIHAD))
    second = talk.say("7A-da Tunar yoxdur", replies(attendance(pupils("7A", "absent", "Tunar"))))
    assert "7B üçün əvvəlki kart yadda saxlanmadı" in only(second, "text").text
    third = talk.say("7A-da Elçin yoxdur", replies(attendance(pupils("7A", "absent", "Elçin"))))
    assert "əvvəlki kart" not in only(third, "text").text


def test_the_stream_ends_with_done_whatever_breaks(talk, monkeypatch):  # noqa: F811
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(loop.trace, "Log", broken)
    events = talk.say("salam")
    assert [e.type for e in events] == ["error", "done"]


def test_names_are_normalised_for_the_claim_check():
    assert names.normalize("Göndərilmişdir") == "gonderilmisdir"

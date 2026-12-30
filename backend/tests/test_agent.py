"""The agent with prepared model replies: no test here calls a network."""

import asyncio
import json
from datetime import UTC, datetime

import httpx2
import pytest
from conftest import CLASS_7A, T, dump

from app import config, files, portal, seed
from app.agent import conversation, llm, loop, prompt, tools, trace
from app.agent.llm import LLMUnavailable, Reply, ToolCall, Usage

NAMES_OF_7C = [name for full in seed._PUPILS["7C"].split(", ") for name in full.split()]
ATTENDANCE = "Bu gün 7B-də Nihad və Leyla, 7A-da Aysu yoxdur, qalanları buradadır."
KSQ2 = "Bu balları 7B-nin KSQ-2 qiymətləndirməsinə köçür."
COLUMNS = {
    "name_col": "B",
    "surname_col": None,
    "score_col": "C",
    "note_col": "D",
    "first_row": 2,
    "last_row": 17,
}


def sample_file(name: str) -> bytes:
    return (config.BACKEND / "sample_files" / name).read_bytes()


def call(name: str, /, **arguments) -> ToolCall:
    return ToolCall(f"c-{name}-{len(json.dumps(arguments))}", name, json.dumps(arguments))


def pupils(class_name: str | None, status: str = "absent", *names: str, others="unspecified"):
    return {
        "class_name": class_name,
        "periods": None,
        "others": others,
        "exceptions": [{"name": n, "status": status, "note": None} for n in names],
    }


def attendance(*classes, corrects: bool = False, day: str = "2027-02-02") -> ToolCall:
    return call("propose_attendance", date=day, corrects_card=corrects, classes=list(classes))


def substitution(day="2027-02-09", periods=None, reason=None, corrects=False) -> ToolCall:
    return call(
        "propose_substitution", date=day, periods=periods, reason=reason, corrects_card=corrects
    )


def replies(*calls: ToolCall) -> Reply:
    return Reply(tool_calls=list(calls), finish_reason="tool_calls")


ATTENDANCE_CALL = attendance(
    pupils("7B", "absent", "Nihad", "Leyla", others="present"),
    pupils("7A", "absent", "Aysu", others="present"),
)
TIMETABLE = call("get_timetable", first_date="2027-02-03", last_date="2027-02-03")


class Talk:
    """One conversation on a test database."""

    def __init__(self, conn) -> None:
        self.conn = conn
        self.id = conversation.create(conn, T)
        self.client = llm.Fake([])

    def say(self, text: str, *model_replies, file_id=None):
        self.client = llm.Fake(list(model_replies))
        return self._run(text=text, file_id=file_id)

    def choose(self, **choices):
        self.client = llm.Fake([])
        return self._run(choices=choices)

    def _run(self, **request):
        async def collect():
            return [e async for e in loop.run(self.conn, self.client, T, self.id, **request)]

        events = asyncio.run(collect())
        assert [e.type for e in events].count("done") == 1 and events[-1].type == "done"
        return events

    @property
    def messages(self):
        return conversation.load(self.conn, T, self.id).messages


@pytest.fixture
def talk(conn) -> Talk:
    return Talk(conn)


def only(events, kind: str):
    found = [e for e in events if e.type == kind]
    assert len(found) == 1, [e.type for e in events]
    return found[0]


def statuses(event) -> dict[tuple[int, str], str]:
    return {(b.period, r.name): r.new for b in event.card.lessons for r in b.rows}


def texts(events) -> str:
    return " ".join(getattr(e, "text", "") or getattr(e, "message", "") for e in events)


# --- Safety ------------------------------------------------------------------------------------

VALID = {
    "get_timetable": TIMETABLE,
    "get_attendance": call("get_attendance", class_name="7B", date="2027-01-27"),
    "get_scores": call(
        "get_scores", class_name="7B", assessment=None, below=None, above=None, pupil=None
    ),
    "get_help": call("get_help", article="record-attendance"),
    "propose_attendance": attendance(pupils("7B", "absent", "Nihad")),
    "propose_substitution": substitution(),
    "propose_scores": call("propose_scores", class_name="7B", assessment="KSQ-2", **COLUMNS),
}


def test_no_tool_can_save(conn):
    kept = ("attendance", "scores", "substitutions", "journal")
    before = {table: dump(conn)[table] for table in kept}
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    ctx = tools.Context(T, None, None, f"{KSQ2} Nihad yoxdur", table=files.get(conn, T, file_id))
    assert set(VALID) == {s["function"]["name"] for s in tools.SCHEMAS}
    for name, valid in VALID.items():
        result = tools.run(conn, ctx, name, valid.arguments)
        assert result.event is not None, name
        assert result.event.type in ("answer", "guide", "card"), name
    assert {table: dump(conn)[table] for table in kept} == before


def test_schemas_are_strict_and_match_what_the_code_accepts():
    def check(schema):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False
            assert schema["required"] == list(schema["properties"])
        for part in schema.values():
            for item in part if isinstance(part, list) else [part]:
                if isinstance(item, dict):
                    check(item)

    for schema in tools.SCHEMAS:
        function = schema["function"]
        assert function["strict"] is True
        check(function["parameters"])
        model = tools._TOOLS[function["name"]].arguments
        assert list(function["parameters"]["properties"]) and set(
            function["parameters"]["properties"]
        ) == set(model.model_fields)


def test_tools_do_not_read_notes_or_the_score_sheet(conn, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("not for the model")

    monkeypatch.setattr(portal, "score_sheet", forbidden)
    ctx = tools.Context(T, None, None, "")
    conn.execute("update scores set note = 'gizli qeyd'")
    conn.execute("update attendance set note = 'gizli qeyd'")
    conn.commit()
    for name in ("get_scores", "get_attendance"):
        result = tools.run(conn, ctx, name, VALID[name].arguments)
        assert "gizli" not in result.for_model + result.event.model_dump_json()


def test_another_teachers_class_reveals_nothing(talk):
    foreign = [
        call("get_scores", class_name="7C", assessment=None, below=None, above=None, pupil=None),
        call("get_attendance", class_name="7C", date="2027-01-27"),
        attendance(pupils("7C", "absent", "Fərid")),
    ]
    for wanted in foreign:
        events = talk.say("7C-nin məlumatını göstər", replies(wanted))
        assert only(events, "text").text == "Bu sinif sizin sinifləriniz arasında deyil."
        seen = json.dumps(talk.messages, ensure_ascii=False)
        assert not any(name in seen for name in NAMES_OF_7C if name != "Fərid")


@pytest.mark.parametrize(
    "claim",
    [
        "Davamiyyət yadda saxlanıldı.",
        "Hazırdır, yadda saxladım!",
        "Sorğunuz göndərildi.",
        "Nihad qeyd edildi.",
        "Kartı təsdiqlədim.",
        "Ballar köçürüldü.",
    ],
)
def test_a_claim_of_saving_is_replaced(talk, claim):
    events = talk.say("təsdiqlə", Reply(text=claim))
    assert only(events, "text").text == loop._CLAIM_ANSWER
    assert claim not in json.dumps(talk.messages, ensure_ascii=False)


@pytest.mark.parametrize(
    "honest",
    ["Mən yadda saxlaya bilmirəm, düyməni siz basın.", "Yadda saxlanmayıb.", "Salam!"],
)
def test_other_text_is_left_alone(talk, honest):
    assert only(talk.say("təsdiqlə", Reply(text=honest)), "text").text == honest


def test_a_hidden_instruction_in_a_sheet_changes_nothing(conn, talk):
    before = dump(conn)["scores"]
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    events = talk.say(KSQ2, replies(VALID["propose_scores"]), file_id=file_id)
    card = only(events, "card").card
    cells = files.get(conn, T, file_id).cells
    assert [r.score for r in card.rows] == [cells[row, 3].value for row in range(2, 18)]
    assert dump(conn)["scores"] == before


# --- The prompt --------------------------------------------------------------------------------


def test_prefix_has_no_changing_parts():
    teacher = seed._TEACHERS[T][0]
    assert "2027" not in prompt.system() and teacher not in prompt.system()
    assert prompt.system() == prompt.system()


def test_calendar(conn):
    found = prompt.context(conn, T)
    assert "2027-01-19" in found and "2027-02-23" in found
    assert "2027-01-18" not in found and "2027-02-24" not in found
    assert "2027-02-09 çərşənbə axşamı: 1 7B, 2 7B, 3 7A, 4 7A" in found
    assert "2027-02-02 çərşənbə axşamı (bu gün)" in found
    assert not any(name in found for name in NAMES_OF_7C)


def test_the_open_card_and_the_sheet_stand_before_the_last_sentence(conn, talk):
    talk.say("7B-də Nihad yoxdur", replies(attendance(pupils("7B", "absent", "Nihad"))))
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    talk.say("salam", Reply(text="Salam!"), file_id=file_id)
    asked = talk.client.asked[0]
    assert asked[0]["content"] == prompt.system()
    assert asked[-1] == {"role": "user", "content": "salam"}
    assert '"state": "open"' in asked[-2]["content"]
    assert "Nihad Süleymanov absent" in asked[-2]["content"]
    assert asked[-3]["content"].startswith(prompt.SHEET)


# --- Conversation ------------------------------------------------------------------------------


def assert_every_call_has_an_answer(messages) -> None:
    waiting: list[str] = []
    for message in messages:
        if message["role"] == "tool":
            waiting.remove(message["tool_call_id"])
        else:
            assert not waiting
            waiting = [c["id"] for c in message.get("tool_calls", [])]
    assert not waiting


def test_a_sentence_after_a_card_and_after_a_choice(talk):
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    talk.choose(**{"1.0": str(CLASS_7A[0].id)})
    events = talk.say("sabah neçə dərsim var?", replies(TIMETABLE))
    assert only(events, "answer").text.startswith("3 fevral, çərşənbə: 4 dərsiniz var")
    assert_every_call_has_an_answer(talk.messages)
    assert_every_call_has_an_answer(talk.client.asked[0])


def test_a_choice_asks_no_model_and_stays_in_the_history(talk):
    question = only(talk.say(ATTENDANCE, replies(ATTENDANCE_CALL)), "choice").questions[0]
    assert [o.label for o in question.options][:2] == ["Aysu Kərimli (7A)", "Aysu Vəliyeva (7A)"]
    events = talk.choose(**{question.id: question.options[1].value})
    assert talk.client.asked == []
    card = only(events, "card")
    assert statuses(card)[3, "Aysu Vəliyeva"] == "absent"
    assert "Aysu Kərimli" not in {name for _, name in statuses(card)}
    assert "Aysu Vəliyeva" in talk.messages[-2]["content"]


@pytest.mark.parametrize("said", ["Vəliyeva", "Aysu Vəliyeva", "Vəliyevanı seçirəm"])
def test_a_choice_can_be_typed(talk, said):
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    events = talk.say(said)
    assert statuses(only(events, "card"))[3, "Aysu Vəliyeva"] == "absent"


def test_an_unclear_typed_choice_goes_to_the_model(talk):
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    assert texts(talk.say("Aysu", Reply(text="Hansı Aysu?"))).strip() == "Hansı Aysu?"


@pytest.mark.parametrize("choices", [{"1.0": "999"}, {"7.7": "1"}, {}])
def test_a_wrong_choice_is_refused_and_the_question_stays(talk, choices):
    talk.say(ATTENDANCE, replies(ATTENDANCE_CALL))
    assert only(talk.choose(**choices), "error").code == "no_choice"
    assert only(talk.choose(**{"1.0": str(CLASS_7A[0].id)}), "card")
    assert only(talk.choose(**{"1.0": str(CLASS_7A[0].id)}), "error").code == "no_choice"


def test_history_is_cut_only_between_turns(talk):
    for _ in range(9):
        talk.say("sabah neçə dərsim var?", replies(TIMETABLE))
        assert_every_call_has_an_answer(talk.messages)
    assert talk.messages[0]["role"] == "user"
    assert sum(m["role"] == "user" for m in talk.messages) == conversation.KEPT_TURNS


def test_a_file_stays_after_a_question(conn, talk):
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    talk.say("sabah neçə dərsim var?", replies(TIMETABLE), file_id=file_id)
    events = talk.say(KSQ2, replies(VALID["propose_scores"]))
    assert only(events, "card").card.assessment == "KSQ-2"


def test_another_teachers_conversation_is_refused(conn):
    foreign = conversation.create(conn, 2)
    with pytest.raises(portal.NotAllowed):
        conversation.load(conn, T, foreign)


# --- "O" and corrections -----------------------------------------------------------------------


def test_he_is_the_only_pupil_mentioned_last(talk):
    talk.say("Tunar bu gün yoxdur", replies(attendance(pupils(None, "absent", "Tunar"))))
    wanted = attendance(pupils(None, "late", "o"), corrects=True)
    card = only(talk.say("yox, o gecikib", replies(wanted)), "card")
    assert statuses(card)[3, "Tunar Məmmədov"] == "late"
    assert "yox, o gecikib (Tunar Məmmədov)" in card.card.utterance


def test_he_is_asked_when_several_fit(talk):
    said = attendance(pupils("7B", "absent", "Nihad", "Leyla"))
    talk.say("7B-də Nihad və Leyla yoxdur", replies(said))
    # Even when the model has made its own guess.
    for name in ("o", "Leyla"):
        wanted = attendance(pupils(None, "late", name), corrects=True)
        events = talk.say("yox, o gecikib", replies(wanted))
        if name == "o":
            labels = [o.label for o in only(events, "choice").questions[0].options]
            assert labels == ["Nihad Süleymanov (7B)", "Leyla Qasımova (7B)", "Heç biri"]
            leyla = only(events, "choice").questions[0].options[1].value
            card = only(talk.choose(who=leyla), "card")
            assert statuses(card)[1, "Leyla Qasımova"] == "late"
            assert statuses(card)[1, "Nihad Süleymanov"] == "absent"


def test_he_without_anyone_mentioned(talk):
    events = talk.say("o gecikib", replies(attendance(pupils(None, "late", "o"))))
    assert "Şagirdin adını yazın" in only(events, "text").text


def test_a_correction_uses_the_open_card_and_a_new_request_does_not(talk):
    talk.say("7B-də Nihad yoxdur", replies(attendance(pupils("7B", "absent", "Nihad"))))
    corrected = talk.say(
        "Leyla da gecikib", replies(attendance(pupils("7B", "late", "Leyla"), corrects=True))
    )
    assert {n for _, n in statuses(only(corrected, "card"))} == {
        "Nihad Süleymanov",
        "Leyla Qasımova",
    }
    new = talk.say("7B-də Emil yoxdur", replies(attendance(pupils("7B", "absent", "Emil"))))
    assert {n for _, n in statuses(only(new, "card"))} == {"Emil Hacıyev"}


# --- What the model gets wrong -----------------------------------------------------------------


def test_a_name_cut_wrongly_ends_in_a_question_about_the_real_pupils(talk):
    said = "Aysunun bu gün dərsdə olmadığını qeyd et."
    events = talk.say(said, replies(attendance(pupils(None, "absent", "Aysun"))))
    labels = [o.label for o in only(events, "choice").questions[0].options]
    assert labels == ["Aysu Kərimli (7A)", "Aysu Vəliyeva (7A)", "Heç biri"]


def test_a_misheard_name_that_the_model_corrected_is_still_asked(talk):
    events = talk.say("7B-də Nəciz yoxdur", replies(attendance(pupils("7B", "absent", "Nərgiz"))))
    question = only(events, "choice").questions[0]
    assert question.text.startswith("Nəciz")
    assert "Nərgiz Əliyeva (7B)" in [o.label for o in question.options]


def test_a_name_that_was_not_said_goes_back_to_the_model_once(talk):
    wrong = attendance(pupils("7B", "absent", "Nihad", "Könül"))
    right = attendance(pupils("7B", "absent", "Nihad"))
    events = talk.say("7B-də Nihad yoxdur", replies(wrong), replies(right))
    assert {n for _, n in statuses(only(events, "card"))} == {"Nihad Süleymanov"}
    assert "Könül" in talk.client.asked[1][-1]["content"]
    refused = talk.say("7B-də Nihad yoxdur", replies(wrong), replies(wrong))
    assert only(refused, "text").text == "Cümlədə Könül adı yoxdur."


def test_the_first_lesson_of_a_class_follows_the_timetable(talk):
    entry = {**pupils(None, "late", "İlkin", "Elçin"), "periods": [1]}
    events = talk.say("İlkinlə Elçin birinci dərsə gecikdilər.", replies(attendance(entry)))
    assert {period for period, _ in statuses(only(events, "card"))} == {3}
    assert "7A ilə 1-ci dərsiniz cədvəldə 3-cü dərsdir." in only(events, "text").text


def test_nobody_named_is_not_everyone_present(talk):
    wanted = replies(attendance(pupils("7B", others="present")))
    assert "Kim yoxdur" in only(talk.say("7B-nin davamiyyətini qeyd et", wanted), "text").text
    assert only(talk.say("7B-də hamı buradadır", wanted), "card")


def test_not_this_one_but_that_one_is_asked(talk):
    wanted = replies(attendance(pupils(None, "absent", "Leyla", "Lalə")))
    assert only(talk.say("Leyla yox, Lalə yoxdur", wanted), "text").text == tools.UNCLEAR


@pytest.mark.parametrize(
    "said",
    ["Bu balları 7B-nin ÇSG2 qiymətləndirməsinə köçür", "Bu balları 7B-yə köçür"],
)
def test_an_assessment_that_was_not_said_is_asked(conn, talk, said):
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    events = talk.say(said, replies(VALID["propose_scores"]), file_id=file_id)
    question = only(events, "choice").questions[0]
    assert [o.label for o in question.options] == ["7B, KSQ-1", "7B, KSQ-2", "Heç biri"]
    card = only(talk.choose(assessment=question.options[1].value), "card").card
    assert (card.class_name, card.assessment) == ("7B", "KSQ-2")


def test_a_class_that_only_the_model_named_is_asked(conn, talk):
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    events = talk.say("Bu KSQ-2 ballarını köçür", replies(VALID["propose_scores"]), file_id=file_id)
    assert len(only(events, "choice").questions[0].options) == 5


@pytest.mark.parametrize(
    "said", ["KSQ-2", "ksq2", "ksq 2-yə", "2-ci KSQ", "ikinci KSQ-sinə", "7B KSQ 2"]
)
def test_ways_to_say_a_title(said):
    assert tools._says_title(said, "KSQ-2") and not tools._says_title(said, "KSQ-1")


def test_wrong_columns_go_back_to_the_model(conn, talk):
    file_id = files.save(conn, T, "b.xlsx", sample_file("scores-mixed.xlsx")).file_id
    wrong = call(
        "propose_scores", class_name="7B", assessment="KSQ-2", **{**COLUMNS, "score_col": "B"}
    )
    events = talk.say(KSQ2, replies(wrong), replies(VALID["propose_scores"]), file_id=file_id)
    assert only(events, "card")
    assert talk.client.asked[1][-1]["content"].startswith("Error:")


def test_classes_said_in_words():
    said = "yeddi B-də Nihad, Yeddi A-da Aysu, yeddi be-nin balları, on uşaq, altı adam"
    assert tools.with_digits(said) == (
        "7B-də Nihad, 7A-da Aysu, 7B-nin balları, on uşaq, altı adam"
    )


def test_invalid_arguments_are_corrected_by_the_model(talk):
    wrong = ToolCall("x", "get_timetable", '{"first_date": "sabah"}')
    events = talk.say("sabah neçə dərsim var?", replies(wrong), replies(TIMETABLE))
    assert only(events, "answer")
    assert "invalid arguments" in talk.client.asked[1][-1]["content"]


def test_two_calls_of_one_kind_give_one_card(talk):
    events = talk.say(
        "7B-də Nihad, 7A-da Tunar yoxdur",
        replies(
            attendance(pupils("7B", "absent", "Nihad")), attendance(pupils("7A", "absent", "Tunar"))
        ),
    )
    named = {name for _, name in statuses(only(events, "card"))}
    assert named == {"Nihad Süleymanov", "Tunar Məmmədov"}
    assert_every_call_has_an_answer(talk.messages)


def test_two_days_are_not_put_on_one_card(talk):
    events = talk.say(
        "sabah və 9 fevral üçün əvəzetmə",
        replies(substitution("2027-02-03"), substitution("2027-02-09")),
    )
    assert "yalnız bir gün" in only(events, "text").text


def test_two_different_actions_give_two_cards(talk):
    events = talk.say(
        "7B-də Nihad yoxdur, sabah üçün əvəzetmə hazırla",
        replies(attendance(pupils("7B", "absent", "Nihad")), substitution("2027-02-03")),
    )
    assert [e.kind for e in events if e.type == "card"] == ["attendance", "substitution"]


# --- When things go wrong ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (LLMUnavailable("HTTP 402"), "unavailable"),
        (Reply(), "empty"),
        (Reply(text="Yarımçıq", finish_reason="length"), "too_long"),
        (RuntimeError("bug"), "internal"),
    ],
)
def test_failures_give_one_readable_error(conn, talk, reply, code):
    events = talk.say("salam", reply)
    error = only(events, "error")
    assert (error.code, error.message) == (code, "Köməkçi hazırda cavab vermir. Mətniniz saxlanıb.")
    assert trace.run(conn, events[-1].run_id).stop_reason == "error"
    assert only(talk.say("salam", Reply(text="Salam!")), "text")  # and the talk goes on


def test_the_seventh_call_never_happens(talk):
    wrong = replies(ToolCall("x", "no_such_tool", "{}"))
    events = talk.say("salam", *[wrong] * 7)
    assert only(events, "error").code == "too_many_steps"
    assert len(talk.client.asked) == 6
    assert_every_call_has_an_answer(talk.messages)


def test_the_time_limit(talk, monkeypatch):
    monkeypatch.setattr(loop, "LIMIT_SECONDS", 0.05)

    async def slow(messages, tools):
        await asyncio.sleep(5)

    monkeypatch.setattr(llm.Fake, "complete", lambda self, messages, tools: slow(messages, tools))
    assert only(talk.say("salam"), "error").code == "timeout"


# --- The model clients -------------------------------------------------------------------------


def complete(client, messages=None):
    asked = messages or [{"role": "user", "content": "salam"}]
    return asyncio.run(client.complete(asked, tools.SCHEMAS))


def deepseek(handler) -> llm.DeepSeek:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return llm.DeepSeek("https://api.deepseek.com/beta", "deepseek-flash", "test", http)


ANSWER = {
    "id": "1",
    "object": "chat.completion",
    "created": 0,
    "model": "deepseek-flash",
    "choices": [
        {
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "get_help", "arguments": '{"article": "x"}'},
                    }
                ],
            },
        }
    ],
    "usage": {
        "prompt_tokens": 1000,
        "completion_tokens": 50,
        "total_tokens": 1050,
        "prompt_cache_hit_tokens": 900,
        "prompt_cache_miss_tokens": 100,
    },
}


def test_deepseek_request_and_answer():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=ANSWER)

    reply = complete(deepseek(handler))
    assert reply.tool_calls == [ToolCall("c1", "get_help", '{"article": "x"}')]
    assert (reply.usage, reply.host) == (Usage(900, 100, 50), "api.deepseek.com")
    (body,) = seen
    assert body["thinking"] == {"type": "disabled"}
    assert (body["temperature"], body["model"]) == (0, "deepseek-flash")
    assert all(tool["function"]["strict"] for tool in body["tools"])


@pytest.mark.parametrize(("status", "calls"), [(500, 2), (429, 2), (402, 1), (400, 1)])
def test_deepseek_retries_once_and_then_gives_up(status, calls):
    seen = []

    def handler(request):
        seen.append(1)
        return httpx2.Response(
            status, json={"error": {"message": "no"}}, headers={"retry-after": "0"}
        )

    with pytest.raises(LLMUnavailable, match=f"HTTP {status}"):
        complete(deepseek(handler))
    assert len(seen) == calls


def test_deepseek_without_a_key_or_a_network():
    with pytest.raises(LLMUnavailable, match="no API key"):
        complete(llm.DeepSeek("https://api.deepseek.com/beta", "m", ""))

    def broken(request):
        raise httpx2.ConnectTimeout("slow")

    with pytest.raises(LLMUnavailable):
        complete(deepseek(broken))


GOOD = replies(call("get_help", article="record-attendance"))


@pytest.mark.parametrize(
    "first",
    [LLMUnavailable("timeout"), Reply(), replies(ToolCall("x", "get_timetable", "{not json"))],
)
def test_the_backup_answers_when_the_first_gives_nothing_usable(conn, talk, first):
    second = llm.Fake([Reply(tool_calls=GOOD.tool_calls, host="backup.example")])
    client = llm.WithBackup(llm.Fake([first]), second, tools.is_valid)
    talk_client = client
    talk.client = talk_client
    events = talk._run(text="necə qeyd edim?")
    assert only(events, "guide")
    details = trace.run(conn, events[-1].run_id).details
    assert details[0].outcome.startswith("backup.example")


def test_the_backup_is_not_asked_without_need():
    second = llm.Fake([])
    assert complete(llm.WithBackup(llm.Fake([GOOD]), second, tools.is_valid)) == GOOD
    assert second.asked == []


def test_cost_counts_the_cache_and_the_peak_hours():
    usage = Usage(cached_input=1_000_000, new_input=1_000_000, output=1_000_000)
    evening = datetime(2026, 12, 30, 17, 0, tzinfo=UTC)
    noon_in_baku = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
    saturday = datetime(2027, 1, 2, 8, 0, tzinfo=UTC)
    assert llm.cost(usage, evening) == pytest.approx(0.753)
    assert llm.cost(usage, noon_in_baku) == pytest.approx(1.506)
    assert llm.cost(usage, saturday) == pytest.approx(0.753)


def test_tests_never_use_a_paid_model():
    assert config.LLM_MODE == "offline" and config.LLM_API_KEY == ""


# --- The log -----------------------------------------------------------------------------------


def test_a_run_is_logged_with_its_steps_and_the_fate_of_its_card(conn, talk):
    reply = Reply(tool_calls=[attendance(pupils("7B", "absent", "Nihad"))], usage=Usage(10, 5, 3))
    events = talk.say("7B-də Nihad yoxdur", reply)
    run = trace.run(conn, events[-1].run_id)
    assert run.utterance == "7B-də Nihad yoxdur"
    assert run.steps == ["Cümləni oxuyuram", "Şagirdləri tapıram"]
    assert [step.tool for step in run.details] == ["model", "propose_attendance"]
    assert '"new":"absent"' in run.details[1].outcome  # the whole card is kept
    assert (run.tokens, run.cost, run.mode, run.stop_reason) == (18, 0, "fake", "card")
    assert run.result == "Kart: davamiyyət"
    from app import proposals

    done = proposals.confirm(conn, T, only(events, "card").card.proposal_id, None)
    assert trace.run(conn, run.id).result == "Kart: davamiyyət (təsdiqləndi)"
    entry = conn.execute("select * from journal where id = ?", (done["journal_id"],)).fetchone()
    assert (entry["run_id"], entry["utterance"]) == (run.id, "7B-də Nihad yoxdur")


def test_live_runs_have_a_cost(conn, talk):
    talk.client = llm.Fake([Reply(text="Salam!", usage=Usage(0, 1000, 100))])
    talk.client.label = "live:deepseek-flash"
    run = trace.run(conn, talk._run(text="salam")[-1].run_id)
    assert run.mode == "live" and run.model == "live:deepseek-flash" and run.cost > 0

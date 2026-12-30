"""One request from start to end: ask the model, run its tools, show what came out.

Whatever happens, the teacher gets a readable event, every tool call gets its answer in the
history, and the run is logged.
"""

import asyncio
import logging
import re
import sqlite3
import time
from collections.abc import AsyncIterator
from typing import Any

from app import clock, names, portal, sheets
from app.agent import conversation, llm, prompt, tools, trace
from app.agent.conversation import CHOICE_PREFIX, Conversation
from app.contracts import (
    AnswerEvent,
    CardEvent,
    ChoiceEvent,
    DoneEvent,
    ErrorEvent,
    Event,
    GuideEvent,
    Question,
    ScoresCard,
    StepEvent,
    SubstitutionCard,
    TextEvent,
)

MAX_CALLS = 6
LIMIT_SECONDS = 25.0

_UNAVAILABLE = "Köməkçi hazırda cavab vermir. Mətniniz saxlanıb."
_NO_CHOICE = "Bu sual artıq aktual deyil. İstəyinizi yenidən yazın."
_CLAIM_ANSWER = (
    "Mən özüm heç nə yadda saxlamıram və göndərmirəm. Bunu yalnız siz kartdakı düymə ilə edirsiniz."
)
_READING = "Cümləni oxuyuram"
_PREPARING = "Kartı hazırlayıram"
# The model says that something is done. Written as names.normalize writes it.
_CLAIM = re.compile(
    r"yadda saxla(?!nmay|ma)\w*(?:di|dim|dik|ib|mis(?:am|iq|dir))\b"
    r"|(?:qeyd|tesdiq|elave|legv) (?:etdi\w*|edildi|olundu|edilib|olunub)"
    r"|tesdiqle(?:ndi|dim|nib|dik)|gonder(?:ildi|dim|ilib|dik)|kocur(?:uldu|dum|ulub|duk)"
    r"|deyisdir(?:ildi|dim|ilib)|\bsaved\b"
)
_FILLERS = {"beli", "he", "secirem", "olan", "o", "odur", "adli", "sinif", "sinfinden"}

log = logging.getLogger(__name__)


class _Failed(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


async def run(
    conn: sqlite3.Connection,
    client: llm.Client,
    teacher_id: int,
    conversation_id: str,
    text: str | None = None,
    choices: dict[str, str] | None = None,
    file_id: str | None = None,
) -> AsyncIterator[Event]:
    """Raises `NotAllowed` before the first event when the conversation is not the teacher's."""
    talk = conversation.load(conn, teacher_id, conversation_id)
    if text and talk.pending and not choices:
        choices = _typed_choice(tools.questions(talk.pending), text)
    if choices is not None:
        text = None
    record = trace.Log(conn, conversation_id, text or _chosen(talk, choices or {}), client.label)
    try:
        try:
            if choices is not None:
                events = _after_choice(conn, talk, record, choices)
            else:
                events = _after_text(conn, client, talk, record, text or "", file_id)
            async for event in events:
                _note(record, event)
                yield event
        except (llm.LLMUnavailable, _Failed) as failed:
            code = failed.code if isinstance(failed, _Failed) else "unavailable"
            record.error = f"{code}: {failed}"
            event = ErrorEvent(code=code, message=_UNAVAILABLE)
            _note(record, event)
            yield event
        except (portal.NotAllowed, sheets.BadFile) as refused:
            event = ErrorEvent(code="refused", message=str(refused))
            record.error = str(refused)
            _note(record, event)
            yield event
        except Exception as error:
            log.exception("The agent failed")
            record.error = type(error).__name__
            event = ErrorEvent(code="internal", message=_UNAVAILABLE)
            _note(record, event)
            yield event
    finally:
        record.finish()
    yield DoneEvent(run_id=record.run_id)


def _note(record: trace.Log, event: Event) -> None:
    """The run's result for the log. The sentence under a card adds nothing to it."""
    kinds = {"attendance": "davamiyyət", "substitution": "əvəzetmə sorğusu", "scores": "ballar"}
    if isinstance(event, StepEvent) or (
        isinstance(event, TextEvent) and record.stop_reason == "card"
    ):
        return
    if isinstance(event, CardEvent):
        said = f"Kart: {kinds[event.kind]}"
    elif isinstance(event, ChoiceEvent):
        said = "Sual: " + " ".join(question.text for question in event.questions)
    elif isinstance(event, GuideEvent):
        said = f"Bələdçi: {event.article}"
    elif isinstance(event, ErrorEvent):
        said = event.message
    elif isinstance(event, TextEvent | AnswerEvent):
        said = event.text
    else:
        return
    record.stop_reason = event.type
    record.result = f"{record.result} {said}".strip()


# --- A choice ----------------------------------------------------------------------------------


def _typed_choice(questions: list[Question], text: str) -> dict[str, str] | None:
    """The answer when the teacher typed or said it: only words of one single option."""
    if len(questions) != 1:
        return None
    said = [w for w in re.findall(r"\w+", names.normalize(text)) if w not in _FILLERS]
    fits = []
    for option in questions[0].options:
        label = re.findall(r"\w+", names.normalize(option.label))
        if said and all(any(w == part or _inflected(w, part) for part in label) for w in said):
            fits.append(option.value)
    return {questions[0].id: fits[0]} if len(fits) == 1 else None


def _inflected(word: str, part: str) -> bool:
    return len(part) > 3 and word.startswith(part) and len(word) - len(part) <= 3


def _labels(questions: list[Question], choices: dict[str, str]) -> list[str] | None:
    """The chosen labels, or None when the choices do not answer these questions."""
    found = []
    for question in questions:
        label = next((o.label for o in question.options if o.value == choices.get(question.id)), "")
        if not label:
            return None
        found.append(label)
    return found if set(choices) == {q.id for q in questions} else None


def _chosen(talk: Conversation, choices: dict[str, str]) -> str:
    labels = _labels(tools.questions(talk.pending), choices) if talk.pending else None
    return CHOICE_PREFIX + ", ".join(labels or ["?"])


async def _after_choice(
    conn: sqlite3.Connection, talk: Conversation, record: trace.Log, choices: dict[str, str]
) -> AsyncIterator[Event]:
    if not talk.pending or _labels(tools.questions(talk.pending), choices) is None:
        yield ErrorEvent(code="no_choice", message=_NO_CHOICE)
        return
    label = "Seçiminizi nəzərə alıram"
    yield StepEvent(label=label)
    talk.messages.append({"role": "user", "content": _chosen(talk, choices)})
    # The file is needed again when the question was about its scores.
    table = tools.table(conn, talk.teacher_id, talk.file_id)
    ctx = _context(conn, talk, record, "", table)
    started = time.monotonic()
    result = tools.answer(conn, ctx, talk.pending, choices)
    record.step("choice", started, _outcome(result), label, str(choices))
    talk.pending = None
    for event in _finish_turn(conn, talk, record, [result]):
        yield event


# --- A sentence --------------------------------------------------------------------------------


def _context(
    conn: sqlite3.Connection,
    talk: Conversation,
    record: trace.Log,
    text: str,
    table: sheets.Table | None = None,
) -> tools.Context:
    students = tools.students(conn, talk.teacher_id)
    return tools.Context(
        teacher_id=talk.teacher_id,
        conversation_id=talk.id,
        run_id=record.run_id,
        utterance=text,
        cards=conversation.cards(conn, talk),
        last_pupils=conversation.last_pupils(talk.messages, students),
        table=table,
    )


async def _after_text(
    conn: sqlite3.Connection,
    client: llm.Client,
    talk: Conversation,
    record: trace.Log,
    text: str,
    file_id: str | None,
) -> AsyncIterator[Event]:
    ends = time.monotonic() + LIMIT_SECONDS
    yield StepEvent(label=_READING)
    if file_id:
        table = tools.table(conn, talk.teacher_id, file_id)  # refused before it is remembered
        conversation.attach(talk, file_id)
    else:
        table = tools.table(conn, talk.teacher_id, talk.file_id)
    ctx = _context(conn, talk, record, tools.with_digits(text), table)
    if file_id:
        conversation.save(conn, talk)  # the file stays, even if the model does not answer
    talk.messages.append({"role": "user", "content": text})
    shown = False  # whether the teacher has already got an answer
    for number in range(MAX_CALLS):
        reply = await _ask(conn, client, talk, record, ctx, ends, _READING if not number else None)
        if reply.finish_reason == "length":
            raise _Failed("too_long")
        if not reply.tool_calls:
            if not reply.text and not shown:
                raise _Failed("empty")
            if reply.text:
                said = _checked(reply.text)
                talk.messages.append({"role": "assistant", "content": said})
                conversation.save(conn, talk)
                yield TextEvent(text=said)
            return
        calls = tools.merge(reply.tool_calls)
        results = []
        for call, wanted in zip(reply.tool_calls, calls, strict=True):
            if isinstance(wanted, tools.ToolResult):
                results.append(wanted)
                continue
            label = tools.label(wanted.name)
            if label:
                yield StepEvent(label=label)
            started = time.monotonic()
            result = tools.run(conn, ctx, wanted.name, wanted.arguments)
            record.step(call.name, started, _outcome(result), label, wanted.arguments)
            results.append(result)
        talk.messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in reply.tool_calls
                ],
            }
        )
        talk.messages += [
            {"role": "tool", "tool_call_id": call.id, "content": result.for_model}
            for call, result in zip(reply.tool_calls, results, strict=True)
        ]
        shown = shown or any(result.event for result in results)
        for event in _finish_turn(conn, talk, record, results):
            yield event
        if any(result.stop for result in results):
            return
    raise _Failed("too_many_steps")


async def _ask(
    conn: sqlite3.Connection,
    client: llm.Client,
    talk: Conversation,
    record: trace.Log,
    ctx: tools.Context,
    ends: float,
    label: str | None,
) -> llm.Reply:
    started = time.monotonic()
    try:
        asked = prompt.messages(conn, talk, ctx.cards, ctx.table)
        # wait_for also gives up on a model that answers after the time is over.
        reply = await asyncio.wait_for(
            client.complete(asked, tools.SCHEMAS), max(ends - started, 0.001)
        )
    except TimeoutError:
        record.step("model", started, "timeout", label)
        raise _Failed("timeout") from None
    except llm.LLMUnavailable as error:
        record.step("model", started, f"unavailable: {error}", label)
        raise
    said = ", ".join(call.name for call in reply.tool_calls) or reply.text
    record.step(
        "model", started, f"{reply.host or client.label}: {said}", label, None, reply.usage.total
    )
    record.tokens += reply.usage.total
    if client.label.startswith("live"):
        record.cost += llm.cost(reply.usage, clock.utc())
    return reply


def _checked(text: str) -> str:
    """The model's text, unless it claims to have saved or sent something."""
    return _CLAIM_ANSWER if _CLAIM.search(names.normalize(text)) else text


def _outcome(result: tools.ToolResult) -> str:
    """For the log: the whole card, or what the model was told."""
    if isinstance(result.event, CardEvent):
        return result.event.model_dump_json()
    return result.for_model


def _under(card: CardEvent) -> str:
    if isinstance(card.card, SubstitutionCard) and not card.card.reason:
        return "Kart hazırdır: səbəbi yazın, sonra göndərin."
    if isinstance(card.card, ScoresCard) and any(row.problem for row in card.card.rows):
        return "Kart hazırdır: işarələnmiş sətirləri yoxlayın, sonra təsdiqləyin."
    return "Kart hazırdır: yoxlayın, sonra təsdiqləyin."


def _finish_turn(
    conn: sqlite3.Connection,
    talk: Conversation,
    record: trace.Log,
    results: list[tools.ToolResult],
) -> list[Event]:
    """Remember what the tools did and give their events. Nothing is shown before it is kept."""
    events: list[Event] = []
    texts: list[str] = []
    for result in results:
        event = result.event
        if event is None:
            continue
        if isinstance(event, CardEvent):
            talk.card_ids[event.kind] = event.card.proposal_id
            events.append(StepEvent(label=_PREPARING))
            texts.append(f"{_under(event)} {result.note}".strip())
        if isinstance(event, ChoiceEvent) and result.pending is not None:
            asked: list[dict[str, Any]] = [q.model_dump() for q in event.questions]
            talk.pending = {**result.pending, "questions": asked}
        elif isinstance(event, CardEvent) and event.kind != "substitution":
            talk.pending = None  # a newer card has answered the old question
        events.append(event)
    if texts:
        said = texts[0] if len(texts) == 1 else "Kartlar hazırdır: yoxlayın, sonra təsdiqləyin."
        events.append(TextEvent(text=said))
    if any(result.stop for result in results) and talk.messages[-1]["role"] != "assistant":
        spoken = [e.text for e in events if isinstance(e, TextEvent | AnswerEvent)]
        asked_for = [q.text for e in events if isinstance(e, ChoiceEvent) for q in e.questions]
        talk.messages.append(
            {"role": "assistant", "content": " ".join(spoken + asked_for) or "Bələdçi göstərildi."}
        )
    conversation.save(conn, talk)
    return events

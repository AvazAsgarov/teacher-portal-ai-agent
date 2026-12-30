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
from dataclasses import replace
from typing import Any
from weakref import WeakValueDictionary

from app import clock, names, portal, sheets
from app.agent import conversation, llm, prompt, tools, trace
from app.agent.conversation import CHOICE_PREFIX, Conversation
from app.contracts import (
    AnswerEvent,
    AttendanceCard,
    CardEvent,
    ChoiceEvent,
    DoneEvent,
    ErrorEvent,
    Event,
    GuideEvent,
    Question,
    ScoresCard,
    Status,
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
# The model says that something is done: "yazdım", "göndərildi", "qeyd edilib", "təsdiqlənmişdir".
# Written as names.normalize writes it. "Yazdığınız", "saxlanmayıb", "göndərildikdən" are no claims.
_MINE = r"(?:[dt][iu](?:m|k|q)|m[iu]s(?:em|am|ik|iq|uq))"  # first person
_DONE = rf"(?:{_MINE}|[dt][iu]|m[iu]sd[iu]r|[iu]b(?:d[iu]r)?)"
_CLAIM = re.compile(
    rf"(?<!\w)(?:"
    rf"(?:qeyde?|tesdiq|elave|legv|daxil|redakte) (?:et|ed|edil|olun|al|alin){_DONE}"
    rf"|(?:yaz|gonder|kocur|saxla|sil|duzelt|tesdiqle|deyis|deyisdir){_MINE}"
    rf"|(?:yazil|gonderil|kocurul|saxlan|saxlanil|silin|duzeldil|tesdiqlen|deyis|deyisdiril){_DONE}"
    r"|saved|sent)(?!\w)"
)

log = logging.getLogger(__name__)
# One lock for each conversation that is being answered; it goes away with its last user.
_LOCKS: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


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
    """The events of one request. Whatever breaks, the last one is `done`."""
    # Two messages at once: the second waits, and then sees the card of the first.
    async with _LOCKS.setdefault(conversation_id, asyncio.Lock()):
        record: trace.Log | None = None
        try:
            talk = conversation.load(conn, teacher_id, conversation_id)
            status: Status | None = None
            if text and talk.pending and not choices:
                if typed := tools.typed_answer(talk.pending, text):
                    choices, status = typed
            if choices is not None:
                text = None
            said = text or _chosen(talk, choices or {}, status)
            record = trace.Log(conn, conversation_id, said, client.label)
            if choices is not None:
                events = _after_choice(conn, talk, record, choices, status)
            else:
                events = _after_text(conn, client, talk, record, text or "", file_id)
            async for event in events:
                _note(record, event)
                yield event
        except Exception as problem:
            event, reason = _explain(problem)
            if record:
                record.error = reason
                _note(record, event)
            yield event
        finally:
            if record:
                record.finish()
        yield DoneEvent(run_id=record.run_id if record else 0)


def _explain(problem: Exception) -> tuple[ErrorEvent, str]:
    """What the teacher reads, and what the log keeps."""
    if isinstance(problem, portal.NotAllowed | sheets.BadFile):
        return ErrorEvent(code="refused", message=str(problem)), str(problem)
    if isinstance(problem, llm.LLMUnavailable):
        code, reason = "unavailable", f"unavailable: {problem}"
    elif isinstance(problem, _Failed):
        code, reason = problem.code, f"{problem.code}: {problem}"
    else:
        log.error("The agent failed", exc_info=problem)
        code, reason = "internal", type(problem).__name__
    return ErrorEvent(code=code, message=_UNAVAILABLE), reason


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


def _labels(questions: list[Question], choices: dict[str, str]) -> list[str] | None:
    """The chosen labels, or None when the choices do not answer these questions."""
    found = []
    for question in questions:
        label = next((o.label for o in question.options if o.value == choices.get(question.id)), "")
        if not label:
            return None
        found.append(label)
    return found if found and set(choices) == {q.id for q in questions} else None


def _chosen(talk: Conversation, choices: dict[str, str], status: Status | None) -> str:
    labels = _labels(tools.questions(talk.pending), choices) if talk.pending else None
    said = [tools.STATUS_NAMES[status].lower()] if status else []
    return CHOICE_PREFIX + ", ".join([*(labels or ["?"]), *said])


async def _after_choice(
    conn: sqlite3.Connection,
    talk: Conversation,
    record: trace.Log,
    choices: dict[str, str],
    status: Status | None,
) -> AsyncIterator[Event]:
    if not talk.pending or _labels(tools.questions(talk.pending), choices) is None:
        yield ErrorEvent(code="no_choice", message=_NO_CHOICE)
        return
    label = "Seçiminizi nəzərə alıram"
    yield StepEvent(label=label)
    talk.messages.append({"role": "user", "content": _chosen(talk, choices, status)})
    # The file is needed again when the question was about its scores.
    table = tools.table(conn, talk.teacher_id, talk.file_id)
    ctx = _context(conn, talk, record, "", table)
    started = time.monotonic()
    pending = tools.with_status(talk.pending, choices, status) if status else talk.pending
    result = tools.answer(conn, ctx, pending, choices)
    record.step("choice", started, _outcome(result), label, str(choices))
    talk.pending = tools.only_owed(pending.get("owed", []))
    for event in _finish_turn(conn, talk, ctx, [result]):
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
    missing: list[str] = []  # tools that failed while other parts of the request were shown
    for number in range(MAX_CALLS):
        try:
            label = _READING if not number else None
            reply = await _ask(conn, client, talk, record, ctx, ends, label)
            if reply.finish_reason == "length":
                raise _Failed("too_long")
        except (llm.LLMUnavailable, _Failed) as failed:
            if not missing:
                raise
            record.error = f"part missing: {failed}"
            reply = llm.Reply()
        if missing:  # only what failed counts now: the rest is already on the screen
            again = [call for call in reply.tool_calls if call.name in missing]
            if not again:
                yield _tell_missing(conn, talk, missing)
                return
            reply = replace(reply, tool_calls=again)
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
        failed_now = [c.name for c, r in zip(reply.tool_calls, results, strict=True) if r.failed]
        stops = any(result.stop for result in results)
        # A second card of a kind would replace the first, so that part is not tried again.
        shown_now = {c.name for c, r in zip(reply.tool_calls, results, strict=True) if r.stop}
        retry = stops and not missing and bool(failed_now) and shown_now.isdisjoint(failed_now)
        for event in _finish_turn(conn, talk, ctx, results, closes=stops and not failed_now):
            yield event
        if failed_now and (missing or (stops and not retry)):
            yield _tell_missing(conn, talk, failed_now)
            return
        if stops and not retry:
            return
        missing = failed_now if retry else []
    raise _Failed("too_many_steps")


def _tell_missing(conn: sqlite3.Connection, talk: Conversation, tool_names: list[str]) -> TextEvent:
    said = tools.not_prepared(tool_names)
    talk.messages.append({"role": "assistant", "content": said})
    conversation.save(conn, talk)
    return TextEvent(text=said)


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
    """The model's text, unless it claims to have saved or sent something. A question does not."""
    sentences = re.findall(r"[^.!?\n]+[.!?]*", text)
    claims = any(_CLAIM.search(names.normalize(s)) for s in sentences if not s.endswith("?"))
    return _CLAIM_ANSWER if claims else text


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


def _about_scores(pending: dict[str, Any]) -> bool:
    return bool(pending["kind"] == "assessment")


def _finish_turn(
    conn: sqlite3.Connection,
    talk: Conversation,
    ctx: tools.Context,
    results: list[tools.ToolResult],
    closes: bool = True,
) -> list[Event]:
    """Remember what the tools did and give their events. Nothing is shown before it is kept."""
    events: list[Event] = []
    texts: list[str] = []
    notes: list[str] = []
    for result in results:
        event = result.event
        if event is None:
            continue
        if isinstance(event, ChoiceEvent) and result.pending is not None:
            asked: list[dict[str, Any]] = [q.model_dump() for q in event.questions]
            owed = tools.owed(talk.pending)
            talk.pending = {**result.pending, "questions": asked, "owed": owed}
        elif isinstance(event, CardEvent):
            left = tools.owed(talk.pending)
            if isinstance(event.card, AttendanceCard):
                card = tools.warn_about(conn, talk.teacher_id, event.card, left)
                event = CardEvent(kind=event.kind, card=card)
                left = []
            answered = tools.is_about_attendance if event.kind == "attendance" else _about_scores
            if talk.pending and event.kind != "substitution" and answered(talk.pending):
                talk.pending = tools.only_owed(left)  # a newer card has answered the old question
            talk.card_ids[event.kind] = event.card.proposal_id
            events.append(StepEvent(label=_PREPARING))
            notes.append(f"{result.note} {tools.replaced(ctx.cards, event)}".strip())
            texts.append(_under(event))
        events.append(event)
    if texts:
        said = texts[0] if len(texts) == 1 else "Kartlar hazırdır: yoxlayın, sonra təsdiqləyin."
        events.append(TextEvent(text=" ".join([said, *filter(None, notes)])))
    if (
        closes
        and any(result.stop for result in results)
        and talk.messages[-1]["role"] != "assistant"
    ):
        spoken = [e.text for e in events if isinstance(e, TextEvent | AnswerEvent)]
        asked_for = [q.text for e in events if isinstance(e, ChoiceEvent) for q in e.questions]
        talk.messages.append(
            {"role": "assistant", "content": " ".join(spoken + asked_for) or "Bələdçi göstərildi."}
        )
    conversation.save(conn, talk)
    return events

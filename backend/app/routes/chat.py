"""The agent: a sentence in, events out. And the log of all runs."""

import logging
import sqlite3
from collections.abc import AsyncIterator
from functools import cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import config, db
from app.agent import conversation, llm, loop, offline, replay, tools, trace
from app.deps import current_teacher, get_conn
from app.portal import NotAllowed

MAX_TEXT = 2000

router = APIRouter()
log = logging.getLogger(__name__)
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Teacher = Annotated[int, Depends(current_teacher)]


class ConversationCreated(BaseModel):
    conversation_id: str


class Chat(BaseModel):
    conversation_id: str
    text: str | None = None
    choices: dict[str, str] | None = Field(None, description="Chosen values by question id.")
    file_id: str | None = None


class Rating(BaseModel):
    rating: Literal["good", "bad"] | None
    comment: str | None = None


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


@cache
def _live() -> llm.Client:
    """One client for the whole process, so that connections are reused."""
    client: llm.Client = llm.DeepSeek(config.LLM_BASE_URL, config.LLM_MODEL, config.LLM_API_KEY)
    if config.LLM_BACKUP_KEY and config.LLM_BACKUP_URL:
        backup = llm.DeepSeek(
            config.LLM_BACKUP_URL,
            config.LLM_BACKUP_MODEL or config.LLM_MODEL,
            config.LLM_BACKUP_KEY,
        )
        client = llm.WithBackup(client, backup, tools.is_valid)
    return replay.Recorder(client, config.RECORDED_PATH) if config.LLM_RECORD else client


def model(conn: sqlite3.Connection, teacher_id: int) -> llm.Client:
    if config.LLM_MODE == "live":
        return _live()
    if config.LLM_MODE == "replay":
        return replay.Client(config.RECORDED_PATH)
    return offline.Client(conn, teacher_id)


@router.post("/conversations")
def new_conversation(conn: Conn, teacher_id: Teacher) -> ConversationCreated:
    return ConversationCreated(conversation_id=conversation.create(conn, teacher_id))


async def _events(teacher_id: int, body: Chat) -> AsyncIterator[str]:
    # Its own connection: the request's one may be closed before the last event is sent.
    conn = db.connect()
    try:
        try:
            client = model(conn, teacher_id)
        except Exception as error:  # the request is still logged and answered
            log.exception("No model")
            client = llm.Broken(config.LLM_MODE, type(error).__name__)
        async for event in loop.run(
            conn, client, teacher_id, body.conversation_id, body.text, body.choices, body.file_id
        ):
            yield f"data: {event.model_dump_json()}\n\n"
    finally:
        conn.close()


@router.post("/chat", response_class=StreamingResponse)
def chat(body: Chat, conn: Conn, teacher_id: Teacher) -> StreamingResponse:
    """Server-sent events, one `data:` line each. The last one is always `done`."""
    body.text = (body.text or "").strip() or None
    if body.text is None and body.choices is None and body.file_id is None:
        raise _error(422, "empty", "Mətn yazın və ya mikrofonla deyin.")
    if body.text and len(body.text) > MAX_TEXT:
        raise _error(422, "too_long", f"Mətn {MAX_TEXT} simvoldan uzundur. Qısaldın.")
    try:
        conversation.load(conn, teacher_id, body.conversation_id)
    except NotAllowed as error:
        raise _error(404, "no_conversation", str(error)) from error
    return StreamingResponse(
        _events(teacher_id, body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# The demo has one teacher, and the log outlives a reset of the school data, so a run is not
# tied to a teacher.


@router.get("/runs")
def list_runs(conn: Conn, teacher_id: Teacher) -> list[trace.Run]:
    return [
        trace.Run(**run.model_dump(include=set(trace.Run.model_fields))) for run in trace.runs(conn)
    ]


@router.get("/runs/export", response_class=PlainTextResponse)
def export_runs(conn: Conn, teacher_id: Teacher) -> PlainTextResponse:
    return PlainTextResponse(
        trace.export(conn),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="runs.jsonl"'},
    )


@router.get("/runs/{run_id}")
def get_run(run_id: int, conn: Conn, teacher_id: Teacher) -> trace.RunDetails:
    return trace.run(conn, run_id)


@router.post("/runs/{run_id}/rating")
def rate_run(run_id: int, body: Rating, conn: Conn, teacher_id: Teacher) -> trace.RunDetails:
    return trace.rate(conn, run_id, body.rating, body.comment)

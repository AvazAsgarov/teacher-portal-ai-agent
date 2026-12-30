"""Uploaded Excel files and the manual scores form."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app import files, proposals, scores, sheets
from app.deps import current_teacher, get_conn
from app.portal import NotAllowed
from app.routes.proposals import Applied

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
Teacher = Annotated[int, Depends(current_teacher)]


class ManualScores(BaseModel):
    class_name: str
    assessment_id: int
    rows: list[scores.ManualScore]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def _read_file(request: Request) -> bytes:
    """Read the request body into memory, stopping as soon as it passes the limit."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > sheets.MAX_BYTES:
            raise _error(413, "too_large", "Fayl 2 MB-dan böyükdür.")
    return bytes(data)


@router.post("/files")
async def upload(
    request: Request, conn: Conn, teacher_id: Teacher, name: str = ""
) -> files.FileInfo:
    """The body is the file itself. Nothing is saved to the gradebook here."""
    data = await _read_file(request)
    try:
        # Unzipping and parsing take a while: keep them off the event loop.
        info = await run_in_threadpool(files.save, conn, teacher_id, name, data)
    except sheets.BadFile as error:
        raise _error(422, "bad_file", str(error)) from error
    return info


@router.post("/manual/scores")
def manual_scores(body: ManualScores, conn: Conn, teacher_id: Teacher) -> Applied:
    """The form is its own approval: it creates a proposal and confirms it."""
    try:
        outcome = scores.propose_manual(
            conn, teacher_id, body.class_name, body.assessment_id, body.rows
        )
        if isinstance(outcome, proposals.Refused):
            raise _error(422, outcome.code, outcome.message)
        saved = proposals.confirm(conn, teacher_id, outcome.card.proposal_id, None)
        return Applied.model_validate(saved)
    except NotAllowed as error:
        raise _error(403, "not_allowed", str(error)) from error
    except proposals.InvalidEdits as error:
        raise _error(422, error.code, str(error)) from error
    except proposals.ProposalError as error:
        raise _error(409, error.code, str(error)) from error

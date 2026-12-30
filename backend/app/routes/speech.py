"""Audio to text."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.deps import current_teacher, get_conn
from app.speech import SpeechUnavailable, keyterms_for, transcribe

MAX_AUDIO_BYTES = 5 * 1024 * 1024
NOT_HEARD = "Eşidilmədi. Yenidən deyin və ya yazın."
TOO_LARGE = "Səs yazısı çox böyükdür. Daha qısa deyin və ya yazın."

WRONG_TYPE = "Bu fayl səs yazısı deyil. Yenidən yazın və ya mətnlə yazın."

router = APIRouter()


class Transcript(BaseModel):
    text: str


async def _read_audio(request: Request) -> bytes:
    """Read the request body into memory, stopping as soon as it passes the limit."""
    audio = bytearray()
    async for chunk in request.stream():
        audio += chunk
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(413, TOO_LARGE)
    return bytes(audio)


@router.post("/transcribe")
async def transcribe_recording(
    request: Request,
    teacher_id: Annotated[int, Depends(current_teacher)],
    conn: Annotated[sqlite3.Connection, Depends(get_conn)],
) -> Transcript:
    """The body is the recording itself: a multipart upload would be spooled to disk.

    The text goes back to the browser for the teacher to check; nothing else happens here.
    """
    mime = request.headers.get("content-type", "")
    kind = mime.split(";")[0].strip().lower()
    # Some browsers label a voice-only recording video/webm.
    if not (kind.startswith("audio/") or kind == "video/webm"):
        raise HTTPException(415, WRONG_TYPE)
    audio = await _read_audio(request)
    if not audio:
        raise HTTPException(422, NOT_HEARD)
    try:
        text = await transcribe(audio, mime, keyterms_for(conn, teacher_id))
    except SpeechUnavailable as error:
        raise HTTPException(503, str(error)) from None
    if not text:
        raise HTTPException(422, NOT_HEARD)
    return Transcript(text=text)

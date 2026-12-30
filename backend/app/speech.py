"""Azerbaijani speech to text with ElevenLabs Scribe. Audio and transcripts are never stored."""

import logging
import sqlite3

import httpx

from app import config

URL = "https://api.elevenlabs.io/v1/speech-to-text"
TIMEOUT_SECONDS = 15.0
MAX_KEYTERMS = 100
# Replies that may mean the plan rejected the key terms.
KEYTERMS_REJECTED = {400, 402, 403, 422}
UNAVAILABLE = "Səs xidməti işləmir. Mətnlə yaza bilərsiniz."

log = logging.getLogger(__name__)

# Tests put an httpx.MockTransport here.
_transport: httpx.AsyncBaseTransport | None = None


class SpeechUnavailable(Exception):
    """The speech service cannot be used; the message is shown to the teacher."""

    def __init__(self) -> None:
        super().__init__(UNAVAILABLE)


def _api_key() -> str:
    return config.ELEVENLABS_API_KEY


def keyterms_for(conn: sqlite3.Connection, teacher_id: int) -> list[str]:
    """Names of the teacher's classes and pupils, most useful first, at most 100."""
    found = conn.execute(
        "select c.name, s.first_name, s.last_name from classes c"
        " left join students s on s.class_id = c.id where c.teacher_id = ?"
        " order by c.id, s.id",
        (teacher_id,),
    ).fetchall()
    # All class names, then all first names, then all last names.
    terms = dict.fromkeys(row[column] for column in range(3) for row in found if row[column])
    return list(terms)[:MAX_KEYTERMS]


async def transcribe(audio: bytes, mime: str, keyterms: list[str]) -> str:
    """Return the words heard, or an empty string when there are none."""
    key = _api_key()
    if not key:
        raise SpeechUnavailable
    data: dict[str, str | list[str]] = {"model_id": "scribe_v3", "language_code": "aze"}
    if keyterms:
        data["keyterms"] = keyterms[:MAX_KEYTERMS]
    files = {"file": ("recording", audio, mime)}
    try:
        async with httpx.AsyncClient(
            transport=_transport, timeout=TIMEOUT_SECONDS, headers={"xi-api-key": key}
        ) as client:
            response = await client.post(URL, data=data, files=files)
            if keyterms and response.status_code in KEYTERMS_REJECTED:
                log.warning(
                    "Speech request with key terms rejected (HTTP %s); retrying without them",
                    response.status_code,
                )
                del data["keyterms"]
                response = await client.post(URL, data=data, files=files)
        response.raise_for_status()
        text = response.json()["text"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        log.warning("Speech service failed (%s)", type(error).__name__)
        raise SpeechUnavailable from None
    if not isinstance(text, str):
        raise SpeechUnavailable
    return text.strip()

import asyncio
import builtins
import logging
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import speech
from app.deps import current_teacher, get_conn
from app.routes.speech import router

NOT_HEARD = "Eşidilmədi. Yenidən deyin və ya yazın."
UNAVAILABLE = "Səs xidməti işləmir. Mətnlə yaza bilərsiniz."
TOO_LARGE = "Səs yazısı çox böyükdür. Daha qısa deyin və ya yazın."
KEY = "test-key-not-real"
LIMIT = 5 * 1024 * 1024

Handler = Callable[[httpx.Request], httpx.Response]


def heard(text: str) -> Handler:
    return lambda request: httpx.Response(200, json={"text": text})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Callable[[Handler], list[httpx.Request]]:
    """Replace the speech service with a handler; returns the requests it received."""
    monkeypatch.setattr(speech, "_api_key", lambda: KEY)

    def install(handler: Handler) -> list[httpx.Request]:
        sent: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            request.read()
            sent.append(request)
            return handler(request)

        monkeypatch.setattr(speech, "_transport", httpx.MockTransport(record))
        return sent

    install(lambda request: pytest.fail("no request was expected"))
    return install


@pytest.fixture
def school() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(
        """
        create table teachers(id integer primary key, name text);
        create table classes(id integer primary key, name text, teacher_id integer);
        create table students(id integer primary key, class_id integer,
                              first_name text, last_name text);
        insert into teachers values (1, 'Sevda'), (2, 'Rauf');
        insert into classes values (1, '7A', 1), (2, '9C', 2);
        insert into students values
            (1, 1, 'Aysu', 'Kərimli'), (2, 1, 'Aysu', 'Vəliyeva'), (3, 2, 'Orxan', 'Quliyev');
        """
    )
    yield conn
    conn.close()


@pytest.fixture
def client(school: sqlite3.Connection) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[current_teacher] = lambda: 1
    app.dependency_overrides[get_conn] = lambda: school
    return TestClient(app)


def run(keyterms: list[str] | None = None) -> str:
    return asyncio.run(speech.transcribe(b"sound", "audio/webm", keyterms or []))


def post(client: TestClient, audio: Any = b"sound") -> httpx.Response:
    return client.post("/api/transcribe", content=audio, headers={"content-type": "audio/webm"})


def test_request_has_the_required_fields(api):
    sent = api(heard(" Aysu dərsdə yoxdur "))
    assert run(["7A", "Aysu"]) == "Aysu dərsdə yoxdur"
    (request,) = sent
    assert request.method == "POST"
    assert str(request.url) == "https://api.elevenlabs.io/v1/speech-to-text"
    assert request.headers["xi-api-key"] == KEY
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content.decode()
    for name, value in [("model_id", "scribe_v3"), ("language_code", "aze")]:
        assert f'name="{name}"\r\n\r\n{value}\r\n' in body
    assert body.count('name="keyterms"') == 2
    assert 'name="file"' in body and "Content-Type: audio/webm" in body and "sound" in body


def test_at_most_100_keyterms_are_sent(api):
    sent = api(heard("salam"))
    run([f"Ad{n}" for n in range(150)])
    assert sent[0].content.count(b'name="keyterms"') == 100


def test_keyterms_are_the_teachers_classes_and_pupils(school):
    assert speech.keyterms_for(school, 1) == ["7A", "Aysu", "Kərimli", "Vəliyeva"]


def test_keyterms_are_capped_at_100(school):
    school.executemany(
        "insert into students(class_id, first_name, last_name) values (1, ?, 'Kərimli')",
        [(f"Ad{n}",) for n in range(150)],
    )
    terms = speech.keyterms_for(school, 1)
    assert len(terms) == 100 and terms[0] == "7A"


@pytest.mark.parametrize("status", [400, 403, 422])
def test_rejected_keyterms_are_retried_once_without_them(api, caplog, status):
    sent = api(
        lambda r: (
            httpx.Response(status)
            if b'name="keyterms"' in r.content
            else httpx.Response(200, json={"text": "salam"})
        )
    )
    with caplog.at_level(logging.WARNING):
        assert run(["Aysu"]) == "salam"
    assert len(sent) == 2
    assert "key terms" in caplog.text
    assert not any(secret in caplog.text for secret in (KEY, "Aysu", "salam"))


def test_only_one_retry(api):
    sent = api(lambda r: httpx.Response(400))
    with pytest.raises(speech.SpeechUnavailable):
        run(["Aysu"])
    assert len(sent) == 2


@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_service_errors(api, client, status):
    sent = api(lambda r: httpx.Response(status))
    response = post(client)
    assert (response.status_code, response.json()) == (503, {"detail": UNAVAILABLE})
    assert len(sent) == 1


def test_network_error_and_bad_reply(api):
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    for handler in (timeout, lambda r: httpx.Response(200, text="<html>")):
        api(handler)
        with pytest.raises(speech.SpeechUnavailable, match=UNAVAILABLE):
            run()


def test_missing_key(api, client, monkeypatch):
    monkeypatch.setattr(speech, "_api_key", lambda: "")
    response = post(client)
    assert (response.status_code, response.json()) == (503, {"detail": UNAVAILABLE})


def test_route_returns_text(api, client):
    sent = api(heard("Aysu yoxdur"))
    response = post(client)
    assert (response.status_code, response.json()) == (200, {"text": "Aysu yoxdur"})
    assert "Kərimli".encode() in sent[0].content


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_result(api, client, text):
    api(heard(text))
    response = post(client)
    assert (response.status_code, response.json()) == (422, {"detail": NOT_HEARD})


def test_empty_recording_is_not_sent(api, client):
    response = post(client, b"")
    assert (response.status_code, response.json()) == (422, {"detail": NOT_HEARD})


def test_exactly_5_mb_is_accepted(api, client):
    api(heard("salam"))
    assert post(client, bytes(LIMIT)).status_code == 200


@pytest.mark.parametrize("declared", [True, False])
def test_over_5_mb_is_refused(api, client, declared):
    # An iterator body is sent without Content-Length.
    audio = bytes(LIMIT + 1) if declared else iter([bytes(LIMIT), b"x"])
    response = post(client, audio)
    assert (response.status_code, response.json()) == (413, {"detail": TOO_LARGE})


def test_audio_is_not_written_to_disk(api, client, monkeypatch):
    api(heard("salam"))
    real_open = builtins.open

    def read_only_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        assert not set(mode) & set("wax+"), "a file was opened for writing"
        return real_open(file, mode, *args, **kwargs)

    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("a temporary file was used")

    monkeypatch.setattr(builtins, "open", read_only_open)
    monkeypatch.setattr(tempfile, "mkstemp", forbidden)
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", forbidden)
    assert post(client, bytes(3 * 1024 * 1024)).status_code == 200

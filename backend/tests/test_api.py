"""One error shape everywhere, and the built interface served beside the API."""

import sqlite3
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import deps, main
from app.main import app


@pytest.fixture
def client(conn: sqlite3.Connection) -> Iterator[TestClient]:
    app.dependency_overrides[deps.get_conn] = lambda: conn
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def error_of(response) -> tuple[int, str]:
    body = response.json()
    assert set(body) == {"detail"} and set(body["detail"]) == {"code", "message"}, body
    assert body["detail"]["message"]
    return response.status_code, body["detail"]["code"]


@pytest.mark.parametrize(
    ("method", "url", "expected"),
    [
        ("get", "/api/nothing", (404, "not_found")),
        ("post", "/api/nothing", (404, "not_found")),
        ("get", "/api", (404, "not_found")),
        ("delete", "/api/journal", (405, "method_not_allowed")),
        ("post", "/api/journal/abc/undo", (422, "invalid_request")),
        ("post", "/api/journal/99999999999999999999/undo", (422, "invalid_request")),
        ("post", "/api/journal/999/undo", (403, "not_allowed")),
        ("post", "/api/manual/substitutions", (422, "invalid_request")),
    ],
)
def test_errors_have_one_shape(client, method, url, expected):
    assert error_of(client.request(method, url)) == expected


def test_a_body_that_is_not_json_has_the_same_shape(client):
    response = client.post(
        "/api/manual/substitutions",
        content=b"{",
        headers={"content-type": "application/json"},
    )
    assert error_of(response) == (422, "invalid_request")


def test_a_body_that_cannot_be_decoded_is_answered_in_azerbaijani(client):
    response = client.post(
        "/api/manual/substitutions",
        content=b"\xff\xfe\xff",
        headers={"content-type": "application/json"},
    )
    assert error_of(response) == (400, "bad_request")
    assert response.json()["detail"]["message"] == "Sorğu düzgün deyil."


def test_a_bad_date_in_a_body_says_so(client):
    body = {"date": "sabah", "periods": [1], "reason": "təlim"}
    response = client.post("/api/manual/substitutions", json=body)
    assert error_of(response) == (422, "bad_date")


def test_a_crash_has_the_same_shape_and_tells_nothing(client, monkeypatch):
    def crash(*_args: object) -> None:
        raise RuntimeError("secret detail")

    monkeypatch.setattr("app.substitution.requests", crash)
    response = client.get("/api/substitutions")
    assert error_of(response) == (500, "internal")
    assert "secret" not in response.text


def test_openapi_describes_the_error_shape(client):
    spec = client.get("/openapi.json").json()
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    confirm = spec["paths"]["/api/proposals/{proposal_id}/confirm"]["post"]["responses"]
    schema = confirm["422"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/ErrorReply"}


@pytest.fixture
def dist(tmp_path, monkeypatch):
    built = tmp_path / "dist"
    (built / "assets").mkdir(parents=True)
    (built / "index.html").write_text("<title>app</title>", encoding="utf-8")
    (built / "assets" / "app.js").write_text("run()", encoding="utf-8")
    (tmp_path / "private.txt").write_text("outside", encoding="utf-8")
    monkeypatch.setattr(main, "DIST", built)
    return built


@pytest.mark.parametrize("url", ["/", "/journal", "/attendance/7A", "/scores/7B"])
def test_client_routes_get_the_built_page(client, dist, url):
    response = client.get(url)
    assert response.status_code == 200
    assert response.text == "<title>app</title>"
    assert response.headers["content-type"].startswith("text/html")


def test_built_files_are_served_with_their_type(client, dist):
    response = client.get("/assets/app.js")
    assert response.text == "run()"
    assert response.headers["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("url", ["/assets/gone.js", "/api/nothing", "/API/nothing"])
def test_missing_files_and_api_routes_are_not_the_page(client, dist, url):
    assert error_of(client.get(url)) == (404, "not_found")


# A bare "//host/..." would be read by the client as another host, so that one is written in full.
@pytest.mark.parametrize(
    "url", ["/..%2Fprivate.txt", "/%2e%2e/private.txt", "http://testserver//host/share/x"]
)
def test_nothing_outside_the_build_is_served(client, dist, url):
    response = client.get(url)
    assert response.request.url.host == "testserver"
    assert "outside" not in response.text


def test_only_reading_requests_get_the_page(client, dist):
    assert error_of(client.post("/journal")) == (404, "not_found")


def test_without_a_build_there_is_no_page(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DIST", tmp_path / "absent")
    assert error_of(client.get("/journal")) == (404, "not_found")


def test_errors_of_other_routes_get_the_shape_too(client):
    response = client.post("/api/transcribe", content=b"x", headers={"content-type": "text/plain"})
    assert error_of(response) == (415, "wrong_type")
    assert response.json()["detail"]["message"].startswith("Bu fayl səs yazısı deyil.")

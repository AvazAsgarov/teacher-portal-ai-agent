"""One error shape everywhere: `{"detail": {"code", "message"}}`, the message in Azerbaijani."""

from collections.abc import Callable
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import Response

from app import portal, proposals

BAD_DATE = "Tarix düzgün deyil. Nümunə: 2027-02-02."
_INVALID = "Sorğu düzgün deyil."
_INTERNAL = "Serverdə xəta baş verdi. Yenidən cəhd edin."

# For errors raised with a bare status or a plain text.
_BY_STATUS = {
    400: ("bad_request", _INVALID),
    403: ("not_allowed", "Bu əməliyyata icazəniz yoxdur."),
    404: ("not_found", "Belə bir səhifə və ya qeyd tapılmadı."),
    405: ("method_not_allowed", "Bu sorğu üsulu dəstəklənmir."),
    409: ("conflict", "Əməliyyat mümkün olmadı."),
    413: ("too_large", "Göndərilən fayl çox böyükdür."),
    415: ("wrong_type", "Bu fayl növü qəbul edilmir."),
    422: ("invalid_request", _INVALID),
    503: ("unavailable", "Xidmət hazırda əlçatan deyil."),
}


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorReply(BaseModel):
    detail: ErrorDetail


# For FastAPI(responses=...), so that OpenAPI shows this shape and not FastAPI's own.
RESPONSES: dict[int | str, dict[str, object]] = {
    422: {"model": ErrorReply, "description": "The request is not valid"},
    "default": {"model": ErrorReply, "description": "Any other error"},
}


def reply(status: int, code: str, message: str) -> JSONResponse:
    body = ErrorReply(detail=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status)


def install(app: FastAPI, page: Callable[[Request], Response | None]) -> None:
    """`page` may answer a request that matched no route (the built interface)."""

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> Response:
        if error.status_code == 404 and (found := page(request)) is not None:
            return found
        detail: object = error.detail
        code, message = _BY_STATUS.get(error.status_code, ("error", _INTERNAL))
        if isinstance(detail, dict):
            code, message = detail.get("code", code), detail.get("message", message)
        # Without a text of ours the detail is English: the name of the status, or, for 400,
        # FastAPI's own words about a body it could not read.
        elif error.status_code != 400 and detail != HTTPStatus(error.status_code).phrase:
            message = str(detail)
        response = reply(error.status_code, code, message)
        response.headers.update(error.headers or {})
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> Response:
        if any(issue["loc"][-1] == "date" for issue in error.errors()):
            return reply(422, "bad_date", BAD_DATE)
        return reply(422, "invalid_request", _INVALID)

    @app.exception_handler(portal.NotAllowed)
    async def not_allowed(request: Request, error: portal.NotAllowed) -> Response:
        return reply(403, "not_allowed", str(error))

    @app.exception_handler(portal.NotFound)
    async def not_found(request: Request, error: portal.NotFound) -> Response:
        return reply(404, "not_found", str(error))

    @app.exception_handler(proposals.ProposalError)
    async def refused(request: Request, error: proposals.ProposalError) -> Response:
        status = 422 if isinstance(error, proposals.InvalidEdits) else 409
        return reply(status, error.code, str(error))

    @app.exception_handler(Exception)
    async def crashed(request: Request, error: Exception) -> Response:
        # The server still logs the traceback; the browser learns nothing about it.
        return reply(500, "internal", _INTERNAL)

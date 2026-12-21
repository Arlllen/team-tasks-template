"""One error shape for every failure: `{"error": {"code": ..., "message": ...}}`."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.bot.kit import KIT_HEADER, KIT_VERSION
from app.logs import redact_login_tokens

log = logging.getLogger(__name__)

_STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    # TT-20a: a request or a file over its size (`file_too_large` names a file) and the
    # team's file space or the volume full
    413: "request_too_large",
    500: "internal_error",
    507: "storage_full",
}


class ApiError(Exception):
    """Raised anywhere in a request; rendered by the handler below."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers  # extra response headers, e.g. Retry-After on a 429
        # Extra top-level keys next to "error" (TT-42: a 409 `stale` carries the
        # current "task"); the "error" object itself keeps its two keys.
        self.extra = extra


def error_body(code: str, message: str) -> dict[str, dict[str, str]]:
    return {"error": {"code": code, "message": message}}


def error_response(
    status: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    content: dict[str, Any] = {**(extra or {}), **error_body(code, message)}
    return JSONResponse(content, status_code=status, headers=headers)


def bad_request(code: str, message: str) -> ApiError:
    return ApiError(400, code, message)


def not_found(what: str = "resource") -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


async def _api_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(exc.status, exc.code, exc.message, exc.headers, exc.extra)


async def _validation_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
    detail = first.get("msg", "invalid request")
    message = f"{where}: {detail}" if where else str(detail)
    return error_response(400, "bad_request", message)


async def _http_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _STATUS_CODES.get(exc.status_code, "error")
    message = exc.detail if isinstance(exc.detail, str) else code.replace("_", " ")
    return JSONResponse(error_body(code, message), status_code=exc.status_code, headers=exc.headers)


async def _integrity_handler(_request: Request, exc: Exception) -> JSONResponse:
    log.warning("integrity error: %s", exc)
    return error_response(409, "conflict", "the change conflicts with existing data")


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last resort: any unexpected error still leaves in the contract shape.

    Starlette routes the `Exception` handler to its ServerErrorMiddleware, which
    re-raises after sending this response, so the server log gets the traceback
    twice at most; the client never sees internals. That middleware is outside every
    other, the kit header's too (app/main.py), so this answer sets the header itself.
    """
    path = redact_login_tokens(request.url.path)
    log.error("unhandled error on %s %s", request.method, path, exc_info=exc)
    return error_response(
        500,
        "internal_error",
        "internal server error; the details are logged",
        headers={KIT_HEADER: str(KIT_VERSION)},
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(StarletteHTTPException, _http_handler)
    app.add_exception_handler(sqlite3.IntegrityError, _integrity_handler)
    app.add_exception_handler(Exception, _unhandled_handler)

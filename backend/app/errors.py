"""Safe structured errors `{code,message,retryable,requestId}` (backend.md HTTP contract)."""

from __future__ import annotations

import logging
import re
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import ConnectionFailure
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("app.errors")
_REQ_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_STATUS_CODES = {
    401: ("SESSION_EXPIRED", False), 403: ("FORBIDDEN", False), 404: ("NOT_FOUND", False),
    405: ("METHOD_NOT_ALLOWED", False), 409: ("CONFLICT", False), 410: ("GONE", False),
    422: ("VALIDATION_ERROR", False), 429: ("RATE_LIMITED", True), 503: ("UNAVAILABLE", True),
}


PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False,
                 fields: list[dict[str, str]] | None = None, retry_after: int | None = None):
        self.status, self.code, self.message = status, code, message
        self.retryable, self.fields, self.retry_after = retryable, fields, retry_after


def _body(request: Request, code: str, message: str, retryable: bool, fields=None) -> dict:
    body = {"code": code, "message": message, "retryable": retryable,
            "requestId": getattr(request.state, "request_id", "unknown")}
    if fields:
        body["fields"] = fields
    return body


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        request.state.request_id = rid if _REQ_ID.match(rid) else uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return JSONResponse(_body(request, exc.code, exc.message, exc.retryable, exc.fields),
                            status_code=exc.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # Paths and messages only: never echo submitted values (may hold secrets or speech).
        # An unknown field's name is itself submitted data, so report only its parent.
        fields = [{"path": ".".join(str(p) for p in (e["loc"][:-1] if e["type"] == "extra_forbidden" else e["loc"])),
                   "message": "Invalid value."} for e in exc.errors()]
        return JSONResponse(_body(request, "VALIDATION_ERROR", "Invalid request.", False, fields),
                            status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code, retryable = _STATUS_CODES.get(exc.status_code, ("HTTP_ERROR", exc.status_code >= 500))
        return JSONResponse(_body(request, code, "Request failed.", retryable), status_code=exc.status_code)

    @app.exception_handler(ConnectionFailure)
    async def _database(request: Request, exc: ConnectionFailure):
        log.error("database %s request_id=%s", type(exc).__name__, getattr(request.state, "request_id", "?"))
        return JSONResponse(_body(request, "UNAVAILABLE", "Temporarily unavailable.", True),
                            status_code=503, headers={"Retry-After": "5"})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.error("unhandled %s request_id=%s", type(exc).__name__, getattr(request.state, "request_id", "?"))
        resp = JSONResponse(_body(request, "INTERNAL", "Something went wrong.", True), status_code=500, headers=PRIVATE_HEADERS)
        resp.headers["X-Request-ID"] = getattr(request.state, "request_id", "unknown")
        return resp

"""Every API response is private (no-store, no-referrer) and every request body is bounded."""

from __future__ import annotations

import logging
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from app.errors import PRIVATE_HEADERS

MAX_BODY_BYTES = 256 * 1024
_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


def redact_path(path: str) -> str:
    """For logs: record IDs become `:id` and query values are dropped."""
    route, _, query = path.partition("?")
    return _UUID.sub(":id", route) + ("?…" if query else "")


class _RedactAccess(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = ("-", args[1], redact_path(args[2]), args[3], args[4])  # no client address either
        return True


_ACCESS_FILTER = _RedactAccess()


def redact_access_log() -> None:
    logging.getLogger("uvicorn.access").addFilter(_ACCESS_FILTER)  # adding it twice is a no-op


class PrivateApiMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1"):
            return await self.app(scope, receive, send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in PRIVATE_HEADERS.items():
                    headers[name] = value
            await send(message)

        declared = Headers(scope=scope).get("content-length", "")
        too_large = declared.isdigit() and int(declared) > MAX_BODY_BYTES
        body, more = bytearray(), True
        while more and not too_large:
            message = await receive()
            if message["type"] != "http.request":
                return None  # client went away
            body += message.get("body", b"")
            more = message.get("more_body", False)
            too_large = len(body) > MAX_BODY_BYTES
        if too_large:
            response = JSONResponse(
                {"code": "PAYLOAD_TOO_LARGE", "message": "Request is too large.", "retryable": False,
                 "requestId": scope.get("state", {}).get("request_id", "unknown")}, status_code=413)
            return await response(scope, receive, private_send)

        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        return await self.app(scope, replay, private_send)

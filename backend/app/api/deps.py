"""Route guards. Dependencies run before request validation errors are raised, so an
unauthenticated or forged request is refused before its input is judged."""

from __future__ import annotations

import hmac

from fastapi import Request

from app.auth import sessions
from app.errors import ApiError


def client_ip(request: Request) -> str:
    # Behind a proxy, run uvicorn with --proxy-headers and --forwarded-allow-ips.
    return request.client.host if request.client else "unknown"


def session_expired() -> ApiError:
    return ApiError(401, "SESSION_EXPIRED", "Sign in again.")


def csrf_failed() -> ApiError:
    return ApiError(403, "CSRF_FAILED", "Refresh the page and try again.")


def guard(audience: str):
    """`audience` as declared in the route table: public, bootstrap, recruiter, candidate, authenticated."""

    async def dependency(request: Request) -> None:
        if audience == "public":
            return
        if request.method == "POST" and request.headers.get("origin") != request.app.state.settings.public_origin:
            raise csrf_failed()
        name = audience
        if audience == "authenticated":  # logout names its audience in the body
            try:
                name = (await request.json())["audience"]
                if name not in sessions.COOKIES:
                    return  # request validation rejects it; the handler never runs
            except (ValueError, KeyError, TypeError):
                return
        found = await sessions.load(request.app.state.db, request, name)
        if found is None:
            raise session_expired()
        session, token = found
        if request.method == "POST" and not hmac.compare_digest(
                request.headers.get("x-csrf-token", "").encode(), sessions.csrf_for(token).encode()):
            raise csrf_failed()
        request.state.session = session

    return dependency

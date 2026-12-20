"""Opaque cookie sessions. Only the token digest is stored.

The CSRF token is an HMAC keyed by the session token, so it can be re-issued on `GET /session`
without storing it, and a database leak reveals neither value.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response

from app.db.repos import find_active

COOKIES = {"bootstrap": "__Host-join", "candidate": "__Host-candidate", "recruiter": "__Host-recruiter"}
TTL = {"bootstrap": timedelta(minutes=30), "candidate": timedelta(hours=24), "recruiter": timedelta(hours=8)}


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_for(token: str) -> str:
    return hmac.new(token.encode(), b"csrf:v1", hashlib.sha256).hexdigest()


async def create(db, audience: str, *, txn=None, **principal) -> tuple[str, dict]:
    token, now = secrets.token_urlsafe(32), datetime.now(UTC)
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # BSON precision
    doc = {"_id": str(uuid.uuid4()), "tokenDigest": digest(token), "audience": audience,
           "createdAt": now, "expiresAt": now + TTL[audience], "revokedAt": None, **principal}
    await db["sessions"].insert_one(doc, session=txn)
    return token, doc


async def load(db, request: Request, audience: str) -> tuple[dict, str] | None:
    """The live session for exactly this audience's cookie, or None."""
    token = request.cookies.get(COOKIES[audience], "")
    if not 20 <= len(token) <= 128 or not token.isascii():
        return None
    doc = await find_active(db, "sessions", {"tokenDigest": digest(token), "audience": audience})
    if doc is None:
        return None
    if audience == "recruiter" and not await db["recruiters"].find_one(
            {"_id": doc["principalId"], "workspaceId": doc["workspaceId"], "active": True}, {"_id": 1}):
        return None
    return doc, token


async def revoke(db, session_id: str) -> bool:
    """True only for the caller that actually revoked it (single use)."""
    result = await db["sessions"].update_one(
        {"_id": session_id, "revokedAt": None}, {"$set": {"revokedAt": datetime.now(UTC)}})
    return result.modified_count == 1


def set_cookie(response: Response, audience: str, token: str) -> None:
    response.set_cookie(COOKIES[audience], token, max_age=int(TTL[audience].total_seconds()),
                        path="/", secure=True, httponly=True, samesite="lax")


def clear_cookie(response: Response, audience: str) -> None:
    response.delete_cookie(COOKIES[audience], path="/", secure=True, httponly=True, samesite="lax")

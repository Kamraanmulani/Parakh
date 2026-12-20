"""Candidate attempt rules shared by HTTP and (later) the voice gateway."""

from __future__ import annotations

from datetime import UTC, datetime

from app.errors import ApiError


async def load_active(db, attempt_id: str, *, txn=None) -> dict:
    """The attempt unless it is gone or due for deletion. Withdrawn ones stay readable as a receipt."""
    attempt = await db["attempts"].find_one({"_id": attempt_id}, session=txn)
    if attempt is None or (attempt.get("purgeAt") and attempt["purgeAt"] <= datetime.now(UTC)):
        raise ApiError(404, "NOT_FOUND", "Not found.")
    return attempt


def require_consent(attempt: dict, settings) -> None:
    """Current accepted notice on an attempt that can still capture speech."""
    if attempt.get("suppressed") or attempt["status"] in ("completed", "withdrawn"):
        raise ApiError(409, "ATTEMPT_CLOSED", "This interview is closed.")
    consent = attempt.get("consent")
    if attempt["status"] not in ("setup", "live") or not consent or consent["choice"] != "accept":
        raise ApiError(403, "CONSENT_REQUIRED", "Accept the notice before continuing.")
    if consent["noticeVersion"] != settings.notice_version:
        raise ApiError(409, "STALE_NOTICE", "The notice changed. Read it again.")

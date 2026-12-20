"""One-use voice tickets bound to a session, attempt, epoch and tab.

The voice gateway calls `spend` on `hello`, inside the transaction that takes the attempt lease.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from app.auth import sessions
from app.db.idempotency import transact
from app.domain.attempts import load_active, require_consent
from app.errors import ApiError

TICKET_TTL = timedelta(seconds=30)


def _conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


async def issue(client, db, settings, session: dict, *, client_id: str, last_epoch: int,
                takeover: bool) -> tuple[str, datetime, int]:
    attempt_id = session["attemptId"]

    async def work(txn):
        now = datetime.now(UTC)
        attempt = await load_active(db, attempt_id, txn=txn)
        require_consent(attempt, settings)
        if attempt.get("deadlineAt") and attempt["deadlineAt"] <= now:
            raise _conflict("DEADLINE_PASSED", "The interview time has ended.")
        if last_epoch != attempt["epoch"]:
            raise _conflict("STALE_EPOCH", "This session moved on. Reload it.")
        if not takeover:
            lease = attempt.get("lease")
            held = lease and lease["until"] > now and lease["clientId"] != client_id
            pending = await db["sessions"].find_one(
                {"attemptId": attempt_id, "ticketDigest": {"$type": "string"}, "ticketExpiresAt": {"$gt": now},
                 "clientId": {"$ne": client_id}}, session=txn)
            if held or pending:
                raise _conflict("TAKEOVER_REQUIRED", "The interview is open in another tab.")
        # Writing the attempt makes this transaction conflict with a concurrent withdrawal.
        await db["attempts"].update_one({"_id": attempt_id}, {"$inc": {"ticketSeq": 1}}, session=txn)
        await db["sessions"].update_many({"attemptId": attempt_id}, {"$unset": {"ticketDigest": ""}}, session=txn)
        ticket, expires = secrets.token_urlsafe(32), now + TICKET_TTL
        updated = await db["sessions"].update_one(
            {"_id": session["_id"], "revokedAt": None},
            {"$set": {"ticketDigest": sessions.digest(ticket), "ticketExpiresAt": expires,
                      "ticketEpoch": attempt["epoch"], "clientId": client_id, "takeover": takeover}}, session=txn)
        if not updated.modified_count:
            raise ApiError(401, "SESSION_EXPIRED", "Sign in again.")
        return ticket, expires, attempt["epoch"]

    return await transact(client, work)


async def spend(db, settings, session: dict, *, ticket: str, attempt_id: str, client_id: str,
                txn) -> tuple[dict, dict]:
    """Spend a ticket inside the caller's transaction. Returns (attempt, session as issued)."""
    spent = await db["sessions"].find_one_and_update(
        {"_id": session["_id"], "attemptId": attempt_id, "clientId": client_id, "revokedAt": None,
         "ticketDigest": sessions.digest(ticket),
         "$expr": {"$and": [{"$gt": ["$ticketExpiresAt", "$$NOW"]}, {"$gt": ["$expiresAt", "$$NOW"]}]}},
        {"$unset": {"ticketDigest": ""}}, session=txn)
    if spent is None:
        raise ApiError(403, "TICKET_INVALID", "Reconnect to continue.")
    attempt = await load_active(db, attempt_id, txn=txn)
    require_consent(attempt, settings)
    if attempt["epoch"] != spent["ticketEpoch"]:
        raise _conflict("STALE_EPOCH", "This session moved on. Reload it.")
    return attempt, spent


async def consume(client, db, settings, session: dict, *, ticket: str, attempt_id: str, client_id: str) -> dict:
    """Spend a ticket and recheck everything it was issued under. Returns the attempt."""

    async def work(txn):
        attempt, _ = await spend(db, settings, session, ticket=ticket, attempt_id=attempt_id,
                                 client_id=client_id, txn=txn)
        return attempt

    return await transact(client, work)

"""Suppression (immediate) and dependent deletion (by the worker) for withdrawal and expiry.

Every step is safe to repeat; the attempt is deleted last so an interrupted purge is retried.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

# Lets a candidate retry a lost withdrawal response before their session is deleted.
PURGE_GRACE = timedelta(minutes=5)
BATCH = 100


async def _suppress(db, attempt: dict, changes: dict, *, txn=None) -> None:
    attempt_id = attempt["_id"]
    update: dict = {"$set": {"suppressed": True, **changes}, "$inc": {"epoch": 1},
                    "$unset": {"lease": "", "pendingPrompt": ""}}
    if attempt.get("evaluation"):
        update["$set"]["evaluation.state"] = "cancelled"
    await db["attempts"].update_one({"_id": attempt_id}, update, session=txn)
    await db["sessions"].update_many({"attemptId": attempt_id}, {"$unset": {"ticketDigest": ""}}, session=txn)
    await db["capacity"].update_one({"_id": "demo"}, {"$pull": {"seats": {"attemptId": attempt_id}}}, session=txn)


async def _audit(db, action: str, attempt_id: str, *, txn=None) -> None:
    await db["audit"].update_one(  # opaque subject only; one row per action
        {"action": action, "subject": attempt_id},
        {"$setOnInsert": {"_id": str(uuid.uuid4()), "at": datetime.now(UTC), "outcome": "ok"}},
        upsert=True, session=txn)


async def withdraw(db, attempt_id: str, *, txn) -> None:
    attempt = await db["attempts"].find_one({"_id": attempt_id}, session=txn)
    if attempt["status"] == "withdrawn":
        return
    now = datetime.now(UTC)
    purge_at = min(attempt.get("purgeAt") or now + PURGE_GRACE, now + PURGE_GRACE)
    await _suppress(db, attempt, {"status": "withdrawn", "endedAt": attempt.get("endedAt") or now,
                                  "purgeAt": purge_at}, txn=txn)
    await _audit(db, "attempt.withdrawn", attempt_id, txn=txn)


async def _purge(db, attempt: dict) -> None:
    attempt_id = attempt["_id"]
    snapshot_id = (attempt.get("snapshot") or {}).get("snapshotId")
    owned = [{"attemptId": attempt_id}] + ([{"snapshotId": snapshot_id}] if snapshot_id else [])
    report_ids = [r["_id"] async for r in db["reports"].find({"$or": owned}, {"_id": 1})]
    decision_ids = [d["_id"] async for d in db["decisions"].find({"reportId": {"$in": report_ids}}, {"_id": 1})]
    await db["request_keys"].delete_many({"resultId": {"$in": decision_ids}})
    await db["decisions"].delete_many({"reportId": {"$in": report_ids}})
    await db["reports"].delete_many({"_id": {"$in": report_ids}})
    for name in ("turns", "events", "sessions"):
        await db[name].delete_many({"attemptId": attempt_id})
    await db["request_keys"].delete_many({"$or": [{"principal": attempt_id}, {"resultId": attempt_id}]})
    if attempt.get("invitationId"):
        await db["invitations"].delete_one({"_id": attempt["invitationId"]})
    await db["capacity"].update_one({"_id": "demo"}, {"$pull": {"seats": {"attemptId": attempt_id}}})
    await _audit(db, "attempt.purged", attempt_id)
    await db["attempts"].delete_one({"_id": attempt_id})


async def sweep(db, retention_days: int, *, now: datetime | None = None) -> int:
    """Suppress and delete everything that is due. Returns the number of attempts purged."""
    now = now or datetime.now(UTC)
    due = await db["attempts"].find({"purgeAt": {"$lte": now}}).limit(BATCH).to_list()
    for attempt in due:
        if not attempt.get("suppressed"):
            await _suppress(db, attempt, {})
        await _purge(db, attempt)
    # Unused links still carry a candidate alias.
    await db["invitations"].delete_many(
        {"redeemedAt": None, "expiresAt": {"$lte": now - timedelta(days=retention_days)}})
    return len(due)

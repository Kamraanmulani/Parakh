"""Durable job claims on attempts.evaluation (single polling worker, no renewal loop)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from pymongo import ASCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

CLAIM_S = 120      # claim expiry
RUN_LIMIT_S = 90   # per-run bound, shorter than the claim
MAX_TRIES = 3      # first run plus two retries


async def claim_job(db: AsyncDatabase, *, synthetic_only: bool, now: datetime | None = None,
                    claim_s: int = CLAIM_S) -> dict | None:
    now = now or (await db.command("hello"))["localTime"]
    query = {
        "suppressed": {"$ne": True},
        "$and": [{"$or": [{"purgeAt": None}, {"purgeAt": {"$exists": False}}, {"purgeAt": {"$gt": now}}]},
                 {"status": "completed"}],
        "evaluation.tries": {"$lt": MAX_TRIES},
        "$or": [
            {"evaluation.state": "queued", "evaluation.runAfter": {"$lte": now}},
            {"evaluation.state": "running", "evaluation.claimUntil": {"$lte": now}},
        ],
    }
    if synthetic_only:
        query["synthetic"] = True
    return await db["attempts"].find_one_and_update(
        query,
        {"$set": {"evaluation.state": "running", "evaluation.claimId": uuid.uuid4().hex,
                  "evaluation.claimUntil": now + timedelta(seconds=claim_s)},
         "$inc": {"evaluation.tries": 1}},
        sort=[("evaluation.runAfter", ASCENDING)], return_document=ReturnDocument.AFTER)


async def finish_job(db: AsyncDatabase, attempt_id: str, claim_id: str, *, now: datetime | None = None) -> bool:
    """Publish only while the claim is still current; a replaced worker's result is dropped."""
    now = now or (await db.command("hello"))["localTime"]
    r = await db["attempts"].update_one(
        {"_id": attempt_id, "evaluation.state": "running", "evaluation.claimId": claim_id,
         "evaluation.claimUntil": {"$gt": now or datetime.now(UTC)}, "suppressed": {"$ne": True},
         "$and": [{"$or": [{"purgeAt": {"$exists": False}}, {"purgeAt": {"$gt": now or datetime.now(UTC)}}]},
                  {"status": "completed"}]},
        {"$set": {"evaluation.state": "done", "evaluation.finishedAt": now or datetime.now(UTC)}})
    return r.modified_count == 1

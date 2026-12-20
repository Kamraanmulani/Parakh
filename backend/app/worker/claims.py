"""Durable job claims on attempts.evaluation (single polling worker, no renewal loop)."""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta

from pymongo import ASCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

CLAIM_S = 120      # claim expiry
RUN_LIMIT_S = 90   # per-run bound, shorter than the claim
MAX_TRIES = 3      # first run plus two retries
RETRY_S = (5, 30)  # before the first and second retry, plus up to as much jitter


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


def held(attempt_id: str, claim_id: str, now: datetime) -> dict:
    """Matches only while this claim is current and the attempt may still be published."""
    return {"_id": attempt_id, "evaluation.state": "running", "evaluation.claimId": claim_id,
            "evaluation.claimUntil": {"$gt": now}, "suppressed": {"$ne": True},
            "$and": [{"$or": [{"purgeAt": {"$exists": False}}, {"purgeAt": {"$gt": now}}]},
                     {"status": "completed"}]}


async def fail_job(db: AsyncDatabase, attempt_id: str, claim_id: str, code: str, *, retry: bool,
                   tries: int) -> None:
    """Give a failed run back to the queue with jitter, or mark it for manual review."""
    now = (await db.command("hello"))["localTime"]
    if retry and tries < MAX_TRIES:
        wait = RETRY_S[tries - 1] * (1 + random.random())
        changes = {"evaluation.state": "queued", "evaluation.runAfter": now + timedelta(seconds=wait)}
    else:
        changes = {"evaluation.state": "failed", "evaluation.finishedAt": now}
    await db["attempts"].update_one(
        {"_id": attempt_id, "evaluation.state": "running", "evaluation.claimId": claim_id},
        {"$set": {**changes, "evaluation.errorCode": code},
         "$unset": {"evaluation.claimId": "", "evaluation.claimUntil": ""}})


async def fail_exhausted(db: AsyncDatabase) -> int:
    """A worker that died on the last try leaves a claim nobody may take: fail it visibly."""
    now = (await db.command("hello"))["localTime"]
    r = await db["attempts"].update_many(
        {"evaluation.state": "running", "evaluation.claimUntil": {"$lte": now},
         "evaluation.tries": {"$gte": MAX_TRIES}},
        {"$set": {"evaluation.state": "failed", "evaluation.errorCode": "WORKER_LOST",
                  "evaluation.finishedAt": now},
         "$unset": {"evaluation.claimId": "", "evaluation.claimUntil": ""}})
    return r.modified_count


async def finish_job(db: AsyncDatabase, attempt_id: str, claim_id: str, *, now: datetime | None = None) -> bool:
    """Publish only while the claim is still current; a replaced worker's result is dropped."""
    now = now or (await db.command("hello"))["localTime"]
    r = await db["attempts"].update_one(
        held(attempt_id, claim_id, now), {"$set": {"evaluation.state": "done", "evaluation.finishedAt": now}})
    return r.modified_count == 1

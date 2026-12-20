"""The one way a live interview ends (S4): finish, natural close and deadline all come here.

One transaction moves `live -> completed`, freezes the manifest, queues the single evaluation
job, appends one event and frees the seat. A withdrawn or suppressed attempt is never completed.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pymongo import ReturnDocument

from app.db.idempotency import transact
from app.db.seeds import NS
from app.errors import ApiError

SWEEP_BATCH = 100


@dataclass
class Receipt:
    attempt_id: str
    ended_at: datetime
    seq: int
    created: bool  # False when an earlier call already ended it


def digest_of(turns: list[dict], exclusions: list[dict]) -> str:
    facts = [[t["_id"], t["speaker"], t["text"], t.get("flags", []), t.get("supersedesId")] for t in turns]
    return hashlib.sha256(
        json.dumps([facts, exclusions], separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _manifest(attempt: dict, turns: list[dict], final_seq: int) -> dict:
    """References to immutable turns, never copies of their text."""
    exclusions = [{"turnId": t["_id"], "reason": "skipped"} for t in turns if "skipped" in t.get("flags", [])]
    lost = list(attempt.get("captureGaps", []))
    if capture := attempt.get("capture"):
        lost.append(capture["promptTurnId"])
    exclusions += [{"turnId": turn_id, "reason": "incomplete_capture"} for turn_id in dict.fromkeys(lost)]
    pending = attempt.get("pendingPrompt")
    if (pending and pending["kind"] not in ("opening", "closing")
            and not any(t.get("parentTurnId") == pending["turnId"] and t["speaker"] == "candidate" for t in turns)):
        exclusions.append({"turnId": pending["turnId"], "reason": "unanswered"})
    return {
        "snapshotId": str(uuid.uuid5(NS, f"snapshot:{attempt['_id']}")), "roleId": attempt["roleId"],
        "finalSeq": final_seq, "turnIds": [t["_id"] for t in turns], "digest": digest_of(turns, exclusions),
        "delivery": [{"turnId": t["_id"], "delivery": t.get("delivery"), "playedSamples": t.get("playedSamples", 0)}
                     for t in turns if t["speaker"] == "interviewer"],
        "corrections": [{"turnId": t["_id"], "supersedesId": t["supersedesId"]}
                        for t in turns if t.get("supersedesId")],
        "exclusions": exclusions,
    }


async def apply(db, attempt_id: str, *, txn, reason: str, retention_days: int, epoch: int | None = None,
                now: datetime | None = None) -> Receipt:
    """Inside the caller's transaction. `epoch` is checked only while the attempt is still live."""
    now = now or datetime.now(UTC)
    attempt = await db["attempts"].find_one({"_id": attempt_id}, session=txn)
    if attempt is None:
        raise ApiError(404, "NOT_FOUND", "Not found.")
    if attempt.get("suppressed"):
        raise ApiError(409, "ATTEMPT_CLOSED", "This interview is closed.")
    if attempt["status"] == "completed":
        return Receipt(attempt_id, attempt["endedAt"], attempt["snapshot"]["finalSeq"], False)
    if attempt["status"] != "live":
        raise ApiError(409, "ATTEMPT_CLOSED", "This interview has not started or is closed.")
    if epoch is not None and epoch != attempt["epoch"]:
        raise ApiError(409, "STALE_EPOCH", "This session moved on. Reload it.")

    lease = attempt.get("lease")
    connected = bool(lease and lease["until"] > now)  # was anyone there when it ended
    deadline = attempt.get("deadlineAt")
    if deadline and deadline <= now:
        reason, now = "deadline", deadline
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # BSON precision
    turns = await db["turns"].find({"attemptId": attempt_id}, session=txn).sort("ordinal", 1).to_list()
    seq = attempt.get("lastSeq", 0) + 1
    changes = {
        "status": "completed", "endedAt": now, "endReason": reason, "endedConnected": connected,
        "snapshot": _manifest(attempt, turns, seq),
        "evaluation": {"state": "queued", "tries": 0, "runAfter": now},
        "purgeAt": now + timedelta(days=retention_days),
    }
    if attempt.get("interview"):
        changes["interview.trigger"] = None
    updated = await db["attempts"].find_one_and_update(
        {"_id": attempt_id, "status": "live", "stateVersion": attempt["stateVersion"]},
        {"$set": changes, "$unset": {"lease": "", "pendingPrompt": "", "capture": ""},
         "$inc": {"lastSeq": 1, "stateVersion": 1}},
        return_document=ReturnDocument.AFTER, session=txn)
    if updated is None:
        raise ApiError(409, "STALE_EPOCH", "This session moved on. Reload it.")
    await db["events"].insert_one(
        {"_id": str(uuid.uuid4()), "attemptId": attempt_id, "workspaceId": attempt["workspaceId"], "seq": seq,
         "eventId": str(uuid.uuid5(NS, f"completed:{attempt_id}")), "type": "attempt.completed", "at": now,
         "epoch": attempt["epoch"], "reason": reason}, session=txn)
    await db["sessions"].update_many({"attemptId": attempt_id}, {"$unset": {"ticketDigest": ""}}, session=txn)
    await db["capacity"].update_one(
        {"_id": "demo"}, {"$pull": {"seats": {"attemptId": attempt_id}}}, session=txn)
    return Receipt(attempt_id, now, seq, True)


async def complete(client, db, attempt_id: str, *, reason: str, retention_days: int,
                   epoch: int | None = None, now: datetime | None = None) -> Receipt:
    async def work(txn):
        return await apply(db, attempt_id, txn=txn, reason=reason, retention_days=retention_days,
                           epoch=epoch, now=now)

    return await transact(client, work)


async def expire_if_due(client, db, attempt: dict, retention_days: int) -> dict:
    """Per-request deadline check. Returns the attempt as it now stands."""
    deadline = attempt.get("deadlineAt")
    if attempt["status"] != "live" or attempt.get("suppressed") or not deadline or deadline > datetime.now(UTC):
        return attempt
    await complete(client, db, attempt["_id"], reason="deadline", retention_days=retention_days)
    return await db["attempts"].find_one({"_id": attempt["_id"]})


async def sweep_expired(client, db, retention_days: int, *, now: datetime | None = None) -> int:
    """Finish interviews whose time ran out with nobody connected. Returns how many ended."""
    now = now or datetime.now(UTC)
    due = await db["attempts"].find(
        {"status": "live", "deadlineAt": {"$lte": now}, "suppressed": {"$ne": True}},
        {"_id": 1}).limit(SWEEP_BATCH).to_list()
    ended = 0
    for attempt in due:
        try:
            receipt = await complete(client, db, attempt["_id"], reason="deadline",
                                     retention_days=retention_days, now=now)
        except ApiError:  # withdrawn or changed meanwhile
            continue
        ended += receipt.created
    return ended

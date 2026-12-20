"""Durable, epoch-fenced writes made on behalf of one admitted socket."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pymongo import ReturnDocument

from app.db.idempotency import transact
from app.domain import tickets
from app.errors import ApiError


class Fenced(Exception):
    """This socket no longer owns the attempt (newer epoch, closed or suppressed)."""


class Expired(Exception):
    """Still the owner, but the interview time ran out before this could be saved."""


class Superseded(Exception):
    """Still the owner, but the state a write was based on has moved on."""


@dataclass
class Admission:
    epoch: int
    last_seq: int
    deadline_at: datetime
    workspace_id: str
    pending_prompt: dict | None
    last_committed_turn_id: str | None


def _event(attempt_id: str, workspace_id: str, seq: int, event_id: str, kind: str, extra: dict) -> dict:
    return {"_id": str(uuid.uuid4()), "attemptId": attempt_id, "workspaceId": workspace_id, "seq": seq,
            "eventId": event_id, "type": kind, "at": datetime.now(UTC), **extra}


async def _take_seat(db, attempt_id: str, epoch: int, limit: int, until: datetime, *,
                     daily_budget: int | None, txn) -> None:
    """Hold a live seat. `daily_budget` is set only for an interview's first start, which is what costs."""
    capacity = await db["capacity"].find_one({"_id": "demo"}, session=txn)
    if capacity is None:
        raise ApiError(503, "UNAVAILABLE", "Temporarily unavailable.", retryable=True)
    now = datetime.now(UTC)
    seats = [s for s in capacity["seats"] if s["expiresAt"] > now and s["attemptId"] != attempt_id]
    if len(seats) >= limit:
        raise ApiError(429, "CAPACITY_FULL", "All interview slots are busy. Try again shortly.", retryable=True)
    seats.append({"attemptId": attempt_id, "epoch": epoch, "expiresAt": until})
    changes = {"seats": seats}
    if daily_budget is not None:
        today = now.date().isoformat()  # UTC
        started = capacity["spentUnits"] if capacity.get("day") == today else 0
        if started >= daily_budget:
            raise ApiError(429, "CAPACITY_FULL", "Today's interview limit is reached. Try again tomorrow.")
        changes |= {"day": today, "spentUnits": started + 1}
    await db["capacity"].update_one({"_id": "demo"}, {"$set": changes}, session=txn)


async def admit(client, db, settings, session: dict, *, attempt_id: str, ticket: str, client_id: str,
                epoch: int, ack: int, lease_s: float, trace: dict) -> Admission:
    """Spend the ticket, take a seat and the lease, and advance the epoch: all or nothing."""

    async def work(txn) -> Admission:
        attempt, spent = await tickets.spend(db, settings, session, ticket=ticket, attempt_id=attempt_id,
                                             client_id=client_id, txn=txn)
        now = datetime.now(UTC)
        if epoch != attempt["epoch"]:
            raise ApiError(409, "STALE_EPOCH", "This session moved on. Reload it.")
        if ack > attempt.get("lastSeq", 0):
            raise ApiError(409, "BAD_ACK", "Reload the session.")
        deadline = attempt.get("deadlineAt")
        if deadline and deadline <= now:
            raise ApiError(409, "DEADLINE_PASSED", "The interview time has ended.")
        lease = attempt.get("lease")
        if lease and lease["until"] > now and lease["clientId"] != client_id and not spent.get("takeover"):
            raise ApiError(409, "TAKEOVER_REQUIRED", "The interview is open in another tab.")
        new_epoch, until = attempt["epoch"] + 1, now + timedelta(seconds=lease_s)
        await _take_seat(db, attempt_id, new_epoch, settings.max_live_sessions, until,
                         daily_budget=None if deadline else settings.demo_daily_budget, txn=txn)
        changes = {"status": "live", "epoch": new_epoch, "lease": {"clientId": client_id, "until": until}}
        if not deadline:  # first start only: the clock never resets
            role = await db["roles"].find_one({"_id": attempt["roleId"]}, {"budgetS": 1}, session=txn)
            started = now.replace(microsecond=now.microsecond // 1000 * 1000)  # BSON precision
            deadline = started + timedelta(seconds=role["budgetS"])
            changes |= {"startedAt": started, "deadlineAt": deadline, "providerMode": settings.provider_mode}
        updated = await db["attempts"].find_one_and_update(
            {"_id": attempt_id, "epoch": attempt["epoch"]},
            {"$set": changes, "$inc": {"lastSeq": 1, "stateVersion": 1}},
            return_document=ReturnDocument.AFTER, session=txn)
        await db["events"].insert_one(
            _event(attempt_id, attempt["workspaceId"], updated["lastSeq"], str(uuid.uuid4()),
                   "session.admitted", {"epoch": new_epoch, **trace}), session=txn)
        return Admission(new_epoch, updated["lastSeq"], deadline, attempt["workspaceId"],
                         updated.get("pendingPrompt"), updated.get("lastCommittedTurnId"))

    return await transact(client, work)


async def append(client, db, *, attempt_id: str, epoch: int, event_id: str, kind: str,
                 extra: dict | None = None, changes: dict | None = None, turn: dict | None = None,
                 turn_update: tuple[str, dict] | None = None, expect: dict | None = None) -> tuple[int, bool]:
    """Append one durable event (and its turn) under this epoch. Returns (eventSeq, was_duplicate).

    A replayed `eventId` or turn `sourceKey` returns the sequence saved the first time.
    """

    async def work(txn) -> tuple[int, bool]:
        prior = await db["events"].find_one({"attemptId": attempt_id, "eventId": event_id}, session=txn)
        if not prior and turn:
            prior = await db["turns"].find_one(
                {"attemptId": attempt_id, "sourceKey": turn["sourceKey"]}, session=txn)
        if prior:
            return prior["seq"], True
        update: dict = {"$inc": {"lastSeq": 1, "stateVersion": 1}}
        if changes:
            update["$set"] = changes
        owned = {"_id": attempt_id, "epoch": epoch, "status": "live", "suppressed": {"$ne": True}}
        guard = dict(expect or {})
        if turn and turn["speaker"] == "candidate":  # speech is saved only with consent and in time
            owned["consent.choice"] = "accept"
            guard["deadlineAt"] = {"$gt": datetime.now(UTC)}
        attempt = await db["attempts"].find_one_and_update(
            {**owned, **guard}, update, return_document=ReturnDocument.AFTER, session=txn)
        if attempt is None:
            if "deadlineAt" in guard and await db["attempts"].find_one(
                    {**owned, "deadlineAt": {"$lte": datetime.now(UTC)}}, {"_id": 1}, session=txn):
                raise Expired
            if expect and await db["attempts"].find_one(owned, {"_id": 1}, session=txn):
                raise Superseded
            raise Fenced
        await db["events"].insert_one(
            _event(attempt_id, attempt["workspaceId"], attempt["lastSeq"], event_id, kind,
                   {"epoch": epoch, **(extra or {})}), session=txn)
        if turn:
            ordinal = await db["turns"].count_documents({"attemptId": attempt_id}, session=txn)
            await db["turns"].insert_one(
                {**turn, "attemptId": attempt_id, "ordinal": ordinal + 1, "seq": attempt["lastSeq"]}, session=txn)
        if turn_update:
            await db["turns"].update_one({"_id": turn_update[0], "attemptId": attempt_id},
                                         {"$set": turn_update[1]}, session=txn)
            # The prompt may have been answered meanwhile: touch it only while it is still pending.
            if "delivery" in turn_update[1]:
                await db["attempts"].update_one(
                    {"_id": attempt_id, "pendingPrompt.turnId": turn_update[0]},
                    {"$set": {"pendingPrompt.delivery": turn_update[1]["delivery"]}}, session=txn)
        return attempt["lastSeq"], False

    return await transact(client, work)


async def renew(db, *, attempt_id: str, epoch: int, session_id: str, notice_version: str, lease_s: float) -> bool:
    """Extend the lease and seat, rechecking ownership, consent and the cookie session."""
    until = datetime.now(UTC) + timedelta(seconds=lease_s)
    if not await db["sessions"].find_one({"_id": session_id, "revokedAt": None}, {"_id": 1}):
        return False
    result = await db["attempts"].update_one(
        {"_id": attempt_id, "epoch": epoch, "status": "live", "suppressed": {"$ne": True},
         "consent.choice": "accept", "consent.noticeVersion": notice_version},
        {"$set": {"lease.until": until}})
    if not result.matched_count:
        return False
    await db["capacity"].update_one(
        {"_id": "demo", "seats": {"$elemMatch": {"attemptId": attempt_id, "epoch": epoch}}},
        {"$set": {"seats.$.expiresAt": until}})
    return True


async def mark_capture(db, *, attempt_id: str, epoch: int, prompt_turn_id: str | None) -> None:
    """Note, without any audio, that speech for this prompt is in memory only. None clears it."""
    change = ({"$set": {"capture": {"promptTurnId": prompt_turn_id, "epoch": epoch}}} if prompt_turn_id
              else {"$unset": {"capture": ""}})
    await db["attempts"].update_one({"_id": attempt_id, "epoch": epoch, "status": "live"}, change)


async def lose_capture(db, *, attempt_id: str, epoch: int, prompt_turn_id: str) -> None:
    """A marked answer never got saved: remember the gap so it is excluded, and clear the marker."""
    await db["attempts"].update_one(
        {"_id": attempt_id, "epoch": epoch, "status": "live"},
        {"$addToSet": {"captureGaps": prompt_turn_id}, "$unset": {"capture": ""}})


async def release(db, *, attempt_id: str, epoch: int) -> None:
    """Free the lease and seat, only if they are still this socket's."""
    await db["attempts"].update_one({"_id": attempt_id, "epoch": epoch}, {"$unset": {"lease": ""}})
    await db["capacity"].update_one({"_id": "demo"}, {"$pull": {"seats": {"attemptId": attempt_id, "epoch": epoch}}})

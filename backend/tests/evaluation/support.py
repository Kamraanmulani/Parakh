"""A completed fictional interview in the test database, and a scripted (mocked) model."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from app.db.seeds import WORKSPACE_ID, presets
from app.domain.completion import _manifest

FULL = presets()[1]
CACHE, API, UI = (c["criterionId"] for c in FULL["criteria"])
ANSWER = "The price cache expires every five minutes."
STALE = "If the price changes during those five minutes, buyers may still see the old price until expiry."
API_A = "I would use cursor pagination, stable ordering and versioning with idempotency keys."
UI_A = "First I profile the list, then I memoize the rows that rerender."
ANSWERS = [(CACHE, ANSWER), (CACHE, STALE), (API, API_A), (UI, UI_A)]


def _now() -> datetime:
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def seed(db, answers=ANSWERS, *, capture_gap: str | None = None, flags: dict | None = None,
         supersedes: dict | None = None, probe: str | None = None) -> dict:
    """Insert one completed attempt with a queued job. `answers` is [(criterionId, text)].

    `supersedes` maps an answer index to the one it corrects; `probe` follows up the first cache answer.
    """
    attempt_id, at = str(uuid.uuid4()), _now()
    turns: list[dict] = []

    def add(speaker, kind, text, parent=None, turn_flags=()):
        ordinal = len(turns) + 1
        turns.append({
            "_id": str(uuid.uuid4()), "attemptId": attempt_id, "ordinal": ordinal,
            "sourceKey": f"{attempt_id}:{ordinal}", "seq": ordinal, "speaker": speaker, "kind": kind,
            "parentTurnId": parent, "text": text, "startMs": ordinal * 1000, "endMs": ordinal * 1000 + 500,
            "flags": list(turn_flags), "delivery": "complete" if speaker == "interviewer" else None,
            "supersedesId": None})
        return turns[-1]["_id"]

    prompts, said, probe_id = {}, {}, None
    for criterion in FULL["criteria"]:
        cid = criterion["criterionId"]
        prompts[cid] = add("interviewer", "core", criterion["coreQuestion"])
        parent = prompts[cid]
        for index, (owner, text) in enumerate(answers):
            if owner == cid:
                said[index] = add("candidate", "answer", text, parent, (flags or {}).get(index, ()))
                if probe and cid == CACHE and probe_id is None:
                    probe_id = parent = add("interviewer", "probe", probe, said[index])
    for later, earlier in (supersedes or {}).items():
        turn = next(t for t in turns if t["_id"] == said[later])
        turn.update(supersedesId=said[earlier], kind="correction")
    attempt = {
        "_id": attempt_id, "workspaceId": WORKSPACE_ID, "roleId": FULL["_id"], "status": "completed",
        "createdAt": at, "startedAt": at - timedelta(minutes=10), "endedAt": at, "invitationId": str(uuid.uuid4()),
        "purgeAt": at + timedelta(days=7), "epoch": 1, "lastSeq": len(turns) + 1, "stateVersion": 1,
        "consent": {"noticeVersion": "v1", "choice": "accept", "decidedAt": at},
        "captureGaps": [prompts[capture_gap]] if capture_gap else [],
        "evaluation": {"state": "queued", "tries": 0, "runAfter": at - timedelta(seconds=1)}}
    attempt["snapshot"] = _manifest(attempt, turns, attempt["lastSeq"])
    db.attempts.insert_one(attempt)
    db.turns.insert_many(turns)
    db.events.insert_one({
        "_id": str(uuid.uuid4()), "attemptId": attempt_id, "workspaceId": WORKSPACE_ID, "seq": 1,
        "eventId": "decision-1", "type": "question", "at": at, "turnId": prompts[CACHE], "criterionId": CACHE,
        "reasonCode": "CORE", "gapCode": None, "remainingS": 900})
    if probe_id:
        db.events.insert_one({
            "_id": str(uuid.uuid4()), "attemptId": attempt_id, "workspaceId": WORKSPACE_ID, "seq": 2,
            "eventId": "decision-2", "type": "question", "at": at, "turnId": probe_id, "criterionId": CACHE,
            "reasonCode": "PROBE_STALE_READ", "gapCode": "STALE_READ_WINDOW", "remainingS": 700})
    db.invitations.insert_one({"_id": attempt["invitationId"], "digest": str(uuid.uuid4()), "roleId": FULL["_id"],
                               "workspaceId": WORKSPACE_ID, "candidateAlias": "Zed Quill",
                               "expiresAt": at + timedelta(days=1), "attemptId": attempt_id})
    return {**attempt, "turns": turns, "prompts": prompts}


def data_of(payload: str) -> dict:
    return json.loads(payload.split("<evaluation_data>\n")[1].split("\n</evaluation_data>")[0])


def rating(cid: str, level: int | None, cites: list[tuple[str, str]] = (), *, gaps=(), follow_up=None) -> dict:
    """`cites` is [(turnId, quote)]; one claim per citation."""
    claims = [{"key": f"{cid}:{n}", "text": f"States {quote!r}.", "evidence": [{"turnId": turn, "quote": quote}]}
              for n, (turn, quote) in enumerate(cites)]
    return {"criterionId": cid, "status": "insufficient_evidence" if level is None else "supported",
            "level": level, "claims": claims, "gaps": list(gaps), "followUp": follow_up}


def cite(data: dict, cid: str, quote: str) -> tuple[str, str]:
    """The supplied turn of this criterion that holds `quote`."""
    criterion = next(c for c in data["criteria"] if c["criterionId"] == cid)
    return next(t["turnId"] for t in criterion["candidateTurns"] if quote in t["text"]), quote


def full_support(data: dict) -> dict:
    """Levels 2, 3, 1: 70.00 over weights 4000, 3500, 2500."""
    return {"ratings": [
        rating(CACHE, 2, [cite(data, CACHE, "five minutes, buyers may still see the old price until expiry")]),
        rating(API, 3, [cite(data, API, "cursor pagination"), cite(data, API, "idempotency keys")]),
        rating(UI, 1, [cite(data, UI, "memoize the rows")])]}


def agree(data: dict, *, verdict: str = "supported", level: bool = True) -> dict:
    return {"criteria": [{
        "criterionId": c["criterionId"], "levelSupported": level,
        "checks": [{"key": claim["key"], "verdict": verdict, "reasonCode": "checked"} for claim in c["claims"]]}
        for c in data["criteria"]]}


class Scripted:
    """A mocked grader and verifier. `before(name)` runs as the request would be in flight."""

    model_id = "scripted-model"

    def __init__(self, grade=full_support, verify=agree, before=None):
        self.grade, self.verify, self.before, self.calls = grade, verify, before, []

    async def ask(self, payload: str, name: str) -> str:
        self.calls.append((name, payload))
        if self.before:
            await self.before(name)
        out = (self.grade if name == "Grades" else self.verify)(data_of(payload))
        return out if isinstance(out, str) else json.dumps(out)

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

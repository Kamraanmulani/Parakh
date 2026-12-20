"""One evaluation job: check, grade, verify, then publish once under the claim (S1, S2, S7).

A model only proposes. Code decides which words may be cited, which claims survive, coverage and
score. Publication happens in one transaction that loses to withdrawal and to a newer claim.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Protocol

from app.db.idempotency import transact
from app.db.seeds import NS
from app.domain.completion import digest_of
from app.evaluation import citations, grader, scoring, verifier
from app.providers.openai import DecisionError, respond
from app.providers.usage import METER
from app.worker.claims import RUN_LIMIT_S, fail_job, held

log = logging.getLogger("app.evaluation")

PROMPT_VERSION = "eval-v1"
VALIDATION_VERSION = "citations-v1"  # change with any change to the rules in this package
MAX_OUTPUT_TOKENS = 8000
OFFLINE_MODEL = "none"
_REQUESTS = {"Grades": (grader.INSTRUCTION, grader.Grades),
             "Verdicts": (verifier.INSTRUCTION, verifier.Verdicts)}


class Model(Protocol):
    model_id: str

    async def ask(self, payload: str, name: str) -> str:
        """Raw JSON for the output called `name`, under that output's own instruction."""


class OpenAIModel:
    def __init__(self, http, api_key: str, model: str, timeout_s: float):
        self.model_id, self._http, self._key, self._timeout = model, http, api_key, timeout_s

    async def ask(self, payload: str, name: str) -> str:
        instruction, output = _REQUESTS[name]
        return await respond(self._http, self._key, model=self.model_id, instructions=instruction,
                             payload=payload, name=name.lower(), schema=output.model_json_schema(),
                             max_output_tokens=MAX_OUTPUT_TOKENS, timeout_s=self._timeout)


class Unpublishable(Exception):
    """The record itself is wrong: retrying cannot help."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Withdrawn(Exception):
    """No longer ours to evaluate: claim lost, withdrawn or purged. Discard silently."""


def config_hash(model_id: str, criteria: list[dict]) -> str:
    rubric = [[c["criterionId"], c["name"], c["weightBp"], c["anchors"], c["coreQuestion"]] for c in criteria]
    parts = [model_id, rubric, PROMPT_VERSION, VALIDATION_VERSION,
             *([instruction, output.model_json_schema()] for instruction, output in _REQUESTS.values())]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def _still_held(db, attempt_id: str, claim_id: str) -> dict:
    """Checked before spending anything: claim, completion, consent and suppression."""
    now = (await db.command("hello"))["localTime"]
    attempt = await db["attempts"].find_one({**held(attempt_id, claim_id, now), "consent.choice": "accept"})
    if attempt is None:
        raise Withdrawn
    return attempt


async def _load(db, attempt: dict) -> tuple[dict, list[dict], list[dict]]:
    snapshot = attempt.get("snapshot")
    if not snapshot:
        raise Unpublishable("SNAPSHOT_MISSING")
    role = await db["roles"].find_one({"_id": snapshot["roleId"], "workspaceId": attempt["workspaceId"]})
    if role is None:
        raise Unpublishable("ROLE_MISSING")
    found = {t["_id"]: t async for t in db["turns"].find(
        {"_id": {"$in": snapshot["turnIds"]}, "attemptId": attempt["_id"]})}
    turns = [found[i] for i in snapshot["turnIds"] if i in found]
    if len(turns) != len(snapshot["turnIds"]) or digest_of(turns, snapshot["exclusions"]) != snapshot["digest"]:
        raise Unpublishable("SNAPSHOT_MISMATCH")
    decisions = await db["events"].find(
        {"attemptId": attempt["_id"], "reasonCode": {"$exists": True}, "seq": {"$lte": snapshot["finalSeq"]}}
    ).sort("seq", 1).to_list()
    return role, turns, decisions


def _evidence(turn: dict, start: int, end: int, superseded: dict[str, str]) -> dict:
    flags = list(turn.get("flags", [])) + (["superseded"] if turn["_id"] in superseded else [])
    return {"turnId": turn["_id"], "startCp": start, "endCp": end, "quote": turn["text"][start:end],
            "startMs": turn.get("startMs"), "endMs": turn.get("endMs"), "flags": flags}


def _cited(claim: grader.GradedClaim, criterion_id: str, data: citations.Material) -> dict | None:
    """The claim with server-resolved evidence, or None if any citation does not hold."""
    evidence = []
    for cite in claim.evidence:
        turn = data.answers.get(cite.turnId)
        if turn is None or data.criterion_of[cite.turnId] != criterion_id:
            return None
        if not (span := citations.locate(turn["text"], cite.quote)):
            return None
        evidence.append(_evidence(turn, *span, data.superseded))
    if not evidence or not claim.text.strip():
        return None
    return {"key": claim.key, "text": claim.text.strip(), "evidence": evidence}


async def assess(model: Model | None, criteria: list[dict], data: citations.Material, names: tuple[str, ...],
                 recheck) -> list[dict]:
    """One rating per criterion, in rubric order. `recheck()` runs before every spend."""
    ids = [c["criterionId"] for c in criteria]
    masked = [{**t, "text": citations.redact(t["text"], names)} for t in data.answers.values()]

    async def ask(payload: str, name: str) -> str:
        await recheck()
        return await model.ask(payload, name)

    grades: dict[str, grader.GradedRating] = {}
    if model and masked:
        result = await grader.structured(
            ask, grader.Grades,
            grader.payload(criteria, data.questions, masked, data.criterion_of, data.superseded, data.gaps),
            lambda g: grader.check(g, ids))
        grades = {r.criterionId: r for r in result.ratings}

    proposed: dict[str, list[dict]] = {}
    rejected: set[str] = set()
    for cid, rating in grades.items():
        if rating.status != "supported":
            continue
        claims = [cited for claim in rating.claims if (cited := _cited(claim, cid, data))]
        if len(claims) < len(rating.claims):
            rejected.add(cid)
        if claims:
            proposed[cid] = claims

    verdicts: dict[str, verifier.CriterionCheck] = {}
    if proposed:
        entries = [{
            "criterionId": c["criterionId"], "anchors": dict(enumerate(c["anchors"])),
            "proposedLevel": grades[c["criterionId"]].level,
            "claims": [{"key": claim["key"], "text": citations.redact(claim["text"], names),
                        "evidence": [{"turnId": e["turnId"], "quote": e["quote"]} for e in claim["evidence"]]}
                       for claim in proposed[c["criterionId"]]],
            "answers": [grader.statement(t, data.superseded) for t in masked
                        if data.criterion_of[t["_id"]] == c["criterionId"]],
        } for c in criteria if c["criterionId"] in proposed]
        keys = {cid: [claim["key"] for claim in claims] for cid, claims in proposed.items()}
        checked = await grader.structured(ask, verifier.Verdicts, verifier.payload(entries),
                                          lambda v: verifier.check(v, keys))
        verdicts = {c.criterionId: c for c in checked.criteria}

    ratings = []
    for criterion in criteria:
        cid = criterion["criterionId"]
        grade, verdict = grades.get(cid), verdicts.get(cid)
        passed = {c.key for c in verdict.checks if c.verdict == "supported"} if verdict else set()
        claims = [c for c in proposed.get(cid, []) if c["key"] in passed]
        supported = bool(claims and verdict and verdict.levelSupported)
        gaps = list(data.gaps.get(cid, []))
        gaps += [g.strip() for g in (grade.gaps if grade else []) if g.strip()]
        if cid in rejected or len(claims) < len(proposed.get(cid, [])):
            gaps.append("Some statements could not be verified against the transcript and were removed.")
        if not supported:
            if not model:
                gaps.append("Automatic grading is off (fixture mode). Review the transcript.")
            elif not any(data.criterion_of[t["_id"]] == cid for t in masked):
                gaps.append("No saved answer can be assessed for this criterion.")
            elif grade and grade.status == "supported":
                gaps.append("The verified statements do not establish a level.")
            elif not gaps:
                gaps.append("The answers do not show enough to apply an anchor.")
        follow_up = (grade.followUp or "").strip() if grade else ""
        ratings.append({
            "criterionId": cid, "name": criterion["name"], "weightBp": criterion["weightBp"],
            "anchors": criterion["anchors"], "status": "supported" if supported else "insufficient_evidence",
            "level": grade.level if supported else None, "claims": claims, "gaps": list(dict.fromkeys(gaps)),
            "followUp": follow_up or (None if supported else criterion["coreQuestion"])})
    return ratings


def _actions(decisions: list[dict], turn_ids: set[str]) -> list[dict]:
    return [{"turnId": e["turnId"], "criterionId": e["criterionId"], "reasonCode": e["reasonCode"],
             "gapCode": e.get("gapCode"), "remainingS": max(0, int(e.get("remainingS") or 0))}
            for e in decisions if e.get("turnId") in turn_ids and e.get("criterionId")]


async def publish(client, db, attempt: dict, claim_id: str, report: dict) -> bool:
    """One transaction: the claim still holds, the report is inserted once and the job is done."""

    async def work(txn) -> bool:
        now = (await db.command("hello"))["localTime"]
        marked = await db["attempts"].update_one(  # also conflicts with a concurrent withdrawal
            {**held(attempt["_id"], claim_id, now), "consent.choice": "accept",
             "snapshot.digest": attempt["snapshot"]["digest"]},
            {"$set": {"evaluation.state": "done", "evaluation.finishedAt": now,
                      "evaluation.configHash": report["configHash"],
                      "publication": {"reportId": report["_id"], "at": now}},
             "$unset": {"evaluation.errorCode": ""}},
            session=txn)
        if not marked.modified_count:
            return False
        await db["reports"].update_one(
            {"snapshotId": report["snapshotId"], "configHash": report["configHash"]},
            {"$setOnInsert": {**report, "createdAt": now}}, upsert=True, session=txn)
        await db["audit"].update_one(
            {"action": "report.published", "subject": attempt["_id"]},
            {"$setOnInsert": {"_id": str(uuid.uuid4()), "at": datetime.now(UTC), "outcome": "ok"}},
            upsert=True, session=txn)
        return True

    return await transact(client, work)


async def evaluate(client, db, job: dict, model: Model | None) -> bool:
    """Run one claimed job. True when a report was published."""
    attempt_id, claim_id = job["_id"], job["evaluation"]["claimId"]
    attempt = await _still_held(db, attempt_id, claim_id)
    role, turns, decisions = await _load(db, attempt)
    criteria, snapshot = role["criteria"], attempt["snapshot"]
    data = citations.material(criteria, turns, decisions, snapshot["exclusions"])
    invitation = await db["invitations"].find_one({"_id": attempt.get("invitationId")}, {"candidateAlias": 1})
    alias = (invitation or {}).get("candidateAlias") or ""

    async def recheck() -> None:
        await _still_held(db, attempt_id, claim_id)

    ratings = await assess(model, criteria, data, (alias, *alias.split()), recheck)
    coverage, overall = scoring.score(ratings)
    model_id = model.model_id if model else OFFLINE_MODEL
    digest = config_hash(model_id, criteria)
    report = {
        "_id": str(uuid.uuid5(NS, f"report:{snapshot['snapshotId']}:{digest}")), "attemptId": attempt_id,
        "workspaceId": attempt["workspaceId"], "snapshotId": snapshot["snapshotId"], "configHash": digest,
        "roleVersionId": role["_id"], "transcriptVersion": snapshot["digest"], "modelId": model_id,
        "promptVersion": PROMPT_VERSION, "status": "ready" if overall is not None else "needs_review",
        "coverageBp": coverage, "overall": overall, "ratings": ratings,
        "actions": _actions(decisions, set(snapshot["turnIds"]))}
    return await publish(client, db, attempt, claim_id, report)


async def run_job(client, db, job: dict, model: Model | None, *, limit_s: float = RUN_LIMIT_S) -> bool:
    """`evaluate` within the run limit. Failures go back to the queue or to manual review."""
    attempt_id, claim_id, tries = job["_id"], job["evaluation"]["claimId"], job["evaluation"]["tries"]
    code, retry = "EVALUATION_FAILED", True
    spent: dict = {}
    METER.set(spent)
    try:
        async with asyncio.timeout(limit_s):
            return await evaluate(client, db, job, model)
    except Withdrawn:
        return False
    except Unpublishable as exc:
        code, retry = exc.code, False
    except TimeoutError:
        code = "EVALUATION_TIMEOUT"
    except DecisionError as exc:
        code = f"MODEL_{exc}".upper()
    except grader.BadOutput:
        code = "MODEL_OUTPUT_INVALID"
    except Exception as exc:  # noqa: BLE001  # any other fault is bounded by the retry cap
        log.error("evaluation %s", type(exc).__name__)
    finally:
        if spent:
            names = {"llmCalls": "evalCalls", "inputTokens": "evalInputTokens", "outputTokens": "evalOutputTokens"}
            await db["attempts"].update_one(
                {"_id": attempt_id, "suppressed": {"$ne": True}},
                {"$inc": {f"usage.{names[k]}": v for k, v in spent.items()}})
    log.warning("evaluation failed code=%s try=%s", code, tries)
    await fail_job(db, attempt_id, claim_id, code, retry=retry, tries=tries)
    return False

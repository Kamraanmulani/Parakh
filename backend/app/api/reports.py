"""The recruiter's review: report, transcript context and human decisions (S1, S2, S6, S7).

Everything is scoped to the signed-in workspace, and withdrawn or expired records do not exist
here. The machine report is never changed: a decision and its overrides are appended beside it.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request
from pydantic import TypeAdapter

from app.db import idempotency
from app.db.repos import find_owned
from app.errors import ApiError
from app.models import contracts as m

POLL_MS = 3000
REPORT = TypeAdapter(m.Report)
PUBLISHED = ("attemptId", "snapshotId", "status", "roleVersionId", "transcriptVersion", "modelId", "promptVersion",
             "coverageBp", "overall", "ratings", "actions")


def not_found(message: str = "Not found.") -> ApiError:
    return ApiError(404, "NOT_FOUND", message)


def invalid(path: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", "Invalid request.", fields=[{"path": path, "message": "Invalid value."}])


def visible(attempt: dict) -> bool:
    """Withdrawn and purge-due content is gone before the worker deletes it."""
    purge_at = attempt.get("purgeAt")
    return not attempt.get("suppressed") and not (purge_at and purge_at <= datetime.now(UTC))


async def _completed(request: Request, attempt_id: str) -> dict:
    attempt = await find_owned(request.app.state.db, "attempts", attempt_id, request.state.session["workspaceId"])
    if not visible(attempt) or attempt["status"] != "completed":
        raise not_found("There is no report for this interview.")
    return attempt


def _decision(doc: dict) -> dict:
    return {k: doc[k] for k in ("revision", "outcome", "reason", "overrides", "reviewerId", "createdAt")}


async def _latest_report(db, attempt: dict) -> dict | None:
    return await db["reports"].find_one(
        {"snapshotId": (attempt.get("snapshot") or {}).get("snapshotId"), "attemptId": attempt["_id"]},
        sort=[("createdAt", -1), ("_id", -1)])


async def get_report(request: Request, id: UUID, **_) -> m.Report:
    db = request.app.state.db
    attempt = await _completed(request, str(id))
    report = await _latest_report(db, attempt)
    if report is None:
        state = (attempt.get("evaluation") or {}).get("state")
        if state == "failed":
            return m.FailedReport(attemptId=attempt["_id"], status="failed", code="EVALUATION_FAILED",
                                  message="Automatic evaluation failed. Review the transcript manually.")
        return m.PendingReport(attemptId=attempt["_id"], status="pending", retryAfterMs=POLL_MS)
    decisions = [_decision(d) async for d in db["decisions"].find({"reportId": report["_id"]}).sort("revision", 1)]
    body = {**{k: report[k] for k in PUBLISHED}, "reportId": report["_id"], "decisions": decisions,
            "revision": decisions[-1]["revision"] if decisions else 0}
    # Stored dates and IDs are validated the same way as on the wire.
    return REPORT.validate_json(json.dumps(body, default=lambda v: v.isoformat()))


def _cursor(snapshot_id: str, index: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([snapshot_id, index]).encode()).decode()


def _cursor_index(cursor: str, snapshot_id: str) -> int:
    try:
        if len(cursor) > 256:
            raise ValueError
        owner, index = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if owner != snapshot_id or type(index) is not int or index < 0:
            raise ValueError
    except (ValueError, TypeError):
        raise invalid("query.cursor") from None
    return index


async def list_turns(request: Request, id: UUID, snapshotId: UUID, aroundTurnId: UUID | None,
                     cursor: str | None, limit: int, **_) -> m.Page[m.Turn]:
    db = request.app.state.db
    attempt = await _completed(request, str(id))
    snapshot = attempt.get("snapshot") or {}
    if snapshot.get("snapshotId") != str(snapshotId):
        raise not_found()
    ids, start = snapshot["turnIds"], 0  # only the frozen turns, in ordinal order
    if cursor is not None:
        if aroundTurnId is not None:
            raise invalid("query.cursor")
        start = _cursor_index(cursor, str(snapshotId))
    elif aroundTurnId is not None:
        if str(aroundTurnId) not in ids:
            raise not_found()
        start = max(0, ids.index(str(aroundTurnId)) - limit // 2)
    window = ids[start:start + limit]
    found = {t["_id"]: t async for t in db["turns"].find({"_id": {"$in": window}, "attemptId": attempt["_id"]})}
    items = [m.Turn(turnId=t["_id"], parentTurnId=t.get("parentTurnId"), supersedesId=t.get("supersedesId"),
                    flags=t.get("flags", []), delivery=t.get("delivery"), startMs=t.get("startMs"),
                    endMs=t.get("endMs"), **{k: t[k] for k in ("ordinal", "speaker", "kind", "text")})
             for i in window if (t := found.get(i))]
    end = start + len(window)
    return m.Page[m.Turn](items=items, nextCursor=_cursor(str(snapshotId), end) if end < len(ids) else None)


def _check(report: dict, body: m.DecisionInput) -> None:
    ratings = {r["criterionId"]: r for r in report["ratings"]}
    seen = [str(o.criterionId) for o in body.overrides]
    if len(seen) != len(set(seen)) or not set(seen) <= set(ratings):
        raise invalid("body.overrides")
    has_gaps = any(r["gaps"] or r["status"] != "supported" for r in ratings.values())
    if has_gaps and not body.acknowledgeGaps:
        raise invalid("body.acknowledgeGaps")


async def record_decision(request: Request, id: UUID, body: m.DecisionInput, idempotency_key: UUID, **_) -> m.Decision:
    state, session, report_id = request.app.state, request.state.session, str(id)
    db, reviewer = state.db, session["principalId"]
    report = await db["reports"].find_one({"_id": report_id, "workspaceId": session["workspaceId"]})
    if report is None:
        raise not_found()
    attempt = await _completed(request, report["attemptId"])

    async def create(txn, decision_id: str) -> None:
        now = datetime.now(UTC).replace(microsecond=0)
        # Writing the attempt makes a concurrent withdrawal conflict with this decision.
        live = await db["attempts"].update_one(
            {"_id": attempt["_id"], "suppressed": {"$ne": True}, "status": "completed"},
            {"$set": {"lastDecisionAt": now}}, session=txn)
        current = await _latest_report(db, attempt)
        if not live.matched_count or current is None:
            raise not_found()
        latest = await db["decisions"].find_one({"reportId": report_id}, sort=[("revision", -1)], session=txn)
        revision = latest["revision"] if latest else 0
        if body.expectedRevision != revision or current["_id"] != report_id:
            raise ApiError(409, "REVISION_CONFLICT", "Another decision was saved first.")
        _check(report, body)
        await db["decisions"].insert_one(
            {"_id": decision_id, "reportId": report_id, "attemptId": attempt["_id"],
             "workspaceId": session["workspaceId"], "revision": revision + 1, "reviewerId": reviewer,
             "createdAt": now, **body.model_dump(mode="json", exclude={"expectedRevision", "acknowledgeGaps"}),
             "acknowledgedGaps": body.acknowledgeGaps}, session=txn)
        await db["audit"].insert_one(
            {"_id": str(uuid.uuid4()), "action": "decision.recorded", "subject": attempt["_id"],
             "actor": reviewer, "reportId": report_id, "requestId": request.state.request_id, "at": now,
             "outcome": "ok"}, session=txn)

    decision_id = await idempotency.run_once(
        state.mongo, db, principal=reviewer, route="recordDecision", key=str(idempotency_key),
        digest=idempotency.fingerprint({"reportId": report_id, **body.model_dump(mode="json")}), create=create)
    saved = await db["decisions"].find_one({"_id": decision_id})
    return m.Decision.model_validate_json(json.dumps(_decision(saved), default=lambda v: v.isoformat()))

"""Recruiter attempts list, filtered and scoped to the signed-in workspace."""

from __future__ import annotations

from uuid import UUID

from fastapi import Request

from app.api.pagination import page
from app.db.repos import find_owned
from app.models import contracts as m


def _report_status(attempt: dict, report: dict | None) -> str | None:
    if attempt["status"] != "completed":
        return None
    if report:
        return "ready" if report.get("overall") is not None else "needs_review"
    return "failed" if attempt.get("evaluation", {}).get("state") == "failed" else "pending"


async def _by_id(collection, query: dict) -> dict:
    return {d["_id"]: d async for d in collection.find(query)}


async def list_attempts(request: Request, cursor: str | None, limit: int, roleId: UUID | None,
                        status: str | None, **_) -> m.Page[m.AttemptSummary]:
    db, workspace = request.app.state.db, request.state.session["workspaceId"]
    query: dict = {"workspaceId": workspace,  # purge-due rows are hidden even before the worker runs
                   "$expr": {"$or": [{"$eq": [{"$ifNull": ["$purgeAt", None]}, None]},
                                     {"$gt": ["$purgeAt", "$$NOW"]}]}}
    if roleId is not None:
        await find_owned(db, "roles", str(roleId), workspace)
        query["roleId"] = str(roleId)
    if status is not None:
        query["status"] = status
    docs, next_cursor = await page(db["attempts"], query, cursor, limit)

    roles = await _by_id(db["roles"], {"_id": {"$in": [d["roleId"] for d in docs]}, "workspaceId": workspace})
    visible = [d for d in docs if not d.get("suppressed")]  # withdrawn content is never joined
    invitations = await _by_id(db["invitations"],
                               {"_id": {"$in": [d["invitationId"] for d in visible if d.get("invitationId")]}})
    snapshots = [d["snapshot"]["snapshotId"] for d in visible if d.get("snapshot")]
    reports = {r["snapshotId"]: r async for r in
               db["reports"].find({"snapshotId": {"$in": snapshots}}).sort([("createdAt", 1), ("_id", 1)])}
    decisions = {d["reportId"]: d["outcome"] async for d in
                 db["decisions"].find({"reportId": {"$in": [r["_id"] for r in reports.values()]}})
                 .sort("revision", 1)}

    items = []
    for doc in docs:
        hidden = bool(doc.get("suppressed"))
        report = None if hidden else reports.get(doc.get("snapshot", {}).get("snapshotId"))
        items.append(m.AttemptSummary(
            attemptId=doc["_id"], roleId=doc["roleId"], title=roles.get(doc["roleId"], {}).get("title", ""),
            candidateAlias=None if hidden else invitations.get(doc.get("invitationId"), {}).get("candidateAlias"),
            status=doc["status"], reportStatus=None if hidden else _report_status(doc, report),
            startedAt=doc.get("startedAt"), endedAt=doc.get("endedAt"),
            decision=decisions.get(report["_id"]) if report else None))
    return m.Page[m.AttemptSummary](items=items, nextCursor=next_cursor)

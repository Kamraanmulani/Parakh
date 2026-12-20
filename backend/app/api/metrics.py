"""The reviewer's timing inspector and operational totals (S8), scoped to their workspace.

Totals carry counts and durations only: no IDs, names or speech. Interviews recorded under the
other provider mode are left out, so scripted and live runs are never mixed in one percentile.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request

from app.api.reports import not_found, visible
from app.db.repos import find_owned
from app.errors import ApiError
from app.metrics import aggregate as agg
from app.models import contracts as m

DEFAULT_WINDOW, MAX_WINDOW = timedelta(hours=24), timedelta(days=7)
ROW_FIELDS = tuple(m.Timing.model_fields)
OLD_DEFINITIONS = ("audibleMs", "interruptMs")


def _window(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    end = end or datetime.now(UTC)
    start = start or end - DEFAULT_WINDOW
    if not timedelta() < end - start <= MAX_WINDOW:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid request.",
                       fields=[{"path": "query.from", "message": "Choose an interval of up to seven days."}])
    return start, end


def _mode(attempt: dict, current: str) -> str:
    # Interviews saved before modes were recorded are taken to be the running one.
    return attempt.get("providerMode") or current


async def _grouped(collection, attempt_ids: list[str], order: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    async for doc in collection.find({"attemptId": {"$in": attempt_ids}}).sort(order, 1):
        out.setdefault(doc["attemptId"], []).append(doc)
    return out


def _comparable(events: list[dict], attempt: dict) -> list[dict]:
    """Interviews saved before `providerMode` timed `audibleMs` from the question's arrival and
    `interruptMs` from a speech onset that could predate the interruption. Both are left out."""
    if attempt.get("providerMode"):
        return events
    return [{**e, "telemetry": {k: None if k in OLD_DEFINITIONS else v for k, v in e["telemetry"].items()}}
            if "telemetry" in e else e for e in events]


async def get_timings(request: Request, id: UUID, **_) -> m.Timings:
    db, settings = request.app.state.db, request.app.state.settings
    attempt = await find_owned(db, "attempts", str(id), request.state.session["workspaceId"])
    if not visible(attempt):
        raise not_found()
    events = (await _grouped(db["events"], [attempt["_id"]], "seq")).get(attempt["_id"], [])
    events = _comparable(events, attempt)
    turns = (await _grouped(db["turns"], [attempt["_id"]], "ordinal")).get(attempt["_id"], [])
    rows = agg.response_turns(events, turns, datetime.now(UTC))
    return m.Timings(attemptId=attempt["_id"], providerMode=_mode(attempt, settings.provider_mode),
                     turns=[m.Timing(**{k: row[k] for k in ROW_FIELDS}) for row in rows])


async def get_analytics(request: Request, from_: datetime | None, to: datetime | None, **_) -> m.Analytics:
    db, mode = request.app.state.db, request.app.state.settings.provider_mode
    workspace = request.state.session["workspaceId"]
    start, end = _window(from_, to)
    now = datetime.now(UTC)

    def inside(at: datetime | None) -> bool:
        return at is not None and start <= at < end

    attempts = {a["_id"]: a async for a in db["attempts"].find({"workspaceId": workspace})
                if _mode(a, mode) == mode}
    shown = {i: a for i, a in attempts.items() if visible(a)}

    active = [a for a in shown.values() if a["status"] == "live" and a.get("startedAt") and a["startedAt"] < end
              and a["deadlineAt"] > max(start, now)]
    ended = [a for a in shown.values() if a["status"] == "completed" and inside(a.get("endedAt"))]
    lost = [a for a in ended if a.get("endReason") == "deadline" and a.get("endedConnected") is False]
    completed = [a for a in ended if a not in lost]
    reasons = {
        "disconnected": len(lost),
        "declined": sum(a["status"] == "declined" and inside(a.get("endedAt")) for a in shown.values()),
        "withdrawn": sum(a["status"] == "withdrawn" and inside(a.get("endedAt")) for a in attempts.values()),
    }
    reasons = {name: n for name, n in reasons.items() if n}

    events = await db["events"].find({"workspaceId": workspace, "at": {"$gte": start, "$lt": end}}).to_list()
    events = [e for e in events if e["attemptId"] in shown]
    ids = sorted({e["attemptId"] for e in events} | {a["_id"] for a in completed})
    history = await _grouped(db["events"], ids, "seq")
    turns = await _grouped(db["turns"], ids, "ordinal")
    rows = [row for i in ids
            for row in agg.response_turns(_comparable(history.get(i, []), attempts[i]), turns.get(i, []), now)
            if inside(row["at"])]
    roles = db["roles"].find({"_id": {"$in": list({a["roleId"] for a in completed})}}, {"criteria.coreQuestion": 1})
    cores = {r["_id"]: [c["coreQuestion"] for c in r["criteria"]] async for r in roles}

    replies = [r for r in rows if r["reply"]]
    heard = [r["audibleMs"] for r in replies if r["audibleMs"] is not None]
    unheard = sum(r["audibleMs"] is None and r["outcome"] in ("no_response", "tts_failed") for r in replies)
    interrupted, _ = agg.interruptions(events)  # every one is counted, whenever it was recorded
    _, stops = agg.interruptions([c for e in events for c in _comparable([e], attempts[e["attemptId"]])])
    successes = sum(e["type"] == "session.admitted" and e.get("epoch", 0) > 1 for e in events)
    resumed = list({(e["attemptId"], e.get("traceId")): e["telemetry"]["resumeMs"] for e in events
                    if e.get("telemetry", {}).get("resumeMs") is not None}.values())
    reconnects = sum(inside(at) for a in shown.values() for at in a.get("reconnectAt", []))

    waiting = [a["endedAt"] for a in shown.values() if a["status"] == "completed"
               and a.get("evaluation", {}).get("state") in ("queued", "running")]
    failed = [a for a in shown.values() if a.get("evaluation", {}).get("state") == "failed"
              and inside(a["evaluation"].get("finishedAt"))]
    throttles = (sum(e.get("code") == "throttled" or e.get("fallback") == "throttled" for e in events)
                 + sum(a["evaluation"].get("errorCode") == "MODEL_THROTTLED" for a in failed))

    return m.Analytics.model_validate({
        "from": start, "to": end, "providerMode": mode, "active": len(active), "completed": len(completed),
        "abandoned": sum(reasons.values()), "abandonmentReasons": reasons,
        "coverageBp": agg.coverage_bp(completed, turns, cores),
        "repeatCount": sum(e["type"] == "control.repeat"
                           or (e.get("reasonCode") == "REPEAT" and e.get("intent") == "repeat") for e in events),
        "interruptCount": interrupted,
        "falseInterruptCount": sum(e["type"] == "interrupt.false" for e in events),
        # A socket admitted without a ticket request in this window still counts as an attempt.
        "reconnectAttempts": max(reconnects, successes), "reconnectSuccesses": successes,
        "endpointErrors": sum(e.get("continuation") is True for e in events), "throttles": throttles,
        "queueAgeMs": max(0.0, (now - min(waiting)).total_seconds() * 1000) if waiting else None,
        "failedJobs": len(failed),
        "audibleMs": agg.summary(heard, len(replies), unheard),
        "interruptMs": agg.summary(stops, interrupted),
        "resumeMs": agg.summary(resumed, successes + len(lost), len(lost)),
    })

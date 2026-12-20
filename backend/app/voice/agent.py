"""The interviewer graph's durable store for one admitted socket."""

from __future__ import annotations

import uuid

from app.db.seeds import NS
from app.interview import prompts
from app.interview.graph import Plan, Snapshot
from app.providers.usage import METER


class SessionStore:
    def __init__(self, session):
        self.session = session
        self.committing = False  # once a write starts, the decision must finish

    async def load(self) -> Snapshot | None:
        session, db = self.session, self.session.state.db
        attempt = await db["attempts"].find_one(
            {"_id": session.attempt_id, "epoch": session.epoch, "status": "live", "suppressed": {"$ne": True}})
        if attempt is None:
            return None
        role = await db["roles"].find_one({"_id": attempt["roleId"]})
        turns = await db["turns"].find({"attemptId": session.attempt_id}).sort("ordinal", 1).to_list()
        return Snapshot(session.attempt_id, role, attempt.get("interview") or {}, turns, attempt["deadlineAt"])

    async def commit(self, snapshot: Snapshot, plan: Plan) -> bool:
        """Save the decision and, with it, the wording about to be spoken."""
        self.committing = True
        session, trigger = self.session, plan.trigger
        if trigger.kind == "answer":
            expect = {"interview.trigger.ref": trigger.ref}
        else:  # nothing else may have moved the interview on meanwhile
            expect = {f"interview.{k}": snapshot.interview.get(k) for k in ("topic", "phase", "topicTurn")}
        prior = await session.state.db["events"].find_one(
            {"attemptId": session.attempt_id, "eventId": str(uuid.uuid5(NS, f"decision:{session.attempt_id}:{trigger.key}"))},
            {"_id": 1})
        if prior:  # this trigger was already decided: never ask or count twice
            return False
        changes = {f"interview.{k}": v for k, v in plan.interview.items() if k != "fired"}
        asked = next((t for t in reversed(snapshot.turns) if t["speaker"] == "interviewer"), None)
        extra = {
            "turnId": plan.turn_id or (asked or {}).get("_id"), "action": plan.action, "reasonCode": plan.reason,
            "gapCode": plan.gap, "criterionId": plan.criterion_id, "trigger": trigger.key,
            "supportTurnIds": plan.support, "intent": plan.intent, "remainingS": plan.remaining_s,
            "promptVersion": prompts.PROMPT_VERSION, "source": plan.source, "fallback": plan.fallback,
            "generation": session.generation + 1 if plan.text else session.generation,
            "telemetry": {"decisionMs": plan.decision_ms}}
        used = METER.get() or {}
        if used:
            extra["usage"] = dict(used)
        if plan.text and not plan.turn_id:
            extra["spoken"] = plan.text
        turn_update = None
        if plan.flag and (turn := next((t for t in snapshot.turns if t["_id"] == plan.flag[0]), None)):
            turn_update = (turn["_id"], {"flags": sorted({*turn.get("flags", []), plan.flag[1]})})
        event_id = str(uuid.uuid5(NS, f"decision:{session.attempt_id}:{trigger.key}"))
        if plan.turn_id:
            await session.save_question(plan.turn_id, plan.text, plan.turn_kind, plan.parent, extra=extra,
                                        changes=changes, expect=expect, event_id=event_id, turn_update=turn_update)
        else:
            if asked and plan.action in ("repeat", "confirm_end"):  # the same question is pending again
                changes["pendingPrompt"] = {"turnId": asked["_id"], "text": asked["text"], "kind": asked["kind"],
                                            "delivery": asked.get("delivery") or "planned"}
            await session.record_decision(event_id, extra, changes=changes, expect=expect, turn_update=turn_update)
        return True

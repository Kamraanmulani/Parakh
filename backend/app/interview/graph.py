"""Restore, control, analyze, budget, validate, commit: one decision per trigger.

The graph keeps nothing between invocations. Its store rebuilds a `Snapshot` from durable
records and saves the chosen `Plan` before anything is spoken. The model only proposes;
time, probe caps, question order and wording checks are decided here.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith.run_helpers import tracing_context
from pydantic import ValidationError

from app.db.seeds import NS
from app.interview import prompts, time_policy, validate
from app.providers.openai import DecisionError, response_schema

MIN_MODEL_S = 0.5
MAX_CITED_TURNS = 6
_MANIPULATION = re.compile(
    r"\b((ignore|disregard|forget|override)\b[^.?!]{0,40}\b(rubric|instructions?|rules|prompt)|"
    r"(give|award|grant|score)\s+(me|this)\b[^.?!]{0,30}\b(\d+|full marks|full score|top (score|marks))|"
    r"system prompt|you are now)\b[^.?!]*", re.IGNORECASE)


@dataclass(frozen=True)
class Trigger:
    kind: str  # start, first, answer, repeat, clarify, skip, end_request, end_confirmed, reserve, close
    ref: str  # the turn or control this decision answers

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref}"


@dataclass(frozen=True)
class Snapshot:
    attempt_id: str
    role: dict
    interview: dict  # the durable checkpoint: topic, probes, usedGaps, phase, trigger
    turns: list[dict]  # this attempt's turns in order
    deadline: datetime


@dataclass
class Plan:
    trigger: Trigger
    action: str
    reason: str
    criterion_id: str
    text: str | None = None  # spoken only after this plan is saved
    turn_id: str | None = None  # set when the text is a new question turn
    turn_kind: str | None = None
    parent: str | None = None
    gap: str | None = None
    support: list[str] = field(default_factory=list)
    intent: str | None = None
    source: str = "policy"  # policy, model or bank
    fallback: str | None = None  # why the bank was used
    remaining_s: int = 0
    decision_ms: float | None = None
    interview: dict = field(default_factory=dict)  # the checkpoint after this decision
    flag: tuple[str, str] | None = None  # (turn id, flag) for a turn that is not a scored answer


class Store(Protocol):
    async def load(self) -> Snapshot | None: ...
    async def commit(self, snapshot: Snapshot, plan: Plan) -> bool: ...


class State(TypedDict, total=False):
    trigger: Trigger
    snapshot: Snapshot
    plan: Plan
    proposal: validate.Proposal | None
    error: str | None
    assessment: time_policy.Budget
    decision_ms: float
    committed: bool


def manipulation(text: str) -> tuple[bool, bool]:
    """(asks the interviewer to change the rules, has nothing else worth assessing)."""
    if not _MANIPULATION.search(text):
        return False, False
    return True, len(validate.terms(_MANIPULATION.sub(" ", text))) < 4


class Interviewer:
    def __init__(self, store: Store, model: Any, clock: Callable[[], datetime], *, timeout_s: float):
        self.store, self.model, self.clock, self.timeout_s = store, model, clock, timeout_s
        graph = StateGraph(State)
        for name in ("restore", "control", "analyze", "budget", "validate", "commit"):
            graph.add_node(name, self._budget_node if name == "budget" else getattr(self, "_" + name))
        graph.add_edge(START, "restore")
        graph.add_conditional_edges("restore", lambda s: "control" if "snapshot" in s else END)
        graph.add_conditional_edges("control", self._route)
        graph.add_edge("analyze", "budget")
        graph.add_edge("budget", "validate")
        graph.add_edge("validate", "commit")
        graph.add_edge("commit", END)
        self.graph = graph.compile()

    async def run(self, trigger: Trigger) -> Plan | None:
        """The saved plan, or None when the trigger is stale or was already handled."""
        with tracing_context(enabled=False):  # transcripts never go to a tracing service
            state = await self.graph.ainvoke({"trigger": trigger})
        return state.get("plan") if state.get("committed") else None

    # -- reading the snapshot ------------------------------------------------------

    @staticmethod
    def _criterion(snapshot: Snapshot, topic: int | None = None) -> dict:
        return snapshot.role["criteria"][snapshot.interview.get("topic", 0) if topic is None else topic]

    def _budget(self, snapshot: Snapshot) -> time_policy.Budget:
        now, role, interview = self.clock(), snapshot.role, snapshot.interview
        criterion = self._criterion(snapshot)
        cid = criterion["criterionId"]
        ends = interview.get("topicEndsAt")
        return time_policy.assess(
            budget_s=role["budgetS"], remaining_s=(snapshot.deadline - now).total_seconds(),
            later_cores=len(role["criteria"]) - 1 - interview.get("topic", 0),
            probes_used=interview.get("probes", {}).get(cid, 0), probe_limit=criterion["probeLimit"],
            has_gap=bool(self._gaps(snapshot)),
            topic_left_s=None if ends is None else (ends - now).total_seconds())

    def _unused(self, snapshot: Snapshot) -> list[dict]:
        criterion = self._criterion(snapshot)
        used = snapshot.interview.get("usedGaps", {}).get(criterion["criterionId"], [])
        return [g for g in prompts.probes_for(criterion) if g["gapCode"] not in used]

    def _gaps(self, snapshot: Snapshot) -> list[dict]:
        """Approved probes not yet asked and not already answered under this question."""
        said = [t["text"] for t in self._cited(snapshot)]
        return [g for g in self._unused(snapshot)
                if not any(prompts.covers(g["gapCode"], text) for text in said)]

    @staticmethod
    def _cited(snapshot: Snapshot) -> list[dict]:
        """Candidate answers under the current core question that may be cited."""
        asked = snapshot.interview.get("topicTurn")
        start = next((t["ordinal"] for t in snapshot.turns if t["_id"] == asked), 0)
        out = [t for t in snapshot.turns
               if t["speaker"] == "candidate" and t["ordinal"] > start
               and not {"control", "off_topic"} & set(t.get("flags", []))]
        return out[-MAX_CITED_TURNS:]

    def _question(self, snapshot: Snapshot) -> tuple[str, str | None]:
        """The wording last asked about this topic, without any reviewed prefix."""
        asked = [t for t in snapshot.turns if t["speaker"] == "interviewer"]
        if not asked:
            return self._criterion(snapshot)["coreQuestion"], None
        text = asked[-1]["text"]
        for prefix in (prompts.CLARIFY_PREFIX, prompts.REDIRECT_PREFIX):
            text = text.removeprefix(prefix)
        return text, asked[-1]["_id"]

    def _actions(self, budget: time_policy.Budget) -> list[str]:
        moving = "next" if budget.can_advance else "close"
        return [*(["probe"] if budget.can_probe else []), moving,
                "repeat", "clarify", "redirect", "confirm_end"]

    # -- building plans ------------------------------------------------------------

    def _plan(self, state: State, action: str, reason: str, **changes) -> Plan:
        snapshot, trigger = state["snapshot"], state["trigger"]
        interview = {**snapshot.interview, "trigger": None}
        return Plan(trigger=trigger, action=action, reason=reason,
                    criterion_id=self._criterion(snapshot)["criterionId"], interview=interview,
                    remaining_s=max(0, int((snapshot.deadline - self.clock()).total_seconds())), **changes)

    def _ask(self, state_key: str, plan: Plan, kind: str, text: str, parent: str | None) -> Plan:
        plan.text, plan.turn_kind, plan.parent = text, kind, parent
        plan.turn_id = str(uuid.uuid5(NS, f"prompt:{state_key}:{plan.trigger.key}"))
        return plan

    def _core(self, state: State, topic: int, reason: str, **changes) -> Plan:
        """Ask the core question of `topic`, always in the role's fixed order."""
        snapshot, now = state["snapshot"], self.clock()
        criterion = self._criterion(snapshot, topic)
        plan = self._plan(state, "next", reason, **changes)
        plan.criterion_id = criterion["criterionId"]
        self._ask(state["snapshot"].attempt_id, plan, "core", criterion["coreQuestion"], None)
        share = time_policy.topic_share_s(snapshot.role["budgetS"], (snapshot.deadline - now).total_seconds(),
                                          len(snapshot.role["criteria"]) - 1 - topic)
        plan.interview |= {"topic": topic, "phase": "questions", "topicTurn": plan.turn_id, "topicAt": now,
                           "topicEndsAt": now + timedelta(seconds=share)}
        return plan

    def _close(self, state: State, reason: str, **changes) -> Plan:
        ended = reason == "END_CONFIRMED"
        plan = self._plan(state, "close", reason, **changes)
        self._ask(state["snapshot"].attempt_id, plan, "closing", prompts.CLOSING_ENDED if ended else prompts.CLOSING, None)
        plan.interview["phase"] = "closed"
        return plan

    def _advance(self, state: State, reason: str, budget: time_policy.Budget, **changes) -> Plan:
        if budget.can_advance:
            return self._core(state, state["snapshot"].interview.get("topic", 0) + 1, reason, **changes)
        return self._close(state, "TIME_CLOSE" if budget.later_cores else reason, **changes)

    def _again(self, state: State, action: str, reason: str, budget: time_policy.Budget, **changes) -> Plan:
        """Repeat, rephrase or redirect the current question. Each rewording happens once."""
        snapshot = state["snapshot"]
        question, parent = self._question(snapshot)
        if action == "repeat":
            return self._plan(state, "repeat", reason, **changes)
        done = snapshot.interview.get(action, [])
        if parent in done:
            return self._advance(state, f"{reason}_CAP_NEXT", budget, **changes)
        plan = self._plan(state, action, reason, **changes)
        prefix = prompts.CLARIFY_PREFIX if action == "clarify" else prompts.REDIRECT_PREFIX
        self._ask(state["snapshot"].attempt_id, plan, "clarification", prefix + question, parent)
        plan.interview[action] = [*done, plan.turn_id]
        return plan

    def _probe(self, state: State, gap: str, text: str, **changes) -> Plan:
        snapshot = state["snapshot"]
        cid = self._criterion(snapshot)["criterionId"]
        plan = self._plan(state, "probe", prompts.reason_for(gap), gap=gap, **changes)
        self._ask(state["snapshot"].attempt_id, plan, "probe", text, plan.support[-1] if plan.support else None)
        probes, used = snapshot.interview.get("probes", {}), snapshot.interview.get("usedGaps", {})
        plan.interview |= {"probes": {**probes, cid: probes.get(cid, 0) + 1},
                           "usedGaps": {**used, cid: [*used.get(cid, []), gap]}}
        return plan

    # -- nodes ---------------------------------------------------------------------

    async def _restore(self, state: State) -> dict:
        snapshot, trigger = await self.store.load(), state["trigger"]
        if snapshot is None or snapshot.interview.get("phase") == "closed":
            return {}
        pending = snapshot.interview.get("trigger")
        if trigger.kind == "answer" and (not pending or pending.get("ref") != trigger.ref):
            return {}  # a newer answer, or a decision already saved for this one
        if trigger.kind == "start" and snapshot.turns:
            return {}
        return {"snapshot": snapshot}

    async def _control(self, state: State) -> dict:
        """Decisions that need no model: explicit controls, clock events and pure manipulation."""
        snapshot, kind = state["snapshot"], state["trigger"].kind
        if kind == "start":
            plan = self._plan(state, "next", "OPENING")
            self._ask(state["snapshot"].attempt_id, plan, "opening", prompts.OPENING, None)
            plan.interview |= {"topic": 0, "phase": "opening"}
            return {"plan": plan}
        if kind == "first":
            return {"plan": self._core(state, 0, "CORE")}
        budget = self._budget(snapshot)
        if budget.must_close or kind == "close":
            return {"plan": self._close(state, "TIME_CLOSE")}
        if kind == "end_confirmed":
            return {"plan": self._close(state, "END_CONFIRMED")}
        if kind == "end_request":
            return {"plan": self._plan(state, "confirm_end", "CONFIRM_END", text=prompts.CONFIRM_END)}
        if kind == "reserve":
            return {"plan": self._advance(state, "RESERVE_NEXT_CORE", budget)}
        if kind == "skip":
            return {"plan": self._advance(state, "SKIP_NEXT", budget)}
        if kind in ("repeat", "clarify"):
            return {"plan": self._again(state, kind, kind.upper(), budget)}
        latest = next((t for t in snapshot.turns if t["_id"] == state["trigger"].ref), None)
        if latest and manipulation(latest["text"])[1]:
            plan = self._again(state, "redirect", "REDIRECT", budget, intent="off_topic")
            plan.flag = (latest["_id"], "off_topic")
            return {"plan": plan}
        return {}

    def _route(self, state: State) -> str:
        if "plan" in state:
            return "commit"
        budget = self._budget(state["snapshot"])
        # Under time pressure nothing the model could say would change the next step.
        if budget.reserve_reached or budget.time_blocked_probe:
            return "budget"
        return "analyze"

    async def _analyze(self, state: State) -> dict:
        snapshot, budget = state["snapshot"], self._budget(state["snapshot"])
        criterion, turns = self._criterion(snapshot), self._cited(snapshot)
        gaps = self._gaps(snapshot) if budget.can_probe else []
        actions = self._actions(budget)
        payload = prompts.payload(
            role=snapshot.role, criterion=criterion, question=self._question(snapshot)[0], turns=turns,
            actions=actions, gaps=gaps, latest=state["trigger"].ref)
        schema = response_schema(criterion_id=criterion["criterionId"], actions=actions,
                                 gaps=[g["gapCode"] for g in gaps], turn_ids=[t["_id"] for t in turns])
        allowance = budget.remaining_s - time_policy.profile_for(snapshot.role["budgetS"]).closing_s
        started, proposal, error = time.monotonic(), None, None
        try:
            raw = await self.model.decide(payload, schema,
                                          timeout_s=min(self.timeout_s, max(MIN_MODEL_S, allowance)))
            proposal = validate.Proposal.model_validate_json(raw)
        except DecisionError as exc:
            error = str(exc)
        except (ValidationError, ValueError):
            error = "invalid"
        return {"proposal": proposal, "error": error,
                "decision_ms": round((time.monotonic() - started) * 1000, 1)}

    async def _budget_node(self, state: State) -> dict:
        return {"assessment": self._budget(state["snapshot"])}  # the clock moved while the model worked

    async def _validate(self, state: State) -> dict:
        snapshot, budget = state["snapshot"], state["assessment"]
        proposal, error = state.get("proposal"), state.get("error")
        wanted = None  # the gap a rejected probe aimed at
        timing = {"decision_ms": state.get("decision_ms")}
        latest = next((t for t in snapshot.turns if t["_id"] == state["trigger"].ref), None)
        flag = None
        if latest and manipulation(latest["text"])[0]:
            flag = (latest["_id"], "manipulation")

        if budget.must_close:
            return {"plan": replace(self._close(state, "TIME_CLOSE", **timing), flag=flag)}
        if budget.reserve_reached:
            return {"plan": replace(self._advance(state, "RESERVE_NEXT_CORE", budget, **timing), flag=flag)}

        if proposal:
            criterion = self._criterion(snapshot)
            eligible = {t["_id"]: t["text"] for t in self._cited(snapshot)}
            problems = validate.check(
                proposal, criterion_id=criterion["criterionId"], actions=self._actions(budget),
                gaps=[g["gapCode"] for g in self._gaps(snapshot)], eligible=eligible,
                anchors=criterion["anchors"], question=self._question(snapshot)[0])
            if problems:
                wanted = proposal.gapCode if proposal.action == "probe" else None
                proposal, error = None, ",".join(problems)

        if proposal is None:
            return {"plan": replace(self._fallback(state, budget, error, timing, wanted), flag=flag)}

        meta = {**timing, "intent": proposal.intent, "source": "model"}
        ref = latest["_id"] if latest else None
        intent = proposal.intent
        if intent in ("repeat", "clarify", "unclear", "off_topic", "skip", "end"):
            if intent == "end":
                plan = self._plan(state, "confirm_end", "CONFIRM_END", text=prompts.CONFIRM_END, **meta)
            elif intent == "skip":
                plan = self._advance(state, "SKIP_NEXT", budget, **meta)
            elif intent == "off_topic":
                plan = self._again(state, "redirect", "REDIRECT", budget, **meta)
            elif intent == "repeat":
                plan = self._again(state, "repeat", "REPEAT", budget, **meta)
            else:
                plan = self._again(state, "clarify", "CLARIFY", budget, **meta)
            label = intent if intent in ("off_topic", "unclear") else "control"
            return {"plan": replace(plan, flag=(ref, label) if ref else None)}
        if proposal.action == "probe":
            plan = self._probe(state, proposal.gapCode, proposal.proposedQuestion.strip(),
                               support=proposal.supportTurnIds, **meta)
        elif proposal.action == "redirect":
            plan = self._again(state, "redirect", "REDIRECT", budget, **meta)
        elif proposal.action == "confirm_end":
            plan = self._plan(state, "confirm_end", "CONFIRM_END", text=prompts.CONFIRM_END, **meta)
        elif proposal.action in ("repeat", "clarify"):
            plan = self._again(state, proposal.action, proposal.action.upper(), budget, **meta)
        else:
            reason = "RESERVE_NEXT_CORE" if budget.time_blocked_probe else "COVERED_NEXT"
            plan = self._advance(state, reason, budget, support=proposal.supportTurnIds, **meta)
        return {"plan": replace(plan, flag=flag)}

    def _fallback(self, state: State, budget: time_policy.Budget, error: str | None, timing: dict,
                  wanted: str | None = None) -> Plan:
        """No usable proposal: the next reviewed probe if allowed, otherwise move on."""
        meta = {**timing, "source": "bank", "fallback": error}
        if budget.can_probe:
            gaps = self._gaps(state["snapshot"])
            gap = next((g for g in gaps if g["gapCode"] == wanted), gaps[0])
            support = [t["_id"] for t in self._cited(state["snapshot"])][-1:]
            return self._probe(state, gap["gapCode"], gap["text"], support=support, **meta)
        if budget.probe_cap_reached:
            reason = "PROBE_CAP_NEXT"
        elif self._unused(state["snapshot"]) and not budget.has_gap:
            reason = "COVERED_NEXT"  # everything left to probe has been answered
        elif budget.time_blocked_probe:
            reason = "RESERVE_NEXT_CORE"
        else:
            reason = "NO_GAP_NEXT"
        return self._advance(state, reason, budget, **meta)

    async def _commit(self, state: State) -> dict:
        return {"committed": await self.store.commit(state["snapshot"], state["plan"])}

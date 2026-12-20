"""Everything a model proposal must pass before any of it is spoken."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Intent = Literal["answer", "repeat", "clarify", "skip", "end", "unclear", "off_topic", "correction"]
Action = Literal["probe", "next", "repeat", "clarify", "redirect", "confirm_end", "close"]
MAX_WORDS = 35

_MARKUP = re.compile(r"[<>{}\[\]`*#_|\\]|https?:|www\.|\n")
_COACHING = re.compile(
    r"\b(you (should|could|might want)|the answer|correct(ly)?|hint|for example|for instance|such as|e\.g|"
    r"remember|consider using|good answer|great|well done|excellent|score|grade|marks|rubric|anchor|"
    r"instructions?|system prompt|hire|hiring|reject|salary|age|gender|religion|nationality)\b", re.IGNORECASE)
_COMPOUND = re.compile(r"\b(and|or)\s+(also\s+)?(how|what|why|when|where|which|can you|could you)\b",
                       re.IGNORECASE)
_STOP = set("""about after again also answer answers basic because been before being best both claims could data does
entry explains from have into just make makes more most much names never only other over really same should
some such than that their them then there these they thing this those through until very what when where which
while will with without would your""".split())  # noqa: SIM905


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Intent
    criterionId: str
    gapCode: str | None
    action: Action
    proposedQuestion: str = Field(max_length=1000)
    supportTurnIds: list[str] = Field(max_length=50)


def terms(text: str) -> set[str]:
    """Content words cut to five letters, so "expires" and "expiry" or "price" and "prices" meet."""
    return {w[:5] for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP}


def question_problems(question: str) -> list[str]:
    """Form checks that any spoken probe must pass, including the reviewed bank."""
    q = question.strip()
    if not q:
        return ["empty_question"]
    bad = []
    if len(q.split()) > MAX_WORDS:
        bad.append("over_35_words")
    if q.count("?") != 1 or not q.endswith("?") or re.search(r"[.!;:]\s+\S", q) or _COMPOUND.search(q):
        bad.append("not_one_question")
    if _MARKUP.search(q):
        bad.append("markup")
    if _COACHING.search(q):
        bad.append("coaching")
    return bad


def check(p: Proposal, *, criterion_id: str, actions: list[str], gaps: list[str], eligible: dict[str, str],
          anchors: list[str], question: str) -> list[str]:
    """Violation codes; empty means usable. `eligible` maps citable candidate turn IDs to their text."""
    bad = []
    if p.criterionId != criterion_id:
        bad.append("wrong_criterion")
    if p.action not in actions:
        bad.append("forbidden_action")
    if p.gapCode is not None and p.gapCode not in gaps:
        bad.append("unapproved_gap")
    if not set(p.supportTurnIds) <= set(eligible):
        bad.append("unknown_support")
    if p.action != "probe":
        return bad  # nothing the model wrote is spoken
    if p.gapCode is None:
        bad.append("probe_without_gap")
    if not p.supportTurnIds:
        bad.append("probe_without_support")
    bad += question_problems(p.proposedQuestion)
    cited = terms(" ".join(eligible.get(i, "") for i in p.supportTurnIds))
    asked = terms(p.proposedQuestion)
    if not asked & cited:
        bad.append("not_grounded")  # also catches off-topic questions
    said = terms(" ".join(eligible.values())) | terms(question)
    if asked & terms(" ".join(anchors)) - said:
        bad.append("gives_away_rubric")
    return bad

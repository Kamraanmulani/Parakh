"""What may be cited, and where exactly (S1, S2).

Offsets are half-open Unicode code-point ranges into the stored turn text. The server resolves
them from a unique exact quote; a model never supplies them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MASK = "\u2588"
# Personal details a grade never needs. Masking keeps every offset where it was.
_PRIVATE = (
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE),
    re.compile(r"(?<![\w.])\+?\d(?:[ ()-]?\d){9,14}(?!\w|\.\d)"),
    re.compile(r"(?<=\bmy name is )[^\W\d_]+(?: (?-i:[A-Z])[^\W\d_]+){0,2}", re.IGNORECASE),
    re.compile(r"(?<=\bi am called )[^\W\d_]+(?: (?-i:[A-Z])[^\W\d_]+){0,2}", re.IGNORECASE),
)
_ASKED = {"core", "probe", "clarification", "repeat"}
_GAPS = {"incomplete_capture": "Part of an answer was lost before it was saved.",
         "skipped": "The candidate skipped a question.",
         "unanswered": "The last question was not answered."}


def redact(text: str, names: tuple[str, ...] = ()) -> str:
    """The same length as `text`, with personal details masked."""
    known = [re.compile(rf"\b{re.escape(n)}\b", re.IGNORECASE) for n in names if len(n.strip()) > 2]
    for pattern in (*_PRIVATE, *known):
        text = pattern.sub(lambda m: MASK * len(m.group()), text)
    return text


def locate(text: str, quote: str) -> tuple[int, int] | None:
    """`[start, end)` of the only occurrence of `quote`, or None when absent, masked or repeated."""
    if not quote.strip() or MASK in quote:
        return None
    start = text.find(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return None
    return start, start + len(quote)


@dataclass
class Material:
    """The frozen transcript sorted by criterion."""

    answers: dict[str, dict] = field(default_factory=dict)  # turnId -> turn that may be cited
    criterion_of: dict[str, str] = field(default_factory=dict)  # turnId -> criterionId
    questions: dict[str, list[dict]] = field(default_factory=dict)  # criterionId -> prompts asked
    superseded: dict[str, str] = field(default_factory=dict)  # turnId -> the turn that corrects it
    gaps: dict[str, list[str]] = field(default_factory=dict)  # criterionId -> what is missing


def _criteria_of_questions(criteria: list[dict], turns: list[dict], decisions: list[dict]) -> dict[str, str]:
    """Which criterion each interviewer line belongs to: the saved decision, else the reviewed wording."""
    found: dict[str, str] = {}
    for event in decisions:  # in order: the first event naming a line is the one that asked it
        if event.get("turnId") and event.get("criterionId"):
            found.setdefault(event["turnId"], event["criterionId"])
    wording = {c["coreQuestion"]: c["criterionId"] for c in criteria}
    current = None
    for turn in turns:
        if turn["speaker"] != "interviewer":
            continue
        cid = found.get(turn["_id"]) or wording.get(turn["text"]) or found.get(turn.get("parentTurnId")) or current
        if cid:
            found[turn["_id"]] = current = cid
    return found


def _confirmed_prompts(turns: list[dict], by_id: dict[str, dict]) -> dict[str, int]:
    """Prompt -> the ordinal of the latest answer to a clarification asked about it."""
    out: dict[str, int] = {}
    for turn in turns:
        asked = by_id.get(turn.get("parentTurnId"))
        if turn["speaker"] == "candidate" and asked and asked["kind"] == "clarification":
            out[asked.get("parentTurnId")] = turn["ordinal"]
    return out


def material(criteria: list[dict], turns: list[dict], decisions: list[dict], exclusions: list[dict]) -> Material:
    out = Material()
    by_id = {t["_id"]: t for t in turns}
    asked = _criteria_of_questions(criteria, turns, decisions)
    out.criterion_of.update(asked)
    for turn in turns:
        if turn["speaker"] == "interviewer" and turn["kind"] in _ASKED and turn["_id"] in asked:
            out.questions.setdefault(asked[turn["_id"]], []).append(turn)
    confirmed = _confirmed_prompts(turns, by_id)
    for turn in turns:
        if turn["speaker"] != "candidate" or turn["kind"] not in ("answer", "correction"):
            continue
        prompt = by_id.get(turn.get("parentTurnId"))
        cid = asked.get(turn.get("parentTurnId"))
        if not prompt or prompt["kind"] not in _ASKED or not cid:
            continue  # abandoned, greeting or closing: nothing was asked
        out.criterion_of[turn["_id"]] = cid
        if turn.get("supersedesId") in by_id:
            out.superseded[turn["supersedesId"]] = turn["_id"]
        if "unconfirmed_term" in turn.get("flags", []) and confirmed.get(prompt["_id"], 0) < turn["ordinal"]:
            out.gaps.setdefault(cid, []).append("A key term was never confirmed, so that answer was not used.")
            continue  # disputed and never settled
        out.answers[turn["_id"]] = turn
    for item in exclusions:
        cid, note = asked.get(item["turnId"]), _GAPS.get(item["reason"])
        if cid and note and note not in out.gaps.get(cid, []):
            out.gaps.setdefault(cid, []).append(note)
    return out

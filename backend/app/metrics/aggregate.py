"""Turn timings and windowed totals, built only from what was recorded (S8).

Every duration comes from one machine's clock: the browser's own intervals (`audibleMs`,
`interruptMs`, `bufferMs`, `resumeMs`) or the server's (`endpointMs`, `sttMs`, `decisionMs`,
`ttsFirstAudioMs`). The spans overlap, so nothing here adds them up. A value that was not
observed is null, never zero.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from math import ceil

SERVER_SPANS = ("endpointMs", "sttMs", "decisionMs", "llmFirstTokenMs", "ttsFirstAudioMs")
BROWSER_SPANS = ("bufferMs", "audibleMs", "interruptMs", "resumeMs")
SLOW_AUDIBLE_MS = 2500  # the target, not a measurement
REPLY_GRACE = timedelta(seconds=30)  # before an unanswered turn counts as having had no reply
MODEL_FAILURES = ("timeout", "unavailable", "throttled", "refused", "incomplete", "invalid")


def percentile(values: list[float], share: int) -> float | None:
    """Nearest rank: always a value that was actually observed."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, ceil(share * len(ordered) / 100)) - 1]


def summary(values: list[float], eligible: int, timeouts: int = 0) -> dict:
    return {"count": len(values), "p50": percentile(values, 50), "p95": percentile(values, 95),
            "missing": max(0, eligible - len(values) - timeouts), "timeouts": timeouts}


def _first(events: list[dict], key: str) -> float | None:
    return next((value for e in events if (value := e.get("telemetry", {}).get(key)) is not None), None)


def _replied_to(event: dict) -> str | None:
    """The candidate turn this interviewer decision answers."""
    if reply := event.get("replyTo"):
        return reply
    kind, _, ref = str(event.get("trigger", "")).partition(":")
    return ref if kind == "answer" else None


def response_turns(events: list[dict], turns: list[dict], now: datetime) -> list[dict]:
    """One row per interviewer prompt, plus one with a null turn per reply that never came.

    `events` and `turns` belong to one attempt, in order. A row's `reply` says it answers
    something the candidate said, so an audible wait is expected for it.
    """
    answers = {e["turnId"]: e for e in events if e["type"] == "answer.committed"}
    about: dict[str, list[dict]] = {}
    replied: set[str] = set()
    for event in events:
        if ref := _replied_to(event):
            replied.add(ref)
        if event["type"] == "answer.committed":
            continue  # its turn is the candidate's; its spans belong to the reply
        if turn_id := event.get("turnId"):
            about.setdefault(turn_id, []).append(event)

    rows = []
    for turn in turns:
        if turn["speaker"] != "interviewer":
            continue
        mine = about.get(turn["_id"], [])
        asked = next((e for e in mine if e["type"] == "question"), None)
        if asked is None:
            continue
        ref = _replied_to(asked)
        answer = answers.get(ref, {})
        values = dict.fromkeys((*SERVER_SPANS, *BROWSER_SPANS))
        values |= {key: _first([answer], key) for key in ("endpointMs", "sttMs")}
        values |= {key: _first(mine, key) for key in ("ttsFirstAudioMs", "bufferMs", "audibleMs", "resumeMs")}
        values["decisionMs"] = _first([asked], "decisionMs")
        stops = [e["telemetry"]["interruptMs"] for e in mine
                 if e.get("telemetry", {}).get("interruptMs") is not None]
        values["interruptMs"] = max(stops, default=None)

        if any(e["type"] == "provider.failed" and e.get("provider") == "tts" for e in mine):
            outcome = "tts_failed"
        elif asked.get("source") == "bank" and asked.get("fallback") in MODEL_FAILURES:
            outcome = f"llm_{asked['fallback']}"
        elif not any(e["type"] == "playback" for e in mine) and values["audibleMs"] is None:
            outcome = "unplayed"
        elif any(e.get("interruptSource") for e in mine):
            outcome = "interrupted"
        elif values["resumeMs"] is not None:
            outcome = "resumed"
        elif (values["audibleMs"] or 0) > SLOW_AUDIBLE_MS:
            outcome = "slow"
        else:
            outcome = "ok"
        rows.append({"turnId": turn["_id"], "traceId": asked.get("traceId", ""), "outcome": outcome,
                     **values, "at": asked["at"], "reply": ref is not None})

    ended = next((e for e in events if e["type"] == "attempt.completed"), None)
    for turn_id, event in answers.items():
        if not event.get("expectsReply") or turn_id in replied or now - event["at"] < REPLY_GRACE:
            continue
        if any(o is not event and o.get("promptTurnId") == event.get("promptTurnId") and o["seq"] > event["seq"]
               for o in answers.values()):
            continue  # the candidate kept talking; the later part is answered instead
        if ended and ended.get("reason") != "deadline":
            continue  # the candidate ended the interview before a reply was due
        values = dict.fromkeys((*SERVER_SPANS, *BROWSER_SPANS))
        values |= {key: _first([event], key) for key in ("endpointMs", "sttMs")}
        rows.append({"turnId": None, "traceId": event.get("traceId", ""), "outcome": "no_response",
                     **values, "at": event["at"], "reply": True})
    return sorted(rows, key=lambda r: r["at"])


def coverage_bp(attempts: list[dict], turns: dict[str, list[dict]], cores: dict[str, list[str]]) -> int | None:
    """Core questions answered across these attempts, in basis points. Null when none were due."""
    answered = due = 0
    for attempt in attempts:
        questions = cores.get(attempt["roleId"], [])
        due += len(questions)
        current, done = None, set()
        for turn in turns.get(attempt["_id"], []):
            if turn["speaker"] == "interviewer":
                if turn["kind"] == "core":
                    current = turn["text"] if turn["text"] in questions else None
            elif current and not {"control", "off_topic", "skipped"} & set(turn.get("flags", [])):
                done.add(current)
        answered += len(done)
    return None if not due else round(answered * 10000 / due)


def interruptions(events: list[dict]) -> tuple[int, list[float]]:
    """Interruptions the browser reported, and how long each took to reach silence."""
    keys = {(e["attemptId"], e.get("traceId"), e.get("generation")) for e in events if e.get("interruptSource")}
    stops = {(e["attemptId"], e.get("traceId"), e.get("generation")): e["telemetry"]["interruptMs"]
             for e in events if e.get("telemetry", {}).get("interruptMs") is not None}
    return len(keys | set(stops)), list(stops.values())

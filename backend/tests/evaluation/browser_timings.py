"""A report with known timings: `python -m tests.evaluation.browser_timings`.

One measured turn, one slow turn whose model call timed out, one unmeasured turn and one answer
that never got a reply. All numbers are invented test input, written only to the test database.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

from pymongo import MongoClient

from app.config import TEST_DB
from tests.conftest import TEST_URI, make_test_settings
from tests.evaluation.browser_seed import PROBE, evaluate
from tests.evaluation.support import WORKSPACE_ID, Scripted, seed


def main() -> None:
    settings = make_test_settings().model_copy(update={"mongodb_timeout_ms": 5000})
    client = MongoClient(TEST_URI, tz_aware=True)
    db = client[TEST_DB]
    attempt = seed(db, probe=PROBE)
    asyncio.run(evaluate(settings, attempt["_id"], Scripted()))
    attempt_id, turns = attempt["_id"], attempt["turns"]
    asked = [t["_id"] for t in turns if t["speaker"] == "interviewer"]
    said = [t["_id"] for t in turns if t["speaker"] == "candidate"]
    at = datetime.now(UTC) - timedelta(minutes=2)
    seq = 100

    def event(kind, second, **fields):
        nonlocal seq
        seq += 1
        db.events.insert_one({"_id": str(uuid.uuid4()), "attemptId": attempt_id, "workspaceId": WORKSPACE_ID,
                              "seq": seq, "eventId": str(uuid.uuid4()), "type": kind,
                              "at": at + timedelta(seconds=second), "traceId": "seeded", **fields})

    db.events.delete_many({"attemptId": attempt_id})  # the seeder's bare decisions, rebuilt with timings
    spans = [  # prompt, answer it replies to, server spans, browser spans, extras
        (asked[0], None, {"ttsFirstAudioMs": 210.0}, {"bufferMs": 90.0}, {}),
        (asked[1], said[0], {"endpointMs": 800.0, "sttMs": 310.0, "decisionMs": 620.0, "ttsFirstAudioMs": 240.0},
         {"audibleMs": 1750.0, "bufferMs": 80.0, "interruptMs": 0.0}, {"reasonCode": "PROBE_STALE_READ"}),
        (asked[2], said[1], {"endpointMs": 1500.0, "sttMs": 900.0, "decisionMs": 6000.0, "ttsFirstAudioMs": 610.0},
         {"audibleMs": 7900.0}, {"source": "bank", "fallback": "timeout"}),
        (asked[3], said[2], {}, {}, {}),
    ]
    for number, (prompt, answer, server, browser, extra) in enumerate(spans, 1):
        if answer:
            event("answer.committed", number * 10, turnId=answer, promptTurnId=asked[number - 2], expectsReply=True,
                  telemetry={k: server.get(k) for k in ("endpointMs", "sttMs")})
        event("question", number * 10 + 1, turnId=prompt, **({"trigger": f"answer:{answer}"} if answer else {}),
              telemetry={"decisionMs": server.get("decisionMs")}, **extra)
        event("playback", number * 10 + 2, turnId=prompt, generation=number, delivery="complete",
              telemetry={"ttsFirstAudioMs": server.get("ttsFirstAudioMs")})
        if browser:
            event("telemetry", number * 10 + 3, turnId=prompt, generation=number, telemetry=browser)
    event("answer.committed", 60, turnId=str(uuid.uuid4()), promptTurnId="unanswered", expectsReply=True,
          telemetry={"endpointMs": 900.0, "sttMs": None})
    db.attempts.update_one({"_id": attempt_id}, {"$set": {"providerMode": "fixture"}})
    print(json.dumps({"attemptId": attempt_id}))
    client.close()


if __name__ == "__main__":
    main()

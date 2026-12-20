"""B12: timings and totals against known records, and one slow turn traced on a real socket."""
# ruff: noqa: F811  (imported pytest fixtures are requested by parameter name)

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.api.middleware import redact_access_log
from app.metrics import aggregate as agg
from app.metrics.__main__ import totals
from tests.api.test_candidate_api import browser
from tests.api.test_recruiter_api import (
    API,
    OTHER_LOGIN,
    OTHER_PASSWORD,
    second_workspace,
    sign_in,
)
from tests.api.test_voice_agent import ANSWER, agent, ask, begin, call  # noqa: F401
from tests.api.test_voice_gateway import consented, recruiter, until  # noqa: F401
from tests.api.test_voice_turns import ANSWER as PLAIN

AUDIBLE = [float(n * 250) for n in range(1, 21)]  # 250..5000: nearest-rank p50 2500, p95 4750


@pytest.fixture
def reviewer(client):
    return sign_in(client)


def workspace_of(db) -> str:
    return db.recruiters.find_one({})["workspaceId"]


def seed(db, audible, *, mode="fixture", at=None, workspace=None, status="completed", **extra):
    """One interview whose replies took exactly `audible` (None: played but never measured)."""
    attempt, at = str(uuid.uuid4()), at or datetime.now(UTC) - timedelta(minutes=10)
    workspace = workspace or workspace_of(db)
    db.attempts.insert_one({"_id": attempt, "workspaceId": workspace, "roleId": "none", "status": status,
                            "createdAt": at, "startedAt": at, "endedAt": at, "providerMode": mode,
                            "deadlineAt": at + timedelta(minutes=5), "epoch": 1, **extra})
    events, turns, seq = [], [], 0

    def event(kind, **fields):
        nonlocal seq
        seq += 1
        events.append({"_id": str(uuid.uuid4()), "attemptId": attempt, "workspaceId": workspace, "seq": seq,
                       "eventId": str(uuid.uuid4()), "type": kind, "at": at + timedelta(seconds=seq),
                       "traceId": "t" + attempt[:8], **fields})

    for number, value in enumerate(audible, 1):
        answer, prompt = str(uuid.uuid4()), str(uuid.uuid4())
        event("answer.committed", turnId=answer, promptTurnId="p", expectsReply=True,
              telemetry={"endpointMs": 800.0, "sttMs": 300.0})
        event("question", turnId=prompt, trigger=f"answer:{answer}", source="model",
              telemetry={"decisionMs": 600.0})
        event("playback", turnId=prompt, generation=number, delivery="complete",
              telemetry={"ttsFirstAudioMs": 200.0})
        if value is not None:
            event("telemetry", turnId=prompt, generation=number, telemetry={"audibleMs": value})
        turns.append({"_id": prompt, "attemptId": attempt, "ordinal": number, "sourceKey": prompt,
                      "speaker": "interviewer", "kind": "probe", "text": "?"})
    if events:
        db.events.insert_many(events)
        db.turns.insert_many(turns)
    return attempt


def analytics(client, **params):
    response = client.get(f"{API}/analytics", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def timings(client, attempt):
    return client.get(f"{API}/attempts/{attempt}/timings")


def test_percentiles_are_observed_values_and_absence_is_null():
    assert agg.percentile(AUDIBLE, 50) == 2500 and agg.percentile(AUDIBLE, 95) == 4750
    assert agg.percentile([7.0], 95) == 7.0 and agg.percentile([], 50) is None
    assert agg.summary([], 0) == {"count": 0, "p50": None, "p95": None, "missing": 0, "timeouts": 0}
    assert agg.summary([0.0], 3, 1) == {"count": 1, "p50": 0.0, "p95": 0.0, "missing": 1, "timeouts": 1}


def test_a_known_distribution_comes_back_exactly(client, db, reviewer):
    attempt = seed(db, [*reversed(AUDIBLE), None, None])
    seed(db, [99999.0], mode="live")  # the other mode is never mixed in
    seed(db, [99999.0], at=datetime.now(UTC) - timedelta(days=3))  # outside the default day
    seed(db, [99999.0], workspace="someone-else")

    body = analytics(client)
    assert body["audibleMs"] == {"count": 20, "p50": 2500.0, "p95": 4750.0, "missing": 2, "timeouts": 0}
    assert body["providerMode"] == "fixture" and body["completed"] == 1
    assert body["interruptMs"] == {"count": 0, "p50": None, "p95": None, "missing": 0, "timeouts": 0}
    assert body["coverageBp"] is None and body["queueAgeMs"] is None
    assert body["interruptCount"] == 0 and body["failedJobs"] == 0 and body["abandonmentReasons"] == {}

    rows = timings(client, attempt).json()["turns"]
    assert len(rows) == 22 and rows[0]["audibleMs"] == 5000 and rows[0]["outcome"] == "slow"
    assert rows[0]["endpointMs"] == 800 and rows[0]["sttMs"] == 300 and rows[0]["decisionMs"] == 600
    assert rows[0]["ttsFirstAudioMs"] == 200 and rows[0]["llmFirstTokenMs"] is None
    assert rows[-1]["audibleMs"] is None and rows[-1]["outcome"] == "ok"

    now = datetime.now(UTC)
    wider = analytics(client, **{"from": (now - timedelta(days=7)).isoformat(), "to": now.isoformat()})
    assert wider["audibleMs"]["count"] == 21


def test_an_older_definition_of_the_audible_wait_is_not_mixed_in(client, db, reviewer):
    old = seed(db, [50.0])
    db.attempts.update_one({"_id": old}, {"$unset": {"providerMode": ""}})
    assert analytics(client)["audibleMs"] == {"count": 0, "p50": None, "p95": None, "missing": 1, "timeouts": 0}
    [row] = timings(client, old).json()["turns"]
    assert row["audibleMs"] is None and row["decisionMs"] == 600


def test_an_older_interrupt_time_is_counted_but_not_measured(client, db, reviewer):
    old = seed(db, [50.0])
    db.attempts.update_one({"_id": old}, {"$unset": {"providerMode": ""}})
    db.events.insert_one({"_id": "i1", "attemptId": old, "workspaceId": workspace_of(db), "seq": 99,
                          "eventId": "i1", "type": "telemetry", "traceId": "t1", "generation": 1,
                          "at": datetime.now(UTC) - timedelta(minutes=2), "telemetry": {"interruptMs": 3637.0}})
    body = analytics(client)
    assert body["interruptCount"] == 1
    assert body["interruptMs"] == {"count": 0, "p50": None, "p95": None, "missing": 1, "timeouts": 0}


def test_zero_is_a_measurement(client, db, reviewer):
    seed(db, [0.0])
    assert analytics(client)["audibleMs"] == {"count": 1, "p50": 0.0, "p95": 0.0, "missing": 0, "timeouts": 0}


def test_a_reply_that_never_came_is_a_null_turn_and_a_timeout(client, db, reviewer):
    attempt = seed(db, [], status="live")
    workspace = workspace_of(db)
    db.events.insert_one({"_id": "e1", "attemptId": attempt, "workspaceId": workspace, "seq": 1,
                          "eventId": "e1", "type": "answer.committed", "turnId": "a1", "promptTurnId": "p1",
                          "expectsReply": True, "traceId": "t1", "at": datetime.now(UTC) - timedelta(minutes=2),
                          "telemetry": {"endpointMs": 900.0, "sttMs": None}})
    [row] = timings(client, attempt).json()["turns"]
    assert (row["turnId"], row["outcome"], row["endpointMs"], row["sttMs"]) == (None, "no_response", 900, None)
    assert analytics(client)["audibleMs"] == {"count": 0, "p50": None, "p95": None, "missing": 0, "timeouts": 1}


def test_abandonment_queue_age_and_failed_jobs(client, db, reviewer):
    now = datetime.now(UTC)
    seed(db, [], endReason="deadline", endedConnected=False)
    seed(db, [], endReason="deadline", endedConnected=True,
         evaluation={"state": "queued", "tries": 0, "runAfter": now})
    seed(db, [], status="declined")
    seed(db, [], status="withdrawn", suppressed=True)
    seed(db, [], evaluation={"state": "failed", "tries": 3, "runAfter": now, "finishedAt": now - timedelta(minutes=1),
                             "errorCode": "MODEL_THROTTLED"})
    body = analytics(client)
    assert body["completed"] == 2 and body["abandoned"] == 3
    assert body["abandonmentReasons"] == {"disconnected": 1, "declined": 1, "withdrawn": 1}
    assert body["failedJobs"] == 1 and body["throttles"] == 1
    assert 9 * 60_000 < body["queueAgeMs"] < 11 * 60_000
    assert body["resumeMs"]["timeouts"] == 1


def test_only_the_owning_reviewer_reads_them(app, client, db, settings, recruiter):
    attempt = seed(db, [100.0])
    outsider = browser(client)
    assert outsider.get(f"{API}/analytics").status_code == 401
    assert timings(outsider, attempt).status_code == 401
    candidate = consented(client, recruiter)
    assert candidate.http.get(f"{API}/analytics").status_code == 401
    assert timings(candidate.http, attempt).status_code == 401

    second_workspace(db)
    stranger = browser(client)
    sign_in(stranger, OTHER_LOGIN, OTHER_PASSWORD)
    assert timings(stranger, attempt).status_code == 404
    assert analytics(stranger)["audibleMs"]["count"] == 0 and analytics(stranger)["completed"] == 0

    sign_in(client)
    assert timings(client, str(uuid.uuid4())).status_code == 404
    db.attempts.update_one({"_id": attempt}, {"$set": {"suppressed": True}})
    assert timings(client, attempt).status_code == 404


def test_the_window_is_bounded(client, db, reviewer):
    now = datetime.now(UTC)

    def status(**params):
        return client.get(f"{API}/analytics", params=params).status_code

    week = timedelta(days=7)
    assert status(**{"from": (now - week).isoformat(), "to": now.isoformat()}) == 200
    assert status(**{"from": (now - week - timedelta(seconds=1)).isoformat(), "to": now.isoformat()}) == 422
    assert status(**{"from": now.isoformat(), "to": now.isoformat()}) == 422
    assert status(**{"from": (now + timedelta(hours=1)).isoformat(), "to": now.isoformat()}) == 422
    assert status(**{"from": "2026-12-20T10:00:00"}) == 422  # no time zone
    assert status(**{"from": "yesterday"}) == 422
    body = analytics(client, to=(now - timedelta(days=2)).isoformat())
    assert datetime.fromisoformat(body["to"]) - datetime.fromisoformat(body["from"]) == timedelta(hours=24)


def test_one_slow_turn_is_traced_to_its_stages(call, agent, client, db):
    agent.decider.delay = 0.6  # the slow stage this trace must point at
    with call() as c:
        _, stt = begin(c)
        c.hint("start")
        c.say(stt, "s1", ANSWER)
        c.hint("stop")
        c.event("answer.committed")
        probe, _ = c.event("question")
        turn = probe["body"]["turnId"]
        generation = c.heard()

        def report(turn_id, gen, **values):
            c.socket.send("telemetry", {"turnId": turn_id, "generation": gen, **values})

        report(str(uuid.uuid4()), generation, audibleMs=5)  # not a prompt that was spoken
        report(turn, 999, audibleMs=5)  # not a generation that was played
        report(turn, generation, audibleMs=3100, bufferMs=40)
        until(lambda: db.events.find_one({"type": "telemetry", "turnId": turn}))
        attempt = c.person.attempt

    assert db.events.count_documents({"type": "telemetry"}) == 1
    sign_in(client)
    body = timings(client, attempt).json()
    assert body["providerMode"] == "fixture"
    row = next(r for r in body["turns"] if r["turnId"] == turn)
    assert row["outcome"] == "slow" and row["audibleMs"] == 3100 and row["bufferMs"] == 40
    assert row["decisionMs"] >= 550 and row["traceId"]  # a 600 ms delay; Windows timers can fire early
    assert row["endpointMs"] >= row["sttMs"] >= 0 and row["ttsFirstAudioMs"] >= 0
    assert row["interruptMs"] is None and row["resumeMs"] is None
    totals_ = analytics(client)
    assert totals_["audibleMs"]["count"] == 1 and totals_["active"] == 1
    usage = until(lambda: db.attempts.find_one({"_id": attempt}).get("usage"))
    assert usage["ttsChars"] > 0 and usage["framesDropped"] == 0


def test_interruptions_false_alarms_repeats_and_reconnects_are_counted(call, agent, client, db):
    agent.decider = None
    with call() as c:
        question, _ = c.event("question")
        turn = question["body"]["turnId"]
        end, _ = c.event("audio.end")
        generation = end["body"]["generation"]
        c.socket.send("interrupt", {"generation": generation, "playedSamples": 960, "source": "speech"})
        c.socket.send("telemetry", {"turnId": turn, "generation": generation, "interruptMs": 180})
        until(lambda: db.events.find_one({"type": "interrupt.false"}))  # a cough: no words followed
        c.heard()
        c.button("repeat", turn)
        until(lambda: db.events.find_one({"type": "control.repeat"}))
        stt = c.mic()
        c.say(stt, "s1", PLAIN)
        c.event("answer.committed")
        person = c.person
    again = c.socket.__class__(person, tab=c.socket.tab)
    with again as socket:
        socket.ready(db)

    sign_in(client)
    body = analytics(client)
    assert body["interruptCount"] == 1 and body["falseInterruptCount"] == 1 and body["repeatCount"] == 1
    assert body["interruptMs"] == {"count": 1, "p50": 180.0, "p95": 180.0, "missing": 0, "timeouts": 0}
    assert (body["reconnectAttempts"], body["reconnectSuccesses"]) == (1, 1)
    assert body["resumeMs"] == {"count": 0, "p50": None, "p95": None, "missing": 1, "timeouts": 0}
    row = next(r for r in timings(client, person.attempt).json()["turns"] if r["turnId"] == turn)
    assert row["interruptMs"] == 180


def test_operator_totals_and_access_logs_carry_no_ids(db, settings, caplog):
    import asyncio

    from app.db.client import get_db, make_client

    seed(db, [], usage={"framesIn": 1000, "framesDropped": 3, "peakInputQueue": 4})
    seed(db, [], usage={"framesDropped": 2, "peakInputQueue": 9, "inputTokens": 50})

    async def read():
        mongo = make_client(settings)
        try:
            return await totals(get_db(mongo, settings))
        finally:
            await mongo.close()

    out = asyncio.run(read())
    assert (out["framesDropped"], out["peakInputQueue"], out["inputTokens"], out["sttAudioSeconds"]) == (5, 9, 50, 32.0)
    assert out["providerSpend"] is None and out["ttsChars"] is None and "_id" not in str(out)

    redact_access_log()
    secret = str(uuid.uuid4())
    with caplog.at_level(logging.INFO, "uvicorn.access"):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "10.0.0.1:5", "GET", f"/api/v1/attempts/{secret}/timings?x={secret}", "1.1", 200)
    assert secret not in caplog.text and "10.0.0.1" not in caplog.text and "/api/v1/attempts/:id/timings" in caplog.text

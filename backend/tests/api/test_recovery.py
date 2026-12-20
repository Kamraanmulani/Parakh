"""B09 (S4, S11): both commit boundaries, one completion, drain. Fake speech, real replica set."""
# ruff: noqa: F811  (imported pytest fixtures are requested by parameter name)

from __future__ import annotations

import asyncio
import signal
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import main
from app.db.client import get_db, make_client
from app.domain import completion
from app.interview.graph import Interviewer, Trigger
from app.voice.agent import SessionStore
from app.worker.claims import claim_job
from tests.api.test_recruiter_api import API, headers
from tests.api.test_voice_agent import ANSWER, agent, ask, begin, call, decisions  # noqa: F401
from tests.api.test_voice_gateway import consented, recruiter, until  # noqa: F401
from tests.api.test_voice_turns import Call


def attempt(db, c) -> dict:
    return db.attempts.find_one({"_id": c.person.attempt})


def released(db, c) -> None:
    until(lambda: "lease" not in attempt(db, c))


def finish(person, epoch, key=None):
    return person.http.post(f"{API}/attempts/{person.attempt}/finish", json={"epoch": epoch},
                            headers=headers(person.csrf, key or str(uuid.uuid4())))


def assert_one_completion(db, c) -> dict:
    saved = attempt(db, c)
    assert saved["status"] == "completed" and "lease" not in saved and "pendingPrompt" not in saved
    assert saved["evaluation"] == {"state": "queued", "tries": 0, "runAfter": saved["endedAt"]}
    assert db.events.count_documents({"attemptId": c.person.attempt, "type": "attempt.completed"}) == 1
    assert db.capacity.find_one({"_id": "demo"})["seats"] == []
    turns = [t["_id"] for t in db.turns.find({"attemptId": c.person.attempt}).sort("ordinal", 1)]
    assert saved["snapshot"]["turnIds"] == turns and len(saved["snapshot"]["digest"]) == 64
    assert saved["purgeAt"] - saved["endedAt"] == timedelta(days=7)
    return saved


def test_crash_after_commit_restores_on_another_process(call, db, agent, settings, app):
    with call() as c:
        _, stt = begin(c)
        agent.decider.delay = 30
        c.say(stt, "s1", ANSWER)
        committed, _ = c.event("answer.committed")  # the client is treated as never seeing this
    released(db, c)
    deadline = attempt(db, c)["deadlineAt"]
    answer_id = committed["body"]["turnId"]
    assert attempt(db, c)["checkpoint"]["turnId"] == answer_id

    second = main.create_app(settings)  # a fresh gateway with no memory of the first
    with TestClient(second, base_url="https://testserver") as other:
        second.state.voice.decider = type(agent.decider)()
        second.state.voice.turn_config = agent.turn_config
        c.person.http = TestClient(second, base_url="https://testserver", cookies=c.person.http.cookies)
        c.person.http.portal = other.portal
        with Call(other, second, db, c.person) as back:
            probe, _ = back.event("question")
            assert probe["body"]["kind"] == "probe"
            assert back.socket.epoch == 2
    saved = attempt(db, c)
    assert saved["deadlineAt"] == deadline and saved["lastCommittedTurnId"] == answer_id
    assert db.turns.count_documents({"attemptId": c.person.attempt, "speaker": "candidate"}) == 1
    assert [d["reasonCode"] for d in decisions(db, c.person.attempt)][-1] == "PROBE_STALE_READ"


def test_crash_before_commit_asks_again_and_excludes_the_fragment(call, db, agent):
    with call() as c:
        core, stt = begin(c)
        c.say(stt, "s1", "The price cache", final=False)
        until(lambda: attempt(db, c).get("capture"))
    released(db, c)
    assert attempt(db, c)["capture"]["promptTurnId"] == core["body"]["turnId"]
    assert c.answers() == []
    with Call(c.client, c.app, db, c.person) as back:
        note, _ = back.event("recover")
        assert note["body"]["code"] == "ANSWER_NOT_SAVED" and note["body"]["action"] == "repeat"
        again, _ = back.event("audio.begin")
        assert again["body"]["turnId"] == core["body"]["turnId"]
        back.heard()
        back.say(back.mic(), "s1", ANSWER)
        back.event("answer.committed")
    [answer] = back.answers()
    assert "speech_gap" in answer["flags"] and answer["text"] == ANSWER
    saved = attempt(db, c)
    assert saved.get("capture") is None and saved["captureGaps"] == [core["body"]["turnId"]]


def test_a_processed_trigger_is_never_counted_twice(call, db, agent, app):
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        committed, _ = c.event("answer.committed")
        ask(c, "probe")
        before = attempt(db, c)["interview"]
        ref = committed["body"]["turnId"]
        db.attempts.update_one({"_id": c.person.attempt},
                               {"$set": {"interview.trigger": {"kind": "answer", "ref": ref}}})
        session = app.state.voice.sessions[c.person.attempt]

        async def replay():
            again = Interviewer(SessionStore(session), agent.decider, agent.clock, timeout_s=5)
            return await again.run(Trigger("answer", ref))

        assert c.client.portal.call(replay) is None
    assert attempt(db, c)["interview"]["probes"] == before["probes"]
    assert db.turns.count_documents({"attemptId": c.person.attempt, "kind": "probe"}) == 1


def test_finish_keeps_recognized_speech_and_replays_one_receipt(call, db, agent):
    agent.turn_config.endpoint_s = agent.turn_config.stuck_speech_s = 30
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        c.event("caption.final")
        epoch = attempt(db, c)["epoch"]
        stale = finish(c.person, epoch - 1)
        assert stale.status_code == 409 and stale.json()["code"] == "STALE_EPOCH"
        key = str(uuid.uuid4())
        first = finish(c.person, epoch, key)
        assert first.status_code == 202, first.text
        c.event("answer.committed")
        done, _ = c.event("completed")
        assert c.socket.next() == 1000
        assert done["eventSeq"] == attempt(db, c)["snapshot"]["finalSeq"]
    assert finish(c.person, epoch, key).json() == first.json()
    assert finish(c.person, epoch).json() == first.json()
    saved = assert_one_completion(db, c)
    assert saved["endReason"] == "finished" and saved["snapshot"]["exclusions"] == []
    [answer] = c.answers()
    assert "cutoff" in answer["flags"] and answer["_id"] in saved["snapshot"]["turnIds"]
    ticket = c.person.ticket(str(uuid.uuid4()), epoch=epoch)
    assert ticket.status_code == 409 and ticket.json()["code"] == "ATTEMPT_CLOSED"
    assert c.person.snapshot().json()["allowedActions"] == ["withdraw"]


def test_finish_racing_the_expiry_sweep_makes_one_manifest_and_job(call, db, agent, settings):
    with call() as c:
        core, _ = begin(c)
    released(db, c)
    db.attempts.update_one({"_id": c.person.attempt},
                           {"$set": {"deadlineAt": datetime.now(UTC) - timedelta(seconds=1)}})

    async def race():
        client = make_client(settings)
        try:
            database = get_db(client, settings)
            one = completion.complete(client, database, c.person.attempt, reason="finished", retention_days=7)
            results = await asyncio.gather(
                one, completion.sweep_expired(client, database, 7), completion.sweep_expired(client, database, 7))
            return results, await claim_job(database, synthetic_only=True)
        finally:
            await client.close()

    (receipt, *swept), job = asyncio.run(race())
    assert int(receipt.created) + sum(swept) == 1 and job is None  # queued until the evaluator exists
    saved = assert_one_completion(db, c)
    assert saved["endReason"] == "deadline" and saved["endedAt"] == saved["deadlineAt"]
    assert {"turnId": core["body"]["turnId"], "reason": "unanswered"} in saved["snapshot"]["exclusions"]


def test_an_http_read_finishes_an_expired_interview_and_withdrawal_wins(call, db, agent):
    with call() as c:
        begin(c)
    released(db, c)
    past = {"$set": {"deadlineAt": datetime.now(UTC) - timedelta(seconds=1)}}
    db.attempts.update_one({"_id": c.person.attempt}, past)
    assert c.person.snapshot().json()["status"] == "completed"
    assert_one_completion(db, c)
    assert c.person.withdraw().status_code == 202
    assert attempt(db, c)["evaluation"]["state"] == "cancelled"

    with call() as other:
        begin(other)
        assert other.person.withdraw().status_code == 202
    db.attempts.update_one({"_id": other.person.attempt}, past)
    refused = finish(other.person, attempt(db, other)["epoch"])
    assert refused.status_code == 409 and refused.json()["code"] == "ATTEMPT_CLOSED"
    assert attempt(db, other)["status"] == "withdrawn" and "snapshot" not in attempt(db, other)


def test_the_natural_close_completes_once_the_goodbye_is_heard(call, db, agent):
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", "End the interview please")
        c.event("recover")
        c.heard()
        c.say(stt, "s2", "Yes")
        ask(c, "closing")
        c.event("completed")
        assert c.socket.next() == 1000
    assert assert_one_completion(db, c)["endReason"] == "closed"


def test_finish_needs_a_started_interview(client, db, recruiter):
    person = consented(client, recruiter)
    refused = finish(person, 0)
    assert refused.status_code == 409 and refused.json()["code"] == "ATTEMPT_CLOSED"
    assert db.attempts.find_one({"_id": person.attempt})["status"] == "setup"


def test_sigterm_fails_readiness_and_drains_before_the_server_closes():
    assert threading.current_thread() is threading.main_thread()
    seen = []

    async def drain():
        seen.append("drained")

    stub = SimpleNamespace(state=SimpleNamespace(draining=False, voice=SimpleNamespace(drain=drain)))
    original = signal.signal(signal.SIGTERM, lambda *_: seen.append("server"))

    async def scenario():
        restore = main._drain_on_sigterm(stub)
        signal.raise_signal(signal.SIGTERM)
        await asyncio.sleep(0.05)
        restore()

    try:
        asyncio.run(scenario())
    finally:
        signal.signal(signal.SIGTERM, original)
    assert stub.state.draining and seen == ["server", "drained"]

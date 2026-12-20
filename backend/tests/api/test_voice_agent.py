"""The interviewer over a real socket and replica set: fake speech, scripted model, shifted clock."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.interview import prompts
from app.voice.agent import SessionStore
from app.voice.session import VoiceSession
from app.voice.turns import TurnConfig
from tests.api.test_voice_gateway import consented, recruiter, until  # noqa: F401
from tests.api.test_voice_turns import FAST, Call

ANSWER = "The price cache entry expires every five minutes"
PROBE_Q = "When a price changes within those five minutes, what does a reader see?"
PRIVATE = ("PROBE_STALE_READ", "STALE_READ_WINDOW", "reasonCode", "gapCode", "rubricAnchors",
           "Names expiry only", "trade-off")


class Scripted:
    """A model that probes the stale read, after `delay` seconds."""

    def __init__(self):
        self.payloads, self.delay, self.reply = [], 0, {}

    async def decide(self, payload, schema, *, timeout_s):
        self.payloads.append(payload)
        await asyncio.sleep(self.delay)
        data = json.loads(payload.split("\n")[1])
        probe = "probe" in data["permittedActions"]
        return json.dumps({
            "intent": "answer", "criterionId": data["competency"]["criterionId"],
            "action": "probe" if probe else "next", "gapCode": "STALE_READ_WINDOW" if probe else None,
            "proposedQuestion": PROBE_Q if probe else "", "supportTurnIds": [data["latestTurnId"]], **self.reply})


class Clock:
    def __init__(self):
        self.offset = 0

    def __call__(self):
        return datetime.now(UTC) + timedelta(seconds=self.offset)


@pytest.fixture
def agent(client, app):
    voice = app.state.voice
    voice.turn_config = TurnConfig(**FAST, clock_poll_s=0.05)
    voice.decider, voice.clock, voice.decision_timeout_s = Scripted(), Clock(), 20
    return voice


@pytest.fixture
def call(client, app, db, recruiter, agent):  # noqa: F811
    def make():
        return Call(client, app, db, consented(client, recruiter))

    return make


def ask(c, kind):
    """The next question of this kind, played through. Returns (event, everything before it)."""
    event, skipped = c.event("question")
    assert event["body"]["kind"] == kind, event
    c.heard()
    return event, skipped


def begin(c):
    opening, _ = ask(c, "opening")
    assert opening["body"]["text"] == prompts.OPENING
    core, _ = ask(c, "core")
    return core, c.mic()


def decisions(db, attempt):
    return list(db.events.find({"attemptId": attempt, "reasonCode": {"$exists": True}}).sort("seq", 1))


def test_a_grounded_probe_is_saved_before_it_is_spoken(call, db):
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        committed, before = c.event("answer.committed")
        probe, between = c.event("question")
        assert probe["body"]["text"] == PROBE_Q and probe["body"]["kind"] == "probe"
        assert not [e for e in between if isinstance(e, bytes)]
        # Already durable when the candidate first learns of it.
        event = decisions(db, c.person.attempt)[-1]
        assert (event["type"], event["reasonCode"], event["gapCode"], event["source"]) == (
            "question", "PROBE_STALE_READ", "STALE_READ_WINDOW", "model")
        assert event["trigger"] == f"answer:{committed['body']['turnId']}"
        assert event["supportTurnIds"] == [committed["body"]["turnId"]]
        assert event["remainingS"] > 1100 and event["promptVersion"] == prompts.PROMPT_VERSION
        assert event["telemetry"]["decisionMs"] >= 0 and event["turnId"] == probe["body"]["turnId"]
        begin_, _ = c.event("audio.begin")
        assert event["generation"] == begin_["body"]["generation"]
        attempt = db.attempts.find_one({"_id": c.person.attempt})
        assert attempt["interview"]["trigger"] is None
        assert attempt["pendingPrompt"]["turnId"] == probe["body"]["turnId"]
        end, rest = c.event("audio.end")
        seen = json.dumps([e for e in [committed, probe, begin_, end, *before, *between, *rest]
                           if isinstance(e, dict)])
        snapshot = c.person.http.get(f"/api/v1/attempts/{c.person.attempt}").text
        for private in PRIVATE:
            assert private not in seen and private not in snapshot


def test_more_speech_during_a_decision_replaces_it(call, db, agent):
    with call() as c:
        _, stt = begin(c)
        agent.decider.delay = 0.8
        c.say(stt, "s1", ANSWER)
        c.event("answer.committed")
        c.say(stt, "s2", "and the product page shows that cached price")
        second, _ = c.event("answer.committed")
        probe, _ = c.event("question")
        assert probe["body"]["kind"] == "probe"
        [_, _, decided] = decisions(db, c.person.attempt)  # greeting, core, one probe
        assert decided["trigger"] == f"answer:{second['body']['turnId']}"
        assert "product page" in agent.decider.payloads[-1] and "five minutes" in agent.decider.payloads[-1]


def test_reconnect_finishes_the_decision_for_a_saved_answer(call, db, agent):
    with call() as c:
        _, stt = begin(c)
        agent.decider.delay = 30
        c.say(stt, "s1", ANSWER)
        c.event("answer.committed")
    until(lambda: "lease" not in db.attempts.find_one({"_id": c.person.attempt}))
    agent.decider.delay = 0
    with Call(c.client, c.app, db, c.person) as back:
        probe, _ = back.event("question")
        assert probe["body"]["kind"] == "probe"
    assert [d["reasonCode"] for d in decisions(db, c.person.attempt)] == ["OPENING", "CORE", "PROBE_STALE_READ"]
    assert db.turns.count_documents({"attemptId": c.person.attempt, "speaker": "candidate"}) == 1


def test_a_stale_socket_cannot_save_a_decision(call, db, agent):
    with call() as c:
        _, stt = begin(c)
        agent.decider.delay = 0.6
        c.say(stt, "s1", ANSWER)
        c.event("answer.committed")
        db.attempts.update_one({"_id": c.person.attempt}, {"$inc": {"epoch": 1}})
        error, _ = c.event("error")
        assert error["body"]["code"] == "STALE_EPOCH"
    assert db.turns.count_documents({"attemptId": c.person.attempt, "kind": "probe"}) == 0


def test_a_correction_is_linked_and_the_original_kept(call, db):
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        first, _ = c.event("answer.committed")
        ask(c, "probe")
        c.say(stt, "s2", "Actually the entry expires every ten minutes")
        second, _ = c.event("answer.committed")
    turn = db.turns.find_one({"_id": second["body"]["turnId"]})
    assert (turn["kind"], turn["supersedesId"]) == ("correction", first["body"]["turnId"])
    assert db.turns.find_one({"_id": first["body"]["turnId"]})["text"] == ANSWER


def test_controls_repeat_and_skip(call, db):
    with call() as c:
        core, _ = begin(c)
        c.button("repeat", core["body"]["turnId"])
        again, _ = c.event("audio.begin")
        assert again["body"]["turnId"] == core["body"]["turnId"]
        c.heard()
        c.button("skip", core["body"]["turnId"])
        following, _ = ask(c, "core")
        assert following["body"]["text"] != core["body"]["text"]
    assert [d["reasonCode"] for d in decisions(db, c.person.attempt)][-2:] == ["REPEAT", "SKIP_NEXT"]


def test_a_spoken_end_needs_yes_and_no_keeps_going(call, db):
    with call() as c:
        core, stt = begin(c)
        c.say(stt, "s1", "Can we end the interview")
        event, _ = c.event("recover")
        assert event["body"]["action"] == "confirm_end"
        c.heard()
        c.say(stt, "s2", "No")
        again, _ = c.event("audio.begin")
        assert again["body"]["turnId"] == core["body"]["turnId"]
        c.heard()
        c.say(stt, "s3", "End the interview please")
        c.event("recover")
        c.heard()
        c.say(stt, "s4", "Yes")
        closing, _ = ask(c, "closing")
        assert closing["body"]["text"] == prompts.CLOSING_ENDED
        c.say(stt, "s5", ANSWER)
        time.sleep(0.4)
        assert c.answers() == []
    assert [d["reasonCode"] for d in decisions(db, c.person.attempt)][-3:] == [
        "CONFIRM_END", "CONFIRM_END", "END_CONFIRMED"]


def test_the_reserve_boundary_keeps_recognized_speech_and_advances(call, db, agent):
    agent.turn_config = TurnConfig(**{**FAST, "endpoint_s": 30, "stuck_speech_s": 30}, clock_poll_s=0.05)
    with call() as c:
        core, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        c.event("caption.final")
        agent.clock.offset = 1005  # inside the 200 s kept for the two later questions
        committed, _ = c.event("answer.committed")
        following, _ = ask(c, "core")
        assert following["body"]["text"] != core["body"]["text"]
    assert "cutoff" in db.turns.find_one({"_id": committed["body"]["turnId"]})["flags"]
    assert decisions(db, c.person.attempt)[-1]["reasonCode"] == "RESERVE_NEXT_CORE"


def test_warnings_closing_and_the_hard_deadline(call, db, agent):
    with call() as c:
        begin(c)
        agent.clock.offset = 1185
        warning, _ = c.event("time.warning")
        assert warning["body"]["scope"] in ("session", "topic")
        closing, _ = c.event("question")
        assert closing["body"]["kind"] == "closing"
        agent.clock.offset = 1300
        error, _ = c.event("error")
        assert error["body"]["code"] == "DEADLINE_PASSED" and c.socket.next() == 1000
    cues = [e["cue"] for e in db.events.find({"attemptId": c.person.attempt, "type": "time.cue"})]
    assert len(cues) == len(set(cues)) and "warn30" in cues
    # The jump passed the reserve boundary too: inside the closing allowance that still closes.
    assert decisions(db, c.person.attempt)[-1]["reasonCode"] == "TIME_CLOSE"


def test_a_cue_cannot_discard_a_closing_that_is_already_saved(call, db, monkeypatch):
    mark, load = VoiceSession.mark_fired, SessionStore.load

    async def slow_load(store):
        await asyncio.sleep(0.2)  # the reserve decision has not started saving when the close cue is read
        return await load(store)

    async def slow_mark(session, key):
        if key == "close":
            await asyncio.sleep(0.5)  # the reserve decision saves its closing meanwhile
        await mark(session, key)

    monkeypatch.setattr(VoiceSession, "mark_fired", slow_mark)
    with call() as c:
        begin(c)
        monkeypatch.setattr(SessionStore, "load", slow_load)
        c.client.app.state.voice.clock.offset = 1185
        closing, _ = c.event("question")
        assert closing["body"]["kind"] == "closing"
        c.event("audio.begin")

"""`/api/v1/voice` admission, protocol, framing and teardown on a real replica set, fake speech only."""

from __future__ import annotations

import asyncio
import json
import struct
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.websockets import WebSocketDisconnect

from app.providers.fixtures import FixtureProviders, FixtureSTT, FixtureTTS
from app.providers.speech import Segment
from app.voice import protocol as p
from tests.api.test_candidate_api import Candidate, Recruiter, past
from tests.api.test_recruiter_api import API

URL = f"wss://testserver{API}/voice"
ORIGIN = "http://localhost:3000"


def until(predicate, timeout: float = 5.0):
    end = time.monotonic() + timeout
    while not (value := predicate()):
        assert time.monotonic() < end, "condition never became true"
        time.sleep(0.01)
    return value


@pytest.fixture(autouse=True)
def no_turn_loop(client, app):
    app.state.voice.controller = None  # these tests exercise the gateway alone


@pytest.fixture
def recruiter(client):
    return Recruiter(client)


@pytest.fixture
def voice(client, app) -> FixtureProviders:
    return app.state.voice.providers


def consented(client, recruiter) -> Candidate:
    person = Candidate(client, recruiter.secret())
    assert person.consent().status_code == 200
    return person


def attempt_of(db, person) -> dict:
    return db.attempts.find_one({"_id": person.attempt})


class Socket:
    def __init__(self, person, *, tab=None, takeover=False, ticket=None, origin=ORIGIN,
                 protocols=(p.SUBPROTOCOL,)):
        self.person, self.tab = person, tab or str(uuid.uuid4())
        self.takeover, self.ticket, self.origin, self.protocols = takeover, ticket, origin, list(protocols)
        self.seq, self.epoch, self.stream = 0, 0, 0

    def __enter__(self):
        self.context = self.person.http.websocket_connect(
            URL, subprotocols=self.protocols, headers={"origin": self.origin})
        self.ws = self.context.__enter__()
        return self

    def __exit__(self, *exc):
        return self.context.__exit__(*exc)

    def issue(self, db) -> str:
        epoch = attempt_of(db, self.person)["epoch"]
        response = self.person.ticket(self.tab, epoch=epoch, takeover=self.takeover)
        assert response.status_code == 200, response.text
        self.epoch = epoch
        return response.json()["ticket"]

    def envelope(self, kind, body, **changes) -> dict:
        self.seq += 1
        return {"v": 1, "type": kind, "id": str(uuid.uuid4()), "attempt": self.person.attempt,
                "epoch": self.epoch, "seq": self.seq, "ack": 0, "body": body, **changes}

    def send(self, kind, body, **changes) -> dict:
        message = self.envelope(kind, body, **changes)
        self.ws.send_text(json.dumps(message))
        return message

    def hello(self, ticket, **changes):
        self.send("hello", {"ticket": ticket, "clientId": self.tab}, **changes)

    def next(self):
        """An event dict, PCM bytes, or an int close code."""
        message = self.ws.receive()
        if message["type"] == "websocket.close":
            return message["code"]
        if message.get("bytes") is not None:
            return message["bytes"]
        p.parse_event(message["text"], direction="server")
        return json.loads(message["text"])

    def expect(self, kind: str) -> dict:
        event = self.next()
        assert isinstance(event, dict) and event["type"] == kind, event
        return event

    def refused(self, code: str, close: int = 1008):
        assert self.expect("error")["body"]["code"] == code
        assert self.next() == close

    def ready(self, db) -> dict:
        self.hello(self.issue(db))
        event = self.expect("ready")
        self.epoch, self.stream = event["epoch"], event["body"]["streamId"]
        return event

    def pcm(self, number, stream=None, size=1024):
        self.ws.send_bytes(struct.pack("!II", self.stream if stream is None else stream, number) + b"\1" * size)


# -- admission --------------------------------------------------------------------------------


def test_admission_sets_the_clock_once_and_releases_on_close(client, db, recruiter, voice):
    person = consented(client, recruiter)
    before = datetime.now(UTC)
    with Socket(person) as socket:
        ready = socket.ready(db)
        body = ready["body"]
        assert (ready["epoch"], ready["seq"], body["epoch"], body["streamId"]) == (1, 1, 1, 1)
        assert body["media"]["inputSamples"] == 512 and body["activePrompt"] is None
        attempt = attempt_of(db, person)
        assert attempt["status"] == "live" and attempt["lease"]["clientId"] == socket.tab
        deadline = attempt["deadlineAt"]
        budget = db.roles.find_one({"_id": recruiter.role_id})["budgetS"]
        assert timedelta(seconds=budget - 5) < deadline - before <= timedelta(seconds=budget + 1)
        assert [s["epoch"] for s in db.capacity.find_one({"_id": "demo"})["seats"]] == [1]
        event = db.events.find_one({"attemptId": person.attempt, "type": "session.admitted"})
        assert event["traceId"] and event["helloWaitMs"] >= 0 and event["seq"] == body["lastSeq"]
    closed = until(lambda: db.events.find_one({"attemptId": person.attempt, "type": "session.closed"}))
    assert closed["durationMs"] >= 0
    until(lambda: "lease" not in attempt_of(db, person))
    assert db.capacity.find_one({"_id": "demo"})["seats"] == []

    with Socket(person) as again:
        ready = again.ready(db)
        assert ready["epoch"] == 2 and ready["body"]["streamId"] == 2
        assert ready["body"]["lastSeq"] > body["lastSeq"]
        assert attempt_of(db, person)["deadlineAt"] == deadline
    assert voice.calls == 0


def test_upgrade_is_refused_before_any_provider(client, app, db, recruiter, voice):
    good = consented(client, recruiter)
    unconsented = Candidate(client, recruiter.secret())
    declined = Candidate(client, recruiter.secret())
    declined.consent("decline")
    late = consented(client, recruiter)
    db.attempts.update_one({"_id": late.attempt}, {"$set": {"deadlineAt": past()}})
    expired = consented(client, recruiter)
    db.sessions.update_many({"attemptId": expired.attempt}, {"$set": {"expiresAt": past()}})
    stale = consented(client, recruiter)
    db.attempts.update_one({"_id": stale.attempt}, {"$set": {"consent.noticeVersion": "v0"}})

    anonymous = Candidate(client, recruiter.secret())
    anonymous.http.cookies.clear()
    cases = [Socket(good, origin="https://evil.example"), Socket(good, protocols=["interview.v2"]),
             Socket(good, protocols=[]), Socket(unconsented), Socket(declined), Socket(late),
             Socket(expired), Socket(stale), Socket(anonymous)]
    for socket in cases:
        with pytest.raises(WebSocketDisconnect) as refused, socket:
            pass
        assert refused.value.code == 1008
    assert voice.calls == 0 and db.events.count_documents({}) == 0


@pytest.mark.parametrize("name, code", [
    ("binary", "AUDIO_BEFORE_READY"), ("garbage", "BAD_MESSAGE"), ("unknown_field", "BAD_MESSAGE"),
    ("direction", "BAD_MESSAGE"), ("not_hello", "PROTOCOL_ERROR"), ("seq", "PROTOCOL_ERROR"),
    ("attempt", "PROTOCOL_ERROR"), ("epoch", "STALE_EPOCH"), ("ack", "BAD_ACK"),
    ("ticket", "TICKET_INVALID"), ("tab", "TICKET_INVALID"), ("expired", "TICKET_INVALID")])
def test_bad_hello_spends_nothing(client, db, recruiter, voice, name, code):
    person = consented(client, recruiter)
    with Socket(person) as socket:
        ticket = socket.issue(db)
        if name == "binary":
            socket.pcm(0, stream=1)
        elif name == "garbage":
            socket.ws.send_text("{")
        elif name == "unknown_field":
            socket.hello(ticket, extra=1)
        elif name == "direction":
            socket.send("ping", {"nonce": "x"})
        elif name == "not_hello":
            socket.send("mute", {"muted": True})
        elif name == "seq":
            socket.hello(ticket, seq=2)
        elif name == "attempt":
            socket.hello(ticket, attempt=str(uuid.uuid4()))
        elif name == "epoch":
            socket.hello(ticket, epoch=7)
        elif name == "ack":
            socket.hello(ticket, ack=99)
        elif name == "ticket":
            socket.hello("forged")
        elif name == "tab":
            socket.tab = str(uuid.uuid4())
            socket.hello(ticket)
        else:
            db.sessions.update_many({}, {"$set": {"ticketExpiresAt": past()}})
            socket.hello(ticket)
        socket.refused(code)
    attempt = attempt_of(db, person)
    assert attempt["epoch"] == 0 and attempt["status"] == "setup" and "deadlineAt" not in attempt
    assert voice.calls == 0


def test_oversize_hello_timeout_duplicate_ticket_and_early_audio(client, app, db, recruiter, voice):
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.hello("x" * 17000)
        socket.refused("MESSAGE_TOO_LARGE", 1009)

    app.state.voice.config.hello_timeout_s = 0.2
    with Socket(person) as socket:
        socket.refused("HELLO_TIMEOUT")
    app.state.voice.config.hello_timeout_s = 5

    with Socket(person) as first:
        ticket = first.issue(db)
        first.hello(ticket)
        first.expect("ready")
    until(lambda: "lease" not in attempt_of(db, person))
    with Socket(person, tab=first.tab) as replay:
        replay.epoch = 1
        replay.hello(ticket)
        replay.refused("TICKET_INVALID")

    with Socket(person, tab=first.tab) as eager:
        eager.hello(eager.issue(db))
        eager.pcm(0, stream=2)
        eager.refused("AUDIO_BEFORE_READY")
    until(lambda: "lease" not in attempt_of(db, person))
    assert voice.calls == 0


def test_capacity_is_bounded_and_a_refused_ticket_survives(client, app, db, recruiter):
    app.state.settings = app.state.settings.model_copy(update={"max_live_sessions": 1})
    one, two = consented(client, recruiter), consented(client, recruiter)
    with Socket(one) as first:
        first.ready(db)
        with Socket(two) as second:
            ticket = second.issue(db)
            second.hello(ticket)
            second.refused("CAPACITY_FULL", 1013)
        assert attempt_of(db, two)["status"] == "setup"
    until(lambda: not db.capacity.find_one({"_id": "demo"})["seats"])
    with Socket(two, tab=second.tab) as retry:
        retry.epoch = 0
        retry.hello(ticket)
        retry.expect("ready")


def test_takeover_fences_the_old_socket(client, db, recruiter):
    person = consented(client, recruiter)
    with Socket(person) as old:
        old.ready(db)
        with Socket(person, takeover=True) as new:
            assert new.ready(db)["epoch"] == 2
            old.refused("STALE_EPOCH")
            # the old socket's teardown must not free the new owner's lease
            until(lambda: not db.events.find_one({"type": "session.closed"}))
            assert attempt_of(db, person)["lease"]["clientId"] == new.tab
            assert [s["epoch"] for s in db.capacity.find_one({"_id": "demo"})["seats"]] == [2]


# -- JSON after ready ---------------------------------------------------------------------------


@pytest.mark.parametrize("changes, code", [
    ({"epoch": 0}, "STALE_EPOCH"), ({"epoch": 9}, "STALE_EPOCH"), ({"seq": 5}, "OUT_OF_ORDER"),
    ({"v": 2}, "BAD_MESSAGE"), ({"ack": 999}, "PROTOCOL_ERROR"), ({"attempt": str(uuid.uuid4())}, "PROTOCOL_ERROR")])
def test_bad_messages_close_the_socket(client, db, recruiter, voice, changes, code):
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        socket.send("mute", {"muted": True}, **changes)
        socket.refused(code)
    assert voice.calls == 0


def test_commands_are_deduplicated_and_stale_prompts_ignored(client, app, db, recruiter):
    turn = str(uuid.uuid4())
    controls = []

    async def ask(session):
        await session.publish_question(turn, "What happens when the price changes?", "core")

    async def on_control(session, kind, turn_id):
        controls.append((kind, turn_id))

    app.state.voice.on_ready, app.state.voice.on_control = ask, on_control
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        question = socket.expect("question")
        assert question["eventSeq"] == question["ack"] > 1
        socket.send("repeat", {"turnId": str(uuid.uuid4())})
        message = socket.send("repeat", {"turnId": turn}, ack=question["eventSeq"])
        socket.ws.send_text(json.dumps(message))  # exact resend
        socket.seq += 1
        socket.ws.send_text(json.dumps({**message, "seq": socket.seq}))  # resend under a new seq
        socket.send("skip", {"turnId": turn})
        until(lambda: len(controls) == 2)
    assert controls == [("repeat", turn), ("skip", turn)]
    assert db.events.count_documents({"type": "control.repeat"}) == 1
    seqs = [e["seq"] for e in db.events.find({"attemptId": person.attempt}).sort("seq", 1)]
    assert seqs == list(range(1, len(seqs) + 1))
    assert attempt_of(db, person)["pendingPrompt"]["turnId"] == turn


def test_heartbeat_keeps_an_answering_client_and_drops_a_silent_one(client, app, db, recruiter):
    app.state.voice.config.ping_s = 0.15
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        for _ in range(4):
            socket.send("pong", {"nonce": socket.expect("ping")["body"]["nonce"]})
        socket.expect("ping")
        socket.expect("ping")
        socket.refused("HEARTBEAT_LOST", 1013)


def test_heartbeat_notices_a_newer_epoch_and_a_revoked_session(client, app, db, recruiter):
    app.state.voice.config.ping_s = 0.15
    for change in ("epoch", "logout"):
        person = consented(client, recruiter)
        with Socket(person) as socket:
            socket.ready(db)
            if change == "epoch":
                db.attempts.update_one({"_id": person.attempt}, {"$inc": {"epoch": 1}})
            else:
                db.sessions.update_many({"attemptId": person.attempt}, {"$set": {"revokedAt": datetime.now(UTC)}})
            event = socket.next()
            while event["type"] == "ping":
                event = socket.next()
            assert event["body"]["code"] == "STALE_EPOCH" and socket.next() == 1008


def test_deadline_withdrawal_and_drain_end_the_socket(client, app, db, recruiter):
    person = consented(client, recruiter)
    db.attempts.update_one({"_id": person.attempt},
                           {"$set": {"deadlineAt": datetime.now(UTC) + timedelta(seconds=1)}})
    with Socket(person) as socket:
        socket.ready(db)
        done = socket.expect("completed")
        assert done["body"]["status"] == "completed" and socket.next() == 1000
    assert attempt_of(db, person)["endReason"] == "deadline"

    withdrawn = consented(client, recruiter)
    with Socket(withdrawn) as socket:
        socket.ready(db)
        assert withdrawn.withdraw().status_code == 202
        socket.refused("ATTEMPT_CLOSED")

    other = consented(client, recruiter)
    with Socket(other) as socket:
        socket.ready(db)
        client.portal.call(app.state.voice.drain)
        assert socket.expect("draining")["body"]["retryAfterMs"] == 1000
        assert socket.next() == 1012


# -- microphone -----------------------------------------------------------------------------------


def test_frames_are_stripped_ordered_and_captioned(client, db, recruiter, voice):
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        socket.pcm(0, stream=99)  # obsolete stream
        assert voice.calls == 0
        socket.send("speech.start", {"streamId": socket.stream, "sampleIndex": 0})
        for number in (0, 1, 1, 0):  # duplicates and late frames are dropped
            socket.pcm(number)
        stt = until(lambda: voice.stts[0] if voice.stts and len(voice.stts[0].received) == 2 else None)
        assert [len(f) for f in stt.received] == [1024, 1024]
        socket.pcm(5)
        assert socket.expect("recover")["body"] == {
            "code": "CAPTURE_GAP", "action": "repeat", "message": "Some audio was lost. Please repeat that."}
        until(lambda: len(stt.received) == 3)
        socket.send("mute", {"muted": True})
        socket.pcm(6)
        socket.send("mute", {"muted": False})
        socket.send("speech.stop", {"streamId": socket.stream, "sampleIndex": 4096})
        socket.pcm(7)
        until(lambda: len(stt.received) == 4)
        for segment in (Segment("s1", "five", False), Segment("s1", "five minutes", True),
                        Segment("s1", "stale partial", False), Segment("s1", "five minutes", True),
                        Segment("s2", "x" * 9000, True)):
            client.portal.call(stt.emit, segment)
        assert socket.expect("caption.partial")["body"]["text"] == "five"
        assert socket.expect("caption.final")["body"]["text"] == "five minutes"
        assert len(socket.expect("caption.final")["body"]["text"]) == 3000
    until(lambda: stt.closed)
    timed = until(lambda: db.events.find_one({"type": "stt.segment"}))
    assert timed["telemetry"]["endpointMs"] >= 0
    closed = until(lambda: db.events.find_one({"type": "session.closed"}))
    assert closed["framesIn"] == 4 and closed["gaps"] == 1 and closed["framesStale"] == 3


@pytest.mark.parametrize("size, close, code", [
    (1022, 1008, "BAD_FRAME"), (1023, 1008, "BAD_FRAME"), (1026, 1009, "FRAME_TOO_LARGE"),
    (-4, 1008, "BAD_FRAME")])
def test_malformed_frames(client, db, recruiter, voice, size, close, code):
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        if size < 0:
            socket.ws.send_bytes(b"\0\0\0\1")
        else:
            socket.pcm(0, size=size)
        socket.refused(code, close)
    assert voice.calls == 0


class StuckSTT(FixtureSTT):
    async def send(self, pcm):
        await asyncio.sleep(3600)


def test_a_stuck_provider_and_a_flood_stay_bounded(client, app, db, recruiter):
    voice = app.state.voice.providers = FixtureProviders(stt_factory=StuckSTT)
    app.state.voice.config.flood_limit = 40
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        session = app.state.voice.sessions[person.attempt]
        for number in range(14):
            socket.pcm(number)
        assert socket.expect("recover")["body"]["code"] == "CAPTURE_GAP"
        assert session.input.qsize() <= 10
        for number in range(14, 100):
            socket.pcm(number)
        event = socket.next()
        while event["type"] == "recover":
            event = socket.next()
        assert event["body"]["code"] == "AUDIO_FLOOD" and socket.next() == 1008
    assert voice.calls == 1


def test_missing_speech_adapter_is_reported(client, app, db, recruiter):
    class Broken(FixtureProviders):
        def stt(self):
            raise RuntimeError("no adapter")

    app.state.voice.providers = Broken()
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        socket.pcm(0)
        socket.pcm(1)
        assert socket.expect("recover")["body"]["code"] == "CAPTURE_GAP"  # the one reconnect
        assert socket.expect("recover")["body"]["action"] == "rescreen"


# -- playback -------------------------------------------------------------------------------------


def speak_on_ready(app, samples, turn):
    app.state.voice.providers = FixtureProviders(tts_factory=lambda: FixtureTTS(samples=samples))

    async def ask(session):
        await session.publish_question(turn, "What happens when the price changes?", "core")

    app.state.voice.on_ready = ask


def test_output_frames_pacing_and_delivery(client, app, db, recruiter):
    turn = str(uuid.uuid4())
    speak_on_ready(app, 24000 // 2 + 100, turn)  # 25 full frames and a 100-sample tail
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        socket.expect("question")
        generation = socket.expect("audio.begin")["body"]["generation"]
        started, frames = time.monotonic(), []
        while isinstance(item := socket.next(), bytes):
            frames.append(item)
        elapsed = time.monotonic() - started
        assert item["type"] == "audio.end" and item["body"] == {"turnId": turn, "generation": generation}
        assert [len(f) for f in frames] == [968] * 25 + [208]
        for number, frame in enumerate(frames):
            p.validate_frame(frame, direction="output", identity=generation, number=number,
                             final=number == len(frames) - 1)
        assert 0.3 < elapsed < 2  # 0.5 s of audio, at most 80 ms ahead of real time
        playback = {"generation": generation, "playedSamples": 480, "state": "playing"}
        socket.send("playback.progress", playback)
        socket.send("playback.progress", {**playback, "playedSamples": 960})
        socket.send("playback.end", {**playback, "playedSamples": 12100, "state": "ended"})
        socket.send("telemetry", {"turnId": turn, "generation": generation, "audibleMs": 900})
        until(lambda: db.events.find_one({"type": "telemetry"}))
    played = list(db.events.find({"type": "playback"}).sort("seq", 1))
    assert [e["delivery"] for e in played] == ["started", "complete"]
    assert played[0]["telemetry"]["ttsFirstAudioMs"] >= 0
    assert attempt_of(db, person)["pendingPrompt"]["delivery"] == "complete"


def test_interrupt_cancels_and_the_queue_is_capped(client, app, db, recruiter):
    turn = str(uuid.uuid4())
    speak_on_ready(app, 24000 * 20, turn)
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        socket.expect("question")
        generation = socket.expect("audio.begin")["body"]["generation"]
        assert isinstance(socket.next(), bytes)
        session = app.state.voice.sessions[person.attempt]
        until(lambda: len(session.audio) == 16)  # 320 ms, and the synthesizer waits
        time.sleep(0.1)
        assert len(session.audio) <= 16
        socket.send("interrupt", {"generation": generation, "playedSamples": 480, "source": "manual"})
        event = socket.next()
        while isinstance(event, bytes):
            event = socket.next()
        assert event["type"] == "audio.cancel" and event["body"]["generation"] == generation
        until(lambda: session.synthesis.done() and not session.audio)
        socket.send("interrupt", {"generation": generation, "playedSamples": 480, "source": "manual"})
        socket.send("mute", {"muted": False})
        session_next = client.portal.call(session.speak, turn, "Again.")
        assert session_next == generation + 1
        assert socket.expect("audio.begin")["body"]["generation"] == session_next  # nothing stale first
        assert struct.unpack("!II", socket.next()[:8]) == (session_next, 0)
    assert [e["delivery"] for e in db.events.find({"type": "playback"})] == ["interrupted"]


def test_tts_failure_cancels_and_offers_replay(client, app, db, recruiter):
    class Failing(FixtureTTS):
        async def synthesize(self, text):
            yield b"\0" * 961
            raise ConnectionError

    turn = str(uuid.uuid4())
    speak_on_ready(app, 0, turn)
    app.state.voice.providers = FixtureProviders(tts_factory=Failing)
    person = consented(client, recruiter)
    with Socket(person) as socket:
        socket.ready(db)
        seen = []
        while not seen or not (isinstance(seen[-1], dict) and seen[-1]["type"] == "recover"):
            seen.append(socket.next())
        kinds = [e["type"] for e in seen if isinstance(e, dict)]
        assert kinds == ["question", "audio.begin", "audio.cancel", "recover"]


def test_the_daily_limit_counts_first_starts_only(client, app, db, recruiter):
    app.state.settings = app.state.settings.model_copy(update={"demo_daily_budget": 1})
    one, two = consented(client, recruiter), consented(client, recruiter)
    with Socket(one) as first:
        first.ready(db)
    until(lambda: not db.capacity.find_one({"_id": "demo"})["seats"])
    with Socket(one) as resumed:  # a reconnect is not a new interview
        resumed.ready(db)
    with Socket(two) as second:
        second.hello(second.issue(db))
        second.refused("CAPACITY_FULL", 1013)
    assert "deadlineAt" not in attempt_of(db, two)
    assert db.capacity.find_one({"_id": "demo"})["spentUnits"] == 1
    db.capacity.update_one({"_id": "demo"}, {"$set": {"day": "2000-01-01"}})  # the next day
    until(lambda: not db.capacity.find_one({"_id": "demo"})["seats"])
    with Socket(two, tab=second.tab) as again:
        again.ready(db)

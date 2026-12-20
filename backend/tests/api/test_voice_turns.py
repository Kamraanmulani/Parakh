"""The turn loop (S3) over a real socket and replica set, with fake speech and short timers."""

from __future__ import annotations

import asyncio
import time

import pytest

from app.providers.fixtures import FixtureProviders, FixtureSTT, FixtureTTS
from app.providers.speech import Segment
from app.voice.turns import TurnConfig
from tests.api.test_voice_gateway import Socket, consented, recruiter, until  # noqa: F401

FAST = {"endpoint_s": 0.15, "hesitation_s": 0.5, "stuck_speech_s": 1.0, "nudge_s": 30, "help_s": 60,
        "false_alarm_s": 0.2, "false_alarm_max_s": 1.0, "played_grace_s": 30, "echo_tail_s": 0.4}
ANSWER = "Readers keep getting the old amount until it expires"


@pytest.fixture
def speech(client, app) -> FixtureProviders:
    app.state.voice.turn_config = TurnConfig(**FAST)
    app.state.voice.decider = None  # the loop alone: B08's decisions are tested in test_voice_agent
    return app.state.voice.providers


def timers(app, **changes):
    app.state.voice.turn_config = TurnConfig(**{**FAST, **changes})


class Call:
    """A connected candidate who has just been asked the first question."""

    def __init__(self, client, app, db, person):
        self.client, self.app, self.db, self.person = client, app, db, person
        self.socket = Socket(person)

    def __enter__(self):
        self.socket.__enter__()
        self.socket.ready(self.db)
        self.frame = 0
        return self

    def __exit__(self, *exc):
        return self.socket.__exit__(*exc)

    def event(self, kind: str) -> tuple[dict, list]:
        """The next event of this type, plus everything skipped on the way."""
        skipped = []
        while True:
            item = self.socket.next()
            assert not isinstance(item, int), f"closed {item} while waiting for {kind}: {skipped}"
            if isinstance(item, dict) and item["type"] == kind:
                return item, skipped
            skipped.append(item)

    def heard(self) -> int:
        """Receive one spoken line and report it played. Returns its generation."""
        end, _ = self.event("audio.end")
        generation = end["body"]["generation"]
        self.socket.send("playback.end", {"generation": generation, "playedSamples": 2400, "state": "ended"})
        return generation

    def mic(self) -> FixtureSTT:
        """Send one frame so the upstream stream exists."""
        self.socket.pcm(self.frame)
        self.frame += 1
        providers = self.app.state.voice.providers
        return until(lambda: providers.stts[-1] if providers.stts and providers.stts[-1].received else None)

    def say(self, stt, segment_id: str, text: str, final: bool = True):
        self.client.portal.call(stt.emit, Segment(segment_id, text, final))

    def hint(self, kind: str):
        self.socket.send(f"speech.{kind}", {"streamId": self.socket.stream, "sampleIndex": 0})

    def button(self, kind: str, turn_id: str):
        self.socket.send(kind, {"turnId": turn_id})

    def answers(self) -> list[dict]:
        return list(self.db.turns.find({"attemptId": self.person.attempt, "speaker": "candidate"}).sort("ordinal", 1))


@pytest.fixture
def call(client, app, db, recruiter, speech):  # noqa: F811
    def make():
        return Call(client, app, db, consented(client, recruiter))

    return make


def quiet_for(call_, seconds: float):
    """Nothing but what a later event would skip: assert the database gained no answer."""
    time.sleep(seconds)
    assert call_.answers() == []


def test_fixed_prompt_merges_segments_and_commits_once(call, db):
    with call() as c:
        question, _ = c.event("question")
        assert question["body"]["kind"] == "core"
        c.heard()
        stt = c.mic()
        c.hint("start")
        c.say(stt, "s1", "Readers keep", final=False)
        _partial, _ = c.event("caption.partial")
        c.say(stt, "s1", "Readers keep getting the old amount and")
        c.event("caption.final")
        c.say(stt, "s1", "Readers keep getting the old amount and")  # duplicate segment
        quiet_for(c, 0.3)  # still speaking: no commit
        c.hint("stop")
        quiet_for(c, 0.25)  # trailing "and": the longer hesitation window
        c.say(stt, "s2", "that lasts until it expires")
        committed, skipped = c.event("answer.committed")
        assert committed["body"]["text"] == "Readers keep getting the old amount and that lasts until it expires"
        assert committed["body"]["segmentIds"] == ["s1", "s2"]
        assert committed["body"]["promptTurnId"] == question["body"]["turnId"]
        assert committed["eventSeq"] == committed["ack"]
        assert [e["type"] for e in skipped if isinstance(e, dict)] == ["caption.final"]
        [answer] = c.answers()
        prompt = db.turns.find_one({"_id": question["body"]["turnId"]})
        assert (prompt["ordinal"], answer["ordinal"]) == (1, 2)
        assert prompt["delivery"] == "complete" and answer["parentTurnId"] == prompt["_id"]
        attempt = db.attempts.find_one({"_id": c.person.attempt})
        assert attempt["lastCommittedTurnId"] == answer["_id"] and attempt["pendingPrompt"] is None
        timing = db.events.find_one({"type": "answer.committed"})["telemetry"]
        assert timing["endpointMs"] >= 100 and timing["sttMs"] >= 100

        c.say(stt, "s3", "and writers should clear it")  # a late addition is saved, linked and labelled
        late, _ = c.event("answer.committed")
        assert late["body"]["promptTurnId"] == question["body"]["turnId"]
        assert "continuation" in c.answers()[1]["flags"]


def test_silence_nudges_once_then_offers_help(app, call):
    timers(app, nudge_s=0.3, help_s=0.9)
    with call() as c:
        first = c.heard()
        nudge, _ = c.event("audio.begin")
        assert nudge["body"]["generation"] == first + 1
        c.heard()
        help_, _ = c.event("recover")
        assert (help_["body"]["code"], help_["body"]["action"]) == ("NO_AUDIO", "device")
        assert c.answers() == []


def test_silence_with_live_audio_offers_repeat_and_mute_stops_the_clock(app, call, db):
    timers(app, nudge_s=0.4, help_s=0.6)
    with call() as c:
        c.socket.send("mute", {"muted": True})
        c.heard()
        time.sleep(0.8)
        c.socket.send("mute", {"muted": False})
        c.mic()
        _, skipped = c.event("audio.begin")
        assert not [e for e in skipped if isinstance(e, dict) and e["type"] == "recover"]
        c.heard()
        help_, _ = c.event("recover")
        assert help_["body"]["code"] == "SILENCE"


def test_cough_replays_the_prompt_without_a_probe(call, db):
    with call() as c:
        question, _ = c.event("question")
        begin, _ = c.event("audio.begin")
        first = begin["body"]["generation"]
        c.socket.send("interrupt", {"generation": first, "playedSamples": 480, "source": "speech"})
        c.event("audio.cancel")
        c.hint("stop")
        replay, skipped = c.event("audio.begin")
        assert replay["body"] == {"turnId": question["body"]["turnId"], "generation": first + 1}
        assert not [e for e in skipped if isinstance(e, dict) and e["type"] == "question"]
        assert c.answers() == []
        assert db.turns.count_documents({"attemptId": c.person.attempt}) == 1
        played = db.events.find_one({"type": "playback", "delivery": "interrupted"})
        assert played["playedSamples"] == 480


def test_real_speech_after_an_interrupt_is_not_replayed_over(call):
    with call() as c:
        begin, _ = c.event("audio.begin")
        c.socket.send("interrupt", {"generation": begin["body"]["generation"], "playedSamples": 0,
                                    "source": "speech"})
        c.event("audio.cancel")
        stt = c.mic()
        c.say(stt, "s1", ANSWER)
        _, skipped = c.event("answer.committed")
        assert not [e for e in skipped if isinstance(e, dict) and e["type"] == "audio.begin"]


def test_our_own_voice_is_neither_captioned_nor_scored(call, db):
    with call() as c:
        question, _ = c.event("question")
        stt = c.mic()
        c.say(stt, "echo", " ".join(question["body"]["text"].split()[:8]))
        c.heard()
        quiet_for(c, 0.3)
        c.say(stt, "s1", ANSWER)
        committed, skipped = c.event("answer.committed")
        assert committed["body"]["segmentIds"] == ["s1"]
        captions = [e["body"]["segmentId"] for e in skipped if isinstance(e, dict) and e["type"] == "caption.final"]
        assert captions == ["s1"]
    closed = until(lambda: db.events.find_one({"type": "session.closed"}))
    assert closed["echoes"] == 1


def test_repeat_clarify_and_skip_are_never_answers(call, db):
    with call() as c:
        question, _ = c.event("question")
        turn = question["body"]["turnId"]
        c.heard()
        stt = c.mic()
        c.say(stt, "s1", "Sorry, could you repeat the question please?")
        again, _ = c.event("audio.begin")
        assert again["body"]["turnId"] == turn
        c.heard()
        c.button("repeat", turn)
        c.heard()
        c.button("clarify", turn)
        rephrased, _ = c.event("question")
        assert rephrased["body"]["kind"] == "clarification"
        assert rephrased["body"]["text"].startswith("Let me put it another way. ")
        c.heard()
        c.button("skip", rephrased["body"]["turnId"])
        c.heard()
        quiet_for(c, 0.3)
        skipped = db.turns.find_one({"_id": rephrased["body"]["turnId"]})
        assert skipped["flags"] == ["skipped"] and skipped["parentTurnId"] == turn
        assert db.events.count_documents({"type": "control.repeat"}) == 2  # one spoken, one pressed


def test_a_spoken_end_request_needs_confirmation(call, db):
    with call() as c:
        c.heard()
        stt = c.mic()
        c.say(stt, "s1", "Can we end the interview")
        event, _ = c.event("recover")
        assert event["body"]["action"] == "confirm_end"
        assert c.answers() == [] and db.attempts.find_one({"_id": c.person.attempt})["status"] == "live"


def test_an_uncertain_term_is_confirmed_once(call):
    with call() as c:
        question, _ = c.event("question")
        assert "cache" in question["body"]["text"].lower()
        c.heard()
        stt = c.mic()
        c.say(stt, "s1", "The price cash expires every five minutes")
        c.event("answer.committed")
        confirm, _ = c.event("question")
        assert confirm["body"]["kind"] == "clarification" and "cache" in confirm["body"]["text"]
        c.heard()
        c.say(stt, "s2", "Yes I meant the price cash")
        c.event("answer.committed")
        assert c.app.state.voice.sessions[c.person.attempt].turns.confirmed
        first, second = c.answers()
        assert "unconfirmed_term" in first["flags"] and "cash" in first["text"]  # the original is kept
        assert second["parentTurnId"] == confirm["body"]["turnId"]


def test_disconnect_drops_the_fragment_and_asks_again(call, db):
    with call() as c:
        question, _ = c.event("question")
        c.heard()
        stt = c.mic()
        c.hint("start")
        c.say(stt, "s1", "Readers keep")
        c.event("caption.final")
    closed = until(lambda: db.events.find_one({"type": "session.closed"}))
    assert closed["uncommittedSegments"] == 1 and c.answers() == []
    until(lambda: "lease" not in db.attempts.find_one({"_id": c.person.attempt}))
    with Call(c.client, c.app, db, c.person) as back:
        begin, skipped = back.event("audio.begin")
        assert begin["body"]["turnId"] == question["body"]["turnId"]
        assert not [e for e in skipped if isinstance(e, dict) and e["type"] == "question"]
        assert db.turns.count_documents({"attemptId": c.person.attempt}) == 1


class Slow(FixtureTTS):
    async def synthesize(self, text):
        await asyncio.sleep(0.5)
        async for chunk in super().synthesize(text):
            yield chunk


def test_interrupt_before_delayed_audio_discards_all_of_it(app, call):
    app.state.voice.providers = FixtureProviders(tts_factory=Slow)
    with call() as c:
        begin, _ = c.event("audio.begin")
        c.socket.send("interrupt", {"generation": begin["body"]["generation"], "playedSamples": 0,
                                    "source": "manual"})
        c.event("audio.cancel")
        time.sleep(0.8)
        stt = c.mic()
        c.say(stt, "s1", ANSWER)
        _, skipped = c.event("answer.committed")
        assert [e for e in skipped if isinstance(e, bytes)] == []


def test_tts_is_retried_once_before_any_audio(app, call):
    attempts = []

    class Flaky(FixtureTTS):
        async def synthesize(self, text):
            attempts.append(text)
            if len(attempts) == 1:
                raise ConnectionError
            async for chunk in super().synthesize(text):
                yield chunk

    app.state.voice.providers = FixtureProviders(tts_factory=Flaky)
    app.state.voice.config.retry_delay_s = 0.01
    with call() as c:
        _, skipped = c.event("audio.end")
        assert len([e for e in skipped if isinstance(e, bytes)]) == 5
        assert len(attempts) == 2


def test_a_dropped_stt_stream_reconnects_once(call, db):
    with call() as c:
        c.heard()
        first = c.mic()
        c.client.portal.call(first.close)  # the provider hangs up
        gap, _ = c.event("recover")
        assert gap["body"]["code"] == "CAPTURE_GAP"
        second = c.mic()
        assert second is not first
        c.say(second, "s1", ANSWER)
        committed, _ = c.event("answer.committed")
        assert committed["body"]["segmentIds"] == ["r1-s1"]
        assert "speech_gap" in c.answers()[0]["flags"]
        c.client.portal.call(second.close)
        lost, _ = c.event("recover")
        assert lost["body"]["action"] == "rescreen"

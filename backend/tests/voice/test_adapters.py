"""Gnani adapters against fake SDK clients (no network, no billed call) and the text rules."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from gnani.tts import TTSAudioChunkEvent, TTSCompletedEvent

from app.providers.gnani_stt import GnaniSTT
from app.providers.gnani_tts import GnaniTTS
from app.providers.speech import ProviderError, Segment
from app.voice.turns import ambiguity, control_intent, hesitant


class FakeSTT:
    def __init__(self, config, events=()):
        self.config, self._events, self.sent, self.closed, self.connects = config, events, [], False, 0

    async def connect(self):
        self.connects += 1
        return SimpleNamespace(raw={"config": self.config})

    async def send_audio(self, pcm):
        self.sent.append(pcm)

    async def events(self):
        for event in self._events:
            yield event

    async def close(self):
        self.closed = True


def transcript(segment_id, text, **raw):
    return SimpleNamespace(raw={"type": "transcript", **raw}, segment_id=segment_id, segment_index="0", text=text)


GOOD = {"sample_rate": 16000, "chunk_size": 512}


async def test_stt_opens_on_first_audio_and_maps_segments():
    fake = FakeSTT(GOOD, [SimpleNamespace(raw={"type": "speech_start"}), transcript("a", " five ", is_final=False),
                          transcript("a", "five minutes"), transcript("b", "  ")])
    stt = GnaniSTT("unused", "prisma-v3.0", client=fake)
    assert fake.connects == 0
    await stt.open()
    await stt.send(b"\0" * 1024)
    await stt.send(b"\1" * 1024)
    assert fake.connects == 1 and [len(f) for f in fake.sent] == [1024, 1024]
    assert [s async for s in stt.events()] == [Segment("a", "five", False), Segment("a", "five minutes", True)]
    await stt.close()
    assert fake.closed


async def test_stt_refuses_an_unexpected_format_and_provider_errors():
    stt = GnaniSTT("unused", "prisma-v3.0", client=FakeSTT({"sample_rate": 8000, "chunk_size": 512}))
    with pytest.raises(ProviderError):
        await stt.send(b"\0" * 1024)
    assert [s async for s in stt.events()] == []
    failing = GnaniSTT("unused", "prisma-v3.0",
                       client=FakeSTT(GOOD, [SimpleNamespace(raw={"type": "error", "message": "secret"})]))
    await failing.send(b"\0" * 1024)
    with pytest.raises(ProviderError, match="stt_provider_error"):
        await anext(failing.events())


def tts(*events):
    class Client:
        request = None

        async def synthesize_events(self, text, **options):
            Client.request = {"text": text, **options}
            for event in events:
                yield event

    return GnaniTTS("unused", "timbre-v3.0", "Arko", client=Client()), Client


def done():
    return TTSCompletedEvent.__new__(TTSCompletedEvent)


def audio(data):
    event = TTSAudioChunkEvent.__new__(TTSAudioChunkEvent)
    object.__setattr__(event, "data", data)
    return event


async def test_tts_requests_the_browser_format():
    adapter, client = tts(audio(b"\1\0" * 700), audio(b"\2\0"), done())
    assert b"".join([c async for c in adapter.synthesize("Why?")]) == b"\1\0" * 700 + b"\2\0"
    config = client.request["audio_config"].to_dict()
    assert (config["sample_rate"], config["encoding"], config["container"]) == (24000, "linear_pcm", "raw")
    assert client.request["voice"] == "Arko" and client.request["language"] == "en-IN"


@pytest.mark.parametrize("events, code", [
    ((b"RIFF0000",), "tts_unexpected_container"), ((b"\0\0",), "tts_truncated")])
async def test_tts_rejects_containers_and_truncation(events, code):
    adapter, _ = tts(*[audio(data) for data in events])
    with pytest.raises(ProviderError, match=code):
        _ = [c async for c in adapter.synthesize("Why?")]


@pytest.mark.parametrize("said, intent", [
    ("Sorry, could you repeat that?", "repeat"), ("Can you say that again please", "repeat"), ("Pardon?", "repeat"),
    ("What do you mean by that", "clarify"), ("skip this question", "skip"), ("I want to end the interview", "end"),
    ("I would repeat the write to every replica", None), ("We skip the cache for writes", None),
    ("The page can end the session when the token expires", None)])
def test_only_bare_requests_are_controls(said, intent):
    assert control_intent(said) == intent


def test_confirmation_and_hesitation_rules():
    question = "A cache entry has a five-minute TTL."
    assert "cache" in ambiguity("the price cash expires", question)
    assert "five minutes" in ambiguity("five seconds, sorry, five minutes", question)
    assert ambiguity("five seconds to refresh and five minutes to expire", question) is None
    assert ambiguity("we keep cash at the till", "How do payments work?") is None
    assert hesitant("It expires and") and hesitant("Well,") and not hesitant("It expires.")


@pytest.mark.parametrize("model, hinted", [("prisma-v3.0", True), ("prisma-v2.5", False), ("", False)])
def test_stt_sends_keyword_hints_only_where_supported(model, hinted):
    headers = GnaniSTT("unused", model)._build()._build_headers("id")  # builds, never connects
    assert ("cache" in headers.get("x-keywords", "")) is hinted

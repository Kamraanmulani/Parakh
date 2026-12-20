"""Synthetic transports only: no account, device, DNS or provider calls."""
import asyncio
import base64
import binascii
import io
import json
import socket
import time
import wave

import httpx
import pytest

from app.probe import frames
from app.probe.providers import (
    GnaniStt,
    GnaniTts,
    ProviderBlocked,
    decode_sse_audio,
    safe_error,
)
from app.probe.reply import openai_structured
from app.probe.run import FIXTURE_REPLY, cancel_check, main, parser, run_live


@pytest.fixture(autouse=True)
def no_live_access(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Synthetic tests cannot resolve provider addresses")
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    for name in ("GNANI_API_KEY", "OPENAI_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)


async def test_cancel_short_failed_and_stalled_sources_terminate():
    class Source:
        def __init__(self, mode):
            self.mode, self.closed = mode, False

        async def synthesize(self, text):
            try:
                if self.mode == "error":
                    raise RuntimeError("synthetic failure")
                if self.mode == "stall":
                    await asyncio.Event().wait()
                yield b"\0" * 960
            finally:
                self.closed = True

    for mode, error in (("short", ProviderBlocked), ("error", RuntimeError), ("stall", TimeoutError)):
        source = Source(mode)
        async with asyncio.timeout(1):
            with pytest.raises(error):
                await cancel_check(source, timeout_s=0.03)
        assert source.closed


class Wire:
    """A websocket-shaped fake passed to the real pinned Gnani SDK."""
    state = type("State", (), {"name": "OPEN"})()

    def __init__(self, messages=(), on_send=None):
        self.queue = asyncio.Queue()
        for message in messages:
            self.queue.put_nowait(json.dumps(message) if isinstance(message, dict) else message)
        self.sent, self.times, self.closed, self.on_send = [], [], False, on_send

    def __aiter__(self):
        return self

    async def __anext__(self):
        message = await self.queue.get()
        if message is None:
            raise StopAsyncIteration
        return message

    async def send(self, message):
        self.sent.append(message)
        self.times.append(time.perf_counter())
        if self.on_send:
            self.on_send(self)

    async def close(self):
        self.closed = True
        self.queue.put_nowait(None)


async def test_sdk_stt_handshake_pacing_revisions_and_silence(monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    from gnani.stt import client as sdk

    def events(wire):
        n = len(wire.sent)
        message = {"type": "speech_start"} if n == 1 else {
            "type": "transcript", "segment_id": "segment-1" if n < 4 else "segment-2",
            "text": "five seconds" if n == 2 else "five minutes",
        }
        if n == 2:
            message["is_final"] = False
        wire.queue.put_nowait(json.dumps(message))

    wire = Wire([{"type": "connected", "config": {"sample_rate": 16000, "chunk_size": 512,
                                                     "model": "prisma-v3.0", "secret": "do-not-copy"}}], events)

    async def connect(url, **kwargs):
        assert url == "wss://api.vachana.ai/stt/v3/stream"
        headers = kwargs.get("additional_headers", kwargs.get("extra_headers"))
        assert headers["x-api-key-id"] == "synthetic-key"
        assert headers["lang_code"] == "en-IN" and headers["x-model"] == "prisma-v3.0"
        assert headers["x-format"] == "verbatim"
        return wire

    monkeypatch.setattr(sdk.websockets, "connect", connect)

    async def source():
        for i in range(4):
            yield frames.pack(9, i, (b"\1\0" if i < 2 else b"\0\0") * 512)

    stt = GnaniStt(drain_s=0.02)
    async with asyncio.timeout(2):
        received = [event async for event in stt.stream(source())]
    assert [event.kind for event in received] == ["partial", "final", "final"]
    assert [event.segment_id for event in received] == ["segment-1", "segment-1", "segment-2"]
    assert all(type(data) is bytes and len(data) == 1024 for data in wire.sent)
    assert all(b - a >= 0.029 for a, b in zip(wire.times, wire.times[1:]))
    assert wire.closed and len(wire.sent) == 4
    assert stt.observations["observedModel"] == "prisma-v3.0"
    assert "do-not-copy" not in json.dumps(stt.observations)
    assert "five minutes" not in json.dumps(stt.observations)


async def test_sdk_missing_connected_config_rejects_before_sending(monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    from gnani.stt import client as sdk
    wire = Wire([{"type": "connected"}])

    async def connect(*args, **kwargs):
        return wire

    monkeypatch.setattr(sdk.websockets, "connect", connect)

    async def source():
        yield frames.pack(1, 0, b"\0" * 1024)

    async with asyncio.timeout(2):
        with pytest.raises(ProviderBlocked, match="stt_connected_format_unconfirmed"):
            _ = [event async for event in GnaniStt(drain_s=0).stream(source())]
    assert not wire.sent and wire.closed


async def test_sdk_tts_cancel_then_clean_request(monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    from gnani.tts import client as sdk
    wires = []

    async def connect(url, **kwargs):
        assert url == "wss://api.vachana.ai/api/v1/tts"
        wire = Wire([{"type": "audio", "data": {"audio": base64.b64encode(b"\1\0" * 2000).decode()}},
                     {"type": "complete"}])
        wires.append(wire)
        return wire

    monkeypatch.setattr(sdk.websockets, "connect", connect)
    tts = GnaniTts()
    result = await cancel_check(tts)
    assert result["framesBeforeCancel"] == 3 and wires[0].closed
    chunks = [part async for part in tts.synthesize("A second clean request?")]
    assert b"".join(chunks) == b"\1\0" * 2000
    assert len(wires) == 2 and wires[1].closed and tts.completed
    request = json.loads(wires[1].sent[0])
    assert request["voice"] == "Shivani" and request["model"] == "timbre-v3.0"
    assert request["audio_config"]["container"] == "raw"
    assert request["audio_config"]["sample_rate"] == 24000


@pytest.mark.parametrize("ending,code", [(b"x", "tts_odd_pcm_tail"), (b"", "tts_missing_completion")])
async def test_sdk_tts_rejects_incomplete_or_odd_pcm(monkeypatch, ending, code):
    from gnani.tts import client as sdk
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    messages = [b"\0" * 960 + ending]
    if ending:
        messages.append({"type": "complete"})
    messages.append(None)
    wire = Wire(messages)

    async def connect(*args, **kwargs):
        return wire

    monkeypatch.setattr(sdk.websockets, "connect", connect)
    with pytest.raises(ProviderBlocked, match=code):
        _ = [part async for part in GnaniTts().synthesize("Question?")]
    assert wire.closed


async def test_sse_multiline_wav_and_final_payload(monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    wav = io.BytesIO()
    with wave.open(wav, "wb") as target:
        target.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        target.writeframes(b"\1\0" * 500)
    encoded = base64.b64encode(wav.getvalue()).decode()

    def handler(request):
        assert request.url.path == "/api/v1/tts/sse"
        body = 'event: chunk\ndata: {"audio":\ndata: "' + encoded + '"}\n\n'
        body += 'event: complete\ndata: {"is_final":true,"audio":"AAA="}\n\n'
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    tts = GnaniTts(transport="sse", http_transport=httpx.MockTransport(handler))
    chunks = [part async for part in tts.synthesize("Question?")]
    assert b"".join(chunks) == b"\1\0" * 500 + b"\0\0"
    assert tts.completed and len(chunks[-1]) == 42
    with pytest.raises(binascii.Error):
        decode_sse_audio("not-valid-base64")


async def test_openai_uses_actual_transcript_and_strict_schema(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_MODEL", "approved-model-placeholder")

    def handler(request):
        body = json.loads(request.content)
        assert request.url == "https://api.openai.com/v1/responses"
        assert request.headers["authorization"] == "Bearer synthetic-key"
        assert body["store"] is False and "tools" not in body
        assert json.loads(body["input"])["turns"][0]["text"] == "five seconds, sorry, five minutes"
        schema = body["text"]["format"]["schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        return httpx.Response(200, json={"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": FIXTURE_REPLY.model_dump_json()}]}]})

    reply = await openai_structured("five seconds, sorry, five minutes", transport=httpx.MockTransport(handler))
    assert reply == FIXTURE_REPLY


@pytest.mark.parametrize("body", [
    {"status": "incomplete"},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
    {"status": "completed", "output": []},
])
async def test_openai_refusal_or_incomplete_fails_closed(monkeypatch, body):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_MODEL", "approved-model-placeholder")
    with pytest.raises(ValueError):
        await openai_structured("fixture", transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))


async def test_http_error_output_omits_body_and_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-print")
    monkeypatch.setenv("LLM_MODEL", "approved-model-placeholder")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await openai_structured("private speech", transport=httpx.MockTransport(
            lambda request: httpx.Response(429, text="do-not-print private speech")))
    assert safe_error(caught.value) == {"type": "HTTPStatusError", "httpStatus": 429}


def test_unapproved_live_never_loads_env_or_starts_loop(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Approval must precede secret reads and event-loop setup")
    monkeypatch.setattr("app.probe.run.load_env", forbidden)
    monkeypatch.setattr(asyncio, "run", forbidden)
    path = tmp_path / "blocked.json"
    assert main(["--mode", "live", "--env-file", "never-read", "--out", str(path)]) == 2
    result = json.loads(path.read_text())
    assert result["status"] == "blocked" and "budget_approved" in result["blockedBy"]
    assert main(["--out", str(path)]) == 2  # existing evidence is never overwritten


async def test_missing_credentials_still_blocks_after_attestations():
    args = parser().parse_args(["--mode", "live", "--leg", "decision", "--access-approved", "--budget-approved",
                               "--consent-approved", "--budget-usd", "0.10", "--region", "fictional-approved-region"])
    result = await run_live(args)
    assert result["status"] == "blocked" and "OPENAI_API_KEY" in result["blockedBy"]


@pytest.mark.parametrize("failure", ["closed", "send_failed"])
async def test_stt_early_close_and_sender_failure_stop_session(monkeypatch, failure):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    from gnani.stt import client as sdk

    def send(wire):
        if failure == "send_failed":
            raise OSError("synthetic secret must not be printed")
        wire.queue.put_nowait(None)

    wire = Wire([{"type": "connected", "config": {"sample_rate": 16000, "chunk_size": 512}}], send)

    async def connect(*args, **kwargs):
        return wire

    monkeypatch.setattr(sdk.websockets, "connect", connect)

    async def source():
        for i in range(3):
            yield frames.pack(1, i, b"\0" * 1024)

    async with asyncio.timeout(2):
        with pytest.raises(ExceptionGroup) as caught:
            _ = [event async for event in GnaniStt(drain_s=0).stream(source())]
    assert wire.closed
    assert "synthetic secret" not in json.dumps(safe_error(caught.value))


async def test_incompatible_voice_fails_before_opening_socket():
    with pytest.raises(ProviderBlocked, match="tts_incompatible_voice"):
        _ = [part async for part in GnaniTts(voice="Pranav").synthesize("Question?")]


async def test_sse_truncated_response_is_not_completion(monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "synthetic-key")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text='data: {"audio":"AAA="}\n\n'))
    with pytest.raises(ProviderBlocked, match="tts_missing_completion"):
        _ = [part async for part in GnaniTts(transport="sse", http_transport=transport).synthesize("Question?")]


async def test_complete_pipeline_passes_transcript_and_question_without_logging_them(tmp_path, monkeypatch):
    from app.probe import run
    from app.probe.providers import FixtureTts, SttEvent
    for name in ("OPENAI_API_KEY", "GNANI_API_KEY", "LLM_MODEL"):
        monkeypatch.setenv(name, "synthetic-value")
    clip = tmp_path / "fictional.wav"
    with wave.open(str(clip), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0" * 32000)
    spoken = "The fictional TTL does not guarantee consistency."
    spoken_questions = []

    class Stt:
        def __init__(self, **kwargs):
            self.observations = {"synthetic": True}

        async def stream(self, source):
            async for _ in source:
                pass
            yield SttEvent("final", "s1", "superseded")
            yield SttEvent("final", "s1", spoken)

    class Tts(FixtureTts):
        def __init__(self, **kwargs):
            super().__init__(seconds=0.1)

        async def synthesize(self, text):
            spoken_questions.append(text)
            async for part in super().synthesize(text):
                yield part

    async def decision(text, **kwargs):
        assert text == spoken
        return FIXTURE_REPLY

    monkeypatch.setattr(run, "GnaniStt", Stt)
    monkeypatch.setattr(run, "GnaniTts", Tts)
    monkeypatch.setattr(run, "openai_structured", decision)
    args = parser().parse_args(["--mode", "live", "--clip", str(clip), "--session-seconds", "4",
                               "--access-approved", "--budget-approved", "--consent-approved",
                               "--budget-usd", "0.1", "--region", "synthetic-region"])
    result = await run_live(args)
    assert result["status"] == "transport_only" and result["live"] == "open"
    assert result["checks"]["decision"]["input"] == "stt_transcript"
    assert spoken_questions[0] == FIXTURE_REPLY.proposedQuestion and len(spoken_questions) == 3
    serialized = json.dumps(result)
    assert spoken not in serialized and FIXTURE_REPLY.proposedQuestion not in serialized

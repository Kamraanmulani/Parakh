"""Phase 0 SDK adapters. Transport observations are not a live quality verdict."""
import asyncio
import base64
import io
import json
import math
import os
import struct
import time
import wave
from dataclasses import dataclass
from typing import ClassVar

from .frames import IN_RATE, OUT_RATE, OUT_SAMPLES, chunk, validate_input


class ProviderBlocked(RuntimeError):
    """Only fixed local codes belong here, never provider messages."""


@dataclass
class SttEvent:
    kind: str
    segment_id: str
    text: str


def sine_pcm(rate: int, seconds: float, hz: float = 220.0) -> bytes:
    return b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / rate)))
                    for i in range(int(rate * seconds)))


class FixtureStt:
    def __init__(self, final_text: str):
        self.final_text = final_text

    async def stream(self, frames):
        n = 0
        async for frame in frames:
            validate_input(frame)
            n += 1
            await asyncio.sleep(0)
            if n == 5:
                yield SttEvent("partial", "s1", "The price cache expires")
        yield SttEvent("final", "s1", self.final_text)


class FixtureTts:
    format: ClassVar[dict] = {"encoding": "pcm_s16le", "sampleRate": OUT_RATE, "channels": 1, "source": "fixture"}

    def __init__(self, seconds: float = 2.0, delay_s: float = 0.0):
        self.seconds, self.delay_s = seconds, delay_s

    async def synthesize(self, text):
        for part in chunk(sine_pcm(OUT_RATE, self.seconds), OUT_SAMPLES):
            await asyncio.sleep(self.delay_s)
            yield part


REQUIRED_LIVE = ["GNANI_API_KEY", "OPENAI_API_KEY", "LLM_MODEL"]


def missing_live_env() -> list[str]:
    return [name for name in REQUIRED_LIVE if not os.environ.get(name)]


def safe_error(error: BaseException) -> dict:
    """Never serialize exception messages, response bodies, URLs or request headers."""
    if isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    result = {"type": type(error).__name__}
    cause = error
    for _ in range(8):
        status = getattr(cause, "status_code", None)
        response = getattr(cause, "response", None)
        if response is not None:
            status = getattr(response, "status_code", status)
        if type(status) is int and 100 <= status <= 599:
            result["httpStatus"] = status
            break
        cause = cause.__cause__
        if cause is None:
            break
    if isinstance(error, ProviderBlocked):
        result["code"] = str(error)
    return result


class GnaniStt:
    def __init__(self, *, model="prisma-v3.0", drain_s=2.0, tuning=None, client=None):
        self.model, self.drain_s = model, drain_s
        self.tuning = tuning or {}
        self.client = client
        self.events_meta = {}
        self.observations = {"connected": None, "events": [], "sentFrames": 0,
                             "flush": "silence_then_bounded_drain_no_sdk_flush_ack",
                             "observedModel": None}

    async def stream(self, frames):
        from gnani.stt import GnaniSTTStreamClient
        from gnani.stt.client import StreamErrorEvent, StreamTranscriptEvent

        client = self.client or GnaniSTTStreamClient(
            model=self.model, sample_rate=IN_RATE, language_code="en-IN",
            format="verbatim", **self.tuning,
        )
        start = time.perf_counter()
        q = asyncio.Queue()
        sending_done = False

        async def reader():
            async for event in client.events():
                raw = event.raw
                kind = raw.get("type")
                if kind not in {"transcript", "processing", "speech_start", "speech_end", "vad_start", "vad_end"}:
                    kind = "other"
                self.events_meta[kind] = self.events_meta.get(kind, 0) + 1
                observation = {"type": kind, "atMs": round((time.perf_counter() - start) * 1000)}
                if isinstance(event, StreamErrorEvent):
                    raise ProviderBlocked("stt_provider_error")
                if isinstance(event, StreamTranscriptEvent):
                    final = raw.get("is_final") is not False
                    observation.update(final=final, finalitySource="flag" if "is_final" in raw else "sdk_segment_contract",
                                       hasSegmentId=bool(event.segment_id))
                    await q.put(SttEvent("final" if final else "partial", str(event.segment_id), event.text))
                if len(self.observations["events"]) < 2000:
                    self.observations["events"].append(observation)
            if not sending_done:
                raise ProviderBlocked("stt_closed_before_input_complete")

        async def session():
            nonlocal sending_done
            try:
                async with asyncio.timeout(15):
                    connected = await client.connect()
                # SDK supplies defaults even when the server omits config; inspect raw fields.
                config = connected.raw.get("config", {})
                self.observations["connected"] = {
                    key: config.get(key) if type(config.get(key)) in (int, float, bool) else None
                    for key in ("sample_rate", "chunk_size", "vad_threshold", "min_silence_ms",
                                "min_speech_ms", "min_segment_ms", "max_speech_s", "idle_timeout_sec")
                }
                observed_model = config.get("model")
                if observed_model in {"prisma-v2.5", "prisma-v3.0"}:
                    self.observations["observedModel"] = observed_model
                if config.get("sample_rate") != IN_RATE or config.get("chunk_size") != 512:
                    raise ProviderBlocked("stt_connected_format_unconfirmed")
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(reader())
                    async for frame in frames:
                        _, _, payload = validate_input(frame)
                        await client.send_audio(payload)
                        self.observations["sentFrames"] += 1
                        await asyncio.sleep(0.032)  # no catch-up bursts
                    sending_done = True
                    await asyncio.sleep(self.drain_s)
                    await client.close()
            finally:
                async with asyncio.timeout(12):
                    await client.close()

        task = asyncio.create_task(session())
        pending = None
        try:
            while not task.done() or not q.empty():
                pending = asyncio.create_task(q.get())
                done, _ = await asyncio.wait({pending, task}, return_when=asyncio.FIRST_COMPLETED)
                if pending in done:
                    yield pending.result()
                else:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                pending = None
            await task
        finally:
            task.cancel()
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await asyncio.gather(task, return_exceptions=True)
            self.observations["durationMs"] = round((time.perf_counter() - start) * 1000)


def decode_sse_audio(encoded: str) -> bytes:
    data = base64.b64decode(encoded, validate=True)
    if data.startswith(b"RIFF"):
        with wave.open(io.BytesIO(data)) as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (24000, 1, 2):
                raise ProviderBlocked("tts_wav_format_mismatch")
            data = audio.readframes(audio.getnframes())
    elif data.startswith((b"OggS", b"ID3", b"fLaC")):
        raise ProviderBlocked("tts_unexpected_container")
    return data


class GnaniTts:
    def __init__(self, *, model="timbre-v3.0", voice="Shivani", transport="ws", client=None, http_transport=None):
        self.model, self.voice, self.transport = model, voice, transport
        self.client, self.http_transport = client, http_transport
        self.completed = False
        self.format = {"encoding": "linear_pcm", "container": "raw", "sampleRate": OUT_RATE,
                       "channels": 1, "sampleWidth": 2, "model": model, "voice": voice,
                       "source": "gnani", "verification": "requested_not_independently_measured"}

    async def _sse(self, text, config):
        import httpx

        body = {"text": text, "voice": self.voice, "model": self.model, "audio_config": config.to_dict()}
        if self.model == "timbre-v3.0":
            body["language"] = "en-IN"
        async with httpx.AsyncClient(timeout=20, trust_env=False, transport=self.http_transport) as client:  # noqa: SIM117 -- keep response lifetime explicit
            async with client.stream("POST", "https://api.vachana.ai/api/v1/tts/sse",
                                     headers={"X-API-Key-ID": os.environ["GNANI_API_KEY"]}, json=body) as response:
                response.raise_for_status()
                lines = []
                async for line in response.aiter_lines():
                    if line.startswith("data:"):
                        lines.append(line[5:].lstrip())
                        if sum(map(len, lines)) > 2_000_000:
                            raise ProviderBlocked("tts_sse_event_too_large")
                    elif not line and lines:
                        payload = json.loads("\n".join(lines))
                        lines.clear()
                        if "error" in payload or payload.get("status") == "error":
                            raise ProviderBlocked("tts_sse_provider_error")
                        if payload.get("audio"):
                            yield decode_sse_audio(payload["audio"])
                        if payload.get("is_final") is True:
                            self.completed = True
                            return

    async def synthesize(self, text):
        from gnani.tts import (
            AudioConfig,
            GnaniTTSRealtimeClient,
            TTSAudioChunkEvent,
            TTSCompletedEvent,
        )

        if self.voice not in GnaniTTSRealtimeClient.supported_voices(model=self.model):
            raise ProviderBlocked("tts_incompatible_voice")
        config = AudioConfig(sample_rate=24000, encoding="linear_pcm", container="raw",
                             num_channels=1, sample_width=2)
        self.completed = False

        async def ws_audio():
            client = self.client or GnaniTTSRealtimeClient()
            events = client.synthesize_events(
                text, voice=self.voice, model=self.model, audio_config=config,
                language="en-IN" if self.model == "timbre-v3.0" else None,
            )
            try:
                async for event in events:
                    if isinstance(event, TTSAudioChunkEvent):
                        yield event.data
                    elif isinstance(event, TTSCompletedEvent):
                        self.completed = True
            finally:
                await events.aclose()

        source = ws_audio() if self.transport == "ws" else self._sse(text, config)
        buf = b""
        try:
            async with asyncio.timeout(30):
                async for data in source:
                    if not buf and data.startswith((b"RIFF", b"OggS", b"ID3", b"fLaC")):
                        raise ProviderBlocked("tts_unexpected_container")
                    buf += data
                    while len(buf) >= OUT_SAMPLES * 2:
                        yield buf[:OUT_SAMPLES * 2]
                        buf = buf[OUT_SAMPLES * 2:]
                if not self.completed:
                    raise ProviderBlocked("tts_missing_completion")
                if len(buf) % 2:
                    raise ProviderBlocked("tts_odd_pcm_tail")
                if buf:
                    yield buf
        finally:
            await source.aclose()

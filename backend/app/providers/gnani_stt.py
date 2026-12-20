"""Gnani streaming STT behind the gateway's `SpeechToText` interface (pinned SDK 0.12.0).

PCM arrives already stripped of the application header and paced by the browser.
Nothing here logs speech, keys or provider messages.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

from app.providers.speech import ProviderError, Segment

CONNECT_TIMEOUT_S = 8.0
# Terms from the seeded role presets that are easy to mishear ("cache" came back as "cash").
KEYWORDS = ["cache", "TTL", "cache invalidation", "stale read", "Redis", "MongoDB", "React.memo",
            "memoization", "pagination", "idempotency"]


class GnaniSTT:
    def __init__(self, api_key: str, model: str, *, client=None):
        self._api_key, self._model, self._client = api_key, model, client
        self._ready = asyncio.Event()
        self._closed = False
        self._lock = asyncio.Lock()

    def _build(self):
        from gnani.stt import GnaniSTTStreamClient

        logging.getLogger("gnani").setLevel(logging.CRITICAL)  # the SDK logs server text
        return GnaniSTTStreamClient(
            api_key=self._api_key, model=self._model or None, language_code="en-IN", format="verbatim",
            keywords=KEYWORDS if self._model == "prisma-v3.0" else None,  # other models reject them
            sample_rate=16000, min_silence_ms=500, idle_timeout_sec=900)

    async def open(self) -> None:
        async with self._lock:
            if self._closed:
                raise ProviderError("stt_closed")
            if not self._ready.is_set():
                await self._connect()

    async def _connect(self) -> None:
        try:
            if self._client is None:
                self._client = self._build()
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                connected = await self._client.connect()
            config = connected.raw.get("config", {})
            if config.get("sample_rate") != 16000 or config.get("chunk_size") != 512:
                raise ProviderError("stt_format_unconfirmed")
        except BaseException:
            self._closed = True
            raise
        finally:
            self._ready.set()

    async def send(self, pcm: bytes) -> None:
        await self.open()
        await self._client.send_audio(pcm)

    async def events(self) -> AsyncIterator[Segment]:
        await self._ready.wait()
        if self._closed:
            return
        async for event in self._client.events():
            raw = event.raw
            if raw.get("type") == "error":
                raise ProviderError("stt_provider_error")
            if raw.get("type") == "transcript" and event.text.strip():
                yield Segment(str(event.segment_id or event.segment_index), event.text.strip(),
                              raw.get("is_final") is not False)

    async def close(self) -> None:
        self._closed = True
        self._ready.set()
        if self._client is not None:
            await self._client.close()

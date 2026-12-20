"""Scripted, offline speech fakes for `PROVIDER_MODE=fixture` and tests. They never touch a network."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.providers.speech import Segment

_END = None


class FixtureSTT:
    def __init__(self):
        self.received: list[bytes] = []
        self.closed = False
        self._events: asyncio.Queue[Segment | None] = asyncio.Queue()

    async def open(self) -> None:
        pass

    async def send(self, pcm: bytes) -> None:
        self.received.append(pcm)

    def emit(self, segment: Segment) -> None:
        self._events.put_nowait(segment)

    async def events(self) -> AsyncIterator[Segment]:
        while (segment := await self._events.get()) is not _END:
            yield segment

    async def close(self) -> None:
        self.closed = True
        self._events.put_nowait(_END)


class FixtureTTS:
    """A quiet tone of `samples` samples, delivered in deliberately awkward chunk sizes."""

    def __init__(self, samples: int = 2400, chunk_bytes: int = 700):
        self.samples, self.chunk_bytes = samples, chunk_bytes

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        pcm = b"\x10\x00" * self.samples
        for start in range(0, len(pcm), self.chunk_bytes):
            await asyncio.sleep(0)
            yield pcm[start:start + self.chunk_bytes]


class FixtureProviders:
    def __init__(self, stt_factory=FixtureSTT, tts_factory=FixtureTTS):
        self._stt, self._tts = stt_factory, tts_factory
        self.stts: list = []
        self.tts_count = 0

    def stt(self):
        self.stts.append(self._stt())
        return self.stts[-1]

    def tts(self):
        self.tts_count += 1
        return self._tts()

    @property
    def calls(self) -> int:
        return len(self.stts) + self.tts_count

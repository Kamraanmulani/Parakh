"""What the voice gateway needs from a speech provider. Gnani adapters implement this in B07.

PCM here is bare: the gateway has already stripped the 8-byte application header.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Segment:
    segment_id: str
    text: str
    final: bool  # a provider segment, never a whole answer


class SpeechToText(Protocol):
    async def open(self) -> None: ...
    async def send(self, pcm: bytes) -> None: ...
    def events(self) -> AsyncIterator[Segment]: ...
    async def close(self) -> None: ...


class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """24 kHz mono PCM16LE in chunks of any size."""
        ...


class SpeechProviders(Protocol):
    def stt(self) -> SpeechToText: ...
    def tts(self) -> TextToSpeech: ...


class ProviderError(Exception):
    """Carries a fixed local code only, never provider messages."""


class GnaniProviders:
    """Live adapters. Building this makes no call; each stream or synthesis does, and is billed."""

    def __init__(self, settings):
        self._key = settings.gnani_api_key.get_secret_value()
        self._stt, self._tts, self._voice = settings.stt_model, settings.tts_model, settings.tts_voice

    def stt(self) -> SpeechToText:
        from app.providers.gnani_stt import GnaniSTT

        return GnaniSTT(self._key, self._stt)

    def tts(self) -> TextToSpeech:
        from app.providers.gnani_tts import GnaniTTS

        return GnaniTTS(self._key, self._tts, self._voice)

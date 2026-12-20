"""Gnani realtime TTS behind the gateway's `TextToSpeech` interface.

Requests raw 24 kHz mono PCM16LE, the browser format; the gateway rechunks and paces it.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from app.providers.speech import ProviderError

_CONTAINERS = (b"RIFF", b"OggS", b"ID3", b"fLaC")


class GnaniTTS:
    def __init__(self, api_key: str, model: str, voice: str, *, client=None):
        self._api_key, self._model, self._voice, self._client = api_key, model, voice, client

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        from gnani.tts import (
            AudioConfig,
            GnaniTTSRealtimeClient,
            TTSAudioChunkEvent,
            TTSCompletedEvent,
        )

        logging.getLogger("gnani").setLevel(logging.CRITICAL)
        client = self._client or GnaniTTSRealtimeClient(api_key=self._api_key)
        events = client.synthesize_events(
            text, voice=self._voice, model=self._model,
            audio_config=AudioConfig(sample_rate=24000, encoding="linear_pcm", container="raw",
                                     num_channels=1, sample_width=2),
            language="en-IN" if self._model == "timbre-v3.0" else None)
        first, completed = True, False
        try:
            async for event in events:
                if isinstance(event, TTSAudioChunkEvent) and event.data:
                    if first and event.data.startswith(_CONTAINERS):
                        raise ProviderError("tts_unexpected_container")
                    first = False
                    yield event.data
                elif isinstance(event, TTSCompletedEvent):
                    completed = True
            if not completed:
                raise ProviderError("tts_truncated")
        finally:
            await events.aclose()

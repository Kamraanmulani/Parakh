"""The API for browser tests: `uvicorn tests.browser_api:app`. Never used outside them.

The stock fixture speech provider never transcribes, so no browser turn could be timed. This one
"hears" a sentence after about a second of sustained sound followed by quiet. Chrome's synthetic
microphone only beeps, which is too short to count, so other browser tests are unaffected.
"""

from __future__ import annotations

from array import array

from app.providers.fixtures import FixtureProviders, FixtureSTT
from app.providers.speech import Segment
from app.voice import gateway

SENTENCE = "The price cache expires every five minutes."
LOUD, SPOKEN_FRAMES, QUIET_FRAMES = 2000, 30, 10  # 16-bit amplitude; frames are 32 ms


class TalkingSTT(FixtureSTT):
    def __init__(self):
        super().__init__()
        self.loud = self.quiet = self.heard = 0

    async def send(self, pcm: bytes) -> None:
        await super().send(pcm)
        samples = array("h", pcm)
        if max(map(abs, samples)) > LOUD:
            self.loud, self.quiet = self.loud + 1, 0
            return
        self.quiet += 1
        if self.quiet == QUIET_FRAMES:
            if self.loud >= SPOKEN_FRAMES:
                self.heard += 1
                self.emit(Segment(f"s{self.heard}", SENTENCE, True))
            self.loud = 0


gateway.FixtureProviders = lambda: FixtureProviders(stt_factory=TalkingSTT)

from app.main import app  # the runtime is built at startup, after the swap above

__all__ = ["app"]

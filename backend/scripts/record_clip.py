"""Record the consented, fictional B00 test clip: mono PCM16 16 kHz WAV (Windows only, no extra packages).

Run from backend: uv run python scripts/record_clip.py
The file stays on this machine under probe_audio/ (git-ignored) until a live probe sends it to Gnani.
"""
import argparse
import ctypes
import sys
from pathlib import Path

SCRIPT = """Read in your own words, using only this fictional story (aim for 60 to 100 seconds):
  - I used MongoDB, React.memo and Redis TTL for a price cache.
  - TTL does not guarantee consistency.
  - The expiry was five seconds, sorry, five minutes.
  - Pause briefly once, and pause for about three seconds once.
  - Explain stale reads, invalidation and one trade-off.
Do not say any real name, company or personal detail."""


def mci(command: str) -> None:
    winmm = ctypes.windll.winmm
    code = winmm.mciSendStringW(command, None, 0, None)
    if code:
        text = ctypes.create_unicode_buffer(256)
        winmm.mciGetErrorStringW(code, text, len(text))
        raise SystemExit(f"audio error: {text.value}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("probe_audio/fixture.wav"))
    args = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("This recorder is Windows only; supply any mono PCM16 16 kHz WAV instead.")
    if args.out.exists():
        raise SystemExit(f"{args.out} exists; choose another --out or delete it first.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    print(SCRIPT)
    input("\nPress Enter to START recording...")
    mci("open new type waveaudio alias clip")
    try:
        mci("set clip time format ms bitspersample 16 channels 1 samplespersec 16000 bytespersec 32000 alignment 2")
        mci("record clip")
        input("Recording. Press Enter to STOP...")
        mci("stop clip")
        mci(f'save clip "{args.out.resolve()}"')
    finally:
        mci("close clip")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()

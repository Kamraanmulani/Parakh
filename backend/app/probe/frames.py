"""SPEC voice framing: 8-byte prefix (uint32 BE id/generation, uint32 BE index) + PCM16LE mono."""
import struct
from collections.abc import Iterator

IN_RATE, IN_SAMPLES = 16_000, 512      # 32 ms, 1,024 payload bytes
OUT_RATE, OUT_SAMPLES = 24_000, 480    # 20 ms, 960 payload bytes
PREFIX = 8


def pack(stream_id: int, index: int, payload: bytes) -> bytes:
    return struct.pack(">II", stream_id, index) + payload


def unpack(frame: bytes) -> tuple[int, int, bytes]:
    if len(frame) < PREFIX:
        raise ValueError("frame shorter than prefix")
    sid, idx = struct.unpack(">II", frame[:PREFIX])
    return sid, idx, frame[PREFIX:]


def validate_input(frame: bytes) -> tuple[int, int, bytes]:
    sid, idx, payload = unpack(frame)
    if len(payload) != IN_SAMPLES * 2:
        raise ValueError("input payload must be 1,024 bytes")
    return sid, idx, payload


def validate_output(frame: bytes, final: bool = False) -> tuple[int, int, bytes]:
    sid, idx, payload = unpack(frame)
    ok = len(payload) == OUT_SAMPLES * 2 or (final and 0 < len(payload) < OUT_SAMPLES * 2 and len(payload) % 2 == 0)
    if not ok:
        raise ValueError("output payload must be 960 bytes (short even final allowed)")
    return sid, idx, payload


def chunk(pcm: bytes, samples: int) -> Iterator[bytes]:
    step = samples * 2
    for i in range(0, len(pcm), step):
        yield pcm[i : i + step]


def input_frames(pcm16k: bytes, stream_id: int) -> Iterator[bytes]:
    """Yield full 512-sample frames; a trailing partial frame is zero-padded."""
    for n, part in enumerate(chunk(pcm16k, IN_SAMPLES)):
        yield pack(stream_id, n, part.ljust(IN_SAMPLES * 2, b"\0"))


def accept_output(frame: bytes, current_generation: int) -> bool:
    """Client-side gate: drop any output frame whose generation is not the current one."""
    return unpack(frame)[0] == current_generation

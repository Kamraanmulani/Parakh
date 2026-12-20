"""B13: five paced sockets against the local stack with simulated providers. Opt-in.

    $env:RUN_LOAD_CHECK = "1"; uv run pytest tests/api/test_load.py -s

Fake speech and model, one process, loopback: it says nothing about live speech or hosted capacity.
"""

# ruff: noqa: F811  (imported pytest fixtures are requested by parameter name)

from __future__ import annotations

import json
import os
import platform
import struct
import time
from array import array
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.voice.turns import TurnConfig
from tests.api.test_voice_agent import ANSWER, Scripted
from tests.api.test_voice_gateway import consented, recruiter  # noqa: F401
from tests.api.test_voice_turns import Call

pytestmark = pytest.mark.skipif(os.environ.get("RUN_LOAD_CHECK") != "1", reason="load check: opt in")

SESSIONS, FRAMES, FRAME_S = 5, 156, 0.032  # about five seconds of speech per socket
PCM = array("h", [3000, -3000] * 256).tobytes()


@pytest.fixture
def settings(settings):
    return settings.model_copy(update={"max_live_sessions": SESSIONS})


def question(call: Call, kind: str) -> None:
    while call.event("question")[0]["body"]["kind"] != kind:
        call.heard()
    call.heard()


def answer(call: Call, stt) -> dict:
    """Stream one spoken answer in real time, then time the saved ack and the next audio."""
    started = time.monotonic()
    for n in range(FRAMES):
        call.socket.ws.send_bytes(struct.pack("!II", call.socket.stream, call.frame) + PCM)
        call.frame += 1
        time.sleep(max(0.0, started + (n + 1) * FRAME_S - time.monotonic()))
    sent_s = time.monotonic() - started
    final = time.monotonic()
    call.say(stt, "s1", ANSWER)
    call.event("answer.committed")
    committed = time.monotonic()
    while not isinstance(item := call.socket.next(), bytes):
        assert not isinstance(item, int), f"closed {item}"
        assert item["type"] != "error", item
    return {"sent_s": sent_s, "commit_ms": (committed - final) * 1000,
            "reply_ms": (time.monotonic() - final) * 1000}


def test_five_paced_sockets(client, app, db, recruiter):
    voice = app.state.voice
    voice.turn_config, voice.decider = TurnConfig(nudge_s=60, help_s=120), Scripted()
    calls = [Call(client, app, db, consented(client, recruiter)) for _ in range(SESSIONS)]
    began = time.monotonic()
    entered, streams = [], []
    try:
        for call in calls:  # one at a time, so each keeps its own speech stream
            call.__enter__()
            entered.append(call)
            question(call, "core")
            streams.append(call.mic())
        with ThreadPoolExecutor(SESSIONS) as pool:
            results = list(pool.map(answer, calls, streams))
    finally:
        for call in reversed(entered):
            call.__exit__(None, None, None)
    for call in calls:
        assert [t["text"] for t in call.answers()] == [ANSWER]  # no duplicate write, none lost
    summary = {
        "sessions": SESSIONS, "durationS": round(time.monotonic() - began, 1),
        "framesPerSocket": FRAMES, "sendS": round(max(r["sent_s"] for r in results), 2),
        "commitMs": sorted(round(r["commit_ms"]) for r in results),
        "replyMs": sorted(round(r["reply_ms"]) for r in results),
        "host": f"{platform.system()} {platform.release()}, {platform.processor()}, {os.cpu_count()} threads"}
    print("\nLOAD " + json.dumps(summary))

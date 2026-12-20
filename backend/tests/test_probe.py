import wave

import pytest
from pydantic import ValidationError

from app.probe import frames as fr
from app.probe.providers import FixtureTts, missing_live_env
from app.probe.reply import Reply, check_reply
from app.probe.run import (
    ELIGIBLE,
    FIXTURE_REPLY,
    cancel_check,
    measure_tts,
    run_fixture,
)


def test_prefix_roundtrip_and_sizes():
    f = fr.pack(5, 9, b"\0" * 1024)
    assert len(f) == 1032 and fr.validate_input(f)[:2] == (5, 9)
    assert fr.pack(1, 0, b"\0" * 960).__len__() == 968


def test_invalid_frames_rejected():
    with pytest.raises(ValueError):
        fr.validate_input(b"\0" * 4)
    with pytest.raises(ValueError):
        fr.validate_input(fr.pack(1, 0, b"\0" * 1000))
    with pytest.raises(ValueError):
        fr.validate_output(fr.pack(1, 0, b"\0" * 7), final=True)
    fr.validate_output(fr.pack(1, 3, b"\0" * 100), final=True)


def test_reply_validation():
    assert check_reply(FIXTURE_REPLY, ELIGIBLE) == []
    long = FIXTURE_REPLY.model_copy(update={"proposedQuestion": " ".join(["w"] * 36) + "?"})
    assert "over_35_words" in check_reply(long, ELIGIBLE)
    unsupported = FIXTURE_REPLY.model_copy(update={"supportTurnIds": ["x"]})
    assert "probe_unsupported" in check_reply(unsupported, ELIGIBLE)
    with pytest.raises(ValidationError):
        Reply.model_validate({**FIXTURE_REPLY.model_dump(), "action": "grade"})


async def test_cancel_stops_audio():
    r = await cancel_check(FixtureTts(delay_s=0.001))
    assert r["framesAfterCancel"] == 0 and not r["lateFrameAccepted"] and r["framesBeforeCancel"] >= 3


async def test_fixture_run():
    r = await run_fixture()
    assert r["live"] == "not_run" and r["checks"]["sttFinalSegments"] == 1
    assert r["checks"]["outputFrames"]["ok"] and r["checks"]["badReplyRejected"]


def test_live_env_names_reported(monkeypatch):
    for k in ("GNANI_API_KEY", "OPENAI_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert "GNANI_API_KEY" in missing_live_env()
    assert "OPENAI_API_KEY" in missing_live_env()


async def test_reply_audio_is_saved_for_listening_and_never_overwritten(tmp_path):
    path = tmp_path / "reply.wav"
    result = await measure_tts(FixtureTts(seconds=0.1), "What changes next?", path)
    with wave.open(str(path)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 24000)
        assert audio.getnframes() * 2 == result["bytes"]
    with pytest.raises(FileExistsError):
        await measure_tts(FixtureTts(seconds=0.1), "Again?", path)

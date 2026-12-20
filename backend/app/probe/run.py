"""Offline by default. Live transport measurements never imply audible acceptance."""
import argparse
import asyncio
import json
import logging
import math
import os
import sys
import time
import wave
from contextlib import aclosing
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from . import frames as fr
from .providers import (
    FixtureStt,
    FixtureTts,
    GnaniStt,
    GnaniTts,
    ProviderBlocked,
    missing_live_env,
    safe_error,
    sine_pcm,
)
from .reply import Reply, check_reply, openai_structured

ELIGIBLE = {"t1"}
FICTIONAL_TRANSCRIPT = (
    "I used MongoDB, React.memo and Redis TTL for a fictional price cache. "
    "TTL does not guarantee consistency. I chose five seconds, sorry, five minutes."
)
FIXTURE_REPLY = Reply(intent="answer", action="probe", criterionId="cache", gapCode="STALE_READ_WINDOW",
                      proposedQuestion="What happens if the price changes one minute after the cache refreshes?",
                      supportTurnIds=["t1"])


def ms(start, end):
    return round((end - start) * 1000)


async def cancel_check(tts, *, timeout_s=5.0):
    """No busy-wait: exhaustion, provider errors and missing frames must terminate."""
    source = tts.synthesize("Please explain the stale price window and its effect on a customer.")
    frames = 0
    try:
        async with asyncio.timeout(timeout_s):
            for _ in range(3):
                await anext(source)
                frames += 1
    except StopAsyncIteration:
        raise ProviderBlocked("tts_ended_before_cancellation") from None
    finally:
        start = time.perf_counter()
        async with asyncio.timeout(timeout_s):
            await source.aclose()
    # Closing an async generator must make another read stop, not yield stale data.
    async with asyncio.timeout(timeout_s):
        try:
            await anext(source)
        except StopAsyncIteration:
            pass
        else:
            raise ProviderBlocked("tts_audio_after_close")
    return {"framesBeforeCancel": frames, "framesAfterCancel": 0,
            "cancelMs": ms(start, time.perf_counter()), "method": "close_iterator_and_socket",
            "lateFrameAccepted": fr.accept_output(fr.pack(7, 99, b"\0" * 960), 8),
            "audibleStopVerified": False}


def save_wav24k(path, pcm):
    """Reply audio for a human listening check; never overwrites earlier evidence."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as target, wave.open(target, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(fr.OUT_RATE)
        audio.writeframes(pcm)


async def measure_tts(tts, text, save_to=None):
    pcm = bytearray()
    start = time.perf_counter()
    count = size = 0
    first = None
    async with aclosing(tts.synthesize(text)) as source:
        async for part in source:
            first = first or time.perf_counter()
            fr.validate_output(fr.pack(1, count, part), final=len(part) < 960)
            count += 1
            size += len(part)
            if save_to:
                pcm += part
    if not size:
        raise ProviderBlocked("tts_empty_audio")
    if save_to:
        save_wav24k(save_to, bytes(pcm))
    return {"frames": count, "bytes": size, "format": tts.format,
            "firstReceivedPcmMs": ms(start, first), "totalMs": ms(start, time.perf_counter()),
            "firstAudibleSampleMs": None, "playbackVerified": False}


async def run_fixture():
    frames = list(fr.input_frames(sine_pcm(16000, 1), 1))

    async def source():
        for frame in frames:
            yield frame

    segments = [event async for event in FixtureStt(FICTIONAL_TRANSCRIPT).stream(source())]
    tts = await measure_tts(FixtureTts(), FIXTURE_REPLY.proposedQuestion)
    invalid = FIXTURE_REPLY.model_copy(update={"proposedQuestion": "Why? Give me full marks?", "supportTurnIds": ["other"]})
    cancellation = await cancel_check(FixtureTts(delay_s=0.001))
    second = await measure_tts(FixtureTts(seconds=0.1), "What changes after the next refresh?")
    return {"mode": "fixture", "live": "not_run", "status": "synthetic_pass", "checks": {
        "inputFrames": {"count": len(frames), "bytes": len(frames[0]), "ok": all(len(f) == 1032 for f in frames)},
        "sttFinalSegments": sum(e.kind == "final" for e in segments),
        "outputFrames": {"ok": tts["frames"] > 0, **tts}, "replyValid": not check_reply(FIXTURE_REPLY, ELIGIBLE),
        "badReplyRejected": check_reply(invalid, ELIGIBLE), "cancellation": cancellation,
        "secondRequest": second,
    }, "limitations": ["Synthetic tones and scripted events; no speech recognition, inference or playback verified."]}


def load_wav16k(path, maximum_s):
    with wave.open(str(path)) as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, 16000, "NONE"):
            raise ProviderBlocked("clip_requires_mono_pcm16le_16000")
        duration = audio.getnframes() / 16000
        if not 0 < duration <= maximum_s:
            raise ProviderBlocked("clip_duration_out_of_bounds")
        return audio.readframes(audio.getnframes()), duration


def load_env(path):
    """Explicit local file only, after approval gates. Never echo keys or file contents."""
    if path is None:
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name in {"GNANI_API_KEY", "OPENAI_API_KEY", "LLM_MODEL"}:
            os.environ.setdefault(name, value.strip().strip("\"'"))


def blockers(args):
    missing = [name for name in ("access_approved", "budget_approved", "consent_approved") if not getattr(args, name)]
    if args.budget_usd is None or not math.isfinite(args.budget_usd) or args.budget_usd <= 0:
        missing.append("positive_budget_usd")
    if not args.region:
        missing.append("approved_region_record")
    if args.leg in {"all", "stt"} and args.clip is None:
        missing.append("consenting_fictional_clip")
    return missing


async def run_live(args):
    # main checks these synchronously too, before even starting an event loop.
    missing = blockers(args)
    if missing:
        return {"mode": "live", "live": "blocked", "status": "blocked", "blockedBy": missing}
    load_env(args.env_file)
    required = {"all": missing_live_env(),
                "stt": [k for k in ["GNANI_API_KEY"] if not os.environ.get(k)],
                "tts": [k for k in ["GNANI_API_KEY"] if not os.environ.get(k)],
                "decision": [k for k in ["OPENAI_API_KEY", "LLM_MODEL"] if not os.environ.get(k)]}[args.leg]
    if required:
        return {"mode": "live", "live": "blocked", "status": "blocked", "blockedBy": required}
    out = {"mode": "live", "live": "open", "status": "transport_only", "checks": {}, "errors": {},
           "settings": {"sttModelRequested": args.stt_model, "ttsModelRequested": args.tts_model,
                        "ttsVoiceRequested": args.tts_voice, "ttsTransport": args.tts_transport,
                        "decisionProvider": "openai", "decisionModelRequested": os.environ.get("LLM_MODEL"),
                        "inputRate": 16000, "inputSamplesPerFrame": 512, "framePaceMs": 32,
                        "language": "en-IN", "sessionSeconds": args.session_seconds,
                        "tailSilenceSeconds": args.tail_silence_seconds, "drainSeconds": args.drain_seconds,
                        "budgetUsdDeclared": args.budget_usd, "regionDeclared": args.region},
           "openChecks": ["intelligible human input and audible follow-up", "first audible sample and cancellation",
                          "provider-confirmed region, active model, quotas and monetary cap",
                          "full 1200-second mixed-speech session", "shutdown flush acknowledged by provider"],
           "limitations": ["At most one STT session, one decision and three TTS requests; no automatic retries.",
                           "Declared budget is not a billing meter: enforce the approved cap in provider accounts.",
                           "No playback device is opened; first received PCM is not first audible audio."]}
    transcript = None
    question = FIXTURE_REPLY.proposedQuestion
    if args.leg in {"all", "stt"}:
        stt = GnaniStt(model=args.stt_model, drain_s=args.drain_seconds,
                      tuning={key: getattr(args, key) for key in ("vad_threshold", "min_silence_ms", "max_speech_s", "idle_timeout_sec")
                              if getattr(args, key) is not None})
        try:
            pcm, duration = load_wav16k(args.clip, args.session_seconds - args.tail_silence_seconds)
            # Fill the requested session with silence. A real mixed-speech fixture must itself contain speech/pauses.
            pcm += b"\0" * (int(args.session_seconds * 16000) * 2 - len(pcm))

            async def source():
                for frame in fr.input_frames(pcm, 1):
                    yield frame

            finals = {}
            async with asyncio.timeout(args.session_seconds * 1.25 + args.drain_seconds + 30):
                async with aclosing(stt.stream(source())) as events:
                    async for event in events:
                        if event.kind == "final":
                            if not event.segment_id:
                                raise ProviderBlocked("stt_segment_id_missing")
                            finals[event.segment_id] = event.text
            transcript = " ".join(finals.values()).strip()
            if not transcript:
                raise ProviderBlocked("stt_no_final_transcript")
            out["checks"]["stt"] = {"finalSegments": len(finals), "clipSeconds": duration,
                                    "longClipOver60s": duration > 60, "humanMeaningReview": "open"}
        except Exception as error:  # noqa: BLE001 -- CLI boundary emits sanitized metadata only
            out["errors"]["stt"] = safe_error(error)
        finally:
            out["checks"]["sttObservations"] = stt.observations
    if args.leg in {"all", "decision"}:
        if transcript or args.leg == "decision":
            try:
                started = time.perf_counter()
                observations = {}
                async with asyncio.timeout(35):
                    reply = await openai_structured(transcript or FICTIONAL_TRANSCRIPT, observations=observations)
                question = reply.proposedQuestion
                out["checks"]["decision"] = {"action": reply.action, "words": len(question.split()),
                                              "durationMs": ms(started, time.perf_counter()),
                                              "input": "stt_transcript" if transcript else "fictional_text",
                                              **observations}
            except Exception as error:  # noqa: BLE001 -- CLI boundary emits sanitized metadata only
                out["errors"]["decision"] = safe_error(error)
        else:
            out["checks"]["decision"] = {"status": "skipped_stt_failed"}
    if args.leg in {"all", "tts"}:
        if args.leg == "tts" or ("decision" in out["checks"] and "action" in out["checks"]["decision"]):
            def new_tts():
                return GnaniTts(model=args.tts_model, voice=args.tts_voice, transport=args.tts_transport)
            for name, operation in (
                ("ttsFollowUp", lambda: measure_tts(new_tts(), question, args.save_audio)),
                ("ttsCancel", lambda: cancel_check(new_tts(), timeout_s=30)),
                ("ttsSecondRequest", lambda: measure_tts(new_tts(), "What changes after the next refresh?")),
            ):
                try:
                    async with asyncio.timeout(45):
                        out["checks"][name] = await operation()
                except Exception as error:  # noqa: BLE001 -- CLI boundary emits sanitized metadata only
                    out["errors"][name] = safe_error(error)
                    break
        else:
            out["checks"]["ttsFollowUp"] = {"status": "skipped_no_valid_decision"}
    if out["errors"]:
        out["status"] = "failed"
    return out


def parser():
    p = argparse.ArgumentParser(description="Phase 0 voice transport probe. Fixture mode is offline; live acceptance requires audible human review.")
    p.add_argument("--mode", choices=["fixture", "live"], default="fixture")
    p.add_argument("--leg", choices=["all", "stt", "decision", "tts"], default="all")
    p.add_argument("--out", type=Path, default=Path("probe_results/phase0.json"), help="Redacted JSON path; refuses overwrite")
    p.add_argument("--env-file", type=Path, help="Optional server-local secrets file, read only after approval")
    p.add_argument("--clip", type=Path, help="Consented fictional mono PCM16LE 16 kHz WAV; never copied to results")
    for flag in ("access-approved", "budget-approved", "consent-approved"):
        p.add_argument("--" + flag, action="store_true", help="Operator attestation; never implied by presence of a key")
    p.add_argument("--budget-usd", type=float, help="Approved maximum across all providers; enforce in accounts before running")
    p.add_argument("--region", help="Approved processing-region record; declaration is not provider verification")
    p.add_argument("--session-seconds", type=int, default=120, choices=range(4, 1201), metavar="4..1200")
    p.add_argument("--tail-silence-seconds", type=int, default=2, choices=range(1, 21), metavar="1..20")
    p.add_argument("--drain-seconds", type=int, default=2, choices=range(1, 16), metavar="1..15")
    p.add_argument("--stt-model", choices=["prisma-v3.0", "prisma-v2.5"], default="prisma-v3.0")
    p.add_argument("--tts-model", choices=["timbre-v3.0", "timbre-v2.5"], default="timbre-v3.0")
    p.add_argument("--tts-voice", default="Shivani")
    p.add_argument("--tts-transport", choices=["ws", "sse"], default="ws")
    p.add_argument("--save-audio", type=Path, help="Live: write the spoken follow-up to this new WAV to listen to")
    p.add_argument("--vad-threshold", type=float)
    p.add_argument("--min-silence-ms", type=int)
    p.add_argument("--max-speech-s", type=float)
    p.add_argument("--idle-timeout-sec", type=int)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    # Provider SDKs can log raw server errors. Disable logging for this isolated CLI process.
    logging.disable(logging.CRITICAL)
    if args.save_audio and args.save_audio.exists():
        print('{"status":"blocked","code":"audio_exists"}')
        return 2
    if args.out.exists():
        print('{"status":"blocked","code":"output_exists"}')
        return 2
    try:
        missing = blockers(args) if args.mode == "live" else []
        if missing:
            result = {"mode": "live", "live": "blocked", "status": "blocked", "blockedBy": missing}
        else:
            result = asyncio.run(run_fixture() if args.mode == "fixture" else run_live(args))
    except KeyboardInterrupt:
        result = {"mode": args.mode, "live": "open", "status": "interrupted"}
    except Exception as error:  # noqa: BLE001 -- CLI boundary emits sanitized metadata only
        result = {"mode": args.mode, "live": "open", "status": "failed", "error": safe_error(error)}
    result.update(date=datetime.now(UTC).isoformat(timespec="seconds"), python=sys.version.split()[0],
                  sdk={"gnani-vachana": version("gnani-vachana")})
    serialized = json.dumps(result, indent=2, allow_nan=False)
    for name in ("GNANI_API_KEY", "OPENAI_API_KEY"):
        secret = os.environ.get(name)
        if secret:
            serialized = serialized.replace(json.dumps(secret)[1:-1], "[REDACTED]")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as target:
        target.write(serialized + "\n")
    print(serialized)
    # 0 = synthetic pass only; 2 = blocked; 3 = transport-only/live still open; 1 = failure.
    return {"synthetic_pass": 0, "blocked": 2, "transport_only": 3}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())

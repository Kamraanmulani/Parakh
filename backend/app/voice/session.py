"""One `/voice` socket: hello, admission, then duplex JSON and PCM until something ends it.

Only the writer sends after `ready`, only the receiver reads, and everything a provider or
timer produces is checked against this socket's epoch state before it is queued.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from anyio import CancelScope
from pymongo.errors import PyMongoError

from app.domain import completion
from app.errors import ApiError
from app.providers.speech import Segment
from app.providers.usage import failure_code
from app.voice import journal
from app.voice import protocol as p

log = logging.getLogger("app.voice")

FRAME_S = 0.02
INPUT_FRAMES_PER_S = 16000 / 512 * 1.05  # 5% slack for device clock drift
JSON_PER_S, JSON_BURST = 50, 100
MAX_PERSISTED = 500  # client-driven events per connection
MAX_CAPTION = 3000
INT_CAP = 2**31


class Stop(Exception):
    """End the socket with this close code, after telling the client why."""

    def __init__(self, close: int, code: str, message: str, *, retryable: bool = False):
        super().__init__(code)
        self.close, self.code, self.message, self.retryable = close, code, message, retryable


def _violation(code: str = "PROTOCOL_ERROR", message: str = "Reconnect to continue.") -> Stop:
    return Stop(p.CLOSE_POLICY, code, message)


class Bucket:
    def __init__(self, rate: float, burst: float):
        self.rate, self.burst, self.tokens, self.at = rate, burst, burst, time.monotonic()

    def take(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


@dataclass
class Generation:
    number: int
    turn_id: str
    started: float = field(default_factory=time.monotonic)
    delivered: str | None = None  # last persisted delivery state
    first_frame_ms: float | None = None


class VoiceSession:
    def __init__(self, ws, state, cookie_session: dict):
        self.ws, self.state, self.runtime = ws, state, state.voice
        self.config, self.providers = state.voice.config, state.voice.providers
        self.cookie_session = cookie_session
        self.attempt_id: str = cookie_session["attemptId"]
        self.trace_id = uuid.uuid4().hex
        self.opened = time.monotonic()
        self.epoch = 0
        self.last_seq = 0
        self.workspace_id = ""
        self.pending_prompt: dict | None = None
        self.admitted = False

        self.done = asyncio.Event()
        self.close_code: int | None = None
        self.wake = asyncio.Event()
        self.space = asyncio.Event()
        self.control: deque[tuple[str, dict, int | None]] = deque()
        self.audio: deque[tuple[Generation, bytes | None]] = deque()
        self.tasks: set[asyncio.Task] = set()
        self.writes: set[asyncio.Task] = set()  # transactions in flight, never cancelled midway
        self.capturing: asyncio.Task | None = None  # latest capture-marker write
        self.sent_seq = 0

        self.next_seq = 2  # hello was 1
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.json_bucket = Bucket(JSON_PER_S, JSON_BURST)
        self.persisted = 0
        self.unanswered = 0
        self.nonces: set[str] = set()

        self.stream_id = 0
        self.next_frame = 0
        self.muted = False
        self.input: asyncio.Queue[bytes] = asyncio.Queue(self.config.input_frames)
        self.input_bucket = Bucket(INPUT_FRAMES_PER_S, self.config.input_burst)
        self.stt = None
        self.stt_failed = False
        self.speech_stopped: float | None = None
        self.final_segments: set[str] = set()
        self.frames_in = self.frames_dropped = self.frames_stale = self.gaps = 0
        self.last_gap_notice = 0.0

        self.generation = 0
        self.active: Generation | None = None  # still being synthesized or sent
        self.generations: dict[int, Generation] = {}
        self.synthesis: asyncio.Task | None = None
        self.turns = None  # the turn loop, when the runtime has one
        self.stt_losses = self.echoes = 0
        self.tts_chars = self.tts_retries = self.peak_input = self.peak_output = 0
        self.loop_lag_ms = 0.0

    # -- lifecycle ---------------------------------------------------------------

    async def run(self) -> None:
        first = None
        try:
            first = await self._handshake()
            await self._serve(first)
        except Stop as stop:  # refused before the writer exists, so send directly
            await self._refuse(stop)
        except (RuntimeError, OSError):  # peer went away mid-handshake
            log.info("voice peer lost trace=%s", self.trace_id)
        finally:
            if first is not None and not first.done():
                first.cancel()
            with CancelScope(shield=True):  # bounded; a cancelled server task still frees its seat
                await self._cleanup()

    async def _handshake(self) -> asyncio.Task:
        """Read `hello`, admit, queue `ready`. Returns the already-pending next receive."""
        try:
            async with asyncio.timeout(self.config.hello_timeout_s):
                message = await self.ws.receive()
        except TimeoutError:
            raise _violation("HELLO_TIMEOUT") from None
        if message["type"] == "websocket.disconnect":
            raise RuntimeError("closed before hello")
        if message.get("bytes") is not None:
            raise _violation("AUDIO_BEFORE_READY")
        hello = self._parse(message.get("text") or "")
        if hello.type != "hello" or hello.seq != 1 or str(hello.attempt) != self.attempt_id:
            raise _violation()
        self.epoch = hello.epoch
        self.seen[str(hello.id)] = None
        if self.state.draining:
            raise Stop(p.CLOSE_RESTART, "DRAINING", "Reconnect shortly.", retryable=True)

        pending = asyncio.create_task(self.ws.receive())
        try:
            with CancelScope(shield=True):  # never abandon a half-done transaction
                admission = await journal.admit(
                    self.state.mongo, self.state.db, self.state.settings, self.cookie_session,
                    attempt_id=self.attempt_id, ticket=hello.body.ticket, client_id=str(hello.body.clientId),
                    epoch=hello.epoch, ack=hello.ack, lease_s=self.config.lease_s,
                    trace={"traceId": self.trace_id, "helloWaitMs": self._ms(self.opened)})
        except ApiError as exc:
            pending.cancel()
            close = p.CLOSE_BUSY if exc.status in (429, 503) else p.CLOSE_POLICY
            raise Stop(close, exc.code, exc.message, retryable=exc.retryable) from None
        except PyMongoError:
            pending.cancel()
            raise Stop(p.CLOSE_BUSY, "UNAVAILABLE", "Temporarily unavailable.", retryable=True) from None
        except BaseException:
            pending.cancel()
            raise

        self.admitted, self.epoch = True, admission.epoch
        self.last_seq, self.workspace_id = admission.last_seq, admission.workspace_id
        self.pending_prompt = admission.pending_prompt
        self.stream_id = admission.epoch  # unique per admission, so old frames never match
        self.runtime.register(self)
        if pending.done():  # nothing may be sent between hello and ready
            pending.exception()  # retrieved
            raise _violation("AUDIO_BEFORE_READY")
        prompt = admission.pending_prompt
        self.emit("ready", {
            "epoch": self.epoch, "serverNow": datetime.now(UTC), "deadlineAt": admission.deadline_at,
            "lastSeq": self.last_seq, "streamId": self.stream_id,
            "activePrompt": {k: prompt[k] for k in ("turnId", "text", "kind", "delivery")} if prompt else None,
            "lastCommittedTurnId": admission.last_committed_turn_id,
            "media": {"encoding": "pcm16le", "channels": 1, "inputHz": 16000, "inputSamples": 512,
                      "outputHz": 24000, "outputSamples": 480}})
        self._deadline_at = admission.deadline_at
        if self.runtime.controller:
            self.turns = self.runtime.controller(self)
        return pending

    async def _serve(self, first: asyncio.Task) -> None:
        writer = self._spawn(self._write())
        for work in (self._receive(first), self._heartbeat(), self._deadline(), self._pump_stt()):
            self._spawn(work)
        if self.turns:
            self._spawn(self.turns.run())
        if self.runtime.on_ready:
            self._spawn(self.runtime.on_ready(self), keep_running=True)
        await self.done.wait()
        for task in self.tasks - {writer}:
            task.cancel()
        await asyncio.wait({writer}, timeout=self.config.cancel_timeout_s)

    def _spawn(self, work, *, keep_running: bool = False) -> asyncio.Task:
        """A supervised task. A crash ends the socket; so does a core loop returning."""

        async def supervised():
            try:
                await work
            except Stop as stop:
                self.stop(stop)
            except journal.Expired:
                await self.complete("deadline")
            except journal.Fenced:
                await self._fenced()
            except PyMongoError:  # stop acknowledging until the client reloads state
                self.stop(Stop(p.CLOSE_BUSY, "UNAVAILABLE", "Temporarily unavailable.", retryable=True))
            except Exception as exc:  # noqa: BLE001
                log.error("voice task %s trace=%s", type(exc).__name__, self.trace_id)
                self.stop(Stop(p.CLOSE_BUSY, "INTERNAL", "Something went wrong.", retryable=True))

        task = asyncio.create_task(supervised())
        self.tasks.add(task)
        if keep_running:  # optional hooks must not be awaited to completion by anyone
            task.add_done_callback(self.tasks.discard)
        return task

    def end(self, close: int | None) -> None:
        """First caller wins. `None` means the peer already left."""
        if self.done.is_set():
            return
        self.close_code = close
        self.audio.clear()
        self.done.set()
        self.wake.set()
        self.space.set()

    def stop(self, stop: Stop) -> None:
        if not self.done.is_set():
            self.control.append(("error", self._error(stop), None))
            self.end(stop.close)

    def completed(self, ended_at: datetime, seq: int) -> None:
        """Tell the candidate the interview is over, then close normally."""
        if not self.done.is_set():
            self.control.append(("completed", {"attemptId": self.attempt_id, "status": "completed",
                                               "endedAt": ended_at}, seq))
            self.end(p.CLOSE_DONE)

    async def complete(self, reason: str) -> None:
        """Natural close or deadline, through the same transition as the finish request."""
        try:
            receipt = await completion.complete(
                self.state.mongo, self.state.db, self.attempt_id, reason=reason, epoch=self.epoch,
                retention_days=self.state.settings.retention_days, now=self.runtime.clock())
        except ApiError:
            await self._fenced()
            return
        except PyMongoError:  # the worker's sweep or the next request finishes it
            self.stop(Stop(p.CLOSE_BUSY, "UNAVAILABLE", "Temporarily unavailable.", retryable=True))
            return
        self.completed(receipt.ended_at, receipt.seq)

    async def _fenced(self) -> None:
        """Ownership is gone. If that is because the interview finished, say so."""
        attempt = None
        with contextlib.suppress(PyMongoError):
            attempt = await self.state.db["attempts"].find_one({"_id": self.attempt_id})
        if attempt and attempt["status"] == "completed" and not attempt.get("suppressed"):
            self.completed(attempt["endedAt"], attempt["snapshot"]["finalSeq"])
        else:
            self.stop(_violation("STALE_EPOCH", "This session moved on. Reload it."))

    def drain(self) -> None:
        if not self.done.is_set():
            self.control.append(("draining", {"retryAfterMs": 1000}, None))
            self.end(p.CLOSE_RESTART)

    async def _refuse(self, stop: Stop) -> None:
        self.close_code = stop.close
        with contextlib.suppress(Exception):
            async with asyncio.timeout(self.config.send_timeout_s):
                await self._send("error", self._error(stop), None)
                await self.ws.close(stop.close)

    async def _cleanup(self) -> None:
        self.end(None)
        if self.synthesis:
            self.synthesis.cancel()
        tasks = self.tasks | ({self.synthesis} if self.synthesis else set())
        for task in tasks:
            task.cancel()
        if tasks:  # bounded: a provider that ignores cancellation cannot hold the socket
            await asyncio.wait(tasks, timeout=self.config.cancel_timeout_s)
        if self.writes:
            await asyncio.wait(self.writes, timeout=self.config.cancel_timeout_s)
        if self.stt:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(self.config.cancel_timeout_s):
                    await self.stt.close()
        if not self.admitted:
            return
        self.runtime.unregister(self)
        try:
            with contextlib.suppress(journal.Fenced):  # a newer epoch owns the attempt now
                await self._append(str(uuid.uuid4()), "session.closed", {
                    "durationMs": self._ms(self.opened), "closeCode": self.close_code,
                    "framesIn": self.frames_in, "framesDropped": self.frames_dropped,
                    "framesStale": self.frames_stale, "gaps": self.gaps, "echoes": self.echoes,
                    "uncommittedSegments": len(self.turns.segments) if self.turns else 0})
            await journal.release(self.state.db, attempt_id=self.attempt_id, epoch=self.epoch)
            await self._save_usage()  # last, so a failure here never holds the seat
        except PyMongoError as exc:  # the lease and seat expire on their own
            log.warning("voice release %s trace=%s", type(exc).__name__, self.trace_id)

    async def _save_usage(self) -> None:
        """Counts for operators. Kept on the attempt because a finished one takes no more events."""
        counts = {"framesIn": self.frames_in, "framesDropped": self.frames_dropped,
                  "framesStale": self.frames_stale, "gaps": self.gaps, "echoes": self.echoes,
                  "ttsChars": self.tts_chars, "ttsRetries": self.tts_retries, "sttLosses": self.stt_losses}
        peaks = {"peakInputQueue": self.peak_input, "peakOutputQueue": self.peak_output,
                 "maxLoopLagMs": self.loop_lag_ms}
        await self.state.db["attempts"].update_one(
            {"_id": self.attempt_id, "suppressed": {"$ne": True}},
            {"$inc": {f"usage.{k}": v for k, v in counts.items()},
             "$max": {f"usage.{k}": v for k, v in peaks.items()}})

    async def note(self, kind: str, extra: dict) -> None:
        """An operational fact (a false alarm, a provider failure). Never speech or provider text."""
        await self._record(str(uuid.uuid4()), kind, extra)

    # -- outgoing ----------------------------------------------------------------

    def emit(self, kind: str, body: dict, event_seq: int | None = None) -> None:
        if self.done.is_set():
            return
        if len(self.control) >= self.config.control_limit:
            self.stop(Stop(p.CLOSE_BUSY, "SLOW_CLIENT", "Connection too slow.", retryable=True))
            return
        self.control.append((kind, body, event_seq))
        self.wake.set()

    def _error(self, stop: Stop) -> dict:
        return {"code": stop.code, "message": stop.message, "retryable": stop.retryable,
                "requestId": self.trace_id}

    async def _send(self, kind: str, body: dict, event_seq: int | None) -> None:
        self.sent_seq += 1
        value = {"v": 1, "type": kind, "id": uuid.uuid4(), "attempt": self.attempt_id, "epoch": self.epoch,
                 "seq": self.sent_seq, "ack": self.last_seq, "body": body}
        if event_seq is not None:
            value["eventSeq"] = event_seq
        event = p.SERVER_MODELS[kind].model_validate(value)
        await self.ws.send_text(event.model_dump_json(exclude=None if event_seq is not None else {"eventSeq"}))

    async def _write(self) -> None:
        """The single ordered writer. Control always overtakes queued PCM."""
        clock: tuple[int, float, int] | None = None  # generation, start time, frames sent
        try:
            while True:
                self.wake.clear()
                if self.control:
                    async with asyncio.timeout(self.config.send_timeout_s):
                        await self._send(*self.control.popleft())
                    continue
                if self.done.is_set():
                    break
                if not self.audio:
                    await self.wake.wait()
                    continue
                generation, frame = self.audio[0]
                if frame is None:
                    self.audio.popleft()
                    self.emit("audio.end", {"turnId": generation.turn_id, "generation": generation.number})
                    self.notify("sent", generation.number)
                    if self.active is generation:
                        self.active = None
                    continue
                now = time.monotonic()
                if clock is None or clock[0] != generation.number:
                    clock = (generation.number, now, 0)
                due = clock[1] + clock[2] * FRAME_S - self.config.lead_s
                if now < due:  # pace to real time, keeping `lead_s` buffered at the client
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(due - now):
                            await self.wake.wait()
                    continue
                if now - due > self.config.lead_s + FRAME_S:  # underrun: do not burst to catch up
                    clock = (generation.number, now - clock[2] * FRAME_S, clock[2])
                self.audio.popleft()
                self.space.set()
                async with asyncio.timeout(self.config.send_timeout_s):
                    await self.ws.send_bytes(frame)
                clock = (clock[0], clock[1], clock[2] + 1)
                if generation.first_frame_ms is None:
                    generation.first_frame_ms = self._ms(generation.started)
            if self.close_code is not None:
                async with asyncio.timeout(self.config.send_timeout_s):
                    await self.ws.close(self.close_code)
        except TimeoutError:
            self.end(p.CLOSE_BUSY)
        except Exception as exc:  # noqa: BLE001  # a send on a dead socket
            log.info("voice send %s trace=%s", type(exc).__name__, self.trace_id)
            self.end(None)

    # -- speaking ----------------------------------------------------------------

    def notify(self, *item) -> None:
        if self.turns and not self.done.is_set():
            self.turns.post(item)

    async def publish_question(self, turn_id: str, text: str, kind: str, parent: str | None = None,
                               reply_to: str | None = None) -> int:
        """Persist the canonical prompt, then announce and synthesize it. Returns the generation."""
        seq = await self.save_question(turn_id, text, kind, parent,
                                       extra={"replyTo": reply_to} if reply_to else None)
        return self.play_question(turn_id, text, kind, seq)

    async def save_question(self, turn_id: str, text: str, kind: str, parent: str | None, *, extra: dict | None = None,
                            changes: dict | None = None, expect: dict | None = None, event_id: str | None = None,
                            turn_update: tuple[str, dict] | None = None) -> int:
        prompt = {"turnId": turn_id, "text": text, "kind": kind, "delivery": "planned"}
        seq = await self._append(
            event_id or str(uuid.uuid4()), "question", {**(extra or {}), "turnId": turn_id},
            changes={**(changes or {}), "pendingPrompt": prompt}, expect=expect, turn_update=turn_update,
            turn={"_id": turn_id, "sourceKey": f"prompt:{turn_id}", "speaker": "interviewer", "kind": kind,
                  "parentTurnId": parent, "text": text, "startMs": None, "endMs": None, "flags": [],
                  "delivery": "planned", "supersedesId": None})
        self.pending_prompt = {**prompt, "seq": seq}
        return seq

    def play_question(self, turn_id: str, text: str, kind: str, seq: int) -> int:
        self.emit("question", {"turnId": turn_id, "text": text, "kind": kind}, seq)
        return self.speak(turn_id, text)

    async def record_decision(self, event_id: str, extra: dict, **writes) -> None:
        """A decision that asks no new question: repeat or confirm an end request."""
        await self._append(event_id, "decision", extra, **writes)
        if prompt := writes.get("changes", {}).get("pendingPrompt"):
            self.pending_prompt = prompt

    async def mark_fired(self, key: str) -> None:
        """A time cue already given is not given again after a reconnect."""
        await self._append(str(uuid.uuid4()), "time.cue", {"cue": key}, changes={f"interview.fired.{key}": True})

    def speak(self, turn_id: str, text: str) -> int:
        self.cancel_speech("superseded")
        self.generation += 1
        generation = Generation(self.generation, turn_id)
        self.active = self.generations[generation.number] = generation
        self.emit("audio.begin", {"turnId": turn_id, "generation": generation.number})
        self.synthesis = self._spawn(self._synthesize(generation, text), keep_running=True)
        return generation.number

    def cancel_speech(self, reason: str, number: int | None = None) -> bool:
        """Invalidate first, then cancel. Cancels the current generation or the named one."""
        generation = self.active if number is None else self.generations.get(number)
        if generation is None or generation.delivered in ("complete", "interrupted"):
            return False
        if self.active is generation:
            self.active = None
            if self.synthesis:
                self.synthesis.cancel()
        self.audio = deque(item for item in self.audio if item[0] is not generation)
        self.space.set()
        self.emit("audio.cancel", {"generation": generation.number, "reason": reason})
        return True

    async def _queue_audio(self, generation: Generation, frame: bytes | None) -> bool:
        """False once the generation is stale. Waits while 320 ms is already queued."""
        while self.active is generation and not self.done.is_set():
            if frame is None or len(self.audio) < self.config.output_frames:
                self.audio.append((generation, frame))
                self.peak_output = max(self.peak_output, len(self.audio))
                self.wake.set()
                return True
            self.space.clear()
            await self.space.wait()
        return False

    async def _synthesize(self, generation: Generation, text: str) -> None:
        for retry in (True, False):
            if await self._synthesize_once(generation, text, retry):
                return
            self.tts_retries += 1
            await asyncio.sleep(self.config.retry_delay_s)

    async def _synthesize_once(self, generation: Generation, text: str, may_retry: bool) -> bool:
        """False asks for another try: nothing of this generation was queued."""
        buffer, index = bytearray(), 0
        try:
            self.tts_chars += len(text)  # billed per request, retries included
            chunks = aiter(self.providers.tts().synthesize(text))
            while True:
                async with asyncio.timeout(self.config.provider_timeout_s):
                    chunk = await anext(chunks, None)
                if self.active is not generation:
                    return True
                if chunk is None:
                    break
                buffer += chunk
                while len(buffer) >= p.OUTPUT_BYTES:
                    payload, buffer = bytes(buffer[:p.OUTPUT_BYTES]), buffer[p.OUTPUT_BYTES:]
                    if not await self._queue_audio(generation, p.pack_frame(generation.number, index, payload)):
                        return True
                    index += 1
            if len(buffer) % 2:
                raise ValueError("odd PCM length")
            if buffer and not await self._queue_audio(
                    generation, p.pack_frame(generation.number, index, bytes(buffer))):
                return True
            await self._queue_audio(generation, None)
        except Exception as exc:  # noqa: BLE001  # provider failure is recoverable, not fatal
            log.warning("voice tts %s trace=%s", type(exc).__name__, self.trace_id)
            if may_retry and index == 0 and self.active is generation:
                return False
            if self.active is generation:
                self.synthesis = None  # this task: do not cancel ourselves
                self.cancel_speech("provider_error")
                self.notify("speech_failed", generation.number)
                self.emit("recover", {"code": "SPEECH_OUTPUT_FAILED", "action": "replay",
                                      "message": "The question could not be spoken."})
                self._spawn(self.note("provider.failed", {"provider": "tts", "code": failure_code(exc),
                                                          "turnId": generation.turn_id}), keep_running=True)
        return True

    # -- incoming ----------------------------------------------------------------

    def _parse(self, text: str):
        if len(text.encode("utf-8", "surrogatepass")) > p.MAX_JSON_BYTES:
            raise Stop(p.CLOSE_TOO_BIG, "MESSAGE_TOO_LARGE", "Message is too large.")
        try:
            return p.parse_event(text, direction="client")
        except ValueError:  # includes pydantic's ValidationError
            raise _violation("BAD_MESSAGE") from None

    async def _receive(self, first: asyncio.Task) -> None:
        message = await first
        while not self.done.is_set():
            if message["type"] == "websocket.disconnect":
                self.end(None)
                return
            if (data := message.get("bytes")) is not None:
                self._on_audio(data)
            else:
                await self._on_text(message.get("text") or "")
            await asyncio.sleep(0)  # a flood of buffered input must not starve the writer
            message = await self.ws.receive()

    async def _on_text(self, text: str) -> None:
        if not self.json_bucket.take():
            raise Stop(p.CLOSE_BUSY, "TOO_MANY_MESSAGES", "Slow down.", retryable=True)
        event = self._parse(text)
        if str(event.attempt) != self.attempt_id:
            raise _violation()
        if event.epoch != self.epoch:
            raise _violation("STALE_EPOCH", "This session moved on. Reload it.")
        key = str(event.id)
        if key in self.seen:  # a resent command changes nothing
            if event.seq == self.next_seq:
                self.next_seq += 1
            return
        if event.seq != self.next_seq:
            raise _violation("OUT_OF_ORDER", "Reload the session.")
        if event.ack > self.last_seq or event.type == "hello":
            raise _violation()
        self.next_seq += 1
        self.seen[key] = None
        if len(self.seen) > 1024:
            self.seen.popitem(last=False)
        await self._dispatch(event.type, key, event.body)

    async def _dispatch(self, kind: str, key: str, body) -> None:
        if kind == "pong":
            if body.nonce in self.nonces:
                self.unanswered = 0
                self.nonces.clear()
        elif kind in ("speech.start", "speech.stop"):
            if body.streamId == self.stream_id:
                self.speech_stopped = time.monotonic() if kind == "speech.stop" else None
                self.notify(kind)
        elif kind == "mute":
            self.muted = body.muted
            while self.muted and not self.input.empty():
                self.input.get_nowait()
            self.notify("mute", body.muted)
        elif kind in ("repeat", "clarify", "skip"):
            if self.pending_prompt and str(body.turnId) == self.pending_prompt["turnId"]:
                duplicate = await self._record(key, f"control.{kind}", {"turnId": str(body.turnId)})
                if duplicate is False:
                    self.notify("control", kind)
                    if self.runtime.on_control:
                        self._spawn(self.runtime.on_control(self, kind, str(body.turnId)), keep_running=True)
        elif kind == "interrupt":
            generation = self.generations.get(body.generation)
            if generation and self.cancel_speech(body.source, body.generation):
                self.notify("interrupt", body.source)
                await self._delivery(key, generation, "interrupted", body.playedSamples, body.source)
        elif kind in ("playback.progress", "playback.end"):
            generation = self.generations.get(body.generation)
            if generation:
                delivery = {"playing": "started", "ended": "complete", "interrupted": "interrupted"}[body.state]
                if delivery != "started":
                    self.notify("played", generation.number)
                await self._delivery(key, generation, delivery, body.playedSamples)
        elif kind == "telemetry":
            generation = self.generations.get(body.generation)
            if generation is None or generation.turn_id != str(body.turnId):
                return  # only for a prompt this socket actually spoke
            values = body.model_dump(include={"audibleMs", "interruptMs", "bufferMs", "resumeMs"})
            await self._record(key, "telemetry", {"turnId": str(body.turnId), "generation":
                                                  min(body.generation, INT_CAP), "telemetry": values})

    async def _delivery(self, key: str, generation: Generation, state: str, samples: int,
                        interrupted_by: str | None = None) -> None:
        """Persist only the first progress and the terminal report."""
        if generation.delivered == state or generation.delivered in ("complete", "interrupted"):
            return
        generation.delivered = state
        if self.pending_prompt and self.pending_prompt["turnId"] == generation.turn_id:
            self.pending_prompt = {**self.pending_prompt, "delivery": state}
        await self._record(key, "playback", {
            "turnId": generation.turn_id, "generation": generation.number, "delivery": state,
            "playedSamples": min(samples, INT_CAP),
            **({"interruptSource": interrupted_by} if interrupted_by else {}),
            "telemetry": {"ttsFirstAudioMs": generation.first_frame_ms}},
            turn_update=(generation.turn_id, {"delivery": state, "playedSamples": min(samples, INT_CAP)}))

    async def _record(self, event_id: str, kind: str, extra: dict, **writes) -> bool | None:
        """Persist a client-driven event. None when this connection used up its allowance."""
        if self.persisted >= MAX_PERSISTED:
            return None
        self.persisted += 1
        _, duplicate = await self._write_event(event_id, kind, extra, writes)
        return duplicate

    async def _append(self, event_id: str, kind: str, extra: dict, **writes) -> int:
        seq, _ = await self._write_event(event_id, kind, extra, writes)
        return seq

    async def save_control(self, kind: str, turn_id: str) -> None:
        """A spoken request, saved like the button press. It is never a turn."""
        await self._record(str(uuid.uuid4()), f"control.{kind}", {"turnId": turn_id, "spoken": True})

    async def skip(self, turn_id: str, changes: dict | None = None) -> None:
        await self._append(str(uuid.uuid4()), "question.skipped", {"turnId": turn_id},
                           changes={**(changes or {}), "pendingPrompt": None},
                           turn_update=(turn_id, {"flags": ["skipped"]}))
        self.pending_prompt = None

    def mark_capture(self, prompt_turn_id: str | None) -> None:
        """Write the marker without holding up the turn loop. Writes land in call order."""
        previous = self.capturing

        async def write():
            if previous:
                await asyncio.wait({previous})
            await journal.mark_capture(self.state.db, attempt_id=self.attempt_id, epoch=self.epoch,
                                       prompt_turn_id=prompt_turn_id)

        self.capturing = asyncio.create_task(write())
        self.writes.add(self.capturing)
        self.capturing.add_done_callback(self._written)

    async def lose_capture(self, prompt_turn_id: str) -> None:
        await journal.lose_capture(self.state.db, attempt_id=self.attempt_id, epoch=self.epoch,
                                   prompt_turn_id=prompt_turn_id)

    async def commit(self, turn: dict, extra: dict, changes: dict) -> tuple[int, bool]:
        """Save a candidate turn exactly once. Returns (eventSeq, was_duplicate)."""
        if self.capturing:  # the marker must not land after the commit that clears it
            await asyncio.wait({self.capturing})
        return await self._write_event(str(uuid.uuid4()), "answer.committed",
                                       {**extra}, {"turn": turn, "changes": changes})

    def _write_event(self, event_id: str, kind: str, extra: dict, writes: dict) -> asyncio.Future:
        async def write():
            seq, duplicate = await journal.append(
                self.state.mongo, self.state.db, attempt_id=self.attempt_id, epoch=self.epoch,
                event_id=event_id, kind=kind, extra={"traceId": self.trace_id, **extra}, **writes)
            self.last_seq = max(self.last_seq, seq)
            return seq, duplicate

        task = asyncio.create_task(write())
        self.writes.add(task)
        task.add_done_callback(self._written)
        return asyncio.shield(task)

    def _written(self, task: asyncio.Task) -> None:
        self.writes.discard(task)
        if not task.cancelled():
            task.exception()  # retrieved; the awaiting caller reports it

    # -- microphone --------------------------------------------------------------

    def _on_audio(self, data: bytes) -> None:
        if len(data) > p.PREFIX + p.INPUT_BYTES:
            raise Stop(p.CLOSE_TOO_BIG, "FRAME_TOO_LARGE", "Audio frame is too large.")
        if len(data) < p.PREFIX:
            raise _violation("BAD_FRAME")
        stream, number = struct.unpack("!II", data[:p.PREFIX])
        if stream != self.stream_id:  # obsolete: discard before looking at the audio
            self.frames_stale += 1
            return
        try:
            pcm = p.validate_frame(data, direction="input", identity=stream, number=number)
        except ValueError:
            raise _violation("BAD_FRAME") from None
        if number < self.next_frame:
            self.frames_stale += 1
            return
        gap = number > self.next_frame
        self.next_frame = number + 1
        if self.muted:
            return
        if not self.input_bucket.take():  # faster than real time: discard
            self.frames_dropped += 1
            if self.frames_dropped > self.config.flood_limit:
                raise _violation("AUDIO_FLOOD", "Audio arrived too fast.")
            self._incomplete()
            return
        if self.input.full():  # never more than 320 ms behind: drop the stale end
            self.input.get_nowait()
            self.frames_dropped += 1
            gap = True
        self.input.put_nowait(pcm)
        self.peak_input = max(self.peak_input, self.input.qsize())
        self.frames_in += 1
        if gap:
            self._incomplete()

    def _incomplete(self) -> None:
        """Speech was lost: say so, at most once every two seconds."""
        self.gaps += 1
        self.notify("gap")
        now = time.monotonic()
        if now - self.last_gap_notice >= 2:
            self.last_gap_notice = now
            self.emit("recover", {"code": "CAPTURE_GAP", "action": "repeat",
                                  "message": "Some audio was lost. Please repeat that."})

    def _speech_failed(self, stt, exc: Exception | None) -> None:
        """One reconnect per socket, then stop and offer a rescreen."""
        if stt is not self.stt or self.done.is_set() or self.stt_failed:
            return  # the other half of this stream already reported it
        log.warning("voice stt %s trace=%s", type(exc).__name__, self.trace_id)
        self._spawn(self.note("provider.failed", {"provider": "stt", "code": failure_code(exc) if exc else "error"}),
                    keep_running=True)
        self.stt = None
        if stt is not None:
            self._spawn(self._close_stt(stt), keep_running=True)
        self.stt_losses += 1
        if self.stt_losses == 1:
            self._incomplete()
        else:
            self.stt_failed = True
            self.emit("recover", {"code": "SPEECH_UNAVAILABLE", "action": "rescreen",
                                  "message": "Speech recognition is unavailable."})

    async def _close_stt(self, stt) -> None:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(self.config.cancel_timeout_s):
                await stt.close()

    def _open_stt(self):
        stt = self.stt = self.providers.stt()
        self._spawn(self._read_stt(stt), keep_running=True)
        return stt

    def warm_stt(self) -> None:
        """Connect while the first question plays, so the start of the answer is not lost."""
        if self.stt or self.stt_failed:
            return

        async def connect():
            stt = None
            try:
                stt = self._open_stt()
                async with asyncio.timeout(self.config.provider_timeout_s):
                    await stt.open()
            except Exception as exc:  # noqa: BLE001
                self._speech_failed(stt, exc)

        self._spawn(connect(), keep_running=True)

    async def _pump_stt(self) -> None:
        """Forward PCM upstream. The provider is opened only once real audio arrives."""
        while True:
            pcm = await self.input.get()
            if self.stt_failed:
                continue
            stt = self.stt
            try:
                if stt is None:
                    stt = self._open_stt()
                async with asyncio.timeout(self.config.provider_timeout_s):
                    await stt.send(pcm)
            except Exception as exc:  # noqa: BLE001
                self._speech_failed(stt, exc)

    async def _read_stt(self, stt) -> None:
        events = aiter(stt.events())
        prefix = f"r{self.stt_losses}-" if self.stt_losses else ""  # ids restart on reconnect
        while True:
            try:
                segment = await anext(events, None)
            except Exception as exc:  # noqa: BLE001
                self._speech_failed(stt, exc)
                return
            if self.done.is_set():
                return
            if segment is None:  # the provider hung up on us
                self._speech_failed(stt, None)
                return
            segment = Segment(prefix + segment.segment_id[:190], segment.text, segment.final)
            if segment.segment_id in self.final_segments:  # duplicate or stale partial
                continue
            if self.turns and self.turns.is_echo(segment.text):  # our own voice: not a caption or answer
                self.echoes += 1
                continue
            self.emit("caption.final" if segment.final else "caption.partial",
                      {"segmentId": segment.segment_id, "text": segment.text[:MAX_CAPTION]})
            self.notify("segment", segment)
            if segment.final:
                self.final_segments.add(segment.segment_id)
                if self.speech_stopped is not None:
                    waited, self.speech_stopped = self._ms(self.speech_stopped), None
                    await self._record(str(uuid.uuid4()), "stt.segment", {"telemetry": {"endpointMs": waited}})

    # -- clocks ------------------------------------------------------------------

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self.config.ping_s)
            if self.unanswered >= 2:
                raise Stop(p.CLOSE_BUSY, "HEARTBEAT_LOST", "Connection lost.", retryable=True)
            nonce = uuid.uuid4().hex
            self.nonces.add(nonce)
            self.unanswered += 1
            self.emit("ping", {"nonce": nonce})
            if not await journal.renew(
                    self.state.db, attempt_id=self.attempt_id, epoch=self.epoch,
                    session_id=self.cookie_session["_id"],
                    notice_version=self.state.settings.notice_version, lease_s=self.config.lease_s):
                await self._fenced()
                await self.done.wait()

    async def _deadline(self) -> None:
        while (left := (self._deadline_at - self.runtime.clock()).total_seconds()) > 0:
            wait, began = min(left, 0.5), time.monotonic()
            await asyncio.sleep(wait)
            late = round((time.monotonic() - began - wait) * 1000, 1)  # how far behind the loop runs
            self.loop_lag_ms = max(self.loop_lag_ms, late)
        await self.complete("deadline")

    @staticmethod
    def _ms(since: float) -> float:
        return round((time.monotonic() - since) * 1000, 1)

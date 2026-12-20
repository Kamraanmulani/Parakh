"""The turn loop for one socket (S3, S5): endpointing, commit, silence, interruption, decisions.

With an interviewer it picks each next question; without one it only asks the first. Every input arrives through one queue and every timer is a deadline in the same loop, so turn
state changes in one place and in order. Only what reaches `_commit` is ever scored speech.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from app.interview import prompts, time_policy
from app.interview.graph import Trigger
from app.providers.usage import METER
from app.voice.journal import Superseded

# Words that show the speaker has not finished.
_HESITATION = {"and", "but", "so", "because", "or", "um", "uh", "hmm", "like", "then", "the", "a", "to", "with"}
_CONTROLS = {
    "repeat": r"((can|could|would) you )?(please )?(repeat( that| it| the question)?|say (that|it|the question) again)"
              r"( again)?|pardon( me)?|come again",
    "clarify": r"what do you mean( by that)?|((can|could) you )?(please )?(clarify|rephrase)( that| it| the question)?",
    "skip": r"((can|could) we )?(please )?(skip|pass)( on)?( this| that| the)?( question| one)?|next question( please)?",
    "end": r"((i want to|i would like to|can we|could we|let us|lets) )?(end|stop|finish) (the |this )?interview( now)?",
}
_FILLER = r"^((sorry|um|uh|okay|ok|hey) )+|( (please|sorry))+$"
_UNIT = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|sixty)[ -]"
_QUANTITY = re.compile(_UNIT + r"(milliseconds?|seconds?|minutes?|hours?|days?)")
_CORRECTION = re.compile(r"\b(sorry|i mean|no wait|actually|rather)\b")
MAX_COMMIT_CHARS = 3000
_EXPLICIT_CORRECTION = re.compile(
    r"^(actually|correction|let me correct|i need to correct|i take that back|scratch that|no wait|"
    r"sorry i meant|what i meant)\b")
_YES = r"(yes|yeah|yep)( please)?( (end|stop|finish)( it| the interview)?)?|(end|stop|finish) it"
_NO = r"(no|nope)( thanks| thank you| not yet| continue| carry on)?|not yet|continue|carry on|keep going"
# A decision for these is not replaced by speech that arrives while it runs.
_UNSTOPPABLE = ("start", "first", "skip", "end_confirmed", "reserve", "close")


@dataclass
class TurnConfig:
    endpoint_s: float = 0.8
    hesitation_s: float = 1.5
    stuck_speech_s: float = 5.0  # commit anyway if the browser never reports the end of speech
    nudge_s: float = 10.0
    help_s: float = 20.0
    false_alarm_s: float = 2.5  # after speech stopped with no words
    false_alarm_max_s: float = 6.0  # if it never stops
    played_grace_s: float = 1.0  # after `audio.end`, if the browser reports no playback
    echo_tail_s: float = 1.5
    max_replays: int = 2
    clock_poll_s: float = 0.5  # how often the server clock is rechecked


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def control_intent(text: str) -> str | None:
    """A short utterance that only asks for something. Anything longer is an answer."""
    said = " ".join(words(text))
    if len(said.split()) > 9:
        return None
    said = re.sub(_FILLER, "", said)
    return next((kind for kind, pattern in _CONTROLS.items() if re.fullmatch(pattern, said)), None)


def ambiguity(answer: str, question: str) -> str | None:
    """A neutral confirmation question for a likely mishearing or self-correction."""
    heard, asked = answer.lower(), question.lower()
    if re.search(r"\bcash\b", heard) and "cache" in asked:
        return "I want to check one word. Did you say cache, as in a stored copy of data?"
    quantities = [" ".join(m) for m in _QUANTITY.findall(heard)]
    if len(set(quantities)) > 1 and _CORRECTION.search(heard):
        return f"Just to confirm, is the value you meant {quantities[-1]}?"
    return None


def hesitant(text: str) -> bool:
    said = words(text)
    return text.rstrip().endswith((",", "...", "-")) or bool(said) and said[-1] in _HESITATION


class TurnLoop:
    def __init__(self, session, config: TurnConfig, *, agent=None, store=None):
        self.session, self.config = session, config
        self.agent, self.store = agent, store
        self.interview: dict = {}
        self.budget_s, self.cores = 0, 1
        self.deciding: asyncio.Task | None = None
        self.trigger: Trigger | None = None  # of the decision in flight or waiting to be applied
        self.decision = 0
        self.plan = None
        self.ending = False  # waiting for yes or no to an end request
        self.queue: asyncio.Queue[tuple] = asyncio.Queue()
        self.prompt: dict | None = None
        self.answered = False
        self.confirmed = False  # at most one confirmation per question
        self.marked: str | None = None  # prompt whose unsaved speech is noted in the database
        self.segments: dict[str, str] = {}  # final provider segments of the answer in progress
        self.flags: set[str] = set()
        self.speaking = False
        self.muted = False
        self.playing = 0  # generation the candidate may still be hearing
        self.echo_until = 0.0
        self.replays = 0
        self.frames_at_prompt = 0
        self.speech_began: datetime | None = None
        self.speech_ended: float | None = None
        self.last_final: float | None = None
        self.activity = 0.0
        self.commit_at: float | None = None
        self.nudge_at: float | None = None
        self.help_at: float | None = None
        self.alarm_at: float | None = None
        self.played_at: float | None = None
        self.started_at: datetime | None = None

    def post(self, item: tuple) -> None:
        self.queue.put_nowait(item)

    def is_echo(self, text: str) -> bool:
        """Mostly the prompt's own words while it is (or was just) audible."""
        if not self.prompt or not (self.playing or time.monotonic() < self.echo_until):
            return False
        line = self.prompt["text"] + (" " + prompts.CONFIRM_END if self.ending else "")
        said, asked = words(text), set(words(line))
        return len(said) >= 3 and sum(w in asked for w in said) / len(said) >= 0.8

    # -- loop --------------------------------------------------------------------

    async def run(self) -> None:
        await self._start()
        while True:
            clock_at = None
            if cue := self._next_cue():
                wait = (cue[0] - self.agent.clock()).total_seconds()
                clock_at = time.monotonic() + min(max(0.0, wait), self.config.clock_poll_s)
            due = min((t for t in (self.commit_at, self.nudge_at, self.help_at, self.alarm_at, self.played_at,
                                   clock_at) if t is not None), default=None)
            item = None
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(None if due is None else max(0.0, due - time.monotonic())):
                    item = await self.queue.get()
            if item is None:
                await self._tick(time.monotonic())
            else:
                await getattr(self, "_on_" + item[0].replace(".", "_"))(*item[1:])

    async def _start(self) -> None:
        session, db = self.session, self.session.state.db
        attempt = await db["attempts"].find_one({"_id": session.attempt_id})
        self.started_at = attempt.get("startedAt")
        session.warm_stt()
        lost = (attempt.get("capture") or {}).get("promptTurnId")
        if lost:  # the last connection died holding an unsaved answer
            await session.lose_capture(lost)
            self._recover("ANSWER_NOT_SAVED", "repeat", "Your last answer was not saved. Please say it again.")
        if self.agent:
            role = await db["roles"].find_one({"_id": attempt["roleId"]}, {"criteria": 1, "budgetS": 1})
            self.budget_s, self.cores = role["budgetS"], len(role["criteria"])
            await self._resume(attempt)
            if lost:
                self.flags.add("speech_gap")
            return
        if session.pending_prompt:  # reconnect: whatever was half-said is gone, ask again
            self.prompt = dict(session.pending_prompt)
            self._speak(self.prompt["text"])
        elif not attempt.get("lastCommittedTurnId"):
            role = await db["roles"].find_one({"_id": attempt["roleId"]}, {"criteria": 1})
            await self._ask(role["criteria"][0]["coreQuestion"], "core")
        if lost:
            self.flags.add("speech_gap")

    async def _resume(self, attempt: dict) -> None:
        """Replay what was pending, finish an undecided trigger, or greet."""
        self.interview = attempt.get("interview") or {}
        trigger, pending = self.interview.get("trigger"), self.session.pending_prompt
        if self.closed and not pending:  # the closing was delivered but never finalized
            await self.session.complete("closed")
            return
        if pending:
            self.prompt = dict(pending)
            self.answered = pending["kind"] in ("opening", "closing")
            self._speak(self.prompt["text"])
            return
        asked = await self.session.state.db["turns"].find_one(
            {"attemptId": self.session.attempt_id, "speaker": "interviewer"}, sort=[("ordinal", -1)])
        if asked:
            self.prompt = {"turnId": asked["_id"], "text": asked["text"], "kind": asked["kind"]}
            self.answered = True
        if trigger:
            self._decide(Trigger(trigger["kind"], trigger["ref"]))
        elif not asked:
            self._decide(Trigger("start", "attempt"))

    # -- decisions ---------------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self.interview.get("phase") == "closed"

    def _decide(self, trigger: Trigger) -> None:
        self._cancel_decision()
        self._quiet()
        self.decision += 1
        self.trigger, self.plan = trigger, None
        self.store.committing = False
        self.deciding = self.session._spawn(self._run_agent(trigger, self.decision), keep_running=True)

    def _cancel_decision(self) -> None:
        if self.deciding and not self.deciding.done() and not self.store.committing:
            self.deciding.cancel()
            self.decision += 1
            self.deciding = self.trigger = None

    async def _run_agent(self, trigger: Trigger, number: int) -> None:
        spent: dict = {}
        METER.set(spent)  # this task's own context: tokens used by this decision alone
        try:
            plan = await self.agent.run(trigger)
        except Superseded:  # newer speech moved the interview on; its own decision follows
            plan = None
        if spent:  # billed even when the decision is thrown away
            await self.session.state.db["attempts"].update_one(
                {"_id": self.session.attempt_id, "suppressed": {"$ne": True}},
                {"$inc": {f"usage.{k}": v for k, v in spent.items()}})
        if number == self.decision:
            self.plan = plan
            self.post(("decided", number))

    async def _on_decided(self, number: int) -> None:
        if number != self.decision:
            return
        plan, self.plan, self.deciding, self.trigger = self.plan, None, None, None
        self.store.committing = False
        if plan is None:
            self._listen()
            return
        self.interview |= plan.interview
        if plan.turn_id:
            if self.segments:  # said while the next question was being saved
                await self._commit(late=True)
            self.prompt = {"turnId": plan.turn_id, "text": plan.text, "kind": plan.turn_kind}
            self.answered = plan.turn_kind in ("opening", "closing")
            self.replays, self.confirmed, self.ending = 0, False, False
            self._reset_answer()
            self._quiet()
            self.playing = self.session.play_question(plan.turn_id, plan.text, plan.turn_kind,
                                                      self.session.pending_prompt["seq"])
        elif plan.action == "confirm_end":
            self.answered, self.ending = False, True
            self._reset_answer()
            self._recover("END_REQUESTED", "confirm_end", "Do you want to end the interview?")
            self._speak(plan.text)
        else:  # repeat
            self.answered = False
            self._reset_answer()
            self._speak(self.prompt["text"])

    # -- server clock ------------------------------------------------------------

    def _next_cue(self) -> tuple | None:
        if not self.agent or self.interview.get("phase") != "questions":
            return None
        topic, fired = self.interview.get("topic", 0), self.interview.get("fired", {})
        cues = time_policy.clock_events(
            budget_s=self.budget_s, deadline=self.session._deadline_at, topic=topic,
            later_cores=self.cores - 1 - topic, topic_started=self.interview.get("topicAt"),
            topic_ends=self.interview.get("topicEndsAt"))
        return next((cue for cue in cues if cue[2] not in fired), None)

    async def _cue(self, name: str, key: str) -> None:
        if name in ("reserve", "close") and self.deciding and self.store.committing:
            await asyncio.wait({self.deciding})  # let it land; the next tick sees the new topic
            return
        self.interview["fired"] = {**self.interview.get("fired", {}), key: True}
        await self.session.mark_fired(key)
        if name in ("session_warning", "topic_warning"):
            session_wide = name == "session_warning"
            end = self.session._deadline_at if session_wide else self.interview["topicEndsAt"]
            self.session.emit("time.warning", {
                "remainingS": max(0, round((end - self.agent.clock()).total_seconds())),
                "scope": "session" if session_wide else "topic"})
            return
        if self.segments:  # keep what was recognized before the boundary
            await self._commit(cutoff=True)
        # A decision may have started saving during the writes above: play it, never drop it.
        if self.deciding and self.store.committing:
            await asyncio.wait({self.deciding})
            await self._on_decided(self.decision)
            if self.closed:
                return
        self.ending, self.answered = False, True
        self.session.cancel_speech("time")
        self._stopped_playing()
        self._decide(Trigger(name, str(self.interview.get("topic", 0))))

    async def _ask(self, text: str, kind: str, parent: str | None = None, reply_to: str | None = None) -> None:
        turn_id = str(uuid.uuid4())
        self.prompt = {"turnId": turn_id, "text": text, "kind": kind}
        self.answered, self.replays = False, 0
        self.confirmed = self.confirmed and kind == "clarification"
        self._reset_answer()
        self._quiet()
        self.playing = await self.session.publish_question(turn_id, text, kind, parent, reply_to)

    def _speak(self, text: str) -> None:
        self._quiet()
        self.playing = self.session.speak(self.prompt["turnId"], text)

    def _quiet(self) -> None:
        """No silence or playback timers while we are the one talking."""
        self.nudge_at = self.help_at = self.alarm_at = self.played_at = None
        self.frames_at_prompt = self.session.frames_in

    def _listen(self) -> None:
        if self.prompt and not self.answered and not self.muted:
            now = time.monotonic()
            self.nudge_at, self.help_at = now + self.config.nudge_s, now + self.config.help_s

    def _reset_answer(self) -> None:
        self.segments, self.flags = {}, set()
        self.commit_at = self.speech_began = self.speech_ended = self.last_final = None

    def _schedule_commit(self) -> None:
        if not self.segments:
            return
        text = " ".join(self.segments.values())
        wait = self.config.hesitation_s if hesitant(text) else self.config.endpoint_s
        self.commit_at = self.activity + (self.config.stuck_speech_s if self.speaking else wait)

    def _heard(self) -> None:
        """Real words: stop nudging and drop any pending replay."""
        self.activity = time.monotonic()
        self.nudge_at = self.help_at = self.alarm_at = None

    # -- inputs ------------------------------------------------------------------

    def _mark(self) -> None:
        """Before anything can be lost, note that this prompt has speech held only in memory."""
        if self.prompt and self.prompt["kind"] not in ("opening", "closing") and self.marked != self.prompt["turnId"]:
            self.marked = self.prompt["turnId"]
            self.session.mark_capture(self.marked)

    def _unmark(self) -> None:
        """The noise turned out not to be an answer."""
        if self.marked:
            self.marked = None
            self.session.mark_capture(None)

    async def _on_flush(self, done: asyncio.Future) -> None:
        """A finish request: keep what was already recognized."""
        try:
            if self.segments:
                await self._commit(cutoff=True)
        finally:
            if not done.done():
                done.set_result(None)

    async def _on_complete(self) -> None:
        await self.session.complete("closed")

    async def _on_speech_start(self) -> None:
        self.speaking = True
        if not self.playing:
            self._mark()
        self.activity = time.monotonic()
        self.nudge_at = self.help_at = None
        self.speech_began = self.speech_began or datetime.now(UTC)
        self._schedule_commit()

    async def _on_speech_stop(self) -> None:
        self.speaking = False
        self.speech_ended = self.activity = time.monotonic()
        if self.alarm_at is not None:
            self.alarm_at = self.activity + self.config.false_alarm_s
        elif not self.segments and not self.playing:
            self._listen()  # a noise with no words does not end the silence clock for good
        self._schedule_commit()

    async def _on_segment(self, segment) -> None:
        if not self.prompt or self.closed:
            return
        self._heard()
        if self.playing:  # they talked over us and the browser did not say so
            self.session.cancel_speech("speech")
            self._stopped_playing()
        if self.prompt["kind"] in ("opening", "closing"):
            return  # nothing was asked
        self._mark()
        if segment.final and self.trigger and self.trigger.kind not in _UNSTOPPABLE:
            self._cancel_decision()  # they had not finished: decide again with everything
        self.speech_began = self.speech_began or datetime.now(UTC)
        if segment.final:
            self.segments[segment.segment_id] = segment.text
            self.last_final = self.activity
        elif not self.segments and not self.speaking:
            self._listen()  # words that never become final must not stop the silence clock
        self._schedule_commit()

    async def _on_gap(self) -> None:
        if self.prompt and not self.answered:
            self.flags.add("speech_gap")

    async def _on_mute(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self.speaking = False
            self.nudge_at = self.help_at = self.alarm_at = None
            self._schedule_commit()
        elif not self.playing:
            self._listen()

    async def _on_sent(self, generation: int) -> None:
        if generation == self.playing:
            self.played_at = time.monotonic() + self.config.played_grace_s

    async def _on_played(self, generation: int) -> None:
        if generation == self.playing:
            self._stopped_playing()
            if self.help_at is None:
                self._listen()

    def _stopped_playing(self) -> None:
        self.playing, self.played_at = 0, None
        self.echo_until = time.monotonic() + self.config.echo_tail_s
        if self.agent and self.prompt and self.prompt["kind"] == "closing" and self.closed:
            self.post(("complete",))  # the goodbye has been heard
        if (self.agent and self.prompt and self.prompt["kind"] == "opening"
                and self.interview.get("phase") == "opening" and self.trigger is None):
            self._decide(Trigger("first", self.prompt["turnId"]))  # the greeting is over

    async def _on_speech_failed(self, generation: int) -> None:
        if generation == self.playing:  # the question is on screen: carry on without the sound
            self._stopped_playing()
            self._listen()

    async def _on_interrupt(self, source: str) -> None:
        self._stopped_playing()
        self.nudge_at = self.help_at = None
        if source == "speech" and not self.segments and not (self.agent and self.answered):
            self.alarm_at = time.monotonic() + self.config.false_alarm_max_s
        elif source == "manual":
            self._listen()

    async def _on_control(self, kind: str) -> None:
        if not self.prompt or self.answered or self.closed:
            return
        self._reset_answer()  # what led up to the request is not an answer
        self._unmark()
        self.ending = False
        if self.agent:
            turn_id = self.prompt["turnId"]
            if kind == "skip":
                await self.session.skip(turn_id, {"interview.trigger": {"kind": "skip", "ref": turn_id}})
                self.answered = True
                self._decide(Trigger("skip", turn_id))
            else:
                self._decide(Trigger(kind, str(uuid.uuid4())))
            return
        if kind == "repeat":
            self._speak(self.prompt["text"])
        elif kind == "clarify":
            original = self.prompt["text"].removeprefix("Let me put it another way. ")
            await self._ask("Let me put it another way. " + original, "clarification", self.prompt["turnId"])
        elif kind == "skip":
            await self.session.skip(self.prompt["turnId"])
            self.answered = True
            self._speak("Okay, we will move on from that one.")

    # -- timers ------------------------------------------------------------------

    async def _tick(self, now: float) -> None:
        if self.played_at is not None and now >= self.played_at:
            self._stopped_playing()
            if self.help_at is None:
                self._listen()
        elif self.alarm_at is not None and now >= self.alarm_at:
            self.alarm_at = None
            self.speaking = False
            self._unmark()
            self.replays += 1
            await self.session.note("interrupt.false", {"turnId": self.prompt["turnId"]})
            if self.replays <= self.config.max_replays:  # a cough: say it again, no probe used
                self._speak(self.prompt["text"])
            else:
                self._recover("NOISE", "repeat", "I keep hearing noise. Say repeat to hear the question.")
                self._listen()
        elif (cue := self._next_cue()) and cue[0] <= self.agent.clock():
            await self._cue(cue[1], cue[2])
        elif self.commit_at is not None and now >= self.commit_at:
            self.commit_at = None
            await self._commit()
        elif self.nudge_at is not None and now >= self.nudge_at:
            self.nudge_at = None
            help_at, frames = self.help_at, self.frames_at_prompt
            self._speak("Take your time. I am listening.")
            # The help clock and the audio count run from the question, not the nudge.
            self.help_at, self.frames_at_prompt = help_at, frames
        elif self.help_at is not None and now >= self.help_at:
            self.help_at = None
            if self.session.frames_in == self.frames_at_prompt:
                self._recover("NO_AUDIO", "device", "I am not receiving audio. Check the microphone.")
            else:
                self._recover("SILENCE", "repeat", "You can ask me to repeat, skip, or check your microphone.")

    def _recover(self, code: str, action: str, message: str) -> None:
        self.session.emit("recover", {"code": code, "action": action, "message": message})

    # -- commit ------------------------------------------------------------------

    def _offset(self, at: datetime | None) -> int | None:
        if not at or not self.started_at:
            return None
        return max(0, int((at - self.started_at).total_seconds() * 1000))

    async def _commit(self, *, late: bool = False, cutoff: bool = False) -> None:
        """`late` and `cutoff` speech is saved but starts no decision."""
        ids, text = list(self.segments), " ".join(self.segments.values()).strip()
        if not text:
            return
        if self.ending and not (late or cutoff):
            said = " ".join(words(text))
            self.ending = False
            if re.fullmatch(_YES, said) or control_intent(text) == "end":
                self._reset_answer()
                self.answered = True
                self._decide(Trigger("end_confirmed", self.prompt["turnId"]))
                return
            if re.fullmatch(_NO, said):
                self._reset_answer()
                self._speak(self.prompt["text"])
                return
        if self.trigger and not late:
            if self.deciding and self.store.committing:  # too late to change it: save this and move on
                await asyncio.wait({self.deciding})
                late = True
            elif self.trigger.kind in _UNSTOPPABLE:
                late = True
            else:
                self._cancel_decision()
        intent = None if late or cutoff else control_intent(text)
        if intent and not self.answered:
            self._reset_answer()
            self._unmark()
            if intent == "end" and self.agent:
                self._decide(Trigger("end_request", str(uuid.uuid4())))
            elif intent == "end":
                self._recover("END_REQUESTED", "confirm_end", "Do you want to end the interview?")
                self._listen()
            else:
                await self.session.save_control(intent, self.prompt["turnId"])
                await self._on_control(intent)
            return

        prompt, session = self.prompt, self.session
        flags = set(self.flags) | {"approximate_times"}
        if self.answered:
            flags.add("continuation")
        confirm = None if late or cutoff or self.answered or self.confirmed else ambiguity(text, prompt["text"])
        if confirm:
            flags.add("unconfirmed_term")
            if self.agent and (session._deadline_at - self.agent.clock()).total_seconds() < 60:
                confirm = None  # no time to spend on it: the term stays flagged
        if cutoff:
            flags.add("cutoff")
        kind, supersedes = "answer", None
        if self.agent and _EXPLICIT_CORRECTION.search(" ".join(words(text))):
            earlier = await session.state.db["turns"].find_one(
                {"attemptId": session.attempt_id, "speaker": "candidate"}, sort=[("ordinal", -1)])
            if earlier:
                kind, supersedes = "correction", earlier["_id"]
                flags.add("correction")
        turn_id = str(uuid.uuid4())
        start, end = self._offset(self.speech_began), self._offset(datetime.now(UTC))
        telemetry = {"endpointMs": _ms(self.speech_ended, time.monotonic()),
                     "sttMs": _ms(self.speech_ended, self.last_final)}
        decide = bool(self.agent) and not (late or cutoff or confirm or self.closed)
        seq, duplicate = await session.commit(
            {"_id": turn_id, "sourceKey": f"answer:{prompt['turnId']}:{session.epoch}:{','.join(ids)}",
             "speaker": "candidate", "kind": kind, "parentTurnId": prompt["turnId"], "text": text,
             "segmentIds": ids, "startMs": start, "endMs": end, "flags": sorted(flags), "delivery": None,
             "supersedesId": supersedes},
            {"turnId": turn_id, "promptTurnId": prompt["turnId"], "telemetry": telemetry,
             "expectsReply": decide or bool(confirm), "continuation": "continuation" in flags},
            # A late addition must not clear a question already saved after it.
            {"lastCommittedTurnId": turn_id, **({} if late else {"pendingPrompt": None}), "capture": None,
             "checkpoint": {"turnId": turn_id, "promptTurnId": prompt["turnId"], "epoch": session.epoch},
             **({"interview.trigger": {"kind": "answer", "ref": turn_id}}
                if decide or (confirm and self.agent) else {})})
        if not late:
            session.pending_prompt = None
        self.marked = None
        self._reset_answer()
        self.answered = True
        self.nudge_at = self.help_at = None
        if duplicate:
            return
        body = {"turnId": turn_id, "promptTurnId": prompt["turnId"], "segmentIds": [i[:200] for i in ids[:50]],
                "text": text[:MAX_COMMIT_CHARS], "startMs": start, "endMs": end}
        if len(text) > MAX_COMMIT_CHARS or len(ids) > 50:
            body["truncated"] = True
        session.emit("answer.committed", body, seq)
        if confirm:
            self.confirmed = True
            await self._ask(confirm, "clarification", prompt["turnId"], turn_id)
        elif decide:
            self._decide(Trigger("answer", turn_id))


def _ms(start: float | None, end: float | None) -> float | None:
    """Elapsed milliseconds, or None when either end was never observed."""
    return None if start is None or end is None or end < start else round((end - start) * 1000, 1)

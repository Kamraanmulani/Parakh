"""`/api/v1/voice`: pre-upgrade checks and the per-process registry of live sockets."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket
from pymongo.errors import PyMongoError

from app.auth import sessions
from app.domain.attempts import load_active, require_consent
from app.errors import ApiError
from app.interview.graph import Interviewer
from app.providers.fixtures import FixtureProviders
from app.providers.openai import OfflineDecider, OpenAIDecider
from app.providers.speech import GnaniProviders, SpeechProviders
from app.voice import protocol as p
from app.voice.agent import SessionStore
from app.voice.session import Stop, VoiceSession
from app.voice.turns import TurnConfig, TurnLoop

log = logging.getLogger("app.voice")
router = APIRouter()


@dataclass
class VoiceConfig:
    hello_timeout_s: float = 5.0
    ping_s: float = 10.0
    lease_s: float = 30.0
    send_timeout_s: float = 5.0
    cancel_timeout_s: float = 2.0
    provider_timeout_s: float = 10.0
    input_frames: int = 10  # 320 ms of 32 ms frames
    input_burst: int = 15  # network jitter the pacing check tolerates
    flood_limit: int = 160  # dropped frames (about 5 s) before the socket is closed
    output_frames: int = 16  # 320 ms of 20 ms frames
    lead_s: float = 0.08  # audio kept ahead of real time at the client
    control_limit: int = 128
    retry_delay_s: float = 0.25


def _now() -> datetime:
    return datetime.now(UTC)


class VoiceRuntime:
    def __init__(self, settings, http=None):
        self.config = VoiceConfig(provider_timeout_s=settings.provider_timeout_s)
        self.providers: SpeechProviders = (
            FixtureProviders() if settings.provider_mode == "fixture" else GnaniProviders(settings))
        self.turn_config = TurnConfig()
        self.controller: Callable[[VoiceSession], TurnLoop] | None = self._turn_loop
        # What picks the next question. None leaves only the fixed-prompt loop.
        self.decider = (OpenAIDecider(http, settings.openai_api_key.get_secret_value(), settings.llm_model)
                        if settings.provider_mode == "live" else OfflineDecider())
        self.decision_timeout_s = settings.decision_timeout_s
        self.clock: Callable[[], datetime] = _now
        # Seams: called once admitted / on a control.
        self.on_ready: Callable[[VoiceSession], Awaitable[None]] | None = None
        self.on_control: Callable[[VoiceSession, str, str], Awaitable[None]] | None = None
        self.sessions: dict[str, VoiceSession] = {}

    def _turn_loop(self, session: VoiceSession) -> TurnLoop:
        if self.decider is None:
            return TurnLoop(session, self.turn_config)
        store = SessionStore(session)
        agent = Interviewer(store, self.decider, self.clock, timeout_s=self.decision_timeout_s)
        return TurnLoop(session, self.turn_config, agent=agent, store=store)

    def register(self, session: VoiceSession) -> None:
        old = self.sessions.get(session.attempt_id)
        if old and old is not session:
            old.stop(Stop(p.CLOSE_POLICY, "STALE_EPOCH", "This session moved on. Reload it."))
        self.sessions[session.attempt_id] = session

    def unregister(self, session: VoiceSession) -> None:
        if self.sessions.get(session.attempt_id) is session:
            del self.sessions[session.attempt_id]

    def revoke(self, attempt_id: str) -> None:
        if session := self.sessions.get(attempt_id):
            session.stop(Stop(p.CLOSE_POLICY, "ATTEMPT_CLOSED", "This interview is closed."))

    async def flush(self, attempt_id: str, epoch: int) -> None:
        """Let this process's socket save recognized speech before the interview is finished."""
        session = self.sessions.get(attempt_id)
        if not session or session.epoch != epoch or not session.turns or session.done.is_set():
            return
        done = asyncio.get_running_loop().create_future()
        session.turns.post(("flush", done))
        await asyncio.wait({done}, timeout=self.config.cancel_timeout_s)

    def completed(self, attempt_id: str, ended_at: datetime, seq: int) -> None:
        if session := self.sessions.get(attempt_id):
            session.completed(ended_at, seq)

    async def drain(self) -> None:
        """Ask every client to reconnect elsewhere, after transactions in flight have landed."""
        open_ = list(self.sessions.values())
        for session in open_:
            session.drain()
        writes = {task for session in open_ for task in session.writes}
        if writes:
            await asyncio.wait(writes, timeout=self.config.cancel_timeout_s)
        await asyncio.sleep(0)


async def _authorize(ws: WebSocket) -> dict:
    """The candidate session, only if this upgrade may proceed."""
    state = ws.app.state
    if (p.SUBPROTOCOL not in ws.scope.get("subprotocols", [])
            or ws.headers.get("origin") != state.settings.public_origin or state.draining):
        raise ApiError(403, "FORBIDDEN", "Refused.")
    found = await sessions.load(state.db, ws, "candidate")
    if found is None:
        raise ApiError(401, "SESSION_EXPIRED", "Sign in again.")
    attempt = await load_active(state.db, found[0]["attemptId"])
    require_consent(attempt, state.settings)
    if attempt.get("deadlineAt") and attempt["deadlineAt"] <= datetime.now(UTC):
        raise ApiError(409, "DEADLINE_PASSED", "The interview time has ended.")
    return found[0]


@router.websocket("/voice")
async def voice(ws: WebSocket) -> None:
    try:
        cookie_session = await _authorize(ws)
    except (ApiError, PyMongoError) as exc:
        # Closing before accept is an HTTP 403; the client checks status over HTTP.
        log.info("voice refused %s", getattr(exc, "code", type(exc).__name__))
        await ws.close(p.CLOSE_POLICY)
        return
    await ws.accept(subprotocol=p.SUBPROTOCOL)
    await VoiceSession(ws, ws.app.state, cookie_session).run()

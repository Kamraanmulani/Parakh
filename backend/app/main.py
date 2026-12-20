"""FastAPI app factory: lifespan, bounded pools, safe errors, drain-aware readiness."""

from __future__ import annotations

import asyncio
import signal
import threading
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from app import errors
from app.api import health
from app.api.contracts import router
from app.api.handlers import HANDLERS
from app.api.middleware import PrivateApiMiddleware, redact_access_log
from app.auth.ratelimit import RateLimiter
from app.config import Settings, get_settings
from app.db.client import get_db, make_client, make_http_client
from app.voice import gateway


def _drain_on_sigterm(app: FastAPI):
    """Fail readiness and move sockets away as soon as SIGTERM arrives, before the server closes them.
    Returns a function that restores the previous handler."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    loop, previous = asyncio.get_running_loop(), signal.getsignal(signal.SIGTERM)

    def handle(signum, frame):
        app.state.draining = True
        loop.call_soon_threadsafe(lambda: loop.create_task(app.state.voice.drain()))
        if callable(previous):
            previous(signum, frame)

    signal.signal(signal.SIGTERM, handle)
    return lambda: signal.signal(signal.SIGTERM, previous)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    redact_access_log()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            client = make_client(cfg)
            stack.push_async_callback(client.close)
            http = make_http_client(cfg)
            stack.push_async_callback(http.aclose)
            app.state.settings, app.state.mongo, app.state.http = cfg, client, http
            app.state.db = get_db(client, cfg)
            app.state.draining = False
            app.state.limiter = RateLimiter()
            app.state.voice = gateway.VoiceRuntime(cfg, http)
            restore = _drain_on_sigterm(app)
            try:
                yield
            finally:
                restore()
                app.state.draining = True
                await app.state.voice.drain()

    app = FastAPI(title="Gnani AI Voice Interviewer", lifespan=lifespan)
    app.add_middleware(PrivateApiMiddleware)
    errors.install(app)  # added last, so request IDs wrap everything above
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(gateway.router, prefix="/api/v1")
    app.include_router(router(HANDLERS, placeholders=cfg.app_env == "local"), prefix="/api/v1")
    return app


app = create_app()  # uvicorn app.main:app

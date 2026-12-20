"""Worker entry point: python -m app.worker. One process: finishes overdue interviews, sweeps
withdrawn and expired data and evaluates completed interviews one at a time."""

from __future__ import annotations

import asyncio
import contextlib
import signal

import httpx

from app.config import get_settings
from app.db.client import get_db, make_client
from app.domain.completion import sweep_expired
from app.domain.retention import sweep
from app.evaluation.worker import OpenAIModel, run_job
from app.worker.claims import claim_job, fail_exhausted


async def tick(db, model, retention_days: int) -> bool:
    """One pass. True when a job was taken, so the next pass need not wait."""
    await sweep_expired(db.client, db, retention_days)
    await sweep(db, retention_days)
    await fail_exhausted(db)
    job = await claim_job(db, synthetic_only=False)
    if job:
        await run_job(db.client, db, job, model)
    return bool(job)


async def run(db, stop: asyncio.Event, model=None, poll_s: float = 1.0, retention_days: int = 7) -> None:
    while not stop.is_set():
        try:
            if await tick(db, model, retention_days):
                continue
        except Exception as exc:  # noqa: BLE001  # DB loss must not kill the worker; retry next tick
            print(f"worker poll error: {type(exc).__name__}", flush=True)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), poll_s)


async def main() -> None:
    settings = get_settings()
    client = make_client(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # not available on Windows loops
            loop.add_signal_handler(sig, stop.set)
    try:
        async with httpx.AsyncClient() as http:
            model = None  # fixture mode: no network, reports abstain and say why
            if settings.provider_mode == "live":
                model = OpenAIModel(http, settings.openai_api_key.get_secret_value(), settings.llm_model,
                                    settings.evaluation_timeout_s)
            print(f"worker ready: grading {'with ' + model.model_id if model else 'off (fixture mode)'}", flush=True)
            await run(get_db(client, settings), stop, model, retention_days=settings.retention_days)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())

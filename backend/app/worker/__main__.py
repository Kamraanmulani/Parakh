"""Worker entry point: python -m app.worker. Sweeps withdrawn and expired data;
handles only synthetic jobs until the evaluator exists."""

from __future__ import annotations

import asyncio
import contextlib
import signal

from app.config import get_settings
from app.db.client import get_db, make_client
from app.domain.completion import sweep_expired
from app.domain.retention import sweep
from app.worker.claims import claim_job, finish_job


async def run(db, stop: asyncio.Event, poll_s: float = 1.0, retention_days: int = 7) -> None:
    while not stop.is_set():
        try:
            await sweep_expired(db.client, db, retention_days)
            await sweep(db, retention_days)
            job = await claim_job(db, synthetic_only=True)
            if job:
                await finish_job(db, job["_id"], job["evaluation"]["claimId"])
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
        await run(get_db(client, settings), stop, retention_days=settings.retention_days)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())

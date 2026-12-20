"""Bounded PyMongo Async client and provider HTTP pool. One of each per process and event loop."""

from __future__ import annotations

import asyncio
import time

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.config import Settings

SESSIONS, ROLES, ATTEMPTS = "sessions", "roles", "attempts"


def make_client(settings: Settings) -> AsyncMongoClient:
    # Lazy connect: constructing never fails, so the API boots and reports not-ready during DB loss.
    t = settings.mongodb_timeout_ms
    return AsyncMongoClient(
        settings.mongodb_uri.get_secret_value(),
        serverSelectionTimeoutMS=t, connectTimeoutMS=t, socketTimeoutMS=max(t * 5, 10000),
        waitQueueTimeoutMS=t, maxPoolSize=settings.mongodb_max_pool,
        minPoolSize=settings.mongodb_min_pool, tz_aware=True, appname="gnani-interviewer",
    )


def get_db(client: AsyncMongoClient, settings: Settings) -> AsyncDatabase:
    return client[settings.mongodb_db]


def make_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.provider_timeout_s, connect=5.0),
        limits=httpx.Limits(max_connections=settings.provider_max_connections,
                            max_keepalive_connections=settings.provider_max_connections),
    )


async def is_writable_primary(db: AsyncDatabase) -> bool:
    """True only for a writable member of a replica set (transactions need one)."""
    try:
        hello = await db.command("hello")
    except Exception:  # noqa: BLE001
        return False
    return bool(hello.get("isWritablePrimary") and hello.get("setName"))


async def db_ready(db: AsyncDatabase) -> bool:
    return await is_writable_primary(db)


async def wait_for_primary(db: AsyncDatabase, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not await is_writable_primary(db):
        if time.monotonic() >= deadline:
            raise TimeoutError("no writable replica-set primary")
        await asyncio.sleep(0.5)

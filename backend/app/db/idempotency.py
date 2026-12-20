"""Transactional idempotency keys: the key, its fingerprint and the result commit together."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from app.db.repos import find_active
from app.errors import ApiError

KEY_TTL = timedelta(hours=24)


def fingerprint(body: dict) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


async def transact(client, work):
    """Run `work(session)` in a majority transaction, retried on transient conflicts."""
    async with client.start_session() as session:
        return await session.with_transaction(
            work, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))


async def run_once(client, db, *, principal: str, route: str, key: str, digest: str, create) -> str:
    """Run `create(session, result_id)` once per key and return the stored result id.

    The same key with the same body returns the first result; with another body it is a 409.
    """
    query = {"principal": principal, "route": route, "key": key}

    async def work(session) -> str:
        prior = await find_active(db, "request_keys", query, session=session)
        if prior:
            if prior["fingerprint"] != digest:
                raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "This request key was used for different input.")
            return prior["resultId"]
        await db["request_keys"].delete_many(query, session=session)  # expired, TTL not yet run
        result_id, now = str(uuid.uuid4()), datetime.now(UTC)
        await db["request_keys"].insert_one(
            {"_id": str(uuid.uuid4()), **query, "fingerprint": digest, "resultId": result_id,
             "createdAt": now, "expiresAt": now + KEY_TTL}, session=session)
        await create(session, result_id)
        return result_id

    try:
        return await transact(client, work)
    except DuplicateKeyError:  # a concurrent request with this key committed first
        return await transact(client, work)

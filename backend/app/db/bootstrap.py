"""Idempotent bootstrap: wait for primary, schema, versions, seeds, transaction check.

Run: uv run python -m app.db.bootstrap
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime

from pymongo.asynchronous.database import AsyncDatabase

from app.config import Settings, get_settings
from app.db.client import get_db, make_client, wait_for_primary
from app.db.schema import ensure_schema
from app.db.seeds import seed

# Data upgrades, applied once each in order. Schema/index drift is re-applied every run.
MIGRATIONS: list[str] = ["001_initial"]


async def apply_versions(db: AsyncDatabase) -> list[str]:
    applied = {d["_id"] async for d in db["schema_versions"].find({}, {"_id": 1})}
    unknown = applied - set(MIGRATIONS)
    if unknown:
        raise RuntimeError(f"database has newer schema versions than this code: {sorted(unknown)}")
    new = []
    for mid in MIGRATIONS:
        r = await db["schema_versions"].update_one(
            {"_id": mid}, {"$setOnInsert": {"appliedAt": datetime.now(UTC)}}, upsert=True)
        if r.upserted_id:
            new.append(mid)
    return new


async def verify_transaction(client, db: AsyncDatabase) -> None:
    """Multi-document transaction must commit-or-abort atomically; leaves no residue."""
    coll = db["schema_versions"]
    async with client.start_session() as s:
        await s.start_transaction()
        await coll.insert_one({"_id": "_txn_probe"}, session=s)
        await s.abort_transaction()
    if await coll.find_one({"_id": "_txn_probe"}) is not None:
        raise RuntimeError("transaction abort left data behind")


async def run(client, db: AsyncDatabase, settings: Settings, wait_s: float = 30.0) -> dict:
    await wait_for_primary(db, wait_s)
    applied = {d["_id"] async for d in db["schema_versions"].find({}, {"_id": 1})}
    unknown = applied - set(MIGRATIONS)
    if unknown:
        raise RuntimeError("database has newer schema versions than this code")
    indexes = await ensure_schema(db)
    new_versions = await apply_versions(db)
    await verify_transaction(client, db)
    return {"indexes": indexes, "newVersions": new_versions, "seeds": await seed(db, settings)}


async def _main(settings: Settings, wait_s: float = 30.0) -> int:
    client = make_client(settings)
    try:
        result = await run(client, get_db(client, settings), settings, wait_s)
    except Exception as exc:  # noqa: BLE001  # sanitized: type only, never the URI or credentials
        print(f"bootstrap failed: {type(exc).__name__}. Needs a reachable single-node replica set (rs0).",
              file=sys.stderr)
        return 1
    finally:
        await client.close()
    print(f"bootstrap ok: db={settings.mongodb_db}; new versions={result['newVersions'] or 'none'}")
    for k, v in result["seeds"].items():
        print(f"  seed {k}: {v}")
    print(f"  collections: {', '.join(result['indexes'])}")
    return 0


def main() -> None:
    sys.exit(asyncio.run(_main(get_settings())))


if __name__ == "__main__":
    main()

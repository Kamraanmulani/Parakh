from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pymongo.errors import DuplicateKeyError, WriteError

from app.config import TEST_DB
from app.db.bootstrap import MIGRATIONS, _main, run
from app.db.client import get_db, make_client
from app.db.schema import COLLECTIONS
from app.worker.claims import claim_job, finish_job
from tests.conftest import make_test_settings


async def counts(db) -> dict[str, int]:
    return {n: await db[n].count_documents({}) for n in COLLECTIONS}


async def test_bootstrap_twice_no_duplicates(rs_settings):
    s = make_test_settings(bootstrap_reviewer_login="Reviewer@Example.com",
                           bootstrap_reviewer_password="correct horse battery")
    client = make_client(s)
    try:
        db = get_db(client, s)
        first = await run(client, db, s)
        c1 = await counts(db)
        second = await run(client, db, s)
        c2 = await counts(db)
        assert c1 == c2 and c1["roles"] == 2 and c1["recruiters"] == 1 and c1["capacity"] == 1
        assert first["newVersions"] == MIGRATIONS and second["newVersions"] == []
        assert set(second["seeds"].values()) == {"exists"}
        assert [d["_id"] async for d in db["schema_versions"].find()] == MIGRATIONS  # no txn residue
        rec = await db["recruiters"].find_one({})
        assert rec["login"] == "reviewer@example.com" and rec["passwordHash"].startswith("$argon2id$")
        assert "correct horse" not in str(rec)
        for name, (_, models) in COLLECTIONS.items():
            info = await db[name].index_information()
            for m in models:
                assert m.document["name"] in info
        # validators reject malformed documents
        with pytest.raises(WriteError):
            await db["sessions"].insert_one({"_id": "x", "tokenDigest": 5})
    finally:
        await client.close()


async def test_reviewer_not_reset_and_skipped_without_creds(rs_settings):
    client = make_client(rs_settings)
    try:
        db = get_db(client, rs_settings)
        out = await run(client, db, rs_settings)
        assert out["seeds"]["reviewer"].startswith("skipped") and await db["recruiters"].count_documents({}) == 0
        s2 = make_test_settings(bootstrap_reviewer_login="a@b.c", bootstrap_reviewer_password="pw-one")
        await run(client, db, s2)
        h1 = (await db["recruiters"].find_one({}))["passwordHash"]
        s3 = make_test_settings(bootstrap_reviewer_login="a@b.c", bootstrap_reviewer_password="pw-two")
        await run(client, db, s3)
        assert (await db["recruiters"].find_one({}))["passwordHash"] == h1
    finally:
        await client.close()


async def test_unique_failures_and_transaction_rollback(rs_settings):
    client = make_client(rs_settings)
    try:
        db = get_db(client, rs_settings)
        await run(client, db, rs_settings)
        exp = datetime.now(UTC) + timedelta(days=1)
        ok = {"tokenDigest": "d1", "audience": "candidate", "expiresAt": exp}
        await db["sessions"].insert_one({"_id": "s1", **ok})
        with pytest.raises(DuplicateKeyError):
            await db["sessions"].insert_one({"_id": "s2", **ok})
        # multi-document rollback: second write fails, first must vanish
        async with client.start_session() as sess:
            with pytest.raises(DuplicateKeyError):
                async with await sess.start_transaction():
                    await db["sessions"].insert_one({"_id": "s3", **ok, "tokenDigest": "d3"}, session=sess)
                    await db["sessions"].insert_one({"_id": "s4", **ok}, session=sess)
        assert await db["sessions"].find_one({"_id": "s3"}) is None
        # partial-unique invitationId: many unset attempts allowed, duplicates not
        base = {"workspaceId": "w", "status": "awaiting_consent", "createdAt": exp}
        await db["attempts"].insert_many([{"_id": "a1", **base}, {"_id": "a2", **base}])
        await db["attempts"].insert_one({"_id": "a3", **base, "invitationId": "i1"})
        with pytest.raises(DuplicateKeyError):
            await db["attempts"].insert_one({"_id": "a4", **base, "invitationId": "i1"})
    finally:
        await client.close()


async def test_synthetic_job_survives_worker_replacement(rs_settings):
    client = make_client(rs_settings)
    try:
        db = get_db(client, rs_settings)
        await run(client, db, rs_settings)
        now = datetime.now(UTC)
        base = {"workspaceId": "w", "status": "completed", "createdAt": now,
                "evaluation": {"state": "queued", "tries": 0, "runAfter": now - timedelta(seconds=1)}}
        await db["attempts"].insert_one({"_id": "syn", "synthetic": True, **base})
        await db["attempts"].insert_one({"_id": "real", **base})  # real jobs stay untouched
        w1 = await claim_job(db, synthetic_only=True, claim_s=1, now=now)
        assert w1["_id"] == "syn" and w1["evaluation"]["tries"] == 1
        assert await claim_job(db, synthetic_only=True, now=now) is None  # claimed, not stealable yet
        # worker 1 "dies" without finishing; after claim expiry worker 2 takes over
        w2 = await claim_job(db, synthetic_only=True, now=now + timedelta(seconds=2))
        assert w2["_id"] == "syn" and w2["evaluation"]["tries"] == 2
        assert w2["evaluation"]["claimId"] != w1["evaluation"]["claimId"]
        # the replaced worker's late result is rejected; the live claim wins once
        assert not await finish_job(db, "syn", w1["evaluation"]["claimId"])
        assert await finish_job(db, "syn", w2["evaluation"]["claimId"])
        assert not await finish_job(db, "syn", w2["evaluation"]["claimId"])
        assert (await db["attempts"].find_one({"_id": "syn"}))["evaluation"]["state"] == "done"
        assert (await db["attempts"].find_one({"_id": "real"}))["evaluation"]["state"] == "queued"
    finally:
        await client.close()


async def test_bootstrap_failure_sanitized(capsys):
    s = make_test_settings("mongodb://user:hunter2@127.0.0.1:1/?replicaSet=rs0")
    assert await _main(s, wait_s=1) == 1
    err = capsys.readouterr().err
    assert "hunter2" not in err and "bootstrap failed" in err


async def test_bootstrap_rejects_standalone():
    uri = os.environ.get("TEST_STANDALONE_URI")
    if not uri:
        pytest.skip("set TEST_STANDALONE_URI to a standalone mongod to run this")
    assert await _main(make_test_settings(uri), wait_s=2) == 1
    assert uuid and TEST_DB  # db name is the isolated test db

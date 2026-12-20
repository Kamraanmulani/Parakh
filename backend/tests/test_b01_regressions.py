from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from pymongo.errors import WriteError

from app.config import validate_test_target
from app.db.bootstrap import run
from app.db.client import get_db, make_client
from app.db.repos import find_active
from app.main import create_app
from app.worker.claims import finish_job
from tests.conftest import make_test_settings


@pytest.mark.parametrize("uri", ["mongodb://remote.example:27017", "mongodb+srv://localhost", "mongodb://127.0.0.1,remote.example", "mongodb://mongo:27017"])
def test_remote_cleanup_denied(uri):
    with pytest.raises(ValueError):
        validate_test_target(uri)


async def test_close_failure_still_closes_mongo(monkeypatch):
    mongo = AsyncMock()
    http = AsyncMock()
    http.aclose.side_effect = RuntimeError("close failure")
    monkeypatch.setattr("app.main.make_client", lambda _: mongo)
    monkeypatch.setattr("app.main.make_http_client", lambda _: http)
    app = create_app(make_test_settings())
    with pytest.raises(RuntimeError):
        async with app.router.lifespan_context(app):
            pass
    mongo.close.assert_awaited_once()
    assert app.state.draining


async def test_schema_expiry_and_forward_version(rs_settings):
    client = make_client(rs_settings)
    db = get_db(client, rs_settings)
    try:
        await run(client, db, rs_settings)
        now = datetime.now(UTC)
        base = {"_id": "invalid", "workspaceId": "w", "status": "completed", "createdAt": now}
        for extra in ({"status": "invalid"}, {"consent": "bad"}, {"snapshot": "bad"}, {"evaluation": []}):
            with pytest.raises(WriteError):
                await db.attempts.insert_one({**base, **extra})
        with pytest.raises(WriteError):
            await db.capacity.insert_one({"_id": "second", "seats": [], "spentUnits": -1})
        await db.attempts.insert_one({**base, "suppressed": True,
            "evaluation": {"state": "running", "tries": 1, "runAfter": now,
                           "claimId": "old", "claimUntil": now - timedelta(seconds=1)}})
        assert not await finish_job(db, "invalid", "old")
        await db.sessions.insert_one({"_id": "expired", "tokenDigest": "x", "audience": "candidate",
                                      "expiresAt": now - timedelta(seconds=1)})
        assert await find_active(db, "sessions", {"_id": "expired"}) is None
        before = await db.command("listCollections", filter={"name": "attempts"})
        await db.schema_versions.insert_one({"_id": "future"})
        with pytest.raises(RuntimeError):
            await run(client, db, rs_settings)
        after = await db.command("listCollections", filter={"name": "attempts"})
        assert before["cursor"]["firstBatch"] == after["cursor"]["firstBatch"]
    finally:
        await client.close()


def test_validator_message_redacted():
    from fastapi.exceptions import RequestValidationError
    from fastapi.testclient import TestClient

    app = create_app(make_test_settings())

    @app.get("/audit-bad")
    async def bad():
        raise RequestValidationError([{"type": "value_error", "loc": ("body", "value"),
                                       "msg": "secret-input", "input": "secret-input"}])

    with TestClient(app) as client:
        response = client.get("/audit-bad")
        assert response.status_code == 422
        assert "secret-input" not in response.text

"""A bootstrapped test database, the app and an HTTPS client."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from app.config import TEST_DB
from app.db.bootstrap import run
from app.db.client import get_db, make_client
from app.main import create_app
from tests.conftest import TEST_URI

LOGIN, PASSWORD = "reviewer@example.test", "seeded-test-password-1"


@pytest.fixture
def settings(rs_settings):
    s = rs_settings.model_copy(update={"mongodb_timeout_ms": 5000, "bootstrap_reviewer_login": LOGIN,
                                       "bootstrap_reviewer_password": SecretStr(PASSWORD)})

    async def boot():
        client = make_client(s)
        try:
            await run(client, get_db(client, s), s)
        finally:
            await client.close()

    asyncio.run(boot())
    return s


@pytest.fixture
def db(settings):
    client = MongoClient(TEST_URI, tz_aware=True)
    yield client[TEST_DB]
    client.close()


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    # https: the __Host- cookies are Secure and would not be sent back over http.
    with TestClient(app, base_url="https://testserver") as c:
        yield c

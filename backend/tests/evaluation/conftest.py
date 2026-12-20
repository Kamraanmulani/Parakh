"""The bootstrapped test database, plus an async handle on it."""

import pytest

from app.db.client import get_db, make_client
from tests.api.conftest import db, settings  # noqa: F401


@pytest.fixture
async def adb(settings):  # noqa: F811
    client = make_client(settings)
    yield get_db(client, settings)
    await client.close()

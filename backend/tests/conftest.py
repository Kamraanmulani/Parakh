"""Shared fixtures; isolated DB gnani_interviewer_test only, on a local replica set."""

from __future__ import annotations

import os

import pytest
from pymongo import MongoClient

from app.config import LOCAL_RS_URI, TEST_DB, Settings, validate_test_target

TEST_URI = os.environ.get("TEST_MONGODB_URI", LOCAL_RS_URI)


def make_test_settings(uri: str = TEST_URI, **kw) -> Settings:
    # _env_file=None: never inherit the developer .env (dev DB, real keys).
    validate_test_target(uri)
    return Settings(_env_file=None, app_env="test", mongodb_uri=uri, mongodb_db=TEST_DB,
                    mongodb_timeout_ms=500, **kw)


def wipe_test_db(uri: str = TEST_URI) -> None:
    validate_test_target(uri)
    if os.environ.get("ALLOW_TEST_DB_RESET") != "1":
        raise ValueError("set ALLOW_TEST_DB_RESET=1 only for a disposable local instance")
    c = MongoClient(uri, serverSelectionTimeoutMS=1500)
    try:
        c.drop_database(TEST_DB)  # the only database name this helper can ever drop
    finally:
        c.close()


@pytest.fixture(scope="session")
def replica_available() -> bool:
    validate_test_target(TEST_URI)
    c = MongoClient(TEST_URI, serverSelectionTimeoutMS=1500)
    try:
        h = c.admin.command("hello")
        return bool(h.get("isWritablePrimary") and h.get("setName"))
    except Exception:  # noqa: BLE001
        return False
    finally:
        c.close()


@pytest.fixture
def rs_settings(replica_available) -> Settings:
    if not replica_available:
        pytest.skip(f"no local replica set at TEST_MONGODB_URI (default {LOCAL_RS_URI})")
    s = make_test_settings()
    assert s.app_env == "test" and s.mongodb_db == TEST_DB
    wipe_test_db()
    return s

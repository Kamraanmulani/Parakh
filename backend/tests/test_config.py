from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import DEV_DB, LOCAL_RS_URI, TEST_DB, Settings


def S(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


LIVE = dict(provider_mode="live", gnani_api_key="k1", openai_api_key="k2", stt_model="s",  # noqa: C408
            tts_model="t", tts_voice="v", llm_model="m")
HOSTED = dict(app_env="production", public_origin="https://x.example", support_contact="a@b.c",
              mongodb_uri="mongodb+srv://u:p@cluster.example.net/", **LIVE)


def test_defaults():
    s = S()
    assert s.mongodb_db == DEV_DB and s.mongodb_uri.get_secret_value() == LOCAL_RS_URI
    assert s.provider_mode == "fixture" and s.retention_days == 7


def test_secrets_not_in_repr():
    s = S(gnani_api_key="sk-secret", mongodb_uri="mongodb://u:pw@h:1")
    assert "sk-secret" not in repr(s) and "pw@h" not in repr(s)


@pytest.mark.parametrize("kw", [
    {"mongodb_uri": "http://x"}, {"mongodb_db": "a.b"}, {"public_origin": "http://x/p"},
    {"provider_mode": "maybe"}, {"max_live_sessions": 0}, {"mongodb_min_pool": 30, "mongodb_max_pool": 5},
    {"app_env": "test"}, {"mongodb_db": TEST_DB},
    {"provider_mode": "live"},                                  # live without creds
    {**HOSTED, "provider_mode": "fixture"},                     # fake providers on hosted
    {**HOSTED, "openai_api_key": ""},                           # missing hosted credential
    {**HOSTED, "public_origin": "http://x.example"},            # not https
    {**HOSTED, "mongodb_uri": "mongodb://127.0.0.1:27017/?replicaSet=rs0"},  # local DB on hosted
    {**HOSTED, "support_contact": ""},
])
def test_invalid_rejected(kw):
    with pytest.raises(ValidationError):
        S(**kw)


def test_hosted_valid_and_live_valid():
    assert S(**HOSTED).app_env == "production"
    assert S(**LIVE).provider_mode == "live"


def test_startup_errors_never_echo_secrets():
    with pytest.raises(ValidationError) as caught:
        S(**{**HOSTED, "llm_model": "", "openai_api_key": "sk-leak", "mongodb_uri": "mongodb+srv://u:leakpw@c.net/"})
    assert "leak" not in str(caught.value) and "LLM_MODEL" in str(caught.value)

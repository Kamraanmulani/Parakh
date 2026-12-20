"""Validated settings from env (backend.md Phase 1). Secrets are SecretStr, never logged."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TEST_DB = "gnani_interviewer_test"
DEV_DB = "gnani_interviewer_dev"
LOCAL_RS_URI = "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "mongo", "host.docker.internal")


def validate_test_target(uri: str, database: str = TEST_DB) -> None:
    """Fail closed before any test helper can drop a database."""
    parsed = urlsplit(uri)
    hosts = (parsed.hostname or "").lower()
    if database != TEST_DB or parsed.scheme != "mongodb" or hosts not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("tests require the dedicated local MongoDB test database")
    if "," in parsed.netloc or parsed.query.lower().find("srv") >= 0:
        raise ValueError("tests require an explicitly local, unauthenticated MongoDB target")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False,
        hide_input_in_errors=True,  # startup errors reach host logs; never echo keys or the URI
    )

    app_env: Literal["local", "test", "production"] = "local"
    public_origin: str = "http://localhost:3000"
    provider_mode: Literal["live", "fixture"] = "fixture"

    mongodb_uri: SecretStr = SecretStr(LOCAL_RS_URI)
    mongodb_db: str = DEV_DB
    mongodb_timeout_ms: int = Field(default=2000, ge=100, le=60000)
    mongodb_max_pool: int = Field(default=20, ge=1, le=200)
    mongodb_min_pool: int = Field(default=0, ge=0, le=50)

    gnani_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    stt_model: str = ""
    tts_model: str = ""
    tts_voice: str = ""
    llm_model: str = ""
    provider_timeout_s: float = Field(default=10.0, gt=0, le=120)
    decision_timeout_s: float = Field(default=6.0, gt=0, le=30)  # then the reviewed bank speaks
    evaluation_timeout_s: float = Field(default=40.0, gt=0, le=80)  # per grader or verifier call
    provider_max_connections: int = Field(default=20, ge=1, le=200)

    max_live_sessions: int = Field(default=2, ge=1, le=1000)
    demo_daily_budget: int = Field(default=20, ge=0)
    retention_days: int = Field(default=7, ge=1, le=30)
    notice_version: str = "v1"
    support_contact: str = ""

    # One-time bootstrap secrets: used only by `app.db.bootstrap`, never at runtime.
    bootstrap_reviewer_login: str | None = None
    bootstrap_reviewer_password: SecretStr | None = None

    @field_validator("mongodb_uri")
    @classmethod
    def _uri(cls, v: SecretStr) -> SecretStr:
        if not v.get_secret_value().startswith(("mongodb://", "mongodb+srv://")):
            raise ValueError("MONGODB_URI must start with mongodb:// or mongodb+srv://")
        return v

    @field_validator("mongodb_db")
    @classmethod
    def _db(cls, v: str) -> str:
        bad = set('/\\. "$*<>:|?\0')
        if not v or len(v) > 63 or any(c in bad for c in v):
            raise ValueError("MONGODB_DB is not a valid database name")
        return v

    @field_validator("public_origin")
    @classmethod
    def _origin(cls, v: str) -> str:
        p = urlsplit(v)
        if p.scheme not in ("http", "https") or not p.netloc or p.path not in ("", "/") or p.query or p.fragment:
            raise ValueError("PUBLIC_ORIGIN must be an exact origin like http://localhost:3000")
        return f"{p.scheme}://{p.netloc}"

    @model_validator(mode="after")
    def _rules(self) -> Settings:
        if self.app_env == "test" and self.mongodb_db != TEST_DB:
            raise ValueError(f"APP_ENV=test requires MONGODB_DB={TEST_DB}")
        if self.app_env == "test":
            validate_test_target(self.mongodb_uri.get_secret_value(), self.mongodb_db)
        if self.app_env != "test" and self.mongodb_db == TEST_DB:
            raise ValueError(f"{TEST_DB} is reserved for APP_ENV=test")
        if self.mongodb_min_pool > self.mongodb_max_pool:
            raise ValueError("MONGODB_MIN_POOL must not exceed MONGODB_MAX_POOL")

        if self.provider_mode == "live" or self.app_env == "production":
            missing = [n for n in self.missing_live_config()]
            if self.app_env == "production" and self.provider_mode != "live":
                raise ValueError("hosted deployments require PROVIDER_MODE=live (no fake providers)")
            if missing:
                raise ValueError("live mode requires: " + ", ".join(missing))
        if self.app_env == "production":
            if not self.public_origin.startswith("https://"):
                raise ValueError("production requires an https PUBLIC_ORIGIN")
            if not self.support_contact:
                raise ValueError("production requires SUPPORT_CONTACT")
            uri = self.mongodb_uri.get_secret_value()
            host = urlsplit(uri).hostname or ""
            if host in _LOCAL_HOSTS:
                raise ValueError("production must use a private hosted MONGODB_URI, not a local database")
        return self

    def missing_live_config_if_live(self) -> list[str]:
        return self.missing_live_config() if self.provider_mode == "live" else []

    def missing_live_config(self) -> list[str]:
        out = []
        for name in ("gnani_api_key", "openai_api_key"):
            v = getattr(self, name)
            if v is None or not v.get_secret_value():
                out.append(name.upper())
        for name in ("stt_model", "tts_model", "tts_voice", "llm_model"):
            if not getattr(self, name):
                out.append(name.upper())
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()

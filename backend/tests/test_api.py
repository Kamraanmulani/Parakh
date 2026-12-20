from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.errors import ApiError
from app.main import create_app
from tests.conftest import make_test_settings


def test_live_needs_no_db():
    with TestClient(create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))) as c:
        r = c.get("/api/v1/health/live")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert r.headers["cache-control"] == "no-store" and r.headers["x-request-id"]


def test_ready_503_when_db_unreachable():
    with TestClient(create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))) as c:
        r = c.get("/api/v1/health/ready")
    assert r.status_code == 503 and r.json() == {"ok": False}


def test_ready_ok_then_503_on_drain(rs_settings):
    with TestClient(create_app(rs_settings)) as c:
        assert c.get("/api/v1/health/ready").json() == {"ok": True}
        c.app.state.draining = True
        r = c.get("/api/v1/health/ready")
        assert r.status_code == 503 and r.json() == {"ok": False}
        assert c.get("/api/v1/health/live").status_code == 200  # liveness unaffected by drain


def test_unknown_route_safe_error_shape():
    with TestClient(create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))) as c:
        r = c.get("/api/v1/nope", headers={"X-Request-ID": "req-12345678"})
    assert r.status_code == 404
    assert r.json() == {"code": "NOT_FOUND", "message": "Request failed.", "retryable": False,
                        "requestId": "req-12345678"}


def test_validation_and_unhandled_errors_do_not_leak():
    app = create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))
    r = APIRouter()

    @r.get("/boom")
    async def boom():
        raise RuntimeError("secret-token-123 in message")

    @r.get("/need")
    async def need(n: int):
        return n

    @r.get("/api-error")
    async def api_error():
        raise ApiError(429, "RATE_LIMITED", "Slow down.", retryable=True, retry_after=7)

    app.include_router(r)
    with TestClient(app, raise_server_exceptions=False) as c:
        b = c.get("/boom")
        assert b.status_code == 500 and "secret-token" not in b.text
        assert b.json()["code"] == "INTERNAL" and b.json()["retryable"] is True
        v = c.get("/need?n=secret-value")
        assert v.status_code == 422 and "secret-value" not in v.text
        assert v.json()["fields"][0]["path"] == "query.n"
        a = c.get("/api-error")
        assert a.status_code == 429 and a.headers["retry-after"] == "7"


def test_bad_request_id_replaced():
    with TestClient(create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))) as c:
        r = c.get("/api/v1/health/live", headers={"X-Request-ID": "bad id with spaces"})
    assert r.headers["x-request-id"] != "bad id with spaces"

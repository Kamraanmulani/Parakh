"""Liveness and readiness. No paid provider calls."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.db.client import db_ready
from app.models.contracts import Health

router = APIRouter()
_NO_STORE = {"Cache-Control": "no-store"}


@router.get("/health/live", operation_id="getLiveness", response_model=Health)
async def live() -> JSONResponse:
    return JSONResponse({"ok": True}, headers=_NO_STORE)


@router.get("/health/ready", operation_id="getReadiness", response_model=Health, responses={503: {"model": Health}})
async def ready(request: Request) -> JSONResponse:
    st = request.app.state
    ok = not st.draining and not st.settings.missing_live_config_if_live() and await db_ready(st.db)
    return JSONResponse({"ok": ok}, status_code=200 if ok else 503, headers=_NO_STORE)

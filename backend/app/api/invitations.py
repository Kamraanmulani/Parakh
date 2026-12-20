"""Recruiter invitations and the one-time exchange that creates a candidate attempt."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request, Response

from app.api.deps import client_ip
from app.api.pagination import page
from app.auth import sessions
from app.db import idempotency
from app.db.repos import find_owned
from app.domain import notice
from app.errors import ApiError
from app.models import contracts as m

LINK_TTL = timedelta(hours=24)
EXCHANGE_PER_IP, WINDOW_S = 30, 300
MAX_ALIAS = 200


def _invalid_link() -> ApiError:
    return ApiError(410, "INVITATION_INVALID", "This link is no longer available.")


def _view(doc: dict) -> dict:
    if doc.get("revokedAt"):
        status = "revoked"
    elif doc.get("redeemedAt"):
        status = "redeemed"
    else:
        status = "active" if doc["expiresAt"] > datetime.now(UTC) else "expired"
    return {"invitationId": doc["_id"], "candidateAlias": doc.get("candidateAlias"), "status": status,
            "expiresAt": doc["expiresAt"], "attemptId": doc.get("attemptId")}


async def list_invitations(request: Request, id: UUID, cursor: str | None, limit: int, **_) -> m.Page[m.Invitation]:
    db, workspace = request.app.state.db, request.state.session["workspaceId"]
    await find_owned(db, "roles", str(id), workspace)
    docs, next_cursor = await page(db["invitations"], {"roleId": str(id), "workspaceId": workspace}, cursor, limit)
    return m.Page[m.Invitation](items=[m.Invitation(**_view(d)) for d in docs], nextCursor=next_cursor)


async def create_invitation(request: Request, id: UUID, body: m.InvitationInput, idempotency_key: UUID,
                            **_) -> m.InvitationCreated:
    state, session = request.app.state, request.state.session
    workspace, role_id = session["workspaceId"], str(id)
    await find_owned(state.db, "roles", role_id, workspace)
    alias = (body.candidateAlias or "").strip() or None
    if alias and len(alias) > MAX_ALIAS:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid request.",
                       fields=[{"path": "body.candidateAlias", "message": "Use at most 200 characters."}])
    issued: dict[str, str] = {}  # result id -> secret, only for a transaction run by this request

    async def create(txn, invitation_id: str) -> None:
        now = datetime.now(UTC)
        expires = body.expiresAt or now + LINK_TTL
        if not now < expires <= now + LINK_TTL:
            raise ApiError(422, "VALIDATION_ERROR", "Invalid request.", fields=[
                {"path": "body.expiresAt", "message": "Choose a time within the next 24 hours."}])
        secret = secrets.token_urlsafe(32)
        await state.db["invitations"].insert_one(
            {"_id": invitation_id, "digest": sessions.digest(secret), "roleId": role_id, "workspaceId": workspace,
             "candidateAlias": alias, "createdAt": now, "expiresAt": expires, "redeemedAt": None,
             "revokedAt": None, "attemptId": None}, session=txn)
        issued[invitation_id] = secret

    invitation_id = await idempotency.run_once(
        state.mongo, state.db, principal=session["principalId"], route="createInvitation", key=str(idempotency_key),
        digest=idempotency.fingerprint({"roleId": role_id, **body.model_dump(mode="json")}), create=create)
    doc = await find_owned(state.db, "invitations", invitation_id, workspace)
    secret = issued.get(invitation_id)  # a replay never shows it again
    url = f"{state.settings.public_origin}/join#invite={secret}" if secret else None
    return m.InvitationCreated(**_view(doc), shareUrl=url)


async def revoke_invitation(request: Request, id: UUID, **_) -> Response:
    db, workspace = request.app.state.db, request.state.session["workspaceId"]
    result = await db["invitations"].update_one(
        {"_id": str(id), "workspaceId": workspace, "redeemedAt": None, "revokedAt": None},
        {"$set": {"revokedAt": datetime.now(UTC)}})
    if not result.modified_count:
        doc = await find_owned(db, "invitations", str(id), workspace)
        if doc.get("redeemedAt"):
            raise ApiError(409, "INVITATION_REDEEMED", "This link was already used.")
    return Response(status_code=204)


async def exchange_invitation(request: Request, response: Response, body: m.Exchange, idempotency_key: UUID,
                              **_) -> m.Exchanged:
    state, bootstrap = request.app.state, request.state.session
    state.limiter.hit(f"exchange:{client_ip(request)}", EXCHANGE_PER_IP, WINDOW_S)
    secret_digest = sessions.digest(body.secret)
    issued: dict[str, str] = {}  # attempt id -> candidate token

    async def create(txn, attempt_id: str) -> None:
        now = datetime.now(UTC)
        invitation = await state.db["invitations"].find_one_and_update(
            {"digest": secret_digest, "redeemedAt": None, "revokedAt": None,
             "$expr": {"$gt": ["$expiresAt", "$$NOW"]}},
            {"$set": {"redeemedAt": now, "attemptId": attempt_id}}, session=txn)
        if invitation is None:
            raise _invalid_link()
        await state.db["attempts"].insert_one(
            {"_id": attempt_id, "workspaceId": invitation["workspaceId"], "roleId": invitation["roleId"],
             "invitationId": invitation["_id"], "status": "awaiting_consent", "createdAt": now, "epoch": 0,
             "lastSeq": 0, "suppressed": False, "consentHistory": [],
             "purgeAt": now + timedelta(days=state.settings.retention_days)}, session=txn)
        issued[attempt_id], _doc = await sessions.create(
            state.db, "candidate", txn=txn, attemptId=attempt_id, workspaceId=invitation["workspaceId"])

    # The bootstrap receipt plus the unchanged key is the only way to recover a lost response.
    attempt_id = await idempotency.run_once(
        state.mongo, state.db, principal=bootstrap["_id"], route="exchangeInvitation", key=str(idempotency_key),
        digest=idempotency.fingerprint({"secret": secret_digest}), create=create)
    token = issued.get(attempt_id)
    if token is None:  # replay: rotate and rebind
        attempt = await state.db["attempts"].find_one({"_id": attempt_id, "suppressed": {"$ne": True}})
        if attempt is None:
            raise _invalid_link()
        await state.db["sessions"].update_many(
            {"attemptId": attempt_id, "revokedAt": None},
            {"$set": {"revokedAt": datetime.now(UTC)}, "$unset": {"ticketDigest": ""}})
        token, _doc = await sessions.create(
            state.db, "candidate", attemptId=attempt_id, workspaceId=attempt["workspaceId"])
    sessions.clear_cookie(response, "bootstrap")
    sessions.set_cookie(response, "candidate", token)
    return m.Exchanged(attemptId=uuid.UUID(attempt_id), csrfToken=sessions.csrf_for(token),
                       notice=notice.current(state.settings))

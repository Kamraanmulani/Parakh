"""Candidate snapshot, consent, voice ticket and withdrawal. Never returns rubrics or reviewer data."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request

from app.db import idempotency
from app.domain import completion, notice, retention, tickets
from app.domain.attempts import load_active
from app.errors import ApiError
from app.models import contracts as m

TICKETS_PER_ATTEMPT, WINDOW_S = 30, 300


def _own(request: Request, id: UUID) -> str:
    if str(id) != request.state.session["attemptId"]:
        raise ApiError(404, "NOT_FOUND", "Not found.")
    return str(id)


def _receipt(attempt_id: str, consent: dict) -> m.ConsentReceipt:
    return m.ConsentReceipt(attemptId=attempt_id, choice=consent["choice"], decidedAt=consent["decidedAt"],
                            noticeVersion=consent["noticeVersion"],
                            status="setup" if consent["choice"] == "accept" else "declined")


def _allowed(attempt: dict, version: str) -> list[str]:
    status, consent = attempt["status"], attempt.get("consent")
    stale = consent is not None and consent["noticeVersion"] != version
    if status == "awaiting_consent":
        return ["accept", "decline"]
    if status == "setup":
        return ["accept", "decline", "withdraw"] if stale else ["start", "withdraw"]
    if status == "live":
        return ["accept" if stale else "resume", "finish", "withdraw"]
    return ["withdraw"] if status == "completed" else []


async def get_snapshot(request: Request, id: UUID, **_) -> m.CandidateSnapshot:
    state = request.app.state
    attempt_id = _own(request, id)
    attempt = await completion.expire_if_due(
        state.mongo, state.db, await load_active(state.db, attempt_id), state.settings.retention_days)
    role = await state.db["roles"].find_one({"_id": attempt["roleId"], "workspaceId": attempt["workspaceId"]})
    hidden = bool(attempt.get("suppressed"))
    consent, prompt = attempt.get("consent"), None if hidden else attempt.get("pendingPrompt")
    return m.CandidateSnapshot(
        attemptId=attempt_id, status=attempt["status"],
        role=m.CandidateRole(**{k: role[k] for k in m.CandidateRole.model_fields}),
        notice=notice.current(state.settings),
        consent=_receipt(attempt_id, consent) if consent else None,
        serverNow=datetime.now(UTC), epoch=attempt.get("epoch", 0), lastSeq=attempt.get("lastSeq", 0),
        deadlineAt=attempt.get("deadlineAt"),
        activePrompt=m.Prompt(**{k: prompt[k] for k in m.Prompt.model_fields}) if prompt else None,
        lastCommittedTurnId=None if hidden else attempt.get("lastCommittedTurnId"),
        allowedActions=_allowed(attempt, state.settings.notice_version), endedAt=attempt.get("endedAt"))


async def record_consent(request: Request, id: UUID, body: m.ConsentInput, idempotency_key: UUID,
                         **_) -> m.ConsentReceipt:
    state = request.app.state
    attempt_id = _own(request, id)

    async def create(txn, receipt_id: str) -> None:
        attempt = await load_active(state.db, attempt_id, txn=txn)
        shown = notice.current(state.settings)
        if body.noticeVersion != shown.noticeVersion:
            raise ApiError(409, "STALE_NOTICE", "The notice changed. Read it again.")
        status, previous = attempt["status"], attempt.get("consent")
        if previous and (previous["choice"], previous["noticeVersion"]) == (body.choice, body.noticeVersion):
            return  # already recorded
        allowed = ("awaiting_consent", "setup", "live") if body.choice == "accept" else ("awaiting_consent", "setup")
        if attempt.get("suppressed") or status not in allowed:
            raise ApiError(409, "CONSENT_CLOSED", "Consent can no longer be changed. You can still withdraw.")
        now = datetime.now(UTC)
        record = {"receiptId": receipt_id, "noticeVersion": body.noticeVersion, "choice": body.choice,
                  "decidedAt": now, "retainAudio": False, "digest": notice.digest(shown)}
        changes = {"consent": record}
        if body.choice == "decline":
            changes |= {"status": "declined", "endedAt": now}
        elif status == "awaiting_consent":
            changes["status"] = "setup"
        await state.db["attempts"].update_one(
            {"_id": attempt_id},
            {"$set": changes, "$push": {"consentHistory": {"$each": [record], "$slice": -32}}}, session=txn)
        if body.choice == "decline":
            await state.db["sessions"].update_many(
                {"attemptId": attempt_id}, {"$unset": {"ticketDigest": ""}}, session=txn)

    receipt_id = await idempotency.run_once(
        state.mongo, state.db, principal=attempt_id, route="recordConsent", key=str(idempotency_key),
        digest=idempotency.fingerprint(body.model_dump(mode="json")), create=create)
    attempt = await load_active(state.db, attempt_id)
    record = next((c for c in attempt["consentHistory"] if c["receiptId"] == receipt_id), attempt["consent"])
    return _receipt(attempt_id, record)


async def issue_ticket(request: Request, id: UUID, body: m.TicketInput, **_) -> m.Ticket:
    state = request.app.state
    attempt_id = _own(request, id)
    state.limiter.hit(f"ticket:{attempt_id}", TICKETS_PER_ATTEMPT, WINDOW_S)
    attempt = await completion.expire_if_due(
        state.mongo, state.db, await load_active(state.db, attempt_id), state.settings.retention_days)
    ticket, expires, epoch = await tickets.issue(
        state.mongo, state.db, state.settings, request.state.session,
        client_id=str(body.clientId), last_epoch=body.lastEpoch, takeover=body.takeover)
    if attempt.get("startedAt"):  # asking again after the start is a reconnect attempt
        await state.db["attempts"].update_one(
            {"_id": attempt_id}, {"$push": {"reconnectAt": {"$each": [datetime.now(UTC)], "$slice": -100}}})
    return m.Ticket(ticket=ticket, expiresAt=expires, expectedEpoch=epoch)


async def finish(request: Request, id: UUID, body: m.Finish, idempotency_key: UUID, **_) -> m.Completed:
    state = request.app.state
    attempt_id = _own(request, id)
    await load_active(state.db, attempt_id)
    await state.voice.flush(attempt_id, body.epoch)  # save speech already recognized

    async def create(txn, _result_id: str) -> None:
        await completion.apply(state.db, attempt_id, txn=txn, reason="finished", epoch=body.epoch,
                               retention_days=state.settings.retention_days)

    await idempotency.run_once(
        state.mongo, state.db, principal=attempt_id, route="finishAttempt", key=str(idempotency_key),
        digest=idempotency.fingerprint(body.model_dump(mode="json")), create=create)
    attempt = await load_active(state.db, attempt_id)
    if attempt.get("suppressed") or attempt["status"] != "completed":
        raise ApiError(409, "ATTEMPT_CLOSED", "This interview is closed.")
    state.voice.completed(attempt_id, attempt["endedAt"], attempt["snapshot"]["finalSeq"])
    return m.Completed(attemptId=attempt_id, status="completed", endedAt=attempt["endedAt"])


async def withdraw(request: Request, id: UUID, idempotency_key: UUID, **_) -> m.Withdrawn:
    state = request.app.state
    attempt_id = _own(request, id)

    async def create(txn, _result_id: str) -> None:
        await load_active(state.db, attempt_id, txn=txn)
        await retention.withdraw(state.db, attempt_id, txn=txn)

    await idempotency.run_once(
        state.mongo, state.db, principal=attempt_id, route="withdrawAttempt", key=str(idempotency_key),
        digest=idempotency.fingerprint({}), create=create)
    state.voice.revoke(attempt_id)  # stop live media now, not at the next heartbeat
    return m.Withdrawn(attemptId=attempt_id, status="withdrawn")

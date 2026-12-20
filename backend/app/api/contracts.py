"""The HTTP route table. Implemented operations get a guarded handler; the rest are
placeholders mounted only in local development and export apps."""
import inspect
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Path, Query, Request, Response

from app.api.deps import guard
from app.errors import ApiError
from app.models import contracts as m

# Method, path, operation ID, audience, request, success response, status.
ROUTES = [
    ("GET", "/session", "getSession", "public", None, m.Session, 200),
    ("POST", "/login", "login", "bootstrap", m.Login, m.Session, 200),
    ("POST", "/logout", "logout", "authenticated", m.Logout, None, 204),
    ("GET", "/roles", "listRoles", "recruiter", None, m.Page[m.RoleSummary], 200),
    ("GET", "/roles/{id}", "getRole", "recruiter", None, m.RoleDetail, 200),
    ("POST", "/roles", "publishRole", "recruiter", m.RoleInput, m.RoleCreated, 201),
    ("GET", "/roles/{id}/invitations", "listInvitations", "recruiter", None, m.Page[m.Invitation], 200),
    ("POST", "/roles/{id}/invitations", "createInvitation", "recruiter", m.InvitationInput, m.InvitationCreated, 201),
    ("POST", "/invitations/{id}/revoke", "revokeInvitation", "recruiter", m.Empty, None, 204),
    ("POST", "/invitations/exchange", "exchangeInvitation", "bootstrap", m.Exchange, m.Exchanged, 200),
    ("GET", "/attempts/{id}", "getCandidateSnapshot", "candidate", None, m.CandidateSnapshot, 200),
    ("POST", "/attempts/{id}/consent", "recordConsent", "candidate", m.ConsentInput, m.ConsentReceipt, 200),
    ("POST", "/attempts/{id}/voice-ticket", "issueVoiceTicket", "candidate", m.TicketInput, m.Ticket, 200),
    ("POST", "/attempts/{id}/finish", "finishAttempt", "candidate", m.Finish, m.Completed, 202),
    ("POST", "/attempts/{id}/withdraw", "withdrawAttempt", "candidate", m.Empty, m.Withdrawn, 202),
    ("GET", "/attempts", "listAttempts", "recruiter", None, m.Page[m.AttemptSummary], 200),
    ("GET", "/attempts/{id}/report", "getReport", "recruiter", None, m.Report, 200),
    ("GET", "/attempts/{id}/turns", "listTurns", "recruiter", None, m.Page[m.Turn], 200),
    ("POST", "/reports/{id}/decisions", "recordDecision", "recruiter", m.DecisionInput, m.Decision, 201),
    ("GET", "/analytics", "getAnalytics", "recruiter", None, m.Analytics, 200),
    ("GET", "/attempts/{id}/timings", "getTimings", "recruiter", None, m.Timings, 200),
]
IDEMPOTENT = {"publishRole", "createInvitation", "exchangeInvitation", "recordConsent", "finishAttempt", "withdrawAttempt", "recordDecision"}


def router(handlers=None, *, placeholders=True):
    handlers = handlers or {}
    result = APIRouter()
    for method, path, operation, audience, request_model, response_model, status in ROUTES:
        handler = handlers.get(operation)
        if handler is None and not placeholders:
            continue

        async def endpoint(handler=handler, **kwargs):
            if handler is None:
                raise ApiError(503, "NOT_IMPLEMENTED", "This operation is not available yet.", retryable=False)
            return await handler(**kwargs)

        parameters = []

        def parameter(name, annotation, default, parameters=parameters):
            parameters.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY,
                                                annotation=annotation, default=default))

        if "{id}" in path:
            parameter("id", UUID, Path(...))
        if request_model:
            parameter("body", request_model, Body(...))
        if method == "POST":
            parameter("csrf", str, Header(..., alias="X-CSRF-Token"))
            # Browsers set Origin themselves; in the schema it would become a required client argument.
            parameter("origin", str, Header(..., alias="Origin", include_in_schema=False))
        if operation in IDEMPOTENT:
            parameter("idempotency_key", UUID, Header(..., alias="Idempotency-Key"))
        if operation == "getSession":
            parameter("audience", m.Audience, Query(...))
        if operation.startswith("list"):
            parameter("cursor", str | None, Query(None))
            parameter("limit", int, Query(20, ge=1, le=100))
        if operation == "listAttempts":
            parameter("roleId", UUID | None, Query(None))
            parameter("status", m.Status | None, Query(None))
        if operation == "listTurns":
            parameter("snapshotId", UUID, Query(...))
            parameter("aroundTurnId", UUID | None, Query(None))
        if operation == "getAnalytics":
            parameter("from_", m.Date | None, Query(None, alias="from", description="Default 24 hours; maximum interval seven days."))
            parameter("to", m.Date | None, Query(None))
        if handler:
            parameter("request", Request, inspect.Parameter.empty)
            if operation in {"getSession", "login", "exchangeInvitation"}:
                parameter("response", Response, inspect.Parameter.empty)
        endpoint.__signature__ = inspect.Signature(parameters)
        errors = {code: {"model": m.Error, "description": "Structured service error"}
                  for code in (401, 403, 404, 409, 410, 422, 429, 500, 503)}
        for code in (429, 503):
            errors[code]["headers"] = {"Retry-After": {"schema": {"type": "integer", "minimum": 0}}}
        result.add_api_route(path, endpoint, methods=[method], operation_id=operation,
                            response_model=response_model, status_code=status, responses=errors,
                            openapi_extra={"x-audience": audience, "x-implemented": handler is not None},
                            dependencies=[Depends(guard(audience))] if handler else None,
                            description=None if handler else
                            "Contract placeholder; local development only. Returns 503 until implemented.")
    return result

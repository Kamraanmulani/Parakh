"""Session inspection, recruiter login and logout."""

from __future__ import annotations

import hashlib

from fastapi import Request, Response

from app.api.deps import client_ip, session_expired
from app.auth import passwords, sessions
from app.errors import ApiError
from app.models import contracts as m

WINDOW_S = 300
BOOTSTRAP_PER_IP, LOGIN_PER_IP, LOGIN_PER_ACCOUNT = 60, 20, 10


def _view(audience: str, session: dict, token: str) -> m.Session:
    return m.Session(audience=audience, authenticated=audience != "bootstrap",
                     csrfToken=sessions.csrf_for(token), attemptId=session.get("attemptId"),
                     expiresAt=session["expiresAt"])


async def get_session(request: Request, response: Response, audience: str, **_) -> m.Session:
    db = request.app.state.db
    found = await sessions.load(db, request, audience)
    if found:
        return _view(audience, *found)
    if audience != "bootstrap":
        return m.Session(audience=audience, authenticated=False, csrfToken=None, attemptId=None, expiresAt=None)
    request.app.state.limiter.hit(f"bootstrap:{client_ip(request)}", BOOTSTRAP_PER_IP, WINDOW_S)
    token, session = await sessions.create(db, "bootstrap")
    sessions.set_cookie(response, "bootstrap", token)
    return _view("bootstrap", session, token)


async def login(request: Request, response: Response, body: m.Login, **_) -> m.Session:
    db, limiter = request.app.state.db, request.app.state.limiter
    name = body.login.strip().lower()
    account = "login:account:" + hashlib.sha256(name.encode()).hexdigest()
    limiter.hit(f"login:ip:{client_ip(request)}", LOGIN_PER_IP, WINDOW_S)
    limiter.hit(account, LOGIN_PER_ACCOUNT, WINDOW_S)
    reviewer = await db["recruiters"].find_one({"login": name, "active": True})
    if not await passwords.verify(reviewer and reviewer["passwordHash"], body.password):
        raise ApiError(401, "INVALID_CREDENTIALS", "Check the sign-in details and try again.")
    if not await sessions.revoke(db, request.state.session["_id"]):  # one login per bootstrap token
        raise session_expired()
    previous = await sessions.load(db, request, "recruiter")
    if previous:
        await sessions.revoke(db, previous[0]["_id"])
    limiter.reset(account)
    token, session = await sessions.create(
        db, "recruiter", principalId=reviewer["_id"], workspaceId=reviewer["workspaceId"])
    sessions.clear_cookie(response, "bootstrap")
    sessions.set_cookie(response, "recruiter", token)
    return _view("recruiter", session, token)


async def logout(request: Request, body: m.Logout, **_) -> Response:
    session = getattr(request.state, "session", None)
    if session is None:
        raise session_expired()
    await sessions.revoke(request.app.state.db, session["_id"])
    response = Response(status_code=204)
    sessions.clear_cookie(response, body.audience)
    return response

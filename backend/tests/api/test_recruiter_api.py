"""Sessions, CSRF, role publication, pagination and workspace isolation on a real replica set."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from app.api.middleware import MAX_BODY_BYTES
from app.auth.ratelimit import RateLimiter
from app.contract_fixtures import role_input
from app.db.seeds import WORKSPACE_ID
from app.errors import ApiError
from app.main import create_app
from app.models import contracts as m
from tests.api.conftest import LOGIN, PASSWORD

ORIGIN = "http://localhost:3000"
OTHER_LOGIN, OTHER_PASSWORD = "other@example.test", "other-test-password-2"
API = "/api/v1"


def headers(csrf: str, key: str | None = None, origin: str = ORIGIN) -> dict:
    out = {"Origin": origin, "X-CSRF-Token": csrf}
    if key:
        out["Idempotency-Key"] = key
    return out


def bootstrap(client) -> str:
    return client.get(f"{API}/session", params={"audience": "bootstrap"}).json()["csrfToken"]


def sign_in(client, login=LOGIN, password=PASSWORD) -> str:
    r = client.post(f"{API}/login", json={"login": login, "password": password}, headers=headers(bootstrap(client)))
    assert r.status_code == 200, r.text
    return r.json()["csrfToken"]


def publish(client, csrf, body=role_input, key=None):
    return client.post(f"{API}/roles", json=body, headers=headers(csrf, key or str(uuid.uuid4())))


def second_workspace(db) -> None:
    db.recruiters.insert_one({"_id": str(uuid.uuid4()), "login": OTHER_LOGIN, "workspaceId": str(uuid.uuid4()),
                              "passwordHash": PasswordHasher().hash(OTHER_PASSWORD), "active": True})


def test_bootstrap_session_and_cookie_attributes(client, db):
    r = client.get(f"{API}/session", params={"audience": "bootstrap"})
    body = r.json()
    assert r.status_code == 200 and body["authenticated"] is False and body["csrfToken"]
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("__host-join=")
    for part in ("httponly", "secure", "samesite=lax", "path=/"):
        assert part in cookie
    assert "domain=" not in cookie
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    # Same session and token on a repeat; nothing secret is stored in clear.
    again = client.get(f"{API}/session", params={"audience": "bootstrap"})
    assert again.json()["csrfToken"] == body["csrfToken"] and "set-cookie" not in again.headers
    assert db.sessions.count_documents({}) == 1
    stored = str(db.sessions.find_one())
    assert client.cookies["__Host-join"] not in stored and body["csrfToken"] not in stored
    for audience in ("recruiter", "candidate"):
        unknown = client.get(f"{API}/session", params={"audience": audience}).json()
        assert unknown == {"audience": audience, "authenticated": False, "csrfToken": None,
                           "attemptId": None, "expiresAt": None}


def test_login_rotates_tokens_and_logout_revokes(client, db):
    boot_csrf = bootstrap(client)
    join = client.cookies["__Host-join"]
    r = client.post(f"{API}/login", json={"login": f"  {LOGIN.upper()} ", "password": PASSWORD},
                    headers=headers(boot_csrf))
    assert r.status_code == 200 and r.json()["authenticated"] is True
    csrf = r.json()["csrfToken"]
    assert csrf != boot_csrf and "__Host-join" not in client.cookies
    token = client.cookies["__Host-recruiter"]
    assert client.get(f"{API}/session", params={"audience": "recruiter"}).json()["csrfToken"] == csrf

    # The consumed bootstrap token cannot log in again.
    client.cookies.set("__Host-join", join)
    replay = client.post(f"{API}/login", json={"login": LOGIN, "password": PASSWORD}, headers=headers(boot_csrf))
    assert replay.status_code == 401 and replay.json()["code"] == "SESSION_EXPIRED"

    # Signing in again replaces the recruiter session.
    sign_in(client)
    new_token = client.cookies["__Host-recruiter"]
    assert new_token != token
    client.cookies.clear()
    client.cookies.set("__Host-recruiter", token)
    assert client.get(f"{API}/roles").status_code == 401

    client.cookies.clear()
    csrf = sign_in(client)
    token = client.cookies["__Host-recruiter"]
    out = client.post(f"{API}/logout", json={"audience": "recruiter"}, headers=headers(csrf))
    assert out.status_code == 204 and "max-age=0" in out.headers["set-cookie"].lower()
    client.cookies.set("__Host-recruiter", token)
    assert client.get(f"{API}/roles").status_code == 401


def test_csrf_and_exact_origin(client):
    boot = bootstrap(client)
    creds = {"login": LOGIN, "password": PASSWORD}
    for bad in (headers("wrong"), headers(boot, origin="http://localhost:3001"),
                headers(boot, origin=ORIGIN + ".evil.test"), {"X-CSRF-Token": boot}, {"Origin": ORIGIN}):
        r = client.post(f"{API}/login", json=creds, headers=bad)
        assert r.status_code == 403 and r.json()["code"] == "CSRF_FAILED", bad
    csrf = sign_in(client)
    for bad in (headers(boot), {"Origin": ORIGIN, "X-CSRF-Token": "é".encode()}, {"Origin": ORIGIN}):
        assert client.post(f"{API}/roles", json=role_input, headers=bad).status_code == 403
    assert client.post(f"{API}/logout", json={"audience": "recruiter"}, headers=headers("x")).status_code == 403
    assert client.get(f"{API}/roles").status_code == 200
    assert publish(client, csrf).status_code == 201


def test_auth_is_checked_before_input_and_audiences_do_not_cross(client, db):
    r = client.post(f"{API}/roles", json={"nonsense": True}, headers={"Origin": ORIGIN})
    assert r.status_code == 401 and r.json()["code"] == "SESSION_EXPIRED"
    for path in ("/roles", f"/roles/{uuid.uuid4()}", "/attempts"):
        assert client.get(API + path).status_code == 401
    bootstrap(client)  # a bootstrap token presented as a recruiter cookie is not accepted
    client.cookies.set("__Host-recruiter", client.cookies["__Host-join"])
    assert client.get(f"{API}/roles").status_code == 401


def test_expired_and_deactivated_sessions(client, db):
    csrf = sign_in(client)
    db.sessions.update_many({}, {"$set": {"expiresAt": datetime.now(UTC) - timedelta(seconds=1)}})
    r = client.get(f"{API}/roles")
    assert r.status_code == 401 and r.json()["code"] == "SESSION_EXPIRED"
    assert publish(client, csrf).status_code == 401
    assert client.get(f"{API}/session", params={"audience": "recruiter"}).json()["authenticated"] is False
    client.cookies.clear()
    sign_in(client)
    db.recruiters.update_many({}, {"$set": {"active": False}})
    assert client.get(f"{API}/roles").status_code == 401


def test_bad_credentials_are_uniform_rate_limited_and_not_echoed(client):
    boot = bootstrap(client)
    seen = []
    for login in (LOGIN, "nobody@example.test"):
        r = client.post(f"{API}/login", json={"login": login, "password": "wrong-secret-zz"}, headers=headers(boot))
        assert r.status_code == 401 and "wrong-secret-zz" not in r.text
        seen.append({k: v for k, v in r.json().items() if k != "requestId"})
    assert seen[0] == seen[1]
    for _ in range(9):
        client.post(f"{API}/login", json={"login": LOGIN, "password": "nope"}, headers=headers(boot))
    r = client.post(f"{API}/login", json={"login": LOGIN, "password": PASSWORD}, headers=headers(boot))
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0 and r.json()["retryable"] is True


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    limiter.hit("k", 1, 10)
    with pytest.raises(ApiError):
        limiter.hit("k", 1, 10)
    now[0] = 10.1
    limiter.hit("k", 1, 10)


def test_redaction_and_body_bound(client):
    csrf = sign_in(client)
    r = publish(client, csrf, {**role_input, "secret-field-name": "secret-value"})
    assert r.status_code == 422 and "secret" not in r.text
    r = client.post(f"{API}/roles", content=b"x" * (MAX_BODY_BYTES + 1), headers=headers(csrf, str(uuid.uuid4())))
    assert r.status_code == 413 and r.headers["cache-control"] == "no-store"
    chunked = client.post(f"{API}/roles", content=iter([b"x" * MAX_BODY_BYTES, b"x"]),
                          headers=headers(csrf, str(uuid.uuid4())))
    assert chunked.status_code == 413


def test_publish_detail_and_copy(client, db):
    csrf = sign_in(client)
    r = publish(client, csrf)
    assert r.status_code == 201, r.text
    created = m.RoleCreated.model_validate(r.json())
    assert [len(c.questionIds) for c in created.criteria] == [2, 1, 1]

    detail = client.get(f"{API}/roles/{created.roleId}").json()
    m.RoleDetail.model_validate(detail)
    assert [c["criterionId"] for c in detail["criteria"]] == [str(c.criterionId) for c in created.criteria]
    body = {k: v for k, v in detail.items() if k != "roleId"}
    body["criteria"] = [{k: v for k, v in c.items() if k not in ("criterionId", "questionIds")}
                        for c in body["criteria"]]
    assert body == role_input

    # Editing publishes a new snapshot and leaves the prior one untouched.
    before = db.roles.find_one({"_id": str(created.roleId)})
    copy = publish(client, csrf, {**body, "title": "Edited copy"}).json()
    assert copy["roleId"] != str(created.roleId)
    assert db.roles.find_one({"_id": str(created.roleId)}) == before

    # Both seeded presets are readable and republishable as they are.
    titles = {i["title"]: i for i in client.get(f"{API}/roles").json()["items"]}
    for title, weights in (("Cache correctness (2 min demo)", [10000]),
                           ("Full-stack engineer (20 min)", [4000, 3500, 2500])):
        seeded = client.get(f"{API}/roles/{titles[title]['roleId']}").json()
        assert [c["weightBp"] for c in seeded["criteria"]] == weights
        again = {k: v for k, v in seeded.items() if k != "roleId"}
        again["criteria"] = [{k: v for k, v in c.items() if k not in ("criterionId", "questionIds")}
                             for c in again["criteria"]]
        assert publish(client, csrf, again).status_code == 201


def _with(**changes):
    return {**role_input, **changes}


def _criterion(index=0, **changes):
    criteria = [dict(c) for c in role_input["criteria"]]
    criteria[index].update(changes)
    return _with(criteria=criteria)


PROBE = {"gapCode": "STALE_READ_WINDOW", "text": "What changes?"}


@pytest.mark.parametrize("body", [
    _criterion(weightBp=3999),
    _criterion(anchors=["a", "b", "c"]),
    _criterion(anchors=["a", "b", "c", " "]),
    _criterion(coreQuestion="   "),
    _criterion(probeLimit=3),
    _criterion(probes=[PROBE, PROBE]),
    _criterion(probes=[{"gapCode": "not a code", "text": "t"}]),
    _criterion(probes=[{"gapCode": "STALE_READ\n", "text": "t"}]),
    _with(locale="fr-FR"),
    _with(criteria=[]),
    _with(budgetS=119),
    _with(budgetS=309),  # 20 + 20 + 3 * 90 = 310
    _with(budgetS=1201),
    _with(budgetS=120, criteria=[{**role_input["criteria"][0], "weightBp": 10000, "probeLimit": 2}]),
], ids=["weights", "anchors", "blank-anchor", "blank-core", "probe-limit", "dup-gap", "bad-gap", "newline-gap",
        "locale", "empty", "budget-low", "reserve", "budget-high", "demo-probes"])
def test_invalid_rubric_is_rejected_and_nothing_is_saved(client, db, body):
    csrf = sign_in(client)
    before = db.roles.count_documents({})
    r = publish(client, csrf, body)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR" and r.json()["fields"]
    assert db.roles.count_documents({}) == before and db.request_keys.count_documents({}) == 0


def test_time_reserve_boundaries(client):
    csrf = sign_in(client)
    assert publish(client, csrf, _with(budgetS=310)).status_code == 201
    one = {**role_input["criteria"][0], "weightBp": 10000}
    assert publish(client, csrf, _with(budgetS=120, criteria=[one])).status_code == 201


def test_idempotent_publication(client, db):
    csrf = sign_in(client)
    before = db.roles.count_documents({})
    key = str(uuid.uuid4())
    first, repeat = publish(client, csrf, key=key), publish(client, csrf, key=key)
    assert first.status_code == repeat.status_code == 201 and first.json() == repeat.json()
    conflict = publish(client, csrf, _with(title="Different"), key=key)
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert db.roles.count_documents({}) == before + 1
    # A new key is a new publication even with identical input.
    assert publish(client, csrf).json()["roleId"] != first.json()["roleId"]
    # An expired key that TTL has not removed yet no longer replays.
    db.request_keys.update_many({"key": key}, {"$set": {"expiresAt": datetime.now(UTC) - timedelta(seconds=1)}})
    assert publish(client, csrf, key=key).json()["roleId"] != first.json()["roleId"]
    for bad in (headers(csrf), headers(csrf, "not-a-uuid")):
        assert client.post(f"{API}/roles", json=role_input, headers=bad).status_code == 422


def test_concurrent_publication_with_one_key_saves_once(client, db):
    from concurrent.futures import ThreadPoolExecutor

    csrf = sign_in(client)
    before = db.roles.count_documents({})
    key = str(uuid.uuid4())
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: publish(client, csrf, key=key), range(6)))
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["roleId"] for r in results}) == 1
    assert db.roles.count_documents({}) == before + 1 and db.request_keys.count_documents({}) == 1


def test_role_pagination(client):
    csrf = sign_in(client)
    for _ in range(3):
        publish(client, csrf)
    every = client.get(f"{API}/roles", params={"limit": 100}).json()
    assert len(every["items"]) == 5 and every["nextCursor"] is None
    seen, cursor = [], None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = client.get(f"{API}/roles", params=params).json()
        seen += page["items"]
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert seen == every["items"]  # includes the two seeds, which share one createdAt
    assert [i["createdAt"] for i in seen] == sorted((i["createdAt"] for i in seen), reverse=True)
    for params in ({"cursor": "garbage"}, {"cursor": ""}, {"cursor": "WzFlOTk5LCJ4Il0="},
                   {"limit": 0}, {"limit": 101}):
        assert client.get(f"{API}/roles", params=params).status_code == 422, params


def seed_attempts(db, role_id: str) -> list[str]:
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    ids = [str(uuid.uuid4()) for _ in range(5)]
    statuses = ["completed", "completed", "completed", "live", "withdrawn"]
    for i, (attempt_id, status) in enumerate(zip(ids, statuses, strict=True)):
        invitation = str(uuid.uuid4())
        db.invitations.insert_one({"_id": invitation, "digest": invitation, "roleId": role_id,
                                   "expiresAt": now, "candidateAlias": f"Candidate {i}"})
        doc = {"_id": attempt_id, "workspaceId": WORKSPACE_ID, "roleId": role_id, "invitationId": invitation,
               "status": status, "createdAt": now + timedelta(minutes=i)}
        if status == "completed":
            doc["snapshot"] = {"snapshotId": f"snap-{i}", "roleId": role_id, "finalSeq": 1, "turnIds": [],
                               "digest": "d"}
            doc["evaluation"] = {"state": "failed" if i == 2 else "queued", "tries": 0, "runAfter": now}
        if status == "withdrawn":
            doc["suppressed"] = True
        db.attempts.insert_one(doc)
    report = str(uuid.uuid4())
    db.reports.insert_one({"_id": report, "snapshotId": "snap-0", "configHash": "c", "overall": 70.0})
    for revision, outcome in ((1, "reject"), (2, "advance")):
        db.decisions.insert_one({"_id": str(uuid.uuid4()), "reportId": report, "revision": revision,
                                 "outcome": outcome})
    db.attempts.insert_one({"_id": str(uuid.uuid4()), "workspaceId": WORKSPACE_ID, "roleId": role_id,
                            "status": "completed", "createdAt": now, "purgeAt": now - timedelta(days=400)})
    return ids


def test_attempt_list_filters_projection_and_pagination(client, db):
    csrf = sign_in(client)
    role_id = publish(client, csrf).json()["roleId"]
    other_role = publish(client, csrf).json()["roleId"]
    ids = seed_attempts(db, role_id)
    r = client.get(f"{API}/attempts")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["attemptId"] for i in items] == ids[::-1]  # newest first, purge-due row hidden
    by_id = {i["attemptId"]: i for i in items}
    assert (by_id[ids[0]]["reportStatus"], by_id[ids[0]]["decision"]) == ("ready", "advance")
    assert by_id[ids[1]]["reportStatus"] == "pending" and by_id[ids[2]]["reportStatus"] == "failed"
    assert by_id[ids[3]]["reportStatus"] is None and by_id[ids[3]]["candidateAlias"] == "Candidate 3"
    assert by_id[ids[4]]["candidateAlias"] is None and by_id[ids[4]]["status"] == "withdrawn"

    first = client.get(f"{API}/attempts", params={"status": "completed", "limit": 2}).json()
    second = client.get(f"{API}/attempts", params={"status": "completed", "limit": 2,
                                                   "cursor": first["nextCursor"]}).json()
    assert [i["attemptId"] for i in first["items"] + second["items"]] == ids[2::-1]
    assert second["nextCursor"] is None
    assert len(client.get(f"{API}/attempts", params={"roleId": role_id}).json()["items"]) == 5
    assert client.get(f"{API}/attempts", params={"roleId": other_role}).json()["items"] == []
    assert client.get(f"{API}/attempts", params={"status": "bogus"}).status_code == 422


def test_cross_workspace_denial(client, db):
    csrf = sign_in(client)
    mine = publish(client, csrf, key=(key := str(uuid.uuid4()))).json()["roleId"]
    seed_attempts(db, mine)
    second_workspace(db)
    client.cookies.clear()
    other = sign_in(client, OTHER_LOGIN, OTHER_PASSWORD)
    assert client.get(f"{API}/roles").json()["items"] == []
    assert client.get(f"{API}/attempts").json()["items"] == []
    foreign = client.get(f"{API}/roles/{mine}")
    missing = client.get(f"{API}/roles/{uuid.uuid4()}")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["message"] == missing.json()["message"]
    assert client.get(f"{API}/attempts", params={"roleId": mine}).status_code == 404
    # The same idempotency key in another workspace is independent.
    assert publish(client, other, key=key).json()["roleId"] != mine


def test_database_loss_is_a_safe_503():
    from tests.conftest import make_test_settings

    app = create_app(make_test_settings("mongodb://127.0.0.1:1/?replicaSet=rs0"))
    with TestClient(app, base_url="https://testserver") as c:
        r = c.get(f"{API}/session", params={"audience": "bootstrap"})
    assert r.status_code == 503 and r.json()["code"] == "UNAVAILABLE" and r.headers["retry-after"] == "5"
    assert r.headers["cache-control"] == "no-store" and "127.0.0.1" not in r.text

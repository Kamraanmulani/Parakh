"""Invitations, exchange, consent, voice tickets, withdrawal and purge on a real replica set."""

from __future__ import annotations

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.db.client import get_db, make_client
from app.domain import retention, tickets
from app.errors import ApiError
from app.models import contracts as m
from tests.api.test_recruiter_api import (
    API,
    OTHER_LOGIN,
    OTHER_PASSWORD,
    bootstrap,
    headers,
    publish,
    second_workspace,
    sign_in,
)


def past(seconds: int = 1) -> datetime:
    return datetime.now(UTC) - timedelta(seconds=seconds)


def browser(client) -> TestClient:
    """A separate cookie jar on the running app and its event loop."""
    other = TestClient(client.app, base_url="https://testserver")
    other.portal = client.portal
    return other


class Recruiter:
    def __init__(self, client):
        self.client, self.csrf = client, sign_in(client)
        self.role_id = publish(client, self.csrf).json()["roleId"]

    def create(self, body=None, key=None, role_id=None):
        return self.client.post(f"{API}/roles/{role_id or self.role_id}/invitations", json=body or {},
                                headers=headers(self.csrf, key or str(uuid.uuid4())))

    def secret(self, **body) -> str:
        r = self.create(body)
        assert r.status_code == 201, r.text
        return r.json()["shareUrl"].split("#invite=")[1]

    def revoke(self, invitation_id):
        return self.client.post(f"{API}/invitations/{invitation_id}/revoke", json={}, headers=headers(self.csrf))


def exchange(c, secret, csrf=None, key=None):
    return c.post(f"{API}/invitations/exchange", json={"secret": secret},
                  headers=headers(csrf or bootstrap(c), key or str(uuid.uuid4())))


class Candidate:
    def __init__(self, client, secret):
        self.http = browser(client)
        r = exchange(self.http, secret)
        assert r.status_code == 200, r.text
        self.attempt, self.csrf = r.json()["attemptId"], r.json()["csrfToken"]
        self.url = f"{API}/attempts/{self.attempt}"

    def snapshot(self):
        return self.http.get(self.url)

    def post(self, action, body, key=None):
        return self.http.post(f"{self.url}/{action}", json=body, headers=headers(self.csrf, key or str(uuid.uuid4())))

    def consent(self, choice="accept", version="v1", key=None):
        return self.post("consent", {"noticeVersion": version, "choice": choice, "retainAudio": False}, key)

    def ticket(self, client_id, epoch=0, takeover=False, ready=True):
        return self.post("voice-ticket", {"deviceReady": ready, "lastEpoch": epoch, "clientId": client_id,
                                          "takeover": takeover})

    def withdraw(self, key=None):
        return self.post("withdraw", {}, key)


def test_invitation_create_list_revoke_and_replay(client, db):
    recruiter = Recruiter(client)
    key = str(uuid.uuid4())
    first = recruiter.create({"candidateAlias": "  Candidate A "}, key)
    assert first.status_code == 201, first.text
    body = first.json()
    secret = body["shareUrl"].removeprefix("http://localhost:3000/join#invite=")
    assert len(secret) >= 40 and body["candidateAlias"] == "Candidate A" and body["status"] == "active"
    left = datetime.fromisoformat(body["expiresAt"]) - datetime.now(UTC)
    assert timedelta(hours=23, minutes=59) < left <= timedelta(hours=24)
    stored = db.invitations.find_one()
    assert secret not in str(stored) and len(stored["digest"]) == 64

    again = recruiter.create({"candidateAlias": "  Candidate A "}, key).json()
    assert again["invitationId"] == body["invitationId"] and again["shareUrl"] is None
    assert recruiter.create({"candidateAlias": "B"}, key).status_code == 409
    assert db.invitations.count_documents({}) == 1
    for bad in (past().isoformat(), (datetime.now(UTC) + timedelta(hours=25)).isoformat()):
        assert recruiter.create({"expiresAt": bad}).status_code == 422
    assert recruiter.create({"candidateAlias": "x" * 201}).status_code == 422

    listed = client.get(f"{API}/roles/{recruiter.role_id}/invitations")
    assert listed.json()["items"][0]["status"] == "active" and secret not in listed.text
    assert "digest" not in listed.text
    assert recruiter.revoke(body["invitationId"]).status_code == 204
    assert recruiter.revoke(body["invitationId"]).status_code == 204
    assert client.get(f"{API}/roles/{recruiter.role_id}/invitations").json()["items"][0]["status"] == "revoked"
    assert recruiter.revoke(uuid.uuid4()).status_code == 404


def test_revoked_expired_unknown_and_used_links_are_one_generic_410(app, client, db):
    recruiter = Recruiter(client)
    revoked = recruiter.create().json()
    assert recruiter.revoke(revoked["invitationId"]).status_code == 204
    expired = recruiter.secret()
    db.invitations.update_one({"revokedAt": None}, {"$set": {"expiresAt": past()}})
    used = recruiter.secret()
    Candidate(client, used)
    used_id = str(db.invitations.find_one({"redeemedAt": {"$ne": None}})["_id"])
    assert recruiter.revoke(used_id).status_code == 409

    seen = []
    for secret in (revoked["shareUrl"].split("=")[1], expired, used, "no-such-secret"):
        r = exchange(browser(client), secret)
        assert r.status_code == 410 and "__Host-candidate" not in r.headers.get("set-cookie", "")
        seen.append({k: v for k, v in r.json().items() if k != "requestId"})
    assert all(s == seen[0] for s in seen) and seen[0]["code"] == "INVITATION_INVALID"
    assert db.attempts.count_documents({}) == 1
    statuses = sorted(i["status"] for i in client.get(f"{API}/roles/{recruiter.role_id}/invitations").json()["items"])
    assert statuses == ["expired", "redeemed", "revoked"]


def test_get_previews_consume_nothing_and_exchange_needs_csrf(app, client, db):
    recruiter = Recruiter(client)
    secret = recruiter.secret()
    guest = browser(client)
    for audience in ("bootstrap", "candidate"):
        guest.get(f"{API}/session", params={"audience": audience})
    assert guest.get(f"{API}/invitations/exchange").status_code == 405
    assert exchange(guest, secret, csrf="wrong").status_code == 403
    assert exchange(browser(client), secret).status_code == 200
    assert db.attempts.count_documents({}) == 1


def test_competing_redemptions_create_one_attempt(app, client, db):
    secret = Recruiter(client).secret()
    guests = [browser(client) for _ in range(6)]
    tokens = [bootstrap(g) for g in guests]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda p: exchange(p[0], secret, p[1]), zip(guests, tokens, strict=True)))
    assert sorted(r.status_code for r in results) == [200, 410, 410, 410, 410, 410]
    assert db.attempts.count_documents({}) == 1 and db.sessions.count_documents({"audience": "candidate"}) == 1


def test_lost_exchange_response_needs_original_receipt_and_key(app, client, db):
    secret = Recruiter(client).secret()
    guest, key = browser(client), str(uuid.uuid4())
    csrf = bootstrap(guest)
    receipt = guest.cookies["__Host-join"]
    first = exchange(guest, secret, csrf, key)
    assert first.status_code == 200 and "__Host-join" not in guest.cookies
    lost_cookie = guest.cookies["__Host-candidate"]

    guest.cookies.clear()
    guest.cookies.set("__Host-join", receipt)  # the response never arrived
    again = exchange(guest, secret, csrf, key)
    assert again.status_code == 200 and again.json()["attemptId"] == first.json()["attemptId"]
    assert guest.cookies["__Host-candidate"] != lost_cookie
    url = f"{API}/attempts/{first.json()['attemptId']}"
    assert guest.get(url).status_code == 200
    stale = browser(client)
    stale.cookies.set("__Host-candidate", lost_cookie)
    assert stale.get(url).status_code == 401

    guest.cookies.clear()
    guest.cookies.set("__Host-join", receipt)
    assert exchange(guest, secret, csrf, str(uuid.uuid4())).status_code == 410  # changed key
    assert exchange(guest, "other-secret", csrf, key).status_code == 409
    assert exchange(browser(client), secret, key=key).status_code == 410  # another receipt
    assert db.attempts.count_documents({}) == 1


def test_two_links_share_the_immutable_version_but_nothing_else(app, client, db):
    recruiter = Recruiter(client)
    a = Candidate(client, recruiter.secret(candidateAlias="A"))
    before = db.roles.find_one({"_id": recruiter.role_id})
    detail = client.get(f"{API}/roles/{recruiter.role_id}").json()
    edited = {k: v for k, v in detail.items() if k != "roleId"} | {"title": "Edited"}
    edited["criteria"] = [{k: v for k, v in c.items() if k not in ("criterionId", "questionIds")}
                          for c in edited["criteria"]]
    assert publish(client, recruiter.csrf, edited).status_code == 201
    b = Candidate(client, recruiter.secret(candidateAlias="B"))

    assert a.attempt != b.attempt
    assert {d["roleId"] for d in db.attempts.find()} == {recruiter.role_id}
    assert db.roles.find_one({"_id": recruiter.role_id}) == before
    for mine, theirs in ((a, b), (b, a)):
        snap = mine.snapshot()
        m.CandidateSnapshot.model_validate(snap.json())
        assert snap.json()["role"]["title"] == "Full-stack engineer"
        for private in ("anchors", "weightBp", "coreQuestion", "Candidate", "workspace"):
            assert private not in snap.text
        assert mine.http.get(theirs.url).status_code == 404
        assert mine.http.post(f"{theirs.url}/withdraw", json={},
                              headers=headers(mine.csrf, str(uuid.uuid4()))).status_code == 404

    for person in (a, b):
        db.turns.insert_one({"_id": str(uuid.uuid4()), "attemptId": person.attempt, "ordinal": 1,
                             "sourceKey": "s", "text": f"answer of {person.attempt}"})
    assert a.withdraw().status_code == 202
    run_sweep(settings_of(app), now=datetime.now(UTC) + timedelta(hours=1))
    assert [t["attemptId"] for t in db.turns.find()] == [b.attempt]
    assert b.snapshot().json()["status"] == "awaiting_consent"


def settings_of(app):
    return app.state.settings


def run_async(settings, work):
    async def go():
        mongo = make_client(settings)
        try:
            return await work(mongo, get_db(mongo, settings))
        finally:
            await mongo.close()

    return asyncio.run(go())


def run_sweep(settings, **kw) -> int:
    return run_async(settings, lambda _, database: retention.sweep(database, settings.retention_days, **kw))


def test_consent_accept_replay_and_stale_notice(app, client, db):
    person = Candidate(client, Recruiter(client).secret())
    snap = person.snapshot().json()
    assert snap["allowedActions"] == ["accept", "decline"] and snap["consent"] is None
    text = snap["notice"]["text"]
    for required in ("AI", "Gnani", "OpenAI", "7 days", "person", "Audio is not stored", "withdraw", "format"):
        assert required in text
    assert snap["notice"]["retainAudio"] is False

    assert person.ticket(str(uuid.uuid4())).json()["code"] == "CONSENT_REQUIRED"
    stale = person.consent(version="v0")
    assert stale.status_code == 409 and stale.json()["code"] == "STALE_NOTICE"
    assert "consent" not in db.attempts.find_one()

    key = str(uuid.uuid4())
    first = person.consent(key=key)
    assert first.status_code == 200 and first.json()["status"] == "setup"
    assert person.consent(key=key).json() == first.json()
    assert person.consent("decline", key=key).status_code == 409
    assert person.consent().json() == first.json()  # same choice, new key: no new history
    stored = db.attempts.find_one()
    assert len(stored["consentHistory"]) == 1 and len(stored["consent"]["digest"]) == 64
    assert person.snapshot().json()["allowedActions"] == ["start", "withdraw"]

    app.state.settings = app.state.settings.model_copy(update={"notice_version": "v2"})
    assert person.ticket(str(uuid.uuid4())).json()["code"] == "STALE_NOTICE"
    assert person.snapshot().json()["allowedActions"] == ["accept", "decline", "withdraw"]
    assert person.consent(key=key).json() == first.json()  # replay still returns the old receipt
    assert person.consent().json()["code"] == "STALE_NOTICE"
    assert person.consent(version="v2").status_code == 200
    assert person.ticket(str(uuid.uuid4())).status_code == 200


def test_decline_blocks_tickets_and_is_final(app, client, db):
    person = Candidate(client, Recruiter(client).secret())
    r = person.consent("decline")
    assert r.status_code == 200 and r.json()["status"] == "declined"
    assert person.ticket(str(uuid.uuid4())).status_code == 403
    assert person.consent("accept").status_code == 409
    snap = person.snapshot().json()
    assert snap["status"] == "declined" and snap["allowedActions"] == [] and snap["endedAt"]
    assert db.sessions.count_documents({"ticketDigest": {"$exists": True}}) == 0


def test_ticket_binding_single_use_expiry_and_takeover(app, client, db):
    recruiter = Recruiter(client)
    person, other = Candidate(client, recruiter.secret()), Candidate(client, recruiter.secret())
    person.consent()
    other.consent()
    tab, second_tab = str(uuid.uuid4()), str(uuid.uuid4())
    assert person.ticket(tab, ready=False).status_code == 422
    assert person.ticket(tab, epoch=1).json()["code"] == "STALE_EPOCH"
    issued = person.ticket(tab)
    assert issued.status_code == 200, issued.text
    ticket = issued.json()["ticket"]
    life = datetime.fromisoformat(issued.json()["expiresAt"]) - datetime.now(UTC)
    assert timedelta(seconds=25) < life <= timedelta(seconds=30)
    assert ticket not in str(list(db.sessions.find()))
    assert person.ticket(second_tab).json()["code"] == "TAKEOVER_REQUIRED"

    cfg = settings_of(app)

    def spend(who=person, value=ticket, attempt=None, tab_id=tab):
        session = db.sessions.find_one({"attemptId": who.attempt, "revokedAt": None})

        async def work(mongo, database):
            try:
                await tickets.consume(mongo, database, cfg, session, ticket=value,
                                      attempt_id=attempt or who.attempt, client_id=tab_id)
            except ApiError as exc:
                return exc.code
            return "ok"

        return run_async(cfg, work)

    assert spend(tab_id=second_tab) == "TICKET_INVALID"
    assert spend(who=other) == "TICKET_INVALID"
    assert spend(attempt=other.attempt) == "TICKET_INVALID"
    assert spend(value="forged") == "TICKET_INVALID"
    assert spend() == "ok" and spend() == "TICKET_INVALID"

    old = person.ticket(tab).json()["ticket"]
    fresh = person.ticket(tab).json()["ticket"]
    assert spend(value=old) == "TICKET_INVALID"  # superseded
    db.sessions.update_many({}, {"$set": {"ticketExpiresAt": past()}})
    assert spend(value=fresh) == "TICKET_INVALID"

    fresh = person.ticket(tab).json()["ticket"]
    db.attempts.update_one({"_id": person.attempt}, {"$inc": {"epoch": 1}})
    assert spend(value=fresh) == "STALE_EPOCH"

    # A live owner lease blocks another tab until it confirms takeover or the lease lapses.
    db.sessions.update_many({}, {"$unset": {"ticketDigest": ""}})
    db.attempts.update_one({"_id": person.attempt}, {"$set": {
        "status": "live", "lease": {"clientId": tab, "until": datetime.now(UTC) + timedelta(seconds=30)}}})
    assert person.ticket(second_tab, epoch=1).json()["code"] == "TAKEOVER_REQUIRED"
    assert person.ticket(tab, epoch=1).status_code == 200
    assert person.ticket(second_tab, epoch=1, takeover=True).status_code == 200
    db.sessions.update_many({}, {"$unset": {"ticketDigest": ""}})
    db.attempts.update_one({"_id": person.attempt}, {"$set": {"lease.until": past()}})
    fresh = person.ticket(second_tab, epoch=1).json()["ticket"]
    assert person.withdraw().status_code == 202
    assert spend(value=fresh, tab_id=second_tab) == "TICKET_INVALID"


def test_withdrawal_suppresses_cancels_and_purges_idempotently(app, client, db):
    recruiter = Recruiter(client)
    person = Candidate(client, recruiter.secret(candidateAlias="Private Alias"))
    person.consent()
    person.ticket(str(uuid.uuid4()))
    a = person.attempt
    now = datetime.now(UTC)
    db.attempts.update_one({"_id": a}, {"$set": {
        "evaluation": {"state": "queued", "tries": 0, "runAfter": now}, "snapshot": {
            "snapshotId": "snap", "roleId": recruiter.role_id, "finalSeq": 1, "turnIds": [], "digest": "d"}}})
    db.turns.insert_one({"_id": "t", "attemptId": a, "ordinal": 1, "sourceKey": "s"})
    db.events.insert_one({"_id": "e", "attemptId": a, "seq": 1, "eventId": "e"})
    db.reports.insert_one({"_id": "r", "snapshotId": "snap", "configHash": "c"})
    db.decisions.insert_one({"_id": "d", "reportId": "r", "revision": 1, "outcome": "advance"})
    db.capacity.update_one({"_id": "demo"}, {"$push": {"seats": {"attemptId": a, "epoch": 0, "expiresAt": now}}})

    key = str(uuid.uuid4())
    r = person.withdraw(key)
    assert r.status_code == 202 and r.json() == {"attemptId": a, "status": "withdrawn"}
    assert person.withdraw(key).json() == r.json() and person.withdraw().json() == r.json()
    doc = db.attempts.find_one({"_id": a})
    assert doc["suppressed"] and doc["epoch"] == 1 and doc["evaluation"]["state"] == "cancelled"
    assert db.capacity.find_one()["seats"] == []
    snap = person.snapshot().json()
    assert snap["status"] == "withdrawn" and snap["allowedActions"] == [] and snap["activePrompt"] is None
    assert person.ticket(str(uuid.uuid4()), epoch=1).status_code == 409
    assert person.consent("decline").json()["code"] == "CONSENT_CLOSED"
    item = client.get(f"{API}/attempts").json()["items"][0]
    assert item["candidateAlias"] is None and item["reportStatus"] is None and item["decision"] is None

    cfg = settings_of(app)
    assert run_sweep(cfg) == 0  # inside the retry grace
    later = datetime.now(UTC) + timedelta(minutes=6)
    assert run_sweep(cfg, now=later) == 1 and run_sweep(cfg, now=later) == 0
    for name in ("attempts", "turns", "events", "reports", "decisions", "invitations"):
        assert db[name].count_documents({}) == 0, name
    assert db.sessions.count_documents({"attemptId": a}) == 0
    assert db.request_keys.count_documents({"$or": [{"principal": a}, {"resultId": a}]}) == 0
    audit = list(db.audit.find())
    assert sorted(x["action"] for x in audit) == ["attempt.purged", "attempt.withdrawn"]
    assert "Private Alias" not in str(audit)
    assert person.snapshot().status_code == 401
    assert db.roles.count_documents({"_id": recruiter.role_id}) == 1


def test_retention_expiry_hides_at_once_and_purges(app, client, db):
    recruiter = Recruiter(client)
    person = Candidate(client, recruiter.secret())
    person.consent()
    doc = db.attempts.find_one()
    assert timedelta(days=7) - timedelta(minutes=1) < doc["purgeAt"] - datetime.now(UTC) <= timedelta(days=7)
    recruiter.secret(candidateAlias="never used")
    db.invitations.update_one({"candidateAlias": "never used"}, {"$set": {"expiresAt": past(8 * 86400)}})
    db.attempts.update_one({}, {"$set": {"purgeAt": past()}})

    assert person.snapshot().status_code == 404  # before any worker runs
    assert person.ticket(str(uuid.uuid4())).status_code == 404
    assert client.get(f"{API}/attempts").json()["items"] == []
    assert run_sweep(settings_of(app)) == 1
    assert db.attempts.count_documents({}) == 0 and db.invitations.count_documents({}) == 0


def test_expired_candidate_session(app, client, db):
    person = Candidate(client, Recruiter(client).secret())
    db.sessions.update_many({"audience": "candidate"}, {"$set": {"expiresAt": past()}})
    assert person.snapshot().status_code == 401 and person.consent().status_code == 401


def test_other_workspace_cannot_touch_invitations(app, client, db):
    recruiter = Recruiter(client)
    invitation = recruiter.create().json()["invitationId"]
    second_workspace(db)
    client.cookies.clear()
    csrf = sign_in(client, OTHER_LOGIN, OTHER_PASSWORD)
    assert client.get(f"{API}/roles/{recruiter.role_id}/invitations").status_code == 404
    r = client.post(f"{API}/roles/{recruiter.role_id}/invitations", json={},
                    headers=headers(csrf, str(uuid.uuid4())))
    assert r.status_code == 404
    assert client.post(f"{API}/invitations/{invitation}/revoke", json={}, headers=headers(csrf)).status_code == 404
    assert db.invitations.find_one()["revokedAt"] is None

"""B11: report, transcript and decision routes on a real replica set, with a mocked model."""
# ruff: noqa: F811  (imported pytest fixtures are requested by parameter name)

from __future__ import annotations

import asyncio
import threading
import uuid

import pytest

from app.contract_fixtures import role_input
from app.db.client import get_db, make_client
from app.evaluation.worker import run_job
from app.worker.__main__ import tick
from app.worker.claims import claim_job
from tests.api.test_candidate_api import Recruiter, browser
from tests.api.test_recruiter_api import (
    API,
    OTHER_LOGIN,
    OTHER_PASSWORD,
    headers,
    publish,
    second_workspace,
    sign_in,
)
from tests.api.test_voice_agent import ANSWER, agent, begin, call  # noqa: F401
from tests.api.test_voice_gateway import consented, until  # noqa: F401
from tests.evaluation.support import UI, Scripted, cite, full_support, rating, seed


@pytest.fixture
def recruiter(client):
    """One criterion, so a single real answer can cover the whole rubric."""
    person = Recruiter(client)
    role = {**role_input, "budgetS": 120, "criteria": [{**role_input["criteria"][0], "weightBp": 10000}]}
    person.role_id = publish(client, person.csrf, role).json()["roleId"]
    return person


@pytest.fixture
def reviewer(client):
    return sign_in(client)


def work(settings, model) -> None:
    """One worker pass in its own process-like client."""

    async def go():
        mongo = make_client(settings)
        try:
            job = await claim_job(get_db(mongo, settings), synthetic_only=False)
            assert job, "no job was due"
            await run_job(mongo, get_db(mongo, settings), job, model)
        finally:
            await mongo.close()

    asyncio.run(go())


def report_of(client, attempt_id):
    return client.get(f"{API}/attempts/{attempt_id}/report")


def turns_of(client, attempt_id, snapshot_id, **params):
    return client.get(f"{API}/attempts/{attempt_id}/turns", params={"snapshotId": snapshot_id, **params})


def decide(client, csrf, report_id, revision=0, key=None, **body):
    full = {"outcome": "rescreen", "reason": "Check the frontend depth.", "overrides": [],
            "expectedRevision": revision, "acknowledgeGaps": True, **body}
    return client.post(f"{API}/reports/{report_id}/decisions", json=full,
                       headers=headers(csrf, key or str(uuid.uuid4())))


def listed(client, attempt_id):
    return next(i for i in client.get(f"{API}/attempts").json()["items"] if i["attemptId"] == attempt_id)


def published(client, db, settings, model=None):
    attempt = seed(db)
    work(settings, model or Scripted())
    body = report_of(client, attempt["_id"]).json()
    assert body["status"] in ("ready", "needs_review"), body
    return attempt, body


def test_a_real_interview_goes_from_pending_to_ready_and_survives_reload(call, client, db, settings):
    with call() as c:
        _, stt = begin(c)
        c.say(stt, "s1", ANSWER)
        c.event("answer.committed")
        person = c.person
        done = person.http.post(f"{API}/attempts/{person.attempt}/finish", json={"epoch": 1},
                                headers=headers(person.csrf, str(uuid.uuid4())))
        assert done.status_code == 202, done.text
    csrf = sign_in(client)
    pending = report_of(client, person.attempt).json()
    assert pending == {"attemptId": person.attempt, "status": "pending", "retryAfterMs": 3000}
    assert listed(client, person.attempt)["reportStatus"] == "pending"

    def grade(data):
        [criterion] = data["criteria"]
        return {"ratings": [rating(criterion["criterionId"], 1,
                                   [cite(data, criterion["criterionId"], "five minutes")])]}

    work(settings, Scripted(grade))
    report = report_of(client, person.attempt).json()
    assert (report["status"], report["coverageBp"], report["overall"]) == ("ready", 10000, 33.33)
    [evidence] = report["ratings"][0]["claims"][0]["evidence"]
    start = ANSWER.index("five minutes")
    assert (evidence["startCp"], evidence["endCp"], evidence["quote"]) == (start, start + 12, "five minutes")
    around = turns_of(client, person.attempt, report["snapshotId"], aroundTurnId=evidence["turnId"]).json()
    cited = next(t for t in around["items"] if t["turnId"] == evidence["turnId"])
    assert cited["text"][evidence["startCp"]:evidence["endCp"]] == "five minutes" and cited["speaker"] == "candidate"
    assert any(t["turnId"] == cited["parentTurnId"] and t["speaker"] == "interviewer" for t in around["items"])
    assert report["actions"] and all(a["criterionId"] == report["ratings"][0]["criterionId"]
                                     for a in report["actions"])

    saved = decide(client, csrf, report["reportId"], outcome="advance", acknowledgeGaps=True)
    assert saved.status_code == 201, saved.text
    again = browser(client)  # a reload: new cookies, nothing kept from before
    sign_in(again)
    reloaded = report_of(again, person.attempt).json()
    assert reloaded["revision"] == 1 and reloaded["decisions"] == [saved.json()]
    assert listed(again, person.attempt)["decision"] == "advance"
    assert listed(again, person.attempt)["reportStatus"] == "ready"


def test_abstention_and_failure_are_shown_without_a_score(client, db, settings, reviewer):
    def grade(data):
        out = full_support(data)
        out["ratings"][2] = rating(UI, None, gaps=["The last answer was cut off."])
        return out

    _, body = published(client, db, settings, Scripted(grade))
    assert (body["status"], body["overall"], body["coverageBp"]) == ("needs_review", None, 7500)
    missing = body["ratings"][2]
    assert missing["level"] is None and missing["gaps"] and missing["followUp"]

    attempt = seed(db)
    db.attempts.update_one({"_id": attempt["_id"]}, {"$set": {"evaluation.state": "failed"}})
    failed = report_of(client, attempt["_id"]).json()
    assert failed["status"] == "failed" and failed["code"] == "EVALUATION_FAILED" and "overall" not in failed
    assert listed(client, attempt["_id"])["reportStatus"] == "failed"
    assert turns_of(client, attempt["_id"], attempt["snapshot"]["snapshotId"]).status_code == 200


def test_transcript_pages_stay_inside_the_snapshot(client, db, reviewer):
    attempt, other = seed(db), seed(db)
    attempt_id, snapshot = attempt["_id"], attempt["snapshot"]["snapshotId"]
    ids = attempt["snapshot"]["turnIds"]
    db.turns.insert_one({**attempt["turns"][-1], "_id": "late", "ordinal": 99, "sourceKey": "late"})

    seen, cursor = [], None
    while True:
        page = turns_of(client, attempt_id, snapshot, limit=3, **({"cursor": cursor} if cursor else {})).json()
        seen += [t["turnId"] for t in page["items"]]
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert seen == ids and "late" not in seen

    around = turns_of(client, attempt_id, snapshot, aroundTurnId=ids[4], limit=3).json()
    assert [t["turnId"] for t in around["items"]] == ids[3:6] and around["nextCursor"]
    assert turns_of(client, attempt_id, snapshot, aroundTurnId=other["turns"][0]["_id"]).status_code == 404
    assert turns_of(client, attempt_id, other["snapshot"]["snapshotId"]).status_code == 404
    borrowed = turns_of(client, other["_id"], other["snapshot"]["snapshotId"], limit=1).json()["nextCursor"]
    assert turns_of(client, attempt_id, snapshot, cursor=borrowed).status_code == 422
    assert turns_of(client, attempt_id, snapshot, cursor="nonsense").status_code == 422


def test_decisions_are_human_appended_and_never_change_the_assessment(client, db, settings, reviewer):
    def grade(data):
        out = full_support(data)
        out["ratings"][2] = rating(UI, None, gaps=["Lost."])
        return out

    attempt, body = published(client, db, settings, Scripted(grade))
    machine = db.reports.find_one({"_id": body["reportId"]})
    assert db.decisions.count_documents({}) == 0  # nothing disposes of a candidate by itself

    def field(response):
        assert response.status_code == 422, response.text
        return response.json()["fields"][0]["path"]

    report_id = body["reportId"]
    assert field(decide(client, reviewer, report_id, acknowledgeGaps=False)) == "body.acknowledgeGaps"
    assert decide(client, reviewer, report_id, reason="   ").status_code == 422
    assert decide(client, reviewer, report_id, outcome="hire").status_code == 422
    stranger = {"criterionId": str(uuid.uuid4()), "level": 1, "reason": "x"}
    assert field(decide(client, reviewer, report_id, overrides=[stranger])) == "body.overrides"
    twice = [{"criterionId": UI, "level": 1, "reason": "x"}] * 2
    assert field(decide(client, reviewer, report_id, overrides=twice)) == "body.overrides"

    key, override = str(uuid.uuid4()), [{"criterionId": UI, "level": 2, "reason": "Explained it when asked."}]
    first = decide(client, reviewer, report_id, key=key, overrides=override)
    assert first.status_code == 201 and first.json()["revision"] == 1 and first.json()["overrides"] == override
    assert decide(client, reviewer, report_id, key=key, overrides=override).json() == first.json()
    reused = decide(client, reviewer, report_id, key=key, outcome="reject")
    assert reused.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    stale = decide(client, reviewer, report_id, revision=0)
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    second = decide(client, reviewer, report_id, revision=1, outcome="reject")
    assert second.json()["revision"] == 2

    assert db.reports.find_one({"_id": report_id}) == machine
    shown = report_of(client, attempt["_id"]).json()
    assert shown["revision"] == 2 and [d["outcome"] for d in shown["decisions"]] == ["rescreen", "reject"]
    assert shown["ratings"] == body["ratings"] and shown["overall"] is None
    assert listed(client, attempt["_id"])["decision"] == "reject"
    audit = list(db.audit.find({"action": "decision.recorded"}))
    assert len(audit) == 2 and all(a["actor"] == first.json()["reviewerId"] for a in audit)


def test_two_reviewers_at_once_save_one_revision(client, db, settings, reviewer):
    _, body = published(client, db, settings)
    results, start = [], threading.Barrier(2)

    def save(outcome):
        start.wait()
        results.append(decide(client, reviewer, body["reportId"], outcome=outcome))

    threads = [threading.Thread(target=save, args=(o,)) for o in ("advance", "reject")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(r.status_code for r in results) == [201, 409]
    assert db.decisions.count_documents({"reportId": body["reportId"]}) == 1


def test_candidates_strangers_and_withdrawn_records_get_nothing(client, db, settings, recruiter):
    person = consented(client, recruiter)
    attempt, body = published(client, db, settings)
    attempt_id, snapshot, report_id = attempt["_id"], body["snapshotId"], body["reportId"]
    for http in (person.http, browser(client)):
        assert report_of(http, attempt_id).status_code == 401
        assert turns_of(http, attempt_id, snapshot).status_code == 401
        assert decide(http, person.csrf, report_id).status_code == 401
    assert decide(client, "wrong", report_id).status_code == 403

    second_workspace(db)
    other = browser(client)
    csrf = sign_in(other, OTHER_LOGIN, OTHER_PASSWORD)
    assert report_of(other, attempt_id).status_code == 404
    assert turns_of(other, attempt_id, snapshot).status_code == 404
    assert decide(other, csrf, report_id).status_code == 404

    csrf = sign_in(client)
    assert report_of(client, person.attempt).status_code == 404  # not completed yet
    db.attempts.update_one({"_id": attempt_id}, {"$set": {"suppressed": True, "status": "withdrawn"}})
    assert report_of(client, attempt_id).status_code == 404
    assert turns_of(client, attempt_id, snapshot).status_code == 404
    assert decide(client, csrf, report_id).status_code == 404
    assert listed(client, attempt_id)["reportStatus"] is None


def test_purge_removes_reports_decisions_and_their_request_keys(client, db, settings, reviewer):
    attempt, body = published(client, db, settings)
    assert decide(client, reviewer, body["reportId"]).status_code == 201
    db.attempts.update_one({"_id": attempt["_id"]}, {"$set": {"purgeAt": attempt["createdAt"]}})
    assert report_of(client, attempt["_id"]).status_code == 404

    async def go():
        mongo = make_client(settings)
        try:
            await tick(get_db(mongo, settings), None, 7)
        finally:
            await mongo.close()

    asyncio.run(go())
    for name in ("attempts", "turns", "reports", "decisions"):
        assert db[name].count_documents({}) == 0, name
    assert db.request_keys.count_documents({"route": "recordDecision"}) == 0

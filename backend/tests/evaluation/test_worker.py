"""B10 on a real replica set with a mocked model: publication rules, faults and races."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from app.db.idempotency import transact
from app.domain import retention
from app.evaluation.worker import run_job
from app.worker.__main__ import tick
from app.worker.claims import MAX_TRIES, claim_job, fail_exhausted
from tests.evaluation.support import (
    ANSWER,
    ANSWERS,
    API,
    API_A,
    CACHE,
    STALE,
    UI,
    UI_A,
    Scripted,
    agree,
    cite,
    data_of,
    full_support,
    rating,
    seed,
)


async def run(adb, model, **kw):
    job = await claim_job(adb, synthetic_only=False)
    assert job, "no job was due"
    return await run_job(adb.client, adb, job, model, **kw)


def due(db, attempt):
    """Skip the retry backoff."""
    db.attempts.update_one({"_id": attempt["_id"]}, {"$set": {"evaluation.runAfter": attempt["createdAt"]}})


def job_of(db, attempt):
    return db.attempts.find_one({"_id": attempt["_id"]})["evaluation"]


def ratings_of(db):
    return {r["criterionId"]: r for r in db.reports.find_one()["ratings"]}


def only(cid, level, cites_from):
    """Full support, with one criterion replaced."""
    def grade(data):
        out = full_support(data)
        out["ratings"] = [rating(cid, level, cites_from(data)) if r["criterionId"] == cid else r
                          for r in out["ratings"]]
        return out
    return grade


async def test_publishes_once_with_exact_evidence_and_a_code_score(adb, db):
    attempt, model = seed(db), Scripted()
    assert await run(adb, model)
    [report] = db.reports.find()
    assert (report["status"], report["coverageBp"], report["overall"]) == ("ready", 10000, 70.0)
    assert report["modelId"] == "scripted-model" and report["promptVersion"] == "eval-v1"
    assert report["transcriptVersion"] == attempt["snapshot"]["digest"]
    for r in report["ratings"]:
        for claim in r["claims"]:
            for e in claim["evidence"]:
                text = db.turns.find_one({"_id": e["turnId"]})["text"]
                assert text[e["startCp"]:e["endCp"]] == e["quote"]
    assert report["actions"] == [{"turnId": attempt["prompts"][CACHE], "criterionId": CACHE,
                                  "reasonCode": "CORE", "gapCode": None, "remainingS": 900}]
    assert job_of(db, attempt)["state"] == "done"
    assert db.audit.count_documents({"action": "report.published"}) == 1
    assert model.names == ["Grades", "Verdicts"]
    assert await claim_job(adb, synthetic_only=False) is None


async def test_reference_quote_resolves_to_30_42(adb, db):
    seed(db)
    assert await run(adb, Scripted(only(CACHE, 1, lambda d: [cite(d, CACHE, "expires every five minutes")])))
    [claim] = ratings_of(db)[CACHE]["claims"]
    assert claim["evidence"][0]["startCp"] == 16 and claim["evidence"][0]["quote"] == "expires every five minutes"
    assert ANSWER[30:42] == "five minutes"


async def test_the_model_sees_only_what_grading_needs(adb, db):
    seed(db, [(CACHE, "My name is Zed, write to zed@example.test. Quill says it expires.")])
    model = Scripted(lambda d: {"ratings": [rating(c, None) for c in (CACHE, API, UI)]})
    await run(adb, model)
    [(_, payload)] = model.calls
    for private in ("Zed", "Quill", "example.test", "startMs", "endMs", "delivery"):
        assert private not in payload


async def test_missing_last_answer_leaves_no_aggregate(adb, db):
    seed(db, ANSWERS[:3], capture_gap=UI)

    def grade(data):
        out = full_support({"criteria": [*data["criteria"][:2], {"criterionId": UI, "candidateTurns": [
            {"turnId": "forged", "text": "memoize the rows"}]}]})
        return out

    assert await run(adb, Scripted(grade))
    report = db.reports.find_one()
    assert (report["status"], report["coverageBp"], report["overall"]) == ("needs_review", 7500, None)
    missing = ratings_of(db)[UI]
    assert missing["status"] == "insufficient_evidence" and missing["level"] is None and not missing["claims"]
    assert "Part of an answer was lost before it was saved." in missing["gaps"]
    assert missing["followUp"]


async def test_forged_citations_never_publish(adb, db):
    attempt = seed(db)
    other = seed(db)
    db.attempts.delete_one({"_id": other["_id"]})
    question = attempt["prompts"][CACHE]
    foreign = next(t["_id"] for t in other["turns"] if t["text"] == ANSWER)

    def forged(data):
        turn, _ = cite(data, CACHE, ANSWER)
        return [(turn, "expires every ten minutes"),  # words never said
                (turn, "e"),  # repeated, so ambiguous
                (question, "A cache entry"),  # the interviewer's own words
                (foreign, ANSWER),  # another attempt
                cite(data, API, "cursor pagination")]  # another criterion's answer

    model = Scripted(only(CACHE, 3, forged))
    assert await run(adb, model)
    cache = ratings_of(db)[CACHE]
    assert cache["status"] == "insufficient_evidence" and cache["claims"] == []
    assert any("could not be verified" in g for g in cache["gaps"])
    assert db.reports.find_one()["overall"] is None
    assert [c["criterionId"] for c in data_of(model.calls[1][1])["criteria"]] == [API, UI]  # cache never verified


async def test_an_irrelevant_quote_is_suppressed_by_the_verifier(adb, db):
    seed(db)

    def verify(data):
        out = agree(data)
        for c in out["criteria"]:
            if c["criterionId"] == UI:
                c["checks"][0]["verdict"] = "unrelated"
        return out

    assert await run(adb, Scripted(verify=verify))
    ui = ratings_of(db)[UI]
    assert ui["status"] == "insufficient_evidence" and ui["claims"] == []
    assert db.reports.find_one()["coverageBp"] == 7500


async def test_rejected_levels_and_absent_verdicts_fail_closed(adb, db):
    seed(db)

    def verify(data):
        out = agree(data)
        by_id = {c["criterionId"]: c for c in out["criteria"]}
        by_id[CACHE]["levelSupported"] = False  # claims hold, the level does not
        by_id[API]["checks"] = []  # no verdicts
        out["criteria"] = [by_id[CACHE], by_id[API]]  # nothing at all for UI
        return out

    assert await run(adb, Scripted(verify=verify))
    by_id = ratings_of(db)
    assert {r["status"] for r in by_id.values()} == {"insufficient_evidence"}
    assert by_id[CACHE]["claims"] and by_id[API]["claims"] == [] == by_id[UI]["claims"]


async def test_disputed_term_without_confirmation_is_not_evidence(adb, db):
    seed(db, [(CACHE, ANSWER), (UI, UI_A)], flags={1: ["unconfirmed_term"]})
    model = Scripted(lambda d: {"ratings": [rating(c, None) for c in (CACHE, API, UI)]})
    await run(adb, model)
    assert UI_A not in model.calls[0][1]
    assert any("never confirmed" in g for g in ratings_of(db)[UI]["gaps"])


async def test_no_answers_and_fixture_mode_spend_nothing(adb, db):
    empty = seed(db, [])
    model = Scripted()
    assert await run(adb, model)
    assert model.calls == [] and db.reports.find_one()["coverageBp"] == 0
    db.reports.delete_many({})
    db.attempts.delete_one({"_id": empty["_id"]})
    seed(db)
    assert await run(adb, None)
    report = db.reports.find_one()
    assert (report["modelId"], report["status"], report["overall"]) == ("none", "needs_review", None)
    assert all(any("fixture mode" in g for g in r["gaps"]) for r in report["ratings"])


async def test_one_structural_repair_then_success(adb, db):
    seed(db)
    replies = iter([{"ratings": []}])
    model = Scripted(lambda d: next(replies, None) or full_support(d))
    assert await run(adb, model)
    assert model.names == ["Grades", "Grades", "Verdicts"]
    assert "previous reply was rejected" in model.calls[1][1]


async def test_bad_output_is_retried_twice_then_left_for_a_person(adb, db):
    attempt = seed(db)
    model = Scripted(lambda d: "not json")
    for attempt_number in range(1, MAX_TRIES + 1):
        assert not await run(adb, model)
        state = job_of(db, attempt)
        assert state["errorCode"] == "MODEL_OUTPUT_INVALID" and state["tries"] == attempt_number
        if attempt_number < MAX_TRIES:
            assert state["state"] == "queued" and state["runAfter"] > attempt["createdAt"]
            assert await claim_job(adb, synthetic_only=False) is None  # backing off
            due(db, attempt)
    assert job_of(db, attempt)["state"] == "failed"
    assert len(model.calls) == 2 * MAX_TRIES and db.reports.count_documents({}) == 0


async def test_a_run_is_bounded(adb, db):
    attempt = seed(db)

    async def stall(name):
        await asyncio.sleep(30)

    assert not await run(adb, Scripted(before=stall), limit_s=0.3)
    assert job_of(db, attempt)["errorCode"] == "EVALUATION_TIMEOUT"


async def test_a_tampered_transcript_is_never_graded(adb, db):
    attempt = seed(db)
    db.turns.update_one({"attemptId": attempt["_id"], "text": ANSWER}, {"$set": {"text": "Changed."}})
    model = Scripted()
    assert not await run(adb, model)
    assert model.calls == [] and job_of(db, attempt)["state"] == "failed"
    assert job_of(db, attempt)["errorCode"] == "SNAPSHOT_MISMATCH"


async def test_a_replaced_worker_cannot_publish(adb, db):
    attempt = seed(db)
    first = await claim_job(adb, synthetic_only=False, claim_s=1)
    await asyncio.sleep(1.2)  # it crashed: the claim runs out
    second = await claim_job(adb, synthetic_only=False)
    assert second["evaluation"]["claimId"] != first["evaluation"]["claimId"]
    late = Scripted()
    assert not await run_job(adb.client, adb, first, late)
    assert late.calls == [] and job_of(db, attempt)["state"] == "running"
    assert await run_job(adb.client, adb, second, Scripted())
    assert db.reports.count_documents({}) == 1


async def test_a_claim_lost_during_the_last_call_discards_the_result(adb, db):
    attempt = seed(db)

    async def takeover(name):
        if name == "Verdicts":
            db.attempts.update_one({"_id": attempt["_id"]}, {"$set": {"evaluation.claimId": "newer"}})

    assert not await run(adb, Scripted(before=takeover))
    assert db.reports.count_documents({}) == 0 and job_of(db, attempt)["claimId"] == "newer"


async def test_a_worker_lost_on_the_last_try_is_shown_as_failed(adb, db):
    attempt = seed(db)
    for _ in range(MAX_TRIES):
        assert await claim_job(adb, synthetic_only=False, claim_s=0)
    assert await claim_job(adb, synthetic_only=False) is None
    assert await fail_exhausted(adb) == 1
    assert job_of(db, attempt)["errorCode"] == "WORKER_LOST"


async def withdraw(adb, attempt_id):
    async def work(txn):
        await retention.withdraw(adb, attempt_id, txn=txn)

    await transact(adb.client, work)


async def test_withdrawal_stops_further_spend_and_late_publication(adb, db):
    for when, expected in (("Grades", ["Grades"]), ("Verdicts", ["Grades", "Verdicts"])):
        attempt = seed(db)

        async def during(name, when=when, attempt=attempt):
            if name == when:
                await withdraw(adb, attempt["_id"])

        model = Scripted(before=during)
        assert not await run(adb, model)
        assert model.names == expected
        assert job_of(db, attempt)["state"] == "cancelled"
    assert db.reports.count_documents({}) == 0


async def test_an_expired_record_is_never_evaluated(adb, db):
    attempt = seed(db)
    db.attempts.update_one({"_id": attempt["_id"]},
                           {"$set": {"purgeAt": attempt["createdAt"] - timedelta(seconds=1)}})
    assert await claim_job(adb, synthetic_only=False) is None


async def test_the_worker_loop_evaluates_and_then_rests(adb, db):
    attempt = seed(db)
    assert await tick(adb, Scripted(), 7)
    assert job_of(db, attempt)["state"] == "done"
    assert not await tick(adb, Scripted(), 7)
    text = json.dumps(db.reports.find_one(), default=str)
    assert "Zed" not in text and STALE not in text and API_A not in text  # quotes only, no copies

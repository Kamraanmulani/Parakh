"""Reports for the browser tests: `python -m tests.evaluation.browser_seed <kind>`.

A fictional completed interview, evaluated by the real worker code with a scripted (mocked)
model. Writes only to the local test database and prints the attempt as JSON.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta

from pymongo import MongoClient

from app.config import TEST_DB
from app.db.client import get_db, make_client
from app.evaluation.worker import run_job
from tests.conftest import TEST_URI, make_test_settings
from tests.evaluation.support import (
    ANSWERS,
    API,
    CACHE,
    STALE,
    UI,
    Scripted,
    cite,
    full_support,
    rating,
    seed,
)

PROBE = "What happens if the price changes one minute after the cache refresh?"
WRONG = "I would memoize every row."
FIXED = "Sorry \U0001F680 to correct that: I profile first, then memoize the rows that rerender."
QUOTE = "memoize the rows"


def grade_with(ui: dict | None):
    def grade(data):
        if ui is None:
            return full_support(data)
        cache, api = full_support({"criteria": [*data["criteria"][:2], {"criterionId": UI, "candidateTurns": [
            {"turnId": "unused", "text": "memoize the rows"}]}]})["ratings"][:2]
        return {"ratings": [cache, api, ui]}

    return grade


def level_zero(data):
    out = full_support(data)
    out["ratings"][1] = rating(API, 0, [cite(data, API, "cursor pagination")])
    return out


async def evaluate(settings, attempt_id: str, model) -> None:
    mongo = make_client(settings)
    try:
        db = get_db(mongo, settings)
        claim = uuid.uuid4().hex
        job = await db["attempts"].find_one_and_update(
            {"_id": attempt_id},
            {"$set": {"evaluation.state": "running", "evaluation.claimId": claim, "evaluation.tries": 1,
                      "evaluation.claimUntil": datetime.now(UTC) + timedelta(minutes=2)}},
            return_document=True)
        assert await run_job(mongo, db, job, model), "nothing was published"
    finally:
        await mongo.close()


def grade_live(data):
    """For an interview taken in the browser: rate what holds the spoken sentence, abstain elsewhere."""
    ratings = []
    for criterion in data["criteria"]:
        said = [t["turnId"] for t in criterion["candidateTurns"] if "five minutes" in t["text"]]
        cid = criterion["criterionId"]
        ratings.append(rating(cid, 1, [(said[0], "expires every five minutes")]) if said
                       else rating(cid, None, gaps=["Not asked."]))
    return {"ratings": ratings}


def grade_attempt(attempt_id: str) -> None:
    """`grade <attemptId>`: run the real worker code, with the scripted model, on one finished interview."""
    settings = make_test_settings().model_copy(update={"mongodb_timeout_ms": 5000})
    asyncio.run(evaluate(settings, attempt_id, Scripted(grade_live)))


def main(kind: str) -> None:
    settings = make_test_settings().model_copy(update={"mongodb_timeout_ms": 5000})
    client = MongoClient(TEST_URI, tz_aware=True)
    db = client[TEST_DB]
    if kind == "full":
        attempt, model = seed(db, probe=PROBE), Scripted()
    elif kind == "corrected":  # the fix holds a non-BMP character before the quote
        answers = [*ANSWERS[:3], (UI, WRONG), (UI, FIXED)]
        attempt, model = seed(db, answers, supersedes={4: 3}), Scripted()
    elif kind == "missing":
        attempt = seed(db, ANSWERS[:3], capture_gap=UI)
        model = Scripted(grade_with(rating(UI, None, gaps=["The last answer was lost."])))
    elif kind == "zero":
        attempt, model = seed(db), Scripted(level_zero)
    elif kind == "pending":
        attempt, model = seed(db), None
    else:
        raise SystemExit(f"unknown kind {kind}")
    if model:
        asyncio.run(evaluate(settings, attempt["_id"], model))
    report = db.reports.find_one({"attemptId": attempt["_id"]}) or {}
    print(json.dumps({"attemptId": attempt["_id"], "reportId": report.get("_id"),
                      "turnIds": attempt["snapshot"]["turnIds"], "stale": STALE, "cache": CACHE}))
    client.close()


if __name__ == "__main__":
    grade_attempt(sys.argv[2]) if sys.argv[1] == "grade" else main(sys.argv[1])

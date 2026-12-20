"""Idempotent seeds: private reviewer, short and full presets, capacity. Never resets existing data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from argon2 import PasswordHasher
from pymongo.asynchronous.database import AsyncDatabase

from app.config import Settings

NS = uuid.UUID("6f1c2b0e-8a4d-4c57-9f0e-3d2a7b1c9e55")
POLICY_ID = str(uuid.uuid5(NS, "policy:interview-v1"))
BANK_ID = str(uuid.uuid5(NS, "bank:core-v1"))
WORKSPACE_ID = str(uuid.uuid5(NS, "workspace:demo"))
RECRUITER_ID = str(uuid.uuid5(NS, "recruiter:demo"))
FROZEN = datetime(2026, 12, 19, tzinfo=UTC)


def _id(*parts: str) -> str:
    return str(uuid.uuid5(NS, ":".join(parts)))


def _criterion(slug: str, name: str, weight: int, anchors: list[str], question: str, probes: int) -> dict:
    return {"criterionId": _id("criterion", slug), "name": name, "weightBp": weight, "anchors": anchors,
            "coreQuestion": question, "questionId": _id("question", slug), "probeLimit": probes}


CACHE = ("Cache correctness", [
    "Claims a TTL guarantees fresh data.",
    "Names expiry only; no stale-window reasoning.",
    "Explains the stale window a TTL leaves open.",
    "Explains the stale window, invalidation, its failure mode and a mitigation with its trade-off."],
    "A cache entry has a five-minute TTL. What can a reader see that is wrong, and how would you handle it?")
API = ("API design", [
    "No consistent resource or error model.",
    "Basic REST routes without versioning or error shape.",
    "Consistent resources, status codes and pagination.",
    "Also covers versioning, idempotency and backward compatibility trade-offs."],
    "How would you design a paginated list endpoint that clients depend on for years?")
FRONTEND = ("Frontend performance", [
    "No measurement or concrete technique.",
    "Names techniques such as memoization without when they help.",
    "Explains measurement, rendering cost and a targeted fix.",
    "Also covers trade-offs, regressions and how React.memo can backfire."],
    "A React list of 5,000 rows feels slow. How do you find and fix the cause?")


def presets() -> list[dict]:
    short = {"title": "Cache correctness (2 min demo)", "level": "mid", "locale": "en", "budgetS": 120,
             "description": "Short demo screen on cache correctness.",
             "policyId": POLICY_ID, "bankId": BANK_ID,
             "criteria": [_criterion("short-cache", CACHE[0], 10000, CACHE[1], CACHE[2], 1)]}
    full = {"title": "Full-stack engineer (20 min)", "level": "senior", "locale": "en", "budgetS": 1200,
            "description": "Full screen across cache correctness, API design and frontend performance.",
             "policyId": POLICY_ID, "bankId": BANK_ID,
             "criteria": [_criterion("full-cache", CACHE[0], 4000, CACHE[1], CACHE[2], 2),
                         _criterion("full-api", API[0], 3500, API[1], API[2], 2),
                         _criterion("full-frontend", FRONTEND[0], 2500, FRONTEND[1], FRONTEND[2], 2)]}
    out = []
    for slug, body in (("short", short), ("full", full)):
        assert sum(c["weightBp"] for c in body["criteria"]) == 10000
        assert all(len(c["anchors"]) == 4 for c in body["criteria"])
        body["bank"] = [{"questionId": c["questionId"], "text": c["coreQuestion"]} for c in body["criteria"]]
        out.append({"_id": _id("role", slug), "workspaceId": WORKSPACE_ID, "recruiterId": RECRUITER_ID,
                    "seed": slug, "immutable": True, "createdAt": FROZEN, **body})
    return out


async def seed(db: AsyncDatabase, settings: Settings) -> dict[str, str]:
    """Returns a per-item status; values are 'created' / 'exists' / 'skipped'."""
    res: dict[str, str] = {}
    for role in presets():
        r = await db["roles"].update_one({"_id": role["_id"]}, {"$setOnInsert": role}, upsert=True)
        res[f"role:{role['seed']}"] = "created" if r.upserted_id else "exists"
    r = await db["capacity"].update_one(
        {"_id": "demo"}, {"$setOnInsert": {"seats": [], "day": None, "spentUnits": 0}}, upsert=True)
    res["capacity"] = "created" if r.upserted_id else "exists"

    login, pw = settings.bootstrap_reviewer_login, settings.bootstrap_reviewer_password
    if login and pw:
        doc = {"login": login.strip().lower(), "passwordHash": PasswordHasher().hash(pw.get_secret_value()),
               "workspaceId": WORKSPACE_ID, "active": True, "createdAt": datetime.now(UTC)}
        r = await db["recruiters"].update_one({"_id": RECRUITER_ID}, {"$setOnInsert": doc}, upsert=True)
        res["reviewer"] = "created" if r.upserted_id else "exists"
    else:
        res["reviewer"] = "skipped (set BOOTSTRAP_REVIEWER_LOGIN and BOOTSTRAP_REVIEWER_PASSWORD once)"
    return res

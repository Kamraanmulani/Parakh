"""Operator totals that are deliberately not in the reviewer API: `uv run python -m app.metrics`.

Read-only. Prints counts, sums and peaks across all stored interviews, with no IDs, names or
speech. Provider spend is null because no price is configured; only the billed units are known.
"""

from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.db.client import get_db, make_client

SUMS = ("framesIn", "framesDropped", "framesStale", "gaps", "echoes", "ttsChars", "ttsRetries", "sttLosses",
        "llmCalls", "inputTokens", "outputTokens", "evalCalls", "evalInputTokens", "evalOutputTokens")
PEAKS = ("peakInputQueue", "peakOutputQueue", "maxLoopLagMs")


async def totals(db) -> dict:
    out = dict.fromkeys((*SUMS, *PEAKS))  # null until something reported it
    attempts = evaluation_retries = 0
    async for attempt in db["attempts"].find({}, {"usage": 1, "evaluation.tries": 1}):
        attempts += 1
        evaluation_retries += max(0, attempt.get("evaluation", {}).get("tries", 0) - 1)
        usage = attempt.get("usage", {})
        for key in SUMS:
            if key in usage:
                out[key] = (out[key] or 0) + usage[key]
        for key in PEAKS:
            if key in usage:
                out[key] = usage[key] if out[key] is None else max(out[key], usage[key])
    overrides = 0
    async for decision in db["decisions"].find({}, {"overrides": 1}):
        overrides += len(decision.get("overrides", []))
    return {"attempts": attempts, "evaluationRetries": evaluation_retries, "criterionOverrides": overrides,
            "sttAudioSeconds": None if out["framesIn"] is None else round(out["framesIn"] * 0.032, 1),
            "providerSpend": None, **out}


async def main() -> None:
    settings = get_settings()
    client = make_client(settings)
    try:
        print(json.dumps(await totals(get_db(client, settings)), indent=2))
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())

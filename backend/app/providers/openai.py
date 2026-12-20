"""The interviewer decision model: one bounded Responses API call. No tools, retries or storage.

Failures carry a fixed local code only, never provider messages or content.
"""

from __future__ import annotations

import asyncio

import httpx

from app.interview.prompts import SYSTEM_INSTRUCTION
from app.providers import usage

URL = "https://api.openai.com/v1/responses"
MAX_OUTPUT_TOKENS = 800
# Mirrors the form checks in `interview.validate`, so fewer proposals are thrown away.
QUESTION_RULES = (
    "Used only when action is probe, otherwise empty. Exactly one question of at most 35 words, ending with "
    "a question mark. Ask about one thing only: never join a second question with 'and' or 'or'. Build it "
    "from the candidate's own details. Do not name a fix, technique or concept the candidate has not said, "
    "including 'mitigate' or the words of the gap code, because that gives away the answer.")
GAP_RULES = (
    "The one entry of allowedGaps that the candidate's own words have not addressed. Null when they already "
    "address it, even in different words, or when allowedGaps is empty.")
ACTION_RULES = (
    "probe only when a listed gap is still missing. When the answer is sufficient or no listed gap is "
    "missing, choose next or close, whichever is permitted. Never probe what the candidate already explained.")


class DecisionError(Exception):
    """`timeout`, `throttled`, `unavailable`, `refused`, `incomplete` or `invalid`."""


def response_schema(*, criterion_id: str, actions: list[str], gaps: list[str], turn_ids: list[str]) -> dict:
    intents = ["answer", "repeat", "clarify", "skip", "end", "unclear", "off_topic", "correction"]
    props = {
        "intent": {"type": "string", "enum": intents},
        "criterionId": {"type": "string", "enum": [criterion_id]},
        "gapCode": {"type": ["string", "null"], "enum": [*gaps, None], "description": GAP_RULES},
        "action": {"type": "string", "enum": actions, "description": ACTION_RULES},
        "proposedQuestion": {"type": "string", "description": QUESTION_RULES},
        "supportTurnIds": {"type": "array", "items": {"type": "string", **({"enum": turn_ids} if turn_ids else {})}},
    }
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


class OpenAIDecider:
    def __init__(self, http: httpx.AsyncClient, api_key: str, model: str):
        self._http, self._key, self._model = http, api_key, model

    async def decide(self, payload: str, schema: dict, *, timeout_s: float) -> str:
        """The model's raw JSON text. The caller parses and validates it."""
        return await respond(self._http, self._key, model=self._model, instructions=SYSTEM_INSTRUCTION,
                             payload=payload, name="interview_decision", schema=schema,
                             max_output_tokens=MAX_OUTPUT_TOKENS, timeout_s=timeout_s)


async def respond(http: httpx.AsyncClient, key: str, *, model: str, instructions: str, payload: str,
                  name: str, schema: dict, max_output_tokens: int, timeout_s: float) -> str:
    """One stored-nowhere, tool-free structured request. Each call is its own context."""
    try:
        async with asyncio.timeout(timeout_s):
            response = await http.post(
                URL, headers={"Authorization": "Bearer " + key}, timeout=timeout_s,
                json={"model": model, "store": False, "instructions": instructions,
                      "input": payload, "max_output_tokens": max_output_tokens,
                      "text": {"format": {"type": "json_schema", "name": name,
                                          "strict": True, "schema": schema}}})
        if response.status_code == 429:
            raise DecisionError("throttled")
        response.raise_for_status()
        body = response.json()
    except (TimeoutError, httpx.TimeoutException):
        raise DecisionError("timeout") from None
    except (httpx.HTTPError, ValueError):
        raise DecisionError("unavailable") from None
    try:
        spent = body.get("usage") or {}  # counted even when the answer is unusable
        usage.add(llmCalls=1, inputTokens=spent.get("input_tokens"), outputTokens=spent.get("output_tokens"))
        if body.get("status") != "completed":
            raise DecisionError("incomplete")
        parts = [part for item in body.get("output", []) if item.get("type") == "message"
                 for part in item.get("content", [])]
        if any(part.get("type") == "refusal" for part in parts):
            raise DecisionError("refused")
        texts = [part["text"] for part in parts if part.get("type") == "output_text"]
    except (AttributeError, KeyError, TypeError):
        raise DecisionError("invalid") from None
    if len(texts) != 1:
        raise DecisionError("invalid")
    return texts[0]


class OfflineDecider:
    """Fixture mode: no network. Every decision falls back to the reviewed bank."""

    async def decide(self, payload: str, schema: dict, *, timeout_s: float) -> str:
        raise DecisionError("unavailable")

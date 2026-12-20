"""The Responses API adapter against a mock transport. No network."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.interview.prompts import SYSTEM_INSTRUCTION
from app.providers.openai import (
    DecisionError,
    OfflineDecider,
    OpenAIDecider,
    response_schema,
)

SCHEMA = response_schema(criterion_id="c", actions=["next"], gaps=[], turn_ids=["t"])


def completed(*parts, status="completed"):
    return {"status": status, "output": [{"type": "message", "content": list(parts)}]}


async def decide(handler, timeout_s=1.0):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        return await OpenAIDecider(http, "test-key", "test-model").decide("data", SCHEMA, timeout_s=timeout_s)


async def test_request_is_strict_tool_free_and_not_stored():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=completed({"type": "output_text", "text": "{}"}))

    assert await decide(handler) == "{}"
    [body] = seen
    assert body["store"] is False and "tools" not in body and body["instructions"] == SYSTEM_INSTRUCTION
    assert body["text"]["format"]["strict"] is True and body["input"] == "data"
    assert SCHEMA["required"] == ["intent", "criterionId", "gapCode", "action", "proposedQuestion", "supportTurnIds"]


@pytest.mark.parametrize(("response", "code"), [
    (httpx.Response(429, json={}), "unavailable"),
    (httpx.Response(200, text="not json"), "unavailable"),
    (httpx.Response(200, json=completed(status="incomplete")), "incomplete"),
    (httpx.Response(200, json=completed({"type": "refusal", "refusal": "no"})), "refused"),
    (httpx.Response(200, json=completed()), "invalid"),
])
async def test_failures_carry_only_a_local_code(response, code):
    with pytest.raises(DecisionError) as error:
        await decide(lambda request: response)
    assert str(error.value) == code


async def test_timeout():
    async def slow(request):
        await asyncio.sleep(1)

    with pytest.raises(DecisionError, match="timeout"):
        await decide(slow, timeout_s=0.05)


async def test_fixture_mode_never_calls_out():
    with pytest.raises(DecisionError, match="unavailable"):
        await OfflineDecider().decide("data", SCHEMA, timeout_s=1)


def test_schema_has_no_empty_enum():
    schema = response_schema(criterion_id="c", actions=["next"], gaps=[], turn_ids=[])
    assert schema["properties"]["supportTurnIds"]["items"] == {"type": "string"}

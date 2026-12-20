"""Citations, redaction, scoring and the model request shape. No database, no network."""

from __future__ import annotations

import json

import httpx
import pytest

from app.evaluation import citations, grader, scoring, verifier
from app.evaluation.worker import OpenAIModel, config_hash
from tests.evaluation.support import ANSWER, FULL


def test_reference_answer_offsets():
    assert citations.locate(ANSWER, "five minutes") == (30, 42)
    assert ANSWER[30:42] == "five minutes"


def test_offsets_count_code_points_not_utf16_units():
    text = "First \U0001F680 I profile."
    start, end = citations.locate(text, "profile")
    assert (start, end) == (10, 17) and text[start:end] == "profile"


@pytest.mark.parametrize("quote", ["ten minutes", "", "   ", "the"])
def test_unmatched_empty_and_repeated_quotes_are_rejected(quote):
    assert citations.locate("the price and the cache", quote) is None


def test_redaction_keeps_offsets_and_cannot_be_quoted():
    text = "My name is Priya Raman, mail priya@example.test or +91 98765 43210. The TTL is 300 seconds."
    masked = citations.redact(text, ("Priya",))
    assert len(masked) == len(text)
    for secret in ("Priya", "Raman", "example.test", "98765"):
        assert secret not in masked
    assert "The TTL is 300 seconds." in masked
    assert masked.index("TTL") == text.index("TTL")
    assert citations.locate(text, masked[11:22]) is None


def ratings(*levels):
    weights = (4000, 3500, 2500)
    return [{"weightBp": w, "status": "insufficient_evidence" if level is None else "supported", "level": level}
            for w, level in zip(weights, levels, strict=True)]


def test_scores_come_from_code():
    assert scoring.score(ratings(2, 3, 1)) == (10000, 70.0)
    assert scoring.score(ratings(2, 3, None)) == (7500, None)
    assert scoring.score(ratings(0, 0, 0)) == (10000, 0.0)
    assert scoring.score(ratings(3, 3, 3)) == (10000, 100.0)


def test_instructions_are_the_published_templates():
    assert grader.INSTRUCTION.startswith("Apply only the supplied, prepublished job anchors")
    assert grader.INSTRUCTION.endswith("Return the structured result.")
    assert verifier.INSTRUCTION.endswith("Do not generate replacement quotes.")


def test_hash_changes_with_model_and_rubric():
    base = config_hash("a", FULL["criteria"])
    assert base == config_hash("a", FULL["criteria"]) and base != config_hash("b", FULL["criteria"])
    changed = [{**FULL["criteria"][0], "weightBp": 1}, *FULL["criteria"][1:]]
    assert base != config_hash("a", changed)


def test_outputs_are_strict():
    good = {"ratings": [{"criterionId": "c", "status": "supported", "level": 1, "claims": [], "gaps": [],
                         "followUp": None}]}
    grader.Grades.model_validate_json(json.dumps(good))
    for change in ({"level": 4}, {"level": "1"}, {"confidence": 0.9}, {"status": "passed"}):
        with pytest.raises(ValueError):
            grader.Grades.model_validate_json(json.dumps({"ratings": [{**good["ratings"][0], **change}]}))


@pytest.mark.parametrize("name", ["Grades", "Verdicts"])
async def test_each_request_is_separate_strict_and_not_stored(name):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await OpenAIModel(http, "test-key", "test-model", 5).ask("payload", name) == "{}"
    [body] = seen
    assert body["store"] is False and body["input"] == "payload" and "tools" not in body
    assert body["instructions"] == (grader if name == "Grades" else verifier).INSTRUCTION
    schema = body["text"]["format"]["schema"]
    assert body["text"]["format"]["strict"] is True and schema["additionalProperties"] is False
    for definition in schema["$defs"].values():
        assert definition["additionalProperties"] is False
        assert set(definition["required"]) == set(definition["properties"])


def test_an_uncertain_term_counts_only_once_it_was_confirmed():
    def turn(number, speaker, kind, parent, text, flags=()):
        return {"_id": str(number), "ordinal": number, "speaker": speaker, "kind": kind, "text": text,
                "parentTurnId": parent, "flags": list(flags), "supersedesId": None}

    criterion = FULL["criteria"][0]
    disputed = [turn(1, "interviewer", "core", None, criterion["coreQuestion"]),
                turn(2, "candidate", "answer", "1", "Fifty seconds.", ["unconfirmed_term"]),
                turn(3, "interviewer", "core", None, FULL["criteria"][1]["coreQuestion"]),
                turn(4, "candidate", "answer", "3", "Cursor pagination.")]
    unsettled = citations.material(FULL["criteria"], disputed, [], [])
    assert set(unsettled.answers) == {"4"}  # moving on does not confirm it
    asked_again = [*disputed[:2], turn(3, "interviewer", "clarification", "1", "Did you say fifty?"),
                   turn(4, "candidate", "answer", "3", "Yes, fifty.")]
    assert set(citations.material(FULL["criteria"], asked_again, [], []).answers) == {"2", "4"}

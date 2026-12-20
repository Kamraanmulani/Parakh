import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from app.api.contracts import ROUTES
from app.api.handlers import HANDLERS
from app.config import Settings
from app.export_contracts import ROOT, artifacts, orphans
from app.main import create_app
from app.models import contracts as m
from app.voice.protocol import CLIENT, SERVER, parse_event, validate_frame

FILES = artifacts()
ENTRIES = json.loads(FILES["fixtures/manifest.json"])["entries"]
BY_PATH = [e for e in ENTRIES if "path" in e]
ROUTE = {r[2]: r for r in ROUTES}


def load(path):
    return json.loads(FILES["fixtures/" + path])


def model_for(entry):
    if "operationId" in entry:
        return ROUTE[entry["operationId"]][4 if entry["direction"] == "request" else 5]
    return getattr(m, entry["model"])


def check_body(operation, status, body):
    TypeAdapter(ROUTE[operation][5] if status < 300 else m.Error).validate_json(json.dumps(body))


def test_export_snapshot_and_determinism():
    assert FILES == artifacts()
    for name, data in FILES.items():
        assert (ROOT / name).read_bytes() == data, name
    assert orphans(FILES) == []


def test_export_is_identical_across_processes():
    done = subprocess.run([sys.executable, "-m", "app.export_contracts", "--check"],
                          cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr


def test_openapi_operations_and_browser_headers():
    schema = json.loads(FILES["openapi.json"])
    operations = [op for path in schema["paths"].values() for op in path.values()]
    assert {op["operationId"] for op in operations} == set(ROUTE) | {"getLiveness", "getReadiness"}
    assert len(operations) == len(ROUTE) + 2
    assert all(p.startswith("/api/v1/") and p.count("/api/v1") == 1 for p in schema["paths"])
    headers = {p["name"] for op in operations for p in op.get("parameters", []) if p["in"] == "header"}
    assert headers == {"X-CSRF-Token", "Idempotency-Key"}  # Origin is set by the browser itself
    assert "discriminator" in CLIENT.json_schema() and "discriminator" in SERVER.json_schema()
    assert "discriminator" in TypeAdapter(m.Report).json_schema()


@pytest.mark.parametrize("entry", [e for e in BY_PATH if e["valid"]], ids=lambda e: e["path"])
def test_valid_fixture(entry):
    path = entry["path"]
    data = FILES["fixtures/" + path]
    if path.endswith(".pcm"):
        validate_frame(data, **{k: entry[k] for k in ("direction", "identity", "number", "final")})
    elif path.startswith("voice/"):
        parse_event(data.decode(), direction=entry["direction"])
    elif path.startswith("screens/"):
        screen = json.loads(data)
        for item in screen["responses"]:
            check_body(item["operationId"], item["status"], item["body"])
        for item in screen["events"]:
            parse_event(json.dumps(item), direction="server")
    else:
        TypeAdapter(model_for(entry)).validate_json(data)


@pytest.mark.parametrize("entry", [e for e in BY_PATH if not e["valid"]], ids=lambda e: e["path"])
def test_invalid_fixture_is_rejected(entry):
    path = entry["path"]
    data = FILES["fixtures/" + path]
    with pytest.raises(ValueError):  # ValidationError is a ValueError
        if path.endswith(".pcm"):
            validate_frame(data, **{k: entry[k] for k in ("direction", "identity", "number", "final")})
        elif entry["model"] in ("client", "server"):
            parse_event(data.decode(), direction=entry["model"])
        else:
            TypeAdapter(getattr(m, entry["model"])).validate_json(data)


def test_required_coverage():
    paths = {e["path"] for e in BY_PATH}
    assert {e.get("status") for e in ENTRIES} >= {200, 201, 202, 204, 401, 403, 404, 409, 410, 422, 429, 500, 503}
    for direction, union in (("client", CLIENT), ("server", SERVER)):
        for kind in union.json_schema()["discriminator"]["mapping"]:
            assert f"voice/{direction}-{kind}.json" in paths
    for status in m.Status.__args__:
        assert any(load(p)["responses"] and any(r["body"].get("status") == status for r in load(p)["responses"])
                   for p in paths if p.startswith("screens/")), status
    assert load("screens/room/ai_speaking.json")["responses"][0]["body"]["activePrompt"]
    for name in ("listRoles", "listAttempts", "listTurns", "listInvitations"):
        assert load(f"http/{name}.response.json")["items"] and load(f"http/{name}.empty.json")["items"] == []


def test_report_fixtures_are_consistent():
    turns = {t["turnId"]: t for t in load("http/listTurns.response.json")["items"]}
    ready, review = load("reports/ReadyReport.json"), load("reports/ReviewReport.json")
    for report in (ready, review):
        for rating in report["ratings"]:
            for claim in rating["claims"]:
                for ev in claim["evidence"]:
                    assert turns[ev["turnId"]]["speaker"] == "candidate"
                    assert turns[ev["turnId"]]["text"][ev["startCp"]:ev["endCp"]] == ev["quote"]
    weighted = sum(r["weightBp"] * r["level"] for r in ready["ratings"])
    assert ready["overall"] == round(100 * weighted / 30000, 2) == 70.0
    assert review["coverageBp"] == 7500 and review["overall"] is None
    first = ready["ratings"][0]["claims"][0]["evidence"][0]
    assert (first["startCp"], first["endCp"], first["quote"]) == (30, 42, "five minutes")
    assert any(ord(ch) > 0xFFFF for t in turns.values() for ch in t["text"])


def test_envelope_and_projection_negatives():
    snapshot = load("http/getCandidateSnapshot.response.json")
    for private in ("ratings", "reasonCode", "reviewerId", "criteria"):
        with pytest.raises(ValidationError):
            m.CandidateSnapshot.model_validate({**snapshot, private: []})
    with pytest.raises(ValidationError):
        m.CandidateSnapshot.model_validate({k: v for k, v in snapshot.items() if k != "consent"})
    with pytest.raises(ValidationError):
        CLIENT.validate_python(load("voice/server-answer.committed.json"))
    with pytest.raises(ValueError):
        parse_event(" " * 16385, direction="client")


def test_placeholders_fail_closed(monkeypatch):
    monkeypatch.delitem(HANDLERS, "getAnalytics")  # every route is built now: stand one up as unbuilt
    local = create_app(Settings(_env_file=None, app_env="local", provider_mode="fixture"))
    with TestClient(local) as client:
        assert client.get("/api/v1/analytics").status_code == 503
    nonlocal_app = create_app(Settings(_env_file=None, app_env="test", mongodb_db="gnani_interviewer_test"))
    with TestClient(nonlocal_app) as client:
        assert client.get("/api/v1/analytics").status_code == 404
        assert client.get("/api/v1/health/live").status_code == 200
    assert "/api/v1/analytics" not in nonlocal_app.openapi()["paths"]
    assert "/api/v1/roles" in nonlocal_app.openapi()["paths"]  # implemented routes mount everywhere

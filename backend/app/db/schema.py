"""Collections, validators and indexes (backend.md "MongoDB records"). Applied idempotently."""

from __future__ import annotations

from pymongo import ASCENDING as A
from pymongo import IndexModel
from pymongo.asynchronous.database import AsyncDatabase


def _schema(required: list[str], **props: dict) -> dict:
    return {"$jsonSchema": {"bsonType": "object", "required": ["_id", *required],
                            "properties": {"_id": {"bsonType": "string"}, **props}}}


S, D, N = {"bsonType": "string"}, {"bsonType": "date"}, {"bsonType": ["int", "long"]}

# name -> (validator or None, indexes)
COLLECTIONS: dict[str, tuple[dict | None, list[IndexModel]]] = {
    "recruiters": (_schema(["login", "passwordHash", "workspaceId", "active"], login=S, workspaceId=S),
                   [IndexModel([("login", A)], name="login_unique", unique=True)]),
    "sessions": (_schema(["tokenDigest", "audience", "expiresAt"], tokenDigest=S, audience=S, expiresAt=D),
                 [IndexModel([("tokenDigest", A)], name="tokenDigest_unique", unique=True),
                  IndexModel([("ticketDigest", A)], name="ticketDigest_unique_partial", unique=True,
                             partialFilterExpression={"ticketDigest": {"$type": "string"}}),
                  IndexModel([("expiresAt", A)], name="expiresAt_ttl", expireAfterSeconds=0),
                  IndexModel([("attemptId", A)], name="attemptId")]),
    "roles": (_schema(["workspaceId", "createdAt"], workspaceId=S, createdAt=D),
              [IndexModel([("workspaceId", A), ("createdAt", A)], name="workspaceId_createdAt")]),
    "invitations": (_schema(["digest", "roleId", "expiresAt"], digest=S, roleId=S, expiresAt=D),
                    [IndexModel([("digest", A)], name="digest_unique", unique=True),
                     IndexModel([("roleId", A), ("expiresAt", A)], name="roleId_expiresAt")]),
    "attempts": (_schema(["workspaceId", "status", "createdAt"], workspaceId=S, status=S, createdAt=D),
                 [IndexModel([("invitationId", A)], name="invitationId_unique_partial", unique=True,
                             partialFilterExpression={"invitationId": {"$type": "string"}}),
                  IndexModel([("status", A), ("deadlineAt", A)], name="status_deadlineAt"),
                  IndexModel([("workspaceId", A), ("createdAt", A)], name="workspaceId_createdAt"),
                  IndexModel([("purgeAt", A)], name="purgeAt"),
                  IndexModel([("evaluation.state", A), ("evaluation.runAfter", A), ("evaluation.claimUntil", A)],
                             name="evaluation_queue")]),
    "turns": (_schema(["attemptId", "ordinal", "sourceKey"], attemptId=S, ordinal=N, sourceKey=S),
              [IndexModel([("attemptId", A), ("ordinal", A)], name="attempt_ordinal_unique", unique=True),
               IndexModel([("attemptId", A), ("sourceKey", A)], name="attempt_sourceKey_unique", unique=True)]),
    "events": (_schema(["attemptId", "seq", "eventId"], attemptId=S, seq=N, eventId=S),
               [IndexModel([("attemptId", A), ("seq", A)], name="attempt_seq_unique", unique=True),
                IndexModel([("attemptId", A), ("eventId", A)], name="attempt_eventId_unique", unique=True),
                IndexModel([("workspaceId", A), ("at", A)], name="workspaceId_at"),
                IndexModel([("attemptId", A), ("turnId", A)], name="attempt_turnId")]),
    "reports": (_schema(["snapshotId", "configHash"], snapshotId=S, configHash=S),
                [IndexModel([("snapshotId", A), ("configHash", A)], name="snapshot_config_unique", unique=True)]),
    "decisions": (_schema(["reportId", "revision"], reportId=S, revision=N),
                  [IndexModel([("reportId", A), ("revision", A)], name="report_revision_unique", unique=True)]),
    "request_keys": (_schema(["principal", "route", "key", "expiresAt"], principal=S, route=S, key=S, expiresAt=D),
                     [IndexModel([("principal", A), ("route", A), ("key", A)], name="principal_route_key_unique", unique=True),
                      IndexModel([("expiresAt", A)], name="expiresAt_ttl", expireAfterSeconds=0)]),
    "audit": (None, [IndexModel([("at", A)], name="at")]),
    "capacity": (None, []),
    "schema_versions": (None, []),
}


# Optional lifecycle fields are validated when present; creation/transition routes
# will make them mandatory at their respective later-slice commit boundaries.
def object_schema(required, **properties):
    return {"bsonType": "object", "required": required, "properties": properties}


attempt = COLLECTIONS["attempts"][0]["$jsonSchema"]["properties"]
attempt.update(
    status={"enum": ["awaiting_consent", "setup", "live", "completed", "declined", "withdrawn"]},
    suppressed={"bsonType": "bool"}, purgeAt=D,
    captureGaps={"bsonType": "array", "maxItems": 1000, "items": S},
    consent=object_schema(["noticeVersion", "choice", "decidedAt"], noticeVersion=S,
                          choice={"enum": ["accept", "decline"]}, decidedAt=D, retainAudio={"enum": [False]}),
    consentHistory={"bsonType": "array", "maxItems": 32, "items": {"bsonType": "object"}},
    snapshot=object_schema(["snapshotId", "roleId", "finalSeq", "turnIds", "digest"],
                           snapshotId=S, roleId=S, finalSeq={**N, "minimum": 0},
                           turnIds={"bsonType": "array", "maxItems": 1000, "items": S}, digest=S),
    evaluation=object_schema(["state", "tries", "runAfter"],
        state={"enum": ["queued", "running", "done", "failed", "cancelled"]},
        tries={**N, "minimum": 0, "maximum": 3}, runAfter=D, claimUntil=D, claimId=S, configHash=S),
)
COLLECTIONS["capacity"] = ({"$jsonSchema": object_schema(
    ["_id", "seats", "spentUnits"], _id={"enum": ["demo"]},
    seats={"bsonType": "array", "maxItems": 1000, "items": object_schema(
        ["attemptId", "epoch", "expiresAt"], attemptId=S, epoch={**N, "minimum": 0}, expiresAt=D)},
    spentUnits={**N, "minimum": 0})}, [])
COLLECTIONS["events"][0]["$jsonSchema"]["properties"]["telemetry"] = {
    "bsonType": "object", "additionalProperties": False,
    "properties": {key: {"bsonType": ["int", "long", "double", "null"], "minimum": 0, "maximum": 86400000}
                   for key in ("endpointMs", "sttMs", "decisionMs", "llmFirstTokenMs", "ttsFirstAudioMs",
                               "bufferMs", "audibleMs", "interruptMs", "resumeMs")}}


async def ensure_schema(db: AsyncDatabase) -> dict[str, list[str]]:
    existing = set(await db.list_collection_names())
    out: dict[str, list[str]] = {}
    for name, (validator, indexes) in COLLECTIONS.items():
        if name not in existing:
            kw = {"validator": validator, "validationLevel": "strict", "validationAction": "error"} if validator else {}
            await db.create_collection(name, **kw)
        elif validator:
            await db.command("collMod", name, validator=validator, validationLevel="strict", validationAction="error")
        out[name] = list(await db[name].create_indexes(indexes)) if indexes else []
    return out

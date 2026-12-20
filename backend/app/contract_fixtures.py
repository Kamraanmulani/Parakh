"""Fictional, internally consistent contract fixtures for the frontend and for tests.

Every JSON body is validated by its wire model while it is built, so an example can never drift
from the contract. Invalid examples live under invalid/ and are marked `valid: false`.
"""
import json
import struct
from uuid import NAMESPACE_URL, uuid5

from pydantic import TypeAdapter

from app.api.contracts import ROUTES
from app.domain import notice
from app.models import contracts as m
from app.voice.protocol import CLIENT, SERVER

ROUTE = {route[2]: route for route in ROUTES}


def uid(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, "gnani-fixture:" + name))


def at(minute: int, second: int = 0) -> str:
    return f"2026-12-19T12:{minute:02d}:{second:02d}Z"


def shape(model, value):
    """Validate as JSON (how it arrives on the wire) and return the canonical dump."""
    adapter = TypeAdapter(model)
    return adapter.dump_python(adapter.validate_json(json.dumps(value)), mode="json", by_alias=True)


ROLE, SHORT_ROLE, COPY_ROLE = uid("role"), uid("role-short"), uid("role-copy")
ATTEMPT, SNAPSHOT, REPORT, INVITATION = uid("attempt"), uid("snapshot"), uid("report"), uid("invitation")
CLIENT_ID, REVIEWER = uid("client"), uid("reviewer")
CACHE, API, UI = uid("criterion-cache"), uid("criterion-api"), uid("criterion-ui")
T_OPEN, T_CORE, T_ANSWER, T_PROBE, T_STALE = (uid(f"turn-{n}") for n in ("open", "core", "answer", "probe", "stale"))
T_API_Q, T_API_A, T_UI_Q, T_UI_A, T_UI_FIX = (uid(f"turn-{n}") for n in ("api-q", "api-a", "ui-q", "ui-a", "ui-fix"))

CORE_Q = "A cache entry has a five-minute TTL. What can a reader see that is wrong?"
PROBE_Q = "What happens if the price changes one minute after the cache refresh?"
ANSWER = "The price cache expires every five minutes."
STALE = "If the price changes during those five minutes, buyers may still see the old price until expiry."
API_Q = "How would you keep a paginated list endpoint stable for clients?"
API_A = "I would use cursor pagination, stable ordering and consistent status codes, plus versioning and idempotency keys."
UI_Q = "A React list of 5,000 rows feels slow. How do you find the cause?"
UI_A = "First I add React.memo everywhere \U0001F680 and hope it helps."
UI_FIX = "Sorry, to correct that: I would profile first and only then memoize the rows that rerender."

ANCHORS = {
    CACHE: ["Claims a TTL guarantees fresh data.", "Names expiry only.", "Explains the stale window.",
            "Adds mitigation and its trade-off."],
    API: ["No consistent model.", "Basic routes only.", "Consistent resources and pagination.",
          "Adds versioning and idempotency trade-offs."],
    UI: ["No technique.", "Names techniques only.", "Measures, then applies a targeted fix.",
         "Adds trade-offs and regressions."],
}
CRITERIA = [(CACHE, "Cache correctness", 4000, CORE_Q), (API, "API reliability", 3500, API_Q),
            (UI, "Frontend state", 2500, UI_Q)]

role_input = shape(m.RoleInput, {
    "title": "Full-stack engineer", "level": "senior", "locale": "en-IN",
    "description": "Fictional screen for caching, API design and React performance.", "budgetS": 1200,
    "criteria": [{"name": name, "weightBp": weight, "anchors": ANCHORS[cid], "probeLimit": 1, "coreQuestion": question,
                  "probes": [{"gapCode": "STALE_READ_WINDOW", "text": PROBE_Q}] if cid == CACHE else []}
                 for cid, name, weight, question in CRITERIA]})


def question_ids(cid):
    return [uid("question-" + cid)] + ([uid("probe-" + cid)] if cid == CACHE else [])


role_detail = shape(m.RoleDetail, {**role_input, "roleId": ROLE, "criteria": [
    {**c, "criterionId": cid, "questionIds": question_ids(cid)}
    for c, (cid, *_) in zip(role_input["criteria"], CRITERIA, strict=True)]})


def role_summary(role_id, title, budget, minute):
    return {"roleId": role_id, "title": title, "budgetS": budget, "createdAt": at(minute)}


def page(model, items, cursor=None):
    return shape(m.Page[model], {"items": items, "nextCursor": cursor})


NOTICE = shape(m.Notice, notice.build("v1", 7, "hiring-help@example.test").model_dump(mode="json"))


def receipt(choice, status):
    return shape(m.ConsentReceipt, {"attemptId": ATTEMPT, "choice": choice, "decidedAt": at(1),
                                    "noticeVersion": "v1", "status": status})


def prompt(turn, text, kind, delivery):
    return {"turnId": turn, "text": text, "kind": kind, "delivery": delivery}


ALLOWED = {"awaiting_consent": ["accept", "decline"], "setup": ["start", "withdraw"],
           "live": ["resume", "finish", "withdraw"], "completed": ["withdraw"]}


def snapshot(status, **changes):
    base = {"attemptId": ATTEMPT, "status": status,
            "role": {"title": "Full-stack engineer", "level": "senior", "locale": "en-IN", "budgetS": 1200},
            "notice": NOTICE, "consent": None, "serverNow": at(1), "epoch": 0, "lastSeq": 0, "deadlineAt": None,
            "activePrompt": None, "lastCommittedTurnId": None, "allowedActions": ALLOWED.get(status, []),
            "endedAt": None}
    if status == "setup":
        base["consent"] = receipt("accept", "setup")
    elif status == "declined":
        base.update(consent=receipt("decline", "declined"), endedAt=at(1))
    elif status in ("live", "completed", "withdrawn"):
        base.update(consent=receipt("accept", "setup"), serverNow=at(4), epoch=1, lastSeq=11,
                    deadlineAt=at(22), lastCommittedTurnId=T_ANSWER,
                    activePrompt=prompt(T_PROBE, PROBE_Q, "probe", "started") if status == "live" else None,
                    endedAt=None if status == "live" else at(18))
    return shape(m.CandidateSnapshot, {**base, **changes})


def turn(turn_id, ordinal, speaker, kind, text, parent=None, delivery=None, flags=(), supersedes=None):
    return {"turnId": turn_id, "ordinal": ordinal, "speaker": speaker, "kind": kind, "parentTurnId": parent,
            "text": text, "startMs": ordinal * 9000, "endMs": ordinal * 9000 + 7000,
            "delivery": delivery, "flags": list(flags), "supersedesId": supersedes}


TURNS = [
    turn(T_OPEN, 1, "interviewer", "opening", "Hello, I am an AI interviewer. Let us begin.", delivery="complete"),
    turn(T_CORE, 2, "interviewer", "core", CORE_Q, delivery="complete"),
    turn(T_ANSWER, 3, "candidate", "answer", ANSWER, T_CORE),
    turn(T_PROBE, 4, "interviewer", "probe", PROBE_Q, T_ANSWER, "interrupted"),
    turn(T_STALE, 5, "candidate", "answer", STALE, T_PROBE),
    turn(T_API_Q, 6, "interviewer", "core", API_Q, delivery="complete"),
    turn(T_API_A, 7, "candidate", "answer", API_A, T_API_Q),
    turn(T_UI_Q, 8, "interviewer", "core", UI_Q, delivery="complete"),
    turn(T_UI_A, 9, "candidate", "answer", UI_A, T_UI_Q),
    turn(T_UI_FIX, 10, "candidate", "correction", UI_FIX, T_UI_Q, flags=["correction"], supersedes=T_UI_A),
]
TEXT = {t["turnId"]: t["text"] for t in TURNS}


def evidence(turn_id, quote):
    start = TEXT[turn_id].index(quote)  # Python str offsets are Unicode code points
    ordinal = next(t["ordinal"] for t in TURNS if t["turnId"] == turn_id)
    return {"turnId": turn_id, "startCp": start, "endCp": start + len(quote), "quote": quote,
            "startMs": ordinal * 9000, "endMs": ordinal * 9000 + 7000, "flags": []}


def rating(cid, level, claim, sources, gaps=(), follow_up=None):
    name, weight = next((n, w) for c, n, w, _ in CRITERIA if c == cid)
    return {"criterionId": cid, "name": name, "weightBp": weight, "anchors": ANCHORS[cid],
            "status": "insufficient_evidence" if level is None else "supported", "level": level,
            "claims": [] if level is None else [{"key": claim[0], "text": claim[1],
                                                 "evidence": [evidence(*s) for s in sources]}],
            "gaps": list(gaps), "followUp": follow_up}


RATINGS = [
    rating(CACHE, 2, ("stale-window", "Explains that readers can see an old price until expiry."),
           [(T_ANSWER, "five minutes"), (T_STALE, "buyers may still see the old price until expiry")]),
    rating(API, 3, ("stable-pagination", "Describes cursor pagination with versioning and idempotency."),
           [(T_API_A, "cursor pagination"), (T_API_A, "versioning and idempotency keys")]),
    rating(UI, 1, ("profile-first", "Corrects the answer to profile before memoizing."),
           [(T_UI_FIX, "profile first")], gaps=["No trade-off or regression check described."]),
]
ACTIONS = [{"turnId": T_PROBE, "criterionId": CACHE, "reasonCode": "PROBE_STALE_READ",
            "gapCode": "STALE_READ_WINDOW", "remainingS": 940}]
DECISION = shape(m.Decision, {
    "revision": 1, "outcome": "rescreen", "reason": "Cache answer is solid; frontend depth needs another look.",
    "overrides": [{"criterionId": UI, "level": 2, "reason": "The correction shows a measured approach."}],
    "reviewerId": REVIEWER, "createdAt": at(40)})


def report(status, ratings=RATINGS, decisions=(), overall=70.0):
    covered = sum(r["weightBp"] for r in ratings if r["status"] == "supported")
    model = m.ReadyReport if status == "ready" else m.ReviewReport
    return shape(model, {
        "attemptId": ATTEMPT, "reportId": REPORT, "snapshotId": SNAPSHOT, "status": status, "roleVersionId": ROLE,
        "transcriptVersion": "t1", "modelId": "fixture-model", "promptVersion": "eval-v1", "coverageBp": covered,
        "overall": overall, "ratings": ratings, "actions": ACTIONS, "decisions": list(decisions),
        "revision": len(decisions)})


MISSING_UI = rating(UI, None, None, [], gaps=["The last answer was lost before it was saved."],
                    follow_up="How would you find the cause of a slow 5,000-row React list?")
READY = report("ready")
REVIEW = report("needs_review", RATINGS[:2] + [MISSING_UI], overall=None)
PENDING = shape(m.PendingReport, {"attemptId": ATTEMPT, "status": "pending", "retryAfterMs": 3000})
FAILED = shape(m.FailedReport, {"attemptId": ATTEMPT, "status": "failed", "code": "EVALUATION_FAILED",
                                "message": "Automatic evaluation failed. Review the transcript manually."})


def summary(alias, status, report_status, decision=None, minute=0):
    started = status in ("live", "completed", "withdrawn")
    return {"attemptId": ATTEMPT if minute == 0 else uid("attempt-" + alias), "roleId": ROLE,
            "title": "Full-stack engineer", "candidateAlias": alias, "status": status, "reportStatus": report_status,
            "startedAt": at(2) if started else None,
            "endedAt": at(18) if status in ("completed", "declined", "withdrawn") else None, "decision": decision}


ATTEMPTS = [summary("Candidate A", "completed", "ready", "rescreen"),
            summary("Candidate B", "completed", "needs_review", minute=1),
            summary("Candidate C", "completed", "pending", minute=2),
            summary("Candidate D", "completed", "failed", minute=3),
            summary("Candidate E", "live", None, minute=4),
            summary("Candidate F", "awaiting_consent", None, minute=5),
            summary("Candidate G", "setup", None, minute=6),
            summary("Candidate H", "declined", None, minute=7),
            summary("Candidate I", "withdrawn", None, minute=8)]


def invitation(status, alias, attempt=None):
    return {"invitationId": INVITATION if status == "active" else uid("invitation-" + status), "candidateAlias": alias,
            "status": status, "expiresAt": "2026-12-20T12:00:00Z", "attemptId": attempt}


INVITATIONS = [invitation("active", "Candidate A"), invitation("redeemed", "Candidate B", ATTEMPT),
               invitation("revoked", "Candidate C"), invitation("expired", None)]
CREATED = shape(m.InvitationCreated, {**invitation("active", "Candidate A"),
                                      "shareUrl": "http://localhost:3000/join#invite=fixture-not-a-secret"})


def timing(turn_id, trace, outcome, *values):
    keys = ("endpointMs", "sttMs", "decisionMs", "llmFirstTokenMs", "ttsFirstAudioMs", "bufferMs",
            "audibleMs", "interruptMs", "resumeMs")
    return {"turnId": turn_id, "traceId": trace, "outcome": outcome, **dict(zip(keys, values, strict=True))}


TIMINGS = shape(m.Timings, {"attemptId": ATTEMPT, "providerMode": "fixture", "turns": [
    timing(T_CORE, "trace-1", "ok", 800, 310, 620, 280, 240, 80, 1750, None, None),
    timing(T_PROBE, "trace-2", "slow", 1500, 900, 2400, 1700, 610, 100, 4900, 180, None),
    timing(T_API_Q, "trace-3", "resumed", 800, None, None, None, 260, 80, None, None, 3200),
    timing(None, "trace-4", "llm_timeout", 800, 330, None, None, None, None, None, None, None)]})


def aggregate(count, p50, p95, missing=0, timeouts=0):
    return {"count": count, "p50": p50, "p95": p95, "missing": missing, "timeouts": timeouts}


ANALYTICS = shape(m.Analytics, {
    "from": "2026-12-18T12:00:00Z", "to": "2026-12-19T12:00:00Z", "providerMode": "fixture", "active": 1,
    "completed": 4, "abandoned": 1, "abandonmentReasons": {"disconnected": 1}, "coverageBp": 9167,
    "repeatCount": 2, "interruptCount": 3, "falseInterruptCount": 1, "reconnectAttempts": 2,
    "reconnectSuccesses": 2, "endpointErrors": 0, "throttles": 0, "queueAgeMs": 1200, "failedJobs": 1,
    "audibleMs": aggregate(12, 1750, 4900, 1, 1), "interruptMs": aggregate(3, 180, 240),
    "resumeMs": aggregate(2, 3200, 4100)})
EMPTY_ANALYTICS = shape(m.Analytics, {
    **ANALYTICS, "active": 0, "completed": 0, "abandoned": 0, "abandonmentReasons": {}, "coverageBp": None,
    "repeatCount": 0, "interruptCount": 0, "falseInterruptCount": 0, "reconnectAttempts": 0,
    "reconnectSuccesses": 0, "queueAgeMs": None, "failedJobs": 0,
    **{k: aggregate(0, None, None) for k in ("audibleMs", "interruptMs", "resumeMs")}})


def session(audience, authenticated, attempt=None):
    csrf = "fixture-csrf" if authenticated or audience == "bootstrap" else None
    return shape(m.Session, {"audience": audience, "authenticated": authenticated, "csrfToken": csrf,
                             "attemptId": attempt, "expiresAt": at(59) if csrf else None})


def error(code, message, retryable=False, fields=()):
    return shape(m.Error, {"code": code, "message": message, "retryable": retryable,
                           "requestId": "fixture-request", "fields": list(fields)})


# filename suffix -> (status, body)
ERRORS = {
    "401": (401, error("SESSION_EXPIRED", "Sign in again.")),
    "403": (403, error("CSRF_FAILED", "Refresh the page and try again.")),
    "403-consent": (403, error("CONSENT_REQUIRED", "Accept the notice before continuing.")),
    "404": (404, error("NOT_FOUND", "Not found.")),
    "409": (409, error("STALE_EPOCH", "This session moved on. Reload it.")),
    "409-takeover": (409, error("TAKEOVER_REQUIRED", "The interview is open in another tab.")),
    "409-notice": (409, error("STALE_NOTICE", "The notice changed. Read it again.")),
    "409-revision": (409, error("REVISION_CONFLICT", "Another decision was saved first.")),
    "409-idempotency": (409, error("IDEMPOTENCY_KEY_REUSED", "This request key was used for different input.")),
    "410": (410, error("INVITATION_INVALID", "This link is no longer available.")),
    "422": (422, error("VALIDATION_ERROR", "Invalid request.",
                       fields=[{"path": "body.criteria", "message": "Weights must total 10000."}])),
    "429": (429, error("RATE_LIMITED", "Too many attempts. Try again shortly.", True)),
    "500": (500, error("INTERNAL", "Something went wrong.", True)),
    "503": (503, error("DRAINING", "The service is restarting. Retry shortly.", True)),
}

REQUESTS = {
    "login": {"login": "reviewer@example.test", "password": "fixture-only-password"},
    "logout": {"audience": "recruiter"},
    "publishRole": role_input,
    "createInvitation": {"candidateAlias": "Candidate A", "expiresAt": "2026-12-20T12:00:00Z"},
    "revokeInvitation": {},
    "exchangeInvitation": {"secret": "fixture-not-a-secret"},
    "recordConsent": {"noticeVersion": "v1", "choice": "accept", "retainAudio": False},
    "issueVoiceTicket": {"deviceReady": True, "lastEpoch": 0, "clientId": CLIENT_ID, "takeover": False},
    "finishAttempt": {"epoch": 1},
    "withdrawAttempt": {},
    "recordDecision": {"outcome": "rescreen", "reason": DECISION["reason"], "overrides": DECISION["overrides"],
                       "expectedRevision": 0, "acknowledgeGaps": True},
}

RESPONSES = {
    "getSession": session("bootstrap", False),
    "login": session("recruiter", True),
    "listRoles": page(m.RoleSummary, [role_summary(ROLE, "Full-stack engineer", 1200, 0),
                                      role_summary(SHORT_ROLE, "Cache correctness (2 min demo)", 120, 0)]),
    "getRole": role_detail,
    "publishRole": shape(m.RoleCreated, {"roleId": ROLE, "criteria": [
        {"criterionId": cid, "questionIds": question_ids(cid)} for cid, *_ in CRITERIA]}),
    "listInvitations": page(m.Invitation, INVITATIONS),
    "createInvitation": CREATED,
    "exchangeInvitation": shape(m.Exchanged, {"attemptId": ATTEMPT, "csrfToken": "fixture-csrf", "notice": NOTICE}),
    "getCandidateSnapshot": snapshot("live"),
    "recordConsent": receipt("accept", "setup"),
    "issueVoiceTicket": shape(m.Ticket, {"ticket": "fixture-only", "expiresAt": at(1, 30), "expectedEpoch": 0}),
    "finishAttempt": shape(m.Completed, {"attemptId": ATTEMPT, "status": "completed", "endedAt": at(18)}),
    "withdrawAttempt": shape(m.Withdrawn, {"attemptId": ATTEMPT, "status": "withdrawn"}),
    "listAttempts": page(m.AttemptSummary, ATTEMPTS),
    "getReport": READY,
    "listTurns": page(m.Turn, TURNS),
    "recordDecision": DECISION,
    "getAnalytics": ANALYTICS,
    "getTimings": TIMINGS,
}

# name -> (operationId, body), additional successful responses
VARIANTS = {
    "getSession.recruiter": ("getSession", session("recruiter", True)),
    "getSession.candidate": ("getSession", session("candidate", True, ATTEMPT)),
    "getSession.expired": ("getSession", session("candidate", False)),
    "createInvitation.replay": ("createInvitation", shape(m.InvitationCreated, {**CREATED, "shareUrl": None})),
    "listRoles.empty": ("listRoles", page(m.RoleSummary, [])),
    "listRoles.copy": ("listRoles", page(m.RoleSummary, [
        role_summary(COPY_ROLE, "Full-stack engineer (copy)", 1200, 30)], "fixture-cursor")),
    "listInvitations.empty": ("listInvitations", page(m.Invitation, [])),
    "listAttempts.empty": ("listAttempts", page(m.AttemptSummary, [])),
    "listTurns.empty": ("listTurns", page(m.Turn, [])),
    "getAnalytics.empty": ("getAnalytics", EMPTY_ANALYTICS),
    "getTimings.empty": ("getTimings", shape(m.Timings, {**TIMINGS, "turns": []})),
}

MEDIA = {"encoding": "pcm16le", "channels": 1, "inputHz": 16000, "inputSamples": 512,
         "outputHz": 24000, "outputSamples": 480}


def event(adapter, kind, body, seq=1, epoch=1, **extra):
    value = {"v": 1, "type": kind, "id": uid(f"event-{kind}-{seq}"), "attempt": ATTEMPT, "epoch": epoch,
             "seq": seq, "ack": 0 if epoch == 0 else 10, "body": body, **extra}
    parsed = adapter.validate_json(json.dumps(value))
    return adapter.dump_python(parsed, mode="json", exclude_unset=True)


def client(kind, body, seq=1, **extra):
    return event(CLIENT, kind, body, seq, **extra)


def server(kind, body, seq=1, **extra):
    return event(SERVER, kind, body, seq, **extra)


PLAYBACK = {"generation": 4, "playedSamples": 24000, "state": "playing"}
CLIENT_EVENTS = {
    "hello": client("hello", {"ticket": "fixture-only", "clientId": CLIENT_ID}, epoch=0),
    "speech.start": client("speech.start", {"streamId": 1, "sampleIndex": 16000}, 2),
    "speech.stop": client("speech.stop", {"streamId": 1, "sampleIndex": 80000}, 3),
    "mute": client("mute", {"muted": True}, 4),
    "repeat": client("repeat", {"turnId": T_PROBE}, 5),
    "clarify": client("clarify", {"turnId": T_PROBE}, 6),
    "skip": client("skip", {"turnId": T_PROBE}, 7),
    "interrupt": client("interrupt", {"generation": 4, "playedSamples": 12000, "source": "speech"}, 8),
    "playback.progress": client("playback.progress", PLAYBACK, 9),
    "playback.end": client("playback.end", {**PLAYBACK, "playedSamples": 48000, "state": "ended"}, 10),
    "telemetry": client("telemetry", {"turnId": T_PROBE, "generation": 4, "audibleMs": 1750, "bufferMs": 80}, 11),
    "pong": client("pong", {"nonce": "fixture-nonce"}, 12),
}

READY_BODY = {"epoch": 1, "serverNow": at(2), "deadlineAt": at(22), "lastSeq": 1, "lastCommittedTurnId": None,
              "activePrompt": prompt(T_CORE, CORE_Q, "core", "planned"), "streamId": 1, "media": MEDIA}
COMMITTED = {"turnId": T_ANSWER, "promptTurnId": T_CORE, "segmentIds": ["seg-1", "seg-2"], "text": ANSWER,
             "startMs": 27000, "endMs": 34000}
SERVER_EVENTS = {
    "ready": server("ready", READY_BODY),
    "question": server("question", {"turnId": T_PROBE, "text": PROBE_Q, "kind": "probe"}, 2, eventSeq=12),
    "audio.begin": server("audio.begin", {"turnId": T_PROBE, "generation": 4}, 3),
    "audio.end": server("audio.end", {"turnId": T_PROBE, "generation": 4}, 4),
    "audio.cancel": server("audio.cancel", {"generation": 4, "reason": "interrupted"}, 5),
    "caption.partial": server("caption.partial", {"segmentId": "seg-1", "text": "The price cache"}, 6),
    "caption.final": server("caption.final", {"segmentId": "seg-1", "text": ANSWER}, 7),
    "answer.committed": server("answer.committed", COMMITTED, 8, eventSeq=11),
    "time.warning": server("time.warning", {"remainingS": 30, "scope": "session"}, 9),
    "recover": server("recover", {"code": "SPEECH_GAP", "message": "Part of the answer was lost. Please repeat it.",
                                  "action": "repeat"}, 10),
    "ping": server("ping", {"nonce": "fixture-nonce"}, 11),
    "draining": server("draining", {"retryAfterMs": 1000}, 12),
    "error": server("error", error("SPEECH_UNAVAILABLE", "Speech service is unavailable.", True), 13),
    "completed": server("completed", {"attemptId": ATTEMPT, "status": "completed", "endedAt": at(18)}, 14,
                        eventSeq=20),
}


def recover(action, code, message):
    return server("recover", {"code": code, "message": message, "action": action}, 10)


EVENT_VARIANTS = {
    "server-answer.committed.truncated": server("answer.committed", {**COMMITTED, "truncated": True}, 8, eventSeq=11),
    "server-recover.replay": recover("replay", "PLAYBACK_LOST", "Replaying the question."),
    "server-recover.device": recover("device", "NO_AUDIO", "Check the microphone."),
    "server-recover.reconnect": recover("reconnect", "STREAM_RESET", "Reconnect to continue."),
    "server-recover.confirm_end": recover("confirm_end", "END_REQUESTED", "Do you want to end the interview?"),
    "server-recover.rescreen": recover("rescreen", "SPEECH_UNAVAILABLE", "We could not continue. Ask for a rescreen."),
    "server-time.warning.topic": server("time.warning", {"remainingS": 15, "scope": "topic"}, 9),
}


def response(operation, body=None, status=None):
    return {"operationId": operation, "status": status or ROUTE[operation][6],
            "body": RESPONSES[operation] if body is None else body}


def failure(operation, name):
    status, body = ERRORS[name]
    return {"operationId": operation, "status": status, "body": body}


def screen(responses=(), events=(), **ui):
    return {"responses": list(responses), "events": list(events), "ui": ui}


def screens():
    """Every surface state in frontend.md "Design handoff". `ui` holds browser-only facts."""
    live = response("getCandidateSnapshot")
    opening = server("question", {"turnId": T_OPEN, "text": TURNS[0]["text"], "kind": "opening"}, 2)
    speaking = [SERVER_EVENTS["question"], SERVER_EVENTS["audio.begin"]]

    def snap(status):
        return response("getCandidateSnapshot", snapshot(status))

    def rep(body):
        return response("getReport", body)

    return {
        "dashboard": {
            "loading": screen(pending=True),
            "empty": screen([response("listRoles", page(m.RoleSummary, [])),
                             response("listAttempts", page(m.AttemptSummary, []))]),
            "seeded": screen([response("listRoles"), response("listAttempts")]),
            "validation_error": screen([failure("publishRole", "422")]),
            "saving": screen(pending=True, operationId="publishRole"),
            "published": screen([response("publishRole"), response("getRole")]),
            "new_copy": screen([response("listRoles", VARIANTS["listRoles.copy"][1])]),
            "invitations": screen([response("listInvitations")]),
            "invitation_created": screen([response("createInvitation")]),
            "invitation_replay": screen([response("createInvitation", VARIANTS["createInvitation.replay"][1])]),
            "copy_failed": screen([response("createInvitation")], clipboard="denied"),
            "session_expired": screen([failure("listRoles", "401")]),
        },
        "join": {
            "fresh_link": screen([response("getSession"), response("exchangeInvitation")]),
            "unavailable": screen([failure("exchangeInvitation", "410")]),
            "awaiting_consent": screen([snap("awaiting_consent")]),
            "stale_notice": screen([failure("recordConsent", "409-notice")]),
            "declined": screen([snap("declined")]),
            "setup": screen([snap("setup")], device="untested"),
            "blocked_device": screen([snap("setup")], device="permission_denied"),
            "device_test": screen([snap("setup")], device="testing", meterLevel=0.4),
            "ready": screen([snap("setup"), response("issueVoiceTicket")], device="ready"),
            "resume": screen([live], device="ready"),
            "takeover": screen([failure("issueVoiceTicket", "409-takeover")]),
        },
        "room": {
            "opening": screen([snap("setup")], [SERVER_EVENTS["ready"], opening]),
            "ai_speaking": screen([live], speaking, playout="playing"),
            "candidate_speaking": screen([live], [SERVER_EVENTS["caption.partial"]], capture="listening", speech=True),
            "listening": screen([live], capture="listening", speech=False),
            "thinking": screen([live], [SERVER_EVENTS["answer.committed"]], awaitingPrompt=True),
            "interrupted": screen([live], speaking + [SERVER_EVENTS["audio.cancel"]], playout="interrupted"),
            "muted": screen([live], capture="muted"),
            "silence": screen([live], capture="listening", silentForS=20),
            "time_warning": screen([live], [SERVER_EVENTS["time.warning"]]),
            "offline": screen([live], online=False, unconfirmed="withdraw"),
            "reconnecting": screen([live], [SERVER_EVENTS["draining"]], transport="reconnecting"),
            "exit_confirmation": screen([live], [EVENT_VARIANTS["server-recover.confirm_end"]], dialog="end"),
            "device_lost": screen([live], [EVENT_VARIANTS["server-recover.device"]], capture="unavailable"),
            "completed": screen([snap("completed")], [SERVER_EVENTS["completed"]]),
        },
        "receipt": {s: screen([snap(s)]) for s in ("completed", "declined", "withdrawn")},
        "review": {
            "pending": screen([rep(PENDING)]),
            "failed": screen([rep(FAILED)]),
            "insufficient_evidence": screen([rep(REVIEW)]),
            "scored": screen([rep(READY), response("listTurns")]),
            "focused_citation": screen([rep(READY), response("listTurns")], focus=evidence(T_ANSWER, "five minutes")),
            "corrected_answer": screen([rep(READY), response("listTurns")], focus=evidence(T_UI_FIX, "profile first")),
            "decision_history": screen([rep(report("ready", decisions=[DECISION]))]),
            "decision_conflict": screen([failure("recordDecision", "409-revision"),
                                         rep(report("ready", decisions=[DECISION]))]),
        },
        "metrics": {
            "loading": screen(pending=True),
            "slow_turn": screen([response("getAnalytics"), response("getTimings")], focusTurnId=T_PROBE),
            "timeout_and_missing": screen([response("getTimings")], focusTraceId="trace-4"),
            "empty": screen([response("getAnalytics", EMPTY_ANALYTICS)]),
            "unavailable": screen([failure("getAnalytics", "503")]),
        },
    }


def binary():
    """name -> (bytes, manifest facts). PCM is a quiet synthetic ramp, never real speech."""
    def pcm(size):
        return struct.pack(f"<{size // 2}h", *[(i % 64) - 32 for i in range(size // 2)])

    cases = (("input", 1024, 1, True, "input", False), ("output", 960, 1, True, "output", False),
             ("output-final", 240, 1, True, "output", True), ("stale-generation", 960, 0, False, "output", False),
             ("malformed", 3, 1, False, "output", False), ("short-input", 1022, 1, False, "input", False))
    return {name: (struct.pack("!II", stream, 0) + (b"\0\0\0" if name == "malformed" else pcm(size)),
                   {"valid": valid, "direction": direction, "identity": 1, "number": 0, "final": final})
            for name, size, stream, valid, direction, final in cases}


def invalid_json():
    """name -> (target model or voice direction, payload that must be rejected)."""
    def rows(change):
        return {**role_input, "criteria": [{**role_input["criteria"][0], **change}, *role_input["criteria"][1:]]}

    committed = SERVER_EVENTS["answer.committed"]
    mute = CLIENT_EVENTS["mute"]
    no_evidence = {**RATINGS[0], "claims": []}
    wrong_range = json.loads(json.dumps(READY))
    wrong_range["ratings"][0]["claims"][0]["evidence"][0]["endCp"] += 1
    return {
        "role-weights": ("RoleInput", rows({"weightBp": 3999})),
        "role-three-anchors": ("RoleInput", rows({"anchors": ANCHORS[CACHE][:3]})),
        "role-string-weight": ("RoleInput", rows({"weightBp": "4000"})),
        "consent-retain-audio": ("ConsentInput", {**REQUESTS["recordConsent"], "retainAudio": True}),
        "ticket-device-not-ready": ("TicketInput", {**REQUESTS["issueVoiceTicket"], "deviceReady": False}),
        "ticket-numeric-boolean": ("TicketInput", {**REQUESTS["issueVoiceTicket"], "deviceReady": 1}),
        "decision-blank-reason": ("DecisionInput", {**REQUESTS["recordDecision"], "reason": "   "}),
        "snapshot-leaks-rubric": ("CandidateSnapshot", {**snapshot("live"), "criteria": []}),
        "report-supported-without-evidence": ("ReadyReport", {**READY, "ratings": [no_evidence, *RATINGS[1:]]}),
        "report-score-on-review": ("ReviewReport", {**REVIEW, "overall": 75.0}),
        "report-evidence-range": ("ReadyReport", wrong_range),
        "voice-bad-version": ("client", {**mute, "v": 2}),
        "voice-unknown-type": ("client", {**mute, "type": "shout"}),
        "voice-unknown-field": ("client", {**mute, "body": {"muted": True, "text": "x"}}),
        "voice-string-boolean": ("client", {**mute, "body": {"muted": "yes"}}),
        "voice-wrong-direction": ("client", SERVER_EVENTS["ping"]),
        "voice-zero-seq": ("client", {**mute, "seq": 0}),
        "voice-missing-event-seq": ("server", {k: v for k, v in committed.items() if k != "eventSeq"}),
        "voice-oversize": ("client", {**CLIENT_EVENTS["hello"], "body": {"ticket": "x" * 17000,
                                                                          "clientId": CLIENT_ID}}),
    }

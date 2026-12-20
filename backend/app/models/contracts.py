"""B02 wire models. Candidate projections deliberately contain no reviewer fields."""
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

ID = UUID
Date = AwareDatetime


def _real_bool(value):
    """Pydantic literals accept 1/0 for True/False; JSON booleans only here."""
    if not isinstance(value, bool):
        raise ValueError("must be a boolean")  # noqa: TRY004  (pydantic needs ValueError)
    return value


TrueOnly = Annotated[Literal[True], BeforeValidator(_real_bool)]
FalseOnly = Annotated[Literal[False], BeforeValidator(_real_bool)]
Level = Annotated[StrictInt, Field(ge=0, le=3)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
Count = Annotated[int, Field(ge=0, strict=True)]
Text = Annotated[str, Field(min_length=1, max_length=10000)]
Duration = Annotated[float, Field(ge=0, le=86400000, allow_inf_nan=False)]
Status = Literal["awaiting_consent", "setup", "live", "completed", "declined", "withdrawn"]
Kind = Literal["opening", "core", "probe", "clarification", "repeat", "closing"]
Delivery = Literal["planned", "started", "complete", "interrupted", "unknown"]
Audience = Literal["bootstrap", "candidate", "recruiter"]
Outcome = Literal["advance", "reject", "rescreen"]
ReportStatus = Literal["pending", "failed", "needs_review", "ready"]


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Empty(Wire):
    pass


class ErrorField(Wire):
    path: str
    message: str


class Error(Wire):
    code: str
    message: str
    retryable: StrictBool
    requestId: str
    fields: list[ErrorField] = Field(default_factory=list)


class Health(Wire):
    ok: StrictBool


class Session(Wire):
    audience: Audience
    authenticated: StrictBool
    csrfToken: str | None
    attemptId: ID | None
    expiresAt: Date | None


class Login(Wire):
    login: Text
    password: Text


class Logout(Wire):
    audience: Audience


class ProbeVariant(Wire):
    gapCode: Text
    text: Text


class Criterion(Wire):
    name: Text
    weightBp: Annotated[StrictInt, Field(gt=0, le=10000)]
    anchors: Annotated[list[Text], Field(min_length=4, max_length=4)]
    probeLimit: Annotated[StrictInt, Field(ge=0, le=2)]
    coreQuestion: Text
    probes: list[ProbeVariant] = Field(default_factory=list, max_length=20)


class RoleInput(Wire):
    title: Text
    level: Text
    locale: Text
    description: Text
    budgetS: Annotated[StrictInt, Field(ge=120, le=1200)]
    criteria: Annotated[list[Criterion], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def weights(self):
        if sum(c.weightBp for c in self.criteria) != 10000:
            raise ValueError("weights must total 10000")
        return self


class CriterionDetail(Criterion):
    criterionId: ID
    questionIds: list[ID] = Field(min_length=1)  # core first, then probes


class RoleDetail(RoleInput):
    roleId: ID
    criteria: list[CriterionDetail] = Field(min_length=1, max_length=10)


class CreatedCriterion(Wire):
    criterionId: ID
    questionIds: list[ID]


class RoleCreated(Wire):
    roleId: ID
    criteria: list[CreatedCriterion]


class RoleSummary(Wire):
    roleId: ID
    title: str
    budgetS: int
    createdAt: Date


T = TypeVar("T")


class Page(Wire, Generic[T]):  # noqa: UP046 -- Pydantic generic specialization shared by tooling
    items: list[T]
    nextCursor: str | None


class InvitationInput(Wire):
    candidateAlias: str | None = None
    expiresAt: Date | None = None


class Invitation(Wire):
    invitationId: ID
    candidateAlias: str | None
    status: Literal["active", "redeemed", "revoked", "expired"]
    expiresAt: Date
    attemptId: ID | None


class InvitationCreated(Invitation):
    shareUrl: str | None


class Exchange(Wire):
    secret: Text


class Notice(Wire):
    noticeVersion: str
    text: str
    processors: list[str]
    retentionDays: int
    retainAudio: FalseOnly
    supportContact: str


class Exchanged(Wire):
    attemptId: ID
    csrfToken: str
    notice: Notice


class ConsentInput(Wire):
    noticeVersion: Text
    choice: Literal["accept", "decline"]
    retainAudio: FalseOnly


class ConsentReceipt(Wire):
    attemptId: ID
    choice: Literal["accept", "decline"]
    decidedAt: Date
    noticeVersion: str
    status: Status


class CandidateRole(Wire):
    title: str
    level: str
    locale: str
    budgetS: int


class Prompt(Wire):
    turnId: ID
    text: str
    kind: Kind
    delivery: Delivery


class CandidateSnapshot(Wire):
    attemptId: ID
    status: Status
    role: CandidateRole
    notice: Notice
    consent: ConsentReceipt | None
    serverNow: Date
    epoch: Count
    lastSeq: Count
    deadlineAt: Date | None
    activePrompt: Prompt | None
    lastCommittedTurnId: ID | None
    allowedActions: list[Literal["accept", "decline", "start", "resume", "finish", "withdraw"]]
    endedAt: Date | None


class TicketInput(Wire):
    deviceReady: TrueOnly
    lastEpoch: Count
    clientId: ID
    takeover: StrictBool


class Ticket(Wire):
    ticket: str
    expiresAt: Date
    expectedEpoch: Count


class Finish(Wire):
    epoch: Count


class Completed(Wire):
    attemptId: ID
    status: Literal["completed"]
    endedAt: Date


class Withdrawn(Wire):
    attemptId: ID
    status: Literal["withdrawn"]


class AttemptSummary(Wire):
    attemptId: ID
    roleId: ID
    title: str
    candidateAlias: str | None
    status: Status
    reportStatus: ReportStatus | None
    startedAt: Date | None
    endedAt: Date | None
    decision: Outcome | None


class Override(Wire):
    criterionId: ID
    level: Level
    reason: Reason


class DecisionInput(Wire):
    outcome: Outcome
    reason: Reason
    overrides: list[Override]
    expectedRevision: Count
    acknowledgeGaps: StrictBool


class Decision(Wire):
    revision: Count
    outcome: Outcome
    reason: str
    overrides: list[Override]
    reviewerId: ID
    createdAt: Date


class Evidence(Wire):
    turnId: ID
    startCp: Count
    endCp: Count
    quote: str
    startMs: Count | None
    endMs: Count | None
    flags: list[str]

    @model_validator(mode="after")
    def offsets(self):
        # Half-open Unicode code-point range: its length is the quote length.
        if self.endCp - self.startCp != len(self.quote) or not self.quote:
            raise ValueError("invalid evidence range")
        return self


class Claim(Wire):
    key: str
    text: str
    evidence: list[Evidence] = Field(min_length=1)


class Rating(Wire):
    criterionId: ID
    name: str
    weightBp: Annotated[StrictInt, Field(gt=0, le=10000)]
    anchors: list[str] = Field(min_length=4, max_length=4)
    status: Literal["supported", "insufficient_evidence"]
    level: Level | None
    claims: list[Claim]
    gaps: list[str]
    followUp: str | None

    @model_validator(mode="after")
    def support(self):
        if self.status == "supported" and (self.level is None or not self.claims):
            raise ValueError("supported rating requires level and evidence")
        if self.status == "insufficient_evidence" and self.level is not None:
            raise ValueError("missing evidence requires null level")
        return self


class Action(Wire):
    turnId: ID
    criterionId: ID
    reasonCode: str
    gapCode: str | None
    remainingS: Count


class Published(Wire):
    attemptId: ID
    reportId: ID
    snapshotId: ID
    roleVersionId: ID
    transcriptVersion: str
    modelId: str
    promptVersion: str
    coverageBp: Annotated[int, Field(ge=0, le=10000)]
    ratings: list[Rating]
    actions: list[Action]
    decisions: list[Decision]
    revision: Count

    @model_validator(mode="after")
    def coverage(self):
        if not self.ratings or len({r.criterionId for r in self.ratings}) != len(self.ratings):
            raise ValueError("report requires distinct criterion ratings")
        if sum(r.weightBp for r in self.ratings) != 10000:
            raise ValueError("report weights must total 10000")
        covered = sum(r.weightBp for r in self.ratings if r.status == "supported")
        if covered != self.coverageBp:
            raise ValueError("coverage must match supported ratings")
        return self


class ReadyReport(Published):
    status: Literal["ready"]
    coverageBp: Literal[10000]
    overall: Annotated[float, Field(ge=0, le=100)]


class ReviewReport(Published):
    status: Literal["needs_review"]
    overall: None


class PendingReport(Wire):
    attemptId: ID
    status: Literal["pending"]
    retryAfterMs: Count


class FailedReport(Wire):
    attemptId: ID
    status: Literal["failed"]
    code: str
    message: str


Report = Annotated[ReadyReport | ReviewReport | PendingReport | FailedReport, Field(discriminator="status")]


class Turn(Wire):
    turnId: ID
    ordinal: Count
    speaker: Literal["candidate", "interviewer"]
    kind: str
    parentTurnId: ID | None
    text: str
    startMs: Count | None
    endMs: Count | None
    delivery: Delivery | None
    flags: list[str]
    supersedesId: ID | None


class Timing(Wire):
    turnId: ID | None
    traceId: str
    outcome: str
    endpointMs: Duration | None
    sttMs: Duration | None
    decisionMs: Duration | None
    llmFirstTokenMs: Duration | None
    ttsFirstAudioMs: Duration | None
    bufferMs: Duration | None
    audibleMs: Duration | None
    interruptMs: Duration | None
    resumeMs: Duration | None


class Timings(Wire):
    attemptId: ID
    providerMode: Literal["fixture", "live"]
    turns: list[Timing]


class Aggregate(Wire):
    count: Count
    p50: Duration | None
    p95: Duration | None
    missing: Count
    timeouts: Count


class Analytics(Wire):
    from_: Date = Field(alias="from")
    to: Date
    providerMode: Literal["fixture", "live"]
    active: Count
    completed: Count
    abandoned: Count
    abandonmentReasons: dict[str, Count]
    coverageBp: Annotated[int, Field(ge=0, le=10000)] | None
    repeatCount: Count
    interruptCount: Count
    falseInterruptCount: Count
    reconnectAttempts: Count
    reconnectSuccesses: Count
    endpointErrors: Count
    throttles: Count
    queueAgeMs: Duration | None
    failedJobs: Count
    audibleMs: Aggregate
    interruptMs: Aggregate
    resumeMs: Aggregate

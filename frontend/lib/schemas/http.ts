// Runtime checks for every HTTP body. `contract-types.ts` fails the type check if these
// drift from the types generated from contracts/openapi.json.
import { z } from "zod";

const id = z.guid();
const date = z.iso.datetime({ offset: true });
const count = z.int().min(0);
const text = z.string().min(1).max(10000);
const reason = z.string().trim().min(1).max(10000);
const level = z.int().min(0).max(3);
const basisPoints = z.int().min(0).max(10000);
const weight = z.int().min(1).max(10000);
const duration = z.number().min(0).max(86_400_000);

const status = z.enum(["awaiting_consent", "setup", "live", "completed", "declined", "withdrawn"]);
const kind = z.enum(["opening", "core", "probe", "clarification", "repeat", "closing"]);
const delivery = z.enum(["planned", "started", "complete", "interrupted", "unknown"]);
const audience = z.enum(["bootstrap", "candidate", "recruiter"]);
const outcome = z.enum(["advance", "reject", "rescreen"]);
const reportStatus = z.enum(["pending", "failed", "needs_review", "ready"]);
const choice = z.enum(["accept", "decline"]);
const providerMode = z.enum(["fixture", "live"]);

export const ApiErrorBody = z.strictObject({
  code: z.string(),
  message: z.string(),
  retryable: z.boolean(),
  requestId: z.string(),
  fields: z.array(z.strictObject({ path: z.string(), message: z.string() })).optional(),
});

export const Health = z.strictObject({ ok: z.boolean() });

export const Session = z.strictObject({
  audience,
  authenticated: z.boolean(),
  csrfToken: z.string().nullable(),
  attemptId: id.nullable(),
  expiresAt: date.nullable(),
});

// Request bodies.
export const Empty = z.strictObject({});
export const Login = z.strictObject({ login: text, password: text });
export const Logout = z.strictObject({ audience });

const probe = z.strictObject({ gapCode: text, text });
const criterionShape = {
  name: text,
  weightBp: weight,
  anchors: z.array(text).length(4),
  probeLimit: z.int().min(0).max(2),
  coreQuestion: text,
  probes: z.array(probe).max(20).optional(),
};
const roleShape = {
  title: text,
  level: text,
  locale: text,
  description: text,
  budgetS: z.int().min(120).max(1200),
};
export const RoleInput = z
  .strictObject({ ...roleShape, criteria: z.array(z.strictObject(criterionShape)).min(1).max(10) })
  .refine((role) => role.criteria.reduce((sum, c) => sum + c.weightBp, 0) === 10000, {
    path: ["criteria"],
    message: "Weights must total 10000 basis points.",
  });

export const InvitationInput = z.strictObject({
  candidateAlias: z.string().nullable().optional(),
  expiresAt: date.nullable().optional(),
});
export const Exchange = z.strictObject({ secret: text });
export const ConsentInput = z.strictObject({ noticeVersion: text, choice, retainAudio: z.literal(false) });
export const TicketInput = z.strictObject({
  deviceReady: z.literal(true),
  lastEpoch: count,
  clientId: id,
  takeover: z.boolean(),
});
export const Finish = z.strictObject({ epoch: count });

const override = z.strictObject({ criterionId: id, level, reason });
export const DecisionInput = z.strictObject({
  outcome,
  reason,
  overrides: z.array(override),
  expectedRevision: count,
  acknowledgeGaps: z.boolean(),
});

// Responses.
export const RoleDetail = z.strictObject({
  ...roleShape,
  roleId: id,
  criteria: z
    .array(z.strictObject({ ...criterionShape, criterionId: id, questionIds: z.array(id).min(1) }))
    .min(1)
    .max(10),
});
export const RoleCreated = z.strictObject({
  roleId: id,
  criteria: z.array(z.strictObject({ criterionId: id, questionIds: z.array(id) })),
});
export const RoleSummary = z.strictObject({ roleId: id, title: z.string(), budgetS: z.int(), createdAt: date });

/** Cursor page `{items,nextCursor}`. */
export function page<T extends z.ZodType>(item: T) {
  return z.strictObject({ items: z.array(item), nextCursor: z.string().nullable() });
}

const invitationShape = {
  invitationId: id,
  candidateAlias: z.string().nullable(),
  status: z.enum(["active", "redeemed", "revoked", "expired"]),
  expiresAt: date,
  attemptId: id.nullable(),
};
export const Invitation = z.strictObject(invitationShape);
export const InvitationCreated = z.strictObject({ ...invitationShape, shareUrl: z.string().nullable() });

const notice = z.strictObject({
  noticeVersion: z.string(),
  text: z.string(),
  processors: z.array(z.string()),
  retentionDays: z.int(),
  retainAudio: z.literal(false),
  supportContact: z.string(),
});
export const Exchanged = z.strictObject({ attemptId: id, csrfToken: z.string(), notice });
export const ConsentReceipt = z.strictObject({
  attemptId: id,
  choice,
  decidedAt: date,
  noticeVersion: z.string(),
  status,
});
export const CandidateSnapshot = z.strictObject({
  attemptId: id,
  status,
  role: z.strictObject({ title: z.string(), level: z.string(), locale: z.string(), budgetS: z.int() }),
  notice,
  consent: ConsentReceipt.nullable(),
  serverNow: date,
  epoch: count,
  lastSeq: count,
  deadlineAt: date.nullable(),
  activePrompt: z.strictObject({ turnId: id, text: z.string(), kind, delivery }).nullable(),
  lastCommittedTurnId: id.nullable(),
  allowedActions: z.array(z.enum(["accept", "decline", "start", "resume", "finish", "withdraw"])),
  endedAt: date.nullable(),
});
export const Ticket = z.strictObject({ ticket: z.string(), expiresAt: date, expectedEpoch: count });
export const Completed = z.strictObject({ attemptId: id, status: z.literal("completed"), endedAt: date });
export const Withdrawn = z.strictObject({ attemptId: id, status: z.literal("withdrawn") });

export const AttemptSummary = z.strictObject({
  attemptId: id,
  roleId: id,
  title: z.string(),
  candidateAlias: z.string().nullable(),
  status,
  reportStatus: reportStatus.nullable(),
  startedAt: date.nullable(),
  endedAt: date.nullable(),
  decision: outcome.nullable(),
});

export const Decision = z.strictObject({
  revision: count,
  outcome,
  reason: z.string(),
  overrides: z.array(override),
  reviewerId: id,
  createdAt: date,
});

const evidence = z
  .strictObject({
    turnId: id,
    startCp: count,
    endCp: count,
    quote: z.string(),
    startMs: count.nullable(),
    endMs: count.nullable(),
    flags: z.array(z.string()),
  })
  // A half-open Unicode code-point range: its length is the quote's length.
  .refine((e) => e.quote !== "" && e.endCp - e.startCp === Array.from(e.quote).length, "Invalid evidence range.");

const rating = z
  .strictObject({
    criterionId: id,
    name: z.string(),
    weightBp: weight,
    anchors: z.array(z.string()).length(4),
    status: z.enum(["supported", "insufficient_evidence"]),
    level: level.nullable(),
    claims: z.array(z.strictObject({ key: z.string(), text: z.string(), evidence: z.array(evidence).min(1) })),
    gaps: z.array(z.string()),
    followUp: z.string().nullable(),
  })
  .refine(
    (r) => (r.status === "supported" ? r.level !== null && r.claims.length > 0 : r.level === null),
    "A supported rating needs a level and evidence; a missing one needs a null level.",
  );

const publishedShape = {
  attemptId: id,
  reportId: id,
  snapshotId: id,
  roleVersionId: id,
  transcriptVersion: z.string(),
  modelId: z.string(),
  promptVersion: z.string(),
  ratings: z.array(rating),
  actions: z.array(
    z.strictObject({
      turnId: id,
      criterionId: id,
      reasonCode: z.string(),
      gapCode: z.string().nullable(),
      remainingS: count,
    }),
  ),
  decisions: z.array(Decision),
  revision: count,
};

function coherent(report: { coverageBp: number; ratings: z.infer<typeof rating>[] }): boolean {
  const { ratings } = report;
  const total = ratings.reduce((sum, r) => sum + r.weightBp, 0);
  const covered = ratings.filter((r) => r.status === "supported").reduce((sum, r) => sum + r.weightBp, 0);
  return new Set(ratings.map((r) => r.criterionId)).size === ratings.length &&
    total === 10000 && covered === report.coverageBp;
}

export const ReadyReport = z
  .strictObject({
    ...publishedShape,
    status: z.literal("ready"),
    coverageBp: z.literal(10000),
    overall: z.number().min(0).max(100),
  })
  .refine(coherent, "Ratings, weights and coverage disagree.");
export const ReviewReport = z
  .strictObject({ ...publishedShape, status: z.literal("needs_review"), coverageBp: basisPoints, overall: z.null() })
  .refine(coherent, "Ratings, weights and coverage disagree.");
export const PendingReport = z.strictObject({ attemptId: id, status: z.literal("pending"), retryAfterMs: count });
export const FailedReport = z.strictObject({
  attemptId: id,
  status: z.literal("failed"),
  code: z.string(),
  message: z.string(),
});
export const Report = z.discriminatedUnion("status", [ReadyReport, ReviewReport, PendingReport, FailedReport]);

export const Turn = z.strictObject({
  turnId: id,
  ordinal: count,
  speaker: z.enum(["candidate", "interviewer"]),
  kind: z.string(),
  parentTurnId: id.nullable(),
  text: z.string(),
  startMs: count.nullable(),
  endMs: count.nullable(),
  delivery: delivery.nullable(),
  flags: z.array(z.string()),
  supersedesId: id.nullable(),
});

export const Timings = z.strictObject({
  attemptId: id,
  providerMode,
  turns: z.array(
    z.strictObject({
      turnId: id.nullable(),
      traceId: z.string(),
      outcome: z.string(),
      endpointMs: duration.nullable(),
      sttMs: duration.nullable(),
      decisionMs: duration.nullable(),
      llmFirstTokenMs: duration.nullable(),
      ttsFirstAudioMs: duration.nullable(),
      bufferMs: duration.nullable(),
      audibleMs: duration.nullable(),
      interruptMs: duration.nullable(),
      resumeMs: duration.nullable(),
    }),
  ),
});

const aggregate = z.strictObject({
  count,
  p50: duration.nullable(),
  p95: duration.nullable(),
  missing: count,
  timeouts: count,
});
export const Analytics = z.strictObject({
  from: date,
  to: date,
  providerMode,
  active: count,
  completed: count,
  abandoned: count,
  abandonmentReasons: z.record(z.string(), count),
  coverageBp: basisPoints.nullable(),
  repeatCount: count,
  interruptCount: count,
  falseInterruptCount: count,
  reconnectAttempts: count,
  reconnectSuccesses: count,
  endpointErrors: count,
  throttles: count,
  queueAgeMs: duration.nullable(),
  failedJobs: count,
  audibleMs: aggregate,
  interruptMs: aggregate,
  resumeMs: aggregate,
});

/** Success body per contract operation. `null` means 204 with no body. */
export const responses = {
  getSession: Session,
  login: Session,
  logout: null,
  listRoles: page(RoleSummary),
  getRole: RoleDetail,
  publishRole: RoleCreated,
  listInvitations: page(Invitation),
  createInvitation: InvitationCreated,
  revokeInvitation: null,
  exchangeInvitation: Exchanged,
  getCandidateSnapshot: CandidateSnapshot,
  recordConsent: ConsentReceipt,
  issueVoiceTicket: Ticket,
  finishAttempt: Completed,
  withdrawAttempt: Withdrawn,
  listAttempts: page(AttemptSummary),
  getReport: Report,
  listTurns: page(Turn),
  recordDecision: Decision,
  getAnalytics: Analytics,
  getTimings: Timings,
  getLiveness: Health,
  getReadiness: Health,
} as const;

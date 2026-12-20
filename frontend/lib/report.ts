// Reviewer views of a report. Nothing here scores: levels, coverage and overall come from the
// server. The one check made in the browser is that a quote really is where it claims to be.
import type { z } from "zod";
import { api, call, type Result } from "@/lib/api";
import { responses, type Report as ReportSchema, type Turn as TurnSchema } from "@/lib/schemas/http";

export type Report = z.infer<typeof ReportSchema>;
export type Published = Extract<Report, { status: "ready" | "needs_review" }>;
export type Rating = Published["ratings"][number];
export type Evidence = Rating["claims"][number]["evidence"][number];
export type Action = Published["actions"][number];
export type Decision = Published["decisions"][number];
export type Turn = z.infer<typeof TurnSchema>;

export const isPublished = (report: Report): report is Published =>
  report.status === "ready" || report.status === "needs_review";

/** Turns fetched around a citation; enough for the question before it and what followed. */
export const CONTEXT_TURNS = 10;

export function fetchReport(attemptId: string, signal?: AbortSignal): Promise<Result<Report>> {
  return call(responses.getReport, () =>
    api.GET("/api/v1/attempts/{id}/report", { params: { path: { id: attemptId } }, signal }),
  );
}

export function fetchTurns(
  attemptId: string,
  query: { snapshotId: string; aroundTurnId?: string; cursor?: string },
  signal?: AbortSignal,
) {
  return call(responses.listTurns, () =>
    api.GET("/api/v1/attempts/{id}/turns", {
      params: { path: { id: attemptId }, query: { ...query, limit: CONTEXT_TURNS } },
      signal,
    }),
  );
}

/** The quote split out of its turn, by code points, or null when it is not exactly there. */
export function highlight(text: string, evidence: Pick<Evidence, "startCp" | "endCp" | "quote">) {
  const points = Array.from(text);
  const { startCp, endCp, quote } = evidence;
  if (!quote || startCp < 0 || endCp <= startCp || endCp > points.length) return null;
  if (points.slice(startCp, endCp).join("") !== quote) return null;
  return { before: points.slice(0, startCp).join(""), quote, after: points.slice(endCp).join("") };
}

/** Why a citation cannot be shown, or null when the loaded turns support it. */
export function citationProblem(turns: Turn[], evidence: Evidence): string | null {
  const turn = turns.find((t) => t.turnId === evidence.turnId);
  if (!turn) return "The cited turn is not in this transcript.";
  if (turn.speaker !== "candidate") return "The cited turn was not spoken by the candidate.";
  if (!highlight(turn.text, evidence)) return "The quote is not at the cited position in the answer.";
  if (!turns.some((t) => t.turnId === turn.parentTurnId && t.speaker === "interviewer"))
    return "The question this answers is missing.";
  return null;
}

export function clock(ms: number | null): string {
  if (ms === null) return "time unknown";
  const s = Math.floor(ms / 1000);
  return `about ${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

const REASONS: Record<string, string> = {
  OPENING: "The interviewer greeted the candidate.",
  CORE: "The first prepared question for this skill.",
  PROBE_STALE_READ: "The answer mentioned expiry. The follow-up checks what happens before expiry.",
  COVERED_NEXT: "The answer was enough for this skill, so the interview moved on.",
  NO_GAP_NEXT: "No listed gap remained, so the interview moved on.",
  PROBE_CAP_NEXT: "The follow-up limit was reached, so the interview moved on.",
  RESERVE_NEXT_CORE: "Time was kept for the remaining skills.",
  SKIP_NEXT: "The candidate skipped, so the interview moved on.",
  TIME_CLOSE: "The interview time ran out.",
  REPEAT: "The candidate asked to hear the question again.",
  CLARIFY: "The candidate asked for the question to be explained.",
  REDIRECT: "The reply was off the question, so it was asked again.",
  CONFIRM_END: "The candidate asked to end, so the interviewer checked.",
  END_CONFIRMED: "The candidate confirmed ending the interview.",
};

/** Plain words for a recorded reason. Unknown codes are shown as they are, without a guess. */
export function reasonText(code: string): string {
  if (Object.hasOwn(REASONS, code)) return REASONS[code]!;
  if (code.startsWith("PROBE_")) return "A follow-up on a gap listed for this skill.";
  if (code.endsWith("_CAP_NEXT")) return "The repeat limit was reached, so the interview moved on.";
  return "Recorded reason.";
}

const FLAGS: Record<string, string> = {
  approximate_times: "Times are approximate",
  continuation: "Added after the next step",
  unconfirmed_term: "A term was not confirmed",
  cutoff: "Cut off",
  speech_gap: "Some audio was lost nearby",
  correction: "Corrects an earlier answer",
  superseded: "Corrected later",
  skipped: "Skipped",
};

export const flagText = (flag: string) => (Object.hasOwn(FLAGS, flag) ? FLAGS[flag]! : flag);

export const hasGaps = (report: Published) =>
  report.ratings.some((r) => r.status !== "supported" || r.gaps.length > 0);

export const OUTCOMES = {
  advance: { label: "Advance", help: "Move this candidate to the next round." },
  reject: { label: "Reject", help: "Stop the process for this role." },
  rescreen: { label: "Request another screen", help: "Offer another first-round interview." },
} as const;

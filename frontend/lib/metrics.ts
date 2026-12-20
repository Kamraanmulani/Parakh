// Reviewer views of recorded timings. Nothing here estimates: an unmeasured value stays
// "Unavailable", zero means zero, and overlapping stages are never added together.
import type { z } from "zod";
import { api, call } from "@/lib/api";
import { responses, type Analytics as AnalyticsSchema, type Timings as TimingsSchema } from "@/lib/schemas/http";

export type Analytics = z.infer<typeof AnalyticsSchema>;
export type Timings = z.infer<typeof TimingsSchema>;
export type Timing = Timings["turns"][number];
export type Aggregate = Analytics["audibleMs"];

export const WINDOWS = [
  { hours: 24, label: "Last 24 hours" },
  { hours: 72, label: "Last 3 days" },
  { hours: 168, label: "Last 7 days" }, // the most the service accepts
] as const;

export function fetchAnalytics(hours: number, signal?: AbortSignal) {
  const to = new Date();
  const from = new Date(to.getTime() - hours * 3_600_000);
  return call(responses.getAnalytics, () =>
    api.GET("/api/v1/analytics", { params: { query: { from: from.toISOString(), to: to.toISOString() } }, signal }),
  );
}

export function fetchTimings(attemptId: string, signal?: AbortSignal) {
  return call(responses.getTimings, () =>
    api.GET("/api/v1/attempts/{id}/timings", { params: { path: { id: attemptId } }, signal }),
  );
}

export function duration(ms: number | null): string {
  if (ms === null) return "Unavailable";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms / 60_000)} min`;
}

/** Each stage is one machine's own interval. They overlap, so they are only ever compared. */
export const STAGES = [
  { key: "endpointMs", label: "Endpoint", where: "server: end of speech to answer saved" },
  { key: "sttMs", label: "Final transcript", where: "server: end of speech to last final words" },
  { key: "decisionMs", label: "Decision", where: "server: choosing the next question" },
  { key: "ttsFirstAudioMs", label: "First voice audio", where: "server: synthesis start to first audio sent" },
  { key: "bufferMs", label: "Buffering", where: "browser: first audio received to first played" },
  { key: "audibleMs", label: "Audible wait", where: "browser: last speech to first played reply" },
  { key: "interruptMs", label: "Interruption", where: "browser: speech onset to silence" },
  { key: "resumeMs", label: "Recovery", where: "browser: connection back to resumed" },
] as const;

const OUTCOMES: Record<string, string> = {
  ok: "Completed",
  slow: "Slow reply",
  interrupted: "Interrupted",
  resumed: "After a reconnect",
  unplayed: "Never reported as played",
  no_response: "No reply",
  tts_failed: "Voice failed",
  llm_timeout: "Model timed out",
  llm_unavailable: "Model unavailable",
  llm_throttled: "Model throttled",
  llm_refused: "Model refused",
  llm_incomplete: "Model reply incomplete",
  llm_invalid: "Model reply unusable",
};

export const outcomeText = (code: string) => (Object.hasOwn(OUTCOMES, code) ? OUTCOMES[code]! : code);
export const failed = (code: string) => code === "no_response" || code === "tts_failed" || code.startsWith("llm_");

/** The row with the longest measured audible wait, or -1. Stages are never summed to guess one. */
export function slowest(turns: Timing[]): number {
  return turns.reduce((best, t, i) => {
    if (t.audibleMs === null) return best;
    return best < 0 || t.audibleMs > turns[best]!.audibleMs! ? i : best;
  }, -1);
}

export const TARGETS = { audibleMs: 2500, interruptMs: 250, resumeMs: 5000 } as const;
/** Below this a p95 is little more than the worst case. */
export const SMALL_SAMPLE = 20;

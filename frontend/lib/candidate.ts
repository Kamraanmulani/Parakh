// Candidate entry: one-time exchange, consent and withdrawal. The invitation secret is only ever
// passed through here; it is never stored.
import type { z } from "zod";
import { api, call, type Result } from "@/lib/api";
import { responses, type Exchanged } from "@/lib/schemas/http";
import { createSessions, sessions } from "@/lib/session";

type Sessions = ReturnType<typeof createSessions>;

/** The attempt bound to this browser's candidate cookie, or null. */
export async function boundAttempt(source: Sessions = sessions): Promise<Result<string | null>> {
  const result = await source.get("candidate");
  if (!result.ok) return result;
  return { ok: true, data: result.data.authenticated ? result.data.attemptId : null };
}

export function getSnapshot(id: string, signal?: AbortSignal) {
  return call(responses.getCandidateSnapshot, () =>
    api.GET("/api/v1/attempts/{id}", { params: { path: { id } }, signal }),
  );
}

/**
 * Redeems an invitation. `key` stays the same for every retry of one link. If the reply is lost,
 * a newly bound candidate session proves it worked, so nothing is sent twice.
 */
export async function exchange(
  secret: string,
  key: string,
  previous: string | null,
  client: typeof api = api,
  source: Sessions = sessions,
): Promise<Result<string>> {
  const csrf = await source.token("bootstrap");
  if (!csrf.ok) return csrf;
  const result: Result<z.infer<typeof Exchanged>> = await call(responses.exchangeInvitation, () =>
    client.POST("/api/v1/invitations/exchange", {
      params: { header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body: { secret },
    }),
  );
  if (result.ok) {
    source.adopt("candidate", result.data.csrfToken);
    return { ok: true, data: result.data.attemptId };
  }
  if (result.kind !== "api") {
    const bound = await boundAttempt(source);
    if (bound.ok && bound.data && bound.data !== previous) return { ok: true, data: bound.data };
  }
  return result;
}

export async function recordConsent(id: string, noticeVersion: string, choice: "accept" | "decline", key: string) {
  const csrf = await sessions.token("candidate");
  if (!csrf.ok) return csrf;
  return call(responses.recordConsent, () =>
    api.POST("/api/v1/attempts/{id}/consent", {
      params: { path: { id }, header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body: { noticeVersion, choice, retainAudio: false },
    }),
  );
}

export async function withdraw(id: string, key: string) {
  const csrf = await sessions.token("candidate");
  if (!csrf.ok) return csrf;
  return call(responses.withdrawAttempt, () =>
    api.POST("/api/v1/attempts/{id}/withdraw", {
      params: { path: { id }, header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body: {},
    }),
  );
}

/** Reads `#invite=<secret>` from an address fragment. */
export function inviteSecret(hash: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get("invite") || null;
}

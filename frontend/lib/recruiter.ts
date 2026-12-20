// Recruiter writes. Each one carries the in-memory CSRF token; creations also carry their key.
import type { z } from "zod";
import { api, call } from "@/lib/api";
import { responses, type DecisionInput, type InvitationInput, type RoleInput } from "@/lib/schemas/http";
import { sessions } from "@/lib/session";

export type RoleBody = z.infer<typeof RoleInput>;
export type InvitationBody = z.infer<typeof InvitationInput>;

export async function publishRole(body: RoleBody, key: string) {
  const csrf = await sessions.token("recruiter");
  if (!csrf.ok) return csrf;
  return call(responses.publishRole, () =>
    api.POST("/api/v1/roles", {
      params: { header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body: { ...body, criteria: body.criteria.map((c) => ({ ...c, probes: c.probes ?? [] })) },
    }),
  );
}

export async function createInvitation(roleId: string, body: InvitationBody, key: string) {
  const csrf = await sessions.token("recruiter");
  if (!csrf.ok) return csrf;
  return call(responses.createInvitation, () =>
    api.POST("/api/v1/roles/{id}/invitations", {
      params: { path: { id: roleId }, header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body,
    }),
  );
}

export async function revokeInvitation(id: string) {
  const csrf = await sessions.token("recruiter");
  if (!csrf.ok) return csrf;
  return call(responses.revokeInvitation, () =>
    api.POST("/api/v1/invitations/{id}/revoke", {
      params: { path: { id }, header: { "X-CSRF-Token": csrf.data } },
      body: {},
    }),
  );
}

export type DecisionBody = z.infer<typeof DecisionInput>;

export async function recordDecision(reportId: string, body: DecisionBody, key: string) {
  const csrf = await sessions.token("recruiter");
  if (!csrf.ok) return csrf;
  return call(responses.recordDecision, () =>
    api.POST("/api/v1/reports/{id}/decisions", {
      params: { path: { id: reportId }, header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
      body,
    }),
  );
}

// Every committed HTTP fixture against the runtime schemas. Voice events arrive with F06.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { z } from "zod";
import * as s from "../lib/schemas/http";

const read = (path: string) =>
  JSON.parse(readFileSync(new URL(`../../contracts/${path}`, import.meta.url), "utf8"));

interface Entry {
  path?: string;
  model?: string;
  operationId?: string;
  direction?: string;
  status?: number;
  valid: boolean;
}
const manifest: Entry[] = read("fixtures/manifest.json").entries;

const byModel: Record<string, z.ZodType> = {
  Error: s.ApiErrorBody, Health: s.Health, Login: s.Login, Logout: s.Logout, Empty: s.Empty,
  RoleInput: s.RoleInput, InvitationInput: s.InvitationInput, Exchange: s.Exchange,
  ConsentInput: s.ConsentInput, TicketInput: s.TicketInput, Finish: s.Finish, DecisionInput: s.DecisionInput,
  CandidateSnapshot: s.CandidateSnapshot, ReadyReport: s.ReadyReport, ReviewReport: s.ReviewReport,
  PendingReport: s.PendingReport, FailedReport: s.FailedReport,
};
const operations: Record<string, z.ZodType | null> = s.responses;

function schemaFor(entry: Entry): z.ZodType {
  const found =
    entry.status && entry.status >= 400 && entry.model === "Error"
      ? s.ApiErrorBody
      : (byModel[entry.model!] ?? operations[entry.model!]);
  if (!found) throw new Error(`no schema for ${entry.model} (${entry.path})`);
  return found;
}

const http = manifest.filter((e) => e.path && /^(fixtures\/)?(http|reports|invalid)\//.test(e.path))
  .filter((e) => !/invalid\/voice-/.test(e.path!));
const location = (path: string) => (path.startsWith("fixtures/") ? path : `fixtures/${path}`);

describe("contract fixtures", () => {
  it("covers valid and invalid files", () => {
    expect(http.filter((e) => e.valid).length).toBeGreaterThan(50);
    expect(http.filter((e) => !e.valid).length).toBeGreaterThan(9);
  });

  it.each(http.map((e) => [e.path!, e] as const))("%s", (path, entry) => {
    expect(schemaFor(entry).safeParse(read(location(path))).success).toBe(entry.valid);
  });

  const screens = manifest.filter((e) => e.path?.includes("screens/"));
  it.each(screens.map((e) => e.path!))("screen responses in %s", (path) => {
    for (const response of read(location(path)).responses) {
      const schema = response.status >= 400 ? s.ApiErrorBody : operations[response.operationId];
      if (schema === null) expect(response.body ?? null).toBeNull();
      else expect(schema!.safeParse(response.body).error).toBeUndefined();
    }
  });

  it("has a response schema for every operation in the contract", () => {
    const ids = Object.values(read("openapi.json").paths as Record<string, Record<string, { operationId: string }>>)
      .flatMap((path) => Object.values(path).map((op) => op.operationId));
    expect(Object.keys(operations).sort()).toEqual(ids.sort());
  });
});

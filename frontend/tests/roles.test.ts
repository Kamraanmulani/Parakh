import { describe, expect, it } from "vitest";
import { failure, type Result } from "@/lib/api";
import { createOperation } from "@/lib/idempotency";
import * as roles from "@/lib/roles";
import { RoleInput } from "@/lib/schemas/http";

const paths = (draft: roles.RoleDraft) => roles.check(draft).map((p) => p.path);

describe("role form", () => {
  it.each([
    ["cache demo", roles.cachePreset, 120, [10000]],
    ["full stack", roles.fullStackPreset, 1200, [4000, 3500, 2500]],
  ])("the %s preset is publishable", (_, preset, budgetS, weights) => {
    const draft = preset();
    expect(roles.check(draft)).toEqual([]);
    const body = RoleInput.parse(roles.toBody(draft));
    expect(body.budgetS).toBe(budgetS);
    expect(body.criteria.map((c) => c.weightBp)).toEqual(weights);
  });

  it.each([
    ["99.99", false],
    ["100", true],
    ["100.01", false],
    ["33.333", false],
  ])("weight %s valid: %s", (weight, ok) => {
    const draft = roles.cachePreset();
    draft.criteria[0]!.weight = weight;
    expect(paths(draft).includes("criteria.0.weightBp")).toBe(!ok);
  });

  it("totals in integer basis points, without float drift", () => {
    const draft = roles.fullStackPreset();
    ["33.33", "33.33", "33.34"].forEach((w, i) => (draft.criteria[i]!.weight = w));
    expect(roles.totalBasisPoints(draft)).toBe(10000);
    expect(roles.check(draft)).toEqual([]);
  });

  it("reports every missing part of an empty role", () => {
    expect(paths(roles.emptyRole())).toEqual([
      "title",
      "description",
      "criteria.0.name",
      "criteria.0.anchors.0",
      "criteria.0.anchors.1",
      "criteria.0.anchors.2",
      "criteria.0.anchors.3",
      "criteria.0.coreQuestion",
    ]);
  });

  it("needs time for every skill and caps short probes at one", () => {
    const draft = roles.cachePreset();
    draft.criteria[0]!.probeLimit = 2;
    expect(roles.toBody(draft).criteria[0]!.probeLimit).toBe(1);
    draft.criteria = [...draft.criteria, ...roles.fullStackPreset().criteria.slice(1)];
    expect(roles.neededSeconds(draft)).toBe(155);
    expect(paths(draft)).toContain("budgetS");
  });

  it("rejects gap codes the server would refuse", () => {
    const draft = roles.cachePreset();
    draft.criteria[0]!.probes = [
      { gapCode: "CACHE-WINDOW", text: "x" },
      { gapCode: "SAME_CODE", text: "x" },
      { gapCode: "SAME_CODE", text: "x" },
    ];
    expect(paths(draft)).toEqual(["criteria.0.probes.0.gapCode", "criteria.0.probes.2.gapCode"]);
  });

  it("maps server paths to the same controls", () => {
    expect(roles.controlId("body.criteria.1.anchors.2")).toBe(roles.controlId("criteria.1.anchors.2"));
  });
});

describe("idempotent operations", () => {
  const ok: Result<string> = { ok: true, data: "done" };
  const lost = failure("network", "UNAVAILABLE", "lost", { retryable: true });
  const refused = failure("api", "VALIDATION_ERROR", "no", { status: 422 });

  function harness(replies: Result<string>[]) {
    let keys = 0;
    let builds = 0;
    const operation = createOperation<number>(() => `key${++keys}`);
    const sent: [number, string][] = [];
    const run = (fingerprint: string) =>
      operation.run(
        fingerprint,
        () => ++builds,
        async (body, key) => {
          sent.push([body, key]);
          return replies.shift()!;
        },
      );
    return { run, sent };
  }

  it("repeats a lost request with the same key and body", async () => {
    const { run, sent } = harness([lost, ok, ok]);
    await run("a");
    await run("a");
    await run("a"); // after success, pressing again is a new creation
    expect(sent).toEqual([
      [1, "key1"],
      [1, "key1"],
      [2, "key2"],
    ]);
  });

  it("starts again after changed input or a definite refusal", async () => {
    const { run, sent } = harness([lost, refused, ok]);
    await run("a");
    await run("b");
    await run("b");
    expect(sent.map(([, key]) => key)).toEqual(["key1", "key2", "key3"]);
  });

  it("ignores a second press while the first is in flight", async () => {
    const { run, sent } = harness([ok]);
    const [first, second] = await Promise.all([run("a"), run("a")]);
    expect([first?.ok, second]).toEqual([true, null]);
    expect(sent).toHaveLength(1);
  });
});

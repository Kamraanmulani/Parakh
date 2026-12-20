// F12: what is shown is what was measured, and what the browser sends is bounded and real.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { duration, outcomeText, slowest, type Timing } from "@/lib/metrics";
import { responses } from "@/lib/schemas/http";

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../contracts/fixtures/http/${name}.json`, import.meta.url), "utf8"));

const turn = (audibleMs: number | null, extra: Partial<Timing> = {}): Timing => ({
  turnId: null, traceId: "t", outcome: "ok", endpointMs: null, sttMs: null, decisionMs: null,
  llmFirstTokenMs: null, ttsFirstAudioMs: null, bufferMs: null, audibleMs, interruptMs: null,
  resumeMs: null, ...extra,
});

describe("durations", () => {
  it("keeps missing apart from zero", () => {
    expect(duration(null)).toBe("Unavailable");
    expect(duration(0)).toBe("0 ms");
    expect(duration(999.4)).toBe("999 ms");
    expect(duration(4900)).toBe("4.90 s");
    expect(duration(90_000)).toBe("2 min");
  });

  it("picks the slowest measured wait and never builds one from other stages", () => {
    const unmeasured = turn(null, { endpointMs: 9000, decisionMs: 9000, ttsFirstAudioMs: 9000 });
    expect(slowest([turn(0), unmeasured, turn(4900), turn(1750)])).toBe(2);
    expect(slowest([turn(null), unmeasured])).toBe(-1);
    expect(slowest([turn(null), turn(0)])).toBe(1);
    expect(slowest([])).toBe(-1);
  });

  it("shows an unknown outcome as recorded", () => {
    expect(outcomeText("llm_timeout")).toBe("Model timed out");
    expect(outcomeText("something_new")).toBe("something_new");
  });

  it("reads the contract's slow, failed, missing and empty examples", () => {
    const timings = responses.getTimings.parse(fixture("getTimings.response"));
    expect(timings.turns.map((t) => t.outcome)).toContain("llm_timeout");
    expect(timings.turns[slowest(timings.turns)]!.audibleMs).toBe(4900);
    const empty = responses.getAnalytics.parse(fixture("getAnalytics.empty"));
    expect(empty.audibleMs).toEqual({ count: 0, p50: null, p95: null, missing: 0, timeouts: 0 });
    expect(empty.coverageBp).toBeNull();
  });
});

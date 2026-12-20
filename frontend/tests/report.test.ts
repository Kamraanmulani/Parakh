import { describe, expect, it } from "vitest";
import { citationProblem, clock, highlight, reasonText, type Evidence, type Turn } from "@/lib/report";

const ANSWER = "The price cache expires every five minutes.";

const turn = (turnId: string, speaker: Turn["speaker"], text: string, parentTurnId: string | null = null): Turn => ({
  turnId, ordinal: 1, speaker, kind: "answer", parentTurnId, text,
  startMs: 1000, endMs: 2000, delivery: null, flags: [], supersedesId: null,
});

const cited = (text: string, quote: string, shift = 0): Evidence => {
  const startCp = Array.from(text.slice(0, text.indexOf(quote))).length + shift;
  return { turnId: "a", quote, startCp, endCp: startCp + Array.from(quote).length, startMs: 0, endMs: 1, flags: [] };
};

describe("highlight", () => {
  it("splits the reference answer at [30,42)", () => {
    const parts = highlight(ANSWER, { startCp: 30, endCp: 42, quote: "five minutes" });
    expect(parts).toEqual({ before: "The price cache expires every ", quote: "five minutes", after: "." });
  });

  it("counts code points, so an emoji before the quote does not shift it", () => {
    const text = "First \u{1F680} I profile.";
    expect(highlight(text, { startCp: 10, endCp: 17, quote: "profile" })?.quote).toBe("profile");
    expect(highlight(text, { startCp: 11, endCp: 18, quote: "profile" })).toBeNull(); // the UTF-16 offsets
  });

  it("takes the cited occurrence of a repeated phrase, not the first", () => {
    expect(highlight("cache, then cache", { startCp: 12, endCp: 17, quote: "cache" })?.before).toBe("cache, then ");
  });

  it.each([
    { startCp: 30, endCp: 42, quote: "ten minutes!" },
    { startCp: 31, endCp: 43, quote: "five minutes" },
    { startCp: 30, endCp: 90, quote: "five minutes" },
    { startCp: 5, endCp: 5, quote: "" },
  ])("rejects $quote at $startCp", (evidence) => {
    expect(highlight(ANSWER, evidence)).toBeNull();
  });
});

describe("citationProblem", () => {
  const question = turn("q", "interviewer", "How long?");
  const answer = turn("a", "candidate", ANSWER, "q");
  const evidence = cited(ANSWER, "five minutes");

  it("accepts an exact quote with its question", () => {
    expect(citationProblem([question, answer], evidence)).toBeNull();
  });

  it("names what is wrong otherwise", () => {
    expect(citationProblem([question], evidence)).toMatch("not in this transcript");
    expect(citationProblem([answer], evidence)).toMatch("question this answers is missing");
    expect(citationProblem([question, { ...answer, speaker: "interviewer" }], evidence)).toMatch("not spoken by");
    expect(citationProblem([question, answer], cited(ANSWER, "five minutes", 1))).toMatch("cited position");
  });
});

it("formats approximate times and keeps unknown codes neutral", () => {
  expect(clock(190_400)).toBe("about 03:10");
  expect(clock(null)).toBe("time unknown");
  expect(reasonText("PROBE_STALE_READ")).toContain("expiry");
  expect(reasonText("PROBE_PAGINATION_STABILITY")).toContain("gap listed");
  expect(reasonText("constructor")).toBe("Recorded reason.");
});

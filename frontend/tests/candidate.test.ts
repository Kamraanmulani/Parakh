import { describe, expect, it } from "vitest";
import { createApi } from "@/lib/api";
import { exchange, inviteSecret } from "@/lib/candidate";
import { micProblem } from "@/lib/device-check";
import { createSessions } from "@/lib/session";

const ATTEMPT = "00000000-0000-4000-8000-00000000000a";

const session = (audience: string, authenticated: boolean, attemptId: string | null = null) =>
  Response.json({ audience, authenticated, csrfToken: `${audience}-csrf`, attemptId, expiresAt: null });

/** An API whose exchange replies are scripted; `bound` is what the candidate cookie points at. */
function harness(replies: (() => Response)[], bound: () => string | null = () => null) {
  const seen: { key: string | null; csrf: string | null }[] = [];
  const fetcher: typeof fetch = async (input) => {
    const request = input as Request;
    const url = new URL(request.url);
    if (url.pathname.endsWith("/session")) {
      const audience = url.searchParams.get("audience")!;
      const id = audience === "candidate" ? bound() : null;
      return session(audience, !!id, id);
    }
    seen.push({ key: request.headers.get("idempotency-key"), csrf: request.headers.get("x-csrf-token") });
    return replies.shift()!();
  };
  const client = createApi("http://api.test", fetcher);
  const source = createSessions(client);
  return { seen, run: () => exchange("secret", "key-1", null, client, source) };
}

const lost = () => new Response("proxy error", { status: 502 });

describe("invitation exchange", () => {
  it("reads only the invite fragment", () => {
    expect(inviteSecret("#invite=abc-_1")).toBe("abc-_1");
    expect(inviteSecret("#main")).toBeNull();
    expect(inviteSecret("#invite=")).toBeNull();
    expect(inviteSecret("")).toBeNull();
  });

  it("retries a lost reply with the same key and bootstrap token", async () => {
    const h = harness([
      lost,
      () =>
        Response.json({
          attemptId: ATTEMPT,
          csrfToken: "t",
          notice: {
            noticeVersion: "v1",
            text: "n",
            processors: [],
            retentionDays: 7,
            retainAudio: false,
            supportContact: "s",
          },
        }),
    ]);
    expect(await h.run()).toMatchObject({ ok: false, kind: "network" });
    expect(await h.run()).toEqual({ ok: true, data: ATTEMPT });
    expect(h.seen).toEqual([
      { key: "key-1", csrf: "bootstrap-csrf" },
      { key: "key-1", csrf: "bootstrap-csrf" },
    ]);
  });

  it("takes a newly bound session as proof instead of sending again", async () => {
    let bound: string | null = null;
    const h = harness(
      [
        () => {
          bound = ATTEMPT;
          return lost();
        },
      ],
      () => bound,
    );
    expect(await h.run()).toEqual({ ok: true, data: ATTEMPT });
    expect(h.seen).toHaveLength(1);
  });
});

describe("microphone problems", () => {
  it.each([
    ["NotAllowedError", "blocked"],
    ["NotFoundError", "missing"],
    ["NotReadableError", "busy"],
    ["TypeError", "unsupported"],
  ])("%s is %s", (name, status) => {
    expect(micProblem(Object.assign(new Error(), { name }))).toBe(status);
  });
});

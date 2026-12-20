import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { call, createApi } from "../lib/api";
import { responses } from "../lib/schemas/http";
import { createSessions } from "../lib/session";
import { transport as fixtureTransport } from "../lib/transport/fixture";

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../contracts/fixtures/http/${name}.json`, import.meta.url), "utf8"));
const ORIGIN = "http://app.test";

function server(...replies: (Response | Error)[]) {
  const requests: Request[] = [];
  const client = createApi(ORIGIN, async (input, init) => {
    requests.push(new Request(input, init));
    const reply = replies.shift();
    if (!reply) throw new Error("unexpected request");
    if (reply instanceof Error) throw reply;
    return reply;
  });
  return { client, requests };
}

const listRoles = (client: ReturnType<typeof createApi>, cursor?: string) =>
  call(responses.listRoles, () => client.GET("/api/v1/roles", { params: { query: { cursor } } }));

describe("typed client", () => {
  it("applies the /api/v1 prefix exactly once and passes the cursor", async () => {
    const { client, requests } = server(Response.json(fixture("listRoles.response")));
    const result = await listRoles(client, "abc");
    expect(requests[0]!.url).toBe(`${ORIGIN}/api/v1/roles?cursor=abc`);
    expect(result).toMatchObject({ ok: true, data: { nextCursor: fixture("listRoles.response").nextCursor } });
  });

  it("accepts 204 with no body and rejects a body where 204 is required", async () => {
    const send = (reply: Response) => {
      const { client } = server(reply);
      return call(responses.logout, () =>
        client.POST("/api/v1/logout", { params: { header: { "X-CSRF-Token": "t" } }, body: { audience: "recruiter" } }),
      );
    };
    expect(await send(new Response(null, { status: 204 }))).toEqual({ ok: true, data: undefined });
    expect(await send(Response.json({}))).toMatchObject({ ok: false, kind: "invalid" });
  });

  it("maps a typed error with fields and Retry-After", async () => {
    const { client } = server(
      Response.json(fixture("error-429"), { status: 429, headers: { "Retry-After": "7" } }),
      Response.json(fixture("error-422"), { status: 422 }),
    );
    expect(await listRoles(client)).toMatchObject({ kind: "api", status: 429, retryable: true, retryAfterMs: 7000 });
    expect(await listRoles(client)).toMatchObject({ kind: "api", fields: fixture("error-422").fields });
  });

  it.each([
    ["an extra field", Response.json({ items: [], nextCursor: null, scores: [] })],
    ["a missing nullable field", Response.json({ items: [] })],
    ["a wrong type", Response.json({ items: "none", nextCursor: null })],
    ["non-JSON", new Response("<html>", { status: 200 })],
    ["an unknown error shape", Response.json({ detail: "trace" }, { status: 400 })],
  ])("refuses %s without inventing data", async (_name, reply) => {
    const result = await listRoles(server(reply).client);
    expect(result).toMatchObject({ ok: false, kind: "invalid" });
    expect(JSON.stringify(result)).not.toContain("trace");
  });

  it("reports an unreachable service", async () => {
    const down = server(new TypeError("fetch failed"), new Response("Internal Server Error", { status: 500 }));
    expect(await listRoles(down.client)).toMatchObject({ kind: "network", retryable: true });
    expect(await listRoles(down.client)).toMatchObject({ kind: "network", status: 500 });
  });

  it("lets an abort propagate so stale requests are dropped", async () => {
    const { client } = server(new DOMException("stale", "AbortError"));
    await expect(listRoles(client)).rejects.toThrow("stale");
  });
});

describe("sessions", () => {
  const session = (audience: string, csrfToken: string) =>
    Response.json({ ...fixture("getSession.recruiter"), audience, csrfToken });

  it("signs in with the bootstrap token and signs out with the recruiter token", async () => {
    const { client, requests } = server(
      session("bootstrap", "boot"), session("recruiter", "rec"), new Response(null, { status: 204 }),
    );
    const sessions = createSessions(client);
    expect((await sessions.login("a@example.test", "pw")).ok).toBe(true);
    expect((await sessions.logout("recruiter")).ok).toBe(true);
    expect(requests.map((r) => [r.method, new URL(r.url).pathname, r.headers.get("X-CSRF-Token")])).toEqual([
      ["GET", "/api/v1/session", null],
      ["POST", "/api/v1/login", "boot"],
      ["POST", "/api/v1/logout", "rec"],
    ]);
  });

  it("does not post without a session", async () => {
    const { client, requests } = server(Response.json(fixture("getSession.expired")));
    expect(await createSessions(client).logout("candidate")).toMatchObject({ ok: false, status: 401 });
    expect(requests).toHaveLength(1);
  });
});

describe("fixture transport", () => {
  const client = createApi(ORIGIN, fixtureTransport);

  it("serves fixtures that pass validation and refuses writes", async () => {
    expect((await listRoles(client)).ok).toBe(true);
    const write = await call(responses.publishRole, () =>
      client.POST("/api/v1/roles", {
        params: { header: { "X-CSRF-Token": "t", "Idempotency-Key": crypto.randomUUID() } },
        body: fixture("publishRole.request"),
      }),
    );
    expect(write).toMatchObject({ ok: false, code: "NOT_IMPLEMENTED" });
  });
});

// F09: the reconnect and ending machine, with a fake socket, microphone and clock.
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Result } from "@/lib/api";
import type { SocketLike } from "@/lib/voice/connection";
import { createInterview, type Services } from "@/lib/voice/controller";
import { encodeFrame } from "@/lib/voice/frames";
import type { Media, MediaHandlers } from "@/lib/voice/media";
import { initialRoom, roomReducer, roomStatus, type RoomState } from "@/lib/voice/state";

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../contracts/fixtures/voice/server-${name}.json`, import.meta.url), "utf8"));
const ATTEMPT: string = fixture("ready").attempt;

const refused = (code: string, extra: object = {}): Result<never> => ({
  ok: false, kind: "api", code, message: code, status: 409, requestId: null,
  retryable: false, retryAfterMs: null, fields: [], ...extra,
});

function setup() {
  const sockets: ReturnType<typeof makeSocket>[] = [];
  const log: string[] = [];
  const finishes: [number, string][] = [];
  let server = { status: "setup", epoch: 0 };
  let finishReply: () => Result<unknown> | Promise<Result<unknown>> = () => ({ ok: true, data: {} });
  let ticketReply: (() => Result<never>) | null = null;
  let handlers!: MediaHandlers;
  let state: RoomState = initialRoom;

  function makeSocket() {
    const sent: (string | ArrayBuffer)[] = [];
    let seq = 0;
    const socket: { -readonly [K in keyof SocketLike]: SocketLike[K] } = {
      binaryType: "", readyState: 1, bufferedAmount: 0,
      onopen: null, onmessage: null, onclose: null,
      send: (data) => sent.push(data),
      close: () => log.push("socket closed"),
    };
    const say = (name: string, body: object = {}) => {
      const value = fixture(name);
      Object.assign(value.body, body);
      socket.onmessage?.({ data: JSON.stringify({ ...value, seq: ++seq, epoch: server.epoch }) });
    };
    return {
      socket, sent, say,
      ready: (body: object = {}) => {
        server = { status: "live", epoch: server.epoch + 1 };
        socket.onopen?.({});
        const at = new Date("2026-01-01T00:00:00Z").toISOString();
        say("ready", {
          epoch: server.epoch, streamId: server.epoch, activePrompt: null, lastCommittedTurnId: null,
          serverNow: at, deadlineAt: new Date("2026-01-01T00:02:00Z").toISOString(), ...body,
        });
      },
      drop: (code = 1006) => socket.onclose?.({ code }),
      hello: () => JSON.parse(sent[0] as string),
    };
  }

  const media: Media = {
    begin: () => {}, push: () => {}, end: () => {}, flush: async () => 0, duck: () => {},
    clearInput: () => {}, setMuted: () => {}, resume: async () => {}, replaceMic: async () => {},
    close: () => log.push("media closed"),
  };
  const services: Services = {
    snapshot: async () => ({
      ok: true,
      data: {
        status: server.status, epoch: server.epoch, lastSeq: 0,
        allowedActions: server.status === "setup" ? ["start"] : server.status === "live" ? ["resume"] : ["withdraw"],
      },
    }),
    ticket: async () => ticketReply?.() ?? { ok: true, data: { ticket: "t", expectedEpoch: server.epoch } },
    finish: async (_id, epoch, key) => (finishes.push([epoch, key]), finishReply()),
  };
  const interview = createInterview({
    attemptId: ATTEMPT,
    services,
    openMedia: async (h) => ((handlers = h), log.push("media opened"), media),
    socket: () => {
      const next = makeSocket();
      sockets.push(next);
      return next.socket;
    },
    url: "ws://test/api/v1/voice",
    clientId: async () => "bcb05f04-87d8-5c9f-8b06-bcdae50440b1",
    dispatch: (action) => (state = roomReducer(state, action)),
    onCompleted: () => log.push("completed"),
    now: () => Date.now(),
    random: () => 0.5,
  });

  return {
    interview, sockets, log, finishes,
    last: () => sockets.at(-1)!,
    state: () => state,
    server: () => server,
    end: () => (server = { ...server, status: "completed" }),
    onFinish: (reply: typeof finishReply) => (finishReply = reply),
    onTicket: (reply: typeof ticketReply) => (ticketReply = reply),
    played: (generation: number) => handlers.onPlayback({ type: "started", generation, played: 240 }),
    frame: () => handlers.onFrame(encodeFrame(0, 0, new Int16Array(512))),
    count: (entry: string) => log.filter((l) => l === entry).length,
    async start() {
      await interview.join();
      this.last().ready();
    },
  };
}

const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("reconnect", () => {
  it("releases the microphone, waits, then joins with a fresh socket and never replays speech", async () => {
    const t = setup();
    await t.start();
    t.frame();
    const first = t.last();
    first.drop();
    expect(t.state().transport).toBe("reconnecting");
    expect(t.state().capture).toBe("off");
    expect(t.count("media closed")).toBe(1);
    await wait(200);
    expect(t.sockets).toHaveLength(1);
    await wait(100);
    expect(t.sockets).toHaveLength(2);
    t.last().ready();
    expect(t.state().transport).toBe("ready");
    expect(t.last().hello()).toMatchObject({ epoch: 1 });
    expect(t.last().sent.filter((s) => s instanceof ArrayBuffer)).toEqual([]);
  });

  it("reports recovery from the network returning to the resumed interview", async () => {
    const t = setup();
    await t.start();
    const turnId = "0e8a9a9e-58a4-4b8b-9b0e-0d5a4a9d2a11";
    t.interview.offline();
    await wait(3000); // time without a network is not recovery time
    t.interview.online();
    await wait(400);
    t.last().ready();
    t.last().say("audio.begin", { turnId, generation: 1 });
    t.played(1);
    const sent = t.last().sent.filter((s) => typeof s === "string").map((s) => JSON.parse(s as string));
    expect(sent.find((m) => m.type === "telemetry").body).toMatchObject({ turnId, generation: 1, resumeMs: 400 });
  });

  it("backs off up to five seconds, then asks the candidate", async () => {
    const t = setup();
    await t.start();
    const waits: number[] = [];
    for (let i = 0; i < 9 && !t.state().stopped; i++) {
      const from = Date.now();
      const count = t.sockets.length;
      t.last().drop(1013);
      while (!t.state().stopped && t.sockets.length === count) await wait(50);
      if (t.sockets.length > count) waits.push(Date.now() - from);
    }
    expect(waits).toEqual([250, 500, 1000, 2000, 5000, 5000, 5000, 5000]);
    expect(t.state().stopped).toMatchObject({ code: "CLOSE_1013", retry: true });
  });

  it("honors the longer delay a draining service asks for", async () => {
    const t = setup();
    await t.start();
    t.last().say("draining", { retryAfterMs: 3000 });
    t.last().drop(1012);
    await wait(2900);
    expect(t.sockets).toHaveLength(1);
    await wait(150);
    expect(t.sockets).toHaveLength(2);
  });

  it.each([1008, 1009])("does not retry after close %i", async (code) => {
    const t = setup();
    await t.start();
    t.last().drop(code);
    await wait(10_000);
    expect(t.sockets).toHaveLength(1);
    expect(t.state().stopped?.retry).toBe(true);
  });

  it("does not fight for an interview another owner took", async () => {
    const t = setup();
    await t.start();
    t.last().say("error", { code: "STALE_EPOCH", message: "Moved on.", retryable: false });
    t.last().drop(1008);
    await wait(10_000);
    expect(t.sockets).toHaveLength(1);
    expect(t.state().stopped?.code).toBe("STALE_EPOCH");
  });

  it("retries a temporary ticket refusal and asks before a takeover", async () => {
    const t = setup();
    await t.start();
    t.onTicket(() => refused("UNAVAILABLE", { retryable: true, retryAfterMs: 1500 }));
    t.last().drop();
    await wait(400);
    expect(t.state().transport).toBe("reconnecting");
    t.onTicket(() => refused("TAKEOVER_REQUIRED"));
    await wait(1600);
    expect(t.state().takeover).toBe(true);
    await wait(10_000);
    expect(t.sockets).toHaveLength(1);
  });

  it("waits for the network and reconnects when it returns", async () => {
    const t = setup();
    await t.start();
    t.interview.offline();
    expect(t.state().transport).toBe("reconnecting");
    expect(t.count("media closed")).toBe(1);
    await wait(10_000);
    expect(t.sockets).toHaveLength(1);
    t.interview.online();
    await wait(0);
    expect(t.sockets).toHaveLength(2);
  });

  it("shows the receipt when the snapshot says it finished while away", async () => {
    const t = setup();
    await t.start();
    t.last().drop(1000);
    t.end();
    await wait(300);
    expect(t.count("completed")).toBe(1);
    expect(t.sockets).toHaveLength(1);
  });

  it("stops at the known cutoff while offline and confirms before showing the receipt", async () => {
    const t = setup();
    await t.start();
    t.interview.offline();
    await wait(120_000);
    expect(t.state().stopped?.code).toBe("DEADLINE_PASSED");
    expect(t.count("completed")).toBe(0);
    t.end();
    await wait(4000);
    expect(t.count("completed")).toBe(1);
  });

  it("marks a restored answer without inventing its words", async () => {
    const t = setup();
    await t.start();
    t.last().say("caption.final", { segmentId: "s1", text: "half a sentence" });
    t.last().drop();
    expect(t.state().lines.map((l) => l.status)).toContain("unsaved");
    await wait(300);
    t.last().ready({ lastCommittedTurnId: "383f5157-d90a-41d3-ad24-73c1bc4c5c14" });
    expect(t.state().notice?.code).toBe("RESTORED");
    expect(t.state().lines.filter((l) => l.status === "saved")).toEqual([]);
  });

  it("cancels a pending retry when the page leaves", async () => {
    const t = setup();
    await t.start();
    t.last().drop();
    t.interview.leave();
    await wait(200_000);
    expect(t.sockets).toHaveLength(1);
    expect(t.state().stopped).toBeNull();
  });
});

describe("ending", () => {
  it("stops capture at once, keeps the socket for the receipt and completes once", async () => {
    const t = setup();
    await t.start();
    let answer!: (r: Result<unknown>) => void;
    t.onFinish(() => new Promise((resolve) => (answer = resolve)));
    const done = t.interview.finish();
    expect(t.count("media closed")).toBe(1);
    expect(t.count("socket closed")).toBe(0);
    expect(roomStatus(t.state()).title).toBe("Ending the interview…");
    t.frame();
    expect(t.last().sent.filter((s) => s instanceof ArrayBuffer)).toEqual([]);
    t.last().say("completed", {});
    t.last().drop(1000);
    answer({ ok: true, data: {} });
    await done;
    await wait(10_000);
    expect(t.count("completed")).toBe(1);
    expect(t.sockets).toHaveLength(1);
  });

  it("stays unconfirmed offline and retries with the same key", async () => {
    const t = setup();
    await t.start();
    t.interview.offline();
    t.onFinish(() => refused("NETWORK", { kind: "network", retryable: true }));
    await t.interview.finish();
    expect(t.state().stopped?.code).toBe("FINISH_UNCONFIRMED");
    expect(t.count("completed")).toBe(0);
    t.onFinish(() => ({ ok: true, data: {} }));
    await t.interview.finish();
    expect(t.finishes).toHaveLength(2);
    expect(t.finishes[1]).toEqual(t.finishes[0]);
    expect(t.count("completed")).toBe(1);
    await wait(10_000);
    expect(t.sockets).toHaveLength(1);
  });

  it("reports an unconfirmed withdrawal with the microphone off", async () => {
    const t = setup();
    await t.start();
    t.interview.withdrawUnconfirmed();
    expect(t.state().stopped?.code).toBe("WITHDRAW_UNCONFIRMED");
    expect(t.state().capture).toBe("off");
    expect(t.count("media closed")).toBe(1);
  });
});

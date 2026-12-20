// F07: speech detection, the playback queue, and the controller between them with a fake
// socket and fake audio.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import type { SocketLike } from "../lib/voice/connection";
import { createInterview, type Services } from "../lib/voice/controller";
import { decodeFrame, encodeFrame } from "../lib/voice/frames";
import type { Media, MediaHandlers } from "../lib/voice/media";
import { Playout, type PlayoutReport } from "../lib/voice/playout";
import { ClientEvent } from "../lib/voice/protocol";
import { initialRoom, roomReducer, type RoomState } from "../lib/voice/state";
import { level, SpeechDetector } from "../lib/voice/vad";

describe("speech detector", () => {
  const run = (d: SpeechDetector, rms: number, n: number, playing = false) =>
    Array.from({ length: n }, () => d.push(rms, playing)).filter(Boolean);

  it("signals onset at 64 ms, sustained at about 120 ms and offset after quiet", () => {
    const d = new SpeechDetector();
    expect([d.push(0.1, false), d.push(0.1, false), d.push(0.1, false), d.push(0.1, false)]).toEqual([
      null, "onset", null, "sustained",
    ]);
    expect(run(d, 0.001, 9)).toEqual([]);
    expect(run(d, 0.001, 1)).toEqual(["offset"]);
  });

  it("ignores a click, and needs a louder voice while the interviewer is audible", () => {
    expect(run(new SpeechDetector(), 0.2, 1)).toEqual([]);
    expect(run(new SpeechDetector(), 0.02, 8, true)).toEqual([]);
    expect(run(new SpeechDetector(), 0.02, 8, false)).toEqual(["onset", "sustained"]);
  });

  it("measures level from PCM16", () => {
    expect(level(new Int16Array(512).fill(16384))).toBeCloseTo(0.5);
  });
});

describe("playout queue", () => {
  const RATE = 48_000;
  const ms = (n: number) => new Float32Array((RATE * n) / 1000).fill(0.5);
  let reports: PlayoutReport[];
  let q: Playout;
  beforeEach(() => {
    reports = [];
    q = new Playout(RATE, (r) => reports.push(r));
    q.command({ type: "begin", generation: 7 });
  });
  const render = (blocks: number) => {
    let heard = 0;
    for (let i = 0; i < blocks; i++) {
      const out = new Float32Array(480);
      q.render(out);
      heard += out.filter((v) => v !== 0).length;
    }
    return heard;
  };

  it("waits for 80 ms, then counts only what it rendered, in source samples", () => {
    q.command({ type: "audio", samples: ms(60) });
    expect(render(1)).toBe(0);
    q.command({ type: "audio", samples: ms(40) });
    expect(render(1)).toBe(480);
    expect(reports).toEqual([{ type: "started", generation: 7, played: 240 }]);
  });

  it("starts a short utterance at once and reports its end with every sample", () => {
    q.command({ type: "audio", samples: ms(30) });
    q.command({ type: "end" });
    expect(render(5)).toBe(1440);
    expect(reports.map((r) => [r.type, r.played])).toEqual([["started", 240], ["ended", 720]]);
  });

  it("flush drops the queue, reports what was heard and ignores late audio", () => {
    q.command({ type: "audio", samples: ms(200) });
    render(2);
    q.command({ type: "flush" });
    q.command({ type: "audio", samples: ms(100) });
    expect(render(10)).toBe(0);
    expect(reports.at(-1)).toEqual({ type: "flushed", generation: 7, played: 480 });
  });

  it("refuses more than 320 ms", () => {
    q.command({ type: "audio", samples: ms(320) });
    q.command({ type: "audio", samples: ms(20) });
    expect(reports.map((r) => r.type)).toEqual(["overflow"]);
    expect(render(10)).toBe(0);
  });
});

// -- controller ----------------------------------------------------------------

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../contracts/fixtures/voice/${name}.json`, import.meta.url), "utf8"));
const ATTEMPT = fixture("server-ready").attempt as string;
const TURN = fixture("server-question").body.turnId as string;

async function setup() {
  const log: string[] = [];
  const sent: (string | ArrayBuffer)[] = [];
  let seq = 0;
  let time = 0;
  const socket: { -readonly [K in keyof SocketLike]: SocketLike[K] } = {
    binaryType: "",
    readyState: 1,
    bufferedAmount: 0,
    onopen: null,
    onmessage: null,
    onclose: null,
    send: (data) => sent.push(data),
    close: () => log.push("socket closed"),
  };
  let handlers!: MediaHandlers;
  const media: Media = {
    begin: (g) => log.push(`begin ${g}`),
    push: (s) => log.push(`push ${s.length}`),
    end: () => log.push("end"),
    flush: async () => (log.push("flush"), 960),
    duck: (on) => log.push(`duck ${on}`),
    clearInput: () => log.push("clear"),
    setMuted: (m) => log.push(`muted ${m}`),
    resume: async () => {},
    replaceMic: async () => {},
    close: () => log.push("media closed"),
  };
  const services: Services = {
    snapshot: async () => ({ ok: true, data: { status: "setup", epoch: 0, lastSeq: 0, allowedActions: ["start"] } }),
    ticket: async () => ({ ok: true, data: { ticket: "t", expectedEpoch: 0 } }),
    finish: async () => ({
      ok: false, kind: "api", code: "NOT_FOUND", message: "", status: 404,
      requestId: null, retryable: false, retryAfterMs: null, fields: [],
    }),
  };
  let state: RoomState = initialRoom;
  const interview = createInterview({
    attemptId: ATTEMPT,
    services,
    openMedia: async (h) => ((handlers = h), media),
    socket: () => socket,
    url: "ws://test/api/v1/voice",
    clientId: async () => "bcb05f04-87d8-5c9f-8b06-bcdae50440b1",
    dispatch: (action) => (state = roomReducer(state, action)),
    onCompleted: () => log.push("completed"),
    now: () => time,
  });
  await interview.join();
  socket.onopen!({});

  const server = (name: string, body: object = {}) => {
    const value = fixture(`server-${name}`);
    Object.assign(value.body, body);
    socket.onmessage!({ data: JSON.stringify({ ...value, seq: ++seq, epoch: 1 }) });
  };
  server("ready", { streamId: 1, deadlineAt: null, activePrompt: null });

  return {
    interview,
    socket,
    log,
    server,
    handlers: () => handlers,
    state: () => state,
    advance: (ms: number) => (time += ms),
    messages: () => sent.filter((s) => typeof s === "string").map((s) => ClientEvent.parse(JSON.parse(s))),
    frames: () => sent.filter((s): s is ArrayBuffer => s instanceof ArrayBuffer),
    /** One microphone frame of the given loudness. */
    say: (amplitude: number, n = 1) => {
      for (let i = 0; i < n; i++) handlers.onFrame(encodeFrame(0, 0, new Int16Array(512).fill(amplitude)));
    },
    audio: (generation: number, number: number, samples = 480) =>
      socket.onmessage!({ data: encodeFrame(generation, number, new Int16Array(samples)) }),
    speak: (generation: number) => {
      server("question");
      server("audio.begin", { turnId: TURN, generation });
    },
  };
}

const tick = () => new Promise((resolve) => setTimeout(resolve));

describe("controller", () => {
  it("numbers microphone frames for this stream and leaves a gap when one cannot be sent", async () => {
    const t = await setup();
    t.say(0, 2);
    t.socket.bufferedAmount = 1 << 20;
    t.say(0);
    t.socket.bufferedAmount = 0;
    t.say(0);
    expect(t.frames().map((f) => decodeFrame(f, "input")).map((f) => [f.id, f.number])).toEqual([[1, 0], [1, 1], [1, 3]]);
  });

  it("sends nothing while muted and discards what was buffered", async () => {
    const t = await setup();
    t.interview.mute(true);
    t.say(8000, 5);
    expect(t.frames()).toEqual([]);
    expect(t.log).toContain("clear");
    expect(t.messages().at(-1)).toMatchObject({ type: "mute", body: { muted: true } });
    expect(t.state().capture).toBe("muted");
    t.interview.mute(false);
    t.say(0);
    expect(t.frames()).toHaveLength(1);
  });

  it("plays frames in order, reports only what was rendered and ends once", async () => {
    const t = await setup();
    t.say(12000, 4); // the candidate answers,
    t.say(0, 10); // then falls quiet
    t.advance(800); // endpoint silence
    t.server("answer.committed");
    t.speak(1);
    t.audio(1, 0);
    t.audio(1, 1, 100);
    t.server("audio.end", { turnId: TURN, generation: 1 });
    expect(t.log.filter((l) => /^(begin|push|end)/.test(l))).toEqual(["begin 1", "push 480", "push 100", "end"]);
    t.advance(250);
    t.handlers().onPlayback({ type: "started", generation: 1, played: 240 });
    expect(t.state().playout).toBe("playing");
    t.handlers().onPlayback({ type: "ended", generation: 1, played: 580 });
    t.handlers().onPlayback({ type: "ended", generation: 1, played: 580 });
    const playback = t.messages().filter((m) => m.type.startsWith("playback"));
    expect(playback.map((m) => [m.type, m.body])).toEqual([
      ["playback.progress", { generation: 1, playedSamples: 240, state: "playing" }],
      ["playback.end", { generation: 1, playedSamples: 580, state: "ended" }],
    ]);
    expect(t.messages().find((m) => m.type === "telemetry")!.body).toMatchObject({ audibleMs: 1050, bufferMs: 250 });
  });

  it("times an interruption from its first voiced frame to silence", async () => {
    const t = await setup();
    t.speak(1);
    t.audio(1, 0);
    for (let i = 0; i < 4; i++) {
      t.say(12000);
      t.advance(32);
    }
    await tick();
    const sent = t.messages().find((m) => m.type === "telemetry")!.body;
    // Speech began at 0; the flush resolves after the fourth frame's 32 ms. Nothing unmeasured is sent.
    expect(sent).toEqual({ turnId: TURN, generation: 1, interruptMs: 128 });
  });

  it("claims no audible wait without speech that the server saved", async () => {
    const t = await setup();
    t.say(12000, 4);
    t.say(0, 10);
    t.speak(1); // a replayed prompt, not a reply: nothing was committed
    t.audio(1, 0);
    t.handlers().onPlayback({ type: "started", generation: 1, played: 240 });
    expect(t.messages().find((m) => m.type === "telemetry")!.body).toEqual({ turnId: TURN, generation: 1, bufferMs: 0 });
  });

  it("ducks at onset, interrupts after sustained speech and rejects the rest of that generation", async () => {
    const t = await setup();
    t.speak(1);
    t.audio(1, 0);
    t.say(12000, 2);
    expect(t.log).toContain("duck true");
    expect(t.messages().at(-1)!.type).toBe("speech.start");
    t.say(12000, 2);
    await tick();
    expect(t.messages().find((m) => m.type === "interrupt")!.body).toEqual({
      generation: 1, playedSamples: 960, source: "speech",
    });
    const pushed = t.log.filter((l) => l.startsWith("push")).length;
    t.audio(1, 1); // still in flight when we interrupted
    expect(t.log.filter((l) => l.startsWith("push"))).toHaveLength(pushed);
    expect(t.state().playout).toBe("interrupted");
    expect(t.frames()).toHaveLength(4); // the microphone keeps streaming throughout
  });

  it("interrupts a manual press at once, and drops a generation with a missing frame", async () => {
    const t = await setup();
    t.speak(1);
    t.audio(1, 0);
    t.interview.interrupt();
    await tick();
    expect(t.messages().find((m) => m.type === "interrupt")!.body).toMatchObject({ source: "manual" });

    t.server("audio.begin", { turnId: TURN, generation: 2 });
    t.audio(1, 1); // old generation: ignored silently
    t.audio(2, 1); // first frame is missing
    await tick();
    expect(t.state().notice?.code).toBe("PLAYBACK_GAP");
    expect(t.messages().at(-1)).toMatchObject({ type: "playback.end", body: { generation: 2, state: "interrupted" } });
  });

  it("flushes on the server's cancel", async () => {
    const t = await setup();
    t.speak(3);
    t.server("audio.cancel", { generation: 3, reason: "superseded" });
    await tick();
    expect(t.log).toContain("flush");
    expect(t.messages().some((m) => m.type === "interrupt")).toBe(false);
  });

  it("releases the microphone on finish, and admits that ending was not confirmed", async () => {
    const t = await setup();
    await t.interview.finish();
    expect(t.log).toEqual(expect.arrayContaining(["media closed", "socket closed"]));
    expect(t.log).not.toContain("completed");
    expect(t.state().stopped?.code).toBe("FINISH_UNCONFIRMED");
    const before = t.frames().length;
    t.say(8000);
    expect(t.frames()).toHaveLength(before);
  });
});

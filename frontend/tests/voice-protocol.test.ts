// F06: both event unions against the B02 fixtures, the socket rules and the room reducer.
import { readFileSync, readdirSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createConnection, MAX_BUFFERED_BYTES, type Closed, type SocketLike } from "../lib/voice/connection";
import { ClientEvent, parseServerEvent, ServerEvent } from "../lib/voice/protocol";
import { formatClock, initialRoom, roomReducer, roomStatus, type RoomState } from "../lib/voice/state";

const dir = (name: string) => new URL(`../../contracts/fixtures/${name}/`, import.meta.url);
const load = (folder: string, file: string) => readFileSync(new URL(file, dir(folder)), "utf8");
const json = (file: string) => JSON.parse(load("voice", file));

describe("voice fixtures", () => {
  it.each(readdirSync(dir("voice")))("%s is accepted", (file) => {
    const schema = file.startsWith("client-") ? ClientEvent : ServerEvent;
    expect(schema.safeParse(json(file)).error).toBeUndefined();
  });

  const invalid = readdirSync(dir("invalid")).filter((f) => f.startsWith("voice-"));
  it.each(invalid)("%s is rejected in both directions", (file) => {
    const text = load("invalid", file);
    const value = JSON.parse(text);
    // Size is a property of the text, and a wrong-direction message is valid the other way round.
    if (file !== "voice-oversize.json") expect(ClientEvent.safeParse(value).success).toBe(false);
    if (file !== "voice-wrong-direction.json") expect(parseServerEvent(text)).toBeNull();
  });

  it("rejects oversize and non-JSON text", () => {
    const big = { ...json("server-question.json"), body: { ...json("server-question.json").body, text: "é".repeat(9000) } };
    expect(parseServerEvent(JSON.stringify(big))).toBeNull();
    expect(parseServerEvent("{")).toBeNull();
  });
});

class FakeSocket implements SocketLike {
  binaryType = "blob";
  readyState = 1;
  bufferedAmount = 0;
  onopen: SocketLike["onopen"] = null;
  onmessage: SocketLike["onmessage"] = null;
  onclose: SocketLike["onclose"] = null;
  sent: (string | ArrayBuffer)[] = [];
  closedWith: number | undefined;
  send(data: string | ArrayBuffer) {
    this.sent.push(data);
  }
  close(code?: number) {
    this.closedWith = code;
  }
  get messages() {
    return this.sent.filter((s) => typeof s === "string").map((s) => ClientEvent.parse(JSON.parse(s)));
  }
}

const readyFixture = json("server-ready.json");
const ATTEMPT = readyFixture.attempt as string;
const server = (file: string, over: object = {}) => ({ data: JSON.stringify({ ...json(file), ...over }) });

function connect() {
  const socket = new FakeSocket();
  const events: string[] = [];
  const frames: ArrayBuffer[] = [];
  const closed: Closed[] = [];
  const connection = createConnection({
    url: "ws://test/api/v1/voice",
    attemptId: ATTEMPT,
    ticket: "secret-ticket",
    clientId: "bcb05f04-87d8-5c9f-8b06-bcdae50440b1",
    epoch: 0,
    ack: 0,
    socket: () => socket,
    onEvent: (e) => events.push(e.type),
    onAudio: (f) => frames.push(f),
    onClose: (c) => closed.push(c),
  });
  socket.onopen!({});
  return { socket, connection, events, frames, closed };
}

describe("connection", () => {
  afterEach(() => vi.useRealTimers());

  it("says hello first and sends nothing else until ready", () => {
    const { socket, connection } = connect();
    expect(connection.sendAudio(new ArrayBuffer(1032))).toBe(false);
    connection.send("mute", { muted: true });
    expect(socket.messages.map((m) => [m.type, m.seq])).toEqual([["hello", 1]]);
    expect(socket.sent).toHaveLength(1);
  });

  it("adopts the epoch and durable ack, numbers commands and answers pings", () => {
    const { socket, connection, closed } = connect();
    socket.onmessage!(server("server-ready.json", { seq: 1 }));
    expect([connection.ready, connection.epoch, connection.ack]).toEqual([true, 1, 1]);
    socket.onmessage!(server("server-answer.committed.json", { seq: 2, eventSeq: 9 }));
    socket.onmessage!(server("server-ping.json", { seq: 3 }));
    expect(closed).toEqual([]);
    expect(socket.messages.at(-1)).toMatchObject({ type: "pong", seq: 2, ack: 9, epoch: 1 });
  });

  it.each([
    ["audio before ready", () => ({ data: new ArrayBuffer(968) })],
    ["an event before ready", () => server("server-question.json", { seq: 1 })],
    ["another attempt", () => server("server-ready.json", { seq: 1, attempt: "00000000-0000-0000-0000-000000000001" })],
    ["a skipped sequence", () => server("server-ready.json", { seq: 2 })],
    ["an unknown type", () => ({ data: load("invalid", "voice-unknown-type.json") })],
  ])("closes on %s and sends no audio afterwards", (_name, message) => {
    const { socket, connection, closed, frames } = connect();
    socket.onmessage!(message());
    expect(closed[0]!.error!.code).toBe("PROTOCOL_ERROR");
    expect(socket.closedWith).toBe(4008);
    expect(connection.sendAudio(new ArrayBuffer(1032))).toBe(false);
    expect(frames).toEqual([]);
  });

  it("reports a refused ticket with the server's reason and never becomes ready", () => {
    const { socket, connection, closed } = connect();
    const late = socket.onmessage!;
    late(server("server-error.json", { seq: 1, epoch: 0 }));
    socket.onclose!({ code: 1008 });
    expect(closed).toEqual([{ code: 1008, error: expect.objectContaining({ code: json("server-error.json").body.code }) }]);
    expect(connection.ready).toBe(false);
    expect(socket.sent).toHaveLength(1);
    late(server("server-ready.json", { seq: 2 })); // a retired socket is ignored
    expect(connection.ready).toBe(false);
  });

  it("drops a frame rather than queue more than 320 ms", () => {
    const { socket, connection } = connect();
    socket.onmessage!(server("server-ready.json", { seq: 1 }));
    socket.bufferedAmount = MAX_BUFFERED_BYTES - 1032;
    expect(connection.sendAudio(new ArrayBuffer(1032))).toBe(true);
    socket.bufferedAmount += 1;
    expect(connection.sendAudio(new ArrayBuffer(1032))).toBe(false);
  });

  it("gives up if ready never arrives", () => {
    vi.useFakeTimers();
    const { closed } = connect();
    vi.advanceTimersByTime(10_000);
    expect(closed[0]!.error!.code).toBe("READY_TIMEOUT");
  });
});

function room(...files: (string | [string, object])[]): RoomState {
  return files.reduce<RoomState>((state, entry) => {
    const [file, body] = typeof entry === "string" ? [entry, {}] : entry;
    const event = json(file);
    Object.assign(event.body, body);
    return roomReducer(state, { type: "server", event: ServerEvent.parse(event), now: 1000 });
  }, initialRoom);
}

describe("room state", () => {
  it("takes the deadline from server times only", () => {
    expect(room("server-ready.json").deadline).toBe(1000 + 20 * 60_000);
    expect(formatClock(20 * 60_000)).toBe("20:00");
    expect(formatClock(-5)).toBe("0:00");
  });

  it("replaces a caption by segment and marks saved only on commit", () => {
    let state = room(
      "server-ready.json",
      ["server-caption.partial.json", { segmentId: "seg-1", text: "The price" }],
      ["server-caption.final.json", { segmentId: "seg-1", text: "The price cache" }],
      ["server-caption.final.json", { segmentId: "seg-2", text: "expires every five minutes." }],
    );
    expect(state.lines.filter((l) => l.who === "you").map((l) => l.status)).toEqual(["provisional", "provisional"]);
    expect(state.saved).toBe(0);
    const commit = ServerEvent.parse(json("server-answer.committed.json"));
    state = roomReducer(state, { type: "server", event: commit, now: 0 });
    state = roomReducer(state, { type: "server", event: commit, now: 0 }); // delivered twice
    expect(state.lines.filter((l) => l.who === "you")).toEqual([
      { key: expect.any(String), who: "you", text: "The price cache expires every five minutes.", status: "saved" },
    ]);
    expect(state.saved).toBe(1);
    expect(roomStatus(state).title).toBe("Answer saved");
  });

  it("labels a shortened caption", () => {
    expect(room("server-answer.committed.truncated.json").lines[0]!.status).toBe("shortened");
  });

  it("keeps unsaved speech visibly unsaved when the connection stops", () => {
    const state = roomReducer(room("server-ready.json", "server-caption.partial.json"), {
      type: "stopped",
      code: "CLOSE_1006",
      message: "Lost.",
      retry: true,
    });
    expect(state.lines.at(-1)!.status).toBe("unsaved");
    expect([state.capture, state.playout, state.transport]).toEqual(["off", "idle", "idle"]);
    expect(roomStatus(state).title).toBe("The interview is paused");
  });
});

describe("conversation status", () => {
  const prompt = (kind: string) => room("server-ready.json", ["server-question.json", { kind }]);

  it("never invites an answer to the greeting or the closing line", () => {
    expect(roomStatus(prompt("opening")).title).toBe("Getting started");
    expect(roomStatus(prompt("closing")).title).toBe("That was the last question");
    expect(roomStatus(prompt("probe")).title).toBe("Your turn. I am listening");
  });

  it("separates speaking, listening, processing and muted", () => {
    const asked = prompt("core");
    const title = (change: Partial<RoomState>) => roomStatus({ ...asked, ...change }).title;
    expect(title({ playout: "playing" })).toBe("AI interviewer is speaking");
    expect(title({ playout: "playing", speaking: true })).toBe("You are speaking");
    expect(title({ awaiting: true })).toBe("Answer saved");
    expect(title({ capture: "muted", awaiting: true })).toBe("You are muted");
  });

  it("clears a repeat prompt once words arrive, but not an end request", () => {
    const after = (action: string) =>
      roomReducer(room("server-ready.json", ["server-recover.json", { action }]), {
        type: "server",
        event: ServerEvent.parse(json("server-caption.partial.json")),
        now: 0,
      }).notice;
    expect(after("repeat")).toBeNull();
    expect(after("confirm_end")).not.toBeNull();
  });
});

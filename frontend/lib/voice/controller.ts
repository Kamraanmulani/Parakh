// Owns one interview in this tab: microphone, ticket, socket, playback and the deadline.
// Everything asynchronous is bound to the run that started it, so nothing left over from an
// earlier connection can act on a later one.
import type { Result } from "../api";
import { createConnection, type Closed, type Connection, type SocketFactory } from "./connection";
import { decodeFrame, INPUT_SAMPLES, OUTPUT_SAMPLES, PREFIX_BYTES } from "./frames";
import type { Media, OpenMedia, PlaybackEvent } from "./media";
import type { ClientType, ServerEvent } from "./protocol";
import type { RoomAction } from "./state";
import { level, SpeechDetector } from "./vad";

/** About two seconds of frames that could not be sent. */
const STALLED_FRAMES = 60;

export interface Services {
  snapshot(attemptId: string): Promise<
    Result<{ status: string; epoch: number; lastSeq: number; allowedActions: readonly string[] }>
  >;
  ticket(
    attemptId: string,
    body: { deviceReady: true; lastEpoch: number; clientId: string; takeover: boolean },
  ): Promise<Result<{ ticket: string; expectedEpoch: number }>>;
  finish(attemptId: string, epoch: number, key: string): Promise<Result<unknown>>;
}

export interface ControllerOptions {
  attemptId: string;
  services: Services;
  openMedia: OpenMedia;
  socket: SocketFactory;
  url: string;
  clientId: () => Promise<string>;
  dispatch: (action: RoomAction) => void;
  /** The server has confirmed the interview is over. */
  onCompleted: () => void;
  now?: () => number;
}

interface Speech {
  generation: number;
  turnId: string;
  nextFrame: number;
  short: boolean; // a short payload arrived, which can only be the last
  done: boolean; // ended, interrupted or abandoned: later frames are stale
}

export function createInterview(options: ControllerOptions) {
  const { attemptId, services, dispatch } = options;
  const now = options.now ?? (() => performance.now());
  const detector = new SpeechDetector();
  let run = 0;
  let busy = false;
  let connection: Connection | null = null;
  let media: Media | null = null;
  let speech: Speech | null = null;
  let muted = false;
  let micLost = false;
  let promptId: string | null = null;
  let questionAt: number | null = null;
  let onsetAt = 0;
  let streamId = 0;
  let nextFrame = 0;
  let stalled = 0;
  let epoch = 0;
  let ack = 0;
  let deadline: ReturnType<typeof setTimeout> | undefined;
  let finishKey: string | null = null;

  const playing = () => speech !== null && !speech.done;

  function teardown() {
    run++;
    busy = false;
    clearTimeout(deadline);
    if (connection) {
      epoch = connection.epoch;
      ack = connection.ack;
      connection.close();
    }
    connection = null;
    media?.close();
    media = null;
    speech = null;
    detector.reset();
  }

  function stop(code: string, message: string, retry: boolean, terminal = false) {
    teardown();
    dispatch({ type: "stopped", code, message, retry, terminal });
  }

  const capture = () => (micLost ? "unavailable" : muted ? "muted" : "listening");

  // -- playback --------------------------------------------------------------

  /** Stop the current generation and report what was actually heard. */
  async function cut(report: "speech" | "manual" | "abandoned") {
    const current = speech;
    const link = connection;
    if (!current || current.done || !media) return;
    current.done = true;
    const started = now();
    dispatch({ type: "playout", playout: report === "abandoned" ? "idle" : "interrupted" });
    const playedSamples = await media.flush();
    if (!link || link !== connection) return;
    const { generation, turnId } = current;
    if (report === "abandoned") {
      return link.send("playback.end", { generation, playedSamples, state: "interrupted" });
    }
    link.send("interrupt", { generation, playedSamples, source: report });
    const interruptMs = now() - (report === "speech" ? onsetAt : started);
    link.send("telemetry", { turnId, generation, interruptMs: Math.max(0, interruptMs) });
  }

  function onPlayback({ type, generation, played }: PlaybackEvent) {
    const current = speech;
    if (!connection || !current || current.done || current.generation !== generation) return;
    const report = { generation, playedSamples: played };
    if (type === "overflow") {
      void cut("abandoned");
      return dispatch({
        type: "notice",
        notice: { code: "PLAYBACK_CUT", message: "The sound fell behind and was cut.", action: "repeat" },
      });
    }
    if (type === "ended") {
      current.done = true;
      connection.send("playback.end", { ...report, state: "ended" });
      return dispatch({ type: "playout", playout: "idle" });
    }
    connection.send("playback.progress", { ...report, state: "playing" });
    if (type !== "started") return;
    dispatch({ type: "playout", playout: "playing" });
    if (questionAt !== null) {
      connection.send("telemetry", { turnId: current.turnId, generation, audibleMs: Math.max(0, now() - questionAt) });
      questionAt = null;
    }
  }

  function onAudio(data: ArrayBuffer) {
    const current = speech;
    if (!current || current.done || !media) return; // late frames of a cancelled generation
    let frame;
    try {
      frame = decodeFrame(data, "output", data.byteLength < PREFIX_BYTES + OUTPUT_SAMPLES * 2);
    } catch {
      return stop("PROTOCOL_ERROR", "The connection sent broken audio.", true);
    }
    if (frame.id !== current.generation) return;
    if (current.short || frame.number !== current.nextFrame) {
      void cut("abandoned");
      return dispatch({
        type: "notice",
        notice: { code: "PLAYBACK_GAP", message: "Some of the question was lost.", action: "repeat" },
      });
    }
    current.nextFrame++;
    current.short = frame.samples.length < OUTPUT_SAMPLES;
    media.push(frame.samples);
  }

  // -- microphone --------------------------------------------------------------

  function onFrame(frame: ArrayBuffer) {
    const link = connection;
    if (!link?.ready || muted || micLost) return;
    const hint = (type: Extract<ClientType, "speech.start" | "speech.stop">) =>
      link.send(type, { streamId, sampleIndex: nextFrame * INPUT_SAMPLES });
    const signal = detector.push(level(new Int16Array(frame, PREFIX_BYTES)), playing());
    if (signal === "onset") {
      onsetAt = now();
      if (playing()) media?.duck(true);
      dispatch({ type: "speaking", speaking: true });
      hint("speech.start");
    } else if (signal === "sustained") {
      if (playing()) void cut("speech");
    } else if (signal === "offset") {
      media?.duck(false);
      dispatch({ type: "speaking", speaking: false });
      hint("speech.stop");
    }
    const stamp = new DataView(frame);
    stamp.setUint32(0, streamId);
    stamp.setUint32(4, nextFrame++); // a frame that is not sent still counts, so the gap shows
    stalled = link.sendAudio(frame) ? 0 : stalled + 1;
    if (stalled >= STALLED_FRAMES) stop("SLOW_NETWORK", "The network is too slow to carry your voice.", true);
  }

  // -- events --------------------------------------------------------------------

  function onEvent(event: ServerEvent) {
    dispatch({ type: "server", event, now: now() });
    switch (event.type) {
      case "ready": {
        streamId = event.body.streamId;
        nextFrame = stalled = 0;
        detector.reset();
        media?.clearInput();
        promptId = event.body.activePrompt?.turnId ?? promptId;
        dispatch({ type: "capture", capture: capture() });
        if (muted) connection?.send("mute", { muted });
        if (event.body.deadlineAt) {
          const left = Date.parse(event.body.deadlineAt) - Date.parse(event.body.serverNow);
          deadline = setTimeout(
            () => stop("DEADLINE_PASSED", "The interview time has ended.", false, true),
            Math.max(0, left),
          );
        }
        break;
      }
      case "question":
        promptId = event.body.turnId;
        questionAt = now();
        break;
      case "audio.begin":
        speech = { ...event.body, nextFrame: 0, short: false, done: false };
        media?.begin(event.body.generation);
        dispatch({ type: "playout", playout: "buffering" });
        break;
      case "audio.end":
        if (playing() && speech!.generation === event.body.generation) media?.end();
        break;
      case "audio.cancel":
        if (speech?.generation === event.body.generation) void cut("abandoned");
        break;
      case "completed":
        teardown();
        options.onCompleted();
        break;
    }
  }

  function onClose({ error, code }: Closed) {
    const terminal = error?.code === "DEADLINE_PASSED" || error?.code === "ATTEMPT_CLOSED";
    stop(
      error?.code ?? `CLOSE_${code}`,
      error?.message ?? (code === 1012 ? "The service is restarting." : "The connection was lost."),
      !terminal,
      terminal,
    );
  }

  // -- commands --------------------------------------------------------------------

  async function join(takeover = false) {
    if (busy || connection) return;
    busy = true;
    const mine = ++run;
    const stale = () => mine !== run;
    dispatch({ type: "connecting", again: epoch > 0 });
    try {
      // First, while the click that asked for this still counts as a user gesture.
      let opened: Media;
      try {
        opened = await options.openMedia({
          onFrame: (frame) => !stale() && onFrame(frame),
          onPlayback: (event) => !stale() && onPlayback(event),
          onMicLost: () => {
            if (stale()) return;
            micLost = true;
            connection?.send("mute", { muted: true });
            dispatch({ type: "capture", capture: "unavailable" });
          },
          onSound: (blocked) => !stale() && dispatch({ type: "sound", blocked }),
        });
      } catch {
        if (!stale()) stop("MICROPHONE", "The microphone could not be opened. Allow it, then try again.", true);
        return;
      }
      if (stale()) return opened.close();
      media = opened;
      micLost = false;
      media.setMuted(muted);
      const clientId = await options.clientId();

      for (let tries = 0; ; tries++) {
        const snapshot = await services.snapshot(attemptId);
        if (stale()) return;
        if (!snapshot.ok) return stop(snapshot.code, snapshot.message, true);
        const { allowedActions, status, lastSeq } = snapshot.data;
        if (!allowedActions.includes("start") && !allowedActions.includes("resume")) {
          if (status === "completed") {
            teardown();
            return options.onCompleted();
          }
          return stop("NOT_AVAILABLE", "This interview cannot be joined now.", false);
        }
        const ticket = await services.ticket(attemptId, {
          deviceReady: true,
          lastEpoch: snapshot.data.epoch,
          clientId,
          takeover,
        });
        if (stale()) return;
        const moved = ticket.ok ? ticket.data.expectedEpoch !== snapshot.data.epoch : ticket.code === "STALE_EPOCH";
        if (moved && tries === 0) continue;
        if (!ticket.ok) {
          if (ticket.code !== "TAKEOVER_REQUIRED") return stop(ticket.code, ticket.message, true);
          teardown();
          return dispatch({ type: "takeover" });
        }
        connection = createConnection({
          url: options.url,
          attemptId,
          ticket: ticket.data.ticket,
          clientId,
          epoch: snapshot.data.epoch,
          ack: Math.min(Math.max(ack, lastSeq), lastSeq),
          socket: options.socket,
          onEvent: (event) => !stale() && onEvent(event),
          onAudio: (frame) => !stale() && onAudio(frame),
          onClose: (closed) => !stale() && onClose(closed),
        });
        return;
      }
    } finally {
      if (!stale()) busy = false;
    }
  }

  /** Close everything without telling the server the interview is over. */
  function leave() {
    teardown();
    dispatch({ type: "left" });
  }

  async function finish() {
    const known = connection?.epoch ?? epoch;
    teardown(); // capture stops the moment the choice is confirmed
    dispatch({ type: "left" });
    finishKey ??= crypto.randomUUID();
    const result = await services.finish(attemptId, known, finishKey);
    if (result.ok) return options.onCompleted();
    if (result.kind === "api" && !result.retryable) finishKey = null;
    dispatch({
      type: "stopped",
      code: "FINISH_UNCONFIRMED",
      message: "Ending was not confirmed by the service. Your saved answers are kept.",
      retry: true,
    });
  }

  return {
    join,
    leave,
    finish,
    interrupt: () => void cut("manual"),
    control(type: "repeat" | "clarify" | "skip") {
      if (promptId) connection?.send(type, { turnId: promptId });
    },
    mute(next: boolean) {
      muted = next;
      media?.setMuted(next);
      media?.clearInput();
      media?.duck(false);
      detector.reset();
      connection?.send("mute", { muted: next });
      dispatch({ type: "speaking", speaking: false });
      if (connection?.ready) dispatch({ type: "capture", capture: capture() });
    },
    async replaceMic() {
      const mine = run;
      try {
        await media?.replaceMic();
      } catch {
        return;
      }
      if (mine !== run || !media) return;
      micLost = false;
      media.setMuted(muted);
      connection?.send("mute", { muted });
      dispatch({ type: "capture", capture: capture() });
      dispatch({ type: "notice", notice: null });
    },
    async resumeSound() {
      await media?.resume();
    },
  };
}

export type Interview = ReturnType<typeof createInterview>;

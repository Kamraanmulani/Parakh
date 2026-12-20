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
/** Waits before automatic reconnects; the last one repeats. */
const BACKOFF_MS = [250, 500, 1000, 2000, 5000];
/** After this many failed reconnects in a row the candidate is asked to press the button. */
const MAX_RECONNECTS = 8;
/** Looks for the server's confirmation of an interview that ended without telling us. */
const CONFIRM_MS = [0, 500, 1000, 2000, 4000];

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
  /** 0..1, spreads the reconnects of many browsers. */
  random?: () => number;
}

interface Speech {
  generation: number;
  turnId: string;
  nextFrame: number;
  firstByteAt: number | null; // received, which is not yet audible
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
  // Timings (S8), all on this page's monotonic clock. Null means not observed.
  let voiceRunAt = 0; // first frame of the current run of sound
  let lastVoicedAt: number | null = null;
  let replyDue = false; // the server saved what ended at `lastVoicedAt`
  let restoredAt: number | null = null; // first sign the network was back
  let resumeMs: number | null = null; // waiting for a prompt to report it with
  let wasReady = false;
  let streamId = 0;
  let nextFrame = 0;
  let stalled = 0;
  let epoch = 0;
  let ack = 0;
  let deadline: ReturnType<typeof setTimeout> | undefined;
  let finishKey: string | null = null;
  let finishEpoch = -1;
  let ending = false;
  let completed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let reconnects = 0;
  let waitingForNetwork = false;
  let endsAt: number | null = null; // the server's deadline on the local clock
  let drainMs = 0;
  const random = options.random ?? Math.random;

  const playing = () => speech !== null && !speech.done;

  function teardown() {
    run++;
    busy = false;
    clearTimeout(deadline);
    clearTimeout(retry);
    retry = undefined;
    waitingForNetwork = false;
    if (connection) {
      epoch = connection.epoch;
      ack = connection.ack;
      connection.close();
    }
    connection = null;
    media?.close();
    media = null;
    speech = null;
    lastVoicedAt = resumeMs = null;
    replyDue = false;
    detector.reset();
  }

  function stop(code: string, message: string, retry: boolean, terminal = false) {
    teardown();
    dispatch({ type: "stopped", code, message, retry, terminal });
  }

  function complete() {
    if (completed) return;
    completed = true;
    teardown();
    options.onCompleted();
  }

  /** The interview is over as far as this tab knows: show the receipt only once the server agrees. */
  async function confirm() {
    const mine = run;
    for (const wait of CONFIRM_MS) {
      if (wait) await new Promise((resolve) => setTimeout(resolve, wait));
      if (mine !== run) return;
      const snapshot = await services.snapshot(attemptId);
      if (mine !== run) return;
      if (snapshot.ok && snapshot.data.status === "completed") return complete();
    }
  }

  function expire() {
    stop("DEADLINE_PASSED", "The interview time has ended.", false, true);
    void confirm();
  }

  function armDeadline() {
    clearTimeout(deadline);
    if (endsAt !== null) deadline = setTimeout(expire, Math.max(0, endsAt - now()));
  }

  /** The link dropped. Release everything, then try again with a fresh ticket. */
  function lose(code: string, message: string, serverMs = 0) {
    teardown();
    if (endsAt !== null && now() >= endsAt) return expire();
    if (reconnects >= MAX_RECONNECTS) return stop(code, message, true);
    dispatch({ type: "lost" });
    armDeadline();
    const step = BACKOFF_MS[Math.min(reconnects++, BACKOFF_MS.length - 1)]!;
    const jittered = Math.min(step * (0.8 + random() * 0.4), BACKOFF_MS.at(-1)!);
    retry = setTimeout(() => void join(false, true), Math.max(serverMs, jittered));
  }

  const capture = () => (micLost ? "unavailable" : muted ? "muted" : "listening");

  /** Sends only real, finite, bounded durations; anything unmeasured is left out. */
  function sendTiming(
    link: Connection,
    turnId: string,
    generation: number,
    values: { audibleMs?: number | null; interruptMs?: number; bufferMs?: number | null; resumeMs?: number | null },
  ) {
    const measured = Object.fromEntries(
      Object.entries(values).filter(([, ms]) => typeof ms === "number" && ms >= 0 && ms <= 86_400_000),
    );
    if (Object.keys(measured).length) link.send("telemetry", { turnId, generation, ...measured });
  }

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
    // `flush` resolved: the queue is empty, so this is when the page fell silent.
    sendTiming(link, turnId, generation, { interruptMs: now() - (report === "speech" ? voiceRunAt : started) });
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
    const rendered = now(); // the first sample left the queue for the speaker
    const reply = replyDue && lastVoicedAt !== null;
    sendTiming(connection, current.turnId, generation, {
      audibleMs: reply ? rendered - lastVoicedAt! : null, // includes the silence that ended the turn
      bufferMs: current.firstByteAt === null ? null : rendered - current.firstByteAt,
      resumeMs,
    });
    if (reply) {
      lastVoicedAt = null;
      replyDue = false;
    }
    resumeMs = null;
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
    current.firstByteAt ??= now();
    current.short = frame.samples.length < OUTPUT_SAMPLES;
    media.push(frame.samples);
  }

  // -- microphone --------------------------------------------------------------

  function onFrame(frame: ArrayBuffer) {
    const link = connection;
    if (!link?.ready || muted || micLost || ending) return;
    const hint = (type: Extract<ClientType, "speech.start" | "speech.stop">) =>
      link.send(type, { streamId, sampleIndex: nextFrame * INPUT_SAMPLES });
    const signal = detector.push(level(new Int16Array(frame, PREFIX_BYTES)), playing());
    if (detector.voicedRun === 1) voiceRunAt = now();
    if (detector.hearingSpeech) {
      lastVoicedAt = now();
      replyDue = false; // still talking: a reply to the earlier part is not the wait
    }
    if (signal === "onset") {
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
    if (stalled >= STALLED_FRAMES) lose("SLOW_NETWORK", "The network is too slow to carry your voice.");
  }

  // -- events --------------------------------------------------------------------

  function onEvent(event: ServerEvent) {
    // While ending, only the last saved answer and the receipt still matter.
    if (ending && !["answer.committed", "completed", "ping"].includes(event.type)) return;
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
        reconnects = 0;
        drainMs = 0;
        resumeMs = wasReady && restoredAt !== null ? now() - restoredAt : null;
        restoredAt = null;
        wasReady = true;
        endsAt = event.body.deadlineAt
          ? now() + Math.max(0, Date.parse(event.body.deadlineAt) - Date.parse(event.body.serverNow))
          : null;
        armDeadline();
        break;
      }
      case "question":
        promptId = event.body.turnId;
        break;
      case "answer.committed":
        replyDue = lastVoicedAt !== null;
        break;
      case "audio.begin":
        speech = { ...event.body, nextFrame: 0, firstByteAt: null, short: false, done: false };
        media?.begin(event.body.generation);
        dispatch({ type: "playout", playout: "buffering" });
        break;
      case "audio.end":
        if (playing() && speech!.generation === event.body.generation) media?.end();
        break;
      case "audio.cancel":
        if (speech?.generation === event.body.generation) void cut("abandoned");
        break;
      case "draining":
        drainMs = event.body.retryAfterMs;
        break;
      case "completed":
        complete();
        break;
    }
  }

  function onClose({ error, code }: Closed) {
    if (ending) return; // the finish request is the authority now
    const reason = error?.code ?? `CLOSE_${code}`;
    const message =
      error?.message ?? (code === 1012 ? "The service is restarting." : "The connection was lost.");
    if (reason === "DEADLINE_PASSED") return expire();
    if (reason === "ATTEMPT_CLOSED") {
      stop(reason, message, false, true);
      return void confirm();
    }
    // Another tab or server owns it now, or the two sides disagree: never fight for it unasked.
    const mistake =
      reason === "STALE_EPOCH" ||
      reason === "PROTOCOL_ERROR" ||
      (error ? !error.retryable : code === 1008 || code === 1009);
    if (mistake) return stop(reason, message, true);
    lose(reason, message, code === 1012 ? drainMs : 0);
  }

  // -- commands --------------------------------------------------------------------

  /** `again` marks an automatic reconnect, whose temporary failures are retried. */
  async function join(takeover = false, again = false) {
    if (busy || connection || ending || completed) return;
    if (!again) {
      clearTimeout(retry);
      reconnects = 0;
    }
    retry = undefined;
    waitingForNetwork = false;
    busy = true;
    const mine = ++run;
    const stale = () => mine !== run;
    dispatch({ type: "connecting", again: again || epoch > 0 });
    const refused = (result: { code: string; message: string; retryable: boolean; retryAfterMs: number | null }) => {
      if (again && result.retryable) return lose(result.code, result.message, result.retryAfterMs ?? 0);
      stop(result.code, result.message, true);
    };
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
        if (!snapshot.ok) return refused(snapshot);
        if (again) restoredAt ??= now(); // a socket drop: the first proof the link is back
        const { allowedActions, status, lastSeq } = snapshot.data;
        if (!allowedActions.includes("start") && !allowedActions.includes("resume")) {
          if (status === "completed") return complete();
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
          if (ticket.code === "DEADLINE_PASSED") return expire();
          if (ticket.code !== "TAKEOVER_REQUIRED") return refused(ticket);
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
    if (ending || completed) return;
    ending = true;
    clearTimeout(retry);
    retry = undefined;
    // Capture stops the moment the choice is confirmed. A live socket stays open so the server
    // can save what it already recognized and send the receipt.
    if (!connection?.ready) teardown();
    media?.close();
    media = null;
    speech = null;
    detector.reset();
    dispatch({ type: "ending" });
    const known = connection?.epoch ?? epoch;
    if (finishEpoch !== known) {
      finishEpoch = known;
      finishKey = null;
    }
    finishKey ??= crypto.randomUUID();
    const result = await services.finish(attemptId, known, finishKey);
    ending = false;
    if (result.ok) return complete();
    if (completed) return;
    if (result.kind === "api" && !result.retryable) finishKey = null;
    stop(
      "FINISH_UNCONFIRMED",
      result.code === "STALE_EPOCH"
        ? "Ending was not confirmed: this interview moved to another tab or connection. Return to it to end it."
        : "Ending was not confirmed by the service. Your saved answers are kept.",
      true,
    );
  }

  /** The browser says the network is gone: stop capture now instead of waiting to notice. */
  function offline() {
    if (ending || completed || (!connection && !retry && !busy) || (!connection && epoch === 0)) return;
    teardown();
    waitingForNetwork = true;
    restoredAt = null;
    dispatch({ type: "lost" });
    armDeadline();
  }

  function online() {
    if (!waitingForNetwork) return;
    reconnects = 0;
    restoredAt = now();
    void join(false, true);
  }

  return {
    join,
    leave,
    finish,
    offline,
    online,
    /** A withdrawal that the service did not confirm. The microphone stays off. */
    withdrawUnconfirmed: () =>
      stop("WITHDRAW_UNCONFIRMED", "Withdrawal was not confirmed by the service. Your microphone is off.", true),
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

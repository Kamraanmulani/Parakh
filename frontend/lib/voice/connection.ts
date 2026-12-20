// One `/api/v1/voice` socket: hello, ready, then ordered JSON and PCM. A connection is never
// reused; once closed, every late callback from it is dropped.
import { encodeFrame, INPUT_SAMPLES } from "./frames";
import { parseServerEvent, SUBPROTOCOL, type ClientBody, type ClientType, type ServerEvent } from "./protocol";

/** 320 ms of input frames, the most that may wait in the socket. */
export const MAX_BUFFERED_BYTES = 10 * encodeFrame(0, 0, new Int16Array(INPUT_SAMPLES)).byteLength;
const POLICY = 4008; // browsers may only close with 1000 or 3000-4999

export interface SocketLike {
  binaryType: string;
  readonly readyState: number;
  readonly bufferedAmount: number;
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number }) => void) | null;
  send(data: string | ArrayBuffer): void;
  close(code?: number): void;
}

export type SocketFactory = (url: string, protocol: string) => SocketLike;

export interface Closed {
  code: number;
  /** The server's own explanation, when it sent one before closing. */
  error: { code: string; message: string; retryable: boolean } | null;
}

export interface ConnectionOptions {
  url: string;
  attemptId: string;
  ticket: string;
  clientId: string;
  epoch: number;
  ack: number;
  socket: SocketFactory;
  onEvent: (event: ServerEvent) => void;
  onAudio: (frame: ArrayBuffer) => void;
  /** Called once, unless the page closed the connection itself. */
  onClose: (closed: Closed) => void;
  readyTimeoutMs?: number;
}

export function createConnection(options: ConnectionOptions) {
  const socket = options.socket(options.url, SUBPROTOCOL);
  socket.binaryType = "arraybuffer";
  let { epoch, ack } = options;
  let sent = 0;
  let received = 0;
  let ready = false;
  let dead = false;
  let error: Closed["error"] = null;

  const timer = setTimeout(() => fail("READY_TIMEOUT", "The interviewer did not answer."), options.readyTimeoutMs ?? 10_000);

  function retire(code: number) {
    if (dead) return false;
    dead = true;
    ready = false;
    clearTimeout(timer);
    socket.onopen = socket.onmessage = socket.onclose = null;
    try {
      socket.close(code);
    } catch {
      // already closing
    }
    return true;
  }

  function fail(code: string, message: string) {
    if (retire(POLICY)) options.onClose({ code: POLICY, error: { code, message, retryable: true } });
  }

  function write(type: ClientType, body: unknown) {
    socket.send(
      JSON.stringify({ v: 1, type, id: crypto.randomUUID(), attempt: options.attemptId, epoch, seq: ++sent, ack, body }),
    );
  }

  socket.onopen = () => write("hello", { ticket: options.ticket, clientId: options.clientId });

  socket.onmessage = ({ data }) => {
    if (dead) return;
    if (data instanceof ArrayBuffer) {
      if (!ready) return fail("PROTOCOL_ERROR", "Audio arrived before the interview was ready.");
      return options.onAudio(data);
    }
    const event = typeof data === "string" ? parseServerEvent(data) : null;
    if (!event || event.attempt !== options.attemptId || event.seq !== received + 1) {
      return fail("PROTOCOL_ERROR", "The connection sent something unexpected.");
    }
    received = event.seq;
    if (event.type === "error") {
      error = event.body; // the close follows
    } else if (event.type === "ready") {
      if (ready || event.epoch !== event.body.epoch) return fail("PROTOCOL_ERROR", "The connection restarted oddly.");
      ready = true;
      clearTimeout(timer);
      epoch = event.body.epoch;
      ack = event.body.lastSeq;
    } else if (!ready || event.epoch !== epoch) {
      return fail("PROTOCOL_ERROR", "The connection sent something out of order.");
    }
    if ("eventSeq" in event && event.eventSeq) ack = Math.max(ack, event.eventSeq);
    if (event.type === "ping") write("pong", event.body);
    options.onEvent(event);
  };

  socket.onclose = ({ code }) => {
    if (retire(1000)) options.onClose({ code, error });
  };

  return {
    get ready() {
      return ready;
    },
    get epoch() {
      return epoch;
    },
    get ack() {
      return ack;
    },
    /** Control messages. Nothing is sent before `ready`. */
    send<T extends ClientType>(type: T, body: ClientBody<T>) {
      if (ready && socket.readyState === 1) write(type, body);
    },
    /** False when the frame was not sent, which leaves a gap the server will notice. */
    sendAudio(frame: ArrayBuffer) {
      if (!ready || socket.readyState !== 1 || socket.bufferedAmount + frame.byteLength > MAX_BUFFERED_BYTES) {
        return false;
      }
      socket.send(frame);
      return true;
    },
    close() {
      retire(1000);
    },
  };
}

export type Connection = ReturnType<typeof createConnection>;

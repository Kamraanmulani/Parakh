// interview.v1 JSON events, both directions (backend.md "Voice contract").
// Anything that does not match exactly is rejected before it is dispatched.
import { z } from "zod";
import { ApiErrorBody } from "../schemas/http";

export const SUBPROTOCOL = "interview.v1";
export const MAX_JSON_BYTES = 16_384;

const id = z.guid();
const date = z.iso.datetime({ offset: true });
const count = z.int().min(0);
const eventSeq = z.int().min(1);
const duration = z.number().min(0).max(86_400_000).nullable().optional();
const kind = z.enum(["opening", "core", "probe", "clarification", "repeat", "closing"]);
const action = z.enum(["repeat", "replay", "device", "reconnect", "confirm_end", "rescreen"]);

const envelope = { v: z.literal(1), id, attempt: id, epoch: count, seq: z.int().min(1), ack: count };

function event<T extends string, B extends z.ZodType>(type: T, body: B) {
  return z.strictObject({ ...envelope, type: z.literal(type), body });
}

const audio = z.strictObject({ turnId: id, generation: count });
const caption = z.strictObject({ segmentId: z.string(), text: z.string() });
const nonce = z.strictObject({ nonce: z.string() });

export const Ready = z.strictObject({
  epoch: count,
  serverNow: date,
  deadlineAt: date.nullable(),
  lastSeq: count,
  activePrompt: z
    .strictObject({
      turnId: id,
      text: z.string(),
      kind,
      delivery: z.enum(["planned", "started", "complete", "interrupted", "unknown"]),
    })
    .nullable(),
  lastCommittedTurnId: id.nullable(),
  streamId: count,
  // Anything else cannot be captured or played correctly.
  media: z.strictObject({
    encoding: z.literal("pcm16le"),
    channels: z.literal(1),
    inputHz: z.literal(16000),
    inputSamples: z.literal(512),
    outputHz: z.literal(24000),
    outputSamples: z.literal(480),
  }),
});

export const ServerEvent = z.discriminatedUnion("type", [
  event("ready", Ready),
  event("question", z.strictObject({ turnId: id, text: z.string(), kind })).extend({
    eventSeq: eventSeq.nullable().optional(),
  }),
  event("audio.begin", audio),
  event("audio.end", audio),
  event("audio.cancel", z.strictObject({ generation: count, reason: z.string() })),
  event("caption.partial", caption),
  event("caption.final", caption),
  event(
    "answer.committed",
    z.strictObject({
      turnId: id,
      promptTurnId: id,
      segmentIds: z.array(z.string()),
      text: z.string(),
      startMs: count.nullable(),
      endMs: count.nullable(),
      truncated: z.literal(true).nullable().optional(),
    }),
  ).extend({ eventSeq }),
  event("time.warning", z.strictObject({ remainingS: count, scope: z.enum(["topic", "session"]) })),
  event("recover", z.strictObject({ code: z.string(), message: z.string(), action })),
  event("ping", nonce),
  event("draining", z.strictObject({ retryAfterMs: count })),
  event("error", ApiErrorBody),
  event("completed", z.strictObject({ attemptId: id, status: z.literal("completed"), endedAt: date })).extend({
    eventSeq: eventSeq.nullable().optional(),
  }),
]);

const turn = z.strictObject({ turnId: id });
const speech = z.strictObject({ streamId: count, sampleIndex: count });
const playback = z.strictObject({
  generation: count,
  playedSamples: count,
  state: z.enum(["playing", "ended", "interrupted"]),
});

export const ClientEvent = z.discriminatedUnion("type", [
  event("hello", z.strictObject({ ticket: z.string(), clientId: id })),
  event("speech.start", speech),
  event("speech.stop", speech),
  event("mute", z.strictObject({ muted: z.boolean() })),
  event("repeat", turn),
  event("clarify", turn),
  event("skip", turn),
  event(
    "interrupt",
    z.strictObject({ generation: count, playedSamples: count, source: z.enum(["speech", "manual"]) }),
  ),
  event("playback.progress", playback),
  event("playback.end", playback),
  event(
    "telemetry",
    z.strictObject({
      turnId: id,
      generation: count,
      audibleMs: duration,
      interruptMs: duration,
      bufferMs: duration,
      resumeMs: duration,
    }),
  ),
  event("pong", nonce),
]);

export type ServerEvent = z.infer<typeof ServerEvent>;
export type ClientEvent = z.infer<typeof ClientEvent>;
export type ClientType = ClientEvent["type"];
export type ClientBody<T extends ClientType> = Extract<ClientEvent, { type: T }>["body"];
export type Ready = z.infer<typeof Ready>;
export type PromptKind = z.infer<typeof kind>;
export type RecoverAction = z.infer<typeof action>;

export function parseServerEvent(text: string): ServerEvent | null {
  // UTF-8 is at most 3 bytes per UTF-16 unit, so most messages need no encoding pass.
  if (text.length * 3 > MAX_JSON_BYTES && new TextEncoder().encode(text).length > MAX_JSON_BYTES) return null;
  try {
    const parsed = ServerEvent.safeParse(JSON.parse(text));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

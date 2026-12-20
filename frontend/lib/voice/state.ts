// What the room shows. Pure: every change comes from an observed event, never from a guess
// about what the server will do next.
import type { PromptKind, RecoverAction, ServerEvent } from "./protocol";

export type Transport = "idle" | "connecting" | "ready" | "reconnecting" | "terminal";
export type Capture = "off" | "listening" | "muted" | "unavailable";
export type Playout = "idle" | "buffering" | "playing" | "interrupted";

export interface Line {
  key: string;
  who: "ai" | "you";
  text: string;
  status: "asked" | "interrupted" | "provisional" | "saved" | "shortened" | "unsaved";
}

export interface Notice {
  code: string;
  message: string;
  action: RecoverAction | null;
}

export interface RoomState {
  transport: Transport;
  capture: Capture;
  playout: Playout;
  speaking: boolean;
  /** An answer was saved and no new prompt has arrived yet. */
  awaiting: boolean;
  prompt: { turnId: string; text: string; kind: PromptKind } | null;
  lines: Line[];
  saved: number;
  /** `performance.now()` value at which the server's deadline falls. */
  deadline: number | null;
  warning: { scope: "topic" | "session"; endsAt: number } | null;
  notice: Notice | null;
  soundBlocked: boolean;
  takeover: boolean;
  /** The candidate confirmed the end and the service has not answered yet. */
  ending: boolean;
  /** Why the room stopped: shown instead of the controls. */
  stopped: { code: string; message: string; retry: boolean } | null;
}

export const initialRoom: RoomState = {
  transport: "idle",
  capture: "off",
  playout: "idle",
  speaking: false,
  awaiting: false,
  prompt: null,
  lines: [],
  saved: 0,
  deadline: null,
  warning: null,
  notice: null,
  soundBlocked: false,
  takeover: false,
  ending: false,
  stopped: null,
};

export type RoomAction =
  | { type: "connecting"; again: boolean }
  | { type: "server"; event: ServerEvent; now: number }
  | { type: "stopped"; code: string; message: string; retry: boolean; terminal?: boolean }
  | { type: "takeover" }
  /** The connection dropped and another is on its way. */
  | { type: "lost" }
  | { type: "ending" }
  | { type: "capture"; capture: Capture }
  | { type: "playout"; playout: Playout }
  | { type: "speaking"; speaking: boolean }
  | { type: "sound"; blocked: boolean }
  | { type: "notice"; notice: Notice | null }
  | { type: "left" };

/** Replaces the line with the same key, so captions update in place and nothing is listed twice. */
function upsert(lines: Line[], line: Line): Line[] {
  const at = lines.findIndex((l) => l.key === line.key);
  return at < 0 ? [...lines, line] : lines.map((old, i) => (i === at ? line : old));
}

const discarded = (lines: Line[]) =>
  lines.map((l): Line => (l.status === "provisional" ? { ...l, status: "unsaved" } : l));

function halt(state: RoomState, transport: Transport): RoomState {
  return {
    ...state,
    transport,
    capture: "off",
    playout: "idle",
    speaking: false,
    awaiting: false,
    warning: null,
    notice: null,
    soundBlocked: false,
    ending: false,
    lines: discarded(state.lines),
  };
}

function fromServer(state: RoomState, event: ServerEvent, now: number): RoomState {
  switch (event.type) {
    case "ready": {
      const { activePrompt, deadlineAt, serverNow, lastCommittedTurnId } = event.body;
      // Saved before the connection dropped, but never shown here. Its words are not guessed.
      const restored = !!lastCommittedTurnId && !state.lines.some((l) => l.key === lastCommittedTurnId);
      const prompt = activePrompt && {
        turnId: activePrompt.turnId,
        text: activePrompt.text,
        kind: activePrompt.kind,
      };
      return {
        ...state,
        transport: "ready",
        stopped: null,
        takeover: false,
        ending: false,
        notice: restored
          ? { code: "RESTORED", message: "Your progress was restored. Your last answer is saved.", action: null }
          : null,
        awaiting: restored && !prompt,
        prompt: prompt ?? state.prompt,
        lines: prompt
          ? upsert(state.lines, { key: prompt.turnId, who: "ai", text: prompt.text, status: "asked" })
          : state.lines,
        // Both times are the server's, so the browser's clock never matters.
        deadline: deadlineAt ? now + Math.max(0, Date.parse(deadlineAt) - Date.parse(serverNow)) : null,
      };
    }
    case "question": {
      const { turnId, text, kind } = event.body;
      return {
        ...state,
        prompt: { turnId, text, kind },
        awaiting: false,
        notice: null,
        warning: state.warning?.scope === "session" ? state.warning : null,
        lines: upsert(state.lines, { key: turnId, who: "ai", text, status: "asked" }),
      };
    }
    case "caption.partial":
    case "caption.final": {
      const { segmentId, text } = event.body;
      // Words arriving answer a "please repeat" or silence prompt, so it has served its purpose.
      const answered = state.notice?.action === "repeat" || state.notice?.action === "device";
      return {
        ...state,
        notice: answered ? null : state.notice,
        lines: upsert(state.lines, { key: segmentId, who: "you", text, status: "provisional" }),
      };
    }
    case "answer.committed": {
      const { turnId, segmentIds, text, truncated } = event.body;
      if (state.lines.some((l) => l.key === turnId)) return state;
      const merged = new Set(segmentIds);
      return {
        ...state,
        awaiting: true,
        saved: state.saved + 1,
        notice: null,
        lines: [
          ...state.lines.filter((l) => !merged.has(l.key)),
          { key: turnId, who: "you", text, status: truncated ? "shortened" : "saved" },
        ],
      };
    }
    case "time.warning":
      return { ...state, warning: { scope: event.body.scope, endsAt: now + event.body.remainingS * 1000 } };
    case "recover":
      return { ...state, awaiting: false, notice: event.body };
    case "audio.cancel":
      // Only a cut the candidate made or heard: a superseded generation was never "their" interruption.
      return event.body.reason === "speech" || event.body.reason === "manual"
        ? {
            ...state,
            lines: state.lines.map((l) =>
              l.key === state.prompt?.turnId ? { ...l, status: "interrupted" as const } : l,
            ),
          }
        : state;
    case "completed":
      return halt(state, "terminal");
    default:
      return state;
  }
}

export function roomReducer(state: RoomState, action: RoomAction): RoomState {
  switch (action.type) {
    case "connecting":
      return {
        ...state,
        transport: action.again ? "reconnecting" : "connecting",
        stopped: null,
        takeover: false,
        ending: false,
      };
    case "lost":
      return { ...halt(state, "reconnecting"), stopped: null, takeover: false };
    case "ending":
      return { ...halt(state, "idle"), stopped: null, takeover: false, ending: true };
    case "server":
      return fromServer(state, action.event, action.now);
    case "stopped":
      return {
        ...halt(state, action.terminal ? "terminal" : "idle"),
        stopped: { code: action.code, message: action.message, retry: action.retry },
      };
    case "takeover":
      return { ...halt(state, "idle"), takeover: true };
    case "capture":
      return { ...state, capture: action.capture, speaking: action.capture === "listening" && state.speaking };
    case "playout":
      return { ...state, playout: action.playout };
    case "speaking":
      return { ...state, speaking: action.speaking };
    case "sound":
      return { ...state, soundBlocked: action.blocked };
    case "notice":
      return { ...state, notice: action.notice };
    case "left":
      return halt(state, "idle");
  }
}

export interface Status {
  title: string;
  detail: string;
  orb: "ai" | "you" | "listen" | "think" | "still";
}

/** The one headline, in order of what matters most to the person speaking. */
export function roomStatus(s: RoomState): Status {
  const say = (title: string, detail: string, orb: Status["orb"] = "still"): Status => ({ title, detail, orb });
  if (s.stopped) return say("The interview is paused", "Your microphone is off.");
  if (s.ending) return say("Ending the interview…", "Your microphone is off.", "think");
  if (s.transport === "terminal") return say("Interview finished", "Your microphone is off.");
  if (s.transport === "reconnecting") return say("Reconnecting…", "Your saved answers are kept.");
  if (s.transport !== "ready") {
    return s.transport === "connecting"
      ? say("Connecting to the interviewer…", "Your microphone is not live yet.")
      : say("Not connected", "Your microphone is off.");
  }
  if (s.soundBlocked) return say("Sound is paused", "Press Resume audio to hear the interviewer.");
  if (s.capture === "unavailable") return say("We cannot hear your microphone", "Check your device to carry on.");
  if (s.capture === "muted") return say("You are muted", "The interviewer cannot hear you.");
  if (s.speaking) return say("You are speaking", "Your words stay lighter until they are saved.", "you");
  if (s.playout === "playing" || s.playout === "buffering") {
    return say("AI interviewer is speaking", "You can interrupt at any time.", "ai");
  }
  if (s.awaiting) return say("Answer saved", "The interviewer is choosing what to ask next.", "think");
  if (!s.prompt) return say("Waiting for the first question", "It appears here.", "think");
  // Nothing is asked by the greeting or the closing line.
  if (s.prompt.kind === "opening") return say("Getting started", "The first question comes next.", "think");
  if (s.prompt.kind === "closing") return say("That was the last question", "Your receipt opens in a moment. You can also end the interview now.");
  return say("Your turn. I am listening", "Answer in your own words.", "listen");
}

export function formatClock(ms: number): string {
  const seconds = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

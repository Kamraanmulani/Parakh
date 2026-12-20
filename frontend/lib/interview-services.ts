// The room's HTTP calls, its tab identity and the microphone chosen during device setup.
import { api, call } from "@/lib/api";
import { getSnapshot } from "@/lib/candidate";
import { responses } from "@/lib/schemas/http";
import { sessions } from "@/lib/session";
import type { Services } from "@/lib/voice/controller";

/** In memory only: it survives the move from /join to the room, not a reload. */
export const chosenMic = { deviceId: "" };

export const services: Services = {
  snapshot: (id) => getSnapshot(id),

  async ticket(id, body) {
    const csrf = await sessions.token("candidate");
    if (!csrf.ok) return csrf;
    return call(responses.issueVoiceTicket, () =>
      api.POST("/api/v1/attempts/{id}/voice-ticket", {
        params: { path: { id }, header: { "X-CSRF-Token": csrf.data } },
        body,
      }),
    );
  },

  async finish(id, epoch, key) {
    const csrf = await sessions.token("candidate");
    if (!csrf.ok) return csrf;
    return call(responses.finishAttempt, () =>
      api.POST("/api/v1/attempts/{id}/finish", {
        params: { path: { id }, header: { "X-CSRF-Token": csrf.data, "Idempotency-Key": key } },
        body: { epoch },
      }),
    );
  },
};

/**
 * A tab identifier that survives refresh. It proves nothing. A duplicated tab copies session
 * storage, so another open tab holding the same value makes this one take a new one.
 */
export async function tabClientId(attemptId: string): Promise<string> {
  const key = `voice-client:${attemptId}`;
  const stored = sessionStorage.getItem(key);
  if (stored && typeof BroadcastChannel === "undefined") return stored;
  if (stored && owned.has(stored)) return stored;
  let id = stored ?? crypto.randomUUID();
  if (typeof BroadcastChannel !== "undefined") {
    const channel = new BroadcastChannel("voice-tabs");
    if (stored) {
      const taken = await new Promise<boolean>((resolve) => {
        channel.onmessage = (e) => e.data?.held === stored && resolve(true);
        channel.postMessage({ who: stored });
        setTimeout(() => resolve(false), 150);
      });
      if (taken) id = crypto.randomUUID();
    }
    // Stays open for the life of the page, answering later tabs.
    channel.onmessage = (e) => e.data?.who === id && channel.postMessage({ held: id });
  }
  owned.add(id);
  sessionStorage.setItem(key, id);
  return id;
}

const owned = new Set<string>();

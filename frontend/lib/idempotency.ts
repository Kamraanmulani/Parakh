// One Idempotency-Key per operation. An uncertain outcome keeps the key and the exact body, so
// pressing again repeats the same request; a definite answer or changed input starts a new one.
import type { Result } from "@/lib/api";

export function createOperation<B>(newKey: () => string = () => crypto.randomUUID()) {
  let held: { fingerprint: string; key: string; body: B } | null = null;
  let running = false;

  /** Returns null when the previous press is still in flight. */
  async function run<T>(
    fingerprint: string,
    build: () => B,
    send: (body: B, key: string) => Promise<Result<T>>,
  ): Promise<Result<T> | null> {
    if (running) return null;
    running = true;
    try {
      if (held?.fingerprint !== fingerprint) held = { fingerprint, key: newKey(), body: build() };
      const result = await send(held.body, held.key);
      const uncertain = !result.ok && (result.kind !== "api" || result.retryable || (result.status ?? 0) >= 500);
      if (!uncertain) held = null;
      return result;
    } finally {
      running = false;
    }
  }

  return { run };
}

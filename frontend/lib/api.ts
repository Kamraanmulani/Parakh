// Typed client plus runtime validation. Generated paths already include /api/v1,
// so the base URL is only ever an origin ("" in the browser).
import createClient from "openapi-fetch";
import type { z } from "zod";
import { transport } from "@transport";
import type { paths } from "@/generated/api";
import { ApiErrorBody } from "@/lib/schemas/http";

export function createApi(baseUrl = "", fetcher: typeof fetch = transport) {
  return createClient<paths>({ baseUrl, fetch: (request) => fetcher(request), credentials: "same-origin" });
}

export const api = createApi();

export interface Failure {
  ok: false;
  /** api: the server refused; invalid: it broke the contract; network: it was not reached. */
  kind: "api" | "invalid" | "network";
  status: number | null;
  code: string;
  message: string;
  requestId: string | null;
  retryable: boolean;
  retryAfterMs: number | null;
  fields: { path: string; message: string }[];
}

export type Result<T> = { ok: true; data: T } | Failure;

export function failure(kind: Failure["kind"], code: string, message: string, extra: Partial<Failure> = {}): Failure {
  return {
    ok: false, kind, code, message,
    status: null, requestId: null, retryable: false, retryAfterMs: null, fields: [],
    ...extra,
  };
}

const UNEXPECTED = "The service sent something this page does not understand.";
const UNREACHABLE = "The service could not be reached.";

/** Never invents data: a missing or malformed response is always a failure. */
export async function call<S extends z.ZodType | null>(
  schema: S,
  send: () => Promise<{ data?: unknown; error?: unknown; response: Response }>,
): Promise<Result<S extends z.ZodType ? z.infer<S> : undefined>> {
  type Data = S extends z.ZodType ? z.infer<S> : undefined;
  let outcome: Awaited<ReturnType<typeof send>>;
  try {
    outcome = await send();
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    if (error instanceof SyntaxError) return failure("invalid", "INVALID_RESPONSE", UNEXPECTED, { retryable: true });
    return failure("network", "NETWORK", UNREACHABLE, { retryable: true });
  }
  const { response } = outcome;
  if (!response.ok) {
    const body = ApiErrorBody.safeParse(outcome.error);
    if (!body.success) {
      // A proxy in front of a stopped API answers with its own 5xx page.
      return response.status >= 500
        ? failure("network", "UNAVAILABLE", UNREACHABLE, { status: response.status, retryable: true })
        : failure("invalid", "INVALID_RESPONSE", UNEXPECTED, { status: response.status });
    }
    const after = Number(response.headers.get("retry-after"));
    return failure("api", body.data.code, body.data.message, {
      status: response.status,
      requestId: body.data.requestId,
      retryable: body.data.retryable,
      retryAfterMs: after > 0 ? after * 1000 : null,
      fields: body.data.fields ?? [],
    });
  }
  if (schema === null) {
    return response.status === 204
      ? { ok: true, data: undefined as Data }
      : failure("invalid", "INVALID_RESPONSE", UNEXPECTED, { status: response.status });
  }
  const parsed = schema.safeParse(outcome.data);
  if (parsed.success) return { ok: true, data: parsed.data as Data };
  return failure("invalid", "INVALID_RESPONSE", UNEXPECTED, {
    status: response.status,
    requestId: response.headers.get("x-request-id"),
    retryable: true,
  });
}

// CSRF tokens live in memory only, one per audience. Cookies are managed by the browser.
import { api, call, failure, type Result } from "@/lib/api";
import { responses } from "@/lib/schemas/http";

export type Audience = "bootstrap" | "recruiter" | "candidate";

export function createSessions(client: typeof api = api) {
  const tokens = new Map<Audience, string>();

  async function get(audience: Audience, signal?: AbortSignal) {
    const result = await call(responses.getSession, () =>
      client.GET("/api/v1/session", { params: { query: { audience } }, signal }),
    );
    if (result.ok && result.data.csrfToken) tokens.set(audience, result.data.csrfToken);
    else if (result.ok) tokens.delete(audience);
    return result;
  }

  async function token(audience: Audience): Promise<Result<string>> {
    if (!tokens.has(audience)) {
      const result = await get(audience);
      if (!result.ok) return result;
    }
    const value = tokens.get(audience);
    return value
      ? { ok: true, data: value }
      : failure("api", "SESSION_EXPIRED", "Sign in again.", { status: 401 });
  }

  async function login(login: string, password: string) {
    tokens.delete("bootstrap"); // always fetch: the bootstrap cookie is single use
    const csrf = await token("bootstrap");
    if (!csrf.ok) return csrf;
    const result = await call(responses.login, () =>
      client.POST("/api/v1/login", {
        params: { header: { "X-CSRF-Token": csrf.data } },
        body: { login, password },
      }),
    );
    if (result.ok && result.data.csrfToken) {
      tokens.delete("bootstrap");
      tokens.set("recruiter", result.data.csrfToken);
    }
    return result;
  }

  async function logout(audience: "recruiter" | "candidate") {
    const csrf = await token(audience);
    if (!csrf.ok) return csrf;
    const result = await call(responses.logout, () =>
      client.POST("/api/v1/logout", {
        params: { header: { "X-CSRF-Token": csrf.data } },
        body: { audience },
      }),
    );
    if (result.ok) tokens.delete(audience);
    return result;
  }

  /** A receipt that carries its own token, such as the invitation exchange. */
  function adopt(audience: Audience, value: string) {
    tokens.delete("bootstrap");
    tokens.set(audience, value);
  }

  return { get, token, login, logout, adopt };
}

export const sessions = createSessions();

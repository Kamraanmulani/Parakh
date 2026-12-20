import { expect, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { signIn } from "./sign-in";

export type Probe = { __requests: number; __tracks: MediaStreamTrack[]; __sockets: string[]; __mode: string };

let recruiter: Awaited<ReturnType<BrowserContext["storageState"]>> | undefined;

/** Issues an invitation as the recruiter, in a context that shares nothing with the candidate. */
export async function invite(browser: Browser) {
  const context = await browser.newContext({ storageState: recruiter });
  const page = await context.newPage();
  // Sign in once and reuse the cookies: the server limits how often a reviewer may sign in.
  await page.goto("/dashboard");
  const signedIn = await page.evaluate(async () => (await fetch("/api/v1/session?audience=recruiter")).json());
  if (!signedIn.authenticated) {
    await signIn(page);
    recruiter = await context.storageState();
  }
  const result = await page.evaluate(async () => {
    const get = async (path: string) => (await fetch(`/api/v1${path}`)).json();
    const session = await get("/session?audience=recruiter");
    const { items } = await get("/roles");
    const response = await fetch(`/api/v1/roles/${items[0].roleId}/invitations`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrfToken,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ candidateAlias: "Fictional Candidate" }),
    });
    if (!response.ok) throw new Error(`invitation ${response.status}`);
    return (await response.json()) as { shareUrl: string; invitationId: string };
  });
  await context.close();
  return result;
}

/** Counts every microphone request and API socket from the first script on the page. */
export async function watch(page: Page) {
  await page.addInitScript(() => {
    const probe = window as unknown as Probe;
    Object.assign(probe, { __requests: 0, __tracks: [], __sockets: [], __mode: "" });
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      probe.__requests++;
      if (probe.__mode === "deny") throw new DOMException("denied", "NotAllowedError");
      if (probe.__mode === "none") throw new DOMException("none", "NotFoundError");
      if (probe.__mode === "ignore") await new Promise((resolve) => setTimeout(resolve, 10_000));
      const stream = await original(constraints);
      probe.__tracks.push(...stream.getTracks());
      return stream;
    };
    const Socket = window.WebSocket;
    window.WebSocket = class extends Socket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols);
        if (String(url).includes("/api/")) probe.__sockets.push(String(url));
      }
    };
  });
}

export const probe = (page: Page) =>
  page.evaluate(() => {
    const p = window as unknown as Probe;
    return { requests: p.__requests, sockets: p.__sockets.length, tracks: p.__tracks.map((t) => t.readyState) };
  });
export const mode = (page: Page, value: string) =>
  page.evaluate((v) => void ((window as unknown as Probe).__mode = v), value);

export const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
export const title = (page: Page, name: string) => page.getByRole("heading", { level: 1, name });

export async function join(page: Page, url: string) {
  await page.goto(url);
  await button(page, "Join interview").click();
  await expect(title(page, "Read this before you decide")).toBeVisible();
}

export async function accept(page: Page) {
  await page.getByRole("radio", { name: /^Accept/ }).check();
  await button(page, "Confirm my choice").click();
  await expect(title(page, "Check your microphone and speaker")).toBeVisible();
}

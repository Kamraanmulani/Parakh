// Candidate entry against the real API, with recruiter and candidate in separate browser contexts.
// Uses Chrome's synthetic microphone: no real audio is captured.
import { expect, test } from "@playwright/test";
import { accept, button, invite, join, mode, probe, title, watch, type Probe } from "./candidate-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

test.beforeEach(({ page }) => watch(page));

test("a preview sends nothing and removes the secret; consent is never preselected", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  const calls: string[] = [];
  page.on("request", (r) => r.url().includes("/api/") && calls.push(r.url()));
  await page.goto(shareUrl);
  await expect(button(page, "Join interview")).toBeVisible();
  await expect(page).toHaveURL("/join");
  expect(calls).toEqual([]);

  await button(page, "Join interview").click();
  await expect(page.getByText("A person reviews the result")).toBeVisible();
  for (const radio of await page.getByRole("radio").all()) await expect(radio).not.toBeChecked();
  await expect(button(page, "Confirm my choice")).toBeDisabled();
  expect(await probe(page)).toEqual({ requests: 0, sockets: 0, tracks: [] });
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  await page.reload(); // the secret is gone; the bound session brings the notice back
  await expect(title(page, "Read this before you decide")).toBeVisible();
});

test("declining ends with a receipt and never touches the microphone", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await page.getByRole("radio", { name: /^Decline/ }).check();
  await button(page, "Confirm my choice").click();
  await expect(title(page, "This interview is closed")).toBeVisible();
  await page.getByRole("link", { name: "See your receipt" }).click();
  await expect(title(page, "You declined the interview")).toBeVisible();
  expect(await probe(page)).toMatchObject({ requests: 0, sockets: 0 });
});

test("a used or revoked link is unavailable and asks for nothing", async ({ page, browser }) => {
  const used = await invite(browser);
  await join(page, used.shareUrl);
  const stranger = await browser.newContext();
  const other = await stranger.newPage();
  await watch(other);
  await other.goto(used.shareUrl);
  await button(other, "Join interview").click();
  await expect(other.getByRole("alert").filter({ hasText: "This link is not available" })).toBeVisible();
  expect(await probe(other)).toMatchObject({ requests: 0, sockets: 0 });
  await stranger.close();
});

test("going straight to the room without consent starts nothing", async ({ page, browser }) => {
  await page.goto("/interview/00000000-0000-4000-8000-000000000000");
  await expect(page.getByText("Open your invitation link")).toBeVisible();
  expect(await probe(page)).toMatchObject({ requests: 0, sockets: 0 });

  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  const session = await page.evaluate(async () => (await fetch("/api/v1/session?audience=candidate")).json());
  await page.goto(`/interview/${session.attemptId}`);
  await expect(page.getByRole("link", { name: "Back to your interview steps" })).toBeVisible();
  expect(await probe(page)).toMatchObject({ requests: 0, sockets: 0 });
});

test("an accepted candidate can test both devices and every track stops on leaving", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);
  expect((await probe(page)).requests).toBe(0); // only a press asks for the microphone
  const next = button(page, "Continue to the interview room");
  await expect(next).toBeDisabled();

  await button(page, "Check my microphone").click();
  await expect(page.getByText("Sound is reaching the microphone.")).toBeVisible();
  await expect(next).toBeDisabled(); // the speaker is still unconfirmed
  await page.getByLabel("Microphone", { exact: true }).selectOption({ index: 1 });
  await expect(page.getByText("Sound is reaching the microphone.")).toBeVisible();
  let state = await probe(page);
  expect(state.tracks.filter((t) => t === "live")).toHaveLength(1);

  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await next.click();
  // The "Interview" heading shows only while the room loads, so wait for the room itself.
  await expect(button(page, "Join interview room")).toBeVisible();
  state = await probe(page);
  expect(state.tracks.length).toBeGreaterThan(0);
  expect(state.tracks.every((t) => t === "ended")).toBe(true);
  expect(state.sockets).toBe(0);
});

test("denial, a missing device, an ignored prompt and a disconnect each recover", async ({ page, browser }) => {
  test.setTimeout(60_000);
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);

  await mode(page, "deny");
  await button(page, "Check my microphone").click();
  await expect(page.getByRole("alert").filter({ hasText: "Microphone is blocked" })).toBeVisible();
  await mode(page, "none");
  await button(page, "Retry").click();
  await expect(page.getByRole("alert").filter({ hasText: "No microphone found" })).toBeVisible();

  await mode(page, "ignore"); // the permission answer arrives after ten seconds
  await button(page, "Retry").click();
  await expect(page.getByText("Still waiting for your answer")).toBeVisible({ timeout: 10_000 });
  await button(page, "Cancel").click();
  await expect.poll(async () => (await probe(page)).tracks, { timeout: 8000 }).toEqual(["ended"]);

  await mode(page, "");
  await button(page, "Check my microphone").click();
  await expect(page.getByText("Sound is reaching the microphone.")).toBeVisible();
  await page.evaluate(() => (window as unknown as Probe).__tracks.at(-1)!.dispatchEvent(new Event("ended")));
  await expect(page.getByRole("alert").filter({ hasText: "Microphone disconnected" })).toBeVisible();
  await button(page, "Retry").click();
  await expect(page.getByText("Sound is reaching the microphone.")).toBeVisible();
});

test("a lost exchange reply is recovered from the session without a second redemption", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  let exchanges = 0;
  await page.route("**/api/v1/invitations/exchange", async (route) => {
    exchanges++;
    const response = await route.fetch(); // the server redeems and sets the cookie
    await page.context().addCookies(
      response
        .headersArray()
        .filter((h) => h.name.toLowerCase() === "set-cookie" && h.value.startsWith("__Host-candidate="))
        .map((h) => ({
          name: "__Host-candidate",
          value: h.value.slice(h.value.indexOf("=") + 1, h.value.indexOf(";")),
          domain: "localhost",
          path: "/",
          secure: true,
          httpOnly: true,
          sameSite: "Lax" as const,
        })),
    );
    await route.abort();
  });
  await join(page, shareUrl);
  expect(exchanges).toBe(1);
});

test("a changed notice needs a fresh decision", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await page.route("**/consent", (route) =>
    route.fulfill({
      status: 409,
      json: { code: "STALE_NOTICE", message: "The notice changed.", retryable: false, requestId: "test" },
    }),
  );
  await page.getByRole("radio", { name: /^Accept/ }).check();
  await button(page, "Confirm my choice").click();
  await expect(page.getByRole("alert").filter({ hasText: "The notice changed" })).toBeVisible();
  await expect(button(page, "Confirm my choice")).toBeDisabled();
});

test("a second link never silently replaces an open interview, and withdrawal asks first", async ({
  page,
  browser,
}) => {
  const first = await invite(browser);
  const second = await invite(browser);
  await join(page, first.shareUrl);
  await accept(page);
  await page.goto(second.shareUrl);
  await button(page, "Join interview").click();
  await expect(title(page, "Another interview is open")).toBeVisible();
  await button(page, "Continue the current one").click();
  await expect(title(page, "Check your microphone and speaker")).toBeVisible();

  await button(page, "Withdraw and delete").click();
  await page.getByRole("dialog").getByRole("button", { name: "Keep my interview" }).click();
  await expect(title(page, "Check your microphone and speaker")).toBeVisible();
  await button(page, "Withdraw and delete").click();
  await page.getByRole("dialog").getByRole("button", { name: "Withdraw and delete" }).click();
  await expect(title(page, "This interview is closed")).toBeVisible();

  await page.goto(second.shareUrl); // a closed interview does not block the next link
  await button(page, "Join interview").click();
  await expect(title(page, "Read this before you decide")).toBeVisible();
});

test("every stage fits a laptop screen without page scrolling", async ({ page, browser }) => {
  const fits = async () => {
    for (const [width, height] of [[1366, 650], [1536, 730]] as const) {
      await page.setViewportSize({ width, height });
      await expect
        .poll(() => page.evaluate(() => document.documentElement.scrollHeight - innerHeight), { message: `${width}×${height}` })
        .toBe(0);
    }
  };
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await fits(); // notice and decision
  await accept(page);
  await button(page, "Check my microphone").click();
  await expect(page.getByText("Sound is reaching the microphone.")).toBeVisible();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await fits(); // device check
  await button(page, "Continue to the interview room").click();
  await expect(button(page, "Join interview room")).toBeVisible();
  await fits(); // room before joining
  await button(page, "Join interview room").click();
  await expect(page.locator("#question-h")).toContainText("?");
  await fits(); // interview running
  await button(page, "End interview").click();
  await button(page, "Yes, end interview").click();
  await expect(title(page, "Your interview is complete")).toBeVisible();
  await fits(); // receipt
});

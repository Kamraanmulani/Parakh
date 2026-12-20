// The room against the real gateway (fixture speech providers). Chrome's synthetic microphone
// only: no real audio is captured and no paid service is called.
import { expect, test, type Browser, type Page } from "@playwright/test";
import { accept, button, invite, join, title } from "./candidate-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

export interface Traffic {
  sent: { type: string; body: Record<string, unknown> }[];
  received: string[];
  framesSent: number;
  framesReceived: number;
  urls: string[];
}

function record(page: Page): Traffic {
  const traffic: Traffic = { sent: [], received: [], framesSent: 0, framesReceived: 0, urls: [] };
  page.on("websocket", (socket) => {
    if (!socket.url().includes("/api/")) return;
    traffic.urls.push(socket.url());
    socket.on("framesent", ({ payload }) => {
      if (typeof payload === "string") traffic.sent.push(JSON.parse(payload));
      else traffic.framesSent++;
    });
    socket.on("framereceived", ({ payload }) => {
      if (typeof payload === "string") traffic.received.push(JSON.parse(payload).type);
      else traffic.framesReceived++;
    });
  });
  return traffic;
}

/** A consented candidate standing at the room's join button. */
async function atRoom(page: Page, browser: Browser) {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);
  await button(page, "Check my microphone").click();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await button(page, "Continue to the interview room").click();
  await expect(button(page, "Join interview room")).toBeVisible();
}

const question = (page: Page) => page.locator("#question-h");
const PLACEHOLDER = "Your first question will appear here.";

test("one socket opens on the click, gets a ticket off the URL and shows the server's question", async ({
  page,
  browser,
}) => {
  await atRoom(page, browser);
  const traffic = record(page);
  expect(traffic.urls).toEqual([]);
  await button(page, "Join interview room").dblclick();

  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText("Mic live", { exact: true })).toBeVisible();
  await expect(question(page)).not.toHaveText(PLACEHOLDER);
  expect(traffic.urls).toEqual(["ws://localhost:3100/api/v1/voice"]);
  expect(traffic.sent[0]!.type).toBe("hello");
  expect(traffic.received.slice(0, 1)).toEqual(["ready"]);
  await expect(page.getByText(/1[0-9]?:[0-5][0-9] left|[0-9]:[0-5][0-9] left/)).toBeVisible();

  // Refresh: the same question comes back, and the stored tab identity is reused.
  // The greeting finishes playing first, then the server asks its first question.
  await expect(question(page)).toContainText("?");
  const asked = await question(page).textContent();
  const clientId = () => page.evaluate(() => Object.values(sessionStorage).join());
  const before = await clientId();
  await page.reload();
  await button(page, "Resume interview").click();
  await expect(question(page)).toHaveText(asked!);
  expect(await clientId()).toBe(before);
  const stored = await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]));
  expect(stored).not.toContain(asked!.slice(0, 20));

  // Ending is not built on the server yet: the page must say so instead of showing a receipt.
  await button(page, "End interview").click();
  await button(page, "Yes, end interview").click();
  await expect(page.getByText("Ending was not confirmed")).toBeVisible();
  await expect(page.getByText("Mic off", { exact: true })).toBeVisible();
});

test("a bad ticket is refused and no audio ever leaves", async ({ page, browser }) => {
  await atRoom(page, browser);
  await page.route("**/voice-ticket", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), ticket: "not-the-ticket" } });
  });
  const traffic = record(page);
  await button(page, "Join interview room").click();
  await expect(page.getByText("Interview paused")).toBeVisible();
  await expect(page.getByText("Mic off", { exact: true })).toBeVisible();
  await page.waitForTimeout(500);
  expect(traffic.framesSent).toBe(0);
  expect(traffic.sent.map((m) => m.type)).toEqual(["hello"]);
  await expect(button(page, "Reconnect")).toBeVisible();
});

test("a second tab must ask before taking over", async ({ page, browser, context }) => {
  await atRoom(page, browser);
  await button(page, "Join interview room").click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();

  const second = await context.newPage();
  await second.goto(page.url());
  await button(second, "Resume interview").click();
  await expect(second.getByText("Open in another tab")).toBeVisible();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await button(second, "Use this tab").click();
  await expect(second.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText("Interview paused")).toBeVisible();

  await button(second, "Withdraw and delete").click();
  await second.getByRole("dialog").getByRole("button", { name: "Withdraw and delete" }).click();
  await expect(title(second, "You withdrew from the interview")).toBeVisible();
});

test("real duplex audio: 16 kHz frames go up in real time and playback is reported from what was rendered", async ({
  page,
  browser,
}) => {
  await atRoom(page, browser);
  const traffic = record(page);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await button(page, "Join interview room").click();

  await expect.poll(() => traffic.sent.some((m) => m.type === "playback.end")).toBe(true);
  expect(traffic.framesReceived).toBeGreaterThan(0);
  const ended = traffic.sent.find((m) => m.type === "playback.end")!.body as { playedSamples: number; state: string };
  // The fixture voice is 2,400 source samples, whatever rate the output device runs at.
  expect(ended.state).toBe("ended");
  expect(Math.abs(ended.playedSamples - 2400)).toBeLessThanOrEqual(2);
  expect(traffic.sent.some((m) => m.type === "playback.progress")).toBe(true);

  const before = traffic.framesSent;
  await page.waitForTimeout(2000);
  const rate = (traffic.framesSent - before) / 2; // 31.25 per second in real time
  expect(rate).toBeGreaterThan(26);
  expect(rate).toBeLessThan(36);

  await button(page, "Mute").click();
  await expect(page.getByText("Mic muted", { exact: true })).toBeVisible();
  await page.waitForTimeout(200);
  const muted = traffic.framesSent;
  await page.waitForTimeout(700);
  expect(traffic.framesSent).toBe(muted);
  await button(page, "Unmute").click();
  await expect.poll(() => traffic.framesSent).toBeGreaterThan(muted);

  // The gateway saw nothing wrong with any of it.
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText("Some audio was lost")).toHaveCount(0);
  expect(errors).toEqual([]);
});

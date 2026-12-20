// F12 against the real gateway and analytics API (scripted speech, synthetic microphone).
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test, type Browser, type Page } from "@playwright/test";
import { accept, button, invite, join, title } from "./candidate-helpers";
import { asReviewer, openReport } from "./report-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

const BACKEND = fileURLToPath(new URL("../../../backend/", import.meta.url));
const shot = async (page: Page, name: string) => {
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true });
};

/** In the room with a microphone that is silent until the test makes it "speak". */
async function connected(page: Page, browser: Browser) {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);
  await button(page, "Check my microphone").click();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await button(page, "Continue to the interview room").click();
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext();
      const out = context.createMediaStreamDestination();
      const gain = context.createGain();
      gain.gain.value = 0;
      const tone = context.createOscillator();
      tone.connect(gain).connect(out);
      tone.start();
      Object.assign(window, { __voice: (on: boolean) => (gain.gain.value = on ? 0.5 : 0) });
      return out.stream;
    };
  });
  await button(page, "Join interview room").click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
}

const voice = (page: Page, on: boolean) =>
  page.evaluate((v) => (window as unknown as { __voice: (on: boolean) => void }).__voice(v), on);

interface Sent {
  turnId: string;
  audibleMs?: number;
  bufferMs?: number;
  resumeMs?: number;
}

test("one real browser turn and a reconnect match the API record", async ({ page, browser, context }) => {
  const telemetry: Sent[] = [];
  page.on("websocket", (ws) =>
    ws.on("framesent", ({ payload }) => {
      if (typeof payload !== "string") return;
      const message = JSON.parse(payload) as { type: string; body: Sent };
      if (message.type === "telemetry") telemetry.push(message.body);
    }),
  );
  await connected(page, browser);
  await expect(page.locator(".rm-state")).toHaveText("Your turn. I am listening");
  const first = await page.locator("#question-h").textContent();

  await voice(page, true);
  await page.waitForTimeout(1500);
  await voice(page, false);
  const silentAt = Date.now();
  await expect(page.locator("#question-h")).not.toHaveText(first!);
  await expect.poll(() => telemetry.filter((t) => t.audibleMs !== undefined).length).toBe(1);
  const observedMs = Date.now() - silentAt;
  const reply = telemetry.find((t) => t.audibleMs !== undefined)!;
  // It covers the silence that ended the turn, and cannot exceed what this test itself waited.
  expect(reply.audibleMs!).toBeGreaterThan(700);
  expect(reply.audibleMs!).toBeLessThan(observedMs + 500);

  await expect(page.locator(".rm-state")).toHaveText("Your turn. I am listening");
  await context.setOffline(true);
  await expect(page.locator(".rm-state")).toHaveText("Reconnecting…");
  await context.setOffline(false);
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect.poll(() => telemetry.filter((t) => t.resumeMs !== undefined).length).toBe(1);
  const resumed = telemetry.find((t) => t.resumeMs !== undefined)!;

  const attemptId = new URL(page.url()).pathname.split("/")[2]!;
  await button(page, "End interview").click();
  await button(page, "Yes, end interview").click();
  await expect(title(page, "Your interview is complete")).toBeVisible();

  const reviewer = await (await browser.newContext()).newPage();
  await asReviewer(reviewer);
  await reviewer.goto("/dashboard");
  const record = await reviewer.evaluate(
    async (id) => (await fetch(`/api/v1/attempts/${id}/timings`)).json(),
    attemptId,
  );
  const row = record.turns.find((t: { turnId: string }) => t.turnId === reply.turnId);
  expect(record.providerMode).toBe("fixture");
  expect(row.audibleMs).toBeCloseTo(reply.audibleMs!, 3);
  expect(row.bufferMs).toBeCloseTo(reply.bufferMs!, 3);
  expect(record.turns.find((t: { turnId: string }) => t.turnId === resumed.turnId).resumeMs).toBeCloseTo(
    resumed.resumeMs!,
    3,
  );
  expect(row.endpointMs).toBeGreaterThan(0);
  expect(row.llmFirstTokenMs).toBeNull();
  console.log("browser turn, API record:", JSON.stringify(row));

  const quality = reviewer.getByRole("region", { name: "Interview quality" });
  await expect(quality.getByText("Fixture providers", { exact: false })).toBeVisible();
  await expect(quality.getByRole("row", { name: /Audible wait/ })).toBeVisible();
  await reviewer.context().close();
});

test("slow, failed, missing and zero turns are shown as recorded", async ({ page }) => {
  const seeded = JSON.parse(
    execFileSync("uv", ["run", "python", "-m", "tests.evaluation.browser_timings"], { cwd: BACKEND, encoding: "utf8" })
      .trim()
      .split("\n")
      .at(-1)!,
  ) as { attemptId: string };
  await openReport(page, seeded.attemptId);
  const panel = page.getByRole("region", { name: "Turn timings" });
  const heading = panel.locator("summary");
  await expect(heading).toContainText("5 turns, slowest audible wait 7.90 s (turn 3)");
  await expect(panel.getByRole("table")).toBeHidden(); // closed until asked for
  await heading.click();
  const rows = panel.getByRole("table").getByRole("row");
  await expect(rows.nth(1)).toContainText("Unavailable"); // the greeting has no audible wait
  await expect(rows.nth(2)).toContainText("1.75 s");
  await expect(rows.nth(3)).toContainText("Model timed out");
  await expect(rows.nth(3)).toContainText("7.90 s");
  await expect(rows.nth(5)).toContainText("No reply");

  await panel.getByRole("button", { name: "Turn 2", exact: true }).click();
  const zero = panel.getByRole("group", { name: "Stages of turn 2" }).getByRole("listitem");
  await expect(zero.filter({ hasText: "Interruption" })).toContainText("0 ms"); // a measured zero, not a gap
  await panel.getByRole("button", { name: "Turn 3", exact: true }).click();
  const stages = panel.getByRole("group", { name: "Stages of turn 3" });
  await expect(stages).toContainText("not added together");
  await panel.getByRole("button", { name: "Show turn 3 in transcript" }).click();
  await expect(page.getByRole("region", { name: "Transcript for timed turn" }).locator("li:focus")).toBeVisible();
  await panel.getByRole("button", { name: "Turn 5", exact: true }).click();
  await expect(panel).toContainText("No reply was produced");
  await expect(page.getByRole("region", { name: "Transcript for timed turn" })).toHaveCount(0);
  await shot(page, "timings-report");

  await page.goto("/dashboard");
  const quality = page.getByRole("region", { name: "Interview quality" });
  await expect(quality.getByRole("row", { name: /Audible wait/ })).toContainText("over target");
  await quality.getByRole("combobox").selectOption("168");
  await expect(quality.getByRole("row", { name: /Resume after reconnect/ })).toBeVisible();
  await shot(page, "timings-dashboard");
  await page.setViewportSize({ width: 360, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await shot(page, "timings-dashboard-360");
});

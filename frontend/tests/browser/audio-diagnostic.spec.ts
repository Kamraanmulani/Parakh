import { expect, test } from "@playwright/test";
import { consent, frames, instrument, read, start, type Probe } from "./helpers";

test.use({
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
  permissions: ["microphone"],
});

test("requests nothing before consent", async ({ page }) => {
  await instrument(page);
  await expect(page.getByRole("button", { name: "Start audio test" })).toBeDisabled();
  await expect(page.getByRole("checkbox")).not.toBeChecked();
  expect(await read(page)).toEqual({ requests: 0, tracks: [], contexts: [] });
});

test("converts at 44.1 and 48 kHz in the real worklet", async ({ page }) => {
  await instrument(page);
  await page.getByRole("button", { name: "Run 44.1 and 48 kHz check" }).click();
  await expect(page.getByTestId("selftest-44100")).toContainText("Pass at 44100 Hz: 56448 in, 20480 out, 40 frames, 0 pending");
  await expect(page.getByTestId("selftest-48000")).toContainText("Pass at 48000 Hz: 61440 in, 20480 out, 40 frames, 0 pending");
  expect((await read(page)).requests).toBe(0);
});

for (const rate of ["44100", "48000"]) {
  test(`captures, meters, plays and releases at ${rate} Hz`, async ({ page }) => {
    await instrument(page);
    await consent(page);
    await page.getByLabel("Context rate").selectOption(rate);
    await start(page);
    await expect(page.getByTestId("capture")).toContainText(`Context ${rate} Hz`);
    await expect.poll(() => frames(page)).toBeGreaterThan(20);
    await page.getByRole("button", { name: /Measure echo/ }).click();
    await expect(page.getByTestId("echo")).toContainText("during playback", { timeout: 10_000 });
    await page.getByRole("button", { name: "Stop and release microphone" }).click();
    await expect(page.getByTestId("status")).toHaveText("Microphone off");
    expect(await read(page)).toEqual({ requests: 1, tracks: ["ended"], contexts: ["closed"] });
    await expect(page.getByLabel("Sanitized findings")).toHaveValue(new RegExp(`"contextRate": ${rate}`));
  });
}

test("releases the microphone on consent withdrawal and on leaving the page", async ({ page }) => {
  await instrument(page);
  await consent(page);
  await start(page);
  await expect(page.getByTestId("status")).toHaveText("Microphone on");
  await page.getByRole("checkbox").uncheck();
  await expect(page.getByTestId("status")).toHaveText("Microphone off");
  await consent(page);
  await start(page);
  await expect(page.getByTestId("status")).toHaveText("Microphone on");
  await page.getByRole("link", { name: "Back to start" }).click();
  await expect(page).toHaveURL("/login");
  expect(await read(page)).toEqual({ requests: 2, tracks: ["ended", "ended"], contexts: ["closed", "closed"] });
});

test("stops a track that arrives after the user cancelled", async ({ page }) => {
  await instrument(page);
  await page.evaluate(() => ((window as unknown as Probe).__delayMs = 500));
  await consent(page);
  await start(page);
  await page.getByRole("button", { name: "Stop and release microphone" }).click();
  await expect.poll(async () => (await read(page)).tracks).toEqual(["ended"]);
  await expect(page.getByTestId("status")).toHaveText("Microphone off");
  expect((await read(page)).contexts).toEqual(["closed"]);
});

test("records device changes and recovers from a lost microphone", async ({ page }) => {
  await instrument(page);
  await consent(page);
  await start(page);
  await expect(page.getByTestId("status")).toHaveText("Microphone on");
  await page.evaluate(() => navigator.mediaDevices.dispatchEvent(new Event("devicechange")));
  await expect(page.getByTestId("changes")).toHaveText("1");
  await page.evaluate(() => (window as unknown as Probe).__tracks[0]!.dispatchEvent(new Event("ended")));
  await expect(page.getByRole("alert").filter({ hasText: "disconnected" })).toBeVisible();
  expect(await read(page)).toEqual({ requests: 1, tracks: ["ended"], contexts: ["closed"] });
});

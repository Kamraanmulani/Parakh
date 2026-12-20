import { expect, test } from "@playwright/test";
import { consent, instrument, read, start } from "./helpers";

test.use({ launchOptions: { args: ["--use-fake-device-for-media-stream", "--deny-permission-prompts"] } });

test("explains the denial and leaves nothing open", async ({ page }) => {
  await instrument(page);
  await consent(page);
  await start(page);
  await expect(page.getByRole("alert").filter({ hasText: "denied" })).toBeVisible();
  await expect(page.getByTestId("status")).toHaveText("Microphone off");
  expect(await read(page)).toEqual({ requests: 1, tracks: [], contexts: ["closed"] });
});

// F09 against the real gateway and finish endpoint (fixture speech providers, synthetic mic).
import { expect, test, type Browser, type Page, type WebSocketRoute } from "@playwright/test";
import { accept, button, invite, join, title } from "./candidate-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

/** Passes every socket through to the server, keeping a handle that can cut it. */
async function cuttable(page: Page) {
  const sockets: WebSocketRoute[] = [];
  await page.routeWebSocket(/\/api\/v1\/voice$/, (ws) => {
    ws.connectToServer();
    sockets.push(ws);
  });
  return sockets;
}

async function connected(page: Page, browser: Browser) {
  const { shareUrl } = await invite(browser);
  await join(page, shareUrl);
  await accept(page);
  await button(page, "Check my microphone").click();
  await button(page, "Play test sound").click();
  await button(page, "I heard it").click();
  await button(page, "Continue to the interview room").click();
  await button(page, "Join interview room").click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.locator("#question-h")).toContainText("?");
}

async function end(page: Page) {
  await button(page, "End interview").click();
  await button(page, "Yes, end interview").click();
}

test("a dropped connection reconnects by itself, and ending shows a receipt without a score", async ({
  page,
  browser,
}) => {
  const sockets = await cuttable(page);
  await connected(page, browser);
  const asked = await page.locator("#question-h").textContent();

  await sockets[0]!.close({ code: 1012 });
  await expect.poll(() => sockets.length).toBe(2);
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.locator("#question-h")).toHaveText(asked!);

  await end(page);
  await expect(title(page, "Your interview is complete")).toBeVisible();
  await expect(page.getByText("No score or evaluation is shown here.", { exact: false })).toBeVisible();

  // The room is closed for good: a return visit offers only the receipt.
  await page.goto(page.url().replace(/\/complete$/, ""));
  await expect(page.getByText("There is nothing to join right now.")).toBeVisible();
  expect(sockets).toHaveLength(2);
});

test("offline: capture stops, ending stays unconfirmed, and the retry gets the receipt", async ({
  page,
  browser,
  context,
}) => {
  await connected(page, browser);
  await context.setOffline(true);
  await expect(page.getByText("Mic off", { exact: true })).toBeVisible();
  await expect(page.locator(".rm-state")).toHaveText("Reconnecting…");

  await end(page);
  await expect(page.getByText("Ending was not confirmed")).toBeVisible();
  await expect(title(page, "Your interview is complete")).toHaveCount(0);

  await context.setOffline(false);
  await button(page, "Try ending again").click();
  await expect(title(page, "Your interview is complete")).toBeVisible();
});

test("coming back online rejoins the same question", async ({ page, browser, context }) => {
  await connected(page, browser);
  const asked = await page.locator("#question-h").textContent();
  await context.setOffline(true);
  await expect(page.locator(".rm-state")).toHaveText("Reconnecting…");
  await context.setOffline(false);
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.locator("#question-h")).toHaveText(asked!);
});

test("a refused finish keeps the retry, and time running out leads to the receipt page and back", async ({
  page,
  browser,
}) => {
  await connected(page, browser);
  const room = page.url();

  // What a server that cannot finish answers.
  await page.route("**/api/v1/attempts/*/finish", (route) =>
    route.fulfill({
      status: 503,
      json: { code: "NOT_IMPLEMENTED", message: "Not available.", retryable: false, requestId: "test" },
    }),
  );
  await end(page);
  await expect(page.getByText("Ending was not confirmed")).toBeVisible();
  await expect(button(page, "Try ending again")).toBeVisible();

  await page.route("**/api/v1/attempts/*/voice-ticket", (route) =>
    route.fulfill({
      status: 409,
      json: { code: "DEADLINE_PASSED", message: "The interview time has ended.", retryable: false, requestId: "test" },
    }),
  );
  await button(page, "Return to interview").click();
  await expect(page.getByText("Time is up")).toBeVisible();
  await expect(page.locator(".rm-time")).toContainText("0:00 left");
  await page.getByRole("link", { name: "See your receipt" }).click();
  await expect(page.getByText("This interview has not finished")).toBeVisible(); // the server still says live
  await page.getByRole("link", { name: "Back to the interview" }).click();
  await expect(page).toHaveURL(room);
});

// F10: the evidence report against the real API and isolated test database (mocked model).
import { expect, test } from "@playwright/test";
import { forgeQuote, openReport, quote, asReviewer, seedReport, skill } from "./report-helpers";

const CACHE = "Cache correctness";
const UI = "Frontend performance";
const transcript = (page: import("@playwright/test").Page, name: string) =>
  page.getByRole("region", { name: `Transcript for ${name}` });

test("full support shows 70.00, and an exact quote opens highlighted with its question", async ({ page }) => {
  const seeded = seedReport("full");
  await openReport(page, seeded.attemptId);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("70.00");
  await expect(summary).toContainText("100%");
  await expect(skill(page, CACHE)).toContainText("Level 2 of 3");
  await expect(skill(page, CACHE).locator("[aria-current]")).toContainText("Explains the stale window a TTL leaves open.");

  const button = quote(page, "five minutes, buyers may still see the old price until expiry");
  await button.click();
  const panel = transcript(page, CACHE);
  await expect(panel.locator("mark")).toHaveText("five minutes, buyers may still see the old price until expiry");
  await expect(panel).toContainText("A cache entry has a five-minute TTL.");
  await expect(panel).toContainText("about 00:");
  await expect(panel).toContainText("Why asked: The answer mentioned expiry.");
  await expect(panel.locator("li:focus mark")).toHaveCount(1);
  await panel.getByRole("button", { name: "Back to claim" }).first().click();
  await expect(panel).toHaveCount(0);
  await expect(button).toBeFocused();

  // The recorded reason for the follow-up, with its codes, and no model reasoning.
  await skill(page, CACHE).getByText("Why each question was asked").click();
  await expect(skill(page, CACHE)).toContainText("PROBE_STALE_READ · STALE_READ_WINDOW · 700 s left");
  await skill(page, CACHE).getByRole("button", { name: "Show in transcript" }).last().click();
  await expect(panel.locator("li:focus")).toContainText("one minute after the cache refresh?");
  await expect(panel.locator("mark")).toHaveCount(0);

  await page.getByText("How this was assessed").click();
  await expect(page.getByText("scripted-model")).toBeVisible();

  await page.getByRole("main").getByRole("link", { name: "Dashboard" }).click();
  await expect(page).toHaveURL("/dashboard");
});

test("a corrected answer is linked, and a quote after an emoji is highlighted exactly", async ({ page }) => {
  const seeded = seedReport("corrected");
  await openReport(page, seeded.attemptId);
  await quote(page, "memoize the rows").click();
  const panel = transcript(page, UI);
  await expect(panel.locator("mark")).toHaveText("memoize the rows");
  await expect(panel.locator("li", { has: page.locator("mark") })).toContainText(
    "Sorry \u{1F680} to correct that: I profile first, then memoize the rows that rerender.",
  );
  await expect(panel).toContainText("This corrects an earlier answer.");
  await expect(panel).toContainText("Corrected in a later answer.");
});

test("a forged quote is never highlighted and its claim is withheld", async ({ page }) => {
  const seeded = seedReport("full");
  forgeQuote(seeded.reportId);
  await openReport(page, seeded.attemptId);
  await quote(page, "X+").first().click();
  const panel = transcript(page, CACHE);
  await expect(panel.getByRole("alert")).toContainText("The quote is not at the cited position");
  await expect(panel.locator("mark")).toHaveCount(0);
  await expect(skill(page, CACHE)).toContainText("A claim was withheld");
  await expect(quote(page, "X+")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: "Do not rely on this report" })).toBeVisible();
});

test("lost evidence shows 75% coverage and no score, never zero", async ({ page }) => {
  const seeded = seedReport("missing");
  await openReport(page, seeded.attemptId);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("No score");
  await expect(summary).toContainText("75%");
  await expect(summary).not.toContainText("/ 100");
  await expect(skill(page, UI)).toContainText("Insufficient evidence");
  await expect(skill(page, UI)).toContainText("Part of an answer was lost before it was saved.");
  await expect(skill(page, UI)).toContainText("Suggested follow-up");
  await expect(skill(page, UI).locator("[aria-current]")).toHaveCount(0);
});

test("level zero is a supported rating, not missing evidence", async ({ page }) => {
  const seeded = seedReport("zero");
  await openReport(page, seeded.attemptId);
  const api = skill(page, "API design");
  await expect(api).toContainText("Level 0 of 3");
  await expect(api).not.toContainText("Insufficient evidence");
  await expect(page.getByRole("region", { name: "Summary" })).toContainText("/ 100");
});

test("pending polls at the advised pace and stops once the report is there", async ({ page }) => {
  const seeded = seedReport("pending");
  const done = seedReport("full");
  await asReviewer(page);
  const url = `**/api/v1/attempts/${seeded.attemptId}/report`;
  let reads = 0;
  await page.route(url, async (route) => {
    if (++reads < 3) return route.continue(); // the real server: still queued
    // Then the finished report of a second attempt stands in for this one becoming ready.
    const ready = await page.request.get(`/api/v1/attempts/${done.attemptId}/report`);
    return route.fulfill({ response: ready });
  });
  await page.goto(`/reports/${seeded.attemptId}`);
  await expect(page.getByText("Evaluation in progress")).toBeVisible();
  await expect(page.getByRole("region", { name: "Summary" })).toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(4000);
  expect(reads).toBe(3);
});

test("a signed-out visitor sees nothing of the report", async ({ page }) => {
  const seeded = seedReport("full");
  const calls: string[] = [];
  page.on("request", (r) => r.url().includes("/api/v1/attempts") && calls.push(r.url()));
  await page.goto(`/reports/${seeded.attemptId}`);
  await expect(page).toHaveURL("/login");
  expect(calls).toEqual([]);
  expect((await page.request.get(`/api/v1/attempts/${seeded.attemptId}/report`)).status()).toBe(401);
});

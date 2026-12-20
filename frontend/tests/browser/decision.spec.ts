// F11: the human decision against the real API and isolated test database (mocked model).
import { expect, test, type Page } from "@playwright/test";
import { forgeQuote, openReport, quote, seedReport } from "./report-helpers";

const panel = (page: Page) => page.getByRole("region", { name: "Your decision" });
const history = (page: Page) => page.getByRole("region", { name: "Decision history" });
const save = (page: Page) => page.getByRole("button", { name: "Save decision" });
const reason = (page: Page) => page.getByLabel("Reason (required)");
const choose = (page: Page, name: RegExp) => page.getByRole("radio", { name }).check();
const posts = (page: Page) => {
  const sent: { key: string; body: Record<string, unknown> }[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().includes("/decisions"))
      sent.push({ key: r.headers()["idempotency-key"]!, body: r.postDataJSON() });
  });
  return sent;
};

test("nothing is preselected, a reasoned decision is appended and survives a reload", async ({ page }) => {
  const seeded = seedReport("missing");
  const sent = posts(page);
  await openReport(page, seeded.attemptId);
  await expect(panel(page).getByRole("radio", { checked: true })).toHaveCount(0);
  await expect(history(page)).toContainText("No decision yet.");

  await save(page).click();
  await expect(panel(page)).toContainText("Choose Advance, Reject or Request another screen.");
  await expect(panel(page)).toContainText("Write a reason");
  await expect(panel(page)).toContainText("Confirm that you have read the gaps.");
  await choose(page, /Request another screen/);
  await reason(page).fill("The frontend answer was lost.");
  await page.getByText("Override a skill level (optional)").click();
  await page.getByLabel("Override level for Frontend performance").selectOption("2");
  await page.getByRole("checkbox").check();
  await save(page).click();
  await expect(panel(page)).toContainText("Give a reason for this override.");
  expect(sent).toEqual([]); // nothing left the page until it was complete

  await page.getByLabel("Reason for the Frontend performance override").fill("Explained it in a follow-up call.");
  await save(page).dblclick();
  await expect(panel(page)).toContainText("Saved as revision 1.");
  expect(sent).toHaveLength(1);
  expect(sent[0]!.body).toMatchObject({ outcome: "rescreen", expectedRevision: 0, acknowledgeGaps: true });

  await page.reload();
  await expect(history(page)).toContainText("Revision 1");
  await expect(history(page)).toContainText("Request another screen: The frontend answer was lost.");
  await expect(history(page)).toContainText("level 2 (machine: insufficient evidence)");
  // The machine assessment is as it was.
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("No score");
  await expect(summary).toContainText("75%");

  // The reloaded page shows the saved decision, not an empty form.
  await expect(panel(page)).toContainText("Request another screen: The frontend answer was lost.");
  await expect(save(page)).toHaveCount(0);
  const change = page.getByRole("button", { name: "Change decision" });
  await change.click();
  await expect(panel(page).getByRole("radio", { checked: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(save(page)).toHaveCount(0);
  await change.click();
  await choose(page, /^Reject/);
  await reason(page).fill("Second look.");
  await page.getByRole("checkbox").check();
  await save(page).click();
  await expect(panel(page)).toContainText("Saved as revision 2.");
  await expect(panel(page)).toContainText("Reject: Second look.");
  await expect(history(page).getByRole("listitem")).toHaveCount(2);
});

test("an unconfirmed save is repeated with the same key and recorded once", async ({ page }) => {
  const seeded = seedReport("full");
  const sent = posts(page);
  await openReport(page, seeded.attemptId);
  await choose(page, /^Advance/);
  await reason(page).fill("Strong on caching and pagination.");
  await expect(page.getByRole("checkbox")).toHaveCount(0); // no gaps to acknowledge
  let lost = false;
  await page.route("**/decisions", async (route) => {
    if (lost) return route.continue();
    lost = true;
    await route.fetch(); // saved, then the reply is lost
    return route.abort();
  });
  await save(page).click();
  await expect(panel(page)).toContainText("it will not be recorded twice");
  await expect(reason(page)).toHaveValue("Strong on caching and pagination.");
  await save(page).click();
  await expect(panel(page)).toContainText("Saved as revision 1.");
  expect(sent).toHaveLength(2);
  expect(sent[0]!.key).toBe(sent[1]!.key);
  await page.reload();
  await expect(history(page).getByRole("listitem")).toHaveCount(1);
});

test("two reviewers: the second keeps its draft, sees the first and must confirm", async ({ page, context }) => {
  const seeded = seedReport("full");
  const other = await context.newPage();
  await openReport(page, seeded.attemptId);
  await other.goto(page.url());
  await expect(other.getByRole("region", { name: "Summary" })).toBeVisible();
  const sent = posts(other);

  await choose(page, /^Advance/);
  await reason(page).fill("First reviewer: advance.");
  await choose(other, /^Reject/);
  await reason(other).fill("Second reviewer: reject.");
  await save(page).click();
  await expect(panel(page)).toContainText("Saved as revision 1.");

  await save(other).click();
  await expect(panel(other).getByRole("alert")).toContainText("Someone else saved first");
  await expect(history(other)).toContainText("First reviewer: advance.");
  await expect(history(other)).not.toContainText("Second reviewer");
  await expect(reason(other)).toHaveValue("Second reviewer: reject.");
  await expect(other.getByRole("radio", { name: /^Reject/ })).toBeChecked();
  await expect(save(other)).toBeDisabled();
  expect(sent).toHaveLength(1);

  await other.getByRole("button", { name: "I have read it, keep my draft" }).click();
  await save(other).click();
  await expect(panel(other)).toContainText("Saved as revision 2.");
  expect(sent[1]!.body).toMatchObject({ expectedRevision: 1 });
  expect(sent[1]!.key).not.toBe(sent[0]!.key);

  await page.reload();
  await expect(history(page).getByRole("listitem")).toHaveCount(2);
  await expect(history(page).getByRole("listitem").first()).toContainText("Second reviewer: reject.");
});

test("a failed citation blocks the decision", async ({ page }) => {
  const seeded = seedReport("full");
  forgeQuote(seeded.reportId);
  await openReport(page, seeded.attemptId);
  await quote(page, "X+").first().click();
  await expect(panel(page)).toContainText("Decision unavailable");
  await expect(save(page)).toBeDisabled();
});

test("an ended session saves nothing and removes the report", async ({ page, context }) => {
  const seeded = seedReport("full");
  await openReport(page, seeded.attemptId);
  await choose(page, /^Advance/);
  await reason(page).fill("Should not be saved.");
  await context.clearCookies();
  await save(page).click();
  await expect(page.getByRole("alert").filter({ hasText: "Your session has ended" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Summary" })).toHaveCount(0);
});

test("a candidate cannot read or decide", async ({ page, browser }) => {
  const seeded = seedReport("full");
  const candidate = await (await browser.newContext()).newPage();
  await candidate.goto("/join");
  const statuses = await candidate.evaluate(async ({ attemptId, reportId }) => {
    const read = await fetch(`/api/v1/attempts/${attemptId}/report`);
    const write = await fetch(`/api/v1/reports/${reportId}/decisions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": "guess", "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ outcome: "advance", reason: "x", overrides: [], expectedRevision: 0, acknowledgeGaps: true }),
    });
    return [read.status, write.status];
  }, seeded);
  expect(statuses).toEqual([401, 401]);
  await openReport(page, seeded.attemptId);
  await expect(history(page)).toContainText("No decision yet.");
});

test("the decision stays where it starts, with no scrollbar of its own", async ({ page }) => {
  const seeded = seedReport("missing");
  await page.setViewportSize({ width: 1536, height: 730 }); // a 1920x1080 laptop at 125%
  await openReport(page, seeded.attemptId);
  const aside = page.getByRole("complementary", { name: "Decision" });
  const inPage = () => aside.evaluate((e) => Math.round(e.getBoundingClientRect().top + window.scrollY));
  await expect(save(page)).toBeInViewport({ ratio: 1 }); // without any scrolling
  const start = await inPage();
  for (const y of [200, 500, 5000]) {
    await aside.evaluate((_, to) => window.scrollTo(0, to), y);
    expect(await inPage(), `scrolled to ${y}`).toBe(start);
  }
  expect(await aside.evaluate((e) => getComputedStyle(e).overflowY)).toBe("visible");
});

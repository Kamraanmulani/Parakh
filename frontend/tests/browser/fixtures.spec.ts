// `FIXTURES=1` server: committed fixtures, visibly labelled, no API behind it.
import { expect, test } from "@playwright/test";

test.use({ baseURL: "http://localhost:3101" });

test("fixture mode is labelled and serves contract data", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page.getByRole("note")).toContainText("Fixture data. Nothing on this screen is live.");
  await expect(page.getByRole("heading", { name: "Attempts" })).toBeVisible();
  await expect(page.getByRole("listitem").first()).toBeVisible();
});

test("live mode carries no fixture label", async ({ page }) => {
  await page.goto("http://localhost:3100/login");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("note")).toHaveCount(0);
});

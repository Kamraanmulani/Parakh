// No page scrolls sideways at the design's widths. Uses fixture data for private screens.
// Set SHOTS=<folder> to also save full-page screenshots for visual comparison.
import { expect, test } from "@playwright/test";

test.use({ baseURL: "http://localhost:3101" });

const ID = "00000000-0000-4000-8000-000000000000";
const PAGES: [name: string, path: string][] = [
  ["architecture", "/architecture"],
  ["dashboard", "/dashboard"],
  ["role", "/roles/new"],
  ["report", `/reports/${ID}`],
  ["join", "/join"],
  ["login", "http://localhost:3100/login"],
];

for (const width of [360, 768, 1440]) {
  test(`no sideways scroll at ${width}px`, async ({ page }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height: 900 });
    for (const [name, path] of PAGES) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expect(page.locator(".skel")).toHaveCount(0);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, name).toBeLessThanOrEqual(0);
      if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}-${width}.png`, fullPage: true });
    }
  });
}

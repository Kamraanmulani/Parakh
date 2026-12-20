// F13: keyboard, focus, motion, small and zoomed screens, long content.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { button, invite, title } from "./candidate-helpers";
import { asReviewer } from "./report-helpers";

test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

/** Reaches the control with Tab alone, so an unreachable control fails. */
async function tabTo(page: Page, target: Locator) {
  await expect(target).toBeEnabled();
  for (let i = 0; i < 40; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error(`Tab never reached ${target}`);
}

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("a candidate can join, consent, check devices and end using only the keyboard", async ({ page, browser }) => {
  const { shareUrl } = await invite(browser);
  await page.goto(shareUrl);
  const press = async (target: Locator, key = "Enter") => {
    await tabTo(page, target);
    await page.keyboard.press(key);
  };
  await press(button(page, "Join interview"));
  await expect(title(page, "Read this before you decide")).toBeVisible();
  await press(page.getByRole("radio", { name: /^Accept/ }), "Space");
  await press(button(page, "Confirm my choice"));
  await press(button(page, "Check my microphone"));
  await press(button(page, "Play test sound"));
  await press(button(page, "I heard it"));
  await press(button(page, "Continue to the interview room"));
  await press(button(page, "Join interview room"));
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();

  // The end dialog takes focus on the safe choice and gives it back.
  await press(button(page, "End interview"));
  await expect(button(page, "Keep going")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(button(page, "End interview")).toBeFocused();
  await press(button(page, "End interview"));
  await press(button(page, "Yes, end interview"));
  await expect(title(page, "Your interview is complete")).toBeVisible();
});

test("the role drawer closes with Escape and returns focus, with long text on a phone", async ({ page }) => {
  await asReviewer(page);
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/roles/new");
  await page.getByRole("button", { name: "Cache demo · 2 min" }).click();
  const role = `Unbroken${"x".repeat(60)}${Date.now()}`;
  await page.getByLabel("Title").fill(role);
  await page.getByRole("button", { name: "Publish role" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByRole("heading", { name: role })).toBeVisible();
  await drawer.getByLabel("Candidate name (optional)").fill("N".repeat(60));
  await drawer.getByRole("button", { name: "Create invitation" }).click();
  await expect(page.getByTestId("share-url")).toBeVisible();
  const inside = await page.locator(".dpanel").evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(inside, "drawer").toBeLessThanOrEqual(0);
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  expect(await overflow(page), "dashboard").toBeLessThanOrEqual(0);

  const opener = page.getByRole("button", { name: `Open role ${role}`, exact: true });
  await opener.focus();
  await page.keyboard.press("Enter");
  await expect(drawer).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(opener).toBeFocused();
});

// 320 px is 1280 px at 400% zoom; 640 × 360 is 1280 × 720 at 200%.
for (const [width, height] of [[320, 640], [640, 360]] as const) {
  test(`public and entry pages reflow at ${width} × ${height}`, async ({ page }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width, height });
    for (const path of ["/", "/architecture", "/join", "/login"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      expect(await overflow(page), path).toBeLessThanOrEqual(0);
    }
  });
}

test("reduced motion stops running animation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const path of ["/", "/architecture", "/join", "/login"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.mouse.wheel(0, 1500);
    await page.waitForTimeout(400);
    const moving = await page.evaluate(() =>
      document.getAnimations()
        .filter((a) => a.playState === "running" && Number(a.effect?.getComputedTiming().activeDuration) > 100)
        .map((a) => (a.effect as KeyframeEffect).target?.getAttribute("class") ?? "?"),
    );
    expect(moving, path).toEqual([]);
  }
});

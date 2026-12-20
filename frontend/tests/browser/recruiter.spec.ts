// Role publication and invitation links against the real API and the isolated test database.
import { expect, test, type Page } from "@playwright/test";
import { signIn } from "./sign-in";

const skill = (page: Page, n: number) => page.getByRole("region", { name: `Skill ${n}` });
const drawer = (page: Page) => page.getByRole("dialog");

test("invalid weights are refused on the page and nothing is sent", async ({ page }) => {
  await signIn(page);
  await page.goto("/roles/new");
  const posts: string[] = [];
  page.on("request", (r) => r.method() === "POST" && posts.push(r.url()));
  await page.getByRole("button", { name: "Full-stack · 20 min" }).click();
  await skill(page, 1).getByLabel("Weight (%)").fill("30");
  await expect(page.getByText("Short by 10%")).toBeVisible();
  await page.getByRole("button", { name: "Publish role" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Weights total 90%" })).toBeVisible();
  await expect(skill(page, 1).getByLabel("Weight (%)")).toBeFocused();
  expect(posts).toEqual([]);
});

test("a missing scoring level is named beside its own field", async ({ page }) => {
  await signIn(page);
  await page.goto("/roles/new");
  await page.getByRole("button", { name: "Full-stack · 20 min" }).click();
  const level = skill(page, 1).getByLabel("Level 2");
  await level.fill("");
  await page.getByRole("button", { name: "Publish role" }).click();
  await expect(level).toBeFocused();
  await expect(level).toHaveAccessibleDescription("Skill 1: write the level 2 anchor.");
});

test("a lost response and a double press publish one role", async ({ page }) => {
  await signIn(page);
  await page.goto("/roles/new");
  await page.getByRole("button", { name: "Cache demo · 2 min" }).click();
  const title = `Lost response ${Date.now()}`;
  await page.getByLabel("Title").fill(title);

  const keys: string[] = [];
  await page.route("**/api/v1/roles", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    keys.push(route.request().headers()["idempotency-key"]!);
    if (keys.length === 1) {
      await route.fetch(); // the server publishes, then the reply is lost
      return route.abort();
    }
    return route.continue();
  });
  const publish = page.getByRole("button", { name: "Publish role" });
  await publish.click();
  await expect(page.getByRole("alert").filter({ hasText: "Cannot reach the service" })).toBeVisible();
  await publish.dblclick();
  await expect(drawer(page).getByRole("heading", { name: title })).toBeVisible();
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
  await drawer(page).getByRole("button", { name: "Close role details" }).click();
  await expect(page.getByRole("button", { name: `Open role ${title}` })).toHaveCount(1);
});

test("two invitations stay on the original role after it is copied, and one can be revoked", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signIn(page);
  await page.goto("/roles/new");
  await page.getByRole("button", { name: "Full-stack · 20 min" }).click();
  const title = `Original ${Date.now()}`;
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Publish role" }).click();
  await expect(drawer(page).getByRole("heading", { name: title })).toBeVisible();

  const links: string[] = [];
  for (const name of ["First Fictional", "Second Fictional"]) {
    await drawer(page).getByLabel("Candidate name (optional)").fill(name);
    await drawer(page).getByRole("button", { name: "Create invitation" }).click();
    await expect(drawer(page).getByRole("button", { name: `Revoke invitation for ${name}` })).toBeVisible();
    links.push((await page.getByTestId("share-url").textContent())!);
  }
  // The long link must not stretch the dialog past its panel and leave a blank strip.
  const dialogBox = (await drawer(page).boundingBox())!;
  expect(dialogBox.width).toBe((await page.locator(".dpanel").boundingBox())!.width);
  expect(new Set(links).size).toBe(2);
  for (const link of links) expect(link).toMatch(/^http:\/\/localhost:3100\/join#invite=[\w-]{20,}$/);
  await drawer(page).getByRole("button", { name: "Copy link" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(links[1]);
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  await drawer(page).getByRole("link", { name: "Copy to new role" }).click();
  await expect(page.getByLabel("Title")).toHaveValue(`${title} (copy)`);
  await skill(page, 1).getByLabel("Skill name").fill("Changed skill");
  await page.getByRole("button", { name: "Publish role" }).click();
  await expect(drawer(page).getByRole("heading", { name: `${title} (copy)` })).toBeVisible();
  await expect(drawer(page).getByText("No invitations yet.")).toBeVisible();
  await drawer(page).getByRole("button", { name: "Close role details" }).click();

  await page.getByRole("button", { name: `Open role ${title}`, exact: true }).click();
  await expect(drawer(page).getByText("Cache correctness")).toBeVisible();
  await expect(drawer(page).getByText("Changed skill")).toHaveCount(0);
  await drawer(page).getByRole("button", { name: "Revoke invitation for First Fictional" }).click();
  await expect(drawer(page).getByText("revoked", { exact: true })).toBeVisible();
  await expect(drawer(page).getByRole("button", { name: "Revoke invitation for Second Fictional" })).toBeVisible();
});

test("a repeated creation shows no link", async ({ page }) => {
  await signIn(page);
  await page.getByRole("button", { name: /^Open role/ }).first().click();
  let first = true;
  await page.route("**/invitations", async (route) => {
    if (route.request().method() !== "POST" || !first) return route.continue();
    first = false;
    await route.fetch();
    return route.abort();
  });
  await drawer(page).getByRole("button", { name: "Create invitation" }).click();
  await drawer(page).getByRole("button", { name: "Try again" }).click();
  await expect(drawer(page).getByText("No link is shown this time")).toBeVisible();
  await expect(page.getByTestId("share-url")).toHaveCount(0);
});

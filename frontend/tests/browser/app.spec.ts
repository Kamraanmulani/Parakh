// Against the real FastAPI service and the isolated local test database.
import { expect, test, type Page } from "@playwright/test";
import { TEST_LOGIN, TEST_PASSWORD } from "./test-account.mjs";

function apiCalls(page: Page) {
  const calls: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) calls.push(`${request.method()} ${url.pathname}`);
  });
  return calls;
}

async function signIn(page: Page, password = TEST_PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Login").fill(TEST_LOGIN);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

const ID = "00000000-0000-4000-8000-000000000000";

test("every route resolves directly", async ({ page }) => {
  for (const path of [
    "/", "/login", "/dashboard", "/roles/new", `/reports/${ID}`,
    "/join", `/interview/${ID}`, `/interview/${ID}/complete`, "/architecture",
  ]) {
    const response = await page.goto(path);
    expect(response?.status(), path).toBe(200);
    expect(response?.headers()["referrer-policy"]).toBe("no-referrer");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  }
});

test("the root is a public landing page and architecture is public", async ({ page }) => {
  const calls = apiCalls(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("backed by their words");
  await expect(page.getByRole("link", { name: "Recruiter sign in" }).first()).toHaveAttribute("href", "/login");
  await page.getByRole("button", { name: "Interrupt the AI" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Listening to you" })).toBeVisible();
  expect(calls).toEqual([]);
  await page.getByRole("link", { name: "See the architecture" }).click();
  await expect(page.getByRole("heading", { name: "Architecture" })).toBeVisible();
  await expect(page).toHaveTitle("Architecture · Parakh");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.locator("[aria-current]")).toHaveText("Architecture");
});

test("the header carries the logo and every icon link loads", async ({ page }) => {
  await page.goto("/login");
  const brand = page.locator("header .brand");
  await expect(brand).toHaveText("Parakh");
  await expect(brand.locator("svg")).toBeVisible();
  await brand.click();
  await expect(page).toHaveURL("/");
  await page.goto("/join");
  await expect(brand).toHaveText("Parakh");
  await expect(page.locator("header a.brand")).toHaveCount(0); // candidates cannot click away
  await page.goto("/login");
  const icons = await page
    .locator('link[rel="icon"], link[rel="apple-touch-icon"]')
    .evaluateAll((links) => links.map((link) => link.getAttribute("href")!));
  for (const name of ["favicon.ico", "icon.svg", "apple-icon.png"]) {
    expect(icons.filter((href) => href.includes(name)), name).toHaveLength(1);
  }
  for (const href of icons) expect((await page.request.get(href)).status(), href).toBe(200);
});

test("the skip link is the first stop and moves to the content", async ({ page }) => {
  await page.goto("/architecture");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();
});

test("recruiter pages load no data without a session", async ({ page }) => {
  const calls = apiCalls(page);
  await page.goto("/dashboard");
  await expect(page).toHaveURL("/login");
  expect(calls.filter((c) => /roles|attempts/.test(c))).toEqual([]);
});

test("a wrong password is refused", async ({ page }) => {
  await signIn(page, "not-the-password");
  await expect(page.getByRole("alert").filter({ hasText: "Check the sign-in details" })).toBeVisible();
  await expect(page).toHaveURL("/login");
});

test("sign in, read seeded data, reload and sign out", async ({ page, context }) => {
  await signIn(page);
  await expect(page).toHaveURL("/dashboard");
  await expect(page.getByText("Full-stack engineer (20 min)").first()).toBeVisible();
  const cookie = (await context.cookies()).find((c) => c.name === "__Host-recruiter");
  expect(cookie).toMatchObject({ httpOnly: true, secure: true, sameSite: "Lax", path: "/" });
  expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

  await page.reload();
  await expect(page.getByText("Full-stack engineer (20 min)").first()).toBeVisible();

  // Unbuilt operations are 503 under APP_ENV=local and unmounted (404) elsewhere.
  await page.goto(`/reports/${ID}`);
  await expect(page.getByRole("alert").filter({ hasText: "Not available" })).toBeVisible();
  const dashboard = page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Dashboard" });
  await expect(dashboard).toHaveAttribute("aria-current", "true"); // a page inside the dashboard section

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL("/login");
  await page.goto("/dashboard");
  await expect(page).toHaveURL("/login");
});

test("a signed-in recruiter keeps the same header on the architecture page", async ({ page }) => {
  await signIn(page);
  await expect(page).toHaveURL("/dashboard");
  const nav = page.getByRole("navigation", { name: "Main" });
  await nav.getByRole("link", { name: "Architecture" }).click();
  await expect(page).toHaveURL("/architecture");
  await expect(nav.getByRole("link")).toHaveText(["Dashboard", "Architecture"]);
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  await nav.getByRole("link", { name: "Dashboard" }).click();
  await expect(page).toHaveURL("/dashboard");
});

test("a malformed or unreachable service shows a retry, never made-up data", async ({ page }) => {
  await signIn(page);
  await expect(page).toHaveURL("/dashboard");
  let reply = { status: 200, body: '{"items":[{"title":"Invented"}]}' };
  await page.route("**/api/v1/roles", (route) => route.fulfill({ ...reply, contentType: "application/json" }));
  await page.reload();
  await expect(page.getByRole("alert").filter({ hasText: "Unexpected response" })).toBeVisible();
  await expect(page.getByText("Invented")).toHaveCount(0);

  reply = { status: 500, body: "Internal Server Error" };
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Cannot reach the service" })).toBeVisible();

  await page.unroute("**/api/v1/roles");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Full-stack engineer (20 min)").first()).toBeVisible();
});

test("join does nothing on load and candidate pages offer no recruiter navigation", async ({ page }) => {
  const calls = apiCalls(page);
  await page.goto("/join#invite=fictional-secret");
  await expect(page.getByRole("button", { name: "Join interview" })).toBeVisible();
  await expect(page).toHaveURL("/join"); // the secret leaves the address at once
  expect(calls).toEqual([]);
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Dashboard" })).toHaveCount(0);
  await page.goto(`/interview/${ID}`);
  await expect(page.getByText("Open your invitation link")).toBeVisible();
  await expect(page.getByRole("link", { name: "Dashboard" })).toHaveCount(0);
});

test("a candidate session shows its own attempt and no other", async ({ page }) => {
  await signIn(page);
  await expect(page).toHaveURL("/dashboard");
  // Invitations have no screen yet, so issue and redeem one through the same-origin API.
  const attemptId = await page.evaluate(async () => {
    const get = async (path: string) => (await fetch(`/api/v1${path}`)).json();
    const post = async (path: string, csrf: string, body: unknown) => {
      const response = await fetch(`/api/v1${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error(`${path} ${response.status}`);
      return response.json();
    };
    const recruiter = await get("/session?audience=recruiter");
    const { items } = await get("/roles");
    const invitation = await post(`/roles/${items[0].roleId}/invitations`, recruiter.csrfToken, {
      candidateAlias: "Fictional E2E",
    });
    const bootstrap = await get("/session?audience=bootstrap");
    const secret = new URL(invitation.shareUrl).hash.replace("#invite=", "");
    return (await post("/invitations/exchange", bootstrap.csrfToken, { secret })).attemptId as string;
  });

  await page.goto(`/interview/${attemptId}`);
  // Exchanged but not consented: the room offers nothing to join.
  await expect(page.getByText("There is nothing to join right now.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Join interview room" })).toHaveCount(0);
  await page.goto(`/interview/${attemptId}/complete`);
  await expect(page.getByText("This interview has not finished")).toBeVisible();
  await page.goto(`/interview/${ID}`);
  await expect(page.getByRole("alert").filter({ hasText: "not available in this browser" })).toBeVisible();
  await page.goto("/dashboard");
  await expect(page.getByText("Fictional E2E").first()).toBeVisible();
});

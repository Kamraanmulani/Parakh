// Real reports from the API and evaluator (mocked model), seeded into the test database only.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, type BrowserContext, type Page } from "@playwright/test";
import { signIn } from "./sign-in";

const BACKEND = fileURLToPath(new URL("../../../backend/", import.meta.url));

function python(...args: string[]) {
  return execFileSync("uv", ["run", "python", "-m", ...args], { cwd: BACKEND, encoding: "utf8" });
}

export interface Seeded {
  attemptId: string;
  reportId: string;
  turnIds: string[];
  stale: string;
  cache: string;
}

export const seedReport = (kind: "full" | "corrected" | "missing" | "zero" | "pending"): Seeded =>
  JSON.parse(python("tests.evaluation.browser_seed", kind).trim().split("\n").at(-1)!);

/** Evaluates a browser-made interview with the worker code and a mocked model. */
export const gradeAttempt = (attemptId: string) => python("tests.evaluation.browser_seed", "grade", attemptId);

export const forgeQuote = (reportId: string) => python("tests.evaluation.browser_tamper", reportId);

let cookies: Awaited<ReturnType<BrowserContext["storageState"]>>["cookies"] | undefined;

/** Signs in once per worker and reuses the cookie: the server limits reviewer sign-ins. */
export async function asReviewer(page: Page) {
  if (cookies) return page.context().addCookies(cookies);
  await signIn(page);
  cookies = (await page.context().storageState()).cookies;
}

export async function openReport(page: Page, attemptId: string) {
  await asReviewer(page);
  await page.goto(`/reports/${attemptId}`);
  await expect(page.getByRole("region", { name: "Summary" })).toBeVisible();
}

export const skill = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
export const quote = (page: Page, text: string) => page.getByRole("button", { name: new RegExp(`“${text}”`) });

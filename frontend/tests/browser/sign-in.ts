import { expect, type Page } from "@playwright/test";
import { TEST_LOGIN, TEST_PASSWORD } from "./test-account.mjs";

export async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Login").fill(TEST_LOGIN);
  await page.getByLabel("Password", { exact: true }).fill(TEST_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL("/dashboard");
}

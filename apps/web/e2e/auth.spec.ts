import { expect, test } from "@playwright/test";

import { login, mockApi, USER } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("logs in and lands on chat", async ({ page }) => {
  await login(page);
  await expect(
    page.getByRole("heading", { name: "How can Nexus help today?" }),
  ).toBeVisible();
});

test("shows an error for invalid credentials", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(USER.email);
  await page.getByLabel("Password").fill("wrong-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Invalid email or password")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("guards the workspace and logs out from the account menu", async ({
  page,
}) => {
  await page.goto("/memory");
  await page.waitForURL("**/login");

  await login(page);
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await page.waitForURL("**/login");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
});

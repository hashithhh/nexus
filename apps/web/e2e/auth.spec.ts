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
  await page.goto("/settings");
  await page.waitForURL("**/login");

  await login(page);
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await page.waitForURL("**/login");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
});

test("rotated credentials are used when signing out", async ({ page }) => {
  await login(page);
  await page.route(
    "**/api/v1/agents/activity**",
    (route) => route.fulfill({ status: 401 }),
    { times: 1 },
  );
  await page.route("**/api/v1/auth/refresh", (route) =>
    route.fulfill({
      json: {
        access_token: "rotated-access",
        refresh_token: "rotated-refresh",
        user: USER,
      },
    }),
  );
  const retried = page.waitForRequest(
    (request) =>
      request.url().includes("/agents/activity") &&
      request.headers().authorization === "Bearer rotated-access",
  );
  await page.getByRole("link", { name: "Activity", exact: true }).click();
  await retried;
  const logout = page.waitForRequest("**/api/v1/auth/logout");
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  expect((await logout).postDataJSON().refresh_token).toBe("rotated-refresh");
  await page.waitForURL("**/login");
});

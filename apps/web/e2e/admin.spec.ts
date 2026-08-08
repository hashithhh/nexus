import { expect, test } from "@playwright/test";

import { login, mockApi } from "./mock-api";

test("non-admin users never see the Admin settings section", async ({ page }) => {
  await mockApi(page);
  await login(page);
  await page.goto("/settings");

  await expect(page.getByRole("link", { name: "Admin" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Admin" })).toHaveCount(0);
});

test.describe("admin user", () => {
  test.beforeEach(async ({ page }) => {
    await mockApi(page, { asAdmin: true });
    await login(page);
    await page.goto("/settings");
    await page.getByRole("link", { name: "Admin" }).click();
  });

  test("exports a user's data as a downloaded JSON file", async ({ page }) => {
    await page.getByLabel("Target user id").fill("target-user-1");

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Export data" }).click(),
    ]);

    expect(download.suggestedFilename()).toBe("nexus-export-target-user-1.json");
    await expect(
      page.getByText("1 sessions · 1 memories · 0 documents", { exact: false }),
    ).toBeVisible();
  });

  test("hard-deletes a user after typed confirmation", async ({ page }) => {
    await page.getByLabel("Target user id").fill("target-user-1");
    await page.getByRole("button", { name: "Hard delete user" }).click();

    const confirmButton = page.getByRole("button", { name: "Hard delete user" }).last();
    await expect(confirmButton).toBeDisabled();

    await page.getByLabel("Type DELETE to confirm").fill("DELETE");
    await expect(confirmButton).toBeEnabled();
    await confirmButton.click();

    await expect(page.getByText("User permanently deleted")).toBeVisible();
  });
});

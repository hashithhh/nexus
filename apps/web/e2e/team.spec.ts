import { expect, test } from "@playwright/test";

import { login, mockApi } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await login(page);
  await page.getByRole("link", { name: "Team" }).click();
  await page.waitForURL("**/team");
});

async function createWorkspace(page: import("@playwright/test").Page, name: string) {
  await page.getByRole("button", { name: /New workspace|Create workspace/ }).first().click();
  await page.getByLabel("Name").fill(name);
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByRole("tab", { name: new RegExp(name) })).toBeVisible();
}

test("creates a workspace and shows the owner as a member", async ({ page }) => {
  await expect(page.getByText("No workspaces yet")).toBeVisible();
  await createWorkspace(page, "Research Team");

  await expect(page.getByText("you are owner")).toBeVisible();
  await expect(page.getByText("Test Researcher").first()).toBeVisible();
});

test("switches between two workspaces", async ({ page }) => {
  await createWorkspace(page, "Alpha");
  await createWorkspace(page, "Beta");

  await page.getByRole("tab", { name: /Alpha/ }).click();
  await expect(page.getByRole("tab", { name: /Alpha/ })).toHaveAttribute(
    "aria-selected",
    "true",
  );
});

test("invites a member and changes their role", async ({ page }) => {
  await createWorkspace(page, "Ops");

  await page.getByLabel("Invite by email").fill("teammate@company.com");
  await page.getByRole("button", { name: "Invite" }).click();

  await expect(page.getByText("teammate@company.com").first()).toBeVisible();

  // Change the invited member's role via the role dropdown.
  await page.getByRole("button", { name: "member", exact: true }).last().click();
  await page.getByRole("menuitem", { name: "admin" }).click();
  await expect(page.getByRole("button", { name: "admin" }).last()).toBeVisible();
});

test("removes an invited member", async ({ page }) => {
  await createWorkspace(page, "Squad");
  await page.getByLabel("Invite by email").fill("leaver@company.com");
  await page.getByRole("button", { name: "Invite" }).click();
  await expect(page.getByText("leaver@company.com").first()).toBeVisible();

  await page.getByRole("button", { name: /Remove leaver@company.com/ }).click();
  // Wait for the members list to drop the row (toast text carries no email).
  await expect(
    page.getByRole("button", { name: /Remove leaver@company.com/ }),
  ).toBeHidden();
});

test("shows a live presence indicator when connected", async ({ page }) => {
  await createWorkspace(page, "Live");
  // The mocked WebSocket delivers a presence_state frame with one user.
  await expect(page.getByText(/online/)).toBeVisible();
});

test("deletes a workspace", async ({ page }) => {
  await createWorkspace(page, "Doomed");
  await page.getByRole("button", { name: "Delete workspace" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No workspaces yet")).toBeVisible();
});

test("empty shared sections render for a new workspace", async ({ page }) => {
  await createWorkspace(page, "Fresh");
  await expect(page.getByText(/Nothing shared yet/)).toBeVisible();
  await expect(page.getByText(/No shared memories yet/)).toBeVisible();
});

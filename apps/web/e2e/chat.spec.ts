import { expect, test } from "@playwright/test";

import { login, mockApi } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await login(page);
});

async function sendMessage(page: import("@playwright/test").Page, text: string) {
  await page.getByLabel("Message Nexus").fill(text);
  await page.getByRole("button", { name: "Send message" }).click();
}

test("streams a full v2 response — agent, tools, citation, sources", async ({
  page,
}) => {
  await sendMessage(page, "How does multi-agent memory work?");
  await page.waitForURL(/\/chat\/.+/);

  // Streamed markdown committed to the session.
  await expect(
    page.getByText("with a shared substrate", { exact: false }),
  ).toBeVisible();
  // Agent routing metadata.
  await expect(page.getByText("ResearchAgent").first()).toBeVisible();
  // Tool execution card.
  await expect(page.getByText("vector_search")).toBeVisible();
  // Inline citation chip and source card.
  await expect(page.getByRole("button", { name: /^Citation 1/ })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /memory-survey\.pdf/ }).first(),
  ).toBeVisible();

  // Citation click opens the chunk inspector with the matched chunk.
  await page.getByRole("button", { name: /^Citation 1/ }).click();
  await expect(page.getByText("matched")).toBeVisible();
});

test("persists, resumes, and deletes a conversation", async ({ page }) => {
  await sendMessage(page, "Remember this conversation");
  await page.waitForURL(/\/chat\/.+/);
  await expect(page.getByText("Multi-agent memory works best", { exact: false })).toBeVisible();

  // Resume from the sidebar after navigating away.
  await page.getByRole("link", { name: "Memory", exact: true }).click();
  await page.waitForURL("**/memory");
  await page
    .getByRole("link", { name: "Remember this conversation" })
    .click();
  await expect(
    page.getByText("Multi-agent memory works best", { exact: false }),
  ).toBeVisible();

  // Delete it and confirm it leaves the sidebar.
  await page
    .getByRole("button", { name: "Options for Remember this conversation" })
    .click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "Remember this conversation" }),
  ).toHaveCount(0);
});

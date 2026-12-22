import { expect, test } from "@playwright/test";

import { login, mockApi } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await login(page);
});

test("uploads and deletes a document in the knowledge library", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Knowledge" }).click();
  await page.waitForURL("**/knowledge");

  await page.getByLabel("Upload documents").setInputFiles({
    name: "memory-survey.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 fake"),
  });

  // Library entry appears (local registry fallback).
  await expect(
    page.getByRole("button", { name: "memory-survey.pdf", exact: true }),
  ).toBeVisible();

  // Preview opens the chunk inspector.
  await page
    .getByRole("button", { name: "memory-survey.pdf", exact: true })
    .click();
  await expect(
    page.getByText("Agents share one memory substrate"),
  ).toBeVisible();
  await page.keyboard.press("Escape");

  // Delete with confirmation.
  await page.getByRole("button", { name: "Delete memory-survey.pdf" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "memory-survey.pdf", exact: true }),
  ).toHaveCount(0);
});

test("shows the simplified navigation", async ({ page }) => {
  for (const name of [
    "Chat",
    "Knowledge",
    "Activity",
    "Settings",
  ]) {
    await expect(page.getByRole("link", { name, exact: true })).toBeVisible();
  }
});

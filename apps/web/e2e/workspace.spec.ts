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

  await page
    .getByLabel("Upload documents")
    .setInputFiles({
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
  await expect(page.getByText("Agents share one memory substrate")).toBeVisible();
  await page.keyboard.press("Escape");

  // Delete with confirmation.
  await page
    .getByRole("button", { name: "Delete memory-survey.pdf" })
    .click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "memory-survey.pdf", exact: true }),
  ).toHaveCount(0);
});

test("renders memories and deletes one", async ({ page }) => {
  await page.getByRole("link", { name: "Memory", exact: true }).click();
  await page.waitForURL("**/memory");

  await expect(
    page.getByText("The user is researching multi-agent memory systems."),
  ).toBeVisible();
  await expect(page.getByText("Prefers concise answers", { exact: false })).toBeVisible();

  const card = page
    .getByText("Prefers concise answers", { exact: false })
    .locator("..")
    .locator("..");
  await card.getByRole("button", { name: "Delete memory" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("Memory deleted")).toBeVisible();
});

test("agent graph shows the fleet and records runs after a chat", async ({
  page,
}) => {
  // Produce one real (mocked) run first.
  await page.getByLabel("Message Nexus").fill("Route me");
  await page.getByRole("button", { name: "Send message" }).click();
  await page.waitForURL(/\/chat\/.+/);
  await expect(page.getByText("ResearchAgent").first()).toBeVisible();

  await page.getByRole("link", { name: "Agents" }).click();
  await page.waitForURL("**/agents");

  await expect(page.getByText("RouterAgent")).toBeVisible();
  await expect(page.getByText("CodingAgent")).toBeVisible();
  await expect(page.getByText("WritingAgent")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: /Execution history/ }),
  ).toBeVisible();
  // The run row (a button whose accessible name is "<status> <query>").
  await expect(
    page.getByRole("button", { name: /^completed Route me/ }),
  ).toBeVisible();
});

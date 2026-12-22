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

test("explains a failed upload and sends it again as a new job", async ({
  page,
}) => {
  const keys: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/jobs/ingest") && request.method() === "POST") {
      keys.push(request.headers()["idempotency-key"]);
    }
  });
  await page.route("**/api/v1/jobs/j-*", (route) =>
    keys.length === 1
      ? route.fulfill({
          json: {
            id: "j-4",
            kind: "ingest",
            state: "dead",
            attempts: 4,
            document_id: null,
            error_code: "TimeoutError",
            created_at: new Date().toISOString(),
          },
        })
      : route.fallback(),
  );
  await page.goto("/knowledge");
  await page.getByLabel("Upload documents").setInputFiles({
    name: "memory-survey.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 fake"),
  });
  await expect(
    page.getByText("Nexus couldn't process this file. Try again."),
  ).toBeVisible();

  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page.getByText("memory-survey.pdf is ready")).toBeVisible();
  expect(new Set(keys).size).toBe(2);
});

test("uploads directly when the server has no job queue", async ({ page }) => {
  await page.route("**/api/v1/jobs/ingest", (route) =>
    route.fulfill({
      status: 422,
      json: { error: { code: "queue_unavailable", message: "No queue" } },
    }),
  );
  await page.goto("/knowledge");
  const direct = page.waitForRequest("**/api/v1/documents/upload");
  await page.getByLabel("Upload documents").setInputFiles({
    name: "memory-survey.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 fake"),
  });
  await direct;
  await expect(page.getByText("memory-survey.pdf is ready")).toBeVisible();
});

import { expect, test } from "@playwright/test";
import { login, mockApi } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await login(page);
});

test("inspect usage, retry, cancel and submit an upload", async ({ page }) => {
  await page.getByRole("link", { name: "Activity" }).click();
  await expect(page.getByText("11 completed · 1 failed")).toBeVisible();
  await page.getByRole("button", { name: "Failed", exact: true }).click();
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page.getByText("No jobs match this filter.")).toBeVisible();
  await page.getByRole("button", { name: "Active", exact: true }).click();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByText("No jobs match this filter.")).toBeVisible();
  await page.getByLabel("Background document").setInputFiles({
    name: "sample.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Nexus document"),
  });
  await expect(page.getByText("Queued", { exact: true })).toBeVisible();
});

test("mobile activity fits the viewport", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/activity");
  await expect(page.getByText("Needs attention")).toBeVisible();
  await page.getByRole("button", { name: "View history" }).first().click();
  await expect(page.getByText(/Replacement worker/)).toBeVisible();
  await expect(page.getByText("5.00 s", { exact: true })).toBeVisible();
  await expect(page.getByText("TimeoutError")).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(375);
});

test("resume after a complete delta without another generation", async ({
  page,
}) => {
  let calls = 0;
  await page.route("**/api/v1/agents/query/stream", async (route) => {
    calls++;
    await route.fulfill({
      contentType: "text/event-stream",
      body: 'event: delta\ndata: {"message_id":"m-1","payload":{"text":"First part "}}\n\n',
    });
  });
  await page.route("**/api/v1/agents/query/stream/m-1?after=1", (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: 'event: delta\ndata: {"message_id":"m-1","payload":{"text":"resumed safely"}}\n\nevent: done\ndata: {}\n\n',
    }),
  );
  await page.getByLabel("Message Nexus").fill("Test resume");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(
    page.getByText("First part resumed safely", { exact: true }).first(),
  ).toBeVisible();
  expect(calls).toBe(1);
});

test("returning from chat refreshes recent jobs immediately", async ({
  page,
}) => {
  const activity = page.getByRole("link", { name: "Activity", exact: true });
  await activity.click();
  await expect(page.getByText("Needs attention")).toBeVisible();
  await page.getByRole("link", { name: "Chat", exact: true }).click();
  await page.getByLabel("Message Nexus").waitFor();
  await page.route("**/api/v1/jobs", (route) => route.fulfill({ json: [] }));
  await activity.click();
  await expect(page.getByText(/Queue a file or ask a question/)).toBeVisible();
});

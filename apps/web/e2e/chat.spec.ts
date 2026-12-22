import { expect, test } from "@playwright/test";

import { login, mockApi } from "./mock-api";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
  await login(page);
});

async function sendMessage(
  page: import("@playwright/test").Page,
  text: string,
) {
  await page.getByLabel("Message Nexus").fill(text);
  await page.getByRole("button", { name: "Send message" }).click();
}

test("streams a full response with its search step, citation and source", async ({
  page,
}) => {
  await sendMessage(page, "How does multi-agent memory work?");
  await page.waitForURL(/\/chat\/.+/);

  // Streamed markdown committed to the session.
  await expect(
    page.getByText("with a shared substrate", { exact: false }),
  ).toBeVisible();
  // The search step.
  await expect(page.getByText("Document search")).toBeVisible();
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
  await expect(
    page.getByText("Agents share one memory with", { exact: false }),
  ).toBeVisible();

  // Resume from the sidebar after navigating away.
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.waitForURL("**/settings");
  await page.getByRole("link", { name: "Remember this conversation" }).click();
  await expect(
    page.getByText("Agents share one memory with", { exact: false }),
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

test("marks each sentence supported, contradicted or not confirmed", async ({
  page,
}) => {
  await sendMessage(page, "How does multi-agent memory work?");
  await page.waitForURL(/\/chat\/.+/);

  // The worst verdict is visible without opening anything.
  const toggle = page.getByRole("button", {
    name: "1 possible conflict",
    exact: true,
  });
  await expect(toggle).toBeVisible();
  await toggle.click();

  const claims = page.locator("mark");
  await expect(claims).toHaveCount(3);
  await expect(claims.nth(0)).toHaveClass(/decoration-success/);
  await expect(claims.nth(1)).toHaveClass(/decoration-destructive/);
  await expect(claims.nth(2)).toHaveClass(/decoration-warning/);

  // Hovering quotes the deciding source text and its page.
  await claims.first().hover();
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toContainText("Supported");
  await expect(tooltip).toContainText("memory-survey.pdf, p. 3");
  await expect(tooltip).toContainText("Agents share one memory substrate");

  // Toggling back restores the formatted answer.
  await toggle.click();
  await expect(page.getByRole("button", { name: /^Citation 1/ })).toBeVisible();

  await page.getByRole("button", { name: /Check this answer/ }).click();
  await expect(
    page.getByText("Possible conflict with memory-survey.pdf, p. 3"),
  ).toBeVisible();
  await expect(page.getByText(/^Not confirmed\. Check the sources/)).toBeVisible();
});

test("starts from the sample documents when the library is empty", async ({
  page,
}) => {
  await mockApi(page, { emptyLibrary: true });
  await page.reload();
  const uploads: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/documents/upload")) {
      uploads.push(request.postData() ?? "");
    }
  });
  await page.getByRole("button", { name: "Try the samples" }).click();
  await page.waitForURL(/\/chat\/.+/);
  await expect(page.getByText(/do the documents agree/).first()).toBeVisible();
  expect(uploads).toHaveLength(2);
});

test("legacy compatibility: reports a truncated flat stream and accepts the next turn", async ({
  page,
}) => {
  await page.route(
    "**/agents/query/stream",
    (route) =>
      route.fulfill({
        contentType: "text/event-stream",
        body: 'event:delta\r\ndata:{"text":"partial"}\r\n\r\n',
      }),
    { times: 1 },
  );
  await sendMessage(page, "First question");
  await expect(page.getByText(/response ended early/i)).toBeVisible();
  await sendMessage(page, "Try again");
  await expect(page.getByText(/with a shared substrate/)).toBeVisible();
});

test("recovers when saving the answer fails", async ({ page }) => {
  let saves = 0;
  await page.route("**/sessions/*/messages", (route) => {
    if (++saves !== 2) return route.fallback();
    return route.fulfill({
      status: 503,
      json: { error: { message: "Unavailable" } },
    });
  });
  await sendMessage(page, "Temporary failure");
  await expect(page.getByText("Couldn't save the response")).toBeVisible();
  await page.waitForURL(/\/chat\/.+/);
  await expect(page.getByText("Temporary failure").last()).toBeVisible();
  await sendMessage(page, "Next question");
  await expect(page.getByText(/with a shared substrate/)).toBeVisible();
});

test("keeps the composer and navigation usable on phones", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByLabel("Message Nexus")).toBeInViewport();
  await expect(
    page.getByRole("button", { name: "Compare sources" }),
  ).toBeInViewport();
  await page.getByRole("button", { name: "Open navigation" }).click();
  await expect(
    page.getByRole("link", { name: "Knowledge", exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await sendMessage(page, "Mobile question");
  await expect(page.getByText(/with a shared substrate/)).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});

test("waits for completion before loading evidence", async ({ page }) => {
  let polls = 0;
  let reads = 0;
  await page.route("**/attribution/*/status", (route) =>
    route.fulfill({ json: { status: ++polls === 1 ? "pending" : "completed" } }),
  );
  await page.route("**/attribution/*", (route) => {
    reads++;
    return route.fallback();
  });
  await sendMessage(page, "Delayed evidence");
  await expect(page.getByText("Measuring evidence…")).toBeVisible();
  expect(reads).toBe(0);
  await expect(page.getByRole("button", { name: /Check this answer/ })).toBeVisible();
  expect(reads).toBe(1);
});

test("stops after ten minutes and allows a manual status check", async ({ page }) => {
  await page.clock.install();
  let status = "running";
  await page.route("**/attribution/*/status", (route) =>
    route.fulfill({ json: { status } }),
  );
  await sendMessage(page, "Slow measurement");
  await expect(page.getByText("Measuring evidence…")).toBeVisible();
  await page.clock.fastForward(601_000);
  const retry = page.getByRole("button", { name: "Check again" });
  await expect(retry).toBeVisible();
  status = "failed";
  await retry.click();
  await expect(page.getByText("Measurement failed")).toBeVisible();
});

test("a new question comes into view after scrolling up", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 480 });
  const answers = page.getByText("with a shared substrate", { exact: false });
  await sendMessage(page, "First question");
  await page.waitForURL(/\/chat\/.+/);
  await expect(answers.last()).toBeVisible();
  await sendMessage(page, "Second question");
  await expect(page.getByText("Second question")).toBeInViewport();
  await expect(page.getByRole("button", { name: "Send message" })).toBeVisible();

  await page.getByText("Second question").hover();
  await page.mouse.wheel(0, -5000);
  await expect(page.getByRole("button", { name: "Latest" })).toBeVisible();

  await sendMessage(page, "Third question");
  await expect(page.getByText("Third question")).toBeInViewport();
  await expect(answers.last()).toBeInViewport();
});

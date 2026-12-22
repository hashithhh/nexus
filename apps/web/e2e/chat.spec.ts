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
  await expect(page.getByText("hybrid_retrieval")).toBeVisible();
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
    page.getByText("Multi-agent memory works best", { exact: false }),
  ).toBeVisible();

  // Resume from the sidebar after navigating away.
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.waitForURL("**/settings");
  await page.getByRole("link", { name: "Remember this conversation" }).click();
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

test("shows measured groundedness inline and names the causing source", async ({
  page,
}) => {
  await sendMessage(page, "How does multi-agent memory work?");
  await page.waitForURL(/\/chat\/.+/);

  // Attribution lands off the request path, so the control appears once the
  // measurement arrives. It reports the unsupported count without being
  // opened — an unread warning is not a warning.
  // Exact match: the attribution panel's disclosure ("Why this answer ·
  // 1 unsupported") also contains this phrase.
  const toggle = page.getByRole("button", {
    name: "1 unsupported",
    exact: true,
  });
  await expect(toggle).toBeVisible();

  await toggle.click();

  // Each measured claim is its own <mark>: one grounded, one unsupported.
  const claims = page.locator("mark");
  await expect(claims).toHaveCount(2);

  // Grounded claim: hovering names the chunk that caused it and states the
  // counterfactual (support 0.82 → 0.21 without it). Assertions are scoped to
  // the tooltip — "memory-survey.pdf" also appears in the source cards below.
  await claims.first().hover();
  await expect(page.getByRole("tooltip")).toContainText("Grounded");
  await expect(page.getByRole("tooltip")).toContainText("memory-survey.pdf");
  await expect(page.getByRole("tooltip")).toContainText("0.21");

  // The unsupported claim is visually distinct from the grounded one without
  // any interaction — that distinction is the point of the view. (Its tooltip
  // copy is asserted in the unit-level check; driving a second Radix tooltip
  // here only tests Radix's dismiss timing.)
  await expect(claims.nth(1)).toHaveClass(/decoration-destructive/);
  await expect(claims.first()).not.toHaveClass(/decoration-destructive/);

  // Toggling back restores the formatted answer.
  await toggle.click();
  await expect(page.getByRole("button", { name: /^Citation 1/ })).toBeVisible();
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
  await expect(page.getByRole("button", { name: /Why this answer/ })).toBeVisible();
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

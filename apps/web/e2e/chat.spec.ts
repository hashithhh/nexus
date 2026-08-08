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
  const toggle = page.getByRole("button", { name: "1 unsupported", exact: true });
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

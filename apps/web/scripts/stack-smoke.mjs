// Intended only for a disposable Compose deployment. Creates a synthetic
// account, a document and a workspace. No network model credentials needed.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { chromium, expect } from "@playwright/test";

const url = new URL(process.env.SMOKE_ORIGIN || "http://127.0.0.1:13004");
if (!["127.0.0.1", "localhost"].includes(url.hostname))
  throw new Error("Loopback only");
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL });
try {
  const page = await browser.newPage({
    baseURL: url.origin,
    viewport: { width: 1380, height: 880 },
  });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/*", (route) => {
    const target = new URL(route.request().url());
    return ["127.0.0.1", "localhost"].includes(target.hostname)
      ? route.continue()
      : route.abort();
  });
  const password = randomUUID() + "Z!9";
  await page.goto("/register");
  await page.getByLabel("Full name").fill("Researcher");
  await page
    .getByLabel("Email")
    .fill("review-" + randomUUID() + "@example.com");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL("**/chat");
  await page.getByRole("link", { name: "Activity", exact: true }).click();
  await page.getByLabel("Background document").setInputFiles({
    name: "transport-study.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      "An electric automobile runs on a battery. Regenerative braking recovers kinetic energy.",
    ),
  });
  await expect(page.getByText("Completed", { exact: true })).toBeVisible({
    timeout: 30000,
  });
  await page.getByRole("button", { name: "View history" }).click();
  const timeline = page.getByRole("list", { name: "Job history" });
  for (const label of ["Added to queue", "Worker started", "Result saved"]) {
    await expect(timeline.getByText(label)).toBeVisible();
  }
  await page.getByRole("link", { name: "Open library" }).click();
  await expect(page.getByText("transport-study.txt").first()).toBeVisible();
  if (process.env.SMOKE_GENERATE === "1") {
    await page.goto("/chat");
    await page
      .getByLabel("Message Nexus")
      .fill(
        "According to my document, what kind of braking recovers kinetic energy? Use one sentence.",
      );
    await page.getByRole("button", { name: "Send message" }).click();
    await expect(page.getByText(/regenerative braking/i).first()).toBeVisible({
      timeout: 90000,
    });
    await expect(
      page.getByRole("button", { name: /Check this answer/i }).first(),
    ).toBeVisible({ timeout: 30000 });
    await page.getByRole("link", { name: "Activity", exact: true }).click();
    await expect(page.getByText("Evidence analysis").first()).toBeVisible();
    if (process.env.ACTIVITY_SCREENSHOT) {
      await page.screenshot({ path: process.env.ACTIVITY_SCREENSHOT });
    }
  }
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.waitForURL("**/settings");
  await expect(page.getByRole("link", { name: "Workspaces", exact: true })).toHaveCount(0);
  assert.deepEqual(errors, []);
  console.log(
    "Registration, leased upload, job history, library visibility and settings passed.",
  );
} finally {
  await browser.close();
}

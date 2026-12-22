// Records an isolated test account in the local review stack. The password
// and authentication state stay in memory, outside the video.
import { chromium, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
const baseURL = "http://127.0.0.1:13004";
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL });
try {
  const login = await browser.newPage({ baseURL });
  await login.goto("/register");
  const password = randomUUID() + "A9!";
  await login.getByLabel("Full name").fill("Demo Researcher");
  await login
    .getByLabel("Email")
    .fill("demo-" + randomUUID().slice(0, 8) + "@example.com");
  await login.getByLabel("Password", { exact: true }).fill(password);
  await login.getByLabel("Confirm password").fill(password);
  await login.getByRole("button", { name: "Create account" }).click();
  await login.waitForURL("**/chat");
  const storageState = await login.context().storageState();
  await login.close();
  const viewport = { width: 1440, height: 900 };
  const context = await browser.newContext({
    baseURL,
    storageState,
    viewport,
    recordVideo: { dir: process.env.TMPDIR || "/tmp", size: viewport },
  });
  const page = await context.newPage();
  const video = page.video();
  const pause = (ms) => page.waitForTimeout(ms);
  const nav = (name) => page.getByRole("link", { name, exact: true }).click();
  await page.goto("/chat");
  await page.getByLabel("Message Nexus").waitFor();
  await pause(1600);
  if (process.env.WORKSPACE_SCREENSHOT) {
    await page.screenshot({ path: process.env.WORKSPACE_SCREENSHOT });
  }
  if (process.env.MOBILE_SCREENSHOT) {
    const mobile = await context.newPage();
    await mobile.setViewportSize({ width: 375, height: 812 });
    await mobile.goto("/chat");
    await mobile.getByLabel("Message Nexus").waitFor();
    await mobile.waitForTimeout(1200);
    await mobile.screenshot({ path: process.env.MOBILE_SCREENSHOT });
    await mobile.close();
    await mobile.video()?.delete();
  }
  await nav("Activity");
  await pause(1000);
  const picker = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Queue upload" }).click();
  await (
    await picker
  ).setFiles(
    fileURLToPath(new URL("../../../docs/demo/Zephyr.txt", import.meta.url)),
  );
  await expect(page.getByText("Completed", { exact: true })).toBeVisible({
    timeout: 20000,
  });
  await pause(1300);
  await nav("Open library");
  await expect(page.getByText("Zephyr.txt").first()).toBeVisible();
  await pause(1600);
  await nav("Chat");
  await page
    .getByLabel("Message Nexus")
    .pressSequentially(
      "What efficiency did the south field trial measure in my Zephyr document?",
      { delay: 45 },
    );
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.getByText(/24( percent|%)/i).first()).toBeVisible({
    timeout: 90000,
  });
  const explain = page.getByRole("button", { name: /Check this answer/ }).first();
  await explain.waitFor({ timeout: 30000 });
  await pause(1200);
  await explain.click();
  await pause(1800);
  await expect(explain).toHaveAttribute("aria-expanded", "true");
  await pause(2400);
  await nav("Activity");
  await expect(page.getByText("Evidence analysis")).toBeVisible();
  await page.getByRole("button", { name: "View history" }).first().click();
  await expect(page.getByText("Result saved")).toBeVisible({ timeout: 30000 });
  if (process.env.HISTORY_SCREENSHOT) {
    await page.screenshot({ path: process.env.HISTORY_SCREENSHOT });
  }
  await pause(2800);
  await context.close();
  await video.saveAs(resolve(process.argv[2] || "Nexus-demo.webm"));
  await video.delete();
} finally {
  await browser.close();
}

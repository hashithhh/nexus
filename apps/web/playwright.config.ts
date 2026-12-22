import { defineConfig } from "@playwright/test";

/**
 * E2E suite — runs against `next dev` on a dedicated port with every
 * backend call mocked via route interception (see e2e/mock-api.ts), so
 * no FastAPI/Postgres is required.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: "http://localhost:3100",
    trace: "retain-on-failure",
    colorScheme: "dark",
  },
  webServer: {
    command: process.env.CI
      ? "npm run start -- -p 3100"
      : "npm run dev -- -p 3100",
    url: "http://localhost:3100/login",
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});

import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a running stack (web on :3000 proxying to the API on :8000).
 *   docker compose up -d postgres redis && (backend) uvicorn + celery worker, then:
 *   npm run build && npm start   # or npm run dev
 *   npm run test:e2e
 * Uses the system Google Chrome (channel "chrome"); set PW_CHANNEL="" to use Playwright's bundled Chromium.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chrome", use: { ...devices["Desktop Chrome"], channel: process.env.PW_CHANNEL ?? "chrome" } }],
});

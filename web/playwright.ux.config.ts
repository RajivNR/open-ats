import { defineConfig } from "@playwright/test";

// Fixture-backed browser checks: no database, worker, external email or calendars.
export default defineConfig({
  testDir: "./ux-tests", workers: 1, timeout: 30_000,
  use: { baseURL: "http://127.0.0.1:15184", viewport: { width: 1440, height: 1000 },
    channel: process.env.E2E_BROWSER_CHANNEL ?? "chromium", screenshot: "only-on-failure" },
  webServer: { command: "npm run dev -- --host 127.0.0.1 --port 15184 --strictPort", url: "http://127.0.0.1:15184", reuseExistingServer: false,
    env: { ATS_DEV_FROZEN: "1" } },
});

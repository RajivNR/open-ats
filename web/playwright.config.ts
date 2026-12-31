import { defineConfig } from "@playwright/test";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";
import { dirname, resolve } from "node:path";
import { e2eSettings } from "./e2e/settings.mjs";

const web = dirname(fileURLToPath(import.meta.url));
const root = resolve(web, "..");
const settings = e2eSettings();
const python = process.env.E2E_PYTHON
  ?? resolve(root, ".venv", process.platform === "win32" ? "Scripts" : "bin", process.platform === "win32" ? "python.exe" : "python");
const npm = process.platform === "win32" ? "npm.cmd" : "npm";

/**
 * Browser tests start their own API and Vite servers on dedicated ports, so a
 * development server already running on 8000 or 5173 is neither reused nor in
 * the way. The database is created, migrated and seeded by
 * e2e/setup-database.mjs before either server starts.
 *
 * E2E_API_PORT and E2E_WEB_PORT move the servers. E2E_DATABASE_URL points at an
 * existing empty database, as CI does, instead of a local throwaway cluster.
 * E2E_BROWSER_CHANNEL picks an installed browser; unset, Playwright's bundled
 * Chromium is used.
 * E2E_PRODUCTION=1 serves the built web/dist through the real API instead of Vite.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: settings.webUrl,
    ...(process.env.E2E_BROWSER_CHANNEL ? { channel: process.env.E2E_BROWSER_CHANNEL } : {}),
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  globalTeardown: "./e2e/global-teardown.ts",
  webServer: [
    {
      command: `"${python}" -m ats`,
      cwd: root,
      url: `${settings.apiUrl}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        DATABASE_URL: settings.databaseUrl,
        // Explicit, because CI sets DEBUG=pw:webserver for Playwright's own logging
        // and the application reads DEBUG as a boolean setting.
        DEBUG: "false",
        HOST: "127.0.0.1",
        PORT: String(settings.apiPort),
        RESUME_PARSER: "heuristic",
        // A Fernet key for this run: 32 random bytes, URL-safe base64.
        TWO_FACTOR_SECRET_KEYS: randomBytes(32).toString("base64url") + "=",
        STORAGE_ROOT: resolve(root, ".runtime", "e2e-storage"),
        // The address emailed links are built on, as on a real installation;
        // without one, nothing with a link in it is written (see mail_problem).
        PUBLIC_BASE_URL: settings.webUrl,
        // No background work: reminders and automation would change what a
        // test expects to find in the middle of it.
        RUN_WORKER: "false",
      },
    },
    ...(settings.production ? [] : [{
      command: `${npm} run dev -- --host 127.0.0.1 --port ${settings.webPort} --strictPort`,
      cwd: web,
      url: settings.webUrl,
      reuseExistingServer: false,
      timeout: 60_000,
      // No watcher or hot reload: see vite.config.ts.
      env: { ATS_API_URL: settings.apiUrl, ATS_DEV_FROZEN: "1" },
    }]),
  ],
});

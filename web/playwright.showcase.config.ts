import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

// Opt-in documentation capture, never included in the ordinary browser suite.
export default defineConfig({
  ...base,
  testDir: "./showcase",
  timeout: 90_000,
  retries: 0,
  reporter: "list",
  use: { ...base.use, viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 },
});

import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { e2eSettings } from "../e2e/settings.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const settings = e2eSettings();

test.beforeAll(() => {
  const name = new URL(settings.databaseUrl).pathname.slice(1);
  if (name !== "ats_e2e" && !name.startsWith("ats_test_browser_")) {
    throw new Error("Showcase screenshots require a disposable browser-test database");
  }
  const python = process.env.E2E_PYTHON ?? resolve(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  execFileSync(python, ["db/seed_demo_people.py", "--count", "60"], {
    cwd: root, env: { ...process.env, DATABASE_URL: settings.databaseUrl, DEBUG: "false" }, stdio: "inherit",
  });
});

test("capture the running app with synthetic demo data", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await page.getByLabel("Work email").fill("dev@example.test");
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Password", { exact: true }).fill("development-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Welcome/ })).toBeVisible();
  await page.getByRole("button", { name: "Hide this list", exact: true }).click();
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: resolve(root, "docs/assets/readme/workspace.png") });

  await page.goto("/jobs");
  await page.getByRole("link", { name: /^Backend Engineer/ }).first().click();
  await expect(page.locator(".board")).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: resolve(root, "docs/assets/readme/pipeline.png") });

  await page.goto("/candidates");
  await expect(page.getByRole("textbox", { name: "Search candidates" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: resolve(root, "docs/assets/readme/candidates.png") });
});

import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { e2eSettings } from "./settings.mjs";

test.beforeAll(() => {
  const folder = dirname(fileURLToPath(import.meta.url));
  const root = resolve(folder, "../..");
  const python = process.env.E2E_PYTHON ?? resolve(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  execFileSync(python, [resolve(folder, "seed-handoff-fixtures.py")], {
    cwd: root, env: { ...process.env, DATABASE_URL: e2eSettings().databaseUrl }, stdio: "inherit",
  });
});

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Work email").fill("dev@example.test");
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Password", { exact: true }).fill("development-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
});

test("waiting candidates drill down to profiles and retain the selected report on return and reload", async ({ page }) => {
  await page.getByRole("link", { name: /^Waiting over \d+ days$/ }).click();
  await expect(page.getByRole("heading", { name: "Candidates waiting", exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Report", exact: true })).toHaveValue("waiting");
  const row = page.locator(".report-table tbody tr").first();
  const person = row.locator('a[href^="/candidates/"]');
  const name = await person.innerText();
  const job = await row.locator('a[href^="/jobs/"]').getAttribute("href");
  await person.click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
  await page.locator('a[href="/reports?view=detailed&report=waiting"]').click();
  await expect(page.getByRole("heading", { name: "Candidates waiting", exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "Requisition", exact: true }).selectOption(job!.split("/").pop()!);
  await expect(page).toHaveURL(/job=/);
  const address = page.url();
  await page.reload();
  await expect(page.getByRole("combobox", { name: "Report", exact: true })).toHaveValue("waiting");
  await expect(page.getByRole("combobox", { name: "Requisition", exact: true })).toHaveValue(job!.split("/").pop()!);
  await expect(page).toHaveURL(address);
  await expect(page.locator(".report-table tbody tr").first()).toBeVisible();
  if (process.env.E2E_AUDIT_SCREENSHOT) await page.screenshot({ path: process.env.E2E_AUDIT_SCREENSHOT, fullPage: false });
});

test("new-candidate review keeps the cutoff after loading another page of profiles", async ({ page }) => {
  await page.getByRole("link", { name: "New applications", exact: true }).click();
  const since = new URL(page.url()).searchParams.get("since");
  expect(since).toBeTruthy();
  const candidates = page.locator('ul[aria-label="Candidate results"] a[href^="/candidates/"]');
  await expect(candidates).toHaveCount(25);
  await candidates.last().click();
  const review = page.getByRole("navigation", { name: "Move between candidates" });
  await expect(review).toBeVisible();
  const profile = page.url();
  const request = page.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname === "/api/candidates/search" && url.searchParams.get("offset") === "25";
  });
  await review.getByRole("button", { name: "Next", exact: true }).click();
  expect(new URL((await request).url()).searchParams.get("new_since")).toBe(since);
  await expect(page).not.toHaveURL(profile);
  const back = await page.getByRole("link", { name: "All candidates", exact: true }).getAttribute("href");
  expect(new URL(back!, "http://ats.test").searchParams.get("since")).toBe(since);
});

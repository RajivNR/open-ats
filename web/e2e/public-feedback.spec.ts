import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { e2eSettings } from "./settings.mjs";

const folder = dirname(fileURLToPath(import.meta.url));
const root = resolve(folder, "../..");
function mail(...args: string[]) {
  const python = process.env.E2E_PYTHON ?? resolve(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  return execFileSync(python, [resolve(folder, "mail-fixtures.py"), ...args], {
    cwd: root, encoding: "utf8", timeout: 20_000,
    // Playwright uses DEBUG=pw:webserver in CI; Python's DEBUG is a boolean.
    env: { ...process.env, DEBUG: "false", DATABASE_URL: e2eSettings().databaseUrl, PUBLIC_BASE_URL: e2eSettings().webUrl },
  }).trim();
}
async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Work email").fill("dev@example.test");
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Password", { exact: true }).fill("development-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}
async function apply(page: Page, email: string) {
  const careers = await (await page.request.get("/api/careers/dev/jobs")).json();
  const job = careers.jobs.find((row: { title: string }) => row.title === "Backend Engineer");
  const response = await page.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Browser", last_name: "Feedback", email, consent_to_processing: true },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  await page.goto(`/candidates?q=${encodeURIComponent(email)}`);
  await page.getByRole("link", { name: "Browser Feedback", exact: true }).click();
  await page.getByRole("button", { name: "Applications & offers", exact: true }).click();
}

test("a referee answers the requested questions and the hiring team reads the saved reference", async ({ page, browser }) => {
  await signIn(page);
  await apply(page, "browser.references@example.test");
  const profile = page.url();
  const panel = page.getByRole("region", { name: "References", exact: true });
  await panel.getByRole("button", { name: "Ask for references", exact: true }).click();
  const ask = panel.getByRole("form", { name: "Ask for references" });
  await ask.getByLabel("How many references").selectOption("1");
  await ask.getByLabel("Email the candidate to name their referees in their portal").uncheck();
  await ask.getByRole("button", { name: "Add a referee you already have" }).click();
  await ask.getByLabel("Name", { exact: true }).fill("Browser Referee");
  await ask.getByLabel("Email", { exact: true }).fill("browser.referee@example.test");
  await ask.getByRole("button", { name: "Ask for references", exact: true }).click();
  await expect(panel).toContainText("Browser Referee");
  const context = await browser.newContext();
  const referee = await context.newPage();
  const link = new URL(mail("browser.referee@example.test", "reference_request"));
  await referee.goto(link.pathname);
  const answer = referee.getByRole("form", { name: "Your reference" });
  await expect(answer).toBeVisible();
  for (const field of await answer.locator("textarea").all()) await field.fill("Clear communication and reliable delivery.");
  for (const group of await answer.locator("fieldset").all()) await group.getByRole("radio").first().check();
  await answer.getByRole("checkbox").check();
  await answer.getByRole("button", { name: "Send my reference" }).click();
  await expect(referee.getByRole("heading", { name: "Thank you", exact: true })).toBeVisible();
  await referee.reload();
  await expect(referee.getByRole("form", { name: "Your reference" })).toHaveCount(0);
  await context.close();
  await page.goto(profile);
  await page.getByRole("button", { name: "Applications & offers", exact: true }).click();
  await panel.getByText("Read the reference", { exact: true }).click();
  await expect(panel).toContainText("Clear communication and reliable delivery.");
});

test("a candidate submits a survey once and sees the completed state on reload", async ({ page, browser }) => {
  await signIn(page);
  await page.goto("/settings/experience-survey");
  await page.getByLabel("Send the survey", { exact: true }).check();
  await page.getByLabel("Candidates not taken forward", { exact: true }).check();
  await page.getByLabel("Only if they had an interview", { exact: true }).uncheck();
  await page.getByLabel("Days to wait after the decision").fill("0");
  await page.getByRole("button", { name: "Save survey setting" }).click();
  await expect(page.getByRole("status")).toBeVisible();
  await apply(page, "browser.survey@example.test");
  await page.locator(".application-card").getByRole("button", { name: "Reject", exact: true }).click();
  const reject = page.getByRole("dialog");
  await reject.getByPlaceholder("Filter reasons…").fill("skills_gap");
  await expect(reject.locator(".reasons li strong")).toHaveCount(1);
  await reject.getByRole("button", { name: /^Reject/ }).click();
  await expect(page.locator(".application-card .status-badge").first()).toHaveText("rejected");
  mail("surveys");
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const candidate = await context.newPage();
  await candidate.goto(new URL(mail("browser.survey@example.test", "experience_survey")).pathname);
  const form = candidate.getByRole("form", { name: "Survey", exact: true });
  await form.getByRole("radio", { name: "9", exact: true }).check();
  await form.getByLabel("What is one thing we could do better? (optional)").fill("Send updates sooner.");
  await form.getByRole("button", { name: "Send my answers" }).click();
  await expect(candidate.getByRole("heading", { name: "Thank you", exact: true })).toBeVisible();
  await candidate.reload();
  await expect(candidate.getByRole("form", { name: "Survey", exact: true })).toHaveCount(0);
  expect(await candidate.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await context.close();
});

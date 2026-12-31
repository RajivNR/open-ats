import { expect, test, type Page } from "@playwright/test";

/**
 * Automation end to end: an administrator switches on a rule, a candidate applies
 * on the careers site, and the follow-up the rule creates reaches the person
 * responsible. Runs after the other workflow scenarios and adds a new applicant
 * rather than moving seeded ones.
 */

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("a rule turns a new application into a follow-up for the job's owner", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings/automation");
  const section = page.locator("section").filter({ has: page.getByRole("heading", { name: "Automation" }) });
  await section.getByRole("button", { name: "Create a rule" }).click();

  const form = section.getByRole("form", { name: "New automation rule" });
  await form.getByLabel("Rule name *").fill("Call new applicants");
  await form.getByLabel("When *").selectOption("application_received");
  await form.getByLabel("Then *").selectOption("follow_up_task");
  await form.getByLabel("Assign to *").selectOption("job_owner");
  await form.getByLabel("Follow-up title *").fill("Call {{candidate_name}} about {{job_title}}");
  await form.getByRole("button", { name: "Save rule" }).click();

  const rule = section.locator("details").filter({ hasText: "Call new applicants" });
  await rule.locator("summary").first().click();
  await expect(rule).toContainText("When an application arrives, ask the person who created the job");
  await rule.getByRole("button", { name: "Switch on Call new applicants" }).click();
  await expect(section.getByRole("status")).toHaveText("Call new applicants is on, from now.");

  // A candidate applies through the public careers API, as the careers page does.
  const jobs = await (await page.request.get("/api/careers/dev/jobs")).json();
  const job = jobs.jobs.find((j: { title: string }) => j.title === "Backend Engineer");
  const applied = await page.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Mae", last_name: "Jemison", email: "mae.jemison@example.test", consent_to_processing: true },
  });
  expect(applied.status(), await applied.text()).toBe(200);

  await section.getByRole("button", { name: "Run rules now" }).click();
  await expect(section.getByRole("status")).toContainText(/Ran now: [1-9]\d* done/);

  await page.goto("/");
  const followUps = page.getByRole("region", { name: /Your follow-ups/ });
  await expect(followUps).toContainText("Call Mae Jemison about Backend Engineer");
  await followUps.getByRole("button", { name: /Done.*Call Mae Jemison/ }).click();
  await expect(page.getByText("Call Mae Jemison about Backend Engineer")).toHaveCount(0);
});

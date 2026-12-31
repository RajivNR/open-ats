import { expect, test, type Page } from "@playwright/test";

/**
 * One scenario per workspace role, signed in as the seeded account for it.
 *
 * Each checks what the role is for and what it must not reach. The database
 * enforces access either way; these catch the interface offering a role
 * something it cannot do, or hiding something it needs. They avoid changing
 * shared seed state that the workflow scenarios rely on.
 */

async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

function nav(page: Page) {
  return page.getByRole("navigation", { name: "Primary navigation" });
}

async function openAda(page: Page) {
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("ada@example.test");
  await page.getByRole("link", { name: "Ada Lovelace" }).click();
  await expect(page.getByRole("heading", { name: "Ada Lovelace" })).toBeVisible();
}

async function roleOptions(page: Page, member: string) {
  await page.goto("/settings/team");
  await page.getByRole("button", { name: `Change access for ${member}` }).click();
  return page.getByLabel("Role *").locator("option").allTextContents();
}

test("an owner administers the organization and can grant ownership", async ({ page }) => {
  await signIn(page, "superadmin@example.test");
  await expect(page.locator(".account-copy")).toContainText("Owner");
  for (const link of ["Settings & team", "Privacy", "AI reviews", "Reports"]) {
    await expect(nav(page).getByRole("link", { name: link })).toBeVisible();
  }
  expect(await roleOptions(page, "Riley Recruiter")).toContain("Owner");
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { name: "Privacy" })).toBeVisible();
});

test("an administrator administers the workspace but cannot grant ownership", async ({ page }) => {
  await signIn(page, "dev@example.test");
  await expect(page.locator(".account-copy")).toContainText("Admin");
  await expect(nav(page).getByRole("link", { name: "Privacy" })).toBeVisible();
  const options = await roleOptions(page, "Riley Recruiter");
  expect(options).toContain("Admin");
  expect(options).not.toContain("Owner");
});

test("a recruiter works assigned pipelines without administration", async ({ page }) => {
  await signIn(page, "recruiter@example.test");
  await expect(page.getByRole("link", { name: "Create a job" }).first()).toBeVisible();
  await expect(nav(page).getByRole("link", { name: "AI reviews" })).toBeVisible();
  await expect(nav(page).getByRole("link", { name: "Settings & team" })).toHaveCount(0);
  await expect(nav(page).getByRole("link", { name: "Privacy" })).toHaveCount(0);

  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings are for administrators" })).toBeVisible();
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { name: "Privacy requests are handled by administrators" })).toBeVisible();

  await page.goto("/jobs");
  await page.getByRole("link", { name: /Backend Engineer/ }).first().click();
  await expect(page.locator(".card").filter({ hasText: "Ada Lovelace" })).toBeVisible();

  // Assigned to the job, so able to act on its AI output.
  await page.goto("/ai-reviews");
  await expect(page.getByRole("button", { name: "Review output for Grace Hopper" })).toBeVisible();
});

test("a hiring manager reviews the roles they own without creating jobs", async ({ page }) => {
  await signIn(page, "hiring.manager@example.test");
  await expect(page.locator(".account-copy")).toContainText("Hiring Manager");
  await expect(page.getByRole("link", { name: "Create a job" })).toHaveCount(0);
  await expect(nav(page).getByRole("link", { name: "Settings & team" })).toHaveCount(0);

  await page.goto("/jobs");
  await expect(page.getByRole("link", { name: "Create a job" })).toHaveCount(0);
  await page.getByRole("link", { name: /Backend Engineer/ }).first().click();
  await expect(page.locator(".card").filter({ hasText: "Grace Hopper" })).toBeVisible();

  await openAda(page);
  await page.locator("summary", { hasText: /^More$/ }).click();
  await page.getByRole("button", { name: "Privacy and consent" }).click();
  await expect(page.getByRole("heading", { name: "Consent" })).toBeVisible();
  await expect(page.getByRole("form", { name: "Record a consent change" })).toBeVisible();

  await page.goto("/ai-reviews");
  await expect(page.getByRole("button", { name: "Review output for Grace Hopper" })).toBeVisible();
});

test("an interviewer submits feedback for their interview and cannot act on candidates", async ({ page }) => {
  await signIn(page, "interviewer@example.test");
  await expect(page.getByRole("heading", { name: "Interviewer panel" })).toBeVisible();
  for (const link of ["AI reviews", "Settings & team", "Privacy"]) {
    await expect(nav(page).getByRole("link", { name: link })).toHaveCount(0);
  }

  await page.goto("/jobs");
  await page.getByRole("link", { name: /Backend Engineer/ }).first().click();
  await expect(page.getByText(/View only/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Advance" })).toHaveCount(0);

  // A panel assignment for Ada grants no access to Grace's AI output.
  await page.goto("/ai-reviews");
  await expect(page.getByRole("button", { name: "View output for Grace Hopper" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Review output for Grace Hopper" })).toHaveCount(0);

  // A page their role does not use says so, rather than a form refused at the end.
  await page.goto("/jobs/new");
  await expect(page.getByRole("heading", { name: "Creating jobs is for recruiters" })).toBeVisible();
  await expect(page.getByLabel("Title")).toHaveCount(0);

  await openAda(page);
  await page.locator("summary", { hasText: /^More$/ }).click();
  await page.getByRole("button", { name: "Privacy and consent" }).click();
  await expect(page.getByRole("heading", { name: "Consent" })).toBeVisible();
  await expect(page.getByRole("form", { name: "Record a consent change" })).toHaveCount(0);

  await page.getByRole("button", { name: "Interviews" }).click();
  const interview = page.locator("article").filter({ hasText: "Seeded technical interview" });
  await expect(interview).toBeVisible();
  await expect(page.getByRole("button", { name: "Schedule interview" })).toHaveCount(0);
  await expect(interview.getByRole("button", { name: "Mark completed" })).toHaveCount(0);
  await interview.getByRole("link", { name: "Take notes" }).click();
  await page.getByLabel("Interview notes", { exact: true }).fill("Browser: discussed system design and trade-offs.");
  await page.getByLabel("Interview notes", { exact: true }).press("Tab");
  await expect(page.getByRole("status")).toHaveText("Saved");
  await page.reload();
  await expect(page.getByLabel("Interview notes", { exact: true })).toHaveValue("Browser: discussed system design and trade-offs.");
  await openAda(page);
  await page.getByRole("button", { name: "Interviews", exact: true }).click();
  await interview.getByRole("button", { name: "Submit scorecard" }).click();
  const form = interview.locator("form");
  // Criteria arrive after the form opens; count them only once they are there.
  await expect(form.getByLabel("Summary")).toBeVisible();
  for (const select of await form.locator("select[required]").all()) {
    await select.selectOption({ index: 1 });
  }
  for (const answer of await form.locator("textarea[required]").all()) {
    await answer.fill("Explained trade-offs clearly and checked assumptions.");
  }
  await form.locator("#overall").selectOption("yes");
  await form.getByLabel("Summary").fill("Strong systems thinking.");
  await form.getByRole("button", { name: "Submit scorecard" }).click();
  await expect(interview.getByText(/Ivy Interviewer: Yes/)).toBeVisible();
  await expect(interview.getByRole("button", { name: "Submit scorecard" })).toHaveCount(0);
});

import { expect, request, test, type Page } from "@playwright/test";

/**
 * Requisition approvals end to end: an administrator requires approval, a
 * recruiter's new job cannot open until the hiring manager approves it from
 * their dashboard, and the approval opens it. The rule is switched off again
 * afterwards, whatever happens, so other scenarios can open jobs directly.
 */

async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

async function signOut(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Work email")).toBeVisible();
}

test.afterAll(async ({ baseURL }) => {
  const api = await request.newContext({ baseURL });
  await api.post("/api/auth/login", { data: { email: "dev@example.test", password: "development-password" } });
  await api.put("/api/settings/requisition-approvals", { data: { require_approval: false, approver_ids: [] } });
  await api.dispose();
});

test("a job waits for its approver before it opens", async ({ page }) => {
  await signIn(page, "dev@example.test");
  await page.goto("/settings/approvals");
  const rule = page.getByRole("form", { name: "Requisition approvals" });
  await rule.getByLabel("Jobs need approval before they open").check();
  await rule.getByLabel("Add an approver").selectOption({ label: "Harper Hiring Manager (hiring manager)" });
  await rule.getByRole("button", { name: "Add approver" }).click();
  await rule.getByRole("button", { name: "Save approval settings" }).click();
  await expect(rule.getByRole("status")).toHaveText("Saved. New jobs now need approval before they open.");
  await signOut(page);

  await signIn(page, "recruiter@example.test");
  await page.getByRole("link", { name: "Create a job" }).click();
  await page.locator("#ref").fill("E2E-APPROVE-1");
  await page.locator("#title").fill("Approval Test Engineer");
  await page.getByRole("button", { name: "Next: Description" }).click();
  await page.getByRole("button", { name: "Next: Pay and location" }).click();
  await page.locator("#location-0-city").fill("Bristol");
  await page.locator("#location-0-country").selectOption("GB");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
  const jobUrl = page.url();

  await page.getByRole("link", { name: "Job details & publishing" }).click();
  const panel = page.getByRole("region", { name: "Approval" });
  await expect(panel.getByText("This job needs approval before it opens.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Open job" })).toHaveCount(0);
  await panel.getByRole("button", { name: "Submit for approval" }).click();
  await expect(panel.getByRole("list", { name: "Approvers for this job" })).toContainText("Harper Hiring Manager");
  await panel.getByLabel("Note for approvers (optional)").fill("New team, budget agreed");
  await panel.getByRole("button", { name: "Send for approval" }).click();
  await expect(panel.getByText("Round 1 · In review")).toBeVisible();
  await expect(panel.getByText("Deciding now")).toBeVisible();
  await signOut(page);

  await signIn(page, "hiring.manager@example.test");
  const waiting = page.getByRole("region", { name: "Jobs awaiting your approval" });
  await waiting.getByRole("link", { name: /Approval Test Engineer/ }).click();
  const decision = page.getByRole("form", { name: "Your decision" });
  await expect(page.getByText("“New team, budget agreed”")).toBeVisible();
  await decision.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("region", { name: "Approval" }).getByText("Approved, so the job opened.")).toBeVisible();

  await page.goto(jobUrl.replace(/\/jobs\/([^/]+)$/, "/jobs/$1/settings"));
  await expect(page.locator(".job-header")).toContainText("E2E-APPROVE-1 · Open ·");
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Jobs awaiting your approval" })).toHaveCount(0);
});

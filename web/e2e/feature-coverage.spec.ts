import { expect, test, type Page } from "@playwright/test";

// Real API/database checks. Provider credentials and external deliveries are
// deliberately outside this suite; an unconfigured integration must still open.
async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Work email").fill("dev@example.test");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill("development-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
  await page.waitForLoadState("networkidle");
}

function observeFailures(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => {
    if (new URL(response.url()).pathname.startsWith("/api/") && response.status() >= 400) {
      errors.push(`${response.status()} ${response.request().method()} ${new URL(response.url()).pathname}`);
    }
  });
  page.on("requestfailed", request => {
    if (new URL(request.url()).pathname.startsWith("/api/") && request.failure()?.errorText !== "net::ERR_ABORTED") {
      errors.push(`${request.failure()?.errorText} ${new URL(request.url()).pathname}`);
    }
  });
  return errors;
}

async function settled(page: Page) {
  await page.waitForLoadState("networkidle");
  // Branded careers previews intentionally contain their own page heading.
  await expect(page.locator("main h1").first()).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
}

test("every settings tile and integration section loads its real API without errors", async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/settings");
  await settled(page);
  const links = await page.locator(".settings-tile").evaluateAll(elements => elements.map(element => ({
    href: element.getAttribute("href")!, title: element.querySelector("strong")!.textContent!,
  })));
  expect(links.length).toBeGreaterThan(25);
  for (const link of links) {
    await test.step(link.title, async () => {
      await page.goto(link.href);
      await settled(page);
      expect(errors, link.href).toEqual([]);
    });
  }
  await page.goto("/integrations");
  await settled(page);
  const connections = await page.locator(".integration-card").evaluateAll(elements =>
    [...new Set(elements.map(element => element.getAttribute("href")!))]);
  expect(connections.length).toBeGreaterThanOrEqual(6);
  for (const href of connections) {
    await test.step(href, async () => {
      await page.goto(href);
      await settled(page);
      expect(errors, href).toEqual([]);
    });
  }
});

for (const width of [1440, 390]) {
  test(`workspace features open and fit a ${width}px viewport`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    await signIn(page);
    const errors = observeFailures(page);
    for (const href of ["/", "/jobs", "/jobs/new", "/jobs/templates", "/candidates", "/candidates/new",
      "/candidates/import", "/candidates/duplicates", "/talent-pools", "/outreach", "/interviews",
      "/interviews/load", "/inbox", "/onboarding", "/reports", "/referrals", "/ai-reviews", "/privacy",
      "/account", "/account?tab=availability", "/account?tab=email", "/settings", "/integrations"]) {
      await test.step(href, async () => {
        await page.goto(href);
        await settled(page);
        expect(errors, href).toEqual([]);
        expect(await page.evaluate(() => document.documentElement.scrollWidth), href).toBeLessThanOrEqual(width + 1);
      });
    }
    if (width === 390) {
      await page.getByRole("button", { name: "Open navigation" }).click();
      const navigation = page.getByRole("dialog", { name: "Workspace navigation" });
      await expect(navigation).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(navigation).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Open navigation" })).toBeFocused();
    }
  });
}

test("tag creation, renaming, candidate assignment and removal persist after reload", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/settings/tags");
  await page.getByLabel("New tag", { exact: true }).fill("Browser reviewed");
  await page.getByLabel("Color for the new tag").selectOption("blue");
  await page.getByRole("button", { name: "Add tag", exact: true }).click();
  let row = page.locator(".settings-list li").filter({ hasText: "Browser reviewed" });
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByLabel("Rename Browser reviewed", { exact: true }).fill("Browser verified");
  await page.locator(".settings-list").getByRole("button", { name: "Save", exact: true }).click();
  await page.reload();
  row = page.locator(".settings-list li").filter({ hasText: "Browser verified" });
  await expect(row).toBeVisible();

  await page.goto("/candidates?q=ada%40example.test");
  await page.getByRole("link", { name: "Ada Lovelace", exact: true }).click();
  const tags = page.getByRole("group", { name: "Tags", exact: true });
  await tags.getByRole("button", { name: "Add tag" }).click();
  await tags.getByLabel("Tag name", { exact: true }).fill("Browser verified");
  await tags.getByRole("button", { name: "Add tag", exact: true }).click();
  await page.reload();
  await expect(tags).toContainText("Browser verified");
  await tags.getByRole("button", { name: "Remove tag Browser verified" }).click();
  await expect(tags).not.toContainText("Browser verified");
  await page.goto("/settings/tags");
  await row.getByRole("button", { name: "Remove the tag Browser verified" }).click();
  await row.getByRole("button", { name: "Confirm remove" }).click();
  await expect(row).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("talent pool creation, renaming and deletion persist", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/talent-pools");
  await page.getByRole("button", { name: "Create a pool" }).click();
  const form = page.getByRole("form", { name: "New talent pool" });
  await form.getByLabel("Name", { exact: true }).fill("Browser talent community");
  await form.getByRole("button", { name: "Create pool" }).click();
  await expect(page.getByRole("heading", { name: "Browser talent community", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  const rename = page.getByRole("form", { name: "Rename pool" });
  await rename.getByLabel("Name", { exact: true }).fill("Browser future hires");
  await rename.getByRole("button", { name: "Save", exact: true }).click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Browser future hires", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Delete pool", exact: true }).click();
  await expect(page).toHaveURL(/\/talent-pools$/);
  await expect(page.getByRole("link", { name: /Browser future hires/ })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("job health and candidate survey settings save to the database", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/settings/job-health");
  await page.getByLabel("Days without a new applicant").fill("19");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Saved.");
  await page.reload();
  await expect(page.getByLabel("Days without a new applicant")).toHaveValue("19");
  await page.goto("/settings/experience-survey");
  await page.getByLabel("Send the survey", { exact: true }).check();
  await page.getByLabel("Days to wait after the decision").fill("7");
  await page.getByRole("button", { name: "Save survey setting" }).click();
  await expect(page.getByRole("status")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Send the survey", { exact: true })).toBeChecked();
  await expect(page.getByLabel("Days to wait after the decision")).toHaveValue("7");
  expect(errors).toEqual([]);
});

test("a personal email template can be created, edited and removed", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/account?tab=email");
  const panel = page.locator("section.my-templates");
  await panel.getByRole("button", { name: "New template" }).click();
  await panel.getByLabel("Name", { exact: true }).fill("Browser follow-up");
  await panel.getByLabel("Subject", { exact: true }).fill("Your interview");
  await panel.getByLabel("Message", { exact: true }).fill("Thank you for meeting our team.");
  await panel.getByRole("button", { name: "Save template" }).click();
  let row = panel.getByRole("listitem").filter({ hasText: "Browser follow-up" });
  await expect(row).toBeVisible();
  await page.reload();
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await panel.getByLabel("Subject", { exact: true }).fill("Thank you for your time");
  await panel.getByRole("button", { name: "Save template" }).click();
  await expect(panel.getByRole("status")).toHaveText("Saved.");
  await page.reload();
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(panel.getByLabel("Subject", { exact: true })).toHaveValue("Thank you for your time");
  await panel.getByRole("button", { name: "Cancel", exact: true }).click();
  await row.getByRole("button", { name: "Remove Browser follow-up" }).click();
  await row.getByRole("button", { name: "Confirm remove" }).click();
  await expect(row).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("job tabs, job setup sections, candidate tabs and all reports load", async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/jobs");
  await page.getByRole("link", { name: /^Backend Engineer/ }).first().click();
  await settled(page);
  const jobPath = new URL(page.url()).pathname;
  for (const suffix of ["/applications", "/health", "/rediscover", "/settings", "/settings?part=stages",
    "/settings?part=team", "/settings?part=careers", "/settings?part=questions"]) {
    await test.step(suffix, async () => {
      await page.goto(jobPath + suffix);
      await settled(page);
      expect(errors).toEqual([]);
    });
  }
  await page.goto("/candidates?q=ada%40example.test");
  await page.getByRole("link", { name: "Ada Lovelace", exact: true }).click();
  for (const name of ["Overview", "Screening", "Activity", "Applications & offers", "Interviews", "Messages", "Notes"]) {
    await test.step(`Candidate ${name}`, async () => {
      await page.getByRole("navigation", { name: "Candidate sections" }).getByRole("button", { name, exact: true }).click();
      await settled(page);
      expect(errors).toEqual([]);
    });
  }
  for (const view of ["dashboard", "detailed", "experience", "offers", "careers", "plan", "team"]) {
    await test.step(`Report ${view}`, async () => {
      await page.goto(`/reports?view=${view}`);
      await settled(page);
      expect(errors).toEqual([]);
    });
  }
  for (const report of ["waiting", "pipeline", "stage-duration", "time-to-hire", "rejections", "sources",
    "interviewer-calibration", "ai-decisions", "data-requests", "retention"]) {
    await page.goto(`/reports?view=detailed&report=${report}`);
    await settled(page);
    expect(errors, report).toEqual([]);
  }
});

test("a job template creates a draft with the saved role and can be removed", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/jobs");
  await page.getByRole("link", { name: /^Backend Engineer/ }).first().click();
  await page.getByRole("link", { name: "Job details & publishing" }).click();
  await page.getByRole("button", { name: "Save as template", exact: true }).click();
  const save = page.getByRole("form", { name: "Save as template" });
  await save.getByLabel("Template name", { exact: true }).fill("Browser backend template");
  await save.getByRole("button", { name: "Save template", exact: true }).click();
  await page.getByRole("link", { name: "See templates" }).click();
  const template = page.locator(".template-card").filter({ hasText: "Browser backend template" });
  await template.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByLabel("Job title", { exact: true }).fill("Browser Template Engineer");
  await page.getByRole("button", { name: "Save template", exact: true }).click();
  await page.reload();
  await expect(template).toContainText("Browser Template Engineer");
  await template.getByRole("link", { name: "Start a job" }).click();
  const create = page.getByRole("form", { name: "Create a job from a template" });
  await expect(create.getByLabel("Title", { exact: true })).toHaveValue("Browser Template Engineer");
  await create.getByLabel("Reference", { exact: true }).fill("BROWSER-TEMPLATE");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+\/settings$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Browser Template Engineer");
  await page.goto("/jobs/templates");
  await template.getByRole("button", { name: "Remove Browser backend template" }).click();
  await template.getByRole("button", { name: "Confirm remove" }).click();
  await expect(template).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("a recruiter builds, edits and deletes a multi-step outreach sequence", async ({ page }) => {
  await signIn(page);
  const errors = observeFailures(page);
  await page.goto("/outreach");
  await page.getByRole("button", { name: "New sequence", exact: true }).click();
  const form = page.locator("form.sequence-editor");
  await form.getByLabel("Name", { exact: true }).fill("Browser outreach");
  await form.getByLabel("Subject", { exact: true }).fill("A future opportunity");
  await form.getByLabel("Message", { exact: true }).fill("Would you like to hear about our team?");
  await form.getByRole("button", { name: "Add a follow-up email" }).click();
  await form.getByLabel("Subject", { exact: true }).nth(1).fill("Following up");
  await form.getByLabel("Message", { exact: true }).nth(1).fill("Let us know if the time is right.");
  await form.getByRole("button", { name: "Save sequence", exact: true }).click();
  const row = page.locator(".sequence-list li").filter({ hasText: "Browser outreach" });
  await expect(row).toContainText("2 emails");
  await page.reload();
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(form.getByLabel("Subject", { exact: true }).nth(1)).toHaveValue("Following up");
  await form.getByLabel("Available to start people on").uncheck();
  await form.getByRole("button", { name: "Save sequence", exact: true }).click();
  await expect(row).toContainText("switched off");
  await row.getByRole("button", { name: "Remove the sequence Browser outreach" }).click();
  await row.getByRole("button", { name: "Confirm remove" }).click();
  await expect(row).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("an invited member joins, changes password and signs back in with the new password", async ({ page, browser }) => {
  await signIn(page);
  await page.goto("/settings/team");
  await page.getByRole("button", { name: "Invite someone" }).click();
  const invite = page.getByRole("group", { name: "Invite a team member" });
  await invite.getByLabel("Work email *").fill("browser.join@example.test");
  await invite.getByLabel("Role *").selectOption("interviewer");
  await invite.getByRole("button", { name: "Create invitation" }).click();
  const link = new URL(await invite.getByLabel("Share this invitation link").inputValue());
  const context = await browser.newContext();
  const member = await context.newPage();
  await member.goto(link.pathname + link.hash);
  await member.getByLabel("Full name *").fill("Browser Joiner");
  await member.getByLabel("Password (at least 12 characters) *", { exact: true }).fill("browser-invited-password");
  await member.getByRole("button", { name: "Accept invitation", exact: true }).click();
  await expect(member.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
  await expect(member.getByRole("heading", { name: "Interviewer panel", exact: true })).toBeVisible();
  await member.goto("/account");
  await member.getByLabel("Current password", { exact: true }).fill("browser-invited-password");
  await member.getByLabel("New password (at least 12 characters)", { exact: true }).fill("browser-changed-password");
  await member.getByLabel("Confirm new password", { exact: true }).fill("browser-changed-password");
  await member.getByRole("button", { name: "Change password", exact: true }).click();
  await expect(member.getByRole("heading", { name: "Password changed", exact: true })).toBeVisible();
  await member.getByRole("button", { name: "Sign in again", exact: true }).click();
  await member.getByLabel("Work email").fill("browser.join@example.test");
  await member.getByRole("button", { name: "Continue", exact: true }).click();
  await member.getByLabel("Password", { exact: true }).fill("browser-changed-password");
  await member.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(member.getByRole("heading", { name: "Browser Joiner", exact: true })).toBeVisible();
  await context.close();
});

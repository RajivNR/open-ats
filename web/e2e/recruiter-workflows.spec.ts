import { expect, test, type Browser, type Page } from "@playwright/test";

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

/** An offer's author may not approve it, so a colleague does, in their own session. */
async function approveAsColleague(page: Page, browser: Browser) {
  const context = await browser.newContext();
  const colleague = await context.newPage();
  await signIn(colleague, "superadmin@example.test");
  await colleague.goto(page.url());
  await colleague.getByRole("button", { name: "Applications & offers" }).click();
  await colleague.getByRole("button", { name: "Approve offer" }).click();
  await expect(colleague.locator(".offer-card .status-badge")).toHaveText("approved");
  await context.close();
  await page.reload();
  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".offer-card .status-badge")).toHaveText("approved");
}

test("each seeded persona can sign in and lands on what needs them", async ({ page }) => {
  for (const [email, role] of [
    ["superadmin@example.test", "Owner"],
    ["dev@example.test", "Admin"],
    ["recruiter@example.test", "Recruiter"],
    ["hiring.manager@example.test", "Hiring Manager"],
    ["interviewer@example.test", "Interviewer"],
  ]) {
    await signIn(page, email);
    await expect(page.locator(".account-copy")).toContainText(role);
    // Every role lands on its attention list and what is coming up. Only an
    // interviewer gets the role strip, as their starting point; their week is
    // those sections, not a row of the same numbers again.
    if (email === "interviewer@example.test") {
      await expect(page.getByRole("heading", { name: "Interviewer panel" })).toBeVisible();
      await expect(page.getByLabel("This week")).toHaveCount(0);
    } else {
      await expect(page.getByRole("heading", { name: /panel|workspace$/ })).toHaveCount(0);
      await expect(page.getByLabel("This week")).toBeVisible();
    }
    await expect(page.getByRole("heading", { name: "Needs your attention" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Coming up" })).toBeVisible();
    await page.getByRole("button", { name: "Sign out" }).click();
  }
});

test("an administrator reviews high-risk AI output and the register records the override", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings/ai-register");
  const register = page.locator("section").filter({ hasText: "AI register" });
  const scorer = register.locator("details").filter({ hasText: "Demo match scorer" });
  await expect(scorer.locator("summary")).toContainText("high risk");
  await scorer.locator("summary").click();
  await expect(scorer).toContainText("1 awaiting review");

  await page.getByRole("link", { name: "AI reviews" }).click();
  await expect(page.getByRole("heading", { name: "AI reviews" })).toBeVisible();
  await page.getByRole("button", { name: /Review output for Grace Hopper/ }).click();
  await expect(page.getByText("Kafka not found")).toBeVisible();

  const form = page.getByRole("form", { name: "Record your review" });
  await form.getByLabel(/Override it/).check();
  await form.getByLabel("Rationale *").fill("Kafka is listed under a previous role's project.");
  await form.getByLabel("Decision").selectOption("advance");
  await form.getByLabel("Stage *").selectOption({ index: 1 });
  await form.getByRole("button", { name: "Record review" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Review recorded. Grace Hopper is now in" })).toBeVisible();
  await expect(page.getByText("Nothing waiting for review")).toBeVisible();

  await page.goto("/settings/ai-register");
  const updated = page.locator("section").filter({ hasText: "AI register" }).locator("details").filter({ hasText: "Demo match scorer" });
  await updated.locator("summary").click();
  await expect(updated).toContainText("1 human review · 100% overridden");
});

test("an administrator logs an access request, links the record and closes it", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Privacy" }).click();
  await page.getByText("Log a data request", { exact: true }).click();
  await page.getByLabel("Subject's email *").fill("katherine@example.test");
  await page.getByLabel("Request *").selectOption("access");
  await page.getByRole("button", { name: "Log request" }).click();

  const panel = page.getByRole("region", { name: /katherine@example.test/ });
  await expect(panel).toContainText("Due in");
  await panel.getByRole("button", { name: "Link Katherine Johnson" }).click();
  await expect(panel.getByRole("link", { name: "Katherine Johnson" })).toBeVisible();
  await expect(panel.getByRole("link", { name: "Download their data (JSON)" })).toHaveAttribute("href", /\/export$/);
  await panel.getByRole("button", { name: "Mark completed" }).click();
  await expect(panel).toContainText("Status: Completed");

  await page.getByRole("button", { name: "Retention" }).click();
  await expect(page.getByRole("heading", { name: "Retention periods" })).toBeVisible();
  await expect(page.getByText("Automatic erasure is off.", { exact: false })).toBeVisible();
});

async function openAda(page: Page) {
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("ada@example.test");
  await page.getByRole("link", { name: "Ada Lovelace" }).click();
  await expect(page.getByRole("heading", { name: "Ada Lovelace" })).toBeVisible();
}

test("a recruiter creates, opens and publishes a job that appears on the careers site", async ({ page }) => {
  await signIn(page);

  await page.getByRole("link", { name: "Create a job" }).click();
  await page.locator("#ref").fill("E2E-001");
  await page.locator("#title").fill("Browser Test Engineer");
  await page.getByRole("button", { name: "Next: Description" }).click();
  await page.locator("#description").fill("Build reliable candidate journeys.");
  await page.getByRole("button", { name: "Next: Pay and location" }).click();
  await page.locator("#location-0-city").fill("Manchester");
  await page.locator("#location-0-country").selectOption("GB");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);

  const jobUrl = page.url();
  await page.getByRole("link", { name: "Job details & publishing" }).click();
  await page.getByRole("button", { name: "Open job" }).click();
  await expect(page.getByRole("button", { name: "Close job" })).toBeVisible();
  await page.getByRole("button", { name: "Careers site" }).click();
  await page.locator("#posting").fill("Build reliable candidate journeys.");
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByRole("link", { name: /live on the careers site/ })).toBeVisible();

  await page.goto("/careers/dev");
  const listing = page.getByRole("listitem").filter({ hasText: "Browser Test Engineer" });
  await expect(listing).toContainText("Manchester, United Kingdom");

  // What Google for Jobs reads: a JobPosting in the head of the posting's page,
  // present in the HTML as sent and not only once the app has run.
  const postingPath = await listing.getByRole("link", { name: "Browser Test Engineer" }).getAttribute("href");
  const sentHtml = await (await page.request.get(postingPath!)).text();
  const sentMarkup = /<script type="application\/ld\+json" id="job-posting">(.*?)<\/script>/s.exec(sentHtml);
  expect(JSON.parse(sentMarkup?.[1] ?? "null")).toMatchObject({ "@type": "JobPosting", title: "Browser Test Engineer" });

  await listing.getByRole("link", { name: "Browser Test Engineer" }).click();
  await expect(page.getByRole("heading", { name: "Browser Test Engineer" })).toBeVisible();
  const markup = page.locator('head script[type="application/ld+json"]');
  await expect(markup).toHaveCount(1);
  const posting = JSON.parse((await markup.textContent()) ?? "{}");
  expect(posting).toMatchObject({
    "@type": "JobPosting",
    title: "Browser Test Engineer",
    description: "<p>Build reliable candidate journeys.</p>",
    directApply: true,
    jobLocation: [{ address: { addressLocality: "Manchester", addressCountry: "GB" } }],
  });

  await page.goto(jobUrl);
  await expect(page.getByRole("heading", { name: "Browser Test Engineer" })).toBeVisible();
});

test("a recruiter adds a candidate from a resume, finds them, and assigns them to an open job", async ({ page }) => {
  await signIn(page);
  await page.goto("/candidates/new");

  await page.locator("#first").fill("Jamie");
  await page.locator("#last").fill("Browser");
  await page.locator("#email").fill("jamie.browser@example.test");
  await page.locator("#linkedin").fill("linkedin.com/in/jamie-browser");
  await page.locator("#github").fill("github.com/jamie-browser");
  await page.locator("#resume").setInputFiles({
    name: "jamie-browser.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Jamie Browser\njamie.browser@example.test\nPython and PostgreSQL\nlinkedin.com/in/jamie-browser\ngithub.com/jamie-browser"),
  });
  await page.getByRole("button", { name: "Add candidate" }).click();
  await expect(page).toHaveURL(/\/candidates\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { name: "Jamie Browser" })).toBeVisible();
  await expect(page.getByRole("link", { name: "linkedin" })).toHaveAttribute("href", "https://linkedin.com/in/jamie-browser");

  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("jamie.browser@example.test");
  await expect(page.getByRole("link", { name: "Jamie Browser" })).toBeVisible();
  await page.getByRole("link", { name: "Jamie Browser" }).click();

  await page.getByRole("button", { name: "Applications & offers" }).click();
  await page.getByText("Add to a requisition", { exact: true }).click();
  await page.getByLabel("Open requisition").selectOption({ label: "Backend Engineer" });
  await page.getByRole("button", { name: "Add candidate" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
});

test("a recruiter previews and imports candidates, then reviews and exports live reporting", async ({ page }) => {
  await signIn(page);
  await page.goto("/candidates/import");
  await page.getByLabel("Candidate CSV").setInputFiles({
    name: "candidates.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("first_name,last_name,email,phone\nTaylor,Import,taylor.import@example.test,+441234567890\n"),
  });
  await page.getByRole("button", { name: "Preview import" }).click();
  await expect(page.getByRole("status")).toContainText("Preview: 1 ready to import");
  await page.getByRole("button", { name: "Import 1 candidate" }).click();
  await expect(page.locator('[role="status"]').filter({ hasText: "Import complete: 1 imported" })).toBeVisible();
  await page.getByRole("link", { name: "Open candidate" }).click();
  await expect(page.getByRole("heading", { name: "Taylor Import" })).toBeVisible();

  await page.goto("/reports");
  await expect(page.getByRole("heading", { name: "Reports" })).toBeVisible();
  // The dashboard comes first: headline numbers and charts for the period.
  await expect(page.getByRole("group", { name: "Applications", exact: true })).toContainText(/\d/);
  await expect(page.getByRole("heading", { name: "Hiring funnel" })).toBeVisible();
  await page.getByRole("button", { name: "Show table" }).first().click();
  await expect(page.getByRole("columnheader", { name: "Week of" })).toBeVisible();
  await page.getByLabel("Period").selectOption("30");
  await expect(page).toHaveURL(/days=30/);

  // The detailed tables and their export are one tab away.
  await page.getByRole("button", { name: "Detailed reports" }).click();
  await expect(page.getByText(/rows$/)).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export CSV" }).click();
  expect((await download).suggestedFilename()).toMatch(/pipeline.*\.csv/);
});

test("a recruiter records a private note and takes an offer through approval", async ({ page, browser }) => {
  await signIn(page);
  await openAda(page);

  await page.getByRole("button", { name: "Notes" }).click();
  await page.getByLabel("New note").fill("Checked references with the hiring panel.");
  await page.getByLabel("Who can see it").selectOption("private");
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByText("Checked references with the hiring panel.")).toBeVisible();

  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
  await page.getByText("Draft an offer", { exact: true }).click();
  await page.getByLabel("Base pay *").fill("100000");
  await page.getByLabel("Currency (three letters) *").fill("GBP");
  await page.getByLabel("Pay interval *").selectOption("year");
  await page.getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByText(/GBP 100,000 per year/)).toBeVisible();
  await page.getByRole("button", { name: "Submit for approval" }).click();
  await expect(page.locator(".offer-card .status-badge")).toHaveText("Awaiting approval");
  await expect(page.getByRole("button", { name: "Approve offer" })).toHaveCount(0);
  await approveAsColleague(page, browser);
});

test("an administrator creates a scorecard and schedules an interview against it", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings/scorecards");
  const scorecards = page.locator("section").filter({ hasText: "Interview scorecards" });
  await scorecards.getByRole("button", { name: "Create scorecard template" }).click();
  await scorecards.getByRole("textbox", { name: "Template name" }).fill("E2E interview rubric");
  await scorecards.getByLabel("Criterion 1").fill("Communication");
  await scorecards.getByRole("button", { name: "Save template" }).click();
  await expect(scorecards.locator("strong").filter({ hasText: "E2E interview rubric" })).toBeVisible();

  await openAda(page);
  await page.getByRole("button", { name: "Interviews" }).click();
  await page.getByRole("button", { name: "Schedule interview" }).click();
  // One title per attempt, so a retry is never confused by an earlier attempt's interview.
  const title = `E2E technical interview ${test.info().retry + 1}`;
  await page.locator("#int-title").fill(title);
  await page.locator("#int-start").fill("2026-12-01T10:00");
  // Wait on the request itself, so a failure says whether it was sent and what came back.
  const scheduled = page.waitForResponse(response =>
    response.request().method() === "POST" && /\/api\/applications\/[^/]+\/interviews$/.test(response.url()));
  await page.getByRole("button", { name: "Schedule", exact: true }).click();
  const response = await scheduled;
  expect(response.status(), await response.text()).toBe(201);
  await expect(page.getByText(title, { exact: true })).toBeVisible();
  // Invitations are on by default; with email disabled here they wait in the outbox.
  const scheduledCard = page.locator("article").filter({ hasText: title });
  await expect(scheduledCard.getByRole("list", { name: "Calendar invitations" }))
    .toContainText("Ada Lovelace (candidate): invitation queued");
});

test("a recruiter moves a candidate by keyboard and bulk-disposes selected candidates", async ({ page }) => {
  await signIn(page);
  await page.goto("/jobs");
  await page.getByRole("link", { name: "Backend Engineer" }).first().click();

  const adaCard = page.locator(".card").filter({ hasText: "Ada Lovelace" });
  // The card's edge rather than its middle, where the name link opens the profile.
  await adaCard.click({ position: { x: 4, y: 4 } });
  await page.keyboard.press("Shift+ArrowRight");
  await expect(page.getByText("Moved to Review.", { exact: true })).toBeVisible();

  const bulkPanel = page.locator(".bulk-panel");
  await bulkPanel.locator("summary").click();
  await bulkPanel.getByRole("button", { name: /Select first/ }).click();
  await bulkPanel.getByLabel("Action").selectOption("hold");
  await bulkPanel.getByLabel("Reason").selectOption({ index: 1 });
  await bulkPanel.getByLabel("Note").fill("E2E bulk disposition");
  await bulkPanel.getByRole("button", { name: /Apply to \d+ candidates/ }).click();
  await expect(bulkPanel.getByRole("status")).toHaveText("All selected changes saved.");
});

test("a recruiter records candidate correspondence", async ({ page }) => {
  await signIn(page);
  await openAda(page);
  await page.getByRole("button", { name: "Messages" }).click();
  await page.getByRole("button", { name: "New message" }).click();

  await page.locator("#msg-subject").fill("E2E interview follow-up");
  await page.getByLabel("Message").fill("Thank you for taking the time to speak with us.");
  await page.getByRole("button", { name: "Send" }).click();

  await expect(page.getByText("E2E interview follow-up", { exact: true })).toBeVisible();
  await expect(page.getByText("Thank you for taking the time to speak with us.", { exact: true })).toBeVisible();
});

test("an administrator manages organization and team settings", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Organization/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Organization" })).toBeVisible();

  const organization = page.locator("section").filter({ hasText: "Organization" });
  await organization.getByLabel("Organization name *").fill("E2E Hiring Organization");
  await organization.getByRole("button", { name: "Save organization" }).click();
  await expect(organization.getByLabel("Organization name *")).toHaveValue("E2E Hiring Organization");

  await page.getByRole("navigation", { name: "Settings sections" }).getByRole("link", { name: "Team" }).click();
  await page.getByRole("button", { name: "Invite someone" }).click();
  const invitation = page.getByRole("group", { name: "Invite a team member" });
  await invitation.getByLabel("Work email *").fill("e2e-interviewer@example.test");
  await invitation.getByLabel("Role *").selectOption("interviewer");
  await invitation.getByRole("button", { name: "Create invitation" }).click();
  await expect(invitation.getByLabel("Share this invitation link")).toHaveValue(/accept-invitation/);
  const waiting = page.getByRole("table", { name: "Invitations waiting" }).getByRole("row").filter({ hasText: "e2e-interviewer@example.test" });
  await waiting.getByRole("button", { name: "Revoke invitation" }).click();
  await expect(waiting).toHaveCount(0);
  await page.getByRole("button", { name: /past invitation/ }).click();
  await expect(page.locator(".settings-past li").filter({ hasText: "e2e-interviewer@example.test" })).toContainText("Revoked");
});

test("a recruiter reviews candidates one at a time and returns to the same search", async ({ page }) => {
  await signIn(page);
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("example.test");
  await expect(page).toHaveURL(/q=example\.test/);
  await page.getByRole("link", { name: /Review one by one/ }).click();

  const bar = page.getByRole("navigation", { name: "Move between candidates" });
  await expect(bar).toContainText(/1 of \d+/);
  const first = await page.getByRole("heading", { level: 1 }).textContent();
  await bar.getByRole("button", { name: /Next/ }).click();
  await expect(bar).toContainText(/2 of \d+/);
  await expect(page.getByRole("heading", { level: 1 })).not.toHaveText(first!);
  await page.keyboard.press("k");
  await expect(bar).toContainText(/1 of \d+/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(first!);

  await bar.getByRole("link", { name: "All candidates" }).click();
  await expect(page.getByRole("textbox", { name: "Search candidates" })).toHaveValue("example.test");
});

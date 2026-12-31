import { expect, test, type Browser, type Page } from "@playwright/test";

/**
 * Offer letters end to end: an administrator writes a template, the hiring team
 * approves an offer and sends its letter, and the candidate signs it through
 * the link with no account. The signature accepts the offer. Uses a candidate
 * of its own, so the seeded people other scenarios rely on are untouched.
 */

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

test("a candidate signs an offer letter and the offer is accepted", async ({ page, browser }) => {
  await signIn(page);

  // A candidate applies for the seeded role through the public careers API.
  const jobs = await (await page.request.get("/api/careers/dev/jobs")).json();
  const job = jobs.jobs.find((j: { title: string }) => j.title === "Backend Engineer");
  const applied = await page.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Dorothy", last_name: "Vaughan", email: "dorothy.vaughan.offer@example.test", consent_to_processing: true },
  });
  expect(applied.status(), await applied.text()).toBe(200);

  await page.goto("/settings/offer-letters");
  const templates = page.getByRole("region", { name: "Offer letter templates" });
  // Every organization starts with one (0113), so the first offer never waits on an administrator.
  await expect(templates.getByText("Standard offer")).toBeVisible();

  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("dorothy.vaughan.offer@example.test");
  await page.getByRole("link", { name: "Dorothy Vaughan" }).click();
  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
  await page.getByText("Draft an offer", { exact: true }).click();
  await page.getByLabel("Base pay *").fill("95000");
  await page.getByLabel("Currency (three letters) *").fill("GBP");
  await page.getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByText(/GBP 95,000 per year/)).toBeVisible();

  const letter = page.locator(".offer-letter");
  await letter.getByRole("button", { name: "Prepare letter" }).click();
  await expect(letter.getByLabel("Wording")).toHaveValue(/Dear Dorothy,/);
  await expect(letter.getByText("The letter can be sent once the offer is approved.")).toBeVisible();

  await page.getByRole("button", { name: "Submit for approval" }).click();
  await expect(page.locator(".offer-card .status-badge")).toHaveText("Awaiting approval");
  await expect(page.getByText(/other than whoever drafted it/)).toBeVisible();
  await approveAsColleague(page, browser);

  await letter.getByRole("button", { name: "Send for signature" }).click();
  await expect(letter.getByRole("status")).toContainText("Sent to dorothy.vaughan.offer@example.test.");
  const signingUrl = (await letter.locator(".signing-link code").textContent())!;
  await expect(letter.getByText("Offer letter · Waiting for signature")).toBeVisible();

  // The candidate, in a browser of their own, with only the link.
  const context = await browser.newContext();
  const candidate = await context.newPage();
  const link = new URL(signingUrl);
  await candidate.goto(link.pathname + link.hash);
  await expect(candidate.getByRole("heading", { name: "Your offer for Backend Engineer" })).toBeVisible();
  await expect(candidate.locator(".letter-facts")).toContainText("GBP 95,000 per year");
  const sign = candidate.getByRole("form", { name: "Sign the offer letter" });
  await expect(sign.getByLabel("Your full name")).toHaveValue("Dorothy Vaughan");
  await sign.getByLabel(/typing my name signs it electronically/).check();
  await sign.getByRole("button", { name: "Sign and accept" }).click();
  await expect(candidate.getByRole("status")).toContainText("Signed.");
  const download = candidate.waitForEvent("download");
  await candidate.getByRole("button", { name: "Download your signed copy" }).click();
  expect((await download).suggestedFilename()).toBe("offer-letter-signed.pdf");
  await context.close();

  await page.reload();
  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
  await expect(page.locator(".offer-letter")).toContainText("Offer letter · Signed");
  await expect(page.locator(".offer-letter")).toContainText("by Dorothy Vaughan");
  await expect(page.locator(".offer-card .status-badge")).toHaveText("accepted");

  // Acceptance hands the same person to the team's real onboarding workspace.
  await page.goto("/onboarding");
  const starter = page.locator(".starter-card").filter({ hasText: "Dorothy Vaughan" });
  await expect(starter).toBeVisible();
  await starter.getByRole("button", { name: "Start date, first day and welcome" }).click();
  await starter.getByLabel("Start date", { exact: true }).fill("2099-11-15");
  await starter.getByLabel("First day (the new hire sees this)").fill("Meet your buddy at reception.");
  await starter.getByLabel("Welcome (the new hire sees this)").fill("Welcome to our team, Dorothy.");
  await page.route("**/api/onboarding/*", route => route.fulfill({
    status: 503, contentType: "application/json", body: JSON.stringify({ detail: "Temporary save failure" }),
  }), { times: 1 });
  await starter.getByRole("button", { name: "Save", exact: true }).click();
  await expect(starter.getByRole("alert")).toContainText("Temporary save failure");
  await expect(starter.getByLabel("First day (the new hire sees this)")).toHaveValue("Meet your buddy at reception.");
  await starter.getByRole("button", { name: "Save", exact: true }).click();
  await expect(starter.getByRole("button", { name: "Start date, first day and welcome" })).toBeVisible();
  await starter.getByLabel("Add an item", { exact: true }).fill("Browser: prepare the laptop");
  await page.route("**/api/onboarding/*/tasks", route => route.fulfill({
    status: 503, contentType: "application/json", body: JSON.stringify({ detail: "Temporary checklist failure" }),
  }), { times: 1 });
  await starter.getByRole("button", { name: "Add", exact: true }).click();
  await expect(starter.getByRole("alert")).toContainText("Temporary checklist failure");
  await expect(starter.getByLabel("Add an item", { exact: true })).toHaveValue("Browser: prepare the laptop");
  await starter.getByRole("button", { name: "Add", exact: true }).click();
  await starter.getByRole("checkbox", { name: /Browser: prepare the laptop/ }).click();
  await expect(starter.getByRole("checkbox", { name: /Browser: prepare the laptop/ })).toBeChecked();
  await page.reload();
  await expect(starter.getByRole("checkbox", { name: /Browser: prepare the laptop/ })).toBeChecked();
  await starter.getByRole("button", { name: "Start date, first day and welcome" }).click();
  await expect(starter.getByLabel("First day (the new hire sees this)")).toHaveValue("Meet your buddy at reception.");
  await expect(starter.getByLabel("Start date", { exact: true })).toHaveValue("2099-11-15");
  await starter.getByRole("button", { name: "Cancel", exact: true }).click();
  const hrDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export for HR" }).click();
  expect((await hrDownload).suggestedFilename()).toMatch(/\.csv$/);
});

test("a letter that is signed back is accepted only once both names are on it", async ({ page, browser }) => {
  await signIn(page);
  const email = "melba.mouton.offer@example.test";

  const jobs = await (await page.request.get("/api/careers/dev/jobs")).json();
  const job = jobs.jobs.find((j: { title: string }) => j.title === "Backend Engineer");
  const applied = await page.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Melba", last_name: "Mouton", email, consent_to_processing: true },
  });
  expect(applied.status(), await applied.text()).toBe(200);

  // A template that asks for the employer's signature too.
  await page.goto("/settings/offer-letters");
  const templates = page.getByRole("region", { name: "Offer letter templates" });
  await templates.getByRole("button", { name: "New template" }).click();
  await templates.getByLabel("Name").fill("Counter-signed offer");
  await templates.getByLabel("Someone here signs it back before it is complete").check();
  await templates.getByRole("button", { name: "Save template" }).click();
  await expect(templates.getByText("Counter-signed offer")).toBeVisible();

  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill(email);
  await page.getByRole("link", { name: "Melba Mouton" }).click();
  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
  await page.getByText("Draft an offer", { exact: true }).click();
  await page.getByLabel("Base pay *").fill("99000");
  await page.getByLabel("Currency (three letters) *").fill("GBP");
  await page.getByRole("button", { name: "Create draft" }).click();

  const letter = page.locator(".offer-letter");
  await letter.getByLabel("Template").selectOption({ label: "Counter-signed offer" });
  await letter.getByRole("button", { name: "Prepare letter" }).click();
  await page.getByRole("button", { name: "Submit for approval" }).click();
  await expect(page.locator(".offer-card .status-badge")).toHaveText("Awaiting approval");
  await approveAsColleague(page, browser);
  await letter.getByRole("button", { name: "Send for signature" }).click();
  const signingUrl = (await letter.locator(".signing-link code").textContent())!;

  // The candidate signs, and is told it is not finished.
  const context = await browser.newContext();
  const candidate = await context.newPage();
  const link = new URL(signingUrl);
  await candidate.goto(link.pathname + link.hash);
  const sign = candidate.getByRole("form", { name: "Sign the offer letter" });
  await sign.getByLabel(/typing my name signs it electronically/).check();
  await sign.getByRole("button", { name: "Sign and accept" }).click();
  await expect(candidate.getByRole("status")).toContainText("The hiring team signs it back");

  // The offer is still out until someone here signs it back.
  await page.reload();
  await page.getByRole("button", { name: "Applications & offers" }).click();
  await expect(page.locator(".application-card").filter({ hasText: "Backend Engineer" })).toBeVisible();
  await expect(page.locator(".offer-letter")).toContainText("Offer letter · Signed, waiting for us");
  await expect(page.locator(".offer-card .status-badge")).toHaveText("extended");

  const back = page.getByRole("form", { name: "Counter-sign the offer letter" });
  await expect(back).toContainText("Melba Mouton has signed");
  await back.getByLabel("Your full name").fill("Dev Owner");
  await back.getByRole("checkbox").check();
  await back.getByRole("button", { name: "Counter-sign and accept" }).click();
  await expect(page.locator(".offer-letter")).toContainText("by Dev Owner");
  await expect(page.locator(".offer-card .status-badge")).toHaveText("accepted");

  // Both sides now download the copy carrying both signatures.
  const executed = page.waitForEvent("download");
  await page.locator(".offer-letter").getByRole("link", { name: "Executed copy" }).click();
  expect((await executed).suggestedFilename()).toMatch(/executed\.pdf$/);
  await candidate.reload();
  await expect(candidate.getByText(/signed it back on/)).toBeVisible();
  const theirs = candidate.waitForEvent("download");
  await candidate.getByRole("button", { name: "Download your completed copy" }).click();
  expect((await theirs).suggestedFilename()).toBe("offer-letter-signed.pdf");
  await context.close();
});

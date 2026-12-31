import { expect, test, type Browser, type Page } from "@playwright/test";

/**
 * Self-scheduling end to end: an interviewer sets their weekly hours, a
 * recruiter sends a candidate a link offering the interviewer's free time, and
 * the candidate, with no account, books one. The recruiter then sees the booked
 * interview with its invitations queued. Email delivery belongs to the worker,
 * which these scenarios do not run.
 */

async function signIn(page: Page, email = "dev@example.test") {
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

async function openCandidateInterviews(page: Page, email: string, name: string) {
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill(email);
  await page.getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.getByRole("button", { name: "Interviews" }).click();
}

/** A fresh browser with no session, as a candidate arrives from their email. */
async function asCandidate(browser: Browser, link: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(link);
  return { page, close: () => context.close() };
}

test("a candidate books an interviewer's free time from a link", async ({ page, browser }) => {
  await signIn(page, "interviewer@example.test");
  await page.goto("/account");
  await page.getByRole("button", { name: "Interview availability" }).click();
  const hours = page.getByRole("form", { name: "Interview hours" });
  await hours.getByLabel("Time zone").selectOption("UTC");
  const existing = hours.getByRole("button", { name: /^Remove / });
  while (await existing.count()) await existing.first().click();
  await hours.getByRole("button", { name: "Add Monday to Friday, 9 to 5" }).click();
  await hours.getByRole("button", { name: "Save interview hours" }).click();
  await expect(hours.getByRole("status")).toHaveText("Saved. Scheduling links now offer these hours.");
  await signOut(page);

  await signIn(page);
  await openCandidateInterviews(page, "grace@example.test", "Grace Hopper");
  await page.getByRole("button", { name: "Schedule interview" }).click();
  const title = `E2E self-scheduled ${test.info().retry + 1}`;
  await page.locator("#int-title").fill(title);
  await page.getByLabel("Let the candidate choose").check();
  await page.getByLabel("Ivy Interviewer").check();
  await page.getByLabel("Any time the interviewers are free").check();
  await page.getByLabel("Email the link to the candidate").uncheck();
  await page.getByRole("button", { name: "Check times" }).click();
  await expect(page.locator(".choice-preview")).toContainText(/The candidate would see \d+ times/);

  const created = page.waitForResponse(response =>
    response.request().method() === "POST" && /\/scheduling-requests$/.test(response.url()));
  await page.getByRole("button", { name: "Create scheduling link" }).click();
  const response = await created;
  expect(response.status(), await response.text()).toBe(201);
  const link = await page.getByLabel("Scheduling link").inputValue();
  expect(link).toMatch(/\/schedule\/[\w-]{20,}$/);
  const card = page.locator("article").filter({ hasText: title });
  await expect(card).toContainText("Waiting for the candidate to choose a time.");

  const candidate = await asCandidate(browser, link);
  try {
    await expect(candidate.page.getByRole("heading", { name: "Choose a time for your interview" })).toBeVisible();
    await expect(candidate.page.getByText(title)).toBeVisible();
    // Offered in the candidate's own zone unless they pick another.
    await expect(candidate.page.getByLabel("Show times in")).toHaveValue(/.+/);
    const first = candidate.page.locator(".schedule-slots button").first();
    await first.click();
    await candidate.page.getByRole("button", { name: "Book this time" }).click();
    await expect(candidate.page.getByRole("heading", { name: "Your interview is booked" })).toBeVisible();
    await expect(candidate.page.getByText("A calendar invitation is on its way")).toBeVisible();
    await expect(candidate.page.getByRole("button", { name: "Choose a different time" })).toBeVisible();
  } finally {
    await candidate.close();
  }

  await page.reload();
  await page.getByRole("button", { name: "Interviews" }).click();
  const booked = page.locator("article").filter({ hasText: title });
  await expect(booked).toContainText("scheduled");
  await expect(booked).toContainText("The candidate chose this time.");
  await expect(booked.getByRole("list", { name: "Calendar invitations" }))
    .toContainText("Grace Hopper (candidate): invitation queued");
});

test("a candidate who cannot make any picked time says so, and the recruiter is told", async ({ page, browser }) => {
  await signIn(page);
  await openCandidateInterviews(page, "alan@example.test", "Alan Turing");
  await page.getByRole("button", { name: "Schedule interview" }).click();
  const title = `E2E picked times ${test.info().retry + 1}`;
  await page.locator("#int-title").fill(title);
  await page.getByLabel("Let the candidate choose").check();
  await page.getByLabel("Email the link to the candidate").uncheck();
  const later = new Date(Date.now() + 5 * 86400000);
  const local = new Date(later.getTime() - later.getTimezoneOffset() * 60000).toISOString().slice(0, 11);
  await page.getByLabel("Offered time 1").fill(`${local}10:00`);
  await page.getByRole("button", { name: "Add another time" }).click();
  await page.getByLabel("Offered time 2").fill(`${local}15:00`);
  await page.getByRole("button", { name: "Create scheduling link" }).click();
  const link = await page.getByLabel("Scheduling link").inputValue();

  const candidate = await asCandidate(browser, link);
  try {
    await expect(candidate.page.locator(".schedule-slots button")).toHaveCount(2);
    await candidate.page.getByRole("button", { name: "None of these times work for me" }).click();
    await candidate.page.getByLabel("Anything the team should know? (optional)").fill("Travelling that week");
    await candidate.page.getByRole("button", { name: "Let the team know" }).click();
    await expect(candidate.page.getByText("This interview is no longer planned.", { exact: false })).toBeVisible();
  } finally {
    await candidate.close();
  }

  await page.goto("/");
  await expect(page.getByRole("cell", { name: `Alan could not make any time for ${title}`, exact: true })).toBeVisible();
});

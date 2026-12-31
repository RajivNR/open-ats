import { expect, test, type Page } from "@playwright/test";

/**
 * Application questions end to end: a recruiter adds questions to a job they
 * publish, a candidate answers them on the careers site, and the answer that
 * misses a requirement is flagged on the board and the profile for a person to
 * review, with the application still active. Uses its own job, so scenarios
 * that apply to the seeded roles are unaffected.
 */

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("a candidate answers a job's questions and a missed requirement is flagged for review", async ({ page, browser }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Create a job" }).click();
  await page.locator("#ref").fill("E2E-Q-001");
  await page.locator("#title").fill("Question Test Engineer");
  await page.getByRole("button", { name: "Next: Description" }).click();
  await page.locator("#description").fill("Answer a few questions.");
  await page.getByRole("button", { name: "Next: Pay and location" }).click();
  await page.locator("#location-0-city").fill("Leeds");
  await page.locator("#location-0-country").selectOption("GB");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
  const jobUrl = page.url();

  await page.getByRole("link", { name: "Job details & publishing" }).click();
  await page.getByRole("button", { name: "Open job" }).click();
  await page.getByRole("button", { name: "Careers site" }).click();
  await page.locator("#posting").fill("Answer a few questions.");
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByRole("link", { name: /live on the careers site/ })).toBeVisible();

  await page.getByRole("button", { name: "Application questions" }).click();
  const questions = page.getByRole("region", { name: "Application questions" });
  await questions.getByRole("button", { name: "Add a question" }).click();
  let form = questions.getByRole("form", { name: "New question" });
  await form.getByLabel("Question").fill("Are you authorized to work in the UK?");
  await form.getByLabel("Answer type").selectOption("yes_no");
  await form.getByLabel("Applicants must answer").check();
  await form.getByLabel("Requirement").selectOption("yes");
  await form.getByRole("button", { name: "Save question" }).click();
  await expect(questions.getByText("Requires “Yes”")).toBeVisible();

  await questions.getByRole("button", { name: "Add a question" }).click();
  form = questions.getByRole("form", { name: "New question" });
  await form.getByLabel("Question").fill("Languages you use");
  await form.getByLabel("Answer type").selectOption("multiple_choice");
  await form.getByLabel("Option 1").fill("Python");
  await form.getByLabel("Option 2").fill("Rust");
  await form.getByRole("button", { name: "Save question" }).click();
  await expect(questions.getByText("Several choices · optional · Python, Rust")).toBeVisible();

  // The candidate, with no account, in a browser of their own.
  const context = await browser.newContext();
  const candidate = await context.newPage();
  await candidate.goto("/careers/dev");
  await candidate.getByRole("link", { name: "Question Test Engineer" }).click();
  await candidate.getByLabel("First name").fill("Mary");
  await candidate.getByLabel("Last name").fill("Jackson");
  await candidate.getByLabel("Email").fill("mary.jackson.questions@example.test");
  await candidate.getByRole("button", { name: "Next: Questions" }).click();
  const asked = candidate.getByRole("group", { name: "Questions from the hiring team" });
  await expect(asked).toBeVisible();
  await expect(candidate.getByText(/Requires/)).toHaveCount(0);
  await asked.getByRole("radio", { name: "No" }).check();
  await asked.getByRole("checkbox", { name: "Python" }).check();
  await candidate.getByRole("button", { name: "Next: Send" }).click();
  await candidate.getByLabel("I agree to my details being used to consider me for this role.").check();
  await candidate.getByRole("button", { name: "Submit application" }).click();
  await expect(candidate.getByRole("heading", { name: "Application received" })).toBeVisible();
  await context.close();

  await page.goto(jobUrl);
  const card = page.getByRole("listitem").filter({ hasText: "Mary Jackson" });
  await expect(card.getByText("1 requirement not met")).toBeVisible();
  await card.getByRole("link", { name: "Mary Jackson" }).click();
  await expect(page.getByRole("heading", { name: "Mary Jackson" })).toBeVisible();
  const answers = page.locator("details.application-answers");
  await expect(answers).toContainText("Application answers (2)");
  await expect(answers).toContainText("Are you authorized to work in the UK?");
  await expect(answers).toContainText("does not meet the requirement");
  await expect(answers).toContainText("Python");
});

test("a shared question is curated once and copied into a job, which keeps its own copy", async ({ page }) => {
  await signIn(page);
  const nav = page.getByRole("navigation", { name: "Primary navigation" });

  // The job first, so the whole scenario stays inside one page load: a fresh
  // load while a form is half filled resets it.
  await page.getByRole("link", { name: "Create a job" }).click();
  await page.locator("#ref").fill("E2E-LIB-001");
  await page.locator("#title").fill("Library Test Engineer");
  await page.getByRole("button", { name: "Next: Description" }).click();
  await page.locator("#description").fill("Takes its questions from the library.");
  await page.getByRole("button", { name: "Next: Pay and location" }).click();
  await page.locator("#location-0-city").fill("Leeds");
  await page.locator("#location-0-country").selectOption("GB");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
  const jobUrl = page.url();

  // Curated in Settings, by an administrator.
  await nav.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("link", { name: /Application questions/ }).click();
  const library = page.getByRole("region", { name: "Question library" });
  await library.getByRole("button", { name: "Add a shared question" }).click();
  let form = library.getByRole("form", { name: "New question" });
  await form.getByLabel("Question").fill("What is your notice period?");
  await form.getByLabel("Answer type").selectOption("short_text");
  await form.getByRole("button", { name: "Save question" }).click();
  await expect(library.getByText("What is your notice period?")).toBeVisible();
  await expect(library.getByText(/not used yet/)).toBeVisible();

  // Taken into the job by whoever manages it.
  await nav.getByRole("link", { name: "Jobs" }).click();
  await page.getByRole("link", { name: "Library Test Engineer" }).click();
  await page.getByRole("link", { name: "Job details & publishing" }).click();
  await page.getByRole("button", { name: "Application questions" }).click();
  const questions = page.getByRole("region", { name: "Application questions" });
  await questions.getByRole("button", { name: "Add several questions" }).click();
  const picker = questions.getByRole("group", { name: "Add several questions" });
  await picker.getByRole("button", { name: "Your library" }).click();
  await picker.getByRole("checkbox", { name: /notice period/ }).check();
  await picker.getByRole("button", { name: "Add 1 question" }).click();
  await expect(questions.getByText("What is your notice period?")).toBeVisible();
  await expect(questions.getByText(/from the library/)).toBeVisible();

  // The copy is this job's own: editing it leaves the library as it was.
  await questions.getByRole("button", { name: "Edit" }).first().click();
  form = questions.getByRole("form", { name: "Edit question" });
  await form.getByLabel("Question").fill("How much notice do you have to give?");
  await form.getByRole("button", { name: "Save question" }).click();
  await expect(questions.getByText("How much notice do you have to give?")).toBeVisible();

  // A question written for this job goes the other way, into the library.
  await questions.getByRole("button", { name: "Add a question" }).click();
  form = questions.getByRole("form", { name: "New question" });
  await form.getByLabel("Question").fill("Which office suits you best?");
  await form.getByLabel("Answer type").selectOption("short_text");
  await form.getByRole("button", { name: "Save question" }).click();
  await questions.getByRole("button", { name: "Save to library" }).click();
  await expect(questions.getByRole("status")).toContainText("Other jobs can take a copy");

  await nav.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("link", { name: /Application questions/ }).click();
  await expect(library.getByText("What is your notice period?")).toBeVisible();
  // Both questions are now asked by this job, so the count is read on the first.
  await expect(library.getByText(/asked by 1 job/).first()).toBeVisible();
  await expect(library.getByText("Which office suits you best?")).toBeVisible();
  expect(jobUrl).toContain("/jobs/");
});

test("a rule asks someone to review an answer that misses a requirement", async ({ page }) => {
  await signIn(page);
  await page.goto("/settings/automation");
  await page.getByRole("button", { name: "Create a rule" }).click();
  const form = page.getByRole("form", { name: "New automation rule" });
  await form.getByLabel("Rule name *").fill("Review missed requirements");
  await form.getByLabel("When *").selectOption("requirement_missed");

  // The action is fixed: a missed requirement is never emailed about.
  await expect(form.getByLabel("Then *")).toBeDisabled();
  await expect(form.getByLabel("Then *")).toHaveValue("follow_up_task");
  await expect(form.getByText(/never rejects anyone and is never emailed about/)).toBeVisible();
  await form.getByLabel("Assign to *").selectOption("job_recruiter");
  await form.getByLabel("Follow-up title *").fill("Review {{candidate_name}}'s answers");
  await form.getByRole("button", { name: "Save rule" }).click();
  // The rule reads back in words, inside its own row.
  const row = page.locator("details").filter({ hasText: "Review missed requirements" }).first();
  await row.locator("summary").first().click();
  await expect(row).toContainText("When an application answers a question in a way that misses");
  await expect(row).toContainText("ask the job's recruiter");
});

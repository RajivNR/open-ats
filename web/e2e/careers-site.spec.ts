import { expect, test, type Page } from "@playwright/test";

/**
 * The careers site end to end: an administrator designs it, candidates search
 * it, and a recruiter adds a ready-made set of questions to a job in one go.
 * Uses its own job for the questions, so other scenarios that apply to the
 * seeded roles are not asked anything new.
 */

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("an administrator brands the careers site and candidates can search it", async ({ page, browser }) => {
  await signIn(page);
  await page.goto("/settings/careers-site");
  const section = page.getByRole("region", { name: "Careers site" });
  await section.getByLabel("Headline (optional)").fill("Build calm hiring software with us");
  await section.getByLabel("Introduction (optional)").fill("We build calm hiring software.");
  await section.getByRole("tab", { name: "Sections" }).click();
  await expect(section.getByRole("list", { name: "Sections", exact: true })).toBeVisible();
  // Saved settings survive Playwright retries. Replace this scenario's FAQ
  // so a retry exercises one section rather than accumulating duplicate copy.
  const existingFaq = section.getByRole("button", { name: "Edit Questions candidates ask", exact: true });
  while (await existingFaq.count()) {
    await existingFaq.first().click();
    await section.getByRole("button", { name: "Remove section", exact: true }).click();
  }
  await section.getByRole("group", { name: "Add a section" }).getByRole("button", { name: "FAQ" }).click();
  await section.getByRole("textbox", { name: "Question", exact: true }).fill("Can I work remotely?");
  await section.getByRole("textbox", { name: "Answer", exact: true }).fill("Yes, from anywhere in Europe.");
  await section.getByRole("tab", { name: "Look and feel" }).click();
  await section.getByLabel("Brand color (optional)").fill("#1a4f8a");
  await section.getByText("Dark", { exact: true }).click();
  await expect(section.getByRole("complementary", { name: "Preview" }).getByText("Can I work remotely?")).toBeAttached();
  await section.getByRole("button", { name: "Save careers site" }).click();
  await expect(section.getByRole("status").filter({ hasText: "Saved. Your careers site now shows this." })).toBeVisible();

  const context = await browser.newContext();
  const candidate = await context.newPage();
  await candidate.goto("/careers/dev");
  await expect(candidate.getByRole("heading", { level: 1, name: "Build calm hiring software with us" })).toBeVisible();
  await expect(candidate.getByText("We build calm hiring software.")).toBeVisible();
  await expect(candidate.locator(".careers-page")).toHaveAttribute("data-theme", "dark");
  await candidate.getByText("Can I work remotely?").click();
  await expect(candidate.getByText("Yes, from anywhere in Europe.")).toBeVisible();
  await candidate.getByRole("searchbox", { name: "Search roles" }).fill("no such role");
  await expect(candidate.getByText(/0 roles of \d+/)).toBeVisible();
  await expect(candidate).toHaveURL(/q=no\+such\+role/);
  await candidate.getByRole("button", { name: "Clear filters" }).click();
  await candidate.getByRole("link", { name: "Backend Engineer" }).first().click();
  await expect(candidate.getByRole("heading", { name: "Backend Engineer" })).toBeVisible();
  await expect(candidate.getByRole("complementary", { name: "Apply for this role" }).getByRole("link", { name: "Apply now" })).toBeVisible();
  await context.close();
});

test("a recruiter adds common questions to a job in one go and previews the posting", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Create a job" }).click();
  await page.locator("#ref").fill("E2E-COMMON-1");
  await page.locator("#title").fill("Common Questions Engineer");
  await page.getByRole("button", { name: "Next: Description" }).click();
  await page.getByRole("button", { name: "Next: Pay and location" }).click();
  await page.locator("#location-0-city").fill("York");
  await page.locator("#location-0-country").selectOption("GB");
  await page.getByRole("button", { name: "Create draft job" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);

  await page.getByRole("link", { name: "Job details & publishing" }).click();
  await page.getByRole("button", { name: "Application questions" }).click();
  const questions = page.getByRole("region", { name: "Application questions" });
  await questions.getByRole("button", { name: "Add several questions" }).click();
  // The picker opens on the organization's own library when it has one, so this
  // scenario names the tab it is about, once the picker has settled.
  const commonTab = questions.getByRole("button", { name: "Common questions" });
  await expect(commonTab).toBeVisible();
  await commonTab.click();
  await questions.getByRole("checkbox", { name: /notice period/ }).check();
  await questions.getByRole("checkbox", { name: /salary expectations/ }).check();
  await questions.getByRole("button", { name: "Add 2 questions" }).click();
  await expect(questions.getByRole("status")).toContainText("Added 2 questions");
  await expect(questions.getByText("What is your notice period?")).toBeVisible();
  await expect(questions.getByText("What are your salary expectations?")).toBeVisible();

  await page.getByRole("button", { name: "Careers site" }).click();
  await page.locator("#posting").fill("## About the role\n\nBuild **reliable** things");
  // The toolbar types the formatting: with the cursor on the last line, make it a bullet.
  await page.locator("#posting").press("End");
  await page.getByRole("button", { name: "Bullet points" }).click();
  await expect(page.locator("#posting")).toHaveValue("## About the role\n\n- Build **reliable** things");
  await page.getByRole("button", { name: "Preview" }).click();
  const preview = page.getByRole("region", { name: "Preview of What applicants see" });
  await expect(preview.getByRole("heading", { name: "About the role" })).toBeVisible();
  await expect(preview.getByRole("listitem")).toHaveText(["Build reliable things"]);
  await expect(preview.locator("strong")).toHaveText("reliable");
});

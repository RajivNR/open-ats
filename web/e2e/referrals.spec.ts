import { expect, test, type Page } from "@playwright/test";

/**
 * A referral from someone outside the hiring team, followed through to the
 * recruiter who picks it up. The referrer is the seeded interviewer: a member
 * who can refer but cannot open the record they created.
 */

async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("a member refers someone and the hiring team picks the referral up", async ({ page }) => {
  await signIn(page, "interviewer@example.test");
  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: "Referrals" }).click();
  await expect(page.getByRole("heading", { name: "Refer someone you know" })).toBeVisible();
  // Reviewing referrals is for the hiring team.
  await expect(page.getByRole("button", { name: "Referred to your roles" })).toHaveCount(0);

  await page.getByRole("button", { name: "Refer someone" }).click();
  const form = page.getByRole("form", { name: "Refer someone" });
  const role = await form.getByLabel("Role", { exact: true }).locator("option", { hasText: "Backend Engineer" }).first().getAttribute("value");
  await form.getByLabel("Role", { exact: true }).selectOption(role ?? "");
  await form.getByLabel("First name", { exact: true }).fill("Mary");
  await form.getByLabel("Last name", { exact: true }).fill("Jackson");
  await form.getByLabel("Email", { exact: true }).fill("mary.jackson@example.test");
  await form.getByLabel("How you know them (optional)").selectOption("Worked together");
  await form.getByLabel("What makes them a good fit? (optional)").fill("Calmest engineer I have worked with.");
  await form.getByLabel(/agreed to be contacted/).check();
  await form.getByRole("button", { name: "Send referral" }).click();

  await expect(page.getByText("Thank you. Mary Jackson has been referred for Backend Engineer.")).toBeVisible();
  const mine = page.getByRole("table");
  await expect(mine.getByRole("row", { name: /Mary Jackson/ })).toContainText("Submitted");
  await expect(mine.getByRole("link")).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Work email")).toBeVisible();
  await signIn(page, "recruiter@example.test");
  await page.goto("/referrals?tab=received");
  const row = page.getByRole("row", { name: /Mary Jackson/ });
  await expect(row).toContainText("Ivy Interviewer");
  await expect(row).toContainText("Calmest engineer I have worked with.");
  await row.getByRole("link", { name: "Mary Jackson" }).click();
  await expect(page.getByRole("heading", { name: "Mary Jackson" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Referred by" })).toBeVisible();
  await expect(page.getByText("Ivy Interviewer", { exact: true })).toBeVisible();
});

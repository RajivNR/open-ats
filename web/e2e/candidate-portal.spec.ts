import { expect, test, type Page } from "@playwright/test";

/**
 * The candidate portal end to end: a candidate asks for a sign-in link, the
 * hiring team shares one instead (email is off in these scenarios), and the
 * candidate follows and withdraws their application and asks for their data.
 * Uses a candidate of its own.
 */

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("a candidate follows and withdraws an application in the portal", async ({ page, browser }) => {
  const context = await browser.newContext();
  const candidate = await context.newPage();

  // Applying, then asking for a link from the careers site.
  const jobs = await (await candidate.request.get("/api/careers/dev/jobs")).json();
  const job = jobs.jobs.find((j: { title: string }) => j.title === "Backend Engineer");
  const applied = await candidate.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Hedy", last_name: "Lamarr", email: "hedy.portal@example.test", consent_to_processing: true },
  });
  expect(applied.status(), await applied.text()).toBe(200);
  await candidate.goto("/careers/dev");
  await candidate.getByRole("link", { name: "See your applications" }).click();
  await candidate.getByLabel("Email").fill("hedy.portal@example.test");
  await candidate.getByRole("button", { name: "Email me a link" }).click();
  await expect(candidate.getByRole("status")).toContainText("If that address has applied to us");

  // The hiring team shares a link from the profile.
  await signIn(page);
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill("hedy.portal@example.test");
  await page.getByRole("link", { name: "Hedy Lamarr" }).click();
  await page.locator("summary", { hasText: /^More$/ }).click();
  await page.getByRole("button", { name: "Candidate portal link" }).click();
  const shared = page.locator(".portal-link").getByRole("status");
  await expect(shared).toContainText("Share this with hedy.portal@example.test.");
  const url = new URL((await shared.locator("code").textContent())!);

  await candidate.goto(url.pathname + url.hash);
  await expect(candidate.getByRole("heading", { name: "Hello, Hedy" })).toBeVisible();
  await expect(candidate).toHaveURL(/\/portal$/);
  const applications = candidate.getByRole("region", { name: "Applications" });
  await expect(applications).toContainText("Backend Engineer");
  await expect(applications).toContainText("Under review");

  const data = candidate.getByRole("region", { name: "Your data" });
  await data.getByRole("button", { name: "Request a copy of my data" }).click();
  await expect(candidate.getByRole("status")).toHaveText("We have your request for a copy of your data.");
  await expect(data.getByRole("button", { name: "Request a copy of my data" })).toBeDisabled();

  await applications.getByRole("button", { name: "Withdraw" }).click();
  const withdraw = candidate.getByRole("form", { name: "Withdraw from Backend Engineer" });
  await withdraw.getByLabel("Why are you withdrawing?").selectOption({ label: "Timing or availability" });
  await withdraw.getByRole("button", { name: "Withdraw application" }).click();
  await expect(candidate.getByRole("status")).toHaveText("Your application has been withdrawn.");
  await expect(applications).toContainText("Withdrawn");

  // A used link does not work twice.
  await candidate.getByRole("button", { name: "Sign out" }).click();
  await expect(candidate.getByText(/Your session has ended/)).toBeVisible();
  await candidate.goto(url.pathname + url.hash);
  await expect(candidate.getByRole("alert")).toContainText("already used");
  await context.close();
});

test("a candidate sends in a document and writes to the hiring team", async ({ page, browser }) => {
  const context = await browser.newContext();
  const candidate = await context.newPage();
  const email = "hedy.docs@example.test";

  const jobs = await (await candidate.request.get("/api/careers/dev/jobs")).json();
  const job = jobs.jobs.find((j: { title: string }) => j.title === "Backend Engineer");
  const applied = await candidate.request.post(`/api/careers/dev/jobs/${job.job_id}/apply`, {
    data: { first_name: "Hedy", last_name: "Keller", email, consent_to_processing: true },
  });
  expect(applied.status(), await applied.text()).toBe(200);

  // The team asks for a document, then shares a portal link.
  await signIn(page);
  await page.goto("/candidates");
  await page.getByRole("textbox", { name: "Search candidates" }).fill(email);
  await page.getByRole("link", { name: "Hedy Keller" }).click();
  const asked = page.getByRole("region", { name: "Documents asked for" });
  await asked.getByRole("button", { name: "Ask for a document" }).click();
  await asked.getByLabel("What to ask for").selectOption("right_to_work");
  await asked.getByLabel("Anything they should know (optional)").fill("A passport page is fine.");
  await asked.getByRole("button", { name: "Ask for it" }).click();
  await expect(asked).toContainText("Right to work");

  await page.locator("summary", { hasText: /^More$/ }).click();
  await page.getByRole("button", { name: "Candidate portal link" }).click();
  const shared = page.locator(".portal-link").getByRole("status");
  const url = new URL((await shared.locator("code").textContent())!);
  await candidate.goto(url.pathname + url.hash);
  await expect(candidate.getByRole("heading", { name: "Hello, Hedy" })).toBeVisible();

  // The candidate sends it, from the request itself.
  const documents = candidate.getByRole("region", { name: "Documents" });
  await expect(documents).toContainText("A passport page is fine.");
  await documents.getByLabel("Send Right to work").setInputFiles({
    name: "right-to-work.txt", mimeType: "text/plain", buffer: Buffer.from("Passport 123"),
  });
  await expect(candidate.getByRole("status")).toHaveText("We have right-to-work.txt. Thank you.");
  await expect(documents).toContainText("Nothing is outstanding.");

  // And writes to the team about it.
  const messages = candidate.getByRole("region", { name: "Messages" });
  await messages.getByRole("button", { name: "Write to the hiring team" }).click();
  await candidate.getByLabel("Your message").fill("Sent my right to work, thank you.");
  await messages.getByRole("button", { name: "Send", exact: true }).click();
  await expect(candidate.getByRole("status")).toHaveText("Your message is with the team.");
  await expect(messages).toContainText("Sent my right to work, thank you.");

  // The team sees both, in the places it already looks.
  await page.reload();
  await expect(page.getByRole("region", { name: "Documents asked for" })).toContainText("right-to-work.txt");
  await expect(page.getByText("Right to work · ").first()).toContainText("sent by the candidate");
  await page.getByRole("button", { name: "Messages" }).click();
  await expect(page.getByText("Sent my right to work, thank you.")).toBeVisible();
  await context.close();
});

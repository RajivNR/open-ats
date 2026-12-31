import { expect, test, type Page } from "@playwright/test";

/**
 * Integrations end to end: an administrator issues a read-only API key, an
 * integration uses it without a browser session, and revoking it cuts it off.
 * A webhook is added and a test event queued; delivery itself belongs to the
 * worker, which these scenarios do not run.
 */

async function signIn(page: Page, email = "dev@example.test") {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

test("an API key works for an integration until it is revoked, and a webhook is set up", async ({ page, request }) => {
  await signIn(page);
  await page.goto("/integrations/api");
  const section = page.locator("section").filter({ has: page.getByRole("heading", { name: "API keys and webhooks" }) });

  const issue = section.getByRole("form", { name: "Issue an API key" });
  await issue.getByLabel("Key name *").fill("Reporting export");
  await issue.getByRole("button", { name: "Issue API key" }).click();
  const token = await section.getByLabel("New API key").inputValue();
  expect(token).toMatch(/^atsk_/);
  await section.getByRole("button", { name: "I have stored it" }).click();
  await expect(section.getByLabel("New API key")).toHaveCount(0);

  // The request fixture carries no browser cookies, as an integration would not.
  const auth = { Authorization: `Bearer ${token}` };
  const jobs = await request.get("/api/jobs", { headers: auth });
  expect(jobs.status()).toBe(200);
  expect((await jobs.json()).map((j: { title: string }) => j.title)).toContain("Backend Engineer");
  const write = await request.post("/api/jobs", { headers: auth, data: { reference: "API-1", title: "Nope" } });
  expect(write.status()).toBe(403);
  expect((await request.get("/api/team", { headers: auth })).status()).toBe(403);

  await section.getByRole("button", { name: "Revoke Reporting export" }).click();
  await section.getByRole("button", { name: "Confirm revoke" }).click();
  await expect(section.getByRole("row").filter({ hasText: "Reporting export" })).toContainText("revoked");
  expect((await request.get("/api/jobs", { headers: auth })).status()).toBe(401);

  await section.getByRole("button", { name: "Add a webhook" }).click();
  const form = section.getByRole("form", { name: "New webhook" });
  await form.getByLabel("Receiver URL *").fill("https://93.184.215.14/ats-events");
  await form.getByLabel(/candidate\.erased/).check();
  await form.getByRole("button", { name: "Save webhook" }).click();
  await expect(section.getByLabel("Signing secret")).toHaveValue(/^whsec_/);
  await section.getByRole("button", { name: "I have stored it" }).click();

  const hook = section.locator("details").filter({ hasText: "https://93.184.215.14/ats-events" }).first();
  await hook.locator("summary").first().click();
  await hook.getByRole("button", { name: "Send test event" }).click();
  await expect(hook.getByRole("status")).toContainText("Test event queued");
  await hook.getByText("Recent deliveries").click();
  await expect(hook.getByRole("table")).toContainText("ping");
});

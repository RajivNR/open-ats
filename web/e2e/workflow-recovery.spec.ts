import { expect, test } from "@playwright/test";

test("a failed session check can be retried without an unhandled page error", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/auth/me", route => route.fulfill({
    status: 503, contentType: "application/json",
    body: JSON.stringify({ detail: "The service is temporarily unavailable." }),
  }));
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("temporarily unavailable");
  await expect(page.getByLabel("Work email")).toHaveCount(0);
  await page.unroute("**/api/auth/me");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByLabel("Work email")).toBeVisible();
  expect(errors).toEqual([]);
});

test("duplicate candidate intake leads to the existing profile without uploading a resume", async ({ page }) => {
  await page.goto("/candidates/new");
  await page.getByLabel("Work email").fill("dev@example.test");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Add a candidate" })).toBeVisible();
  let uploads = 0;
  page.on("request", request => {
    if (request.method() === "POST" && /\/api\/candidates\/[^/]+\/resume$/.test(request.url())) uploads++;
  });
  await page.getByLabel("First name").fill("Ada");
  await page.getByLabel("Last name").fill("Lovelace");
  await page.getByLabel("Email ID").fill("ada@example.test");
  await page.getByLabel("Attach a resume").setInputFiles({
    name: "ada.txt", mimeType: "text/plain", buffer: Buffer.from("Ada Lovelace\nEngineer"),
  });
  await page.getByRole("button", { name: "Add candidate and read the resume" }).click();
  await expect(page.getByRole("alert")).toContainText("already exists");
  await page.getByRole("link", { name: "Open the existing candidate" }).click();
  await expect(page.getByRole("heading", { name: "Ada Lovelace" })).toBeVisible();
  expect(uploads).toBe(0);
});

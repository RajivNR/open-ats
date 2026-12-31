import { expect, test, type Page } from "@playwright/test";

const id = "01a123fd-f159-7ce9-82a8-b2dfa753a658";
const jobs = [
  { job_id: id, title: "Platform Engineer", department: "Engineering", is_remote: false, locations: [{ name: "London", city: "London", country_code: "GB" }] },
  { job_id: "designer", title: "Product Designer", department: "Design", is_remote: true, locations: [{ name: "Berlin", city: "Berlin", country_code: "DE" }] },
].map(job => ({ ...job, reference: "TEST-1", employment_type: "full_time", salary_min: 65000, salary_max: 85000,
  salary_currency: "EUR", salary_interval: "year", published_at: "2026-10-01T10:00:00Z" }));

async function careers(page: Page, theme = "light", layout = "cards") {
  const errors: string[] = [], submissions: Record<string, unknown>[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const organization = { name: "Example Co", slug: "example", brand_color: "#1a4f8a", logo_url: null,
    careers_intro: "Build useful tools with a thoughtful team.", site: { headline: "Build the tools that keep work moving", theme,
      font: theme === "dark" ? "serif" : "system", button_shape: "rounded", job_layout: layout,
      hero_image_url: null, sections: [{ kind: "jobs", title: "Open roles", items: [] },
        { kind: "faq", title: "Questions", items: [{ heading: "How does hiring work?", body: "A conversation and a work sample." }] }],
      social_links: [], footer_text: "Everyone is welcome to apply." } };
  await page.route("**/api/careers/**", async route => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = {};
    if (path.endsWith("/apply")) {
      submissions.push(route.request().postDataJSON());
      body = { message: "We received your application.", survey_token: null };
    } else if (path.endsWith(`/jobs/${id}`)) body = { ...jobs[0], organization, questions: [],
      body_md: "## About the role\n\nBuild the platform our teams rely on.\n\n## Your work\n- Make deployments reliable\n- Improve developer tools", structured_data: null, ai_notice: null };
    else if (path.endsWith("/jobs")) body = { organization, jobs };
    else if (path.includes("alert")) body = { enabled: false, departments: [] };
    await route.fulfill({ json: body });
  });
  return { errors, submissions };
}

test("careers filters share their state, recover from no matches, and open the whole role row", async ({ page }) => {
  const { errors } = await careers(page);
  await page.goto("/careers/example");
  await expect(page.getByRole("navigation", { name: "Careers navigation" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search roles", exact: true }).fill("not-a-role");
  await expect(page.getByRole("heading", { name: "No matching roles" })).toBeVisible();
  await page.getByRole("button", { name: "Show all roles" }).click();
  await page.getByRole("checkbox", { name: "Remote only" }).check();
  await expect(page).toHaveURL(/remote=true/);
  await page.reload();
  await expect(page.getByRole("link", { name: "Product Designer", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Platform Engineer", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await page.getByRole("list", { name: "Open roles", exact: true }).locator("li").first().click({ position: { x: 12, y: 12 } });
  await expect(page).toHaveURL(new RegExp(`/jobs/${id}`));
  await expect(page.getByRole("heading", { name: "Platform Engineer", exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("the application keeps details when going back and submits separate consent", async ({ page }) => {
  const { errors, submissions } = await careers(page, "dark");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/careers/example/jobs/${id}`);
  await page.getByRole("form", { name: "Apply", exact: true }).scrollIntoViewIfNeeded();
  await page.getByLabel("First name", { exact: true }).fill("Ada");
  await page.getByLabel("Last name", { exact: true }).fill("Lovelace");
  await page.getByLabel("Email", { exact: true }).fill("ada@example.test");
  await page.getByRole("button", { name: "Next: Send", exact: true }).click();
  await expect(page.getByRole("button", { name: "Submit application" })).toBeDisabled();
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByLabel("First name", { exact: true })).toHaveValue("Ada");
  await page.getByRole("button", { name: "Next: Send", exact: true }).click();
  await page.getByRole("checkbox", { name: "I agree to my details being used to consider me for this role." }).check();
  await expect(page.getByRole("checkbox", { name: /Keep me on file/ })).not.toBeChecked();
  await page.getByRole("button", { name: "Submit application", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Application received" })).toBeVisible();
  expect(submissions).toHaveLength(1);
  expect(submissions[0]).toMatchObject({ first_name: "Ada", consent_to_processing: true, join_talent_pool: false });
  expect(errors).toEqual([]);
});

for (const theme of ["light", "dark"]) {
  test(`careers ${theme} listing and job details fit desktop and phone`, async ({ page }, info) => {
    const { errors } = await careers(page, theme);
    for (const width of [1440, 820, 390]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto("/careers/example");
      await expect(page.getByRole("link", { name: "Platform Engineer", exact: true })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.screenshot({ path: info.outputPath(`careers-${theme}-${width}.png`), fullPage: true });
      await page.getByRole("link", { name: "Platform Engineer", exact: true }).click();
      await expect(page.getByRole("heading", { name: "About the role" })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.screenshot({ path: info.outputPath(`job-${theme}-${width}.png`), fullPage: true });
    }
    expect(errors).toEqual([]);
  });
}

test("an unavailable careers listing can be retried", async ({ page }) => {
  await careers(page);
  let unavailable = true;
  await page.route("**/api/careers/example/jobs", route => unavailable
    ? route.fulfill({ status: 503, json: { detail: "Unavailable" } }) : route.fallback());
  await page.goto("/careers/example");
  await expect(page.getByRole("heading", { name: "Careers site unavailable" })).toBeVisible();
  unavailable = false;
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(page.getByRole("link", { name: "Platform Engineer", exact: true })).toBeVisible();
});

for (const layout of ["grid", "list"]) {
  test(`configured ${layout} layout remains usable at narrow widths`, async ({ page }) => {
    const { errors } = await careers(page, "dark", layout);
    for (const width of [1440, 320]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/careers/example");
      await expect(page.getByRole("link", { name: "Platform Engineer", exact: true })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    expect(errors).toEqual([]);
  });
}

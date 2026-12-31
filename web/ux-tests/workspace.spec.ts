import { expect, test, type Page } from "@playwright/test";

const A = "01a0d3e4-0000-7000-8000-00000000000a";
const B = "01a0d3e4-0000-7000-8000-00000000000b";
const J = "01a0d3e4-0000-7000-8000-00000000000c";
const people = [{ candidate_id: A, name: "Ada Lovelace" }, { candidate_id: B, name: "Grace Hopper" }].map(person => ({ ...person,
  email: `${person.candidate_id}@example.test`, current_title: "Software Engineer", current_company: "Example", city: "London", headline: null,
  skills: ["Python", "PostgreSQL"], active_applications: 1, last_activity_at: "2026-10-30T10:00:00Z", unreviewed: 0, tags: [], rank: 1 }));
const columns = [{ job_stage_id: "screen", stage_name: "Screen", is_terminal: false }, { job_stage_id: "interview", stage_name: "Interview", is_terminal: false }];
const jobs = [{ job_id: J, title: "Software Engineer", reference: "ENG-1", status: "open", active_applications: 2, is_published: false, is_confidential: false, attention: [] }];

test("a failed page module offers a reload and recovers without a blank screen", async ({ page }) => {
  await fixtures(page);
  await page.route("**/src/pages/Search.tsx", route => route.abort("failed"), { times: 1 });
  await page.goto("/candidates");
  await expect(page.getByRole("heading", { name: "This page could not open", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Reload page", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "Search candidates", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "This page could not open", exact: true })).toHaveCount(0);
});

function samplePdf() {
  const stream = "BT /F1 22 Tf 50 740 Td (Ada Lovelace) Tj 0 -36 Td /F1 13 Tf (Software Engineer - London) Tj 0 -40 Td (Python and PostgreSQL) Tj ET";
  const objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>", "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`];
  let pdf = "%PDF-1.4\n";
  const offsets = [0];
  objects.forEach((object, index) => { offsets.push(pdf.length); pdf += `${index + 1} 0 obj\n${object}\nendobj\n`; });
  const xref = pdf.length;
  pdf += `xref\n0 6\n0000000000 65535 f \n${offsets.slice(1).map(offset => `${String(offset).padStart(10, "0")} 00000 n \n`).join("")}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return Buffer.from(pdf);
}

async function fixtures(page: Page, role = "recruiter", canEdit = true) {
  const errors: string[] = [];
  page.on("pageerror", error => { errors.push(error.message); console.error(error.stack); });
  await page.route("http://127.0.0.1:15184/api/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    let body: unknown = [];
    if (path === "/auth/me") body = { user_id: "reviewer", org_id: "example", role, full_name: "Riley Recruiter", email: "riley@example.test", can_view_eeo: false };
    else if (path === "/organizations") body = [{ org_id: "example", org_name: "Example Hiring", role: "recruiter" }];
    else if (path === "/overview") body = {
      stalled_after_days: 7, can_review_candidates: true, can_schedule_interviews: true,
      this_week: { applications: 7, applications_previous: 10, interviews_upcoming: 0, waiting: 0, hires_this_month: 2, offers_out: 1 },
      upcoming: [], upcoming_total: 0, feedback_due: [], feedback_due_total: 0, waiting: [], waiting_total: 0,
      pipelines: [{ job_id: J, title: "Software Engineer", reference: "ENG-1", is_published: false, is_confidential: false,
        active: 2, new_this_week: 2, stalled: 0, stages: { new: 1, screening: 1, interview: 0, offer: 0 } }], open_jobs_total: 1,
    };
    else if (path === "/overview/setup") body = { steps: [] };
    else if (path === "/interviews") body = { view: url.searchParams.get("view") ?? "upcoming", who: "everyone", items: [], total: 0,
      counts: { upcoming: 0, feedback: 0, past: 0, unscheduled: 0 }, offset: 0, limit: 25 };
    else if (path === "/settings") body = { organization: { name: "Example Hiring", slug: "example", primary_timezone: "Europe/London", primary_locale: "en-GB" },
      email_backend: "disabled", department: [], location: [], candidate_source: [], email_template: [] };
    else if (path === "/team") body = { members: [], invitations: [] };
    else if (path === "/jobs") body = jobs;
    else if (path === `/jobs/${J}`) body = { ...jobs[0], description_md: "Build useful software.", requirements_md: "Python", openings: 1, created_at: "2026-10-01T00:00:00Z" };
    else if (path === `/jobs/${J}/board`) body = { job_id: J, can_manage: true, columns, cards: [], remaining: {}, next_after: {} };
    else if (path === `/jobs/${J}/stages`) body = { stages: [], can_edit: false, pipeline_name: "Standard", reason: null };
    else if (path === "/candidate-options") body = { sources: [] };
    else if (/\/candidates\/[^/]+\/talent-pools$/.test(path)) body = { pools: [], consented: false };
    else if (path === "/candidates/search") body = { query: url.searchParams.get("q") ?? "", total: 2, offset: 0, limit: 25, hits: people };
    else if (/\/candidates\/[^/]+\/profile$/.test(path)) {
      const id = path.split("/")[2]!;
      const person = people.find(p => p.candidate_id === id)!;
      body = { can_edit: canEdit, can_message: canEdit, candidate: { id, first_name: person.name.split(" ")[0], last_name: person.name.split(" ")[1], current_title: person.current_title,
        current_company: person.current_company, city: "London", redacted_at: null },
        emails: [{ id: "email", email: "candidate@example.test", is_primary: true }], phones: [], links: [], work_experience: [], education: [], skills: [],
        applications: [{ application_id: `application-${id}`, job_id: J, job_title: "Software Engineer", job_reference: "ENG-1", status: "active", stage_name: "Screen", stage_kind: "screening", applied_at: "2026-10-29T10:00:00Z", can_manage: true, answers: [], unmet_requirements: 0 }],
        documents: [{ id: "resume", filename: "resume.pdf", kind: "resume", mime_type: "application/pdf", uploaded_at: "2026-10-29T10:00:00Z" }], unconfirmed: 0, latest_parse: null };
    } else if (/\/documents\/resume/.test(path)) {
      await route.fulfill({ contentType: "application/pdf", body: samplePdf() }); return;
    } else if (path.includes("inbox") && path.includes("count")) body = { mine: 0, unassigned: 0, all: 0 };
    else if (path === "/settings/organization") body = { name: "Example Hiring", timezone: "Europe/London" };
    await route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
  });
  return errors;
}

test("screening preserves the queue, selected job and review mode; fits desktop and mobile", async ({ page }, info) => {
  const errors = await fixtures(page);
  await page.goto(`/candidates?job=${J}`);
  await page.getByRole("link", { name: "Review one by one" }).click();
  await expect(page.getByRole("heading", { name: "Ada Lovelace", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Candidate screening" })).toBeVisible();
  await expect(page.getByTitle("Review resume.pdf")).toBeVisible();
  await expect(page.getByRole("button", { name: "Move to Interview", exact: true })).toBeVisible();
  // Let Chromium's native PDF extension finish loading before the visual capture.
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: info.outputPath("screening-desktop.png"), fullPage: true });
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Grace Hopper", exact: true })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`tab=screening&job=${J}`));
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByLabel("Review document")).toBeVisible();
  // Native PDF plugins paint when visible; full-page screenshots alone do
  // not scroll an offscreen mobile preview into the viewport.
  await page.getByTitle("Review resume.pdf").scrollIntoViewIfNeeded();
  await page.waitForLoadState("networkidle");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("screening-mobile.png"), fullPage: true });
  expect(errors).toEqual([]);
});

test("action menus stay inside the viewport and return keyboard focus", async ({ page }, info) => {
  const errors = await fixtures(page);
  for (const viewport of [{ width: 1440, height: 900 }, { width: 820, height: 640 }, { width: 390, height: 600 }]) {
    await page.setViewportSize(viewport);
    await page.goto(`/candidates/${A}?tab=screening`);
    const trigger = page.locator("summary").filter({ hasText: /^More actions$/ });
    await trigger.evaluate(element => element.scrollIntoView({ block: "end" }));
    await trigger.click();
    const panel = page.locator(".more-menu[open] .more-menu-list");
    await expect(panel).toBeVisible();
    await expect(panel.getByRole("button", { name: "Put on hold", exact: true })).toBeVisible();
    const bounds = await panel.boundingBox();
    const anchor = await trigger.boundingBox();
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(anchor!.y);
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.y).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(viewport.width);
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(viewport.height);
    await page.screenshot({ path: info.outputPath(`actions-${viewport.width}.png`) });
    await page.keyboard.press("Tab");
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await expect(panel).toHaveCount(0);
  }
  expect(errors).toEqual([]);
});

test("settings search filters descriptions and groups and recovers from no results", async ({ page }, info) => {
  const errors = await fixtures(page, "admin");
  await page.goto("/settings");
  const search = page.getByRole("searchbox", { name: "Find a setting" });
  await expect(search).toBeVisible();
  const tiles = page.locator(".settings-tile");
  const total = await tiles.count();
  expect(total).toBeGreaterThan(30);
  await search.fill("hiring approval");
  await expect(tiles).toHaveCount(2);
  await search.fill("unfindable-setting");
  await expect(page.getByRole("heading", { name: "No matching settings" })).toBeVisible();
  await page.getByRole("button", { name: "Show all settings" }).click();
  await expect(search).toHaveValue("");
  await expect(tiles).toHaveCount(total);
  for (const width of [1440, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`settings-${width}.png`), fullPage: true });
  }
  expect(errors).toEqual([]);
});

test("mobile navigation releases scroll on desktop and workspace shortcut opens the finder", async ({ page }) => {
  await fixtures(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/candidates");
  await page.getByRole("button", { name: "Open navigation", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Workspace navigation" })).toBeVisible();
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(page.getByRole("dialog", { name: "Workspace navigation" })).toHaveCount(0);
  expect(await page.evaluate(() => document.body.style.overflow)).not.toBe("hidden");
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("combobox", { name: "Search workspace", exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Find in workspace" })).not.toBeVisible();
  expect(await page.evaluate(() => document.body.style.overflow)).not.toBe("hidden");
});

test("workspace finder supports keyboard navigation, candidate queries and focus recovery", async ({ page }, info) => {
  const errors = await fixtures(page, "admin");
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "Find in workspace", exact: true });
  await trigger.click();
  const finder = page.getByRole("dialog", { name: "Find in workspace", exact: true });
  const search = finder.getByRole("combobox", { name: "Search workspace" });
  await expect(search).toBeFocused();
  await search.fill("settings");
  // Pages first, then the people the server answered with, then the way
  // through to the full search. The stub answers every query with both people.
  await expect(finder.getByRole("option").first()).toContainText("Settings & team");
  await expect(finder.getByRole("option").last()).toContainText("Search all candidates for");
  await expect(finder.getByRole("group", { name: "Go to" })).toBeVisible();
  await expect(finder.getByRole("group", { name: "Candidates" }).getByRole("option")).toHaveCount(2);
  await expect(finder.getByRole("status")).toHaveText("3 matches");
  await expect(finder.getByRole("option", { selected: true })).toContainText("Settings & team");
  await page.screenshot({ path: info.outputPath("finder-desktop.png") });
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.locator("#main-content")).toBeFocused();
  // What was just chosen is offered first next time, before anything is typed.
  await trigger.click();
  await expect(finder.getByRole("group", { name: "Recent" }).getByRole("option").first()).toContainText("Settings & team");
  await search.fill("settings");
  await page.keyboard.press("ArrowDown");
  await expect(finder.getByRole("option", { selected: true })).toContainText("Ada Lovelace");
  await page.keyboard.press("ArrowUp");
  await expect(finder.getByRole("option", { selected: true })).toContainText("Settings & team");
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
  await trigger.click();
  await search.fill("Ada & Python");
  // No page matches those words, so the people come first.
  await expect(finder.getByRole("option").first()).toContainText("Ada Lovelace");
  await finder.getByRole("option", { name: /Search all candidates for/ }).click();
  await expect(page).toHaveURL(/\/candidates\?q=Ada%20%26%20Python/);
  await expect(page.getByRole("textbox", { name: "Search candidates", exact: true })).toHaveValue("Ada & Python");
  expect(errors).toEqual([]);
});

test("workspace finder puts a job first when its title or reference is what was typed", async ({ page }) => {
  const errors = await fixtures(page, "admin");
  await page.goto("/");
  await page.getByRole("button", { name: "Find in workspace", exact: true }).click();
  const finder = page.getByRole("dialog", { name: "Find in workspace", exact: true });
  const search = finder.getByRole("combobox", { name: "Search workspace" });
  // The stub answers every query with two people; the exact title still wins.
  await search.fill("software engineer");
  await expect(finder.getByRole("group", { name: "Candidates" }).getByRole("option")).toHaveCount(2);
  await expect(finder.getByRole("option").first()).toContainText("Software Engineer");
  await expect(finder.getByRole("option", { selected: true })).toContainText("Software Engineer");
  await search.fill("ENG-1");
  await expect(finder.getByRole("option").first()).toContainText("Software Engineer");
  // A word that is only part of the title leaves people first, as before.
  await search.fill("software");
  await expect(finder.getByRole("group", { name: "Candidates" }).getByRole("option")).toHaveCount(2);
  await expect(finder.getByRole("option").first()).toContainText("Ada Lovelace");
  expect(errors).toEqual([]);
});

test("workspace finder respects role permissions and fits narrow screens", async ({ page }, info) => {
  const errors = await fixtures(page, "interviewer");
  await page.goto("/");
  for (const width of [1440, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 740 });
    await page.getByRole("button", { name: "Find in workspace", exact: true }).click();
    const finder = page.getByRole("dialog", { name: "Find in workspace", exact: true });
    await expect(finder.getByRole("option", { name: /Settings & team|Create a job|Add a candidate|Privacy|Inbox/ })).toHaveCount(0);
    await finder.getByRole("combobox").fill("A very long candidate name with skills and a company that should wrap comfortably");
    // No page matches, so what is left is the two people the stub answers with
    // and the full-search row; the point here is that none of it overflows.
    await expect(finder.getByRole("option")).toHaveCount(3);
    const bounds = await finder.boundingBox();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
    expect(await finder.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`finder-${width}.png`) });
    await page.keyboard.press("Escape");
  }
  expect(errors).toEqual([]);
});

test("overview keeps setup compact with all steps available on demand", async ({ page }, info) => {
  await fixtures(page, "admin");
  await page.route("**/api/overview/setup", route => route.fulfill({ json: { timezone: "UTC", steps: [
    { key: "email", done: false }, { key: "timezone", done: false }, { key: "team", done: true },
    { key: "careers_brand", done: true }, { key: "first_job", done: true }, { key: "candidate_emails", done: false },
  ] } }));
  await page.goto("/");
  const setup = page.getByRole("region", { name: "Get set up" });
  await expect(setup.getByRole("listitem")).toHaveCount(1);
  await expect(setup.getByRole("link", { name: "Set up email", exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath("overview-compact-setup.png"), fullPage: true });
  await setup.getByRole("button", { name: "View all steps" }).click();
  await expect(setup.getByRole("listitem")).toHaveCount(6);
  await setup.getByRole("button", { name: "Show next step" }).click();
  await expect(setup.getByRole("listitem")).toHaveCount(1);
});

test("core workspace screens fit desktop, tablet and phone", async ({ page }, info) => {
  const errors = await fixtures(page, "admin");
  for (const width of [1440, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    for (const [name, route, heading] of [
      ["overview", "/", "Hiring overview"], ["jobs", "/jobs", "Jobs"],
      ["pipeline", `/jobs/${J}`, "Software Engineer"], ["interviews", "/interviews", "Interviews"],
      ["organization", "/settings/organization", "Organization"],
    ]) {
      await page.goto(route);
      await expect(page.getByRole("heading", { name: new RegExp(heading) }).first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "This page could not open" })).toHaveCount(0);
      await page.waitForLoadState("networkidle");
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name} at ${width}px`).toBe(true);
      await page.screenshot({ path: info.outputPath(`${name}-${width}.png`), fullPage: true });
    }
  }
  expect(errors).toEqual([]);
});

test("warm overview leads with weekly context and opens a waiting application for review", async ({ page }, info) => {
  const errors = await fixtures(page);
  const start = new Date(Date.now() + 3_600_000).toISOString();
  await page.route("**/api/overview", route => route.fulfill({ json: {
    stalled_after_days: 7, can_review_candidates: true, can_schedule_interviews: true,
    this_week: { applications: 7, applications_previous: 10, interviews_upcoming: 1, waiting: 1, hires_this_month: 2, offers_out: 1 },
    upcoming: [{ interview_id: "interview", candidate_id: B, candidate_name: "Grace Hopper", job_title: "Software Engineer",
      title: "Technical interview", kind: "technical", starts_at: start, ends_at: null, video_url: null, mine: true }],
    upcoming_total: 1, feedback_due: [], feedback_due_total: 0,
    waiting: [{ application_id: "application", candidate_id: A, candidate_name: "Ada Lovelace", job_id: J,
      job_title: "Software Engineer", stage_name: "Screen", days_waiting: 9 }], waiting_total: 1,
    pipelines: [{ job_id: J, title: "Software Engineer", reference: "ENG-1", is_published: false, is_confidential: false,
      active: 2, new_this_week: 2, stalled: 1, stages: { new: 1, screening: 1, interview: 0, offer: 0 } }], open_jobs_total: 1,
  } }));
  await page.goto("/");
  const stats = page.getByLabel("This week", { exact: true });
  const queue = page.getByRole("region", { name: "Needs your attention" });
  const review = queue.getByRole("link", { name: "Review", exact: true });
  await expect(review).toHaveAttribute("href", `/candidates/${A}?tab=screening&job=${J}`);
  expect((await stats.boundingBox())!.y).toBeLessThan((await queue.boundingBox())!.y);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`warm-overview-${width}.png`), fullPage: true });
  }
  await review.click();
  await expect(page.getByRole("region", { name: "Candidate screening" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Ada Lovelace", exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("candidate table persists columns and shows selection scope", async ({ page }, info) => {
  const errors = await fixtures(page);
  await page.goto("/candidates");
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await page.getByText("Columns", { exact: true }).click();
  await page.getByLabel("Email", { exact: true }).check();
  await page.getByText("Columns", { exact: true }).click();
  await page.getByLabel("Tick Ada Lovelace", { exact: true }).check();
  await expect(page.getByText("1 selected across pages.", { exact: false })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: "Ada Lovelace", exact: true })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "Email", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Table", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.screenshot({ path: info.outputPath("candidate-table.png"), fullPage: true });
  expect(errors).toEqual([]);
});

test("job views retain search and sorting when pinned and reopened", async ({ page }) => {
  const errors = await fixtures(page);
  await page.goto("/jobs?status=open&q=Software&sort=attention");
  await page.getByRole("button", { name: "Pin this view" }).click();
  await page.getByLabel("View name").fill("Engineering priorities");
  await page.getByRole("button", { name: "Pin view", exact: true }).click();
  await page.goto("/jobs");
  await page.getByRole("navigation", { name: "Pinned views" }).getByRole("link", { name: "Engineering priorities" }).click();
  await expect(page.getByPlaceholder("Search by job title or reference…")).toHaveValue("Software");
  await expect(page.getByLabel("Sort by")).toHaveValue("attention");
  await page.reload();
  await expect(page.getByPlaceholder("Search by job title or reference…")).toHaveValue("Software");
  expect(errors).toEqual([]);
});

test("candidate permissions override the organization role in the browser", async ({ page }) => {
  const errors = await fixtures(page, "recruiter", false);
  await page.goto(`/candidates/${A}`);
  await expect(page.getByRole("heading", { name: "Ada Lovelace", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Edit profile", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Message", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Messages", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Correspondence" })).toBeVisible();
  await expect(page.getByRole("button", { name: "New message", exact: true })).toHaveCount(0);
  await page.goto(`/candidates/${A}?tab=edit`);
  await expect(page.getByText("You can view this profile but cannot edit it.")).toBeVisible();
  expect(errors).toEqual([]);
});

test("search controls remain readable, identifiable and keyboard accessible", async ({ page }) => {
  await fixtures(page);
  await page.goto("/candidates");
  const search = page.getByRole("main").getByRole("textbox").first();
  await expect(search).toBeVisible();
  const contrast = await search.evaluate(element => {
    function luminance(value: string) {
      const channels = value.match(/[\d.]+/g)!.slice(0, 3).map(Number).map(x => x / 255)
        .map(x => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
      return channels.reduce((sum, x, i) => sum + x * [0.2126, 0.7152, 0.0722][i]!, 0);
    }
    function ratio(a: string, b: string) {
      const values = [luminance(a), luminance(b)].sort((x, y) => x - y);
      return (values[1]! + 0.05) / (values[0]! + 0.05);
    }
    const style = getComputedStyle(element);
    let ancestor: Element | null = element;
    let background = "rgb(255, 255, 255)";
    while (ancestor) {
      const value = getComputedStyle(ancestor).backgroundColor;
      if (value !== "transparent" && value !== "rgba(0, 0, 0, 0)") { background = value; break; }
      ancestor = ancestor.parentElement;
    }
    return { text: ratio(style.color, background), placeholder: ratio(getComputedStyle(element, "::placeholder").color, background) };
  });
  expect(contrast.text).toBeGreaterThanOrEqual(4.5);
  expect(contrast.placeholder).toBeGreaterThanOrEqual(4.5);
  await search.focus();
  await page.keyboard.press("Tab");
  const focus = await page.evaluate(() => {
    const element = document.activeElement!;
    const style = getComputedStyle(element);
    return { visible: element.matches(":focus-visible"), width: parseFloat(style.outlineWidth) };
  });
  expect(focus.visible).toBe(true);
  expect(focus.width).toBeGreaterThanOrEqual(2);
  // Twice the default text size must not prevent access to the search workflow.
  await page.addStyleTag({ content: "html { font-size: 200%; }" });
  await search.fill("Ada");
  await expect(page.getByRole("link", { name: "Ada Lovelace", exact: true })).toBeVisible();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(search).toBeVisible();
});

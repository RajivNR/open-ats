import { expect, test } from "@playwright/test";
import { CAREERS_STYLE_TEMPLATES } from "../src/careersStyleTemplates";

test("style templates preview, customise and persist at desktop and phone sizes", async ({ page }, info) => {
  let design: Record<string, unknown> = {
    name: "Example Hiring", slug: "example", headline: "Build a better working day",
    careers_intro: "Join a team that cares about useful work.", brand_color: "#215d4c",
    logo_url: null, logo_image_id: null, hero_image_id: null, share_image_id: null,
    accent_color: null, font: "system", theme: "light", button_shape: "rounded", job_layout: "cards",
    social_links: {}, sections: [], domain: null,
  };
  let saves = 0;
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("http://127.0.0.1:15184/api/**", async route => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, "");
    let body: unknown = [];
    if (path === "/auth/me") body = { user_id: "owner", org_id: "example", role: "owner", full_name: "Riley", email: "riley@example.test" };
    else if (path === "/organizations") body = [{ org_id: "example", org_name: "Example Hiring", role: "owner" }];
    else if (path === "/settings") body = { organization: { name: "Example Hiring", slug: "example", primary_timezone: "Europe/London", primary_locale: "en-GB" }, email_backend: "disabled", department: [], location: [], candidate_source: [], email_template: [] };
    else if (path === "/team") body = { members: [], invitations: [] };
    else if (path === "/settings/careers-site") {
      if (route.request().method() === "PUT") { design = { ...design, ...route.request().postDataJSON() }; saves++; }
      body = design;
    } else if (path === "/careers/example/jobs") body = { jobs: [] };
    else if (path.includes("count")) body = { mine: 0, unassigned: 0, all: 0 };
    await route.fulfill({ json: body });
  });
  await page.goto("/settings/careers-site?tab=look");
  await expect(page.getByRole("tab", { name: "Look and feel" })).toHaveAttribute("aria-selected", "true");
  for (const template of CAREERS_STYLE_TEMPLATES) {
    const button = page.getByRole("button", { name: `Use ${template.name} template` });
    await button.focus();
    await page.keyboard.press("Enter");
    await expect(button).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(".designer-preview .careers-page")).toHaveAttribute("data-theme", template.style.theme);
  }
  expect(saves).toBe(0);
  await page.screenshot({ path: info.outputPath("templates-desktop.png"), fullPage: true });
  await page.getByRole("button", { name: "Save careers site", exact: true }).click();
  await expect(page.getByText("Saved. Your careers site now shows this.")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("tab", { name: "Look and feel" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("button", { name: "Use Noir template" })).toHaveAttribute("aria-pressed", "true");
  for (const width of [820, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await page.getByRole("button", { name: "Use Meadow template" }).click();
    if (width < 600) {
      const gallery = page.getByRole("group", { name: "Style templates" });
      expect(await gallery.evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
      await page.getByRole("button", { name: "Use Noir template" }).focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("button", { name: "Use Noir template" })).toHaveAttribute("aria-pressed", "true");
      await page.getByRole("button", { name: "Use Noir template" }).scrollIntoViewIfNeeded();
      await expect.poll(() => gallery.evaluate(element => Math.round(element.scrollLeft))).toBeGreaterThan(0);
      const selected = page.getByRole("button", { name: "Use Noir template" });
      await expect.poll(() => selected.evaluate(element => {
        const button = element.getBoundingClientRect(), gallery = element.parentElement!.getBoundingClientRect();
        return button.left >= gallery.left && button.right <= gallery.right;
      })).toBe(true);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`templates-${width}.png`), fullPage: true });
  }
  await page.getByLabel("Brand color (optional)", { exact: true }).fill("#123456");
  await expect(page.getByText(/Custom style\. Choose a template/)).toBeVisible();
  expect(errors).toEqual([]);
});

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { CareersBrandingSettings } from "../src/components/CareersBranding";
import { brandStyle } from "../src/components/CareersSite";
import { CAREERS_STYLE_TEMPLATES } from "../src/careersStyleTemplates";
import { CareersList } from "../src/pages/Careers";

const design = (over: Partial<client.CareersDesign> = {}): client.CareersDesign => ({
  name: "Acme", slug: "acme", careers_intro: null, brand_color: null, logo_url: null, headline: null,
  logo_image_id: null, hero_image_id: null, share_image_id: null, accent_color: null, font: "system",
  theme: "light", button_shape: "rounded", job_layout: "cards", website_url: null, social_links: {},
  footer_text: null, meta_title: null, meta_description: null, custom_domain: null, sections: [], domain: null,
  ...over,
});

const job = (over: Partial<client.CareersJob>): client.CareersJob => ({
  job_id: "j", title: "Engineer", reference: "E-1", employment_type: "full_time", is_remote: false,
  locations: [], department: null, salary_min: null, salary_max: null, salary_currency: null,
  salary_interval: null, published_at: "2026-09-18T09:00:00Z", ...over,
});

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client.api, "careersJobs").mockRejectedValue(new client.ApiError(404, "No careers site at that address."));
});

function openSettings(initial = design()) {
  const load = vi.spyOn(client.api, "careersDesign").mockResolvedValue(initial);
  const save = vi.spyOn(client.api, "saveCareersDesign").mockImplementation(async (body) => design({
    ...(body as Partial<client.CareersDesign>),
    social_links: (body.social_links ?? {}) as client.CareersDesign["social_links"],
    sections: body.sections ?? [],
  }));
  render(<MemoryRouter><CareersBrandingSettings /></MemoryRouter>);
  return { load, save };
}

const preview = () => within(screen.getByRole("complementary", { name: "Preview" }));

describe("careers site settings", () => {
  it("keeps edits made while a banner uploads and waits for the image before saving", async () => {
    const { save } = openSettings();
    let finish!: (image: client.CareersImage) => void;
    vi.spyOn(client.api, "uploadCareersImage").mockReturnValue(new Promise(resolve => { finish = resolve; }));
    fireEvent.change(await screen.findByLabelText("Banner image (optional)"), {
      target: { files: [new File(["image"], "banner.png", { type: "image/png" })] },
    });
    const button = screen.getByRole("button", { name: "Save careers site" }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText("Headline (optional)"), { target: { value: "New headline" } });
    expect(button.disabled).toBe(true);
    await act(async () => finish({ id: "hero", url: "/hero", width: 800, height: 400 }));
    fireEvent.click(button);
    await screen.findByText("Saved. Your careers site now shows this.");
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ headline: "New headline", hero_image_id: "hero" }));
  });

  it("unlocks the section after a failed photo upload without losing the person's name", async () => {
    openSettings();
    let fail!: (error: Error) => void;
    vi.spyOn(client.api, "uploadCareersImage").mockReturnValue(new Promise((_, reject) => { fail = reject; }));
    fireEvent.click(await screen.findByRole("tab", { name: "Sections" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Add a section" })).getByRole("button", { name: "Team" }));
    const name = screen.getByLabelText("Name") as HTMLInputElement;
    fireEvent.change(name, { target: { value: "Riley" } });
    fireEvent.change(screen.getByLabelText("Photo (optional)"), {
      target: { files: [new File(["photo"], "photo.png", { type: "image/png" })] },
    });
    expect(name.matches(":disabled")).toBe(true);
    await act(async () => fail(new Error("Upload interrupted")));
    expect(screen.getByRole("alert").textContent).toContain("Upload interrupted");
    expect(name.matches(":disabled")).toBe(false);
    expect(name.value).toBe("Riley");
    expect((screen.getByRole("button", { name: "Save careers site" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps newer edits unsaved when an earlier save completes", async () => {
    const { save } = openSettings();
    let finish!: (result: client.CareersDesign) => void;
    save.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const headline = await screen.findByLabelText("Headline (optional)") as HTMLInputElement;
    fireEvent.change(headline, { target: { value: "First" } });
    fireEvent.click(screen.getByRole("button", { name: "Save careers site" }));
    fireEvent.change(headline, { target: { value: "Second" } });
    await act(async () => finish(design({ headline: "First" })));
    expect(headline.value).toBe("Second");
    expect(screen.getByText("Unsaved changes")).toBeTruthy();
    expect(screen.queryByText(/Saved\. Your careers site/)).toBeNull();
  });

  it.each(CAREERS_STYLE_TEMPLATES)("previews and saves the $name template without replacing employer content", async template => {
    const content = {
      headline: "Make work better", careers_intro: "Our own introduction.", logo_image_id: "logo", hero_image_id: "hero",
      footer_text: "Our own footer.", website_url: "https://acme.test",
      sections: [{ kind: "jobs" as const, title: "Our roles", body_md: null, items: [], is_visible: true }],
    };
    const { save } = openSettings(design(content));
    fireEvent.click(await screen.findByRole("tab", { name: "Look and feel" }));
    fireEvent.click(screen.getByRole("button", { name: `Use ${template.name} template` }));
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: `Use ${template.name} template` }).getAttribute("aria-pressed")).toBe("true");
    const page = document.querySelector(".designer-preview .careers-page") as HTMLElement;
    expect(page.dataset.theme).toBe(template.style.theme);
    expect(page.dataset.font).toBe(template.style.font);
    expect(page.dataset.buttons).toBe(template.style.button_shape);
    expect(page.style.getPropertyValue("--brand")).toBe(template.style.brand_color);
    expect(page.querySelector(".job-list")?.classList.contains(`layout-${template.style.job_layout}`)).toBe(true);
    expect(preview().getByRole("heading", { name: content.headline })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save careers site" }));
    await screen.findByText("Saved. Your careers site now shows this.");
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ ...content, ...template.style }));
    // Recognition comes from saved fields, including after a reload, not local selection state.
    expect(screen.getByRole("button", { name: `Use ${template.name} template` }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.change(screen.getByLabelText("Brand color (optional)"), { target: { value: "#123456" } });
    expect(screen.getByText(/Custom style\. Choose a template/)).toBeTruthy();
    expect(screen.getByRole("button", { name: `Use ${template.name} template` }).getAttribute("aria-pressed")).toBe("false");
  });

  it("previews the header as it is typed and refuses an insecure logo link", async () => {
    const { save } = openSettings();
    fireEvent.change(await screen.findByLabelText("Headline (optional)"), { target: { value: "Come build with us" } });
    expect(preview().getByRole("heading", { level: 1, name: "Come build with us" })).toBeTruthy();
    // Examples stand in until a job is published.
    expect(preview().getByText("Senior Product Engineer")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Logo link (optional)"), { target: { value: "http://acme.test/logo.png" } });
    expect(screen.getByText("Use an https:// link to an image.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save careers site" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Logo link (optional)"), { target: { value: "https://acme.test/logo.png" } });
    expect(screen.getByText("Unsaved changes")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Save careers site" }));
    expect(await screen.findByText("Saved. Your careers site now shows this.")).toBeTruthy();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      headline: "Come build with us",
      logo_url: "https://acme.test/logo.png",
      // The roles always have a place, first until moved.
      sections: [{ kind: "jobs", title: "Open roles", body_md: null, items: [], is_visible: true }],
    }));
    expect(screen.queryByText("Unsaved changes")).toBeNull();
  });

  it("adds, fills, orders and hides sections, and the preview follows", async () => {
    const { save } = openSettings();
    fireEvent.click(await screen.findByRole("tab", { name: "Sections" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Add a section" })).getByRole("button", { name: "Benefits" }));
    fireEvent.change(screen.getByLabelText("Benefit"), { target: { value: "Four-day week" } });
    fireEvent.change(screen.getByLabelText("Description (optional)"), { target: { value: "Fridays are yours." } });
    fireEvent.click(screen.getByRole("button", { name: "Add a benefit" }));
    expect(screen.getAllByLabelText("Benefit")).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: "Remove this benefit" })[1]!);

    expect(preview().getByRole("heading", { level: 2, name: "Benefits and perks" })).toBeTruthy();
    expect(preview().getByText("Four-day week")).toBeTruthy();

    // Benefits above the roles: the roles now need their own heading.
    fireEvent.click(screen.getByRole("button", { name: "Move Benefits and perks up" }));
    expect(within(screen.getByRole("list", { name: "Sections" })).getAllByRole("listitem").map((row) => row.querySelector("strong")?.textContent))
      .toEqual(["Benefits and perks", "Open roles"]);
    expect(preview().getByRole("heading", { level: 2, name: "Open roles" })).toBeTruthy();

    fireEvent.click(screen.getByLabelText("Hide this section for now"));
    expect(preview().queryByText("Four-day week")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Save careers site" }));
    await screen.findByText("Saved. Your careers site now shows this.");
    expect(save.mock.calls[0]![0].sections).toEqual([
      { kind: "benefits", title: "Benefits and perks", body_md: null, items: [{ heading: "Four-day week", body: "Fridays are yours." }], is_visible: false },
      { kind: "jobs", title: "Open roles", body_md: null, items: [], is_visible: true },
    ]);
  });

  it("shows why the server refused a save", async () => {
    openSettings();
    vi.spyOn(client.api, "saveCareersDesign").mockRejectedValue(new client.ApiError(422, 'Value error, Add at least one entry to "Perks", or remove it.'));
    fireEvent.click(await screen.findByRole("button", { name: "Save careers site" }));
    expect((await screen.findByRole("alert")).textContent).toBe('Add at least one entry to "Perks", or remove it.');
  });

  it("sets the look, and the preview takes it", async () => {
    openSettings();
    fireEvent.click(await screen.findByRole("tab", { name: "Look and feel" }));
    fireEvent.click(screen.getByRole("radio", { name: /Dark/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Classic serif/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Pill/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Grid/ }));
    fireEvent.change(screen.getByLabelText("Brand color (optional)"), { target: { value: "#ffd84d" } });
    expect(screen.getByText(/Too pale for white text/)).toBeTruthy();

    const page = document.querySelector(".designer-preview .careers-page") as HTMLElement;
    expect(page.dataset.theme).toBe("dark");
    expect(page.dataset.font).toBe("serif");
    expect(page.dataset.buttons).toBe("pill");
    expect(page.style.getPropertyValue("--careers-font")).toContain("Charter");
    expect(page.querySelector(".job-list")?.classList.contains("layout-grid")).toBe(true);

    fireEvent.change(screen.getByLabelText("Brand color (optional)"), { target: { value: "blue" } });
    expect(screen.getByText("Use a color like #1a7f5a.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save careers site" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the DNS records for a saved domain and checks them", async () => {
    openSettings(design({
      custom_domain: "jobs.acme.test",
      domain: { domain: "jobs.acme.test", record_name: "_ats-verification.jobs.acme.test", record_value: "ats-verification=abc", points_to: "ats.example.test", verified_at: null },
    }));
    fireEvent.click(await screen.findByRole("tab", { name: "Links and search" }));
    expect(screen.getByText("Waiting for DNS")).toBeTruthy();
    expect(screen.getByText("ats-verification=abc")).toBeTruthy();
    expect(screen.getByText("ats.example.test")).toBeTruthy();

    vi.spyOn(client.api, "verifyCareersDomain").mockResolvedValue(design({
      custom_domain: "jobs.acme.test",
      domain: { domain: "jobs.acme.test", record_name: "_ats-verification.jobs.acme.test", record_value: "ats-verification=abc", points_to: "ats.example.test", verified_at: "2026-09-25T10:00:00Z" },
    }));
    fireEvent.click(screen.getByRole("button", { name: "Check DNS" }));
    expect(await screen.findByText("Verified")).toBeTruthy();

    // A changed domain has no records until it is saved.
    fireEvent.change(screen.getByLabelText("Domain (optional)"), { target: { value: "careers.acme.test" } });
    expect(screen.queryByText("Verified")).toBeNull();
    expect(screen.getByText("Save to see the DNS records for this domain.")).toBeTruthy();
  });
});

describe("the designed careers site", () => {
  const site = (over: Partial<client.CareersSite> = {}): client.CareersSite => ({
    headline: "Build calm software", hero_image_url: "/api/careers/images/hero", accent_color: "#f5b400",
    font: "system", theme: "light", button_shape: "rounded", job_layout: "list", website_url: "https://www.acme.example.test",
    social_links: [{ kind: "linkedin", url: "https://linkedin.example.test/acme" }], footer_text: "An equal opportunity employer.",
    meta_title: "Careers at Acme",
    sections: [
      { kind: "about", title: "Who we are", body_md: "A small **team**.", items: [] },
      { kind: "jobs", title: "Join us", body_md: null, items: [] },
      { kind: "faq", title: "Questions", body_md: null, items: [{ heading: "Remote?", subheading: null, body: "Anywhere in Europe.", image_url: null }] },
      { kind: "team", title: "Meet the team", body_md: null, items: [{ heading: "Ada", subheading: "Engineer", body: null, image_url: "/api/careers/images/ada" }] },
    ],
    ...over,
  });

  function openList(value = site()) {
    vi.spyOn(client.api, "careersJobs").mockResolvedValue({
      organization: { name: "Acme", slug: "acme", careers_intro: "We build calm software.", brand_color: "#1a4f8a", logo_url: null, site: value },
      jobs: [job({ job_id: "a", title: "Backend Engineer" })],
    });
    return render(<MemoryRouter initialEntries={["/careers/acme"]}><Routes>
      <Route path="/careers/:slug" element={<CareersList />} />
    </Routes></MemoryRouter>);
  }

  it("draws the header, the sections in order with the roles in place, and the footer", async () => {
    const { container } = openList();
    expect(await screen.findByRole("heading", { level: 1, name: "Build calm software" })).toBeTruthy();
    expect(container.querySelector(".careers-hero-image")?.getAttribute("src")).toBe("/api/careers/images/hero");
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent))
      .toEqual(["Who we are", "Join us", "Questions", "Meet the team"]);
    // The roles sit under their section's heading, with a way to jump to them.
    const roles = screen.getByRole("region", { name: "Join us" });
    expect(within(roles).getByRole("link", { name: "Backend Engineer" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "See open roles" }).getAttribute("href")).toBe("#roles");
    expect(container.querySelector(".job-list")?.classList.contains("layout-list")).toBe(true);
    expect(screen.getByText("Anywhere in Europe.")).toBeTruthy();
    expect(screen.getByText("Engineer")).toBeTruthy();

    const footer = within(screen.getByRole("contentinfo"));
    expect(footer.getByText("An equal opportunity employer.")).toBeTruthy();
    expect(footer.getByRole("link", { name: "acme.example.test" }).getAttribute("href")).toBe("https://www.acme.example.test");
    expect(footer.getByRole("link", { name: "LinkedIn" }).getAttribute("rel")).toBe("noopener noreferrer");
    expect(document.title).toBe("Careers at Acme");
  });

  it("puts the roles first, without a second heading, when no place is chosen", async () => {
    openList(site({ sections: [{ kind: "about", title: "Who we are", body_md: "Hello.", items: [] }] }));
    await screen.findByRole("link", { name: "Backend Engineer" });
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual(["Who we are"]);
    expect(screen.queryByRole("link", { name: "See open roles" })).toBeNull();
  });
});

describe("colours", () => {
  it("keeps links readable on the dark theme and uses the accent only as decoration", () => {
    const navy = brandStyle({ brand_color: "#1a4f8a", site: { accent_color: "#f5b400", font: "serif" } }) as Record<string, string>;
    expect(navy["--accent"]).toBe("#1a4f8a");
    // Navy on a near-black page is unreadable, so dark pages keep their own link colour.
    expect(navy["--link-dark"]).toBeUndefined();
    expect(navy["--highlight"]).toBe("#f5b400");
    expect(navy["--careers-font"]).toContain("Georgia");

    const pale = brandStyle({ brand_color: "#ffd84d" }) as Record<string, string>;
    expect(pale["--accent"]).toBeUndefined();
    expect(pale["--link-dark"]).toBe("#ffd84d");
  });
});

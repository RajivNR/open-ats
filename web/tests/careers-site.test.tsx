import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { CareersList, JobBody, brandStyle, postedAgo } from "../src/pages/Careers";

const job = (over: Partial<client.CareersJob>): client.CareersJob => ({
  job_id: "j", title: "Engineer", reference: "E-1", employment_type: "full_time", is_remote: false,
  locations: [], department: null, salary_min: null, salary_max: null, salary_currency: null,
  salary_interval: null, published_at: "2026-09-18T09:00:00Z", ...over,
});

function openList(path = "/careers/acme") {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/careers/:slug" element={<CareersList />} />
  </Routes></MemoryRouter>);
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client.api, "careersJobs").mockResolvedValue({
    organization: { name: "Acme", slug: "acme", careers_intro: "We build calm software.", brand_color: "#1a4f8a", logo_url: "https://cdn.example.test/acme.png" },
    jobs: [
      job({ job_id: "a", title: "Backend Engineer", department: "Engineering", is_remote: true }),
      job({ job_id: "b", title: "Product Designer", department: "Design", locations: [{ name: "London", city: "London", region: null, country_code: "GB" }] }),
      job({ job_id: "c", title: "Data Engineer", department: "Engineering", locations: [{ name: "Leeds", city: "Leeds", region: null, country_code: "GB" }] }),
    ],
  });
});

const titles = () => within(screen.getByRole("list")).getAllByRole("link").map((link) => link.textContent);

describe("the careers site", () => {
  it("shows the organization's logo and introduction", async () => {
    openList();
    expect((await screen.findByRole("img", { name: "Acme logo" })).getAttribute("src")).toBe("https://cdn.example.test/acme.png");
    expect(screen.getByText("We build calm software.")).toBeTruthy();
  });

  it("has one main landmark holding the roles, for screen readers and the skip link", async () => {
    openList();
    await screen.findByText("Backend Engineer");
    const main = screen.getAllByRole("main");
    expect(main).toHaveLength(1);
    expect(main[0]!.id).toBe("main-content");
    expect(within(main[0]!).getByText("Backend Engineer")).toBeTruthy();
  });

  it("narrows roles by search, department and remote, and clears them", async () => {
    openList();
    await screen.findByText("Backend Engineer");
    expect(screen.getByText("3 roles")).toBeTruthy();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search roles" }), { target: { value: "engineer" } });
    expect(titles()).toEqual(["Backend Engineer", "Data Engineer"]);
    fireEvent.click(screen.getByRole("checkbox", { name: "Remote only" }));
    expect(titles()).toEqual(["Backend Engineer"]);
    expect(screen.getByText(/1 role of 3/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Department" }), { target: { value: "Design" } });
    expect(titles()).toEqual(["Product Designer"]);
  });

  it("starts from filters in the address, so a filtered list can be shared", async () => {
    openList("/careers/acme?location=Leeds%2C%20United%20Kingdom");
    await screen.findByText("Data Engineer");
    expect(titles()).toEqual(["Data Engineer"]);
  });
});

describe("a posting's text", () => {
  it("keeps paragraphs, lists and headings, and never runs markup", () => {
    const { container } = render(<JobBody text={"About the role\r\nLine two\n\n## What you'll do\n- Build things\n- Ship them\n\n<b>not bold</b>"} />);
    expect(container.querySelectorAll("p")).toHaveLength(2);
    expect(container.querySelector("p br")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "What you'll do" })).toBeTruthy();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Build things", "Ship them"]);
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText("<b>not bold</b>")).toBeTruthy();
  });
});

describe("brand colour", () => {
  it("colours buttons and links only when white text on it stays readable", () => {
    expect(brandStyle({ brand_color: "#1a4f8a" })).toMatchObject({ "--brand": "#1a4f8a", "--accent": "#1a4f8a" });
    const pale = brandStyle({ brand_color: "#ffd84d" }) as Record<string, string>;
    expect(pale["--brand"]).toBe("#ffd84d");
    expect(pale["--accent"]).toBeUndefined();
    expect(brandStyle({ brand_color: null })).toBeUndefined();
  });
});

describe("how long ago a role was posted", () => {
  const ago = (days: number) => new Date(Date.now() - days * 86_400_000 - 60_000).toISOString();
  it("reads the same way down the list, however old the role", () => {
    expect([0, 1, 9, 22, 40, 100, 400].map((days) => postedAgo(ago(days)))).toEqual([
      "today", "yesterday", "9 days ago", "3 weeks ago", "5 weeks ago", "3 months ago", "over a year ago",
    ]);
  });
});

describe("the department filter, when departments sit inside each other", () => {
  beforeEach(() => {
    vi.spyOn(client.api, "careersJobs").mockResolvedValue({
      organization: { name: "Acme", slug: "acme", careers_intro: null, brand_color: null, logo_url: null },
      jobs: [
        job({ job_id: "a", title: "Engineering Manager", department: "Engineering", department_path: ["Engineering"] }),
        job({ job_id: "b", title: "Platform Engineer", department: "Platform", department_path: ["Engineering", "Platform"] }),
        job({ job_id: "c", title: "Database Engineer", department: "Databases", department_path: ["Engineering", "Platform", "Databases"] }),
        job({ job_id: "d", title: "Account Executive", department: "Sales", department_path: ["Sales"] }),
      ],
    });
  });

  it("offers the departments as a tree, indented by how deep they sit", async () => {
    openList();
    await screen.findByText("Engineering Manager");
    const options = within(screen.getByRole("combobox", { name: "Department" })).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "All departments", "Engineering", "— Platform", "— — Databases", "Sales",
    ]);
    // The value stays the plain name, so a shared address keeps working.
    expect(options.map((option) => (option as HTMLOptionElement).value))
      .toEqual(["", "Engineering", "Platform", "Databases", "Sales"]);
  });

  it("includes the sub-departments when a department is chosen", async () => {
    openList();
    await screen.findByText("Engineering Manager");
    fireEvent.change(screen.getByRole("combobox", { name: "Department" }), { target: { value: "Engineering" } });
    expect(titles()).toEqual(["Engineering Manager", "Platform Engineer", "Database Engineer"]);

    // Choosing one further in narrows to it and what is inside it.
    fireEvent.change(screen.getByRole("combobox", { name: "Department" }), { target: { value: "Platform" } });
    expect(titles()).toEqual(["Platform Engineer", "Database Engineer"]);
  });

  it("finds the same roles by typing the department a job sits under", async () => {
    openList();
    await screen.findByText("Engineering Manager");
    fireEvent.change(screen.getByRole("searchbox", { name: "Search roles" }), { target: { value: "engineering" } });
    expect(titles()).toEqual(["Engineering Manager", "Platform Engineer", "Database Engineer"]);
  });

  it("keeps a shared address working when a job carries no path", async () => {
    // What a filter shared before the path existed lands on: one name, which
    // is a worse filter than a tree but the one this page always had.
    vi.spyOn(client.api, "careersJobs").mockResolvedValue({
      organization: { name: "Acme", slug: "acme", careers_intro: null, brand_color: null, logo_url: null },
      jobs: [
        job({ job_id: "a", title: "Backend Engineer", department: "Engineering" }),
        job({ job_id: "b", title: "Product Designer", department: "Design" }),
      ],
    });
    openList("/careers/acme?department=Engineering");
    await screen.findByText("Backend Engineer");
    expect(titles()).toEqual(["Backend Engineer"]);
  });
});

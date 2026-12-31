import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { CareersJobPage, CareersList } from "../src/pages/Careers";
import { NewJob } from "../src/pages/NewJob";
import { COUNTRIES, formatPlace } from "../src/places";


afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const markup = { "@context": "https://schema.org/", "@type": "JobPosting", title: "Engineer" };

function careersJob(over: Partial<client.CareersJobDetail> = {}): client.CareersJobDetail {
  return {
    job_id: "job", title: "Engineer", reference: "ENG-1", employment_type: "full_time", is_remote: false,
    locations: [{ name: "London, GB", city: "London", region: null, country_code: "GB" }],
    department: null, salary_min: null, salary_max: null, salary_currency: null, salary_interval: null,
    published_at: "2026-09-01T00:00:00Z", body_md: "Build things.",
    organization: { name: "Acme", slug: "acme" }, ai_notice: null, structured_data: markup, ...over,
  };
}

function jsonLd(): HTMLScriptElement[] {
  return Array.from(document.head.querySelectorAll<HTMLScriptElement>('script[type="application/ld+json"]'));
}

function renderJobPage() {
  return render(
    <MemoryRouter initialEntries={["/careers/acme/jobs/job"]}>
      <Routes><Route path="/careers/:slug/jobs/:jobId" element={<CareersJobPage />} /></Routes>
    </MemoryRouter>,
  );
}

describe("Google for Jobs markup", () => {
  it("puts the API's JobPosting in the head and takes it away on leaving", async () => {
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob());
    const view = renderJobPage();
    await screen.findByRole("heading", { name: "Engineer" });
    await waitFor(() => expect(jsonLd()).toHaveLength(1));
    expect(JSON.parse(jsonLd()[0]!.textContent!)).toEqual(markup);
    view.unmount();
    expect(jsonLd()).toHaveLength(0);
  });

  it("takes over the markup the server sent rather than adding a second posting", async () => {
    const sent = document.createElement("script");
    sent.id = "job-posting";
    sent.type = "application/ld+json";
    sent.textContent = JSON.stringify({ ...markup, title: "As sent" });
    document.head.appendChild(sent);
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob());
    const view = renderJobPage();
    await waitFor(() => expect(JSON.parse(jsonLd()[0]!.textContent!)).toEqual(markup));
    expect(jsonLd()).toHaveLength(1);
    view.unmount();
    expect(jsonLd()).toHaveLength(0);
  });

  it("removes server markup the API no longer has", async () => {
    const sent = document.createElement("script");
    sent.id = "job-posting";
    sent.type = "application/ld+json";
    sent.textContent = JSON.stringify(markup);
    document.head.appendChild(sent);
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob({ structured_data: null }));
    renderJobPage();
    await screen.findByRole("heading", { name: "Engineer" });
    await waitFor(() => expect(jsonLd()).toHaveLength(0));
  });

  it("adds nothing when the API has no markup for the job", async () => {
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob({ structured_data: null }));
    renderJobPage();
    await screen.findByRole("heading", { name: "Engineer" });
    expect(jsonLd()).toHaveLength(0);
  });

  it("keeps a description that tries to close the script tag inside it", async () => {
    const hostile = { ...markup, description: "<p>&lt;/script&gt;</p></script><img src=x>" };
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob({ structured_data: hostile }));
    renderJobPage();
    await waitFor(() => expect(jsonLd()).toHaveLength(1));
    expect(JSON.parse(jsonLd()[0]!.textContent!)).toEqual(hostile);
    expect(document.head.querySelector("img")).toBeNull();
  });
});

describe("places", () => {
  it("names countries rather than showing codes", async () => {
    expect(formatPlace({ city: "London", region: "England", country_code: "GB" })).toBe("London, England, United Kingdom");
    expect(formatPlace({ name: "Head office", city: null, region: null, country_code: null })).toBe("Head office");
    expect(COUNTRIES.find((c) => c.code === "DE")?.name).toBe("Germany");
    expect(COUNTRIES.some((c) => ["EU", "UN", "ZZ", "UK"].includes(c.code))).toBe(false);

    vi.spyOn(client.api, "careersJobs").mockResolvedValue({
      organization: { name: "Acme", slug: "acme" },
      jobs: [careersJob({ is_remote: true, locations: [{ name: "DE", city: null, region: null, country_code: "DE" }] })],
    });
    render(<MemoryRouter initialEntries={["/careers/acme"]}>
      <Routes><Route path="/careers/:slug" element={<CareersList />} /></Routes></MemoryRouter>);
    expect(await screen.findByText(/Remote · Germany/)).toBeTruthy();
  });
});

describe("job locations on creation", () => {
  function renderForm() {
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({
      departments: [], employment_types: ["full_time"], has_careers_channel: true, pipeline_templates: [],
    });
    const create = vi.spyOn(client.api, "createJob").mockResolvedValue({ job_id: "new" } as client.JobDetail);
    render(<MemoryRouter><NewJob /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "ENG-2" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Engineer" } });
    // Locations are on the last of the three steps.
    fireEvent.click(screen.getByRole("button", { name: "Next: Description" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Pay and location" }));
    return create;
  }

  it("sends an office location with its country", async () => {
    const create = renderForm();
    fireEvent.change(screen.getByLabelText("City"), { target: { value: " Leeds " } });
    expect(screen.getByRole("alert").textContent).toMatch(/country/);
    expect((screen.getByRole("button", { name: "Create draft job" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(screen.getByLabelText("Country"), { target: { value: "GB" } });
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0].locations).toEqual([{ city: "Leeds", region: null, country_code: "GB" }]);
  });

  it("asks a remote job for countries only, and sends nothing for an untouched row", async () => {
    const create = renderForm();
    fireEvent.click(screen.getByLabelText("Remote"));
    expect(screen.queryByLabelText("City")).toBeNull();
    fireEvent.change(screen.getByLabelText("Country"), { target: { value: "DE" } });
    fireEvent.click(screen.getByRole("button", { name: "Add a country" }));
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({
      is_remote: true, locations: [{ city: null, region: null, country_code: "DE" }],
    });
  });

  it("names a hiring manager from the team, hiring managers first", async () => {
    vi.spyOn(client.api, "members").mockResolvedValue([
      { user_id: "ann", full_name: "Ann Admin", email: "ann@example.test", role: "admin" },
      { user_id: "ivy", full_name: "Ivy Interviewer", email: "ivy@example.test", role: "interviewer" },
      { user_id: "hal", full_name: "Hal Manager", email: "hal@example.test", role: "hiring_manager" },
    ]);
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({
      departments: [], employment_types: ["full_time"], has_careers_channel: true, pipeline_templates: [],
    });
    const create = vi.spyOn(client.api, "createJob").mockResolvedValue({ job_id: "new" } as client.JobDetail);
    render(<MemoryRouter><NewJob /></MemoryRouter>);
    const picker = await screen.findByLabelText("Hiring manager (optional)");
    expect([...picker.querySelectorAll("option")].map((o) => o.textContent)).toEqual([
      "Not set", "Hal Manager (hiring manager)", "Ann Admin (admin)"]);
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "ENG-3" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Engineer" } });
    fireEvent.change(picker, { target: { value: "hal" } });
    fireEvent.click(screen.getByRole("button", { name: "Next: Description" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Pay and location" }));
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0].hiring_manager_id).toBe("hal");
  });
});

describe("naming a department while creating a job", () => {
  function renderBasics(departments: client.JobOptions["departments"] = []) {
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({
      departments, employment_types: ["full_time"], has_careers_channel: true, pipeline_templates: [],
    });
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    const create = vi.spyOn(client.api, "createJob").mockResolvedValue({ job_id: "new" } as client.JobDetail);
    render(<MemoryRouter><NewJob /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "N-1" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Staff Nurse" } });
    return create;
  }

  async function create(payload: () => void) {
    payload();
    fireEvent.click(screen.getByRole("button", { name: "Next: Description" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Pay and location" }));
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
  }

  it("sends a name for a department the workspace does not have", async () => {
    const created = renderBasics([{ id: "d1", name: "Engineering", parent_id: null }]);
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "new" } });
    await create(() => {
      fireEvent.change(screen.getByLabelText("New department name"), { target: { value: " Clinical " } });
    });
    await waitFor(() => expect(created).toHaveBeenCalled());
    const sent = created.mock.calls[0]![0];
    expect(sent.department_name).toBe("Clinical");
    expect(sent.department_id).toBeNull();
  });

  it("will not create the job until the new department is named", async () => {
    renderBasics();
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "new" } });
    // An unfinished sentence, not a job filed under nothing by accident.
    expect((screen.getByRole("button", { name: "Next: Description" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("New department name"), { target: { value: "Clinical" } });
    expect((screen.getByRole("button", { name: "Next: Description" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("sends the identifier, and no name, for a department chosen from the list", async () => {
    const created = renderBasics([{ id: "d1", name: "Engineering", parent_id: null }]);
    // The list is read from the API, so it is there to choose from only once
    // that answer has arrived.
    await screen.findByRole("option", { name: "Engineering" });
    await create(() => {
      fireEvent.change(screen.getByLabelText("Department"), { target: { value: "d1" } });
    });
    await waitFor(() => expect(created).toHaveBeenCalled());
    const sent = created.mock.calls[0]![0];
    expect(sent.department_id).toBe("d1");
    expect(sent.department_name).toBeNull();
    expect(screen.queryByLabelText("New department name")).toBeNull();
  });
});

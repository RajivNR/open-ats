import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { approvalsApi } from "../src/components/RequisitionApproval";
import { JobPage, nextReference } from "../src/pages/Jobs";

let role = "recruiter";
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role, org_id: "org", email: "me@example.test", full_name: "Me" }, refresh: vi.fn() }),
}));

const detail = (over: Partial<client.JobDetail> = {}): client.JobDetail => ({
  job_id: "job", reference: "ENG-1", title: "Engineer", status: "open", department: null,
  employment_type: "full_time", openings: 1, is_remote: false, is_confidential: false, is_published: true,
  active_applications: 4, opened_at: "2026-09-01T00:00:00Z", created_at: "2026-09-01T00:00:00Z",
  description_md: null, requirements_md: null, salary_min: null, salary_max: null, salary_currency: null,
  salary_interval: null, locations: [], stages: ["Applied"], posting_body_md: "Build things", can_manage: true,
  copied_from: null, ...over,
});

const summary = (reference: string) => ({ ...detail({ reference }), job_id: reference });

beforeEach(() => {
  role = "recruiter";
  vi.spyOn(client.api, "jobOptions").mockResolvedValue({ departments: [], pipeline_templates: [], employment_types: [], has_careers_channel: true });
  vi.spyOn(approvalsApi, "job").mockResolvedValue({
    require_approval: false, default_approvers: [], approved: false, rounds: [],
    can_submit: false, can_withdraw: false, can_decide: false,
  });
});

function renderSettings() {
  return render(<MemoryRouter initialEntries={["/jobs/job/settings"]}>
    <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);
}

describe("the next free reference", () => {
  it("counts on from a number and keeps its padding", () => {
    expect(nextReference("ENG-009", [])).toBe("ENG-010");
    expect(nextReference("ENG-1", ["ENG-1", "eng-2"])).toBe("ENG-3");
  });

  it("numbers a reference that has none", () => {
    expect(nextReference("SALES", ["SALES"])).toBe("SALES-2");
    expect(nextReference("SALES", ["SALES", "SALES-2"])).toBe("SALES-3");
  });
});

describe("duplicating a job", () => {
  it("suggests a free reference, sends the choice and opens the copy", async () => {
    const copy = detail({
      job_id: "copy", reference: "ENG-3", title: "Senior Engineer", status: "draft", is_published: false,
      active_applications: 0, copied_from: { job_id: "job", reference: "ENG-1", title: "Engineer" },
    });
    vi.spyOn(client.api, "job").mockImplementation(async (id: string) => (id === "copy" ? copy : detail()));
    vi.spyOn(client.api, "jobs").mockResolvedValue([summary("ENG-1"), summary("ENG-2")]);
    const duplicate = vi.spyOn(client.api, "duplicateJob").mockResolvedValue(copy);
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Duplicate job" }));
    const reference = await screen.findByLabelText("Reference for the copy");
    expect((reference as HTMLInputElement).value).toBe("ENG-3");
    expect(screen.getByText(/needs its own approval before it opens/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Title for the copy"), { target: { value: "Senior Engineer" } });
    fireEvent.click(screen.getByRole("button", { name: "Create the copy" }));

    await waitFor(() => expect(duplicate).toHaveBeenCalledWith("job", { reference: "ENG-3", title: "Senior Engineer" }));
    expect(await screen.findByRole("heading", { name: "Senior Engineer" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "ENG-1" }).getAttribute("href")).toBe("/jobs/job/settings");
    expect(screen.queryByLabelText("Reference for the copy")).toBeNull();
  });

  it("shows why the server refused, and keeps the form", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(detail());
    vi.spyOn(client.api, "jobs").mockResolvedValue([summary("ENG-1")]);
    vi.spyOn(client.api, "duplicateJob").mockRejectedValue(
      new client.ApiError(409, "A requisition already uses the reference 'ENG-2'."),
    );
    renderSettings();
    fireEvent.click(await screen.findByRole("button", { name: "Duplicate job" }));
    fireEvent.click(await screen.findByRole("button", { name: "Create the copy" }));
    expect(await screen.findByText("A requisition already uses the reference 'ENG-2'.")).toBeTruthy();
    expect(screen.getByLabelText("Reference for the copy")).toBeTruthy();
  });

  it("is not offered to someone who cannot create jobs", async () => {
    role = "interviewer";
    vi.spyOn(client.api, "job").mockResolvedValue(detail({ can_manage: false }));
    renderSettings();
    await screen.findByRole("heading", { name: "Engineer" });
    expect(screen.queryByRole("button", { name: "Duplicate job" })).toBeNull();
  });
});

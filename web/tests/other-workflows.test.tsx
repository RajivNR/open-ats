// The workflows around the hiring journey: telling a candidate they are not going
// further, writing from a template, and reaching out to a whole talent pool.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { outreachApi } from "../src/api/outreach";
import { workflows } from "../src/api/workflows";
import { ApplicationWorkflows } from "../src/components/ApplicationWorkflows";
import { TalentPoolsPage, poolsApi } from "../src/pages/TalentPools";
import { fillTemplate } from "../src/templates";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" }, refresh: vi.fn() }),
  useIdentity: () => ({ user_id: "user", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

const rejection = { id: "t", name: "Not progressing", kind: "rejection",
  subject: "Your application for {{job_title}}", body_md: "Hello {{candidate_first_name}},\nNot this time.\n{{organization_name}}" };

beforeEach(() => {
  vi.spyOn(client.api, "organizations").mockResolvedValue([{ org_id: "org", org_name: "Dev Co", org_slug: "dev", role: "recruiter" }] as never);
});
afterEach(() => vi.restoreAllMocks());

describe("filling a template", () => {
  it("writes who and what in place of the braces, and leaves anything unknown as written", () => {
    expect(fillTemplate("Hello {{candidate_first_name}} at {{organization_name}}, {{mystery}}",
      { candidate_first_name: "Tom", organization_name: "Dev Co" })).toBe("Hello Tom at Dev Co, {{mystery}}");
  });
});

describe("rejecting from a profile", () => {
  it("can tell the candidate too, from the rejection template filled in for them", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client.api, "job").mockResolvedValue({ salary_currency: null, salary_interval: null } as never);
    vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", cards: [], can_manage: true, columns: [
      { job_stage_id: "s1", stage_name: "Applied", is_terminal: false }, { job_stage_id: "s2", stage_name: "Hired", is_terminal: true },
    ] } as never);
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([{ id: "gap", code: "gap", label: "Skills gap", description: null, category: "rejection", requires_note: false }] as never);
    vi.spyOn(workflows, "offers").mockResolvedValue([]);
    vi.spyOn(client, "request").mockImplementation(async (path: string) => (path === "/email-templates" ? [rejection] : []) as never);
    const reject = vi.spyOn(client.api, "reject").mockResolvedValue(undefined as never);
    const send = vi.spyOn(client.api, "sendMessage").mockResolvedValue({} as never);
    const profile = {
      can_edit: true, can_message: true,
      candidate: { id: "omar", first_name: "Omar", last_name: "Haddad", preferred_name: null },
      emails: [{ id: "e", email: "omar@example.test", is_primary: true, verified_at: null }],
      applications: [{ application_id: "app", job_id: "job", job_title: "Platform Engineer", job_reference: "P-1",
        status: "active", stage_name: "Applied", applied_at: "2026-09-01T00:00:00Z", can_manage: true }],
    } as unknown as client.Profile;
    render(<MemoryRouter><ApplicationWorkflows profile={profile} onChanged={vi.fn().mockResolvedValue(undefined)} /></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    const tell = await within(dialog).findByLabelText(/Email Omar that this application is not going further/);
    expect((tell as HTMLInputElement).checked).toBe(true);
    fireEvent.click(await within(dialog).findByText("Skills gap"));
    fireEvent.click(within(dialog).getByRole("button", { name: /Reject/ }));

    await waitFor(() => expect(send).toHaveBeenCalledWith("omar", {
      to: ["omar@example.test"], subject: "Your application for Platform Engineer",
      body_text: "Hello Omar,\nNot this time.\nDev Co",
    }));
    expect(reject).toHaveBeenCalledWith("app", "gap", "");
  });
});

describe("a talent pool", () => {
  it("starts everyone on a sequence and names who could not be", async () => {
    vi.spyOn(poolsApi, "read").mockResolvedValue({ id: "pool", name: "Leads", description: null, members: [
      { candidate_id: "a", name: "Ana", note: null, headline: null, city: null, skills: [], active_applications: 0, added_at: "2026-09-01T00:00:00Z", added_by: null },
      { candidate_id: "b", name: "Ben", note: null, headline: null, city: null, skills: [], active_applications: 1, added_at: "2026-09-01T00:00:00Z", added_by: null },
    ] } as never);
    vi.spyOn(client.api, "jobs").mockResolvedValue([]);
    vi.spyOn(outreachApi, "sequences").mockResolvedValue([{ id: "seq", name: "Autumn", is_active: true, names_job: false, steps: [], active_people: 0 }] as never);
    const start = vi.spyOn(outreachApi, "start").mockImplementation(async (candidate: string) => {
      if (candidate === "b") throw new client.ApiError(409, "They are already in the hiring process for Engineer.");
      return {} as never;
    });
    render(<MemoryRouter initialEntries={["/talent-pools/pool"]}><Routes><Route path="/talent-pools/:poolId" element={<TalentPoolsPage />} /></Routes></MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: "Start outreach" }));
    const form = await screen.findByRole("form", { name: "Start outreach for this pool" });
    await waitFor(() => expect(within(form).getAllByRole("option").length).toBe(2));
    fireEvent.change(within(form).getByLabelText("Sequence"), { target: { value: "seq" } });
    fireEvent.click(within(form).getByRole("button", { name: "Start 2 people" }));

    expect((await within(form).findByRole("alert")).textContent).toBe(
      "Started 1 person on Autumn. Not started: Ben: They are already in the hiring process for Engineer.");
    expect(start).toHaveBeenCalledTimes(2);
  });
});

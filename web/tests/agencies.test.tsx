import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../src/api/client";
import { agencies, agencyPortal, type Agency, type AgencyOverview } from "../src/api/agencies";
import { AuthProvider } from "../src/auth";
import { AgencyHome, AgencySignIn } from "../src/components/AgencyPortal";
import { AgenciesPage } from "../src/pages/Agencies";

const agency: Agency = {
  id: "a1", name: "Talent Bridge", terms: "18% of first-year pay", is_active: true, submissions: 3, hires: 1,
  contacts: [{ id: "k1", email: "rhea@talentbridge.test", full_name: "Rhea Nair", is_active: true, last_seen_at: null }],
  jobs: [{ job_id: "j1", title: "Engineer", reference: "ENG-1", status: "open" }],
};

const overview: AgencyOverview = {
  organization_name: "Dev Co", organization_slug: "dev", agency_name: "Talent Bridge", contact_name: "Rhea Nair",
  email: "rhea@talentbridge.test",
  jobs: [{ job_id: "j1", title: "Engineer", reference: "ENG-1", department: "Platform", is_remote: true,
    employment_type: "full_time", locations: ["Bengaluru"], description_md: "Build things." }],
  submissions: [
    { submission_id: "s1", job_id: "j1", job_title: "Engineer", candidate_name: "Grace Hopper", submitted_by: "Rhea Nair",
      submitted_at: "2026-11-10T09:00:00Z", progress: "in_process" },
    { submission_id: "s2", job_id: "j1", job_title: "Engineer", candidate_name: "Ada Lovelace", submitted_by: "Rhea Nair",
      submitted_at: "2026-11-09T09:00:00Z", progress: "already_on_role" },
  ],
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Not signed in."));
  vi.spyOn(api, "organizations").mockResolvedValue([]);
  vi.spyOn(api, "jobs").mockResolvedValue([
    { job_id: "j1", title: "Engineer", reference: "ENG-1", status: "open" },
    { job_id: "j2", title: "Designer", reference: "DES-1", status: "open" },
    { job_id: "j3", title: "Closed role", reference: "OLD-1", status: "closed" },
  ] as Awaited<ReturnType<typeof api.jobs>>);
});

const team = () => render(<AuthProvider><MemoryRouter><AgenciesPage /></MemoryRouter></AuthProvider>);

describe("the team's agencies", () => {
  it("starts from an empty state and adds an agency", async () => {
    vi.spyOn(agencies, "list").mockResolvedValue([]);
    const add = vi.spyOn(agencies, "add").mockResolvedValue({ ...agency, contacts: [], jobs: [], submissions: 0, hires: 0 });
    team();
    expect(await screen.findByText("No agencies yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add an agency" }));
    fireEvent.change(screen.getByLabelText("Agency name"), { target: { value: " Talent Bridge " } });
    fireEvent.click(screen.getByRole("button", { name: "Add agency" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("Talent Bridge", ""));
    const panel = await screen.findByRole("region", { name: "Talent Bridge" });
    expect(within(panel).getByText(/Nobody yet/)).toBeTruthy();
  });

  it("invites a contact, gives and takes away roles, and keeps the list in one order", async () => {
    vi.spyOn(agencies, "list").mockResolvedValue([agency]);
    const invite = vi.spyOn(agencies, "invite").mockResolvedValue({ email: "rhea@talentbridge.test", expires_at: "2026-11-15T09:00:00Z" });
    const setJobs = vi.spyOn(agencies, "setJobs").mockResolvedValue({
      ...agency, jobs: [...agency.jobs, { job_id: "j2", title: "Designer", reference: "DES-1", status: "open" }],
    });
    team();
    const panel = await screen.findByRole("region", { name: "Talent Bridge" });
    expect(within(panel).getByText("3 submitted · 1 hired")).toBeTruthy();
    expect(within(panel).getByText(/Has not signed in yet/)).toBeTruthy();

    fireEvent.click(within(panel).getByRole("button", { name: /^Invite\s*Rhea Nair$/ }));
    expect(await within(panel).findByText(/Invitation emailed to rhea@talentbridge.test/)).toBeTruthy();
    expect(invite).toHaveBeenCalledWith("a1", "k1");

    // Open roles only, alphabetical, with the one already given ticked.
    const roles = await waitFor(() => {
      const boxes = within(panel).getAllByRole("checkbox") as HTMLInputElement[];
      expect(boxes).toHaveLength(2);
      return boxes;
    });
    expect(roles.map(box => box.checked)).toEqual([false, true]);
    fireEvent.click(roles[0]!);
    await waitFor(() => expect(setJobs).toHaveBeenCalledWith("a1", ["j1", "j2"]));
    await waitFor(() => expect((within(panel).getAllByRole("checkbox") as HTMLInputElement[]).map(box => box.checked)).toEqual([true, true]));
  });

  it("says why something was refused", async () => {
    vi.spyOn(agencies, "list").mockResolvedValue([agency]);
    vi.spyOn(agencies, "addContact").mockRejectedValue(new ApiError(409, "That address is already a contact, here or at another agency."));
    team();
    const panel = await screen.findByRole("region", { name: "Talent Bridge" });
    fireEvent.change(within(panel).getByLabelText("Name"), { target: { value: "Omar" } });
    fireEvent.change(within(panel).getByLabelText("Work email"), { target: { value: "rhea@talentbridge.test" } });
    fireEvent.click(within(panel).getByRole("button", { name: "Add contact" }));
    expect((await within(panel).findByRole("alert")).textContent).toBe("That address is already a contact, here or at another agency.");
  });

  it("lists what agencies sent, marking people the team already had", async () => {
    vi.spyOn(agencies, "received").mockResolvedValue([
      { submission_id: "s1", agency_id: "a1", agency_name: "Talent Bridge", contact_name: "Rhea Nair", candidate_id: "c1",
        candidate_name: "Grace Hopper", job_id: "j1", job_title: "Engineer", application_status: "active", stage_name: "Phone screen",
        note: "Two months' notice", already_on_role: false, known_before: true, submitted_at: "2026-11-10T09:00:00Z" },
      { submission_id: "s2", agency_id: "a1", agency_name: "Talent Bridge", contact_name: null, candidate_id: "c2",
        candidate_name: "Ada Lovelace", job_id: "j1", job_title: null, application_status: null, stage_name: null,
        note: null, already_on_role: true, known_before: true, submitted_at: "2026-11-09T09:00:00Z" },
    ]);
    render(<AuthProvider><MemoryRouter initialEntries={["/agencies?tab=received"]}><AgenciesPage /></MemoryRouter></AuthProvider>);
    const table = await screen.findByRole("table");
    expect(within(table).getByRole("link", { name: "Grace Hopper" }).getAttribute("href")).toBe("/candidates/c1");
    expect(within(table).getByText("You already had a record for this person.")).toBeTruthy();
    expect(within(table).getByText("Already on this role when submitted")).toBeTruthy();
    expect(within(table).getByText("A role you cannot view")).toBeTruthy();
  });
});

describe("the agency portal", () => {
  it("emails a link without saying whether the address is known", async () => {
    vi.spyOn(agencyPortal, "organization").mockResolvedValue({ name: "Dev Co", brand: null });
    vi.spyOn(agencyPortal, "me").mockRejectedValue(new ApiError(401, "Sign in to the agency portal."));
    const ask = vi.spyOn(agencyPortal, "requestLink").mockResolvedValue({ message: "If that address is registered with us as an agency contact, we have emailed it a link." });
    render(<MemoryRouter initialEntries={["/agency/dev"]}><Routes><Route path="/agency/:slug" element={<AgencySignIn />} /></Routes></MemoryRouter>);
    expect(await screen.findByText(/For recruitment agencies working with Dev Co/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Work email"), { target: { value: "rhea@talentbridge.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Email me a link" }));
    expect(await screen.findByText(/If that address is registered/)).toBeTruthy();
    expect(ask).toHaveBeenCalledWith("dev", "rhea@talentbridge.test");
  });

  it("shows the agency's roles and the broad outcome of each submission, and nothing else", async () => {
    vi.spyOn(agencyPortal, "me").mockResolvedValue(overview);
    vi.spyOn(agencyPortal, "organization").mockResolvedValue({ name: "Dev Co", brand: null });
    render(<MemoryRouter><AgencyHome /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Talent Bridge" })).toBeTruthy();
    expect(screen.getByText("ENG-1 · Platform · Bengaluru · Remote")).toBeTruthy();
    const mine = screen.getByRole("region", { name: "People you have submitted" });
    expect(within(mine).getByText("In process")).toBeTruthy();
    expect(within(mine).getByText("Already being considered")).toBeTruthy();
    expect(within(mine).getByText(/Dev Co was already considering this person/)).toBeTruthy();
  });

  it("refuses to submit until the person agreed, then says what happened", async () => {
    vi.spyOn(agencyPortal, "me").mockResolvedValue({ ...overview, submissions: [] });
    vi.spyOn(agencyPortal, "organization").mockResolvedValue({ name: "Dev Co", brand: null });
    const submit = vi.spyOn(agencyPortal, "submit").mockResolvedValue({ submission_id: "new", created: true, already_on_role: false, overview });
    const attach = vi.spyOn(agencyPortal, "attachResume").mockRejectedValue(new ApiError(415, "That file is not a PDF, DOCX or text document."));
    render(<MemoryRouter><AgencyHome /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: /^Submit someone\s*for Engineer$/ }));
    fireEvent.change(screen.getByLabelText("First name"), { target: { value: " Grace " } });
    fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Hopper" } });
    fireEvent.change(screen.getByLabelText("Their email"), { target: { value: "grace@example.test" } });
    const file = new File(["cv"], "grace.pdf", { type: "application/pdf" });
    fireEvent.change(screen.getByLabelText("Resume (optional)"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Check with them first, then tick the box to confirm they agreed.");
    expect(submit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith({
      job_id: "j1", first_name: "Grace", last_name: "Hopper", email: "grace@example.test", phone: null,
      linkedin_url: null, note: null, candidate_agreed: true,
    }));
    expect(attach).toHaveBeenCalledWith("new", file);
    expect(await screen.findByText(/Grace Hopper has been submitted for Engineer\. Their resume was not attached/)).toBeTruthy();
  });

  it("tells an agency when the person was already being considered", async () => {
    vi.spyOn(agencyPortal, "me").mockResolvedValue({ ...overview, submissions: [] });
    vi.spyOn(agencyPortal, "organization").mockResolvedValue({ name: "Dev Co", brand: null });
    vi.spyOn(agencyPortal, "submit").mockResolvedValue({ submission_id: "s2", created: true, already_on_role: true, overview });
    render(<MemoryRouter><AgencyHome /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: /^Submit someone\s*for Engineer$/ }));
    fireEvent.change(screen.getByLabelText("First name"), { target: { value: "Ada" } });
    fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Lovelace" } });
    fireEvent.change(screen.getByLabelText("Their email"), { target: { value: "ada@example.test" } });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(await screen.findByText(/Dev Co was already considering Ada Lovelace for Engineer, so they are not recorded as introduced by you/)).toBeTruthy();
  });

  it("says the session ended rather than showing a sign-in form for the workspace", async () => {
    vi.spyOn(agencyPortal, "me").mockRejectedValue(new ApiError(401, "Sign in to the agency portal again."));
    render(<MemoryRouter><AgencyHome /></MemoryRouter>);
    expect(await screen.findByText(/Your session has ended/)).toBeTruthy();
  });
});

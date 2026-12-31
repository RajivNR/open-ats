import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { InterviewsSection } from "../src/components/Interviews";
import { ProfileManagement } from "../src/components/ProfileManagement";
import { AccountPage } from "../src/pages/Account";
import { CandidateProfile } from "../src/pages/CandidateProfile";
import { CareersList } from "../src/pages/Careers";
import { JobList, JobPage } from "../src/pages/Jobs";
import { NewJob } from "../src/pages/NewJob";
import { importSummary } from "../src/pages/ImportCandidates";
import { formatPay } from "../src/pay";
import { automation } from "../src/api/automation";
import { workflows } from "../src/api/workflows";
import { ApplicationWorkflows } from "../src/components/ApplicationWorkflows";
import { AutomationSettings } from "../src/components/AutomationSettings";
import { formatDateTime } from "../src/dates";

const refresh = vi.fn(async () => {});
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" }, refresh }),
}));


const application = {
  application_id: "application", job_id: "job", job_title: "Engineer", job_reference: "ENG-1",
  status: "active", stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true,
};

function interview(over: Partial<client.InterviewRow> = {}): client.InterviewRow {
  return {
    id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
    title: "Technical discussion", status: "scheduled", scheduled_start: "2026-09-01T09:00:00Z",
    scheduled_end: null, timezone: "UTC", location_text: "Room 4", video_url: "https://meet.example.test/abc",
    cancelled_reason: null, participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false, ...over,
  };
}

function profile(): client.Profile {
  return {
    can_edit: true, can_message: true,
    candidate: { id: "candidate", first_name: "Ada", last_name: "Lovelace", preferred_name: null, headline: null,
      current_title: null, current_company: null, city: null, region: null, country_code: null, redacted_at: null },
    emails: [{ id: "email-1", email: "ada@example.test", is_primary: true, verified_at: null }],
    phones: [{ id: "phone-1", phone: "+44 20 7946 0000", is_primary: false }],
    links: [], work_experience: [], education: [], skills: [], applications: [], documents: [],
    latest_parse: null, unconfirmed: 0,
  } as client.Profile;
}

describe("pay ranges", () => {
  it("reads as a range, a floor, or nothing at all", () => {
    const base = { salary_currency: "GBP", salary_interval: "year" };
    expect(formatPay({ ...base, salary_min: 60000, salary_max: 75000 })).toMatch(/60,000.*75,000 per year/);
    expect(formatPay({ ...base, salary_min: 60000, salary_max: null })).toMatch(/^From .*60,000 per year$/);
    expect(formatPay({ ...base, salary_min: null, salary_max: null })).toBeNull();
    expect(formatPay({ salary_min: 1, salary_max: 2, salary_currency: null, salary_interval: null })).toBeNull();
  });
});

describe("job creation", () => {
  function renderForm() {
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({
      departments: [], employment_types: ["full_time"], has_careers_channel: true,
      pipeline_templates: [{ id: "default", name: "Standard", is_default: true }, { id: "fast", name: "Fast track", is_default: false }],
    });
    return render(<MemoryRouter><NewJob /></MemoryRouter>);
  }

  it("refuses a pay range with no currency before asking the server", async () => {
    const create = vi.spyOn(client.api, "createJob");
    renderForm();
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "ENG-2" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Engineer" } });
    fireEvent.click(screen.getByRole("button", { name: "Next: Description" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Pay and location" }));
    fireEvent.change(screen.getByLabelText("Minimum"), { target: { value: "60000" } });
    expect(screen.getByRole("alert").textContent).toMatch(/currency/);
    expect((screen.getByRole("button", { name: "Create draft job" }) as HTMLButtonElement).disabled).toBe(true);
    expect(create).not.toHaveBeenCalled();
  });

  it("walks through three steps and only moves on once the basics are filled", () => {
    renderForm();
    const next = screen.getByRole("button", { name: "Next: Description" }) as HTMLButtonElement;
    expect(next.disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Create draft job" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "ENG-2" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Engineer" } });
    fireEvent.click(next);
    expect(within(screen.getByRole("list", { name: "Steps" })).getByRole("button", { name: /Description/ }).getAttribute("aria-current")).toBe("step");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Engineer");
  });

  it("sends pay, requirements and the chosen pipeline", async () => {
    const create = vi.spyOn(client.api, "createJob").mockResolvedValue({ job_id: "new" } as client.JobDetail);
    renderForm();
    fireEvent.change(await screen.findByLabelText("Hiring pipeline"), { target: { value: "fast" } });
    fireEvent.change(screen.getByLabelText("Reference"), { target: { value: "ENG-2" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Engineer" } });
    fireEvent.change(screen.getByLabelText("Requirements"), { target: { value: "Five years of Python" } });
    fireEvent.change(screen.getByLabelText("Minimum"), { target: { value: "60000" } });
    fireEvent.change(screen.getByLabelText("Maximum"), { target: { value: "75000" } });
    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: "gbp" } });
    fireEvent.click(screen.getByRole("button", { name: "Next: Description" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Pay and location" }));
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({
      pipeline_template_id: "fast", requirements_md: "Five years of Python",
      salary_min: 60000, salary_max: 75000, salary_currency: "GBP", salary_interval: "year",
    });
  });
});

describe("job details", () => {
  const detail = (over: Partial<client.JobDetail> = {}): client.JobDetail => ({
    job_id: "job", reference: "ENG-1", title: "Engineer", status: "open", department: null,
    employment_type: "full_time", openings: 1, is_remote: false, is_confidential: false, is_published: true,
    active_applications: 0, opened_at: "2026-09-01T00:00:00Z", created_at: "2026-09-01T00:00:00Z",
    description_md: null, requirements_md: null, salary_min: 60000, salary_max: 75000, salary_currency: "GBP",
    salary_interval: "year", locations: [], stages: ["Applied"], posting_body_md: "Build things", can_manage: true, ...over,
  });

  function renderSettings() {
    return render(<MemoryRouter initialEntries={["/jobs/job/settings"]}>
      <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);
  }

  it("changes pay on a posted job", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(detail());
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail({ salary_max: 80000 }));
    renderSettings();
    const maximum = await screen.findByLabelText("Maximum");
    expect((maximum as HTMLInputElement).value).toBe("75000");
    expect(screen.getByText("The careers site shows pay changes as soon as they are saved.")).toBeTruthy();
    fireEvent.change(maximum, { target: { value: "80000" } });
    fireEvent.click(screen.getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(amend).toHaveBeenCalled());
    expect(amend.mock.calls[0]![1]).toMatchObject({
      salary_min: 60000, salary_max: 80000, salary_currency: "GBP", salary_interval: "year",
    });
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });

  it("sets an experience range, and refuses one that runs backwards", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(detail());
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail({ experience_min_years: 3, experience_max_years: 6 }));
    renderSettings();
    fireEvent.change(await screen.findByLabelText("Fewest"), { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("Most"), { target: { value: "6" } });
    expect(screen.getByText("The fewest years cannot be more than the most.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save details" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Fewest"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(amend).toHaveBeenCalled());
    expect(amend.mock.calls[0]![1]).toMatchObject({ experience_min_years: 3, experience_max_years: 6 });
    expect(amend.mock.calls[0]![1]).not.toHaveProperty("salary_max");
  });

  it("leaves pay out of a save that did not touch it, and clears it when emptied", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(detail());
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail({ title: "Senior Engineer" }));
    renderSettings();
    fireEvent.change(await screen.findByLabelText("Title"), { target: { value: "Senior Engineer" } });
    fireEvent.click(screen.getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(amend).toHaveBeenCalledTimes(1));
    expect(amend.mock.calls[0]![1]).not.toHaveProperty("salary_max");

    amend.mockResolvedValue(detail({ title: "Senior Engineer", salary_min: null, salary_max: null, salary_currency: null, salary_interval: null }));
    fireEvent.change(screen.getByLabelText("Minimum"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Maximum"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(amend).toHaveBeenCalledTimes(2));
    expect(amend.mock.calls[1]![1]).toMatchObject({ salary_min: null, salary_max: null, salary_currency: null, salary_interval: null });
  });
});

describe("careers site", () => {
  it("lists pay alongside each role", async () => {
    vi.spyOn(client.api, "careersJobs").mockResolvedValue({
      organization: { name: "Acme", slug: "acme" },
      jobs: [{ job_id: "job", title: "Engineer", reference: "ENG-1", employment_type: "full_time", is_remote: true,
        locations: [], department: null, salary_min: 60000, salary_max: 75000, salary_currency: "GBP",
        salary_interval: "year", published_at: "2026-09-01T00:00:00Z" }],
    } as client.CareersJobList);
    render(<MemoryRouter initialEntries={["/careers/acme"]}>
      <Routes><Route path="/careers/:slug" element={<CareersList />} /></Routes></MemoryRouter>);
    expect(await screen.findByText(/Full-time · Remote · .*60,000.*75,000 per year/)).toBeTruthy();
  });
});

describe("interviews", () => {
  it("links the video call and records a no-show for an interview under way", async () => {
    // Started half an hour ago with no end time: still on, so the call is still there to join.
    const underWay = { scheduled_start: new Date(Date.now() - 30 * 60_000).toISOString() };
    // The card reloads the list after a change, which now reports the new status.
    vi.spyOn(client.api, "interviews").mockResolvedValueOnce([interview(underWay)]).mockResolvedValue([interview({ ...underWay, status: "no_show" })]);
    const amend = vi.spyOn(client.api, "amendInterview").mockResolvedValue([interview({ status: "no_show" })]);
    render(<InterviewsSection applications={[application]} />);
    expect((await screen.findByRole("link", { name: "Join video call" })).getAttribute("href")).toBe("https://meet.example.test/abc");
    fireEvent.click(screen.getByRole("button", { name: "Candidate did not attend" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("application", "interview", expect.objectContaining({ status: "no_show" })));
    expect(await screen.findByText("No-show")).toBeTruthy();
    expect(screen.getByText("Technical")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Mark completed" })).toBeNull();
  });

  it("never links a video address that is not http", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([interview({ video_url: "javascript:alert(1)" })]);
    render(<InterviewsSection applications={[application]} />);
    await screen.findByText("Technical discussion");
    expect(screen.queryByRole("link", { name: "Join video call" })).toBeNull();
  });

  it("sends only what was changed when rescheduling", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([interview()]);
    const amend = vi.spyOn(client.api, "amendInterview").mockResolvedValue([interview()]);
    render(<InterviewsSection applications={[application]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Reschedule or edit" }));
    fireEvent.change(screen.getAllByLabelText("Location").at(-1)!, { target: { value: "Room 7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(amend).toHaveBeenCalled());
    expect(amend.mock.calls[0]![2]).toEqual({ location_text: "Room 7" });
  });

  it("shows a submitted scorecard's answers by question", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([interview({ scorecards: [
      { id: "card", submitted_by: "someone", submitted_by_name: "Grace", overall: "strong_yes", summary: null, submitted_at: null },
    ] })]);
    vi.spyOn(client.api, "scorecard").mockResolvedValue({ id: "card", submitted_by: "someone", submitted_by_name: "Grace",
      overall: "strong_yes", summary: null, submitted_at: null,
      responses: [{ attribute_id: "a1", rating: 4, bool_value: null, text_value: null, note: null }] });
    vi.spyOn(client.api, "scorecardAttributes").mockResolvedValue([
      { id: "a1", name: "Problem solving", kind: "rating", is_required: true, description: null, scale_min: 1, scale_max: 4, position: 0 },
    ]);
    render(<InterviewsSection applications={[application]} />);
    fireEvent.click(await screen.findByRole("button", { name: "View answers" }));
    expect(await screen.findByText("Problem solving")).toBeTruthy();
    expect(screen.getByText("4")).toBeTruthy();
  });

  it("shows the notes an interviewer wrote against each question they asked", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([interview({ scorecards: [
      { id: "card", submitted_by: "someone", submitted_by_name: "Grace", overall: "yes", summary: null, submitted_at: null },
    ] })]);
    vi.spyOn(client.api, "scorecard").mockResolvedValue({ id: "card", submitted_by: "someone", submitted_by_name: "Grace",
      overall: "yes", summary: null, submitted_at: null, responses: [] });
    vi.spyOn(client.api, "scorecardAttributes").mockResolvedValue([]);
    vi.spyOn(client, "request").mockImplementation(async (path: string) => {
      if (path === "/interviews/scorecards/card/questions") {
        return { notes: [
          { question_id: "q1", prompt: "Describe a system you designed.", note: "A queue in front of billing; named the tradeoffs.", guidance: null, retired_at: null },
          { question_id: "q2", prompt: "Tell me about an outage.", note: null, guidance: null, retired_at: null },
        ] };
      }
      throw new Error(`unexpected ${path}`);
    });
    render(<InterviewsSection applications={[application]} />);
    fireEvent.click(await screen.findByRole("button", { name: "View answers" }));
    const notes = await screen.findByRole("region", { name: "Notes on the questions asked" });
    expect(within(notes).getByText("Describe a system you designed.")).toBeTruthy();
    expect(within(notes).getByText("A queue in front of billing; named the tradeoffs.")).toBeTruthy();
    // A question with nothing written is not listed as if it had been.
    expect(within(notes).queryByText("Tell me about an outage.")).toBeNull();
    expect(screen.getByText("No individual answers were recorded.")).toBeTruthy();
  });
});

describe("candidate records", () => {
  it("removes a contact detail by its own row", async () => {
    const remove = vi.spyOn(client.api, "deleteProfileRow").mockResolvedValue(profile());
    const onChanged = vi.fn().mockResolvedValue(undefined);
    render(<ProfileManagement profile={profile()} onChanged={onChanged} />);
    const phone = screen.getByRole("button", { name: /^Remove phone / });
    fireEvent.click(phone);
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("candidate", "phones", "phone-1"));
    expect(onChanged).toHaveBeenCalled();
  });

  it("merges a chosen duplicate into this candidate, never the candidate into itself", async () => {
    vi.spyOn(client.api, "searchCandidates").mockResolvedValue({ query: "ada", total: 2, limit: 10, offset: 0, hits: [
      { candidate_id: "candidate", name: "Ada Lovelace", email: "ada@example.test" },
      { candidate_id: "duplicate", name: "Ada King", email: "ada.king@example.test" },
    ] } as client.SearchResults);
    const merge = vi.spyOn(client.api, "mergeCandidate").mockResolvedValue(profile());
    render(<ProfileManagement profile={profile()} onChanged={vi.fn().mockResolvedValue(undefined)} />);
    fireEvent.change(screen.getByLabelText("Duplicate's name or email"), { target: { value: "ada" } });
    fireEvent.click(screen.getByRole("button", { name: "Find duplicate" }));
    const options = await screen.findAllByRole("radio");
    expect(options).toHaveLength(1);
    fireEvent.click(options[0]!);
    fireEvent.click(screen.getByRole("button", { name: "Merge records" }));
    await waitFor(() => expect(merge).toHaveBeenCalledWith("candidate", "duplicate"));
    expect(await screen.findByText(/Ada King was merged into Ada Lovelace/)).toBeTruthy();
  });

  it("offers to resend a failed message and refreshes afterwards", async () => {
    vi.spyOn(client.api, "profile").mockResolvedValue(profile());
    vi.spyOn(client.api, "notes").mockResolvedValue([]);
    const messages = vi.spyOn(client.api, "messages").mockResolvedValue([{
      id: "message", direction: "outbound", status: "failed", from_address: "jobs@example.test",
      to_addresses: ["ada@example.test"], subject: "Hello", body_text: "Hi", sent_by_name: "Me", sent_at: null,
      created_at: "2026-09-01T00:00:00Z", failed_reason: "Mailbox unavailable", delivery_started_at: null,
    }]);
    vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path === "/email-status" ? { backend: "smtp", incoming: "none" }
        : path.startsWith("/candidates/") && path.endsWith("/talent-pools") ? { consented: false, pools: [] } : []) as never);
    const retry = vi.spyOn(client.api, "retryMessage").mockResolvedValue({} as client.MessageRow);
    render(<MemoryRouter initialEntries={["/?tab=messages"]}><CandidateProfile candidateId="candidate" /></MemoryRouter>);
    expect(await screen.findByText(/Not delivered: Mailbox unavailable/)).toBeTruthy();
    const calls = messages.mock.calls.length;
    fireEvent.click(await screen.findByRole("button", { name: "Retry sending" }));
    await waitFor(() => expect(retry).toHaveBeenCalledWith("candidate", "message"));
    await waitFor(() => expect(messages.mock.calls.length).toBeGreaterThan(calls));
  });
});

describe("account", () => {
  it("changes the password, then asks the person to sign in again", async () => {
    const change = vi.spyOn(client.api, "changePassword").mockResolvedValue(undefined);
    render(<MemoryRouter><AccountPage /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "old-password-1" } });
    fireEvent.change(screen.getByLabelText(/New password/), { target: { value: "a-new-password-2" } });
    fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: "a-new-password-3" } });
    expect(screen.getByText("The new passwords do not match.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: "a-new-password-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(change).toHaveBeenCalledWith("old-password-1", "a-new-password-2"));
    refresh.mockRejectedValueOnce(new Error("Session check unavailable"));
    fireEvent.click(await screen.findByRole("button", { name: "Sign in again" }));
    expect(refresh).toHaveBeenCalled();
  });

  it("says plainly when the current password is wrong", async () => {
    vi.spyOn(client.api, "changePassword").mockRejectedValue(new client.ApiError(401, "Those credentials are not valid."));
    render(<MemoryRouter><AccountPage /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "wrong" } });
    fireEvent.change(screen.getByLabelText(/New password/), { target: { value: "a-new-password-2" } });
    fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: "a-new-password-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Your current password is not correct.");
  });

  it("opens the tab named in the address, so other pages can link to it", () => {
    render(<MemoryRouter initialEntries={["/account?tab=email"]}><AccountPage /></MemoryRouter>);
    expect(screen.getByRole("button", { name: "Email templates" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByLabelText("Current password")).toBeNull();
  });
});

describe("details the API already returned", () => {
  const job = (over: Partial<client.JobDetail> = {}): client.JobDetail => ({
    job_id: "job", reference: "ENG-1", title: "Engineer", status: "open", department: null,
    employment_type: "full_time", openings: 1, is_remote: false, is_confidential: false, is_published: false,
    active_applications: 0, opened_at: null, created_at: "2026-09-01T00:00:00Z", description_md: "Build",
    requirements_md: null, salary_min: null, salary_max: null, salary_currency: null, salary_interval: null,
    locations: [], stages: ["Applied"], posting_body_md: null, can_manage: true, ...over,
  });
  const options = (has: boolean) => ({ departments: [], pipeline_templates: [], employment_types: [], has_careers_channel: has });
  const settings = () => render(<MemoryRouter initialEntries={["/jobs/job/settings?part=careers"]}>
    <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);

  it("says there is no careers site before anyone tries to publish", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(job());
    vi.spyOn(client.api, "jobOptions").mockResolvedValue(options(false));
    settings();
    expect(await screen.findByText(/no careers site set up/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
  });

  it("still lets a live posting be taken down when the careers site is gone", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(job({ is_published: true, posting_body_md: "Build" }));
    vi.spyOn(client.api, "jobOptions").mockResolvedValue(options(false));
    settings();
    expect(await screen.findByRole("button", { name: "Unpublish job" })).toBeTruthy();
    expect(screen.queryByText(/no careers site set up/)).toBeNull();
  });

  it("offers publishing when the careers site exists, or when the check fails", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(job());
    const check = vi.spyOn(client.api, "jobOptions").mockRejectedValue(new Error("Offline"));
    const view = settings();
    expect(await screen.findByRole("button", { name: "Publish" })).toBeTruthy();
    view.unmount();
    check.mockResolvedValue(options(true));
    settings();
    expect(await screen.findByRole("button", { name: "Publish" })).toBeTruthy();
    expect(screen.queryByText(/no careers site set up/)).toBeNull();
  });

  it("says why Publish waits on an empty posting, and offers an outline to start from", async () => {
    // A posting starts from the description, so with neither there is nothing to publish.
    vi.spyOn(client.api, "job").mockResolvedValue(job({ status: "open", description_md: "" }));
    vi.spyOn(client.api, "jobOptions").mockResolvedValue(options(true));
    settings();
    const publish = await screen.findByRole("button", { name: "Publish" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(true);
    expect(publish.getAttribute("aria-describedby")).toBe("publish-needs-wording");
    expect(screen.getByText("Write what applicants see before publishing.")).toBeTruthy();
    // The outline is real text only once asked for, not a placeholder that reads as written.
    const editor = document.getElementById("posting") as HTMLTextAreaElement;
    expect(editor.value).toBe("");
    expect(editor.placeholder).not.toMatch(/##/);
    fireEvent.click(screen.getByRole("button", { name: "Start from an outline" }));
    expect(editor.value).toMatch(/^## About the role/);
    expect(publish.disabled).toBe(false);
    expect(screen.queryByText("Write what applicants see before publishing.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Start from an outline" })).toBeNull();
  });

  it("shows one part of a job's details at a time", async () => {
    // Read-only details keep the test to the parts themselves, not the edit form.
    vi.spyOn(client.api, "job").mockResolvedValue(job({ can_manage: false, description_md: "Build reliable things" }));
    vi.spyOn(client.api, "jobOptions").mockResolvedValue(options(true));
    render(<MemoryRouter initialEntries={["/jobs/job/settings"]}>
      <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);
    expect(await screen.findByText(/Stages:/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Careers site" }));
    expect(await screen.findByRole("button", { name: "Publish" })).toBeTruthy();
    expect(screen.queryByText(/Stages:/)).toBeNull();
  });

  it("leaves application questions out of a confidential job", async () => {
    vi.spyOn(client.api, "job").mockResolvedValue(job({ is_confidential: true }));
    vi.spyOn(client.api, "jobOptions").mockResolvedValue(options(true));
    render(<MemoryRouter initialEntries={["/jobs/job/settings?part=questions"]}>
      <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Careers site" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Application questions" })).toBeNull();
    expect(screen.getByRole("button", { name: "Details" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("marks a verified email address", async () => {
    const verified = profile();
    verified.emails = [{ id: "email-1", email: "ada@example.test", is_primary: true, verified_at: "2026-09-02T00:00:00Z" },
      { id: "email-2", email: "ada.old@example.test", is_primary: false, verified_at: null }];
    vi.spyOn(client.api, "profile").mockResolvedValue(verified);
    vi.spyOn(client.api, "notes").mockResolvedValue([]);
    vi.spyOn(client.api, "messages").mockResolvedValue([]);
    vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path.startsWith("/candidates/") && path.endsWith("/talent-pools") ? { consented: false, pools: [] } : []) as never);
    render(<MemoryRouter><CandidateProfile candidateId="candidate" /></MemoryRouter>);
    const contact = within(await screen.findByRole("list", { name: "Contact" }));
    expect(contact.getByText("ada@example.test").textContent).toContain("verified");
    expect(contact.getByText("ada.old@example.test").textContent).not.toContain("verified");
  });

  it("shows when an offer was approved, extended and decided, and by whom", async () => {
    const withOffer = profile();
    withOffer.applications = [{ application_id: "application", job_id: "job", job_title: "Engineer", job_reference: "ENG-1",
      status: "active", stage_name: "Offer", applied_at: "2026-09-01T00:00:00Z", can_manage: true }];
    vi.spyOn(client.api, "jobs").mockResolvedValue([]);
    vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", columns: [], cards: [], can_manage: true });
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([{ user_id: "approver", full_name: "Grace Hopper", email: "grace@example.test", role: "admin" }]);
    vi.spyOn(workflows, "offers").mockResolvedValue([{
      id: "offer", application_id: "application", status: "accepted", base_salary: "80000", currency: "GBP", pay_interval: "year",
      bonus: null, equity: null, start_date: null, expires_at: null, approved_by: "approver",
      extended_at: "2026-09-03T00:00:00Z", decided_at: "2026-09-04T00:00:00Z", created_at: "2026-09-01T00:00:00Z",
    }] as never);
    render(<MemoryRouter><ApplicationWorkflows profile={withOffer} onChanged={vi.fn().mockResolvedValue(undefined)} /></MemoryRouter>);
    const timeline = await screen.findByText(/approved by Grace Hopper/);
    const d = (value: string) => new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    expect(timeline.textContent).toBe(
      `Drafted ${d("2026-09-01T00:00:00Z")} · approved by Grace Hopper · extended ${d("2026-09-03T00:00:00Z")} · accepted ${d("2026-09-04T00:00:00Z")}`,
    );
  });

  it("shows what triggered an automation run and links to the email it sent", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([]);
    vi.spyOn(automation, "rules").mockResolvedValue([{ id: "rule", name: "Thank applicants", trigger: "application_received",
      action: "email_candidate", is_active: true, delay_minutes: 0 } as never]);
    vi.spyOn(automation, "runs").mockResolvedValue([
      { id: "run-1", candidate_id: "candidate", candidate_name: "Ada Lovelace", job_title: "Engineer", status: "done",
        outcome: "Email queued.", event_at: "2026-09-05T09:00:00Z", due_at: "2026-09-05T09:00:00Z",
        finished_at: "2026-09-05T09:01:00Z", message_id: "message", task_id: null },
      { id: "run-2", candidate_id: "other", candidate_name: "Grace Hopper", job_title: "Engineer", status: "done",
        outcome: "Follow-up created.", event_at: "2026-09-05T10:00:00Z", due_at: "2026-09-05T10:00:00Z",
        finished_at: "2026-09-05T10:01:00Z", message_id: null, task_id: "task" },
    ]);
    render(<MemoryRouter><AutomationSettings templates={[]} /></MemoryRouter>);
    fireEvent.click(await screen.findByText("What this rule did"));
    const email = await screen.findByRole("link", { name: "View email" });
    expect(email.getAttribute("href")).toBe("/candidates/candidate?tab=messages");
    expect(screen.getAllByRole("link", { name: "View email" })).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Ada Lovelace" }).getAttribute("href")).toBe("/candidates/candidate");
    expect(screen.getByText(formatDateTime("2026-09-05T09:00:00Z"))).toBeTruthy();
    expect(screen.getByText(/Follow-up created/).textContent).not.toMatch(/follow-up created.*follow-up created/i);
  });
});

describe("jobs list", () => {
  const job = (over: Partial<client.JobSummary>): client.JobSummary => ({
    job_id: "job", reference: "ENG-1", title: "Engineer", status: "open", department: null,
    employment_type: "full_time", openings: 1, is_remote: false, is_confidential: false, is_published: true,
    active_applications: 0, opened_at: "2026-09-01T00:00:00Z", created_at: "2026-09-01T00:00:00Z", ...over,
  } as client.JobSummary);

  function renderList() {
    vi.spyOn(client.api, "organizations").mockResolvedValue([
      { org_id: "org", org_name: "Acme", org_slug: "acme", role: "admin" },
    ] as client.Membership[]);
    return render(<MemoryRouter initialEntries={["/jobs"]}><JobList /></MemoryRouter>);
  }

  it("previews the careers site, and opens each live job's own page there", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([
      job({ job_id: "live", title: "Engineer" }),
      job({ job_id: "draft", title: "Designer", status: "draft", is_published: false }),
      job({ job_id: "secret", title: "Director", is_confidential: true }),
    ]);
    renderList();
    const preview = await screen.findByRole("link", { name: /Preview careers site/ });
    expect(preview.getAttribute("href")).toBe("/careers/acme");
    expect(preview.getAttribute("target")).toBe("_blank");
    const published = screen.getAllByRole("link", { name: /Published/ });
    // Only the open, published, non-confidential job is live on the site.
    expect(published.map(link => link.getAttribute("href"))).toEqual(["/careers/acme/jobs/live"]);
  });

  it("offers no preview while nothing is live, because the site does not exist yet", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([job({ status: "draft", is_published: false })]);
    renderList();
    expect(await screen.findByText("Engineer")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Preview careers site/ })).toBeNull();
  });
});

describe("the import summary", () => {
  const row = (status: "ready" | "imported" | "duplicate" | "invalid", n: number) => ({ row: n, email: `p${n}@example.test`, status, message: null, candidate_id: null });
  it("counts what is ready before importing and what happened after, in plain numbers", () => {
    expect(importSummary({ dry_run: true, rows: [row("ready", 2), row("ready", 3), row("duplicate", 4), row("invalid", 5)] }))
      .toBe("Preview: 2 ready to import, 1 duplicate skipped, 1 row with a problem.");
    expect(importSummary({ dry_run: false, rows: [row("imported", 2), row("duplicate", 3), row("duplicate", 4)] }))
      .toBe("Import complete: 1 imported, 2 duplicates skipped.");
  });
});

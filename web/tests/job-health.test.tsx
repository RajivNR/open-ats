import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { daysUntil, fillByLabel, jobHealthApi, jobTemplatesApi, type CloseOutPlan, type TemplateSummary } from "../src/api/jobs";
import { JobCloseOut, closeOutSummary } from "../src/components/JobCloseOut";
import { JobHealthPanel, JobHealthSettings, jobTiming } from "../src/components/JobHealth";
import { approvalsApi } from "../src/components/RequisitionApproval";
import { JobList, JobPage } from "../src/pages/Jobs";
import { JobTemplatesPage, SaveAsTemplate } from "../src/pages/JobTemplates";
import { NewJob } from "../src/pages/NewJob";

let role = "recruiter";
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role, org_id: "org", email: "me@example.test", full_name: "Me" }, refresh: vi.fn() }),
  useIdentity: () => ({ user_id: "user", role, org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

const detail = (over: Partial<client.JobDetail> = {}): client.JobDetail => ({
  job_id: "job", reference: "ENG-1", title: "Engineer", status: "open", department: null,
  employment_type: "full_time", openings: 2, is_remote: false, is_confidential: false, is_published: true,
  active_applications: 3, opened_at: "2026-09-01T00:00:00Z", created_at: "2026-09-01T00:00:00Z",
  closed_at: null, target_filled_by: null, hires: 0, days_open: 40, last_applied_at: null, attention: [],
  description_md: null, requirements_md: null, salary_min: null, salary_max: null, salary_currency: null,
  salary_interval: null, locations: [], stages: ["Applied"], posting_body_md: "Build things", can_manage: true,
  copied_from: null, from_template: null, closed_reason: null, ...over,
});

const quiet = { kind: "quiet" as const, label: "No new applicants in 14 days" };
const stuck = { kind: "stuck" as const, label: "2 people in one stage over 14 days" };
const late = { kind: "feedback_overdue" as const, label: "1 scorecard overdue by over 2 days" };

const template = (over: Partial<TemplateSummary> = {}): TemplateSummary => ({
  id: "tpl", name: "Backend engineer", summary: "Every quarter", title: "Backend Engineer", department: "Engineering",
  employment_type: "full_time", stage_count: 5, question_count: 2, team_size: 3, source_job_id: "job",
  updated_at: "2026-10-01T00:00:00Z", updated_by_name: "Riley", used: 4, ...over,
});

beforeEach(() => {
  role = "recruiter";
  vi.spyOn(client.api, "organizations").mockResolvedValue([]);
  vi.spyOn(client.api, "jobOptions").mockResolvedValue({ departments: [], pipeline_templates: [], employment_types: ["full_time"], has_careers_channel: true, suggested_reference: "ENG-2", default_currency: null });
  vi.spyOn(approvalsApi, "job").mockResolvedValue({
    require_approval: false, default_approvers: [], approved: false, rounds: [],
    can_submit: false, can_withdraw: false, can_decide: false,
  });
});
afterEach(() => vi.restoreAllMocks());

describe("how a job's timing reads", () => {
  const today = new Date(2026, 9, 17);
  it("counts days to and past a fill-by date", () => {
    expect(daysUntil("2026-10-20", today)).toBe(3);
    expect(daysUntil("2026-10-15", today)).toBe(-2);
    expect(fillByLabel("2026-10-20", (d) => d, today)).toBe("fill by 2026-10-20 (in 3 days)");
    expect(fillByLabel("2026-10-17", (d) => d, today)).toBe("fill by 2026-10-17 (today)");
    expect(fillByLabel("2026-12-31", (d) => d, today)).toBe("fill by 2026-12-31");
    expect(fillByLabel("2026-10-16", (d) => d, today)).toBe("1 day past its fill-by date");
  });

  it("says how long an open job has been open, and nothing about a date once it is filled", () => {
    expect(jobTiming(detail())).toBe("ENG-1 · open 40 days");
    expect(jobTiming(detail({ days_open: 0 }))).toBe("ENG-1 · opened today");
    expect(jobTiming(detail({ status: "filled", closed_at: "2026-10-01T12:00:00Z", target_filled_by: "2026-10-30" })))
      .toMatch(/^ENG-1 · filled /);
    expect(jobTiming(detail({ hires: 2, target_filled_by: "2026-10-30" }))).toBe("ENG-1 · open 40 days");
  });
});

describe("the jobs list", () => {
  it("filters to the jobs that need attention and shows why", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([
      detail({ job_id: "a", title: "Quiet one", attention: [quiet, stuck, late] }),
      detail({ job_id: "b", title: "Fine one" }),
    ]);
    render(<MemoryRouter initialEntries={["/jobs?status=attention"]}><Routes><Route path="/jobs" element={<JobList />} /></Routes></MemoryRouter>);
    const row = (await screen.findByText("Quiet one")).closest("tr")!;
    expect(screen.queryByText("Fine one")).toBeNull();
    const chips = within(row).getByRole("list", { name: "Needs attention" });
    expect(within(chips).getByText("No new applicants in 14 days")).toBeTruthy();
    expect(within(chips).getByRole("link", { name: "+1 more" }).getAttribute("href")).toBe("/jobs/a/health");
    expect(screen.getByRole("button", { name: /Needs attention/ }).textContent).toContain("1");
    expect(screen.getByRole("link", { name: "Templates" }).getAttribute("href")).toBe("/jobs/templates");
  });
});

describe("a job's health tab", () => {
  it("shows the funnel and links each flag to where it is dealt with", async () => {
    vi.spyOn(jobHealthApi, "health").mockResolvedValue({
      days_open: 40, time_to_fill_days: null, hires: 1, openings: 2, target_filled_by: null,
      attention: [quiet, late], applied_last_30_days: 6, rejected: 3, withdrawn: 1,
      thresholds: { quiet_days: 14, stuck_days: 14, feedback_days: 2 },
      funnel: [{ stage_name: "Applied", now: 2, reached: 9 }, { stage_name: "Interview", now: 1, reached: 4 }],
    });
    render(<MemoryRouter><JobHealthPanel job={detail()} canEdit administers onChanged={vi.fn()} /></MemoryRouter>);
    expect(await screen.findByText("1 of 2")).toBeTruthy();
    expect(screen.getByText("1 opening still to fill")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Check the posting and where it is shared" }).getAttribute("href"))
      .toBe("/jobs/job/settings?part=careers");
    expect(screen.getByRole("link", { name: "See whose feedback is owed" }).getAttribute("href"))
      .toBe("/interviews?view=feedback&who=everyone&job=job");
    expect(screen.getByRole("link", { name: "Change these" }).getAttribute("href")).toBe("/settings/job-health");
    expect(screen.getByLabelText("Applied: 9, 2 there now")).toBeTruthy();
    expect(screen.getByText("3 rejected · 1 withdrew · 1 hired")).toBeTruthy();
  });

  it("saves and clears a fill-by date", async () => {
    vi.spyOn(jobHealthApi, "health").mockResolvedValue({
      days_open: 40, time_to_fill_days: null, hires: 0, openings: 1, target_filled_by: null, attention: [],
      applied_last_30_days: 0, rejected: 0, withdrawn: 0, funnel: [],
      thresholds: { quiet_days: 14, stuck_days: 14, feedback_days: 2 },
    });
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail({ target_filled_by: "2026-12-01" }));
    const changed = vi.fn();
    render(<MemoryRouter><JobHealthPanel job={detail()} canEdit administers={false} onChanged={changed} /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Fill this job by"), { target: { value: "2026-12-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Save date" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("job", { target_filled_by: "2026-12-01" }));
    expect(changed).toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "Change these" })).toBeNull();
  });
});

const plan = (over: Partial<CloseOutPlan> = {}): CloseOutPlan => ({
  job_id: "job", title: "Engineer", status: "open", hires: 2, openings: 2, team_size: 3,
  still_open: [
    { application_id: "app-ana", candidate_id: "ana", candidate_name: "Ana Pool", stage_name: "Interview",
      status: "active", applied_at: "2026-09-02T00:00:00Z", email: "ana@example.test", can_keep_on_file: true },
    { application_id: "app-ben", candidate_id: "ben", candidate_name: "Ben Pool", stage_name: "Applied",
      status: "active", applied_at: "2026-09-03T00:00:00Z", email: null, can_keep_on_file: false },
  ],
  templates: [{ id: "not-progressing", name: "Not progressing", kind: "rejection" }, { id: "hello", name: "Hello", kind: "custom" }],
  pools: [{ id: "silver", name: "Silver medallists" }],
  rejection_automation: null,
  ...over,
});

describe("closing a job", () => {
  beforeEach(() => {
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([
      { id: "skills", code: "skills_gap", label: "Skills gap", category: "rejection", requires_note: false },
      { id: "other", code: "other", label: "Other", category: "rejection", requires_note: true },
    ] as client.ReasonCode[]);
  });

  it("rejects everyone still there, keeps the one who agreed on file, and says what happened", async () => {
    vi.spyOn(jobHealthApi, "closeOutPlan").mockResolvedValue(plan());
    const result = { status: "filled", rejected: 2, emailed: 1, not_emailed: 1, pooled: 1, already_pooled: 0, pool_refused: 0, notified: 3 };
    const close = vi.spyOn(jobHealthApi, "closeOut").mockResolvedValue(result);
    const closed = vi.fn();
    render(<MemoryRouter><JobCloseOut job={detail()} onClosed={closed} onCancel={vi.fn()} /></MemoryRouter>);

    // Every opening has someone, so it starts as filled, with both rejected and the rejection email chosen.
    expect(((await screen.findByRole("radio", { name: /Filled/ })) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Reject Ana Pool") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Email") as HTMLSelectElement).value).toBe("not-progressing");
    expect(screen.queryByLabelText("Keep Ben Pool on file")).toBeNull();
    expect(screen.getByText("Not agreed to be kept on file")).toBeTruthy();

    fireEvent.click(screen.getByLabelText("Keep Ana Pool on file"));
    const submit = screen.getByRole("button", { name: "Mark as filled and reject 2 people" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "skills" } });
    fireEvent.click(submit);

    await waitFor(() => expect(close).toHaveBeenCalledWith("job", {
      outcome: "filled", reason: null, reject_application_ids: ["app-ana", "app-ben"], reason_code_id: "skills",
      note: null, template_id: "not-progressing", pool_id: "silver", pool_candidate_ids: ["ana"], notify_team: true,
    }));
    expect(closed).toHaveBeenCalledWith(result, closeOutSummary(result, "Silver medallists"));
    expect(closeOutSummary(result, "Silver medallists")).toBe(
      "Filled. 2 people told it is not going further, 1 by email. 1 person could not be emailed. "
      + "1 person kept on file in Silver medallists. 3 teammates told by email.",
    );
  });

  it("puts a job on hold without telling anyone no, and does not email twice when an automation does", async () => {
    vi.spyOn(jobHealthApi, "closeOutPlan").mockResolvedValue(plan({ hires: 0, rejection_automation: "Tell candidates who are not progressing" }));
    const close = vi.spyOn(jobHealthApi, "closeOut").mockResolvedValue({
      status: "on_hold", rejected: 0, emailed: 0, not_emailed: 0, pooled: 0, already_pooled: 0, pool_refused: 0, notified: 0,
    });
    render(<MemoryRouter><JobCloseOut job={detail()} onClosed={vi.fn()} onCancel={vi.fn()} /></MemoryRouter>);
    expect(await screen.findByText(/already emails people who are rejected/)).toBeTruthy();
    expect((screen.getByLabelText("Email") as HTMLSelectElement).value).toBe("");
    // Nothing is chosen for them: how it ended is theirs to say.
    expect(screen.queryByRole("radio", { checked: true })).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: /On hold/ }));
    expect((screen.getByLabelText("Reject Ana Pool") as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByLabelText(/Email the hiring team/));
    fireEvent.click(screen.getByRole("button", { name: "Put on hold" }));
    await waitFor(() => expect(close).toHaveBeenCalledWith("job", expect.objectContaining({
      outcome: "on_hold", reject_application_ids: [], reason_code_id: null, template_id: null, notify_team: false,
    })));
  });

  it("says which rejection the server refused, and changes nothing", async () => {
    vi.spyOn(jobHealthApi, "closeOutPlan").mockResolvedValue(plan());
    vi.spyOn(jobHealthApi, "closeOut").mockRejectedValue(new client.ApiError(422, "Nothing was changed: one rejection was refused.",
      undefined, { cause: { code: "note_required", message: "This reason needs a note." } }));
    render(<MemoryRouter><JobCloseOut job={detail()} onClosed={vi.fn()} onCancel={vi.fn()} /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Reason"), { target: { value: "skills" } });
    fireEvent.click(screen.getByRole("button", { name: /Mark as filled/ }));
    expect(await screen.findByText("Nothing was changed: one rejection was refused. This reason needs a note.")).toBeTruthy();
  });

  it("is offered on the job page with a way to reopen once closed", async () => {
    const page = (job: client.JobDetail) => {
      vi.spyOn(client.api, "job").mockResolvedValue(job);
      return render(<MemoryRouter initialEntries={["/jobs/job/settings"]}>
        <Routes><Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} /></Routes></MemoryRouter>);
    };
    const { unmount } = page(detail({ attention: [stuck] }));
    expect(await screen.findByRole("button", { name: "Close job" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reopen job" })).toBeNull();
    expect(screen.getByRole("link", { name: /Health/ }).textContent).toContain("1");
    expect(within(screen.getByRole("list", { name: "Needs attention" })).getByText(stuck.label)).toBeTruthy();
    unmount();

    page(detail({ status: "filled", closed_at: "2026-10-01T00:00:00Z", closed_reason: "Hired through an agency" }));
    const reopen = await screen.findByRole("button", { name: "Reopen job" });
    expect(screen.queryByRole("button", { name: "Close job" })).toBeNull();
    expect(screen.getByText("Why it closed: Hired through an agency")).toBeTruthy();
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail());
    fireEvent.click(reopen);
    await waitFor(() => expect(amend).toHaveBeenCalledWith("job", { status: "open" }));
  });
});

describe("job templates", () => {
  it("lists templates with what they hold and deletes one", async () => {
    vi.spyOn(jobTemplatesApi, "list").mockResolvedValue([template()]);
    const remove = vi.spyOn(jobTemplatesApi, "remove").mockResolvedValue(undefined);
    render(<MemoryRouter><JobTemplatesPage /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Backend engineer" })).toBeTruthy();
    expect(screen.getByText("5 stages · 2 application questions · 3 on the team")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Start a job" }).getAttribute("href")).toBe("/jobs/new?template=tpl");
    expect(screen.getByText(/Started 4 jobs/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove Backend engineer" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("tpl"));
    expect(await screen.findByText(/Jobs started from it keep everything they took/)).toBeTruthy();
  });

  it("starts a job from the template chosen on the templates page", async () => {
    vi.spyOn(jobTemplatesApi, "list").mockResolvedValue([template()]);
    const start = vi.spyOn(jobTemplatesApi, "startJob").mockResolvedValue(detail({ job_id: "new-job", status: "draft" }));
    render(<MemoryRouter initialEntries={["/jobs/new?template=tpl"]}>
      <Routes>
        <Route path="/jobs/new" element={<NewJob />} />
        <Route path="/jobs/:jobId/settings" element={<p>Opened the new job</p>} />
      </Routes>
    </MemoryRouter>);
    // Straight to the template's form: the three-step blank one never shows.
    expect(screen.queryByRole("list", { name: "Steps" })).toBeNull();
    await waitFor(() => expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Backend Engineer"));
    expect((screen.getByLabelText("Reference") as HTMLInputElement).value).toBe("ENG-2");
    expect(screen.getByText(/5 stages · 2 application questions · 3 on the team/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Fill by (optional)"), { target: { value: "2026-12-31" } });
    fireEvent.click(screen.getByRole("button", { name: "Create draft job" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("tpl", {
      reference: "ENG-2", title: "Backend Engineer", target_filled_by: "2026-12-31",
    }));
    expect(await screen.findByText("Opened the new job")).toBeTruthy();
  });

  it("saves a job as a new template, or over the one it came from", async () => {
    vi.spyOn(jobTemplatesApi, "list").mockResolvedValue([template()]);
    const saved = { ...template({ name: "Engineer" }), openings: 1, is_remote: false, is_confidential: false,
      description_md: null, requirements_md: null, salary_min: null, salary_max: null, salary_currency: null,
      salary_interval: null, stages: [], hiring_manager_name: null, posting_title: null, posting_body_md: null };
    const save = vi.spyOn(jobTemplatesApi, "saveJob").mockResolvedValue(saved);
    const resave = vi.spyOn(jobTemplatesApi, "resaveJob").mockResolvedValue(saved);

    const { unmount } = render(<MemoryRouter><SaveAsTemplate job={detail()} onCancel={vi.fn()} /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("What it is for (optional)"), { target: { value: "Our usual" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("job", { name: "Engineer", summary: "Our usual" }));
    expect(await screen.findByRole("heading", { name: "Saved as “Engineer”" })).toBeTruthy();
    unmount();

    render(<MemoryRouter><SaveAsTemplate job={detail({ from_template: { id: "tpl", name: "Backend engineer" } })} onCancel={vi.fn()} /></MemoryRouter>);
    expect(((await screen.findByLabelText("Template to update")) as HTMLSelectElement).value).toBe("tpl");
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(resave).toHaveBeenCalledWith("job", "tpl"));
  });
});

describe("what needs attention, in Settings", () => {
  it("saves the organization's thresholds", async () => {
    vi.spyOn(jobHealthApi, "thresholds").mockResolvedValue({ quiet_days: 14, stuck_days: 14, feedback_days: 2 });
    const save = vi.spyOn(jobHealthApi, "saveThresholds").mockResolvedValue({ quiet_days: 21, stuck_days: 14, feedback_days: 2 });
    render(<MemoryRouter><JobHealthSettings /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Days without a new applicant"), { target: { value: "21" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ quiet_days: 21, stuck_days: 14, feedback_days: 2 }));
    expect(await screen.findByText(/Saved. The jobs list uses it straight away./)).toBeTruthy();
  });
});

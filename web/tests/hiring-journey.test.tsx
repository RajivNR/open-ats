// The hiring journey end to end, one screen at a time: a new job says what it
// needs next, a profile moves people on without the board, a job has a team,
// and an offer asks only for what the chosen action needs.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { workflows } from "../src/api/workflows";
import { ApplicationWorkflows } from "../src/components/ApplicationWorkflows";
import { HiringTeam, teamApi } from "../src/components/HiringTeam";
import { approvalsApi } from "../src/components/RequisitionApproval";
import { JobPage, postingDraft } from "../src/pages/Jobs";

let role = "recruiter";
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role, org_id: "org", email: "me@example.test", full_name: "Me" }, refresh: vi.fn() }),
  useIdentity: () => ({ user_id: "user", role, org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

const stage = (id: string, name: string, is_terminal = false) =>
  ({ job_stage_id: id, stage_name: name, is_terminal, cards: [] }) as unknown as client.StageColumn;
const columns = [stage("s-applied", "Applied"), stage("s-review", "Review"), stage("s-offer", "Offer"), stage("s-hired", "Hired", true)];

function profileAt(stageName: string): client.Profile {
  return {
    can_edit: true, can_message: true,
    candidate: { id: "candidate", first_name: "Priya", last_name: "Raman", preferred_name: null, headline: null,
      current_title: null, current_company: null, city: null, region: null, country_code: null, redacted_at: null },
    emails: [], phones: [], links: [], work_experience: [], education: [], skills: [], documents: [],
    applications: [{ application_id: "application", job_id: "job", job_title: "Platform Engineer", job_reference: "PLT-1",
      status: "active", stage_name: stageName, applied_at: "2026-09-01T00:00:00Z", can_manage: true }],
    latest_parse: null, unconfirmed: 0,
  } as unknown as client.Profile;
}

beforeEach(() => {
  role = "recruiter";
  vi.spyOn(client.api, "jobs").mockResolvedValue([]);
  vi.spyOn(client.api, "members").mockResolvedValue([]);
  vi.spyOn(client.api, "reasonCodes").mockResolvedValue([
    { id: "too-junior", label: "Not enough experience", category: "rejection", requires_note: false },
  ] as never);
  vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", columns, cards: [], can_manage: true } as never);
  vi.spyOn(client.api, "job").mockResolvedValue({ salary_currency: "EUR", salary_interval: "year" } as never);
  vi.spyOn(workflows, "offers").mockResolvedValue([]);
});
afterEach(() => vi.restoreAllMocks());

describe("moving someone on from their profile", () => {
  it("offers the next stage and a rejection with a reason, as the board does", async () => {
    const advance = vi.spyOn(client.api, "advance").mockResolvedValue({ status: "active" } as never);
    const reject = vi.spyOn(client.api, "reject").mockResolvedValue(undefined as never);
    const changed = vi.fn().mockResolvedValue(undefined);
    render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Review")} onChanged={changed} /></MemoryRouter>);

    const row = await screen.findByRole("group", { name: "Change this application" });
    await waitFor(() => expect(within(row).getAllByRole("button")[0]!.textContent).toBe("Move to Offer"));
    expect(within(row).getAllByRole("button")[1]!.textContent).toBe("Reject");
    expect(within(row.querySelector(".more-menu") as HTMLElement).getByRole("button", { name: "Mark as hired" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Move to Offer" }));
    await waitFor(() => expect(advance).toHaveBeenCalledWith("application", "s-offer"));
    await waitFor(() => expect(changed).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(await within(dialog).findByText("Not enough experience"));
    fireEvent.click(within(dialog).getByRole("button", { name: /Reject/ }));
    await waitFor(() => expect(reject).toHaveBeenCalledWith("application", "too-junior", ""));
  });

  it("leads with recording the hire once only Hired is left", async () => {
    render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Offer")} onChanged={vi.fn()} /></MemoryRouter>);
    const row = await screen.findByRole("group", { name: "Change this application" });
    await waitFor(() => expect(within(row).getAllByRole("button")[0]!.textContent).toBe("Mark as hired"));
    const buttons = within(row).getAllByRole("button").map((button) => button.textContent);
    // The next step and Reject lead; the rarer turns wait under More actions.
    expect(buttons.slice(0, 2)).toEqual(["Mark as hired", "Reject"]);
    const more = row.querySelector(".more-menu") as HTMLElement;
    expect(within(more).getByText("More actions")).toBeTruthy();
    expect(within(more).getAllByRole("button").map((button) => button.textContent)).toEqual(["Put on hold", "Candidate withdrew"]);
    expect(within(row).getByRole("button", { name: "Mark as hired" }).className).not.toContain("secondary");
    expect(within(row).queryByRole("button", { name: /^Move to/ })).toBeNull();

    fireEvent.click(within(row).getByRole("button", { name: "Mark as hired" }));
    // One Hired stage, so it is already chosen.
    expect((screen.getByLabelText("Hired into *") as HTMLSelectElement).value).toBe("s-hired");
  });
});

describe("an offer", () => {
  it("is drafted in the job's currency, in a form that waits for it rather than changing under you", async () => {
    let answer!: (job: client.JobDetail) => void;
    vi.mocked(client.api.job).mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Offer")} onChanged={vi.fn()} /></MemoryRouter>);
    await screen.findByRole("group", { name: "Change this application" });
    expect(screen.queryByText("Draft an offer")).toBeNull();
    answer({ salary_currency: "EUR", salary_interval: "month" } as client.JobDetail);
    fireEvent.click(await screen.findByText("Draft an offer"));
    expect((screen.getByLabelText("Currency (three letters) *") as HTMLInputElement).value).toBe("EUR");
    expect((screen.getByLabelText("Pay interval *") as HTMLSelectElement).value).toBe("month");
  });

  it("starts in the job's currency and asks why only when it was declined", async () => {
    vi.mocked(workflows.offers).mockResolvedValue([{
      id: "offer", application_id: "application", status: "extended", base_salary: "95000", currency: "EUR", pay_interval: "year",
      bonus: null, equity: null, start_date: null, expires_at: null, approved_by: null,
      extended_at: "2026-09-03T00:00:00Z", decided_at: null, created_at: "2026-09-01T00:00:00Z",
    }] as never);
    render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Offer")} onChanged={vi.fn()} /></MemoryRouter>);
    const action = await screen.findByLabelText("Offer action *");
    expect(screen.queryByLabelText("Why they declined *")).toBeNull();
    fireEvent.change(action, { target: { value: "decline" } });
    expect(await screen.findByLabelText("Why they declined *")).toBeTruthy();
    fireEvent.change(action, { target: { value: "accept" } });
    await waitFor(() => expect(screen.queryByLabelText("Why they declined *")).toBeNull());
  });

  it("is approved by an administrator other than whoever drafted it", async () => {
    role = "admin";
    const pending = (created_by: string) => ({
      id: "offer", application_id: "application", status: "pending_approval", base_salary: "95000", currency: "EUR",
      pay_interval: "year", bonus: null, equity: null, start_date: null, expires_at: null, approved_by: null, created_by,
      extended_at: null, decided_at: null, created_at: "2026-09-01T00:00:00Z",
    });
    vi.mocked(workflows.offers).mockResolvedValue([pending("user")] as never);
    const { unmount } = render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Offer")} onChanged={vi.fn()} /></MemoryRouter>);
    expect(await screen.findByText(/other than whoever drafted it/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve offer" })).toBeNull();
    fireEvent.click(screen.getByText("Other offer actions"));
    const own = screen.getByLabelText("Offer action *");
    expect(within(own).queryByRole("option", { name: /approve/i })).toBeNull();
    unmount();

    // Approving is the one step a colleague came to take, so it is a button of its own.
    vi.mocked(workflows.offers).mockResolvedValue([pending("colleague")] as never);
    const act = vi.spyOn(workflows, "offerAction").mockResolvedValue({} as never);
    render(<MemoryRouter><ApplicationWorkflows profile={profileAt("Offer")} onChanged={vi.fn()} /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Approve offer" }));
    await waitFor(() => expect(act).toHaveBeenCalledWith("application", "offer",
      { action: "approve", expected_status: "pending_approval", reason_code_id: null, note: null }));
  });
});

describe("a job's hiring team", () => {
  const team = {
    can_edit: true,
    members: [
      { user_id: "user", full_name: "Riley Recruiter", email: "riley@example.test", account_role: "recruiter", roles: [], is_creator: true, is_active: true },
      { user_id: "ivy", full_name: "Ivy Interviewer", email: "ivy@example.test", account_role: "interviewer", roles: ["interviewer"], is_creator: false, is_active: true },
    ],
  };

  it("lists who is on it and adds someone in a role", async () => {
    vi.spyOn(teamApi, "get").mockResolvedValue(team);
    vi.mocked(client.api.members).mockResolvedValue([
      { user_id: "harper", full_name: "Harper Hiring Manager", email: "harper@example.test", role: "hiring_manager" },
      { user_id: "dev", full_name: "Dev Admin", email: "dev@example.test", role: "admin" },
      { user_id: "ivy", full_name: "Ivy Interviewer", email: "ivy@example.test", role: "interviewer" },
    ]);
    const add = vi.spyOn(teamApi, "add").mockResolvedValue(team);
    render(<HiringTeam jobId="job" />);

    expect(await screen.findByText("Created the job")).toBeTruthy();
    expect(within(screen.getByRole("list")).getByText("Interviewer")).toBeTruthy();
    const person = screen.getByLabelText("Person") as HTMLSelectElement;
    // An existing interviewer can receive a separate job-wide role explicitly.
    await waitFor(() => expect([...person.options].map((option) => option.textContent)).toEqual(["Choose someone…", "Harper Hiring Manager", "Ivy Interviewer"]));
    fireEvent.change(person, { target: { value: "harper" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to team" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("job", "harper", "hiring_manager"));
  });

  it("is read-only for someone who cannot manage the job", async () => {
    vi.spyOn(teamApi, "get").mockResolvedValue({ ...team, can_edit: false });
    render(<HiringTeam jobId="job" />);
    expect(await screen.findByText("Ivy Interviewer")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add to team" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
  });
});

describe("a new job", () => {
  const detail = (over: Partial<client.JobDetail> = {}): client.JobDetail => ({
    job_id: "job", reference: "PLT-1", title: "Platform Engineer", status: "draft", department: null,
    employment_type: "full_time", openings: 1, is_remote: false, is_confidential: false, is_published: false,
    active_applications: 0, opened_at: null, created_at: "2026-09-01T00:00:00Z",
    description_md: "Run the platform.", requirements_md: "- Kubernetes", salary_min: null, salary_max: null, salary_currency: null,
    salary_interval: null, locations: [], stages: ["Applied"], posting_body_md: null, can_manage: true,
    copied_from: null, ...over,
  });

  beforeEach(() => {
    vi.spyOn(client.api, "jobOptions").mockResolvedValue({ departments: [], pipeline_templates: [], employment_types: [], has_careers_channel: true });
    vi.spyOn(approvalsApi, "job").mockResolvedValue({
      require_approval: false, default_approvers: [], approved: false, rounds: [],
      can_submit: true, can_withdraw: false, can_decide: false,
    });
  });

  function renderPage(path: string, tab: "pipeline" | "settings") {
    return render(<MemoryRouter initialEntries={[path]}>
      <Routes><Route path={tab === "settings" ? "/jobs/:jobId/settings" : "/jobs/:jobId"} element={<JobPage tab={tab} />} /></Routes>
    </MemoryRouter>);
  }

  it("says a draft is not taking applications, and opens it in one click", async () => {
    vi.mocked(client.api.job).mockResolvedValue(detail());
    vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", columns: [], cards: [], can_manage: true } as never);
    const amend = vi.spyOn(client.api, "amendJob").mockResolvedValue(detail({ status: "open", opened_at: "2026-09-02T00:00:00Z" }) as never);
    renderPage("/jobs/job", "pipeline");
    expect((await screen.findByText(/Draft: not taking applications yet/)).closest("p")!.textContent).toContain("Open the job");
    fireEvent.click(await screen.findByRole("button", { name: "Open the job" }));
    expect(amend).toHaveBeenCalledWith("job", { status: "open" });
    expect(await screen.findByText(/Open, but not on your careers site yet/)).toBeTruthy();
  });

  it("says an open job is not on the careers site yet, and drops the approval card", async () => {
    vi.mocked(client.api.job).mockResolvedValue(detail({ status: "open", opened_at: "2026-09-02T00:00:00Z" }));
    renderPage("/jobs/job/settings", "settings");
    expect(await screen.findByRole("link", { name: "Publish the posting" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Approval" })).toBeNull();
  });

  it("offers the description and the requirements as the posting's first wording", () => {
    expect(postingDraft(detail())).toBe("Run the platform.\n\n## What we're looking for\n\n- Kubernetes");
    expect(postingDraft(detail({ requirements_md: "## Must have\n- Go" }))).toBe("Run the platform.\n\n## Must have\n- Go");
    expect(postingDraft(detail({ posting_body_md: "Already written" }))).toBe("Already written");
  });
});

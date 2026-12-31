import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { automation } from "../src/api/automation";
import { Dashboard, overviewApi, whenLabel, type WorkspaceOverview } from "../src/pages/Dashboard";

const auth = vi.hoisted(() => ({ role: "recruiter" }));
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: auth.role, org_id: "org", email: "ivy@example.test", full_name: "Ivy Interviewer" } }),
}));

const soon = new Date(Date.now() + 26 * 3_600_000).toISOString();

const overview = (over: Partial<WorkspaceOverview> = {}): WorkspaceOverview => ({
  stalled_after_days: 7, can_review_candidates: auth.role !== "interviewer" && auth.role !== "limited", can_schedule_interviews: auth.role !== "interviewer" && auth.role !== "limited",
  this_week: { applications: 7, applications_previous: 10, interviews_upcoming: 3, waiting: 12, hires_this_month: 2, offers_out: 1 },
  upcoming: [
    { interview_id: "i1", candidate_id: "c1", candidate_name: "Chloe Walsh", job_title: "Backend Engineer", title: "Phone screen", kind: "phone_screen", starts_at: soon, ends_at: null, video_url: "https://meet.example.test/1", mine: true },
    { interview_id: "i2", candidate_id: "c2", candidate_name: "Ada Lovelace", job_title: "Backend Engineer", title: "Technical", kind: "technical", starts_at: soon, ends_at: null, video_url: null, mine: false },
  ],
  upcoming_total: 3,
  feedback_due: [{ interview_id: "i3", candidate_id: "c3", candidate_name: "Keisha Clarke", job_title: "Product Designer", title: "Culture interview", held_at: new Date().toISOString() }],
  feedback_due_total: 1,
  waiting: [{ application_id: "a1", candidate_id: "c4", candidate_name: "Mei Rossi", job_id: "j1", job_title: "Product Manager", stage_name: "Applied", days_waiting: 38 }],
  waiting_total: 12,
  pipelines: [
    { job_id: "j1", title: "Product Manager", reference: "PM-1", is_published: true, is_confidential: false, active: 9, new_this_week: 3, stalled: 2,
      stages: { new: 5, screening: 2, interview: 1, offer: 1 } },
    { job_id: "j2", title: "Quiet Role", reference: "QR-1", is_published: false, is_confidential: false, active: 0, new_this_week: 0, stalled: 0,
      stages: { new: 0, screening: 0, interview: 0, offer: 0 } },
  ],
  open_jobs_total: 7,
  ...over,
});

function open() {
  render(<MemoryRouter><Dashboard /></MemoryRouter>);
}

beforeEach(() => {
  auth.role = "recruiter";
  vi.restoreAllMocks();
  vi.spyOn(client.api, "jobs").mockResolvedValue([]);
  vi.spyOn(client.api, "searchCandidates").mockResolvedValue({ query: "", total: 0, limit: 4, offset: 0, hits: [] });
  vi.spyOn(automation, "followUps").mockResolvedValue([]);
  vi.spyOn(client, "request").mockImplementation(async (path: string) => {
    if (path === "/overview") throw new Error("use overviewApi");
    return [] as never;
  });
});

describe("the overview", () => {
  it.each(["interviewer", "limited"])("does not advertise scheduling or screening to %s", async role => {
    auth.role = role;
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    const search = vi.spyOn(client.api, "searchCandidates");
    open();
    await screen.findByRole("heading", { name: "Needs your attention" });
    expect(screen.queryByRole("navigation", { name: "Your work queue" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Interviews to schedule" })).toBeNull();
    expect(screen.queryByRole("heading", { name: /Profiles to review/ })).toBeNull();
    expect(search).not.toHaveBeenCalled();
  });
  it("keeps one shortcut, to interviews still to book, and says nothing twice", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    open();
    const queue = await screen.findByRole("navigation", { name: "Your work queue" });
    expect(within(queue).getAllByRole("link").map(link => link.getAttribute("href"))).toEqual(["/interviews?view=unscheduled"]);
    // Feedback owed is a tab of Needs your attention; replies are counted on Inbox in the menu.
    expect(screen.queryByRole("link", { name: /Scorecards to submit/ })).toBeNull();
    // The menu and the page's button already lead where the role strip did.
    expect(screen.queryByRole("heading", { name: "Recruiter panel" })).toBeNull();
  });

  it("finds jobs by reference and prioritizes stalled pipelines without changing source data", async () => {
    const data = overview();
    data.pipelines![1]!.stalled = 4;
    data.pipelines![1]!.active = 4;
    vi.spyOn(overviewApi, "load").mockResolvedValue(data);
    open();
    const search = await screen.findByRole("searchbox", { name: "Find an open job" });
    const jobs = search.closest("section")!;
    fireEvent.change(screen.getByLabelText("Prioritize"), { target: { value: "waiting" } });
    expect(jobs.querySelector(".pipeline-row")?.textContent).toContain("Quiet Role");
    expect(data.pipelines![0]!.title).toBe("Product Manager");
    fireEvent.change(search, { target: { value: " pm-1 " } });
    expect(within(jobs).queryByRole("link", { name: /Quiet Role/ })).toBeNull();
    expect(within(jobs).getByRole("link", { name: /Product Manager/ })).toBeTruthy();
    fireEvent.change(search, { target: { value: "missing" } });
    expect(within(jobs).getByText(/No matching jobs/)).toBeTruthy();
    fireEvent.click(within(jobs).getByRole("button", { name: "Clear search" }));
    expect(jobs.querySelectorAll(".pipeline-row")).toHaveLength(2);
  });

  it("leads with this week, compared with last week", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    open();
    const week = await screen.findByLabelText("This week");
    expect(within(week).getByRole("group", { name: "New applications" }).textContent).toContain("30% fewer than last week");
    expect(within(week).getByRole("group", { name: "Waiting over 7 days" }).textContent).toContain("12");
    expect(within(week).getByRole("group", { name: "Hires this month" }).textContent).toContain("1 offer out");
  });

  it("says a small week as counts, not as an alarming percentage", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview({
      this_week: { applications: 0, applications_previous: 3, interviews_upcoming: 0, waiting: 0, hires_this_month: 0, offers_out: 0 },
    }));
    open();
    const tile = within(await screen.findByLabelText("This week")).getByRole("group", { name: "New applications" });
    expect(tile.textContent).toContain("none yet · 3 last week");
    expect(tile.textContent).not.toContain("%");
    expect(tile.querySelector(".bad")).toBeNull();
  });

  it("shows one kind of work at a time: feedback owed, then who has waited longest", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    open();
    const attention = (await screen.findByRole("heading", { name: "Needs your attention" })).closest("section")!;
    const tabs = within(attention).getByRole("group", { name: "What needs you" });
    expect(within(tabs).getAllByRole("button").map((tab) => tab.textContent)).toEqual(["Feedback you owe 1", "Waiting longest 12"]);
    expect(within(attention).getByRole("link", { name: "Give feedback" }).getAttribute("href")).toBe("/candidates/c3?tab=interviews&interview=i3");
    expect(within(attention).queryByText("Mei Rossi")).toBeNull();
    fireEvent.click(within(tabs).getByRole("button", { name: /Waiting longest/ }));
    expect(within(attention).getByRole("link", { name: "Mei Rossi" }).getAttribute("href")).toBe("/candidates/c4?tab=applications");
    expect(within(attention).getByRole("link", { name: /See all 12 in Reports/ }).getAttribute("href")).toBe("/reports?view=detailed&report=waiting");
  });

  it("gives an interviewer their own week, and nothing they cannot act on", async () => {
    auth.role = "interviewer";
    const review = vi.spyOn(client.api, "searchCandidates");
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview({ this_week: { ...overview().this_week, interviews_mine: 1 }, mentions_total: 2 }));
    open();
    // Their numbers live in the sections, not repeated in a stat row or a queue.
    expect(await screen.findByRole("heading", { name: "Interviewer panel" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Your work queue" })).toBeNull();
    expect(screen.queryByLabelText("This week")).toBeNull();
    const attention = screen.getByRole("heading", { name: "Needs your attention" }).closest("section")!;
    expect(within(attention).queryByText("Mei Rossi")).toBeNull();
    expect(within(attention).queryByRole("group", { name: "What needs you" })).toBeNull();
    expect(screen.queryByRole("heading", { name: /Profiles to review/ })).toBeNull();
    expect(review).not.toHaveBeenCalled();
  });

  it("shows each open job with where its people are", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    open();
    const jobs = (await screen.findByRole("heading", { name: /Your open jobs/ })).closest("section")!;
    expect(within(jobs).getByRole("heading", { name: /Your open jobs/ }).textContent).toContain("7");
    expect(within(jobs).getByRole("list", { name: "Pipeline stages" }).textContent).toBe("NewScreeningInterviewOffer");
    const bar = within(jobs).getByRole("img", { name: "Product Manager: New 5, Screening 2, Interview 1, Offer 1" });
    expect(bar.querySelectorAll(".pipeline-segment").length).toBe(4);
    const row = within(jobs).getByRole("link", { name: /Product Manager/ });
    expect(row.getAttribute("href")).toBe("/jobs/j1");
    expect(row.textContent).toContain("3 new this week");
    expect(row.textContent).toContain("2 stalled");
    expect(within(jobs).getByText("No one in process yet")).toBeTruthy();
    expect(within(jobs).getByText("Showing 2 of 7 open jobs")).toBeTruthy();
  });

  it("marks the interviews the person is on, with a way to join", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview());
    open();
    const upcoming = (await screen.findByRole("heading", { name: "Coming up" })).closest("section")!;
    const [first, second] = within(upcoming).getAllByRole("listitem");
    expect(first!.textContent).toContain("You’re on this");
    expect(within(first!).getByRole("link", { name: "Join" }).getAttribute("href")).toBe("https://meet.example.test/1");
    expect(second!.textContent).not.toContain("You’re on this");
    expect(within(upcoming).getByText("and 1 more this week")).toBeTruthy();
  });

  it("offers the next step on each application the reader can move on", async () => {
    const step = { application_id: "a9", candidate_id: "c9", candidate_name: "Asha Menon", job_id: "j1", job_title: "Backend Engineer", since: new Date().toISOString() };
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview({
      feedback_due: [], feedback_due_total: 0,
      next_steps: [{ ...step, kind: "decide" }, { ...step, kind: "new", application_id: "a10", candidate_id: "c10", candidate_name: "Dev Patel" }],
      next_steps_total: { decide: 1, new: 4 },
    }));
    open();
    const attention = await screen.findByRole("region", { name: "Needs your attention" });
    // A decision comes first, with the debrief one click away.
    expect((await within(attention).findByRole("link", { name: "Debrief" })).getAttribute("href")).toBe("/applications/a9/debrief");
    fireEvent.click(within(attention).getByRole("button", { name: /New to review/ }));
    expect(within(attention).getByRole("link", { name: "Review" }).getAttribute("href")).toBe("/candidates/c10?tab=screening&job=j1");
    expect(within(attention).getByText(/and 3 more/)).toBeTruthy();
  });

  it("asks to close a job whose openings are all filled", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview({
      feedback_due: [], feedback_due_total: 0, waiting: [], waiting_total: 0,
      filled_jobs: [{ job_id: "j1", title: "Backend Engineer", hires: 2, openings: 2, still_in: 3 }],
    }));
    open();
    const attention = await screen.findByRole("region", { name: "Needs your attention" });
    expect(await within(attention).findByText(/2 of 2 filled · 3 people still in it/)).toBeTruthy();
    expect(within(attention).getByRole("link", { name: "Close the job" }).getAttribute("href")).toBe("/jobs/j1/settings");
  });

  it("says when there is nothing to do", async () => {
    vi.spyOn(overviewApi, "load").mockResolvedValue(overview({ upcoming: [], upcoming_total: 0, feedback_due: [], feedback_due_total: 0, waiting: [], waiting_total: 0 }));
    open();
    expect(await screen.findByText("A clear week")).toBeTruthy();
    expect(screen.getAllByText("Nothing waiting here").length).toBeGreaterThan(0);
  });
});

describe("interview times", () => {
  it("say today and tomorrow in words", () => {
    const now = new Date(2026, 8, 19, 9, 0);
    expect(whenLabel(new Date(2026, 8, 19, 14, 0).toISOString(), now)).toMatch(/^Today, /);
    expect(whenLabel(new Date(2026, 8, 20, 9, 30).toISOString(), now)).toMatch(/^Tomorrow, /);
    expect(whenLabel(new Date(2026, 8, 23, 16, 0).toISOString(), now)).not.toMatch(/^(Today|Tomorrow)/);
  });
});

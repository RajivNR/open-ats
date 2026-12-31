import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { reportsApi, type HiringPlan } from "../src/api/reports";
import { HiringPlanReport, TeamActivityReport, WeeklySummaryCard } from "../src/components/HiringReports";

afterEach(() => vi.restoreAllMocks());

const plan: HiringPlan = {
  to_hire: 3, at_risk: 1, late: 0, median_days_to_fill: 31.5,
  benchmarks: [{ step: "opened", median_days: 31.5, samples: 9 }, { step: "interview", median_days: 6, samples: 8 }],
  departments: [{ department: "Engineering", open_jobs: 2, openings: 4, hires: 1, to_hire: 3, at_risk: 1 }],
  jobs: [
    { job_id: "j1", title: "Backend Engineer", reference: "ENG-1", department: "Engineering", openings: 2, hires: 0, to_hire: 2,
      opened_at: "2026-08-01T10:00:00Z", days_open: 78, target_filled_by: "2026-10-20", pipeline: { applied: 4, interview: 1 },
      furthest: "interview", projected: "2026-10-24", outlook: "at_risk", why: "Furthest candidate at interview; past hires took about 6 days from there (8 hires).",
      usual_days_to_fill: 31.5 },
    { job_id: "j2", title: "Designer", reference: "DES-1", department: "Engineering", openings: 2, hires: 1, to_hire: 1,
      opened_at: "2026-10-10T10:00:00Z", days_open: 8, target_filled_by: null, pipeline: {}, furthest: null, projected: null,
      outlook: "no_pipeline", why: "Nobody is in the running yet, so there is nothing to forecast.", usual_days_to_fill: 31.5 },
  ],
};

describe("the hiring plan", () => {
  it("shows each job's outlook, forecast and why", async () => {
    vi.spyOn(reportsApi, "hiringPlan").mockResolvedValue(plan);
    render(<MemoryRouter><HiringPlanReport /></MemoryRouter>);
    expect(await screen.findByText("Backend Engineer")).toBeTruthy();
    expect(screen.getAllByText("At risk").length).toBeGreaterThan(0);
    expect(screen.getByText("Nobody in the running")).toBeTruthy();
    expect(screen.getByText(/longer than the usual 32/)).toBeTruthy();
    expect(screen.getByText(/past hires took about 6 days/)).toBeTruthy();
    expect(screen.getByLabelText("In the running for Backend Engineer").textContent).toContain("Interview 1");
    expect(screen.getByText("32 days")).toBeTruthy();
  });
});

describe("team activity", () => {
  it("lists each person's work and what waits on them", async () => {
    vi.spyOn(reportsApi, "teamActivity").mockResolvedValue({ since: "2026-09-18T10:00:00Z", members: [
      { user_id: "u1", name: "Riley Recruiter", role: "recruiter", advanced: 12, rejected: 4, interviews: 3, scorecards: 3,
        feedback_hours: 20, feedback_owed: 1, offers: 2, emails: 30, reply_hours: 70, replies_waiting: 2, open_jobs: 3, active_candidates: 40 },
    ] });
    render(<TeamActivityReport days={30} />);
    expect(await screen.findByText("Riley Recruiter")).toBeTruthy();
    expect(screen.getByText("20 h")).toBeTruthy();
    expect(screen.getByText("3 days")).toBeTruthy();
    expect(screen.getByText(/not a ranking/)).toBeTruthy();
  });
});

describe("the weekly summary", () => {
  it("previews what would be sent, and subscribes", async () => {
    vi.spyOn(reportsApi, "weeklySummary").mockResolvedValue({ subscribed: false, preview_subject: "Your hiring week: 2 new applicants",
      preview_body: "Hello Riley,\n\n- 2 new applicants" });
    const set = vi.spyOn(reportsApi, "setWeeklySummary").mockResolvedValue({ subscribed: true, preview_subject: null, preview_body: null });
    render(<WeeklySummaryCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    expect(screen.getByText("Your hiring week: 2 new applicants")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Email me every Monday" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith(true));
    expect(await screen.findByRole("button", { name: "Stop the email" })).toBeTruthy();
  });
});

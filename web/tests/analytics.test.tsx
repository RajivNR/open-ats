import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { workflows, type Analytics } from "../src/api/workflows";
import { AnalyticsDashboard, periodChange } from "../src/components/AnalyticsDashboard";
import { BarList, niceMax } from "../src/components/charts";

const analytics = (over: Partial<Analytics> = {}): Analytics => ({
  days: 90, start: "2026-06-21T00:00:00Z", end: "2026-09-19T00:00:00Z", stalled_after_days: 7,
  headline: {
    applications: 40, applications_previous: 20, hires: 3, hires_previous: 4, active: 30, open_jobs: 5,
    median_days_to_hire: 14.2, offer_acceptance_pct: null, offers_decided: 0, stalled: 6,
  },
  weekly: [
    { week_start: "2026-09-07", applications: 9, interviews: 4, hires: 1, rejections: 2 },
    { week_start: "2026-09-14", applications: 5, interviews: 3, hires: 2, rejections: 0 },
  ],
  funnel: [
    { kind: "applied", label: "Applied", reached: 40 },
    { kind: "interview", label: "Interview", reached: 10 },
    { kind: "hired", label: "Hired", reached: 3 },
  ],
  stages_now: [{ kind: "screen", label: "Screen", applications: 12, avg_days: 9.4 }],
  time_in_stage: [
    { kind: "review", label: "Review", avg_days: 3.2, median_days: 2, entries: 20 },
    { kind: "offer", label: "Offer", avg_days: 8.5, median_days: 8, entries: 5 },
  ],
  sources: [{ source: "Employee referral", applications: 13, hires: 2, rejected: 1 }],
  rejections: [{ reason: "Skills gap", count: 4 }],
  jobs: [{ job_id: "j1", reference: "ENG-1", title: "Backend Engineer", status: "open", active: 7, new_applications: 10, hires: 1, stalled: 2, days_open: 12 }],
  ...over,
});

function open(props: Partial<Parameters<typeof AnalyticsDashboard>[0]> = {}) {
  const onDays = vi.fn();
  const onJob = vi.fn();
  render(<MemoryRouter><AnalyticsDashboard days={90} job="" jobs={[]} onDays={onDays} onJob={onJob} {...props} /></MemoryRouter>);
  return { onDays, onJob };
}

beforeEach(() => vi.restoreAllMocks());

describe("the analytics dashboard", () => {
  it("leads with headline numbers, each against the previous period", async () => {
    vi.spyOn(workflows, "analytics").mockResolvedValue(analytics());
    open();
    const applications = await screen.findByRole("group", { name: "Applications" });
    expect(applications.textContent).toContain("40");
    expect(applications.textContent).toContain("100% more than the previous period");
    expect(screen.getByRole("group", { name: "Hires" }).textContent).toContain("25% fewer than the previous period");
    expect(screen.getByRole("group", { name: "Median time to hire" }).textContent).toContain("14 days");
    expect(screen.getByRole("group", { name: "Offer acceptance" }).textContent).toContain("No offers decided yet");
    expect(screen.getByRole("group", { name: "In the pipeline" }).textContent).toMatch(/6 waiting over 7 days/);
  });

  it("shows the funnel as a share of applicants, and every chart as a table on request", async () => {
    vi.spyOn(workflows, "analytics").mockResolvedValue(analytics());
    open();
    const funnel = (await screen.findByRole("heading", { name: "Hiring funnel" })).closest("section")!;
    expect(within(funnel).getByLabelText("Interview: 10, 25% of applied")).toBeTruthy();
    fireEvent.click(within(funnel).getByRole("button", { name: "Show table" }));
    expect(within(funnel).getByRole("row", { name: /Hired 3 8%/ })).toBeTruthy();
  });

  it("highlights only the stages slower than the stalled threshold", async () => {
    vi.spyOn(workflows, "analytics").mockResolvedValue(analytics());
    open();
    const card = (await screen.findByRole("heading", { name: "Time in each stage" })).closest("section")!;
    const fills = [...card.querySelectorAll(".bar-fill")].map((fill) => fill.className);
    expect(fills).toEqual(["bar-fill muted", "bar-fill series-1"]);
    expect(within(card).getByText(/slow/)).toBeTruthy();
  });

  it("asks the page to change the period and job, and reloads for the new slice", async () => {
    const load = vi.spyOn(workflows, "analytics").mockResolvedValue(analytics());
    const { onDays, onJob } = open({ jobs: [{ job_id: "j1", title: "Backend Engineer", reference: "ENG-1" } as never] });
    await screen.findByRole("group", { name: "Applications" });
    fireEvent.change(screen.getByLabelText("Period"), { target: { value: "30" } });
    fireEvent.change(screen.getByLabelText("Job"), { target: { value: "j1" } });
    expect(onDays).toHaveBeenCalledWith(30);
    expect(onJob).toHaveBeenCalledWith("j1");
    expect(load).toHaveBeenCalledWith(90, "");
  });

  it("says so plainly when nothing happened in the period", async () => {
    vi.spyOn(workflows, "analytics").mockResolvedValue(analytics({
      headline: { applications: 0, applications_previous: 0, hires: 0, hires_previous: 0, active: 0, open_jobs: 1,
        median_days_to_hire: null, offer_acceptance_pct: null, offers_decided: 0, stalled: 0 },
    }));
    open();
    expect(await screen.findByText("No hiring activity yet")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Median time to hire" }).textContent).toContain("No hires in the last 90 days");
  });

  it("reports a failed load with a way to try again", async () => {
    const load = vi.spyOn(workflows, "analytics").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(analytics());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("group", { name: "Applications" })).toBeTruthy();
  });
});

describe("the weekly chart", () => {
  it("shows applications, interviews, hires and rejections, each named with its total", async () => {
    vi.spyOn(workflows, "analytics").mockResolvedValue(analytics());
    open();
    const card = (await screen.findByRole("heading", { name: /interviews, hires and rejections by week/ })).closest("section")!;
    const legend = [...card.querySelectorAll(".chart-legend li")].map((item) => item.textContent);
    expect(legend).toEqual(["Applications14", "Interviews7", "Hires3", "Rejected2"]);
    fireEvent.click(within(card).getByRole("button", { name: "Show table" }));
    expect(within(card).getByRole("row", { name: /Applications Interviews Hires Rejected/ })).toBeTruthy();
    expect(within(card).getAllByRole("row")[1]!.textContent).toMatch(/9412$/);
  });
});

describe("chart pieces", () => {
  it("words a change for people", () => {
    expect(periodChange(5, 5, true)).toMatchObject({ direction: "flat", good: null });
    expect(periodChange(3, 0, true)).toMatchObject({ text: "up from none in the previous period", good: true });
    expect(periodChange(2, 4, true)).toMatchObject({ direction: "down", good: false });
  });

  it("rounds axes up to clean numbers", () => {
    expect([niceMax(0), niceMax(7), niceMax(43), niceMax(180)]).toEqual([1, 10, 50, 200]);
  });

  it("keeps every bar to scale against the largest", () => {
    const { container } = render(<BarList bars={[{ label: "A", value: 40 }, { label: "B", value: 30 }, { label: "C", value: 0 }]} />);
    // Each bar is a fraction of the same track, so the ratios are the values over the largest.
    const ratios = [...container.querySelectorAll<HTMLElement>(".bar-fill")]
      // jsdom works the formula out: calc((100% - 120px) * 0.75) reads back as calc(75% - 90px).
      .map((fill) => Number(fill.style.width.match(/([0-9.]+)%/)![1]) / 100);
    expect(ratios).toEqual([1, 0.75, 0]);
  });
});

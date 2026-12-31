// A new organization's first day: the setup list on the Overview, scorecard
// ratings that say what they mean, and scheduling an interview stage's interview.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { workflows } from "../src/api/workflows";
import { ApplicationWorkflows } from "../src/components/ApplicationWorkflows";
import { SCHEDULE_EVENT } from "../src/components/Interviews";
import { ratingLabel } from "../src/components/Scorecards";
import { SetupChecklist, setupApi, type SetupProgress } from "../src/components/SetupChecklist";

const auth = vi.hoisted(() => ({ role: "owner" }));
vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: auth.role, org_id: "org", email: "me@example.test", full_name: "Maya Owner" } }),
  useIdentity: () => ({ user_id: "me", role: auth.role, org_id: "org", email: "me@example.test", full_name: "Maya Owner" }),
}));

const progress = (done: string[]): SetupProgress => ({
  timezone: "UTC",
  steps: (["email", "timezone", "team", "careers_brand", "first_job", "candidate_emails"] as const)
    .map((key) => ({ key, done: done.includes(key) })),
});

beforeEach(() => {
  auth.role = "owner";
  localStorage.clear();
});
afterEach(() => vi.restoreAllMocks());

describe("getting set up", () => {
  it("lists what is left, with the next step first to act on", async () => {
    vi.spyOn(setupApi, "load").mockResolvedValue(progress(["email", "team"]));
    render(<MemoryRouter><SetupChecklist /></MemoryRouter>);
    const list = await screen.findByRole("region", { name: "Get set up" });
    expect(within(list).getByText(/2 of 6 done/)).toBeTruthy();
    const next = within(list).getByRole("link", { name: "Choose time zone" });
    expect(next.getAttribute("href")).toBe("/settings/organization");
    expect(next.className).toBe("button");
    expect(within(list).queryByRole("link", { name: "Review emails" })).toBeNull();
    fireEvent.click(within(list).getByRole("button", { name: "View all steps" }));
    expect(within(list).getByRole("link", { name: "Review emails" }).getAttribute("href")).toBe("/settings/automation");
    // Done steps are marked, with nothing left to press.
    expect(within(list).queryByRole("link", { name: "Set up email" })).toBeNull();
    expect(within(list).getByText("Set up email").parentElement!.textContent).toContain("(done)");
    fireEvent.click(within(list).getByRole("button", { name: "Show next step" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
  });

  it("goes away when everything is done, or when hidden", async () => {
    const load = vi.spyOn(setupApi, "load").mockResolvedValue(progress(["email", "timezone", "team", "careers_brand", "first_job", "candidate_emails"]));
    const { unmount } = render(<MemoryRouter><SetupChecklist /></MemoryRouter>);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(screen.queryByRole("region", { name: "Get set up" })).toBeNull();
    unmount();

    load.mockResolvedValue(progress([]));
    const again = render(<MemoryRouter><SetupChecklist /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Hide this list" }));
    expect(screen.queryByRole("region", { name: "Get set up" })).toBeNull();
    again.unmount();
    load.mockClear();
    render(<MemoryRouter><SetupChecklist /></MemoryRouter>);
    expect(load).not.toHaveBeenCalled();
  });

  it("is not shown to people who cannot change settings", async () => {
    auth.role = "recruiter";
    const load = vi.spyOn(setupApi, "load").mockResolvedValue(progress([]));
    render(<MemoryRouter><SetupChecklist /></MemoryRouter>);
    expect(load).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Get set up" })).toBeNull();
  });
});

describe("scorecard ratings", () => {
  it("say which end is good", () => {
    expect([1, 2, 3, 4].map((value) => ratingLabel(value, 1, 4))).toEqual([
      "1 · Well below the bar", "2 · Below the bar", "3 · Meets the bar", "4 · Above the bar",
    ]);
    expect(ratingLabel(5, 1, 5)).toBe("5 · Well above the bar");
    expect([0, 5, 10].map((value) => ratingLabel(value, 0, 10))).toEqual(["0 · lowest", "5", "10 · highest"]);
  });
});

describe("an interview stage with no interview booked", () => {
  const stage = (id: string, name: string, is_terminal = false) =>
    ({ job_stage_id: id, stage_name: name, is_terminal, cards: [] }) as unknown as client.StageColumn;
  const profile = (planned: boolean) => ({
    can_edit: true, can_message: true,
    candidate: { id: "candidate", first_name: "Priya", last_name: "Sharma" },
    emails: [], phones: [], links: [], work_experience: [], education: [], skills: [], documents: [],
    applications: [{ application_id: "application", job_id: "job", job_title: "Backend Engineer", job_reference: "ENG-1",
      status: "active", stage_name: "Interview", stage_kind: "interview", stage_interview_planned: planned,
      applied_at: "2026-10-01T00:00:00Z", can_manage: true }],
    latest_parse: null, unconfirmed: 0,
  }) as unknown as client.Profile;

  beforeEach(() => {
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([]);
    vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", can_manage: true, cards: [],
      columns: [stage("s-applied", "Applied"), stage("s-interview", "Interview"), stage("s-offer", "Offer"), stage("s-hired", "Hired", true)] } as never);
    vi.spyOn(client.api, "job").mockResolvedValue({ salary_currency: "INR", salary_interval: "year" } as never);
    vi.spyOn(workflows, "offers").mockResolvedValue([]);
  });

  it("leads with scheduling it, and opens the scheduling form", async () => {
    const opened = vi.fn();
    window.addEventListener(SCHEDULE_EVENT, opened);
    render(<MemoryRouter><ApplicationWorkflows profile={profile(false)} onChanged={vi.fn()} /></MemoryRouter>);
    const row = await screen.findByRole("group", { name: "Change this application" });
    await waitFor(() => expect(within(row).getByRole("button", { name: "Move to Offer" }).className).toBe("secondary"));
    const schedule = within(row).getByRole("link", { name: "Schedule interview" });
    expect(row.firstElementChild).toBe(schedule);
    expect(schedule.getAttribute("href")).toBe("/?tab=interviews&schedule=application");
    fireEvent.click(schedule);
    expect((opened.mock.calls[0]![0] as CustomEvent).detail).toBe("application");
    window.removeEventListener(SCHEDULE_EVENT, opened);
  });

  it("moves on as usual once one is booked", async () => {
    render(<MemoryRouter><ApplicationWorkflows profile={profile(true)} onChanged={vi.fn()} /></MemoryRouter>);
    const row = await screen.findByRole("group", { name: "Change this application" });
    await waitFor(() => expect(within(row).getAllByRole("button")[0]!.textContent).toBe("Move to Offer"));
    expect(within(row).queryByRole("link", { name: "Schedule interview" })).toBeNull();
  });
});

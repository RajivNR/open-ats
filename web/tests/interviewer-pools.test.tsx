import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import {
  loadLabel, poolsApi, progressLabel, type InterviewerPoolDetail, type InterviewerPoolMember, type InterviewerSuggestions,
} from "../src/api/pools";
import { scheduling } from "../src/api/scheduling";
import { InterviewLimitSettings, InterviewerPoolSettings } from "../src/components/InterviewerPools";
import { InterviewsSection } from "../src/components/Interviews";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" } }),
}));

const member = (over: Partial<InterviewerPoolMember>): InterviewerPoolMember => ({
  user_id: "u", full_name: "Someone", email: "someone@example.test", stage: "qualified",
  stage_since: "2026-09-01T00:00:00Z", shadows: 0, reverse_shadows: 0, ready: false, next_stage: null,
  steps: [{ from_stage: null, to_stage: "qualified", early: false, note: null, decided_by_name: "Me", decided_at: "2026-09-01T00:00:00Z" }],
  ...over,
});

const detail = (over: Partial<InterviewerPoolDetail> = {}): InterviewerPoolDetail => ({
  id: "p1", name: "System design", description: null, shadows_required: 2, reverse_shadows_required: 1,
  is_active: true, qualified: 1, in_training: 2,
  members: [
    member({ user_id: "quinn", full_name: "Quinn Lead" }),
    member({ user_id: "tara", full_name: "Tara Trainee", stage: "shadow", shadows: 2, ready: true, next_stage: "reverse_shadow" }),
    member({ user_id: "uma", full_name: "Uma New", stage: "shadow", shadows: 0, next_stage: "reverse_shadow" }),
  ],
  ...over,
});

const week = (people: InterviewerSuggestions["people"]): InterviewerSuggestions => ({
  week_start: "2026-09-28T00:00:00Z", week_end: "2026-10-05T00:00:00Z", shadows_required: 2,
  reverse_shadows_required: 1, people,
});

describe("labels", () => {
  it("says how far a trainee has come and how full a week is", () => {
    const pool = { shadows_required: 2, reverse_shadows_required: 1 };
    expect(progressLabel({ stage: "shadow", shadows: 1, reverse_shadows: 0 }, pool)).toBe("Shadowed 1 of 2");
    expect(progressLabel({ stage: "reverse_shadow", shadows: 5, reverse_shadows: 3 }, pool)).toBe("Led 1 of 1");
    expect(progressLabel({ stage: "qualified", shadows: 0, reverse_shadows: 0 }, pool)).toBe("Qualified");
    expect(loadLabel({ interviews_that_week: 2, weekly_limit: 5 })).toBe("2 of 5 this week");
    expect(loadLabel({ interviews_that_week: 2, weekly_limit: null })).toBe("2 this week");
  });
});

describe("pools in Settings", () => {
  beforeEach(() => {
    vi.spyOn(client.api, "members").mockResolvedValue([
      { user_id: "quinn", full_name: "Quinn Lead", email: "q@example.test", role: "interviewer" },
      { user_id: "vic", full_name: "Vic Newcomer", email: "v@example.test", role: "recruiter" },
    ]);
    vi.spyOn(poolsApi, "suggestions").mockResolvedValue(week([
      { user_id: "quinn", full_name: "Quinn Lead", stage: "qualified", shadows: 0, reverse_shadows: 0, ready: false,
        interviews_that_week: 3, weekly_limit: 3, at_limit: true },
    ]));
  });

  it("creates a pool and opens it", async () => {
    vi.spyOn(poolsApi, "list").mockResolvedValue([]);
    const create = vi.spyOn(poolsApi, "create").mockResolvedValue(detail({ members: [] }));
    vi.spyOn(poolsApi, "get").mockResolvedValue(detail({ members: [] }));
    render(<InterviewerPoolSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "New pool" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "System design" } });
    fireEvent.change(screen.getByLabelText("Shadowed interviews before leading"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Add pool" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith({ name: "System design", shadows_required: 3, reverse_shadows_required: 2 }));
    expect(await screen.findByText("Nobody is in this pool yet.")).toBeTruthy();
  });

  it("signs off a trainee who is ready, and asks why for one who is not", async () => {
    vi.spyOn(poolsApi, "list").mockResolvedValue([{ id: "p1", name: "System design", description: null, shadows_required: 2,
      reverse_shadows_required: 1, is_active: true, qualified: 1, in_training: 2 }]);
    vi.spyOn(poolsApi, "get").mockResolvedValue(detail());
    const advance = vi.spyOn(poolsApi, "advance").mockResolvedValue(detail());
    render(<InterviewerPoolSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Open" }));
    const table = await screen.findByRole("table", { name: "Pool members" });
    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]!).getByText("3 of 3 this week")).toBeTruthy();
    expect(within(rows[2]!).getByText("Ready to sign off")).toBeTruthy();
    expect(within(rows[2]!).getByText("Shadowed 2 of 2")).toBeTruthy();

    fireEvent.click(within(rows[2]!).getByRole("button", { name: "Move on to leading" }));
    fireEvent.click(within(rows[2]!).getByRole("button", { name: "Sign off" }));
    await waitFor(() => expect(advance).toHaveBeenCalledWith("p1", "tara", null));

    fireEvent.click(within(rows[3]!).getByRole("button", { name: "Move on to leading" }));
    const sign = within(rows[3]!).getByRole("button", { name: "Sign off" }) as HTMLButtonElement;
    expect(sign.disabled).toBe(true);
    fireEvent.change(within(rows[3]!).getByLabelText("They have not done enough yet. Why move them on now?"),
      { target: { value: "Led these at her last company" } });
    fireEvent.click(sign);
    await waitFor(() => expect(advance).toHaveBeenLastCalledWith("p1", "uma", "Led these at her last company"));
  });

  it("adds someone at the stage chosen", async () => {
    vi.spyOn(poolsApi, "list").mockResolvedValue([{ id: "p1", name: "System design", description: null, shadows_required: 2,
      reverse_shadows_required: 1, is_active: true, qualified: 1, in_training: 2 }]);
    vi.spyOn(poolsApi, "get").mockResolvedValue(detail());
    const add = vi.spyOn(poolsApi, "addMember").mockResolvedValue(detail());
    render(<InterviewerPoolSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Open" }));
    const person = await screen.findByLabelText("Person to add") as HTMLSelectElement;
    // Only people not already in the pool are offered.
    await waitFor(() => expect([...person.options].map((o) => o.textContent)).toEqual(["Add someone…", "Vic Newcomer"]));
    fireEvent.change(person, { target: { value: "vic" } });
    fireEvent.change(screen.getByLabelText("Starting stage"), { target: { value: "qualified" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to pool" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("p1", "vic", "qualified"));
  });
});

describe("a weekly limit", () => {
  it("saves a number, and nothing for no limit", async () => {
    vi.spyOn(poolsApi, "myLimit").mockResolvedValue({ weekly_limit: null });
    const save = vi.spyOn(poolsApi, "setMyLimit").mockResolvedValueOnce({ weekly_limit: 4 }).mockResolvedValueOnce({ weekly_limit: null });
    render(<InterviewLimitSettings />);
    const field = await screen.findByLabelText("Most interviews in a week");
    fireEvent.change(field, { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(4));
    expect(await screen.findByText(/warn before giving you more than 4/)).toBeTruthy();
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith(null));
  });
});

describe("scheduling from a pool", () => {
  it("lists the pool lightest week first, warns about a lone trainee and a full week, and sends the pool", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([
      { user_id: "quinn", full_name: "Quinn Lead", email: "q@example.test", role: "interviewer" },
      { user_id: "tara", full_name: "Tara Trainee", email: "t@example.test", role: "interviewer" },
      { user_id: "zoe", full_name: "Zoe Outside", email: "z@example.test", role: "recruiter" },
    ]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    vi.spyOn(scheduling, "requests").mockResolvedValue([]);
    vi.spyOn(poolsApi, "list").mockResolvedValue([{ id: "p1", name: "System design", description: null, shadows_required: 2,
      reverse_shadows_required: 1, is_active: true, qualified: 1, in_training: 1 }]);
    vi.spyOn(poolsApi, "suggestions").mockResolvedValue(week([
      { user_id: "quinn", full_name: "Quinn Lead", stage: "qualified", shadows: 0, reverse_shadows: 0, ready: false,
        interviews_that_week: 2, weekly_limit: 2, at_limit: true },
      { user_id: "tara", full_name: "Tara Trainee", stage: "shadow", shadows: 1, reverse_shadows: 0, ready: false,
        interviews_that_week: 0, weekly_limit: null, at_limit: false },
    ]));
    const schedule = vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job", job_title: "Engineer",
      status: "active", current_stage_id: null, current_stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Schedule interview" }));
    fireEvent.change(await screen.findByLabelText("Interviewer pool"), { target: { value: "p1" } });

    const pool = await screen.findByRole("group", { name: "From the pool, lightest week first" });
    expect(within(pool).getByText("2 of 2 this week · at limit")).toBeTruthy();
    expect(within(pool).getByText(/Shadowing, shadowed 1 of 2/)).toBeTruthy();
    // Pool members are not offered twice.
    expect(screen.getAllByText("Tara Trainee")).toHaveLength(1);
    expect(screen.getByText("Zoe Outside")).toBeTruthy();

    fireEvent.click(within(pool).getByRole("checkbox", { name: /Tara Trainee/ }));
    expect(screen.getByText(/Add a qualified interviewer from the pool/)).toBeTruthy();
    fireEvent.click(within(pool).getByRole("checkbox", { name: /Quinn Lead/ }));
    expect(screen.queryByText(/Add a qualified interviewer from the pool/)).toBeNull();
    expect(screen.getByText(/Quinn Lead is at their weekly limit/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "System design" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(schedule).toHaveBeenCalled());
    expect(schedule.mock.calls[0]![1]).toMatchObject({ pool_id: "p1", participant_user_ids: ["tara", "quinn"] });
  });
});

describe("choosing a pool", () => {
  it("puts the qualified member with the lightest week on the panel", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([
      { user_id: "quinn", full_name: "Quinn Lead", email: "q@example.test", role: "interviewer" },
      { user_id: "rhea", full_name: "Rhea Second", email: "r@example.test", role: "interviewer" },
    ]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    vi.spyOn(scheduling, "requests").mockResolvedValue([]);
    vi.spyOn(poolsApi, "list").mockResolvedValue([{ id: "p1", name: "System design", description: null, shadows_required: 2,
      reverse_shadows_required: 1, is_active: true, qualified: 2, in_training: 0 }]);
    vi.spyOn(poolsApi, "suggestions").mockResolvedValue(week([
      { user_id: "quinn", full_name: "Quinn Lead", stage: "qualified", shadows: 0, reverse_shadows: 0, ready: false,
        interviews_that_week: 0, weekly_limit: null, at_limit: false },
      { user_id: "rhea", full_name: "Rhea Second", stage: "qualified", shadows: 0, reverse_shadows: 0, ready: false,
        interviews_that_week: 3, weekly_limit: null, at_limit: false },
    ]));
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job", job_title: "Engineer",
      status: "active", current_stage_id: null, current_stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Schedule interview" }));
    expect(await screen.findByText(/Nobody is on the panel yet/)).toBeTruthy();
    fireEvent.change(await screen.findByLabelText("Interviewer pool"), { target: { value: "p1" } });
    const pool = await screen.findByRole("group", { name: "From the pool, lightest week first" });
    await waitFor(() => expect((within(pool).getByRole("checkbox", { name: /Quinn Lead/ }) as HTMLInputElement).checked).toBe(true));
    expect((within(pool).getByRole("checkbox", { name: /Rhea Second/ }) as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByText(/Nobody is on the panel yet/)).toBeNull();
  });
});

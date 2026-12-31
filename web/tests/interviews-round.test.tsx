import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { interviewsApi, type Debrief, type Load } from "../src/api/interviews";
import { InterviewDayForm, optionLabel } from "../src/components/InterviewDay";
import { InterviewerLoadPage, MyInterviewing, hoursLabel } from "../src/components/InterviewerLoad";
import { DebriefPage } from "../src/pages/Debrief";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" } }),
  useIdentity: () => ({ user_id: "me", role: "recruiter", org_id: "org", email: "me@example.test", full_name: "Me" }),
}));

afterEach(() => vi.restoreAllMocks());

const debrief = (over: Partial<Debrief> = {}): Debrief => ({
  application_id: "app", candidate_id: "cand", candidate_name: "Ada Lovelace", job_title: "Engineer",
  status: "active", stage_id: "s1", stage_name: "Interview", locked: false, owed: [],
  interviews: [{ id: "i1", title: "Systems", stage_name: "Interview", scheduled_start: "2026-09-01T09:00:00Z",
    panel: [{ user_id: "ivy", name: "Ivy", sent: true }, { user_id: "ian", name: "Ian", sent: false }] }],
  criteria: [{ name: "Role competency", kind: "rating", split: true, cells: [
    { scorecard_id: "sc1", interviewer: "Ivy", interview_title: "Systems", rating: 4, scale_max: 4, yes_no: null, text: null, note: "Deep" },
    { scorecard_id: "sc2", interviewer: "Ian", interview_title: "Culture", rating: 1, scale_max: 4, yes_no: null, text: null, note: null },
  ] }],
  verdicts: [
    { scorecard_id: "sc1", interviewer: "Ivy", interview_title: "Systems", overall: "strong_yes", summary: "Great", submitted_at: "2026-09-01T11:00:00Z" },
    { scorecard_id: "sc2", interviewer: "Ian", interview_title: "Culture", overall: "no", summary: null, submitted_at: "2026-09-01T12:00:00Z" },
  ],
  disagreements: ["Overall, 1 for and 1 against.", "Role competency: rated from 1 to 4."],
  votes: [{ user_id: "ian", name: "Ian", vote: "no", note: "Shallow", voted_at: "2026-09-02T09:00:00Z" }],
  tally: { no: 1 }, my_vote: null, can_vote: true, can_decide: true,
  later_stages: [{ id: "s2", name: "Offer" }], decisions: [], ...over,
});

const renderDebrief = () => render(<MemoryRouter initialEntries={["/applications/app/debrief"]}>
  <Routes><Route path="/applications/:applicationId/debrief" element={<DebriefPage />} /></Routes></MemoryRouter>);

describe("the debrief", () => {
  it("shows what someone owes, and nothing of the panel, until their feedback is in", async () => {
    vi.spyOn(interviewsApi, "debrief").mockResolvedValue(debrief({
      locked: true, owed: [{ interview_id: "i2", title: "Culture" }], verdicts: [], criteria: [], disagreements: [],
      votes: [], tally: {}, can_vote: false, can_decide: false,
    }));
    renderDebrief();
    expect(await screen.findByRole("heading", { name: "Send your own feedback first" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Culture" }).getAttribute("href")).toBe("/candidates/cand?tab=interviews&interview=i2");
    expect(screen.queryByText("Recommendations")).toBeNull();
  });

  it("lays out the panel, its disagreements and votes, and records a vote and the decision", async () => {
    vi.spyOn(interviewsApi, "debrief").mockResolvedValue(debrief());
    const vote = vi.spyOn(interviewsApi, "vote").mockResolvedValue(debrief({ my_vote: { user_id: "me", name: "Me", vote: "yes", note: null, voted_at: "2026-09-02T10:00:00Z" } }));
    const decide = vi.spyOn(interviewsApi, "decide").mockResolvedValue(debrief({ stage_id: "s2", stage_name: "Offer", stage_kind: "offer", votes: [], tally: {} }));
    renderDebrief();
    expect(await screen.findByText("Role competency: rated from 1 to 4.")).toBeTruthy();
    expect(screen.getByText("Still to send feedback: Ian.")).toBeTruthy();
    expect(screen.getByText("Disagreement")).toBeTruthy();
    expect(screen.getByText("4 / 4")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: "Yes" }));
    fireEvent.click(screen.getByRole("button", { name: "Vote" }));
    await waitFor(() => expect(vote).toHaveBeenCalledWith("app", "yes", null));

    fireEvent.change(screen.getByLabelText("Note (optional)"), { target: { value: "Strong systems" } });
    fireEvent.click(screen.getByRole("button", { name: "Record the decision" }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("app", {
      outcome: "advance", to_stage_id: "s2", reason_code_id: null, note: "Strong systems" }));

    // Said plainly, with the step that follows, rather than a fresh vote at Offer.
    expect(await screen.findByText("Ada Lovelace moved to Offer.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Draft the offer" }).getAttribute("href")).toBe("/candidates/cand?tab=applications");
    expect(screen.queryByRole("button", { name: "Record the decision" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Debrief Offer here" }));
    expect(screen.getByRole("button", { name: "Record the decision" })).toBeTruthy();
  });

  it("needs a reason to put on hold or not progress", async () => {
    vi.spyOn(interviewsApi, "debrief").mockResolvedValue(debrief());
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([{ id: "r1", code: "skills_gap", label: "Skills gap", category: "rejection", requires_note: false } as client.ReasonCode]);
    const decide = vi.spyOn(interviewsApi, "decide").mockResolvedValue(debrief({ status: "rejected", can_decide: false }));
    renderDebrief();
    fireEvent.click(await screen.findByRole("radio", { name: "Not progressing" }));
    const button = screen.getByRole("button", { name: "Record the decision" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    await screen.findByRole("option", { name: "Skills gap" });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "r1" } });
    fireEvent.click(button);
    await waitFor(() => expect(decide).toHaveBeenCalledWith("app", expect.objectContaining({ outcome: "reject", reason_code_id: "r1" })));
  });
});

describe("planning an interview day", () => {
  it("finds times for the sessions in order and schedules the chosen one", async () => {
    vi.spyOn(client.api, "members").mockResolvedValue([
      { user_id: "ivy", full_name: "Ivy", email: "ivy@example.test", role: "interviewer" },
      { user_id: "ian", full_name: "Ian", email: "ian@example.test", role: "interviewer" },
    ]);
    const option = { start: "2026-11-03T09:00:00Z", end: "2026-11-03T11:00:00Z",
      sessions: [{ start: "2026-11-03T09:00:00Z", end: "2026-11-03T10:00:00Z" }, { start: "2026-11-03T10:15:00Z", end: "2026-11-03T11:00:00Z" }] };
    const suggest = vi.spyOn(interviewsApi, "suggestDay").mockResolvedValue({ options: [option], missing_hours: [], unreadable: ["Ian"] });
    const schedule = vi.spyOn(interviewsApi, "scheduleDay").mockResolvedValue([]);
    const done = vi.fn();
    render(<InterviewDayForm applicationId="app" onScheduled={done} />);
    const find = screen.getByRole("button", { name: "Find times" }) as HTMLButtonElement;
    expect(find.disabled).toBe(true);
    const ivy = await screen.findAllByRole("checkbox", { name: "Ivy" });
    fireEvent.click(ivy[0]!);
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Ian" })[1]!);
    fireEvent.click(find);
    await waitFor(() => expect(suggest).toHaveBeenCalled());
    const body = suggest.mock.calls[0]![1];
    expect(body.sessions).toEqual([{ duration_minutes: 60, participant_user_ids: ["ivy"] }, { duration_minutes: 45, participant_user_ids: ["ian"] }]);
    expect(await screen.findByText(optionLabel(option))).toBeTruthy();
    expect(screen.getByText(/Ian: calendar could not be read/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Schedule the day" }));
    await waitFor(() => expect(schedule).toHaveBeenCalledWith("app", expect.objectContaining({
      title: "Interview day", start: option.start, break_minutes: 15, send_invites: true })));
    expect(done).toHaveBeenCalledWith([]);
  });
});

const load = (over: Partial<Load> = {}): Load => ({
  week_start: "2026-10-12", feedback_days: 2, everyone: true,
  people: [{ user_id: "ivy", name: "Ivy", job_title: "Engineering Manager", weekly_limit: 2, this_week: 3, next_week: 1,
    owed: 2, overdue: 1, sent_90_days: 5, median_hours_to_feedback: 17, over_limit: true }],
  ...over,
});

describe("interviewer load", () => {
  it("reads hours as people would say them", () => {
    expect(hoursLabel(null)).toBe("—");
    expect(hoursLabel(0.5)).toBe("under an hour");
    expect(hoursLabel(17)).toBe("17 hours");
    expect(hoursLabel(50)).toBe("2 days");
  });

  it("shows each person's week against their limit and their feedback speed", async () => {
    vi.spyOn(interviewsApi, "load").mockResolvedValue(load());
    render(<MemoryRouter><InterviewerLoadPage /></MemoryRouter>);
    expect(await screen.findByText("Over limit")).toBeTruthy();
    expect(screen.getByText("3 of 2", { exact: false })).toBeTruthy();
    expect(screen.getByText("1 late")).toBeTruthy();
    expect(screen.getByText("17 hours")).toBeTruthy();
  });

  it("lets each person say how candidates see them", async () => {
    vi.spyOn(interviewsApi, "profile").mockResolvedValue({ job_title: null });
    vi.spyOn(interviewsApi, "load").mockResolvedValue(load({ everyone: false }));
    const save = vi.spyOn(interviewsApi, "saveProfile").mockResolvedValue({ job_title: "Staff Engineer" });
    render(<MemoryRouter><MyInterviewing /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Your job title"), { target: { value: "Staff Engineer" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("Staff Engineer"));
    expect(await screen.findByText(/This week 3 interviews of your 2/)).toBeTruthy();
  });
});

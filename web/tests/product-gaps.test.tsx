import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { InterviewsSection } from "../src/components/Interviews";
import { ScorecardSettings } from "../src/components/ScorecardSettings";

vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { user_id: "user", role: "admin" } }) }));

describe("interview product gaps", () => {
  it("offers a calendar download only for an interview with a start time", async () => {
    const row = { id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Technical discussion", status: "scheduled", scheduled_start: "2026-10-01T09:00:00Z",
      scheduled_end: null, timezone: "UTC", location_text: null, video_url: null, cancelled_reason: null,
      participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false };
    vi.spyOn(client.api, "interviews").mockResolvedValue([row, { ...row, id: "unscheduled", scheduled_start: null }]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    const link = await screen.findByRole("link", { name: "Download calendar event" });
    expect(link.getAttribute("href")).toBe("/api/applications/application/interviews/interview/calendar");
    expect(screen.getAllByRole("link", { name: "Download calendar event" })).toHaveLength(1);
  });

  it("preserves form values after a failed save and permits retry", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue({ templates: [], stages: [] });
    render(<ScorecardSettings />);
    fireEvent.click(screen.getByRole("button", { name: "Create scorecard template" }));
    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Engineering" } });
    fireEvent.change(screen.getByLabelText("Criterion 1"), { target: { value: "Problem solving" } });
    request.mockRejectedValueOnce(new Error("Offline"));
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await screen.findByRole("alert");
    expect((screen.getByLabelText("Template name") as HTMLInputElement).value).toBe("Engineering");
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(screen.queryByLabelText("Template name")).toBeNull());
    const saves = request.mock.calls.filter(([, options]) => options?.method === "POST");
    expect(saves).toHaveLength(2);
    expect(JSON.parse(saves[1][1]!.body as string).attributes[0].name).toBe("Problem solving");
  });

  it("submits yes/no and written criteria while leaving optional ratings unanswered", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([{
      id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Discussion", status: "scheduled", scheduled_start: "2026-09-01T09:00:00Z", scheduled_end: null,
      timezone: null, location_text: null, video_url: null, cancelled_reason: null,
      participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false,
    }]);
    vi.spyOn(client.api, "scorecardAttributes").mockResolvedValue([
      { id: "boolean", name: "Demonstrated skill", kind: "yes_no", is_required: true,
        description: null, scale_min: 1, scale_max: 4, position: 0 },
      { id: "written", name: "Evidence", kind: "text", is_required: true,
        description: null, scale_min: 1, scale_max: 4, position: 1 },
      { id: "optional", name: "Optional rating", kind: "rating", is_required: false,
        description: null, scale_min: 1, scale_max: 4, position: 2 },
    ]);
    const submit = vi.spyOn(client.api, "submitScorecard").mockResolvedValue({ id: "feedback",
      submitted_by: "user", submitted_by_name: "Recruiter", overall: "yes", summary: null,
      submitted_at: null, responses: [] });
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Submit scorecard" }));
    fireEvent.change(await screen.findByLabelText("Demonstrated skill"), { target: { value: "false" } });
    fireEvent.change(screen.getByLabelText("Evidence"), { target: { value: "Observed in the exercise." } });
    fireEvent.change(screen.getByLabelText("Overall"), { target: { value: "yes" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit scorecard" }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(submit.mock.calls[0][2].responses).toEqual([
      { attribute_id: "boolean", bool_value: false },
      { attribute_id: "written", text_value: "Observed in the exercise." },
    ]);
  });

  it("schedules an interview against the selected job stage", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([{ id: "stage", name: "Technical" }]);
    const schedule = vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: "stage", current_stage_name: "Technical",
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    await screen.findByRole("option", { name: "Technical" });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Technical discussion" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(schedule).toHaveBeenCalled());
    expect(schedule.mock.calls[0][1].job_stage_id).toBe("stage");
    // Invitations are offered by default and can be declined per interview.
    expect(schedule.mock.calls[0][1].send_invites).toBe(true);
  });

  it("schedules without invitations when unticked, and shows who holds one", async () => {
    const invited = { id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Systems design", status: "scheduled", scheduled_start: "2026-10-01T09:00:00Z", scheduled_end: null,
      timezone: "UTC", location_text: null, video_url: null, cancelled_reason: null, participants: [], scorecards: [], can_submit_feedback: true,
      send_invites: false, invites: [] };
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    const schedule = vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([invited]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Systems design" } });
    fireEvent.click(screen.getByLabelText(/Email calendar invitations/));
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(schedule).toHaveBeenCalled());
    expect(schedule.mock.calls[0][1].send_invites).toBe(false);

    const amend = vi.spyOn(client.api, "amendInterview").mockResolvedValue([]);
    vi.spyOn(client.api, "interviews").mockResolvedValue([{ ...invited, send_invites: true, invites: [
      { recipient: "candidate", name: "Ada Lovelace", method: "request", status: "sent", sequence: 1, sent_at: null, failed_reason: null },
      { recipient: "interviewer", name: "Ivy Interviewer", method: "cancel", status: "queued", sequence: 3, sent_at: null, failed_reason: null },
    ] }]);
    fireEvent.click(await screen.findByRole("button", { name: "Send calendar invitations" }));
    await waitFor(() => expect(amend).toHaveBeenCalledWith("application", "interview", { send_invites: true }));
    const list = await screen.findByRole("list", { name: "Calendar invitations" });
    expect(list.textContent).toContain("Ada Lovelace (candidate): invitation sent");
    expect(list.textContent).toContain("Ivy Interviewer: cancellation queued");
    expect(screen.queryByRole("button", { name: "Send calendar invitations" })).toBeNull();
  });

  it("keeps a newly scheduled interview when an earlier list request answers late", async () => {
    let answerInitialLoad!: (rows: []) => void;
    const scheduled = { id: "new", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Late-answered discussion", status: "scheduled", scheduled_start: "2026-10-01T09:00:00Z",
      scheduled_end: null, timezone: "UTC", location_text: null, video_url: null, cancelled_reason: null,
      participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false };
    vi.spyOn(client.api, "interviews").mockReturnValueOnce(new Promise(resolve => { answerInitialLoad = resolve; }));
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([scheduled]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Late-answered discussion" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    expect(await screen.findByText("Late-answered discussion")).toBeTruthy();
    answerInitialLoad([]);
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(screen.getByText("Late-answered discussion")).toBeTruthy();
  });

  it("shows a failed scorecard load and retries before permitting feedback", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([{
      id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Discussion", status: "scheduled", scheduled_start: "2026-09-01T09:00:00Z", scheduled_end: null,
      timezone: null, location_text: null, video_url: null, cancelled_reason: null,
      participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false,
    }]);
    const attributes = vi.spyOn(client.api, "scorecardAttributes")
      .mockRejectedValueOnce(new Error("Offline"))
      .mockResolvedValueOnce([]);
    const submit = vi.spyOn(client.api, "submitScorecard");
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Submit scorecard" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the scorecard.");
    expect(screen.queryByText("No scorecard template is configured for this organization.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Submit scorecard" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry scorecard" }));
    await screen.findByText("No scorecard template is configured for this organization.");
    expect(attributes).toHaveBeenCalledTimes(2);
    const button = screen.getByRole("button", { name: "Submit scorecard" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(button);
    expect(submit).not.toHaveBeenCalled();
  });
});

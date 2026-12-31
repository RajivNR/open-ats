import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { interviewRecordingsApi, type RecordingSetting } from "../src/api/interviewRecordings";
import { PortalHome, portalApi, type Overview } from "../src/components/CandidatePortal";
import { RecordingSettings } from "../src/components/RecordingSettings";

const STATEMENT = "With your permission, we would like to record this interview so we can review what we discussed.";
const overview = (recording: Overview["interviews"][number]["recording"]): Overview => ({
  email: "ada@example.test", organization_name: "Acme", name: "Ada", applications: [], offers: [],
  interviews: [{
    interview_id: "i1", job_title: "Platform Engineer", title: "Technical interview", kind: "technical",
    starts_at: "2026-10-20T10:00:00Z", ends_at: null, timezone: null, location: null, video_url: null,
    can_choose_time: false, reschedule_asked_at: null, recording,
  }],
  keep_on_file: false, data_requests: [], withdrawal_reasons: [], document_requests: [], documents: [],
  messages: [], can_write: false,
});
const asked = { asked: true, granted: null, answered_at: null, retention_days: 30, panel_sharing: false, statement: STATEMENT };

describe("the candidate answers about recording in the portal", () => {
  it("shows what they are agreeing to, takes the answer, and lets them change it", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview(asked));
    const answer = vi.spyOn(portalApi, "answerRecording")
      .mockResolvedValueOnce(overview({ ...asked, granted: true, answered_at: "2026-10-16T12:00:00Z" }))
      .mockResolvedValueOnce(overview({ ...asked, granted: false, answered_at: "2026-10-16T12:05:00Z" }));
    render(<MemoryRouter><PortalHome /></MemoryRouter>);
    const question = await screen.findByRole("group", { name: "Recording Technical interview" });
    expect(within(question).getByText("May we record this interview?")).toBeTruthy();
    expect(within(question).getByText(STATEMENT)).toBeTruthy();

    fireEvent.click(within(question).getByRole("button", { name: "Yes, you may record it" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("i1", true));
    expect(await screen.findByText(/You agreed to this interview being recorded/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Change my answer" }));
    fireEvent.click(screen.getByRole("button", { name: "No, please don’t" }));
    await waitFor(() => expect(answer).toHaveBeenLastCalledWith("i1", false));
    expect(await screen.findByText(/You asked us not to record this interview/)).toBeTruthy();
  });

  it("asks nothing where the team did not ask, and offers only no once recording stopped", async () => {
    vi.spyOn(portalApi, "me").mockResolvedValue(overview(null));
    const { unmount } = render(<MemoryRouter><PortalHome /></MemoryRouter>);
    await screen.findByText("Technical interview");
    expect(screen.queryByText("May we record this interview?")).toBeNull();
    unmount();

    vi.spyOn(portalApi, "me").mockResolvedValue(overview({ ...asked, asked: false, granted: true, answered_at: "2026-10-16T12:00:00Z" }));
    render(<MemoryRouter><PortalHome /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Change my answer" }));
    expect(screen.queryByRole("button", { name: "Yes, you may record it" })).toBeNull();
    expect(screen.getByRole("button", { name: "No, please don’t" })).toBeTruthy();
  });
});

describe("recording settings", () => {
  it("saves what may be recorded, for how long, and who sees it", async () => {
    const current: RecordingSetting = { mode: "all", retention_days: 30, panel_sharing: false, ask_in_invites: false, transcripts: false };
    vi.spyOn(interviewRecordingsApi, "setting").mockResolvedValue(current);
    vi.spyOn(interviewRecordingsApi, "transcription").mockResolvedValue({ locked: null, service: null, approval: null, on: false, problem: "Choose a service." });
    const save = vi.spyOn(interviewRecordingsApi, "saveSetting").mockImplementation(async (value) => ({ ...current, ...value }));
    render(<MemoryRouter><RecordingSettings /></MemoryRouter>);
    const days = await screen.findByRole("spinbutton");
    fireEvent.change(days, { target: { value: "14" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /share a recording with the rest of the interview panel/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Memos only/ }));
    // Invitations cannot ask about recording interviews that will not be recorded.
    expect((screen.getByRole("checkbox", { name: /interview invitation/ }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Save recording settings" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ mode: "memos", retention_days: 14, panel_sharing: true, ask_in_invites: false }));
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { InterviewsSection } from "../src/components/Interviews";

vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { user_id: "user", role: "admin" } }) }));

const applications = [{ application_id: "application", job_id: "job", job_title: "Engineer", status: "active",
  current_stage_id: null, current_stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true }];
const row = { id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
  title: "Systems interview", status: "scheduled", scheduled_start: "2099-10-01T09:00:00Z", scheduled_end: null,
  timezone: "UTC", location_text: null, video_url: null, cancelled_reason: null, participants: [], scorecards: [],
  invites: [], send_invites: true };

describe("video meetings", () => {
  it("asks for a Google Meet link instead of a pasted one", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    const schedule = vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([]);
    render(<InterviewsSection applications={applications} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    fireEvent.change(await screen.findByLabelText("Video call"), { target: { value: "google_meet" } });
    expect(screen.queryByLabelText("Video link")).toBeNull();
    expect(screen.getByText(/connected Google under Integrations → Calendar/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(schedule).toHaveBeenCalled());
    expect(schedule.mock.calls[0][1]).toMatchObject({ meeting: "google_meet", video_url: null });
  });

  it("says the link is being made, and why when it could not be", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([
      { ...row, meeting_provider: "google_meet", meeting_error: null },
      { ...row, id: "teams", title: "Panel", meeting_provider: "teams",
        meeting_error: "This Microsoft account cannot make Teams meetings: it needs a work or school account with Teams." },
    ]);
    render(<InterviewsSection applications={applications} />);
    expect(await screen.findByText("Making the Google Meet link…")).toBeTruthy();
    expect(screen.getByText(/The Teams link could not be made: This Microsoft account cannot make Teams meetings/)).toBeTruthy();
  });

  it("offers Zoom only once it is set up, and Jitsi always", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    let zoom = false;
    vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path === "/interviews/meeting-options" ? { zoom, jitsi_base_url: "https://meet.jit.si" } : []) as never);
    const schedule = vi.spyOn(client.api, "scheduleInterview").mockResolvedValue([]);
    const { unmount } = render(<InterviewsSection applications={applications} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    const choice = await screen.findByLabelText("Video call");
    await waitFor(() => expect(screen.getByRole("option", { name: "Make a Jitsi link" })).toBeTruthy());
    expect(screen.queryByRole("option", { name: "Make a Zoom link" })).toBeNull();
    fireEvent.change(choice, { target: { value: "jitsi" } });
    expect(screen.getByText(/A private room is made at once/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(schedule).toHaveBeenCalled());
    expect(schedule.mock.calls[0][1]).toMatchObject({ meeting: "jitsi", video_url: null });
    unmount();

    zoom = true;
    render(<InterviewsSection applications={applications} />);
    fireEvent.click(screen.getByRole("button", { name: "Schedule interview" }));
    expect(await screen.findByRole("option", { name: "Make a Zoom link" })).toBeTruthy();
  });

  it("names Zoom while its link is being made", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([{ ...row, meeting_provider: "zoom", meeting_error: null }]);
    render(<InterviewsSection applications={applications} />);
    expect(await screen.findByText("Making the Zoom link…")).toBeTruthy();
  });
});

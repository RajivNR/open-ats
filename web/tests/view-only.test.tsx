import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { api, type Board as BoardData } from "../src/api/client";
import { AuthProvider } from "../src/auth";
import { InterviewsSection } from "../src/components/Interviews";
import { Board } from "../src/pages/Board";

/**
 * Someone who can see a pipeline without managing it, such as an interviewer on
 * the hiring team, is not offered actions the server would refuse.
 */

function wrap(child: React.ReactNode) {
  return <MemoryRouter>
    <AuthProvider>{child}</AuthProvider>
  </MemoryRouter>;
}

const board: BoardData = {
  job_id: "job", can_manage: false,
  columns: ["Review", "Interview", "Hired"].map((stage_name, index) => ({
    job_stage_id: `stage-${index}`, stage_name, stage_position: index, is_terminal: index === 2,
    applications: index === 0 ? 1 : 0, avg_days_in_stage: null, oldest_days_in_stage: null,
  })),
  cards: [{ application_id: "application", candidate_id: "candidate", candidate_name: "Ada",
    job_stage_id: "stage-0", days_in_stage: 1, applied_at: "2026-09-08T12:00:00Z" }],
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "me").mockResolvedValue({ user_id: "user", email: "i@example.test", full_name: "Ivy",
    org_id: "org", role: "interviewer", can_view_eeo: false, expires_at: "2026-09-30T12:00:00Z" });
  vi.spyOn(api, "reasonCodes").mockResolvedValue([]);
});

describe("a view-only pipeline", () => {
  it("offers no moves, bulk actions or dragging, and ignores the move keys", async () => {
    vi.spyOn(api, "board").mockResolvedValue(board);
    const advance = vi.spyOn(api, "advance");
    render(wrap(<Board jobId="job" />));
    const card = (await screen.findByRole("link", { name: "Ada" })).closest("li") as HTMLElement;

    expect(screen.getByText(/View only/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Advance" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(document.querySelector(".bulk-panel")).toBeNull();
    expect(card.getAttribute("draggable")).toBe("false");

    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    fireEvent.keyDown(window, { key: "Enter" });
    fireEvent.keyDown(window, { key: "r" });
    expect(advance).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("interviews on an application the viewer cannot manage", () => {
  it("still lets them give feedback, and offers nothing that changes the interview", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([{
      id: "interview", application_id: "application", job_stage_id: null, kind: "technical",
      title: "Technical discussion", status: "scheduled", scheduled_start: "2026-10-01T09:00:00Z",
      scheduled_end: null, timezone: "UTC", location_text: null, video_url: null, cancelled_reason: null,
      participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false,
    }]);
    render(wrap(<InterviewsSection applications={[{ application_id: "application", job_id: "job",
      job_title: "Engineer", job_reference: "ENG-1", status: "active", stage_name: null,
      applied_at: "2026-09-01T00:00:00Z", can_manage: false }]} />));

    expect(await screen.findByRole("button", { name: "Submit scorecard" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Schedule interview" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark completed" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Send calendar invitations" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { workflows } from "../src/api/workflows";
import { ApplicationWorkflows, describeDecision } from "../src/components/ApplicationWorkflows";
import { InterviewsSection, interviewTime } from "../src/components/Interviews";
import { standing, timeAgo } from "../src/pages/CandidateProfile";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org", email: "me@example.test", full_name: "Me" }, refresh: () => undefined }),
}));

const application = {
  application_id: "application", job_id: "job", job_title: "Engineer", job_reference: "ENG-1",
  status: "active", stage_name: "Screen", applied_at: "2026-09-01T00:00:00Z", can_manage: true,
  answers: [], unmet_requirements: 0,
} as client.ApplicationRow;

function profile(applications: client.ApplicationRow[]): client.Profile {
  return {
    can_edit: true, can_message: true,
    candidate: { id: "candidate", first_name: "Ada", last_name: "Lovelace", preferred_name: null, headline: null,
      current_title: null, current_company: null, city: null, region: null, country_code: null, redacted_at: null },
    emails: [], phones: [], links: [], work_experience: [], education: [], skills: [], applications, documents: [],
    latest_parse: null, unconfirmed: 0,
  } as client.Profile;
}

const column = (id: string, name: string, terminal = false) =>
  ({ job_stage_id: id, stage_name: name, is_terminal: terminal, avg_days_in_stage: null, oldest_days_in_stage: null }) as never;

function stubCard(columns: never[]) {
  vi.spyOn(client.api, "jobs").mockResolvedValue([]);
  vi.spyOn(client.api, "board").mockResolvedValue({ job_id: "job", can_manage: true, cards: [], columns } as never);
  vi.spyOn(client.api, "members").mockResolvedValue([]);
  vi.spyOn(workflows, "offers").mockResolvedValue([]);
}

describe("where an application stands", () => {
  it("says what each decision did, in words", () => {
    expect(describeDecision({ decision_type: "advance", from_stage: "Applied", to_stage: "Review" })).toBe("Moved from Applied to Review");
    expect(describeDecision({ decision_type: "reject", from_stage: "Screen", to_stage: null })).toBe("Rejected at Screen");
    expect(describeDecision({ decision_type: "offer_accept", from_stage: null, to_stage: null })).toBe("Offer accepted");
    expect(describeDecision({ decision_type: "reopen", from_stage: null, to_stage: "Review" })).toBe("Reopened in Review");
  });

  it("names the status and the time the way a person would", () => {
    expect(standing({ status: "active", stage_name: "Interview" })).toBe("In Interview");
    expect(standing({ status: "on_hold", stage_name: "Screen" })).toBe("On hold in Screen");
    expect(standing({ status: "hired", stage_name: "Hired" })).toBe("Hired");
    const now = new Date("2026-09-24T12:00:00Z");
    expect(timeAgo("2026-09-24T11:59:40Z", now)).toBe("just now");
    expect(timeAgo("2026-09-24T09:00:00Z", now)).toBe("3 hours ago");
    expect(timeAgo("2026-09-23T10:00:00Z", now)).toBe("yesterday");
    expect(timeAgo("2026-09-01T10:00:00Z", now)).toMatch(/2026/);
    // The hours of an interview, never its seconds.
    expect(interviewTime("2026-08-22T15:00:00Z", "2026-08-22T15:45:00Z")).not.toMatch(/\d:\d\d:\d\d/);
  });
});

describe("an application card", () => {
  it("shows the stages with this one marked, and asks for a reason only once an action is chosen", async () => {
    stubCard([column("s1", "Applied"), column("s2", "Screen"), column("s3", "Hired", true)]);
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([
      { id: "timing", code: "timing", label: "Timing", category: "hold", requires_note: false },
    ] as never);
    const lifecycle = vi.spyOn(workflows, "lifecycle").mockResolvedValue({} as never);
    const changed = vi.fn().mockResolvedValue(undefined);
    render(<MemoryRouter><ApplicationWorkflows profile={profile([application])} onChanged={changed} /></MemoryRouter>);

    const current = await screen.findByText("Screen", { selector: "li" });
    expect(current.getAttribute("aria-current")).toBe("step");
    expect(screen.getByText("Applied", { selector: "li" }).className).toBe("done");
    expect(screen.getByText("Hired", { selector: "li" }).className).toBe("ahead");
    expect(screen.queryByLabelText(/Reason/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Put on hold" }));
    const reason = await screen.findByLabelText(/Reason/);
    await waitFor(() => expect(reason.querySelectorAll("option")).toHaveLength(2));
    fireEvent.change(reason, { target: { value: "timing" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm hold" }));
    await waitFor(() => expect(lifecycle).toHaveBeenCalledWith("application",
      { action: "hold", reason_code_id: "timing", to_stage_id: null, note: null }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
  });

  it("offers only reopening once an application has closed", async () => {
    stubCard([]);
    vi.spyOn(client.api, "reasonCodes").mockResolvedValue([]);
    render(<MemoryRouter><ApplicationWorkflows profile={profile([{ ...application, status: "hired", stage_name: "Hired" }])}
      onChanged={vi.fn().mockResolvedValue(undefined)} /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "Reopen" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Put on hold" })).toBeNull();
    // No offer was made and none can be drafted now, so there is no empty Offers heading.
    await waitFor(() => expect(workflows.offers).toHaveBeenCalled());
    expect(screen.queryByRole("heading", { name: "Offers" })).toBeNull();
  });
});

describe("an interview that has happened", () => {
  it("no longer offers the call, and shows its status", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([{
      id: "interview", application_id: "application", job_stage_id: null, kind: "phone_screen",
      title: "Phone screen call", status: "completed", scheduled_start: "2026-09-01T09:00:00Z",
      scheduled_end: "2026-09-01T09:30:00Z", timezone: "UTC", location_text: null, video_url: "https://meet.example.test/abc",
      cancelled_reason: null, participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false,
    } as never]);
    render(<InterviewsSection applications={[application]} />);
    expect(await screen.findByText("Phone screen call")).toBeTruthy();
    expect(screen.getByText("Phone screen")).toBeTruthy();
    expect(screen.getByText("completed")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Join video call" })).toBeNull();
  });
});

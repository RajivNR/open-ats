import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
import * as client from "../src/api/client";
import { InterviewsSection } from "../src/components/Interviews";

vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { user_id: "user", role: "interviewer" } }) }));

const hour = 3_600_000;
const at = (offset: number) => new Date(Date.now() + offset).toISOString();
const interview = (id: string, overrides: Record<string, unknown>) => ({
  id, application_id: "application", job_stage_id: null, kind: "technical", title: `Interview ${id}`,
  status: "scheduled", scheduled_start: at(-2 * hour), scheduled_end: at(-hour), timezone: "UTC",
  location_text: null, video_url: "https://meet.example.test/abc", cancelled_reason: null,
  participants: [], scorecards: [], can_submit_feedback: true, invites: [], send_invites: false, ...overrides,
});
const section = () => render(<MemoryRouter><InterviewsSection applications={[{ application_id: "application", job_id: "job",
  job_title: "Engineer", status: "active", current_stage_id: null, current_stage_name: null,
  applied_at: "2026-09-01T00:00:00Z", can_manage: false }]} /></MemoryRouter>);
const card = async (title: string) => (await screen.findByText(title)).closest("article") as HTMLElement;

it("does not offer a scorecard when the server says the caller is not eligible", async () => {
  vi.spyOn(client.api, "interviews").mockResolvedValue([interview("not-mine", { can_submit_feedback: false })] as never);
  section();
  const row = await card("Interview not-mine");
  expect(within(row).queryByRole("button", { name: "Submit scorecard" })).toBeNull();
});

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

describe("feedback on an interview card", () => {
  it("is offered only for an interview that took place", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([
      interview("held", { participants: [{ user_id: "user", role: "interviewer", response: "accepted", full_name: "Me" }] }),
      interview("upcoming", { scheduled_start: at(2 * hour), scheduled_end: at(3 * hour), participants: [{ user_id: "user", role: "interviewer", response: "accepted", full_name: "Me" }] }),
      interview("live", { scheduled_start: at(-30 * 60_000), scheduled_end: at(30 * 60_000),
        participants: [{ user_id: "user", role: "interviewer", response: "accepted", full_name: "Me" }] }),
      interview("cancelled", { status: "cancelled", cancelled_reason: "Candidate asked to move it" }),
    ] as never);
    section();

    const held = await card("Interview held");
    expect(within(held).getByText("Held")).toBeTruthy();
    expect(within(held).getByRole("button", { name: "Submit scorecard" })).toBeTruthy();
    expect(within(held).getByRole("link", { name: "Take notes" }).getAttribute("href")).toBe("/interviews/held/notes");
    // The call is over, so there is nothing to join.
    expect(within(held).queryByRole("link", { name: "Join video call" })).toBeNull();

    const upcoming = await card("Interview upcoming");
    expect(within(upcoming).queryByRole("button", { name: "Submit scorecard" })).toBeNull();
    expect(within(upcoming).getByText("Feedback opens when the interview starts.")).toBeTruthy();
    expect(within(upcoming).getByRole("link", { name: "Join video call" })).toBeTruthy();
    expect(within(upcoming).getByRole("link", { name: "Take notes" })).toBeTruthy();

    const live = await card("Interview live");
    expect(within(live).getByText("In progress")).toBeTruthy();
    expect(within(live).getByRole("link", { name: "Take notes" })).toBeTruthy();

    const cancelled = await card("Interview cancelled");
    expect(within(cancelled).queryByRole("button", { name: "Submit scorecard" })).toBeNull();
    expect(within(cancelled).queryByRole("link", { name: "Take notes" })).toBeNull();
    expect(within(cancelled).queryByText("Feedback opens when the interview starts.")).toBeNull();
  });

  it("opens the scorecard of the interview a Give feedback link named", async () => {
    window.history.replaceState({}, "", "/candidates/c1?tab=interviews&interview=second");
    vi.spyOn(client.api, "scorecardAttributes").mockResolvedValue([]);
    vi.spyOn(client.api, "interviews").mockResolvedValue([interview("first", {}), interview("second", {})] as never);
    section();

    const second = await card("Interview second");
    expect(await within(second).findByRole("button", { name: "Close scorecard" })).toBeTruthy();
    const first = await card("Interview first");
    expect(within(first).getByRole("button", { name: "Submit scorecard" })).toBeTruthy();
  });
});

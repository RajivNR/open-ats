import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { scheduling, type PublicScheduling } from "../src/api/scheduling";
import { AvailabilitySettings } from "../src/components/AvailabilitySettings";
import { InterviewsSection } from "../src/components/Interviews";
import { SchedulePage } from "../src/pages/Schedule";

vi.mock("../src/auth", () => ({ useAuth: () => ({ identity: { user_id: "user", role: "admin" } }) }));

const open: PublicScheduling = {
  organization: "Acme", job_title: "Engineer", interview_title: "Systems design", kind: "technical",
  candidate_first_name: "Ada", duration_minutes: 60, state: "open", scheduled_start: null, scheduled_end: null,
  location_text: null, video_url: null, calendar_invitation: true, can_change: false, change_deadline: null,
  expires_at: "2026-10-20T00:00:00Z", organizer_timezone: "Europe/London",
  slots: [
    { start: "2026-10-01T09:00:00Z", end: "2026-10-01T10:00:00Z" },
    { start: "2026-10-01T13:00:00Z", end: "2026-10-01T14:00:00Z" },
    { start: "2026-10-02T09:00:00Z", end: "2026-10-02T10:00:00Z" },
  ],
};

function page() {
  return render(<MemoryRouter initialEntries={["/schedule/secret-token"]}>
    <Routes><Route path="/schedule/:token" element={<SchedulePage />} /></Routes>
  </MemoryRouter>);
}

describe("candidate booking page", () => {
  it("groups times by day, books the chosen one and shows the booking", async () => {
    vi.spyOn(scheduling, "open").mockResolvedValue(open);
    const book = vi.spyOn(scheduling, "book").mockResolvedValue({
      ...open, state: "booked", slots: [], scheduled_start: open.slots[1].start, scheduled_end: open.slots[1].end,
      video_url: "https://meet.example.test/abc", can_change: true, change_deadline: "2026-09-30T13:00:00Z",
    });
    page();
    expect(await screen.findByRole("heading", { name: "Choose a time for your interview" })).toBeTruthy();
    // Read in a named zone, so days and times do not depend on the machine running the test.
    fireEvent.change(screen.getByLabelText("Show times in"), { target: { value: "Europe/London" } });
    expect(screen.getAllByRole("group")).toHaveLength(2);
    // The second time on the first day, whatever clock the locale reads it in.
    const afternoon = screen.getAllByRole("button", { pressed: false })[1];
    fireEvent.click(afternoon);
    fireEvent.click(screen.getByRole("button", { name: "Book this time" }));
    await waitFor(() => expect(book).toHaveBeenCalledWith("secret-token", "2026-10-01T13:00:00Z"));
    expect(await screen.findByRole("heading", { name: "Your interview is booked" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Join the video call" }).getAttribute("href")).toBe("https://meet.example.test/abc");
    expect(screen.getByRole("button", { name: "Choose a different time" })).toBeTruthy();
  });

  it("explains a time taken meanwhile and offers what is left", async () => {
    const load = vi.spyOn(scheduling, "open")
      .mockResolvedValueOnce(open)
      .mockResolvedValueOnce({ ...open, slots: open.slots.slice(1) });
    vi.spyOn(scheduling, "book").mockRejectedValue(
      new client.ApiError(409, "That time is no longer available. Choose another."));
    page();
    fireEvent.click((await screen.findAllByRole("button", { pressed: false }))[0]);
    fireEvent.click(screen.getByRole("button", { name: "Book this time" }));
    expect(await screen.findByText("That time is no longer available. Choose another.")).toBeTruthy();
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("button", { pressed: false })).toHaveLength(2));
  });

  it("lets a candidate say none of the times work", async () => {
    vi.spyOn(scheduling, "open").mockResolvedValue(open);
    const cancel = vi.spyOn(scheduling, "candidateCancel").mockResolvedValue({ ...open, state: "cancelled", slots: [] });
    page();
    fireEvent.click(await screen.findByRole("button", { name: "None of these times work for me" }));
    fireEvent.change(screen.getByLabelText("Anything the team should know? (optional)"), { target: { value: "Travelling that week" } });
    fireEvent.click(screen.getByRole("button", { name: "Let the team know" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("secret-token", "Travelling that week"));
    expect(await screen.findByText(/no longer planned/)).toBeTruthy();
  });

  it("says plainly when a link does not exist", async () => {
    vi.spyOn(scheduling, "open").mockRejectedValue(new client.ApiError(404, "No such scheduling link."));
    page();
    expect((await screen.findByRole("alert")).textContent).toContain("does not exist");
  });
});

describe("letting the candidate choose from the profile", () => {
  it("creates a link from picked times and shows it once", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(client, "request").mockResolvedValue([]);
    vi.spyOn(scheduling, "requests").mockResolvedValue([]);
    const create = vi.spyOn(scheduling, "create").mockResolvedValue({
      link: "/schedule/abc", emailed: false, email_note: "The candidate has no email address. Copy the link instead.",
      request: { id: "request", interview_id: "interview", interview_title: "Systems design", mode: "offered_times",
        state: "awaiting_candidate", duration_minutes: 60, offered_times: [], window_start: null, window_end: null,
        min_notice_minutes: 240, buffer_minutes: 0, timezone: "UTC", expires_at: "2026-10-20T00:00:00Z",
        booked_at: null, scheduled_start: null, candidate_changes: 0, issued_by_name: "Recruiter", created_at: "2026-09-14T00:00:00Z" },
    });
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job", job_title: "Engineer",
      status: "active", current_stage_id: null, current_stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Schedule interview" }));
    fireEvent.click(screen.getByLabelText("Let the candidate choose"));
    expect(screen.queryByLabelText("Start")).toBeNull();
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Systems design" } });
    fireEvent.change(screen.getByLabelText("Offered time 1"), { target: { value: "2030-10-01T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Add another time" }));
    fireEvent.change(screen.getByLabelText("Offered time 2"), { target: { value: "2030-10-01T11:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Create scheduling link" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    const body = create.mock.calls[0][1];
    expect(body.mode).toBe("offered_times");
    expect(body.offered_starts).toEqual([new Date("2030-10-01T09:00").toISOString(), new Date("2030-10-01T11:00").toISOString()]);
    expect(body.title).toBe("Systems design");
    expect(((await screen.findByLabelText("Scheduling link")) as HTMLInputElement).value).toBe(`${window.location.origin}/schedule/abc`);
    expect(screen.getByText(/Not emailed: The candidate has no email address/)).toBeTruthy();
  });

  it("suggests the kind of interview the candidate's stage holds", async () => {
    vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(client.api, "members").mockResolvedValue([]);
    vi.spyOn(scheduling, "requests").mockResolvedValue([]);
    vi.spyOn(client, "request").mockImplementation(async (path: string) =>
      (path.endsWith("/interview-stages") ? [
        { id: "s1", name: "Screen", kind: "screen" }, { id: "s2", name: "Interview", kind: "interview" },
      ] : []) as never);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job", job_title: "Engineer",
      status: "active", current_stage_id: "s2", current_stage_name: "Interview", stage_name: "Interview",
      applied_at: "2026-09-01T00:00:00Z", can_manage: true } as never]} />);
    fireEvent.click(await screen.findByRole("button", { name: "Schedule interview" }));
    await waitFor(() => expect((screen.getByLabelText("Kind") as HTMLSelectElement).value).toBe("technical"));
  });

  it("offers no scheduling once the application has closed", async () => {
    const interviews = vi.spyOn(client.api, "interviews").mockResolvedValue([]);
    vi.spyOn(scheduling, "requests").mockResolvedValue([]);
    render(<InterviewsSection applications={[{ application_id: "application", job_id: "job", job_title: "Engineer",
      status: "rejected", current_stage_id: null, current_stage_name: null, applied_at: "2026-09-01T00:00:00Z", can_manage: true }]} />);
    await waitFor(() => expect(interviews).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Schedule interview" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Plan an interview day" })).toBeNull();
  });
});

describe("interview hours", () => {
  it("starts a working week and saves it in the chosen zone", async () => {
    vi.spyOn(scheduling, "myAvailability").mockResolvedValue({ timezone: "UTC", hours: [] });
    const save = vi.spyOn(scheduling, "setMyAvailability").mockImplementation(async body => body);
    render(<AvailabilitySettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Add Monday to Friday, 9 to 5" }));
    fireEvent.change(screen.getByLabelText("Friday until"), { target: { value: "13:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save interview hours" }));
    await waitFor(() => expect(save).toHaveBeenCalled());
    const body = save.mock.calls[0][0];
    // Nothing saved yet: it starts from the zone this browser is in.
    expect(body.timezone).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(body.hours).toHaveLength(5);
    expect(body.hours?.find(row => row.weekday === 5)).toEqual({ weekday: 5, start: "09:00", end: "13:00" });
    expect(await screen.findByText("Saved. Scheduling links now offer these hours.")).toBeTruthy();
  });

  it("refuses hours that end before they start", async () => {
    vi.spyOn(scheduling, "myAvailability").mockResolvedValue({ timezone: "UTC", hours: [{ weekday: 1, start: "09:00:00", end: "17:00:00" }] });
    render(<AvailabilitySettings />);
    fireEvent.change(await screen.findByLabelText("Monday until"), { target: { value: "08:00" } });
    expect(screen.getByText("Each stretch must end after it starts.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save interview hours" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

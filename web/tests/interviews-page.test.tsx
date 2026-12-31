import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Identity } from "../src/api/client";
import { interviewListApi, type InterviewList, type InterviewListItem } from "../src/api/interviewList";
import { AuthProvider } from "../src/auth";
import { InterviewsPage } from "../src/pages/InterviewsPage";

const person = (role: Identity["role"]): Identity => ({
  user_id: "user", email: "me@example.test", full_name: "Me", org_id: "org", role,
  can_view_eeo: false, expires_at: "2026-10-30T12:00:00Z",
});

const item = (id: string, extra: Partial<InterviewListItem> = {}): InterviewListItem => ({
  interview_id: id, application_id: "a1", candidate_id: `c-${id}`, candidate_name: `Person ${id}`,
  job_id: "j1", job_title: "Backend Engineer", title: "Technical interview", kind: "technical", status: "scheduled",
  starts_at: "2026-10-05T09:00:00Z", ends_at: "2026-10-05T10:00:00Z", timezone: null, location: null, video_url: null,
  panel: [{ user_id: "user", name: "Ivy Interviewer", role: "interviewer", submitted: false },
    { user_id: "u2", name: "Harper", role: "interviewer", submitted: true }],
  mine: true, feedback_owed: false, ...extra,
});

const page = (view: InterviewList["view"], items: InterviewListItem[], total = items.length): InterviewList => ({
  view, total, limit: 25, offset: 0, items, counts: { upcoming: 2, feedback: 1, past: 30, unscheduled: 0 },
});

function Address() {
  return <output data-testid="address">{useLocation().search}</output>;
}

function show(at: string) {
  render(<MemoryRouter initialEntries={[at]}><AuthProvider>
    <Routes><Route path="/interviews" element={<><InterviewsPage /><Address /></>} /></Routes>
  </AuthProvider></MemoryRouter>);
}

beforeEach(() => {
  vi.spyOn(api, "jobs").mockResolvedValue([]);
});

describe("the Interviews page", () => {
  it("starts an interviewer on their own upcoming interviews, with counts on each view", async () => {
    vi.spyOn(api, "me").mockResolvedValue(person("interviewer"));
    const list = vi.spyOn(interviewListApi, "list").mockImplementation(async ({ view }) =>
      view === "feedback" ? page("feedback", [item("held", { feedback_owed: true })]) : page(view, [item("one", { video_url: "https://meet.example.test/x" })]));
    show("/interviews");

    expect(await screen.findByText("Person one")).toBeTruthy();
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ view: "upcoming", who: "mine" }));
    expect(screen.getByRole("link", { name: "Join" }).getAttribute("href")).toBe("https://meet.example.test/x");
    expect(screen.getByRole("link", { name: "Take notes" }).getAttribute("href")).toBe("/interviews/one/notes");
    const panel = screen.getByLabelText("Panel");
    expect(within(panel).getByText("Harper")).toBeTruthy();
    expect(within(panel).getByText("(feedback submitted)")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Held/ }).textContent).toContain("30");

    fireEvent.click(screen.getByRole("button", { name: /Feedback you owe/ }));
    expect(await screen.findByRole("link", { name: "Give feedback" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Give feedback" }).getAttribute("href")).toBe("/candidates/c-held?tab=interviews&interview=held");
    expect(screen.getByTestId("address").textContent).toBe("?view=feedback");
    // Feedback owed is always one's own, so there is no Mine / Everyone choice.
    expect(screen.queryByRole("group", { name: "Whose interviews" })).toBeNull();
  });

  it("opens on the first view with something in it when nothing is coming up, once", async () => {
    vi.spyOn(api, "me").mockResolvedValue(person("interviewer"));
    vi.spyOn(interviewListApi, "list").mockImplementation(async ({ view }) => ({
      ...page(view, view === "feedback" ? [item("held", { feedback_owed: true })] : []),
      counts: { upcoming: 0, feedback: 1, past: 4, unscheduled: 0 },
    }));
    show("/interviews");

    expect(await screen.findByRole("link", { name: "Give feedback" })).toBeTruthy();
    expect(screen.getByTestId("address").textContent).toBe("?view=feedback");
    // Choosing Now & next afterwards is respected, empty or not.
    fireEvent.click(screen.getByRole("button", { name: /Now & next/ }));
    expect(await screen.findByText("Nothing booked")).toBeTruthy();
    expect(screen.getByTestId("address").textContent).toBe("");
  });

  it("starts a recruiter on everyone's, pages through held interviews and calls an unmarked one held", async () => {
    vi.spyOn(api, "me").mockResolvedValue(person("recruiter"));
    const list = vi.spyOn(interviewListApi, "list").mockImplementation(async ({ view }) => page(view, [item("old")], 30));
    show("/interviews?view=past");

    expect(await screen.findByText("Person old")).toBeTruthy();
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ view: "past", who: "everyone", offset: 0 }));
    expect(screen.getByText("Held", { selector: ".status-badge, .status-badge *" })).toBeTruthy();
    expect(screen.getByText("1 of 2 scorecards in")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ view: "past", offset: 25 })));
    expect(screen.getByTestId("address").textContent).toBe("?view=past&page=2");

    fireEvent.click(screen.getByRole("button", { name: "Mine" }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ who: "mine", offset: 0 })));
  });

  it("highlights an interview underway and puts notes within reach", async () => {
    vi.spyOn(api, "me").mockResolvedValue(person("interviewer"));
    vi.spyOn(interviewListApi, "list").mockResolvedValue(page("upcoming", [item("live", {
      starts_at: new Date(Date.now() - 30 * 60_000).toISOString(),
      ends_at: new Date(Date.now() + 30 * 60_000).toISOString(),
    })]));
    show("/interviews");

    expect(await screen.findByText("Person live")).toBeTruthy();
    expect(screen.getByText("In progress")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Take notes" }).className).toBe("button");
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { assignmentsApi, type AssignmentPage as Page, type AssignmentRow } from "../src/api/assignments";
import { AssignmentsPanel } from "../src/components/Assignments";
import { AssignmentPage } from "../src/pages/Assignment";

const row: AssignmentRow = {
  id: "a1", title: "Design a rate limiter", brief: null, instructions: "Sketch it.", time_limit_minutes: null,
  due_at: "2099-11-15T17:00:00Z", status: "submitted", sent_by_name: "Riley", created_at: "2026-11-08T10:00:00Z",
  started_at: null, submitted_at: "2026-11-09T10:00:00Z", minutes_late: 12, answer_text: "Token bucket.",
  answer_url: "https://github.com/ada/limiter", document_id: "d1", document_name: "design.md", candidate_id: "c1",
  can_manage: false, my_review: null, reviews: [], reviews_hidden: 2, notice: null,
};
const page: Page = {
  state: "open", organization: "Dev Co", first_name: "Ada", job_title: "Engineer", title: "SQL test",
  brief: "Five questions. Have 30 minutes free.", instructions: null, time_limit_minutes: 30,
  due_at: "2099-11-15T17:00:00Z", started_at: null, ends_at: null, submitted_at: null, minutes_late: null,
  max_upload_mb: 15, brand: null,
};

beforeEach(() => vi.restoreAllMocks());

describe("assignments on an application", () => {
  it("shows what came back, how late, and keeps others' reviews hidden until yours is in", async () => {
    vi.spyOn(assignmentsApi, "list").mockResolvedValue([row]);
    const review = vi.spyOn(assignmentsApi, "review").mockResolvedValue([{
      ...row, my_review: { reviewer_id: "me", reviewer_name: "Me", recommendation: "yes", notes: null, updated_at: "2026-11-09T11:00:00Z" },
      reviews_hidden: 0, reviews: [{ reviewer_id: "x", reviewer_name: "Harper", recommendation: "mixed", notes: "Thin on tests", updated_at: "2026-11-09T11:00:00Z" }],
    }]);
    render(<AssignmentsPanel applicationId="app" canManage={false} />);
    expect(await screen.findByText("Token bucket.")).toBeTruthy();
    expect(screen.getByText(/12 min late/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download design.md" }).getAttribute("href")).toContain("/candidates/c1/documents/d1/download");
    expect(screen.getByText("2 other reviews, shown once yours is in.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send an assignment" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Review it"), { target: { value: "yes" } });
    fireEvent.click(screen.getByRole("button", { name: "Save review" }));
    await waitFor(() => expect(review).toHaveBeenCalledWith("app", "a1", "yes", null));
    expect(await screen.findByText(/Thin on tests/)).toBeTruthy();
  });

  it("sends a timed test with its brief kept apart from the questions", async () => {
    vi.spyOn(assignmentsApi, "list").mockResolvedValue([]);
    vi.spyOn(assignmentsApi, "templates").mockResolvedValue([]);
    const send = vi.spyOn(assignmentsApi, "send").mockResolvedValue([{ ...row, status: "sent", notice: "Not emailed: this site has no address yet (Integrations → Email)." }]);
    render(<AssignmentsPanel applicationId="app" canManage />);
    fireEvent.click(await screen.findByRole("button", { name: "Send an assignment" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "SQL test" } });
    fireEvent.click(screen.getByLabelText("Timed test"));
    fireEvent.change(screen.getByLabelText("Minutes from pressing Start"), { target: { value: "30" } });
    fireEvent.change(screen.getByLabelText("What the candidate sees before starting"), { target: { value: "Five questions." } });
    fireEvent.change(screen.getByLabelText("The questions, shown once the clock starts"), { target: { value: "1. Find duplicates." } });
    fireEvent.click(screen.getByRole("button", { name: "Send assignment" }));
    await waitFor(() => expect(send).toHaveBeenCalled());
    expect(send.mock.calls[0][1]).toMatchObject({ title: "SQL test", time_limit_minutes: 30, brief: "Five questions.", instructions: "1. Find duplicates." });
    expect(await screen.findByText(/Not emailed: this site has no address yet/)).toBeTruthy();
  });
});

describe("the candidate's assignment page", () => {
  const open = () => render(<MemoryRouter initialEntries={["/assignment/tok"]}><Routes>
    <Route path="/assignment/:token" element={<AssignmentPage />} /></Routes></MemoryRouter>);

  it("shows only the brief until the test starts, then the questions and a clock", async () => {
    vi.spyOn(assignmentsApi, "page").mockResolvedValue(page);
    const start = vi.spyOn(assignmentsApi, "start").mockResolvedValue({
      ...page, state: "running", instructions: "1. Find duplicates.", started_at: new Date().toISOString(),
      ends_at: new Date(Date.now() + 30 * 60_000).toISOString(),
    });
    open();
    expect(await screen.findByText(/Five questions/)).toBeTruthy();
    expect(screen.queryByText("1. Find duplicates.")).toBeNull();
    expect(screen.queryByLabelText("Written answer")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Start the 30-minute test" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("tok"));
    expect(await screen.findByText("1. Find duplicates.")).toBeTruthy();
    expect(screen.getByRole("timer").textContent).toMatch(/^(29|30):\d\d left$/);
  });

  it("hands in a written answer and a link once", async () => {
    vi.spyOn(assignmentsApi, "page").mockResolvedValue({ ...page, time_limit_minutes: null, brief: null, instructions: "Sketch a rate limiter." });
    const submit = vi.spyOn(assignmentsApi, "submit").mockResolvedValue({ ...page, state: "submitted", instructions: null });
    open();
    fireEvent.change(await screen.findByLabelText("Written answer"), { target: { value: "Token bucket." } });
    fireEvent.change(screen.getByLabelText(/A link/), { target: { value: "https://github.com/ada/limiter" } });
    fireEvent.click(screen.getByRole("button", { name: "Hand it in" }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("tok", "Token bucket.", "https://github.com/ada/limiter", null));
    expect(await screen.findByText("Handed in. Thank you")).toBeTruthy();
  });
});

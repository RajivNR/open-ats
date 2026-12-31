import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { FeedbackSummary } from "../src/components/FeedbackSummary";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org" } }),
}));

function summary(over: Record<string, unknown> = {}) {
  return {
    id: "s1",
    summary: "Three interviewers examined system design.",
    status: "pending_review",
    agreed: [{ point: "Clear on tradeoffs", interviewers: ["Ivy"] }],
    split: [{ point: "Depth of the caching answer", positions: ["Ivy: solid", "Harper: thin"] }],
    unresolved: [{ point: "Nobody asked about on-call" }],
    created_at: "2026-09-18T10:00:00Z",
    review_note: null, reviewed_by_name: null, reviewed_at: null,
    stale_by: 0,
    ...over,
  };
}

describe("panel feedback summary", () => {
  it("renders nothing when the server returns no summary to a viewer", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: null });
    const { container } = render(<FeedbackSummary applicationId="a" canManage={false} />);
    await waitFor(() => expect(container.querySelector(".workflow-details")).toBeNull());
  });

  it("offers to summarise only to someone who can manage the job", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: null, available: true });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByRole("button", { name: "Summarize the feedback" })).toBeTruthy();
  });

  it("offers nothing while summaries are switched off on the server", async () => {
    const spy = vi.spyOn(client, "request").mockResolvedValue({ summary: null, available: false });
    const { container } = render(<FeedbackSummary applicationId="a" canManage={true} />);
    await waitFor(() => expect(spy).toHaveBeenCalled());
    await waitFor(() => expect(container.querySelector("button")).toBeNull());
  });

  it("shows disagreement with each position attributed", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: summary() });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByText("Where the panel did not agree")).toBeTruthy();
    expect(screen.getByText("Depth of the caching answer")).toBeTruthy();
    expect(screen.getByText("Harper: thin")).toBeTruthy();
  });

  it("says plainly that it decides nothing", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: summary() });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByText(/records no decision/)).toBeTruthy();
  });

  it("marks a summary stale once more feedback arrives", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: summary({ stale_by: 2 }) });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByText(/2 scorecards submitted since this was written/)).toBeTruthy();
  });

  it("will not reject without a reason but will release without one", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ summary: summary() });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    const reject = await screen.findByRole("button", { name: "Reject" });
    expect((reject as HTMLButtonElement).disabled).toBe(true);
    const release = screen.getByRole("button", { name: "Release to the hiring team" });
    expect((release as HTMLButtonElement).disabled).toBe(false);
  });

  it("sends the rejection reason", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue({ summary: summary() });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    await screen.findByLabelText(/^Note/);
    fireEvent.change(screen.getByLabelText(/^Note/), {
      target: { value: "It flattened Harper's reservation" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => {
      const call = request.mock.calls.find(([url]) => String(url).includes("/reject"));
      expect(JSON.parse(call![1]!.body as string).note).toBe("It flattened Harper's reservation");
    });
  });

  it("hides the review controls once released", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      summary: summary({ status: "released", reviewed_by_name: "Dev Recruiter" }),
    });
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByText(/Released by Dev Recruiter/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("survives a response with no lists rather than taking the page down", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      summary: { id: "s1", summary: "Terse.", status: "released", stale_by: 0 },
    } as never);
    render(<FeedbackSummary applicationId="a" canManage={true} />);
    expect(await screen.findByText("Terse.")).toBeTruthy();
  });
});

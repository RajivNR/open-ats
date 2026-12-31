import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ai, type RegisteredModel, type RunDetail } from "../src/api/ai";
import { api, type Board, type ReasonCode } from "../src/api/client";
import { AiRegister } from "../src/components/AiRegister";
import { AiReviews, ReviewForm } from "../src/pages/AiReviews";

const run: RunDetail = {
  model_run_id: "run", application_id: "application", candidate_id: "candidate", candidate_name: "Grace Hopper",
  job_id: "job", job_title: "Backend Engineer", application_status: "active", stage_name: "Screen",
  job_stage_id: "stage-1", model_id: "model", model_key: "demo", model_name: "Demo match scorer",
  model_version: "0.1.0", purpose: "match_score", risk_tier: "high", documentation_url: "javascript:alert(1)",
  score: "0.420", started_at: "2026-09-13T09:00:00Z", reviews: 0, last_review_action: null, decided: false,
  can_review: true, status: "succeeded", status_reason: null, output: { recommendation: "reject" },
  factors: [{ factor_key: "skills", factor_label: "Required skills", weight: "0.5", value: "0.4",
    contribution: "0.2", evidence: "Kafka not found" }],
  history: [], decisions: [],
};

const board: Board = {
  job_id: "job", cards: [],
  columns: ["Applied", "Screen", "Interview", "Hired"].map((stage_name, index) => ({
    job_stage_id: `stage-${index}`, stage_name, stage_position: index, is_terminal: index === 3,
    applications: 0, avg_days_in_stage: null, oldest_days_in_stage: null,
  })),
};
const reasons: ReasonCode[] = [{ id: "reason", code: "stronger_pool", label: "Stronger candidates available",
  category: "rejection", description: null, requires_note: false }];

describe("AI review", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, "board").mockResolvedValue(board);
    vi.spyOn(api, "reasonCodes").mockResolvedValue(reasons);
  });

  it("shows the explanation and never links an unsafe documentation URL", async () => {
    vi.spyOn(ai, "queue").mockResolvedValue([run]);
    vi.spyOn(ai, "run").mockResolvedValue(run);
    render(<MemoryRouter><AiReviews /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: /Review output for Grace Hopper/ }));
    expect(await screen.findByText("Kafka not found")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Model documentation" })).toBeNull();
  });

  it("records an accepted output with the rejection it authorizes", async () => {
    const review = vi.spyOn(ai, "review").mockResolvedValue({ review_id: "review", decision: {
      application_id: "application", decision_id: "decision", status: "rejected", current_stage_id: null, current_stage_name: null } });
    const done = vi.fn();
    render(<ReviewForm run={run} onReviewed={done} />);
    fireEvent.click(screen.getByLabelText(/Accept it/));
    fireEvent.change(screen.getByLabelText("Decision"), { target: { value: "reject" } });
    const reason = await screen.findByLabelText("Reason *");
    await screen.findByRole("option", { name: "Stronger candidates available" });
    fireEvent.change(reason, { target: { value: "reason" } });
    expect(screen.getByText(/Recorded as the AI system's decision/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Record review" }));
    await waitFor(() => expect(done).toHaveBeenCalledWith("Review recorded. Grace Hopper is now rejected."));
    expect(review).toHaveBeenCalledWith("run", { action: "accepted", rationale: null,
      decision: { type: "reject", reason_code_id: "reason", note: null } });
  });

  it("offers only later, non-terminal stages and keeps the form after a refusal", async () => {
    const review = vi.spyOn(ai, "review").mockRejectedValueOnce(new Error("Advancing needs a target stage."));
    render(<ReviewForm run={run} onReviewed={vi.fn()} />);
    fireEvent.click(screen.getByLabelText(/Override it/));
    fireEvent.change(screen.getByLabelText("Rationale *"), { target: { value: "Five years of Kafka at a previous employer." } });
    await screen.findByRole("option", { name: "Advance to a later stage" });
    fireEvent.change(screen.getByLabelText("Decision"), { target: { value: "advance" } });
    const stage = screen.getByLabelText("Stage *");
    expect(Array.from((stage as HTMLSelectElement).options).map(o => o.textContent)).toEqual(["Choose…", "Interview"]);
    fireEvent.change(stage, { target: { value: "stage-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Record review" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByLabelText("Rationale *") as HTMLTextAreaElement).value).toContain("Kafka");
    expect(review.mock.calls[0][1]).toMatchObject({ action: "overridden",
      decision: { type: "advance", to_stage_id: "stage-2" } });
  });

  it("records no decision when output is set aside", async () => {
    const review = vi.spyOn(ai, "review").mockResolvedValue({ review_id: "review", decision: null });
    render(<ReviewForm run={run} onReviewed={vi.fn()} />);
    fireEvent.click(screen.getByLabelText(/Set it aside/));
    expect(screen.queryByLabelText("Decision")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Record review" }));
    await waitFor(() => expect(review).toHaveBeenCalledWith("run", { action: "ignored", rationale: null, decision: null }));
  });
});

describe("AI register", () => {
  const model: RegisteredModel = {
    id: "model", key: "demo", name: "Matcher", provider: "internal", version: "1", purpose: "match_score",
    risk_tier: "high", documentation_url: null, status: "draft", approved_by_name: null, approved_at: null,
    retired_at: null, created_at: "2026-09-13T09:00:00Z", runs: 0, last_run_at: null, reviews: 0, overrides: 0,
    awaiting_review: 0,
  };

  it("approves a draft and asks before retiring", async () => {
    vi.restoreAllMocks();
    vi.spyOn(ai, "models").mockResolvedValue([model]);
    const action = vi.spyOn(ai, "modelAction").mockResolvedValue({ ...model, status: "active" });
    render(<MemoryRouter><AiRegister /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Approve Matcher" }));
    await waitFor(() => expect(action).toHaveBeenCalledWith("model", "approve"));
    fireEvent.click(await screen.findByRole("button", { name: "Retire Matcher" }));
    expect(action).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Confirm retirement" }));
    await waitFor(() => expect(action).toHaveBeenCalledWith("model", "retire"));
  });

  it("opens an entry linked to from another screen, and links to the feature it serves", async () => {
    vi.restoreAllMocks();
    const transcriber: RegisteredModel = {
      ...model, id: "tr", key: "interview-transcriber", name: "Interview transcripts", provider: "OpenAI",
      version: "whisper-1", purpose: "transcription", risk_tier: "limited", status: "active",
    };
    vi.spyOn(ai, "models").mockResolvedValue([model, transcriber]);
    render(<MemoryRouter initialEntries={["/settings/ai-register#model-tr"]}><AiRegister /></MemoryRouter>);
    const used = await screen.findByRole("link", { name: /Interview transcripts, set up under Interview recording/ });
    expect(used.getAttribute("href")).toBe("/settings/interview-recording#transcripts");
    expect((document.getElementById("model-tr") as HTMLDetailsElement).open).toBe(true);
    expect((document.getElementById("model-model") as HTMLDetailsElement).open).toBe(false);
  });
});

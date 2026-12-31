import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { QuestionBank } from "../src/components/QuestionBank";
import { PanelQuestionList } from "../src/components/PanelQuestions";

vi.mock("../src/auth", () => ({
  useAuth: () => ({ identity: { user_id: "user", role: "admin", org_id: "org" } }),
}));

function question(over: Record<string, unknown> = {}) {
  return {
    id: "q1", prompt: "Describe a system you designed.",
    guidance: "Listen for the tradeoffs they name.", tags: ["system design"],
    attribute_id: null, attribute_name: null, template_name: null,
    retired_at: null, asked: false, kit_count: 0, ...over,
  };
}

const empty = { questions: [], kits: [], attributes: [], stages: [] };

describe("kits by job stage", () => {
  const kit = { id: "k1", name: "Backend technical", description: null, is_active: true, size: 4, questions: [] };
  const stage = { id: "s1", name: "Technical interview", kind: "interview", job_id: "j1", job_title: "Backend Engineer", job_reference: "ENG-1", set_id: null };

  it("attaches a kit to a stage, and can take it off again", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue({ ...empty, kits: [kit], stages: [stage] });
    render(<QuestionBank />);
    fireEvent.click(await screen.findByRole("button", { name: "Kits by stage (1)" }));
    const form = await screen.findByRole("form", { name: "Backend Engineer (ENG-1) / Technical interview" });
    const save = form.querySelector("button")!;
    expect(save.disabled).toBe(true);
    fireEvent.change(form.querySelector("select")!, { target: { value: "k1" } });
    fireEvent.click(save);
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/question-bank/stages/s1", expect.objectContaining({ method: "PUT", body: JSON.stringify({ set_id: "k1" }) })));
    expect(await screen.findByText("Saved. Panels at this stage now start from this kit.")).toBeTruthy();

    fireEvent.change(form.querySelector("select")!, { target: { value: "" } });
    fireEvent.click(save);
    await waitFor(() => expect(request).toHaveBeenCalledWith("/settings/question-bank/stages/s1", expect.objectContaining({ body: JSON.stringify({ set_id: null }) })));
  });

  it("says so when no stage can take a kit", async () => {
    vi.spyOn(client, "request").mockResolvedValue(empty);
    render(<QuestionBank />);
    fireEvent.click(await screen.findByRole("button", { name: "Kits by stage (0)" }));
    expect(await screen.findByText(/No open job has a screening, assessment or interview stage/)).toBeTruthy();
  });
});

describe("question bank", () => {
  it("shows a question with its guidance and tags", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ ...empty, questions: [question()] });
    render(<QuestionBank />);
    expect(await screen.findByText("Describe a system you designed.")).toBeTruthy();
    expect(screen.getByText("Listen for the tradeoffs they name.")).toBeTruthy();
    expect(screen.getByText("system design")).toBeTruthy();
  });

  it("offers delete only for a question nobody has used", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      ...empty,
      questions: [question({ id: "q1", prompt: "Unused" }),
        question({ id: "q2", prompt: "Already asked", asked: true }),
        question({ id: "q3", prompt: "In a kit", kit_count: 2 })],
    });
    render(<QuestionBank />);
    await screen.findByText("Unused");
    // One delete button, for the one question that can actually be deleted.
    expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Retire" })).toHaveLength(3);
  });

  it("sends the tags as a list and drops the blanks", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue(empty);
    render(<QuestionBank />);
    fireEvent.click(await screen.findByRole("button", { name: "Add question" }));
    fireEvent.change(screen.getByLabelText(/^Question/), { target: { value: "Why this role?" } });
    fireEvent.change(screen.getByLabelText(/^Tags/), { target: { value: "values, , motivation " } });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const save = request.mock.calls.find(([, options]) => options?.method === "POST");
      expect(save).toBeTruthy();
      expect(JSON.parse(save![1]!.body as string).tags).toEqual(["values", "motivation"]);
    });
  });

  it("keeps a failed question on screen so it is not retyped", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue(empty);
    render(<QuestionBank />);
    fireEvent.click(await screen.findByRole("button", { name: "Add question" }));
    fireEvent.change(screen.getByLabelText(/^Question/), { target: { value: "Keep me" } });
    request.mockRejectedValueOnce(new Error("Offline"));
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await screen.findByRole("alert");
    expect((screen.getByLabelText(/^Question/) as HTMLTextAreaElement).value).toBe("Keep me");
  });

  it("saves a kit in the order the questions were arranged", async () => {
    const request = vi.spyOn(client, "request").mockResolvedValue({
      ...empty,
      questions: [question({ id: "q1", prompt: "One" }), question({ id: "q2", prompt: "Two" })],
    });
    render(<QuestionBank />);
    fireEvent.click(await screen.findByRole("button", { name: "Kits (0)" }));
    fireEvent.click(await screen.findByRole("button", { name: "Create kit" }));
    fireEvent.change(screen.getByLabelText("Kit name"), { target: { value: "Phone screen" } });
    const picker = screen.getByLabelText("Add a question");
    fireEvent.change(picker, { target: { value: "q1" } });
    fireEvent.change(picker, { target: { value: "q2" } });
    // The first question's "Move up" is disabled; move the second one above it.
    fireEvent.click(screen.getAllByRole("button", { name: "Move up" })[1]!);
    fireEvent.click(screen.getByRole("button", { name: "Save kit" }));
    await waitFor(() => {
      const save = request.mock.calls.find(([url, options]) =>
        options?.method === "POST" && String(url).includes("/kits"));
      expect(JSON.parse(save![1]!.body as string).question_ids).toEqual(["q2", "q1"]);
    });
  });

  it("separates retired questions from the live bank", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      ...empty,
      questions: [question({ id: "q1", prompt: "Current" }),
        question({ id: "q2", prompt: "Old wording", retired_at: "2026-09-01T00:00:00Z", asked: true })],
    });
    render(<QuestionBank />);
    await screen.findByText("Current");
    expect(screen.getByText("Retired questions (1)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Restore" })).toBeTruthy();
  });
});

describe("panel questions", () => {
  const assigned = {
    id: "a1", question_id: "q1", assigned_to: "user", position: 0,
    prompt: "Describe a system you designed.", guidance: "Listen for tradeoffs.",
    tags: [], attribute_id: null, attribute_name: "Technical depth",
    assigned_to_name: "Ivy Interviewer",
  };

  it("names who asks each question", async () => {
    vi.spyOn(client, "request").mockResolvedValue({ assigned: [assigned], suggested: [], panel: [] });
    render(<PanelQuestionList interviewId="interview" />);
    expect(await screen.findByText("Ivy Interviewer")).toBeTruthy();
    expect(screen.getByText(/scores Technical depth/)).toBeTruthy();
  });

  it("falls back to the stage kit when the panel is not divided", async () => {
    vi.spyOn(client, "request").mockResolvedValue({
      assigned: [], panel: [],
      suggested: [{ id: "q1", prompt: "A kit question", guidance: null, tags: [], position: 0 }],
    });
    render(<PanelQuestionList interviewId="interview" />);
    expect(await screen.findByText("This stage's question kit")).toBeTruthy();
    expect(screen.getByText("A kit question")).toBeTruthy();
  });

  const kit = [
    { id: "q1", prompt: "Describe a system you designed.", guidance: "Listen for tradeoffs.", tags: [], position: 0 },
    { id: "q2", prompt: "Tell me about an outage.", guidance: null, tags: [], position: 1 },
    { id: "q3", prompt: "How do you review code?", guidance: null, tags: [], position: 2 },
  ];
  const panel = [{ user_id: "ivy", full_name: "Ivy Interviewer" }, { user_id: "harper", full_name: "Harper Hiring Manager" }];

  /** The interview's plan, as the server keeps it: whatever was last saved. */
  function server() {
    let saved: { question_id: string; assigned_to: string | null }[] = [];
    return vi.spyOn(client, "request").mockImplementation(async (_path: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        saved = JSON.parse(String(init.body)).assignments;
        return { status: "saved" };
      }
      return {
        suggested: kit, panel,
        assigned: saved.map((row, position) => ({
          id: `a${position}`, question_id: row.question_id, assigned_to: row.assigned_to, position,
          prompt: kit.find(q => q.id === row.question_id)!.prompt, guidance: null, tags: [],
          attribute_id: null, attribute_name: null,
          assigned_to_name: panel.find(p => p.user_id === row.assigned_to)?.full_name ?? null,
        })),
      };
    });
  }

  it("lets whoever schedules the interview divide the kit across the panel", async () => {
    const request = server();
    render(<PanelQuestionList interviewId="interview" canPlan />);
    fireEvent.click(await screen.findByRole("button", { name: "Divide the questions across the panel" }));
    const form = screen.getByRole("form", { name: "Divide the questions" });
    fireEvent.change(within(form).getByLabelText("Who asks: Describe a system you designed."), { target: { value: "ivy" } });
    fireEvent.click(within(form).getByRole("button", { name: "Leave out: How do you review code?" }));
    fireEvent.click(within(form).getByRole("button", { name: "Move up: Tell me about an outage." }));
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(request).toHaveBeenCalledWith("/interviews/interview/questions", {
      method: "PUT", body: JSON.stringify({ assignments: [
        { question_id: "q2", assigned_to: null }, { question_id: "q1", assigned_to: "ivy" },
      ] }),
    }));
    expect((await screen.findByRole("status")).textContent).toBe("Saved. Each interviewer sees their questions on their scorecard.");
    expect(screen.getByText("Questions for this interview")).toBeTruthy();
    expect(screen.getByText("Ivy Interviewer")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Change who asks what" })).toBeTruthy();
  });

  it("shares questions out evenly and adds back one left out", async () => {
    const request = server();
    render(<PanelQuestionList interviewId="interview" canPlan />);
    fireEvent.click(await screen.findByRole("button", { name: "Divide the questions across the panel" }));
    const form = screen.getByRole("form", { name: "Divide the questions" });
    fireEvent.click(within(form).getByRole("button", { name: "Leave out: Tell me about an outage." }));
    fireEvent.change(within(form).getByLabelText("Add a question from the kit"), { target: { value: "q2" } });
    fireEvent.click(within(form).getByRole("button", { name: "Share out evenly" }));
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/interviews/interview/questions", expect.objectContaining({
      body: JSON.stringify({ assignments: [
        { question_id: "q1", assigned_to: "ivy" }, { question_id: "q3", assigned_to: "harper" },
        { question_id: "q2", assigned_to: "ivy" },
      ] }),
    })));
  });

  it("offers dividing the questions only to someone who can schedule the interview", async () => {
    server();
    render(<PanelQuestionList interviewId="interview" />);
    expect(await screen.findByText("Not yet divided across the panel.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Divide the questions/ })).toBeNull();
  });

  it("renders nothing rather than failing when the response has no questions", async () => {
    // It sits inside the interview list; an unexpected shape must not take
    // the list down with it.
    vi.spyOn(client, "request").mockResolvedValue({} as never);
    const { container } = render(<PanelQuestionList interviewId="interview" />);
    await waitFor(() => expect(container.querySelector(".workflow-details")).toBeNull());
  });
});

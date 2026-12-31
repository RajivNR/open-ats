import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import { AddQuestions, COMMON_QUESTIONS } from "../src/components/AddQuestions";
import { libraryApi, questionsApi, type Question } from "../src/components/ApplicationQuestions";

const question = (over: Partial<Question> = {}): Question => ({
  id: "q1", position: 0, prompt: "What is your notice period?", help_text: null, kind: "short_text",
  is_required: false, options: [], required_answer: null, minimum_number: null, answers: 0, ...over,
});

beforeEach(() => {
  vi.restoreAllMocks();
  // The picker waits for the library before choosing which tab to open on, so
  // every scenario has to say what the library holds. These ones have none.
  vi.spyOn(libraryApi, "list").mockResolvedValue([]);
});

describe("adding several application questions", () => {
  it("adds the ticked common questions in one call and skips ones already asked", async () => {
    const addMany = vi.spyOn(questionsApi, "addMany").mockResolvedValue([question()]);
    const added = vi.fn();
    render(<AddQuestions jobId="job" existing={[question()]} onAdded={added} onCancel={vi.fn()} />);

    const already = await screen.findByRole("checkbox", { name: /notice period/ }) as HTMLInputElement;
    expect(already.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /right to work/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /How did you hear about us/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add 2 questions" }));

    await waitFor(() => expect(added).toHaveBeenCalledWith([question()], 2));
    expect(addMany).toHaveBeenCalledWith("job", [COMMON_QUESTIONS[0], COMMON_QUESTIONS[9]]);
  });

  it("copies another job's questions without that job's option ids", async () => {
    vi.spyOn(client.api, "jobs").mockResolvedValue([
      { job_id: "job", title: "This job", reference: "A-1" },
      { job_id: "other", title: "Data Engineer", reference: "B-2" },
    ] as client.JobSummary[]);
    vi.spyOn(questionsApi, "list").mockResolvedValue([question({
      id: "q9", prompt: "Which office?", kind: "single_choice",
      options: [{ id: "x1", label: "London", accepted: true }, { id: "x2", label: "Remote", accepted: false }],
    })]);
    const addMany = vi.spyOn(questionsApi, "addMany").mockResolvedValue([]);
    render(<AddQuestions jobId="job" existing={[]} onAdded={vi.fn()} onCancel={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Copy from another job" }));
    const from = await screen.findByLabelText("Copy from");
    await waitFor(() => expect(within(from).getAllByRole("option")).toHaveLength(2));
    fireEvent.change(from, { target: { value: "other" } });
    expect(await screen.findByRole("checkbox", { name: /Which office/ })).toHaveProperty("checked", true);
    fireEvent.click(screen.getByRole("button", { name: "Add 1 question" }));

    await waitFor(() => expect(addMany).toHaveBeenCalled());
    expect(addMany.mock.calls[0]![1]).toEqual([expect.objectContaining({
      prompt: "Which office?", kind: "single_choice",
      options: [{ label: "London", accepted: true }, { label: "Remote", accepted: false }],
    })]);
  });

  it("saves several typed questions together, ignoring empty lines", async () => {
    const addMany = vi.spyOn(questionsApi, "addMany").mockResolvedValue([]);
    render(<AddQuestions jobId="job" existing={[]} onAdded={vi.fn()} onCancel={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Write several" }));
    fireEvent.change(screen.getByLabelText("Question 1"), { target: { value: "Favourite database?" } });
    fireEvent.change(screen.getByLabelText("Question 3"), { target: { value: "Can you work weekends?" } });
    fireEvent.change(screen.getByLabelText("Answer type for question 3"), { target: { value: "yes_no" } });
    fireEvent.click(screen.getByRole("button", { name: "Add 2 questions" }));

    await waitFor(() => expect(addMany).toHaveBeenCalledWith("job", [
      { prompt: "Favourite database?", kind: "short_text", is_required: false },
      { prompt: "Can you work weekends?", kind: "yes_no", is_required: false },
    ]));
  });
});

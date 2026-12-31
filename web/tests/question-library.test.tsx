import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { AddQuestions } from "../src/components/AddQuestions";
import {
  JobQuestions, QuestionLibrary, libraryApi, questionsApi,
  type LibraryQuestion, type Question,
} from "../src/components/ApplicationQuestions";

const shared = (over: Partial<LibraryQuestion> = {}): LibraryQuestion => ({
  id: "l1", prompt: "Do you have the right to work in the UK?", help_text: null, kind: "yes_no",
  is_required: true, options: [], required_answer: "yes", minimum_number: null,
  used_by_jobs: 2, retired_at: null, ...over,
});

const question = (over: Partial<Question> = {}): Question => ({
  id: "q1", position: 0, prompt: "What is your notice period?", help_text: null, kind: "short_text",
  is_required: false, options: [], required_answer: null, minimum_number: null, answers: 0,
  from_library: false, ...over,
});

beforeEach(() => vi.restoreAllMocks());

describe("taking questions from the library", () => {
  it("opens on the library when there is one, and copies through its own call", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([shared(), shared({ id: "l2", prompt: "Notice period?", kind: "short_text", required_answer: null, is_required: false })]);
    const copy = vi.spyOn(questionsApi, "fromLibrary").mockResolvedValue([question()]);
    const added = vi.fn();
    render(<AddQuestions jobId="job" existing={[]} onAdded={added} onCancel={vi.fn()} />);

    const tab = await screen.findByRole("button", { name: "Your library" });
    expect(tab.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("checkbox", { name: /right to work/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add 1 question" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("job", ["l1"]));
    expect(added).toHaveBeenCalledWith([question()], 1);
  });

  it("hides the tab when the library is empty", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([]);
    render(<AddQuestions jobId="job" existing={[]} onAdded={vi.fn()} onCancel={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Common questions" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Your library" })).toBeNull();
  });
});

describe("the question library in settings", () => {
  it("shows how many jobs ask each question and adds a new one", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([shared()]);
    const add = vi.spyOn(libraryApi, "add").mockResolvedValue(shared({ id: "l2", prompt: "Where are you based?", kind: "short_text", required_answer: null, used_by_jobs: 0 }));
    render(<QuestionLibrary />);

    const card = await screen.findByRole("region", { name: "Question library" });
    expect(card.textContent).toContain("asked by 2 jobs");
    expect(card.textContent).toContain("Requires “Yes” by default");

    fireEvent.click(within(card).getByRole("button", { name: "Add a shared question" }));
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "Where are you based?" } });
    fireEvent.change(screen.getByLabelText("Answer type"), { target: { value: "short_text" } });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]![0].prompt).toBe("Where are you based?");
    expect((await screen.findByRole("status")).textContent).toContain("Jobs can take a copy");
  });

  it("says a question in use is taken out rather than deleted", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([shared()]);
    vi.spyOn(libraryApi, "remove").mockResolvedValue({ status: "retired" });
    render(<QuestionLibrary />);

    fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
    expect((await screen.findByRole("status")).textContent).toContain("keep their copies");
    expect(screen.queryByText(/right to work/)).toBeNull();
  });

  it("does not offer curation to someone who cannot curate", async () => {
    vi.spyOn(libraryApi, "list").mockResolvedValue([shared()]);
    vi.spyOn(libraryApi, "remove").mockRejectedValue(new ApiError(403, "Forbidden."));
    render(<QuestionLibrary />);

    fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove" })).toBeNull());
    expect(screen.queryByRole("button", { name: "Add a shared question" })).toBeNull();
  });
});

describe("a job's question that came from the library", () => {
  it("says so, and is not offered to the library again", async () => {
    vi.spyOn(questionsApi, "list").mockResolvedValue([question({ from_library: true })]);
    render(<JobQuestions jobId="job" canEdit canCurateLibrary />);
    expect(await screen.findByText(/from the library/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save to library" })).toBeNull();
  });

  it("offers a job's own question to the library, for administrators only", async () => {
    vi.spyOn(questionsApi, "list").mockResolvedValue([question()]);
    const save = vi.spyOn(questionsApi, "toLibrary").mockResolvedValue(shared({ used_by_jobs: 1 }));
    const { unmount } = render(<JobQuestions jobId="job" canEdit canCurateLibrary />);
    fireEvent.click(await screen.findByRole("button", { name: "Save to library" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("job", "q1"));
    expect((await screen.findByRole("status")).textContent).toContain("Other jobs can take a copy");

    unmount();
    render(<JobQuestions jobId="job" canEdit />);
    expect(await screen.findByText(/notice period/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save to library" })).toBeNull();
  });
});

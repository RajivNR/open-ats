import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import * as client from "../src/api/client";
import {
  ApplicationAnswers, JobQuestions, questionsApi, type Answer, type PublicQuestion, type Question,
} from "../src/components/ApplicationQuestions";
import { CareersJobPage } from "../src/pages/Careers";

const publicQuestions: PublicQuestion[] = [
  { id: "q-auth", prompt: "Are you authorized to work in the UK?", help_text: null, kind: "yes_no", is_required: true, options: [] },
  { id: "q-years", prompt: "Years of Python experience", help_text: "Roughly is fine.", kind: "number", is_required: true, options: [] },
  { id: "q-office", prompt: "Which office suits you?", help_text: null, kind: "single_choice", is_required: false,
    options: [{ id: "lon", label: "London" }, { id: "rem", label: "Remote" }] },
  { id: "q-langs", prompt: "Languages you use", help_text: null, kind: "multiple_choice", is_required: true,
    options: [{ id: "py", label: "Python" }, { id: "rs", label: "Rust" }] },
  { id: "q-why", prompt: "Why this role?", help_text: null, kind: "long_text", is_required: false, options: [] },
];

function careersJob(): client.CareersJobDetail {
  return {
    job_id: "job", title: "Engineer", reference: "ENG-1", employment_type: "full_time", is_remote: false,
    locations: [], department: null, salary_min: null, salary_max: null, salary_currency: null,
    salary_interval: null, published_at: null, body_md: "Build things.",
    organization: { name: "Acme", slug: "acme" }, ai_notice: null, structured_data: null,
    questions: publicQuestions,
  };
}

function question(over: Partial<Question>): Question {
  return {
    id: "q1", position: 0, prompt: "Are you authorized to work in the UK?", help_text: null, kind: "yes_no",
    is_required: true, options: [], required_answer: "yes", minimum_number: null, answers: 0, ...over,
  };
}

describe("answering on the careers site", () => {
  it("asks each question in its own kind of field and sends the answers", async () => {
    vi.spyOn(client.api, "careersJob").mockResolvedValue(careersJob());
    const apply = vi.spyOn(client.api, "careersApply").mockResolvedValue({ application_id: "a1", message: "Thanks." });
    render(
      <MemoryRouter initialEntries={["/careers/acme/jobs/job"]}>
        <Routes><Route path="/careers/:slug/jobs/:jobId" element={<CareersJobPage />} /></Routes>
      </MemoryRouter>,
    );

    // Step 1: who they are.
    fireEvent.change(await screen.findByLabelText("First name"), { target: { value: "Ada" } });
    fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Lovelace" } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ada@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Next: Questions" }));

    // Step 2: the team's questions.
    const group = await screen.findByRole("group", { name: "Questions from the hiring team" });
    expect(within(group).getByText("Roughly is fine.")).toBeTruthy();
    expect(within(group).getByRole("group", { name: "Which office suits you? (optional)" })).toBeTruthy();
    // Requirements are the team's business, not the applicant's.
    expect(screen.queryByText(/requirement/i)).toBeNull();
    fireEvent.click(within(group).getByRole("radio", { name: "No" }));
    fireEvent.change(within(group).getByLabelText("Years of Python experience"), { target: { value: "4.5" } });
    fireEvent.click(within(group).getByRole("radio", { name: "Remote" }));

    // A checkbox group cannot be marked required in HTML, so the page checks it before moving on.
    fireEvent.click(screen.getByRole("button", { name: "Next: Send" }));
    expect((await screen.findByText('Answer the question "Languages you use".'))).toBeTruthy();
    expect(screen.getByRole("group", { name: "Questions from the hiring team" })).toBeTruthy();

    fireEvent.click(within(group).getByRole("checkbox", { name: "Rust" }));
    fireEvent.click(within(group).getByRole("checkbox", { name: "Python" }));
    fireEvent.click(screen.getByRole("button", { name: "Next: Send" }));

    // Step 3: consent, then send.
    expect(await screen.findByText("4 of 5 answered")).toBeTruthy();
    const submit = screen.getByRole("button", { name: "Submit application" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /agree|process/i }));
    expect(apply).not.toHaveBeenCalled();
    fireEvent.click(submit);
    await waitFor(() => expect(apply).toHaveBeenCalled());
    expect(apply.mock.calls[0]![2].answers).toEqual([
      { question_id: "q-auth", value: false },
      { question_id: "q-years", value: 4.5 },
      { question_id: "q-office", value: "rem" },
      { question_id: "q-langs", value: ["rs", "py"] },
      { question_id: "q-why", value: null },
    ]);
  });
});

describe("the job's question editor", () => {
  it("adds a question with a requirement and lists it in words", async () => {
    vi.spyOn(questionsApi, "list").mockResolvedValue([]);
    const add = vi.spyOn(questionsApi, "add").mockResolvedValue(question({ id: "new" }));
    render(<JobQuestions jobId="job" canEdit />);

    fireEvent.click(await screen.findByRole("button", { name: "Add a question" }));
    const form = screen.getByRole("form", { name: "New question" });
    fireEvent.change(within(form).getByLabelText("Question"), { target: { value: "Are you authorized to work in the UK?" } });
    fireEvent.change(within(form).getByLabelText("Answer type"), { target: { value: "yes_no" } });
    fireEvent.click(within(form).getByLabelText("Applicants must answer"));
    fireEvent.change(within(form).getByLabelText("Requirement"), { target: { value: "yes" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save question" }));

    await waitFor(() => expect(add).toHaveBeenCalledWith("job", {
      prompt: "Are you authorized to work in the UK?", help_text: null, kind: "yes_no", is_required: true,
      options: [], required_answer: "yes", minimum_number: null,
    }));
    expect(await screen.findByText("Requires “Yes”")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "New question" })).toBeNull();
  });

  it("builds choice options, marks which meet the requirement, and keeps answered types fixed", async () => {
    const office = question({
      id: "q-office", prompt: "Which office?", kind: "single_choice", required_answer: null, answers: 3,
      options: [{ id: "lon", label: "London", accepted: true }, { id: "rem", label: "Remote", accepted: false }],
    });
    vi.spyOn(questionsApi, "list").mockResolvedValue([office]);
    const edit = vi.spyOn(questionsApi, "edit").mockResolvedValue(office);
    render(<JobQuestions jobId="job" canEdit />);

    expect(await screen.findByText("Requires “London”")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Edit question" });
    expect((within(form).getByLabelText("Answer type") as HTMLSelectElement).disabled).toBe(true);
    fireEvent.click(within(form).getByRole("button", { name: "Add option" }));
    fireEvent.change(within(form).getByLabelText("Option 3"), { target: { value: "Manchester" } });
    fireEvent.click(within(form).getAllByLabelText("Meets requirement")[2]!);
    fireEvent.click(within(form).getByRole("button", { name: "Save question" }));

    await waitFor(() => expect(edit).toHaveBeenCalledWith("job", "q-office", expect.objectContaining({
      options: [
        { id: "lon", label: "London", accepted: true },
        { id: "rem", label: "Remote", accepted: false },
        { id: null, label: "Manchester", accepted: true },
      ],
    })));
  });

  it("explains that removing an answered question keeps its answers, and reorders", async () => {
    const first = question({ id: "a", prompt: "First?", answers: 2 });
    const second = question({ id: "b", prompt: "Second?", required_answer: null });
    vi.spyOn(questionsApi, "list").mockResolvedValue([first, second]);
    const reorder = vi.spyOn(questionsApi, "reorder").mockResolvedValue([second, first]);
    vi.spyOn(questionsApi, "remove").mockResolvedValue({ status: "retired" });
    render(<JobQuestions jobId="job" canEdit />);

    fireEvent.click(await screen.findByRole("button", { name: "Move “Second?” up" }));
    await waitFor(() => expect(reorder).toHaveBeenCalledWith("job", ["b", "a"]));
    const items = await screen.findAllByRole("listitem");
    expect(items[0]!.textContent).toContain("Second?");

    fireEvent.click(within(items[1]!).getByRole("button", { name: "Remove" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/Answers already given stay/);
    expect(screen.queryByText("First?")).toBeNull();
  });

  it("shows the questions without controls to people who cannot edit the job", async () => {
    vi.spyOn(questionsApi, "list").mockResolvedValue([question({})]);
    render(<JobQuestions jobId="job" canEdit={false} />);
    expect(await screen.findByText("Are you authorized to work in the UK?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a question" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  });
});

describe("answers on a profile", () => {
  it("opens with missed requirements called out", () => {
    const answers: Answer[] = [
      { question_id: "a", prompt: "Authorized?", kind: "yes_no", value: false, meets_requirement: false, answered_at: "2026-09-14T10:00:00Z" },
      { question_id: "b", prompt: "Languages", kind: "multiple_choice", value: ["Python", "Rust"], meets_requirement: null, answered_at: "2026-09-14T10:00:00Z" },
    ];
    render(<ApplicationAnswers answers={answers} />);
    const details = screen.getByText(/Application answers \(2\)/).closest("details")!;
    expect(details.open).toBe(true);
    expect(screen.getByText("1 requirement not met")).toBeTruthy();
    expect(screen.getByText("Python, Rust")).toBeTruthy();
    expect(screen.getByText(/does not meet the requirement/)).toBeTruthy();
  });
});

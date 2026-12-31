import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { referencesApi, type ReferenceForm, type ReferenceRequestRow, type RefereeRow } from "../src/api/references";
import { PortalReferences, ReferenceQuestionSettings, ReferencesPanel, refereeEmailNote } from "../src/components/References";
import { ReferencePage } from "../src/pages/Reference";

const referee = (over: Partial<RefereeRow> = {}): RefereeRow => ({
  id: "f1", name: "Rita Referee", email: "rita@example.test", relationship: "Former manager", organization: "Northwind",
  named_by_candidate: false, status: "asked", link_expires_at: "2026-10-16T00:00:00Z", email_status: "sent",
  email_sent_at: "2026-10-02T10:00:00Z", responded_at: null, declined_at: null, declined_reason: null, answers: [], ...over,
});

const requestRow = (over: Partial<ReferenceRequestRow> = {}): ReferenceRequestRow => ({
  id: "r1", wanted: 2, note: null, ask_candidate: false, due_at: null, created_at: "2026-10-02T09:00:00Z",
  requested_by_name: "Riley Recruiter", cancelled_at: null, candidate_email_status: null, referees: [referee()], notice: null, ...over,
});

describe("a referee's email, in words", () => {
  it("says whether it went", () => {
    expect(refereeEmailNote({ email_status: "sent", email_sent_at: "2026-10-02T10:00:00Z" })).toMatch(/^Emailed /);
    expect(refereeEmailNote({ email_status: "queued", email_sent_at: null })).toBe("Email waiting to send");
    expect(refereeEmailNote({ email_status: null, email_sent_at: null })).toBe("Not emailed");
  });
});

describe("references on an application", () => {
  it("asks the candidate and a referee already known, and shows what came back", async () => {
    vi.spyOn(referencesApi, "list").mockResolvedValue([]);
    const ask = vi.spyOn(referencesApi, "ask").mockResolvedValue([requestRow({
      ask_candidate: true, candidate_email_status: "queued",
      referees: [
        referee({ status: "answered", responded_at: "2026-10-03T09:00:00Z",
          answers: [{ prompt: "Would you work with them again?", kind: "choice", answer: "Yes" }] }),
        referee({ id: "f2", name: "Sam Second", email: "sam@example.test", status: "expired", relationship: null, organization: null }),
      ],
    })]);
    render(<ReferencesPanel applicationId="a1" />);
    expect(await screen.findByText("None asked for yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ask for references" }));
    const form = screen.getByRole("form", { name: "Ask for references" });
    fireEvent.change(within(form).getByLabelText("Note for the candidate (optional)"), { target: { value: "Two managers" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add a referee you already have" }));
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: " Rita Referee " } });
    fireEvent.change(within(form).getByLabelText("Email"), { target: { value: "rita@example.test" } });
    fireEvent.click(within(form).getByRole("button", { name: "Ask for references" }));

    await waitFor(() => expect(ask).toHaveBeenCalledWith("a1", {
      wanted: 2, ask_candidate: true, note: "Two managers",
      referees: [{ name: "Rita Referee", email: "rita@example.test", relationship: null, organization: null }],
    }));
    expect(await screen.findByText("Answered")).toBeTruthy();
    expect(screen.getByText(/candidate asked to name them \(email waiting to send\)/)).toBeTruthy();
    expect(screen.getByText(/1 of 2 answered/)).toBeTruthy();
    fireEvent.click(screen.getByText("Read the reference"));
    expect(screen.getByText("Would you work with them again?")).toBeTruthy();
    // Only a referee still waiting, or whose link ran out, gets a new link.
    expect(screen.getAllByRole("button", { name: "Send a new link" })).toHaveLength(1);
  });

  it("sends a new link, adds a referee and stops asking", async () => {
    vi.spyOn(referencesApi, "list").mockResolvedValue([requestRow()]);
    const resend = vi.spyOn(referencesApi, "resend").mockResolvedValue([requestRow()]);
    const add = vi.spyOn(referencesApi, "addReferee").mockResolvedValue([requestRow({ notice: "Not emailed: this site has no address yet (Integrations → Email), so the link would not open." })]);
    const cancel = vi.spyOn(referencesApi, "cancel").mockResolvedValue([requestRow({ cancelled_at: "2026-10-04T00:00:00Z",
      referees: [referee({ status: "withdrawn" })] })]);
    render(<ReferencesPanel applicationId="a1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Send a new link" }));
    await waitFor(() => expect(resend).toHaveBeenCalledWith("a1", "r1", "f1"));

    fireEvent.click(screen.getByRole("button", { name: "Add a referee" }));
    const form = screen.getByRole("form", { name: "Add a referee" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Tom Third" } });
    fireEvent.change(within(form).getByLabelText("Email"), { target: { value: "tom@example.test" } });
    fireEvent.click(within(form).getByRole("button", { name: "Ask them" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("a1", "r1", { name: "Tom Third", email: "tom@example.test", relationship: null, organization: null }));
    expect(await screen.findByText(/Not emailed: this site has no address yet/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Stop asking" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("a1", "r1"));
    expect(await screen.findByText("No longer asked")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a referee" })).toBeNull();
  });

  it("says a stopped request is no longer waiting, and when the candidate's email failed", async () => {
    vi.spyOn(referencesApi, "list").mockResolvedValue([
      requestRow({ id: "r1", ask_candidate: true, candidate_email_status: "failed", referees: [] }),
      requestRow({ id: "r2", ask_candidate: true, candidate_email_status: "sent", referees: [], cancelled_at: "2026-10-04T00:00:00Z" }),
    ]);
    render(<ReferencesPanel applicationId="a1" />);
    expect(await screen.findByText(/candidate asked to name them \(the email could not be sent\)/)).toBeTruthy();
    expect(screen.getByText("Waiting for the candidate to name referees.")).toBeTruthy();
    expect(screen.getByText("No referees were named.")).toBeTruthy();
  });
});

describe("the questions in Settings", () => {
  it("edits, orders and saves them", async () => {
    vi.spyOn(referencesApi, "questions").mockResolvedValue([
      { id: "q1", prompt: "How do you know them?", help_text: null, kind: "text", options: [], is_required: true },
      { id: "q2", prompt: "Would you work with them again?", help_text: null, kind: "choice", options: ["Yes", "No"], is_required: true },
    ]);
    const save = vi.spyOn(referencesApi, "saveQuestions").mockImplementation(async (questions) =>
      questions.map((question, index) => ({ id: `n${index}`, help_text: null, is_required: true, kind: "text", options: [], ...question })));
    render(<ReferenceQuestionSettings />);
    const choices = await screen.findByLabelText("Choices for question 2");
    fireEvent.change(choices, { target: { value: "Yes, Maybe , No," } });
    fireEvent.click(screen.getByRole("button", { name: "Move question 2 up" }));
    fireEvent.click(screen.getByRole("button", { name: "Save questions" }));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0]![0]).toEqual([
      { prompt: "Would you work with them again?", help_text: null, kind: "choice", is_required: true, options: ["Yes", "Maybe", "No"] },
      { prompt: "How do you know them?", help_text: null, kind: "text", is_required: true, options: [] },
    ]);
    expect(await screen.findByText(/Referees asked from now on see these questions/)).toBeTruthy();
  });
});

const openForm = (over: Partial<ReferenceForm> = {}): ReferenceForm => ({
  state: "open", organization: "Acme", referee_name: "Rita Referee", relationship: "Former manager",
  candidate_name: "Ada Lovelace", job_title: "Engineer", expires_at: "2026-10-16T00:00:00Z",
  questions: [
    { id: "q1", prompt: "What are they especially good at?", help_text: "Examples help.", kind: "text", options: [], is_required: true },
    { id: "q2", prompt: "Would you work with them again?", help_text: null, kind: "choice", options: ["Yes", "Maybe", "No"], is_required: true },
    { id: "q3", prompt: "Anything else?", help_text: null, kind: "text", options: [], is_required: false },
  ],
  ...over,
});

function openPage() {
  return render(<MemoryRouter initialEntries={["/reference/secret"]}>
    <Routes><Route path="/reference/:token" element={<ReferencePage />} /></Routes></MemoryRouter>);
}

describe("the referee's page", () => {
  it("needs the required answers and agreement before sending", async () => {
    vi.spyOn(referencesApi, "form").mockResolvedValue(openForm());
    const submit = vi.spyOn(referencesApi, "submit").mockResolvedValue(openForm({ state: "answered", questions: [] }));
    openPage();
    expect(await screen.findByRole("heading", { name: "A reference for Ada Lovelace" })).toBeTruthy();
    const send = screen.getByRole("button", { name: "Send my reference" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/What are they especially good at/), { target: { value: "Systems thinking" } });
    fireEvent.click(screen.getByLabelText("Maybe"));
    expect(send.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/I agree that the hiring team at Acme will read my answers/));
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    await waitFor(() => expect(submit).toHaveBeenCalledWith("secret", true, { q1: "Systems thinking", q2: "Maybe" }));
    expect(await screen.findByRole("heading", { name: "Thank you" })).toBeTruthy();
  });

  it("lets a referee decline, and explains a link that has run out", async () => {
    vi.spyOn(referencesApi, "form").mockResolvedValueOnce(openForm()).mockResolvedValueOnce(openForm({ state: "expired", questions: [] }));
    const decline = vi.spyOn(referencesApi, "decline").mockResolvedValue(openForm({ state: "declined", questions: [] }));
    const view = openPage();
    fireEvent.click(await screen.findByRole("button", { name: "I would rather not give a reference" }));
    fireEvent.change(screen.getByLabelText("Anything the hiring team should know? (optional)"), { target: { value: "We barely overlapped" } });
    fireEvent.click(screen.getByRole("button", { name: "Let them know" }));
    await waitFor(() => expect(decline).toHaveBeenCalledWith("secret", "We barely overlapped"));
    expect(await screen.findByRole("heading", { name: "Thank you for letting us know" })).toBeTruthy();
    view.unmount();
    openPage();
    expect(await screen.findByRole("heading", { name: "This link has run out" })).toBeTruthy();
  });

  it("says when a link does not exist", async () => {
    vi.spyOn(referencesApi, "form").mockRejectedValue(new ApiError(404, "No such reference link."));
    openPage();
    expect((await screen.findByRole("alert")).textContent).toBe("This reference link does not exist. Check the address in your email.");
  });
});

describe("references in the portal", () => {
  it("names a referee and shows who has answered", async () => {
    const waiting = { id: "r1", job_title: "Engineer", wanted: 2, note: "Two managers, please.", due_at: null,
      created_at: "2026-10-02T09:00:00Z", referees: [{ name: "Sam Second", relationship: null, organization: null, status: "answered" }] };
    vi.spyOn(referencesApi, "portal").mockResolvedValue([waiting]);
    const name = vi.spyOn(referencesApi, "portalName").mockResolvedValue([{ ...waiting, referees: [...waiting.referees,
      { name: "Rita Referee", relationship: "Former manager", organization: null, status: "asked" }] }]);
    render(<PortalReferences />);
    expect(await screen.findByText("“Two managers, please.”")).toBeTruthy();
    expect(screen.getByText("Answered")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Name a referee" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Rita Referee" } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "rita@example.test" } });
    fireEvent.change(screen.getByLabelText("How they know you"), { target: { value: "Former manager" } });
    fireEvent.click(screen.getByRole("button", { name: "Send them the request" }));
    await waitFor(() => expect(name).toHaveBeenCalledWith("r1", { name: "Rita Referee", email: "rita@example.test", relationship: "Former manager", organization: null }));
    expect(await screen.findByText("We have emailed Rita Referee.")).toBeTruthy();
  });

  it("shows nothing when no references are asked for", async () => {
    vi.spyOn(referencesApi, "portal").mockResolvedValue([]);
    const { container } = render(<PortalReferences />);
    await waitFor(() => expect(referencesApi.portal).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Identity } from "../src/api/client";
import { interviewNotesApi, type InterviewNote } from "../src/api/interviewNotes";
import { interviewRecordingsApi } from "../src/api/interviewRecordings";
import { AuthProvider } from "../src/auth";
import * as questions from "../src/components/PanelQuestions";
import { InterviewNotesPage } from "../src/pages/InterviewNotesPage";

const identity: Identity = {
  user_id: "me", email: "me@example.test", full_name: "Me", org_id: "org", role: "interviewer",
  can_view_eeo: false, expires_at: "2026-10-30T12:00:00Z",
};
const note: InterviewNote = {
  interview_id: "interview", application_id: "application", candidate_id: "candidate",
  candidate_name: "Nora Tester", job_title: "Engineer", title: "Technical interview",
  status: "scheduled", starts_at: "2026-10-16T10:00:00Z", ends_at: null,
  video_url: "https://meet.example.test/room", content: "Earlier thought", updated_at: null,
};

function show() {
  render(<MemoryRouter initialEntries={["/interviews/interview/notes"]}><AuthProvider>
    <Routes><Route path="/interviews/:interviewId/notes" element={<InterviewNotesPage />} /></Routes>
  </AuthProvider></MemoryRouter>);
}

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue(identity);
  vi.spyOn(interviewNotesApi, "get").mockResolvedValue(note);
  vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue({ mode: "all", retention_days: 30, panel_sharing: false, consent_statement: "", consent: null, request: null, recordings: [] });
  vi.spyOn(questions, "fetchPanelQuestions").mockResolvedValue({
    assigned: [
      { id: "q1", question_id: "one", assigned_to: "me", position: 0, prompt: "Tell me about a migration", guidance: "Listen for tradeoffs", tags: [], attribute_id: null, attribute_name: null, assigned_to_name: null },
      { id: "q2", question_id: "two", assigned_to: "someone", position: 1, prompt: "Private to colleague", guidance: null, tags: [], attribute_id: null, attribute_name: null, assigned_to_name: null },
    ], suggested: [], panel: [],
  });
});

describe("interview working notes", () => {
  it("restores a private draft and autosaves edits without submitting feedback", async () => {
    const save = vi.spyOn(interviewNotesApi, "save").mockImplementation(async (_, content) => ({ ...note, content, updated_at: "2026-10-16T10:01:00Z" }));
    show();
    const editor = await screen.findByRole("textbox", { name: "Interview notes" });
    expect((editor as HTMLTextAreaElement).value).toBe("Earlier thought");
    expect(await screen.findByText("Tell me about a migration")).toBeTruthy();
    expect(screen.queryByText("Private to colleague")).toBeNull();
    expect(screen.getByRole("link", { name: "Open scorecard" }).getAttribute("href"))
      .toBe("/candidates/candidate?tab=interviews&interview=interview");

    fireEvent.change(editor, { target: { value: "Observed a clear migration plan" } });
    await waitFor(() => expect(save).toHaveBeenCalledWith("interview", "Observed a clear migration plan"), { timeout: 2500 });
    await screen.findByText("Saved");
  });

  it("keeps text and offers a retry after a save error", async () => {
    const save = vi.spyOn(interviewNotesApi, "save")
      .mockRejectedValueOnce(new Error("Connection lost"))
      .mockImplementation(async (_, content) => ({ ...note, content, updated_at: "2026-10-16T10:01:00Z" }));
    show();
    const editor = await screen.findByRole("textbox", { name: "Interview notes" });
    fireEvent.change(editor, { target: { value: "Keep this observation" } });
    fireEvent.blur(editor);
    expect(await screen.findByText(/Connection lost/)).toBeTruthy();
    expect((editor as HTMLTextAreaElement).value).toBe("Keep this observation");
    fireEvent.click(screen.getByRole("button", { name: "Save now" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    await screen.findByText("Saved");
  });

  it("saves a newer edit made while an earlier save is in flight", async () => {
    let finishFirst!: (value: InterviewNote) => void;
    const first = new Promise<InterviewNote>((resolve) => { finishFirst = resolve; });
    const save = vi.spyOn(interviewNotesApi, "save")
      .mockReturnValueOnce(first)
      .mockImplementation(async (_, value) => ({ ...note, content: value, updated_at: "2026-10-16T10:02:00Z" }));
    show();
    const editor = await screen.findByRole("textbox", { name: "Interview notes" });
    fireEvent.change(editor, { target: { value: "First observation" } });
    fireEvent.blur(editor);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    fireEvent.change(editor, { target: { value: "First and second observations" } });
    finishFirst({ ...note, content: "First observation", updated_at: "2026-10-16T10:01:00Z" });
    await waitFor(() => expect(save).toHaveBeenCalledWith("interview", "First and second observations"));
    await screen.findByText("Saved");
  });
});

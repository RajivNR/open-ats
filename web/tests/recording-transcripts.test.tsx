import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  interviewRecordingsApi, type Recording, type Recordings, type RecordingSettingView, type Transcript,
  type TranscriptionSetup,
} from "../src/api/interviewRecordings";
import { InterviewRecorder } from "../src/components/InterviewRecorder";
import { RecordingSettings } from "../src/components/RecordingSettings";

const recording = (over: Partial<Recording> = {}): Recording => ({
  id: "r1", kind: "memo", source: "microphone", content_type: "audio/webm;codecs=opus", status: "ready",
  size_bytes: 120, duration_seconds: 75, created_at: "2026-10-16T10:05:00Z", expires_at: "2026-11-15T11:00:00Z",
  shared_with_panel: false, mine: true, author_name: "Me", markers: [], transcript: null, transcript_note: null, ...over,
});
const listed = (rows: Recording[], over: Partial<Recordings> = {}): Recordings => ({
  mode: "all", retention_days: 30, panel_sharing: false, transcripts: true, transcription_problem: null,
  consent_statement: "With your permission…", consent: null, request: null, recordings: rows, ...over,
});
const done = { status: "done" as const, error: null, language: "english", lines: 3 };
const transcript: Transcript = {
  ...done, finished_at: "2026-10-16T10:07:00Z", segments: [
    { start: 0, end: 2.5, text: "Tell me about a migration." },
    { start: 2.5, end: 6, text: "We moved forty services." },
    { start: 6, end: 9, text: "It took a quarter." },
  ],
};

beforeEach(() => {
  vi.stubGlobal("MediaRecorder", class { static isTypeSupported = () => true; });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true, value: { getUserMedia: vi.fn(), enumerateDevices: vi.fn(async () => []) },
  });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("recording transcripts", () => {
  it("searches the transcript, plays from a line and quotes it into the notes", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(listed([recording({ transcript: done })]));
    const read = vi.spyOn(interviewRecordingsApi, "transcript").mockResolvedValue(transcript);
    const onMark = vi.fn();
    render(<InterviewRecorder interviewId="i1" candidateName="Nora" onMark={onMark} />);

    fireEvent.click(await screen.findByRole("button", { name: "Show transcript (3 lines)" }));
    const lines = await screen.findByRole("group", { name: "Transcript of Voice memo" });
    expect(read).toHaveBeenCalledWith("i1", "r1");
    expect(within(lines).getByText(/can mishear names/)).toBeTruthy();
    expect(within(lines).getAllByRole("listitem")).toHaveLength(3);

    fireEvent.change(within(lines).getByRole("searchbox", { name: "Search the transcript" }), { target: { value: "FORTY" } });
    expect(within(lines).getByRole("status").textContent).toBe("1 of 3 lines");
    expect(within(lines).getByText("forty").tagName).toBe("MARK");

    fireEvent.click(within(lines).getByRole("button", { name: "Play from 0:02" }));
    const player = screen.getByLabelText("Voice memo", { selector: "audio" }) as HTMLAudioElement;
    expect(player.currentTime).toBe(2.5);
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    // The line being played is the one shown as playing.
    act(() => { player.dispatchEvent(new Event("timeupdate")); });
    expect(within(lines).getByRole("listitem").getAttribute("aria-current")).toBe("true");

    fireEvent.click(within(lines).getByRole("button", { name: "Add the line at 0:02 to your notes" }));
    expect(onMark).toHaveBeenCalledWith("[0:02] “We moved forty services.” ");

    fireEvent.change(within(lines).getByRole("searchbox"), { target: { value: "salary" } });
    expect(within(lines).getByText("Nothing in the transcript matches “salary”.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hide transcript" }));
    expect(screen.queryByRole("group", { name: "Transcript of Voice memo" })).toBeNull();
  });

  it("shows a transcript on its way, and looks again until it arrives", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const list = vi.spyOn(interviewRecordingsApi, "list")
      .mockResolvedValueOnce(listed([recording({ transcript: { ...done, status: "queued", language: null, lines: 0 } })]))
      .mockResolvedValue(listed([recording({ transcript: done })]));
    render(<InterviewRecorder interviewId="i1" candidateName="Nora" />);
    expect(await screen.findByText(/Transcript on its way/)).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(8000); });
    expect(await screen.findByRole("button", { name: "Show transcript (3 lines)" })).toBeTruthy();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("says why there is none, and lets the author ask for one or try again", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(listed([
      recording({ id: "old" }),
      recording({ id: "room", kind: "interview", source: "camera", content_type: "video/webm",
        transcript_note: "The candidate agreed to this recording before being told about transcripts" }),
      recording({ id: "broken", transcript: { status: "failed", error: "The speech-to-text service refused the key.", language: null, lines: 0 } }),
      recording({ id: "theirs", mine: false, author_name: "Ivy" }),
    ], { panel_sharing: true }));
    const transcribe = vi.spyOn(interviewRecordingsApi, "transcribe").mockResolvedValue(recording());
    render(<InterviewRecorder interviewId="i1" candidateName="Nora" />);

    expect(await screen.findByText("No transcript: the candidate agreed to this recording before being told about transcripts."))
      .toBeTruthy();
    expect(screen.getByText(/The transcript could not be made. The speech-to-text service refused the key./)).toBeTruthy();
    // One recording to ask for, one to retry; none for someone else's.
    expect(screen.getAllByRole("button", { name: "Make a transcript" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Make a transcript" }));
    await waitFor(() => expect(transcribe).toHaveBeenCalledWith("i1", "old"));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(transcribe).toHaveBeenCalledWith("i1", "broken"));
  });

  it("offers nothing while the organization does not make transcripts", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(listed([recording()], { transcripts: false }));
    render(<InterviewRecorder interviewId="i1" candidateName="Nora" />);
    await screen.findByLabelText("Voice memo", { selector: "audio" });
    expect(screen.queryByRole("button", { name: "Make a transcript" })).toBeNull();
  });
});

describe("transcript setup in settings", () => {
  const base: RecordingSettingView = {
    mode: "all", retention_days: 30, panel_sharing: false, ask_in_invites: false, transcripts: false,
    transcription_problem: null,
  };
  const service = {
    source: "organization" as const, provider: "openai" as const, url: "https://api.openai.com/v1", model: "whisper-1",
    has_api_key: true, needs_api_key: true, last_test_at: null, last_test_ok: null, last_test_error: null,
  };
  const empty: TranscriptionSetup = {
    locked: null, service: null, approval: null, on: false,
    problem: "Choose a speech-to-text service under Settings → Interview recording.", ffmpeg: false, max_bytes: 25 * 1024 * 1024,
  };
  const approval = { id: "m1", version: "whisper-1", status: "active" as const, approved_by_name: "Dev Recruiter", approved_at: "2026-10-16T10:00:00Z" };

  function show(path = "/settings/interview-recording") {
    vi.spyOn(interviewRecordingsApi, "setting").mockResolvedValue(base);
    return render(<MemoryRouter initialEntries={[path]}><RecordingSettings /></MemoryRouter>);
  }

  it("walks an administrator through choosing, testing, approving and turning on", async () => {
    vi.spyOn(interviewRecordingsApi, "transcription").mockResolvedValue(empty);
    const save = vi.spyOn(interviewRecordingsApi, "saveTranscriptionService").mockResolvedValue({
      ...empty, service, problem: "Approve the speech-to-text service (whisper-1) in the AI register." });
    const test = vi.spyOn(interviewRecordingsApi, "testTranscriptionService").mockResolvedValue({
      ok: true, problem: null, setup: { ...empty, service: { ...service, last_test_ok: true, last_test_at: "2026-10-16T10:00:00Z" },
        problem: "Approve the speech-to-text service (whisper-1) in the AI register." } });
    const approve = vi.spyOn(interviewRecordingsApi, "approveTranscriptionService").mockResolvedValue({
      ...empty, service, approval, problem: null });
    const turn = vi.spyOn(interviewRecordingsApi, "switchTranscripts").mockResolvedValue({
      ...empty, service, approval, problem: null, on: true });
    show();

    const steps = await screen.findByRole("region", { name: "Transcripts" });
    const on = within(steps).getByRole("button", { name: "Turn transcripts on" }) as HTMLButtonElement;
    expect(on.disabled).toBe(true);
    expect(within(steps).getByText(/Choose a speech-to-text service under/)).toBeTruthy();
    expect((within(steps).getByRole("button", { name: "Approve the service" }) as HTMLButtonElement).disabled).toBe(true);
    // What this server covers: without ffmpeg, video relies on the sound copy.
    expect(within(steps).getByText(/carries a small sound-only copy/).textContent).toContain("(25 MB)");

    const form = within(steps).getByRole("form", { name: "Speech-to-text service" });
    fireEvent.change(within(form).getByLabelText(/^API key/), { target: { value: " sk-test " } });
    fireEvent.click(within(form).getByRole("button", { name: "Save service" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ provider: "openai", url: null, model: "whisper-1", api_key: "sk-test" }));
    expect((await within(form).findByLabelText(/^API key/) as HTMLInputElement).placeholder).toBe("Saved. Leave blank to keep it.");

    fireEvent.click(within(steps).getByRole("button", { name: "Test connection" }));
    await waitFor(() => expect(test).toHaveBeenCalled());
    expect(await within(steps).findByText(/Connected: the service answered/)).toBeTruthy();

    fireEvent.click(within(steps).getByRole("button", { name: "Approve whisper-1" }));
    await waitFor(() => expect(approve).toHaveBeenCalled());
    const link = await within(steps).findByRole("link", { name: "View it in the AI register" });
    expect(link.getAttribute("href")).toBe("/settings/ai-register#model-m1");
    expect(within(steps).getByText(/Approved by Dev Recruiter/)).toBeTruthy();

    fireEvent.click(within(steps).getByRole("button", { name: "Turn transcripts on" }));
    await waitFor(() => expect(turn).toHaveBeenCalledWith(true));
    expect(await within(steps).findByRole("button", { name: "Turn transcripts off" })).toBeTruthy();
  });

  it("asks for an address for your own service, and shows a service the server chose read-only", async () => {
    vi.spyOn(interviewRecordingsApi, "transcription").mockResolvedValue(empty);
    const save = vi.spyOn(interviewRecordingsApi, "saveTranscriptionService").mockResolvedValue(empty);
    const { unmount } = show();
    const form = await screen.findByRole("form", { name: "Speech-to-text service" });
    fireEvent.click(within(form).getByRole("radio", { name: /Your own service/ }));
    fireEvent.change(within(form).getByLabelText(/Service address/), { target: { value: "http://whisper.local:9000/v1" } });
    fireEvent.change(within(form).getByLabelText(/Model/), { target: { value: "large-v3" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save service" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ provider: "custom", url: "http://whisper.local:9000/v1", model: "large-v3" }));
    unmount();

    vi.spyOn(interviewRecordingsApi, "transcription").mockResolvedValue({
      ...empty, service: { ...service, source: "server", provider: "custom", url: "http://whisper.internal/v1", has_api_key: false, needs_api_key: false },
      problem: "Approve the speech-to-text service (whisper-1) in the AI register." });
    show();
    expect(await screen.findByText(/Whoever runs this server chose the service/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Speech-to-text service" })).toBeNull();
  });

  it("says when the server forbids transcripts", async () => {
    vi.spyOn(interviewRecordingsApi, "transcription").mockResolvedValue({
      ...empty, locked: "Whoever runs this server has switched transcripts off (INTERVIEW_TRANSCRIPTS=false), so they are turned on there." });
    show();
    expect(await screen.findByText(/switched transcripts off/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Turn transcripts on" })).toBeNull();
  });
});

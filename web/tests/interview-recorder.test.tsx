import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { interviewRecordingsApi, type Recording, type Recordings } from "../src/api/interviewRecordings";
import { clock, InterviewRecorder } from "../src/components/InterviewRecorder";

class FakeRecorder extends EventTarget {
  static last: FakeRecorder | null = null;
  static all: FakeRecorder[] = [];
  static isTypeSupported = (type: string) => type === "audio/webm;codecs=opus" || type === "video/webm;codecs=vp8,opus";
  state: "inactive" | "recording" | "paused" = "inactive";
  timeslice = 0;
  constructor(readonly stream: MediaStream, readonly options: MediaRecorderOptions) {
    super();
    FakeRecorder.last = this;
    FakeRecorder.all.push(this);
  }
  get mimeType() { return this.options.mimeType ?? ""; }
  start(timeslice: number) { this.state = "recording"; this.timeslice = timeslice; }
  pause() { this.state = "paused"; }
  resume() { this.state = "recording"; }
  emit(text: string) {
    const event = new Event("dataavailable") as BlobEvent;
    Object.defineProperty(event, "data", { value: new Blob([text], { type: this.mimeType }) });
    this.dispatchEvent(event);
  }
  stop() {
    this.state = "inactive";
    this.emit("last");
    this.dispatchEvent(new Event("stop"));
  }
}

const track = { stop: vi.fn(), addEventListener: vi.fn() };
const stream = { getTracks: () => [track], getAudioTracks: () => [track], getVideoTracks: () => [] } as unknown as MediaStream;
const getUserMedia = vi.fn(async (_constraints: MediaStreamConstraints) => stream);
const enumerateDevices = vi.fn(async () => [
  { kind: "audioinput", deviceId: "mic-2", label: "USB headset", groupId: "g" },
  { kind: "videoinput", deviceId: "cam-2", label: "", groupId: "g" },
] as MediaDeviceInfo[]);

const STATEMENT = "With your permission, we would like to record this interview.";
const recording = (over: Partial<Recording> = {}): Recording => ({
  id: "r1", kind: "memo", source: "microphone", content_type: "audio/webm;codecs=opus", status: "ready",
  size_bytes: 120, duration_seconds: 75, created_at: "2026-10-16T10:05:00Z", expires_at: "2026-11-15T11:00:00Z",
  shared_with_panel: false, mine: true, author_name: "Me", markers: [], ...over,
});
const empty: Recordings = {
  mode: "all", retention_days: 30, panel_sharing: false, consent_statement: STATEMENT,
  consent: null, request: null, recordings: [],
};

beforeEach(() => {
  FakeRecorder.last = null;
  FakeRecorder.all = [];
  track.stop.mockClear();
  getUserMedia.mockReset();
  getUserMedia.mockImplementation(async () => stream);
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia, enumerateDevices } });
  try { window.localStorage.clear(); } catch { /* not needed */ }
});
afterEach(() => {
  vi.unstubAllGlobals();
  getUserMedia.mockClear();
});

function show(onMark = vi.fn()) {
  render(<InterviewRecorder interviewId="interview" candidateName="Nora Tester" onMark={onMark} />);
  return onMark;
}

describe("interview recorder", () => {
  it("releases a device granted after leaving the notes page", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    const start = vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording());
    let grant!: (value: MediaStream) => void;
    getUserMedia.mockImplementationOnce(() => new Promise((resolve) => { grant = resolve; }));
    const page = render(<InterviewRecorder interviewId="interview" candidateName="Nora Tester" />);
    fireEvent.click(await screen.findByRole("button", { name: "Voice memo" }));
    expect(screen.getByRole("status").textContent).toContain("Starting recording");
    page.unmount();
    await act(async () => { grant(stream); });

    expect(track.stop).toHaveBeenCalled();
    expect(start).not.toHaveBeenCalled();
  });

  it("stops a shared tab immediately if the page closes while asking for microphone access", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue({
      ...empty, consent: { granted: true, occurred_at: "2026-10-16T10:01:00Z", captured_via: "candidate_portal" },
    });
    const start = vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording());
    let grant!: (value: MediaStream) => void;
    getUserMedia.mockImplementationOnce(() => new Promise((resolve) => { grant = resolve; }));
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: {
      getUserMedia, enumerateDevices, getDisplayMedia: vi.fn(async () => stream),
    } });
    const page = render(<InterviewRecorder interviewId="interview" candidateName="Nora Tester" />);
    fireEvent.click(await screen.findByRole("button", { name: "Record the video call" }));
    await waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    page.unmount();
    expect(track.stop).toHaveBeenCalled();
    await act(async () => { grant(stream); });
    expect(start).not.toHaveBeenCalled();
  });

  it("removes an empty recording if the page closes while the server starts it", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    let resolveStart!: (value: Recording) => void;
    const start = vi.spyOn(interviewRecordingsApi, "start").mockImplementation(() => new Promise((resolve) => { resolveStart = resolve; }));
    const remove = vi.spyOn(interviewRecordingsApi, "remove").mockResolvedValue(undefined);
    const page = render(<InterviewRecorder interviewId="interview" candidateName="Nora Tester" />);
    fireEvent.click(await screen.findByRole("button", { name: "Voice memo" }));
    await waitFor(() => expect(start).toHaveBeenCalled());
    page.unmount();
    expect(track.stop).toHaveBeenCalled();
    await act(async () => { resolveStart(recording({ status: "recording" })); });

    expect(track.stop).toHaveBeenCalled();
    await waitFor(() => expect(remove).toHaveBeenCalledWith("interview", "r1"));
  });

  it("releases the device and removes the empty row when recorder startup fails", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording({ status: "recording" }));
    const remove = vi.spyOn(interviewRecordingsApi, "remove").mockResolvedValue(undefined);
    const fails = vi.spyOn(FakeRecorder.prototype, "start").mockImplementationOnce(() => { throw new Error("codec failure"); });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Voice memo" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith("interview", "r1"));
    expect(track.stop).toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Recording controls" })).toBeNull();
    expect(screen.getByText(/codec failure/)).toBeTruthy();
    fails.mockRestore();
  });

  it("records in uploaded chunks, pauses, marks moments for the notes, and lists the result", async () => {
    const list = vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    const start = vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording({ status: "recording", size_bytes: 0, duration_seconds: null }));
    const upload = vi.spyOn(interviewRecordingsApi, "uploadPart").mockResolvedValue({ seq: 0, size_bytes: 1 });
    const mark = vi.spyOn(interviewRecordingsApi, "mark").mockResolvedValue(recording());
    const finish = vi.spyOn(interviewRecordingsApi, "finish").mockResolvedValue(recording());
    const onMark = show();
    fireEvent.click(await screen.findByRole("button", { name: "Voice memo" }));

    const bar = await screen.findByRole("region", { name: "Recording controls" });
    expect(within(bar).getByRole("status").textContent).toContain("Recording 0:00");
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true, video: false });
    expect(start).toHaveBeenCalledWith("interview", "memo", "microphone", "audio/webm;codecs=opus");
    const recorder = FakeRecorder.last!;
    expect(recorder.timeslice).toBe(10_000);
    act(() => recorder.emit("first"));
    await waitFor(() => expect(upload).toHaveBeenCalledWith("interview", "r1", 0, expect.any(Blob)));

    fireEvent.click(within(bar).getByRole("button", { name: "Mark moment" }));
    expect(onMark).toHaveBeenCalledWith("[0:00] ");
    await waitFor(() => expect(mark).toHaveBeenCalledWith("interview", "r1", 0));
    expect(within(bar).getByText(/1 marked/)).toBeTruthy();

    fireEvent.click(within(bar).getByRole("button", { name: "Pause" }));
    expect(recorder.state).toBe("paused");
    expect(within(bar).getByRole("status").textContent).toContain("Paused");
    expect((within(bar).getByRole("button", { name: "Mark moment" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(bar).getByRole("button", { name: "Resume" }));
    expect(recorder.state).toBe("recording");

    list.mockResolvedValue({ ...empty, recordings: [recording({ markers: [0, 42] })] });
    fireEvent.click(within(bar).getByRole("button", { name: "Stop recording" }));
    await waitFor(() => expect(finish).toHaveBeenCalledWith("interview", "r1", expect.any(Number), false));
    expect(upload).toHaveBeenLastCalledWith("interview", "r1", 1, expect.any(Blob));
    expect(track.stop).toHaveBeenCalled();
    const player = await screen.findByLabelText("Voice memo") as HTMLAudioElement;
    expect(player.tagName).toBe("AUDIO");
    expect(player.getAttribute("src")).toBe("/api/interviews/interview/recordings/r1/media");
    expect(screen.queryByRole("region", { name: "Recording controls" })).toBeNull();

    // A marked moment plays from where it was marked.
    const play = vi.fn(async () => {});
    Object.defineProperty(player, "play", { value: play });
    fireEvent.click(screen.getByRole("button", { name: "Play Voice memo from 0:42" }));
    expect(player.currentTime).toBe(42);
    expect(play).toHaveBeenCalled();
  });

  it("uses the microphone chosen in the device picker", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    vi.spyOn(interviewRecordingsApi, "start").mockRejectedValue(new Error("stop here"));
    show();
    const picker = await screen.findByLabelText("Microphone");
    expect(within(picker).getByRole("option", { name: "USB headset" })).toBeTruthy();
    expect(within(screen.getByLabelText("Camera")).getByRole("option", { name: "Camera 1" })).toBeTruthy();
    fireEvent.change(picker, { target: { value: "mic-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Voice memo" }));
    await waitFor(() => expect(getUserMedia).toHaveBeenCalledWith({ audio: { deviceId: { exact: "mic-2" } }, video: false }));
  });

  it("asks ahead by email or in the room before the interview itself can be recorded", async () => {
    const list = vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    const ask = vi.spyOn(interviewRecordingsApi, "askCandidate").mockResolvedValue({ requested_at: "2026-10-16T09:00:00Z", email_status: "queued" });
    const consent = vi.spyOn(interviewRecordingsApi, "consent").mockResolvedValue({ granted: true, occurred_at: "2026-10-16T10:01:00Z", captured_via: "interviewer_attestation" });
    show();
    expect(await screen.findByText(/records Nora Tester too/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record in the room" })).toBeNull();

    list.mockResolvedValue({ ...empty, request: { requested_at: "2026-10-16T09:00:00Z", email_status: "queued" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask by email first" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("interview"));
    expect(await screen.findByText(/the email was waiting to be sent/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Ask again by email" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Ask in the room" }));
    expect(screen.getByText(STATEMENT)).toBeTruthy();
    list.mockResolvedValue({ ...empty, consent: { granted: true, occurred_at: "2026-10-16T10:01:00Z", captured_via: "candidate_portal" } });
    fireEvent.click(screen.getByRole("button", { name: "Candidate agreed" }));
    await waitFor(() => expect(consent).toHaveBeenCalledWith("interview", true));
    expect(await screen.findByText(/agreed to recording in their candidate portal/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Record in the room" })).toBeTruthy();
    // No getDisplayMedia in this browser, so no option to record the call.
    expect(screen.queryByRole("button", { name: "Record the video call" })).toBeNull();
  });

  it("deletes the interview recordings when the candidate asks to stop", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue({
      ...empty, consent: { granted: true, occurred_at: "2026-10-16T10:01:00Z", captured_via: "interviewer_attestation" },
      recordings: [recording({ id: "r2", kind: "interview", source: "camera", content_type: "video/webm" })],
    });
    const consent = vi.spyOn(interviewRecordingsApi, "consent").mockResolvedValue({ granted: false, occurred_at: "2026-10-16T10:20:00Z", captured_via: "interviewer_attestation" });
    show();
    expect((await screen.findByLabelText("Interview · in the room")).tagName).toBe("VIDEO");
    fireEvent.click(screen.getByRole("button", { name: "Candidate asked to stop" }));
    expect(consent).not.toHaveBeenCalled();
    vi.mocked(interviewRecordingsApi.list).mockResolvedValue({ ...empty, consent: { granted: false, occurred_at: "2026-10-16T10:20:00Z", captured_via: "interviewer_attestation" } });
    fireEvent.click(screen.getByRole("button", { name: "Delete interview recordings" }));
    await waitFor(() => expect(consent).toHaveBeenCalledWith("interview", false));
    expect(await screen.findByText(/They said no in the room/)).toBeTruthy();
    expect(screen.queryByLabelText("Interview · in the room")).toBeNull();
  });

  it("shares with the panel when allowed, and lists what others shared", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue({
      ...empty, panel_sharing: true,
      recordings: [recording(), recording({ id: "r9", mine: false, author_name: "Pat Panelist", source: "camera", content_type: "video/webm" })],
    });
    const share = vi.spyOn(interviewRecordingsApi, "share").mockResolvedValue(recording({ shared_with_panel: true }));
    show();
    const mine = await screen.findByRole("list", { name: "Your recordings" });
    fireEvent.click(within(mine).getByRole("checkbox", { name: "Share with the panel" }));
    await waitFor(() => expect(share).toHaveBeenCalledWith("interview", "r1", true));
    const shared = screen.getByRole("list", { name: "Shared with the panel" });
    expect(within(shared).getByText(/Pat Panelist/)).toBeTruthy();
    expect(within(shared).queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(within(shared).queryByRole("checkbox")).toBeNull();
  });

  it("follows the organization's setting", async () => {
    const list = vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue({ ...empty, mode: "memos" });
    show();
    expect(await screen.findByText(/allows memos only/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Voice memo" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ask in the room" })).toBeNull();

    list.mockResolvedValue({ ...empty, mode: "off", recordings: [recording()] });
    render(<InterviewRecorder interviewId="other" candidateName="Nora Tester" />);
    expect(await screen.findByText(/has turned recording off/)).toBeTruthy();
  });

  it("explains a refused microphone and a refused upload", async () => {
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    getUserMedia.mockRejectedValueOnce(new DOMException("denied", "NotAllowedError"));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Voice memo" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/permission to use the microphone/);

    vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording({ status: "recording" }));
    vi.spyOn(interviewRecordingsApi, "uploadPart").mockRejectedValue(new ApiError(409, "The candidate has withdrawn consent to recording."));
    const finish = vi.spyOn(interviewRecordingsApi, "finish");
    fireEvent.click(screen.getByRole("button", { name: "Voice memo" }));
    await screen.findByRole("button", { name: "Stop recording" });
    act(() => FakeRecorder.last!.emit("chunk"));
    expect((await screen.findByText(/Recording stopped: The candidate has withdrawn/)).textContent)
      .toMatch(/What was uploaded before that is saved/);
    await screen.findByRole("button", { name: "Voice memo" });
    expect(finish).not.toHaveBeenCalled();
  });

  it("records a small sound-only copy beside a video, for its transcript", async () => {
    vi.stubGlobal("MediaStream", class { constructor(readonly tracks: MediaStreamTrack[]) {} getAudioTracks() { return this.tracks; } });
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    const start = vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording({ source: "camera", content_type: "video/webm", status: "recording" }));
    const upload = vi.spyOn(interviewRecordingsApi, "uploadPart").mockResolvedValue({ seq: 0, size_bytes: 1 });
    const sound = vi.spyOn(interviewRecordingsApi, "uploadSoundPart").mockResolvedValue({ seq: 0, size_bytes: 1 });
    const finish = vi.spyOn(interviewRecordingsApi, "finish").mockResolvedValue(recording());
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Video memo" }));
    const bar = await screen.findByRole("region", { name: "Recording controls" });
    expect(start).toHaveBeenCalledWith("interview", "memo", "camera", "video/webm;codecs=vp8,opus", "audio/webm;codecs=opus");
    const [video, copy] = FakeRecorder.all;
    expect(copy.options).toEqual({ mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 32_000 });
    expect(copy.state).toBe("recording");

    act(() => { video.emit("frames"); copy.emit("speech"); });
    await waitFor(() => expect(sound).toHaveBeenCalledWith("interview", "r1", 0, expect.any(Blob)));
    expect(upload).toHaveBeenCalledWith("interview", "r1", 0, expect.any(Blob));
    // They pause and resume together, so the transcript's times match the video's.
    fireEvent.click(within(bar).getByRole("button", { name: "Pause" }));
    expect([video.state, copy.state]).toEqual(["paused", "paused"]);
    fireEvent.click(within(bar).getByRole("button", { name: "Resume" }));
    fireEvent.click(within(bar).getByRole("button", { name: "Stop recording" }));
    await waitFor(() => expect(finish).toHaveBeenCalledWith("interview", "r1", expect.any(Number), true));
    expect(copy.state).toBe("inactive");
  });

  it("keeps recording when the sound copy cannot upload, and says the copy is incomplete", async () => {
    vi.stubGlobal("MediaStream", class { constructor(readonly tracks: MediaStreamTrack[]) {} getAudioTracks() { return this.tracks; } });
    vi.spyOn(interviewRecordingsApi, "list").mockResolvedValue(empty);
    vi.spyOn(interviewRecordingsApi, "start").mockResolvedValue(recording({ source: "camera", content_type: "video/webm", status: "recording" }));
    vi.spyOn(interviewRecordingsApi, "uploadPart").mockResolvedValue({ seq: 0, size_bytes: 1 });
    vi.spyOn(interviewRecordingsApi, "uploadSoundPart").mockRejectedValue(new ApiError(413, "That chunk is too large."));
    const finish = vi.spyOn(interviewRecordingsApi, "finish").mockResolvedValue(recording());
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Video memo" }));
    const bar = await screen.findByRole("region", { name: "Recording controls" });
    const [, copy] = FakeRecorder.all;
    act(() => copy.emit("speech"));
    await waitFor(() => expect(copy.state).toBe("inactive"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(within(bar).getByRole("status").textContent).toContain("Recording");
    fireEvent.click(within(bar).getByRole("button", { name: "Stop recording" }));
    await waitFor(() => expect(finish).toHaveBeenCalledWith("interview", "r1", expect.any(Number), false));
  });

  it("says so when the browser cannot record", () => {
    vi.stubGlobal("MediaRecorder", undefined);
    show();
    expect(screen.getByText(/This browser cannot record audio or video/)).toBeTruthy();
  });

  it("formats durations", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(75)).toBe("1:15");
    expect(clock(3725)).toBe("1:02:05");
  });
});

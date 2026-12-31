import { request } from "./client";
import type { components } from "./schema";

export type Recording = components["schemas"]["Recording"];
export type Recordings = components["schemas"]["Recordings"];
export type RecordingConsent = components["schemas"]["RecordingConsent"];
export type RecordingRequest = components["schemas"]["RecordingRequest"];
export type RecordingSetting = Omit<components["schemas"]["RecordingSettingView"], "transcription_problem">;
export type RecordingSettingView = components["schemas"]["RecordingSettingView"];
export type Transcript = components["schemas"]["Transcript"];
export type TranscriptState = components["schemas"]["TranscriptState"];
export type RecordingKind = Recording["kind"];
export type RecordingSource = Recording["source"];

export type TranscriptionSetup = components["schemas"]["TranscriptionSetup"];
export type TranscriptionServiceInput = components["schemas"]["TranscriptionServiceInput"];
export type TranscriptionTest = components["schemas"]["TranscriptionTest"];

const base = (interviewId: string) => `/interviews/${interviewId}/recordings`;
const TRANSCRIPTION = "/settings/interview-recording/transcription";
/** Where an administrator sets up recording and transcripts. */
export const RECORDING_SETTINGS = "/settings/interview-recording";
export const TRANSCRIPT_SETTINGS = "/settings/interview-recording#transcripts";

export const interviewRecordingsApi = {
  list: (interviewId: string) => request<Recordings>(base(interviewId)),
  /** The candidate's answer given in the room, noted by the interviewer. */
  consent: (interviewId: string, granted: boolean) =>
    request<RecordingConsent>(`/interviews/${interviewId}/recording-consent`, {
      method: "POST", body: JSON.stringify({ granted }),
    }),
  /** Ask the candidate ahead, in their portal, with a link by email. */
  askCandidate: (interviewId: string) =>
    request<RecordingRequest>(`/interviews/${interviewId}/recording-request`, { method: "POST" }),
  start: (interviewId: string, kind: RecordingKind, source: RecordingSource, contentType: string, soundContentType?: string) =>
    request<Recording>(base(interviewId), {
      method: "POST",
      body: JSON.stringify({ kind, source, content_type: contentType, ...(soundContentType ? { sound_content_type: soundContentType } : {}) }),
    }),
  uploadPart: (interviewId: string, recordingId: string, seq: number, chunk: Blob) =>
    request<{ seq: number; size_bytes: number }>(`${base(interviewId)}/${recordingId}/parts/${seq}`, {
      method: "PUT", body: chunk, headers: { "Content-Type": chunk.type || "application/octet-stream" },
    }),
  /** A chunk of the small sound-only copy recorded beside a video, which its transcript is made from. */
  uploadSoundPart: (interviewId: string, recordingId: string, seq: number, chunk: Blob) =>
    request<{ seq: number; size_bytes: number }>(`${base(interviewId)}/${recordingId}/sound-parts/${seq}`, {
      method: "PUT", body: chunk, headers: { "Content-Type": chunk.type || "application/octet-stream" },
    }),
  finish: (interviewId: string, recordingId: string, durationSeconds: number, soundComplete = false) =>
    request<Recording>(`${base(interviewId)}/${recordingId}/finish`, {
      method: "POST", body: JSON.stringify({ duration_seconds: durationSeconds, sound_complete: soundComplete }),
    }),
  mark: (interviewId: string, recordingId: string, atSeconds: number) =>
    request<Recording>(`${base(interviewId)}/${recordingId}/markers`, {
      method: "POST", body: JSON.stringify({ at_seconds: atSeconds }),
    }),
  share: (interviewId: string, recordingId: string, shared: boolean) =>
    request<Recording>(`${base(interviewId)}/${recordingId}/sharing`, {
      method: "PUT", body: JSON.stringify({ shared }),
    }),
  /** Ask for a transcript of a finished recording, or again after one failed. */
  transcribe: (interviewId: string, recordingId: string) =>
    request<Recording>(`${base(interviewId)}/${recordingId}/transcript`, { method: "POST" }),
  transcript: (interviewId: string, recordingId: string) =>
    request<Transcript>(`${base(interviewId)}/${recordingId}/transcript`),
  remove: (interviewId: string, recordingId: string) =>
    request<void>(`${base(interviewId)}/${recordingId}`, { method: "DELETE" }),
  /** Played by an <audio> or <video> element, which sends the session cookie itself. */
  mediaUrl: (interviewId: string, recordingId: string) =>
    `/api${base(interviewId)}/${recordingId}/media`,
  setting: () => request<RecordingSettingView>("/settings/interview-recording"),
  /** Everything but transcripts, which are switched on with the service that makes them. */
  saveSetting: ({ mode, retention_days, panel_sharing, ask_in_invites }: Omit<RecordingSetting, "transcripts">) =>
    request<RecordingSettingView>("/settings/interview-recording", {
      method: "PUT", body: JSON.stringify({ mode, retention_days, panel_sharing, ask_in_invites }),
    }),
  transcription: () => request<TranscriptionSetup>(TRANSCRIPTION),
  saveTranscriptionService: (service: TranscriptionServiceInput) =>
    request<TranscriptionSetup>(TRANSCRIPTION, { method: "PUT", body: JSON.stringify(service) }),
  testTranscriptionService: () => request<TranscriptionTest>(`${TRANSCRIPTION}/test`, { method: "POST" }),
  /** Registers the service in the AI register and approves it, in the signed-in administrator's name. */
  approveTranscriptionService: () => request<TranscriptionSetup>(`${TRANSCRIPTION}/approve`, { method: "POST" }),
  switchTranscripts: (on: boolean) =>
    request<TranscriptionSetup>(`${TRANSCRIPTION}/switch`, { method: "PUT", body: JSON.stringify({ on }) }),
};

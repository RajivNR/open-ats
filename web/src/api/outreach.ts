import { request } from "./client";
import type { components } from "./schema";

export type OutreachSequenceRow = components["schemas"]["OutreachSequenceRow"];
export type OutreachSequenceInput = components["schemas"]["OutreachSequenceInput"];
export type OutreachStepInput = components["schemas"]["OutreachStepInput"];
export type OutreachEnrollmentRow = components["schemas"]["OutreachEnrollmentRow"];
export type CandidateOutreach = components["schemas"]["CandidateOutreach"];
export type OutreachStopPage = components["schemas"]["OutreachStopPage"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const outreachApi = {
  sequences: () => request<OutreachSequenceRow[]>("/outreach/sequences"),
  createSequence: (body: OutreachSequenceInput) => request<OutreachSequenceRow>("/outreach/sequences", json("POST", body)),
  saveSequence: (sequenceId: string, body: OutreachSequenceInput) =>
    request<OutreachSequenceRow>(`/outreach/sequences/${sequenceId}`, json("PUT", body)),
  deleteSequence: (sequenceId: string) => request<void>(`/outreach/sequences/${sequenceId}`, { method: "DELETE" }),
  enrollments: (activeOnly: boolean) => request<OutreachEnrollmentRow[]>(`/outreach/enrollments?active_only=${activeOnly}`),
  stop: (enrollmentId: string) => request<OutreachEnrollmentRow>(`/outreach/enrollments/${enrollmentId}/stop`, { method: "POST", body: "{}" }),
  forCandidate: (candidateId: string) => request<CandidateOutreach>(`/candidates/${candidateId}/outreach`),
  start: (candidateId: string, sequenceId: string, jobId: string | null) =>
    request<CandidateOutreach>(`/candidates/${candidateId}/outreach`, json("POST", { sequence_id: sequenceId, job_id: jobId })),
  // The person contacted, from the link in an email.
  stopPage: (token: string) => request<OutreachStopPage>(`/outreach/stop/${encodeURIComponent(token)}`),
  stopEmails: (token: string) => request<OutreachStopPage>(`/outreach/stop/${encodeURIComponent(token)}`, { method: "POST", body: "{}" }),
};

/** Why a sequence ended, in words. */
export const STOP_REASON: Record<string, string> = {
  replied: "They replied",
  opted_out: "They asked to stop",
  applied: "They applied",
  erased: "Their data was erased",
  sender_left: "The sender can no longer send it",
  stopped_by_team: "Stopped by the team",
  no_email: "No email address",
};

/** Where someone is in a sequence, in words. */
export function enrollmentStatus(row: Pick<OutreachEnrollmentRow, "status" | "stop_reason" | "emails_sent" | "steps">): string {
  if (row.status === "finished") return `Finished: all ${row.steps} emails sent`;
  if (row.status === "stopped") return `Stopped: ${(STOP_REASON[row.stop_reason ?? ""] ?? row.stop_reason ?? "").toLowerCase()} after ${row.emails_sent} of ${row.steps}`;
  return `${row.emails_sent} of ${row.steps} sent`;
}

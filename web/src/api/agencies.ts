import { request } from "./client";
import type { components } from "./schema";

export type Agency = components["schemas"]["Agency"];
export type AgencyContact = components["schemas"]["AgencyContact"];
export type ReceivedSubmission = components["schemas"]["ReceivedSubmission"];
export type CandidateAgencySubmission = components["schemas"]["CandidateAgencySubmission"];
export type AgencyOverview = components["schemas"]["AgencyOverview"];
export type AgencyJob = components["schemas"]["AgencyJob"];
export type AgencySubmission = components["schemas"]["AgencySubmission"];
export type NewSubmission = components["schemas"]["NewSubmission"];
export type Submitted = components["schemas"]["Submitted"];

const json = (method: string, body: unknown) => ({ method, body: JSON.stringify(body) });

/** The hiring team's side: owners, administrators and recruiters. */
export const agencies = {
  list: () => request<Agency[]>("/agencies"),
  add: (name: string, terms: string) => request<Agency>("/agencies", json("POST", { name, terms: terms.trim() || null })),
  change: (id: string, fields: { name: string; terms: string | null; is_active: boolean }) =>
    request<Agency>(`/agencies/${id}`, json("PUT", fields)),
  addContact: (id: string, email: string, fullName: string) =>
    request<Agency>(`/agencies/${id}/contacts`, json("POST", { email, full_name: fullName })),
  switchContact: (id: string, contactId: string, isActive: boolean) =>
    request<Agency>(`/agencies/${id}/contacts/${contactId}`, json("PUT", { is_active: isActive })),
  invite: (id: string, contactId: string) =>
    request<{ email: string; expires_at: string }>(`/agencies/${id}/contacts/${contactId}/invite`, { method: "POST" }),
  setJobs: (id: string, jobIds: string[]) => request<Agency>(`/agencies/${id}/jobs`, json("PUT", { job_ids: jobIds })),
  received: () => request<ReceivedSubmission[]>("/agencies/submissions"),
  forCandidate: (candidateId: string) =>
    request<CandidateAgencySubmission[]>(`/candidates/${candidateId}/agency-submissions`),
};

/** The agency's side: its own session, nothing of the workspace. */
export const agencyPortal = {
  organization: (slug: string) => request<components["schemas"]["AgencyPortalOrganization"]>(`/agency-portal/org/${slug}`),
  requestLink: (slug: string, email: string) =>
    request<{ message: string }>(`/agency-portal/org/${slug}/sign-in`, json("POST", { email })),
  startSession: (token: string) => request<AgencyOverview>("/agency-portal/session", json("POST", { token })),
  me: () => request<AgencyOverview>("/agency-portal/me"),
  signOut: () => request<void>("/agency-portal/sign-out", { method: "POST" }),
  submit: (body: NewSubmission) => request<Submitted>("/agency-portal/submissions", json("POST", body)),
  attachResume: (submissionId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    // No Content-Type header: the browser has to set the multipart boundary.
    return request<{ document_id: string; filename: string }>(
      `/agency-portal/submissions/${submissionId}/resume`, { method: "POST", body: form });
  },
};

/** What an agency is told. Deliberately no stage, reason or feedback. */
export const agencyProgressLabels: Record<AgencySubmission["progress"], string> = {
  submitted: "Submitted",
  in_process: "In process",
  hired: "Hired",
  not_progressing: "Not progressing",
  already_on_role: "Already being considered",
};

/** Mapped onto the status badge colours the rest of the product uses. */
export const agencyProgressBadge: Record<AgencySubmission["progress"], string> = {
  submitted: "queued",
  in_process: "scheduled",
  hired: "hired",
  not_progressing: "cancelled",
  already_on_role: "cancelled",
};

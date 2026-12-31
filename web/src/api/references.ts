import { request } from "./client";
import type { components } from "./schema";

export type ReferenceRequestRow = components["schemas"]["ReferenceRequestRow"];
export type RefereeRow = components["schemas"]["RefereeRow"];
export type NewReferee = components["schemas"]["NewReferee"];
export type NewReferenceRequest = components["schemas"]["NewReferenceRequest"];
export type ReferenceQuestionRow = components["schemas"]["ReferenceQuestionRow"];
export type ReferenceQuestionInput = components["schemas"]["ReferenceQuestionInput"];
export type ReferenceForm = components["schemas"]["ReferenceForm"];
export type PortalReferenceRequest = components["schemas"]["PortalReferenceRequest"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const referencesApi = {
  list: (applicationId: string) => request<ReferenceRequestRow[]>(`/applications/${applicationId}/references`),
  ask: (applicationId: string, body: NewReferenceRequest) =>
    request<ReferenceRequestRow[]>(`/applications/${applicationId}/references`, json("POST", body)),
  addReferee: (applicationId: string, requestId: string, body: NewReferee) =>
    request<ReferenceRequestRow[]>(`/applications/${applicationId}/references/${requestId}/referees`, json("POST", body)),
  resend: (applicationId: string, requestId: string, refereeId: string) =>
    request<ReferenceRequestRow[]>(`/applications/${applicationId}/references/${requestId}/referees/${refereeId}/resend`,
      { method: "POST", body: "{}" }),
  cancel: (applicationId: string, requestId: string) =>
    request<ReferenceRequestRow[]>(`/applications/${applicationId}/references/${requestId}/cancel`, { method: "POST", body: "{}" }),
  questions: () => request<ReferenceQuestionRow[]>("/settings/reference-questions"),
  saveQuestions: (questions: ReferenceQuestionInput[]) =>
    request<ReferenceQuestionRow[]>("/settings/reference-questions", json("PUT", { questions })),
  // The referee's page, reached from their emailed link.
  form: (token: string) => request<ReferenceForm>(`/references/respond/${encodeURIComponent(token)}`),
  submit: (token: string, consent: boolean, answers: Record<string, string>) =>
    request<ReferenceForm>(`/references/respond/${encodeURIComponent(token)}`, json("POST", { consent, answers })),
  decline: (token: string, reason: string | null) =>
    request<ReferenceForm>(`/references/respond/${encodeURIComponent(token)}/decline`, json("POST", { reason })),
  // The candidate's side, in the portal.
  portal: () => request<PortalReferenceRequest[]>("/portal/references"),
  portalName: (requestId: string, body: NewReferee) =>
    request<PortalReferenceRequest[]>(`/portal/references/${requestId}/referees`, json("POST", body)),
};

/** What a referee's status means, in a phrase. */
export const REFEREE_STATUS: Record<string, string> = {
  asked: "Asked",
  answered: "Answered",
  declined: "Declined",
  expired: "Link ran out",
  withdrawn: "No longer asked",
};

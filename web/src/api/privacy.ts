import { request } from "./client";
import type { components } from "./schema";

export type DataRequest = components["schemas"]["DataRequest"];
export type DataRequestDetail = components["schemas"]["DataRequestDetail"];
export type NewDataRequest = components["schemas"]["NewDataRequest"];
export type RequestUpdate = components["schemas"]["RequestUpdate"];
export type RetentionOverview = components["schemas"]["RetentionOverview"];
export type RetentionPolicy = components["schemas"]["RetentionPolicy"];
export type PolicyUpdate = components["schemas"]["PolicyUpdate"];
export type ConsentOverview = components["schemas"]["ConsentOverview"];
export type ConsentChange = components["schemas"]["ConsentChange"];
export type RequestState = "open" | "closed" | "all";

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const privacy = {
  requests: (state: RequestState) => request<DataRequest[]>(`/privacy/requests?state=${state}`),
  request: (id: string) => request<DataRequestDetail>(`/privacy/requests/${id}`),
  createRequest: (body: NewDataRequest) => request<DataRequestDetail>("/privacy/requests", json("POST", body)),
  updateRequest: (id: string, body: RequestUpdate) => request<DataRequestDetail>(`/privacy/requests/${id}`, json("PATCH", body)),
  erase: (id: string, confirmEmail: string) =>
    request<DataRequestDetail>(`/privacy/requests/${id}/erase`, json("POST", { confirm_email: confirmEmail })),
  exportUrl: (id: string) => `/api/privacy/requests/${id}/export`,
  retention: () => request<RetentionOverview>("/privacy/retention"),
  updatePolicy: (id: string, body: PolicyUpdate) => request<RetentionPolicy>(`/privacy/retention/policies/${id}`, json("PUT", body)),
  setAutoErase: (autoErase: boolean) => request<{ auto_erase: boolean }>("/privacy/retention/settings", json("PUT", { auto_erase: autoErase })),
  eraseDue: (expected: number) => request<{ erased: number }>("/privacy/retention/erase-due", json("POST", { expected })),
  consent: (candidateId: string) => request<ConsentOverview>(`/candidates/${candidateId}/consent`),
  recordConsent: (candidateId: string, body: ConsentChange) =>
    request<ConsentOverview>(`/candidates/${candidateId}/consent`, json("POST", body)),
};

export const kindLabels: Record<NewDataRequest["kind"], string> = {
  access: "Access (copy of their data)", erasure: "Erasure", rectification: "Rectification",
  portability: "Portability", objection: "Objection", restriction: "Restriction of processing",
};
export const statusLabels: Record<DataRequest["status"], string> = {
  received: "Received", verifying: "Verifying identity", in_progress: "In progress",
  completed: "Completed", refused: "Refused", withdrawn: "Withdrawn",
};
export const purposeLabels: Record<ConsentChange["purpose"], string> = {
  application_processing: "Processing their application", talent_pool: "Keeping them in the talent pool",
  marketing: "Marketing", background_check: "Background check", ai_assisted_screening: "AI-assisted screening",
};
export const subjectLabels: Record<RetentionPolicy["subject"], string> = {
  prospect: "Prospects who never applied", active_applicant: "Applicants still in progress",
  rejected: "Rejected applicants", withdrawn: "Withdrawn applicants", hired: "Hired candidates",
};

/** Assignments: take-home tasks and timed tests (migration 0120). */

import { request } from "./client";
import type { components } from "./schema";

export type AssignmentRow = components["schemas"]["AssignmentRow"];
export type AssignmentPage = components["schemas"]["AssignmentPage"];
export type AssignmentTemplate = components["schemas"]["TemplateRow"];
export type NewAssignment = components["schemas"]["NewAssignment"];
export type TemplateFields = components["schemas"]["TemplateFields"];
export type Recommendation = components["schemas"]["ReviewFields"]["recommendation"];

const json = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const assignmentsApi = {
  list: (applicationId: string) => request<AssignmentRow[]>(`/applications/${applicationId}/assignments`),
  send: (applicationId: string, body: NewAssignment) =>
    request<AssignmentRow[]>(`/applications/${applicationId}/assignments`, json("POST", body)),
  resend: (applicationId: string, id: string, dueAt: string) =>
    request<AssignmentRow[]>(`/applications/${applicationId}/assignments/${id}/resend`, json("POST", { due_at: dueAt })),
  cancel: (applicationId: string, id: string) =>
    request<AssignmentRow[]>(`/applications/${applicationId}/assignments/${id}/cancel`, json("POST")),
  review: (applicationId: string, id: string, recommendation: Recommendation, notes: string | null) =>
    request<AssignmentRow[]>(`/applications/${applicationId}/assignments/${id}/review`, json("PUT", { recommendation, notes })),
  templates: () => request<AssignmentTemplate[]>("/assignment-templates"),
  addTemplate: (body: TemplateFields) => request<AssignmentTemplate>("/assignment-templates", json("POST", body)),
  saveTemplate: (id: string, body: TemplateFields) => request<AssignmentTemplate>(`/assignment-templates/${id}`, json("PUT", body)),
  removeTemplate: (id: string) => request<void>(`/assignment-templates/${id}`, json("DELETE")),
  // The candidate's page.
  page: (token: string) => request<AssignmentPage>(`/assignments/respond/${encodeURIComponent(token)}`),
  start: (token: string) => request<AssignmentPage>(`/assignments/respond/${encodeURIComponent(token)}/start`, json("POST")),
  submit: (token: string, answer: string, url: string, file: File | null) => {
    const form = new FormData();
    form.append("answer", answer);
    form.append("url", url);
    if (file) form.append("file", file);
    return request<AssignmentPage>(`/assignments/respond/${encodeURIComponent(token)}`, { method: "POST", body: form });
  },
};

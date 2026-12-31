import { request } from "./client";
import type { components } from "./schema";

export type InterviewNote = components["schemas"]["InterviewNote"];

export const interviewNotesApi = {
  get: (interviewId: string) => request<InterviewNote>(`/interviews/${interviewId}/notes`),
  save: (interviewId: string, content: string) => request<InterviewNote>(`/interviews/${interviewId}/notes`, {
    method: "PUT", body: JSON.stringify({ content }),
  }),
};

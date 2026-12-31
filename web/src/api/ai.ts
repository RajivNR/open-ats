import { request } from "./client";
import type { components } from "./schema";

export type RegisteredModel = components["schemas"]["RegisteredModel"];
export type ModelFields = components["schemas"]["ModelFields"];
export type ModelAction = components["schemas"]["ModelAction"]["action"];
export type QueueItem = components["schemas"]["QueueItem"];
export type RunDetail = components["schemas"]["RunDetail"];
export type NewReview = components["schemas"]["NewReview"];
export type ReviewResult = components["schemas"]["ReviewResult"];
export type QueueState = "pending" | "reviewed" | "all";

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const ai = {
  models: () => request<RegisteredModel[]>("/ai/models"),
  registerModel: (body: ModelFields) => request<RegisteredModel>("/ai/models", json("POST", body)),
  editModel: (id: string, body: ModelFields) => request<RegisteredModel>(`/ai/models/${id}`, json("PUT", body)),
  modelAction: (id: string, action: ModelAction) =>
    request<RegisteredModel>(`/ai/models/${id}/actions`, json("POST", { action })),
  queue: (state: QueueState) => request<QueueItem[]>(`/ai/reviews?state=${state}`),
  run: (id: string) => request<RunDetail>(`/ai/runs/${id}`),
  review: (id: string, body: NewReview) => request<ReviewResult>(`/ai/runs/${id}/reviews`, json("POST", body)),
};

export const purposeLabels: Record<ModelFields["purpose"], string> = {
  resume_parse: "Resume parsing", match_score: "Matching and ranking", summarization: "Summaries",
  question_generation: "Interview questions", translation: "Translation", transcription: "Transcription",
  drafting: "Drafting emails and job descriptions",
};

export const actionLabels: Record<NewReview["action"], string> = {
  accepted: "Accepted", overridden: "Overridden", ignored: "Set aside",
};

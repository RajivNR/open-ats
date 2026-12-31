import { request } from "./client";
import type { components } from "./schema";

export type PipelineTemplateRow = components["schemas"]["PipelineTemplateRow"];
export type PipelineFields = components["schemas"]["PipelineFields"];
export type StageDraft = components["schemas"]["StageDraft"];
export type StageKind = StageDraft["kind"];
export type JobStages = components["schemas"]["JobStages"];
export type JobStageRow = components["schemas"]["JobStageRow"];

/** The kinds a stage can be (migration 0083), in pipeline order. */
export const STAGE_KINDS: StageKind[] = ["applied", "review", "screen", "assessment", "interview", "offer", "hired"];

export const stageKindLabels: Record<StageKind, string> = {
  applied: "New applicants",
  review: "Review",
  screen: "Screen",
  assessment: "Assessment",
  interview: "Interview",
  offer: "Offer",
  hired: "Hired",
};

const json = (method: string, body: unknown) => ({ method, body: JSON.stringify(body) });

export const stagesApi = {
  pipelines: () => request<PipelineTemplateRow[]>("/settings/pipelines"),
  createPipeline: (fields: PipelineFields) => request<PipelineTemplateRow>("/settings/pipelines", json("POST", fields)),
  changePipeline: (id: string, fields: PipelineFields) =>
    request<PipelineTemplateRow>(`/settings/pipelines/${id}`, json("PUT", fields)),
  makeDefault: (id: string) => request<PipelineTemplateRow[]>(`/settings/pipelines/${id}/default`, { method: "POST" }),
  removePipeline: (id: string) => request<void>(`/settings/pipelines/${id}`, { method: "DELETE" }),
  forJob: (jobId: string) => request<JobStages>(`/jobs/${jobId}/stages`),
  saveForJob: (jobId: string, stages: StageDraft[]) => request<JobStages>(`/jobs/${jobId}/stages`, json("PUT", { stages })),
};

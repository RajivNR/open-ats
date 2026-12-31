/**
 * How a job is doing, closing one properly, and job templates (migration 0092).
 */

import type { JobDetail } from "./client";
import { request } from "./client";
import type { components } from "./schema";

export type Attention = components["schemas"]["Attention"];
export type JobHealth = components["schemas"]["JobHealth"];
export type HealthThresholds = components["schemas"]["HealthThresholds"];
export type CloseOutPlan = components["schemas"]["CloseOutPlan"];
export type StillOpen = components["schemas"]["StillOpen"];
export type CloseOut = components["schemas"]["CloseOut"];
export type CloseOutResult = components["schemas"]["CloseOutResult"];
export type CloseOutcome = CloseOut["outcome"];
export type TemplateSummary = components["schemas"]["TemplateSummary"];
export type TemplateDetail = components["schemas"]["TemplateDetail"];
export type TemplateEdit = components["schemas"]["TemplateEdit"];
export type JobFromTemplate = components["schemas"]["JobFromTemplate"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const jobHealthApi = {
  health: (jobId: string) => request<JobHealth>(`/jobs/${jobId}/health`),
  thresholds: () => request<HealthThresholds>("/settings/job-health"),
  saveThresholds: (body: HealthThresholds) => request<HealthThresholds>("/settings/job-health", json("PUT", body)),
  closeOutPlan: (jobId: string) => request<CloseOutPlan>(`/jobs/${jobId}/close-out`),
  closeOut: (jobId: string, body: CloseOut) => request<CloseOutResult>(`/jobs/${jobId}/close-out`, json("POST", body)),
};

export const jobTemplatesApi = {
  list: () => request<TemplateSummary[]>("/job-templates"),
  get: (templateId: string) => request<TemplateDetail>(`/job-templates/${templateId}`),
  saveJob: (jobId: string, body: { name: string; summary?: string | null }) =>
    request<TemplateDetail>(`/job-templates/from-job/${jobId}`, json("POST", body)),
  resaveJob: (jobId: string, templateId: string) =>
    request<TemplateDetail>(`/job-templates/from-job/${jobId}/${templateId}`, { method: "PUT" }),
  edit: (templateId: string, body: TemplateEdit) => request<TemplateDetail>(`/job-templates/${templateId}`, json("PUT", body)),
  remove: (templateId: string) => request<void>(`/job-templates/${templateId}`, { method: "DELETE" }),
  startJob: (templateId: string, body: JobFromTemplate) =>
    request<JobDetail>(`/job-templates/${templateId}/jobs`, json("POST", body)),
};

/** What each way of closing is called, as a button and in a sentence. */
export const OUTCOMES: { value: CloseOutcome; label: string; hint: string }[] = [
  { value: "filled", label: "Filled", hint: "Every opening has someone." },
  { value: "cancelled", label: "Cancelled", hint: "The role is no longer needed." },
  { value: "closed", label: "Closed", hint: "Stopped for another reason." },
  { value: "on_hold", label: "On hold", hint: "Paused, to pick up again later." },
];

/** "3 days", "1 day", "today". */
export function daysLabel(days: number): string {
  if (days === 0) return "today";
  return `${days} day${days === 1 ? "" : "s"}`;
}

/** Days from today to a date (yyyy-mm-dd), negative once it has passed. */
export function daysUntil(date: string, today = new Date()): number {
  const [year, month, day] = date.split("-").map(Number);
  const target = Date.UTC(year!, month! - 1, day!);
  const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((target - now) / 86_400_000);
}

/** The fill-by date as a short phrase: "fill by 3 Nov (in 5 days)" or "3 days past its fill-by date". */
export function fillByLabel(date: string, format: (iso: string) => string, today = new Date()): string {
  const left = daysUntil(date, today);
  if (left < 0) return `${daysLabel(-left)} past its fill-by date`;
  return `fill by ${format(date)}${left <= 14 ? ` (${left === 0 ? "today" : `in ${daysLabel(left)}`})` : ""}`;
}

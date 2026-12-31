/**
 * The candidate's side, continued (migration 0096): job alerts and the talent
 * community, counting how visitors move through the careers site, and the
 * words candidates see for each stage.
 */

import { request } from "./client";
import type { components } from "./schema";
import type { Arrival } from "./sources";

export type AlertOptions = components["schemas"]["AlertOptions"];
export type AlertSignUp = components["schemas"]["AlertSignUp"];
export type AlertView = components["schemas"]["AlertView"];
export type JobAlertSettings = components["schemas"]["JobAlertSettings"];
export type JobAlertPerson = components["schemas"]["JobAlertPerson"];
export type CareersAnalytics = components["schemas"]["CareersAnalytics"];
export type CandidateStatusSettings = components["schemas"]["CandidateStatusSettings"];
export type StageWording = components["schemas"]["StageWording"];
export type StageWordingRow = components["schemas"]["StageWordingRow"];
export type SiteStep = components["schemas"]["CareersStep"]["event"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const careersSiteApi = {
  // On the careers site: no session, and none of these send one.
  alertOptions: (slug: string) => request<AlertOptions>(`/careers/${slug}/alerts`),
  signUp: (slug: string, body: AlertSignUp) =>
    request<{ message: string }>(`/careers/${slug}/alerts`, json("POST", body)),
  confirm: (slug: string, token: string) =>
    request<{ confirmed: boolean; community: boolean }>(`/careers/${slug}/alerts/confirm`, json("POST", { token })),
  viewAlert: (slug: string, token: string) => request<AlertView>(`/careers/${slug}/alerts/manage`, json("POST", { token })),
  changeAlert: (slug: string, token: string, body: { department_id: string | null; place: string | null; keywords: string | null }) =>
    request<AlertView>(`/careers/${slug}/alerts/manage`, json("PUT", { token, ...body })),
  stopAlert: (slug: string, token: string) => request<void>(`/careers/${slug}/alerts/stop`, json("POST", { token })),
  step: (slug: string, event: SiteStep, jobId: string | null, arrival: Arrival | undefined) =>
    request<void>(`/careers/${slug}/events`, json("POST", { event, job_id: jobId, arrival: arrival ?? null })),

  // For the team.
  alertSettings: (q?: string) => request<JobAlertSettings>(`/settings/job-alerts${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  saveAlertSettings: (body: { enabled: boolean; community_pool_id: string | null }) =>
    request<JobAlertSettings>("/settings/job-alerts", json("PUT", body)),
  removeAlert: (id: string) => request<void>(`/settings/job-alerts/people/${id}`, { method: "DELETE" }),
  analytics: (days: number) => request<CareersAnalytics>(`/careers-site/analytics?days=${days}`),
  statusSettings: () => request<CandidateStatusSettings>("/settings/candidate-status"),
  saveStatusSettings: (body: { stages: StageWording[]; updates_enabled: boolean }) =>
    request<CandidateStatusSettings>("/settings/candidate-status", json("PUT", body)),
};

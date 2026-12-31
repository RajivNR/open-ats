/** Reports, continued (migration 0098): the hiring plan, team activity, the weekly summary. */

import { request } from "./client";
import type { components } from "./schema";

export type HiringPlan = components["schemas"]["HiringPlan"];
export type PlanJob = components["schemas"]["PlanJob"];
export type TeamActivity = components["schemas"]["TeamActivity"];
export type MemberActivity = components["schemas"]["MemberActivity"];
export type WeeklySummary = components["schemas"]["WeeklySummary"];

export const reportsApi = {
  hiringPlan: () => request<HiringPlan>("/reports/hiring-plan"),
  teamActivity: (days: number) => request<TeamActivity>(`/reports/team-activity?days=${days}`),
  weeklySummary: () => request<WeeklySummary>("/reports/weekly-summary"),
  setWeeklySummary: (subscribed: boolean) =>
    request<WeeklySummary>("/reports/weekly-summary", { method: "PUT", body: JSON.stringify({ subscribed }) }),
};

export const OUTLOOK_LABELS: Record<PlanJob["outlook"], string> = {
  filled: "Filled",
  late: "Past its target",
  at_risk: "At risk",
  on_track: "On track",
  no_pipeline: "Nobody in the running",
  unknown: "Too early to tell",
};

export const STEP_LABELS: Record<string, string> = {
  opened: "From opening the job",
  lead: "From lead",
  applied: "From applying",
  review: "From review",
  screen: "From screening",
  assessment: "From assessment",
  interview: "From interviews",
  offer: "From an offer",
};

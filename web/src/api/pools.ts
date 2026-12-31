import { request } from "./client";
import type { components } from "./schema";

export type InterviewerPoolSummary = components["schemas"]["InterviewerPoolSummary"];
export type InterviewerPoolDetail = components["schemas"]["InterviewerPoolDetail"];
export type InterviewerPoolMember = components["schemas"]["InterviewerPoolMember"];
export type InterviewerSuggestions = components["schemas"]["InterviewerSuggestions"];
export type InterviewerSuggestion = components["schemas"]["InterviewerSuggestion"];
export type InterviewerStage = InterviewerPoolMember["stage"];
export type InterviewLimit = components["schemas"]["InterviewLimit"];

/** What each training stage is called on screen. */
export const STAGE_LABEL: Record<InterviewerStage, string> = {
  shadow: "Shadowing",
  reverse_shadow: "Reverse shadowing",
  qualified: "Qualified",
};

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const poolsApi = {
  list: () => request<InterviewerPoolSummary[]>("/interviewer-pools"),
  get: (poolId: string) => request<InterviewerPoolDetail>(`/interviewer-pools/${poolId}`),
  create: (body: { name: string; description?: string | null; shadows_required: number; reverse_shadows_required: number }) =>
    request<InterviewerPoolDetail>("/interviewer-pools", json("POST", body)),
  change: (poolId: string, body: Partial<{ name: string; description: string | null; shadows_required: number;
    reverse_shadows_required: number; is_active: boolean }>) =>
    request<InterviewerPoolDetail>(`/interviewer-pools/${poolId}`, json("PATCH", body)),
  remove: (poolId: string) => request<void>(`/interviewer-pools/${poolId}`, { method: "DELETE" }),
  addMember: (poolId: string, userId: string, stage: InterviewerStage) =>
    request<InterviewerPoolDetail>(`/interviewer-pools/${poolId}/members`, json("POST", { user_id: userId, stage })),
  removeMember: (poolId: string, userId: string) =>
    request<InterviewerPoolDetail>(`/interviewer-pools/${poolId}/members/${userId}`, { method: "DELETE" }),
  advance: (poolId: string, userId: string, note: string | null) =>
    request<InterviewerPoolDetail>(`/interviewer-pools/${poolId}/members/${userId}/advance`, json("POST", { note })),
  suggestions: (poolId: string, startsAt?: string | null) =>
    request<InterviewerSuggestions>(`/interviewer-pools/${poolId}/suggestions${startsAt ? `?starts_at=${encodeURIComponent(startsAt)}` : ""}`),
  myLimit: () => request<InterviewLimit>("/account/interview-limit"),
  setMyLimit: (weeklyLimit: number | null) =>
    request<InterviewLimit>("/account/interview-limit", json("PUT", { weekly_limit: weeklyLimit })),
  setLimit: (userId: string, weeklyLimit: number | null) =>
    request<InterviewLimit>(`/interviewer-limits/${userId}`, json("PUT", { weekly_limit: weeklyLimit })),
};

/** "Shadowed 1 of 2", "Led 2 of 2" or "Qualified", for a member of a pool that asks this much. */
export function progressLabel(
  member: Pick<InterviewerPoolMember, "stage" | "shadows" | "reverse_shadows">,
  pool: { shadows_required: number; reverse_shadows_required: number },
): string {
  if (member.stage === "shadow") return `Shadowed ${Math.min(member.shadows, pool.shadows_required)} of ${pool.shadows_required}`;
  if (member.stage === "reverse_shadow") return `Led ${Math.min(member.reverse_shadows, pool.reverse_shadows_required)} of ${pool.reverse_shadows_required}`;
  return "Qualified";
}

/** "2 of 5 this week", or "2 this week" without a limit. */
export function loadLabel(person: Pick<InterviewerSuggestion, "interviews_that_week" | "weekly_limit">): string {
  return person.weekly_limit
    ? `${person.interviews_that_week} of ${person.weekly_limit} this week`
    : `${person.interviews_that_week} this week`;
}

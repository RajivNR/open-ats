/**
 * Candidates, continued (migration 0093): one person's activity, possible
 * duplicates, saved searches, acting on many people, and people already known
 * who may fit a job.
 */

import { ApiError, request } from "./client";
import type { components } from "./schema";

export type ActivityEvent = components["schemas"]["ActivityEvent"];
export type ActivityKind = ActivityEvent["kind"];
export type Activity = components["schemas"]["Activity"];
export type DuplicatePair = components["schemas"]["DuplicatePair"];
export type DuplicateSide = components["schemas"]["DuplicateSide"];
export type SavedSearch = components["schemas"]["SavedSearch"];
export type SavedFilters = components["schemas"]["SavedFilters"];
export type BulkResult = components["schemas"]["CandidateBulkResult"];
export type Rediscovery = components["schemas"]["Rediscovery"];
export type Rediscovered = components["schemas"]["Rediscovered"];
export type PoolChoice = { id: string; name: string; members: number };
export type PoolAdded = components["schemas"]["PoolAdded"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const candidatesApi = {
  activity: (candidateId: string, options: { kinds?: ActivityKind[]; before?: string | null; limit?: number } = {}) => {
    const query = new URLSearchParams();
    for (const kind of options.kinds ?? []) query.append("kind", kind);
    if (options.before) query.set("before", options.before);
    if (options.limit) query.set("limit", String(options.limit));
    const text = query.toString();
    return request<Activity>(`/candidates/${candidateId}/activity${text ? `?${text}` : ""}`);
  },
  duplicates: () => request<DuplicatePair[]>("/candidates/duplicates"),
  duplicatesOf: (candidateId: string) => request<DuplicatePair[]>(`/candidates/${candidateId}/duplicates`),
  notTheSame: (firstId: string, secondId: string) =>
    request<void>("/candidates/duplicates/not-the-same", json("POST", { first_id: firstId, second_id: secondId })),
  savedSearches: () => request<SavedSearch[]>("/saved-searches"),
  saveSearch: (body: { name: string; filters: SavedFilters; alert: boolean }) =>
    request<SavedSearch>("/saved-searches", json("POST", body)),
  changeSearch: (savedId: string, body: { name?: string; filters?: SavedFilters; alert?: boolean }) =>
    request<SavedSearch>(`/saved-searches/${savedId}`, json("PATCH", body)),
  openSearch: (savedId: string) =>
    request<{ filters: SavedFilters; new_since: string }>(`/saved-searches/${savedId}/open`, { method: "POST" }),
  deleteSearch: (savedId: string) => request<void>(`/saved-searches/${savedId}`, { method: "DELETE" }),
  bulk: (body: { action: "job" | "outreach"; candidate_ids: string[]; job_id?: string | null; sequence_id?: string | null }) =>
    request<BulkResult>("/candidates/bulk", json("POST", body)),
  pools: () => request<PoolChoice[]>("/talent-pools"),
  addToPool: (poolId: string, candidateIds: string[]) =>
    request<PoolAdded>(`/talent-pools/${poolId}/members`, json("POST", { candidate_ids: candidateIds, note: null })),
  rediscover: (jobId: string) => request<Rediscovery>(`/jobs/${jobId}/rediscover`),
};

/** The CSV of these people, saved by the browser. Not through `request`: the answer is a file. */
export async function exportCandidates(candidateIds: string[]): Promise<void> {
  const response = await fetch("/api/candidates/export", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ candidate_ids: candidateIds }),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    throw new ApiError(response.status, typeof body?.detail === "string" ? body.detail : "Could not export them.");
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `candidates-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** What each kind of activity is called in the filter. */
export const ACTIVITY_KINDS: { kind: ActivityKind; label: string }[] = [
  { kind: "application", label: "Applications" },
  { kind: "email", label: "Emails" },
  { kind: "note", label: "Notes" },
  { kind: "interview", label: "Interviews" },
  { kind: "feedback", label: "Feedback" },
  { kind: "offer", label: "Offers" },
  { kind: "document", label: "Documents" },
  { kind: "consent", label: "Consent" },
  { kind: "tag", label: "Tags" },
  { kind: "pool", label: "Talent pools" },
  { kind: "referral", label: "Referrals" },
  { kind: "outreach", label: "Outreach" },
  { kind: "merge", label: "Merges" },
];

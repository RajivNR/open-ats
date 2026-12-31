/**
 * Offers, continued (migration 0095): approval chains, an offer's history and
 * the candidate's asks, how offers end, and getting a new hire ready.
 */

import type { Offer } from "./workflows";
import { ApiError, request } from "./client";
import type { components } from "./schema";

export type ApprovalStep = components["schemas"]["ApprovalStep"];
export type OfferEvent = components["schemas"]["OfferEventRow"];
export type ApprovalRule = components["schemas"]["OfferApprovalRule"];
export type ApprovalRuleRow = components["schemas"]["OfferApprovalRuleRow"];
export type ChecklistItem = components["schemas"]["ChecklistItem"];
export type ChecklistItemRow = components["schemas"]["ChecklistItemRow"];
export type OfferInsights = components["schemas"]["OfferInsights"];
export type Starter = components["schemas"]["Starter"];
export type StarterTask = components["schemas"]["StarterTask"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const offersApi = {
  history: (applicationId: string, offerId: string) =>
    request<OfferEvent[]>(`/applications/${applicationId}/offers/${offerId}/history`),
  ask: (applicationId: string, offerId: string, body: { ask: string; base_salary?: string | null; start_date?: string | null; revise: boolean }) =>
    request<Offer>(`/applications/${applicationId}/offers/${offerId}/asks`, json("POST", body)),
  decide: (offerId: string, approve: boolean, note: string | null) =>
    request<{ outcome: string }>(`/approvals/offers/${offerId}/decide`, json("POST", { approve, note })),
  rules: () => request<ApprovalRuleRow[]>("/settings/offer-approvals"),
  saveRules: (rules: ApprovalRule[]) => request<ApprovalRuleRow[]>("/settings/offer-approvals", json("PUT", { rules })),
  checklist: () => request<ChecklistItemRow[]>("/settings/onboarding-checklist"),
  saveChecklist: (items: ChecklistItem[]) => request<ChecklistItemRow[]>("/settings/onboarding-checklist", json("PUT", { items })),
  insights: (days: number) => request<OfferInsights>(`/offers/insights?days=${days}`),
  starters: (includePast = false) => request<Starter[]>(`/onboarding${includePast ? "?include_past=true" : ""}`),
  starterFor: (applicationId: string) => request<Starter | null>(`/applications/${applicationId}/onboarding`),
  changeStarter: (id: string, body: { start_date?: string | null; first_day_notes?: string | null; welcome_note?: string | null; status?: "preparing" | "started" | "cancelled" }) =>
    request<Starter>(`/onboarding/${id}`, json("PATCH", body)),
  changeTask: (id: string, taskId: string, body: { done?: boolean; assignee_id?: string | null; due_date?: string | null; title?: string }) =>
    request<Starter>(`/onboarding/${id}/tasks/${taskId}`, json("PATCH", body)),
  addTask: (id: string, body: { title: string; for_candidate: boolean; assignee_id?: string | null; due_date?: string | null }) =>
    request<Starter>(`/onboarding/${id}/tasks`, json("POST", body)),
  removeTask: (id: string, taskId: string) => request<Starter>(`/onboarding/${id}/tasks/${taskId}`, { method: "DELETE" }),
};

/** The starters spreadsheet, saved by the browser. */
export async function exportStarters(): Promise<void> {
  const response = await fetch("/api/onboarding/export.csv", { credentials: "include" });
  if (!response.ok) throw new ApiError(response.status, "Could not export the list.");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `new-starters-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** What each kind of history entry is called. */
export const EVENT_LABELS: Record<string, string> = {
  drafted: "Drafted", revised: "Terms revised", submitted: "Submitted for approval", step_approved: "Approved a step",
  approved: "Approved", sent_back: "Sent back", returned_to_draft: "Returned to draft", extended: "Extended to the candidate",
  candidate_asked: "The candidate asked", accepted: "Accepted", declined: "Declined", rescinded: "Rescinded",
};

export const FIELD_LABELS: Record<string, string> = {
  base_salary: "Base pay", currency: "Currency", pay_interval: "Per", bonus: "Bonus", equity: "Equity",
  start_date: "Start date", expires_at: "Expires",
};

/** A changed value as a person would read it. */
export function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "none";
  const text = String(value);
  if (/^\d+(\.\d+)?$/.test(text)) return Number(text).toLocaleString();
  if (/^\d{4}-\d{2}-\d{2}/.test(text)) return new Date(text.length === 10 ? `${text}T00:00:00` : text).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  return text;
}

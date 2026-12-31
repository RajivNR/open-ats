import { request } from "./client";
import type { components } from "./schema";

export type Offer = components["schemas"]["OfferRow"];
export type OfferTerms = components["schemas"]["OfferTerms"];
export type OfferAction = components["schemas"]["OfferAction"];
export type ReportData = components["schemas"]["ReportData"];
export type Analytics = components["schemas"]["Analytics"];
export type ImportResult = components["schemas"]["ImportResult"];
export type BulkAction = components["schemas"]["BulkAction"];
export type LifecycleAction = components["schemas"]["LifecycleAction"];

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body) });
}

export const workflows = {
  offers: (id: string) => request<Offer[]>(`/applications/${id}/offers`),
  createOffer: (id: string, terms: OfferTerms) => post<Offer>(`/applications/${id}/offers`, terms),
  offerAction: (id: string, offerId: string, action: OfferAction) =>
    post<Offer>(`/applications/${id}/offers/${offerId}/actions`, action),
  report: (name: string, offset = 0, job = "") => request<ReportData>(
    `/reports/${name}?offset=${offset}${job ? `&job_id=${encodeURIComponent(job)}` : ""}`),
  analytics: (days: number, job = "") => request<Analytics>(
    `/analytics?days=${days}${job ? `&job_id=${encodeURIComponent(job)}` : ""}`),
  import: (file: File, dryRun: boolean) => {
    const form = new FormData(); form.append("file", file);
    return request<ImportResult>(`/candidates/import?dry_run=${dryRun}`, { method: "POST", body: form });
  },
  bulk: (id: string, body: BulkAction) => post(`/jobs/${id}/bulk-actions`, body),
  lifecycle: (id: string, body: LifecycleAction) => post(`/applications/${id}/actions`, body),
};

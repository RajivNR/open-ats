import { request } from "./client";
import type { components } from "./schema";

export type TagChipData = components["schemas"]["TagChip"];
export type TagRow = components["schemas"]["TagRow"];
export type Tagged = components["schemas"]["Tagged"];

/** The colours a tag can take (migration 0075), in the order they are offered. */
export const TAG_COLOURS = ["grey", "blue", "green", "amber", "red", "purple", "teal", "pink"] as const;
export type TagColour = (typeof TAG_COLOURS)[number];

export const tagsApi = {
  list: () => request<TagRow[]>("/tags"),
  create: (name: string, colour: TagColour) =>
    request<TagRow>("/tags", { method: "POST", body: JSON.stringify({ name, colour }) }),
  change: (tagId: string, change: { name?: string; colour?: TagColour }) =>
    request<TagRow>(`/tags/${tagId}`, { method: "PATCH", body: JSON.stringify(change) }),
  remove: (tagId: string) => request<void>(`/tags/${tagId}`, { method: "DELETE" }),
  tagMany: (tagId: string, candidateIds: string[]) =>
    request<Tagged>(`/tags/${tagId}/candidates`, { method: "POST", body: JSON.stringify({ candidate_ids: candidateIds }) }),
  forCandidate: (candidateId: string) => request<TagChipData[]>(`/candidates/${candidateId}/tags`),
  add: (candidateId: string, name: string) =>
    request<TagChipData[]>(`/candidates/${candidateId}/tags`, { method: "POST", body: JSON.stringify({ name }) }),
  take: (candidateId: string, tagId: string) =>
    request<TagChipData[]>(`/candidates/${candidateId}/tags/${tagId}`, { method: "DELETE" }),
};

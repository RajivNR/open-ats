import { request } from "./client";
import type { components } from "./schema";

export type JobBoards = components["schemas"]["JobBoards"];
export type BoardFeed = components["schemas"]["BoardFeed"];
export type FeedChange = components["schemas"]["FeedChange"];
export type TrackingLinks = components["schemas"]["TrackingLinks"];
export type TrackingLink = components["schemas"]["TrackingLink"];
export type NewTrackingLink = components["schemas"]["NewTrackingLink"];
export type TrackingLinkChange = components["schemas"]["TrackingLinkChange"];
export type Arrival = components["schemas"]["Arrival"];

/** Job board feeds and tracking links (migration 0082). */
export const sourcesApi = {
  jobBoards: () => request<JobBoards>("/integrations/job-boards"),
  changeFeed: (board: BoardFeed["board"], change: FeedChange) =>
    request<JobBoards>(`/integrations/job-boards/${board}`, { method: "PUT", body: JSON.stringify(change) }),
  /** A job's links, or the careers site's when no job is given. */
  links: (jobId: string | null, retired = false) => {
    const query = new URLSearchParams();
    if (jobId) query.set("job_id", jobId);
    if (retired) query.set("retired", "true");
    const text = query.toString();
    return request<TrackingLinks>(`/tracking-links${text ? `?${text}` : ""}`);
  },
  makeLink: (link: NewTrackingLink) =>
    request<TrackingLinks>("/tracking-links", { method: "POST", body: JSON.stringify(link) }),
  changeLink: (linkId: string, change: TrackingLinkChange) =>
    request<TrackingLinks>(`/tracking-links/${linkId}`, { method: "PATCH", body: JSON.stringify(change) }),
  /** Someone arrived on the careers site through a tracking link. */
  visit: (slug: string, link: string) =>
    request<void>(`/careers/${slug}/visits`, { method: "POST", body: JSON.stringify({ link }) }),
};

/**
 * Interviews, continued (migration 0094): debriefs, adjustments, interviewers'
 * load, interview days, and how members are introduced to candidates.
 */

import type { InterviewRow } from "./client";
import { request } from "./client";
import type { components } from "./schema";

export type Debrief = components["schemas"]["Debrief"];
export type DebriefVote = components["schemas"]["VoteRow"]["vote"];
export type DebriefCriterion = components["schemas"]["Criterion"];
export type Load = components["schemas"]["Load"];
export type LoadRow = components["schemas"]["LoadRow"];
export type LoadCheck = components["schemas"]["LoadCheck"];
export type DayOptions = components["schemas"]["DayOptions"];
export type DayOption = components["schemas"]["DayOption"];
export type NewDay = components["schemas"]["NewDay"];
export type AdjustmentRow = components["schemas"]["AdjustmentRow"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export type MeetingOptions = components["schemas"]["MeetingOptions"];

export const interviewsApi = {
  meetingOptions: () => request<MeetingOptions>("/interviews/meeting-options"),
  debrief: (applicationId: string) => request<Debrief>(`/applications/${applicationId}/debrief`),
  vote: (applicationId: string, vote: DebriefVote, note: string | null) =>
    request<Debrief>(`/applications/${applicationId}/debrief/vote`, json("PUT", { vote, note })),
  decide: (applicationId: string, body: { outcome: "advance" | "reject" | "hold"; to_stage_id?: string | null; reason_code_id?: string | null; note?: string | null }) =>
    request<Debrief>(`/applications/${applicationId}/debrief/decision`, json("POST", body)),
  acknowledge: (applicationId: string, interviewId: string, adjustmentId: string, responseNote: string | null) =>
    request<InterviewRow[]>(`/applications/${applicationId}/interviews/${interviewId}/adjustments/${adjustmentId}/acknowledge`,
      json("POST", { response_note: responseNote })),
  load: (weekStart?: string) => request<Load>(`/interviewer-load${weekStart ? `?week_start=${weekStart}` : ""}`),
  checkLoad: (userIds: string[], at: string, more: { until?: string; ignoreInterview?: string } = {}) => {
    const query = new URLSearchParams({ at });
    if (more.until) query.set("until", more.until);
    if (more.ignoreInterview) query.set("ignore_interview", more.ignoreInterview);
    for (const id of userIds) query.append("user_ids", id);
    return request<LoadCheck[]>(`/interviewer-load/check?${query.toString()}`);
  },
  profile: () => request<{ job_title: string | null }>("/account/profile"),
  saveProfile: (jobTitle: string | null) =>
    request<{ job_title: string | null }>("/account/profile", json("PUT", { job_title: jobTitle })),
  suggestDay: (applicationId: string, body: components["schemas"]["DaySearch"]) =>
    request<DayOptions>(`/applications/${applicationId}/interview-days/suggest`, json("POST", body)),
  scheduleDay: (applicationId: string, body: NewDay) =>
    request<InterviewRow[]>(`/applications/${applicationId}/interview-days`, json("POST", body)),
};

/** What each adjustment a candidate can ask for is called. */
export const ADJUSTMENTS: { kind: string; label: string }[] = [
  { kind: "step_free_access", label: "Step-free access" },
  { kind: "extra_time", label: "Extra time" },
  { kind: "captions", label: "Captions or a transcript" },
  { kind: "sign_language", label: "A sign language interpreter" },
  { kind: "quiet_room", label: "A quiet room" },
  { kind: "breaks", label: "Breaks" },
  { kind: "screen_reader", label: "Materials that work with a screen reader" },
  { kind: "other", label: "Something else" },
];

export const adjustmentLabel = (kind: string) => ADJUSTMENTS.find((item) => item.kind === kind)?.label ?? kind;

export const VOTES: { vote: DebriefVote; label: string }[] = [
  { vote: "strong_yes", label: "Strong yes" },
  { vote: "yes", label: "Yes" },
  { vote: "no", label: "No" },
  { vote: "strong_no", label: "Strong no" },
];

import { request } from "./client";
import type { components } from "./schema";

export type ReferableJob = components["schemas"]["ReferableJob"];
export type NewReferral = components["schemas"]["NewReferral"];
export type SubmittedReferral = components["schemas"]["SubmittedReferral"];
export type MyReferral = components["schemas"]["MyReferral"];
export type ReceivedReferral = components["schemas"]["ReceivedReferral"];
export type AttachedResume = components["schemas"]["AttachedResume"];
export type ReferralRow = components["schemas"]["ReferralRow"];

export const referrals = {
  jobs: () => request<ReferableJob[]>("/referrals/jobs"),
  submit: (body: NewReferral) => request<SubmittedReferral>("/referrals", { method: "POST", body: JSON.stringify(body) }),
  attachResume: (referralId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<AttachedResume>(`/referrals/${referralId}/resume`, { method: "POST", body: form });
  },
  mine: () => request<MyReferral[]>("/referrals/mine"),
  received: () => request<ReceivedReferral[]>("/referrals"),
};

/** What a referrer is told. Deliberately no stage, reason or feedback. */
export const progressLabels: Record<MyReferral["progress"], string> = {
  submitted: "Submitted",
  in_process: "In process",
  hired: "Hired",
  not_progressing: "Not progressing",
};

/** Mapped onto the status badge colours the rest of the workspace uses. */
export const progressBadge: Record<MyReferral["progress"], string> = {
  submitted: "queued",
  in_process: "scheduled",
  hired: "hired",
  not_progressing: "cancelled",
};

export const relationshipOptions = [
  "Worked together",
  "Managed them",
  "They managed me",
  "Studied together",
  "Friend or family",
  "Know them professionally",
];

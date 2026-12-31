import type { ApplicationRow, InterviewPatch } from "../api/client";

/* Small pieces the interview screens share: Interviews.tsx, the scheduling form and the scorecards. */

export const KINDS = [
  "phone_screen", "technical", "take_home", "onsite", "panel",
  "culture", "reference_check", "final",
] as const;

export const RECOMMENDATIONS = ["strong_no", "no", "mixed", "yes", "strong_yes"] as const;

export type InterviewStatus = InterviewPatch["status"];

export function formatKind(kind: string): string {
  const words = kind.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export type ApplicationWithStage = ApplicationRow & { current_stage_id?: string | null };

/** "Sat 22 Aug 2026, 4:00 PM – 5:00 PM": the day and the hours, never the seconds. */
export function interviewTime(start: string, end: string | null): string {
  const from = new Date(start);
  const date = from.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  const time = (value: Date) => value.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return end ? `${date}, ${time(from)} – ${time(new Date(end))}` : `${date}, ${time(from)}`;
}

/** datetime-local wants local wall-clock time with no zone. */
export function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}


/** The name a person knows each kind of made meeting by. */
export const MEETING_NAME: Record<string, string> = {
  google_meet: "Google Meet", teams: "Teams", zoom: "Zoom", jitsi: "Jitsi",
};

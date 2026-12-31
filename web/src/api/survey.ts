import { request } from "./client";
import type { components } from "./schema";

export type SurveySetting = components["schemas"]["SurveySetting"];
export type SurveyReport = components["schemas"]["SurveyReport"];
export type SurveyGroup = components["schemas"]["SurveyGroup"];
export type SurveyPage = components["schemas"]["SurveyPage"];
export type SurveyAnswers = components["schemas"]["SurveyAnswers"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const surveyApi = {
  setting: () => request<SurveySetting>("/settings/experience-survey"),
  save: (setting: Omit<SurveySetting, "enabled_at">) => request<SurveySetting>("/settings/experience-survey", json("PUT", setting)),
  report: (since: string, jobId?: string) => {
    const query = new URLSearchParams({ since });
    if (jobId) query.set("job_id", jobId);
    return request<SurveyReport>(`/experience-survey/report?${query.toString()}`);
  },
  // The candidate's page, reached from their emailed link.
  page: (token: string) => request<SurveyPage>(`/surveys/${encodeURIComponent(token)}`),
  answer: (token: string, answers: SurveyAnswers) => request<SurveyPage>(`/surveys/${encodeURIComponent(token)}`, json("POST", answers)),
};

/** The three statements candidates rate, in the order they are asked. */
export const STATEMENTS = [
  { key: "kept_informed", text: "I was kept informed about where my application stood." },
  { key: "treated_well", text: "The people I dealt with were prepared and treated me with respect." },
  { key: "reasonable_time", text: "The process took a reasonable amount of time." },
] as const;

export const GROUP_LABEL: Record<string, string> = {
  all: "Everyone",
  rejected: "Not taken forward",
  hired: "Hired",
  interviewed: "Reached an interview",
  not_interviewed: "Not interviewed",
};

/** Net promoter score as people write it: "+12", "-5", "0". */
export function npsLabel(nps: number | null | undefined): string {
  if (nps === null || nps === undefined) return "—";
  return nps > 0 ? `+${nps}` : String(nps);
}

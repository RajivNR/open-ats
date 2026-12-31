import { request } from "./client";
import type { components } from "./schema";

export type InterviewList = components["schemas"]["InterviewList"];
export type InterviewListItem = components["schemas"]["InterviewListItem"];
export type InterviewView = InterviewList["view"];

export const interviewListApi = {
  list: (params: { view: InterviewView; who: "mine" | "everyone"; job?: string; offset?: number; limit?: number }) => {
    const query = new URLSearchParams({ view: params.view, who: params.who });
    if (params.job) query.set("job_id", params.job);
    if (params.offset) query.set("offset", String(params.offset));
    if (params.limit) query.set("limit", String(params.limit));
    return request<InterviewList>(`/interviews?${query.toString()}`);
  },
};

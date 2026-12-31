import { request } from "./client";
import type { components } from "./schema";

export type SourceableJob = components["schemas"]["SourceableJob"];
export type SourcedPerson = components["schemas"]["SourcedPerson"];
export type SourcingResult = components["schemas"]["SourcingResult"];

/** A sourcer is a role on a job's hiring team, not an account role (0144, 0145). */
export const sourcing = {
  jobs: () => request<SourceableJob[]>("/sourcing/jobs"),
  submit: (body: SourcedPerson) => request<SourcingResult>("/sourcing", { method: "POST", body: JSON.stringify(body) }),
};

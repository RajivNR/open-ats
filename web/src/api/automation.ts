import { request } from "./client";
import type { components } from "./schema";
import { stageKindLabels } from "./stages";

export type AutomationRule = components["schemas"]["Rule"];
export type RuleFields = components["schemas"]["RuleFields"];
export type RunRow = components["schemas"]["RunRow"];
export type FollowUp = components["schemas"]["Task"];
export type Condition = components["schemas"]["Condition"];
export type TestResult = components["schemas"]["TestResult"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const automation = {
  rules: () => request<AutomationRule[]>("/automation/rules"),
  create: (body: RuleFields) => request<AutomationRule>("/automation/rules", json("POST", body)),
  edit: (id: string, body: RuleFields) => request<AutomationRule>(`/automation/rules/${id}`, json("PUT", body)),
  setActive: (id: string, active: boolean) =>
    request<AutomationRule>(`/automation/rules/${id}/actions`, json("POST", { action: active ? "activate" : "deactivate" })),
  runs: (id: string) => request<RunRow[]>(`/automation/rules/${id}/runs`),
  allRuns: (status?: RunRow["status"]) => request<RunRow[]>(`/automation/runs${status ? `?status=${status}` : ""}`),
  /** Runs the rule on one application and undoes it: nothing is sent, made or recorded. */
  test: (id: string, body: { candidate_id?: string; application_id?: string }) =>
    request<TestResult>(`/automation/rules/${id}/test`, json("POST", body)),
  runNow: () => request<{ done: number; skipped: number; cancelled: number }>("/automation/run", { method: "POST" }),
  followUps: (state: "open" | "done" = "open") => request<FollowUp[]>(`/tasks?state=${state}`),
  complete: (id: string) => request<FollowUp>(`/tasks/${id}/complete`, { method: "POST" }),
};

export const triggerLabels: Record<RuleFields["trigger"], string> = {
  application_received: "An application arrives",
  stage_entered: "A candidate enters a stage",
  stage_idle: "A candidate has waited in a stage",
  application_rejected: "An application is rejected",
  feedback_overdue: "Interview feedback is overdue",
  requirement_missed: "An answer misses a requirement",
};

export const assigneeLabels: Record<NonNullable<RuleFields["assignee"]>, string> = {
  job_owner: "The person who created the job",
  hiring_manager: "The job's hiring manager",
  job_recruiter: "The job's recruiter (or its creator)",
  interviewer: "The interviewer who owes feedback",
};

export const conditionFieldLabels: Record<Condition["field"], string> = {
  tag: "Tag",
  source: "Source",
  department: "Department",
  location: "Location",
  prospect: "Sourced prospect",
  candidate_field: "Candidate custom field",
  job_field: "Job custom field",
};

export const branchLabels: Record<NonNullable<RunRow["branch"]>, string> = {
  main: "Main step",
  otherwise: "Otherwise step",
  none: "Conditions not met",
};

/** "tag is Referral", "the candidate is not a sourced prospect". */
export function describeCondition(condition: Condition): string {
  const not = condition.op === "is_not";
  if (condition.field === "prospect") {
    const yes = condition.value === "true" ? !not : not;
    return `the candidate ${yes ? "is" : "is not"} a sourced prospect`;
  }
  const name = condition.field === "candidate_field" ? `candidate field “${condition.key}”`
    : condition.field === "job_field" ? `job field “${condition.key}”`
    : conditionFieldLabels[condition.field].toLowerCase();
  return `${name} ${not ? "is not" : "is"} “${condition.value}”`;
}

function describeStep(action: RuleFields["action"], templateName: string | null | undefined, assignee: RuleFields["assignee"], title: string | null | undefined): string {
  return action === "email_candidate"
    ? `email the candidate “${templateName ?? "a template"}”`
    : `ask ${(assignee ? assigneeLabels[assignee] : "someone").replace(/^The/, "the")} to “${title}”`;
}

export const stageKinds: NonNullable<RuleFields["stage_kind"]>[] = ["applied", "review", "screen", "assessment", "interview", "offer"];

/** One sentence a person can check a rule against. */
/** A stage kind in words; rules can name kinds a pipeline stage cannot have. */
export function stageKindName(kind: string): string {
  return (stageKindLabels as Record<string, string>)[kind] ?? kind;
}

export function describeRule(rule: AutomationRule): string {
  const stage = rule.stage_kind ? ` ${stageKindName(rule.stage_kind)}` : "";
  const when = {
    application_received: "When an application arrives",
    stage_entered: `When a candidate enters${stage ? ` the${stage} stage` : " any stage"}`,
    stage_idle: `When a candidate has waited ${rule.idle_days} day${rule.idle_days === 1 ? "" : "s"} in${stage ? ` the${stage} stage` : " a stage"}`,
    application_rejected: "When an application is rejected",
    feedback_overdue: `When feedback is ${rule.overdue_hours} hour${rule.overdue_hours === 1 ? "" : "s"} overdue`,
    requirement_missed: "When an application answers a question in a way that misses its requirement",
  }[rule.trigger];
  const scope = rule.job_title ? ` for ${rule.job_title}` : "";
  const delay = rule.delay_minutes ? ` after ${formatDelay(rule.delay_minutes)}` : "";
  const what = describeStep(rule.action, rule.template_name, rule.assignee, rule.task_title);
  const conditions = rule.conditions ?? [];
  if (!conditions.length) return `${when}${scope}, ${what}${delay}.`;
  const only = ` and ${conditions.map(describeCondition).join(" and ")}`;
  const otherwise = rule.else_action
    ? ` Otherwise, ${describeStep(rule.else_action, rule.else_template_name, rule.else_assignee, rule.else_task_title)}.`
    : " Otherwise, do nothing.";
  return `${when}${scope}${only}, ${what}${delay}.${otherwise}`;
}

export function formatDelay(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440} day${minutes === 1440 ? "" : "s"}`;
  if (minutes % 60 === 0) return `${minutes / 60} hour${minutes === 60 ? "" : "s"}`;
  return `${minutes} minute${minutes === 1 ? "" : "s"}`;
}

import type { CareersJob } from "./api/client";
import { formatPay } from "./pay";
import { formatPlace } from "./places";

/*
 * A job's key facts as a candidate reads them, shared by the careers site and
 * the recruiter's preview of a posting. Its own module so the recruiter app
 * does not load the careers pages to get them.
 */

/** What a candidate scans for before opening a role, pay included. */
export type FactSource = Pick<CareersJob, "department" | "employment_type" | "is_remote" | "salary_min" | "salary_max" | "salary_currency" | "salary_interval">
  & { locations: Parameters<typeof formatPlace>[0][] };

/** How a candidate would write the kind of contract, not how the schema does. */
const EMPLOYMENT_LABELS: Record<string, string> = {
  full_time: "Full-time",
  part_time: "Part-time",
  contract: "Contract",
  temporary: "Temporary",
  internship: "Internship",
  apprenticeship: "Apprenticeship",
};

export function employmentLabel(type: string): string {
  const words = type.replace(/_/g, " ");
  return EMPLOYMENT_LABELS[type] ?? words.charAt(0).toUpperCase() + words.slice(1);
}

export function jobFacts(job: FactSource): string[] {
  return [
    job.department,
    employmentLabel(job.employment_type),
    job.is_remote ? "Remote" : null,
    ...job.locations.map(formatPlace),
    formatPay(job),
  ].filter((fact): fact is string => !!fact);
}

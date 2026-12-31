import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, errorMessage, type JobSummary } from "../api/client";
import { workflows, type ReportData } from "../api/workflows";
import { useAuth } from "../auth";
import { AnalyticsDashboard, PERIODS } from "../components/AnalyticsDashboard";
import { ExperienceReport } from "../components/ExperienceSurvey";
import { OffersReport } from "../components/OffersReport";
import { CareersReport } from "../components/CareersReport";
import { HiringPlanReport, TeamActivityReport, WeeklySummaryCard } from "../components/HiringReports";
import { EmptyState, ErrorState, LoadingState, PageHeading } from "../components/ui";

type ReportKey = "waiting" | "pipeline" | "stage-duration" | "time-to-hire" | "rejections" | "sources" | "interviewer-calibration" | "ai-decisions" | "data-requests" | "retention";
const ADMIN_ONLY = "Admin only";
const reports: { value: ReportKey; label: string; description: string; scope: string }[] = [
  { value: "waiting", label: "Candidates waiting", description: "Active applications waiting in their current stage longer than the overview threshold, longest first.", scope: "All accessible requisitions" },
  { value: "pipeline", label: "Current pipeline", description: "See active candidates grouped by their current stage.", scope: "All accessible requisitions" },
  { value: "stage-duration", label: "Time in stage", description: "Find candidates and stages that may need attention.", scope: "All accessible requisitions" },
  { value: "time-to-hire", label: "Time to hire", description: "Compare how long successful hires take from application to decision.", scope: "All accessible requisitions" },
  { value: "rejections", label: "Disposition reasons", description: "Understand where and why applications leave the process.", scope: "All accessible requisitions" },
  { value: "sources", label: "Source effectiveness", description: "Compare application volume with hires by source.", scope: "Organization-wide" },
  { value: "interviewer-calibration", label: "Interviewer calibration", description: "Review scorecard patterns against the peer average.", scope: "Organization-wide" },
  { value: "ai-decisions", label: "AI decision register", description: "Review automated decisions and their human oversight.", scope: ADMIN_ONLY },
  { value: "data-requests", label: "Data requests", description: "Keep data-subject requests within their statutory deadlines.", scope: ADMIN_ONLY },
  { value: "retention", label: "Retention due", description: "See records that are due for erasure under your policy.", scope: ADMIN_ONLY },
];
const scoped = new Set<ReportKey>(["waiting", "pipeline", "stage-duration", "time-to-hire", "rejections", "ai-decisions"]);
const technicalColumns = new Set(["org_id"]);

import { DiversityReport } from "../components/Diversity";
export function Reports() {
  const [params, setParams] = useSearchParams();
  const { identity } = useAuth();
  // Survey totals are for the people who run hiring, as the API decides too.
  const readsSurvey = !!identity && ["owner", "admin", "recruiter"].includes(identity.role);
  // What each person did is for administrators (0098).
  const administers = !!identity && ["owner", "admin"].includes(identity.role);
  // Equal opportunity totals only for people given that access (0125).
  const readsEeo = !!identity?.can_view_eeo;
  const asked = params.get("view");
  const view = asked === "detailed" ? "detailed" : asked === "experience" && readsSurvey ? "experience"
    : asked === "offers" && readsSurvey ? "offers" : asked === "careers" && readsSurvey ? "careers"
    : asked === "plan" ? "plan" : asked === "team" && administers ? "team"
    : asked === "diversity" && readsEeo ? "diversity" : "dashboard";
  const requested = Number(params.get("days"));
  const days = (PERIODS as readonly number[]).includes(requested) ? requested : 90;
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [jobsError, setJobsError] = useState("");
  useEffect(() => {
    let live = true;
    void api.jobs().then((rows) => { if (live) setJobs(rows); }).catch((caught) => {
      if (live) setJobsError(errorMessage(caught, "Could not load requisitions."));
    });
    return () => { live = false; };
  }, []);
  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) { if (value) next.set(key, value); else next.delete(key); }
    setParams(next, { replace: true });
  }
  return (
    <div className="page reports-page">
      <PageHeading eyebrow="Insights" title="Reports" description="How hiring is going, and the detail behind it." />
      <nav className="segmented" aria-label="Report views">
        <button type="button" aria-pressed={view === "dashboard"} className={view === "dashboard" ? "active" : ""} onClick={() => update({ view: "" })}>Dashboard</button>
        <button type="button" aria-pressed={view === "detailed"} className={view === "detailed" ? "active" : ""} onClick={() => update({ view: "detailed" })}>Detailed reports</button>
        {readsSurvey && <button type="button" aria-pressed={view === "experience"} className={view === "experience" ? "active" : ""} onClick={() => update({ view: "experience" })}>Candidate experience</button>}
        {readsSurvey && <button type="button" aria-pressed={view === "offers"} className={view === "offers" ? "active" : ""} onClick={() => update({ view: "offers" })}>Offers</button>}
        {readsSurvey && <button type="button" aria-pressed={view === "careers"} className={view === "careers" ? "active" : ""} onClick={() => update({ view: "careers" })}>Careers site</button>}
        <button type="button" aria-pressed={view === "plan"} className={view === "plan" ? "active" : ""} onClick={() => update({ view: "plan" })}>Hiring plan</button>
        {administers && <button type="button" aria-pressed={view === "team"} className={view === "team" ? "active" : ""} onClick={() => update({ view: "team" })}>Team activity</button>}
        {readsEeo && <button type="button" aria-pressed={view === "diversity"} className={view === "diversity" ? "active" : ""} onClick={() => update({ view: "diversity" })}>Diversity</button>}
      </nav>
      <WeeklySummaryCard />
      {view === "dashboard"
        ? <AnalyticsDashboard days={days} job={params.get("job") ?? ""} jobs={jobs} onDays={(value) => update({ days: value === 90 ? "" : String(value) })} onJob={(value) => update({ job: value })} />
        : view === "experience"
          ? <ExperienceReport days={days} job={params.get("job") ?? ""} jobs={jobs} onDays={(value) => update({ days: value === 90 ? "" : String(value) })} onJob={(value) => update({ job: value })} />
          : view === "offers"
            ? <OffersReport days={days > 90 ? days : 365} />
            : view === "careers"
              ? <CareersReport days={days} />
              : view === "plan"
                ? <HiringPlanReport />
                : view === "team"
                  ? <TeamActivityReport days={days} />
                  : view === "diversity"
                    ? <DiversityReport jobs={jobs} />
                  : <DetailedReports jobs={jobs} jobsError={jobsError} />}
    </div>
  );
}

function DetailedReports({ jobs, jobsError }: { jobs: JobSummary[]; jobsError: string }) {
  const [params, setParams] = useSearchParams();
  const { identity } = useAuth();
  const admin = !!identity && ["owner", "admin"].includes(identity.role);
  const availableReports = reports.filter((item) => admin || item.scope !== ADMIN_ONLY);
  const report = availableReports.find(item => item.value === params.get("report"))?.value ?? "pipeline";
  const job = scoped.has(report) ? params.get("job") ?? "" : "";
  const requestedOffset = Number(params.get("offset"));
  const offset = Number.isSafeInteger(requestedOffset) && requestedOffset >= 0 ? requestedOffset : 0;
  const [data, setData] = useState<ReportData | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const generation = useRef(0);
  const selected = reports.find((item) => item.value === report) ?? reports[0]!;

  useEffect(() => {
    const current = ++generation.current;
    setLoading(true); setData(null); setError("");
    void workflows.report(report, offset, job).then((result) => {
      if (current === generation.current) { setData(result); setLoading(false); }
    }).catch((caught) => {
      if (current === generation.current) { setError(errorMessage(caught, "Could not load this report.")); setLoading(false); }
    });
    return () => { generation.current++; };
  }, [report, offset, job, reload]);

  const refresh = () => setReload((value) => value + 1);
  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next);
  }
  function chooseReport(value: ReportKey) { update({ report: value === "pipeline" ? "" : value, offset: "", job: "" }); }
  const columns = Object.keys(data?.rows[0] ?? {}).filter((column) => !technicalColumns.has(column)
    && !(column === "candidate_id" && data?.rows[0]?.candidate_name !== undefined));
  const shownFrom = data && data.total > 0 ? offset + 1 : 0;
  const shownTo = data ? Math.min(offset + data.rows.length, data.total) : 0;
  return (
    <>
      <section className="report-picker" aria-label="Report selection">
        <div className="report-picker-copy"><span className="eyebrow">Explore a report</span><h2>{selected.label}</h2><p>{selected.description}</p></div>
        <div className="report-picker-controls">
          <label>Report<select value={report} onChange={(event) => chooseReport(event.target.value as ReportKey)}>{availableReports.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
          {scoped.has(report) && <label>Requisition<select value={job} onChange={(event) => update({ job: event.target.value, offset: "" })}><option value="">All accessible requisitions</option>{jobs.map((item) => <option key={item.job_id} value={item.job_id}>{item.reference ? `${item.reference} · ` : ""}{item.title}</option>)}</select></label>}
          <button type="button" className="secondary" onClick={refresh} disabled={loading}>{loading ? "Refreshing…" : "Refresh"}</button>
          <a className="button secondary" href={`/api/reports/${report}/export${job ? `?job_id=${job}` : ""}`}>Export CSV</a>
        </div>
      </section>
      {jobsError && scoped.has(report) && <p className="form-hint" role="status">Requisition filters are unavailable right now.</p>}
      {error && <ErrorState message={error} onRetry={refresh} />}
      {loading && !error && <LoadingState label="Loading report…" />}
      {data && <>
        <div className="report-summary" aria-label="Report summary">
          <div><span className="report-summary-label">Records</span><strong>{data.total.toLocaleString()} rows</strong><span className="muted">matching this view</span></div>
          <div><span className="report-summary-label">Scope</span><strong>{job ? jobs.find((item) => item.job_id === job)?.title ?? "Selected requisition" : selected.scope}</strong><span className="muted">data currently shown</span></div>
          <div><span className="report-summary-label">Status</span><strong>Live</strong><span className="muted">refresh to check again</span></div>
        </div>
        {data.rows.length === 0 ? <EmptyState icon="chart" title="No records yet" description="There is no data for this report and filter combination." /> : <>
          <div className="table-scroll report-table-wrap"><table className="report-table"><thead><tr>{columns.map((column) => <th key={column}>{columnLabel(column)}</th>)}</tr></thead><tbody>{data.rows.map((row, index) => <tr key={index}>{columns.map((column) => <td key={column} className={isTechnical(column) ? "report-technical" : undefined}>{column === "candidate_name" && typeof row.candidate_id === "string"
            ? <Link to={`/candidates/${row.candidate_id}?tab=applications`}>{formatValue(row[column], column)}</Link>
            : column === "job_title" && typeof row.job_id === "string"
              ? <Link to={`/jobs/${row.job_id}`}>{formatValue(row[column], column)}</Link>
              : formatValue(row[column], column)}</td>)}</tr>)}</tbody></table></div>
          <div className="report-pagination"><span className="muted">Showing {shownFrom.toLocaleString()}–{shownTo.toLocaleString()} of {data.total.toLocaleString()}</span><div><button type="button" disabled={!offset || loading} onClick={() => update({ offset: offset > 100 ? String(offset - 100) : "" })}>Previous</button><button type="button" disabled={offset + data.rows.length >= data.total || loading} onClick={() => update({ offset: String(offset + 100) })}>Next</button></div></div>
        </>}
      </>}
    </>
  );
}

function columnLabel(column: string): string {
  const overrides: Record<string, string> = { job_id: "Requisition ref", application_id: "Candidate ref", job_stage_id: "Stage ref", entered_at: "Entered", exited_at: "Exited", days_in_stage: "Days in stage", avg_days_in_stage: "Average days", oldest_days_in_stage: "Oldest candidate (days)", hire_rate_pct: "Hire rate", is_current: "Current", is_automated: "Automated", occurred_at: "Occurred", due_at: "Due", received_at: "Received", completed_at: "Completed", days_remaining: "Days remaining", is_overdue: "Overdue", avg_rating: "Average rating", peer_avg_rating: "Peer average", explanation_factors: "Explanation factors" };
  const words = column.replace(/_/g, " ");
  return overrides[column] ?? words.charAt(0).toUpperCase() + words.slice(1);
}
function isTechnical(column: string): boolean { return column.endsWith("_id"); }
function formatValue(value: unknown, column = ""): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "object") return JSON.stringify(value);
  if (column.endsWith("_at") && typeof value === "string") { const date = new Date(value); if (!Number.isNaN(date.getTime())) return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date); }
  if (isTechnical(column)) { const text = String(value); return text.length > 12 ? `…${text.slice(-8)}` : text; }
  const numeric = typeof value === "number" ? value : typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value.trim()) ? Number(value) : null;
  if (numeric !== null && !Number.isInteger(numeric)) return numeric.toFixed(2);
  return String(value);
}

/**
 * Reports, continued (migration 0098): the hiring plan and forecast, team
 * activity, and asking for the weekly summary email.
 */

import { roleWord } from "../roles";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { OUTLOOK_LABELS, reportsApi, STEP_LABELS, type HiringPlan, type TeamActivity, type WeeklySummary } from "../api/reports";
import { formatDate } from "../dates";
import { BarList, ChartCard, StatTile } from "./charts";
import { ErrorState, LoadingState } from "./ui";

const day = (date: string | null | undefined) => (date ? formatDate(`${date}T00:00:00`) : "—");
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const STAGE_SHORT: Record<string, string> = {
  lead: "Leads", applied: "Applied", review: "Review", screen: "Screen", assessment: "Assessment", interview: "Interview", offer: "Offer",
};

export function HiringPlanReport() {
  const [plan, setPlan] = useState<HiringPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    reportsApi.hiringPlan().then((p) => { if (live) setPlan(p); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the hiring plan.")); });
    return () => { live = false; };
  }, [attempt]);
  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!plan) return <LoadingState label="Working out the plan…" />;

  const fromStages = plan.benchmarks.filter((b) => b.step !== "opened");
  return (
    <div className="analytics hiring-plan">
      <p className="muted">Open jobs you can see, against their openings and fill-by dates. Each forecast is the furthest candidate's
        stage and how long the organization's own hires have taken from there over the past year.</p>
      <div className="stat-row">
        <StatTile label="Still to hire" value={String(plan.to_hire)} detail={plural(plan.jobs.length, "open job")} />
        <StatTile label="At risk" value={String(plan.at_risk)} detail="Forecast after the fill-by date" />
        <StatTile label="Past target" value={String(plan.late)} detail="Fill-by date gone with hires to make" />
        <StatTile label="Usual time to fill" value={plan.median_days_to_fill == null ? "—" : `${Math.round(plan.median_days_to_fill)} days`}
          detail="From opening to a hire, past year" />
      </div>

      <ChartCard title="Open jobs" subtitle="Soonest fill-by date first." wide
        table={{ columns: ["Job", "Hired", "Openings", "Fill by", "Forecast", "Outlook"],
          rows: plan.jobs.map((j) => [j.title, j.hires, j.openings, day(j.target_filled_by), day(j.projected), OUTLOOK_LABELS[j.outlook]]) }}>
        {plan.jobs.length === 0 ? <p className="chart-empty">No open jobs.</p> : (
          <ul className="plan-jobs">
            {plan.jobs.map((j) => (
              <li key={j.job_id} className={`plan-job outlook-${j.outlook}`}>
                <div className="plan-job-head">
                  <Link to={`/jobs/${j.job_id}`}><strong>{j.title}</strong></Link>
                  <span className={`plan-outlook outlook-${j.outlook}`}>{OUTLOOK_LABELS[j.outlook]}</span>
                </div>
                <p className="muted">
                  {[j.department, `${j.hires} of ${plural(j.openings, "opening")} filled`,
                    j.days_open != null && `open ${plural(j.days_open, "day")}${j.usual_days_to_fill != null && j.days_open > j.usual_days_to_fill ? `, longer than the usual ${Math.round(j.usual_days_to_fill)}` : ""}`,
                  ].filter(Boolean).join(" · ")}
                </p>
                <p className="plan-dates">
                  <span>Fill by <strong>{day(j.target_filled_by)}</strong></span>
                  <span>Next hire likely <strong>{day(j.projected)}</strong></span>
                </p>
                {Object.keys(j.pipeline).length > 0 && (
                  <p className="plan-pipeline" aria-label={`In the running for ${j.title}`}>
                    {Object.keys(STAGE_SHORT).filter((k) => j.pipeline[k]).map((k) => (
                      <span key={k} className={k === j.furthest ? "furthest" : ""}>{STAGE_SHORT[k]} {j.pipeline[k]}</span>
                    ))}
                  </p>
                )}
                <p className="hint">{j.why}</p>
              </li>
            ))}
          </ul>
        )}
      </ChartCard>

      <ChartCard title="By department" subtitle="Where the hiring left to do sits."
        table={{ columns: ["Department", "Open jobs", "Openings", "Hired", "To hire", "At risk or late"],
          rows: plan.departments.map((d) => [d.department, d.open_jobs, d.openings, d.hires, d.to_hire, d.at_risk]) }}>
        <BarList bars={plan.departments.map((d) => ({ label: d.department, value: d.to_hire,
          note: d.at_risk ? `${d.at_risk} at risk` : undefined, details: [`${d.hires} of ${d.openings} filled`] }))}
          empty="No open jobs." />
      </ChartCard>

      <ChartCard title="How long hires take from each stage" subtitle="The middle of the past year's hires. Fewer than three hires from a stage, and it is not used."
        table={{ columns: ["From", "Days to a hire", "Hires"], rows: plan.benchmarks.map((b) => [STEP_LABELS[b.step] ?? b.step, b.median_days, b.samples]) }}>
        <BarList bars={fromStages.map((b) => ({ label: STEP_LABELS[b.step] ?? b.step, value: b.median_days, note: `${b.samples} hires` }))}
          unit={(v) => `${v} days`} empty="No hires in the past year to learn from yet." />
      </ChartCard>
    </div>
  );
}

const hours = (h: number | null | undefined) => (h == null ? "—" : h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} days`);

export function TeamActivityReport({ days }: { days: number }) {
  const [found, setFound] = useState<TeamActivity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    reportsApi.teamActivity(days).then((r) => { if (live) setFound(r); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load team activity.")); });
    return () => { live = false; };
  }, [days, attempt]);
  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!found) return <LoadingState label="Counting…" />;
  const columns = ["Person", "Moved on", "Turned down", "Interviews", "Scorecards", "Feedback time", "Feedback owed",
    "Offers", "Emails", "Reply time", "Replies waiting", "Open jobs", "Active candidates"];
  return (
    <div className="analytics team-activity">
      <p className="muted">What each person did since {formatDate(found.since)}, and what is on their plate now. A workload view, to
        spread the work and spot who needs help, not a ranking.</p>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Team activity, scrolls sideways">
        <table className="settings-table activity-table" aria-label="Team activity">
          <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>
            {found.members.map((m) => (
              <tr key={m.user_id}>
                <td><strong>{m.name ?? "A member"}</strong><small>{roleWord(m.role)}</small></td>
                <td>{m.advanced}</td><td>{m.rejected}</td><td>{m.interviews}</td><td>{m.scorecards}</td>
                <td>{hours(m.feedback_hours)}</td>
                <td className={m.feedback_owed ? "flag" : ""}>{m.feedback_owed}</td>
                <td>{m.offers}</td><td>{m.emails}</td><td>{hours(m.reply_hours)}</td>
                <td className={m.replies_waiting ? "flag" : ""}>{m.replies_waiting}</td>
                <td>{m.open_jobs}</td><td>{m.active_candidates}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">Feedback time is from an interview ending to the scorecard; reply time is from a candidate's email to this person's answer.
        Both are the middle value, so one slow week does not swing them.</p>
    </div>
  );
}

/** Ask for, or stop, the Monday summary email, and see what it would say. */
export function WeeklySummaryCard() {
  const [summary, setSummary] = useState<WeeklySummary | null>(null);
  const [showing, setShowing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { reportsApi.weeklySummary().then(setSummary).catch(() => setSummary(null)); }, []);
  if (!summary) return null;
  const toggle = () => reportsApi.setWeeklySummary(!summary.subscribed).then(setSummary)
    .catch((caught) => setError(errorMessage(caught, "That did not save.")));
  return (
    <section className="weekly-summary-card" aria-label="Weekly summary email">
      <div>
        <strong>Weekly summary email</strong>
        <span className="muted">{summary.subscribed
          ? "Every Monday morning: your jobs' week, what is coming and what waits on you."
          : "Get your jobs' week by email every Monday morning."}</span>
      </div>
      <button type="button" className="link" aria-expanded={showing} onClick={() => setShowing((v) => !v)}>{showing ? "Hide preview" : "Preview"}</button>
      <button type="button" className={summary.subscribed ? "secondary" : ""} onClick={() => void toggle()}>
        {summary.subscribed ? "Stop the email" : "Email me every Monday"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
      {showing && (summary.preview_body
        ? <div className="weekly-preview"><p><strong>{summary.preview_subject}</strong></p><pre>{summary.preview_body}</pre></div>
        : <p className="muted weekly-preview">Nothing has happened on your jobs this week, so no email would go.</p>)}
    </section>
  );
}

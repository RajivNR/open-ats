/**
 * How a job is doing (migration 0092): the flags on the jobs list, a job's
 * Health tab, and the setting that decides what needs attention.
 *
 * Every flag says what to do about it and links there, because a red label
 * nobody can act on is just noise.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, errorMessage, type JobDetail, type JobSummary } from "../api/client";
import { daysLabel, fillByLabel, jobHealthApi, type Attention, type HealthThresholds, type JobHealth } from "../api/jobs";
import { formatDate } from "../dates";
import { BarList, ChartCard, StatTile } from "./charts";
import { ErrorState, LoadingState } from "./ui";

/** A date without a time, shown as the reader's own day. */
export const formatDay = (date: string) => formatDate(`${date}T00:00:00`);

const CLOSED = ["closed", "filled", "cancelled"];

/** The line under a job's title: "ENG-1 · open 40 days · fill by 3 Nov (in 5 days)". */
export function jobTiming(job: JobSummary): string {
  const parts = [job.reference];
  if (job.status === "open" && job.days_open != null) {
    parts.push(job.days_open === 0 ? "opened today" : `open ${daysLabel(job.days_open)}`);
  } else if (CLOSED.includes(job.status) && job.closed_at) {
    parts.push(`${job.status} ${formatDate(job.closed_at)}`);
  } else if (job.opened_at) {
    parts.push(`opened ${formatDate(job.opened_at)}`);
  }
  if (job.target_filled_by && !CLOSED.includes(job.status) && (job.hires ?? 0) < job.openings) {
    parts.push(fillByLabel(job.target_filled_by, formatDay));
  }
  return parts.join(" · ");
}

/** The flags, a few at most; the rest are counted and one link away. */
export function AttentionChips({ items, limit = items.length, to }: { items: Attention[]; limit?: number; to?: string }) {
  if (!items.length) return null;
  const shown = items.slice(0, limit);
  const more = items.length - shown.length;
  return (
    <ul className="attention-chips" aria-label="Needs attention">
      {shown.map((item) => <li key={item.kind} className={`attention-chip attention-${item.kind}`}>{item.label}</li>)}
      {more > 0 && <li className="attention-more">{to ? <Link to={to}>+{more} more</Link> : `+${more} more`}</li>}
    </ul>
  );
}

/** Where to go about each flag, for someone who works the job. */
function remedy(kind: Attention["kind"], jobId: string, canEdit: boolean): { text: string; to: string } | null {
  switch (kind) {
    case "filled":
      return canEdit ? { text: "Close the job", to: `/jobs/${jobId}/settings` } : null;
    case "quiet":
      return canEdit ? { text: "Check the posting and where it is shared", to: `/jobs/${jobId}/settings?part=careers` } : null;
    case "stuck":
      return { text: "Move people on from the pipeline", to: `/jobs/${jobId}` };
    case "feedback_overdue":
      return { text: "See whose feedback is owed", to: `/interviews?view=feedback&who=everyone&job=${jobId}` };
    default:
      return canEdit ? { text: "Change the fill-by date", to: "#fill-by" } : null;
  }
}

export function JobHealthPanel({ job, canEdit, administers, onChanged }: {
  job: JobDetail;
  canEdit: boolean;
  administers: boolean;
  onChanged: (job: JobDetail) => void;
}) {
  const [health, setHealth] = useState<JobHealth | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    jobHealthApi.health(job.job_id)
      .then((found) => { if (live) setHealth(found); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load how this job is doing.")); });
    return () => { live = false; };
    // A saved fill-by date or a close changes what needs attention.
  }, [job.job_id, job.target_filled_by, job.status, attempt]);

  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!health) return <LoadingState label="Working out how this job is doing…" />;

  const closed = CLOSED.includes(job.status);
  const toFill = Math.max(health.openings - health.hires, 0);
  const { quiet_days, stuck_days, feedback_days } = health.thresholds;
  return (
    <div className="job-health analytics">
      <div className="stat-row">
        {health.time_to_fill_days != null
          ? <StatTile label="Time to fill" value={daysLabel(health.time_to_fill_days)} detail="From opening to being filled" />
          : <StatTile label="Days open" value={health.days_open != null ? String(health.days_open) : "Not open yet"}
              detail={closed && job.closed_at ? `Closed ${formatDate(job.closed_at)}` : job.opened_at ? `Since ${formatDate(job.opened_at)}` : "Counted from the day it opens"} />}
        <StatTile label="Hires" value={health.hires > health.openings ? String(health.hires) : `${health.hires} of ${health.openings}`}
          detail={toFill ? `${toFill} opening${toFill === 1 ? "" : "s"} still to fill`
            : health.hires > health.openings ? `More than its ${health.openings} opening${health.openings === 1 ? "" : "s"}` : "Every opening is filled"} />
        <StatTile label="Fill-by date" value={health.target_filled_by ? formatDay(health.target_filled_by) : "Not set"}
          detail={health.target_filled_by && toFill && !closed ? fillByLabel(health.target_filled_by, formatDay) : "Set one to be warned before it slips"} />
        <StatTile label="New applicants" value={String(health.applied_last_30_days)} detail="In the last 30 days" />
      </div>

      <section className="card attention-card" aria-labelledby="attention-heading">
        <h2 id="attention-heading">{health.attention.length ? "Needs attention" : closed ? "Closed" : "Nothing needs attention"}</h2>
        {health.attention.length ? (
          <ul className="attention-list">
            {health.attention.map((item) => {
              const fix = remedy(item.kind, job.job_id, canEdit);
              return <li key={item.kind} className={`attention-${item.kind}`}>
                <span>{item.label}</span>
                {fix && (fix.to.startsWith("#")
                  ? <a href={fix.to} onClick={(event) => { event.preventDefault(); document.getElementById("fill-by")?.focus(); }}>{fix.text}</a>
                  : <Link to={fix.to}>{fix.text}</Link>)}
              </li>;
            })}
          </ul>
        ) : (
          <p className="muted">{closed ? "A closed job needs no chasing." : "Applicants are arriving, nobody is stuck and feedback is in."}</p>
        )}
        {job.status === "open" && !toFill && health.hires > 0 && (
          <p className="attention-filled">
            Every opening has someone.{" "}
            {canEdit ? <Link to={`/jobs/${job.job_id}/settings`}>Close the job</Link> : "Whoever runs it can close it"}
            {" "}to take it off the careers site and settle the people still in it.
          </p>
        )}
        <p className="muted attention-rule">
          A job needs attention after {daysLabel(quiet_days)} without a new applicant, when someone has been in one
          stage over {daysLabel(stuck_days)}, or when feedback is {daysLabel(feedback_days)} late.{" "}
          {administers && <Link to="/settings/job-health">Change these</Link>}
        </p>
      </section>

      {canEdit && !closed && <FillByDate job={job} onChanged={onChanged} />}

      <ChartCard title="Pipeline" subtitle="How many people reached each stage, and how many are there now."
        table={{ columns: ["Stage", "Reached", "There now"], rows: health.funnel.map((stage) => [stage.stage_name, stage.reached, stage.now]) }}>
        <BarList empty="Nobody has applied yet."
          bars={health.funnel.some((stage) => stage.reached) ? health.funnel.map((stage) => ({
            label: stage.stage_name, value: stage.reached, note: stage.now ? `${stage.now} there now` : undefined,
          })) : []} />
        <p className="muted funnel-foot">
          {health.rejected} rejected · {health.withdrawn} withdrew · {health.hires} hired
        </p>
      </ChartCard>
    </div>
  );
}

function FillByDate({ job, onChanged }: { job: JobDetail; onChanged: (job: JobDetail) => void }) {
  const [value, setValue] = useState(job.target_filled_by ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => { setValue(job.target_filled_by ?? ""); }, [job.target_filled_by]);

  async function save(next: string | null) {
    setBusy(true);
    setMessage(null);
    try {
      const updated = await api.amendJob(job.job_id, { target_filled_by: next });
      onChanged(updated);
      setMessage({ text: next ? "Saved." : "Cleared.", error: false });
    } catch (caught) {
      setMessage({ text: errorMessage(caught, "Could not save the date."), error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card fill-by" onSubmit={(event: FormEvent) => { event.preventDefault(); void save(value || null); }}>
      <label htmlFor="fill-by">Fill this job by</label>
      <div className="fill-by-row">
        <input id="fill-by" type="date" value={value} onChange={(event) => { setValue(event.target.value); setMessage(null); }} />
        <button type="submit" disabled={busy || !value || value === (job.target_filled_by ?? "")}>Save date</button>
        {job.target_filled_by && <button type="button" className="link" disabled={busy} onClick={() => void save(null)}>Clear</button>}
      </div>
      <p className="muted">The jobs list warns a week before, and once the date has passed with openings still to fill.</p>
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}
    </form>
  );
}

/** Settings → Job health: what counts as a job needing attention. */
export function JobHealthSettings() {
  const [saved, setSaved] = useState<HealthThresholds | null>(null);
  const [draft, setDraft] = useState<HealthThresholds | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  useEffect(() => {
    jobHealthApi.thresholds()
      .then((found) => { setSaved(found); setDraft(found); })
      .catch((caught) => setError(errorMessage(caught, "Could not load the setting.")));
  }, []);
  if (!draft || !saved) return error ? <p className="error" role="alert">{error}</p> : <p>Loading…</p>;

  const changed = JSON.stringify(draft) !== JSON.stringify(saved);
  const field = (key: keyof HealthThresholds, label: string, max: number, hint: string) => (
    <div>
      <label htmlFor={`health-${key}`}>{label}</label>
      <input id={`health-${key}`} type="number" min={1} max={max} required value={draft[key]}
        onChange={(event) => { setDraft({ ...draft, [key]: Number(event.target.value) }); setDone(false); }} />
      <p className="hint">{hint}</p>
    </div>
  );
  return (
    <section id="job-health" className="card notes-card settings-section">
      <h2>What needs attention</h2>
      <p className="muted">
        Open jobs are flagged on the jobs list, and on each job's Health tab, when one of these is true. A fill-by
        date set on a job also flags it a week before, and once it has passed with openings still to fill. A job
        whose openings are all filled is flagged until it is closed.
      </p>
      <form onSubmit={(event) => {
        event.preventDefault();
        setBusy(true);
        setError(null);
        jobHealthApi.saveThresholds(draft)
          .then((next) => { setSaved(next); setDraft(next); setDone(true); })
          .catch((caught) => setError(errorMessage(caught, "Could not save the setting.")))
          .finally(() => setBusy(false));
      }}>
        <div className="health-fields">
          {field("quiet_days", "Days without a new applicant", 365, "A job nobody is applying to may need its posting shared again.")}
          {field("stuck_days", "Days in one stage", 365, "Someone waiting this long for a decision is stuck.")}
          {field("feedback_days", "Days feedback may wait", 60, "After the interview, before a missing scorecard is overdue.")}
        </div>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="job-actions">
          <button type="submit" disabled={busy || !changed}>Save</button>
          {done && !changed && <span className="muted" role="status">Saved. The jobs list uses it straight away.</span>}
        </div>
      </form>
      <p className="muted"><Link to="/jobs?status=attention">See the jobs that need attention now</Link></p>
    </section>
  );
}

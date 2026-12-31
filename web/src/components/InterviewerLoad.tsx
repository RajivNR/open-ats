/**
 * Who carries how many interviews, and how fast their feedback comes back
 * (migration 0094). Owners and administrators see everyone who interviews;
 * anyone else sees their own line, under Account.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { interviewsApi, type Load } from "../api/interviews";
import { formatDate } from "../dates";
import { ErrorState, Icon, LoadingState, PageHeading } from "./ui";

/** "6 hours", "2 days". */
export function hoursLabel(hours: number | null | undefined): string {
  if (hours == null) return "—";
  if (hours < 1) return "under an hour";
  if (hours < 36) return `${Math.round(hours)} hour${Math.round(hours) === 1 ? "" : "s"}`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? "" : "s"}`;
}

function monday(offsetWeeks = 0): string {
  const now = new Date();
  const back = (now.getDay() + 6) % 7;
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - back + offsetWeeks * 7);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function LoadTable({ load }: { load: Load }) {
  return (
    <div className="table-scroll" role="region" aria-label="Interviewer load" tabIndex={0}>
      <table className="load-table">
        <thead><tr>
          <th>Interviewer</th><th>This week</th><th>Next week</th><th>Feedback owed</th>
          <th>Usually back in</th><th>Sent (90 days)</th>
        </tr></thead>
        <tbody>{load.people.map((row) => (
          <tr key={row.user_id} className={row.over_limit ? "over" : ""}>
            <th scope="row">{row.name ?? "Someone"}{row.job_title && <small>{row.job_title}</small>}</th>
            <td>{row.this_week}{row.weekly_limit ? ` of ${row.weekly_limit}` : ""}{row.over_limit && <span className="load-flag">Over limit</span>}</td>
            <td>{row.next_week}</td>
            <td>{row.owed}{row.overdue ? <span className="load-flag">{row.overdue} late</span> : null}</td>
            <td>{hoursLabel(row.median_hours_to_feedback)}</td>
            <td>{row.sent_90_days}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export function InterviewerLoadPage() {
  const [week, setWeek] = useState(0);
  const [load, setLoad] = useState<Load | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    interviewsApi.load(monday(week))
      .then((found) => { if (live) setLoad(found); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load interviewers' load.")); });
    return () => { live = false; };
  }, [week, attempt]);
  return (
    <div className="page interviewer-load">
      <Link className="back-link" to="/interviews"><Icon name="back" size={16}/>Interviews</Link>
      <PageHeading eyebrow="WORKSPACE" title="Interviewer load"
        description="How many interviews each person has, against their weekly limit, and how fast their feedback comes back." />
      <div className="load-week">
        <button type="button" className="secondary" onClick={() => setWeek((w) => w - 1)}>Previous week</button>
        <strong>Week of {formatDate(`${monday(week)}T00:00:00`)}</strong>
        <button type="button" className="secondary" onClick={() => setWeek((w) => w + 1)}>Next week</button>
      </div>
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!load && !error && <LoadingState label="Counting interviews…" />}
      {load && (load.people.length ? <section className="card"><LoadTable load={load} /></section>
        : <p className="muted">Nobody has interviewed yet.</p>)}
      {load && <p className="muted">
        Feedback counts as late after {load.feedback_days} day{load.feedback_days === 1 ? "" : "s"}, when the job's recruiters are told.{" "}
        {load.everyone && <><Link to="/settings/job-health">Change this</Link>.</>}
        {" "}Weekly limits are set by each person under Account, or by an administrator in interviewer pools.
      </p>}
    </div>
  );
}

/** Account: how candidates are introduced to you, and your own line. */
export function MyInterviewing() {
  const [title, setTitle] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [load, setLoad] = useState<Load | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    interviewsApi.profile().then((p) => { setTitle(p.job_title ?? ""); setSaved(p.job_title ?? ""); }).catch(() => setSaved(""));
    interviewsApi.load().then(setLoad).catch(() => setLoad(null));
  }, []);
  const mine = load?.people.find((row) => !load.everyone || row.user_id) ?? null;
  return (
    <section className="apply form-card my-interviewing">
      <h2>How candidates see you</h2>
      <form onSubmit={(event) => {
        event.preventDefault();
        interviewsApi.saveProfile(title.trim() || null)
          .then((p) => { setSaved(p.job_title ?? ""); setMessage("Saved."); })
          .catch((caught) => setMessage(errorMessage(caught, "Could not save it.")));
      }}>
        <label htmlFor="my-job-title">Your job title</label>
        <input id="my-job-title" maxLength={120} value={title} placeholder="Engineering Manager"
          onChange={(event) => { setTitle(event.target.value); setMessage(null); }} />
        <p className="hint">Candidates see your name and this title in their invitation and portal, so they know whom they will meet.</p>
        <div className="job-actions">
          <button type="submit" disabled={saved === null || title.trim() === (saved ?? "")}>Save</button>
          {message && <span className="muted" role="status">{message}</span>}
        </div>
      </form>
      {mine && !load?.everyone && (
        <p className="muted">
          This week {mine.this_week} interview{mine.this_week === 1 ? "" : "s"}{mine.weekly_limit ? ` of your ${mine.weekly_limit}` : ""};
          {" "}{mine.owed} awaiting your feedback{mine.overdue ? ` (${mine.overdue} late)` : ""}.{mine.median_hours_to_feedback != null && ` Your feedback usually comes back in ${hoursLabel(mine.median_hours_to_feedback)}.`}
        </p>
      )}
      {load?.everyone && <p className="muted"><Link to="/interviews/load">See everyone's interview load</Link></p>}
    </section>
  );
}

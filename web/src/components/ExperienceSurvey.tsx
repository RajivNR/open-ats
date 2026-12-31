/**
 * The candidate experience survey (migration 0079): its setting, and its totals.
 *
 * Responses are anonymous and only ever read as totals. A group of fewer than
 * five responses is held back, so nobody can be picked out of a small group.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { errorMessage, type JobSummary } from "../api/client";
import { GROUP_LABEL, STATEMENTS, npsLabel, surveyApi, type SurveyReport, type SurveySetting } from "../api/survey";
import { useAuth } from "../auth";
import { PERIODS, PERIOD_LABELS } from "./AnalyticsDashboard";
import { StatTile } from "./charts";
import { EmptyState, ErrorState, LoadingState } from "./ui";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });

/** Settings: whether the survey is sent, and when. */
export function SurveySettings() {
  const [setting, setSetting] = useState<SurveySetting | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    surveyApi.setting().then(setSetting).catch((caught) => setError(errorMessage(caught, "Could not load the survey setting.")));
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!setting) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const { enabled_at: _since, ...chosen } = setting;
      const saved = await surveyApi.save(chosen);
      setSetting(saved);
      setMessage(saved.enabled ? "Saved. Candidates are asked once, the way you chose." : "Saved. No surveys are sent.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the setting."));
    } finally {
      setBusy(false);
    }
  }

  const change = (patch: Partial<SurveySetting>) => { setSetting((current) => current ? { ...current, ...patch } : current); setMessage(""); };

  return <form className="card notes-card settings-section survey-settings" aria-label="Candidate survey" onSubmit={(event) => void save(event)}>
    <h3>Candidate experience survey</h3>
    <p className="section-intro">
      Ask candidates, once, how the process was: how likely they are to recommend applying here, three statements about
      the process, and one thing to do better. Answers are anonymous: you see totals, never who said what, and any group
      of fewer than five responses is held back.
    </p>
    {!setting ? !error && <p className="muted">Loading…</p> : <>
      <label className="check"><input type="checkbox" checked={setting.enabled} onChange={(event) => change({ enabled: event.target.checked })} />
        Send the survey</label>
      {setting.enabled && setting.enabled_at && <p className="muted">Asking about applications closed since {day(setting.enabled_at)}.</p>}
      <fieldset className="survey-moments" disabled={!setting.enabled}>
        <legend>Who is asked</legend>
        <label className="check"><input type="checkbox" checked={setting.on_rejection} onChange={(event) => change({ on_rejection: event.target.checked })} />
          Candidates not taken forward</label>
        <label className="check nested"><input type="checkbox" checked={setting.rejected_after_interview_only} disabled={!setting.on_rejection}
          onChange={(event) => change({ rejected_after_interview_only: event.target.checked })} />
          Only if they had an interview</label>
        <label className="check"><input type="checkbox" checked={setting.on_hire} onChange={(event) => change({ on_hire: event.target.checked })} />
          Candidates who are hired</label>
        <label htmlFor="survey-delay">Days to wait after the decision</label>
        <input id="survey-delay" type="number" min={0} max={14} value={setting.delay_days}
          onChange={(event) => change({ delay_days: Math.max(0, Math.min(14, Number(event.target.value))) })} />
      </fieldset>
      <p className="form-hint">The survey is emailed, so it needs email and the site address set up under Integrations → Email.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save survey setting"}</button>
    </>}
    {!setting && error && <p className="error" role="alert">{error}</p>}
  </form>;
}

function since(days: number): string {
  const date = new Date(Date.now() - days * 86_400_000);
  return date.toISOString().slice(0, 10);
}

/** Reports: what candidates said, in totals. */
export function ExperienceReport({ days, job, jobs, onDays, onJob }: {
  days: number; job: string; jobs: JobSummary[]; onDays: (days: number) => void; onJob: (job: string) => void;
}) {
  const { identity } = useAuth();
  const [report, setReport] = useState<SurveyReport | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const generation = useRef(0);

  useEffect(() => {
    surveyApi.setting().then((setting) => setEnabled(setting.enabled)).catch(() => setEnabled(null));
  }, []);

  useEffect(() => {
    const current = ++generation.current;
    setError("");
    surveyApi.report(since(days), job || undefined)
      .then((found) => { if (current === generation.current) setReport(found); })
      .catch((caught) => { if (current === generation.current) setError(errorMessage(caught, "Could not load the survey results.")); });
  }, [days, job, reload]);

  const administers = !!identity && ["owner", "admin"].includes(identity.role);
  const everyone = report?.groups.find((group) => group.group === "all");
  const rate = report && report.invited ? Math.round((100 * report.answered) / report.invited) : null;

  return <div className="analytics experience-report">
    <div className="analytics-filters" role="search" aria-label="Survey filters">
      <label>Period
        <select value={days} onChange={(event) => onDays(Number(event.target.value))}>
          {PERIODS.map((value) => <option key={value} value={value}>{PERIOD_LABELS[value]}</option>)}
        </select>
      </label>
      <label>Job
        <select value={job} onChange={(event) => onJob(event.target.value)}>
          <option value="">All jobs</option>
          {jobs.map((item) => <option key={item.job_id} value={item.job_id}>{item.title} · {item.reference}</option>)}
        </select>
      </label>
    </div>
    {enabled === false && <p className="requirement-note" role="status">
      The survey is switched off, so no new responses are coming in.{" "}
      {administers ? <Link to="/settings/experience-survey">Switch it on in Settings</Link> : "An administrator can switch it on."}
    </p>}
    {error && <ErrorState message={error} onRetry={() => setReload((value) => value + 1)} />}
    {!report && !error && <LoadingState label="Loading survey results…" />}
    {report && report.responses === 0 && <EmptyState icon="chart" title="No responses yet"
      description="Responses appear here once candidates answer the survey." />}
    {report && report.responses > 0 && <>
      <div className="stat-row" aria-label="Survey totals">
        <StatTile label="Would recommend applying (NPS)" value={everyone?.held_back ? "Held back" : npsLabel(everyone?.nps)}
          detail="Promoters minus detractors, from −100 to +100" />
        <StatTile label="Responses" value={report.responses.toLocaleString()}
          detail={rate === null ? "Nobody was asked in this period" : `${rate}% of the ${report.invited.toLocaleString()} asked in this period answered`} />
        {STATEMENTS.slice(0, 2).map((statement) => <StatTile key={statement.key} label={statement.key === "kept_informed" ? "Kept informed" : "Treated well"}
          value={everyone && !everyone.held_back && everyone[statement.key] !== null ? `${everyone[statement.key]} / 5` : "—"} detail={statement.text} />)}
      </div>
      <section className="panel" aria-label="By group">
        <header className="panel-head"><div><h2>By group</h2>
          <p>Groups with fewer than {report.minimum} responses are held back so nobody stands out.</p></div></header>
        <div className="table-scroll"><table className="settings-table survey-table" aria-label="Survey results by group">
          <thead><tr><th scope="col">Group</th><th scope="col">Responses</th><th scope="col">NPS</th>
            <th scope="col">Kept informed</th><th scope="col">Treated well</th><th scope="col">Reasonable time</th></tr></thead>
          <tbody>{report.groups.map((group) => <tr key={group.group}>
            <th scope="row">{GROUP_LABEL[group.group] ?? group.group}</th>
            <td>{group.responses}</td>
            {group.held_back ? <td colSpan={4} className="muted">Held back: fewer than {report.minimum} responses</td> : <>
              <td>{npsLabel(group.nps)}</td><td>{group.kept_informed ?? "—"}</td><td>{group.treated_well ?? "—"}</td><td>{group.reasonable_time ?? "—"}</td>
            </>}
          </tr>)}</tbody>
        </table></div>
      </section>
      <section className="panel" aria-label="What could be better">
        <header className="panel-head"><div><h2>What could be better</h2>
          <p>In no particular order, and without names, dates or jobs.</p></div></header>
        {report.comments.length
          ? <ul className="survey-comments">{report.comments.map((comment, index) => <li key={index}>“{comment}”</li>)}</ul>
          : <p className="muted panel-intro">{report.responses < report.minimum
            ? `Comments appear once at least ${report.minimum} people have answered.` : "Nobody has written anything yet."}</p>}
      </section>
    </>}
  </div>;
}

/**
 * Reports, Careers site (migration 0096): how visitors move from the list of
 * roles to applying, where those who apply and get hired came from, and how
 * each job's page converts. Counts only; nobody is followed.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { careersSiteApi, type CareersAnalytics } from "../api/careersSite";
import { formatDate } from "../dates";
import { BarList, ChartCard, StatTile } from "./charts";
import { ErrorState, LoadingState } from "./ui";

const percent = (part: number, whole: number) => (whole ? `${Math.round((100 * part) / whole)}%` : "—");

export function CareersReport({ days }: { days: number }) {
  const [found, setFound] = useState<CareersAnalytics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    careersSiteApi.analytics(days).then((r) => { if (live) setFound(r); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the careers site report.")); });
    return () => { live = false; };
  }, [days, attempt]);
  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!found) return <LoadingState label="Counting visits…" />;

  const count = (event: string) => found.funnel.find((s) => s.event === event)?.count ?? 0;
  const opened = count("job_view");
  const started = count("apply_start");
  const applied = count("submitted");
  // The questions step exists only on jobs that ask questions, so it is told
  // apart rather than drawn as a step every visitor passes.
  const main = found.funnel.filter((s) => s.event !== "step_questions");
  const bars = main.map((step, index) => {
    const before = index > 0 ? main[index - 1]! : null;
    // Short beside the bar, so it fits; the hover readout says of what.
    return {
      label: step.label,
      value: step.count,
      note: before?.count ? percent(step.count, before.count) : undefined,
      details: before?.count ? [`${percent(step.count, before.count)} of those who ${before.label.toLowerCase()}`] : [],
    };
  });
  const nothing = found.funnel.every((s) => s.count === 0);
  return (
    <div className="analytics careers-report">
      <p className="muted">Visits to your careers site since {formatDate(`${found.since}T00:00:00`)}. Each step is counted once per visit,
        with no cookies and nothing that identifies anyone.</p>
      {nothing && <p className="setup-warning">Nothing counted yet. Visits are counted from when this report was added; share your <Link to="/settings/careers-site">careers site</Link> to see them here.</p>}
      <div className="stat-row">
        <StatTile label="Job pages opened" value={String(opened)} detail={`${count("list_view")} visits to the list of roles`} />
        <StatTile label="Started applying" value={percent(started, opened)} detail={`${started} of those who opened a job`} />
        <StatTile label="Finished applying" value={percent(applied, started)} detail={`${applied} of those who started`} />
        <StatTile label="Job alerts" value={String(found.alerts_confirmed)} detail={`${found.alerts_community} also in the talent community`} />
      </div>
      <ChartCard title="From visit to application" subtitle="How far visitors got. A big drop between two steps is where to look."
        table={{ columns: ["Step", "Visits"], rows: found.funnel.map((s) => [s.label, s.count]) }}>
        <BarList bars={bars} empty="No visits in this period." />
        {count("step_questions") > 0 && <p className="muted chart-footnote">{count("step_questions")} reached the questions, on jobs that ask them.</p>}
      </ChartCard>
      <ChartCard title="Where visitors came from" subtitle="Tracking links, job boards, campaign tags and sites that linked to you. Hires are of those who applied in this period."
        table={{ columns: ["Source", "Job pages opened", "Started applying", "Applied", "Hired"],
          rows: found.sources.map((s) => [s.label, s.job_views, s.apply_starts, s.applications, s.hires]) }}>
        <BarList bars={found.sources.filter((s) => s.applications > 0).map((s) => ({
          label: s.label, value: s.applications,
          note: s.hires ? `${s.hires} hired` : undefined,
          details: [`${s.job_views} job pages opened`, `${s.apply_starts} started applying`],
        }))} empty="Nobody applied through the careers site in this period." />
      </ChartCard>
      <ChartCard title="Jobs" subtitle="Each job's page: how many opened it, and how many of them applied." wide
        table={{ columns: ["Job", "Opened", "Started", "Applied", "Hired"],
          rows: found.jobs.map((j) => [j.title, j.job_views, j.apply_starts, j.applications, j.hires]) }}>
        <BarList bars={found.jobs.map((j) => ({
          label: j.title, value: j.job_views,
          note: `${j.applications} applied (${percent(j.applications, j.job_views)})`,
          details: [`${j.apply_starts} started applying`, `${j.hires} hired`],
        }))} empty="No job pages were opened in this period." />
      </ChartCard>
    </div>
  );
}

/**
 * The Reports overview: headline numbers and charts for one period and scope.
 *
 * Everything comes from one call to /analytics, so the tiles, charts and table
 * always describe the same slice. Filters sit in one row above everything they
 * scope. While a new slice loads, the previous one stays on screen, dimmed,
 * so the page never jumps.
 */

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { errorMessage, type JobSummary } from "../api/client";
import { workflows, type Analytics } from "../api/workflows";
import { BarList, ChartCard, ColumnChart, StatTile, formatNumber } from "./charts";
import { Icon, EmptyState, ErrorState, LoadingState } from "./ui";

/** The periods the dashboard offers, in days. The page keeps the choice in the address. */
export const PERIODS = [30, 90, 180, 365] as const;
export const PERIOD_LABELS: Record<number, string> = {
  30: "Last 30 days", 90: "Last 90 days", 180: "Last 6 months", 365: "Last 12 months",
};

const days = (value: number) => `${formatNumber(value)} ${value === 1 ? "day" : "days"}`;
const shortDate = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** The change from the previous period, worded for people rather than as a bare percentage. */
export function periodChange(current: number, previous: number, upIsGood: boolean) {
  if (current === previous) return { text: "same as the previous period", direction: "flat" as const, good: null };
  const direction = current > previous ? ("up" as const) : ("down" as const);
  const text = previous === 0
    ? `up from none in the previous period`
    : `${Math.abs(Math.round(((current - previous) / previous) * 100))}% ${direction === "up" ? "more" : "fewer"} than the previous period`;
  return { text, direction, good: direction === "up" ? upIsGood : !upIsGood };
}

/** The period and job come from the page, so they live in the address and can be shared. */
export function AnalyticsDashboard({ days: period, job, jobs, onDays, onJob }: {
  days: number;
  job: string;
  jobs: JobSummary[];
  onDays: (days: number) => void;
  onJob: (jobId: string) => void;
}) {
  const [data, setData] = useState<Analytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const generation = useRef(0);

  useEffect(() => {
    const current = ++generation.current;
    setLoading(true); setError("");
    workflows.analytics(period, job)
      .then((result) => { if (current === generation.current) { setData(result); setLoading(false); } })
      .catch((caught) => { if (current === generation.current) { setError(errorMessage(caught, "Could not load analytics.")); setLoading(false); } });
  }, [period, job, reload]);

  const periodLabel = (PERIOD_LABELS[period] ?? `Last ${period} days`).toLowerCase();

  return (
    <div className="analytics">
      <div className="analytics-filters" role="search" aria-label="Analytics filters">
        <label>Period
          <select value={period} onChange={(event) => onDays(Number(event.target.value))}>
            {PERIODS.map((value) => <option key={value} value={value}>{PERIOD_LABELS[value]}</option>)}
          </select>
        </label>
        <label>Job
          <select value={job} onChange={(event) => onJob(event.target.value)}>
            <option value="">All jobs you can see</option>
            {jobs.map((item) => <option key={item.job_id} value={item.job_id}>{item.title} · {item.reference}</option>)}
          </select>
        </label>
        {loading && data && <span className="muted analytics-updating" role="status">Updating…</span>}
      </div>

      {error && <ErrorState message={error} onRetry={() => setReload((value) => value + 1)} />}
      {!data && loading && !error && <LoadingState label="Loading analytics…" />}
      {data && <Dashboard data={data} periodLabel={periodLabel} dimmed={loading} />}
    </div>
  );
}

function Dashboard({ data, periodLabel, dimmed }: { data: Analytics; periodLabel: string; dimmed: boolean }) {
  const { headline } = data;
  const weeks = data.weekly;
  const applied = data.funnel.find((step) => step.kind === "applied")?.reached || data.funnel[0]?.reached || 0;
  const funnelBars = data.funnel.map((step, index) => {
    const before = index > 0 ? data.funnel[index - 1]!.reached : null;
    const share = applied ? Math.round((step.reached / applied) * 100) : 0;
    return {
      label: step.label,
      value: step.reached,
      note: step.kind === "applied" ? undefined : `${share}% of applied`,
      details: before ? [`${Math.round((step.reached / before) * 100)}% of those at ${data.funnel[index - 1]!.label}`] : [],
    };
  });
  const noActivity = headline.applications === 0 && headline.hires === 0 && headline.active === 0;

  return (
    <div className={dimmed ? "analytics-body dimmed" : "analytics-body"} aria-busy={dimmed}>
      <div className="stat-row">
        <StatTile label="Applications" value={formatNumber(headline.applications)}
          change={periodChange(headline.applications, headline.applications_previous, true)}
          trend={weeks.map((week) => week.applications)} />
        <StatTile label="Hires" value={formatNumber(headline.hires)}
          change={periodChange(headline.hires, headline.hires_previous, true)}
          trend={weeks.map((week) => week.hires)} />
        <StatTile label="Median time to hire" value={headline.median_days_to_hire === null ? "—" : days(Math.round(headline.median_days_to_hire))}
          detail={headline.median_days_to_hire === null ? `No hires in the ${periodLabel}` : "From applying to the hire decision"} />
        <StatTile label="Offer acceptance" value={headline.offer_acceptance_pct === null ? "—" : `${formatNumber(headline.offer_acceptance_pct)}%`}
          detail={headline.offers_decided ? `${headline.offers_decided} offer${headline.offers_decided === 1 ? "" : "s"} decided` : "No offers decided yet"} />
        <StatTile label="In the pipeline" value={formatNumber(headline.active)}
          detail={<>{headline.stalled ? <><strong>{headline.stalled}</strong> waiting over {data.stalled_after_days} days · </> : null}{headline.open_jobs} open job{headline.open_jobs === 1 ? "" : "s"}</>} />
      </div>

      {noActivity ? (
        <EmptyState icon="chart" title="No hiring activity yet" description={`Nothing happened in the ${periodLabel} for this selection. Try a longer period or all jobs.`} />
      ) : (
        <div className="chart-grid">
          <ChartCard wide title="Applications, interviews, hires and rejections by week"
            subtitle={`The ${periodLabel}, week by week. Interviews count those scheduled for the week and not cancelled.`}
            table={{ columns: ["Week of", "Applications", "Interviews", "Hires", "Rejected"],
              rows: weeks.map((week) => [shortDate(week.week_start), week.applications, week.interviews, week.hires, week.rejections]) }}>
            {/* Series order is the palette's fixed order, so each keeps its colour. */}
            <ColumnChart categories={weeks.map((week) => week.week_start)} formatCategory={shortDate} series={[
              { name: "Applications", values: weeks.map((week) => week.applications) },
              { name: "Interviews", values: weeks.map((week) => week.interviews) },
              { name: "Hires", values: weeks.map((week) => week.hires) },
              { name: "Rejected", values: weeks.map((week) => week.rejections) },
            ]} />
          </ChartCard>

          <ChartCard title="Hiring funnel" subtitle={`How far people who applied in the ${periodLabel} have got`}
            table={{ columns: ["Stage", "Reached", "Share of applied"], rows: funnelBars.map((bar) => [bar.label, bar.value, applied ? `${Math.round((bar.value / applied) * 100)}%` : "—"]) }}>
            <BarList bars={funnelBars} />
          </ChartCard>

          <ChartCard title="Where people are now" subtitle="Everyone still in process, by stage"
            table={{ columns: ["Stage", "People", "Average days there"], rows: data.stages_now.map((stage) => [stage.label, stage.applications, Math.round(stage.avg_days)]) }}>
            <BarList empty="Nobody is in process right now." bars={data.stages_now.map((stage) => ({
              label: stage.label, value: stage.applications, details: [`${days(Math.round(stage.avg_days))} there on average`],
            }))} />
          </ChartCard>

          <ChartCard title="Time in each stage" subtitle={`Average days; over ${data.stalled_after_days} days is highlighted`}
            table={{ columns: ["Stage", "Average days", "Median days", "Times entered"], rows: data.time_in_stage.map((stage) => [stage.label, Math.round(stage.avg_days * 10) / 10, Math.round(stage.median_days * 10) / 10, stage.entries]) }}>
            <BarList emphasisMode unit={(value) => days(Math.round(value * 10) / 10)} bars={data.time_in_stage.map((stage) => ({
              label: stage.label, value: stage.avg_days, emphasis: stage.avg_days > data.stalled_after_days,
              note: stage.avg_days > data.stalled_after_days ? "slow" : undefined,
              details: [`Median ${days(Math.round(stage.median_days * 10) / 10)}`, `${stage.entries} time${stage.entries === 1 ? "" : "s"} entered`],
            }))} />
          </ChartCard>

          <ChartCard title="Where applicants come from" subtitle={`Applications in the ${periodLabel}, and how far they got`}
            table={{ columns: ["Source", "Applications", "Interviewed", "Hired", "Not progressed"], rows: data.sources.map((source) => [source.source, source.applications, source.interviewed ?? 0, source.hires, source.rejected]) }}>
            <BarList bars={data.sources.map((source) => ({
              label: source.source, value: source.applications,
              note: source.hires ? `${source.hires} hired` : undefined,
              details: [`${source.interviewed ?? 0} interviewed · ${source.hires} hired · ${source.rejected} not progressed`,
                `${source.applications ? Math.round(((source.interviewed ?? 0) / source.applications) * 100) : 0}% reached interview`],
            }))} />
          </ChartCard>

          <ChartCard title="Links and campaigns" subtitle={`Applications in the ${periodLabel} through a tracking link or a campaign tag`}
            table={{ columns: ["Link or campaign", "Source", "Applications", "Interviewed", "Hired"], rows: (data.campaigns ?? []).map((row) => [row.campaign, row.source, row.applications, row.interviewed, row.hires]) }}>
            <BarList empty="None in this period. Make a tracking link from a job's Careers site tab to see which posts bring applicants."
              bars={(data.campaigns ?? []).map((row) => ({
                label: row.campaign, value: row.applications,
                note: row.hires ? `${row.hires} hired` : undefined,
                details: [`${row.source}${row.tracking_link ? " · tracking link" : " · campaign tag"}`, `${row.interviewed} interviewed · ${row.hires} hired`],
              }))} />
          </ChartCard>

          <ChartCard title="Why people leave the process" subtitle={`Rejections and withdrawals in the ${periodLabel}, by reason`}
            table={{ columns: ["Reason", "People"], rows: data.rejections.map((row) => [row.reason, row.count]) }}>
            <BarList empty="Nobody left the process in this period." bars={data.rejections.map((row) => ({ label: row.reason, value: row.count }))} />
          </ChartCard>
        </div>
      )}

      <section className="chart-card wide analytics-jobs" aria-label="Open jobs">
        <header className="chart-card-head"><div><h3>Open jobs</h3><p>Where each role stands, busiest first</p></div></header>
        {data.jobs.length ? (
          <div className="table-scroll">
            <table className="chart-table">
              <thead><tr><th>Job</th><th>In process</th><th>New ({periodLabel})</th><th>Hired</th><th>Waiting over {data.stalled_after_days} days</th><th>Open for</th></tr></thead>
              <tbody>{data.jobs.map((job) => (
                <tr key={job.job_id}>
                  <td><Link to={`/jobs/${job.job_id}`}>{job.title}</Link> <span className="ref-code">{job.reference}</span></td>
                  <td>{job.active}</td><td>{job.new_applications}</td><td>{job.hires}</td>
                  <td>{job.stalled ? <span className="stalled-count"><Icon name="warning" size={16}/><span className="sr-only">Stalled: </span> {job.stalled}</span> : 0}</td>
                  <td>{job.days_open === null ? "—" : days(job.days_open)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        ) : <p className="chart-empty">No open jobs.</p>}
      </section>
    </div>
  );
}

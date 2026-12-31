/**
 * Overview: what needs the signed-in person today.
 *
 * Four numbers lead: the team's week for people who run hiring, or the
 * person's own work for an interviewer. Below, the work waiting on them, one
 * kind at a time (mentions, feedback owed, people waiting), beside a rail with
 * the week's interviews by day and profiles to check. Open jobs close the
 * page, each with a bar showing how far along its people are.
 *
 * Each part shows only what this person can act on: an interviewer does not
 * move candidates or confirm profiles, so neither list is offered to them.
 */

import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, request, type SearchResults } from "../api/client";
import type { components } from "../api/schema";
import { useAuth } from "../auth";
import { useLoad } from "../load";
import { StatTile } from "../components/charts";
import { periodChange } from "../components/AnalyticsDashboard";
import { Avatar, ErrorState, Icon, PageHeading, Skeleton } from "../components/ui";
import { RoleWorkspacePanel } from "../components/RoleWorkspacePanel";
import { FollowUps } from "../components/FollowUps";
import { AwaitingMyApproval, OffersAwaitingMyApproval } from "../components/RequisitionApproval";
import { SetupChecklist } from "../components/SetupChecklist";
import { PinnedViews } from "../components/WorkspaceViews";
import "../recruiter-workspace.css";
import { useBlindReview } from "../blind";
import { useLiveUpdates } from "../live";
import { safeHref } from "../safeHref";

export type WorkspaceOverview = components["schemas"]["WorkspaceOverview"];
type JobPipeline = components["schemas"]["JobPipeline"];
export const overviewApi = { load: () => request<WorkspaceOverview>("/overview") };

/** "Today, 14:00", "Tomorrow, 09:30", or "Wed 23 Sep, 16:00". */
export function whenLabel(iso: string, now = new Date()): string {
  const at = new Date(iso);
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return `${dayLabel(iso, now)}, ${time}`;
}

/** "Today", "Tomorrow", or "Wed 23 Sep". */
function dayLabel(iso: string, now = new Date()): string {
  const at = new Date(iso);
  const days = Math.round((new Date(at.toDateString()).getTime() - new Date(now.toDateString()).getTime()) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  return at.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

function ago(iso: string): string {
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

const plural = (count: number, word: string, many = `${word}s`) => `${count.toLocaleString()} ${count === 1 ? word : many}`;


export function Dashboard() {
  const { identity } = useAuth();
  // Interviewers give feedback; they do not move people or confirm profiles.
  const interviewer = identity?.role === "interviewer";
  const personalWorkspace = interviewer || identity?.role === "limited";
  const overview = useLoad(overviewApi.load, "Could not load what needs you today.");
  useLiveUpdates(() => true, () => overview.retry(), 5000);
  const review = useLoad<SearchResults>(() => api.searchCandidates({ unreviewed_only: true, limit: 4 }),
    "Could not load profiles to review.", { enabled: overview.data?.can_review_candidates === true });
  const canCreate = identity && ["owner", "admin", "recruiter"].includes(identity.role);
  const date = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long" }).format(new Date());

  return <div className="page dashboard">
    <PageHeading title="Hiring overview"
      description={date}
      actions={canCreate && <Link className="button" to="/jobs/new"><Icon name="plus" size={16}/>Create a job</Link>}/>
    {/* Staff have the menu and the button above; the strip is where an interviewer or employee starts. */}
    {identity && personalWorkspace && <RoleWorkspacePanel role={identity.role} />}
    <SetupChecklist />

    {overview.error && <ErrorState message={overview.error} onRetry={overview.retry} />}
    {!overview.data && !overview.error && <OverviewSkeleton />}
    <PinnedViews />
    {overview.data && !personalWorkspace && <ThisWeekRow data={overview.data} />}
    {/* Feedback owed is in Needs your attention and replies are counted on Inbox in the menu,
        so the one shortcut left is to the interviews still to book. */}
    {overview.data?.can_schedule_interviews && !interviewer && <nav className="work-queue" aria-label="Your work queue">
      <Link to="/interviews?view=unscheduled"><Icon name="calendar" size={20}/><span>Interviews to schedule</span></Link>
    </nav>}

    {/* Each of these shows only when it has something for this person. */}
    <FollowUps />
    <AwaitingMyApproval />
    <OffersAwaitingMyApproval />

    {overview.data && <div className="overview-grid">
      <section className="panel overview-attention" aria-labelledby="attention-title">
        <header className="panel-head"><div><h2 id="attention-title">Needs your attention</h2>
          <p>{personalWorkspace ? "Feedback you owe, and notes that mention you." : "What you can move on now."}</p></div></header>
        {overview.data && <Attention data={overview.data} showWaiting={overview.data.can_review_candidates} />}
      </section>
      <div className="overview-rail">
        <section className="panel overview-upcoming" id="coming-up" aria-labelledby="upcoming-title">
          <header className="panel-head"><div><h2 id="upcoming-title">Coming up</h2><p>Interviews in the next 7 days.</p></div></header>
          {overview.data && <Upcoming data={overview.data} />}
        </section>
        {/* Only while there is something to check: an "All checked" box is one more thing to read. */}
        {overview.data?.can_review_candidates && (review.error || !review.data || review.data.total > 0)
          && <ReviewPanel review={review.data} error={review.error} retry={review.retry} />}
      </div>
    </div>}

    {/* An interviewer's own week is already above: feedback and mentions in Needs your attention,
        interviews in Coming up. A row of the same numbers again would only repeat it. */}
    {overview.data && <OpenJobs data={overview.data} canCreate={!!canCreate} />}
  </div>;
}

function OverviewSkeleton() {
  return <div className="overview-loading" role="status">
    <span className="sr-only">Getting what needs you today…</span>
    <div className="overview-loading-stats" aria-hidden="true">{[0, 1, 2, 3].map(item => <span key={item} />)}</div>
    <div className="overview-loading-rows" aria-hidden="true">{[0, 1, 2].map(item => <span key={item} />)}</div>
  </div>;
}

function ThisWeekRow({ data }: { data: WorkspaceOverview }) {
  const week = data.this_week;
  // The people behind the count, not every candidate there is.
  const weekAgo = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 19) + "Z";
  return (
    <div className="stat-row overview-stats" aria-label="This week">
      <Link to={`/candidates?since=${encodeURIComponent(weekAgo)}`} className="stat-link">
        <StatTile label="New applications" value={week.applications.toLocaleString()}
          change={weekChange(week.applications, week.applications_previous)}
          detail="In the last 7 days" />
      </Link>
      <a href="#coming-up" className="stat-link">
        <StatTile label="Interviews coming up" value={week.interviews_upcoming.toLocaleString()}
          detail={week.interviews_mine ? `Next 7 days · ${week.interviews_mine.toLocaleString()} with you on the panel` : "In the next 7 days"} />
      </a>
      <Link to="/reports?view=detailed&report=waiting" className="stat-link">
        <StatTile label={`Waiting over ${data.stalled_after_days} days`} value={week.waiting.toLocaleString()}
          detail={week.waiting ? "In one stage, without a move" : "Nobody is stuck"} />
      </Link>
      <Link to="/reports" className="stat-link">
        <StatTile label="Hires this month" value={week.hires_this_month.toLocaleString()}
          detail={week.offers_out ? `${plural(week.offers_out, "offer")} out` : "No offers out"} />
      </Link>
    </div>
  );
}

/** Against last week. A percentage only means something with enough people
 * behind it: "100% fewer" for 3 against 0 reads as an alarm, so small numbers
 * are said as counts, in a neutral tone. */
function weekChange(current: number, previous: number) {
  const change = periodChange(current, previous, true);
  if (current === previous) return { ...change, text: "same as last week" };
  if (Math.max(current, previous) < 10) {
    return { ...change, good: null, text: current === 0 ? `none yet · ${previous} last week`
      : previous === 0 ? "none last week" : `${previous} last week` };
  }
  if (previous === 0) return { ...change, text: "up from none last week" };
  const percent = Math.abs(Math.round(((current - previous) / previous) * 100));
  return { ...change, text: `${percent}% ${current > previous ? "more" : "fewer"} than last week` };
}

type AttentionTab = "mentions" | "feedback" | "decide" | "offer" | "new" | "close" | "waiting";
type NextStep = components["schemas"]["NextStep"];

/** The next move on each kind of step, and where it is made. */
const STEPS: Record<NextStep["kind"], { label: string; detail: (since: string) => string; action: string; to: (step: NextStep) => string }> = {
  decide: { label: "Ready to decide", detail: since => `all feedback in ${ago(since)}`, action: "Debrief",
    to: step => `/applications/${step.application_id}/debrief` },
  offer: { label: "Offers to send", detail: since => `approved ${ago(since)}`, action: "Send the offer",
    to: step => `/candidates/${step.candidate_id}?tab=applications&application=${step.application_id}` },
  new: { label: "New to review", detail: since => `applied ${ago(since)}`, action: "Review",
    to: step => `/candidates/${step.candidate_id}?tab=screening&job=${encodeURIComponent(step.job_id)}` },
};

function Attention({ data, showWaiting }: { data: WorkspaceOverview; showWaiting: boolean }) {
  const blind = useBlindReview();
  const [params, setParams] = useSearchParams();
  const mentions = data.mentions ?? [];
  const steps = (kind: NextStep["kind"]) => (data.next_steps ?? []).filter(step => step.kind === kind);
  const stepTab = (kind: NextStep["kind"]) => [kind, STEPS[kind].label, data.next_steps_total?.[kind] ?? 0, steps(kind).length];
  const tabs = ([
    ["mentions", "Mentioned you", data.mentions_total ?? 0, mentions.length],
    ["feedback", "Feedback you owe", data.feedback_due_total, data.feedback_due.length],
    stepTab("decide"), stepTab("offer"), stepTab("new"),
    ["close", "Jobs to close", data.filled_jobs?.length ?? 0, data.filled_jobs?.length ?? 0],
    ...(showWaiting ? [["waiting", "Waiting longest", data.waiting_total, data.waiting.length]] : []),
  ] as [AttentionTab, string, number, number][]).filter(([, , , shown]) => shown > 0);
  const chosen = params.get("attention");
  const setChosen = (value: AttentionTab) => setParams(previous => { const next = new URLSearchParams(previous); next.set("attention", value); return next; });
  const tab = tabs.find(([id]) => id === chosen)?.[0] ?? tabs[0]?.[0];

  if (!tab) {
    // Follow-ups and approvals have panels of their own above, so this speaks only for itself.
    return <div className="caught-up"><span><Icon name="check" size={24}/></span><strong>Nothing waiting here</strong>
      <p>{showWaiting ? `No feedback owed, nobody new to review, and nobody has waited over ${data.stalled_after_days} days.` : "No feedback owed, and no new mentions."}</p></div>;
  }
  return <>
    {tabs.length > 1 && (
      <div className="segmented attention-tabs" role="group" aria-label="What needs you">
        {tabs.map(([id, label, total]) => (
          <button key={id} type="button" aria-pressed={tab === id} className={tab === id ? "active" : ""} onClick={() => setChosen(id)}>
            {label} <span className="seg-count">{total}</span>
          </button>
        ))}
      </div>
    )}
    {tab === "mentions" && (
      <div className="attention-group">
        {tabs.length === 1 && <h3>Mentioned you <span className="count-pill">{data.mentions_total}</span></h3>}
        <ul className="attention-list" data-candidate-list="Mentioned you">
          {mentions.map((item) => (
            <li key={item.note_id}>
              <Avatar name={item.author_name ?? "Someone"} />
              <div className="grow"><strong>{item.author_name ?? "Someone"} · {blind.name(item.candidate_id, item.candidate_name)}</strong>
                <span className="mention-excerpt">{item.excerpt} · {ago(item.created_at)}</span></div>
              <Link className="button secondary" to={`/candidates/${item.candidate_id}?tab=notes`}>Read note</Link>
            </li>
          ))}
        </ul>
        {(data.mentions_total ?? 0) > mentions.length && <p className="muted attention-more">and {(data.mentions_total ?? 0) - mentions.length} more in the last two weeks</p>}
      </div>
    )}
    {tab === "feedback" && (
      <div className="attention-group">
        {tabs.length === 1 && <h3>Feedback you owe <span className="count-pill">{data.feedback_due_total}</span></h3>}
        <ul className="attention-list" data-candidate-list="Feedback you owe">
          {data.feedback_due.map((item) => (
            <li key={item.interview_id}>
              <Avatar name={blind.hidden(item.candidate_id) ? "?" : item.candidate_name} />
              <div className="grow"><strong>{blind.name(item.candidate_id, item.candidate_name)}</strong>{" "}<span>{item.title} · {item.job_title} · {ago(item.held_at)}</span></div>
              <Link className="button secondary" to={`/candidates/${item.candidate_id}?tab=interviews&interview=${item.interview_id}`}>Give feedback</Link>
            </li>
          ))}
        </ul>
        {data.feedback_due_total > data.feedback_due.length && <p className="muted attention-more"><Link to="/interviews?view=feedback">and {data.feedback_due_total - data.feedback_due.length} more, oldest last</Link></p>}
      </div>
    )}
    {(tab === "decide" || tab === "offer" || tab === "new") && (
      <div className="attention-group">
        {tabs.length === 1 && <h3>{STEPS[tab].label} <span className="count-pill">{data.next_steps_total?.[tab] ?? 0}</span></h3>}
        <ul className="attention-list" data-candidate-list={STEPS[tab].label}>
          {steps(tab).map((step) => (
            <li key={step.application_id}>
              <Avatar name={blind.hidden(step.candidate_id) ? "?" : step.candidate_name} />
              <div className="grow"><strong>{blind.name(step.candidate_id, step.candidate_name)}</strong>{" "}<span>{step.job_title} · {STEPS[tab].detail(step.since)}</span></div>
              <Link className="button secondary" to={STEPS[tab].to(step)}>{STEPS[tab].action}</Link>
            </li>
          ))}
        </ul>
        {(data.next_steps_total?.[tab] ?? 0) > steps(tab).length && <p className="muted attention-more">and {(data.next_steps_total?.[tab] ?? 0) - steps(tab).length} more, on <Link to="/jobs">your jobs</Link></p>}
      </div>
    )}
    {tab === "close" && (
      <div className="attention-group">
        {tabs.length === 1 && <h3>Jobs to close <span className="count-pill">{data.filled_jobs?.length ?? 0}</span></h3>}
        <ul className="attention-list">
          {(data.filled_jobs ?? []).map((job) => (
            <li key={job.job_id}>
              <div className="grow"><Link className="attention-name" to={`/jobs/${job.job_id}`}>{job.title}</Link>{" "}
                <span>{job.hires} of {job.openings} filled{job.still_in ? ` · ${job.still_in} ${job.still_in === 1 ? "person" : "people"} still in it` : ""}</span></div>
              <Link className="button secondary" to={`/jobs/${job.job_id}/settings`}>Close the job</Link>
            </li>
          ))}
        </ul>
      </div>
    )}
    {tab === "waiting" && (
      <div className="attention-group">
        {tabs.length === 1 && <h3>Waiting longest <span className="count-pill">{data.waiting_total}</span></h3>}
        <ul className="attention-list" data-candidate-list="Waiting longest">
          {data.waiting.map((item) => (
            <li key={item.application_id}>
              <Avatar name={blind.hidden(item.candidate_id) ? "?" : item.candidate_name} />
              <div className="grow"><Link className="attention-name" to={`/candidates/${item.candidate_id}?tab=applications`}>{blind.name(item.candidate_id, item.candidate_name)}</Link>
                <span>{item.stage_name} · {item.job_title}</span></div>
              <span className="waiting-days"><strong>{item.days_waiting}</strong> days</span>
              <Link className="button secondary" to={`/candidates/${item.candidate_id}?tab=screening&job=${encodeURIComponent(item.job_id)}`}>Review</Link>
            </li>
          ))}
        </ul>
        {data.waiting_total > data.waiting.length && <Link className="text-link attention-more" to="/reports?view=detailed&report=waiting">See all {data.waiting_total} in Reports <Icon name="arrow" size={16}/></Link>}
      </div>
    )}
  </>;
}

function Upcoming({ data }: { data: WorkspaceOverview }) {
  const blind = useBlindReview();
  if (!data.upcoming.length) {
    return <div className="caught-up"><span><Icon name="calendar" size={24}/></span><strong>A clear week</strong><p>No interviews in the next 7 days.</p></div>;
  }
  // By day, so the week reads as an agenda.
  const days: [string, WorkspaceOverview["upcoming"]][] = [];
  for (const item of data.upcoming) {
    const day = dayLabel(item.starts_at);
    const last = days[days.length - 1];
    if (last && last[0] === day) last[1].push(item); else days.push([day, [item]]);
  }
  return <>
    {days.map(([day, items]) => (
      <div className="agenda-day" key={day}>
        <h3>{day}</h3>
        <ol className="upcoming-list" data-candidate-list="Coming up">
          {items.map((item) => (
            <li key={item.interview_id} className={item.mine ? "mine" : undefined}>
              <span className="upcoming-when">{new Date(item.starts_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}{item.ends_at && <small>&ndash; {new Date(item.ends_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}</small>}</span>
              <div className="grow">
                <Link to={`/candidates/${item.candidate_id}?tab=interviews`}><strong>{blind.name(item.candidate_id, item.candidate_name)}</strong></Link>
                <span>{item.title} · {item.job_title}</span>
                {item.mine && <span className="mine-badge">You’re on this</span>}
              </div>
              {item.video_url && <a className="button secondary" href={safeHref(item.video_url)} target="_blank" rel="noreferrer noopener">Join</a>}
            </li>
          ))}
        </ol>
      </div>
    ))}
    {data.upcoming_total > data.upcoming.length && <p className="muted attention-more"><Link to="/interviews">and {data.upcoming_total - data.upcoming.length} more this week</Link></p>}
  </>;
}

const STAGE_GROUPS = [
  ["new", "New"],
  ["screening", "Screening"],
  ["interview", "Interview"],
  ["offer", "Offer"],
] as const;

/** Where a job's active applications are, left to right as they progress. */
function PipelineBar({ job }: { job: JobPipeline }) {
  const total = job.active;
  const summary = STAGE_GROUPS.map(([key, label]) => `${label} ${job.stages[key]}`).join(", ");
  if (!total) return <span className="pipeline-empty">No one in process yet</span>;
  return (
    <span className="pipeline-bar" role="img" aria-label={`${job.title}: ${summary}`}>
      {STAGE_GROUPS.map(([key, label], index) => job.stages[key] > 0 && (
        <span key={key} className={`pipeline-segment stage-${index + 1}`} style={{ flexGrow: job.stages[key] }}
          data-tip={`${label}: ${plural(job.stages[key], "person", "people")}`} />
      ))}
    </span>
  );
}

function OpenJobs({ data, canCreate }: { data: WorkspaceOverview; canCreate: boolean }) {
  const jobs = data.pipelines ?? [];
  const [query, setQuery] = useState("");
  const [priority, setPriority] = useState("active");
  const visibleJobs = jobs.filter(job => `${job.title} ${job.reference}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
    .sort((a, b) => priority === "waiting" ? b.stalled - a.stalled || b.active - a.active
      : priority === "new" ? b.new_this_week - a.new_this_week || b.active - a.active : b.active - a.active);
  const total = data.open_jobs_total ?? jobs.length;
  return (
    <section className="panel overview-jobs" aria-labelledby="open-jobs-title">
      <header className="panel-head"><div><h2 id="open-jobs-title">Your open jobs <span className="count-pill">{total}</span></h2>
        <p>Where each job's candidates are.</p></div>
        <Link className="text-link" to="/jobs">View all jobs <Icon name="arrow" size={16}/></Link></header>
      {jobs.length ? <>
        {/* Finding and sorting help once there are more jobs than fit at a glance. */}
        {total > 5 && <div className="recruiter-filters overview-job-filters">
          <label className="recruiter-search">Find an open job
            <input type="search" placeholder="Job title or reference" value={query} onChange={event => setQuery(event.target.value)} />
          </label>
          <label>Prioritize
            <select value={priority} onChange={event => setPriority(event.target.value)}>
              <option value="active">Most active candidates</option>
              <option value="waiting">Most stalled candidates</option>
              <option value="new">Most new applications</option>
            </select>
          </label>
        </div>}
        {!visibleJobs.length && <p className="recruiter-no-results">No matching jobs in this overview. <button className="link" onClick={() => setQuery("")}>Clear search</button> or <Link to="/jobs">view all jobs</Link>.</p>}
        <ul className="pipeline-legend" aria-label="Pipeline stages">
          {STAGE_GROUPS.map(([key, label], index) => <li key={key}><span className={`legend-swatch stage-${index + 1}`} />{label}</li>)}
        </ul>
        <ul className="pipeline-list">
          {visibleJobs.map((job) => (
            <li key={job.job_id}>
              <Link to={`/jobs/${job.job_id}`} className="pipeline-row">
                <span className="pipeline-job"><strong>{job.title}</strong>
                  <span>{job.reference} · {job.is_confidential ? "Confidential" : job.is_published ? "On careers site" : "Internal"}</span></span>
                <PipelineBar job={job} />
                <span className="pipeline-figures">
                  <span><strong>{job.active}</strong> active</span>
                  <span><strong>{job.new_this_week}</strong> new this week</span>
                  <span className={job.stalled ? "stalled" : undefined} title={`In one stage over ${data.stalled_after_days} days`}><strong>{job.stalled}</strong> stalled</span>
                </span>
                <Icon name="chevron" size={16}/>
              </Link>
            </li>
          ))}
        </ul>
        {total > jobs.length && <div className="panel-foot"><span>Showing {jobs.length} of {total} open jobs</span></div>}
      </> : (
        <div className="caught-up"><span><Icon name="jobs" size={24}/></span><strong>No open jobs</strong>
          <p>{canCreate ? "Open a job to start building a pipeline."
            : "You will see a job here once a recruiter or administrator adds you to its hiring team."}</p>
          <Link className="button secondary" to={canCreate ? "/jobs/new" : "/jobs"}>{canCreate ? "Create a job" : "View jobs"}</Link></div>
      )}
    </section>
  );
}

function ReviewPanel({ review, error, retry }: { review: SearchResults | null; error: string; retry: () => void }) {
  return (
    <section className="panel review-panel" aria-labelledby="review-title">
      <header className="panel-head"><div><h2 id="review-title">Profiles to review {!!review?.total && <span className="count-pill">{review.total}</span>}</h2>
        <p>Details read from resumes, to check before they inform a decision.</p></div></header>
      {error && <ErrorState message={error} onRetry={retry} />}
      {!review && !error && <Skeleton label="Loading profiles to review…" shape="text" count={4} />}
      {review && (review.hits.length
        ? <><div className="review-people">{review.hits.map((person) => <Link to={`/candidates/${person.candidate_id}`} key={person.candidate_id}><Avatar name={person.name ?? "Candidate"}/><div><strong>{person.name ?? "Unnamed candidate"}</strong>{" "}<span>{plural(person.unreviewed, "detail")} to check</span></div><Icon name="chevron" size={16}/></Link>)}</div>
          <Link className="text-link review-all" to="/candidates?review=true">Review all <Icon name="arrow" size={16}/></Link></>
        : <div className="caught-up compact"><span><Icon name="check" size={20}/></span><strong>All checked</strong><p>No profiles need review right now.</p></div>)}
    </section>
  );
}

/**
 * Interviews: every interview the person can see, one view at a time.
 *
 * Overview shows the next few and the latest feedback owed; this is the whole
 * of each. The view, whose interviews and the job live in the address, so
 * Overview's "and 103 more" links straight to the right list.
 */
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, errorMessage, type JobSummary } from "../api/client";
import { interviewListApi, type InterviewList, type InterviewListItem, type InterviewView } from "../api/interviewList";
import { useAuth } from "../auth";
import { Avatar, EmptyState, ErrorState, Icon, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { useBlindReview } from "../blind";
import { useLiveUpdates } from "../live";
import { safeHref } from "../safeHref";

const PAGE = 25;

const VIEWS: { id: InterviewView; label: string; empty: [string, string] }[] = [
  { id: "upcoming", label: "Now & next", empty: ["Nothing booked", "No interviews are scheduled from now on. Book one from a candidate's profile, under Interviews."] },
  { id: "feedback", label: "Feedback you owe", empty: ["All caught up", "You have sent a scorecard for every interview you sat on."] },
  { id: "past", label: "Held", empty: ["None yet", "Interviews show here once their time has passed."] },
  { id: "unscheduled", label: "To schedule", empty: ["Nothing waiting", "Every interview has a time."] },
];

/** "Today", "Tomorrow", or "Wed 23 Sep 2026". */
function dayLabel(iso: string, now = new Date()): string {
  const at = new Date(iso);
  const days = Math.round((new Date(at.toDateString()).getTime() - new Date(now.toDateString()).getTime()) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days === -1) return "Yesterday";
  return at.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

function hours(item: InterviewListItem): string {
  if (!item.starts_at) return "No time yet";
  const time = (value: string) => new Date(value).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return item.ends_at ? `${time(item.starts_at)} – ${time(item.ends_at)}` : time(item.starts_at);
}

const STATUS_WORDS: Record<string, string> = {
  scheduled: "Scheduled", rescheduled: "Rescheduled", completed: "Completed",
  cancelled: "Cancelled", no_show: "No-show", unscheduled: "To schedule",
};

function Row({ item, view, now }: { item: InterviewListItem; view: InterviewView; now: number }) {
  const blind = useBlindReview();
  const profile = `/candidates/${item.candidate_id}?tab=interviews`;
  const interviewers = item.panel.filter((seat) => seat.role !== "organizer");
  const sent = interviewers.filter((seat) => seat.submitted).length;
  const startsAt = item.starts_at ? Date.parse(item.starts_at) : NaN;
  const endsAt = item.ends_at ? Date.parse(item.ends_at) : startsAt + 3_600_000;
  const inProgress = view === "upcoming" && ["scheduled", "rescheduled"].includes(item.status)
    && startsAt <= now && now <= endsAt;
  return <li className="interview-row">
    <span className="interview-when">{hours(item)}</span>
    <Avatar name={blind.hidden(item.candidate_id) ? "?" : item.candidate_name} />
    <div className="grow">
      <Link to={`/candidates/${item.candidate_id}?tab=interviews`}><strong>{blind.name(item.candidate_id, item.candidate_name)}</strong></Link>
      <span>{item.title} · {item.job_title}</span>
      {item.panel.length > 0 && <span className="interview-panel" aria-label="Panel">
        {item.panel.map((seat) => <span key={seat.user_id} className={seat.submitted ? "seat sent" : "seat"}
          title={seat.role === "organizer" ? "Organizer" : seat.submitted ? "Scorecard sent" : "Scorecard not sent yet"}>
          {seat.name}{seat.role === "organizer" ? " (organizer)" : seat.role === "shadow" ? " (shadow)" : ""}{seat.submitted && <><Icon name="check" size={16}/><span className="sr-only"> (feedback submitted)</span></>}
        </span>)}
      </span>}
    </div>
    <div className="interview-side">
      {inProgress && <StatusBadge value="in_progress" />}
      {view !== "upcoming" && view !== "feedback" && <StatusBadge value={view === "past" && (item.status === "scheduled" || item.status === "rescheduled") ? "Held" : STATUS_WORDS[item.status] ?? item.status} />}
      {view === "past" && interviewers.length > 0 && <span className="muted">{sent} of {interviewers.length} scorecards in</span>}
      {item.location && view === "upcoming" && <span className="muted">{item.location}</span>}
      {item.mine && item.starts_at && ["scheduled", "rescheduled", "completed"].includes(item.status) &&
        <Link className={inProgress ? "button" : "button secondary"} to={`/interviews/${item.interview_id}/notes`}>Take notes</Link>}
      {item.feedback_owed
        ? <Link className="button secondary" to={`${profile}&interview=${item.interview_id}`}>Give feedback</Link>
        : view === "upcoming" && item.video_url
          ? <a className="button secondary" href={safeHref(item.video_url)} target="_blank" rel="noreferrer">Join</a>
          : <Link className="text-link" to={profile}>Open <Icon name="chevron" size={16} /></Link>}
    </div>
  </li>;
}

/** Group rows under their day, keeping the server's order. */
function byDay(items: InterviewListItem[]): [string, InterviewListItem[]][] {
  const groups: [string, InterviewListItem[]][] = [];
  for (const item of items) {
    const label = item.starts_at ? dayLabel(item.starts_at) : "No time yet";
    const last = groups[groups.length - 1];
    if (last && last[0] === label) last[1].push(item);
    else groups.push([label, [item]]);
  }
  return groups;
}

export function InterviewsPage() {
  const { identity } = useAuth();
  const [params, setParams] = useSearchParams();
  const view = (VIEWS.find((item) => item.id === params.get("view"))?.id ?? "upcoming") as InterviewView;
  // Interviewers start on their own; the people who run hiring on everyone's.
  const everyoneFirst = identity ? ["owner", "admin", "recruiter"].includes(identity.role) : false;
  const who = (params.get("who") ?? (everyoneFirst ? "everyone" : "mine")) as "mine" | "everyone";
  const job = params.get("job") ?? "";
  const offset = Math.max(0, Number(params.get("page") ?? "1") - 1) * PAGE;
  const [data, setData] = useState<InterviewList | null>(null);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useLiveUpdates((event) => event.kind === "interview" || event.kind === "feedback", () => setAttempt((n) => n + 1));
  const now = Date.now();

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === "visible") setAttempt((n) => n + 1); };
    const timer = window.setInterval(refresh, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", refresh); };
  }, []);

  const set = (change: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(change)) {
      if (value) next.set(key, value); else next.delete(key);
    }
    if (!("page" in change)) next.delete("page");
    setParams(next, { replace: true });
  };

  useEffect(() => { api.jobs().then(setJobs).catch(() => setJobs([])); }, []);
  useEffect(() => {
    let live = true;
    setError("");
    interviewListApi.list({ view, who, job: job || undefined, offset, limit: PAGE })
      .then((found) => { if (live) setData(found); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the interviews.")); });
    return () => { live = false; };
  }, [view, who, job, offset, attempt]);

  // Arriving with nothing coming up, open the first view that has something in
  // it rather than an empty page. Once only: choosing Now & next later stays put.
  const chose = useRef(false);
  useEffect(() => {
    if (chose.current || !data || data.view !== "upcoming") return;
    chose.current = true;
    if (params.get("view") || (data.counts.upcoming ?? 0) > 0) return;
    const busy = (["feedback", "unscheduled", "past"] as const).find((id) => (data.counts[id] ?? 0) > 0);
    if (busy) set({ view: busy });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const current = VIEWS.find((item) => item.id === view)!;
  const loading = !data || data.view !== view;
  const items = loading ? [] : data.items;

  return <div className="page interviews-page">
    <PageHeading eyebrow="WORKSPACE" title="Interviews" description="Interviews in progress, what is next, and the feedback you owe."
      actions={everyoneFirst ? <Link className="button secondary" to="/interviews/load"><Icon name="chart" size={16}/>Interviewer load</Link> : undefined} />
    <section className="panel">
      <div className="interviews-toolbar">
        <nav className="segmented" aria-label="Which interviews">
          {VIEWS.map((item) => <button key={item.id} type="button" aria-pressed={view === item.id}
            className={view === item.id ? "active" : ""} onClick={() => set({ view: item.id === "upcoming" ? null : item.id })}>
            {item.label}{data && <span className="seg-count">{data.counts[item.id] ?? 0}</span>}
          </button>)}
        </nav>
        <div className="interviews-filters">
          {view !== "feedback" && <div className="segmented small" role="group" aria-label="Whose interviews">
            {(["mine", "everyone"] as const).map((value) => <button key={value} type="button" aria-pressed={who === value}
              className={who === value ? "active" : ""} onClick={() => set({ who: value })}>{value === "mine" ? "Mine" : "Everyone"}</button>)}
          </div>}
          <label className="tag-filter">Job
            <select aria-label="Filter by job" value={job} onChange={(event) => set({ job: event.target.value || null })}>
              <option value="">Every job</option>
              {jobs.map((row) => <option key={row.job_id} value={row.job_id}>{row.title} · {row.reference}</option>)}
            </select>
          </label>
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!error && loading && <Skeleton label="Loading interviews…" shape="rows" count={4} />}
      {!error && !loading && items.length === 0 && <EmptyState icon="calendar" title={current.empty[0]} description={current.empty[1]} />}
      {!error && !loading && items.length > 0 && (view === "unscheduled"
        ? <ul className="interview-list" data-candidate-list={current.label}>{items.map((item) => <Row key={item.interview_id} item={item} view={view} now={now} />)}</ul>
        : byDay(items).map(([day, rows]) => <div key={day} className="interview-day">
          <h3>{day}</h3>
          <ul className="interview-list" data-candidate-list={current.label}>{rows.map((item) => <Row key={item.interview_id} item={item} view={view} now={now} />)}</ul>
        </div>))}

      {data && !loading && data.total > 0 && <div className="directory-footer">
        <span>{data.total > PAGE ? `${offset + 1}–${Math.min(offset + PAGE, data.total)} of ${data.total}` : `${data.total} interview${data.total === 1 ? "" : "s"}`}</span>
        {data.total > PAGE && <span className="pager">
          <button type="button" className="secondary" disabled={offset === 0} onClick={() => set({ page: String(offset / PAGE) })}>Previous</button>
          <button type="button" className="secondary" disabled={offset + PAGE >= data.total} onClick={() => set({ page: String(offset / PAGE + 2) })}>Next</button>
        </span>}
      </div>}
    </section>
  </div>;
}

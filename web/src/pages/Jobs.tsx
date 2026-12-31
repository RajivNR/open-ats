/**
 * Requisitions: the list, and a job's own page. Creating one is in NewJob.tsx.
 *
 * This is also the application's home screen, which until now said there was no
 * job list and told you to type a URL.
 *
 * Publishing is deliberately a separate act from opening. A requisition can be
 * open and worked internally without appearing on the careers site, which is
 * what a confidential search is.
 */

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useAuth } from "../auth";
import { EmptyState, ErrorState, Icon, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { Board } from "./Board";
import { SavedWorkspaceViews } from "../components/WorkspaceViews";
import { ApiError, api, errorMessage, type JobDetail, type JobSummary } from "../api/client";
import { jobFacts } from "../jobFacts";
import { FormattedTextEditor } from "../components/FormattedTextEditor";
import { FormattedText } from "../formatting";
import { JobQuestions } from "../components/ApplicationQuestions";
import { JobApprovalPanel, approvalsApi, type JobApproval } from "../components/RequisitionApproval";
import { TrackingLinks } from "../components/TrackingLinks";
import { JobApplications } from "../components/JobApplications";
import { JobDetailsForm, JobDetailsSummary } from "../components/JobFields";
import { JobStagesEditor } from "../components/HiringStages";
import { HiringTeam } from "../components/HiringTeam";
import { AttentionChips, JobHealthPanel, formatDay, jobTiming } from "../components/JobHealth";
import { JobCloseOut } from "../components/JobCloseOut";
import { SaveAsTemplate } from "./JobTemplates";
import { JobRediscover } from "../components/JobRediscover";
import { fillByLabel } from "../api/jobs";
import { formatDate } from "../dates";
import { CustomFieldsCard } from "../components/CustomFields";

const STATUS_LABEL: Record<string, string> = {
  draft: "Draft",
  pending_approval: "Awaiting approval",
  open: "Open",
  on_hold: "On hold",
  filled: "Filled",
  closed: "Closed",
  cancelled: "Cancelled",
};

/** Live on the public careers site: open, not confidential, with a published posting. */
function onCareersSite(job: JobSummary): boolean {
  return job.status === "open" && job.is_published && !job.is_confidential;
}

/**
 * The first reference after this one that no job uses: ENG-009 becomes ENG-010,
 * and a reference without a number gets one, so SALES becomes SALES-2.
 */
export function nextReference(reference: string, taken: Iterable<string>): string {
  const used = new Set(Array.from(taken, (ref) => ref.toLowerCase()));
  const [, stem, digits] = /^(.*?)(\d+)$/.exec(reference) ?? [];
  for (let n = digits ? Number(digits) + 1 : 2; n < 100_000; n++) {
    const next = digits ? `${stem ?? ""}${String(n).padStart(digits.length, "0")}` : `${reference}-${n}`;
    if (!used.has(next.toLowerCase())) return next;
  }
  return `${reference}-copy`;
}

/**
 * The first wording offered for a careers posting: the description, then the
 * requirements under a heading of their own, so neither is left off by default.
 */
export function postingDraft(job: Pick<JobDetail, "posting_body_md" | "description_md" | "requirements_md">): string {
  if (job.posting_body_md) return job.posting_body_md;
  const description = job.description_md?.trim() ?? "";
  const requirements = job.requirements_md?.trim() ?? "";
  if (!requirements) return description;
  const headed = /^#{1,3}\s/.test(requirements) ? requirements : `## What we're looking for\n\n${requirements}`;
  return description ? `${description}\n\n${headed}` : headed;
}

/** The careers site's address, for previewing what candidates see, or null while unknown. */
function useCareersSlug(): string | null {
  const { identity } = useAuth();
  const [careersSlug, setCareersSlug] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.organizations()
      .then(rows => { if (live) setCareersSlug(rows.find(m => m.org_id === identity?.org_id)?.org_slug ?? null); })
      .catch(() => { if (live) setCareersSlug(null); });
    return () => { live = false; };
  }, [identity?.org_id]);
  return careersSlug;
}

/** A starting shape for a posting, put in only when asked for. */
const POSTING_OUTLINE = "## About the role\n\nWhat the job is and why it matters.\n\n## What you'll do\n- \n\n## What we're looking for\n- \n";

export function JobList() {
  const { identity } = useAuth();
  const [params, setParams] = useSearchParams();
  const [jobs, setJobs] = useState<JobSummary[] | null>(null);
  const query = params.get("q") ?? "";
  const sort = params.get("sort") ?? "title";
  function changeView(changes: Record<string, string>) {
    setParams(previous => { const next = new URLSearchParams(previous); for (const [key, value] of Object.entries(changes)) { if (value && value !== "all" && !(key === "sort" && value === "title")) next.set(key, value); else next.delete(key); } return next; });
  }
  const setQuery = (q: string) => changeView({ q });
  const setSort = (sort: string) => changeView({ sort });
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const filter = params.get("status") ?? "all";
  const canCreate = identity && ["owner", "admin", "recruiter"].includes(identity.role);
  useEffect(() => {
    let live = true;
    setError(null);
    api.jobs().then(rows => { if (live) setJobs(rows); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load jobs.")); });
    return () => { live = false; };
  }, [version]);
  const careersSlug = useCareersSlug();
  const liveJobs = (jobs ?? []).filter(onCareersSite).length;
  const groups = [["all", "All jobs"], ["open", "Open"], ["attention", "Needs attention"], ["draft", "Drafts"], ["on_hold", "On hold"], ["closed", "Archived"]];
  const inGroup = (job: JobSummary, group: string) => group === "all"
    || (group === "attention" ? (job.attention?.length ?? 0) > 0
      : group === "closed" ? ["closed", "filled", "cancelled"].includes(job.status) : job.status === group);
  const orders: Record<string, (a: JobSummary, b: JobSummary) => number> = {
    applications: (a, b) => b.active_applications - a.active_applications,
    attention: (a, b) => (b.attention?.length ?? 0) - (a.attention?.length ?? 0),
    days_open: (a, b) => (b.status === "open" ? b.days_open ?? -1 : -1) - (a.status === "open" ? a.days_open ?? -1 : -1),
  };
  const filtered = (jobs ?? []).filter(job => inGroup(job, filter) && `${job.title} ${job.reference}`.toLowerCase().includes(query.trim().toLowerCase()))
    // Finished jobs sink below live ones whatever the sort, so "All jobs" opens on work still to do.
    .sort((a, b) => Number(inGroup(a, "closed")) - Number(inGroup(b, "closed")) || (orders[sort]?.(a, b) ?? 0) || a.title.localeCompare(b.title));
  const administers = !!identity && ["owner", "admin"].includes(identity.role);
  return <div className="page jobs">
    <PageHeading eyebrow="BUILD YOUR TEAM" title="Jobs" description="Your openings, where each one stands, and which need attention." actions={(careersSlug && liveJobs > 0) || canCreate ? <>
      {careersSlug && liveJobs > 0 && <a className="button secondary" href={`/careers/${careersSlug}`} target="_blank" rel="noreferrer"
        title={`The ${liveJobs} published job${liveJobs === 1 ? "" : "s"} as candidates see them`}>
        <Icon name="globe" size={16}/>Preview careers site<span className="sr-only"> (opens in a new tab)</span></a>}
      {canCreate && <Link className="button secondary" to="/jobs/templates"><Icon name="file" size={16}/>Templates</Link>}
      {canCreate && <Link className="button" to="/jobs/new"><Icon name="plus" size={16}/>Create a job</Link>}
    </> : null}/>
    {error && <ErrorState message={error} onRetry={() => setVersion(v => v + 1)}/>}
    {!jobs && !error && <Skeleton label="Loading your jobs…" shape="table" count={6}/>}
    {jobs && <section className="panel">
      <SavedWorkspaceViews scope="jobs" />
      <nav className="filter-tabs" aria-label="Filter jobs by status">{groups.map(([value, label]) => <button key={value} className={filter === value ? "active" : ""} aria-pressed={filter === value} onClick={() => changeView({ status: value! })}>{label}<span>{jobs.filter(job => inGroup(job, value!)).length}</span></button>)}</nav>
      <div className="list-toolbar"><label className="search-field"><Icon name="search" size={20}/><span className="sr-only">Search jobs</span><input placeholder="Search by job title or reference…" value={query} onChange={e => setQuery(e.target.value)}/></label><label className="sort-field">Sort by<select value={sort} onChange={e => setSort(e.target.value)}><option value="title">Job title</option><option value="applications">Most applications</option><option value="attention">Needs attention first</option><option value="days_open">Open longest</option></select></label></div>
      {filtered.length ? <div className="table-scroll"><table className="jobs-table"><thead><tr><th>Job</th><th>Status</th><th>Active applications</th><th>Visibility</th><th><span className="sr-only">Pipeline</span></th></tr></thead><tbody>{filtered.map(job => <tr key={job.job_id}><td><Link className="job-title-link" to={`/jobs/${job.job_id}`}><span><strong>{job.title}</strong><small>{jobTiming(job)}</small></span></Link>
              <AttentionChips items={job.attention ?? []} limit={2} to={`/jobs/${job.job_id}/health`}/></td><td><StatusBadge value={job.status}/></td><td><Link className="application-count" to={`/jobs/${job.job_id}`}><Icon name="people" size={16}/>{job.active_applications}<span> candidate{job.active_applications === 1 ? "" : "s"}</span></Link></td><td>{careersSlug && onCareersSite(job)
                ? <a className="visibility-label visibility-link" href={`/careers/${careersSlug}/jobs/${job.job_id}`} target="_blank" rel="noreferrer" title="See this job on the careers site"><Icon name="globe" size={16}/>Published<Icon name="external" size={16}/><span className="sr-only"> (opens the careers site in a new tab)</span></a>
                : <span className="visibility-label"><Icon name={job.is_confidential ? "shield" : "globe"} size={16}/>{job.is_confidential ? "Confidential" : job.is_published ? "Published" : "Internal"}</span>}</td><td><Link className="text-link" to={`/jobs/${job.job_id}`}>View pipeline<Icon name="arrow" size={16}/></Link></td></tr>)}</tbody></table></div> : <EmptyState icon="jobs" title={jobs.length ? "No jobs match these filters" : "Your next hire starts here"} description={jobs.length ? "Try another search or show all jobs." : "Create an opening, add your candidates and build your team."}>{jobs.length ? <button className="secondary" onClick={() => { setQuery(""); setParams({}); }}>Clear filters</button> : canCreate && <Link className="button" to="/jobs/new">Create your first job</Link>}</EmptyState>}
      <div className="panel-foot"><span>{filtered.length} job{filtered.length === 1 ? "" : "s"}</span><span>Only jobs you can access are shown{administers && <> · <Link to="/settings/job-health">What counts as needing attention</Link></>}</span></div>
    </section>}
  </div>;
}

export function JobPage({ tab = "pipeline" }: { tab?: "pipeline" | "applications" | "health" | "rediscover" | "settings" }) {
  const { jobId } = useParams();
  const { identity } = useAuth();
  const navigate = useNavigate();
  // The details tab is split in three so a recruiter sees one job of work at a time.
  const [partParams, setPartParams] = useSearchParams();
  const [job, setJob] = useState<JobDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [postingBody, setPostingBody] = useState("");
  const [editingPosting, setEditingPosting] = useState(false);
  const [closing, setClosing] = useState(false);
  // What closing did, said once on the page afterwards.
  const [closedSummary, setClosedSummary] = useState<string | null>(null);
  const [savingTemplate, setSavingTemplate] = useState(false);
  // Whether the organization has a careers site to publish to. Unknown until
  // asked, and unknown is not treated as no: a failed check must not block.
  const [hasCareersSite, setHasCareersSite] = useState<boolean | null>(null);
  const careersSlug = useCareersSlug();
  // Whether the job may open, and who is deciding. Loaded with the settings tab.
  const [approval, setApproval] = useState<JobApproval | null>(null);
  // The reference and title for a copy of this job, while choosing them.
  const [copying, setCopying] = useState<{ reference: string; title: string } | null>(null);

  // The settings need these; so does the next-step line on any tab while the job is not live yet.
  const notLive = job ? ["draft", "pending_approval"].includes(job.status) || (job.status === "open" && !job.is_published) : false;
  useEffect(() => {
    if (tab !== "settings" && !notLive) return;
    let live = true;
    api.jobOptions()
      .then((options) => { if (live) setHasCareersSite(options.has_careers_channel); })
      .catch(() => { if (live) setHasCareersSite(null); });
    if (jobId) {
      approvalsApi.job(jobId)
        .then((result) => { if (live) setApproval(result); })
        .catch(() => { if (live) setApproval(null); });
    }
    return () => { live = false; };
  }, [tab, jobId, notLive]);

  const load = useCallback(async () => {
    if (!jobId) return;
    try {
      const data = await api.job(jobId);
      setJob(data);
      setPostingBody(postingDraft(data));
    } catch (caught) {
      setError(errorMessage(caught, "Could not load it."));
    }
  }, [jobId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(work: () => Promise<JobDetail>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      const updated = await work();
      setJob(updated);
      setPostingBody(postingDraft(updated));
      setEditingPosting(false);
      return true;
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not work.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function startCopy(source: JobDetail) {
    setError(null);
    // Suggest the next free reference among the jobs the caller can see; the
    // server still refuses one taken by a job they cannot.
    const known = await api.jobs().then((jobs) => jobs.map((item) => item.reference)).catch(() => []);
    setCopying({ reference: nextReference(source.reference, [source.reference, ...known]), title: source.title });
  }

  async function copy(sourceId: string, choice: { reference: string; title: string }) {
    setBusy(true);
    setError(null);
    try {
      const created = await api.duplicateJob(sourceId, {
        reference: choice.reference.trim(),
        title: choice.title.trim() || null,
      });
      setCopying(null);
      navigate(`/jobs/${created.job_id}/settings`);
    } catch (caught) {
      setError(errorMessage(caught, "Could not copy the job."));
    } finally {
      setBusy(false);
    }
  }

  if (error && !job) return <p className="error centred">{error}</p>;
  // The job itself has to arrive before any tab can draw, and the tab people
  // land on is the pipeline, so the wait promises the board it is about to be.
  // In the same shell every tab uses, or the board's columns run off the edge
  // of the screen where the page's own padding would have been.
  if (!job || !jobId) return <div className="jobs job-shell">
    <Skeleton label="Loading this job…" shape={tab === "pipeline" ? "columns" : "rows"} count={tab === "pipeline" ? 4 : 3} />
  </div>;

  const closed = ["closed", "filled", "cancelled"].includes(job.status);
  // Editing a requisition needs both the job and a role that may manage jobs.
  const canEdit = job.can_manage && !!identity && ["owner", "admin", "recruiter"].includes(identity.role);
  // Copying needs only sight of this job and a role that may create one.
  const canCopy = !!identity && ["owner", "admin", "recruiter"].includes(identity.role);

  // A job that is not live yet says what stands between it and applicants, so a
  // new draft never opens on an empty board with nothing to do.
  const settingsPath = `/jobs/${jobId}/settings`;
  let nextStep: ReactNode = null;
  if (canEdit && job.status === "draft") {
    const waiting = !!approval?.require_approval && !approval.approved;
    nextStep = <>
      <strong>Draft: not taking applications yet.</strong>{" "}
      {waiting ? "It needs approval before it opens." : "Open it when you are ready to start hiring, then publish it on the careers site."}
      {/* Opening needs nothing more, so it happens here rather than a page away. */}
      {tab !== "settings" && (waiting || !approval
        ? <>{" "}<Link to={settingsPath}>{waiting ? "Submit for approval" : "Open the job"}</Link></>
        : <>{" "}<button type="button" className="link" disabled={busy}
            onClick={() => void act(() => api.amendJob(jobId, { status: "open" }))}>Open the job</button></>)}
      {tab !== "settings" && error && <span className="error" role="alert"> {error}</span>}
    </>;
  } else if (canEdit && job.status === "pending_approval") {
    nextStep = <>
      <strong>In review: waiting for its approvers.</strong>{" "}
      It opens once they approve; whoever decides is told by email and on their Overview.
      {tab !== "settings" && <>{" "}<Link to={settingsPath}>See where it is</Link></>}
    </>;
  } else if (canEdit && job.status === "open" && (job.hires ?? 0) >= job.openings) {
    // Filled, but still open: still on the careers site and still taking applications.
    nextStep = <>
      <strong>Every opening is filled.</strong>{" "}
      {job.is_published ? "It is still on the careers site, taking applications." : "It is still open."}
      {" "}Close it to settle the people still in it.
      {tab !== "settings" && <>{" "}<Link to={settingsPath}>Close the job</Link></>}
    </>;
  } else if (canEdit && job.status === "open" && !job.is_published && !job.is_confidential && hasCareersSite !== false) {
    nextStep = <>
      <strong>Open, but not on your careers site yet.</strong>{" "}
      <Link to={`${settingsPath}?part=careers`}>Publish the posting</Link>
    </>;
  }

  // The header is shared; only the panel below it changes. A job's pipeline is
  // the thing people came to look at, so it is the default rather than a link.
  const header = (
    <div className="job-header">
      <Link className="back-link" to="/jobs"><Icon name="back" size={16}/>All jobs</Link>
      <h1>{job.title}</h1>
      <p className="muted">
        <span className="ref-code">{job.reference}</span> · {STATUS_LABEL[job.status] ?? job.status}
        {job.department ? ` · ${job.department}` : ""} ·{" "}
        {job.openings} opening{job.openings === 1 ? "" : "s"}
        {job.is_confidential ? " · confidential" : ""}
        {job.opened_at ? ` · opened ${formatDate(job.opened_at)}` : ""}
        {job.target_filled_by && !closed && (job.hires ?? 0) < job.openings ? ` · ${fillByLabel(job.target_filled_by, formatDay)}` : ""}
        {job.is_published ? " · " : ""}
        {job.is_published && (careersSlug
          ? <a className="live" href={`/careers/${careersSlug}/jobs/${job.job_id}`} target="_blank" rel="noreferrer">
              live on the careers site<Icon name="external" size={16}/><span className="sr-only"> (opens in a new tab)</span></a>
          : <span className="live">live on the careers site</span>)}
        {job.copied_from && <>
          {" · copied from "}
          <Link to={`/jobs/${job.copied_from.job_id}/settings`} title={job.copied_from.title}>
            {job.copied_from.reference}
          </Link>
        </>}
        {job.from_template && <>
          {" · from the template "}
          <Link to="/jobs/templates">{job.from_template.name}</Link>
        </>}
      </p>
      {nextStep && <p className="job-next-step">{nextStep}</p>}
      {/* The banner above already says a filled job should be closed; the chip would say it twice. */}
      {tab !== "health" && <AttentionChips items={(job.attention ?? []).filter(item => !(canEdit && item.kind === "filled"))}
        limit={3} to={`/jobs/${jobId}/health`} />}
      <nav className="tabs">
        <Link className={tab === "pipeline" ? "active" : ""} to={`/jobs/${jobId}`}>
          Pipeline <span className="tab-count">{job.active_applications}</span>
        </Link>
        <Link className={tab === "applications" ? "active" : ""} to={`/jobs/${jobId}/applications`}>
          Applications
        </Link>
        <Link className={tab === "health" ? "active" : ""} to={`/jobs/${jobId}/health`}>
          Health{job.attention?.length ? <span className="tab-flag" aria-label={`, ${job.attention.length} need attention`}>{job.attention.length}</span> : null}
        </Link>
        {canEdit && <Link className={tab === "rediscover" ? "active" : ""} to={`/jobs/${jobId}/rediscover`}>
          Rediscover
        </Link>}
        <Link className={tab === "settings" ? "active" : ""} to={`/jobs/${jobId}/settings`}>
          Job details & publishing
        </Link>
      </nav>
    </div>
  );

  if (tab === "pipeline") {
    return (
      <div className="jobs job-shell">
        {header}
        <Board jobId={jobId} />
      </div>
    );
  }

  if (tab === "applications") {
    return (
      <div className="jobs job-shell">
        {header}
        <JobApplications jobId={jobId} />
      </div>
    );
  }

  if (tab === "rediscover" && canEdit) {
    return (
      <div className="jobs job-shell">
        {header}
        <JobRediscover jobId={jobId} onAdded={() => void load()} />
      </div>
    );
  }

  if (tab === "health") {
    return (
      <div className="jobs job-shell">
        {header}
        <JobHealthPanel job={job} canEdit={canEdit} administers={identity?.role === "owner" || identity?.role === "admin"}
          onChanged={(updated) => setJob(updated)} />
      </div>
    );
  }

  const parts = [
    { id: "details", label: "Details" },
    { id: "stages", label: "Stages" },
    { id: "team", label: "Hiring team" },
    { id: "careers", label: "Careers site" },
    ...(job.is_confidential ? [] : [{ id: "questions", label: "Application questions" }]),
  ];
  const part = parts.find((item) => item.id === partParams.get("part"))?.id ?? "details";

  return (
    <div className="jobs narrow">
      {header}

      {error && <p className="error">{error}</p>}

      {/* Which part of the job to edit on the left; what to do with the whole job on the right. */}
      <div className="job-parts-bar">
        <nav className="segmented job-parts" aria-label="Job details sections">
          {parts.map((item) => (
            <button key={item.id} type="button" aria-pressed={part === item.id} className={part === item.id ? "active" : ""}
              onClick={() => setPartParams(item.id === "details" ? {} : { part: item.id }, { replace: true })}>
              {item.label}
            </button>
          ))}
        </nav>
        <div className="job-actions">
          {job.status === "draft" && approval && (!approval.require_approval || approval.approved) && (
            <button
              type="button"
              disabled={busy}
              onClick={() => act(() => api.amendJob(jobId, { status: "open" }))}
            >
              Open job
            </button>
          )}
          {canEdit && (job.status === "open" || job.status === "on_hold") && !closing && (
            <button type="button" className="secondary" disabled={busy} onClick={() => { setClosing(true); setClosedSummary(null); }}>
              Close job
            </button>
          )}
          {canEdit && (closed || job.status === "on_hold") && !closing && (
            <button type="button" className="secondary" disabled={busy}
              onClick={() => { setClosedSummary(null); void act(() => api.amendJob(jobId, { status: "open" })); }}>
              Reopen job
            </button>
          )}
          {canCopy && !copying && (
            <button type="button" className="secondary" disabled={busy} onClick={() => void startCopy(job)}>
              Duplicate job
            </button>
          )}
          {canCopy && !savingTemplate && (
            <button type="button" className="secondary" disabled={busy} onClick={() => setSavingTemplate(true)}>
              Save as template
            </button>
          )}
        </div>
      </div>

      {closedSummary && <p className="close-out-done" role="status">{closedSummary}</p>}

      {savingTemplate && <SaveAsTemplate job={job} onCancel={() => setSavingTemplate(false)} />}

      {copying && (
        <form
          className="card close-job"
          aria-label="Duplicate job"
          onSubmit={(event) => {
            event.preventDefault();
            void copy(jobId, copying);
          }}
        >
          <h2>Duplicate this job</h2>
          <p className="muted">
            The copy starts as a draft with the same pipeline, scorecards, interview kits,
            application questions, places, hiring team and posting wording. It has no
            applications, and it needs its own approval before it opens.
          </p>
          <label htmlFor="copy-reference">Reference for the copy</label>
          <input id="copy-reference" required maxLength={50} value={copying.reference}
            onChange={(event) => setCopying({ ...copying, reference: event.target.value })} />
          <label htmlFor="copy-title">Title for the copy</label>
          <input id="copy-title" required maxLength={200} value={copying.title}
            onChange={(event) => setCopying({ ...copying, title: event.target.value })} />
          <div className="job-actions">
            <button type="submit" disabled={busy || !copying.reference.trim() || !copying.title.trim()}>
              {busy ? "Copying…" : "Create the copy"}
            </button>
            <button type="button" className="link" onClick={() => setCopying(null)}>Cancel</button>
          </div>
        </form>
      )}

      {closing && (job.status === "open" || job.status === "on_hold") && (
        <JobCloseOut job={job} onCancel={() => setClosing(false)}
          onClosed={(_, summary) => { setClosing(false); setClosedSummary(summary); void load(); }} />
      )}

      {closed && job.closed_reason && !closing && <p className="muted">Why it closed: {job.closed_reason}</p>}

      {/* Once a job is open, approval matters only if it went through it. */}
      {approval && (job.status === "draft" || approval.rounds.length > 0) && (
        <JobApprovalPanel jobId={jobId} approval={approval} jobStatus={job.status}
          onChanged={(updated) => { setApproval(updated); void load(); }} />
      )}

      {part === "details" && (canEdit && !closed
        ? <JobDetailsForm job={job} busy={busy} onSave={(patch) => act(() => api.amendJob(jobId, patch))} />
        : <JobDetailsSummary job={job} />)}
      {part === "details" && <CustomFieldsCard entity="job" id={jobId} canEdit={canEdit && !closed} />}

      {part === "careers" && <section className="card posting">
        <h2>Careers site</h2>

        {job.is_confidential ? (
          <p className="muted">
            Confidential requisitions are never listed publicly.
          </p>
        ) : closed ? (
          <p className="muted">
            Closed, so the posting has been taken down. Reopen it to list it again.
          </p>
        ) : hasCareersSite === false && !job.is_published ? (
          <p className="error" role="status">
            This organization has no careers site set up, so nothing can be published yet.
            An administrator needs to configure one first.
          </p>
        ) : (
          <>
            <p className="muted">
              {job.is_published
                ? "Live on the careers site."
                : job.status === "open"
                  ? "Not listed. Publish it when the wording is right."
                  : "Open the requisition before publishing it."}
            </p>

            {editingPosting || !job.is_published ? (
              <>
                <label htmlFor="posting">What applicants see</label>
                <FormattedTextEditor id="posting" label="What applicants see" rows={10} value={postingBody} onChange={setPostingBody}
                  previewHeader={<><p className="eyebrow">How candidates will see it</p><h2 className="preview-title">{job.title}</h2><p className="muted">{jobFacts(job).join(" · ")}</p></>}
                  placeholder="What the job is, what they will do, and what you are looking for." />
                {/* The outline used to be the placeholder, which read as wording already written. */}
                {!postingBody.trim() && <button type="button" className="link posting-outline" onClick={() => setPostingBody(POSTING_OUTLINE)}>
                  Start from an outline
                </button>}
              </>
            ) : (
              <FormattedText className="job-body posting-preview formatted" text={job.posting_body_md ?? ""} />
            )}


            <div className="job-actions">
              <button
                type="button"
                disabled={busy || job.status !== "open" || !postingBody.trim()}
                aria-describedby={job.status === "open" && !postingBody.trim() ? "publish-needs-wording" : undefined}
                onClick={() => act(() => api.publishJob(jobId, { body_md: postingBody, locale: "en" }))}
              >
                {job.is_published ? "Update the posting" : "Publish"}
              </button>
              {job.status === "open" && !postingBody.trim() && <p className="hint" id="publish-needs-wording">
                Write what applicants see before publishing.
              </p>}
              {job.is_published && !editingPosting && (
                <button type="button" className="link" onClick={() => setEditingPosting(true)}>
                  Edit wording
                </button>
              )}
              {job.is_published && (
                <button
                  type="button"
                  className="link"
                  disabled={busy}
                  onClick={() => act(() => api.unpublishJob(jobId))}
                >
                  Unpublish job
                </button>
              )}
            </div>
          </>
        )}
      </section>}

      {part === "careers" && !job.is_confidential && <TrackingLinks jobId={jobId} live={job.is_published && !closed} />}

      {part === "questions" && <JobQuestions jobId={jobId} canEdit={canEdit && !closed} canCurateLibrary={identity?.role === "owner" || identity?.role === "admin"} />}

      {part === "stages" && <JobStagesEditor jobId={jobId} onSaved={() => void load()} />}

      {part === "team" && <HiringTeam jobId={jobId} />}

      {part === "details" && <p className="muted stages-note">
        Stages: {job.stages.join(" → ")}{" "}
        <button type="button" className="link" onClick={() => setPartParams({ part: "stages" }, { replace: true })}>Change</button>
      </p>}
    </div>
  );
}

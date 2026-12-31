import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { sourcesApi, type BoardFeed, type JobBoards } from "../api/sources";
import { StatePill } from "./CalendarProviders";

/*
 * Indeed and LinkedIn XML feeds (migration 0082). Each board reads one
 * address that lists every job on the careers site; a job missing something
 * the board requires is left out and named here, with the reason.
 */

const ABOUT: Record<BoardFeed["board"], { name: string; intro: string; email: string; steps: string }> = {
  indeed: {
    name: "Indeed",
    intro: "Lists every job on your careers site in Indeed's XML format. Indeed reads it about every six hours, and a job leaves Indeed when it leaves your careers site. Free listings from a feed are open to systems without their own Indeed integration, which includes openATS; Indeed still decides what it shows.",
    email: "Email Indeed contacts about these jobs",
    steps: "Give this address to Indeed, from your employer account or through your Indeed contact, as your XML job feed.",
  },
  linkedin: {
    name: "LinkedIn",
    intro: "Lists your jobs for LinkedIn Limited Listings, so they appear on LinkedIn and on your company page. LinkedIn reads feeds only from applicant tracking systems it has approved as partners, so jobs appear once LinkedIn accepts this feed.",
    email: "Poster email (LinkedIn verifies it)",
    steps: "Give this address to your LinkedIn contact when asking for Limited Listings.",
  },
  naukri: {
    name: "Naukri",
    intro: "Lists your jobs as an XML file in the HR-XML terms Naukri asks for, with each job's experience range, place and pay. XML posting comes with a paid Naukri subscription: your Naukri account manager switches it on and checks the feed in Naukri's \"Test an XML\" tool. Jobs without an experience range are left out, with the reason below.",
    email: "Email Naukri and applicants can reach about these jobs",
    steps: "Send this address to your Naukri account manager (or xmlposting@naukri.com) and ask them to fetch it over HTTP for XML job posting.",
  },
};

function feedState(feed: BoardFeed): { tone: string; label: string } {
  if (!feed.enabled) return { tone: "cancelled", label: "Off" };
  if (feed.problem) return { tone: "failed", label: "Needs attention" };
  return { tone: "active", label: "On" };
}

function FeedCard({ feed, defaultEmail, onSaved }: { feed: BoardFeed; defaultEmail: string; onSaved: (boards: JobBoards) => void }) {
  const about = ABOUT[feed.board];
  const [enabled, setEnabled] = useState(feed.enabled);
  const [email, setEmail] = useState(feed.contact_email ?? defaultEmail);
  const [companyId, setCompanyId] = useState(feed.linkedin_company_id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [copied, setCopied] = useState(false);
  const state = feedState(feed);
  const changed = enabled !== feed.enabled || email !== (feed.contact_email ?? defaultEmail)
    || companyId !== (feed.linkedin_company_id ?? "");

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const boards = await sourcesApi.changeFeed(feed.board, {
        enabled,
        contact_email: email.trim() || null,
        ...(feed.board === "linkedin" ? { linkedin_company_id: companyId.trim() || null } : {}),
      });
      onSaved(boards);
      setNotice(enabled ? `Your jobs are in the ${about.name} feed.` : `The ${about.name} feed is off.`);
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the feed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card notes-card" aria-label={`${about.name} feed`}>
      <div className="integration-head"><h2>{about.name}</h2><StatePill tone={state.tone} label={state.label} /></div>
      <p className="section-intro">{about.intro}</p>
      {feed.problem && <p className="error">{feed.problem}</p>}
      <form className="job-board-form" onSubmit={(event) => void save(event)}>
        <label className="check">
          <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
          List our jobs on {about.name}
        </label>
        <label>{about.email}
          <input type="email" maxLength={320} value={email} required={enabled}
            onChange={(event) => setEmail(event.target.value)} />
        </label>
        {feed.board === "linkedin" && (
          <label>LinkedIn company id
            <input inputMode="numeric" pattern="[0-9]*" maxLength={20} value={companyId} required={enabled}
              placeholder="1234567" onChange={(event) => setCompanyId(event.target.value)} />
            <span className="field-hint">The number in your LinkedIn Page's admin address: linkedin.com/company/<em>number</em>/admin.</span>
          </label>
        )}
        <div className="job-actions">
          <button type="submit" disabled={busy || !changed}>{busy ? "Saving…" : "Save"}</button>
          {notice && <span role="status" className="muted">{notice}</span>}
        </div>
        {error && <p className="error" role="alert">{error}</p>}
      </form>
      <dl className="provider-facts">
        <div><dt>In the feed</dt><dd>{feed.included} {feed.included === 1 ? "job" : "jobs"}</dd></div>
        <div><dt>Left out</dt><dd>{feed.skipped.length}</dd></div>
      </dl>
      {feed.skipped.length > 0 && (
        <ul className="feed-skipped" aria-label={`Left out of the ${about.name} feed`}>
          {feed.skipped.map((job) => (
            <li key={job.job_id}><Link to={`/jobs/${job.job_id}/settings`}>{job.title}</Link>: {job.reason}</li>
          ))}
        </ul>
      )}
      <div className="copyable">
        <span className="copyable-label">Feed address</span>
        <code>{feed.feed_url}</code>
        <button type="button" className="link" onClick={() => {
          void navigator.clipboard?.writeText(feed.feed_url).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => undefined);
        }}>{copied ? "Copied" : "Copy"}</button>
      </div>
      <p className="muted">{about.steps} Applicants who come from {about.name} are counted under it in Reports.</p>
    </section>
  );
}

export function JobBoardFeeds({ defaultEmail }: { defaultEmail: string }) {
  const [data, setData] = useState<JobBoards | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    sourcesApi.jobBoards().then(setData).catch((caught) => setError(errorMessage(caught, "Could not load the job board feeds.")));
  }, []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return <>{data.boards.map((feed) => <FeedCard key={feed.board} feed={feed} defaultEmail={defaultEmail} onSaved={setData} />)}</>;
}

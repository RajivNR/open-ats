/**
 * Employee referrals.
 *
 * Every member can refer someone, so this screen is written for the person who
 * uses the product least: an employee who opens it once to put a friend
 * forward. What they are told afterwards is deliberately coarse. The hiring
 * team's view of the same referrals is a second tab, for those who have one.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { api, ApiError } from "../api/client";
import { progressBadge, progressLabels, referrals, relationshipOptions, type MyReferral, type ReceivedReferral, type ReferableJob } from "../api/referrals";
import { EmptyState, ErrorState, Icon, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { useAuth } from "../auth";
import { rememberList } from "../candidateBrowse";
import { formatDate } from "../dates";

const when = (value: string) => formatDate(value);
const message = (caught: unknown, fallback: string) => caught instanceof ApiError ? caught.message : fallback;

export function ReferralsPage({ canReview }: { canReview: boolean }) {
  const [params, setParams] = useSearchParams();
  const tab = canReview && params.get("tab") === "received" ? "received" : params.get("tab") === "roles" ? "roles" : "mine";
  return <div className="page">
    {/* The hiring team reaches this from "Referrals" in the menu, so it keeps that name; everyone else is here to refer. */}
    <PageHeading eyebrow="Referrals" title={canReview ? "Referrals" : "Refer someone you know"}
      description={canReview ? "Referrals from your team, the roles open to them, and the people put forward for your roles."
        : "Put forward people you would like to work with. The hiring team reviews every referral."} />
    <nav className="profile-tabs filter-tabs" aria-label="Referral sections">
      <button aria-pressed={tab === "mine"} className={tab === "mine" ? "active" : ""} onClick={() => setParams({})}>Your referrals</button>
      <button aria-pressed={tab === "roles"} className={tab === "roles" ? "active" : ""} onClick={() => setParams({ tab: "roles" })}>Open roles</button>
      {canReview && <button aria-pressed={tab === "received"} className={tab === "received" ? "active" : ""} onClick={() => setParams({ tab: "received" })}>Referred to your roles</button>}
    </nav>
    {tab === "mine" ? <MyReferrals /> : tab === "roles" ? <OpenRoles /> : <ReceivedReferrals />}
  </div>;
}

/** The careers site's address, for reading and passing on a job post, or null while unknown. */
function useCareersSlug(): string | null {
  const { identity } = useAuth();
  const [slug, setSlug] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.organizations()
      .then(rows => { if (live) setSlug(rows.find(row => row.org_id === identity?.org_id)?.org_slug ?? null); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [identity?.org_id]);
  return slug;
}

const EMPLOYMENT: Record<string, string> = {
  full_time: "Full time", part_time: "Part time", contract: "Contract", internship: "Internship", temporary: "Temporary",
};

/**
 * Every open role, for someone deciding whom to refer or whom to tell. Where
 * there is a public post they can read it and copy its address to pass on.
 */
function OpenRoles() {
  const [jobs, setJobs] = useState<ReferableJob[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [query, setQuery] = useState("");
  const [referringTo, setReferringTo] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [copied, setCopied] = useState<string | null>(null);
  const slug = useCareersSlug();
  useEffect(() => {
    let live = true;
    setError("");
    referrals.jobs().then(result => { if (live) setJobs(result); })
      .catch(caught => { if (live) setError(message(caught, "Could not load open roles.")); });
    return () => { live = false; };
  }, [version]);

  if (error) return <ErrorState message={error} onRetry={() => setVersion(v => v + 1)} />;
  if (!jobs) return <Skeleton label="Loading open roles…" shape="rows" count={3} />;
  if (!jobs.length) return <EmptyState icon="jobs" title="No open roles right now" description="When a role opens it will be listed here, and you can refer people to it." />;
  if (referringTo) return <ReferralForm cancellable initialJobId={referringTo} onCancel={() => setReferringTo(null)}
    onSubmitted={text => { setNotice(text); setReferringTo(null); }} />;

  const needle = query.trim().toLowerCase();
  const shown = jobs.filter(job => !needle ||
    [job.title, job.reference, job.department, ...job.locations].some(value => value?.toLowerCase().includes(needle)));
  const postUrl = (job: ReferableJob) => `${window.location.origin}/careers/${slug}/jobs/${job.job_id}`;
  async function copy(job: ReferableJob) {
    try { await navigator.clipboard.writeText(postUrl(job)); setCopied(job.job_id); }
    catch { setCopied(null); setNotice(`Copy this address to share the role: ${postUrl(job)}`); }
  }

  return <>
    {notice && <p className="notice" role="status">{notice}</p>}
    <section className="panel">
      {jobs.length > 6 && <div className="applications-toolbar">
        <input type="search" aria-label="Search open roles" placeholder="Role, team or place…" value={query} onChange={event => setQuery(event.target.value)} />
      </div>}
      {!shown.length ? <p className="muted applications-none">No open roles match. <button type="button" className="link" onClick={() => setQuery("")}>Clear the search</button></p>
      : <ul className="open-roles" aria-label="Open roles">
        {shown.map(job => <li key={job.job_id}>
          <div>
            <strong>{job.title}</strong>
            <span className="muted">{[job.department, [...job.locations, job.is_remote ? "Remote" : ""].filter(Boolean).join(", "),
              EMPLOYMENT[job.employment_type] ?? job.employment_type.replace(/_/g, " ")].filter(Boolean).join(" · ")}</span>
            <span className="muted">{job.reference}{job.opened_at ? ` · Open since ${when(job.opened_at)}` : ""}</span>
          </div>
          <span className="job-actions">
            {job.is_published && slug && <>
              <a className="button secondary" href={postUrl(job)} target="_blank" rel="noreferrer">Read the post<span className="sr-only"> for {job.title} (opens in a new tab)</span></a>
              <button type="button" className="secondary" onClick={() => void copy(job)}>{copied === job.job_id ? "Link copied" : "Copy link"}<span className="sr-only"> to {job.title}</span></button>
            </>}
            <button type="button" onClick={() => { setNotice(""); setReferringTo(job.job_id); }}>Refer someone<span className="sr-only"> for {job.title}</span></button>
          </span>
        </li>)}
      </ul>}
    </section>
    <p className="hint referral-hint">Roles without a public post are being filled quietly: refer someone, but do not share them outside.</p>
  </>;
}

function MyReferrals() {
  const [rows, setRows] = useState<MyReferral[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [formOpen, setFormOpen] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let live = true;
    setError("");
    referrals.mine().then(r => { if (live) setRows(r); })
      .catch(e => { if (live) setError(message(e, "Could not load your referrals.")); });
    return () => { live = false; };
  }, [version]);

  const start = () => { setNotice(""); setFormOpen(true); };
  return <>
    {notice && <p className="notice" role="status">{notice}</p>}
    {formOpen
      ? <ReferralForm cancellable onCancel={() => setFormOpen(false)}
          onSubmitted={text => { setNotice(text); setFormOpen(false); setVersion(v => v + 1); }} />
      : !!rows?.length && <div className="page-toolbar"><span /><button className="button" onClick={start}><Icon name="plus" size={16}/>Refer someone</button></div>}
    {!formOpen && rows && !rows.length && <EmptyState icon="referral" title="You haven't referred anyone yet"
      description="Know someone who would be good here? It takes a couple of minutes, and the hiring team reviews every referral.">
      <button className="button" onClick={start}><Icon name="plus" size={16}/>Refer someone</button>
    </EmptyState>}
    {error && <ErrorState message={error} onRetry={() => setVersion(v => v + 1)} />}
    {!rows && !error && <Skeleton label="Loading your referrals…" shape="table" count={4} />}
    {rows && !!rows.length && <section className="panel">
      <div className="panel-head"><h2>Your referrals</h2></div>
      <p className="hint referral-hint">You will see here, and by email, when a referral is being worked on and how it ends. Interview feedback and the reasons behind decisions stay with the hiring team.</p>
      <div className="table-scroll" role="region" aria-label="Your referrals" tabIndex={0}><table>
        <thead><tr><th>Person</th><th>Role</th><th>Referred</th><th>Status</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.referral_id}>
          <td>{r.candidate_name ?? "Removed at their request"}</td><td>{r.job_title}</td><td>{when(r.submitted_at)}</td>
          <td><span className={`status-badge status-${progressBadge[r.progress]}`}><span className="status-dot"/>{progressLabels[r.progress]}</span></td>
        </tr>)}</tbody>
      </table></div>
    </section>}
  </>;
}

export function ReferralForm({ onSubmitted, onCancel, cancellable, initialJobId = "" }: { onSubmitted: (notice: string) => void; onCancel: () => void; cancellable: boolean; initialJobId?: string }) {
  const [jobs, setJobs] = useState<ReferableJob[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [jobId, setJobId] = useState(initialJobId);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [linkedin, setLinkedin] = useState("");
  const [relationship, setRelationship] = useState("");
  const [note, setNote] = useState("");
  const [resume, setResume] = useState<File | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    referrals.jobs().then(r => { if (live) setJobs(r); })
      .catch(e => { if (live) setLoadError(message(e, "Could not load open roles.")); });
    return () => { live = false; };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!agreed) { setError("Check with them first, then tick the box to confirm they agreed."); return; }
    setBusy(true); setError("");
    const name = `${firstName.trim()} ${lastName.trim()}`;
    const role = jobs?.find(j => j.job_id === jobId)?.title ?? "the role";
    let result;
    try {
      result = await referrals.submit({
        job_id: jobId, first_name: firstName.trim(), last_name: lastName.trim(), email: email.trim(),
        phone: phone.trim() || null, linkedin_url: linkedin.trim() || null,
        relationship: relationship || null, note: note.trim() || null, candidate_agreed: agreed,
      });
    } catch (caught) {
      setError(message(caught, "Could not send the referral."));
      setBusy(false);
      return;
    }
    const sent = result.already_referred
      ? `You had already referred ${name} for ${role}. Anything new you added has been kept.`
      : `Thank you. ${name} has been referred for ${role}.`;
    // The referral exists now. A resume that will not attach is worth saying,
    // but not a reason to send the referral a second time.
    if (resume) {
      try {
        await referrals.attachResume(result.referral_id, resume);
      } catch (caught) {
        setBusy(false);
        onSubmitted(`${sent} Their resume was not attached: ${message(caught, "the upload failed")}. You can send it to the hiring team directly.`);
        return;
      }
    }
    setBusy(false);
    onSubmitted(sent);
  }

  if (loadError) return <ErrorState message={loadError} />;
  if (!jobs) return <Skeleton label="Loading open roles…" shape="rows" count={3} />;
  if (!jobs.length) return <EmptyState icon="jobs" title="No open roles to refer to" description="When a role opens, you can refer people to it from here.">
    {cancellable && <button className="secondary" onClick={onCancel}>Close</button>}
  </EmptyState>;

  return <form className="apply form-card" onSubmit={submit} aria-label="Refer someone">
    <fieldset disabled={busy}>
      <label htmlFor="referral-job">Role</label>
      <select id="referral-job" required value={jobId} onChange={e => setJobId(e.target.value)}>
        <option value="">Choose a role…</option>
        {jobs.map(j => <option key={j.job_id} value={j.job_id}>{j.title} · {j.reference}{j.department ? ` · ${j.department}` : ""}{j.is_remote ? " · Remote" : ""}</option>)}
      </select>
    </fieldset>
    <fieldset disabled={busy}>
      <legend>Who you are referring</legend>
      <div className="pair">
        <div><label htmlFor="referral-first">First name</label><input id="referral-first" required maxLength={100} value={firstName} onChange={e => setFirstName(e.target.value)} /></div>
        <div><label htmlFor="referral-last">Last name</label><input id="referral-last" required maxLength={100} value={lastName} onChange={e => setLastName(e.target.value)} /></div>
      </div>
      <label htmlFor="referral-email">Email</label><input id="referral-email" type="email" required maxLength={320} value={email} onChange={e => setEmail(e.target.value)} />
      <details className="optional-details">
        <summary>Add a phone number, LinkedIn or resume (optional)</summary>
        <label htmlFor="referral-phone">Phone (optional)</label><input id="referral-phone" maxLength={50} value={phone} onChange={e => setPhone(e.target.value)} />
        <label htmlFor="referral-linkedin">LinkedIn (optional)</label>
        <input id="referral-linkedin" maxLength={500} placeholder="linkedin.com/in/name" value={linkedin} onChange={e => setLinkedin(e.target.value)} />
        <label htmlFor="referral-resume">Resume (optional)</label>
        <input id="referral-resume" type="file" accept=".pdf,.docx,.txt,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={e => setResume(e.target.files?.[0] ?? null)} />
        <p className="hint">PDF, DOCX or plain text. The hiring team reads it when they review the referral.</p>
      </details>
    </fieldset>
    <fieldset disabled={busy}>
      <legend>Why you are referring them</legend>
      <label htmlFor="referral-relationship">How you know them (optional)</label>
      <select id="referral-relationship" value={relationship} onChange={e => setRelationship(e.target.value)}>
        <option value="">Choose…</option>
        {relationshipOptions.map(option => <option key={option}>{option}</option>)}
      </select>
      <label htmlFor="referral-note">What makes them a good fit? (optional)</label>
      <textarea id="referral-note" maxLength={4000} value={note} onChange={e => setNote(e.target.value)} />
      <label className="check"><input type="checkbox" checked={agreed} onChange={e => setAgreed(e.target.checked)} />
        <span>They know I am referring them and agreed to be contacted about this role.</span></label>
    </fieldset>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="note-form-actions">
      <button type="submit" disabled={busy}>{busy ? "Sending…" : "Send referral"}</button>
      {cancellable && <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button>}
    </div>
  </form>;
}

function ReceivedReferrals() {
  const [rows, setRows] = useState<ReceivedReferral[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    setRows(null); setError("");
    referrals.received().then(r => { if (live) setRows(r); })
      .catch(e => { if (live) setError(message(e, "Could not load referrals.")); });
    return () => { live = false; };
  }, [version]);

  // Search, role, outcome and page live in the URL beside the tab, so Back keeps them.
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const role = params.get("role") ?? "";
  const outcome = RECEIVED_OUTCOMES.some(item => item.value === params.get("outcome")) ? params.get("outcome")! : "";
  const page = Math.max(0, Number(params.get("page") ?? 0) || 0);
  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries({ page: "", ...changes })) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next, { replace: true });
  };

  if (error) return <ErrorState message={error} onRetry={() => setVersion(v => v + 1)} />;
  if (!rows) return <Skeleton label="Loading referrals…" shape="table" count={5} />;
  if (!rows.length) return <EmptyState icon="people" title="No referrals yet" description="Referrals for people on roles you can see will appear here." />;

  const roles = [...new Set(rows.map(r => r.job_title ?? ""))].filter(Boolean).sort();
  const needle = query.trim().toLowerCase();
  const matching = rows.filter(r => (!role || r.job_title === role) && (!needle ||
    [r.candidate_name, r.job_title, r.referred_by_name, r.note].some(value => value?.toLowerCase().includes(needle))));
  const counts = Object.fromEntries(RECEIVED_OUTCOMES.map(item => [item.value, matching.filter(r => item.matches(r.application_status)).length]));
  const filter = RECEIVED_OUTCOMES.find(item => item.value === outcome)!;
  const shown = matching.filter(r => filter.matches(r.application_status));
  const pages = Math.max(1, Math.ceil(shown.length / REFERRALS_PAGE));
  const current = Math.min(page, pages - 1);
  const visible = shown.slice(current * REFERRALS_PAGE, (current + 1) * REFERRALS_PAGE);

  return <section className="panel">
    <div className="applications-toolbar">
      <input type="search" aria-label="Search referrals" placeholder="Person, role, referrer or note…" value={query}
        onChange={event => update({ q: event.target.value })} />
      {roles.length > 1 && <select aria-label="Role" value={role} onChange={event => update({ role: event.target.value })}>
        <option value="">All roles</option>{roles.map(title => <option key={title} value={title}>{title}</option>)}</select>}
      <div className="segmented" role="group" aria-label="Outcome">
        {RECEIVED_OUTCOMES.map(item => <button key={item.value || "all"} type="button" aria-pressed={outcome === item.value}
          className={outcome === item.value ? "active" : ""} onClick={() => update({ outcome: item.value })}>
          {item.label} <span className="seg-count">{counts[item.value]}</span></button>)}
      </div>
    </div>
    {!shown.length ? <p className="muted applications-none">No referrals match. <button type="button" className="link"
      onClick={() => update({ q: "", role: "", outcome: "" })}>Clear the filters</button></p> : <>
    <div className="table-scroll" role="region" aria-label="Referrals" tabIndex={0}><table>
    <thead><tr><th>Person</th><th>Role</th><th>Referred by</th><th>Where they are</th><th>Referred</th></tr></thead>
    <tbody>{visible.map(r => <tr key={r.referral_id}>
      <td><Link to={`/candidates/${r.candidate_id}`} onClick={() => rememberList("Referrals", shown.map(item => item.candidate_id))}>{r.candidate_name ?? "Unnamed candidate"}</Link>
        {r.note && <p className="hint">“{r.note}”</p>}</td>
      <td>{r.job_title ?? "A role you cannot view"}</td>
      <td>{r.referred_by_name ?? "A former member"}{r.relationship && <p className="hint">{r.relationship}</p>}</td>
      <td>{r.application_status ? <><StatusBadge value={r.application_status} />{r.application_status === "active" && r.stage_name ? ` ${r.stage_name}` : ""}</> : "—"}</td>
      <td>{when(r.submitted_at)}</td>
    </tr>)}</tbody>
  </table></div>
    <footer className="applications-footer">
      <span className="muted">{current * REFERRALS_PAGE + 1}–{current * REFERRALS_PAGE + visible.length} of {shown.length}</span>
      {pages > 1 && <span className="pager">
        <button type="button" className="secondary" disabled={current === 0} onClick={() => update({ page: String(current - 1) })}>Previous</button>
        <button type="button" className="secondary" disabled={current >= pages - 1} onClick={() => update({ page: String(current + 1) })}>Next</button>
      </span>}
    </footer>
    </>}
  </section>;
}

const REFERRALS_PAGE = 25;
const RECEIVED_OUTCOMES: { value: string; label: string; matches: (status: string | null) => boolean }[] = [
  { value: "", label: "All", matches: () => true },
  { value: "active", label: "In process", matches: status => status === "active" || status === "on_hold" },
  { value: "hired", label: "Hired", matches: status => status === "hired" },
  { value: "closed", label: "Not progressing", matches: status => !!status && !["active", "on_hold", "hired"].includes(status) },
];

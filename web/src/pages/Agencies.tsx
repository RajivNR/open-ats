/**
 * Recruitment agencies, for the people who keep them: owners, administrators
 * and recruiters.
 *
 * An agency is a name, the people there who may sign in to the agency portal,
 * and the roles it works on. Everything an agency does happens in that portal,
 * outside the workspace; this page is where the team decides who gets in and
 * to what, and reads what arrived.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { api, ApiError, type JobSummary } from "../api/client";
import { agencies, type Agency, type ReceivedSubmission } from "../api/agencies";
import { useAuth } from "../auth";
import { rememberList } from "../candidateBrowse";
import { useLoad } from "../load";
import { EmptyState, ErrorState, Icon, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { formatDate } from "../dates";

const message = (caught: unknown, fallback: string) => caught instanceof ApiError ? caught.message : fallback;

export function AgenciesPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "received" ? "received" : "agencies";
  return <div className="page agencies">
    <PageHeading eyebrow="Agencies" title="Agencies"
      description="Outside recruiters put people forward for the roles you give them, through their own portal. They never see the workspace." />
    <nav className="profile-tabs filter-tabs" aria-label="Agency sections">
      <button aria-pressed={tab === "agencies"} className={tab === "agencies" ? "active" : ""} onClick={() => setParams({})}>Agencies</button>
      <button aria-pressed={tab === "received"} className={tab === "received" ? "active" : ""} onClick={() => setParams({ tab: "received" })}>Submitted to your roles</button>
    </nav>
    {tab === "agencies" ? <AgencyList /> : <Received />}
  </div>;
}

function usePortalAddress(): string | null {
  const { identity } = useAuth();
  const [slug, setSlug] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.organizations()
      .then(rows => { if (live) setSlug(rows.find(row => row.org_id === identity?.org_id)?.org_slug ?? null); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [identity?.org_id]);
  return slug ? `${window.location.origin}/agency/${slug}` : null;
}

function AgencyList() {
  const { data: rows, error, retry, set } = useLoad(() => agencies.list(), "Could not load agencies.");
  // Open roles only: a closed one cannot be given to anybody.
  const { data: jobs } = useLoad<JobSummary[]>(
    () => api.jobs().then(result => result.filter(job => job.status === "open")),
    "Could not load open roles.",
  );
  const [adding, setAdding] = useState(false);
  const address = usePortalAddress();

  const replace = (changed: Agency) => set((rows ?? []).map(row => row.id === changed.id ? changed : row));

  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!rows) return <Skeleton label="Loading agencies…" shape="rows" count={3} />;

  return <>
    {adding
      ? <NewAgency onCancel={() => setAdding(false)} onAdded={added => { set([added, ...rows]); setAdding(false); }} />
      : !!rows.length && <div className="page-toolbar">
          {address ? <p className="hint agency-address">Agencies sign in at <a href={address} target="_blank" rel="noreferrer">{address}</a></p> : <span />}
          <button className="button" onClick={() => setAdding(true)}><Icon name="plus" size={16}/>Add an agency</button>
        </div>}
    {!adding && !rows.length && <EmptyState icon="people" title="No agencies yet"
      description="Add an agency, name who there may sign in, and choose the roles they work on. They get a portal of their own and see nothing else.">
      <button className="button" onClick={() => setAdding(true)}><Icon name="plus" size={16}/>Add an agency</button>
    </EmptyState>}
    {rows.map(agency => <AgencyPanel key={agency.id} agency={agency} openJobs={jobs ?? []} onChange={replace} />)}
  </>;
}

function NewAgency({ onAdded, onCancel }: { onAdded: (agency: Agency) => void; onCancel: () => void }) {
  const [name, setName] = useState("");
  const [terms, setTerms] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try { onAdded(await agencies.add(name.trim(), terms)); }
    catch (caught) { setError(message(caught, "Could not add the agency.")); setBusy(false); }
  }
  return <form className="card pool-form" onSubmit={submit} aria-label="Add an agency">
    <label htmlFor="agency-name">Agency name</label>
    <input id="agency-name" required maxLength={120} autoFocus value={name} onChange={e => setName(e.target.value)} />
    <label htmlFor="agency-terms">Terms (optional)</label>
    <textarea id="agency-terms" rows={2} maxLength={4000} value={terms} onChange={e => setTerms(e.target.value)}
      placeholder="Fee, replacement period, who to invoice" />
    <p className="hint">Only your team sees the terms.</p>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="note-form-actions">
      <button type="submit" disabled={busy || !name.trim()}>{busy ? "Adding…" : "Add agency"}</button>
      <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

function AgencyPanel({ agency, openJobs, onChange }: { agency: Agency; openJobs: JobSummary[]; onChange: (agency: Agency) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [editingTerms, setEditingTerms] = useState(false);
  const [terms, setTerms] = useState(agency.terms ?? "");

  async function run(work: () => Promise<Agency>, done = "") {
    setBusy(true); setError(""); setNotice("");
    try { onChange(await work()); setNotice(done); return true; }
    catch (caught) { setError(message(caught, "That did not go through.")); return false; }
    finally { setBusy(false); }
  }
  async function invite(contactId: string) {
    setBusy(true); setError(""); setNotice("");
    try {
      const sent = await agencies.invite(agency.id, contactId);
      setNotice(`Invitation emailed to ${sent.email}. The link works once, until ${formatDate(sent.expires_at)}.`);
    } catch (caught) { setError(message(caught, "The invitation was not sent.")); }
    finally { setBusy(false); }
  }

  const given = new Set(agency.jobs.map(job => job.job_id));
  // Roles it already has stay listed even once closed, so they can be taken away.
  const choices = [
    ...agency.jobs.map(job => ({ job_id: job.job_id, title: job.title, reference: job.reference, closed: job.status !== "open" })),
    ...openJobs.filter(job => !given.has(job.job_id)).map(job => ({ job_id: job.job_id, title: job.title, reference: job.reference, closed: false })),
    // One order whatever is ticked, so a role does not jump when it is given.
  ].sort((a, b) => a.title.localeCompare(b.title) || a.reference.localeCompare(b.reference));
  const toggle = (jobId: string, on: boolean) =>
    void run(() => agencies.setJobs(agency.id, on ? [...given, jobId] : [...given].filter(id => id !== jobId)));

  return <section className="panel agency-panel" aria-label={agency.name}>
    <div className="panel-head">
      <div>
        <h2>{agency.name}{!agency.is_active && <span className="status-badge status-cancelled"><span className="status-dot"/>Switched off</span>}</h2>
        <p>{agency.submissions} submitted · {agency.hires} hired</p>
      </div>
      <button type="button" className="secondary" disabled={busy}
        onClick={() => void run(() => agencies.change(agency.id, { name: agency.name, terms: agency.terms, is_active: !agency.is_active }),
          agency.is_active ? "Switched off. Its contacts can no longer sign in." : "Switched back on.")}>
        {agency.is_active ? "Switch off" : "Switch on"}</button>
    </div>
    <div className="agency-body">
      {notice && <p className="calendar-notice" role="status">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      <div className="agency-part">
        <h3>Who can sign in</h3>
        {!agency.contacts.length && <p className="muted">Nobody yet. Add the recruiters at {agency.name} who work on your roles.</p>}
        {!!agency.contacts.length && <ul className="agency-contacts">
          {agency.contacts.map(contact => <li key={contact.id}>
            <span><strong>{contact.full_name}</strong><span className="muted">{contact.email} · {!contact.is_active ? "Switched off" : contact.last_seen_at ? `Last here ${formatDate(contact.last_seen_at)}` : "Has not signed in yet"}</span></span>
            <span className="job-actions">
              {contact.is_active && agency.is_active && <button type="button" className="secondary" disabled={busy} onClick={() => void invite(contact.id)}>
                <Icon name="mail" size={16}/>{contact.last_seen_at ? "Email a sign-in link" : "Invite"}<span className="sr-only"> {contact.full_name}</span></button>}
              <button type="button" className="link" disabled={busy}
                onClick={() => void run(() => agencies.switchContact(agency.id, contact.id, !contact.is_active))}>
                {contact.is_active ? "Switch off" : "Switch on"}<span className="sr-only"> {contact.full_name}</span></button>
            </span>
          </li>)}
        </ul>}
        <form className="agency-add-contact" aria-label={`Add a contact at ${agency.name}`} onSubmit={event => {
          event.preventDefault();
          void run(() => agencies.addContact(agency.id, email.trim(), fullName.trim())).then(ok => { if (ok) { setEmail(""); setFullName(""); } });
        }}>
          <div><label htmlFor={`contact-name-${agency.id}`}>Name</label>
            <input id={`contact-name-${agency.id}`} required maxLength={200} value={fullName} onChange={e => setFullName(e.target.value)} /></div>
          <div><label htmlFor={`contact-email-${agency.id}`}>Work email</label>
            <input id={`contact-email-${agency.id}`} type="email" required maxLength={320} value={email} onChange={e => setEmail(e.target.value)} /></div>
          <button type="submit" className="secondary" disabled={busy || !email.trim() || !fullName.trim()}>Add contact</button>
        </form>
      </div>

      <div className="agency-part">
        <h3>Roles they work on</h3>
        {!choices.length && <p className="muted">There are no open roles to give.</p>}
        {!!choices.length && <fieldset className="agency-roles" disabled={busy}>
          <legend className="sr-only">Roles {agency.name} works on</legend>
          {choices.map(job => <label key={job.job_id} className="check">
            <input type="checkbox" checked={given.has(job.job_id)} onChange={e => toggle(job.job_id, e.target.checked)} />
            <span>{job.title} <span className="muted">· {job.reference}{job.closed ? " · no longer open" : ""}</span></span>
          </label>)}
        </fieldset>}
        <p className="hint">They see the title, location and description of these roles, and nothing about any other.</p>
      </div>

      <div className="agency-part">
        <h3>Terms</h3>
        {editingTerms
          ? <form onSubmit={event => {
              event.preventDefault();
              void run(() => agencies.change(agency.id, { name: agency.name, terms: terms.trim() || null, is_active: agency.is_active }), "Terms saved.")
                .then(ok => { if (ok) setEditingTerms(false); });
            }}>
              <label className="sr-only" htmlFor={`terms-${agency.id}`}>Terms for {agency.name}</label>
              <textarea id={`terms-${agency.id}`} rows={3} maxLength={4000} value={terms} onChange={e => setTerms(e.target.value)} />
              <div className="note-form-actions">
                <button type="submit" disabled={busy}>Save terms</button>
                <button type="button" className="secondary" disabled={busy} onClick={() => { setTerms(agency.terms ?? ""); setEditingTerms(false); }}>Cancel</button>
              </div>
            </form>
          : <p className="agency-terms">{agency.terms ? agency.terms : <span className="muted">None recorded.</span>}{" "}
              <button type="button" className="link" onClick={() => setEditingTerms(true)}>{agency.terms ? "Edit" : "Add terms"}<span className="sr-only"> for {agency.name}</span></button></p>}
      </div>
    </div>
  </section>;
}

function Received() {
  const { data: rows, error, retry } = useLoad<ReceivedSubmission[]>(
    () => agencies.received(), "Could not load submissions.");

  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!rows) return <Skeleton label="Loading submissions…" shape="table" count={5} />;
  if (!rows.length) return <EmptyState icon="people" title="Nothing submitted yet"
    description="People agencies put forward for roles you can see will appear here." />;

  return <section className="panel">
    <div className="table-scroll" role="region" aria-label="Agency submissions" tabIndex={0}><table>
      <thead><tr><th>Person</th><th>Role</th><th>Agency</th><th>Where they are</th><th>Submitted</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.submission_id}>
        <td><Link to={`/candidates/${row.candidate_id}`} onClick={() => rememberList("Agency submissions", rows.map(item => item.candidate_id))}>{row.candidate_name ?? "Unnamed candidate"}</Link>
          {row.note && <p className="hint">“{row.note}”</p>}</td>
        <td>{row.job_title ?? "A role you cannot view"}</td>
        <td>{row.agency_name}{row.contact_name && <p className="hint">{row.contact_name}</p>}</td>
        <td>{row.already_on_role
          ? <span className="muted">Already on this role when submitted</span>
          : row.application_status
            ? <><StatusBadge value={row.application_status} />{row.application_status === "active" && row.stage_name ? ` ${row.stage_name}` : ""}</>
            : "—"}
          {!row.already_on_role && row.known_before && <p className="hint">You already had a record for this person.</p>}</td>
        <td>{formatDate(row.submitted_at)}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

/** On a candidate's profile: which agencies put them forward. Nothing when none did. */
export function AgencySubmissionsCard({ candidateId }: { candidateId: string }) {
  // A profile with no agency behind it shows nothing at all, so a failure here
  // is silent by design: it is an aside, never the reason a profile looks broken.
  const { data } = useLoad(() => agencies.forCandidate(candidateId), "", { deps: [candidateId] });
  const rows = data ?? [];
  if (!rows.length) return null;
  return <section className="card side-card">
    <h2>Submitted by an agency</h2>
    <ul className="side-list referrals">
      {rows.map(row => <li key={row.submission_id}>
        <strong>{row.agency_name}</strong>
        <span className="muted">
          {row.job_title ?? "a role you cannot view"}{row.contact_name ? ` · ${row.contact_name}` : ""} · {formatDate(row.submitted_at)}
        </span>
        {row.note && <p className="description">“{row.note}”</p>}
        {row.already_on_role && <p className="hint">Already on this role when the agency sent them.</p>}
        {!row.already_on_role && row.known_before && <p className="hint">You already had a record for this person.</p>}
      </li>)}
    </ul>
  </section>;
}

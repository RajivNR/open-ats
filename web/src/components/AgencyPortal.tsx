/**
 * The agency portal: an outside recruiter's own view.
 *
 * No account and no password, like the candidate portal. Migration 0138
 * decides what a session reaches: the roles the agency was given, the people
 * it put forward, and a broad outcome for each. Nothing of the workspace.
 */

import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "../api/client";
import { agencyPortal, agencyProgressBadge, agencyProgressLabels, type AgencyJob, type AgencyOverview } from "../api/agencies";
import type { components } from "../api/schema";
import { formatDate } from "../dates";
import { FormattedText } from "../formatting";
import { BrandedPage } from "./CareersSite";

type Brand = components["schemas"]["PublicOrg"];

/** Ask for a link to the portal. */
export function AgencySignIn() {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const [organization, setOrganization] = useState("");
  const [brand, setBrand] = useState<Brand | null>(null);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    agencyPortal.organization(slug).then(result => { if (live) { setOrganization(result.name); setBrand(result.brand ?? null); } })
      .catch(() => { if (live) setError("There is no agency portal at this address."); });
    // Someone already signed in here goes straight in.
    agencyPortal.me()
      .then(me => { if (live && me.organization_slug === slug) navigate("/agency", { replace: true }); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [slug, navigate]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      setSent((await agencyPortal.requestLink(slug, email)).message);
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <BrandedPage brand={brand} className="portal">
      <h1>Agency portal</h1>
      {sent ? (
        <section className="apply" role="status">
          <h2>Check your email</h2>
          <p>{sent}</p>
          <button type="button" className="link" onClick={() => setSent("")}>Use a different address</button>
        </section>
      ) : (
        <form className="apply" aria-label="Get a sign-in link" onSubmit={submit}>
          <p>For recruitment agencies working with {organization || "us"}. Enter the work email we have for you and we will send a link to sign in. There is no password.</p>
          <label htmlFor="agency-email">Work email</label>
          <input id="agency-email" type="email" required autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} />
          {error && <p className="error" role="alert">{error}</p>}
          <button type="submit" disabled={busy || !email}>{busy ? "Sending…" : "Email me a link"}</button>
        </form>
      )}
    </BrandedPage>
  );
}

/** The link from the email: exchange it for a session, then go to the portal. */
export function AgencyLinkExchange() {
  const navigate = useNavigate();
  const [error, setError] = useState("");

  useEffect(() => {
    const token = window.location.hash.replace(/^#/, "");
    // Taken out of the address at once, so it is not left in history or shared by accident.
    window.history.replaceState(null, "", window.location.pathname);
    if (!token) { setError("This link is incomplete. Open it again from your email."); return; }
    agencyPortal.startSession(token)
      .then(() => navigate("/agency", { replace: true }))
      .catch(caught => setError(errorMessage(caught, "This sign-in link did not work.")));
  }, [navigate]);

  return (
    <div className="careers portal">
      <h1>Agency portal</h1>
      {error ? <p role="alert">{error}</p> : <p className="muted">Signing you in…</p>}
    </div>
  );
}

function facts(job: AgencyJob): string {
  return [job.reference, job.department, job.locations.join(", "), job.is_remote ? "Remote" : ""].filter(Boolean).join(" · ");
}

export function AgencyHome() {
  const [overview, setOverview] = useState<AgencyOverview | null>(null);
  const [brand, setBrand] = useState<Brand | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [submittingFor, setSubmittingFor] = useState<string | null>(null);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    agencyPortal.me().then(result => {
      if (!live) return;
      setOverview(result);
      agencyPortal.organization(result.organization_slug).then(org => { if (live) setBrand(org.brand ?? null); }).catch(() => undefined);
    }).catch(caught => {
      if (!live) return;
      if (caught instanceof ApiError && caught.status === 401) setSignedOut(true);
      else setLoadError(errorMessage(caught, "Could not load the agency portal."));
    });
    return () => { live = false; };
  }, []);

  if (signedOut) return <div className="careers portal"><h1>Agency portal</h1><p>Your session has ended. Open the link in your invitation, or ask for a new sign-in link at the address the hiring team gave you.</p></div>;
  if (loadError) return <div className="careers portal"><h1>Agency portal</h1><p role="alert">{loadError}</p></div>;
  if (!overview) return <p className="centred muted">Loading the agency portal…</p>;

  const job = overview.jobs.find(item => item.job_id === submittingFor) ?? null;

  return (
    <BrandedPage brand={brand} className="portal agency-portal">
      {!brand && <p className="eyebrow">{overview.organization_name}</p>}
      <h1>{overview.agency_name}</h1>
      <p className="muted">Signed in as {overview.contact_name} ({overview.email}) · <button type="button" className="link" onClick={() => void agencyPortal.signOut().then(() => setSignedOut(true))}>Sign out</button></p>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}

      {job
        ? <SubmissionForm job={job} organization={overview.organization_name} onCancel={() => setSubmittingFor(null)}
            onDone={(next, text) => { setOverview(next); setNotice(text); setSubmittingFor(null); }} />
        : <section className="apply" aria-label="Roles you are working on">
            <h2>Roles you are working on</h2>
            {!overview.jobs.length && <p className="muted">{overview.organization_name} has not given {overview.agency_name} any open roles at the moment.</p>}
            {overview.jobs.map(item => (
              <div key={item.job_id} className="portal-row agency-role">
                <div>
                  <strong>{item.title}</strong>
                  <span className="muted">{facts(item)}</span>
                  {item.description_md && <details className="optional-details">
                    <summary>Role description<span className="sr-only"> for {item.title}</span></summary>
                    <FormattedText text={item.description_md} />
                  </details>}
                </div>
                <button type="button" onClick={() => { setNotice(""); setSubmittingFor(item.job_id); }}>Submit someone<span className="sr-only"> for {item.title}</span></button>
              </div>
            ))}
          </section>}

      <section className="apply" aria-label="People you have submitted">
        <h2>People you have submitted</h2>
        {!overview.submissions.length && <p className="muted">Nobody yet.</p>}
        {!!overview.submissions.length && <p className="hint">You will see here when someone is being considered and how it ends. Interview feedback and the reasons behind decisions stay with the hiring team.</p>}
        {overview.submissions.map(row => (
          <div key={row.submission_id} className="portal-row">
            <div>
              <strong>{row.candidate_name ?? "Removed at their request"}</strong>
              <span className="muted">{row.job_title} · {formatDate(row.submitted_at)}{row.submitted_by ? ` · ${row.submitted_by}` : ""}</span>
              {row.progress === "already_on_role" && <span className="muted">{overview.organization_name} was already considering this person for the role when you sent them.</span>}
            </div>
            <span className={`status-badge status-${agencyProgressBadge[row.progress]}`}><span className="status-dot"/>{agencyProgressLabels[row.progress]}</span>
          </div>
        ))}
      </section>
    </BrandedPage>
  );
}

function SubmissionForm({ job, organization, onDone, onCancel }: {
  job: AgencyJob; organization: string; onDone: (overview: AgencyOverview, notice: string) => void; onCancel: () => void;
}) {
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [linkedin, setLinkedin] = useState("");
  const [note, setNote] = useState("");
  const [resume, setResume] = useState<File | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!agreed) { setError("Check with them first, then tick the box to confirm they agreed."); return; }
    setBusy(true); setError("");
    const name = `${firstName.trim()} ${lastName.trim()}`;
    let result;
    try {
      result = await agencyPortal.submit({
        job_id: job.job_id, first_name: firstName.trim(), last_name: lastName.trim(), email: email.trim(),
        phone: phone.trim() || null, linkedin_url: linkedin.trim() || null, note: note.trim() || null,
        candidate_agreed: agreed,
      });
    } catch (caught) {
      setError(errorMessage(caught, "Could not send the submission."));
      setBusy(false);
      return;
    }
    if (result.already_on_role) {
      onDone(result.overview, `${organization} was already considering ${name} for ${job.title}, so they are not recorded as introduced by you.`);
      return;
    }
    if (!result.created) {
      onDone(result.overview, `You had already submitted ${name} for ${job.title}. Nothing has changed.`);
      return;
    }
    const sent = `${name} has been submitted for ${job.title}.`;
    // The submission exists now. A resume that will not attach is worth saying,
    // but not a reason to send the person a second time.
    if (resume) {
      try {
        await agencyPortal.attachResume(result.submission_id, resume);
      } catch (caught) {
        onDone(result.overview, `${sent} Their resume was not attached: ${errorMessage(caught, "the upload failed")}. Please send it to the hiring team directly.`);
        return;
      }
    }
    onDone(result.overview, sent);
  }

  return <form className="apply" onSubmit={submit} aria-label={`Submit someone for ${job.title}`}>
    <h2>Submit someone for {job.title}</h2>
    <p className="muted">{facts(job)}</p>
    <fieldset disabled={busy}>
      <legend>Who you are putting forward</legend>
      <div className="pair">
        <div><label htmlFor="submission-first">First name</label><input id="submission-first" required maxLength={100} value={firstName} onChange={e => setFirstName(e.target.value)} /></div>
        <div><label htmlFor="submission-last">Last name</label><input id="submission-last" required maxLength={100} value={lastName} onChange={e => setLastName(e.target.value)} /></div>
      </div>
      <label htmlFor="submission-email">Their email</label>
      <input id="submission-email" type="email" required maxLength={320} value={email} onChange={e => setEmail(e.target.value)} />
      <p className="hint">Their own address, not yours: it is how {organization} checks whether it already knows them.</p>
      <label htmlFor="submission-phone">Phone (optional)</label><input id="submission-phone" maxLength={50} value={phone} onChange={e => setPhone(e.target.value)} />
      <label htmlFor="submission-linkedin">LinkedIn (optional)</label>
      <input id="submission-linkedin" maxLength={500} placeholder="linkedin.com/in/name" value={linkedin} onChange={e => setLinkedin(e.target.value)} />
      <label htmlFor="submission-resume">Resume (optional)</label>
      <input id="submission-resume" type="file" accept=".pdf,.docx,.txt,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={e => setResume(e.target.files?.[0] ?? null)} />
      <p className="hint">PDF, DOCX or plain text.</p>
      <label htmlFor="submission-note">Notes for the hiring team (optional)</label>
      <textarea id="submission-note" maxLength={4000} value={note} onChange={e => setNote(e.target.value)}
        placeholder="Why they fit, notice period, pay expectations" />
      <label className="check"><input type="checkbox" checked={agreed} onChange={e => setAgreed(e.target.checked)} />
        <span>They know I am putting them forward to {organization} for this role, and agreed to it.</span></label>
    </fieldset>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="job-actions">
      <button type="submit" disabled={busy}>{busy ? "Sending…" : "Submit"}</button>
      <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

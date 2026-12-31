/**
 * Sourcing: put people forward for the roles you were made a sourcer on.
 *
 * A sourcer fills the top of the funnel and decides nothing. The person lands
 * at the first stage with "Sourced" as their source and the note below on the
 * application; the recruiter takes it from there.
 */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { sourcing, type SourceableJob } from "../api/sourcing";
import { EmptyState, ErrorState, PageHeading, Skeleton } from "../components/ui";

const message = (caught: unknown, fallback: string) => caught instanceof ApiError ? caught.message : fallback;

export function SourcingPage() {
  const [jobs, setJobs] = useState<SourceableJob[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [jobId, setJobId] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [linkedin, setLinkedin] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const firstField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let live = true;
    setLoadError("");
    sourcing.jobs().then(rows => {
      if (!live) return;
      setJobs(rows);
      // One role needs no choosing.
      if (rows.length === 1) setJobId(rows[0]!.job_id);
    }).catch(e => { if (live) setLoadError(message(e, "Could not load your roles.")); });
    return () => { live = false; };
  }, [attempt]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setDone(null);
    const name = `${firstName.trim()} ${lastName.trim()}`;
    const role = jobs?.find(j => j.job_id === jobId)?.title ?? "the role";
    try {
      const result = await sourcing.submit({
        job_id: jobId, first_name: firstName.trim(), last_name: lastName.trim(), email: email.trim(),
        phone: phone.trim() || null, linkedin_url: linkedin.trim() || null, note: note.trim() || null,
      });
      setDone(result.already_on_role
        ? `${name} is already on ${role}, so nothing was added and their record is unchanged.`
        : `${name} is now on ${role} at the first stage. The recruiter takes it from here.`);
      // Ready for the next person on the same role.
      setFirstName(""); setLastName(""); setEmail(""); setPhone(""); setLinkedin(""); setNote("");
      // The form was disabled while saving, which drops focus; put it back where the next person starts.
      requestAnimationFrame(() => firstField.current?.focus());
    } catch (caught) {
      setError(message(caught, "Could not put them forward."));
    } finally {
      setBusy(false);
    }
  }

  return <div className="page narrow sourcing-page">
    <PageHeading eyebrow="Sourcing" title="Sourcing"
      description="Put people forward for the roles you source for. They join at the first stage, and the recruiter takes it from there." />
    {loadError && <ErrorState message={loadError} onRetry={() => setAttempt(n => n + 1)} />}
    {!jobs && !loadError && <Skeleton label="Loading your roles…" shape="rows" count={3} />}
    {jobs && !jobs.length && <EmptyState icon="jobs" title="No roles to source for"
      description="When a recruiter adds you to a job's hiring team as a sourcer, the role appears here while it is open." />}
    {jobs && jobs.length > 0 && <>
      {done && <p className="notice" role="status">{done}</p>}
      <form className="apply form-card" onSubmit={submit} aria-label="Put someone forward">
        <fieldset disabled={busy}>
          <label htmlFor="sourcing-job">Role</label>
          <select id="sourcing-job" required value={jobId} onChange={e => setJobId(e.target.value)}>
            {jobs.length > 1 && <option value="">Choose a role…</option>}
            {jobs.map(j => <option key={j.job_id} value={j.job_id}>{j.title} · {j.reference}{j.department ? ` · ${j.department}` : ""}{j.is_remote ? " · Remote" : j.locations.length ? ` · ${j.locations.join(", ")}` : ""}</option>)}
          </select>
        </fieldset>
        <fieldset disabled={busy}>
          <legend>Who you found</legend>
          <div className="pair">
            <div><label htmlFor="sourcing-first">First name</label><input ref={firstField} id="sourcing-first" required maxLength={100} value={firstName} onChange={e => setFirstName(e.target.value)} /></div>
            <div><label htmlFor="sourcing-last">Last name</label><input id="sourcing-last" required maxLength={100} value={lastName} onChange={e => setLastName(e.target.value)} /></div>
          </div>
          <label htmlFor="sourcing-email">Email</label>
          <input id="sourcing-email" type="email" required maxLength={320} value={email} onChange={e => setEmail(e.target.value)} />
          <p className="hint">Matched by email: someone already on the role is left exactly as they are.</p>
          <label htmlFor="sourcing-phone">Phone (optional)</label>
          <input id="sourcing-phone" maxLength={50} value={phone} onChange={e => setPhone(e.target.value)} />
          <label htmlFor="sourcing-linkedin">LinkedIn (optional)</label>
          <input id="sourcing-linkedin" maxLength={500} placeholder="linkedin.com/in/name" value={linkedin} onChange={e => setLinkedin(e.target.value)} />
          <label htmlFor="sourcing-note">Why they are worth a look (optional)</label>
          <textarea id="sourcing-note" maxLength={4000} value={note} onChange={e => setNote(e.target.value)} />
          <p className="hint">Saved as a note on their application for the hiring team.</p>
        </fieldset>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="note-form-actions">
          <button type="submit" disabled={busy || !jobId}>{busy ? "Adding…" : "Put them forward"}</button>
        </div>
      </form>
    </>}
  </div>;
}

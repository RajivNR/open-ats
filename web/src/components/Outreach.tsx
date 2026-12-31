/**
 * Outreach sequences (migration 0080): writing sequences, the people in them,
 * and starting or stopping someone from their profile.
 *
 * Each email goes from the person who started the sequence, as ordinary
 * correspondence. A sequence stops by itself when the person replies, opts
 * out or applies; every email carries a link to stop them.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, errorMessage, type JobSummary } from "../api/client";
import {
  STOP_REASON, enrollmentStatus, outreachApi,
  type CandidateOutreach, type OutreachEnrollmentRow, type OutreachSequenceRow, type OutreachStepInput,
} from "../api/outreach";
import { useAuth } from "../auth";
import { ConfirmRemove, EmptyState, ErrorState, PageHeading } from "./ui";
import { formatDate } from "../dates";

const when = (iso: string) => formatDate(iso);
const PLACEHOLDER_HINT = "{{first_name}}, {{job_title}}, {{sender_name}} and {{organization}} are filled in for each person.";
const blankStep = (first: boolean): OutreachStepInput => ({ wait_days: first ? 0 : 3, subject: "", body: "" });

function SequenceEditor({ sequence, onSaved, onCancel }: {
  sequence: OutreachSequenceRow | null; onSaved: (saved: OutreachSequenceRow) => void; onCancel: () => void;
}) {
  const [name, setName] = useState(sequence?.name ?? "");
  const [active, setActive] = useState(sequence?.is_active ?? true);
  const [steps, setSteps] = useState<OutreachStepInput[]>(
    sequence?.steps.map(({ wait_days, subject, body }) => ({ wait_days, subject, body })) ?? [blankStep(true)]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function change(index: number, patch: Partial<OutreachStepInput>) {
    setSteps((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const body = { name: name.trim(), is_active: active, steps: steps.map((step) => ({ ...step, subject: step.subject.trim(), body: step.body.trim() })) };
      onSaved(sequence ? await outreachApi.saveSequence(sequence.id, body) : await outreachApi.createSequence(body));
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the sequence."));
    } finally {
      setBusy(false);
    }
  }

  const ready = name.trim() && steps.every((step) => step.subject.trim() && step.body.trim());
  return <form className="card notes-card sequence-editor" aria-label={sequence ? `Edit ${sequence.name}` : "New sequence"} onSubmit={(event) => void save(event)}>
    <h2>{sequence ? `Edit “${sequence.name}”` : "New sequence"}</h2>
    <label htmlFor="sequence-name">Name</label>
    <input id="sequence-name" required maxLength={120} value={name} placeholder="Senior engineers, first approach" onChange={(event) => setName(event.target.value)} />
    <p className="form-hint">{PLACEHOLDER_HINT} The first email also says how their details were found, and every email has a link to stop them.</p>
    <ol className="sequence-steps">
      {steps.map((step, index) => <li key={index}>
        <div className="sequence-step-head">
          <strong>Email {index + 1}</strong>
          <label className="inline-number">{index === 0 ? "Days after starting" : "Days after the email before"}
            <input type="number" min={0} max={60} value={step.wait_days}
              onChange={(event) => change(index, { wait_days: Math.max(0, Math.min(60, Number(event.target.value))) })} />
          </label>
          {steps.length > 1 && <button type="button" className="link" onClick={() => setSteps((rows) => rows.filter((_, i) => i !== index))}
            aria-label={`Remove email ${index + 1}`}>Remove</button>}
        </div>
        <label htmlFor={`step-subject-${index}`}>Subject</label>
        <input id={`step-subject-${index}`} required maxLength={300} value={step.subject} onChange={(event) => change(index, { subject: event.target.value })} />
        <label htmlFor={`step-body-${index}`}>Message</label>
        <textarea id={`step-body-${index}`} required rows={6} maxLength={10000} value={step.body}
          placeholder={index === 0 ? "Hi {{first_name}}, I'm {{sender_name}} at {{organization}}…" : "Hi {{first_name}}, following up on my note…"}
          onChange={(event) => change(index, { body: event.target.value })} />
      </li>)}
    </ol>
    {steps.length < 10 && <button type="button" className="link" onClick={() => setSteps((rows) => [...rows, blankStep(false)])}>Add a follow-up email</button>}
    <label className="check"><input type="checkbox" checked={active} onChange={(event) => setActive(event.target.checked)} />
      Available to start people on</label>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="job-actions">
      <button type="submit" disabled={busy || !ready}>{busy ? "Saving…" : "Save sequence"}</button>
      <button type="button" className="link" onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

/** The Outreach page: sequences, and the people in them. */
export function OutreachPage() {
  const [sequences, setSequences] = useState<OutreachSequenceRow[] | null>(null);
  const [people, setPeople] = useState<OutreachEnrollmentRow[] | null>(null);
  const [activeOnly, setActiveOnly] = useState(true);
  const [editing, setEditing] = useState<OutreachSequenceRow | "new" | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const loadSequences = useCallback(() => outreachApi.sequences().then(setSequences), []);
  const loadPeople = useCallback(() => outreachApi.enrollments(activeOnly).then(setPeople), [activeOnly]);
  useEffect(() => { loadSequences().catch((caught) => setError(errorMessage(caught, "Could not load sequences."))); }, [loadSequences]);
  useEffect(() => { loadPeople().catch((caught) => setError(errorMessage(caught, "Could not load who is in outreach."))); }, [loadPeople]);

  async function run(work: () => Promise<unknown>, failure: string) {
    setBusy(true); setError("");
    try { await work(); await Promise.all([loadSequences(), loadPeople()]); }
    catch (caught) { setError(errorMessage(caught, failure)); }
    finally { setBusy(false); }
  }

  return <div className="page outreach-page">
    <PageHeading eyebrow="Sourcing" title="Outreach" description="A few emails to people who have not applied, sent from you, stopping when they reply."
      actions={!editing && <button type="button" onClick={() => setEditing("new")}>New sequence</button>} />
    {error && <ErrorState message={error} onRetry={() => { setError(""); void loadSequences(); void loadPeople(); }} />}
    {editing && <SequenceEditor sequence={editing === "new" ? null : editing} onCancel={() => setEditing(null)}
      onSaved={() => { setEditing(null); void loadSequences(); }} />}

    <section className="panel" aria-label="Sequences">
      <header className="panel-head"><div><h2>Sequences</h2><p>Start someone on one from their profile, or a whole talent pool from the pool.</p></div></header>
      {sequences === null ? <p className="muted panel-intro">Loading…</p> : sequences.length === 0
        ? <EmptyState icon="mail" title="No sequences yet" description="Write a short series of emails once, and start people on it from their profile." />
        : <ul className="settings-list sequence-list">{sequences.map((sequence) => <li key={sequence.id} className={sequence.is_active ? "" : "inactive"}>
            <span><strong>{sequence.name}</strong>
              <span className="muted"> · {spanLabel(sequence.steps.length, sequence.steps.reduce((days, step) => days + step.wait_days, 0))}
                {" "}· {sequence.active_people} in it now{sequence.is_active ? "" : " · switched off"}</span></span>
            <span className="row-actions">
              <button type="button" className="link" onClick={() => setEditing(sequence)}>Edit</button>
              <ConfirmRemove what={`the sequence ${sequence.name}`} busy={busy}
                onConfirm={() => void run(() => outreachApi.deleteSequence(sequence.id), "Could not delete the sequence.")} />
            </span>
          </li>)}</ul>}
    </section>

    <section className="panel" aria-label="People in outreach">
      <header className="panel-head"><div><h2>People</h2><p>Who is being contacted, and how far each has got.</p></div>
        <label className="check inline"><input type="checkbox" checked={!activeOnly} onChange={(event) => setActiveOnly(!event.target.checked)} />Include finished and stopped</label></header>
      {people === null ? <p className="muted panel-intro">Loading…</p> : people.length === 0
        ? <p className="muted panel-intro">Nobody is in a sequence{activeOnly ? " right now" : " yet"}.</p>
        : <div className="table-scroll"><table className="settings-table" aria-label="People in outreach">
            <thead><tr><th scope="col">Person</th><th scope="col">Sequence</th><th scope="col">From</th><th scope="col">Progress</th><th scope="col">Next email</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{people.map((row) => <tr key={row.id}>
              <td><Link to={`/candidates/${row.candidate_id}`}>{row.candidate_name}</Link>{row.job_title && <span className="muted"> · {row.job_title}</span>}</td>
              <td>{row.sequence_name}</td>
              <td>{row.sender_name ?? "—"}</td>
              <td>{enrollmentStatus(row)}</td>
              <td>{row.status === "active" && row.next_send_at ? when(row.next_send_at) : "—"}</td>
              <td>{row.status === "active" && <button type="button" className="link" disabled={busy}
                onClick={() => void run(() => outreachApi.stop(row.id), "Could not stop it.")}>Stop</button>}</td>
            </tr>)}</tbody>
          </table></div>}
    </section>
  </div>;
}

/** On a profile: whether this person is in a sequence, and starting one. */
export function OutreachCard({ candidateId }: { candidateId: string }) {
  const { identity } = useAuth();
  const runs = !!identity && ["owner", "admin", "recruiter"].includes(identity.role);
  const [state, setState] = useState<CandidateOutreach | null>(null);
  const [sequences, setSequences] = useState<OutreachSequenceRow[]>([]);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [starting, setStarting] = useState(false);
  const [choice, setChoice] = useState({ sequence: "", job: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    // A side card: anything unexpected leaves it out rather than taking the profile down.
    outreachApi.forCandidate(candidateId)
      .then((found) => { if (live) setState(Array.isArray(found?.enrollments) ? found : null); })
      .catch(() => { if (live) setState(null); });
    return () => { live = false; };
  }, [candidateId]);

  function open() {
    setStarting(true); setError("");
    outreachApi.sequences().then((rows) => setSequences(rows.filter((row) => row.is_active))).catch(() => setSequences([]));
    api.jobs().then((rows) => setJobs(rows.filter((job) => job.status === "open"))).catch(() => setJobs([]));
  }

  async function act(work: () => Promise<CandidateOutreach | OutreachEnrollmentRow>) {
    setBusy(true); setError("");
    try {
      const result = await work();
      setState("enrollments" in result ? result : await outreachApi.forCandidate(candidateId));
      setStarting(false);
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
    } finally {
      setBusy(false);
    }
  }

  if (!state || (!runs && !state.enrollments.length)) return null;
  const current = state.enrollments.find((row) => row.status === "active");
  const past = state.enrollments.filter((row) => row.status !== "active");
  const picked = sequences.find((row) => row.id === choice.sequence);

  return <section className="card side-card outreach-card" aria-label="Outreach">
    <h2>Outreach</h2>
    {current ? <div className="outreach-current">
      <p><strong>{current.sequence_name}</strong>{current.job_title ? ` · ${current.job_title}` : ""}</p>
      <p className="muted">{enrollmentStatus(current)} · from {current.sender_name ?? "someone who left"}
        {current.next_send_at ? ` · next ${when(current.next_send_at)}` : ""}</p>
      {runs && <button type="button" className="link danger-link" disabled={busy} onClick={() => void act(() => outreachApi.stop(current.id))}>Stop</button>}
    </div> : runs && (state.blocked
      ? <p className="muted">{state.blocked}</p>
      : !starting && <button type="button" className="secondary" onClick={open}>Start outreach</button>)}
    {starting && <form className="outreach-start" aria-label="Start outreach" onSubmit={(event) => {
      event.preventDefault();
      void act(() => outreachApi.start(candidateId, choice.sequence, choice.job || null));
    }}>
      <label htmlFor={`sequence-${candidateId}`}>Sequence</label>
      <select id={`sequence-${candidateId}`} value={choice.sequence} onChange={(event) => setChoice({ ...choice, sequence: event.target.value })}>
        <option value="">Choose one…</option>
        {sequences.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select>
      {sequences.length === 0 && <p className="form-hint">No sequences yet. <Link to="/outreach">Write one</Link>.</p>}
      <label htmlFor={`sequence-job-${candidateId}`}>About the role{picked?.names_job ? "" : " (optional)"}</label>
      <select id={`sequence-job-${candidateId}`} value={choice.job} onChange={(event) => setChoice({ ...choice, job: event.target.value })}>
        <option value="">{picked?.names_job ? "Choose a job…" : "No particular job"}</option>
        {jobs.map((job) => <option key={job.job_id} value={job.job_id}>{job.title} · {job.reference}</option>)}
      </select>
      <p className="form-hint">The emails go from you. They stop if this person replies, asks to stop or applies.</p>
      <div className="job-actions">
        <button type="submit" disabled={busy || !choice.sequence || (!!picked?.names_job && !choice.job)}>{busy ? "Starting…" : "Start"}</button>
        <button type="button" className="link" onClick={() => setStarting(false)}>Cancel</button>
      </div>
    </form>}
    {error && <p className="error" role="alert">{error}</p>}
    {past.length > 0 && <ul className="side-list outreach-history">{past.map((row) => <li key={row.id}>
      <span>{row.sequence_name}</span>
      <span className="muted">{when(row.started_at)}{row.ended_at ? ` – ${when(row.ended_at)}` : ""} · {row.status === "stopped" ? STOP_REASON[row.stop_reason ?? ""] ?? row.stop_reason : "Finished"}</span>
    </li>)}</ul>}
  </section>;
}

/** "1 email, sent straight away", "3 emails over 10 days". */
function spanLabel(emails: number, days: number): string {
  const count = `${emails} email${emails === 1 ? "" : "s"}`;
  if (days === 0) return emails === 1 ? `${count}, sent straight away` : `${count}, all on the first day`;
  return `${count} over ${days} day${days === 1 ? "" : "s"}`;
}

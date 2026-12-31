/**
 * Data subject requests and retention.
 *
 * Requests are listed by deadline because the law counts from receipt. Erasure
 * cannot be undone, so both routes to it make the administrator type what they
 * are confirming rather than click through.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { kindLabels, privacy, statusLabels, subjectLabels, type DataRequest, type DataRequestDetail, type NewDataRequest, type RequestState, type RetentionOverview, type RetentionPolicy } from "../api/privacy";
import { EmptyState, ErrorState, Icon, LoadingState, PageHeading, Skeleton, StatusBadge } from "../components/ui";
import { errorMessage } from "../api/client";
import { formatDate } from "../dates";

const when = (value: string) => formatDate(value);
const badge: Record<DataRequest["status"], string> = { received: "needs_review", verifying: "on_hold", in_progress: "scheduled", completed: "completed", refused: "rejected", withdrawn: "cancelled" };

function deadline(item: DataRequest) {
  if (["completed", "refused", "withdrawn"].includes(item.status)) return `Closed ${item.completed_at ? when(item.completed_at) : ""}`;
  const days = Math.ceil(item.days_remaining);
  return item.is_overdue ? `Overdue by ${Math.abs(days)} day${Math.abs(days) === 1 ? "" : "s"}` : `Due in ${days} day${days === 1 ? "" : "s"} (${when(item.due_at)})`;
}

export function PrivacyPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "retention" ? "retention" : "requests";
  return <div className="page">
    <PageHeading eyebrow="Data protection" title="Privacy"
      description="Requests from candidates about their data, and how long records are kept before they are anonymized." />
    <nav className="profile-tabs filter-tabs" aria-label="Privacy sections">
      <button aria-pressed={tab === "requests"} className={tab === "requests" ? "active" : ""} onClick={() => setParams({})}>Data requests</button>
      <button aria-pressed={tab === "retention"} className={tab === "retention" ? "active" : ""} onClick={() => setParams({ tab: "retention" })}>Retention</button>
    </nav>
    {tab === "requests" ? <Requests /> : <Retention />}
  </div>;
}

function Requests() {
  const [state, setState] = useState<RequestState>("open");
  const [rows, setRows] = useState<DataRequest[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [logging, setLogging] = useState(false);
  const reload = () => setVersion(v => v + 1);
  useEffect(() => {
    let live = true;
    setRows(null); setError("");
    privacy.requests(state).then(r => { if (live) setRows(r); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load requests.")); });
    return () => { live = false; };
  }, [state, version]);

  return <>
    <div className="page-toolbar">
      <nav className="segmented" aria-label="Which requests">
        {(["open", "closed", "all"] as const).map(value => <button key={value} type="button" aria-pressed={state === value} className={state === value ? "active" : ""}
          onClick={() => { setState(value); setSelected(null); }}>{{ open: "Open", closed: "Closed", all: "All" }[value]}</button>)}
      </nav>
      {!logging && <button type="button" onClick={() => setLogging(true)}><Icon name="plus" size={16}/>Log a data request</button>}
    </div>
    {logging && <section className="card" aria-label="New data request"><h2>Log a data request</h2>
      <NewRequestForm onCancel={() => setLogging(false)} onCreated={id => { setLogging(false); setState("open"); setSelected(id); reload(); }} />
    </section>}
    {error && <ErrorState message={error} onRetry={reload} />}
    {!rows && !error && <Skeleton label="Loading requests…" shape="table" count={4} />}
    {rows && !rows.length && <EmptyState icon="shield" title={state === "open" ? "No open requests" : "No requests"} description="Log a request on the day it arrives: the one-month deadline runs from receipt." />}
    {rows && !!rows.length && <section className="panel"><div className="table-scroll"><table>
      <thead><tr><th>Subject</th><th>Request</th><th>Status</th><th>Deadline</th><th>Record</th><th><span className="sr-only">Open</span></th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.id}>
        <td>{r.subject_email}</td><td>{kindLabels[r.kind]}</td>
        <td><StatusBadge value={badge[r.status]} /> {statusLabels[r.status]}</td>
        <td className={r.is_overdue ? "error" : undefined}>{deadline(r)}</td>
        <td>{r.candidate_redacted ? "Erased" : r.candidate_id ? (r.candidate_name ?? "Linked") : "Not linked"}</td>
        <td><button className="secondary" onClick={() => setSelected(r.id)}>Open{" "}<span className="sr-only">request from {r.subject_email}</span></button></td>
      </tr>)}</tbody>
    </table></div></section>}
    {selected && <RequestPanel key={`${selected}-${version}`} id={selected} onChanged={reload} onClose={() => setSelected(null)} />}
  </>;
}

function NewRequestForm({ onCreated, onCancel }: { onCreated: (id: string) => void; onCancel: () => void }) {
  const [email, setEmail] = useState("");
  const [kind, setKind] = useState<NewDataRequest["kind"]>("access");
  const [received, setReceived] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try {
      const created = await privacy.createRequest({ subject_email: email, kind, notes: notes || null,
        received_at: received ? new Date(received).toISOString() : null });
      setEmail(""); setNotes(""); setReceived("");
      onCreated(created.id);
    } catch (e) { setError(errorMessage(e, "Could not log the request.")); }
    finally { guard.current = false; setBusy(false); }
  }
  return <form className="workflow-form" onSubmit={submit}><fieldset disabled={busy}><div className="form-grid">
    <label>Subject's email *<input type="email" required value={email} onChange={e => setEmail(e.target.value)} /></label>
    <label>Request *<select value={kind} onChange={e => setKind(e.target.value as NewDataRequest["kind"])}>
      {Object.entries(kindLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    <label>Received<input type="datetime-local" value={received} onChange={e => setReceived(e.target.value)} /><span className="muted">Leave blank for now.</span></label>
    <label>How it arrived<textarea value={notes} onChange={e => setNotes(e.target.value)} placeholder="Email to privacy@, letter, phone call…" /></label>
  </div><div className="note-form-actions"><button type="submit">{busy ? "Logging…" : "Log request"}</button>
    <button type="button" className="secondary" onClick={onCancel}>Cancel</button></div></fieldset>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}

export function RequestPanel({ id, onChanged, onClose }: { id: string; onChanged: () => void; onClose: () => void }) {
  const [item, setItem] = useState<DataRequestDetail | null>(null);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const [notes, setNotes] = useState("");
  const [extendTo, setExtendTo] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const guard = useRef(false);
  useEffect(() => {
    let live = true;
    privacy.request(id).then(r => { if (live) { setItem(r); setNotes(r.notes ?? ""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load the request.")); });
    return () => { live = false; };
  }, [id]);

  async function act(run: () => Promise<DataRequestDetail>) {
    if (guard.current) return;
    guard.current = true; setBusy(true); setActionError("");
    try { const next = await run(); setItem(next); setNotes(next.notes ?? ""); onChanged(); }
    catch (e) { setActionError(errorMessage(e, "Could not update the request.")); }
    finally { guard.current = false; setBusy(false); }
  }

  if (error) return <section className="card notes-card"><ErrorState message={error} /></section>;
  if (!item) return <section className="card notes-card"><LoadingState label="Loading the request…" /></section>;
  const closed = ["completed", "refused", "withdrawn"].includes(item.status);
  const update = (body: Parameters<typeof privacy.updateRequest>[1]) => act(() => privacy.updateRequest(item.id, body));
  const exportable = item.kind === "access" || item.kind === "portability";

  return <section className="card notes-card" aria-labelledby="request-heading">
    <div className="entry-head"><h2 id="request-heading">{kindLabels[item.kind]} · {item.subject_email}</h2>
      <button className="secondary" onClick={onClose}>Close</button></div>
    <p>Received {when(item.received_at)}. <strong className={item.is_overdue ? "error" : undefined}>{deadline(item)}</strong>. Status: {statusLabels[item.status]}{item.handled_by_name && `, last changed by ${item.handled_by_name}`}.</p>
    {item.refusal_reason && <p>Refused: {item.refusal_reason}</p>}

    <h3>Record</h3>
    {item.candidate_id
      ? <p>{item.candidate_redacted ? "Linked to a record whose personal data has been erased." : <>Linked to <Link to={`/candidates/${item.candidate_id}`}>{item.candidate_name ?? "an unnamed candidate"}</Link>.</>}
        {!closed && <button className="link" disabled={busy} onClick={() => void update({ candidate_id: null })}>Unlink</button>}</p>
      : <>
        <p className="muted">Verify the requester's identity before linking. A matching email address is a lead, not proof.</p>
        {item.matches.length ? item.matches.map(m => <div className="workflow-details" key={m.candidate_id}>
          <strong>{m.redacted ? "Erased record" : m.name ?? "Unnamed candidate"}</strong> · {m.emails.join(", ") || "no email"} · {m.applications} application{m.applications === 1 ? "" : "s"}
          {!closed && <button disabled={busy} onClick={() => void update({ candidate_id: m.candidate_id })}>Link {m.name ?? "this record"}</button>}
        </div>) : <p>No candidate record uses this email address.</p>}
      </>}

    {!closed && <>
      <h3>Progress</h3>
      <div className="entry-actions">
        {item.status === "received" && <button disabled={busy} onClick={() => void update({ status: "verifying" })}>Start identity check</button>}
        {["received", "verifying"].includes(item.status) && <button disabled={busy} onClick={() => void update({ status: "in_progress" })}>Identity verified</button>}
        {item.kind !== "erasure" && <button disabled={busy} onClick={() => void update({ status: "completed" })}>Mark completed</button>}
        <button className="secondary" disabled={busy} onClick={() => void update({ status: "withdrawn" })}>Subject withdrew request</button>
      </div>
      <details><summary>Extend the deadline</summary>
        <p className="muted">Up to two further months, where the request is complex or numerous. Tell the subject within the first month, and record why.</p>
        <label>New deadline<input type="date" value={extendTo} onChange={e => setExtendTo(e.target.value)} /></label>
        <button disabled={busy || !extendTo} onClick={() => void update({ due_at: new Date(`${extendTo}T23:59:59`).toISOString(), notes: notes || null })}>Extend deadline</button>
      </details>
      <details><summary>Refuse the request</summary>
        <label>Reason given to the subject *<textarea value={refusal} onChange={e => setRefusal(e.target.value)} /></label>
        <button disabled={busy || !refusal.trim()} onClick={() => void update({ status: "refused", refusal_reason: refusal })}>Refuse request</button>
      </details>
    </>}

    <label>Notes<textarea value={notes} onChange={e => setNotes(e.target.value)} /></label>
    <button className="secondary" disabled={busy || notes === (item.notes ?? "")} onClick={() => void update({ notes })}>Save notes</button>

    {exportable && item.candidate_id && !item.candidate_redacted && <p><a className="button secondary" href={privacy.exportUrl(item.id)}>Download their data (JSON)</a></p>}

    {item.kind === "erasure" && !closed && item.candidate_id && <div className="workflow-details">
      <h3>Erase personal data</h3>
      <p>Removes their name, contact details, documents, notes, messages and equality answers, and redacts free text in decisions, AI records and consent evidence. Open applications are withdrawn. The record that decisions were made, and that this erasure happened, is kept. <strong>This cannot be undone.</strong></p>
      <label>Type {item.subject_email} to confirm<input value={confirmEmail} onChange={e => setConfirmEmail(e.target.value)} autoComplete="off" /></label>
      <button disabled={busy || confirmEmail.trim().toLowerCase() !== item.subject_email.toLowerCase()} onClick={() => void act(() => privacy.erase(item.id, confirmEmail))}>Erase and complete request</button>
    </div>}
    {actionError && <p role="alert" className="error">{actionError}</p>}
  </section>;
}

function Retention() {
  const [data, setData] = useState<RetentionOverview | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [status, setStatus] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  const reload = () => setVersion(v => v + 1);
  useEffect(() => {
    let live = true;
    setError("");
    privacy.retention().then(r => { if (live) setData(r); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load retention.")); });
    return () => { live = false; };
  }, [version]);

  async function act(run: () => Promise<string>) {
    if (guard.current) return;
    guard.current = true; setBusy(true); setStatus("");
    try { setStatus(await run()); setConfirm(""); reload(); }
    catch (e) { setStatus(errorMessage(e, "Could not update retention.")); }
    finally { guard.current = false; setBusy(false); }
  }

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <LoadingState label="Loading retention…" />;
  const phrase = `erase ${data.due_total}`;
  return <>
    <section className="card notes-card"><h2>Enforcement</h2>
      <p>{data.auto_erase
        ? "Records are anonymized automatically about once an hour when their retention period ends. The worker must be running."
        : "Automatic erasure is off. Nothing is anonymized until you erase due records below or turn this on."}</p>
      <label className="check"><input type="checkbox" checked={data.auto_erase} disabled={busy}
        onChange={e => void act(async () => { await privacy.setAutoErase(e.target.checked); return e.target.checked ? "Automatic erasure is on." : "Automatic erasure is off."; })} />
        Anonymize records automatically when their retention period ends</label>
      {status && <p role="status">{status}</p>}
    </section>

    <section className="card notes-card"><h2>Retention periods</h2>
      <p>A person is anonymized only when every application of theirs has passed its period. Consent to stay in the talent pool pauses the clock while it stands.</p>
      {data.policies.map(p => <PolicyRow key={`${p.id}-${version}`} policy={p} onSaved={reload} />)}
    </section>

    <section className="card notes-card"><h2>Due for erasure <span className="count-pill">{data.due_total}</span></h2>
      {data.due_total === 0 ? <p>No records are past their retention period.</p> : <>
        <div className="table-scroll"><table>
          <thead><tr><th>Candidate</th><th>Applies because</th><th>Due since</th></tr></thead>
          <tbody>{data.due.map(d => <tr key={d.candidate_id}>
            <td><Link to={`/candidates/${d.candidate_id}`}>{d.candidate_name ?? "Unnamed candidate"}</Link></td>
            <td>{d.subjects.map(s => subjectLabels[s as RetentionPolicy["subject"]] ?? s).join(", ")}</td>
            <td>{when(d.erase_after)}</td>
          </tr>)}</tbody>
        </table></div>
        {data.due_total > data.due.length && <p className="muted">Showing the first {data.due.length}.</p>}
        {data.due_total <= 1000 && <div className="workflow-details">
          <p>Anonymizes everyone listed. <strong>This cannot be undone.</strong></p>
          <label>Type “{phrase}” to confirm<input value={confirm} onChange={e => setConfirm(e.target.value)} autoComplete="off" /></label>
          <button disabled={busy || confirm.trim().toLowerCase() !== phrase} onClick={() => void act(async () => {
            const result = await privacy.eraseDue(data.due_total);
            return `${result.erased} record${result.erased === 1 ? "" : "s"} anonymized.`;
          })}>Erase {data.due_total} due record{data.due_total === 1 ? "" : "s"}</button>
        </div>}
      </>}
    </section>
  </>;
}

function PolicyRow({ policy, onSaved }: { policy: RetentionPolicy; onSaved: () => void }) {
  const [days, setDays] = useState(String(policy.retain_days));
  const [basis, setBasis] = useState(policy.basis);
  const [active, setActive] = useState(policy.is_active);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const changed = days !== String(policy.retain_days) || basis !== policy.basis || active !== policy.is_active;
  return <form className="workflow-details" aria-label={subjectLabels[policy.subject]} onSubmit={async e => {
    e.preventDefault(); setBusy(true); setError("");
    try { await privacy.updatePolicy(policy.id, { retain_days: Number(days), basis, is_active: active }); onSaved(); }
    catch (err) { setError(errorMessage(err, "Could not save.")); setBusy(false); }
  }}>
    <strong>{subjectLabels[policy.subject]}</strong>
    <div className="form-grid">
      <label>Keep for (days)<input type="number" min={1} max={36500} required value={days} onChange={e => setDays(e.target.value)} /></label>
      <label>Lawful basis<input required value={basis} onChange={e => setBasis(e.target.value)} /></label>
    </div>
    <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />Apply this period</label>
    <button disabled={busy || !changed}>Save period</button>
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}

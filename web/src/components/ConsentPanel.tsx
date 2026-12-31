import { useEffect, useRef, useState, type FormEvent } from "react";
import { privacy, purposeLabels, type ConsentChange, type ConsentOverview } from "../api/privacy";
import { ErrorState, LoadingState, StatusBadge } from "./ui";
import { errorMessage } from "../api/client";
import { formatDate, formatDateTime } from "../dates";

/** What a candidate has agreed to, every change that led here, and a way to record a new one. */
export function ConsentPanel({ candidateId, canEdit }: { candidateId: string; canEdit: boolean }) {
  const [data, setData] = useState<ConsentOverview | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [purpose, setPurpose] = useState<ConsentChange["purpose"] | "">("");
  const [note, setNote] = useState("");
  const [formError, setFormError] = useState("");
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  useEffect(() => {
    let live = true;
    setError("");
    privacy.consent(candidateId).then(r => { if (live) setData(r); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load consent.")); });
    return () => { live = false; };
  }, [candidateId, version]);

  if (error) return <ErrorState message={error} onRetry={() => setVersion(v => v + 1)} />;
  if (!data) return <LoadingState label="Loading consent…" />;
  const selected = data.current.find(c => c.purpose === purpose);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (guard.current || !selected) return;
    guard.current = true; setBusy(true); setFormError("");
    try {
      setData(await privacy.recordConsent(candidateId, { purpose: selected.purpose, granted: !selected.granted, note }));
      setPurpose(""); setNote("");
    } catch (e) { setFormError(errorMessage(e, "Could not record the change.")); }
    finally { guard.current = false; setBusy(false); }
  }

  return <section className="card notes-card"><h2>Consent</h2>
    <p>Each change is a new record. Withdrawing consent takes effect from now and does not undo what was done while it stood.</p>
    <div className="table-scroll"><table>
      <thead><tr><th>Purpose</th><th>Current</th><th>Since</th><th>Recorded via</th></tr></thead>
      <tbody>{data.current.map(c => <tr key={c.purpose}>
        <td>{purposeLabels[c.purpose]}</td>
        <td><StatusBadge value={c.granted ? "active" : c.occurred_at ? "cancelled" : "unscheduled"} /> {c.granted ? "Given" : c.occurred_at ? "Withdrawn" : "Never given"}</td>
        <td>{c.occurred_at ? formatDate(c.occurred_at) : "—"}</td>
        <td>{c.captured_via ?? "—"}</td>
      </tr>)}</tbody>
    </table></div>

    {canEdit && !data.redacted && <form className="workflow-form" onSubmit={submit} aria-label="Record a consent change">
      <fieldset disabled={busy}><div className="form-grid">
        <label>Purpose *<select required value={purpose} onChange={e => setPurpose(e.target.value as ConsentChange["purpose"])}>
          <option value="">Choose…</option>
          {data.current.map(c => <option key={c.purpose} value={c.purpose}>
            {c.granted ? `Withdraw: ${purposeLabels[c.purpose]}` : `Record consent: ${purposeLabels[c.purpose]}`}</option>)}
        </select></label>
        <label>How they told you *<textarea required maxLength={2000} value={note} onChange={e => setNote(e.target.value)} placeholder="Email of 12 September, phone call…" /></label>
      </div><button type="submit" disabled={!purpose}>{busy ? "Recording…" : selected?.granted ? "Record withdrawal" : "Record consent"}</button></fieldset>
      {formError && <p role="alert" className="error">{formError}</p>}
    </form>}

    {!!data.history.length && <details><summary>History ({data.history.length})</summary>
      {data.history.map(h => <div className="workflow-details" key={h.id}>
        <strong>{h.granted ? "Given" : "Withdrawn"}</strong>: {purposeLabels[h.purpose]} · {formatDateTime(h.occurred_at)} · via {h.captured_via}
        {h.notice_version && ` · notice ${h.notice_version}`}{h.recorded_by && ` · recorded by ${h.recorded_by}`}{h.note && <>: {h.note}</>}
      </div>)}
    </details>}
  </section>;
}

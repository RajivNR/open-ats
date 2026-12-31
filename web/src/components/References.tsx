/**
 * Reference checks (migration 0078): asking on an application card, the
 * questions in Settings, and the candidate naming referees in the portal.
 *
 * Referees get a single-use link to a short form. The hiring team reads what
 * they wrote; the candidate sees only whether each referee has answered.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import {
  REFEREE_STATUS, referencesApi,
  type NewReferee, type PortalReferenceRequest, type RefereeRow, type ReferenceQuestionInput, type ReferenceRequestRow,
} from "../api/references";
import { formatDate } from "../dates";

const day = (iso: string) => formatDate(iso);
const blank = (): NewReferee => ({ name: "", email: "", relationship: "", organization: "" });
const filled = (referee: NewReferee) => !!referee.name.trim() && !!referee.email.trim();

/** Whether a referee's email has gone, in words. */
export function refereeEmailNote(referee: Pick<RefereeRow, "email_status" | "email_sent_at">): string {
  if (referee.email_status === "sent" && referee.email_sent_at) return `Emailed ${day(referee.email_sent_at)}`;
  if (referee.email_status === "queued" || referee.email_status === "sending") return "Email waiting to send";
  if (referee.email_status === "failed") return "Email failed";
  if (referee.email_status === "expired") return "Email not sent";
  return "Not emailed";
}

/** Whether the email asking the candidate to name referees has gone, in words. */
const CANDIDATE_EMAIL: Record<string, string> = {
  sent: " (emailed)", queued: " (email waiting to send)", sending: " (email waiting to send)",
  failed: " (the email could not be sent)", expired: " (the email was not sent)",
};

/** `about` is whom the referees know: "the candidate" for the team, "you" in the portal. */
function RefereeFields({ value, onChange, idPrefix, about = "the candidate" }: { value: NewReferee; onChange: (next: NewReferee) => void; idPrefix: string; about?: string }) {
  const set = (field: keyof NewReferee) => (event: { target: { value: string } }) => onChange({ ...value, [field]: event.target.value });
  return <div className="referee-fields">
    <label htmlFor={`${idPrefix}-name`}>Name<input id={`${idPrefix}-name`} maxLength={200} value={value.name} onChange={set("name")} /></label>
    <label htmlFor={`${idPrefix}-email`}>Email<input id={`${idPrefix}-email`} type="email" maxLength={320} value={value.email} onChange={set("email")} /></label>
    <label htmlFor={`${idPrefix}-relationship`}>How they know {about}<input id={`${idPrefix}-relationship`} maxLength={200}
      placeholder="Former manager" value={value.relationship ?? ""} onChange={set("relationship")} /></label>
    <label htmlFor={`${idPrefix}-organization`}>Where<input id={`${idPrefix}-organization`} maxLength={200}
      placeholder="Company or school" value={value.organization ?? ""} onChange={set("organization")} /></label>
  </div>;
}

function clean(referee: NewReferee): NewReferee {
  return {
    name: referee.name.trim(), email: referee.email.trim(),
    relationship: referee.relationship?.trim() || null, organization: referee.organization?.trim() || null,
  };
}

/** On an application card: what has been asked for, what came back, and asking for more. */
export function ReferencesPanel({ applicationId }: { applicationId: string }) {
  const [requests, setRequests] = useState<ReferenceRequestRow[] | null>(null);
  const [asking, setAsking] = useState(false);
  const [wanted, setWanted] = useState(2);
  const [askCandidate, setAskCandidate] = useState(true);
  const [note, setNote] = useState("");
  const [entered, setEntered] = useState<NewReferee[]>([]);
  const [adding, setAdding] = useState<{ request: string; referee: NewReferee } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => referencesApi.list(applicationId)
    .then((found) => setRequests(Array.isArray(found) ? found : [])), [applicationId]);
  useEffect(() => { load().catch((caught) => setError(errorMessage(caught, "Could not load references."))); }, [load]);

  async function run(work: () => Promise<ReferenceRequestRow[]>): Promise<boolean> {
    setBusy(true); setError("");
    try {
      setRequests(await work());
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function ask(event: FormEvent) {
    event.preventDefault();
    const referees = entered.filter(filled).map(clean);
    const ok = await run(() => referencesApi.ask(applicationId, {
      wanted, ask_candidate: askCandidate, note: note.trim() || null, referees,
    }));
    if (ok) { setAsking(false); setEntered([]); setNote(""); }
  }

  if (requests === null) return error ? <p className="error">{error}</p> : null;
  const ready = askCandidate || entered.some(filled);

  return <section className="references-panel" aria-label="References">
    <div className="references-head">
      <h4>References</h4>
      {!asking && <button type="button" className="link" onClick={() => { setAsking(true); setEntered([]); setAskCandidate(true); }}>
        Ask for references</button>}
    </div>
    {requests.length === 0 && !asking && <p className="muted">None asked for yet.</p>}
    {error && <p className="error" role="alert">{error}</p>}

    {asking && <form className="ask-references" aria-label="Ask for references" onSubmit={(event) => void ask(event)}>
      <label htmlFor={`wanted-${applicationId}`}>How many references</label>
      <select id={`wanted-${applicationId}`} value={wanted} onChange={(event) => setWanted(Number(event.target.value))}>
        {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
      </select>
      <label className="check"><input type="checkbox" checked={askCandidate} onChange={(event) => setAskCandidate(event.target.checked)} />
        Email the candidate to name their referees in their portal</label>
      {askCandidate && <>
        <label htmlFor={`ref-note-${applicationId}`}>Note for the candidate (optional)</label>
        <textarea id={`ref-note-${applicationId}`} rows={2} maxLength={1000} value={note}
          placeholder="Ideally two people who managed you" onChange={(event) => setNote(event.target.value)} />
      </>}
      {entered.map((referee, index) => <fieldset key={index} className="referee-entry">
        <legend>Referee {index + 1}</legend>
        <RefereeFields idPrefix={`referee-${applicationId}-${index}`} value={referee}
          onChange={(next) => setEntered((rows) => rows.map((row, i) => (i === index ? next : row)))} />
        <button type="button" className="link" onClick={() => setEntered((rows) => rows.filter((_, i) => i !== index))}>Remove</button>
      </fieldset>)}
      <button type="button" className="link" onClick={() => setEntered((rows) => [...rows, blank()])}>
        {entered.length ? "Add another referee" : "Add a referee you already have"}</button>
      <p className="form-hint">Each referee is emailed a link to a short form, and can answer or decline. Only people who manage this job read what they say.</p>
      <div className="job-actions">
        <button type="submit" disabled={busy || !ready}>{busy ? "Asking…" : "Ask for references"}</button>
        <button type="button" className="link" onClick={() => setAsking(false)}>Cancel</button>
      </div>
    </form>}

    {requests.map((request) => {
      const open = !request.cancelled_at;
      return <div key={request.id} className="reference-request">
        <p className="muted">
          {request.wanted} wanted · asked {day(request.created_at)}{request.requested_by_name ? ` by ${request.requested_by_name}` : ""}
          {request.ask_candidate ? ` · candidate asked to name them${CANDIDATE_EMAIL[request.candidate_email_status ?? ""] ?? ""}` : ""}
          {request.referees.length > 0 ? ` · ${request.referees.filter((referee) => referee.status === "answered").length} of ${request.wanted} answered` : ""}
          {request.cancelled_at ? ` · stopped ${day(request.cancelled_at)}` : ""}
        </p>
        {request.notice && <p className="requirement-note" role="status">{request.notice}</p>}
        {request.referees.length === 0 && <p className="muted">{!open ? "No referees were named." : request.ask_candidate ? "Waiting for the candidate to name referees." : "No referees yet."}</p>}
        <ul className="referee-list">
          {request.referees.map((referee) => <li key={referee.id}>
            <div className="referee-line">
              <span className="grow"><strong>{referee.name}</strong>
                <span className="muted">{[referee.relationship, referee.organization].filter(Boolean).join(", ")}
                  {referee.named_by_candidate ? " · named by the candidate" : ""}</span></span>
              <span className={`referee-status referee-${referee.status}`}>{REFEREE_STATUS[referee.status] ?? referee.status}</span>
            </div>
            <span className="muted referee-email">{referee.email} · {refereeEmailNote(referee)}
              {referee.responded_at ? ` · answered ${day(referee.responded_at)}` : ""}
              {!referee.responded_at && referee.link_expires_at && referee.status !== "declined"
                ? new Date(referee.link_expires_at) > new Date() ? ` · link works until ${day(referee.link_expires_at)}` : " · link expired"
                : ""}</span>
            {referee.status === "declined" && referee.declined_reason && <p className="muted">“{referee.declined_reason}”</p>}
            {referee.status === "answered" && <details className="reference-answers">
              <summary>Read the reference</summary>
              <dl>{referee.answers.map((answer, index) => <div key={index}>
                <dt>{answer.prompt}</dt><dd>{answer.answer ?? <span className="muted">No answer</span>}</dd>
              </div>)}</dl>
            </details>}
            {open && ["asked", "expired"].includes(referee.status) && <button type="button" className="link" disabled={busy}
              onClick={() => void run(() => referencesApi.resend(applicationId, request.id, referee.id))}>Send a new link</button>}
          </li>)}
        </ul>
        {open && (adding?.request === request.id
          ? <form className="ask-references" aria-label="Add a referee" onSubmit={(event) => {
              event.preventDefault();
              void run(() => referencesApi.addReferee(applicationId, request.id, clean(adding.referee)))
                .then((ok) => { if (ok) setAdding(null); });
            }}>
              <RefereeFields idPrefix={`add-${request.id}`} value={adding.referee} onChange={(referee) => setAdding({ request: request.id, referee })} />
              <div className="job-actions">
                <button type="submit" disabled={busy || !filled(adding.referee)}>Ask them</button>
                <button type="button" className="link" onClick={() => setAdding(null)}>Cancel</button>
              </div>
            </form>
          : <div className="job-actions">
              <button type="button" className="link" onClick={() => setAdding({ request: request.id, referee: blank() })}>Add a referee</button>
              <button type="button" className="link danger-link" disabled={busy}
                onClick={() => void run(() => referencesApi.cancel(applicationId, request.id))}>Stop asking</button>
            </div>)}
      </div>;
    })}
  </section>;
}

type Draft = ReferenceQuestionInput & { key: number; optionsText: string };
let nextKey = 0;
const draftOf = (question: ReferenceQuestionInput): Draft => ({
  ...question, key: nextKey++, optionsText: (question.options ?? []).join(", "),
});

/** Settings: the questions every referee is asked. */
export function ReferenceQuestionSettings() {
  const [drafts, setDrafts] = useState<Draft[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    referencesApi.questions().then((rows) => setDrafts(rows.map(draftOf)))
      .catch((caught) => setError(errorMessage(caught, "Could not load the questions.")));
  }, []);

  function update(key: number, change: Partial<Draft>) {
    setDrafts((rows) => rows?.map((row) => (row.key === key ? { ...row, ...change } : row)) ?? rows);
    setMessage("");
  }

  function move(index: number, by: number) {
    setDrafts((rows) => {
      if (!rows) return rows;
      const next = [...rows];
      const [taken] = next.splice(index, 1);
      next.splice(index + by, 0, taken!);
      return next;
    });
    setMessage("");
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!drafts) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const saved = await referencesApi.saveQuestions(drafts.map(({ prompt, help_text, kind, is_required, optionsText }) => ({
        prompt, help_text: help_text?.trim() || null, kind, is_required,
        options: kind === "choice" ? optionsText.split(",").map((option) => option.trim()).filter(Boolean) : [],
      })));
      setDrafts(saved.map(draftOf));
      setMessage("Saved. Referees asked from now on see these questions.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the questions."));
    } finally {
      setBusy(false);
    }
  }

  return <form className="card notes-card settings-section reference-questions" aria-label="Reference questions" onSubmit={(event) => void save(event)}>
    <h3>Reference questions</h3>
    <p className="section-intro">What every referee is asked, in this order. Answers already given keep the questions as they were asked.</p>
    {drafts === null ? !error && <p className="muted">Loading…</p> : <ol className="reference-question-list">
      {drafts.map((draft, index) => <li key={draft.key}>
        <label htmlFor={`rq-${draft.key}`}>Question {index + 1}</label>
        <input id={`rq-${draft.key}`} required maxLength={500} value={draft.prompt} onChange={(event) => update(draft.key, { prompt: event.target.value })} />
        <div className="reference-question-options">
          <select aria-label={`Answer type for question ${index + 1}`} value={draft.kind}
            onChange={(event) => update(draft.key, { kind: event.target.value as Draft["kind"] })}>
            <option value="text">Written answer</option>
            <option value="choice">One of a few choices</option>
          </select>
          {draft.kind === "choice" && <input aria-label={`Choices for question ${index + 1}`} placeholder="Yes, Maybe, No"
            value={draft.optionsText} onChange={(event) => update(draft.key, { optionsText: event.target.value })} />}
          <label className="check inline"><input type="checkbox" checked={draft.is_required ?? true}
            onChange={(event) => update(draft.key, { is_required: event.target.checked })} />Required</label>
          <span className="row-actions">
            <button type="button" className="link" disabled={index === 0} onClick={() => move(index, -1)} aria-label={`Move question ${index + 1} up`}>Up</button>
            <button type="button" className="link" disabled={index === drafts.length - 1} onClick={() => move(index, 1)} aria-label={`Move question ${index + 1} down`}>Down</button>
            <button type="button" className="link" disabled={drafts.length === 1} onClick={() => setDrafts(drafts.filter((row) => row.key !== draft.key))}
              aria-label={`Remove question ${index + 1}`}>Remove</button>
          </span>
        </div>
      </li>)}
    </ol>}
    {drafts && drafts.length < 20 && <button type="button" className="link"
      onClick={() => setDrafts([...drafts, draftOf({ prompt: "", kind: "text", options: [], is_required: false })])}>Add a question</button>}
    {error && <p className="error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {drafts && <button type="submit" disabled={busy || drafts.some((draft) => !draft.prompt.trim())}>{busy ? "Saving…" : "Save questions"}</button>}
  </form>;
}

/** The portal: requests to name referees, and whether each referee has answered. */
export function PortalReferences() {
  const [requests, setRequests] = useState<PortalReferenceRequest[] | null>(null);
  const [naming, setNaming] = useState<{ request: string; referee: NewReferee } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    referencesApi.portal().then(setRequests).catch(() => setRequests([]));
  }, []);

  async function name(event: FormEvent) {
    event.preventDefault();
    if (!naming) return;
    setBusy(true); setError(""); setNotice("");
    try {
      setRequests(await referencesApi.portalName(naming.request, clean(naming.referee)));
      setNotice(`We have emailed ${naming.referee.name.trim()}.`);
      setNaming(null);
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
    } finally {
      setBusy(false);
    }
  }

  if (!requests?.length) return null;
  return <section className="apply portal-references" aria-label="References">
    <h2>References</h2>
    <p className="muted">We email each person you name a link to a short form about working with you. You will see whether they answer, not what they say.</p>
    {notice && <p role="status" className="calendar-notice">{notice}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {requests.map((request) => <div key={request.id} className="portal-reference">
      <p><strong>{request.job_title}</strong>: {request.wanted} reference{request.wanted === 1 ? "" : "s"} asked for
        {request.due_at ? `, by ${day(request.due_at)}` : ""}.</p>
      {request.note && <p className="muted">“{request.note}”</p>}
      {request.referees.length > 0 && <ul className="referee-list">
        {request.referees.map((referee, index) => <li key={index} className="referee-line">
          <span className="grow"><strong>{referee.name}</strong>
            <span className="muted">{[referee.relationship, referee.organization].filter(Boolean).join(", ")}</span></span>
          <span className={`referee-status referee-${referee.status}`}>{REFEREE_STATUS[referee.status] ?? referee.status}</span>
        </li>)}
      </ul>}
      {naming?.request === request.id
        ? <form className="ask-references" aria-label="Name a referee" onSubmit={(event) => void name(event)}>
            <RefereeFields idPrefix={`portal-${request.id}`} about="you" value={naming.referee} onChange={(referee) => setNaming({ request: request.id, referee })} />
            <div className="job-actions">
              <button type="submit" disabled={busy || !filled(naming.referee)}>{busy ? "Sending…" : "Send them the request"}</button>
              <button type="button" className="link" onClick={() => setNaming(null)}>Cancel</button>
            </div>
          </form>
        : <button type="button" className="secondary" onClick={() => setNaming({ request: request.id, referee: blank() })}>
            {request.referees.length < request.wanted ? "Name a referee" : "Name another referee"}</button>}
    </div>)}
  </section>;
}

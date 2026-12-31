/**
 * Assignments on an application (migration 0120): send a take-home task or a
 * timed test, read what came back, and review it. A reviewer sees others'
 * reviews once their own is in, unless they manage the job.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage } from "../api/client";
import { assignmentsApi, type AssignmentRow, type AssignmentTemplate, type Recommendation } from "../api/assignments";
import { formatDate } from "../dates";
import { RECOMMENDATIONS, formatKind } from "./interviewShared";
import { safeHref } from "../safeHref";

const STATUS: Record<AssignmentRow["status"], string> = {
  sent: "Waiting for the candidate", started: "In progress", submitted: "Handed in",
  expired: "Not handed in by the due date", cancelled: "Withdrawn",
};

const moment = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

/** A date a few days ahead, as the value of a datetime-local input. */
function daysAhead(days: number): string {
  const at = new Date(Date.now() + days * 86_400_000);
  at.setHours(17, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T17:00`;
}

export function AssignmentsPanel({ applicationId, canManage }: { applicationId: string; canManage: boolean }) {
  const [rows, setRows] = useState<AssignmentRow[] | null>(null);
  const [hidden, setHidden] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => assignmentsApi.list(applicationId)
    .then((found) => setRows(Array.isArray(found) ? found : [])), [applicationId]);
  useEffect(() => {
    // Someone who cannot see the application sees no panel at all.
    load().catch(() => setHidden(true));
  }, [load]);

  async function run(work: () => Promise<AssignmentRow[]>): Promise<boolean> {
    setBusy(true); setError(""); setNotice("");
    try {
      const next = await work();
      setRows(next);
      const told = next.find((row) => row.notice)?.notice;
      if (told) setNotice(told);
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
      return false;
    } finally { setBusy(false); }
  }

  if (hidden || rows === null) return null;

  return <section className="references-panel assignments-panel" aria-label="Assignments">
    <div className="references-head">
      <h4>Assignments</h4>
      {!sending && canManage && <button type="button" className="link" onClick={() => setSending(true)}>Send an assignment</button>}
    </div>
    {rows.length === 0 && !sending && <p className="muted">No take-home task or test sent yet.</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="hint" role="status">{notice}</p>}
    {sending && <SendForm applicationId={applicationId} busy={busy} onCancel={() => setSending(false)}
      onSend={async (body) => { if (await run(() => assignmentsApi.send(applicationId, body))) setSending(false); }} />}
    {rows.map((row) => <AssignmentEntry key={row.id} row={row} busy={busy} applicationId={applicationId} run={run} />)}
  </section>;
}

function SendForm({ applicationId, busy, onSend, onCancel }: {
  applicationId: string; busy: boolean; onCancel: () => void;
  onSend: (body: Parameters<typeof assignmentsApi.send>[1]) => Promise<void>;
}) {
  const [templates, setTemplates] = useState<AssignmentTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [title, setTitle] = useState("");
  const [brief, setBrief] = useState("");
  const [instructions, setInstructions] = useState("");
  const [timed, setTimed] = useState(false);
  const [minutes, setMinutes] = useState(60);
  const [dueAt, setDueAt] = useState(daysAhead(7));

  useEffect(() => { assignmentsApi.templates().then((found) => setTemplates(found.filter((t) => t.is_active))).catch(() => setTemplates([])); }, []);

  function useTemplate(id: string) {
    setTemplateId(id);
    const chosen = templates.find((t) => t.id === id);
    if (!chosen) return;
    setTitle(chosen.title); setBrief(chosen.brief ?? ""); setInstructions(chosen.instructions);
    setTimed(chosen.time_limit_minutes != null); setMinutes(chosen.time_limit_minutes ?? 60);
    setDueAt(daysAhead(chosen.due_days));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void onSend({
      template_id: templateId || null, title: title.trim(), brief: timed ? brief.trim() || null : null,
      instructions: instructions.trim(), time_limit_minutes: timed ? minutes : null,
      due_at: new Date(dueAt).toISOString(),
    });
  }

  const id = (name: string) => `assignment-${name}-${applicationId}`;
  return <form className="ask-references" aria-label="Send an assignment" onSubmit={submit}>
    {templates.length > 0 && <>
      <label htmlFor={id("template")}>Start from</label>
      <select id={id("template")} value={templateId} onChange={(event) => useTemplate(event.target.value)}>
        <option value="">Write one for this candidate</option>
        {templates.map((t) => <option key={t.id} value={t.id}>{t.title}{t.time_limit_minutes ? ` (${t.time_limit_minutes} min test)` : ""}</option>)}
      </select>
    </>}
    <label htmlFor={id("title")}>Title</label>
    <input id={id("title")} required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Design a rate limiter" />
    <fieldset className="choice-row"><legend>Kind</legend>
      <label className="check"><input type="radio" name={id("kind")} checked={!timed} onChange={() => setTimed(false)} />Take-home task, due by a date</label>
      <label className="check"><input type="radio" name={id("kind")} checked={timed} onChange={() => setTimed(true)} />Timed test</label>
    </fieldset>
    {timed && <>
      <label htmlFor={id("minutes")}>Minutes from pressing Start</label>
      <input id={id("minutes")} type="number" min={5} max={1440} required value={minutes} onChange={(event) => setMinutes(Number(event.target.value))} />
      <label htmlFor={id("brief")}>What the candidate sees before starting</label>
      <textarea id={id("brief")} rows={2} maxLength={2000} value={brief} onChange={(event) => setBrief(event.target.value)}
        placeholder="Five questions on SQL. Have an hour free and a quiet place." />
    </>}
    <label htmlFor={id("instructions")}>{timed ? "The questions, shown once the clock starts" : "Instructions"}</label>
    <textarea id={id("instructions")} rows={6} required maxLength={20000} value={instructions} onChange={(event) => setInstructions(event.target.value)} />
    <label htmlFor={id("due")}>Due by</label>
    <input id={id("due")} type="datetime-local" required value={dueAt} onChange={(event) => setDueAt(event.target.value)} />
    <p className="form-hint">The candidate is emailed a link of their own. They can answer in writing, add a link such as a repository, and attach one file. Work that arrives late is still taken, and marked late.</p>
    <div className="job-actions">
      <button type="submit" disabled={busy || !title.trim() || !instructions.trim()}>{busy ? "Sending…" : "Send assignment"}</button>
      <button type="button" className="link" onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

function AssignmentEntry({ row, busy, applicationId, run }: {
  row: AssignmentRow; busy: boolean; applicationId: string;
  run: (work: () => Promise<AssignmentRow[]>) => Promise<boolean>;
}) {
  const [recommendation, setRecommendation] = useState<Recommendation | "">(row.my_review?.recommendation ?? "");
  const [notes, setNotes] = useState(row.my_review?.notes ?? "");
  const [resending, setResending] = useState(false);
  const [dueAt, setDueAt] = useState(daysAhead(3));
  const [confirmCancel, setConfirmCancel] = useState(false);
  const open = row.status === "sent" || row.status === "started" || row.status === "expired";

  return <div className="reference-request assignment">
    <p><strong>{row.title}</strong>{" "}
      <span className="muted">· {row.time_limit_minutes ? `${row.time_limit_minutes} min test` : "take-home task"} · {STATUS[row.status]}
        {row.submitted_at ? ` ${moment(row.submitted_at)}` : ` · due ${moment(row.due_at)}`}
        {row.minutes_late ? ` · ${row.minutes_late} min late` : ""}
        {row.sent_by_name ? ` · sent by ${row.sent_by_name}` : ""}</span></p>
    {row.status === "submitted" && <div className="assignment-answer">
      {row.answer_text && <p className="answer-text">{row.answer_text}</p>}
      {row.answer_url && <p><a href={safeHref(row.answer_url)} target="_blank" rel="noreferrer noopener">{row.answer_url}<span className="sr-only"> (opens in a new tab)</span></a></p>}
      {row.document_id && <p><a href={api.documentDownloadUrl(row.candidate_id, row.document_id)}>Download {row.document_name ?? "the file"}</a></p>}
    </div>}
    <details><summary>What was sent</summary>
      {row.brief && <p className="muted">Before starting: {row.brief}</p>}
      <p className="answer-text">{row.instructions}</p>
    </details>

    {row.status === "submitted" && <>
      {row.reviews.length > 0 && <ul className="assignment-reviews">{row.reviews.map((review) =>
        <li key={review.reviewer_id}><strong>{review.reviewer_name}</strong>: {formatKind(review.recommendation)}{review.notes ? `. ${review.notes}` : ""}</li>)}</ul>}
      {row.reviews_hidden > 0 && <p className="muted">{row.reviews_hidden} other review{row.reviews_hidden === 1 ? "" : "s"}, shown once yours is in.</p>}
      <form className="assignment-review" onSubmit={(event) => { event.preventDefault(); if (recommendation) void run(() => assignmentsApi.review(applicationId, row.id, recommendation, notes.trim() || null)); }}>
        <label htmlFor={`review-${row.id}`}>{row.my_review ? "Your review" : "Review it"}</label>
        <select id={`review-${row.id}`} required value={recommendation} onChange={(event) => setRecommendation(event.target.value as Recommendation)}>
          <option value="" disabled>Choose your recommendation</option>
          {RECOMMENDATIONS.map((value) => <option key={value} value={value}>{formatKind(value)}</option>)}
        </select>
        <label htmlFor={`review-notes-${row.id}`}>Notes</label>
        <textarea id={`review-notes-${row.id}`} rows={2} maxLength={5000} value={notes} onChange={(event) => setNotes(event.target.value)} />
        <button type="submit" disabled={busy || !recommendation}>{row.my_review ? "Update review" : "Save review"}</button>
      </form>
    </>}

    {row.can_manage && open && <div className="job-actions">
      {resending
        ? <form onSubmit={(event) => { event.preventDefault(); void run(() => assignmentsApi.resend(applicationId, row.id, new Date(dueAt).toISOString())).then((ok) => ok && setResending(false)); }}>
            <label htmlFor={`resend-${row.id}`}>New due date</label>
            <input id={`resend-${row.id}`} type="datetime-local" required value={dueAt} onChange={(event) => setDueAt(event.target.value)} />
            <button type="submit" disabled={busy}>Send a new link</button>
            <button type="button" className="link" onClick={() => setResending(false)}>Cancel</button>
          </form>
        : <button type="button" className="link" onClick={() => setResending(true)}>{row.status === "expired" ? "Send again with a new date" : "Change the due date"}</button>}
      {confirmCancel
        ? <><button type="button" disabled={busy} onClick={() => void run(() => assignmentsApi.cancel(applicationId, row.id))}>Withdraw it</button>
            <button type="button" className="link" onClick={() => setConfirmCancel(false)}>Keep it</button></>
        : <button type="button" className="link" onClick={() => setConfirmCancel(true)}>Withdraw…</button>}
    </div>}
    {row.status === "cancelled" && <p className="muted">Withdrawn. The link no longer opens.</p>}
    {row.status === "sent" && <p className="muted">Sent {formatDate(row.created_at)}.</p>}
  </div>;
}

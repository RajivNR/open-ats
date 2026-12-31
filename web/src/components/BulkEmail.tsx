/**
 * One email to everyone ticked (migration 0097). Each person gets their own
 * copy with the placeholders filled in for them, in their own thread. The
 * preview shows a few copies as they will read, and who will be left out and
 * why, before anything is sent.
 */

import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { communicationApi, type BulkPreview, type ComposerTemplate, type Placeholder } from "../api/communication";

export interface BulkEmailResult {
  said: string;
  skipped: { name: string; reason: string }[];
}

export function BulkEmailForm({ candidateIds, onDone, onCancel }: {
  candidateIds: string[];
  onDone: (result: BulkEmailResult) => void;
  onCancel: () => void;
}) {
  const [templates, setTemplates] = useState<ComposerTemplate[]>([]);
  const [placeholders, setPlaceholders] = useState<Placeholder[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [later, setLater] = useState(false);
  const [laterAt, setLaterAt] = useState("");
  const [preview, setPreview] = useState<BulkPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    communicationApi.templates().then(setTemplates).catch(() => setTemplates([]));
    communicationApi.placeholders().then(setPlaceholders).catch(() => setPlaceholders([]));
  }, []);
  // Any change means the preview no longer shows what would be sent.
  useEffect(() => setPreview(null), [subject, body, later, laterAt]);

  const email = () => ({
    candidate_ids: candidateIds, subject: subject.trim(), body_text: body.trim(), template_id: templateId || null,
    send_at_local: later ? laterAt : null, send_now: false,
  });
  const ready = !!subject.trim() && !!body.trim() && (!later || !!laterAt);

  async function look() {
    setBusy(true);
    setError(null);
    try {
      setPreview(await communicationApi.bulkPreview(email()));
    } catch (caught) {
      setError(errorMessage(caught, "Could not prepare the preview."));
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    setBusy(true);
    setError(null);
    try {
      const result = await communicationApi.bulkSend(email());
      const waiting = result.scheduled ? `, ${result.scheduled} of them waiting for their time` : "";
      onDone({
        said: `Emailed ${result.sent} ${result.sent === 1 ? "person" : "people"}${waiting}. Each copy is in their own thread.`,
        skipped: result.skipped.map((row) => ({ name: row.name ?? "Someone", reason: row.reason })),
      });
    } catch (caught) {
      setError(errorMessage(caught, "That email did not go."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="bulk-email" onSubmit={(event) => { event.preventDefault(); if (preview) void send(); else void look(); }}>
      {!!templates.length && <label>Start from a template
        <select value={templateId} onChange={(event) => {
          const template = templates.find((t) => t.id === event.target.value);
          setTemplateId(event.target.value);
          if (template) { setSubject(template.subject); setBody(template.body_md); }
        }}>
          <option value="">No template</option>
          {templates.map((t) => <option key={t.id} value={t.id}>{t.name}{t.personal ? " (yours)" : ""}</option>)}
        </select>
      </label>}
      <label>Subject<input value={subject} maxLength={300} onChange={(event) => setSubject(event.target.value)} /></label>
      <label>Message<textarea rows={6} value={body} maxLength={20000} onChange={(event) => setBody(event.target.value)} /></label>
      {!!placeholders.length && <p className="hint">Filled in for each person: {placeholders.map((p) => `{{${p.name}}}`).join(", ")}.
        Anyone with nothing to fill one is left out and named.</p>}
      <div className="send-when">
        <label className="check inline"><input type="radio" name="bulk-when" checked={!later} onChange={() => setLater(false)} /><span>Send now</span></label>
        <label className="check inline"><input type="radio" name="bulk-when" checked={later} onChange={() => setLater(true)} /><span>Send later</span></label>
        {later && <label className="send-later">At, in each person's own time
          <input type="datetime-local" required value={laterAt} onChange={(event) => setLaterAt(event.target.value)} /></label>}
      </div>
      {preview && (
        <div className="bulk-preview" role="status">
          <p><strong>{preview.ready} of {candidateIds.length}</strong> will get it{preview.skipped.length ? `; ${preview.skipped.length} left out` : ""}.</p>
          {preview.samples.map((sample) => (
            <details key={sample.candidate_id} className="bulk-sample">
              <summary>{sample.name ?? sample.to}: {sample.subject}</summary>
              <pre>{sample.body_text}</pre>
            </details>
          ))}
          {!!preview.skipped.length && <ul className="bulk-skipped">
            {preview.skipped.map((row) => <li key={row.candidate_id}><strong>{row.name ?? "Someone"}</strong>: {row.reason}</li>)}
          </ul>}
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions">
        {preview
          ? <button type="submit" disabled={busy || !preview.ready}>{busy ? "Sending…" : `Send to ${preview.ready}`}</button>
          : <button type="submit" disabled={busy || !ready}>{busy ? "Preparing…" : "Preview"}</button>}
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

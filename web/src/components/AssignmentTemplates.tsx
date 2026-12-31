/**
 * Assignment templates (migration 0120): take-home tasks and timed tests the
 * team sends again and again. Sending copies a template, so editing one never
 * changes an assignment already sent.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { assignmentsApi, type AssignmentTemplate, type TemplateFields } from "../api/assignments";

const blank: TemplateFields = { title: "", brief: null, instructions: "", time_limit_minutes: null, due_days: 7, is_active: true };

export function AssignmentTemplateSettings() {
  const [rows, setRows] = useState<AssignmentTemplate[] | null>(null);
  const [editing, setEditing] = useState<AssignmentTemplate | "new" | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");

  useEffect(() => {
    assignmentsApi.templates().then(setRows).catch((caught) => setError(errorMessage(caught, "Could not load assignment templates.")));
  }, []);

  async function save(body: TemplateFields) {
    setError(""); setStatus("");
    try {
      if (editing && editing !== "new") {
        const saved = await assignmentsApi.saveTemplate(editing.id, body);
        setRows((current) => current?.map((row) => (row.id === saved.id ? saved : row)) ?? null);
      } else {
        const made = await assignmentsApi.addTemplate(body);
        setRows((current) => [...(current ?? []), made]);
      }
      setEditing(null); setStatus("Template saved.");
    } catch (caught) { setError(errorMessage(caught, "Could not save the template.")); }
  }

  async function remove(row: AssignmentTemplate) {
    setError(""); setStatus("");
    try {
      await assignmentsApi.removeTemplate(row.id);
      setRows((current) => current?.filter((item) => item.id !== row.id) ?? null);
      setStatus(`"${row.title}" removed. Assignments already sent keep their own copy.`);
    } catch (caught) { setError(errorMessage(caught, "Could not remove the template.")); }
  }

  return <section className="card notes-card" aria-labelledby="assignment-templates-title">
    <h2 id="assignment-templates-title">Assignment templates</h2>
    <p className="muted">Take-home tasks and timed tests to send from any application. Sending one copies it, so changes here never alter one already sent.</p>
    {error && <p className="error" role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
    {rows && !rows.length && !editing && <p>No templates yet.</p>}
    {rows && rows.length > 0 && <ul className="passkey-list">{rows.map((row) => <li key={row.id}>
      <div className="passkey-row">
        <span><strong>{row.title}</strong>{" "}
          <small className="muted">{row.time_limit_minutes ? `${row.time_limit_minutes}-minute test` : "Take-home task"} · due {row.due_days} day{row.due_days === 1 ? "" : "s"} after sending{row.is_active ? "" : " · hidden"}</small></span>
        <span className="entry-actions">
          <button type="button" className="secondary" onClick={() => setEditing(row)}>Edit</button>
          <RemoveButton title={row.title} onRemove={() => void remove(row)} />
        </span>
      </div>
    </li>)}</ul>}
    {editing
      ? <TemplateForm key={editing === "new" ? "new" : editing.id} initial={editing === "new" ? blank : editing} onSave={save} onCancel={() => setEditing(null)} />
      : <button type="button" onClick={() => setEditing("new")}>Add a template</button>}
  </section>;
}

function RemoveButton({ title, onRemove }: { title: string; onRemove: () => void }) {
  const [confirm, setConfirm] = useState(false);
  return confirm
    ? <><button type="button" onClick={onRemove}>Remove {title}</button><button type="button" className="secondary" onClick={() => setConfirm(false)}>Keep it</button></>
    : <button type="button" className="secondary" onClick={() => setConfirm(true)}>Remove…</button>;
}

function TemplateForm({ initial, onSave, onCancel }: { initial: TemplateFields; onSave: (body: TemplateFields) => Promise<void>; onCancel: () => void }) {
  const [title, setTitle] = useState(initial.title);
  const [timed, setTimed] = useState(initial.time_limit_minutes != null);
  const [minutes, setMinutes] = useState(initial.time_limit_minutes ?? 60);
  const [brief, setBrief] = useState(initial.brief ?? "");
  const [instructions, setInstructions] = useState(initial.instructions);
  const [dueDays, setDueDays] = useState(initial.due_days ?? 7);
  const [active, setActive] = useState(initial.is_active ?? true);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true);
    try {
      await onSave({ title: title.trim(), brief: timed ? brief.trim() || null : null, instructions: instructions.trim(),
        time_limit_minutes: timed ? minutes : null, due_days: dueDays, is_active: active });
    } finally { setBusy(false); }
  }

  return <form className="settings-stack" onSubmit={(event) => void submit(event)} aria-label="Assignment template">
    <label htmlFor="tpl-title">Title</label>
    <input id="tpl-title" required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} />
    <fieldset className="choice-row"><legend>Kind</legend>
      <label className="check"><input type="radio" name="tpl-kind" checked={!timed} onChange={() => setTimed(false)} />Take-home task</label>
      <label className="check"><input type="radio" name="tpl-kind" checked={timed} onChange={() => setTimed(true)} />Timed test</label>
    </fieldset>
    {timed && <>
      <label htmlFor="tpl-minutes">Minutes from pressing Start</label>
      <input id="tpl-minutes" type="number" min={5} max={1440} required value={minutes} onChange={(event) => setMinutes(Number(event.target.value))} />
      <label htmlFor="tpl-brief">What the candidate sees before starting</label>
      <textarea id="tpl-brief" rows={2} maxLength={2000} value={brief} onChange={(event) => setBrief(event.target.value)} />
    </>}
    <label htmlFor="tpl-instructions">{timed ? "The questions, shown once the clock starts" : "Instructions"}</label>
    <textarea id="tpl-instructions" rows={8} required maxLength={20000} value={instructions} onChange={(event) => setInstructions(event.target.value)} />
    <label htmlFor="tpl-due">Due this many days after sending</label>
    <input id="tpl-due" type="number" min={1} max={30} required value={dueDays} onChange={(event) => setDueDays(Number(event.target.value))} />
    <label className="check"><input type="checkbox" checked={active} onChange={(event) => setActive(event.target.checked)} />Offer it when sending</label>
    <div className="entry-actions">
      <button type="submit" disabled={busy || !title.trim() || !instructions.trim()}>{busy ? "Saving…" : "Save template"}</button>
      <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
    </div>
  </form>;
}

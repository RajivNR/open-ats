import { useEffect, useRef, useState, type FormEvent } from "react";
import { request, errorMessage } from "../api/client";

type Criterion = { name: string; description: string | null; kind: "rating" | "yes_no" | "text";
  scale_min: number; scale_max: number; is_required: boolean };
type Template = { id: string; name: string; description: string | null; is_active: boolean;
  used: boolean; attributes: Criterion[] };
type Stage = { id: string; name: string; job_title: string; template_id: string | null };
type Data = { templates: Template[]; stages: Stage[] };
const criterion = (): Criterion => ({ name: "", description: null, kind: "rating", scale_min: 1,
  scale_max: 4, is_required: true });

export function ScorecardSettings() {
  const [data, setData] = useState<Data | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<{ template?: Template; copy: boolean } | null>(null);
  const reload = () => setVersion(v => v + 1);
  useEffect(() => {
    let live = true;
    request<Data>("/settings/scorecards").then(value => {
      if (live) { setData(value); setError(""); }
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [version]);
  return <section className="card notes-card"><h2>Interview scorecards</h2>
    <p>Choose criteria before interviewing. Criteria used in feedback are preserved; create a copy to change them.</p>
    {error && <p className="error" role="alert">{error} <button onClick={reload}>Retry</button></p>}
    <button onClick={() => setEditing({ copy: false })}>Create scorecard template</button>
    {data?.templates.map(template => <div className="workflow-details" key={template.id}>
      <strong>{template.name}</strong> · {template.attributes.length} criteria
      {!template.is_active && " · inactive"}{template.used && " · criteria locked"}
      <button onClick={() => setEditing({ template, copy: false })}>Edit {template.name}</button>
      <button onClick={() => setEditing({ template, copy: true })}>Copy {template.name}</button>
    </div>)}
    {editing && <TemplateEditor key={`${editing.template?.id ?? "new"}-${editing.copy}`}
      template={editing.template} copy={editing.copy} onCancel={() => setEditing(null)}
      onSaved={() => { setEditing(null); reload(); }} />}
    {!!data?.stages.length && <details><summary>Scorecards by job stage</summary>
      <p>Changes apply to interviews without feedback. Existing feedback keeps its template.</p>
      {data.stages.map(stage => <StageAssignment key={`${stage.id}-${version}`} stage={stage}
        templates={data.templates} />)}
    </details>}
  </section>;
}

function TemplateEditor({ template, copy, onSaved, onCancel }: { template?: Template; copy: boolean;
  onSaved: () => void; onCancel: () => void }) {
  const [name, setName] = useState(template ? template.name + (copy ? " (copy)" : "") : "");
  const [description, setDescription] = useState(template?.description ?? "");
  const [active, setActive] = useState(copy ? true : template?.is_active ?? true);
  const [attributes, setAttributes] = useState<Criterion[]>(template?.attributes.map(a => ({ ...a })) ?? [criterion()]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const locked = !!template?.used && !copy;
  const change = (index: number, patch: Partial<Criterion>) => setAttributes(rows => rows.map((row, i) => i === index ? { ...row, ...patch } : row));
  async function submit(event: FormEvent) {
    event.preventDefault(); if (submitting.current) return;
    submitting.current = true; setBusy(true); setError("");
    try {
      await request(`/settings/scorecards${template && !copy ? `/${template.id}` : ""}`, {
        method: template && !copy ? "PUT" : "POST",
        body: JSON.stringify({ name, description: description || null, is_active: active, attributes }),
      });
      onSaved();
    } catch (e) { setError(errorMessage(e, "Could not save the template.")); }
    finally { submitting.current = false; setBusy(false); }
  }
  return <form className="note-form" onSubmit={submit}>
    <h3>{copy ? "Copy template" : template ? "Edit template" : "New template"}</h3>
    <label>Template name<input required maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
    <label>Description<textarea value={description} onChange={e => setDescription(e.target.value)} /></label>
    <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />Active</label>
    <fieldset disabled={locked || busy}><legend>Criteria</legend>
      {attributes.map((attribute, i) => <div className="workflow-details" key={i}>
        <label>Criterion {i + 1}<input required value={attribute.name} onChange={e => change(i, { name: e.target.value })} /></label>
        <label>Guidance<textarea value={attribute.description ?? ""} onChange={e => change(i, { description: e.target.value || null })} /></label>
        <label>Answer type<select value={attribute.kind} onChange={e => change(i, { kind: e.target.value as Criterion["kind"] })}>
          <option value="rating">Rating</option><option value="yes_no">Yes / no</option><option value="text">Written answer</option>
        </select></label>
        {attribute.kind === "rating" && <div className="pair">
          <label>Minimum<input type="number" required min={0} max={99} value={attribute.scale_min} onChange={e => change(i, { scale_min: Number(e.target.value) })} /></label>
          <label>Maximum<input type="number" required min={attribute.scale_min + 1} max={100} value={attribute.scale_max} onChange={e => change(i, { scale_max: Number(e.target.value) })} /></label>
        </div>}
        <label className="check"><input type="checkbox" checked={attribute.is_required} onChange={e => change(i, { is_required: e.target.checked })} />Required</label>
        <button type="button" disabled={attributes.length === 1} onClick={() => setAttributes(rows => rows.filter((_, n) => n !== i))}>Remove criterion {i + 1}</button>
      </div>)}
      <button type="button" disabled={attributes.length >= 40} onClick={() => setAttributes(rows => [...rows, criterion()])}>Add criterion</button>
    </fieldset>
    {locked && <p>These criteria have been used. Copy this template to change them.</p>}
    {error && <p role="alert" className="error">{error}</p>}
    <div className="entry-actions"><button type="submit" disabled={busy}>{busy ? "Saving…" : "Save template"}</button>
      <button type="button" disabled={busy} onClick={onCancel}>Cancel editing</button></div>
  </form>;
}

function StageAssignment({ stage, templates }: { stage: Stage; templates: Template[] }) {
  const [value, setValue] = useState(stage.template_id ?? "");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const submitting = useRef(false);
  return <form className="workflow-details" onSubmit={async event => {
    event.preventDefault(); if (submitting.current) return;
    submitting.current = true; setBusy(true); setStatus("");
    try {
      await request(`/settings/scorecards/stages/${stage.id}`, { method: "PUT", body: JSON.stringify({ template_id: value || null }) });
      setStatus("Saved.");
    } catch (e) { setStatus(errorMessage(e, "Could not save assignment.")); }
    finally { submitting.current = false; setBusy(false); }
  }}><label>{stage.job_title} / {stage.name}<select value={value} onChange={e => { setValue(e.target.value); setStatus(""); }}>
      <option value="">Organization default</option>
      {templates.filter(t => t.is_active || t.id === value).map(t => <option key={t.id} value={t.id} disabled={!t.is_active}>{t.name}{!t.is_active ? " (inactive)" : ""}</option>)}
    </select></label><button disabled={busy}>{busy ? "Saving…" : "Save stage"}</button>
    {status && <span role="status">{status}</span>}
  </form>;
}

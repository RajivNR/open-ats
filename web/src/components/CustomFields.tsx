/**
 * Custom fields (migration 0128): the organization's own fields on candidates
 * and jobs, and the settings screen where administrators define them.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

type Field = components["schemas"]["FieldRow"];
type Values = components["schemas"]["FieldValues"];
type Entity = "candidate" | "job";
type Kind = Field["kind"];

export const customFieldsApi = {
  values: (entity: Entity, id: string) => request<Values>(`/${entity}s/${id}/custom-fields`),
  save: (entity: Entity, id: string, values: Record<string, unknown>) =>
    request<Values>(`/${entity}s/${id}/custom-fields`, { method: "PUT", body: JSON.stringify({ values }) }),
  fields: (entity: Entity, archived = false) => request<Field[]>(`/custom-fields?entity=${entity}${archived ? "&archived=true" : ""}`),
  add: (body: Omit<Field, "id" | "key">) => request<Field>("/custom-fields", { method: "POST", body: JSON.stringify(body) }),
  update: (id: string, body: Omit<Field, "id" | "key" | "entity">) => request<Field>(`/custom-fields/${id}`, { method: "PUT", body: JSON.stringify(body) }),
};

function shown(field: Field, value: unknown): string {
  if (value === undefined || value === null || value === "") return "Not recorded";
  if (field.kind === "yes_no") return value ? "Yes" : "No";
  return String(value);
}

/** The fields on one candidate or job: read, or edit where allowed. */
export function CustomFieldsCard({ entity, id, canEdit }: { entity: Entity; id: string; canEdit: boolean }) {
  const [data, setData] = useState<Values | null>(null);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    customFieldsApi.values(entity, id).then((found) => {
      if (found && Array.isArray(found.fields)) { setData(found); setDraft(found.values ?? {}); }
    }).catch(() => setData(null));
  }, [entity, id]);
  if (!data || !data.fields.length) return null;

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const changes = Object.fromEntries(data!.fields.map((f) => [f.key, draft[f.key] ?? null]));
      const saved = await customFieldsApi.save(entity, id, changes);
      setData(saved); setDraft(saved.values); setEditing(false);
    } catch (caught) { setError(errorMessage(caught, "Could not save the fields.")); }
    finally { setBusy(false); }
  }

  const input = (field: Field) => {
    const idFor = `cf-${entity}-${field.key}`;
    const value = draft[field.key];
    const set = (next: unknown) => setDraft((current) => ({ ...current, [field.key]: next }));
    if (field.kind === "yes_no") return <select id={idFor} value={value === true ? "yes" : value === false ? "no" : ""} onChange={(e) => set(e.target.value === "" ? null : e.target.value === "yes")}>
      <option value="">Not recorded</option><option value="yes">Yes</option><option value="no">No</option></select>;
    if (field.kind === "choice") return <select id={idFor} value={String(value ?? "")} onChange={(e) => set(e.target.value || null)}>
      <option value="">Not recorded</option>{(field.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}</select>;
    return <input id={idFor} type={field.kind === "number" ? "number" : field.kind === "date" ? "date" : "text"}
      maxLength={field.kind === "text" ? 500 : undefined} value={String(value ?? "")} onChange={(e) => set(e.target.value)} />;
  };

  return <section className="card notes-card custom-fields" aria-labelledby={`cf-title-${entity}`}>
    <div className="integration-head"><h2 id={`cf-title-${entity}`}>More details</h2>
      {canEdit && !editing && <button type="button" className="secondary" onClick={() => setEditing(true)}>Edit</button>}</div>
    {editing
      ? <form onSubmit={(event) => void save(event)} className="settings-stack">
          {data.fields.map((field) => <div key={field.key}>
            <label htmlFor={`cf-${entity}-${field.key}`}>{field.label}</label>
            {input(field)}
            {field.help_text && <p className="hint">{field.help_text}</p>}
          </div>)}
          {error && <p className="error" role="alert">{error}</p>}
          <div className="entry-actions"><button type="submit" disabled={busy}>Save</button>
            <button type="button" className="secondary" onClick={() => { setEditing(false); setDraft(data.values); }}>Cancel</button></div>
        </form>
      : <dl className="provider-facts">{data.fields.map((field) => <div key={field.key}><dt>{field.label}</dt><dd>{shown(field, data.values[field.key])}</dd></div>)}</dl>}
  </section>;
}

const KINDS: { value: Kind; label: string }[] = [
  { value: "text", label: "Text" }, { value: "number", label: "Number" }, { value: "date", label: "Date" },
  { value: "choice", label: "One of a list" }, { value: "yes_no", label: "Yes or no" },
];

export function CustomFieldSettings() {
  const [entity, setEntity] = useState<Entity>("candidate");
  const [fields, setFields] = useState<Field[] | null>(null);
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<Kind>("text");
  const [options, setOptions] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { setFields(null); customFieldsApi.fields(entity, true).then(setFields).catch((caught) => setError(errorMessage(caught, "Could not load fields."))); }, [entity]);

  async function add(event: FormEvent) {
    event.preventDefault(); setError("");
    try {
      const made = await customFieldsApi.add({ entity, label: label.trim(), kind, options: kind === "choice" ? options.split("\n").map((o) => o.trim()).filter(Boolean) : [], help_text: null, position: fields?.length ?? 0, archived: false });
      setFields((current) => [...(current ?? []), made]); setLabel(""); setOptions("");
    } catch (caught) { setError(errorMessage(caught, "Could not add the field.")); }
  }

  async function toggle(field: Field) {
    try {
      const saved = await customFieldsApi.update(field.id, { label: field.label, kind: field.kind, options: field.options ?? [], help_text: field.help_text ?? null, position: field.position ?? 0, archived: !field.archived });
      setFields((current) => current?.map((f) => (f.id === saved.id ? saved : f)) ?? null);
    } catch (caught) { setError(errorMessage(caught, "Could not change the field.")); }
  }

  return <section className="card notes-card" aria-labelledby="cf-settings-title">
    <h2 id="cf-settings-title">Custom fields</h2>
    <p className="muted">Your own fields on candidates and jobs, such as a notice period, current pay or a cost center. A field's type stays as it was made, so saved values keep their meaning; archive one to stop showing it.</p>
    <div className="segmented" role="group" aria-label="Fields on">
      {(["candidate", "job"] as const).map((e) => <button key={e} type="button" aria-pressed={entity === e} className={entity === e ? "active" : ""} onClick={() => setEntity(e)}>{e === "candidate" ? "Candidates" : "Jobs"}</button>)}
    </div>
    {fields && !fields.length && <p>No {entity} fields yet.</p>}
    {!!fields?.length && <ul className="passkey-list">{fields.map((field) => <li key={field.id}><div className="passkey-row">
      <span><strong>{field.label}</strong> <small className="muted">{KINDS.find((k) => k.value === field.kind)?.label}{field.kind === "choice" ? `: ${(field.options ?? []).join(", ")}` : ""}{field.archived ? " · archived" : ""}</small></span>
      <button type="button" className="secondary" onClick={() => void toggle(field)}>{field.archived ? "Restore" : "Archive"}</button>
    </div></li>)}</ul>}
    <form onSubmit={(event) => void add(event)} className="settings-stack" aria-label="Add a field">
      <div className="form-grid">
        <div><label htmlFor="cf-label">Name</label><input id="cf-label" required maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Notice period (days)" /></div>
        <div><label htmlFor="cf-kind">Type</label><select id="cf-kind" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>{KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}</select></div>
      </div>
      {kind === "choice" && <><label htmlFor="cf-options">Choices, one per line</label><textarea id="cf-options" rows={3} value={options} onChange={(e) => setOptions(e.target.value)} /></>}
      <button type="submit">Add field</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  </section>;
}

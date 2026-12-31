import { useRef, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";

export interface FieldSpec {
  name: string; label: string; type?: string; required?: boolean; value?: string;
  options?: { value: string; label: string }[]; min?: string; max?: string;
  /** Shown only while this holds for what is chosen so far, as a reason only a decline needs. */
  showWhen?: (values: Record<string, string>) => boolean;
}
export function WorkflowForm({ fields, submitLabel, onSubmit }: {
  fields: FieldSpec[]; submitLabel: string; onSubmit: (values: Record<string, string>) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const guard = useRef(false);
  const [current, setCurrent] = useState<Record<string, string>>(
    () => Object.fromEntries(fields.map(field => [field.name, field.value ?? ""])));
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (guard.current) return;
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form).entries()) as Record<string, string>;
    guard.current = true; setBusy(true); setError(""); setSaved(false);
    try { await onSubmit(values); setSaved(true); }
    catch (e) { setError(errorMessage(e, "Could not save.")); }
    finally { guard.current = false; setBusy(false); }
  }
  return <form className="workflow-form" onSubmit={submit} onChange={event => {
    const target = event.target as HTMLInputElement;
    setSaved(false);
    if (target.name) setCurrent(values => ({ ...values, [target.name]: target.value }));
  }}>
    <fieldset disabled={busy}><div className="form-grid">{fields.filter(field => !field.showWhen || field.showWhen(current)).map(field => <label key={field.name}>
      {field.label}{field.required ? " *" : ""}
      {field.options ? <select name={field.name} defaultValue={field.value ?? ""} required={field.required}>
        <option value="">Choose…</option>{field.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select> : field.type === "textarea" ? <textarea name={field.name} required={field.required} defaultValue={field.value} /> :
        <input name={field.name} type={field.type ?? "text"} required={field.required} defaultValue={field.value}
          min={field.min} max={field.max} step={field.type === "number" ? "0.01" : undefined} />}
    </label>)}</div><button type="submit">{busy ? "Saving…" : submitLabel}</button></fieldset>
    {error && <p role="alert" className="error">{error}</p>}{saved && <p role="status">Saved.</p>}
  </form>;
}

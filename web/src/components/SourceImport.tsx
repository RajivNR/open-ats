/**
 * Import candidates from Greenhouse, Lever, Ashby or Workable.
 *
 * An administrator pastes the other system's API key, previews the first
 * people and what would happen to each, then starts an import the server runs
 * in the background, a page at a time. The key is kept only while it runs.
 */

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { request, errorMessage } from "../api/client";
import type { components } from "../api/schema";
import { formatDateTime } from "../dates";
import { StatusBadge } from "./ui";

type Source = components["schemas"]["SourceAccess"]["source"];
type ImportPreview = components["schemas"]["ImportPreview"];
type ImportRow = components["schemas"]["CandidateImportRow"];

const SOURCES: Record<Source, { name: string; key: string }> = {
  greenhouse: { name: "Greenhouse", key: "A Harvest API key with permission to list candidates (Configure → Dev Center → API Credential Management)." },
  lever: { name: "Lever", key: "An API key with read access to opportunities (Settings → Integrations and API → API credentials)." },
  ashby: { name: "Ashby", key: "An API key with candidate read access, and file access for CVs (Admin → API Keys)." },
  workable: { name: "Workable", key: "An access token with read candidates access (Settings → Integrations → Apps), and your account name." },
};
const STATUS_TEXT: Record<ImportPreview["people"][number]["status"], string> = {
  new: "Will be added",
  in_ats: "Already in openATS",
  already_imported: "Imported before",
  no_email: "No email, skipped",
};

export const sourceImports = {
  preview: (body: { source: Source; api_key: string; account: string }) =>
    request<ImportPreview>("/imports/preview", { method: "POST", body: JSON.stringify(body) }),
  start: (body: { source: Source; api_key: string; account: string; include_cvs: boolean }) =>
    request<ImportRow>("/imports", { method: "POST", body: JSON.stringify(body) }),
  list: () => request<ImportRow[]>("/imports"),
  cancel: (id: string) => request<ImportRow>(`/imports/${id}/cancel`, { method: "POST" }),
};

export function SourceImport() {
  const [source, setSource] = useState<Source>("greenhouse");
  const [apiKey, setApiKey] = useState("");
  const [account, setAccount] = useState("");
  const [cvs, setCvs] = useState(true);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [imports, setImports] = useState<ImportRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const guard = useRef(false);
  const active = imports.find(row => row.status === "queued" || row.status === "running");

  const load = () => sourceImports.list().then(setImports).catch(e => setError(errorMessage(e, "Could not load imports.")));
  useEffect(() => { void load(); }, []);
  // While an import runs, its counts are read again every few seconds.
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => { void load(); }, 5000);
    return () => window.clearInterval(timer);
  }, [active?.id]);

  async function act(run: () => Promise<void>) {
    if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try { await run(); }
    catch (e) { setError(errorMessage(e, "That did not work.")); }
    finally { guard.current = false; setBusy(false); }
  }
  const body = () => ({ source, api_key: apiKey.trim(), account: account.trim() });
  const previewNow = (event: FormEvent) => { event.preventDefault(); void act(async () => setPreview(await sourceImports.preview(body()))); };
  const startNow = () => void act(async () => {
    await sourceImports.start({ ...body(), include_cvs: cvs });
    setApiKey(""); setPreview(null); await load();
  });

  return <section aria-labelledby="source-import-title">
    <h2 id="source-import-title">From another system</h2>
    <p>Bring people over from Greenhouse, Lever, Ashby or Workable. Anyone whose email is already in openATS is left as they are, and running an import again adds nobody twice. The key is kept only while the import runs.</p>
    <form className="note-form" onSubmit={previewNow} aria-label="Import from another system"><fieldset disabled={busy || !!active}>
      <label>System<select value={source} onChange={e => { setSource(e.target.value as Source); setPreview(null); }}>
        {(Object.keys(SOURCES) as Source[]).map(key => <option key={key} value={key}>{SOURCES[key].name}</option>)}
      </select></label>
      {source === "workable" && <label>Workable account name<input value={account} required onChange={e => { setAccount(e.target.value); setPreview(null); }} placeholder="acme, from acme.workable.com" /></label>}
      <label>API key<input type="password" autoComplete="off" required minLength={8} value={apiKey} onChange={e => { setApiKey(e.target.value); setPreview(null); }} /></label>
      <p className="hint">{SOURCES[source].key}</p>
      <label className="check"><input type="checkbox" checked={cvs} onChange={e => setCvs(e.target.checked)} />Bring CVs too, checked for viruses like any upload</label>
      <div className="entry-actions"><button type="submit">Preview</button></div>
    </fieldset></form>
    {busy && <p role="status">Working…</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {preview && <>
      <p role="status">The first {preview.people.length} people in {SOURCES[preview.source].name}{preview.more ? ", and more" : ""}:</p>
      <div className="table-scroll"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>CV</th><th>Result</th></tr></thead><tbody>
        {preview.people.map((person, index) => <tr key={index}><td>{person.name}</td><td>{person.email ?? "None"}</td><td>{person.title ?? ""}</td><td>{person.has_cv ? "Yes" : "No"}</td><td>{STATUS_TEXT[person.status]}</td></tr>)}
      </tbody></table></div>
      <div className="entry-actions"><button disabled={busy} onClick={startNow}>Import everyone from {SOURCES[preview.source].name}</button></div>
    </>}
    {imports.length > 0 && <>
      <h3>Imports</h3>
      <ul>{imports.map(row => <li key={row.id}>
        <strong>{SOURCES[row.source].name}</strong> <StatusBadge value={row.status === "done" ? "completed" : row.status === "running" || row.status === "queued" ? "queued" : row.status === "failed" ? "failed" : "cancelled"} /> {row.status}
        {" · "}{row.imported} added, {row.duplicates} already in openATS, {row.skipped} skipped{row.include_cvs ? `, ${row.cvs} CVs` : ""}{row.failed ? `, ${row.failed} could not be added` : ""}
        {" · "}started {formatDateTime(row.created_at)}{row.created_by_name ? ` by ${row.created_by_name}` : ""}
        {row.last_error && <p className="error">{row.last_error}</p>}
        {(row.status === "queued" || row.status === "running") && <button className="secondary" disabled={busy} onClick={() => void act(async () => { await sourceImports.cancel(row.id); await load(); })}>Stop import</button>}
      </li>)}</ul>
      {imports.some(row => row.imported > 0) && <p><Link to="/candidates">See candidates</Link></p>}
    </>}
  </section>;
}

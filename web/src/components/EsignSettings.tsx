/**
 * E-signature (migration 0123): sign offer letters through DocuSeal instead of
 * openATS's own typed-name signature. The API key is checked with DocuSeal, sealed,
 * and never shown again; leaving it blank keeps the saved one.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { StatePill } from "./CalendarProviders";

type Setup = components["schemas"]["EsignSetup"];

export const esignApi = {
  load: () => request<Setup>("/integrations/esign"),
  save: (base_url: string, api_key: string | null) =>
    request<Setup>("/integrations/esign", { method: "PUT", body: JSON.stringify({ base_url, api_key }) }),
  remove: () => request<void>("/integrations/esign", { method: "DELETE" }),
};

export function EsignSettings({ onChange }: { onChange?: () => void }) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [baseUrl, setBaseUrl] = useState("https://api.docuseal.com");
  const [key, setKey] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);

  function show(value: Setup) { setSetup(value); setBaseUrl(value.base_url); setKey(""); }
  useEffect(() => { esignApi.load().then(show).catch((caught) => setError(errorMessage(caught, "Could not load e-signature settings."))); }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setStatus("");
    try { show(await esignApi.save(baseUrl.trim(), key.trim() || null)); setStatus("Saved. DocuSeal accepted the key."); onChange?.(); }
    catch (caught) { setError(errorMessage(caught, "Could not save DocuSeal.")); }
    finally { setBusy(false); }
  }

  async function remove() {
    setBusy(true); setError("");
    try { await esignApi.remove(); show(await esignApi.load()); setConfirmRemove(false); setStatus("Offer letters are signed in openATS again."); onChange?.(); }
    catch (caught) { setError(errorMessage(caught, "Could not turn DocuSeal off.")); }
    finally { setBusy(false); }
  }

  if (!setup) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  const on = setup.provider === "docuseal";
  return <form className="card notes-card" onSubmit={(event) => void save(event)} aria-labelledby="esign-title">
    <div className="integration-head"><h2 id="esign-title">DocuSeal</h2>
      <StatePill tone={on ? (setup.status === "error" ? "failed" : "active") : "none"} label={on ? (setup.status === "error" ? "Needs attention" : "On") : "Not set up"} /></div>
    <p className="section-intro">Without this, candidates sign offer letters in openATS by typing their name, with the evidence recorded. If your company needs a recognized e-signature service, connect DocuSeal (open source; its cloud, or your own server). Candidates then sign there, and the signed PDF comes back as the signed copy.</p>
    {on && setup.status === "error" && setup.last_error && <p className="error" role="status">Last problem: {setup.last_error}</p>}
    <label htmlFor="esign-url">DocuSeal API address</label>
    <input id="esign-url" type="url" required value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} />
    <p className="hint">https://api.docuseal.com, https://api.docuseal.eu for the EU cloud, or https://your-docuseal-server/api.</p>
    <label htmlFor="esign-key">API key</label>
    <input id="esign-key" type="password" autoComplete="new-password" value={key} onChange={(event) => setKey(event.target.value)}
      placeholder={on ? "Saved. Enter a new one to replace it." : "From DocuSeal: Settings → API"} required={!on} />
    <div className="form-actions">
      <button type="submit" disabled={busy}>{busy ? "Checking with DocuSeal…" : "Save DocuSeal"}</button>
      {on && (confirmRemove
        ? <><button type="button" disabled={busy} onClick={() => void remove()}>Sign in openATS instead</button>
            <button type="button" className="secondary" onClick={() => setConfirmRemove(false)}>Keep DocuSeal</button></>
        : <button type="button" className="secondary" onClick={() => setConfirmRemove(true)}>Turn off…</button>)}
      {status && <p role="status">{status}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  </form>;
}

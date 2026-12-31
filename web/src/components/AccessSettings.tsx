/**
 * Settings → Access (migration 0126): where openATS may be used from, which email
 * domains may be invited, and sign-in alerts. A list that would shut out the
 * person saving it is refused by the server.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

type View = components["schemas"]["AccessView"];
type Body = components["schemas"]["AccessSettings"];

export const accessApi = {
  load: () => request<View>("/settings/access"),
  save: (body: Body) => request<View>("/settings/access", { method: "PUT", body: JSON.stringify(body) }),
};

const lines = (text: string) => text.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);

export function AccessSettings() {
  const [view, setView] = useState<View | null>(null);
  const [ips, setIps] = useState("");
  const [domains, setDomains] = useState("");
  const [alerts, setAlerts] = useState(true);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function show(value: View) {
    setView(value);
    setIps((value.ip_allowlist ?? []).join("\n"));
    setDomains((value.trusted_domains ?? []).join("\n"));
    setAlerts(value.sign_in_alerts ?? true);
  }
  useEffect(() => { accessApi.load().then(show).catch((caught) => setError(errorMessage(caught, "Could not load access settings."))); }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setStatus("");
    try { show(await accessApi.save({ ip_allowlist: lines(ips), trusted_domains: lines(domains), sign_in_alerts: alerts })); setStatus("Saved."); }
    catch (caught) { setError(errorMessage(caught, "Could not save access settings.")); }
    finally { setBusy(false); }
  }

  if (!view) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  return <form className="card notes-card settings-stack" onSubmit={(event) => void save(event)} aria-labelledby="access-title">
    <h2 id="access-title">Access</h2>
    <label htmlFor="access-ips">Only allow openATS from these networks (optional)</label>
    <textarea id="access-ips" rows={4} value={ips} onChange={(event) => setIps(event.target.value)}
      placeholder={"203.0.113.0/24\n198.51.100.7"} spellCheck={false} />
    <p className="hint">One address or range per line. Empty allows anywhere. It applies to everyone and to API keys, including sign-in. You are at <strong>{view.your_address ?? "an unknown address"}</strong>; a list that leaves you out is refused.</p>
    <label htmlFor="access-domains">Only invite email addresses at (optional)</label>
    <textarea id="access-domains" rows={2} value={domains} onChange={(event) => setDomains(event.target.value)} placeholder="example.com" spellCheck={false} />
    <p className="hint">Subdomains count too: example.com allows hr.example.com.</p>
    <label className="check"><input type="checkbox" checked={alerts} onChange={(event) => setAlerts(event.target.checked)} />Email people when they sign in from a device or network not used in 90 days</label>
    <div className="form-actions">
      <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save access"}</button>
      {status && <p role="status">{status}</p>}{error && <p className="error" role="alert">{error}</p>}
    </div>
  </form>;
}

/**
 * SCIM provisioning: the token an identity provider such as Okta, Entra ID or
 * Google uses to add, change and deactivate team members (migration 0109).
 *
 * The token is shown once, when made. Making a new one ends the old one.
 */

import { useEffect, useState } from "react";
import { request, errorMessage } from "../api/client";
import type { components } from "../api/schema";
import { formatDateTime } from "../dates";
import { OneTimeSecret } from "./IntegrationsSettings";

type ScimSetup = components["schemas"]["ScimSetup"];
type Role = ScimSetup["default_role"];

export const scimApi = {
  setup: () => request<ScimSetup>("/integrations/scim"),
  issue: (default_role: Role) =>
    request<components["schemas"]["IssuedScimToken"]>("/integrations/scim/token", { method: "POST", body: JSON.stringify({ default_role }) }),
  save: (default_role: Role) => request<ScimSetup>("/integrations/scim", { method: "PUT", body: JSON.stringify({ default_role }) }),
  revoke: () => request<ScimSetup>("/integrations/scim/token", { method: "DELETE" }),
};

const ROLES: { value: Role; label: string }[] = [
  { value: "interviewer", label: "Interviewer" },
  { value: "hiring_manager", label: "Hiring manager" },
  { value: "recruiter", label: "Recruiter" },
  { value: "admin", label: "Administrator" },
];

export function ScimSettings() {
  const [setup, setSetup] = useState<ScimSetup | null>(null);
  const [secret, setSecret] = useState("");
  const [confirm, setConfirm] = useState<"new" | "revoke" | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    scimApi.setup().then(value => { if (live) setSetup(value); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load SCIM provisioning.")); });
    return () => { live = false; };
  }, []);

  async function act(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true); setError(""); setStatus("");
    try { setStatus(await run()); setConfirm(null); }
    catch (e) { setError(errorMessage(e, "That did not work.")); }
    finally { setBusy(false); }
  }

  if (!setup) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  return <section className="card notes-card" aria-labelledby="scim-title">
    <h2 id="scim-title">SCIM provisioning</h2>
    <p>Let Okta, Microsoft Entra ID, Google or another identity provider add people to your team, keep their names and emails current, and switch them off when they leave. Removing someone there deactivates them here; their part in the hiring record stays.</p>
    {!setup.sso_active && <p className="hint" role="status">Turn on single sign-on above as well: people added by SCIM sign in through it.</p>}
    <dl>
      <dt>SCIM base URL</dt><dd>{setup.base_url ? <code>{setup.base_url}</code> : "Set the site address under Integrations → Email first."}</dd>
      <dt>Token</dt><dd>{setup.token ? `${setup.token.prefix}… made ${formatDateTime(setup.token.created_at)}${setup.token.last_used_at ? `, last used ${formatDateTime(setup.token.last_used_at)}` : ", not used yet"}` : "None"}</dd>
    </dl>
    <label>People added by SCIM join as
      <select value={setup.default_role} disabled={busy} onChange={e => {
        const role = e.target.value as Role;
        if (setup.token) void act(async () => { setSetup(await scimApi.save(role)); return "Saved."; });
        else setSetup({ ...setup, default_role: role });
      }}>
        {ROLES.map(role => <option key={role.value} value={role.value}>{role.label}</option>)}
      </select>
    </label>
    <p className="hint">Change anyone's role afterwards under Settings → Team. SCIM never makes owners.</p>
    {secret && <OneTimeSecret label="SCIM token" value={secret} onDismiss={() => setSecret("")} />}
    <div className="entry-actions">
      {!setup.token
        ? <button disabled={busy} onClick={() => void act(async () => { const issued = await scimApi.issue(setup.default_role); setSecret(issued.secret); setSetup(issued); return "Token made. Give it to your identity provider with the base URL."; })}>Make a SCIM token</button>
        : confirm === "new"
          ? <><button disabled={busy} onClick={() => void act(async () => { const issued = await scimApi.issue(setup.default_role); setSecret(issued.secret); setSetup(issued); return "New token made. The old one has stopped working."; })}>Make a new token</button><button className="secondary" onClick={() => setConfirm(null)}>Keep the current one</button></>
          : confirm === "revoke"
            ? <><button disabled={busy} onClick={() => void act(async () => { setSetup(await scimApi.revoke()); return "Provisioning stopped. People already added stay as they are."; })}>Stop provisioning</button><button className="secondary" onClick={() => setConfirm(null)}>Keep it</button></>
            : <><button className="secondary" onClick={() => setConfirm("new")}>Make a new token…</button><button className="secondary" onClick={() => setConfirm("revoke")}>Stop provisioning…</button></>}
    </div>
    {status && <p role="status">{status}</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

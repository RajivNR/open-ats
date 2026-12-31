/**
 * Settings → Single sign-on.
 *
 * An identity provider signs in people whose email is on one of its verified
 * domains. The screen walks through the three things that takes: register this
 * app with the provider (the addresses to give it are shown here), tell this
 * app about the provider, and prove each email domain with a DNS TXT record.
 * Secrets are write-only: once saved they are never shown again.
 */

import { roleWord } from "../roles";
import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

type Settings = components["schemas"]["SsoSettings"];
export type Provider = components["schemas"]["SsoProviderView"];
type ProviderInput = components["schemas"]["SsoProviderInput"];

export const ssoApi = {
  load: () => request<Settings>("/settings/sso"),
  create: (body: ProviderInput) => request<Settings>("/settings/sso/providers", { method: "POST", body: JSON.stringify(body) }),
  update: (id: string, body: ProviderInput) => request<Settings>(`/settings/sso/providers/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  setActive: (id: string, is_active: boolean) => request<Settings>(`/settings/sso/providers/${id}/active`, { method: "PUT", body: JSON.stringify({ is_active }) }),
  remove: (id: string) => request(`/settings/sso/providers/${id}`, { method: "DELETE" }),
  addDomain: (id: string, domain: string) => request<Settings>(`/settings/sso/providers/${id}/domains`, { method: "POST", body: JSON.stringify({ domain }) }),
  verify: (id: string) => request<Settings>(`/settings/sso/domains/${id}/verify`, { method: "POST", body: "{}" }),
  removeDomain: (id: string) => request(`/settings/sso/domains/${id}`, { method: "DELETE" }),
};

const ROLES = [["interviewer", "Interviewer"], ["hiring_manager", "Hiring manager"], ["recruiter", "Recruiter"], ["limited", "Employee"]] as const;

function Copyable({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="copyable">
      <span className="copyable-label">{label}</span>
      <code>{value}</code>
      <button type="button" className="link" onClick={() => {
        void navigator.clipboard?.writeText(value).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
      }}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}

export function SsoSettings() {
  const [data, setData] = useState<Settings | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<Provider | "new" | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    ssoApi.load().then(setData).catch((caught) => setError(errorMessage(caught, "Could not load single sign-on settings.")));
  }, []);

  async function run(work: () => Promise<Settings | unknown>, done?: string) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await work();
      setData(result && typeof result === "object" && "providers" in result ? result as Settings : await ssoApi.load());
      if (done) setNotice(done);
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card notes-card settings-section sso-settings" aria-label="Single sign-on">
      <h2>Single sign-on</h2>
      <p className="section-intro">Let people sign in with your company’s identity provider, such as Microsoft Entra, Google Workspace or Okta. It applies to email addresses on the domains you verify below.</p>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && <>
        <details className="sso-register">
          <summary>What to give your identity provider</summary>
          <Copyable label="Redirect address (OpenID Connect)" value={data.oidc_redirect_uri} />
          <Copyable label="Reply address (SAML)" value={data.saml_acs_url} />
          <p className="hint">For SAML, each provider below also has a metadata address you can give instead.</p>
        </details>

        {!data.providers.length && editing !== "new" && <p className="muted">No identity provider yet. People sign in with a password.</p>}
        {data.providers.map((provider) => editing !== "new" && editing?.id === provider.id
          ? <ProviderForm key={provider.id} provider={provider} busy={busy} onCancel={() => setEditing(null)}
              onSave={(body) => run(() => ssoApi.update(provider.id, body), "Saved.").then((ok) => { if (ok) setEditing(null); })} />
          : <ProviderCard key={provider.id} provider={provider} busy={busy} run={run} onEdit={() => setEditing(provider)} />)}

        {editing === "new"
          ? <ProviderForm busy={busy} onCancel={() => setEditing(null)}
              onSave={(body) => run(() => ssoApi.create(body), "Provider added. Next, add and verify an email domain.").then((ok) => { if (ok) setEditing(null); })} />
          : <button type="button" className="secondary" disabled={busy || editing !== null} onClick={() => setEditing("new")}>Add an identity provider</button>}
      </>}
    </section>
  );
}

function ProviderCard({ provider, busy, run, onEdit }: {
  provider: Provider; busy: boolean; onEdit: () => void;
  run: (work: () => Promise<unknown>, done?: string) => Promise<boolean>;
}) {
  const [domain, setDomain] = useState("");
  const verified = provider.domains.some((item) => item.verified_at);
  return (
    <article className="sso-provider" aria-label={provider.name}>
      <header>
        <div>
          <strong>{provider.name}</strong>
          <span className="muted"> · {provider.protocol === "oidc" ? "OpenID Connect" : "SAML"}</span>
        </div>
        <span className={`status-badge status-${provider.is_active ? "active" : "on_hold"}`}><span className="status-dot" />{provider.is_active ? "On" : "Off"}</span>
      </header>
      <p className="muted sso-facts">
        {provider.protocol === "oidc"
          ? <>Secret: {provider.client_secret_env ? <>from the environment variable <code>{provider.client_secret_env}</code></> : provider.secret_saved ? "saved" : "missing"}</>
          : <>Certificate: {provider.certificate_saved ? "saved" : "missing"}</>}
        {" · "}{provider.jit_provisioning ? `New people are created as ${roleWord(provider.default_role)}` : "Only existing team members can sign in"}
      </p>
      {provider.saml_metadata_url && <Copyable label="Metadata address" value={provider.saml_metadata_url} />}

      <h4>Email domains</h4>
      {!provider.domains.length && <p className="muted">Add the domain your people’s email addresses use, then verify it.</p>}
      <ul className="sso-domains">
        {provider.domains.map((item) => (
          <li key={item.id}>
            <div className="sso-domain-head">
              <strong>{item.domain}</strong>
              <span className={`status-badge status-${item.verified_at ? "completed" : "pending_approval"}`}><span className="status-dot" />{item.verified_at ? "Verified" : "Not verified"}</span>
              <button type="button" className="link" disabled={busy} onClick={() => void run(() => ssoApi.removeDomain(item.id), `${item.domain} removed.`)}>Remove</button>
            </div>
            {!item.verified_at && <div className="sso-verify">
              <p className="hint">Add this TXT record to the domain’s DNS, then check it. It can take a few minutes to appear.</p>
              <Copyable label="Name" value={item.record_name} />
              <Copyable label="Value" value={item.record_value} />
              <button type="button" className="secondary" disabled={busy} onClick={() => void run(() => ssoApi.verify(item.id), `${item.domain} is verified.`)}>Check now</button>
            </div>}
          </li>
        ))}
      </ul>
      <form className="sso-add-domain" onSubmit={(event) => {
        event.preventDefault();
        if (domain.trim()) void run(() => ssoApi.addDomain(provider.id, domain.trim())).then((ok) => { if (ok) setDomain(""); });
      }}>
        <label className="sr-only" htmlFor={`domain-${provider.id}`}>Email domain</label>
        <input id={`domain-${provider.id}`} placeholder="example.com" value={domain} onChange={(event) => setDomain(event.target.value)} />
        <button type="submit" className="secondary" disabled={busy || !domain.trim()}>Add domain</button>
      </form>

      <div className="note-form-actions">
        <button type="button" disabled={busy || (!provider.is_active && !verified)}
          title={!provider.is_active && !verified ? "Verify a domain first" : undefined}
          onClick={() => void run(() => ssoApi.setActive(provider.id, !provider.is_active), provider.is_active ? "Single sign-on is off." : "Single sign-on is on.")}>
          {provider.is_active ? "Switch off" : "Switch on"}
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={onEdit}>Edit</button>
        <button type="button" className="link" disabled={busy} onClick={() => void run(() => ssoApi.remove(provider.id), `${provider.name} removed.`)}>Delete</button>
      </div>
      {!provider.is_active && !verified && <p className="hint">Switching on needs at least one verified domain.</p>}
    </article>
  );
}

export function ProviderForm({ provider, busy, onSave, onCancel }: {
  provider?: Provider; busy: boolean; onSave: (body: ProviderInput) => void; onCancel: () => void;
}) {
  const [protocol, setProtocol] = useState<"oidc" | "saml">(provider?.protocol ?? "oidc");
  const [name, setName] = useState(provider?.name ?? "");
  const [issuer, setIssuer] = useState(provider?.issuer ?? "");
  const [clientId, setClientId] = useState(provider?.client_id ?? "");
  const [secretSource, setSecretSource] = useState<"env" | "paste">(provider?.secret_saved ? "paste" : "env");
  const [secretEnv, setSecretEnv] = useState(provider?.client_secret_env ?? "");
  const [secret, setSecret] = useState("");
  const [entityId, setEntityId] = useState(provider?.entity_id ?? "");
  const [ssoUrl, setSsoUrl] = useState(provider?.sso_url ?? "");
  const [certificate, setCertificate] = useState("");
  const [claimEmail, setClaimEmail] = useState(provider?.claim_email ?? "email");
  const [claimName, setClaimName] = useState(provider?.claim_name ?? "name");
  const [jit, setJit] = useState(provider?.jit_provisioning ?? false);
  const [role, setRole] = useState<ProviderInput["default_role"]>((provider?.default_role as ProviderInput["default_role"]) ?? "interviewer");

  function submit(event: FormEvent) {
    event.preventDefault();
    onSave({
      name: name.trim(), protocol,
      issuer: protocol === "oidc" ? issuer.trim() || null : null,
      client_id: protocol === "oidc" ? clientId.trim() || null : null,
      // Blank means "keep what is saved".
      client_secret: protocol === "oidc" && secretSource === "paste" ? secret || null : null,
      client_secret_env: protocol === "oidc" && secretSource === "env" ? secretEnv.trim() || null : null,
      entity_id: protocol === "saml" ? entityId.trim() || null : null,
      sso_url: protocol === "saml" ? ssoUrl.trim() || null : null,
      x509_cert: protocol === "saml" ? certificate.trim() || null : null,
      scopes: provider?.scopes ?? "openid email profile",
      claim_email: claimEmail.trim() || "email", claim_name: claimName.trim() || "name",
      jit_provisioning: jit, default_role: role,
    });
  }

  return (
    <form className="apply sso-form" onSubmit={submit} aria-label={provider ? `Edit ${provider.name}` : "New identity provider"}>
      <div className="pair">
        <div><label htmlFor="sso-name">Name</label><input id="sso-name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="Company Entra" /></div>
        <div><label htmlFor="sso-protocol">Protocol</label>
          <select id="sso-protocol" value={protocol} disabled={!!provider} onChange={(e) => setProtocol(e.target.value as "oidc" | "saml")}>
            <option value="oidc">OpenID Connect</option><option value="saml">SAML 2.0</option>
          </select></div>
      </div>
      {protocol === "oidc" ? <>
        <label htmlFor="sso-issuer">Issuer URL</label>
        <input id="sso-issuer" required value={issuer} onChange={(e) => setIssuer(e.target.value)} placeholder="https://login.microsoftonline.com/<tenant>/v2.0" />
        <label htmlFor="sso-client">Client ID</label>
        <input id="sso-client" required value={clientId} onChange={(e) => setClientId(e.target.value)} />
        <fieldset className="sso-secret">
          <legend>Client secret</legend>
          <label className="check"><input type="radio" name="secret-source" checked={secretSource === "env"} onChange={() => setSecretSource("env")} /><span>Read it from an environment variable (recommended: the secret never enters the database)</span></label>
          <label className="check"><input type="radio" name="secret-source" checked={secretSource === "paste"} onChange={() => setSecretSource("paste")} /><span>Paste it here</span></label>
          {secretSource === "env"
            ? <><label htmlFor="sso-env">Variable name</label><input id="sso-env" value={secretEnv} onChange={(e) => setSecretEnv(e.target.value.toUpperCase())} placeholder="SSO_CLIENT_SECRET" /></>
            : <><label htmlFor="sso-secret">Secret</label><input id="sso-secret" type="password" autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)}
                placeholder={provider?.secret_saved ? "Saved. Leave blank to keep it." : ""} />
                <p className="hint">Once saved it is never shown again.</p></>}
        </fieldset>
      </> : <>
        <label htmlFor="sso-entity">Identity provider entity ID</label>
        <input id="sso-entity" required value={entityId} onChange={(e) => setEntityId(e.target.value)} />
        <label htmlFor="sso-url">Sign-in URL</label>
        <input id="sso-url" required value={ssoUrl} onChange={(e) => setSsoUrl(e.target.value)} placeholder="https://" />
        <label htmlFor="sso-cert">Signing certificate</label>
        <textarea id="sso-cert" rows={4} value={certificate} onChange={(e) => setCertificate(e.target.value)}
          placeholder={provider?.certificate_saved ? "Saved. Leave blank to keep it." : "-----BEGIN CERTIFICATE-----"} />
      </>}
      <details className="optional-details">
        <summary>Claims and new accounts</summary>
        <div className="pair">
          <div><label htmlFor="sso-claim-email">Email claim</label><input id="sso-claim-email" value={claimEmail} onChange={(e) => setClaimEmail(e.target.value)} /></div>
          <div><label htmlFor="sso-claim-name">Name claim</label><input id="sso-claim-name" value={claimName} onChange={(e) => setClaimName(e.target.value)} /></div>
        </div>
        <label className="check"><input type="checkbox" checked={jit} onChange={(e) => setJit(e.target.checked)} />
          <span>Create an account the first time someone signs in (otherwise only existing team members can)</span></label>
        {jit && <><label htmlFor="sso-role">Their role</label>
          <select id="sso-role" value={role} onChange={(e) => setRole(e.target.value as ProviderInput["default_role"])}>
            {ROLES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <p className="hint">New people never start as an owner or administrator.</p></>}
      </details>
      <div className="note-form-actions">
        <button type="submit" disabled={busy}>{busy ? "Saving…" : provider ? "Save provider" : "Add provider"}</button>
        <button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

import { Icon } from "./ui";
/**
 * Integrations → Calendar, for owners and administrators: the OAuth application
 * the workspace registered with Google Workspace or Microsoft 365.
 *
 * Each person still connects their own calendar; this decides which providers
 * they can connect to. The client secret is write-only: the screen shows that
 * one is saved, never what it is. Without a setup here, the server's own
 * configuration applies, if it has one.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { integrations, type CalendarProviderSetup, type CalendarSetup } from "../api/integrations";

type Provider = CalendarProviderSetup["provider"];

const GUIDES: Record<Provider, { where: string; link: string; steps: string[] }> = {
  google: {
    where: "Google Cloud console",
    link: "https://console.cloud.google.com/apis/credentials",
    steps: [
      "In a Google Cloud project, enable the Google Calendar API.",
      "Set up the OAuth consent screen with the calendar.freebusy and calendar.events scopes. Choose Internal to keep it to your Google Workspace accounts.",
      "Create an OAuth client ID of type Web application, and add the redirect URI below.",
      "Paste the client ID and client secret here.",
    ],
  },
  microsoft: {
    where: "Microsoft Entra admin center",
    link: "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
    steps: [
      "Under App registrations, choose New registration, and add a Web redirect URI: the one below.",
      "Under API permissions, add the Microsoft Graph delegated permissions User.Read, offline_access, Calendars.ReadBasic and, to add interviews to calendars, Calendars.ReadWrite.",
      "Under Certificates & secrets, create a client secret.",
      "Paste the application (client) ID, the secret's value and your directory (tenant) ID here.",
    ],
  },
};

/** How a provider stands, in a word and a colour the status badge already knows. */
export function providerState(provider: CalendarProviderSetup): { tone: string; label: string } {
  if (provider.source === "none") return { tone: "none", label: "Not set up" };
  if (!provider.is_enabled) return { tone: "cancelled", label: "Off" };
  if (provider.problem) return { tone: "failed", label: "Needs attention" };
  return { tone: "active", label: "On" };
}

export function StatePill({ tone, label }: { tone: string; label: string }) {
  return <span className={`status-badge state-pill status-${tone}`}><span className="status-dot"/>{label}</span>;
}

const people = (count: number) => `${count} ${count === 1 ? "person" : "people"}`;

export function CalendarProviders({ onChange }: { onChange?: () => void }) {
  const [setup, setSetup] = useState<CalendarSetup | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<Provider | null>(null);
  const [removing, setRemoving] = useState<Provider | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    integrations.calendarSetup().then(value => { if (live) setSetup(value); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load the calendar setup.")); });
    return () => { live = false; };
  }, []);

  async function act(run: () => Promise<CalendarSetup>, done: string) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      setSetup(await run());
      setEditing(null); setRemoving(null); setNotice(done);
      onChange?.();
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the calendar setup."));
    } finally {
      setBusy(false);
    }
  }

  return <section className="card notes-card calendar-providers" aria-label="Calendar providers">
    <h2>Calendar providers</h2>
    <p className="section-intro">Choose the calendars your team keeps meetings in. Once a provider is on, each person connects their own calendar, and scheduling leaves out times they are busy.</p>
    {setup?.prerequisite && <p className="error" role="alert">The server needs one more setting before calendars can be set up: {setup.prerequisite}</p>}
    {notice && <p role="status" className="calendar-notice">{notice}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {!setup && !error && <p className="muted">Loading…</p>}
    {setup?.providers.map(provider => {
      const state = providerState(provider);
      const name = provider.name;
      return <article key={provider.provider} className="provider-card" aria-label={name}>
        <header>
          <span className={`provider-mark provider-${provider.provider}`} aria-hidden="true">{provider.provider === "google" ? "G" : "M"}</span>
          <div><h3>{name}</h3>
            <p className="muted">{provider.source === "workspace" ? "Set up for this workspace"
              : provider.source === "server" ? "Provided by the server’s configuration"
              : provider.provider === "google" ? "Google Calendar in Google Workspace or Gmail accounts" : "Outlook calendars in Microsoft 365 accounts"}</p></div>
          <StatePill {...state}/>
        </header>
        {provider.source !== "none" && <dl className="provider-facts">
          <div><dt>Client ID</dt><dd><code>{provider.client_id}</code></dd></div>
          {provider.provider === "microsoft" && <div><dt>Directory</dt><dd>{provider.tenant}</dd></div>}
          <div><dt>Connected</dt><dd>{people(provider.connected_members)}</dd></div>
        </dl>}
        {provider.problem && provider.source !== "none" && provider.is_enabled && <p className="error">{provider.problem}</p>}
        {!provider.is_enabled && provider.connected_members > 0 && <p className="muted">Calendars connected through {name} are not checked while it is off.</p>}

        {editing === provider.provider
          ? <ProviderForm provider={provider} busy={busy} onCancel={() => setEditing(null)}
              onSave={body => void act(() => integrations.saveCalendarProvider(provider.provider, body),
                `Saved. People can now connect their ${name} calendars.`)} />
          : removing === provider.provider
            ? <div className="provider-actions" role="group" aria-label={`Remove ${name} setup`}>
                <p>Remove this workspace’s {name} setup?{provider.connected_members > 0 ? ` The ${people(provider.connected_members)} connected through it will need to reconnect.` : ""}</p>
                <button type="button" className="danger-button" disabled={busy} onClick={() => void act(() => integrations.removeCalendarProvider(provider.provider), `Removed the ${name} setup.`)}>Confirm remove</button>
                <button type="button" className="secondary" onClick={() => setRemoving(null)}>Keep it</button>
              </div>
            : <div className="provider-actions">
                {provider.source === "workspace" ? <>
                  <button type="button" className="secondary" disabled={busy || !!setup.prerequisite} onClick={() => setEditing(provider.provider)}>Edit {name}</button>
                  <button type="button" className="secondary" disabled={busy || !!setup.prerequisite} onClick={() => void act(
                    () => integrations.saveCalendarProvider(provider.provider, { client_id: provider.client_id ?? "", tenant: provider.tenant, is_enabled: !provider.is_enabled }),
                    provider.is_enabled ? `${name} is off. Nobody can connect it, and connected calendars are not checked.` : `${name} is on again.`)}>
                    {provider.is_enabled ? `Turn off ${name}` : `Turn on ${name}`}</button>
                  <button type="button" className="link" onClick={() => setRemoving(provider.provider)}>Remove</button>
                </> : <button type="button" disabled={busy || !!setup.prerequisite} onClick={() => setEditing(provider.provider)}>
                  {provider.source === "server" ? `Use your own ${name} app` : `Set up ${name}`}</button>}
              </div>}
      </article>;
    })}
  </section>;
}

function ProviderForm({ provider, busy, onSave, onCancel }: {
  provider: CalendarProviderSetup; busy: boolean;
  onSave: (body: { client_id: string; client_secret: string | null; tenant: string | null; is_enabled: boolean }) => void;
  onCancel: () => void;
}) {
  const own = provider.source === "workspace";
  const [clientId, setClientId] = useState(own ? provider.client_id ?? "" : "");
  const [secret, setSecret] = useState("");
  const [tenant, setTenant] = useState(own && provider.tenant ? provider.tenant : "organizations");
  const [copied, setCopied] = useState(false);
  const guide = GUIDES[provider.provider];
  const microsoft = provider.provider === "microsoft";
  const changingApp = provider.connected_members > 0 && clientId.trim() !== (provider.client_id ?? "");

  function submit(event: FormEvent) {
    event.preventDefault();
    onSave({ client_id: clientId.trim(), client_secret: secret.trim() || null, tenant: microsoft ? tenant.trim() : null, is_enabled: true });
  }

  return <form className="provider-form" onSubmit={submit} aria-label={`${provider.name} setup`}><fieldset disabled={busy}>
    <details className="provider-guide" open={!own}><summary>How to create the app in the {guide.where}</summary>
      <ol>{guide.steps.map(step => <li key={step}>{step}</li>)}</ol>
      <a href={guide.link} target="_blank" rel="noreferrer">Open the {guide.where} <Icon name="external" size={16}/><span className="sr-only"> (opens in a new tab)</span></a>
    </details>
    {provider.redirect_uri && <label>Redirect URI to register
      <span className="copy-field"><input readOnly value={provider.redirect_uri} onFocus={e => e.currentTarget.select()} />
        <button type="button" className="secondary" onClick={() => void navigator.clipboard?.writeText(provider.redirect_uri ?? "").then(() => setCopied(true)).catch(() => undefined)}>{copied ? "Copied" : "Copy"}</button></span>
    </label>}
    <label>{microsoft ? "Application (client) ID *" : "Client ID *"}
      <input required value={clientId} onChange={e => setClientId(e.target.value)} autoComplete="off" spellCheck={false}
        placeholder={microsoft ? "1a2b3c4d-…" : "…apps.googleusercontent.com"} /></label>
    <label>{own ? "Client secret" : "Client secret *"}
      <input type="password" required={!own} value={secret} onChange={e => setSecret(e.target.value)} autoComplete="new-password"
        placeholder={own ? "Saved. Leave blank to keep it." : ""} /></label>
    {microsoft && <label>Directory (tenant) *
      <input required value={tenant} onChange={e => setTenant(e.target.value)} spellCheck={false} />
      <span className="muted">Your tenant ID or domain limits connections to your company. “organizations” admits any work or school account.</span></label>}
    {changingApp && <p className="muted">A different app disconnects the {people(provider.connected_members)} connected now. They reconnect from this page.</p>}
    <div className="entry-actions"><button type="submit">{busy ? "Saving…" : `Save ${provider.name}`}</button>
      <button type="button" className="secondary" onClick={onCancel}>Cancel</button></div>
  </fieldset></form>;
}

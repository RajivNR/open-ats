import { useEffect, useRef, useState, type FormEvent } from "react";
import { integrations, type ApiKeyRow, type DeliveryRow, type EventInfo, type WebhookRow, type WebhookFields } from "../api/integrations";
import { StatusBadge } from "./ui";
import { errorMessage } from "../api/client";
import { formatDate, formatDateTime } from "../dates";

const when = (value: string | null | undefined) => (value ? formatDateTime(value) : "never");

/** A secret shown once, with a plain warning that it will not be shown again. */
export function OneTimeSecret({ label, value, onDismiss }: { label: string; value: string; onDismiss: () => void }) {
  return <div className="workflow-details" role="status">
    <label>{label}<input readOnly value={value} onFocus={e => e.currentTarget.select()} /></label>
    <p><strong>Copy it now.</strong> It is not stored in a form anyone can read back, and will not be shown again.</p>
    <button type="button" className="secondary" onClick={onDismiss}>I have stored it</button>
  </div>;
}

export function IntegrationsSettings() {
  return <section className="card notes-card"><h2>API keys and webhooks</h2>
    <p>Connect other systems. API keys read and act on jobs, applications and candidates through the same API this application uses, described by its <a href="/openapi.json" target="_blank" rel="noreferrer">OpenAPI document</a>; they cannot administer the organization, handle data requests or review AI output. Webhooks tell another system when something happens in a pipeline, carrying identifiers rather than names or contact details.</p>
    <ApiKeys />
    <Webhooks />
  </section>;
}

function ApiKeys() {
  const [keys, setKeys] = useState<ApiKeyRow[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [name, setName] = useState("");
  const [access, setAccess] = useState<"read_only" | "read_write">("read_only");
  const [expires, setExpires] = useState("");
  const [token, setToken] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const guard = useRef(false);
  useEffect(() => {
    let live = true;
    integrations.keys().then(rows => { if (live) setKeys(rows); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load API keys.")); });
    return () => { live = false; };
  }, [version]);

  async function act(run: () => Promise<void>) {
    if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try { await run(); setVersion(v => v + 1); }
    catch (e) { setError(errorMessage(e, "Could not update API keys.")); }
    finally { guard.current = false; setBusy(false); }
  }

  function issue(event: FormEvent) {
    event.preventDefault();
    void act(async () => {
      const issued = await integrations.issueKey({ name, access, expires_in_days: expires ? Number(expires) : null });
      setToken(issued.token); setName(""); setExpires("");
    });
  }

  return <div>
    <h3>API keys</h3>
    {error && <p role="alert" className="error">{error}</p>}
    {token && <OneTimeSecret label="New API key" value={token} onDismiss={() => setToken("")} />}
    <form className="workflow-form" onSubmit={issue} aria-label="Issue an API key"><fieldset disabled={busy}><div className="form-grid">
      <label>Key name *<input required maxLength={100} value={name} onChange={e => setName(e.target.value)} placeholder="HRIS sync" /></label>
      <label>Access *<select value={access} onChange={e => setAccess(e.target.value as typeof access)}>
        <option value="read_only">Read only</option><option value="read_write">Read and write</option>
      </select></label>
      <label>Expires after (days)<input type="number" min={1} max={730} value={expires} onChange={e => setExpires(e.target.value)} placeholder="Never" /></label>
    </div><button type="submit">Issue API key</button></fieldset></form>
    <p className="muted">Send it as <code>Authorization: Bearer &lt;key&gt;</code>. Changes made with a key are attributed to it.</p>
    {keys && !keys.length && <p>No API keys.</p>}
    {!!keys?.length && <div className="table-scroll"><table>
      <thead><tr><th>Name</th><th>Key</th><th>Access</th><th>Last used</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{keys.map(key => <tr key={key.id}>
        <td>{key.name}<small>by {key.created_by_name ?? "a former member"}</small></td>
        <td><code>{key.prefix}…</code></td>
        <td>{key.access === "read_only" ? "Read only" : "Read and write"}</td>
        <td>{when(key.last_used_at)}</td>
        <td><StatusBadge value={key.status === "active" ? "active" : "cancelled"} /> {key.status}{key.expires_at && key.status === "active" ? ` until ${formatDate(key.expires_at)}` : ""}</td>
        <td>{key.status === "active" && (confirming === key.id
          ? <><button disabled={busy} onClick={() => void act(async () => { await integrations.revokeKey(key.id); setConfirming(null); })}>Confirm revoke</button>
            <button className="secondary" onClick={() => setConfirming(null)}>Keep</button></>
          : <button className="secondary" onClick={() => setConfirming(key.id)}>Revoke {key.name}</button>)}</td>
      </tr>)}</tbody>
    </table></div>}
  </div>;
}

function Webhooks() {
  const [hooks, setHooks] = useState<WebhookRow[] | null>(null);
  const [catalog, setCatalog] = useState<EventInfo[]>([]);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [adding, setAdding] = useState(false);
  const [secret, setSecret] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([integrations.webhooks(), integrations.events()])
      .then(([rows, events]) => { if (live) { setHooks(rows); setCatalog(events); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load webhooks.")); });
    return () => { live = false; };
  }, [version]);
  const reload = () => setVersion(v => v + 1);

  return <div>
    <h3>Webhooks</h3>
    <p className="muted">Each request is signed: <code>ATS-Signature: t=&lt;unix time&gt;,v1=&lt;hex&gt;</code>, where the hex is HMAC-SHA256 of <code>&lt;t&gt;.&lt;body&gt;</code> with the endpoint's secret. Check it and that <code>t</code> is recent. Failed deliveries are retried for about two days.</p>
    {error && <p role="alert" className="error">{error}</p>}
    {secret && <OneTimeSecret label="Signing secret" value={secret} onDismiss={() => setSecret("")} />}
    {adding
      ? <WebhookForm catalog={catalog} onCancel={() => setAdding(false)} onSaved={created => { setAdding(false); if (created) setSecret(created); reload(); }} />
      : <button onClick={() => setAdding(true)}>Add a webhook</button>}
    {hooks?.map(hook => <WebhookEntry key={`${hook.id}-${version}`} hook={hook} catalog={catalog} onSecret={setSecret} onChanged={reload} />)}
  </div>;
}

function WebhookForm({ hook, catalog, onSaved, onCancel }: {
  hook?: WebhookRow; catalog: EventInfo[]; onSaved: (secret?: string) => void; onCancel: () => void;
}) {
  const [url, setUrl] = useState(hook?.url ?? "");
  const [description, setDescription] = useState(hook?.description ?? "");
  const [events, setEvents] = useState<string[]>(hook?.events ?? ["application.created"]);
  const [active, setActive] = useState(hook?.is_active ?? true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setBusy(true); setError("");
    const body = { url, description: description || null, events: events as WebhookFields["events"], is_active: active };
    try {
      if (hook) { await integrations.editWebhook(hook.id, body); onSaved(); }
      else { const created = await integrations.createWebhook(body); onSaved(created.secret); }
    } catch (e) { setError(errorMessage(e, "Could not save the webhook.")); }
    finally { setBusy(false); }
  }
  const toggle = (type: string) => setEvents(rows => rows.includes(type) ? rows.filter(t => t !== type) : [...rows, type]);
  return <form className="note-form" onSubmit={submit} aria-label={hook ? "Edit webhook" : "New webhook"}><fieldset disabled={busy}>
    <label>Receiver URL *<input type="url" required value={url} onChange={e => setUrl(e.target.value)} placeholder="https://example.com/ats-events" /></label>
    <label>Description<input maxLength={500} value={description} onChange={e => setDescription(e.target.value)} /></label>
    <fieldset><legend>Events *</legend>
      {catalog.map(info => <label className="check" key={info.type}><input type="checkbox" checked={events.includes(info.type)} onChange={() => toggle(info.type)} /><span><code>{info.type}</code> {info.description}</span></label>)}
    </fieldset>
    <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />Active</label>
    <div className="entry-actions"><button type="submit" disabled={!events.length}>{busy ? "Saving…" : "Save webhook"}</button><button type="button" className="secondary" onClick={onCancel}>Cancel</button></div>
  </fieldset>{error && <p role="alert" className="error">{error}</p>}</form>;
}

function WebhookEntry({ hook, catalog, onSecret, onChanged }: {
  hook: WebhookRow; catalog: EventInfo[]; onSecret: (secret: string) => void; onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [deliveries, setDeliveries] = useState<DeliveryRow[] | null>(null);
  const [status, setStatus] = useState("");
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [busy, setBusy] = useState(false);
  async function act(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true); setStatus("");
    try { setStatus(await run()); }
    catch (e) { setStatus(errorMessage(e, "Could not update the webhook.")); }
    finally { setBusy(false); }
  }
  const loadDeliveries = () => integrations.deliveries(hook.id).then(setDeliveries).catch(e => setStatus(errorMessage(e, "Could not load deliveries.")));

  return <details className="workflow-details">
    <summary>{hook.url} <StatusBadge value={hook.is_active ? "active" : "cancelled"} /> · {hook.delivered} delivered · {hook.failed} failed{hook.pending ? ` · ${hook.pending} waiting` : ""}{hook.last_delivery_at ? ` · last delivered ${formatDateTime(hook.last_delivery_at)}` : ""}</summary>
    {hook.description && <p>{hook.description}</p>}
    <p className="muted">Events: {hook.events.join(", ")}. Secret {hook.secret_prefix}…</p>
    {editing ? <WebhookForm hook={hook} catalog={catalog} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); onChanged(); }} />
      : <div className="entry-actions">
        <button className="secondary" onClick={() => setEditing(true)}>Edit webhook</button>
        <button className="secondary" disabled={busy || !hook.is_active} onClick={() => void act(async () => { await integrations.test(hook.id); return "Test event queued. The worker sends it within seconds."; })}>Send test event</button>
        {confirmRotate
          ? <><button disabled={busy} onClick={() => void act(async () => { const r = await integrations.rotateSecret(hook.id); onSecret(r.secret); setConfirmRotate(false); return "Secret rotated. Update the receiver before the next event."; })}>Confirm new secret</button>
            <button className="secondary" onClick={() => setConfirmRotate(false)}>Keep current secret</button></>
          : <button className="secondary" onClick={() => setConfirmRotate(true)}>Rotate secret</button>}
      </div>}
    {status && <p role="status">{status}</p>}
    <details><summary onClick={() => { if (!deliveries) void loadDeliveries(); }}>Recent deliveries</summary>
      {deliveries && !deliveries.length && <p>No deliveries yet.</p>}
      {!!deliveries?.length && <div className="table-scroll"><table>
        <thead><tr><th>Event</th><th>Status</th><th>Attempts</th><th>Result</th><th>Created</th><th><span className="sr-only">Retry</span></th></tr></thead>
        <tbody>{deliveries.map(d => <tr key={d.id}>
          <td><code>{d.event_type}</code></td>
          <td><StatusBadge value={d.status === "delivered" ? "completed" : d.status === "failed" ? "failed" : "queued"} /> {d.status}</td>
          <td>{d.attempts}</td>
          <td>{d.last_status_code ? `HTTP ${d.last_status_code}` : ""}{d.last_error ? ` ${d.last_error}` : ""}{d.status === "pending" && d.attempts > 0 ? ` · next try ${when(d.next_attempt_at)}` : ""}{d.delivered_at ? ` · delivered ${when(d.delivered_at)}` : ""}</td>
          <td>{when(d.created_at)}</td>
          <td>{d.status === "failed" && <button className="secondary" disabled={busy} onClick={() => void act(async () => { await integrations.retry(d.id); await loadDeliveries(); return "Delivery queued again."; })}>Retry</button>}</td>
        </tr>)}</tbody>
      </table></div>}
    </details>
  </details>;
}

/**
 * Video meetings: the Jitsi server rooms are made on, and the Zoom app that
 * makes Zoom meetings (migration 0117). Google Meet and Teams need nothing here:
 * they come from a panel member's connected calendar.
 *
 * The Zoom client secret is never shown again once saved. Leaving it blank
 * keeps the saved one; Zoom checks a new one before it is stored.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { StatePill } from "./CalendarProviders";

type Setup = components["schemas"]["VideoMeetingSetup"];
type Settings = components["schemas"]["VideoMeetingSettings"];

export const videoMeetingsApi = {
  setup: () => request<Setup>("/integrations/video-meetings"),
  save: (body: Settings) => request<Setup>("/integrations/video-meetings", { method: "PUT", body: JSON.stringify(body) }),
};

export function VideoMeetingSettings({ onChange }: { onChange?: () => void }) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [jitsi, setJitsi] = useState("");
  const [accountId, setAccountId] = useState("");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function show(value: Setup) {
    setSetup(value);
    setJitsi(value.jitsi_base_url);
    setAccountId(value.zoom?.account_id ?? "");
    setClientId(value.zoom?.client_id ?? "");
    setSecret("");
  }

  useEffect(() => {
    let live = true;
    videoMeetingsApi.setup().then(value => { if (live) show(value); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load video meeting settings.")); });
    return () => { live = false; };
  }, []);

  async function save(body: Settings, done: string) {
    if (busy) return;
    setBusy(true); setError(""); setStatus("");
    try { show(await videoMeetingsApi.save(body)); setStatus(done); onChange?.(); }
    catch (caught) { setError(errorMessage(caught, "Could not save the video meeting settings.")); }
    finally { setBusy(false); }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void save({
      jitsi_base_url: jitsi.trim() || "https://meet.jit.si",
      zoom_account_id: accountId.trim() || null,
      zoom_client_id: clientId.trim() || null,
      zoom_client_secret: secret.trim() || null,
    }, accountId.trim() ? "Saved. Zoom accepted the app." : "Saved.");
  }

  if (!setup) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  const zoom = setup.zoom;
  return <form className="settings-stack" onSubmit={submit} aria-busy={busy}>
    <section className="card notes-card" aria-labelledby="jitsi-title">
      <div className="integration-head"><h2 id="jitsi-title">Jitsi</h2><StatePill tone="active" label="On"/></div>
      <p className="section-intro">Anyone scheduling can make a Jitsi link. Each interview gets its own private room, and nobody needs an account to join. The public server asks the first person in to sign in as moderator; your own Jitsi server need not.</p>
      <label htmlFor="jitsi-url">Jitsi server</label>
      <input id="jitsi-url" type="url" maxLength={200} value={jitsi} placeholder="https://meet.jit.si" onChange={event => setJitsi(event.target.value)} />
      <p className="hint">Leave it as https://meet.jit.si, or use the address of a Jitsi server you run.</p>
    </section>

    <section className="card notes-card" aria-labelledby="zoom-title">
      <div className="integration-head"><h2 id="zoom-title">Zoom</h2>
        <StatePill tone={zoom ? (zoom.status === "error" ? "failed" : "active") : "none"}
          label={zoom ? (zoom.status === "error" ? "Needs attention" : "On") : "Not set up"}/></div>
      <p className="section-intro">Zoom meetings are made in your organization's Zoom account, with a waiting room, and move or disappear when the interview does.</p>
      <ol className="setup-steps">
        <li>In the Zoom App Marketplace, choose Develop, then Build App, then Server-to-Server OAuth.</li>
        <li>Give it the scopes <code>meeting:write:meeting:admin</code> and <code>meeting:delete:meeting:admin</code>, then activate it.</li>
        <li>Copy its account ID, client ID and client secret here.</li>
      </ol>
      {zoom?.status === "error" && zoom.last_error && <p className="error" role="status">Last problem: {zoom.last_error}</p>}
      <div className="form-grid">
        <div><label htmlFor="zoom-account">Account ID</label>
          <input id="zoom-account" autoComplete="off" maxLength={100} value={accountId} onChange={event => setAccountId(event.target.value)} /></div>
        <div><label htmlFor="zoom-client">Client ID</label>
          <input id="zoom-client" autoComplete="off" maxLength={100} value={clientId} onChange={event => setClientId(event.target.value)} /></div>
      </div>
      <label htmlFor="zoom-secret">Client secret</label>
      <input id="zoom-secret" type="password" autoComplete="new-password" maxLength={200} value={secret}
        placeholder={zoom ? "Saved. Enter a new one to replace it." : ""} onChange={event => setSecret(event.target.value)} />
      {zoom && <button type="button" className="secondary" disabled={busy}
        onClick={() => void save({ jitsi_base_url: jitsi.trim() || "https://meet.jit.si" }, "Zoom removed. Meetings already made stay in Zoom.")}>Remove Zoom</button>}
    </section>

    <div className="form-actions">
      <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save video meetings"}</button>
      {status && <p role="status">{status}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  </form>;
}

/**
 * Connecting a member's own Google or Microsoft calendar.
 *
 * Once connected, scheduling links leave out times the member is busy in that
 * calendar, not only the interviews openATS knows about. Only busy times are read.
 * The provider sends the browser back to Integrations → Calendar, and this says
 * how it went. Which providers can be connected is an administrator's choice,
 * made on the same page.
 */

import { useEffect, useState } from "react";
import { ApiError, request } from "../api/client";
import type { components } from "../api/schema";
import { formatDateTime } from "../dates";

export type CalendarSettings = components["schemas"]["CalendarSettings"];
type Provider = components["schemas"]["ProviderOption"]["provider"];

const NAMES: Record<Provider, string> = { google: "Google Calendar", microsoft: "Microsoft Outlook" };

export const calendarApi = {
  mine: () => request<CalendarSettings>("/calendar/me"),
  connect: (provider: Provider, canWrite = false) =>
    request<{ url: string }>(`/calendar/connect/${provider}`, { method: "POST", body: JSON.stringify({ can_write: canWrite }) }),
  disconnect: () => request<void>("/calendar/me", { method: "DELETE" }),
};

/** What the provider's return trip left in the address, read once and then cleared. */
function returnNotice(): { ok: boolean; message: string } | null {
  const params = new URLSearchParams(window.location.search);
  const outcome = params.get("calendar");
  if (!outcome) return null;
  const message = params.get("message") ?? "";
  params.delete("calendar"); params.delete("message");
  const rest = params.toString();
  window.history.replaceState(null, "", window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash);
  return outcome === "connected"
    ? { ok: true, message: `Connected${message ? ` to ${message}` : ""}. Scheduling now leaves out times you are busy.` }
    : { ok: false, message: message || "The calendar was not connected." };
}

export function CalendarConnection() {
  const [settings, setSettings] = useState<CalendarSettings | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [notice, setNotice] = useState(returnNotice);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [writeEvents, setWriteEvents] = useState(false);

  useEffect(() => {
    let live = true;
    calendarApi.mine().then(rows => { if (live) setSettings(rows); }).catch(() => { if (live) setLoadError(true); });
    return () => { live = false; };
  }, []);

  async function connect(provider: Provider, canWrite = writeEvents) {
    setBusy(true); setNotice(null);
    try {
      const { url } = await calendarApi.connect(provider, canWrite);
      window.location.assign(url);
    } catch (caught) {
      setNotice({ ok: false, message: caught instanceof ApiError ? caught.message : "Could not start connecting." });
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true); setNotice(null);
    try {
      await calendarApi.disconnect();
      setSettings(await calendarApi.mine());
      setConfirming(false);
      setNotice({ ok: true, message: "Disconnected. openATS no longer reads or writes that calendar." });
    } catch (caught) {
      setNotice({ ok: false, message: caught instanceof ApiError ? caught.message : "Could not disconnect." });
    } finally {
      setBusy(false);
    }
  }

  const heading = <h2>Your calendar</h2>;
  if (loadError) return <section className="form-card apply calendar-connection">{heading}<p className="error" role="alert">Could not load your calendar connection.</p></section>;
  if (!settings) return <section className="form-card apply calendar-connection">{heading}<p className="muted">Loading…</p></section>;

  const connection = settings.connection;
  const available = settings.providers.filter(p => p.available);

  return (
    <section className="form-card apply calendar-connection" aria-label="Calendar connection">
      {heading}
      <p className="muted">Connect the calendar you keep meetings in, so candidates are never offered a time you are already busy. openATS reads only when you are busy, not what the meetings are.</p>
      {notice && <p role={notice.ok ? "status" : "alert"} className={notice.ok ? "calendar-notice" : "error"}>{notice.message}</p>}

      {connection ? (
        <div className="calendar-connected">
          <p><strong>{NAMES[connection.provider]}</strong> · {connection.account_email}</p>
          {connection.status === "active" && (
            <p className="muted">{connection.last_read_at ? `Last checked ${formatDateTime(connection.last_read_at)}.` : "Not checked yet."}</p>
          )}
          {connection.can_write ? (
            <>
              <p className="muted">openATS adds, updates, and removes your assigned interviews in this calendar.</p>
              {connection.pending_writes > 0 && <p role="status">{connection.pending_writes} calendar {connection.pending_writes === 1 ? "change is" : "changes are"} waiting to sync.</p>}
              {connection.failed_writes > 0 && <p className="error" role="alert">{connection.failed_writes} calendar {connection.failed_writes === 1 ? "change has" : "changes have"} failed. Editing the interview will retry it.</p>}
              {connection.last_write_at && <p className="muted">Last event sync {formatDateTime(connection.last_write_at)}.</p>}
            </>
          ) : (
            <p className="muted">Interview events are not written to this calendar.</p>
          )}
          {connection.status === "error" && <p className="error">The last calendar operation failed{connection.last_error_at ? ` on ${formatDateTime(connection.last_error_at)}` : ""}: {connection.last_error}. It will be tried again.</p>}
          {connection.status === "revoked" && (
            <p className="error" role="alert">This connection stopped working{connection.last_error_at ? ` on ${formatDateTime(connection.last_error_at)}` : ""} ({connection.last_error}). Reconnect to resume busy-time checks{connection.can_write ? " and interview event sync" : ""}.</p>
          )}
          <div className="schedule-actions">
            {connection.status === "revoked" && settings.providers.find(p => p.provider === connection.provider)?.available && (
              <button type="button" disabled={busy} onClick={() => void connect(connection.provider, connection.can_write)}>Reconnect {NAMES[connection.provider]}</button>
            )}
            {!connection.can_write && connection.status !== "revoked" && (
              <button type="button" disabled={busy} onClick={() => void connect(connection.provider, true)}>Enable interview event sync</button>
            )}
            {confirming
              ? <>
                  <button type="button" className="secondary" disabled={busy} onClick={() => void disconnect()}>Confirm disconnect</button>
                  <button type="button" className="link" onClick={() => setConfirming(false)}>Keep it connected</button>
                </>
              : <button type="button" className="secondary" disabled={busy} onClick={() => setConfirming(true)}>Disconnect</button>}
          </div>
          {confirming && connection.can_write && (
            <p className="muted">{connection.status === "revoked"
              ? "The provider has already withdrawn access, so openATS cannot remove its events automatically. Remove them from your calendar manually if needed."
              : "openATS will remove the interview events it created before disconnecting. If the provider cannot be reached, the connection is kept so you can retry safely."}</p>
          )}
        </div>
      ) : available.length > 0 ? (
        <>
          <label className="checkbox-row">
            <input type="checkbox" checked={writeEvents} onChange={event => setWriteEvents(event.target.checked)} />
            Also add, update, and remove my assigned interviews in this calendar
          </label>
          <p className="muted">Optional. Enabling this asks the provider for permission to manage calendar events. openATS creates private events and does not add attendees.</p>
          <div className="schedule-actions">
            {available.map(option => (
              <button key={option.provider} type="button" className="secondary" disabled={busy} onClick={() => void connect(option.provider)}>
                Connect {NAMES[option.provider]}
              </button>
            ))}
          </div>
        </>
      ) : (
        <p className="muted">Calendar connections are not set up for this workspace yet. {[...new Set(settings.providers.map(p => p.reason).filter(Boolean))].join(" ")}</p>
      )}
    </section>
  );
}

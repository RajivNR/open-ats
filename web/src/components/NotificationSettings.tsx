/**
 * Whether openATS emails you when something is waiting on you: a follow-up, a
 * requisition or offer to approve, feedback owed after an interview. Apart from
 * those, the morning list of who applied to your jobs (migration 0114). They
 * are only ever your own settings, and every such email says how to turn it off.
 */

import { useEffect, useState } from "react";
import { errorMessage, request } from "../api/client";

type Notifications = { email: boolean; applicant_digest: boolean };

export function NotificationSettings() {
  const [settings, setSettings] = useState<Notifications | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    request<Notifications>("/account/notifications")
      .then(value => { if (live) setSettings(value); })
      .catch(caught => { if (live) setMessage(errorMessage(caught, "Could not load your notification setting.")); });
    return () => { live = false; };
  }, []);

  async function change(next: Notifications, said: (saved: Notifications) => string) {
    setBusy(true); setMessage("");
    try {
      const saved = await request<Notifications>("/account/notifications", { method: "PUT", body: JSON.stringify(next) });
      setSettings(saved);
      setMessage(said(saved));
    } catch (caught) {
      setMessage(errorMessage(caught, "Could not save that."));
    } finally {
      setBusy(false);
    }
  }

  return <section className="apply form-card notification-settings" aria-labelledby="notifications-title">
    <h2 id="notifications-title">Email notifications</h2>
    <p className="muted">One email when something is waiting on you: a follow-up assigned to you, a requisition or offer to approve, or feedback you owe after an interview. Also how the people you referred are getting on.</p>
    {settings && <label className="check inline">
      <input type="checkbox" checked={settings.email} disabled={busy}
        onChange={event => void change({ ...settings, email: event.target.checked }, saved => saved.email
          ? "You will get these emails." : "You will not get these emails. Everything still shows on your Overview.")} />
      <span>Email me when something needs me</span>
    </label>}
    {settings && <label className="check inline">
      <input type="checkbox" checked={settings.email && settings.applicant_digest} disabled={busy || !settings.email}
        aria-describedby="digest-hint"
        onChange={event => void change({ ...settings, applicant_digest: event.target.checked }, saved => saved.applicant_digest
          ? "Each morning you will get a list of who applied to your jobs." : "No more morning lists. New applicants still show on each job.")} />
      <span>Each morning, email me who applied to my jobs</span>
    </label>}
    {settings && <p className="hint" id="digest-hint">{settings.email
      ? "One email per job you are on the hiring team for, on mornings after someone applied."
      : "Turn on the emails above to get this too."}</p>}
    {message && <p className="hint" role="status">{message}</p>}
  </section>;
}

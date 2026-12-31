/**
 * The signed-in person's own account.
 *
 * Changing a password ends every session, this one included, so a stolen
 * session cannot outlive the change. The screen says so before and after.
 */

import { useState, type FormEvent } from "react";
import { api, ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth";
import { Link, useSearchParams } from "react-router";
import { PageHeading } from "../components/ui";
import { AvailabilitySettings } from "../components/AvailabilitySettings";
import { InterviewLimitSettings } from "../components/InterviewerPools";
import { PasskeySettings } from "../components/PasskeySettings";
import { TwoFactorSettings } from "../components/TwoFactorSettings";
import { NotificationSettings } from "../components/NotificationSettings";
import { MyInterviewing } from "../components/InterviewerLoad";
import { MyTemplatesPanel, SnippetsPanel } from "../components/EmailKit";

const MIN_PASSWORD_LENGTH = 12;

type Tab = "security" | "availability" | "email";
const TABS: Tab[] = ["security", "availability", "email"];

export function AccountPage() {
  const { identity, refresh } = useAuth();
  // In the address, so other pages can link to a tab: /account?tab=availability.
  const [params, setParams] = useSearchParams();
  const tab: Tab = TABS.find((name) => name === params.get("tab")) ?? "security";
  const setTab = (next: Tab) => setParams(next === "security" ? {} : { tab: next }, { replace: true });
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [changed, setChanged] = useState(false);

  const mismatch = confirm !== "" && next !== confirm;
  const tooShort = next !== "" && next.length < MIN_PASSWORD_LENGTH;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (mismatch || tooShort) return;
    setBusy(true);
    setError("");
    try {
      await api.changePassword(current, next);
      setChanged(true);
      setCurrent(""); setNext(""); setConfirm("");
    } catch (caught) {
      setError(caught instanceof ApiError && caught.status === 401
        ? "Your current password is not correct."
        : errorMessage(caught, "Could not change the password."));
    } finally {
      setBusy(false);
    }
  }

  if (changed) {
    return <div className="page narrow">
      <PageHeading title="Password changed" description="You have been signed out everywhere, including here." />
      <p role="status">Sign in again with your new password.</p>
      <button type="button" onClick={() => { void refresh().catch(() => {}); }}>Sign in again</button>
    </div>;
  }

  return <div className="page narrow">
    <PageHeading eyebrow="YOUR ACCOUNT" title={identity?.full_name || identity?.email || "Account"} description={identity?.email} />
    <nav className="profile-tabs filter-tabs" aria-label="Account sections">
      <button aria-pressed={tab === "security"} className={tab === "security" ? "active" : ""} onClick={() => setTab("security")}>Sign-in and security</button>
      <button aria-pressed={tab === "availability"} className={tab === "availability" ? "active" : ""} onClick={() => setTab("availability")}>Interview availability</button>
      <button aria-pressed={tab === "email"} className={tab === "email" ? "active" : ""} onClick={() => setTab("email")}>Email templates</button>
    </nav>
    {tab === "email" ? <>
    <MyTemplatesPanel />
    <SnippetsPanel />
    </> : tab === "security" ? <>
    <form className="apply form-card" onSubmit={submit}>
      <h2>Change password</h2>
      <p className="muted">Changing it signs you out of every device, including this one.</p>
      <label htmlFor="current-password">Current password</label>
      <input id="current-password" type="password" autoComplete="current-password" required value={current}
        onChange={e => setCurrent(e.target.value)} />
      <label htmlFor="new-password">New password (at least {MIN_PASSWORD_LENGTH} characters)</label>
      <input id="new-password" type="password" autoComplete="new-password" required minLength={MIN_PASSWORD_LENGTH} value={next}
        onChange={e => setNext(e.target.value)} aria-invalid={tooShort} />
      <label htmlFor="confirm-password">Confirm new password</label>
      <input id="confirm-password" type="password" autoComplete="new-password" required value={confirm}
        onChange={e => setConfirm(e.target.value)} aria-invalid={mismatch} />
      {tooShort && <p className="error">Use at least {MIN_PASSWORD_LENGTH} characters.</p>}
      {mismatch && <p className="error">The new passwords do not match.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <button type="submit" disabled={busy || !current || !next || mismatch || tooShort}>
        {busy ? "Changing…" : "Change password"}
      </button>
    </form>
    <TwoFactorSettings />
    <PasskeySettings />
    <NotificationSettings />
    </> : <>
    <MyInterviewing />
    <AvailabilitySettings />
    <InterviewLimitSettings />
    <p className="muted account-calendar-link">Connect your Google or Microsoft calendar in <Link to="/integrations/calendar">Integrations → Calendar</Link>, so candidates are never offered a time you are already busy.</p>
    </>}
  </div>;
}

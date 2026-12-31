import { Icon } from "./ui";
/**
 * Integrations → Email, for owners and administrators (0081): the account the
 * organization's email goes through, the site address every emailed link
 * opens at, and whether background work, which sends what is queued, runs.
 *
 * The password is write-only: the screen shows that one is saved, never what
 * it is, and asks for it again when the server or username changes. Without
 * an account here, the server's own sends, if it has one.
 */

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { integrations, type EmailAccount, type EmailAccountInput, type EmailSetup, type IntegrationStatus } from "../api/integrations";
import { StatePill } from "./CalendarProviders";
import { formatDateTime } from "../dates";

type Security = NonNullable<EmailAccountInput["smtp_security"]>;

type Provider = {
  id: string; name: string; host: string; port: number; security: Security; username?: string;
  hint: string; link?: { href: string; label: string };
};

/** Where the common providers take mail, and what each one asks for. */
export const PROVIDERS: Provider[] = [
  { id: "gmail", name: "Gmail or Google Workspace", host: "smtp.gmail.com", port: 587, security: "starttls",
    hint: "Sign in with the full email address and an app password: Google turns down your usual password here. App passwords need 2-Step Verification on the account.",
    link: { href: "https://myaccount.google.com/apppasswords", label: "Create an app password" } },
  { id: "microsoft", name: "Microsoft 365 or Outlook", host: "smtp.office365.com", port: 587, security: "starttls",
    hint: "Sign in with the full email address. An administrator may need to turn on Authenticated SMTP for the mailbox: Microsoft 365 admin center → Users → Active users → Mail → Manage email apps.",
    link: { href: "https://admin.microsoft.com", label: "Open the Microsoft 365 admin center" } },
  { id: "sendgrid", name: "SendGrid", host: "smtp.sendgrid.net", port: 587, security: "starttls", username: "apikey",
    hint: "The username is the word apikey and the password is an API key with Mail Send permission. Send from a verified sender address." },
  { id: "mailgun", name: "Mailgun", host: "smtp.mailgun.org", port: 587, security: "starttls",
    hint: "Use the SMTP login and password of your sending domain, under Sending → Domain settings → SMTP credentials." },
  { id: "postmark", name: "Postmark", host: "smtp.postmarkapp.com", port: 587, security: "starttls",
    hint: "The username and the password are both your server's API token." },
  { id: "ses", name: "Amazon SES", host: "email-smtp.us-east-1.amazonaws.com", port: 587, security: "starttls",
    hint: "Use SMTP credentials made in the SES console, not your AWS keys, and change us-east-1 to your region." },
  { id: "other", name: "Another provider", host: "", port: 587, security: "starttls",
    hint: "Your provider's SMTP settings: the server's name, its port, and whether it uses STARTTLS (usually port 587) or TLS (usually port 465)." },
];

const SECURITY: Record<Security, string> = { starttls: "STARTTLS", tls: "TLS", plain: "None (not encrypted)" };

function ago(iso: string, now = Date.now()): string {
  const minutes = Math.round((now - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  return `on ${formatDateTime(iso)}`;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
const sender = (account: Pick<EmailAccount, "from_address" | "from_name">) =>
  account.from_name ? `${account.from_name} <${account.from_address}>` : account.from_address;

export function EmailSettings({ status, onChange }: { status: IntegrationStatus; onChange?: () => void }) {
  const [setup, setSetup] = useState<EmailSetup | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    integrations.emailSetup().then(value => { if (live) setSetup(value); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load the email setup.")); });
    return () => { live = false; };
  }, []);

  async function act(run: () => Promise<EmailSetup>, done: string) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      setSetup(await run());
      setEditing(false); setRemoving(false); setNotice(done);
      onChange?.();
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the email setup."));
    } finally {
      setBusy(false);
    }
  }

  async function sendTest() {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const outcome = await integrations.sendTestEmail();
      setSetup(outcome.setup);
      if (outcome.ok) setNotice(`Test email sent to ${outcome.sent_to}. If it is not in that inbox in a minute or two, look in its spam folder.`);
      else setError(`The test email did not go. ${outcome.problem ?? ""}`.trim());
    } catch (caught) {
      setError(errorMessage(caught, "Could not send a test email."));
    } finally {
      setBusy(false);
    }
  }

  const email = status.email;
  const account = setup?.account ?? null;
  const ready = setup ? setup.ready : email.ready;
  const stopped = ready && setup !== null && !setup.background.running;

  return <div className="settings-stack email-settings">
    <section className="card notes-card" aria-label="Outgoing email">
      <div className="integration-head"><h2>Outgoing email</h2>
        <StatePill tone={stopped ? "failed" : ready ? "active" : "cancelled"} label={stopped ? "Needs attention" : ready ? "Sending" : "Not sending"}/></div>
      <p className="section-intro">Messages to candidates, interview invitations, offer links, portal sign-in links, reference requests, surveys and outreach.</p>
      {(setup?.problem ?? email.problem) && <p className="error">{setup?.problem ?? email.problem}</p>}
      {stopped && <p className="error">Background work, which sends what is queued, is not running. See below.</p>}
      <dl className="provider-facts">
        <Fact label="Sends through">{email.smtp_host ?? "Nothing yet"}</Fact>
        <Fact label="From">{email.from_address ?? "Nothing yet"}</Fact>
        <Fact label="Waiting">{count(email.waiting, "email")}</Fact>
        <Fact label="Failed this week">{count(email.failed_last_week, "message")}</Fact>
      </dl>
    </section>

    {notice && <p role="status" className="calendar-notice">{notice}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {!setup && !error && <p className="muted">Loading…</p>}

    {setup && <section className="card notes-card email-account" aria-label="Email account">
      <div className="integration-head"><h2>Email account</h2>
        {account && <StatePill tone={account.enabled ? (account.last_test_ok === false ? "failed" : "active") : "cancelled"}
          label={account.enabled ? (account.last_test_ok === false ? "Needs attention" : "On") : "Off"}/>}</div>
      <p className="section-intro">The mailbox or email service your organization’s email is sent through. Messages say they are from the address below, and replies go to the person who wrote.</p>
      {!account && setup.server_account && <p className="muted">Until you set up your own, email goes through this server’s account: {setup.server_account.smtp_host}, from {setup.server_account.from_address}.</p>}

      {account && !editing ? <>
        <dl className="provider-facts">
          <Fact label="Mail server">{account.smtp_host}, port {account.smtp_port}, {SECURITY[account.smtp_security]}</Fact>
          <Fact label="Username">{account.smtp_username ?? "None"}</Fact>
          <Fact label="Password">{account.password_saved ? "Saved" : "None"}</Fact>
          <Fact label="From">{sender(account)}</Fact>
          <Fact label="Last test">{account.last_test_at ? `${account.last_test_ok ? "Worked" : "Failed"} ${ago(account.last_test_at)}` : "Not tested yet"}</Fact>
        </dl>
        {account.last_test_ok === false && account.last_test_error && <p className="error">{account.last_test_error}</p>}
        {!account.enabled && <p className="muted">Off: {setup.server_account ? "email goes through the server’s account instead." : "emails wait in the outbox."} Send a test email first, then turn it on.</p>}
        {removing
          ? <div className="provider-actions" role="group" aria-label="Remove the email account">
              <p>Remove this account and its saved password?{setup.server_account ? " Email goes through the server’s account again." : " Emails wait in the outbox until another is set up."}</p>
              <button type="button" className="danger-button" disabled={busy} onClick={() => void act(integrations.removeEmailAccount, "Removed the email account.")}>Confirm remove</button>
              <button type="button" className="secondary" onClick={() => setRemoving(false)}>Keep it</button>
            </div>
          : <div className="provider-actions">
              <button type="button" disabled={busy} onClick={() => void sendTest()}>{busy ? "Working…" : "Send a test email"}</button>
              <span className="muted">to {setup.test_recipient}</span>
              <button type="button" className="secondary" disabled={busy} onClick={() => { setEditing(true); setNotice(""); }}>Edit</button>
              <button type="button" className="secondary" disabled={busy} onClick={() => void act(
                () => integrations.saveEmailAccount({ ...accountInput(account), enabled: !account.enabled }),
                account.enabled ? "Turned off." : "Turned on. Email now goes through this account.")}>
                {account.enabled ? "Turn off" : "Turn on"}</button>
              <button type="button" className="link" onClick={() => setRemoving(true)}>Remove</button>
            </div>}
      </> : <AccountForm account={account} busy={busy} onCancel={account ? () => setEditing(false) : undefined}
          onSave={body => void act(() => integrations.saveEmailAccount(body), "Saved. Send a test email to check it works.")} />}
    </section>}

    {setup && <SiteAddressCard setup={setup} busy={busy}
      onSave={address => void act(() => integrations.saveSiteAddress(address), "Saved the site address. Links in emails now open there.")} />}

    {setup && <BackgroundCard background={setup.background} />}

    <section className="card notes-card" aria-label="Incoming replies">
      <div className="integration-head"><h2>Incoming replies</h2>
        <StatePill tone={email.incoming === "imap" ? "active" : "cancelled"} label={email.incoming === "imap" ? "On" : "Off"}/></div>
      <p className="section-intro">{email.incoming === "imap"
        ? `Candidate replies to ${email.reply_address ?? "the reply mailbox"} are added to their conversation.`
        : "Candidate replies go to the sender’s own mailbox, not into openATS. Whoever runs your openATS server can collect them into openATS with a reply mailbox (INBOUND_EMAIL_BACKEND and IMAP_*)."}</p>
    </section>
    <p className="muted">The words themselves are in <Link to="/settings/templates">Email templates</Link>.</p>
  </div>;
}

/** What is saved, as the form sends it back: the password left out, so it is kept. */
function accountInput(account: EmailAccount): EmailAccountInput {
  return {
    enabled: account.enabled, smtp_host: account.smtp_host, smtp_port: account.smtp_port,
    smtp_security: account.smtp_security, smtp_username: account.smtp_username,
    from_address: account.from_address, from_name: account.from_name,
  };
}

function AccountForm({ account, busy, onSave, onCancel }: {
  account: EmailAccount | null; busy: boolean;
  onSave: (body: EmailAccountInput) => void; onCancel?: () => void;
}) {
  const [providerId, setProviderId] = useState(account ? PROVIDERS.find(p => p.host && p.host === account.smtp_host)?.id ?? "other" : "");
  const [host, setHost] = useState(account?.smtp_host ?? "");
  const [port, setPort] = useState(String(account?.smtp_port ?? 587));
  const [security, setSecurity] = useState<Security>(account?.smtp_security ?? "starttls");
  const [username, setUsername] = useState(account?.smtp_username ?? "");
  const [password, setPassword] = useState("");
  const [fromAddress, setFromAddress] = useState(account?.from_address ?? "");
  const [fromName, setFromName] = useState(account?.from_name ?? "");
  const [enabled, setEnabled] = useState(account?.enabled ?? true);
  const provider = PROVIDERS.find(p => p.id === providerId);

  const user = username.trim();
  // A saved password goes only to the server and username it was entered for.
  const asksAgain = !!account?.password_saved && (host.trim().toLowerCase() !== account.smtp_host || (user || null) !== account.smtp_username);
  const passwordRequired = !!user && (!account?.password_saved || asksAgain);

  function choose(id: string) {
    setProviderId(id);
    const chosen = PROVIDERS.find(p => p.id === id);
    if (!chosen) return;
    setHost(chosen.host);
    setPort(String(chosen.port));
    setSecurity(chosen.security);
    if (chosen.username) setUsername(chosen.username);
    else if (username === "apikey") setUsername("");
  }

  function secure(value: Security) {
    setSecurity(value);
    // The usual port for each, unless someone chose another on purpose.
    if (value === "tls" && port === "587") setPort("465");
    if (value === "starttls" && port === "465") setPort("587");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    onSave({
      enabled, smtp_host: host.trim(), smtp_port: Number(port), smtp_security: security,
      smtp_username: user || null,
      // Typed, it replaces the saved one; blank, it is kept; without a username, it goes.
      smtp_password: !user ? (account?.password_saved ? "" : null) : password || null,
      from_address: fromAddress.trim(), from_name: fromName.trim() || null,
    });
  }

  return <form className="provider-form email-account-form" onSubmit={submit} aria-label="Email account setup"><fieldset disabled={busy}>
    <label>Email provider
      <select value={providerId} onChange={e => choose(e.target.value)}>
        <option value="" disabled>Choose your provider…</option>
        {PROVIDERS.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>
    {provider && <div className="provider-guide email-provider-hint"><p>{provider.hint}</p>
      {provider.link && <a href={provider.link.href} target="_blank" rel="noreferrer">{provider.link.label} <Icon name="external" size={16}/><span className="sr-only"> (opens in a new tab)</span></a>}</div>}
    {(providerId || account) && <>
      <div className="email-server-fields">
        <label>Mail server *
          <input required value={host} onChange={e => setHost(e.target.value)} placeholder="smtp.example.com" autoComplete="off" spellCheck={false} /></label>
        <label>Port *
          <input required type="number" min={1} max={65535} value={port} onChange={e => setPort(e.target.value)} /></label>
        <label>Security
          <select value={security} onChange={e => secure(e.target.value as Security)}>
            {(Object.keys(SECURITY) as Security[]).map(value => <option key={value} value={value}>{SECURITY[value]}</option>)}
          </select></label>
      </div>
      <div className="form-grid">
        <label>Username
          <input value={username} onChange={e => setUsername(e.target.value)} placeholder="you@example.com" autoComplete="off" spellCheck={false} /></label>
        <label>{passwordRequired ? "Password *" : "Password"}
          <input type="password" required={passwordRequired} value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password"
            placeholder={account?.password_saved && !asksAgain && user ? "Saved. Leave blank to keep it." : ""} /></label>
      </div>
      {asksAgain && user && <p className="muted">A different server or username needs the password entered again.</p>}
      {security === "plain" && user && <p className="error">A password is only sent over a secure connection. Choose STARTTLS or TLS.</p>}
      <div className="form-grid">
        <label>From address *
          <input required type="email" value={fromAddress} onChange={e => setFromAddress(e.target.value)} placeholder="jobs@example.com" autoComplete="off" /></label>
        <label>From name
          <input value={fromName} onChange={e => setFromName(e.target.value)} placeholder="Acme Recruiting" maxLength={120} /></label>
      </div>
      <label className="check"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
        Send email through this account</label>
      <div className="entry-actions"><button type="submit">{busy ? "Saving…" : "Save account"}</button>
        {onCancel && <button type="button" className="secondary" onClick={onCancel}>Cancel</button>}</div>
    </>}
  </fieldset></form>;
}

function SiteAddressCard({ setup, busy, onSave }: { setup: EmailSetup; busy: boolean; onSave: (address: string) => void }) {
  const site = setup.site_address;
  const [address, setAddress] = useState(site.address ?? window.location.origin);
  useEffect(() => { if (site.address) setAddress(site.address); }, [site.address]);
  const insecure = /^http:\/\//i.test(address) && !/^http:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/i.test(address);

  return <section className="card notes-card" aria-label="Site address">
    <div className="integration-head"><h2>Site address</h2>
      <StatePill tone={site.address ? "active" : "failed"} label={site.address ? "Set" : "Not set"}/></div>
    <p className="section-intro">Every link in an email, such as a portal sign-in, an offer to sign or a time to book, opens at this address. Until it is set, emails wait in the outbox.</p>
    {site.locked
      ? <><dl className="provider-facts"><Fact label="Address">{site.address ?? "Not set"}</Fact></dl><p className="muted">{site.locked}</p></>
      : <form onSubmit={event => { event.preventDefault(); onSave(address.trim()); }} aria-label="Site address setup">
          <label>Address people reach openATS at
            <span className="copy-field"><input type="url" required value={address} onChange={e => setAddress(e.target.value)} placeholder="https://ats.example.com" spellCheck={false} />
              <button type="submit" disabled={busy || address.trim() === site.address}>{site.address ? "Save address" : "Use this address"}</button></span></label>
          {!site.address && <p className="muted">Filled in with the address this page is open at. Change it if people reach openATS at another one.</p>}
          {insecure && <p className="muted">Use https:// for a site on the internet, so links open securely.</p>}
        </form>}
  </section>;
}

function BackgroundCard({ background }: { background: EmailSetup["background"] }) {
  const { running, last_ran_at: lastRan, in_app: inApp } = background;
  return <section className="card notes-card" aria-label="Background work">
    <div className="integration-head"><h2>Background work</h2>
      <StatePill tone={running ? "active" : "failed"} label={running ? "Running" : "Not running"}/></div>
    <p className="section-intro">Sends what is queued, and queues reminders, surveys and outreach emails as they fall due.</p>
    <p className="muted">{lastRan ? `Last ran ${ago(lastRan)}. ` : "It has not run yet. "}
      {!running && (inApp
        ? "It runs inside openATS, so restarting openATS starts it again; if that does not help, the server’s log says why."
        : <>This server leaves it to a separate process: start it with <code>python -m ats.worker</code>.</>)}</p>
  </section>;
}

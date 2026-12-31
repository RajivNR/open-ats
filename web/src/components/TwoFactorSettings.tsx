/**
 * Two-factor sign-in for the signed-in person, and the administrator's reset.
 *
 * Setup is three steps: the password again, scanning a code into an
 * authenticator app and typing back what it shows, then saving recovery codes,
 * which are shown once. Turning it off or replacing the codes asks for the
 * password and a current code, so an unattended session cannot remove it.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { formatDate } from "../dates";

export type TwoFactorStatus = components["schemas"]["TwoFactorStatus"];
type SetupStarted = components["schemas"]["SetupStarted"];
type RecoveryCodes = components["schemas"]["RecoveryCodes"];
type Adoption = components["schemas"]["Adoption"];

export const twoFactorApi = {
  status: () => request<TwoFactorStatus>("/auth/two-factor"),
  start: (password: string) =>
    request<SetupStarted>("/auth/two-factor/setup", { method: "POST", body: JSON.stringify({ password }) }),
  confirm: (code: string) =>
    request<RecoveryCodes>("/auth/two-factor/confirm", { method: "POST", body: JSON.stringify({ code }) }),
  replaceCodes: (password: string, code: string) =>
    request<RecoveryCodes>("/auth/two-factor/recovery-codes", { method: "POST", body: JSON.stringify({ password, code }) }),
  disable: (password: string, code: string) =>
    request<void>("/auth/two-factor/disable", { method: "POST", body: JSON.stringify({ password, code }) }),
  organization: () => request<Adoption>("/auth/two-factor/organization"),
  requireTwoFactor: (required: boolean) =>
    request<Adoption>("/auth/two-factor/organization", { method: "PUT", body: JSON.stringify({ required }) }),
  resetMember: (userId: string) =>
    request<{ status: string }>(`/team/members/${userId}/two-factor/reset`, { method: "POST" }),
};

type Stage =
  | { kind: "idle" }
  | { kind: "password" }
  | { kind: "scan"; setup: SetupStarted }
  | { kind: "codes"; codes: string[] }
  | { kind: "verify"; action: "replace" | "disable" };

/** The key in groups of four, as most apps ask for it when typed by hand. */
function grouped(secret: string): string {
  return secret.match(/.{1,4}/g)?.join(" ") ?? secret;
}

export function TwoFactorSettings() {
  const [status, setStatus] = useState<TwoFactorStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [stage, setStage] = useState<Stage>({ kind: "idle" });
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    try {
      setStatus(await twoFactorApi.status());
      setLoadError("");
    } catch (caught) {
      setLoadError(errorMessage(caught, "Could not load two-factor sign-in."));
    }
  }

  useEffect(() => {
    let live = true;
    twoFactorApi.status()
      .then(result => { if (live) setStatus(result); })
      .catch(caught => { if (live) setLoadError(errorMessage(caught, "Could not load two-factor sign-in.")); });
    return () => { live = false; };
  }, []);

  function go(next: Stage) {
    setStage(next); setPassword(""); setCode(""); setError(""); setSaved(false);
  }

  async function act(event: FormEvent, work: () => Promise<void>) {
    event.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      await work();
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
    } finally {
      setBusy(false);
    }
  }

  const heading = <h2>Two-factor sign-in</h2>;
  if (loadError) return <section className="form-card apply two-factor">{heading}<p className="error" role="alert">{loadError}</p></section>;
  if (!status) return <section className="form-card apply two-factor">{heading}<p className="muted">Loading…</p></section>;

  if (!status.has_password && !status.enabled) {
    return (
      <section className="form-card apply two-factor" aria-label="Two-factor sign-in">
        {heading}
        <p className="muted">You sign in through your organization's single sign-on, so your identity provider is where two-factor sign-in is set up.</p>
      </section>
    );
  }

  if (!status.available && !status.enabled) {
    return (
      <section className="form-card apply two-factor" aria-label="Two-factor sign-in">
        {heading}
        <p className="muted">Two-factor sign-in is not set up on this server yet. An administrator needs to configure it before you can turn it on.</p>
        {status.unavailable_reason && <p className="muted form-hint">{status.unavailable_reason}</p>}
      </section>
    );
  }

  return (
    <section className="form-card apply two-factor" aria-label="Two-factor sign-in">
      {heading}
      {notice && <p role="status" className="calendar-notice">{notice}</p>}

      {stage.kind === "codes" ? (
        <RecoveryCodeList codes={stage.codes} saved={saved} onSaved={setSaved} onDone={() => { go({ kind: "idle" }); void load(); }} />
      ) : stage.kind === "scan" ? (
        <form onSubmit={event => void act(event, async () => {
          const result = await twoFactorApi.confirm(code);
          go({ kind: "codes", codes: result.recovery_codes });
        })}>
          <p>Scan this code with an authenticator app, such as 1Password, Google Authenticator or Microsoft Authenticator.</p>
          <img className="two-factor-qr" src={stage.setup.qr_code} alt="QR code to add openATS to your authenticator app" width={220} height={220} />
          <p className="muted">Can't scan it? Enter this key instead: <code className="two-factor-key">{grouped(stage.setup.secret)}</code></p>
          <label htmlFor="two-factor-setup-code">Code from the app</label>
          <input id="two-factor-setup-code" autoFocus required inputMode="numeric" autoComplete="one-time-code"
            pattern="[0-9 ]{6,7}" maxLength={7} value={code} onChange={event => setCode(event.target.value)} placeholder="123456" />
          {error && <p className="error" role="alert">{error}</p>}
          <div className="schedule-actions">
            <button type="submit" disabled={busy || !code}>{busy ? "Checking…" : "Turn on"}</button>
            <button type="button" className="link" onClick={() => go({ kind: "idle" })}>Cancel</button>
          </div>
        </form>
      ) : status.enabled ? (
        <>
          <p><strong>On</strong>{status.enabled_at ? ` since ${formatDate(status.enabled_at)}` : ""}. Signing in with your password also asks for a code from your app.</p>
          <p className={status.recovery_codes_remaining <= 3 ? "error" : "muted"}>
            {status.recovery_codes_remaining} of 10 recovery codes left.
            {status.recovery_codes_remaining <= 3 ? " Replace them before you run out." : ""}
          </p>
          {stage.kind === "verify" ? (
            <form onSubmit={event => void act(event, async () => {
              if (stage.action === "replace") {
                const result = await twoFactorApi.replaceCodes(password, code);
                go({ kind: "codes", codes: result.recovery_codes });
              } else {
                await twoFactorApi.disable(password, code);
                go({ kind: "idle" });
                setNotice("Two-factor sign-in is off. Your password alone now signs you in.");
                await load();
              }
            })}>
              <p className="muted">{stage.action === "replace"
                ? "Your current recovery codes will stop working."
                : "Your account will be protected by your password alone."}</p>
              <label htmlFor="two-factor-password">Password</label>
              <input id="two-factor-password" type="password" autoComplete="current-password" autoFocus required value={password} onChange={event => setPassword(event.target.value)} />
              <label htmlFor="two-factor-code">Code from your app, or a recovery code</label>
              <input id="two-factor-code" autoComplete="one-time-code" required maxLength={32} value={code} onChange={event => setCode(event.target.value)} />
              {error && <p className="error" role="alert">{error}</p>}
              <div className="schedule-actions">
                <button type="submit" className={stage.action === "disable" ? "secondary" : undefined} disabled={busy || !password || !code}>
                  {busy ? "Checking…" : stage.action === "replace" ? "Replace recovery codes" : "Turn off two-factor sign-in"}
                </button>
                <button type="button" className="link" onClick={() => go({ kind: "idle" })}>Cancel</button>
              </div>
            </form>
          ) : (
            <div className="schedule-actions">
              <button type="button" className="secondary" onClick={() => go({ kind: "verify", action: "replace" })}>Replace recovery codes</button>
              <button type="button" className="secondary" onClick={() => go({ kind: "verify", action: "disable" })}>Turn off</button>
            </div>
          )}
        </>
      ) : stage.kind === "password" ? (
        <form onSubmit={event => void act(event, async () => {
          const setup = await twoFactorApi.start(password);
          go({ kind: "scan", setup });
        })}>
          <label htmlFor="two-factor-start-password">Confirm your password</label>
          <input id="two-factor-start-password" type="password" autoComplete="current-password" autoFocus required value={password} onChange={event => setPassword(event.target.value)} />
          {error && <p className="error" role="alert">{error}</p>}
          <div className="schedule-actions">
            <button type="submit" disabled={busy || !password}>{busy ? "Checking…" : "Continue"}</button>
            <button type="button" className="link" onClick={() => go({ kind: "idle" })}>Cancel</button>
          </div>
        </form>
      ) : (
        <>
          <p className="muted">Protect your account with a code from an authenticator app, asked for after your password. Someone who learns your password still cannot sign in.</p>
          <p className="muted">Turning it on signs you out of your other devices.</p>
          <button type="button" onClick={() => go({ kind: "password" })}>Set up two-factor sign-in</button>
        </>
      )}
    </section>
  );
}

function RecoveryCodeList({ codes, saved, onSaved, onDone }: {
  codes: string[]; saved: boolean; onSaved: (value: boolean) => void; onDone: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const text = codes.join("\n");

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([`openATS recovery codes\nEach code works once.\n\n${text}\n`], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "ats-recovery-codes.txt";
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="two-factor-codes">
      <p role="status"><strong>Save these recovery codes now.</strong> They are shown only once. If you lose your phone, each one signs you in once.</p>
      <ol className="two-factor-code-list" aria-label="Recovery codes">
        {codes.map(item => <li key={item}><code>{item}</code></li>)}
      </ol>
      <div className="schedule-actions">
        <button type="button" className="secondary" onClick={() => void copy()}>{copied ? "Copied" : "Copy codes"}</button>
        <button type="button" className="secondary" onClick={download}>Download</button>
      </div>
      <label className="checkbox-row">
        <input type="checkbox" checked={saved} onChange={event => onSaved(event.target.checked)} />
        I have saved these codes somewhere safe
      </label>
      <button type="button" disabled={!saved} onClick={onDone}>Done</button>
    </div>
  );
}

/** For administrators: remove a member's second factor after they lose their device. */
export function ResetMemberTwoFactor({ userId, name, onReset }: { userId: string; name: string; onReset: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function reset() {
    setBusy(true); setError("");
    try {
      await twoFactorApi.resetMember(userId);
      setConfirming(false);
      onReset();
    } catch (caught) {
      setError(errorMessage(caught, "Could not reset two-factor sign-in."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="two-factor-reset">
      {confirming ? (
        <>
          <p className="muted">{name} will be signed out everywhere, and can sign in with their password alone until they set it up again. Do this only once you are sure it is them asking.</p>
          <div className="schedule-actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => void reset()}>{busy ? "Resetting…" : "Confirm reset"}</button>
            <button type="button" className="link" onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </>
      ) : (
        <button type="button" className="secondary" onClick={() => setConfirming(true)}>Reset two-factor sign-in</button>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/**
 * For owners and administrators: require two-factor sign-in across the
 * organization, and see who is covered.
 *
 * Someone without their own second factor cannot turn this on, so nobody makes
 * a rule they have not met themselves. Single sign-on is unaffected: an
 * identity provider is where an organization using one enforces MFA.
 */
export function OrganizationTwoFactor() {
  const [adoption, setAdoption] = useState<Adoption | null>(null);
  const [hidden, setHidden] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    twoFactorApi.organization()
      .then(result => { if (live) setAdoption(result); })
      .catch(() => { if (live) setHidden(true); });
    return () => { live = false; };
  }, []);

  async function set(required: boolean) {
    setBusy(true); setError(""); setNotice("");
    try {
      setAdoption(await twoFactorApi.requireTwoFactor(required));
      setConfirming(false);
      setNotice(required
        ? "Two-factor sign-in is now required. Anyone without it sets it up the next time they sign in."
        : "Two-factor sign-in is no longer required. Nobody has lost theirs.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not change that."));
    } finally {
      setBusy(false);
    }
  }

  if (hidden || !adoption) return null;
  return (
    <section className="form-card apply two-factor" aria-label="Two-factor sign-in for everyone">
      <h2>Require two-factor sign-in</h2>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      <p className="muted">
        {adoption.with_two_factor} of {adoption.password_members} {adoption.password_members === 1 ? "person who signs in" : "people who sign in"} with a password {adoption.with_two_factor === 1 ? "has" : "have"} two-factor sign-in on.
        {adoption.members > adoption.password_members && ` ${adoption.members - adoption.password_members} sign in through single sign-on, where your identity provider decides.`}
      </p>
      {adoption.required ? (
        <>
          <p><strong>Required.</strong> Anyone signing in with a password must set up an authenticator app before their session starts, and cannot turn it off while this is on.</p>
          <button type="button" className="secondary" disabled={busy} onClick={() => void set(false)}>Stop requiring it</button>
        </>
      ) : confirming ? (
        <>
          <p className="muted">
            {adoption.without_two_factor > 0
              ? `${adoption.without_two_factor} ${adoption.without_two_factor === 1 ? "person" : "people"} will be asked to set it up the next time they sign in. Nobody is locked out.`
              : "Everyone with a password already has it on."}
          </p>
          <div className="schedule-actions">
            <button type="button" disabled={busy} onClick={() => void set(true)}>{busy ? "Saving…" : "Require it"}</button>
            <button type="button" className="link" onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <p className="muted">Password accounts set up an authenticator app before they are signed in. Single sign-on is unaffected.</p>
          <button type="button" onClick={() => { setConfirming(true); setError(""); setNotice(""); }}>Require two-factor sign-in</button>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

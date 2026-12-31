/**
 * Sign in.
 *
 * Two steps rather than one form. The address is asked for first, because it is
 * what decides whether this person has a password at all or belongs to a
 * company that authenticates its own people. Showing a password field to
 * someone whose employer uses single sign-on is a support ticket.
 */

import { useEffect, useState, type FormEvent } from "react";
import { DemoSignIn } from "../demo";
import { api, ApiError, errorMessage } from "../api/client";
import type { components } from "../api/schema";
import { useAuth } from "../auth";
import { Avatar, BrandLockup, Icon } from "../components/ui";
import { SourceCodeLink } from "../components/SourceCodeLink";
import { passkeyApi, passkeyProblem, passkeysSupported } from "../passkeys";

type SetupStarted = components["schemas"]["SetupStarted"];
type SignInOption = components["schemas"]["SignInOption"];
type Brand = NonNullable<SignInOption["brand"]>;

const BRAND_NAMES: Record<Brand, string> = { google: "Google", microsoft: "Microsoft" };

/**
 * The provider's own mark, in its own colours, as each asks for on a sign-in
 * button. Decoration only: the button's words say who it is.
 */
function ProviderMark({ brand }: { brand: Brand }) {
  if (brand === "microsoft") {
    return (
      <svg className="sign-in-mark" viewBox="0 0 21 21" width="18" height="18" aria-hidden="true" focusable="false">
        <rect x="1" y="1" width="9" height="9" fill="#f25022" />
        <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
        <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
        <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
      </svg>
    );
  }
  return (
    <svg className="sign-in-mark" viewBox="0 0 48 48" width="18" height="18" aria-hidden="true" focusable="false">
      <path fill="#ea4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285f4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#fbbc05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34a853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

/** A link, not a fetch: the provider redirects the browser. */
function ProviderButton({ href, brand, name }: { href: string; brand?: Brand | null; name?: string }) {
  return (
    <a className="button secondary provider-button" href={href}>
      {brand && <ProviderMark brand={brand} />}
      Continue with {brand ? BRAND_NAMES[brand] : name}
    </a>
  );
}

type Step = "email" | "password" | "code" | "enrol" | "codes" | "sso";

/**
 * Whether a failed sign-in never reached openATS at all.
 *
 * The login route answers wrong credentials with 401 and never with 404; the
 * development proxy answers an empty 500 when nothing is behind it. Without
 * this, a web server pointed at the wrong port shows "Not Found", which reads
 * as a rejected password and sends people retyping one that was right.
 */
function notTheApi(caught: unknown): boolean {
  if (!(caught instanceof ApiError)) return true; // no response, or not JSON
  return caught.status === 404 || caught.status === 405 || caught.status >= 500;
}

export function Login() {
  const { signIn, completeTwoFactor, enrolTwoFactor, refresh } = useAuth();
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organization, setOrganization] = useState<string | null>(null);
  const [ssoStartUrl, setSsoStartUrl] = useState<string | null>(null);
  const [ssoBrand, setSsoBrand] = useState<Brand | null>(null);
  // Offered before an address is typed, and only by an install with one organization.
  const [providers, setProviders] = useState<SignInOption[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [code, setCode] = useState("");
  const [useRecoveryCode, setUseRecoveryCode] = useState(false);
  // Only when the organization requires a second factor and this account has none.
  const [setup, setSetup] = useState<SetupStarted | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [savedCodes, setSavedCodes] = useState(false);

  /**
   * Move to a step, and leave nothing behind from the last one.
   *
   * There are eleven of these moves and they used to clear a different
   * subset each time: one forgot the password, another a stale error, another
   * the half-finished two-factor setup. What a move clears belongs to the
   * move, not to each caller. An error raised about where we have arrived is
   * set after this returns, so it survives.
   */
  function goTo(next: Step) {
    setError(null);
    if (next === "email" || next === "password") {
      // A password typed for one address is never carried to another, and a
      // setup only half-done is abandoned rather than resumed.
      setPassword("");
      setSetup(null);
    }
    if (next === "email") {
      setSsoStartUrl(null);
      setSsoBrand(null);
      setOrganization(null);
    }
    setStep(next);
  }

  useEffect(() => {
    let current = true;
    // Never in the way of signing in: without an answer the page is as it was.
    api.signInOptions().then((options) => { if (current) setProviders(options.providers); }).catch(() => {});
    return () => { current = false; };
  }, []);

  async function submitEmail(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const discovery = await api.discoverSso(email);
      if (discovery.single_sign_on && discovery.start_url) {
        setOrganization(discovery.organization ?? null);
        setSsoStartUrl(discovery.start_url);
        setSsoBrand(discovery.brand ?? null);
        goTo("sso");
      } else {
        goTo("password");
      }
    } catch {
      // Discovery failing should never block a password sign-in.
      goTo("password");
    } finally {
      setBusy(false);
    }
  }

  async function signInWithPasskey() {
    setError(null);
    setBusy(true);
    try {
      await passkeyApi.signIn();
      await refresh();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "org_required") {
        setError("This account belongs to several organizations. Sign in with your email to choose one.");
      } else {
        setError(passkeyProblem(caught) ?? errorMessage(caught, "That passkey could not sign you in."));
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitPassword(event: FormEvent) {
    event.preventDefault();
    await passwordSignIn(email, password);
  }

  async function passwordSignIn(email: string, password: string) {
    setError(null);
    setBusy(true);
    try {
      await signIn(email, password);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "two_factor_required") {
        setCode("");
        setUseRecoveryCode(false);
        goTo("code");
      } else if (caught instanceof ApiError && caught.code === "two_factor_setup_required") {
        // Required by the organization, and this account has none yet: set one
        // up now. No session exists until it is done.
        setCode("");
        try {
          const started = await api.startRequiredTwoFactor();
          goTo("enrol");
          setSetup(started);
        } catch (failed) {
          setError(errorMessage(failed, "Two-factor sign-in could not be set up."));
        }
      } else if (caught instanceof ApiError && caught.code === "org_required") {
        setError("This account belongs to several organizations. Ask an administrator.");
      } else if (notTheApi(caught)) {
        setError(
          "Sign-in did not get an answer from the openATS server, so your password was not checked. " +
            "Running locally? Start openATS with `python scripts/dev.py` and use the address it prints.",
        );
      } else {
        setError(errorMessage(caught, "Sign in failed."));
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitCode(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await completeTwoFactor(code);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "two_factor_expired") {
        // The pending sign-in lasts five minutes; the password has to be checked again.
        goTo("password");
        setError(caught.message);
      } else if (notTheApi(caught)) {
        setError("Sign-in did not get an answer from the openATS server, so your code was not checked.");
      } else {
        setError(errorMessage(caught, "That code did not work."));
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitEnrolment(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const saved = await enrolTwoFactor(code);
      goTo("codes");
      setRecoveryCodes(saved);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "two_factor_expired") {
        goTo("password");
        setError(caught.message);
      } else {
        setError(errorMessage(caught, "That code did not work."));
      }
    } finally {
      setBusy(false);
    }
  }

  const description = {
    email: "Sign in to your hiring workspace.",
    password: "Welcome back. Enter your password to continue.",
    code: useRecoveryCode
      ? "Enter one of the recovery codes you saved. Each one works once."
      : "Enter the 6-digit code from your authenticator app.",
    enrol: "Your organization requires two-factor sign-in. Set it up to finish signing in.",
    codes: "Save these recovery codes. Each one works once if you lose your device.",
    sso: "Use your organization's secure sign-in.",
  }[step];

  return (
    <div className="login-layout">
      <aside className="login-story" aria-label="openATS overview">
        <div className="brand"><BrandLockup /></div>
        <div><h2>Make room for better conversations.</h2><p>Keep every candidate, decision, and teammate moving together in one focused workspace.</p></div>
        <div className="login-illustration" aria-hidden="true">
          <div className="login-mini-column"><span>Pipeline</span><div className="login-mini-card"><Avatar name="Ada Lovelace" /><div><strong /><i /><i /></div></div><div className="login-mini-card"><Avatar name="Grace Hopper" /><div><strong /><i /><i /></div></div></div>
          <div className="login-mini-column"><span>Today</span><div className="login-mini-card"><div><strong /><i /><i /></div><span className="status-dot" /></div><div className="login-mini-card"><div><strong /><i /><i /></div><span className="status-dot" /></div></div>
        </div>
      </aside>
      <main className="login-form-area">
        <div className="login-mobile-brand"><div className="brand"><BrandLockup /></div></div>
        <form className="login" onSubmit={step === "email" ? submitEmail : step === "code" ? submitCode : step === "enrol" ? submitEnrolment : submitPassword}>
          <h1>{step === "code" || step === "enrol" || step === "codes" ? "Two-factor sign-in" : "openATS"}</h1>
          <p className="page-description">{description}</p>

        {step === "email" && (
          <>
            <label htmlFor="email">Work email</label>
            <input
              id="email"
              type="email"
              autoFocus
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
            />
            <button type="submit" disabled={busy}>
              {busy ? "Checking…" : "Continue"}
            </button>
            {(providers.length > 0 || passkeysSupported()) && <p className="login-or" aria-hidden="true"><span>or</span></p>}
            {providers.map((provider) => (
              <ProviderButton key={provider.start_url} href={provider.start_url} brand={provider.brand} name={provider.name} />
            ))}
            {passkeysSupported() && <>
              <button type="button" className="secondary" disabled={busy} onClick={() => void signInWithPasskey()}>
                <Icon name="shield" size={16} />Sign in with a passkey
              </button>
            </>}
          </>
        )}

        {step === "password" && (
          <>
            <div className="login-email"><span>{email}</span><button type="button" className="link" onClick={() => goTo("email")}>Change</button></div>
            <label htmlFor="password">Password</label>
            <div className="password-field"><input id="password" type={showPassword ? "text" : "password"} autoFocus required value={password} onChange={(e) => setPassword(e.target.value)} />
              <button type="button" className="icon-button" aria-label={showPassword ? "Hide secret" : "Reveal secret"} title={showPassword ? "Hide password" : "Show password"} onClick={() => setShowPassword((value) => !value)}><Icon name="eye" size={16} /></button>
            </div>
            <button type="submit" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
            <a className="login-forgot" href={`/forgot-password?email=${encodeURIComponent(email)}`}>Forgot your password?</a>
          </>
        )}

        {step === "code" && (
          <>
            <div className="login-email"><span>{email}</span><button type="button" className="link" onClick={() => goTo("password")}>Back</button></div>
            <label htmlFor="code">{useRecoveryCode ? "Recovery code" : "Authentication code"}</label>
            <input
              key={useRecoveryCode ? "recovery" : "app"}
              id="code"
              autoFocus
              required
              autoComplete="one-time-code"
              inputMode={useRecoveryCode ? "text" : "numeric"}
              maxLength={32}
              placeholder={useRecoveryCode ? "xxxxx-xxxxx" : "123456"}
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
            <button type="submit" disabled={busy || !code.trim()}>
              {busy ? "Checking…" : "Verify"}
            </button>
            <button type="button" className="link" onClick={() => { setCode(""); setError(null); setUseRecoveryCode((value) => !value); }}>
              {useRecoveryCode ? "Use your authenticator app instead" : "Lost your device? Use a recovery code"}
            </button>
          </>
        )}

        {step === "enrol" && setup && (
          <>
            <div className="login-email"><span>{email}</span><button type="button" className="link" onClick={() => goTo("password")}>Back</button></div>
            <p className="muted">Scan this with an authenticator app, such as 1Password, Google Authenticator or Microsoft Authenticator.</p>
            <img className="two-factor-qr" src={setup.qr_code} alt="QR code to add openATS to your authenticator app" width={200} height={200} />
            <p className="muted">Can’t scan it? Enter this key instead: <code className="two-factor-key">{setup.secret.match(/.{1,4}/g)?.join(" ")}</code></p>
            <label htmlFor="enrol-code">Code from the app</label>
            <input id="enrol-code" autoFocus required autoComplete="one-time-code" inputMode="numeric"
              maxLength={7} placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
            <button type="submit" disabled={busy || !code.trim()}>{busy ? "Checking…" : "Turn on and sign in"}</button>
          </>
        )}

        {step === "codes" && (
          <>
            <p className="muted">Keep these somewhere safe. They are shown once, and each works once if you lose your device.</p>
            <ul className="recovery-codes">{recoveryCodes.map(one => <li key={one}><code>{one}</code></li>)}</ul>
            <label className="check">
              <input type="checkbox" checked={savedCodes} onChange={(e) => setSavedCodes(e.target.checked)} />
              <span>I have saved these codes somewhere safe</span>
            </label>
            <div className="login-actions">
              <button type="button" className="secondary" onClick={() => { void navigator.clipboard?.writeText(recoveryCodes.join(String.fromCharCode(10))); }}>Copy the codes</button>
              {/* The session cookie is already set; this reads it and opens the workspace. */}
              <button type="button" disabled={!savedCodes || busy} onClick={() => { setBusy(true); void refresh().catch(() => {}).finally(() => setBusy(false)); }}>Continue to openATS</button>
            </div>
          </>
        )}

        {step === "sso" && ssoStartUrl && (
          <>
            <p className="muted">
              {organization ?? "Your organization"} signs in through its own identity
              provider.
            </p>
            {ssoBrand
              ? <ProviderButton href={ssoStartUrl} brand={ssoBrand} />
              : (
                // A real navigation, not fetch: the provider redirects the browser.
                <a className="button" href={ssoStartUrl}>
                  Continue to single sign-on
                </a>
              )}
            <button type="button" className="link" onClick={() => goTo("email")}>
              Use a different address
            </button>
          </>
        )}

          {error && <p className="error" role="alert">{error}</p>}
          <p className="login-security"><Icon name="shield" size={16} /> Your workspace connection is encrypted</p>
        </form>
        {step === "email" && <DemoSignIn busy={busy} onPick={(demoEmail, demoPassword) => { setEmail(demoEmail); void passwordSignIn(demoEmail, demoPassword); }} />}
        <p className="source-offer"><SourceCodeLink /></p>
      </main>
    </div>
  );
}

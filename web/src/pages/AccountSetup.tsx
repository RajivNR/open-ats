import { roleWord } from "../roles";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { post } from "../api/workflows";
import { useAuth } from "../auth";
import { BrandLockup } from "../components/ui";
import { WorkflowForm } from "../components/WorkflowForm";

export function AccountSetup({ mode }: { mode: "invitation" | "forgot" | "reset" }) {
  const [token] = useState(() => window.location.hash.slice(1));
  const [invitation, setInvitation] = useState<{ organization: string; email: string; role: string; existing_account: boolean } | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const { identity, refresh, signIn } = useAuth();
  const navigate = useNavigate();
  useEffect(() => {
    if (mode === "invitation") void post<typeof invitation>("/auth/invitation", { token }).then(setInvitation).catch(e => setError(e.message));
  }, [mode, token]);

  /** Straight into the workspace once the invitation is accepted; if sign-in
   * needs another step (an organization requiring two-factor), the sign-in page takes it. */
  async function accepted(password: string | undefined) {
    window.history.replaceState(null, "", window.location.pathname);
    try {
      if (password && invitation) await signIn(invitation.email, password);
      else await refresh();
      navigate("/", { replace: true });
    } catch {
      setMessage("Invitation accepted.");
    }
  }

  const title = mode === "invitation" ? "Join your team" : mode === "forgot" ? "Recover your account" : "Reset your password";
  return <main className="account-setup">
    <Link to="/" className="brand" aria-label="openATS home"><BrandLockup /></Link>
    <section className="account-setup-card">
      <h1>{title}</h1>
      {error && <p role="alert" className="error">{error}</p>}
      {message ? <p role="status">{message} <Link to="/">Sign in</Link></p> : <>
        {mode === "forgot" && <>
          <p className="muted">We will email a link to set a new password, if the address has an account.</p>
          <WorkflowForm fields={[{ name: "email", label: "Work email", type: "email", required: true, value: new URLSearchParams(window.location.search).get("email") ?? "" }]} submitLabel="Send recovery instructions" onSubmit={async values => { const result = await post<{ status: string }>("/auth/forgot-password", values); setMessage(result.status); }} />
        </>}
        {mode === "reset" && <WorkflowForm fields={[{ name: "password", label: "New password (at least 12 characters)", type: "password", required: true }]} submitLabel="Reset password" onSubmit={async values => { const result = await post<{ status: string }>("/auth/reset-password", { token, password: values.password }); setMessage(result.status); window.history.replaceState(null, "", window.location.pathname); }} />}
        {mode === "invitation" && invitation && <><p className="muted">{invitation.organization} invited <strong>{invitation.email}</strong> as {roleWord(invitation.role)}.</p>
          {invitation.existing_account && !identity ? <p><Link to="/" target="_blank" rel="noopener noreferrer">Sign in in a new tab</Link>, then refresh this page to accept with your existing account.</p> :
            <WorkflowForm fields={[{ name: "full_name", label: "Full name", required: true, value: identity?.full_name }, ...(!invitation.existing_account ? [{ name: "password", label: "Password (at least 12 characters)", type: "password", required: true }] : [])]} submitLabel="Accept invitation" onSubmit={async values => { await post("/auth/accept-invitation", { token, ...values }); await accepted(values.password); }} />}
        </>}
        {mode === "invitation" && !invitation && !error && <p className="muted">Checking the invitation…</p>}
      </>}
      {mode !== "invitation" && !message && <p className="account-setup-foot"><Link to="/">Back to sign in</Link></p>}
    </section>
  </main>;
}

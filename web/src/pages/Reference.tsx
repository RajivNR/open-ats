/**
 * A referee's page, reached from their emailed link (migration 0078).
 *
 * No session and no workspace chrome, like the careers site. The referee
 * answers once or declines; either way the link is then used up.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { BrandedPage } from "../components/CareersSite";
import { referencesApi, type ReferenceForm } from "../api/references";

const CLOSED: Record<string, { heading: string; text: string }> = {
  answered: { heading: "Thank you", text: "Your reference has been sent to the hiring team. You can close this page." },
  declined: { heading: "Thank you for letting us know", text: "The hiring team has been told. You can close this page." },
  expired: { heading: "This link has run out", text: "Reply to the email you received if you would still like to give a reference." },
  withdrawn: { heading: "This reference is no longer needed", text: "Thank you all the same. You can close this page." },
};

export function ReferencePage() {
  const { token = "" } = useParams();
  const [form, setForm] = useState<ReferenceForm | null>(null);
  const [loadError, setLoadError] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [consent, setConsent] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setForm(await referencesApi.form(token));
    } catch (caught) {
      setLoadError(caught instanceof ApiError && caught.status !== 404
        ? caught.message
        : "This reference link does not exist. Check the address in your email.");
    }
  }, [token]);

  useEffect(() => { document.title = "A reference"; void load(); }, [load]);

  async function act(work: () => Promise<ReferenceForm>) {
    setBusy(true); setError("");
    try {
      setForm(await work());
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not go through. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <div className="careers reference-page"><h1>A reference</h1><p role="alert">{loadError}</p></div>;
  if (!form) return <p className="centred muted">Loading…</p>;

  const closed = CLOSED[form.state];
  if (closed) {
    return <BrandedPage brand={form.brand} className="reference-page">
      {!form.brand && <p className="muted">{form.organization}</p>}
      <h1>{closed.heading}</h1>
      <p>{closed.text}</p>
    </BrandedPage>;
  }

  const candidate = form.candidate_name ?? "the candidate";
  const missing = form.questions.some((question) => question.is_required && !(answers[question.id] ?? "").trim());

  function submit(event: FormEvent) {
    event.preventDefault();
    void act(() => referencesApi.submit(token, consent, answers));
  }

  return <BrandedPage brand={form.brand} className="reference-page">
    {!form.brand && <p className="muted">{form.organization}</p>}
    <h1>A reference for {candidate}</h1>
    <p>Hello {form.referee_name.trim().split(/\s+/)[0] || "there"}. {candidate} is being considered for {form.job_title ? `the ${form.job_title} role` : "a role"} at {form.organization}.
      Thank you for answering a few questions about working with them. It takes about five minutes.</p>
    {form.expires_at && <p className="muted">This link works once, until {new Date(form.expires_at).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}.</p>}
    {error && <p className="error" role="alert">{error}</p>}

    {declining ? <form className="form-card apply" aria-label="Decline" onSubmit={(event) => {
      event.preventDefault();
      void act(() => referencesApi.decline(token, reason.trim() || null));
    }}>
      <label htmlFor="decline-reason">Anything the hiring team should know? (optional)</label>
      <textarea id="decline-reason" maxLength={1000} rows={3} value={reason} onChange={(event) => setReason(event.target.value)} />
      <div className="schedule-actions">
        <button type="submit" disabled={busy}>Let them know</button>
        <button type="button" className="link" onClick={() => setDeclining(false)}>Go back</button>
      </div>
    </form> : <form className="form-card apply reference-form" aria-label="Your reference" onSubmit={submit}>
      {form.questions.map((question, index) => question.kind === "choice"
        ? <fieldset key={question.id} className="application-question">
            <legend>{question.prompt}{question.is_required ? <span className="required"> *</span> : null}</legend>
            {question.help_text && <p className="hint">{question.help_text}</p>}
            <div className="reference-choices">
              {question.options.map((option) => <label key={option} className="check inline">
                <input type="radio" name={`q-${question.id}`} value={option} checked={answers[question.id] === option}
                  onChange={() => setAnswers({ ...answers, [question.id]: option })} />{option}
              </label>)}
            </div>
          </fieldset>
        : <div key={question.id} className="application-question">
            <label htmlFor={`q-${index}`}>{question.prompt}{question.is_required ? <span className="required"> *</span> : null}</label>
            {question.help_text && <p className="hint">{question.help_text}</p>}
            <textarea id={`q-${index}`} rows={4} maxLength={5000} required={question.is_required}
              value={answers[question.id] ?? ""} onChange={(event) => setAnswers({ ...answers, [question.id]: event.target.value })} />
          </div>)}
      <label className="check reference-consent">
        <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
        <span>I agree that the hiring team at {form.organization} will read my answers, and that {candidate} may see them
          and my name if they ask for the information held about them.</span>
      </label>
      <div className="schedule-actions">
        <button type="submit" disabled={busy || !consent || missing}>{busy ? "Sending…" : "Send my reference"}</button>
        <button type="button" className="link" onClick={() => setDeclining(true)}>I would rather not give a reference</button>
      </div>
      {(missing || !consent) && <p className="hint">{missing ? "Answer the questions marked * to send it." : "Tick the box above to send it."}</p>}
    </form>}
  </BrandedPage>;
}

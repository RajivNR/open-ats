/**
 * Offer letters: administrators' templates, the hiring team's letter for an
 * offer, and the page a candidate signs on.
 *
 * Migration 0053 holds the rules. The signing page reads the token from the
 * address's fragment, which browsers do not send to servers or put in logs, and
 * posts it in request bodies.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import type { Offer } from "../api/workflows";
import { formatDate, formatDateTime } from "../dates";
import { Link } from "react-router";
import { useIdentity } from "../auth";
import { BrandedPage } from "./CareersSite";
import { localeFor } from "../pay";

type Catalogue = components["schemas"]["TemplateCatalogue"];
type LetterTemplate = components["schemas"]["LetterTemplate"];
export type LetterState = components["schemas"]["LetterState"];
type Letter = components["schemas"]["Letter"];
type Sent = components["schemas"]["Sent"];
export type OfferToSign = components["schemas"]["OfferToSign"];
type Answered = components["schemas"]["Answered"];
type TemplateInput = components["schemas"]["LetterTemplateInput"];

export const lettersApi = {
  templates: () => request<Catalogue>("/offer-letter-templates"),
  createTemplate: (body: TemplateInput) =>
    request<LetterTemplate>("/offer-letter-templates", { method: "POST", body: JSON.stringify(body) }),
  editTemplate: (id: string, body: TemplateInput) =>
    request<LetterTemplate>(`/offer-letter-templates/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  reminders: (days: number | null) =>
    request<{ reminder_days: number | null }>("/offer-letter-settings", {
      method: "PUT", body: JSON.stringify({ reminder_days: days }),
    }),
  letter: (applicationId: string, offerId: string) =>
    request<LetterState>(`/applications/${applicationId}/offers/${offerId}/letter`),
  prepare: (applicationId: string, offerId: string, templateId: string) =>
    request<LetterState>(`/applications/${applicationId}/offers/${offerId}/letter`, {
      method: "POST", body: JSON.stringify({ template_id: templateId }),
    }),
  edit: (applicationId: string, offerId: string, body: string) =>
    request<LetterState>(`/applications/${applicationId}/offers/${offerId}/letter`, {
      method: "PUT", body: JSON.stringify({ body }),
    }),
  send: (applicationId: string, offerId: string) =>
    request<Sent>(`/applications/${applicationId}/offers/${offerId}/letter/send`, { method: "POST" }),
  countersign: (applicationId: string, offerId: string, signerName: string, documentSha256: string) =>
    request<LetterState>(`/applications/${applicationId}/offers/${offerId}/letter/countersign`, {
      method: "POST",
      body: JSON.stringify({ signer_name: signerName, agree: true, document_sha256: documentSha256 }),
    }),
  void: (applicationId: string, offerId: string, reason: string) =>
    request<LetterState>(`/applications/${applicationId}/offers/${offerId}/letter/void`, {
      method: "POST", body: JSON.stringify({ reason }),
    }),
  pdfUrl: (applicationId: string, offerId: string, signed = false) =>
    `/api/applications/${applicationId}/offers/${offerId}/letter/pdf${signed ? "?signed=true" : ""}`,
  view: (token: string) =>
    request<OfferToSign>("/offer-signing/view", { method: "POST", body: JSON.stringify({ token }) }),
  sign: (token: string, signerName: string, documentSha256: string) =>
    request<Answered>("/offer-signing/sign", {
      method: "POST", body: JSON.stringify({ token, signer_name: signerName, agree: true, document_sha256: documentSha256 }),
    }),
  decline: (token: string, reasonCodeId: string, note: string) =>
    request<Answered>("/offer-signing/decline", {
      method: "POST", body: JSON.stringify({ token, reason_code_id: reasonCodeId, note: note.trim() || null }),
    }),
};

// ---------------------------------------------------------------------------
// Settings: templates
// ---------------------------------------------------------------------------

export function OfferLetterTemplates() {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [editing, setEditing] = useState<LetterTemplate | "new" | null>(null);
  const [name, setName] = useState("");
  const [body, setBody] = useState("");
  const [active, setActive] = useState(true);
  const [countersign, setCountersign] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reminderError, setReminderError] = useState("");

  useEffect(() => {
    let live = true;
    lettersApi.templates().then(result => { if (live) setCatalogue(result); })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load offer letter templates.")); });
    return () => { live = false; };
  }, []);

  function open(target: LetterTemplate | "new") {
    setEditing(target); setError("");
    setName(target === "new" ? "" : target.name);
    setBody(target === "new" ? catalogue?.standard_body ?? "" : target.body);
    setActive(target === "new" ? true : target.is_active);
    setCountersign(target === "new" ? false : target.requires_countersignature);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    setBusy(true); setError("");
    try {
      const input = { name, body, is_active: active, requires_countersignature: countersign };
      const saved = editing === "new" ? await lettersApi.createTemplate(input) : await lettersApi.editTemplate(editing.id, input);
      setCatalogue(current => current && {
        ...current,
        templates: [...current.templates.filter(t => t.id !== saved.id), saved].sort((a, b) => a.name.localeCompare(b.name)),
      });
      setEditing(null);
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the template."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card notes-card" aria-label="Offer letter templates">
      <h2>Offer letters</h2>
      <p className="section-intro">Templates the hiring team fills from an offer's terms and sends for signature. Letters already sent keep their own wording.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {!catalogue && !error && <p className="muted">Loading…</p>}
      {catalogue && !editing && <>
        {catalogue.templates.length === 0 && <p className="muted">No templates yet.</p>}
        <ul className="letter-templates">
          {catalogue.templates.map(t => (
            <li key={t.id}><span>{t.name}{t.is_active ? "" : " · inactive"}</span>
              <button type="button" className="link" onClick={() => open(t)}>Edit</button></li>
          ))}
        </ul>
        <button type="button" className="secondary" onClick={() => open("new")}>New template</button>
        <div className="letter-reminders">
          <label htmlFor="letter-reminder-days">Remind the candidate once, before the letter expires</label>
          <select id="letter-reminder-days" value={catalogue.reminder_days ?? ""} onChange={e => {
            const days = e.target.value ? Number(e.target.value) : null;
            setReminderError("");
            void lettersApi.reminders(days)
              .then(() => setCatalogue(current => current && { ...current, reminder_days: days }))
              .catch(caught => setReminderError(errorMessage(caught, "Could not save that.")));
          }}>
            <option value="">Never</option>
            {[1, 2, 3, 5, 7, 14].map(days => <option key={days} value={days}>{days} day{days === 1 ? "" : "s"} before</option>)}
          </select>
          {reminderError && <p className="error" role="alert">{reminderError}</p>}
        </div>
      </>}
      {catalogue && editing && (
        <form className="question-form" aria-label={editing === "new" ? "New template" : "Edit template"} onSubmit={save}>
          <label htmlFor="letter-template-name">Name</label>
          <input id="letter-template-name" required maxLength={120} value={name} onChange={e => setName(e.target.value)} placeholder="Standard offer" />
          <label htmlFor="letter-template-body">Letter</label>
          <textarea id="letter-template-body" rows={14} required maxLength={20000} value={body} onChange={e => setBody(e.target.value)} />
          <details>
            <summary>Placeholders</summary>
            <dl className="placeholder-list">
              {catalogue.placeholders.map(p => <div key={p.name}><dt><code>{`{{${p.name}}}`}</code></dt><dd>{p.description}</dd></div>)}
            </dl>
          </details>
          <label className="checkbox-row">
            <input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />
            Available for new letters
          </label>
          <label className="checkbox-row">
            <input type="checkbox" checked={countersign} onChange={e => setCountersign(e.target.checked)} />
            Someone here signs it back before it is complete
          </label>
          {countersign && <p className="form-hint">The candidate's signature is recorded, but the offer is accepted only once a member of the hiring team signs the letter back.</p>}
          <div className="job-actions">
            <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save template"}</button>
            <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// The hiring team's letter for an offer
// ---------------------------------------------------------------------------

const LETTER_STATUS: Record<Letter["status"], string> = {
  draft: "Draft letter", sent: "Waiting for signature", signed: "Signed", declined: "Declined by the candidate", void: "Voided",
};

function letterHeading(letter: Letter): string {
  return letter.awaiting_countersignature ? "Signed, waiting for us" : LETTER_STATUS[letter.status];
}

function when(value: string | null | undefined): string {
  return value ? formatDateTime(value) : "";
}

export function OfferLetterPanel({ applicationId, offer, canAct, onChanged }: {
  applicationId: string; offer: Offer; canAct: boolean; onChanged: () => void;
}) {
  const [state, setState] = useState<LetterState | null>(null);
  const [templates, setTemplates] = useState<LetterTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [wording, setWording] = useState("");
  const [link, setLink] = useState<Sent | null>(null);
  const [voidReason, setVoidReason] = useState("");
  const [voiding, setVoiding] = useState(false);
  const [signerName, setSignerName] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    lettersApi.letter(applicationId, offer.id)
      .then(result => { if (live) { setState(result); setWording(result.letter?.body ?? ""); } })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load the offer letter.")); });
    if (canAct) {
      lettersApi.templates()
        .then(result => { if (live) { const usable = result.templates.filter(t => t.is_active); setTemplates(usable); setTemplateId(usable[0]?.id ?? ""); } })
        .catch(() => undefined);
    }
    return () => { live = false; };
  }, [applicationId, offer.id, offer.status, canAct]);

  async function run(work: () => Promise<LetterState>, changedOffer = false) {
    setBusy(true); setError("");
    try {
      const next = await work();
      setState(next); setWording(next.letter?.body ?? "");
      if (changedOffer) onChanged();
    } catch (caught) {
      setError(errorMessage(caught, "That did not work."));
    } finally {
      setBusy(false);
    }
  }

  const letter = state?.letter ?? null;
  const closed = ["accepted", "declined", "rescinded"].includes(offer.status);
  if (!state && !error) return null;
  if (!letter && (closed || !canAct)) return null;

  return (
    <div className="offer-letter" aria-label="Offer letter">
      <h4>Offer letter{letter ? ` · ${letterHeading(letter)}` : ""}</h4>
      {error && <p className="error" role="alert">{error}</p>}

      {!letter && canAct && (templates.length ? (
        <div className="job-actions">
          <label className="sr-only" htmlFor={`letter-template-${offer.id}`}>Template</label>
          <select id={`letter-template-${offer.id}`} value={templateId} onChange={e => setTemplateId(e.target.value)}>
            {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          <button type="button" className="secondary" disabled={busy || !templateId}
            onClick={() => void run(() => lettersApi.prepare(applicationId, offer.id, templateId))}>Prepare letter</button>
        </div>
      ) : <NoTemplateYet />)}

      {letter?.status === "draft" && canAct && (
        <form onSubmit={e => { e.preventDefault(); void run(() => lettersApi.edit(applicationId, offer.id, wording)); }}>
          <label htmlFor={`letter-body-${offer.id}`}>Wording</label>
          <textarea id={`letter-body-${offer.id}`} rows={10} maxLength={30000} value={wording} onChange={e => setWording(e.target.value)} />
          <div className="job-actions">
            <button type="submit" className="secondary" disabled={busy || wording === letter.body}>Save wording</button>
            <a className="button secondary" href={lettersApi.pdfUrl(applicationId, offer.id)}>Preview PDF</a>
            {templates.length > 0 && <button type="button" className="link" disabled={busy}
              onClick={() => void run(() => lettersApi.prepare(applicationId, offer.id, templateId))}>Refill from template</button>}
          </div>
          {["approved", "extended"].includes(offer.status) ? (
            <button type="button" disabled={busy || wording !== letter.body} onClick={async () => {
              setBusy(true); setError("");
              try {
                const sent = await lettersApi.send(applicationId, offer.id);
                // Absolute even when the site address is not set, so it can be shared.
                setLink({ ...sent, signing_url: new URL(sent.signing_url, window.location.origin).href });
                setState(sent.state); onChanged();
              } catch (caught) {
                setError(errorMessage(caught, "Could not send the letter."));
              } finally {
                setBusy(false);
              }
            }}>Send for signature</button>
          ) : <p className="form-hint">The letter can be sent once the offer is approved.</p>}
        </form>
      )}

      {link && (
        <div className="calendar-notice" role="status">
          <p>{link.emailed_to ? `Sent to ${link.emailed_to}.` : "Not emailed: the candidate has no address on file, or this site's address is not set yet (Integrations → Email). Share this link with them yourself."}</p>
          <p className="signing-link"><code>{link.signing_url}</code>{" "}
            <button type="button" className="link" onClick={() => void navigator.clipboard?.writeText(link.signing_url)}>Copy link</button></p>
        </div>
      )}

      {letter && letter.status !== "draft" && (
        <dl className="letter-facts">
          {letter.sent_at && <div><dt>Sent</dt><dd>{when(letter.sent_at)}{letter.sent_to ? ` to ${letter.sent_to}` : ""}</dd></div>}
          {letter.status === "sent" && <div><dt>Opened</dt><dd>{letter.viewed_at ? when(letter.viewed_at) : "Not yet"}</dd></div>}
          {letter.status === "sent" && letter.expires_at && <div><dt>Link works until</dt><dd>{when(letter.expires_at)}</dd></div>}
          {letter.signed_at && <div><dt>Signed</dt><dd>{when(letter.signed_at)} by {letter.signer_name}{letter.signer_ip ? ` from ${letter.signer_ip}` : ""}</dd></div>}
          {letter.countersigned_at && <div><dt>Counter-signed</dt><dd>{when(letter.countersigned_at)} by {letter.countersigner_name}{letter.countersigned_by_name ? ` (${letter.countersigned_by_name})` : ""}</dd></div>}
          {letter.reminded_at && <div><dt>Reminder sent</dt><dd>{when(letter.reminded_at)}</dd></div>}
          {letter.declined_at && <div><dt>Declined</dt><dd>{when(letter.declined_at)}: {letter.decline_reason}{letter.decline_note ? ` — “${letter.decline_note}”` : ""}</dd></div>}
          {letter.document_sha256 && <div><dt>Document SHA-256</dt><dd><code className="two-factor-key">{letter.document_sha256}</code></dd></div>}
        </dl>
      )}
      {letter && letter.status !== "draft" && (
        <div className="job-actions">
          <a className="button secondary" href={lettersApi.pdfUrl(applicationId, offer.id)}>Letter as sent</a>
          {letter.status === "signed" && <a className="button secondary" href={lettersApi.pdfUrl(applicationId, offer.id, true)}>{letter.countersigned_at ? "Executed copy" : "Signed copy"}</a>}
        </div>
      )}

      {letter?.awaiting_countersignature && (canAct ? (
        <form className="countersign" aria-label="Counter-sign the offer letter" onSubmit={e => {
          e.preventDefault();
          void run(() => lettersApi.countersign(applicationId, offer.id, signerName, letter.signed_document_sha256 ?? ""), true)
            .then(() => { setSignerName(""); setAgreed(false); });
        }}>
          <p>{letter.signer_name} has signed. The offer is accepted once someone here signs it back.</p>
          <label htmlFor={`countersign-name-${offer.id}`}>Your full name</label>
          <input id={`countersign-name-${offer.id}`} required maxLength={200} autoComplete="name" value={signerName} onChange={e => setSignerName(e.target.value)} />
          <label className="check">
            <input type="checkbox" checked={agreed} onChange={e => setAgreed(e.target.checked)} />
            <span>I have read the signed letter and agree that typing my name signs it for {"the organization"}.</span>
          </label>
          <div className="job-actions">
            <button type="submit" disabled={busy || !agreed || !signerName.trim()}>{busy ? "Signing…" : "Counter-sign and accept"}</button>
          </div>
        </form>
      ) : <p className="form-hint">{letter.signer_name} has signed. Someone who manages this job signs it back to complete it.</p>)}

      {letter && ["draft", "sent"].includes(letter.status) && canAct && (voiding ? (
        <form onSubmit={e => { e.preventDefault(); void run(() => lettersApi.void(applicationId, offer.id, voidReason)).then(() => { setVoiding(false); setLink(null); }); }}>
          <label htmlFor={`void-reason-${offer.id}`}>Why are you voiding it?</label>
          <input id={`void-reason-${offer.id}`} required maxLength={500} value={voidReason} onChange={e => setVoidReason(e.target.value)} placeholder="Start date changed" />
          <div className="job-actions">
            <button type="submit" className="secondary" disabled={busy || !voidReason.trim()}>Void letter</button>
            <button type="button" className="link" onClick={() => setVoiding(false)}>Keep it</button>
          </div>
        </form>
      ) : <button type="button" className="link" onClick={() => setVoiding(true)}>{letter.status === "sent" ? "Void letter so the link stops working" : "Discard draft"}</button>)}

      {!!state?.voided.length && <details className="voided-letters">
        <summary>{state.voided.length} earlier letter{state.voided.length === 1 ? " was" : "s were"} voided</summary>
        <ul>{state.voided.map(old => <li key={old.id}>
          {old.voided_at ? `Voided ${formatDate(old.voided_at)}` : "Voided"}
          {old.sent_to ? `, after it was sent to ${old.sent_to}` : ", before it was sent"}
          {old.void_reason ? `: ${old.void_reason}` : "."}
        </li>)}</ul>
      </details>}
    </div>
  );
}

// ---------------------------------------------------------------------------
// The candidate's signing page
// ---------------------------------------------------------------------------

/** Where a letter comes from: the emailed link, or a candidate portal session. */
export interface LetterSource {
  load: () => Promise<OfferToSign>;
  sign: (signerName: string, documentSha256: string) => Promise<Answered>;
  decline: (reasonCodeId: string, note: string) => Promise<Answered>;
  document: (signed: boolean) => Promise<Response>;
  /** Where to sign through DocuSeal, when the organization uses it (0123). */
  esign?: () => Promise<{ url: string }>;
}

async function save(response: Response, signed: boolean) {
  if (!response.ok) throw new Error("The document could not be downloaded.");
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = signed ? "offer-letter-signed.pdf" : "offer-letter.pdf";
  anchor.click();
  URL.revokeObjectURL(url);
}

export function postForFile(path: string, body?: unknown): Promise<Response> {
  return fetch(path, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}),
  });
}

export function tokenSource(token: string): LetterSource {
  return {
    load: () => lettersApi.view(token),
    sign: (name, sha) => lettersApi.sign(token, name, sha),
    decline: (reason, note) => lettersApi.decline(token, reason, note),
    document: signed => postForFile(`/api/offer-signing/document${signed ? "?signed=true" : ""}`, { token }),
    esign: () => request<{ url: string }>("/offer-signing/esign", { method: "POST", body: JSON.stringify({ token }) }),
  };
}

function money(amount: string | number | null | undefined, currency: string | null | undefined): string | null {
  if (amount === null || amount === undefined) return null;
  return `${currency ?? ""} ${Number(amount).toLocaleString(localeFor(currency))}`.trim();
}

export function OfferSigningView({ source, reach = "link" }: { source: LetterSource; reach?: "link" | "portal" }) {
  const [offer, setOffer] = useState<OfferToSign | null>(null);
  const [loadError, setLoadError] = useState("");
  const [name, setName] = useState("");
  const [agree, setAgree] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<Answered | null>(null);

  useEffect(() => {
    let live = true;
    source.load().then(result => { if (live) { setOffer(result); setName(result.candidate_name ?? ""); } })
      .catch(caught => { if (live) setLoadError(errorMessage(caught, "This offer letter is no longer available.")); });
    return () => { live = false; };
  }, [source]);

  async function act(work: () => Promise<Answered>) {
    setBusy(true); setError("");
    try {
      setDone(await work());
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
    } finally {
      setBusy(false);
    }
  }

  function download(signed: boolean) {
    void source.document(signed).then(response => save(response, signed)).catch(e => setError(e.message));
  }

  if (loadError) return <div className="careers"><h1>Offer letter</h1><p>{loadError}</p></div>;
  if (!offer) return <p className="centred muted">Loading your offer…</p>;

  const answered = done?.status ?? (offer.status === "sent" ? null : offer.status);
  const chosen = offer.decline_reasons.find(r => r.id === reason);

  return (
    <BrandedPage brand={offer.brand} className="offer-signing">
      {!offer.brand && <p className="eyebrow">{offer.organization_name}</p>}
      <h1>Your offer for {offer.job_title}</h1>
      <section className="apply">
        <dl className="letter-facts">
          {money(offer.terms.base_salary, offer.terms.currency) && <div><dt>Base salary</dt><dd>{money(offer.terms.base_salary, offer.terms.currency)} per {offer.terms.pay_interval}</dd></div>}
          {money(offer.terms.bonus, offer.terms.currency) && <div><dt>Bonus</dt><dd>{money(offer.terms.bonus, offer.terms.currency)}</dd></div>}
          {offer.terms.equity && <div><dt>Equity</dt><dd>{offer.terms.equity}</dd></div>}
          {offer.terms.start_date && <div><dt>Start date</dt><dd>{formatDate(`${offer.terms.start_date}T00:00:00`)}</dd></div>}
        </dl>
        <article className="letter-body" aria-label="Offer letter">
          {offer.body.split(/\n\s*\n/).map((paragraph, index) => <p key={index}>{paragraph}</p>)}
        </article>
        <button type="button" className="secondary" onClick={() => download(false)}>Download the letter (PDF)</button>
      </section>

      {answered === "signed" ? (
        <section className="apply" role="status">
          <h2>Signed</h2>
          <p>{done?.message ?? `You signed this letter${offer.signer_name ? ` as ${offer.signer_name}` : ""}${offer.signed_at ? ` on ${formatDate(offer.signed_at)}` : ""}.`}</p>
          {offer.awaiting_countersignature && !done && <p>{offer.organization_name} signs it back to complete it. You will hear from them once they have.</p>}
          {offer.countersigned_at && <p>{offer.organization_name} signed it back on {formatDate(offer.countersigned_at)}{offer.countersigner_name ? `, as ${offer.countersigner_name}` : ""}. Your copy now carries both signatures.</p>}
          <button type="button" onClick={() => download(true)}>Download your {offer.countersigned_at ? "completed" : "signed"} copy</button>
        </section>
      ) : answered === "declined" ? (
        <section className="apply" role="status"><h2>Declined</h2><p>{done?.message ?? "You declined this offer. The hiring team has been told."}</p></section>
      ) : declining ? (
        <form className="apply" aria-label="Decline the offer" onSubmit={e => { e.preventDefault(); void act(() => source.decline(reason, note)); }}>
          <h2>Decline the offer</h2>
          <label htmlFor="decline-reason">Main reason</label>
          <select id="decline-reason" required value={reason} onChange={e => setReason(e.target.value)}>
            <option value="">Choose one…</option>
            {offer.decline_reasons.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
          </select>
          <label htmlFor="decline-note">Anything you would like to add{chosen?.requires_note ? "" : " (optional)"}</label>
          <textarea id="decline-note" rows={3} maxLength={2000} required={chosen?.requires_note} value={note} onChange={e => setNote(e.target.value)} />
          {error && <p className="error" role="alert">{error}</p>}
          <div className="job-actions">
            <button type="submit" className="secondary" disabled={busy || !reason}>Decline the offer</button>
            <button type="button" className="link" onClick={() => setDeclining(false)}>Back</button>
          </div>
        </form>
      ) : offer.esign && source.esign ? (
        <section className="apply" aria-label="Sign the offer letter">
          <h2>Sign</h2>
          <p>{offer.organization_name} signs offer letters with DocuSeal. You will sign there, then come back here to see it confirmed. It can take a few minutes to show.</p>
          <p className="muted">{reach === "link" ? "This link works" : "You can sign"} until {formatDateTime(offer.expires_at)}.</p>
          {error && <p className="error" role="alert">{error}</p>}
          <div className="job-actions">
            <button type="button" disabled={busy} onClick={() => {
              const start = source.esign!;
              setBusy(true); setError("");
              start().then(({ url }) => { window.location.assign(url); })
                .catch(caught => { setError(errorMessage(caught, "Signing with DocuSeal did not start. Please try again.")); setBusy(false); });
            }}>{busy ? "Opening DocuSeal…" : "Sign with DocuSeal"}</button>
            <button type="button" className="link" onClick={() => setDeclining(true)}>Decline the offer</button>
          </div>
        </section>
      ) : (
        <form className="apply" aria-label="Sign the offer letter" onSubmit={e => { e.preventDefault(); void act(() => source.sign(name, offer.document_sha256)); }}>
          <h2>Sign</h2>
          <p className="muted">{reach === "link" ? "This link works" : "You can sign"} until {formatDateTime(offer.expires_at)}.</p>
          <label htmlFor="signer-name">Your full name</label>
          <input id="signer-name" required maxLength={200} autoComplete="name" value={name} onChange={e => setName(e.target.value)} />
          <label className="check">
            <input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)} />
            <span>I have read this offer letter and agree that typing my name signs it electronically.</span>
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <div className="job-actions">
            <button type="submit" disabled={busy || !agree || !name.trim()}>{busy ? "Signing…" : "Sign and accept"}</button>
            <button type="button" className="link" onClick={() => setDeclining(true)}>Decline the offer</button>
          </div>
        </form>
      )}
    </BrandedPage>
  );
}

/** The page the emailed link opens. The token is read from the fragment, never sent in a URL. */
export function OfferSigningPage() {
  const [token] = useState(() => window.location.hash.replace(/^#/, ""));
  const [source] = useState(() => tokenSource(token));
  if (!token) return <div className="careers"><h1>Offer letter</h1><p>This link is incomplete. Open it again from the email you received.</p></div>;
  return <OfferSigningView source={source} />;
}

/** Letters need a template first; an administrator is taken straight to where to write one. */
function NoTemplateYet() {
  const identity = useIdentity();
  const admin = !!identity && ["owner", "admin"].includes(identity.role);
  return <p className="muted">{admin
    ? <>No letter template yet. <Link to="/settings/offer-letters">Write one in Settings → Offer letters</Link>.</>
    : "An administrator needs to add an offer letter template in Settings first."}</p>;
}

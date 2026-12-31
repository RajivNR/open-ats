import { Icon } from "./ui";
/**
 * The candidate portal: asking for a sign-in link, exchanging it, and the
 * candidate's own view of their applications, interviews and offers.
 *
 * No account and no password. Migration 0054 decides what a portal session
 * reaches; these screens never see the hiring team's internal stages or notes.
 */

import { ADJUSTMENTS, adjustmentLabel } from "../api/interviews";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { PortalReferences } from "./References";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { OfferSigningView, postForFile, type LetterSource } from "./OfferLetters";
import { formatDate, formatDateTime } from "../dates";
import { SettingPointer } from "./SettingPointer";
import { BrandedPage } from "./CareersSite";
import { safeHref } from "../safeHref";

export type Overview = components["schemas"]["Overview"];
type PortalLink = components["schemas"]["PortalLink"];
type Answered = components["schemas"]["Answered"];
type OfferToSign = components["schemas"]["OfferToSign"];
type DocumentRequestRow = components["schemas"]["DocumentRequestRow"];

export const portalApi = {
  organization: (slug: string) => request<components["schemas"]["PortalOrganization"]>(`/portal/org/${slug}`),
  requestLink: (slug: string, email: string) =>
    request<{ message: string }>(`/portal/org/${slug}/sign-in`, { method: "POST", body: JSON.stringify({ email }) }),
  startSession: (token: string) =>
    request<Overview>("/portal/session", { method: "POST", body: JSON.stringify({ token }) }),
  me: () => request<Overview>("/portal/me"),
  signOut: () => request<void>("/portal/sign-out", { method: "POST" }),
  withdraw: (applicationId: string, reasonCodeId: string, note: string) =>
    request<Overview>(`/portal/applications/${applicationId}/withdraw`, {
      method: "POST", body: JSON.stringify({ reason_code_id: reasonCodeId, note: note.trim() || null }),
    }),
  requestData: (kind: "access" | "erasure") =>
    request<Overview>("/portal/data-requests", { method: "POST", body: JSON.stringify({ kind }) }),
  keepOnFile: (keep: boolean) =>
    request<Overview>("/portal/keep-on-file", { method: "PUT", body: JSON.stringify({ keep }) }),
  uploadDocument: (file: File, requestId: string | null, kind: string | null) => {
    const form = new FormData();
    form.append("file", file);
    if (requestId) form.append("request_id", requestId);
    if (kind) form.append("kind", kind);
    // No Content-Type header: the browser has to set the multipart boundary.
    return request<Overview>("/portal/documents", { method: "POST", body: form });
  },
  sendMessage: (applicationId: string, body: string) =>
    request<Overview>(`/portal/applications/${applicationId}/messages`, {
      method: "POST", body: JSON.stringify({ body }),
    }),
  schedulingLink: (interviewId: string) =>
    request<{ url: string }>(`/portal/interviews/${interviewId}/scheduling-link`, { method: "POST" }),
  assignmentLink: (assignmentId: string) =>
    request<{ url: string }>(`/portal/assignments/${assignmentId}/link`, { method: "POST" }),
  askReschedule: (interviewId: string, note: string) =>
    request<Overview>(`/portal/interviews/${interviewId}/reschedule`, {
      method: "POST", body: JSON.stringify({ note: note.trim() || null }),
    }),
  finishOnboardingTask: (taskId: string) =>
    request<Overview>(`/portal/onboarding/tasks/${taskId}/done`, { method: "POST" }),
  askAdjustment: (interviewId: string, kinds: string[], note: string) =>
    request<Overview>(`/portal/interviews/${interviewId}/adjustments`, {
      method: "POST", body: JSON.stringify({ kinds, note: note.trim() || null }),
    }),
  answerRecording: (interviewId: string, granted: boolean) =>
    request<Overview>(`/portal/interviews/${interviewId}/recording-consent`, {
      method: "POST", body: JSON.stringify({ granted }),
    }),
  teamLink: (candidateId: string) =>
    request<PortalLink>(`/candidates/${candidateId}/portal-link`, { method: "POST" }),
  emailTeamLink: (candidateId: string) =>
    request<{ email: string; expires_at: string }>(`/candidates/${candidateId}/portal-link/email`, { method: "POST" }),
};

/** The hiring team's side of portal documents. */
export const documentRequests = {
  list: (candidateId: string) =>
    request<DocumentRequestRow[]>(`/candidates/${candidateId}/document-requests`),
  create: (candidateId: string, kind: string, label: string, note: string) =>
    request<DocumentRequestRow[]>(`/candidates/${candidateId}/document-requests`, {
      method: "POST", body: JSON.stringify({ kind, label, note: note.trim() || null }),
    }),
  cancel: (candidateId: string, requestId: string) =>
    request<DocumentRequestRow[]>(
      `/candidates/${candidateId}/document-requests/${requestId}/cancel`, { method: "POST" }),
};

/** What a candidate may send unasked. The list the API accepts, in their words. */
const DOCUMENT_KINDS: [string, string][] = [
  ["resume", "CV or resume"],
  ["cover_letter", "Cover letter"],
  ["portfolio", "Portfolio or work sample"],
  ["transcript", "Transcript or certificate"],
  ["right_to_work", "Right to work"],
  ["reference", "Reference"],
  ["other", "Something else"],
];

export function portalLetterSource(letterId: string): LetterSource {
  const base = `/portal/offers/${letterId}`;
  return {
    load: () => request<OfferToSign>(`${base}/view`, { method: "POST" }),
    sign: (name, sha) => request<Answered>(`${base}/sign`, {
      method: "POST", body: JSON.stringify({ signer_name: name, agree: true, document_sha256: sha }),
    }),
    decline: (reason, note) => request<Answered>(`${base}/decline`, {
      method: "POST", body: JSON.stringify({ reason_code_id: reason, note: note.trim() || null }),
    }),
    document: signed => postForFile(`/api${base}/document${signed ? "?signed=true" : ""}`),
  };
}

/** On the careers site: ask for a link to the portal. */
export function PortalSignIn() {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const [organization, setOrganization] = useState("");
  const [brand, setBrand] = useState<components["schemas"]["PublicOrg"] | null>(null);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    portalApi.organization(slug).then(result => { if (live) { setOrganization(result.name); setBrand(result.brand ?? null); } })
      .catch(() => { if (live) setError("There is no candidate portal at this address."); });
    // Someone already signed in here (sessions last weeks) goes straight to
    // their applications instead of being asked for their email again.
    portalApi.me()
      .then(me => { if (live && me.brand?.slug === slug) navigate("/portal", { replace: true }); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [slug, navigate]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      setSent((await portalApi.requestLink(slug, email)).message);
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <BrandedPage brand={brand} className="portal">
      <p className="muted"><Link to={`/careers/${slug}`}>See open roles{organization ? ` at ${organization}` : ""}</Link></p>
      <h1>Your applications</h1>
      {sent ? (
        <section className="apply" role="status">
          <h2>Check your email</h2>
          <p>{sent}</p>
          <button type="button" className="link" onClick={() => setSent("")}>Use a different address</button>
        </section>
      ) : (
        <form className="apply" aria-label="Get a sign-in link" onSubmit={submit}>
          <p>Enter the email address you applied with{organization ? ` to ${organization}` : ""}. We will send you a link to see your applications, interviews and offers. There is no password.</p>
          <label htmlFor="portal-email">Email</label>
          <input id="portal-email" type="email" required autoComplete="email" value={email} onChange={e => setEmail(e.target.value)} />
          {error && <p className="error" role="alert">{error}</p>}
          <button type="submit" disabled={busy || !email}>{busy ? "Sending…" : "Email me a link"}</button>
        </form>
      )}
    </BrandedPage>
  );
}

/** The link from the email: exchange it for a session, then go to the portal. */
export function PortalLinkExchange() {
  const navigate = useNavigate();
  const [error, setError] = useState("");

  useEffect(() => {
    const token = window.location.hash.replace(/^#/, "");
    // Taken out of the address at once, so it is not left in history or shared by accident.
    window.history.replaceState(null, "", window.location.pathname);
    if (!token) { setError("This link is incomplete. Open it again from your email."); return; }
    portalApi.startSession(token)
      .then(() => navigate("/portal", { replace: true }))
      .catch(caught => setError(errorMessage(caught, "This sign-in link did not work.")));
  }, [navigate]);

  return (
    <div className="careers portal">
      <h1>Your applications</h1>
      {error ? <p role="alert">{error}</p> : <p className="muted">Signing you in…</p>}
    </div>
  );
}

function when(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** What the sections below are given: the current view, and a way to change it. */
type Section = {
  overview: Overview;
  busy: boolean;
  run: (work: () => Promise<Overview>, message?: string) => Promise<boolean>;
  fail: (message: string) => void;
};

type PortalInterview = Overview["interviews"][number];

/** Whether the team may record an interview: asked, answered, and changeable either way. */
function RecordingQuestion({ interview, busy, run }: { interview: PortalInterview } & Pick<Section, "busy" | "run">) {
  const recording = interview.recording;
  const [changing, setChanging] = useState(false);
  if (!recording) return null;
  const answered = recording.granted !== null && recording.granted !== undefined;
  const answer = (granted: boolean) => void run(
    () => portalApi.answerRecording(interview.interview_id, granted),
    granted ? "Thank you. You can change your mind at any time." : "Understood. This interview will not be recorded.",
  ).then(ok => { if (ok) setChanging(false); });
  return <div className="portal-recording" role="group" aria-label={`Recording ${interview.title}`}>
    {answered && !changing ? <p className="muted">
      {recording.granted ? "You agreed to this interview being recorded" : "You asked us not to record this interview"}
      {recording.answered_at ? ` on ${formatDate(recording.answered_at)}` : ""}.{" "}
      {(recording.asked || recording.granted) && <button type="button" className="link" onClick={() => setChanging(true)}>Change my answer</button>}
    </p> : <>
      <strong>May we record this interview?</strong>
      <p>{recording.statement}</p>
      <div className="job-actions">
        {recording.asked && <button type="button" disabled={busy} onClick={() => answer(true)}>Yes, you may record it</button>}
        <button type="button" className="secondary" disabled={busy} onClick={() => answer(false)}>No, please don’t</button>
        {changing && <button type="button" className="link" onClick={() => setChanging(false)}>Keep my answer</button>}
      </div>
    </>}
  </div>;
}

/** A new hire getting ready to start: the first day, the welcome, their own items (0095). */
function PortalWelcome({ overview, busy, run }: Section) {
  const starting = overview.onboarding ?? [];
  if (!starting.length) return null;
  return <>{starting.map(item => (
    <section key={item.onboarding_id} className="apply portal-welcome" aria-label={`Starting as ${item.job_title}`}>
      <h2>Welcome aboard</h2>
      <p className="portal-start">You start as <strong>{item.job_title}</strong>
        {item.start_date ? <> on <strong>{formatDate(`${item.start_date}T00:00:00`)}</strong></> : " soon; we will confirm the date"}.</p>
      {item.welcome_note && <p className="portal-welcome-note">{item.welcome_note}</p>}
      {item.first_day_notes && <div className="portal-first-day"><h3>Your first day</h3><p>{item.first_day_notes}</p></div>}
      {item.tasks.length > 0 && <>
        <h3>Before you start</h3>
        <ul className="portal-tasks">
          {item.tasks.map(task => (
            <li key={task.id} className={task.done ? "done" : ""}>
              <span>{task.done && <><Icon name="check" size={16}/><span className="sr-only">Completed: </span></>}{task.title}{task.due_date && !task.done ? <span className="muted"> · by {formatDate(`${task.due_date}T00:00:00`)}</span> : null}</span>
              {!task.done && <button type="button" className="secondary" disabled={busy}
                onClick={() => void run(() => portalApi.finishOnboardingTask(task.id), "Thank you, that is ticked off.")}>Done</button>}
            </li>
          ))}
        </ul>
      </>}
    </section>
  ))}</>;
}

/** Asking for something that would help at the interview (0094). */
function AdjustmentRequest({ interview, busy, run }: { interview: PortalInterview; busy: boolean; run: Section["run"] }) {
  const [open, setOpen] = useState(false);
  const [kinds, setKinds] = useState<string[]>([]);
  const [note, setNote] = useState("");
  if (!open) {
    return <button type="button" className="link portal-adjust-open" onClick={() => setOpen(true)}>
      {(interview.adjustments ?? []).length ? "Ask for something else" : "Ask for an adjustment"}
    </button>;
  }
  const needsNote = kinds.includes("other") && !note.trim();
  return (
    <form className="portal-withdraw portal-adjust" aria-label={`Adjustments for ${interview.title}`} onSubmit={e => {
      e.preventDefault();
      if (!kinds.length || needsNote) return;
      void run(() => portalApi.askAdjustment(interview.interview_id, kinds, note), "Thank you. The team has been told and will confirm before the interview.")
        .then(ok => { if (ok) { setOpen(false); setKinds([]); setNote(""); } });
    }}>
      <fieldset>
        <legend>What would help you do your best?</legend>
        {ADJUSTMENTS.map(item => (
          <label key={item.kind} className="check inline">
            <input type="checkbox" checked={kinds.includes(item.kind)}
              onChange={() => setKinds(current => current.includes(item.kind) ? current.filter(k => k !== item.kind) : [...current, item.kind])} />
            <span>{item.label}</span>
          </label>
        ))}
      </fieldset>
      <label htmlFor={`adjust-note-${interview.interview_id}`}>{kinds.includes("other") ? "Tell us what you need" : "Anything we should know (optional)"}</label>
      <textarea id={`adjust-note-${interview.interview_id}`} rows={2} maxLength={2000} value={note} onChange={e => setNote(e.target.value)} />
      <p className="hint">Only the people arranging your interview see this.</p>
      <div className="job-actions">
        <button type="submit" className="secondary" disabled={busy || !kinds.length || needsNote}>Send</button>
        <button type="button" className="link" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>
  );
}

/** Upcoming interviews, and the two ways a time can change. */
function PortalInterviews({ overview, busy, run, fail }: Section) {
  const navigate = useNavigate();
  const [asking, setAsking] = useState<string | null>(null);
  const [note, setNote] = useState("");

  if (!overview.interviews.length) return null;
  async function choose(interviewId: string) {
    try {
      const { url } = await portalApi.schedulingLink(interviewId);
      navigate(new URL(url, window.location.origin).pathname);
    } catch (caught) {
      fail(errorMessage(caught, "That time cannot be changed from here."));
    }
  }

  return (
    <section className="apply" aria-label="Upcoming interviews">
      <h2>Upcoming interviews</h2>
      {overview.interviews.map((interview, index, all) => (
        <div key={interview.interview_id} className={`portal-row${interview.loop ? " portal-day-session" : ""}`}>
          {/* Sessions of an interview day sit under the day's name, shown once. */}
          {interview.loop && all.findIndex(row => row.loop?.id === interview.loop!.id) === index && (
            <h3 className="portal-day-heading">{interview.loop.title}</h3>
          )}
          <div>
            <strong>{interview.title}</strong>
            <span className="muted">{interview.job_title} · {when(interview.starts_at)}{interview.ends_at ? ` – ${new Date(interview.ends_at).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}` : ""}{interview.timezone ? ` (${interview.timezone})` : ""}</span>
            {interview.location && <span className="muted">{interview.location}</span>}
            {interview.reschedule_asked_at && <span className="muted">You asked for a different time on {formatDate(interview.reschedule_asked_at)}. We will be in touch.</span>}
            {(interview.panel ?? []).length > 0 && (
              <span className="portal-panel">You will meet {(interview.panel ?? []).map(person =>
                `${person.name ?? "a member of the team"}${person.job_title ? ` (${person.job_title})` : ""}`).join(", ")}.</span>
            )}
            {interview.prep_notes && <span className="portal-prep"><strong>To prepare:</strong> {interview.prep_notes}</span>}
            {(interview.adjustments ?? []).map(item => (
              <span key={item.id} className={`portal-adjustment${item.acknowledged_at ? " done" : ""}`}>
                You asked for: {item.kinds.map(adjustmentLabel).join(", ")}.{" "}
                {item.acknowledged_at ? `The team confirmed${item.response_note ? `: ${item.response_note}` : "."}` : "The team has been told and will confirm."}
              </span>
            ))}
          </div>
          {interview.video_url && <a className="button secondary" href={safeHref(interview.video_url)} target="_blank" rel="noreferrer noopener">Join video call</a>}
          {interview.can_choose_time && (
            <button type="button" className="secondary" disabled={busy} onClick={() => void choose(interview.interview_id)}>Choose another time</button>
          )}
          {!interview.can_choose_time && !interview.reschedule_asked_at && asking !== interview.interview_id && (
            <button type="button" className="link" onClick={() => { setAsking(interview.interview_id); setNote(""); }}>Ask for a different time</button>
          )}
          {asking === interview.interview_id && (
            <form className="portal-withdraw" aria-label={`Ask to move ${interview.title}`} onSubmit={e => {
              e.preventDefault();
              void run(() => portalApi.askReschedule(interview.interview_id, note), "We have passed that on. Nothing has changed yet.")
                .then(ok => { if (ok) setAsking(null); });
            }}>
              <label htmlFor={`move-${interview.interview_id}`}>When would suit you better? (optional)</label>
              <textarea id={`move-${interview.interview_id}`} rows={2} maxLength={2000} value={note} onChange={e => setNote(e.target.value)} />
              <div className="job-actions">
                <button type="submit" className="secondary" disabled={busy}>Send the request</button>
                <button type="button" className="link" onClick={() => setAsking(null)}>Keep this time</button>
              </div>
            </form>
          )}
          <AdjustmentRequest interview={interview} busy={busy} run={run} />
          <RecordingQuestion interview={interview} busy={busy} run={run} />
        </div>
      ))}
    </section>
  );
}

/** Tasks and tests the team sent: what is due, and the way in without the email. */
function PortalAssignments({ overview, busy, fail }: Section) {
  const navigate = useNavigate();
  const assignments = overview.assignments ?? [];
  if (!assignments.length) return null;
  async function open(id: string) {
    try {
      const { url } = await portalApi.assignmentLink(id);
      navigate(new URL(url, window.location.origin).pathname);
    } catch (caught) {
      fail(errorMessage(caught, "That cannot be opened from here."));
    }
  }
  return (
    <section className="apply" aria-label="Assignments">
      <h2>Assignments</h2>
      {assignments.map(item => (
        <div key={item.id} className="portal-row">
          <div>
            <strong>{item.title}</strong>
            <span className="muted">
              {item.job_title} · {item.submitted_at ? `Handed in ${formatDate(item.submitted_at)}`
                : item.can_open ? `Hand in by ${formatDateTime(item.due_at)}`
                : `Was due ${formatDateTime(item.due_at)}. Write to the hiring team if you need more time.`}
            </span>
          </div>
          {item.can_open && <button type="button" disabled={busy} onClick={() => void open(item.id)}>
            Open<span className="sr-only"> {item.title}</span></button>}
        </div>
      ))}
    </section>
  );
}

/** Documents: what the team is waiting for, and what has been sent. */
function PortalDocuments({ overview, busy, run, fail }: Section) {
  const [kind, setKind] = useState("other");
  const [offering, setOffering] = useState(false);

  function send(file: File | undefined, requestId: string | null, chosen: string | null) {
    if (!file) return;
    if (file.size > 25 * 1024 * 1024) { fail("Please keep it under 25MB."); return; }
    void run(() => portalApi.uploadDocument(file, requestId, chosen), `We have ${file.name}. Thank you.`)
      .then(ok => { if (ok) setOffering(false); });
  }

  return (
    <section className="apply" aria-label="Documents">
      <h2>Documents</h2>
      {overview.document_requests.map(ask => (
        <div key={ask.request_id} className="portal-row">
          <div>
            <strong>{ask.label}</strong>
            <span className="muted">
              Asked for on {formatDate(ask.requested_at)}
              {ask.job_title ? ` · ${ask.job_title}` : ""}
              {ask.due_at ? ` · by ${formatDate(ask.due_at)}` : ""}
            </span>
            {ask.note && <span className="muted">{ask.note}</span>}
          </div>
          <label className="button secondary portal-upload">
            {busy ? "Sending…" : "Choose a file"}
            <input type="file" accept=".pdf,.docx,.txt" disabled={busy} aria-label={`Send ${ask.label}`}
              onChange={e => send(e.target.files?.[0], ask.request_id, null)} />
          </label>
        </div>
      ))}
      {!overview.document_requests.length && <p className="muted">Nothing is outstanding.</p>}

      {offering ? (
        <div className="portal-row">
          <div>
            <label htmlFor="portal-kind">What is it?</label>
            <select id="portal-kind" value={kind} onChange={e => setKind(e.target.value)}>
              {DOCUMENT_KINDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
            <span className="muted">PDF, DOCX or plain text.</span>
          </div>
          <label className="button secondary portal-upload">
            {busy ? "Sending…" : "Choose a file"}
            <input type="file" accept=".pdf,.docx,.txt" disabled={busy} aria-label="Send a document"
              onChange={e => send(e.target.files?.[0], null, kind)} />
          </label>
          <button type="button" className="link" onClick={() => setOffering(false)}>Cancel</button>
        </div>
      ) : (
        <p><button type="button" className="link" onClick={() => setOffering(true)}>Send us something else</button></p>
      )}

      {overview.documents.length > 0 && (
        <ul className="side-list portal-sent">
          {overview.documents.map((doc, index) => (
            <li key={index}>{doc.filename}<span className="muted">Sent {formatDate(doc.uploaded_at)}</span></li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Correspondence, and a way to add to it. */
function PortalMessages({ overview, busy, run }: Section) {
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState(false);
  const application = overview.applications[0];

  // can_write only says the server found an application to write about; this
  // view needs the one it would name, which the withdrawal list may not show.
  const writable = overview.can_write && application !== undefined;
  if (!overview.messages.length && !writable) return null;
  return (
    <section className="apply" aria-label="Messages">
      <h2>Messages</h2>
      {!overview.messages.length && <p className="muted">Nothing yet.</p>}
      {overview.messages.map((message, index) => (
        <article key={index} className={`portal-message ${message.direction}`}>
          <p className="muted">{message.direction === "inbound" ? "You" : overview.organization_name} · {when(message.at)}{message.job_title ? ` · ${message.job_title}` : ""}</p>
          <p className="portal-message-body">{message.body}</p>
        </article>
      ))}
      {writable && (open ? (
        <form className="portal-withdraw" aria-label="Write to the hiring team" onSubmit={e => {
          e.preventDefault();
          void run(() => portalApi.sendMessage(application.application_id, draft), "Your message is with the team.")
            .then(ok => { if (ok) { setDraft(""); setOpen(false); } });
        }}>
          <label htmlFor="portal-message">Your message</label>
          <textarea id="portal-message" rows={4} maxLength={5000} required value={draft} onChange={e => setDraft(e.target.value)} />
          <div className="job-actions">
            <button type="submit" disabled={busy || !draft.trim()}>Send</button>
            <button type="button" className="link" onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </form>
      ) : (
        <p><button type="button" className="link" onClick={() => setOpen(true)}>Write to the hiring team</button></p>
      ))}
    </section>
  );
}

/** The candidate's own view. */
export function PortalHome() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [openLetter, setOpenLetter] = useState<string | null>(null);
  const [withdrawing, setWithdrawing] = useState<string | null>(null);
  // Deleting everything is not undone, so it is asked twice.
  const [confirmErase, setConfirmErase] = useState(false);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let live = true;
    portalApi.me().then(result => { if (live) setOverview(result); })
      .catch(caught => {
        if (!live) return;
        if (caught instanceof ApiError && caught.status === 401) setSignedOut(true);
        else setLoadError(errorMessage(caught, "Could not load your applications."));
      });
    return () => { live = false; };
  }, []);

  const source = useMemo(() => (openLetter ? portalLetterSource(openLetter) : null), [openLetter]);

  async function run(work: () => Promise<Overview>, message = "") {
    setBusy(true); setError(""); setNotice("");
    try {
      setOverview(await work());
      setNotice(message);
      return true;
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (signedOut) {
    return <div className="careers portal"><h1>Your applications</h1><p>Your session has ended. Open the careers site and ask for a new sign-in link.</p></div>;
  }
  if (loadError) return <div className="careers portal"><h1>Your applications</h1><p role="alert">{loadError}</p></div>;
  if (!overview) return <p className="centred muted">Loading your applications…</p>;

  if (openLetter && source) {
    return (
      <div className="portal">
        <p className="careers portal-back"><button type="button" className="link" onClick={() => { setOpenLetter(null); void portalApi.me().then(setOverview); }}><Icon name="back" size={16}/>Back to your applications</button></p>
        <OfferSigningView source={source} reach="portal" />
      </div>
    );
  }

  const chosen = overview.withdrawal_reasons.find(r => r.id === reason);
  const openRequests = overview.data_requests.filter(r => !["completed", "refused"].includes(r.status));
  const section: Section = { overview, busy, run, fail: message => { setNotice(""); setError(message); } };

  return (
    <BrandedPage brand={overview.brand} className="portal">
      {!overview.brand && <p className="eyebrow">{overview.organization_name}</p>}
      <h1>{overview.name ? `Hello, ${overview.name.split(" ")[0]}` : "Your applications"}</h1>
      <p className="muted">Signed in as {overview.email} · <button type="button" className="link" onClick={() => void portalApi.signOut().then(() => setSignedOut(true))}>Sign out</button></p>
      {notice && <p role="status" className="calendar-notice">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {overview.offers.some(o => o.status === "sent") && (
        <section className="apply portal-offers" aria-label="Offers">
          <h2>Offers waiting for you</h2>
          {overview.offers.filter(o => o.status === "sent").map(offer => (
            <div key={offer.letter_id} className="portal-row">
              <div><strong>{offer.job_title}</strong><span className="muted">Sent {when(offer.sent_at)} · answer by {when(offer.expires_at)}</span></div>
              <button type="button" onClick={() => setOpenLetter(offer.letter_id)}>Read and sign</button>
            </div>
          ))}
        </section>
      )}

      <section className="apply" aria-label="Applications">
        <h2>Applications</h2>
        {overview.applications.length === 0 && <p className="muted">No applications.</p>}
        {overview.applications.map(application => (
          <div key={application.application_id} className="portal-row">
            <div>
              <strong>{application.job_title}</strong>
              <span className="muted">Applied {formatDate(application.applied_at)}</span>
            </div>
            {!application.stage_label && <span className={`portal-status ${application.status.toLowerCase().replace(/\s+/g, "-")}`}>{application.status}</span>}
            <PortalStage application={application} />
            {application.can_withdraw && withdrawing !== application.application_id && (
              <button type="button" className="link" onClick={() => { setWithdrawing(application.application_id); setReason(""); setNote(""); }}>Withdraw</button>
            )}
            {withdrawing === application.application_id && (
              <form className="portal-withdraw" aria-label={`Withdraw from ${application.job_title}`} onSubmit={e => {
                e.preventDefault();
                void run(() => portalApi.withdraw(application.application_id, reason, note), "Your application has been withdrawn.")
                  .then(ok => { if (ok) setWithdrawing(null); });
              }}>
                <label htmlFor={`withdraw-reason-${application.application_id}`}>Why are you withdrawing?</label>
                <select id={`withdraw-reason-${application.application_id}`} required value={reason} onChange={e => setReason(e.target.value)}>
                  <option value="">Choose one…</option>
                  {overview.withdrawal_reasons.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
                </select>
                <label htmlFor={`withdraw-note-${application.application_id}`}>Anything to add{chosen?.requires_note ? "" : " (optional)"}</label>
                <textarea id={`withdraw-note-${application.application_id}`} rows={2} maxLength={2000} required={chosen?.requires_note} value={note} onChange={e => setNote(e.target.value)} />
                <div className="job-actions">
                  <button type="submit" className="secondary" disabled={busy || !reason}>Withdraw application</button>
                  <button type="button" className="link" onClick={() => setWithdrawing(null)}>Keep it</button>
                </div>
              </form>
            )}
          </div>
        ))}
      </section>

      <PortalWelcome {...section} />
      <PortalInterviews {...section} />
      <PortalAssignments {...section} />
      <PortalDocuments {...section} />
      <PortalReferences />
      <PortalMessages {...section} />

      {overview.offers.some(o => o.status !== "sent") && (
        <section className="apply" aria-label="Past offers">
          <h2>Offers</h2>
          {overview.offers.filter(o => o.status !== "sent").map(offer => (
            <div key={offer.letter_id} className="portal-row">
              <div><strong>{offer.job_title}</strong><span className="muted">{offer.status === "signed" && offer.signed_at ? `Signed ${when(offer.signed_at)}` : offer.declined_at ? `Declined ${when(offer.declined_at)}` : ""}</span></div>
              <button type="button" className="secondary" onClick={() => setOpenLetter(offer.letter_id)}>View</button>
            </div>
          ))}
        </section>
      )}

      <section className="apply" aria-label="Your data">
        <h2>Your data</h2>
        <label className="check">
          <input type="checkbox" checked={overview.keep_on_file} disabled={busy}
            onChange={e => void run(() => portalApi.keepOnFile(e.target.checked), e.target.checked ? "We will keep you in mind for other roles." : "We will not keep you on file for other roles.")} />
          <span>Keep me on file for other roles</span>
        </label>
        <div className="job-actions">
          <button type="button" className="secondary" disabled={busy || openRequests.some(r => r.kind === "access")}
            onClick={() => void run(() => portalApi.requestData("access"), "We have your request for a copy of your data.")}>Request a copy of my data</button>
          <button type="button" className="secondary" disabled={busy || confirmErase || openRequests.some(r => r.kind === "erasure")}
            onClick={() => setConfirmErase(true)}>Ask us to delete my data</button>
        </div>
        {confirmErase && (
          <div className="portal-withdraw" role="group" aria-label="Confirm deleting your data">
            <p>This asks us to delete everything we hold about you, including your applications. Once it is done, it cannot be undone.</p>
            <div className="job-actions">
              <button type="button" className="secondary" disabled={busy}
                onClick={() => void run(() => portalApi.requestData("erasure"), "We have your request to delete your data.").then(() => setConfirmErase(false))}>Yes, delete my data</button>
              <button type="button" className="link" disabled={busy} onClick={() => setConfirmErase(false)}>Keep my data</button>
            </div>
          </div>
        )}
        {openRequests.map((r, index) => (
          <p key={index} className="muted">{r.kind === "access" ? "Copy of your data" : "Deleting your data"}: requested {formatDate(r.received_at)}, due by {formatDate(r.due_at)}.</p>
        ))}
      </section>
    </BrandedPage>
  );
}

/** On a candidate's profile: documents asked of them, and what arrived. */
/** Whether the email that told the candidate about a request has gone. */
export function noticeText(row: Pick<DocumentRequestRow, "notice_status" | "notice_sent_at">): string {
  switch (row.notice_status) {
    case "sent":
      return row.notice_sent_at
        ? `Emailed ${new Date(row.notice_sent_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`
        : "Emailed";
    case "queued":
    case "sending":
      return "Email waiting to send";
    case "failed":
      return "The email could not be sent";
    case "expired":
      return "The email was not sent in time";
    default:
      // No email was written: the candidate has no address, or this site has
      // none for the link to open. Either way the request waits in their portal.
      return "Not emailed: it waits in their portal";
  }
}

/** Documents the team has asked the candidate for. Embedded, it is one part of
 * the profile's Documents card rather than a card of its own. */
export function DocumentRequestsCard({ candidateId, embedded = false, canAsk = true }: { candidateId: string; embedded?: boolean; canAsk?: boolean }) {
  const [rows, setRows] = useState<DocumentRequestRow[] | null>(null);
  const [hidden, setHidden] = useState(false);
  const [kind, setKind] = useState("right_to_work");
  const [label, setLabel] = useState("");
  const [note, setNote] = useState("");
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState("");
  // Why mail cannot leave this workspace yet, if it cannot; until it can, emails wait.
  const [mailProblem, setMailProblem] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    documentRequests.list(candidateId).then(result => { if (live) setRows(result); })
      .catch(() => { if (live) setHidden(true); });
    request<{ backend: string; ready?: boolean; problem?: string | null }>("/email-status")
      .then(status => { if (live) setMailProblem(status.problem ?? (status.backend === "disabled" ? "Email is not set up on this workspace yet." : null)); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [candidateId]);

  if (hidden || !rows) return null;
  const open = rows.filter(row => !row.fulfilled_at && !row.cancelled_at);
  const arrived = rows.filter(row => row.fulfilled_at);

  return (
    <section className={embedded ? "documents-asked" : "card side-card"} aria-label="Documents asked for">
      {embedded ? <h3>Asked for</h3> : <h2>Documents asked for</h2>}
      {!open.length && !arrived.length && <p className="muted">Nothing asked for.</p>}
      {open.length > 0 && (
        <ul className="side-list">
          {open.map(row => (
            <li key={row.id}>
              {row.label}
              <span className="muted">
                Asked {formatDate(row.requested_at)}
                {row.requested_by_name ? ` by ${row.requested_by_name}` : ""}
                {row.due_at ? ` · due ${formatDate(row.due_at)}` : ""}
              </span>
              <button type="button" className="link request-stop" onClick={() => {
                void documentRequests.cancel(candidateId, row.id).then(setRows)
                  .catch(caught => setMessage(errorMessage(caught, "Could not withdraw that.")));
              }}>Stop asking</button>
              <span className={row.notice_status === "failed" || row.notice_status === "expired" ? "request-notice problem" : "request-notice"}>
                {noticeText(row)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {arrived.length > 0 && (
        <ul className="side-list">
          {arrived.map(row => (
            <li key={row.id}>
              {row.label}
              <span className="muted">Sent {formatDate(row.fulfilled_at!)}{row.filename ? ` · ${row.filename}` : ""}</span>
            </li>
          ))}
        </ul>
      )}
      {asking ? (
        <form className="ask-document" onSubmit={event => {
          event.preventDefault();
          const named = label.trim() || (DOCUMENT_KINDS.find(([value]) => value === kind)?.[1] ?? "Document");
          void documentRequests.create(candidateId, kind, named, note)
            .then(result => {
              setRows(result); setAsking(false); setLabel(""); setNote("");
              // The newest request comes first.
              const emailed = !!result[0]?.notice_status;
              setMessage(emailed
                ? mailProblem
                  ? "Saved. The email to them waits until email is set up; they can also see it in their portal."
                  : "We have emailed them a link to their portal to send it."
                : mailProblem
                  ? `Saved, but not emailed. ${mailProblem} They will see it next time they open their portal.`
                  : "They have no email address on file, so they will see it next time they open their portal.");
            })
            .catch(caught => setMessage(errorMessage(caught, "Could not ask for that.")));
        }}>
          <label htmlFor="ask-kind">What to ask for</label>
          <select id="ask-kind" value={kind} onChange={e => setKind(e.target.value)}>
            {DOCUMENT_KINDS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
          <label htmlFor="ask-label">What the candidate sees it called</label>
          <input id="ask-label" maxLength={200} value={label} placeholder={DOCUMENT_KINDS.find(([value]) => value === kind)?.[1]} onChange={e => setLabel(e.target.value)} />
          <label htmlFor="ask-note">Anything they should know (optional)</label>
          <textarea id="ask-note" rows={3} maxLength={1000} value={note} onChange={e => setNote(e.target.value)} />
          <div className="ask-document-actions">
            <button type="submit">Ask for it</button>
            <button type="button" className="link" onClick={() => setAsking(false)}>Cancel</button>
          </div>
        </form>
      ) : canAsk && (
        <p><button type="button" className="link" onClick={() => { setAsking(true); setMessage(""); }}>Ask for a document</button></p>
      )}
      {message && <p className="hint" role="status">{message}</p>}
      {mailProblem && open.some(row => row.notice_status === "queued") && (
        <p className="hint"><SettingPointer text={mailProblem} /></p>
      )}
    </section>
  );
}

/** On a candidate's profile: a portal link for the team to share. */
export function PortalLinkButton({ candidateId }: { candidateId: string }) {
  const [link, setLink] = useState<PortalLink | null>(null);
  const [emailed, setEmailed] = useState<{ email: string; expires_at: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function email() {
    setBusy(true); setError("");
    try {
      setEmailed(await portalApi.emailTeamLink(candidateId));
    } catch (caught) {
      setError(errorMessage(caught, "Could not email a portal link."));
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    setBusy(true); setError("");
    try {
      const result = await portalApi.teamLink(candidateId);
      setLink({ ...result, url: new URL(result.url, window.location.origin).href });
    } catch (caught) {
      setError(errorMessage(caught, "Could not create a portal link."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="portal-link">
      {!emailed && <button type="button" className="secondary" disabled={busy} onClick={() => void email()}>Email portal link</button>}
      {emailed && (
        <p role="status" className="calendar-notice">
          Emailed a sign-in link to {emailed.email}. It works once, until {formatDateTime(emailed.expires_at)}.
        </p>
      )}
      {!link && <button type="button" className="secondary" disabled={busy} onClick={() => void create()}>Candidate portal link</button>}
      {link && (
        <p role="status" className="calendar-notice">
          Share this with {link.email}. It works once, until {formatDateTime(link.expires_at)}.
          <br /><code className="signing-link">{link.url}</code>{" "}
          <button type="button" className="link" onClick={() => void navigator.clipboard?.writeText(link.url)}>Copy link</button>
        </p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/**
 * Where an open application stands, in the organization's words for
 * candidates (migration 0096): the steps of this job's process, what happens
 * at the current one, how long it usually takes, and what comes next.
 */
export function PortalStage({ application, today = new Date() }: {
  application: Overview["applications"][number];
  today?: Date;
}) {
  if (!application.stage_label) return null;
  const steps = application.steps ?? [];
  const at = steps.indexOf(application.step_now ?? application.stage_label);
  const next = at >= 0 ? steps[at + 1] : undefined;
  const days = application.stage_since
    ? Math.floor((today.getTime() - new Date(application.stage_since).getTime()) / 86_400_000)
    : null;
  const typical = application.typical_days;
  const wait = days == null ? null
    : typical != null && days > typical
      ? "This is taking longer than usual. The team has not forgotten you."
      : typical != null
        ? `Here since ${formatDate(application.stage_since!)}. This usually takes about ${typical} day${typical === 1 ? "" : "s"}.`
        : `Here since ${formatDate(application.stage_since!)}.`;
  return (
    <div className="portal-stage">
      {steps.length > 1 && (
        <ol className="portal-steps" aria-label={`Steps for ${application.job_title}`}>
          {steps.map((label, index) => (
            <li key={label} className={index < at ? "done" : index === at ? "current" : ""}
              aria-current={index === at ? "step" : undefined}>{label}</li>
          ))}
        </ol>
      )}
      <p><strong>Now: {application.stage_label}.</strong>{application.stage_explanation ? ` ${application.stage_explanation}` : ""}</p>
      {(wait || next) && <p className="muted">{wait}{wait && next ? " " : ""}{next ? `Next: ${next}.` : ""}</p>}
    </div>
  );
}

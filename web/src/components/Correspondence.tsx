/**
 * Writing to a candidate from their profile.
 *
 * Templates come in the order they are likely wanted: those for the stage the
 * candidate is at, then your own, then the shared ones. Snippets drop a few
 * sentences in. Nothing is sent with a {{placeholder}} still in it. A message
 * can go later, at a time in the candidate's own timezone, and with the
 * organization's quiet hours on, one written late waits for their morning
 * unless sent anyway. Until a message goes, it can be cancelled (0097).
 */

import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, request, type MessageRow } from "../api/client";
import { communicationApi, orderedTemplates, theirTime, type ComposerTemplate, type SendTime, type SnippetRow } from "../api/communication";
import { useAuth } from "../auth";
import { zoneName } from "../api/scheduling";
import { formatDateTime } from "../dates";
import { useOrganizationName } from "../organization";
import { fillTemplate, unfilledPlaceholders } from "../templates";
import { SettingPointer } from "./SettingPointer";
import { Icon } from "./ui";

type MailStatus = { backend: string; incoming: string; ready?: boolean; problem?: string | null };

export function CorrespondenceSection({
  candidateId,
  messages,
  defaultTo,
  onSent,
  about,
  stageKind,
  canSend = false,
}: {
  candidateId: string;
  messages: MessageRow[] | null;
  defaultTo: string;
  onSent: () => Promise<void>;
  /** What a template's placeholders stand for here; the organization and sender are looked up. */
  about: { candidate_first_name: string; candidate_name: string; job_title: string };
  /** The kind of stage the candidate is at, to offer that stage's templates first. */
  stageKind?: string | null;
  canSend?: boolean;
}) {
  const organization = useOrganizationName();
  const { identity } = useAuth();
  const sender = identity?.full_name ?? "";
  const filled = (text: string) => fillTemplate(text, {
    ...about, organization_name: organization, sender_name: sender, sender_first_name: sender.split(/\s+/)[0] ?? "",
  });
  const [to, setTo] = useState(defaultTo);
  const [mailStatus, setMailStatus] = useState<MailStatus | null>(null);
  const [templates, setTemplates] = useState<ComposerTemplate[]>([]);
  const [snippets, setSnippets] = useState<SnippetRow[]>([]);
  const [timing, setTiming] = useState<SendTime | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [later, setLater] = useState(false);
  const [laterAt, setLaterAt] = useState("");
  const [sendNow, setSendNow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [acting, setActing] = useState<string | null>(null);
  // The conversation comes first; the compose form opens only when asked for.
  const [composing, setComposing] = useState(false);

  useEffect(() => {
    setTo((current) => current || defaultTo);
  }, [defaultTo]);

  useEffect(() => {
    let live = true;
    request<MailStatus>("/email-status").then((value) => { if (live) setMailStatus(value); })
      .catch(() => { if (live) setMailStatus(null); });
    communicationApi.templates().then((value) => { if (live) setTemplates(value); })
      .catch(() => { if (live) setTemplates([]); });
    communicationApi.snippets().then((value) => { if (live) setSnippets(value); })
      .catch(() => { if (live) setSnippets([]); });
    return () => { live = false; };
  }, [candidateId]);

  // When a message written now would go: asked again each time the form opens.
  useEffect(() => {
    if (!composing) return;
    let live = true;
    communicationApi.sendTime(candidateId).then((value) => { if (live) setTiming(value); })
      .catch(() => { if (live) setTiming(null); });
    return () => { live = false; };
  }, [candidateId, composing]);

  async function act(messageId: string, work: () => Promise<unknown>, fallback: string) {
    setActing(messageId);
    setError(null);
    try {
      await work();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : fallback);
    } finally {
      // Refresh either way: a refused retry or cancel usually means the status moved on.
      await onSent();
      setActing(null);
    }
  }

  const left = unfilledPlaceholders(subject, body);
  const held = !later && !sendNow && timing?.would_send_at ? timing.would_send_at : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSend || !to.trim() || !body.trim() || left.length || (later && !laterAt)) return;
    setBusy(true);
    setError(null);
    try {
      await api.sendMessage(candidateId, {
        to: [to.trim()],
        subject: subject.trim() || null,
        body_text: body.trim(),
        send_at_local: later ? laterAt : null,
        send_now: !later && sendNow,
      });
      setSubject("");
      setBody("");
      setLater(false);
      setLaterAt("");
      setSendNow(false);
      setComposing(false);
      await onSent();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That message did not send.");
    } finally {
      setBusy(false);
    }
  }

  const ordered = orderedTemplates(templates, stageKind);
  const groups: [string, ComposerTemplate[]][] = [
    ["For this stage", ordered.filter((t) => stageKind && t.stage_kind === stageKind)],
    ["Yours", ordered.filter((t) => t.personal && !(stageKind && t.stage_kind === stageKind))],
    ["Shared", ordered.filter((t) => !t.personal && !(stageKind && t.stage_kind === stageKind))],
  ];

  return (
    <section className="card notes-card">
      <div className="section-head">
        <div>
          <h2>Correspondence</h2>
          <p className={mailStatus?.problem ? "setup-warning" : "muted parse-note"}>
            {mailStatus?.problem ? <SettingPointer text={mailStatus.problem} />
              : mailStatus?.backend === "disabled" ? "Email delivery is disabled. Messages stay queued."
              : mailStatus?.backend === "smtp" ? "Email delivery is enabled. Check each message's delivery status."
              : "Email delivery status is unavailable."}
            {mailStatus?.incoming === "imap" && " Incoming replies are checked by the mail worker."}
          </p>
        </div>
        <div className="section-head-actions">
          <button type="button" className="link" disabled={busy} onClick={async () => {
            setBusy(true); try { await onSent(); } finally { setBusy(false); }
          }}>Refresh messages</button>
          {canSend && !composing && <button type="button" onClick={() => setComposing(true)}><Icon name="plus" size={16}/>New message</button>}
        </div>
      </div>

      {canSend && composing && <form className="note-form compose-form" onSubmit={submit} aria-label="Compose an email">
        {(!!templates.length || !!snippets.length) && <div className="compose-helpers">
          {!!templates.length && <label>Use an email template<select value="" onChange={(event) => {
            const template = templates.find((t) => t.id === event.target.value);
            if (template) { setSubject(filled(template.subject)); setBody(filled(template.body_md)); }
          }}>
            <option value="">Choose a template</option>
            {groups.filter(([, rows]) => rows.length).map(([label, rows]) => (
              <optgroup key={label} label={label}>{rows.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</optgroup>
            ))}
          </select></label>}
          {!!snippets.length && <label>Insert a snippet<select value="" onChange={(event) => {
            const snippet = snippets.find((s) => s.id === event.target.value);
            if (snippet) setBody((text) => (text.trim() ? `${text.trimEnd()}\n\n${filled(snippet.body)}` : filled(snippet.body)));
          }}>
            <option value="">Choose a snippet</option>
            {snippets.map((s) => <option key={s.id} value={s.id}>{s.name}{s.shared ? "" : " (yours)"}</option>)}
          </select></label>}
        </div>}
        <label htmlFor="msg-to">To</label>
        <input id="msg-to" type="email" required value={to} onChange={(event) => setTo(event.target.value)} />
        <label htmlFor="msg-subject">Subject (optional)</label>
        <input id="msg-subject" value={subject} onChange={(event) => setSubject(event.target.value)} />
        <textarea aria-label="Message" placeholder="Write to the candidate…" value={body} onChange={(event) => setBody(event.target.value)} />
        {left.length > 0 && <p className="setup-warning" role="status">
          Fill in or remove {left.map((name) => `{{${name}}}`).join(", ")} before sending: there is nothing to put there for this person.
        </p>}
        <fieldset className="send-when">
          <legend className="sr-only">When to send</legend>
          <label className="check inline"><input type="radio" name="when" checked={!later} onChange={() => setLater(false)} /><span>Send now</span></label>
          <label className="check inline"><input type="radio" name="when" checked={later} onChange={() => setLater(true)} /><span>Send later</span></label>
          {later && <label className="send-later">At, their time{timing ? ` (${zoneName(timing.timezone)})` : ""}
            <input type="datetime-local" required value={laterAt} onChange={(event) => setLaterAt(event.target.value)} />
          </label>}
        </fieldset>
        {timing && !later && timing.would_send_at && <div className="quiet-note" role="status">
          <p>It is {theirTime(timing.local_now, timing.timezone)} for them ({zoneName(timing.timezone)}), inside quiet hours.
            {held ? ` This will go ${theirTime(held, timing.timezone)} their time.` : " It will go straight away."}</p>
          <label className="check inline"><input type="checkbox" checked={sendNow} onChange={(event) => setSendNow(event.target.checked)} />
            <span>Send it straight away instead</span></label>
        </div>}
        <div className="note-form-actions">
          <button type="button" className="secondary" disabled={busy} onClick={() => setComposing(false)}>Cancel</button>
          <button type="submit" disabled={busy || !to.trim() || !body.trim() || left.length > 0 || (later && !laterAt)}>
            {busy ? "Sending…" : later || held ? "Schedule" : "Send"}
          </button>
        </div>
      </form>}
      {error && <p className="error">{error}</p>}

      {messages === null && <p className="muted">Loading messages…</p>}
      {messages !== null && messages.length === 0 && !composing && <p className="muted">{canSend ? "No messages yet. Use “New message” to write to them." : "No messages yet. You can read correspondence but cannot send messages for this candidate."}</p>}
      <ul className="note-list">
        {(messages ?? []).map((message) => {
          const waiting = message.direction === "outbound" && message.status === "queued" && !message.cancelled_at && message.send_after;
          return (
            <li key={message.id} className={`note message-item${message.cancelled_at ? " cancelled" : ""}`}>
              <div className="note-meta">
                <strong>{message.direction === "outbound" ? message.sent_by_name ?? message.from_address : message.from_address}</strong>
                <span className="muted">
                  {" "}
                  {message.direction === "outbound" ? ` to ${message.to_addresses.join(", ")}` : " (received)"}
                  {" · "}
                  {formatDateTime(message.sent_at ?? message.created_at)}
                  {" · "}
                  {message.cancelled_at ? "cancelled, not sent" : waiting ? "scheduled" : message.status}
                </span>
              </div>
              {waiting && <p className="scheduled-note">
                Goes {formatDateTime(message.send_after!)}, your time.{" "}
                {canSend && <button type="button" className="link" disabled={acting === message.id}
                  onClick={() => void act(message.id, () => communicationApi.cancel(candidateId, message.id), "That message could not be cancelled.")}>
                  {acting === message.id ? "Cancelling…" : "Cancel it"}
                </button>}
              </p>}
              {message.direction === "outbound" && message.status === "failed" && (
                <p className="error">
                  Not delivered{message.failed_reason ? `: ${message.failed_reason}` : "."}{" "}
                  {canSend && mailStatus?.backend !== "disabled" && (
                    <button type="button" className="link" disabled={acting === message.id}
                      onClick={() => void act(message.id, () => api.retryMessage(candidateId, message.id), "That message could not be sent again.")}>
                      {acting === message.id ? "Retrying…" : "Retry sending"}
                    </button>
                  )}
                </p>
              )}
              {message.subject && <p className="message-subject">{message.subject}</p>}
              <p>{message.body_text}</p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

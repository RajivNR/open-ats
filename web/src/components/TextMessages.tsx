/**
 * Texts with a candidate, by SMS or WhatsApp (migration 0121).
 *
 * Nobody is texted without having said they may be: the form's tick, or the
 * team recording a yes given another way. A reply of STOP withdraws it.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

type Texts = components["schemas"]["CandidateTexts"];
type Channel = components["schemas"]["NewText"]["channel"];

export const textsApi = {
  load: (candidateId: string) => request<Texts>(`/candidates/${candidateId}/texts`),
  send: (candidateId: string, channel: Channel, body: string) =>
    request<Texts>(`/candidates/${candidateId}/texts`, { method: "POST", body: JSON.stringify({ channel, body }) }),
  consent: (candidateId: string, granted: boolean, how: string) =>
    request<Texts>(`/candidates/${candidateId}/texts/consent`, { method: "POST", body: JSON.stringify({ granted, how }) }),
};

const STATUS: Record<string, string> = { queued: "Sending…", sending: "Sending…", sent: "Sent", failed: "Not sent", received: "" };
const when = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

export function TextMessages({ candidateId }: { candidateId: string }) {
  const [texts, setTexts] = useState<Texts | null>(null);
  const [channel, setChannel] = useState<Channel>("whatsapp");
  const [body, setBody] = useState("");
  const [recording, setRecording] = useState(false);
  const [how, setHow] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => textsApi.load(candidateId).then((found) => {
    // An older server, or anything unexpected, means no panel rather than a broken page.
    if (!found || !Array.isArray(found.messages)) { setTexts(null); return; }
    setTexts(found);
    setChannel((current) => (current === "whatsapp" && !found.whatsapp ? "sms" : current === "sms" && !found.sms ? "whatsapp" : current));
  }), [candidateId]);
  useEffect(() => { load().catch(() => setTexts(null)); }, [load]);

  async function run(work: () => Promise<Texts>) {
    setBusy(true); setError("");
    try { setTexts(await work()); return true; }
    catch (caught) { setError(errorMessage(caught, "That did not work.")); return false; }
    finally { setBusy(false); }
  }

  // Not set up for this organization: say nothing rather than offer what cannot work.
  if (!texts || (!texts.sms && !texts.whatsapp && !texts.messages.length)) return null;
  const agreed = !!texts.consent?.granted;

  function send(event: FormEvent) {
    event.preventDefault();
    void run(() => textsApi.send(candidateId, channel, body.trim())).then((ok) => ok && setBody(""));
  }

  return <section className="card notes-card text-messages" aria-labelledby="texts-title">
    <h2 id="texts-title">Text messages</h2>
    <p className="muted">
      {texts.phone ? <>To {texts.phone}. </> : <>No phone number on this profile. </>}
      {texts.consent
        ? texts.consent.granted
          ? `Agreed to texts (${texts.consent.captured_via}, ${new Date(texts.consent.occurred_at).toLocaleDateString()}).`
          : `Asked not to be texted (${texts.consent.captured_via}, ${new Date(texts.consent.occurred_at).toLocaleDateString()}).`
        : "Has not agreed to be texted."}
    </p>

    {texts.messages.length > 0 && <ol className="text-thread">{texts.messages.map((message) =>
      <li key={message.id} className={message.direction === "in" ? "text-in" : "text-out"}>
        <p>{message.body}</p>
        <small className="muted">
          {message.direction === "in" ? "Candidate" : message.sent_by_name ?? "Team"} · {message.channel === "whatsapp" ? "WhatsApp" : "SMS"} · {when(message.created_at)}
          {message.direction === "out" && ` · ${STATUS[message.status]}`}{message.as_template ? " · as the approved template" : ""}
        </small>
        {message.status === "failed" && message.error && <p className="error">{message.error}</p>}
      </li>)}</ol>}

    {agreed && texts.phone
      ? <form onSubmit={send} aria-label="Send a text">
          {texts.sms && texts.whatsapp && <fieldset className="choice-row"><legend>Send by</legend>
            <label className="check"><input type="radio" name={`text-channel-${candidateId}`} checked={channel === "whatsapp"} onChange={() => setChannel("whatsapp")} />WhatsApp</label>
            <label className="check"><input type="radio" name={`text-channel-${candidateId}`} checked={channel === "sms"} onChange={() => setChannel("sms")} />SMS</label>
          </fieldset>}
          <label htmlFor={`text-body-${candidateId}`}>Message</label>
          <textarea id={`text-body-${candidateId}`} rows={3} maxLength={1600} required value={body} onChange={(event) => setBody(event.target.value)} />
          <p className="form-hint">{channel === "whatsapp" ? "If they have not written in the last 24 hours, WhatsApp sends this inside your approved template." : `${body.length} characters; long texts arrive in parts.`}</p>
          <button type="submit" disabled={busy || !body.trim()}>{busy ? "Sending…" : `Send ${channel === "whatsapp" ? "WhatsApp" : "SMS"}`}</button>
        </form>
      : recording
        ? <form onSubmit={(event) => { event.preventDefault(); void run(() => textsApi.consent(candidateId, true, how.trim())).then((ok) => ok && setRecording(false)); }} aria-label="Record agreement to texts">
            <label htmlFor={`text-how-${candidateId}`}>How did they agree?</label>
            <input id={`text-how-${candidateId}`} required minLength={3} maxLength={300} value={how} onChange={(event) => setHow(event.target.value)} placeholder="Asked on our phone call, 8 November" />
            <div className="entry-actions">
              <button type="submit" disabled={busy || how.trim().length < 3}>Record their agreement</button>
              <button type="button" className="secondary" onClick={() => setRecording(false)}>Cancel</button>
            </div>
          </form>
        : texts.phone && <button type="button" className="secondary" onClick={() => setRecording(true)}>They agreed to texts…</button>}
    {agreed && <button type="button" className="link" disabled={busy}
      onClick={() => void run(() => textsApi.consent(candidateId, false, "Asked the team to stop"))}>They asked us to stop texting</button>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

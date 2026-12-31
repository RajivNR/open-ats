/**
 * "Draft with AI" (migration 0129): a draft for a person to read and change.
 * Shown only where the server allows it and the assistant is approved in the
 * AI register. Nothing is sent or saved by the model.
 */

import { useEffect, useState } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";

type Purpose = components["schemas"]["AssistRequest"]["purpose"];
type Request = components["schemas"]["AssistRequest"];

let available: Promise<Purpose[]> | null = null;
function purposes(): Promise<Purpose[]> {
  available ??= request<{ purposes: Purpose[] }>("/ai/assist").then((found) => found?.purposes ?? []).catch(() => []);
  return available;
}
export function resetAiAssist() { available = null; }

const LABEL: Record<Purpose, string> = {
  job_description: "Draft the description with AI",
  candidate_email: "Draft an email with AI",
  interview_brief: "Brief me with AI",
  notes_summary: "Summarize the notes with AI",
};

export function AiAssist({ ask, onUse, useLabel = "Use this draft" }: {
  ask: Omit<Request, "instructions">;
  onUse?: (text: string) => void;
  useLabel?: string;
}) {
  const [allowed, setAllowed] = useState(false);
  const [open, setOpen] = useState(false);
  const [instructions, setInstructions] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  useEffect(() => { let live = true; void purposes().then((list) => { if (live) setAllowed(list.includes(ask.purpose)); }); return () => { live = false; }; }, [ask.purpose]);
  if (!allowed) return null;

  async function run() {
    setBusy(true); setError(""); setCopied(false);
    try {
      const made = await request<{ text: string }>("/ai/assist", { method: "POST", body: JSON.stringify({ ...ask, instructions: instructions.trim() || null }) });
      setDraft(made.text);
    } catch (caught) { setError(errorMessage(caught, "No draft this time. Try again, or write it yourself.")); }
    finally { setBusy(false); }
  }

  if (!open) return <button type="button" className="secondary ai-assist-open" onClick={() => setOpen(true)}>{LABEL[ask.purpose]}</button>;
  return <section className="ai-assist" aria-label={LABEL[ask.purpose]}>
    <label htmlFor={`ai-ask-${ask.purpose}`}>Anything to add? (optional)</label>
    <input id={`ai-ask-${ask.purpose}`} maxLength={500} value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder="Keep it short; mention hybrid work" />
    <div className="entry-actions">
      <button type="button" disabled={busy} onClick={() => void run()}>{busy ? "Drafting…" : draft ? "Try again" : "Draft it"}</button>
      <button type="button" className="link" onClick={() => { setOpen(false); setDraft(""); }}>Close</button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {draft && <>
      <p className="hint">Written by AI from the facts in openATS. Read it, correct it, and decide whether to use it.</p>
      <textarea aria-label="AI draft" rows={8} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <div className="entry-actions">
        {onUse && <button type="button" onClick={() => { onUse(draft); setOpen(false); setDraft(""); }}>{useLabel}</button>}
        <button type="button" className="secondary" onClick={() => {
          void navigator.clipboard?.writeText(draft).then(() => setCopied(true)).catch(() => setCopied(false));
        }}>{copied ? "Copied" : "Copy"}</button>
      </div>
    </>}
  </section>;
}

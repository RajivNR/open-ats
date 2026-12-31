/**
 * What a person writes candidates with (migration 0097): their own email
 * templates and snippets, under Account, and, for administrators under
 * Settings, the snippets everyone shares and the organization's quiet hours.
 */

import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { communicationApi, type MessageSettings, type MyTemplate, type Placeholder, type SnippetRow } from "../api/communication";
import { ConfirmRemove } from "./ui";

export const STAGE_LABELS: Record<string, string> = {
  lead: "Lead", applied: "Applied", review: "Review", screen: "Screening", assessment: "Assessment",
  interview: "Interview", offer: "Offer", hired: "Hired",
};
const PURPOSES: Record<string, string> = {
  acknowledgement: "Acknowledgement", rejection: "Rejection", interview_invite: "Interview invite", offer: "Offer",
  nudge: "Nudge", ai_disclosure: "AI disclosure", other: "Other",
};

type Template = MyTemplate & { id: string };
const blank: MyTemplate = { name: "", subject: "", body_md: "", kind: "other", stage_kind: null };

export function MyTemplatesPanel() {
  const [templates, setTemplates] = useState<Template[] | null>(null);
  const [placeholders, setPlaceholders] = useState<Placeholder[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<MyTemplate>(blank);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const load = () => communicationApi.templates()
    .then((rows) => setTemplates(rows.filter((t) => t.personal).map((t) => ({
      id: t.id, name: t.name, subject: t.subject, body_md: t.body_md, kind: t.kind as MyTemplate["kind"],
      stage_kind: t.stage_kind as MyTemplate["stage_kind"],
    }))))
    .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load your templates."), error: true }));
  useEffect(() => {
    void load();
    communicationApi.placeholders().then(setPlaceholders).catch(() => setPlaceholders([]));
  }, []);

  const open = (id: string | null, from: MyTemplate) => { setEditing(id ?? "new"); setDraft(from); setMessage(null); };
  async function save() {
    try {
      if (editing === "new") await communicationApi.createTemplate(draft);
      else if (editing) await communicationApi.changeTemplate(editing, draft);
      setEditing(null);
      setMessage({ text: "Saved.", error: false });
      await load();
    } catch (caught) {
      setMessage({ text: errorMessage(caught, "That did not save."), error: true });
    }
  }

  return (
    <section className="card notes-card my-templates" aria-labelledby="my-templates-title">
      <div className="settings-list-head">
        <div>
          <h2 id="my-templates-title">Your email templates</h2>
          <p className="section-intro">Only you see these. They sit beside the shared ones in the composer, and a template for a stage is offered first when a candidate is at it.</p>
        </div>
        {editing !== "new" && <button type="button" onClick={() => open(null, blank)}>New template</button>}
      </div>
      {editing && (
        <form className="template-editor" onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <div className="pair">
            <div><label htmlFor="my-template-name">Name</label>
              <input id="my-template-name" required maxLength={200} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></div>
            <div><label htmlFor="my-template-stage">For a stage (optional)</label>
              <select id="my-template-stage" value={draft.stage_kind ?? ""} onChange={(e) => setDraft({ ...draft, stage_kind: (e.target.value || null) as MyTemplate["stage_kind"] })}>
                <option value="">Any stage</option>
                {Object.entries(STAGE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select></div>
          </div>
          <label htmlFor="my-template-kind">Purpose</label>
          <select id="my-template-kind" value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as MyTemplate["kind"] })}>
            {Object.entries(PURPOSES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <label htmlFor="my-template-subject">Subject</label>
          <input id="my-template-subject" required maxLength={300} value={draft.subject} onChange={(e) => setDraft({ ...draft, subject: e.target.value })} />
          <label htmlFor="my-template-body">Message</label>
          <textarea id="my-template-body" required rows={6} maxLength={20000} value={draft.body_md} onChange={(e) => setDraft({ ...draft, body_md: e.target.value })} />
          {!!placeholders.length && <p className="hint">Placeholders: {placeholders.map((p) => <code key={p.name} title={p.description}>{`{{${p.name}}}`}</code>)}.
            A message with one that cannot be filled is not sent until it is fixed.</p>}
          <div className="job-actions"><button type="submit">Save template</button>
            <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button></div>
        </form>
      )}
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}
      {templates && !templates.length && !editing && <p className="muted">None yet.</p>}
      <ul className="kit-list">
        {(templates ?? []).map((t) => (
          <li key={t.id}>
            <div><strong>{t.name}</strong><span className="muted">{[PURPOSES[t.kind ?? "other"], t.stage_kind && `for ${STAGE_LABELS[t.stage_kind]}`].filter(Boolean).join(" · ")}</span></div>
            <button type="button" className="link" onClick={() => open(t.id, t)}>Edit</button>
            <ConfirmRemove what={t.name} onConfirm={() => void communicationApi.deleteTemplate(t.id).then(load)
              .catch((caught) => setMessage({ text: errorMessage(caught, "Could not delete it."), error: true }))} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Snippets: your own, or, with `shared`, the ones an administrator keeps for everyone. */
export function SnippetsPanel({ shared = false }: { shared?: boolean }) {
  const [snippets, setSnippets] = useState<SnippetRow[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const load = () => communicationApi.snippets().then((rows) => setSnippets(rows.filter((s) => s.shared === shared)))
    .catch((caught) => setError(errorMessage(caught, "Could not load snippets.")));
  useEffect(() => { void load(); }, [shared]);
  async function save() {
    setError(null);
    try {
      if (editing === "new") await communicationApi.createSnippet({ name, body, shared });
      else if (editing) await communicationApi.changeSnippet(editing, { name, body, shared });
      setEditing(null);
      await load();
    } catch (caught) {
      setError(errorMessage(caught, "That did not save."));
    }
  }
  return (
    <section className="card notes-card" aria-labelledby={`snippets-${shared ? "shared" : "mine"}`}>
      <div className="settings-list-head">
        <div>
          <h2 id={`snippets-${shared ? "shared" : "mine"}`}>{shared ? "Shared snippets" : "Your snippets"}</h2>
          <p className="section-intro">{shared
            ? "A few sentences anyone can drop into an email: directions to the office, what to bring, a sign-off."
            : "A few sentences of your own to drop into any email. Only you see them."}</p>
        </div>
        {editing !== "new" && <button type="button" onClick={() => { setEditing("new"); setName(""); setBody(""); }}>New snippet</button>}
      </div>
      {editing && (
        <form className="template-editor" onSubmit={(event) => { event.preventDefault(); void save(); }}>
          <label htmlFor={`snippet-name-${shared}`}>Name</label>
          <input id={`snippet-name-${shared}`} required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
          <label htmlFor={`snippet-body-${shared}`}>Text</label>
          <textarea id={`snippet-body-${shared}`} required rows={4} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} />
          <div className="job-actions"><button type="submit">Save snippet</button>
            <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button></div>
        </form>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {snippets && !snippets.length && !editing && <p className="muted">None yet.</p>}
      <ul className="kit-list">
        {(snippets ?? []).map((s) => (
          <li key={s.id}>
            <div><strong>{s.name}</strong><span className="muted">{s.body.length > 90 ? `${s.body.slice(0, 90)}…` : s.body}</span></div>
            {s.editable && <>
              <button type="button" className="link" onClick={() => { setEditing(s.id); setName(s.name); setBody(s.body); }}>Edit</button>
              <ConfirmRemove what={s.name} onConfirm={() => void communicationApi.deleteSnippet(s.id).then(load)} />
            </>}
          </li>
        ))}
      </ul>
    </section>
  );
}

const hourLabel = (hour: number) => `${String(hour).padStart(2, "0")}:00`;

export function QuietHoursSettings() {
  const [settings, setSettings] = useState<MessageSettings | null>(null);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => {
    communicationApi.settings().then(setSettings)
      .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load the quiet hours."), error: true }));
  }, []);
  if (!settings) return message ? <p className="error">{message.text}</p> : <p>Loading…</p>;
  const change = (patch: Partial<MessageSettings>) => { setSettings({ ...settings, ...patch }); setMessage(null); };
  const save = () => communicationApi.saveSettings(settings)
    .then((saved) => { setSettings(saved); setMessage({ text: "Saved.", error: false }); })
    .catch((caught) => setMessage({ text: errorMessage(caught, "That did not save."), error: true }));
  return (
    <section className="card notes-card settings-section" id="messaging">
      <h2>Quiet hours</h2>
      <p className="muted">Email someone on the team writes to a candidate late at night or at the weekend waits for the candidate's next
        morning, in their own timezone (or the organization's, when theirs is not known). The writer is told when it will go, and can send
        it straight away instead. Automatic emails, such as "Application received", are not held.</p>
      <label className="check"><input type="checkbox" checked={settings.quiet_hours} onChange={(e) => change({ quiet_hours: e.target.checked })} />
        <span>Hold email outside working hours</span></label>
      <div className="pair">
        <div><label htmlFor="quiet-start">Quiet from</label>
          <select id="quiet-start" value={settings.quiet_start} onChange={(e) => change({ quiet_start: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
          </select></div>
        <div><label htmlFor="quiet-end">Until</label>
          <select id="quiet-end" value={settings.quiet_end} onChange={(e) => change({ quiet_end: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
          </select></div>
      </div>
      <label className="check"><input type="checkbox" checked={settings.skip_weekends} onChange={(e) => change({ skip_weekends: e.target.checked })} />
        <span>Hold weekend email until Monday morning</span></label>
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}
      <button type="button" onClick={() => void save()}>Save quiet hours</button>
    </section>
  );
}

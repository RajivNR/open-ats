/**
 * Writing and reading notes on a candidate, with @mentions (migration 0076).
 *
 * Typing "@" offers the colleagues who can see this candidate; choosing one
 * writes "@Full Name" into the note and remembers who it was, so the server is
 * sent people, not text to guess from. Whoever is still named when the note is
 * saved gets one email and an entry on their Overview. A note can also be kept
 * to its author and the people it mentions.
 */

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api, ApiError, type Mentionable, type NoteRow } from "../api/client";

export type NoteVisibility = "team" | "restricted" | "private";

const MAX_OPTIONS = 6;

/** The "@…" being typed just before the caret: where its "@" is, and what follows it. */
export function mentionQuery(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const start = before.lastIndexOf("@");
  if (start < 0) return null;
  // Inside a word it is an email address, not a mention.
  if (start > 0 && !/\s/.test(before.charAt(start - 1))) return null;
  const query = before.slice(start + 1);
  // A name runs to three words at most, on one line.
  if (query.length > 40 || /[\n@]/.test(query) || query.split(" ").length > 3) return null;
  return { start, query };
}

/** The text with the "@…" being typed replaced by the chosen name, and where the caret goes. */
export function insertMention(text: string, at: { start: number; query: string }, name: string) {
  const written = `@${name} `;
  const end = at.start + 1 + at.query.length;
  return { text: text.slice(0, at.start) + written + text.slice(end), caret: at.start + written.length };
}

function shownName(person: Pick<Mentionable, "full_name" | "email">): string {
  return person.full_name?.trim() || person.email;
}

/** People offered for what has been typed after "@": any word of their name, or their email, starting with it. */
export function matchPeople(people: Mentionable[], query: string): Mentionable[] {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return people.slice(0, MAX_OPTIONS);
  return people.filter((person) => {
    const name = shownName(person).toLowerCase();
    return name.startsWith(wanted) || name.split(/\s+/).some((word) => word.startsWith(wanted))
      || person.email.toLowerCase().startsWith(wanted);
  }).slice(0, MAX_OPTIONS);
}

/** Of the people chosen while writing, those the note still names. */
export function stillMentioned(body: string, picked: Mentionable[]): string[] {
  return picked.filter((person) => body.includes(`@${shownName(person)}`)).map((person) => person.user_id);
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** A note's text split so each "@Full Name" it mentions can be marked. */
export function noteParts(body: string, mentions: { full_name?: string | null }[]): { text: string; mention: boolean }[] {
  const names = mentions.map((person) => person.full_name?.trim()).filter((name): name is string => !!name)
    .sort((a, b) => b.length - a.length);
  if (!names.length) return [{ text: body, mention: false }];
  const pattern = new RegExp(`(@(?:${names.map(escapeRegExp).join("|")}))`, "g");
  return body.split(pattern).map((text, index) => ({ text, mention: index % 2 === 1 })).filter((part) => part.text);
}

export function NoteText({ note }: { note: Pick<NoteRow, "body_md" | "mentions"> }) {
  return <p>{noteParts(note.body_md, note.mentions ?? []).map((part, index) =>
    part.mention ? <span key={index} className="mention">{part.text}</span> : part.text)}</p>;
}

const ROLE_LABEL: Record<string, string> = {
  owner: "Owner", admin: "Administrator", recruiter: "Recruiter", hiring_manager: "Hiring manager",
  interviewer: "Interviewer", limited: "Employee",
};

export function NoteComposer({ candidateId, onAdded }: { candidateId: string; onAdded: () => Promise<void> }) {
  const [body, setBody] = useState("");
  const [visibility, setVisibility] = useState<NoteVisibility>("team");
  // Who can be mentioned, asked for the first time someone types "@".
  const [people, setPeople] = useState<Mentionable[] | null>(null);
  const [picked, setPicked] = useState<Mentionable[]>([]);
  const [typing, setTyping] = useState<{ start: number; query: string } | null>(null);
  const [active, setActive] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const area = useRef<HTMLTextAreaElement | null>(null);
  const id = useId();

  const options = typing && people ? matchPeople(people, typing.query) : [];
  const open = options.length > 0;
  const mentioning = picked.filter((person) => body.includes(`@${shownName(person)}`));

  function follow(text: string, caret: number) {
    const found = mentionQuery(text, caret);
    setTyping(found);
    setActive(0);
    if (found && people === null) {
      setPeople([]);
      api.mentionable(candidateId).then(setPeople).catch(() => setPeople([]));
    }
  }

  function choose(person: Mentionable) {
    if (!typing) return;
    const next = insertMention(body, typing, shownName(person));
    setBody(next.text);
    setPicked((current) => current.some((p) => p.user_id === person.user_id) ? current : [...current, person]);
    setTyping(null);
    window.requestAnimationFrame(() => {
      area.current?.focus();
      area.current?.setSelectionRange(next.caret, next.caret);
    });
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!open) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => (index + 1) % options.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => (index - 1 + options.length) % options.length);
    } else if (event.key === "Enter" || event.key === "Tab") {
      event.preventDefault();
      const person = options[active];
      if (person) choose(person);
    } else if (event.key === "Escape") {
      event.preventDefault();
      setTyping(null);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!body.trim()) return;
    const mentions = stillMentioned(body, picked);
    if (visibility === "restricted" && !mentions.length) {
      setError("Mention someone with @, or choose who else can see this note.");
      return;
    }
    if (visibility === "private" && mentions.length) {
      setError("A note only you can see cannot mention anyone. Choose who can see it instead.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.addNote(candidateId, { body_md: body.trim(), visibility, mentions });
      setBody("");
      setPicked([]);
      setVisibility("team");
      await onAdded();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That note did not save.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="note-form" onSubmit={(event) => void submit(event)}>
      <div className="mention-field">
        <textarea
          ref={area}
          aria-label="New note"
          aria-autocomplete="list"
          aria-controls={open ? `${id}-people` : undefined}
          aria-activedescendant={open ? `${id}-person-${active}` : undefined}
          placeholder="Leave a note for the team. Type @ to mention someone."
          value={body}
          onChange={(event) => { setBody(event.target.value); follow(event.target.value, event.target.selectionStart); }}
          onKeyDown={onKeyDown}
          onBlur={() => setTyping(null)}
        />
        {open && (
          <ul id={`${id}-people`} role="listbox" aria-label="People to mention" className="mention-options">
            {options.map((person, index) => (
              <li key={person.user_id} id={`${id}-person-${index}`} role="option" aria-selected={index === active}
                className={index === active ? "active" : ""}
                // mousedown, so choosing does not first blur the note and close the list.
                onMouseDown={(event) => { event.preventDefault(); choose(person); }}>
                <strong>{shownName(person)}</strong>
                <span className="muted">{ROLE_LABEL[person.role] ?? person.role}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="note-form-actions">
        <label className="note-visibility">Who can see it
          <select value={visibility} onChange={(event) => setVisibility(event.target.value as NoteVisibility)}>
            <option value="team">Everyone who can see this candidate</option>
            <option value="restricted">Only me and the people I mention</option>
            <option value="private">Only me</option>
          </select>
        </label>
        <button type="submit" disabled={busy || !body.trim()}>
          {busy ? "Saving…" : "Add note"}
        </button>
      </div>
      {!!mentioning.length && visibility !== "private" && (
        <p className="muted note-hint">
          {mentioning.map(shownName).join(", ")} will be told on their Overview, and by email if they get notifications.
        </p>
      )}
      {error && <p className="error">{error}</p>}
    </form>
  );
}

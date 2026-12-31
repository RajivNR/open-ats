/**
 * A text box with a formatting toolbar for job postings and descriptions.
 *
 * The text stays plain (the Markdown subset in formatting.tsx), so it can be
 * read and fixed by hand, and the toolbar only types that syntax for you.
 * Preview shows it exactly as candidates will see it.
 */

import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { FormattedText } from "../formatting";

type Props = {
  id: string;
  value: string;
  onChange: (value: string) => void;
  rows?: number;
  placeholder?: string;
  disabled?: boolean;
  /** The visible label's text, for the toolbar's accessible name. */
  label: string;
  /** Shown above the preview, e.g. the job's title and facts, so it reads like the real page. */
  previewHeader?: ReactNode;
};

const HEADING = /^(#{1,3})\s+/;
const BULLET = /^[-*•]\s+/;
const NUMBER = /^\d{1,3}[.)]\s+/;

export function FormattedTextEditor({ id, value, onChange, rows = 8, placeholder, disabled, label, previewHeader }: Props) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [previewing, setPreviewing] = useState(false);

  /** Replace [start, end) and put the selection where the next keystroke belongs. */
  function edit(start: number, end: number, text: string, selectFrom: number, selectTo: number) {
    onChange(value.slice(0, start) + text + value.slice(end));
    requestAnimationFrame(() => {
      box.current?.focus();
      box.current?.setSelectionRange(start + selectFrom, start + selectTo);
    });
  }

  function selection() {
    const element = box.current;
    return { start: element?.selectionStart ?? value.length, end: element?.selectionEnd ?? value.length };
  }

  /** Bold or italic: wrap the selection, or insert a placeholder to type over. */
  function wrap(marker: string, sample: string) {
    const { start, end } = selection();
    const chosen = value.slice(start, end);
    if (chosen.startsWith(marker) && chosen.endsWith(marker) && chosen.length > marker.length * 2) {
      const inner = chosen.slice(marker.length, -marker.length);
      edit(start, end, inner, 0, inner.length);
      return;
    }
    const text = chosen || sample;
    edit(start, end, `${marker}${text}${marker}`, marker.length, marker.length + text.length);
  }

  /** The whole lines the selection touches. */
  function lines() {
    const { start, end } = selection();
    const from = value.lastIndexOf("\n", start - 1) + 1;
    const next = value.indexOf("\n", end);
    const to = next === -1 ? value.length : next;
    return { from, to, rows: value.slice(from, to).split("\n") };
  }

  function setLines(from: number, to: number, rows: string[]) {
    const text = rows.join("\n");
    edit(from, to, text, text.length, text.length);
  }

  function heading(level: number) {
    const { from, to, rows } = lines();
    setLines(from, to, rows.map((row) => {
      const plain = row.replace(HEADING, "").replace(BULLET, "").replace(NUMBER, "");
      return level ? `${"#".repeat(level)} ${plain}` : plain;
    }));
  }

  function list(kind: "bullets" | "numbers") {
    const { from, to, rows } = lines();
    const pattern = kind === "bullets" ? BULLET : NUMBER;
    const filled = rows.filter((row) => row.trim());
    const already = filled.length > 0 && filled.every((row) => pattern.test(row.trim()));
    let count = 0;
    setLines(from, to, rows.map((row) => {
      if (!row.trim()) return row;
      const plain = row.trim().replace(HEADING, "").replace(BULLET, "").replace(NUMBER, "");
      if (already) return plain;
      count += 1;
      return kind === "bullets" ? `- ${plain}` : `${count}. ${plain}`;
    }));
  }

  function link() {
    const { start, end } = selection();
    const text = value.slice(start, end) || "link text";
    const url = "https://";
    const inserted = `[${text}](${url})`;
    // Select the address, since that is what is left to type.
    edit(start, end, inserted, text.length + 3, text.length + 3 + url.length);
  }

  /** Keyboard shortcuts, and Enter carrying a list on to the next line. */
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    const mod = event.ctrlKey || event.metaKey;
    if (mod && event.key.toLowerCase() === "b") { event.preventDefault(); wrap("**", "bold text"); return; }
    if (mod && event.key.toLowerCase() === "i") { event.preventDefault(); wrap("*", "italic text"); return; }
    if (mod && event.key.toLowerCase() === "k") { event.preventDefault(); link(); return; }
    if (event.key !== "Enter" || event.shiftKey || mod) return;
    const { start, end } = selection();
    if (start !== end) return;
    const from = value.lastIndexOf("\n", start - 1) + 1;
    const line = value.slice(from, start);
    const bullet = /^(\s*)([-*•])\s+(.*)$/.exec(line);
    const number = /^(\s*)(\d{1,3})([.)])\s+(.*)$/.exec(line);
    if (!bullet && !number) return;
    event.preventDefault();
    const empty = bullet ? !bullet[3]!.trim() : !number![4]!.trim();
    if (empty) {
      // Enter on an empty point ends the list.
      edit(from, start, "", 0, 0);
      return;
    }
    const next = bullet ? `\n${bullet[1]}${bullet[2]} ` : `\n${number![1]}${Number(number![2]) + 1}${number![3]} `;
    edit(start, end, next, next.length, next.length);
  }

  return (
    <div className="format-editor">
      <div className="format-toolbar" role="toolbar" aria-label={`Formatting for ${label}`}>
        <select aria-label="Text size" disabled={disabled || previewing} value=""
          onChange={(event) => { if (event.target.value !== "") heading(Number(event.target.value)); }}>
          <option value="" disabled>Text size…</option>
          <option value="1">Large heading</option>
          <option value="2">Medium heading</option>
          <option value="3">Small heading</option>
          <option value="0">Normal text</option>
        </select>
        <button type="button" title="Bold (Ctrl+B)" aria-label="Bold" disabled={disabled || previewing} onClick={() => wrap("**", "bold text")}><strong>B</strong></button>
        <button type="button" title="Italic (Ctrl+I)" aria-label="Italic" disabled={disabled || previewing} onClick={() => wrap("*", "italic text")}><em>I</em></button>
        <button type="button" title="Bullet points" aria-label="Bullet points" disabled={disabled || previewing} onClick={() => list("bullets")}>• List</button>
        <button type="button" title="Numbered list" aria-label="Numbered list" disabled={disabled || previewing} onClick={() => list("numbers")}>1. List</button>
        <button type="button" title="Link (Ctrl+K)" aria-label="Link" disabled={disabled || previewing} onClick={link}>Link</button>
        <span className="format-toolbar-spacer" />
        <div className="format-mode" role="group" aria-label="Write or preview">
          <button type="button" aria-pressed={!previewing} className={!previewing ? "active" : ""} onClick={() => setPreviewing(false)}>Write</button>
          <button type="button" aria-pressed={previewing} className={previewing ? "active" : ""} onClick={() => setPreviewing(true)}>Preview</button>
        </div>
      </div>
      <textarea id={id} ref={box} rows={rows} value={value} placeholder={placeholder} disabled={disabled}
        hidden={previewing} onChange={(event) => onChange(event.target.value)} onKeyDown={onKeyDown} />
      {previewing && (
        <div className="format-preview" aria-label={`Preview of ${label}`} role="region">
          {previewHeader}
          {value.trim() ? <FormattedText text={value} /> : <p className="muted">Nothing written yet.</p>}
        </div>
      )}
      {/* The toolbar does the common things; the typed shortcuts are there for whoever wants them. */}
      <details className="hint format-hint">
        <summary>Formatting help</summary>
        **bold** · *italic* · # large, ## medium, ### small heading · - bullets · 1. numbers · [text](https://link)
      </details>
    </div>
  );
}

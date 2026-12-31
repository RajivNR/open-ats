/**
 * Settings → Careers site → Sections: what the jobs page says besides the
 * roles, in the order it says it. One section is open at a time, so a long
 * page stays a short list. The open roles are a row like any other, so they
 * can go first or after the introduction, but never be removed.
 */

import { useState } from "react";
import type { CareersSectionInput, CareersSectionItem } from "../api/client";
import { CareersImageField } from "./CareersImageField";
import { FormattedTextEditor } from "./FormattedTextEditor";

type Kind = CareersSectionInput["kind"];

export const SECTION_KINDS: { kind: Exclude<Kind, "jobs">; label: string; title: string; hint: string }[] = [
  { kind: "about", label: "About us", title: "About us", hint: "Who you are and how you work, in a few paragraphs." },
  { kind: "benefits", label: "Benefits", title: "Benefits and perks", hint: "What people get: leave, pay, equipment, flexibility." },
  { kind: "values", label: "Values", title: "What we value", hint: "The principles people can hold you to." },
  { kind: "team", label: "Team", title: "Meet the team", hint: "The people a new hire would work with." },
  { kind: "testimonials", label: "Testimonials", title: "In their words", hint: "What people who work here say about it." },
  { kind: "faq", label: "FAQ", title: "Questions candidates ask", hint: "Answers to what candidates want to know before applying." },
  { kind: "text", label: "Text", title: "More about us", hint: "Anything else, with headings, lists and links." },
];

/** What one entry in each kind of list is called, and which of its fields it uses. */
const ENTRY: Record<string, { noun: string; heading: string; subheading?: string; body?: string; image?: boolean; bodyFirst?: boolean }> = {
  benefits: { noun: "benefit", heading: "Benefit", body: "Description (optional)" },
  values: { noun: "value", heading: "Value", body: "What it means (optional)" },
  team: { noun: "person", heading: "Name", subheading: "Role (optional)", image: true },
  testimonials: { noun: "quote", heading: "Name (optional)", subheading: "Role (optional)", body: "Quote", image: true, bodyFirst: true },
  faq: { noun: "question", heading: "Question", body: "Answer" },
};

export function kindLabel(kind: Kind): string {
  return kind === "jobs" ? "Open roles" : SECTION_KINDS.find((entry) => entry.kind === kind)?.label ?? kind;
}

export function newSection(kind: Exclude<Kind, "jobs">): CareersSectionInput {
  const known = SECTION_KINDS.find((entry) => entry.kind === kind)!;
  return { kind, title: known.title, body_md: null, items: ENTRY[kind] ? [{ heading: "" }] : [], is_visible: true };
}

function ItemsEditor({ kind, prefix, items, onChange }: {
  kind: Kind;
  prefix: string;
  items: CareersSectionItem[];
  onChange: (items: CareersSectionItem[]) => void;
}) {
  const entry = ENTRY[kind]!;
  const update = (index: number, patch: Partial<CareersSectionItem>) =>
    onChange(items.map((item, i) => (i === index ? { ...item, ...patch } : item)));

  return (
    <div className="items-editor">
      {items.map((item, index) => {
        const body = entry.body && (
          <div>
            <label htmlFor={`${prefix}-${index}-body`}>{entry.body}</label>
            <textarea id={`${prefix}-${index}-body`} rows={kind === "testimonials" ? 3 : 2} maxLength={1000}
              value={item.body ?? ""} onChange={(event) => update(index, { body: event.target.value })} />
          </div>
        );
        return (
          <fieldset key={index} className="item-row">
            <legend>{entry.noun.charAt(0).toUpperCase() + entry.noun.slice(1)} {index + 1}</legend>
            {entry.bodyFirst && body}
            <div className={entry.subheading ? "pair" : undefined}>
              <div>
                <label htmlFor={`${prefix}-${index}-heading`}>{entry.heading}</label>
                <input id={`${prefix}-${index}-heading`} maxLength={120} value={item.heading ?? ""}
                  onChange={(event) => update(index, { heading: event.target.value })} />
              </div>
              {entry.subheading && (
                <div>
                  <label htmlFor={`${prefix}-${index}-subheading`}>{entry.subheading}</label>
                  <input id={`${prefix}-${index}-subheading`} maxLength={120} value={item.subheading ?? ""}
                    onChange={(event) => update(index, { subheading: event.target.value })} />
                </div>
              )}
            </div>
            {!entry.bodyFirst && body}
            {entry.image && (
              <CareersImageField id={`${prefix}-${index}-image`} label="Photo (optional)" shape="round"
                value={item.image_id} onChange={(image_id) => update(index, { image_id })} />
            )}
            <div className="item-row-actions">
              <button type="button" className="link" onClick={() => onChange(items.filter((_, i) => i !== index))}>
                Remove this {entry.noun}
              </button>
            </div>
          </fieldset>
        );
      })}
      {items.length < 24 && (
        <button type="button" className="secondary" onClick={() => onChange([...items, { heading: "" }])}>
          Add a {entry.noun}
        </button>
      )}
    </div>
  );
}

export function CareersSectionsEditor({ sections, onChange }: {
  sections: CareersSectionInput[];
  onChange: (sections: CareersSectionInput[]) => void;
}) {
  const [open, setOpen] = useState<number | null>(null);

  const update = (index: number, patch: Partial<CareersSectionInput>) =>
    onChange(sections.map((section, i) => (i === index ? { ...section, ...patch } : section)));

  function move(index: number, delta: number) {
    const target = index + delta;
    if (target < 0 || target >= sections.length) return;
    const next = [...sections];
    [next[index], next[target]] = [next[target]!, next[index]!];
    onChange(next);
    if (open === index) setOpen(target);
    else if (open === target) setOpen(index);
  }

  function remove(index: number) {
    onChange(sections.filter((_, i) => i !== index));
    setOpen(null);
  }

  function add(kind: Exclude<Kind, "jobs">) {
    onChange([...sections, newSection(kind)]);
    setOpen(sections.length);
  }

  return (
    <div className="sections-editor">
      <p className="section-intro">The jobs page shows these from top to bottom, under your headline and introduction.</p>
      <ol className="section-list" aria-label="Sections">
        {sections.map((section, index) => {
          const prefix = `section-${index}`;
          const isOpen = open === index;
          return (
            <li key={index} className={`section-row${isOpen ? " open" : ""}${section.kind === "jobs" ? " roles" : ""}`}>
              <div className="section-row-head">
                <span className="section-kind">{kindLabel(section.kind)}</span>
                <strong className="grow">{section.title || "Untitled"}</strong>
                {!section.is_visible && <span className="status-badge">Hidden</span>}
                <button type="button" className="icon-button" aria-label={`Move ${section.title} up`} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
                <button type="button" className="icon-button" aria-label={`Move ${section.title} down`} disabled={index === sections.length - 1} onClick={() => move(index, 1)}>↓</button>
                <button type="button" className="secondary" aria-expanded={isOpen} aria-controls={`${prefix}-body`}
                  aria-label={`${isOpen ? "Close" : "Edit"} ${section.title}`} onClick={() => setOpen(isOpen ? null : index)}>
                  {isOpen ? "Done" : "Edit"}
                </button>
              </div>
              {isOpen && (
                <div className="section-row-body" id={`${prefix}-body`}>
                  <label htmlFor={`${prefix}-title`}>Heading</label>
                  <input id={`${prefix}-title`} maxLength={120} value={section.title}
                    onChange={(event) => update(index, { title: event.target.value })} />
                  {section.kind === "jobs" && (
                    <p className="hint">Your open roles, with search and filters. Move this row to choose where they appear.</p>
                  )}
                  {(section.kind === "about" || section.kind === "text") && (
                    <>
                      <label htmlFor={`${prefix}-text`}>Text</label>
                      <FormattedTextEditor id={`${prefix}-text`} label="Text" rows={6} value={section.body_md ?? ""}
                        onChange={(body_md) => update(index, { body_md })} />
                    </>
                  )}
                  {ENTRY[section.kind] && (
                    <ItemsEditor kind={section.kind} prefix={prefix} items={section.items ?? []}
                      onChange={(items) => update(index, { items })} />
                  )}
                  {section.kind !== "jobs" && (
                    <div className="section-row-actions">
                      <label className="check inline">
                        <input type="checkbox" checked={!section.is_visible}
                          onChange={(event) => update(index, { is_visible: !event.target.checked })} />
                        <span>Hide this section for now</span>
                      </label>
                      <button type="button" className="danger-button" onClick={() => remove(index)}>Remove section</button>
                    </div>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {sections.length < 50 && (
        <div className="section-add" role="group" aria-label="Add a section">
          <span>Add a section</span>
          {SECTION_KINDS.map((entry) => (
            <button key={entry.kind} type="button" className="secondary" title={entry.hint} onClick={() => add(entry.kind)}>
              {entry.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

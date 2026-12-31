/**
 * Tags on candidates (migration 0075): the chip, a person's tags on their
 * profile, a filter for lists of people, and the organization's list in
 * Settings.
 *
 * A tag belongs to the person, not to one application, so it shows wherever
 * they do. Anyone who can edit a candidate can tag them, adding a new word to
 * the list by typing it; renaming, recolouring and deleting are for owners and
 * administrators, because those change the tag for everyone.
 */

import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { TAG_COLOURS, tagsApi, type TagChipData, type TagColour, type TagRow } from "../api/tags";
import { addRow, dropRow, useOptimistic } from "../optimistic";
import { Icon, ConfirmRemove } from "./ui";

const capitalise = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

export function TagChip({ tag, onRemove, busy = false }: {
  tag: Pick<TagChipData, "name" | "colour">; onRemove?: () => void; busy?: boolean;
}) {
  return <span className={`tag-chip tag-${tag.colour}`}>
    {tag.name}
    {onRemove && <button type="button" className="tag-remove" aria-label={`Remove tag ${tag.name}`} disabled={busy}
      onClick={onRemove}><Icon name="close" size={16}/></button>}
  </span>;
}

/** The first few chips and a count of the rest, for rows and cards with little room. */
export function TagChips({ tags, limit = 3 }: { tags: TagChipData[] | undefined; limit?: number }) {
  if (!tags?.length) return null;
  const rest = tags.slice(limit);
  return <span className="tag-chips">
    {tags.slice(0, limit).map((tag) => <TagChip key={tag.id} tag={tag} />)}
    {rest.length > 0 && <span className="tag-more" title={rest.map((tag) => tag.name).join(", ")}>+{rest.length}</span>}
  </span>;
}

/** Narrow a list of people to one tag; empty means any. */
export function TagFilter({ tags, value, onChange }: {
  tags: Pick<TagRow, "id" | "name">[]; value: string; onChange: (tagId: string) => void;
}) {
  if (!tags.length && !value) return null;
  return <label className="tag-filter">Tag
    <select aria-label="Filter by tag" value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">Any tag</option>
      {tags.map((tag) => <option key={tag.id} value={tag.id}>{tag.name}</option>)}
    </select>
  </label>;
}

/** A person's tags, with adding by name and removing for those who may. */
export function CandidateTags({ candidateId, canEdit }: { candidateId: string; canEdit: boolean }) {
  const [tags, setTags] = useState<TagChipData[] | null>(null);
  const [known, setKnown] = useState<TagRow[]>([]);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const id = useId();
  // Tagging someone is a one-click decision, so the chip arrives or leaves on
  // the click. Both endpoints answer with the whole list, which then replaces
  // the guess -- including the colour the server chose for a brand-new tag.
  const { run, working, busy, error: refused } = useOptimistic();

  useEffect(() => {
    let live = true;
    setTags(null);
    tagsApi.forCandidate(candidateId)
      .then((found) => { if (live) setTags(Array.isArray(found) ? found : []); })
      .catch((caught) => { if (live) { setTags([]); setError(errorMessage(caught, "Could not load tags.")); } });
    return () => { live = false; };
  }, [candidateId]);

  function startAdding() {
    setAdding(true);
    setError("");
    // Suggestions only: a name nobody has used yet is added as a new tag.
    tagsApi.list().then(setKnown).catch(() => setKnown([]));
  }

  function stopAdding() {
    setAdding(false);
    setName("");
  }

  function add(event: FormEvent) {
    event.preventDefault();
    const wanted = name.trim();
    if (!wanted) return;
    setError("");
    // Already on them: typing it again is not a change, and showing a second
    // chip with the same tag's id would be two rows claiming to be one.
    if (tags?.some((tag) => tag.name.toLocaleLowerCase() === wanted.toLocaleLowerCase())) { stopAdding(); return; }
    // A name already in the organization's list comes with its own id and
    // colour, so that chip is exactly right from the start. A new word gets
    // the neutral colour until the server says which it chose.
    const existing = known.find((tag) => tag.name.toLocaleLowerCase() === wanted.toLocaleLowerCase());
    const guess: TagChipData = existing
      ? { id: existing.id, name: existing.name, colour: existing.colour }
      : { id: `pending-${wanted}`, name: wanted, colour: "grey" };
    stopAdding();
    void run({
      key: `add-${wanted.toLocaleLowerCase()}`,
      apply: () => addRow(setTags, guess),
      send: () => tagsApi.add(candidateId, wanted),
      fallback: "That tag did not save.",
      then: setTags,
    });
  }

  function take(tag: TagChipData) {
    setError("");
    void run({
      key: `take-${tag.id}`,
      apply: () => dropRow(setTags, (row) => row.id === tag.id),
      send: () => tagsApi.take(candidateId, tag.id),
      fallback: "That tag did not come off.",
      then: setTags,
    });
  }

  if (tags === null || (!tags.length && !canEdit)) return null;
  const offered = known.filter((tag) => !tags.some((have) => have.id === tag.id));
  return <div className="candidate-tags" role="group" aria-label="Tags">
    {tags.map((tag) => <TagChip key={tag.id} tag={tag} busy={working(`take-${tag.id}`)}
      onRemove={canEdit ? () => take(tag) : undefined} />)}
    {canEdit && !adding && <button type="button" className="link tag-add" onClick={startAdding}>+ Add tag</button>}
    {canEdit && adding && <form className="tag-add-form" onSubmit={add}>
      <label className="sr-only" htmlFor={`${id}-name`}>Tag name</label>
      <input id={`${id}-name`} list={`${id}-known`} value={name} maxLength={40} autoFocus placeholder="Tag name"
        onChange={(event) => setName(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Escape") stopAdding(); }} />
      <datalist id={`${id}-known`}>{offered.map((tag) => <option key={tag.id} value={tag.name} />)}</datalist>
      <button type="submit" className="secondary" disabled={busy || !name.trim()}>Add tag</button>
      <button type="button" className="link" onClick={stopAdding}>Cancel</button>
    </form>}
    {(error || refused) && <p className="error" role="alert">{error || refused}</p>}
  </div>;
}

function ColourSelect({ value, onChange, label }: { value: TagColour; onChange: (colour: TagColour) => void; label: string }) {
  return <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value as TagColour)}>
    {TAG_COLOURS.map((colour) => <option key={colour} value={colour}>{colour === "grey" ? "Gray" : capitalise(colour)}</option>)}
  </select>;
}

/** Settings: the organization's tags, for owners and administrators. */
export function TagSettings() {
  const [tags, setTags] = useState<TagRow[] | null>(null);
  const [name, setName] = useState("");
  const [colour, setColour] = useState<TagColour>("blue");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ name: string; colour: TagColour }>({ name: "", colour: "grey" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => tagsApi.list().then(setTags), []);
  useEffect(() => {
    load().catch((caught) => setError(errorMessage(caught, "Could not load the tags.")));
  }, [load]);

  async function run(work: () => Promise<unknown>, failure: string): Promise<boolean> {
    setBusy(true);
    setError("");
    try {
      await work();
      await load();
      return true;
    } catch (caught) {
      setError(errorMessage(caught, failure));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    if (name.trim() && await run(() => tagsApi.create(name.trim(), colour), "Could not add the tag.")) setName("");
  }

  return <section className="card notes-card settings-section" aria-label="Candidate tags">
    <h3>Candidate tags {tags && <span className="count-pill">{tags.length}</span>}</h3>
    <p className="section-intro">
      Labels your team puts on people, such as “Silver medallist” or “Relocating”. A tag stays with the
      person across every job. Anyone who can edit a candidate can tag them, and adds a new tag by typing it.
      Renaming, recoloring or deleting a tag here changes it for everyone who carries it.
    </p>
    <form className="settings-inline-add" onSubmit={(event) => void add(event)}>
      <input aria-label="New tag" placeholder="Add a tag…" value={name} maxLength={40} onChange={(event) => setName(event.target.value)} />
      <ColourSelect label="Color for the new tag" value={colour} onChange={setColour} />
      <button type="submit" className="secondary" disabled={busy || !name.trim()}>Add tag</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {tags === null ? !error && <p className="muted">Loading…</p> : tags.length ? <ul className="settings-list">{tags.map((tag) => <li key={tag.id}>
      {editing === tag.id ? <form className="settings-inline-add" onSubmit={async (event) => {
        event.preventDefault();
        if (draft.name.trim() && await run(() => tagsApi.change(tag.id, { name: draft.name.trim(), colour: draft.colour }),
          "Could not save the tag.")) setEditing(null);
      }}>
        <input aria-label={`Rename ${tag.name}`} value={draft.name} autoFocus maxLength={40}
          onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          onKeyDown={(event) => { if (event.key === "Escape") setEditing(null); }} />
        <ColourSelect label={`Color for ${tag.name}`} value={draft.colour} onChange={(next) => setDraft({ ...draft, colour: next })} />
        <button type="submit" disabled={busy || !draft.name.trim()}>Save</button>
        <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button>
      </form> : <>
        <span><TagChip tag={tag} /> <span className="muted">
          {tag.candidates === 1 ? "1 candidate" : `${tag.candidates} candidates`}</span></span>
        <span className="row-actions">
          <button type="button" className="link" onClick={() => {
            setEditing(tag.id);
            setDraft({ name: tag.name, colour: (TAG_COLOURS as readonly string[]).includes(tag.colour) ? tag.colour as TagColour : "grey" });
          }}>Edit</button>
          <ConfirmRemove what={`the tag ${tag.name}`} busy={busy}
            onConfirm={() => void run(() => tagsApi.remove(tag.id), "Could not delete the tag.")} />
        </span>
      </>}
    </li>)}</ul> : <p className="muted">No tags yet. They appear here as your team uses them.</p>}
  </section>;
}

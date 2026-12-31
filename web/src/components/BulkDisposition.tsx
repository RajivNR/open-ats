import { useEffect, useRef, useState } from "react";
import { api, errorMessage, type Board, type ReasonCode } from "../api/client";
import { tagsApi, type TagRow } from "../api/tags";
import { workflows, type BulkAction } from "../api/workflows";
import { BulkEmailForm } from "./BulkEmail";

// Tagging rides along with the decisions: it is the same selection of people.
// Emailing them too (0097).
type Choice = BulkAction["action"] | "tag" | "email";

/** What tagging did, in words, including who could not be tagged. */
function taggedMessage(result: { added: number; already: number; refused: string[] }): string {
  const parts = [`Tagged ${result.added} ${result.added === 1 ? "person" : "people"}.`];
  if (result.already) parts.push(`${result.already} already had the tag.`);
  if (result.refused.length) parts.push(`${result.refused.length} could not be tagged: you cannot edit their profile.`);
  return parts.join(" ");
}

export function BulkDisposition({ board, disabled, onBusy, onSaved }: {
  board: Board; disabled: boolean; onBusy: (busy: boolean) => void; onSaved: () => Promise<boolean>;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  // No action until one is chosen: a bulk change should never default to rejecting people.
  const [action, setAction] = useState<Choice | "">("");
  const [tagName, setTagName] = useState("");
  const [knownTags, setKnownTags] = useState<TagRow[]>([]);
  const [reason, setReason] = useState("");
  const [stage, setStage] = useState("");
  const [note, setNote] = useState("");
  const [reasons, setReasons] = useState<ReasonCode[]>([]);
  const [message, setMessage] = useState("");
  const guard = useRef(false);
  useEffect(() => { void api.reasonCodes().then(setReasons).catch(e => setMessage(e.message)); }, []);
  useEffect(() => { setSelected(ids => ids.filter(id => board.cards.some(c => c.application_id === id))); }, [board]);
  useEffect(() => { if (action === "tag") tagsApi.list().then(setKnownTags).catch(() => setKnownTags([])); }, [action]);
  const choices = action === "tag" || action === "email" || !action ? [] : reasons.filter(r => r.category === ({ reject: "rejection", hold: "hold", withdraw: "withdrawal", advance: "advance" }[action]));
  async function tagSelected() {
    const wanted = tagName.trim();
    const existing = knownTags.find(tag => tag.name.toLowerCase() === wanted.toLowerCase());
    const tagId = existing ? existing.id : (await tagsApi.create(wanted, "grey")).id;
    const people = [...new Set(board.cards.filter(card => selected.includes(card.application_id)).map(card => card.candidate_id))];
    return taggedMessage(await tagsApi.tagMany(tagId, people));
  }
  async function submit() {
    if (disabled || guard.current || !selected.length || !action || action === "email") return;
    guard.current = true; onBusy(true); setMessage("");
    try {
      if (action === "tag") {
        const done = await tagSelected();
        setSelected([]); setTagName("");
        setMessage(await onSaved() ? done : `${done} Refresh the board to see the tags.`);
        return;
      }
      await workflows.bulk(board.job_id, { application_ids: selected, action, reason_code_id: reason || null, to_stage_id: action === "advance" ? stage : null, note: note || null });
      setSelected([]);
      setMessage(await onSaved() ? "All selected changes saved." : "Changes saved. Refresh the board before continuing.");
    } catch (e) { setMessage(errorMessage(e, "No changes saved.")); }
    finally { guard.current = false; onBusy(false); }
  }
  return <details className="bulk-panel"><summary>Bulk actions</summary>
    <p>Choose up to 200 applications. The entire selection must pass validation before any changes are saved.</p>
    <fieldset disabled={disabled}><button type="button" onClick={() => setSelected(board.cards.slice(0, 200).map(c => c.application_id))}>Select first {Math.min(board.cards.length, 200)}</button>
      <button type="button" className="secondary" onClick={() => setSelected([])}>Clear selection</button>
      <div className="bulk-candidates">{board.cards.map(card => <label key={card.application_id}>
        <input type="checkbox" checked={selected.includes(card.application_id)} onChange={e => setSelected(ids => e.target.checked ? [...ids, card.application_id] : ids.filter(id => id !== card.application_id))} />
        {card.candidate_name ?? "Unnamed candidate"}
        <span className="muted"> · {board.columns.find(column => column.job_stage_id === card.job_stage_id)?.stage_name ?? ""}</span>
      </label>)}</div>
      <div className="form-grid"><label>Action<select value={action} onChange={e => { setAction(e.target.value as Choice); setReason(""); }}>
        <option value="">Choose an action…</option><option value="reject">Reject</option><option value="advance">Advance</option><option value="hold">Put on hold</option><option value="withdraw">Record withdrawal</option><option value="tag">Add a tag</option><option value="email">Email them</option>
      </select></label>
        {action === "email" ? null : action === "tag" ? <label>Tag to add<input list="bulk-tag-names" value={tagName} maxLength={40} placeholder="Tag name" onChange={e => setTagName(e.target.value)} />
          <datalist id="bulk-tag-names">{knownTags.map(tag => <option key={tag.id} value={tag.name} />)}</datalist></label>
        : action === "advance" ? <label>Target stage<select value={stage} onChange={e => setStage(e.target.value)}><option value="">Choose stage…</option>{board.columns.map(c => <option key={c.job_stage_id} value={c.job_stage_id}>{c.stage_name}</option>)}</select></label> :
          <label>Reason<select value={reason} onChange={e => setReason(e.target.value)}><option value="">Choose reason…</option>{choices.map(r => <option key={r.id} value={r.id}>{r.label}{r.requires_note ? " (note required)" : ""}</option>)}</select></label>}
        {action !== "tag" && action !== "email" && <label>Note<textarea value={note} onChange={e => setNote(e.target.value)} maxLength={4000} /></label>}
      </div>{action === "email" ? <BulkEmailForm
        candidateIds={[...new Set(board.cards.filter(card => selected.includes(card.application_id)).map(card => card.candidate_id))]}
        onCancel={() => setAction("")}
        onDone={result => { setAction(""); setSelected([]); setMessage(`${result.said}${result.skipped.length ? ` Not emailed: ${result.skipped.map(row => `${row.name} (${row.reason})`).join("; ")}` : ""}`); }} />
      : <button disabled={!action || !selected.length || selected.length > 200 || (action === "tag" ? !tagName.trim() : action === "advance" ? !stage : !reason)} onClick={() => void submit()}>Apply to {selected.length} candidate{selected.length === 1 ? "" : "s"}</button>}
    </fieldset>{message && <p role="status">{message}</p>}
  </details>;
}

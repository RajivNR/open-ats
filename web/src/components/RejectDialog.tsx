/**
 * Choosing a rejection reason.
 *
 * The reason is not optional and cannot be free text, because the database
 * refuses a rejection without a code. That constraint is the product feature
 * the research asked for: it is what makes "why did we reject these two
 * hundred people" a query rather than a reading exercise.
 *
 * So this has to be fast enough that nobody resents it. Type to filter, arrows
 * to move, Enter to confirm.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { api, type ReasonCode } from "../api/client";

interface Props {
  candidate: string;
  onCancel: () => void;
  onConfirm: (reasonCodeId: string, note: string, tell: boolean) => void;
  /** Offer to email the candidate as well; the label says what would be sent. */
  tellLabel?: string;
}

export function RejectDialog({ candidate, onCancel, onConfirm, tellLabel }: Props) {
  const [tell, setTell] = useState(true);
  const [codes, setCodes] = useState<ReasonCode[]>([]);
  const [filter, setFilter] = useState("");
  const [index, setIndex] = useState(0);
  const [note, setNote] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const filterRef = useRef<HTMLInputElement | null>(null);
  const noteRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    api
      .reasonCodes("rejection")
      .then(setCodes)
      .catch(() => setLoadError("Could not load reason codes."));
  }, []);

  useEffect(() => {
    filterRef.current?.focus();
  }, []);

  const matches = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    if (!needle) return codes;
    return codes.filter(
      (code) =>
        code.label.toLowerCase().includes(needle) ||
        code.code.toLowerCase().includes(needle),
    );
  }, [codes, filter]);

  const selected = matches[Math.min(index, Math.max(matches.length - 1, 0))] ?? null;
  const noteRequired = selected?.requires_note ?? false;
  const canConfirm = selected !== null && (!noteRequired || note.trim().length > 0);

  // Move focus to the note as soon as a code that needs one is selected, so the
  // keyboard path never dead-ends on a disabled button.
  useEffect(() => {
    if (noteRequired) noteRef.current?.focus();
  }, [noteRequired, selected?.id]);

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      onCancel();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setIndex((i) => Math.min(i + 1, Math.max(matches.length - 1, 0)));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setIndex((i) => Math.max(i - 1, 0));
      return;
    }
    if (event.key === "Enter" && !event.shiftKey && canConfirm && selected) {
      event.preventDefault();
      onConfirm(selected.id, note, !!tellLabel && tell);
    }
  }

  return (
    <div className="overlay" onKeyDown={onKeyDown} role="dialog" aria-modal="true">
      <div className="card dialog">
        <h2>Reject {candidate}</h2>
        <p className="muted">
          Every rejection is recorded with a reason. This is what makes the funnel
          reportable later.
        </p>

        {loadError && <p className="error">{loadError}</p>}

        <input
          ref={filterRef}
          value={filter}
          placeholder="Filter reasons…"
          onChange={(event) => {
            setFilter(event.target.value);
            setIndex(0);
          }}
        />

        <ul className="reasons">
          {matches.map((code, position) => (
            <li
              key={code.id}
              className={position === index ? "selected" : ""}
              onClick={() => setIndex(position)}
            >
              <strong>{code.label}</strong>
              {code.description && <span className="muted">{code.description}</span>}
              {code.requires_note && <span className="badge">note required</span>}
            </li>
          ))}
          {matches.length === 0 && <li className="muted">No reason matches that.</li>}
        </ul>

        <label htmlFor="note">
          Note {noteRequired ? <span className="required">required</span> : "(optional)"}
        </label>
        <textarea
          id="note"
          ref={noteRef}
          rows={2}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />

        {tellLabel && <label className="check">
          <input type="checkbox" checked={tell} onChange={(event) => setTell(event.target.checked)} />
          {tellLabel}
        </label>}

        <div className="dialog-actions">
          <button type="button" className="link" onClick={onCancel}>
            Cancel <kbd>Esc</kbd>
          </button>
          <button
            type="button"
            disabled={!canConfirm}
            onClick={() => selected && onConfirm(selected.id, note, !!tellLabel && tell)}
          >
            Reject <kbd>Enter</kbd>
          </button>
        </div>
      </div>
    </div>
  );
}

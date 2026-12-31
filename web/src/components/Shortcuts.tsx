/** The keyboard map. If this list gets long, the design has gone wrong. */

const KEYS: Array<[string, string]> = [
  ["j / ↓", "Next candidate"],
  ["k / ↑", "Previous candidate"],
  ["h / ←", "Previous stage"],
  ["l / →", "Next stage"],
  ["Shift H / ←", "Move the candidate back a stage"],
  ["Shift L / →", "Move the candidate on a stage"],
  ["Enter / a", "Advance to the next stage"],
  ["r", "Reject, with a reason"],
  ["o", "Open the candidate's profile"],
  ["?", "This list"],
  ["Esc", "Close"],
];

export function Shortcuts({ onClose }: { onClose: () => void }) {
  return (
    <div
      className="overlay"
      role="dialog"
      aria-modal="true"
      tabIndex={-1}
      ref={(node) => node?.focus()}
      onKeyDown={(event) => event.key === "Escape" && onClose()}
      onClick={onClose}
    >
      <div className="card dialog" onClick={(event) => event.stopPropagation()}>
        <h2>Keyboard</h2>
        <p className="muted">
          Moving someone forward is one key. Rejecting is two, and the second is the
          reason. Cards can also be dragged between stages with the mouse.
        </p>
        <dl className="shortcuts">
          {KEYS.map(([key, meaning]) => (
            <div key={key}>
              <dt>
                <kbd>{key}</kbd>
              </dt>
              <dd>{meaning}</dd>
            </div>
          ))}
        </dl>
        <button type="button" onClick={onClose}>
          Close
        </button>
      </div>
    </div>
  );
}

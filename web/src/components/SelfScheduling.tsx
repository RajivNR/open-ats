/**
 * Letting the candidate choose their interview time.
 *
 * The scheduling form offers this beside setting a time directly. The recruiter
 * either picks the times, which needs nobody's calendar, or offers whatever the
 * panel's weekly hours leave free. Checking the times first shows exactly what
 * the candidate will see, and which picked times clash with other interviews.
 */

import { useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import {
  absoluteLink,
  browserTimeZone,
  byDay,
  formatDay,
  formatTime,
  scheduling,
  type IssuedLink,
  type SchedulingOptions,
  type SchedulingPreview,
  type SchedulingRequestRow,
} from "../api/scheduling";

export type ChoiceSettings = {
  mode: "offered_times" | "availability";
  duration: number;
  offered: string[];
  from: string;
  to: string;
  notice: number;
  buffer: number;
  expires: number;
  email: boolean;
  note: string;
};

const DURATIONS = [15, 30, 45, 60, 90, 120];
const NOTICE = [[0, "No minimum"], [60, "1 hour"], [240, "4 hours"], [1440, "1 day"], [2880, "2 days"]] as const;
const BUFFERS = [0, 10, 15, 30];

function dateInput(offsetDays: number): string {
  const day = new Date(Date.now() + offsetDays * 86400000);
  return new Date(day.getTime() - day.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export function defaultChoice(): ChoiceSettings {
  return { mode: "offered_times", duration: 60, offered: [""], from: dateInput(1), to: dateInput(7),
    notice: 240, buffer: 0, expires: 7, email: true, note: "" };
}

/** The request as the API wants it, in this browser's zone. */
export function choiceOptions(settings: ChoiceSettings, participants: string[]): SchedulingOptions {
  const endDay = settings.to ? new Date(`${settings.to}T00:00`) : null;
  if (endDay) endDay.setDate(endDay.getDate() + 1);
  return {
    mode: settings.mode,
    duration_minutes: settings.duration,
    participant_user_ids: participants,
    offered_starts: settings.mode === "offered_times"
      ? settings.offered.filter(Boolean).map(value => new Date(value).toISOString()) : [],
    window_start: settings.mode === "availability" && settings.from ? new Date(`${settings.from}T00:00`).toISOString() : null,
    window_end: settings.mode === "availability" && endDay ? endDay.toISOString() : null,
    min_notice_minutes: settings.notice,
    buffer_minutes: settings.buffer,
    timezone: browserTimeZone(),
  };
}

export function ChoiceFields({ applicationId, value, onChange, participants }: {
  applicationId: string;
  value: ChoiceSettings;
  onChange: (next: ChoiceSettings) => void;
  participants: string[];
}) {
  const [preview, setPreview] = useState<SchedulingPreview | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const set = (change: Partial<ChoiceSettings>) => { setPreview(null); onChange({ ...value, ...change }); };

  async function check() {
    setChecking(true); setError("");
    try {
      setPreview(await scheduling.preview(applicationId, choiceOptions(value, participants)));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not check those times.");
    } finally {
      setChecking(false);
    }
  }

  return (
    <fieldset className="choice-fields">
      <legend>What the candidate can choose from</legend>
      <label className="check inline"><input type="radio" name={`choice-mode-${applicationId}`} checked={value.mode === "offered_times"}
        onChange={() => set({ mode: "offered_times" })} />Times I pick</label>
      <label className="check inline"><input type="radio" name={`choice-mode-${applicationId}`} checked={value.mode === "availability"}
        onChange={() => set({ mode: "availability" })} />Any time the interviewers are free</label>
      <p className="muted">
        {value.mode === "offered_times"
          ? "Only these times are offered. Check times shows any that clash with an interview or a connected calendar."
          : "Offers every time inside each interviewer's weekly hours, less their interviews in openATS and anything busy in a calendar they have connected."}
      </p>

      <div className="pair">
        <div>
          <label htmlFor={`choice-duration-${applicationId}`}>Length</label>
          <select id={`choice-duration-${applicationId}`} value={value.duration} onChange={e => set({ duration: Number(e.target.value) })}>
            {DURATIONS.map(minutes => <option key={minutes} value={minutes}>{minutes} minutes</option>)}
          </select>
        </div>
        <div>
          <label htmlFor={`choice-notice-${applicationId}`}>Minimum notice</label>
          <select id={`choice-notice-${applicationId}`} value={value.notice} onChange={e => set({ notice: Number(e.target.value) })}>
            {NOTICE.map(([minutes, label]) => <option key={minutes} value={minutes}>{label}</option>)}
          </select>
        </div>
      </div>

      {value.mode === "offered_times" ? (
        <div className="offered-times">
          {value.offered.map((offered, index) => (
            <div key={index} className="availability-row">
              <input type="datetime-local" aria-label={`Offered time ${index + 1}`} value={offered}
                onChange={e => set({ offered: value.offered.map((v, i) => (i === index ? e.target.value : v)) })} />
              {value.offered.length > 1 && (
                <button type="button" className="link" onClick={() => set({ offered: value.offered.filter((_, i) => i !== index) })}>
                  Remove time {index + 1}
                </button>
              )}
            </div>
          ))}
          {value.offered.length < 20 && (
            <button type="button" className="link" onClick={() => set({ offered: [...value.offered, ""] })}>Add another time</button>
          )}
        </div>
      ) : (
        <div className="pair">
          <div>
            <label htmlFor={`choice-from-${applicationId}`}>From</label>
            <input id={`choice-from-${applicationId}`} type="date" value={value.from} onChange={e => set({ from: e.target.value })} />
          </div>
          <div>
            <label htmlFor={`choice-to-${applicationId}`}>Until</label>
            <input id={`choice-to-${applicationId}`} type="date" value={value.to} onChange={e => set({ to: e.target.value })} />
          </div>
          <div>
            <label htmlFor={`choice-buffer-${applicationId}`}>Gap around other interviews</label>
            <select id={`choice-buffer-${applicationId}`} value={value.buffer} onChange={e => set({ buffer: Number(e.target.value) })}>
              {BUFFERS.map(minutes => <option key={minutes} value={minutes}>{minutes ? `${minutes} minutes` : "None"}</option>)}
            </select>
          </div>
        </div>
      )}

      <div className="pair">
        <div>
          <label htmlFor={`choice-expires-${applicationId}`}>Link works for</label>
          <select id={`choice-expires-${applicationId}`} value={value.expires} onChange={e => set({ expires: Number(e.target.value) })}>
            {[3, 7, 14, 30].map(days => <option key={days} value={days}>{days} days</option>)}
          </select>
        </div>
      </div>
      <label className="check"><input type="checkbox" checked={value.email} onChange={e => set({ email: e.target.checked })} />
        Email the link to the candidate</label>
      {value.email && <>
        <label htmlFor={`choice-note-${applicationId}`}>Note for the email (optional)</label>
        <textarea id={`choice-note-${applicationId}`} maxLength={2000} value={value.note} onChange={e => set({ note: e.target.value })} />
      </>}

      <button type="button" className="secondary" disabled={checking} onClick={() => void check()}>
        {checking ? "Checking…" : "Check times"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
      {preview && <PreviewResult preview={preview} />}
    </fieldset>
  );
}

function PreviewResult({ preview }: { preview: SchedulingPreview }) {
  if (preview.without_hours.length) {
    return <p className="error" role="status">No times until these interviewers set their interview hours: {preview.without_hours.join(", ")}.
      Each person sets theirs in <Link to="/account?tab=availability">Account → Interview availability</Link>, or leave them off the panel for now.</p>;
  }
  const bookable = preview.slots.filter(slot => !slot.busy?.length);
  const unreadable = preview.unreadable_calendars ?? [];
  return (
    <div className="choice-preview" role="status">
      {unreadable.length > 0 && (
        <p className="error">Could not check these calendars just now, so times may clash with meetings there: {unreadable.join("; ")}</p>
      )}
      <p><strong>{bookable.length === 0 ? "The candidate would have no times to choose from." : `The candidate would see ${bookable.length} time${bookable.length === 1 ? "" : "s"}.`}</strong></p>
      <ul>
        {byDay(preview.slots).slice(0, 7).map(([day, slots]) => (
          <li key={day}>{day}: {slots.map(slot => slot.busy?.length
            ? `${formatTime(slot.start)} (clashes: ${slot.busy.join(", ")})`
            : formatTime(slot.start)).join(", ")}</li>
        ))}
      </ul>
    </div>
  );
}

/** The link, shown once: only its hash is kept, so a lost link is replaced rather than found. */
export function IssuedLinkPanel({ issued, onClose }: { issued: IssuedLink; onClose: () => void }) {
  const link = absoluteLink(issued.link);
  const [copied, setCopied] = useState(false);
  return (
    <div className="issued-link" role="status">
      <strong>Scheduling link ready</strong>
      <p className="muted">
        {issued.emailed ? "It has been emailed to the candidate. " : issued.email_note ? `Not emailed: ${issued.email_note} ` : ""}
        This is the only time the link is shown. Issue a new one if it is lost.
      </p>
      <input readOnly aria-label="Scheduling link" value={link} onFocus={e => e.target.select()} />
      <div className="schedule-actions">
        <button type="button" className="secondary" onClick={() => {
          void navigator.clipboard?.writeText(link).then(() => setCopied(true)).catch(() => setCopied(false));
        }}>{copied ? "Copied" : "Copy link"}</button>
        <button type="button" className="link" onClick={onClose}>Done</button>
      </div>
    </div>
  );
}

/** Where an interview's scheduling link stands, on the interview it belongs to. */
export function RequestStatus({ applicationId, request, canManage, onChanged }: {
  applicationId: string;
  request: SchedulingRequestRow;
  canManage: boolean;
  onChanged: () => Promise<void>;
}) {
  const [issued, setIssued] = useState<IssuedLink | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await action(); await onChanged(); }
    catch (caught) { setError(caught instanceof ApiError ? caught.message : "That did not work."); }
    finally { setBusy(false); }
  }

  const waiting = request.state === "awaiting_candidate" || request.state === "expired";
  const summary = request.state === "awaiting_candidate"
    ? `Waiting for the candidate to choose a time. The link works until ${formatDay(request.expires_at)}.`
    : request.state === "expired" ? "The scheduling link expired before the candidate chose a time."
    : request.state === "booked" && !request.booked_at ? "A time was set directly. The candidate's link shows it and can still move it."
    : request.state === "booked" ? `The candidate chose this time${request.candidate_changes ? ` and has changed it ${request.candidate_changes} time${request.candidate_changes === 1 ? "" : "s"}` : ""}.`
    : "The scheduling link is no longer active.";
  const offered = request.mode === "offered_times" ? request.offered_times : [];

  return (
    <div className="request-status">
      <span className="muted">{summary}{request.issued_by_name ? ` Sent by ${request.issued_by_name}.` : ""}</span>
      {waiting && offered.length > 0 && (
        <span className="muted">Offered: {offered.map(slot => `${formatDay(slot.start)} ${formatTime(slot.start)}`).join("; ")}</span>
      )}
      {waiting && request.mode === "availability" && request.window_start && request.window_end && (
        <span className="muted">Offering the panel's free time, {formatDay(request.window_start)} to {formatDay(new Date(new Date(request.window_end).getTime() - 1).toISOString())}.</span>
      )}
      {canManage && waiting && (
        <div className="entry-actions">
          <button type="button" className="link" disabled={busy}
            onClick={() => void run(async () => setIssued(await scheduling.reissue(applicationId, request.id, true)))}>
            Send a new link
          </button>
          <button type="button" className="link" disabled={busy}
            onClick={() => void run(() => scheduling.cancel(applicationId, request.id))}>
            Withdraw the link
          </button>
        </div>
      )}
      {issued && <IssuedLinkPanel issued={issued} onClose={() => setIssued(null)} />}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

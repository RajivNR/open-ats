/**
 * The hours someone is willing to interview in, each week.
 *
 * Scheduling links that offer times from availability read these, less the
 * interviews the person already has in openATS. Times are kept in the person's own
 * zone, so a daylight-saving change does not move their working day.
 */

import { useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { scheduling, timeZones, zoneOption, type WeeklyHoursRow } from "../api/scheduling";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

type Stretch = { weekday: number; start: string; end: string };

function short(time: string): string {
  return time.slice(0, 5);
}

export function AvailabilitySettings() {
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [stretches, setStretches] = useState<Stretch[]>([]);
  const [loadError, setLoadError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    scheduling.myAvailability()
      .then(saved => {
        if (!live) return;
        // Nothing saved yet comes back as UTC; start from the zone this browser is in.
        const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
        setTimeZone(!saved.hours?.length && saved.timezone === "UTC" && here ? here : saved.timezone);
        setStretches((saved.hours ?? []).map((row: WeeklyHoursRow) => ({ weekday: row.weekday, start: short(row.start), end: short(row.end) })));
      })
      .catch(() => { if (live) setLoadError(true); });
    return () => { live = false; };
  }, []);

  function update(index: number, change: Partial<Stretch>) {
    setStretches(rows => rows.map((row, i) => (i === index ? { ...row, ...change } : row)));
    setMessage("");
  }

  function addWorkingWeek() {
    setStretches(rows => [...rows, ...[1, 2, 3, 4, 5].map(weekday => ({ weekday, start: "09:00", end: "17:00" }))]);
    setMessage("");
  }

  const invalid = stretches.some(row => !row.start || !row.end || row.end <= row.start);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!timeZone || invalid) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const saved = await scheduling.setMyAvailability({ timezone: timeZone, hours: stretches });
      setStretches((saved.hours ?? []).map(row => ({ weekday: row.weekday, start: short(row.start), end: short(row.end) })));
      setMessage(saved.hours?.length ? "Saved. Scheduling links now offer these hours." : "Saved. You have no interview hours, so links will not offer your time.");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not save your hours.");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <section className="form-card apply"><h2>Interview hours</h2><p className="error" role="alert">Could not load your interview hours.</p></section>;
  if (timeZone === null) return <section className="form-card apply"><h2>Interview hours</h2><p className="muted">Loading…</p></section>;

  const ordered = stretches.map((row, index) => ({ row, index })).sort((a, b) => a.row.weekday - b.row.weekday || a.row.start.localeCompare(b.row.start));

  return (
    <form className="form-card apply availability-settings" onSubmit={save} aria-label="Interview hours">
      <h2>Interview hours</h2>
      <p className="muted">When candidates may book interviews with you from a scheduling link. Interviews you already have in openATS are left out automatically.</p>
      <label htmlFor="availability-zone">Time zone</label>
      <select id="availability-zone" value={timeZone} onChange={e => { setTimeZone(e.target.value); setMessage(""); }}>
        {timeZones(timeZone).map(zone => <option key={zone} value={zone}>{zoneOption(zone)}</option>)}
      </select>
      {stretches.length === 0 && <p className="muted">No hours yet.</p>}
      {ordered.map(({ row, index }) => (
        <div key={index} className="availability-row">
          <label><span className="sr-only">Day</span>
            <select aria-label={`Day for hours ${index + 1}`} value={row.weekday} onChange={e => update(index, { weekday: Number(e.target.value) })}>
              {DAYS.map((day, i) => <option key={day} value={i + 1}>{day}</option>)}
            </select>
          </label>
          <input type="time" aria-label={`${DAYS[row.weekday - 1]} from`} value={row.start} onChange={e => update(index, { start: e.target.value })} />
          <span aria-hidden="true">to</span>
          <input type="time" aria-label={`${DAYS[row.weekday - 1]} until`} value={row.end} onChange={e => update(index, { end: e.target.value })} aria-invalid={!!row.end && row.end <= row.start} />
          <button type="button" className="link" onClick={() => { setStretches(rows => rows.filter((_, i) => i !== index)); setMessage(""); }}>
            Remove {DAYS[row.weekday - 1]} {row.start}
          </button>
        </div>
      ))}
      {invalid && <p className="error">Each stretch must end after it starts.</p>}
      <div className="schedule-actions">
        <button type="button" className="secondary" onClick={() => { setStretches(rows => [...rows, { weekday: 1, start: "09:00", end: "17:00" }]); setMessage(""); }}>Add hours</button>
        {stretches.length === 0 && <button type="button" className="secondary" onClick={addWorkingWeek}>Add Monday to Friday, 9 to 5</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <button type="submit" disabled={busy || invalid}>{busy ? "Saving…" : "Save interview hours"}</button>
    </form>
  );
}

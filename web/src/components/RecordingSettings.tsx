import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { interviewRecordingsApi, type RecordingSettingView } from "../api/interviewRecordings";
import { TranscriptionSettings } from "./TranscriptionSettings";

type RecordingSetting = RecordingSettingView;

const MODES: { value: RecordingSetting["mode"]; label: string; hint: string }[] = [
  { value: "all", label: "Memos and interviews", hint: "Interviewers record their own memos, and the interview itself once the candidate agrees." },
  { value: "memos", label: "Memos only", hint: "Interviewers record their own thoughts. The candidate is never recorded." },
  { value: "off", label: "Off", hint: "Nothing new is recorded. Recordings already made are deleted as planned." },
];

/** Administrators decide whether interviews are recorded, for how long recordings are kept, who sees them, and
 * whether a transcript is made of each. */
export function RecordingSettings() {
  return <div className="settings-stack">
    <RecordingRules />
    <TranscriptionSettings />
  </div>;
}

function RecordingRules() {
  const [setting, setSetting] = useState<RecordingSetting | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    interviewRecordingsApi.setting().then(setSetting)
      .catch((caught) => setError(errorMessage(caught, "Could not load the recording setting.")));
  }, []);

  const change = (patch: Partial<RecordingSetting>) => {
    setSetting((current) => current ? { ...current, ...patch } : current);
    setMessage("");
  };

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!setting) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const { mode, retention_days, panel_sharing, ask_in_invites } = setting;
      setSetting(await interviewRecordingsApi.saveSetting({ mode, retention_days, panel_sharing, ask_in_invites }));
      setMessage("Saved.");
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the setting."));
    } finally {
      setBusy(false);
    }
  }

  return <form className="card notes-card settings-section recording-settings" aria-label="Interview recording" onSubmit={(event) => void save(event)}>
    <h3>Interview recording</h3>
    <p className="section-intro">
      Interviewers record from their interview notes. A recording of the interview itself always needs the candidate’s
      agreement first, given in their candidate portal or out loud to the interviewer, and saying no deletes it.
    </p>
    {!setting ? !error && <p className="muted">Loading…</p> : <>
      <fieldset>
        <legend>What may be recorded</legend>
        {MODES.map((mode) => <label key={mode.value} className="check recording-mode">
          <input type="radio" name="recording-mode" checked={setting.mode === mode.value} onChange={() => change({ mode: mode.value })} />
          <span><strong>{mode.label}</strong><span className="muted">{mode.hint}</span></span>
        </label>)}
      </fieldset>
      <label className="recording-retention">Delete recordings after
        <span><input type="number" min={1} max={365} required value={setting.retention_days}
          onChange={(event) => change({ retention_days: Number(event.target.value) })} /> days</span>
        <span className="muted">Counted from the end of the interview. A shorter period also shortens recordings already made; a longer one applies to new recordings.</span>
      </label>
      <label className="check"><input type="checkbox" checked={setting.panel_sharing} disabled={setting.mode === "off"}
        onChange={(event) => change({ panel_sharing: event.target.checked })} />
        Interviewers may share a recording with the rest of the interview panel</label>
      <label className="check"><input type="checkbox" checked={setting.ask_in_invites} disabled={setting.mode !== "all"}
        onChange={(event) => change({ ask_in_invites: event.target.checked })} />
        Ask every candidate about recording in their interview invitation</label>
      <p className="muted">Turning sharing off takes back every share. What the candidate is told follows these settings,
        including <a href="#transcripts">transcripts</a>{setting.transcripts ? ", which are on" : " once they are on"}.</p>
      <div className="recording-settings-actions">
        <button type="submit" disabled={busy}>{busy ? "Saving…" : "Save recording settings"}</button>
        {message && <span role="status" className="muted">{message}</span>}
      </div>
    </>}
    {error && <p role="alert" className="error">{error}</p>}
  </form>;
}

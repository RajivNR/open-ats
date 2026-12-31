import { useEffect, useMemo, useState, type ReactNode } from "react";
import { errorMessage } from "../api/client";
import { interviewRecordingsApi as recordingsApi, type Transcript } from "../api/interviewRecordings";

type Props = {
  interviewId: string;
  recordingId: string;
  label: string;
  /** The recording's player, to play from a line and follow along. */
  player: () => HTMLMediaElement | undefined;
  seek: (seconds: number) => void;
  /** Adds a quoted line to the notes beside the recorder. */
  onQuote?: (text: string) => void;
};

function clock(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  const h = Math.floor(whole / 3600), m = Math.floor((whole % 3600) / 60), s = whole % 60;
  const mmss = `${String(m).padStart(h ? 2 : 1, "0")}:${String(s).padStart(2, "0")}`;
  return h ? `${h}:${mmss}` : mmss;
}

/** The words, with what was searched for marked. */
function highlighted(text: string, search: string): ReactNode {
  if (!search) return text;
  const parts: ReactNode[] = [];
  const lower = text.toLowerCase();
  let from = 0;
  for (let at = lower.indexOf(search); at !== -1; at = lower.indexOf(search, from)) {
    if (at > from) parts.push(text.slice(from, at));
    parts.push(<mark key={at}>{text.slice(at, at + search.length)}</mark>);
    from = at + search.length;
  }
  parts.push(text.slice(from));
  return parts;
}

/** A recording's transcript: search it, play from any line, quote a line into the notes. */
export function RecordingTranscript({ interviewId, recordingId, label, player, seek, onQuote }: Props) {
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [now, setNow] = useState(-1);

  useEffect(() => {
    let live = true;
    recordingsApi.transcript(interviewId, recordingId).then((row) => { if (live) setTranscript(row); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "The transcript could not load.")); });
    return () => { live = false; };
  }, [interviewId, recordingId]);

  // The line being played, followed as the recording plays.
  useEffect(() => {
    const element = player();
    if (!element) return;
    const follow = () => setNow(element.paused && element.currentTime === 0 ? -1 : element.currentTime);
    element.addEventListener("timeupdate", follow);
    element.addEventListener("seeked", follow);
    return () => { element.removeEventListener("timeupdate", follow); element.removeEventListener("seeked", follow); };
  }, [player, transcript]);

  const wanted = search.trim().toLowerCase();
  const lines = useMemo(() => transcript?.segments ?? [], [transcript]);
  const shown = wanted ? lines.filter((line) => line.text.toLowerCase().includes(wanted)) : lines;

  if (error) return <p role="alert" className="error">{error}</p>;
  if (!transcript) return <p className="muted">Loading the transcript…</p>;
  if (lines.length === 0) return <p className="muted">No speech was heard in this recording.</p>;

  return <div className="recording-transcript" role="group" aria-label={`Transcript of ${label}`}>
    <div className="recording-transcript-head">
      <label className="sr-only" htmlFor={`transcript-search-${recordingId}`}>Search the transcript</label>
      <input id={`transcript-search-${recordingId}`} type="search" placeholder="Search the transcript"
        value={search} onChange={(event) => setSearch(event.target.value)} />
      <span role="status" className="muted">
        {wanted ? `${shown.length} of ${lines.length} lines` : `${lines.length} lines`}
      </span>
    </div>
    <p className="muted recording-transcript-note">
      Made by a speech-to-text service, which can mishear names and terms. Check the recording before you quote it.
    </p>
    {shown.length === 0 ? <p className="muted">Nothing in the transcript matches “{search.trim()}”.</p>
      : <ol className="recording-transcript-lines">
        {shown.map((line) => {
          const playing = now >= line.start && now < Math.max(line.end, line.start + 0.5);
          return <li key={`${line.start}-${line.text.slice(0, 20)}`} className={playing ? "playing" : undefined}
            aria-current={playing ? "true" : undefined}>
            <button type="button" className="link recording-transcript-time" aria-label={`Play from ${clock(line.start)}`}
              onClick={() => seek(line.start)}>{clock(line.start)}</button>
            <span className="recording-transcript-text">{highlighted(line.text, wanted)}</span>
            {onQuote && <button type="button" className="link recording-transcript-quote"
              aria-label={`Add the line at ${clock(line.start)} to your notes`}
              onClick={() => onQuote(`[${clock(line.start)}] “${line.text}” `)}>Add to notes</button>}
          </li>;
        })}
      </ol>}
  </div>;
}

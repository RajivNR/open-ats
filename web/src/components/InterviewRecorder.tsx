import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError, errorMessage } from "../api/client";
import {
  interviewRecordingsApi as recordingsApi, RECORDING_SETTINGS, TRANSCRIPT_SETTINGS,
  type Recording, type RecordingKind, type RecordingSource, type Recordings,
} from "../api/interviewRecordings";
import { useIdentity } from "../auth";
import { RecordingTranscript } from "./RecordingTranscript";
import { Icon, ConfirmRemove } from "./ui";

// Each chunk is uploaded as soon as the browser hands it over, so a crash loses
// seconds, not the interview.
const CHUNK_MS = 10_000;
const AUDIO_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
const VIDEO_TYPES = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"];
const UPLOAD_ATTEMPTS = 5;
// A video also records its sound alone, small enough for a speech-to-text
// service to take in one request: about 14 MB an hour.
const SOUND_BITS_PER_SECOND = 32_000;
// Quieter than this for this long, while recording, and nobody is being heard.
const SILENT_LEVEL = 0.015;
const SILENT_MS = 6000;
const DEVICES_KEY = "ats.recording-devices";
// How often to look again while a transcript is being made.
const TRANSCRIPT_POLL_MS = 8000;

type Devices = { mic?: string; camera?: string };
type Capture = { stream: MediaStream; release: () => void; warning?: string };
type Track = { recorder: MediaRecorder; seq: number; queue: Promise<void>; failed: boolean };
type Active = Track & {
  id: string; kind: RecordingKind; release: () => void;
  started: number; pausedAt: number | null; pausedTotal: number;
  /** The sound-only copy beside a video, for its transcript. */
  sound: Track | null;
};
type Live = { id: string; kind: RecordingKind; source: RecordingSource; paused: boolean; marks: number };

export function recordingSupported() {
  return typeof MediaRecorder !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia);
}

function callCaptureSupported() {
  return Boolean(navigator.mediaDevices?.getDisplayMedia);
}

function stopTracks(stream: MediaStream | null) {
  stream?.getTracks().forEach((track) => track.stop());
}

function savedDevices(): Devices {
  try { return JSON.parse(window.localStorage.getItem(DEVICES_KEY) ?? "{}") as Devices; } catch { return {}; }
}

function rememberDevices(devices: Devices) {
  try { window.localStorage.setItem(DEVICES_KEY, JSON.stringify(devices)); } catch { /* Only a convenience. */ }
}

/** The chosen device, or the default when it has gone since it was chosen. */
async function userMedia(audio: string | undefined, video: string | undefined | false) {
  const want = (id: string | undefined) => (id ? { deviceId: { exact: id } } : true);
  try {
    return await navigator.mediaDevices.getUserMedia({ audio: want(audio), video: video === false ? false : want(video) });
  } catch (caught) {
    const gone = caught instanceof DOMException && (caught.name === "OverconstrainedError" || caught.name === "NotFoundError");
    if (!gone || (!audio && !video)) throw caught;
    return navigator.mediaDevices.getUserMedia({ audio: true, video: video !== false });
  }
}

/** The camera, the microphone, or a shared call tab mixed with the interviewer's microphone. */
async function capture(source: RecordingSource, devices: Devices, acquired: (stream: MediaStream) => void): Promise<Capture> {
  if (source !== "call") {
    const stream = await userMedia(devices.mic, source === "camera" ? devices.camera : false);
    acquired(stream);
    return { stream, release: () => stopTracks(stream) };
  }
  const shared = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
  acquired(shared);
  let mic: MediaStream | null = null;
  try { mic = await userMedia(devices.mic, false); } catch { /* The call's own sound still records. */ }
  if (mic) acquired(mic);
  let context: AudioContext | null = null;
  try {
    context = new AudioContext();
    const mix = context.createMediaStreamDestination();
    for (const stream of [shared, mic]) {
      if (stream && stream.getAudioTracks().length > 0) context.createMediaStreamSource(stream).connect(mix);
    }
    return {
      stream: new MediaStream([...shared.getVideoTracks(), ...mix.stream.getAudioTracks()]),
      warning: shared.getAudioTracks().length > 0 ? undefined
        : "The call’s sound is not being recorded. To include it, stop, record the call again, share the call’s browser tab and switch on “Share tab audio”.",
      release: () => { stopTracks(shared); stopTracks(mic); void context?.close(); },
    };
  } catch (caught) {
    stopTracks(shared);
    stopTracks(mic);
    if (context) void context.close();
    throw caught;
  }
}

/** How loud the recording is, 0 to 1, sampled a few times a second. Nothing where the browser cannot tell. */
function listen(stream: MediaStream, onLevel: (level: number) => void): () => void {
  if (typeof AudioContext === "undefined" || stream.getAudioTracks().length === 0) return () => {};
  let context: AudioContext | null = null;
  try {
    context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    context.createMediaStreamSource(stream).connect(analyser);
    const samples = new Uint8Array(analyser.fftSize);
    const timer = window.setInterval(() => {
      analyser.getByteTimeDomainData(samples);
      let sum = 0;
      for (const sample of samples) sum += ((sample - 128) / 128) ** 2;
      onLevel(Math.min(1, Math.sqrt(sum / samples.length) * 4));
    }, 150);
    return () => { window.clearInterval(timer); void context?.close(); };
  } catch {
    if (context) void context.close();
    return () => {};
  }
}

function captureProblem(caught: unknown, source: RecordingSource): string {
  const name = caught instanceof DOMException ? caught.name : "";
  const device = source === "microphone" ? "microphone" : source === "camera" ? "camera and microphone" : "screen";
  if (name === "NotAllowedError") return `Recording needs your permission to use the ${device}. Allow it in the browser and try again.`;
  if (name === "NotFoundError") return `No ${device === "screen" ? "screen to share" : device} was found.`;
  if (name === "NotReadableError") return `The ${device} is in use by another app. Close it there and try again.`;
  return errorMessage(caught, "Recording could not start.");
}

function pickType(video: boolean) {
  const list = video ? VIDEO_TYPES : AUDIO_TYPES;
  return list.find((type) => MediaRecorder.isTypeSupported?.(type)) ?? "";
}

const wait = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

/** Retries what a dropped connection or a busy server would cause; the API's refusals stop at once. */
async function sendChunk(interviewId: string, recordingId: string, seq: number, chunk: Blob, sound = false) {
  const upload = sound ? recordingsApi.uploadSoundPart : recordingsApi.uploadPart;
  for (let attempt = 1; ; attempt += 1) {
    try { await upload(interviewId, recordingId, seq, chunk); return; } catch (caught) {
      const refused = caught instanceof ApiError && caught.status < 500 && caught.status !== 408 && caught.status !== 429;
      if (refused || attempt >= UPLOAD_ATTEMPTS) throw caught;
      await wait(1000 * 2 ** (attempt - 1));
    }
  }
}

/** Stops a recorder and resolves once it has handed over its last chunk. */
function stopped(recorder: MediaRecorder) {
  return new Promise<void>((resolve) => {
    if (recorder.state === "inactive") { resolve(); return; }
    recorder.addEventListener("stop", () => resolve(), { once: true });
    recorder.stop();
  });
}

/** A low bit rate recorder of the sound alone, or null where the browser cannot make one. */
function soundRecorder(stream: MediaStream) {
  const type = pickType(false);
  if (!type || stream.getAudioTracks().length === 0) return null;
  try {
    return new MediaRecorder(new MediaStream(stream.getAudioTracks()), { mimeType: type, audioBitsPerSecond: SOUND_BITS_PER_SECOND });
  } catch {
    return null;
  }
}

/** Seconds recorded so far, pauses left out, as the player will count them. */
function recordedSeconds(active: Active, now = Date.now()) {
  const paused = active.pausedTotal + (active.pausedAt ? now - active.pausedAt : 0);
  return Math.max(0, (now - active.started - paused) / 1000);
}

export function clock(seconds: number) {
  const whole = Math.max(0, Math.round(seconds));
  const h = Math.floor(whole / 3600), m = Math.floor((whole % 3600) / 60), s = whole % 60;
  const mmss = `${String(m).padStart(h ? 2 : 1, "0")}:${String(s).padStart(2, "0")}`;
  return h ? `${h}:${mmss}` : mmss;
}

export function recordingLabel(kind: RecordingKind, source: RecordingSource) {
  if (kind === "memo") return source === "microphone" ? "Voice memo" : "Video memo";
  return source === "call" ? "Interview · video call" : "Interview · in the room";
}

function when(iso: string) {
  const date = new Date(iso);
  const today = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(undefined, today ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" });
}

const EMAIL_STATUS: Record<string, string> = {
  queued: "waiting to be sent", sent: "sent", failed: "could not be sent", expired: "not sent in time",
};

type Props = {
  interviewId: string;
  candidateName: string;
  /** Text for the notes beside the recorder: "[12:40] " when a moment is marked, or a quoted transcript line. */
  onMark?: (text: string) => void;
};

export function InterviewRecorder({ interviewId, candidateName, onMark }: Props) {
  const [data, setData] = useState<Recordings | null>(null);
  const [loadError, setLoadError] = useState("");
  const [live, setLive] = useState<Live | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [silent, setSilent] = useState(false);
  const [pending, setPending] = useState(0);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [warning, setWarning] = useState("");
  const [asking, setAsking] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [available, setAvailable] = useState<MediaDeviceInfo[]>([]);
  const [devices, setDevices] = useState<Devices>(savedDevices);
  const [reading, setReading] = useState<Set<string>>(() => new Set());
  const identity = useIdentity();
  // Administrators change what this panel follows, so it links them there.
  const administers = Boolean(identity && ["owner", "admin"].includes(identity.role));
  const settingsLink = (to: string, text: string) => administers ? <> <Link to={to}>{text}</Link></> : null;
  const active = useRef<Active | null>(null);
  const mounted = useRef(true);
  const pendingStreams = useRef(new Set<MediaStream>());
  const stopListening = useRef<() => void>(() => {});
  const quietSince = useRef<number | null>(null);
  const stopRef = useRef<() => Promise<void>>(async () => {});
  const players = useRef(new Map<string, HTMLMediaElement>());

  const reload = useCallback(async () => {
    try {
      setData(await recordingsApi.list(interviewId));
      setLoadError("");
    } catch (caught) {
      setLoadError(errorMessage(caught, "Recordings could not load."));
    }
  }, [interviewId]);

  const findDevices = useCallback(async () => {
    try { setAvailable((await navigator.mediaDevices?.enumerateDevices?.()) ?? []); } catch { setAvailable([]); }
  }, []);

  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => { if (recordingSupported()) void findDevices(); }, [findDevices]);

  useEffect(() => {
    if (!live) return;
    const tick = () => {
      if (!active.current) return;
      setElapsed(recordedSeconds(active.current));
    };
    tick();
    const timer = window.setInterval(tick, 500);
    const warnBeforeLeaving = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warnBeforeLeaving);
    return () => { window.clearInterval(timer); window.removeEventListener("beforeunload", warnBeforeLeaving); };
  }, [live]);

  // A transcript on its way shows up without a reload of the page.
  const making = data?.recordings.some((row) => row.transcript?.status === "queued" || row.transcript?.status === "working");
  useEffect(() => {
    if (!making || live) return;
    const timer = window.setTimeout(() => { void reload(); }, TRANSCRIPT_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [making, live, data, reload]);

  // Leaving the page stops the recording; what was uploaded is kept.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      pendingStreams.current.forEach(stopTracks);
      pendingStreams.current.clear();
      void stopRef.current();
    };
  }, []);

  const hear = useCallback((value: number) => {
    setLevel(value);
    const current = active.current;
    if (!current || current.pausedAt) { quietSince.current = null; setSilent(false); return; }
    if (value >= SILENT_LEVEL) { quietSince.current = null; setSilent(false); return; }
    quietSince.current ??= Date.now();
    if (Date.now() - quietSince.current >= SILENT_MS) setSilent(true);
  }, []);

  const stop = useCallback(async () => {
    const current = active.current;
    if (!current) return;
    const seconds = Math.round(recordedSeconds(current));
    active.current = null;
    setBusy(true);
    stopListening.current();
    stopListening.current = () => {};
    await Promise.all([stopped(current.recorder), current.sound && stopped(current.sound.recorder)]);
    current.release();
    await Promise.all([current.queue, current.sound?.queue]);
    if (!current.failed) {
      try {
        await recordingsApi.finish(interviewId, current.id, seconds, Boolean(current.sound && !current.sound.failed));
      } catch (caught) {
        if (!(caught instanceof ApiError && caught.status === 422)) setError(errorMessage(caught, "The recording could not be finished."));
      }
    }
    setLive(null);
    setWarning("");
    setSilent(false);
    setLevel(0);
    setBusy(false);
    await reload();
  }, [interviewId, reload]);
  stopRef.current = stop;

  async function begin(kind: RecordingKind, source: RecordingSource) {
    if (active.current || busy) return;
    setError("");
    setWarning("");
    setBusy(true);
    setStarting(true);
    let captured: Capture;
    const acquired = (stream: MediaStream) => {
      if (mounted.current) pendingStreams.current.add(stream);
      else stopTracks(stream);
    };
    try { captured = await capture(source, devices, acquired); } catch (caught) {
      pendingStreams.current.clear();
      if (mounted.current) { setError(captureProblem(caught, source)); setBusy(false); setStarting(false); }
      return;
    }
    if (!mounted.current) { captured.release(); return; }
    const video = source !== "microphone";
    const type = pickType(video);
    let recorder: MediaRecorder;
    try {
      recorder = new MediaRecorder(captured.stream, {
        ...(type ? { mimeType: type } : {}), audioBitsPerSecond: 64_000, ...(video ? { videoBitsPerSecond: 1_000_000 } : {}),
      });
    } catch {
      pendingStreams.current.clear();
      captured.release();
      setError("This browser cannot record here. Try a current version of Chrome, Edge, Firefox or Safari.");
      setBusy(false);
      setStarting(false);
      return;
    }
    const sound = video ? soundRecorder(captured.stream) : null;
    let row: Recording;
    try {
      row = await recordingsApi.start(interviewId, kind, source, recorder.mimeType || type || (video ? "video/webm" : "audio/webm"),
        ...(sound ? [sound.mimeType || pickType(false)] : []));
    } catch (caught) {
      pendingStreams.current.clear();
      captured.release();
      if (mounted.current) { setError(errorMessage(caught, "The recording could not start.")); setBusy(false); setStarting(false); }
      return;
    }
    pendingStreams.current.clear();
    if (!mounted.current) {
      captured.release();
      void recordingsApi.remove(interviewId, row.id).catch(() => {});
      return;
    }
    const current: Active = {
      id: row.id, kind, recorder, release: captured.release, started: Date.now(), pausedAt: null, pausedTotal: 0,
      seq: 0, queue: Promise.resolve(), failed: false,
      sound: sound && { recorder: sound, seq: 0, queue: Promise.resolve(), failed: false },
    };
    const copy = current.sound;
    // The sound copy only ever helps the transcript. If a chunk of it cannot be
    // uploaded it stops quietly, and the transcript is made from the recording.
    copy?.recorder.addEventListener("dataavailable", (event: BlobEvent) => {
      if (event.data.size === 0 || copy.failed) return;
      const seq = copy.seq;
      copy.seq += 1;
      copy.queue = copy.queue.then(async () => {
        if (copy.failed) return;
        try { await sendChunk(interviewId, current.id, seq, event.data, true); } catch {
          copy.failed = true;
          if (copy.recorder.state !== "inactive") copy.recorder.stop();
        }
      });
    });
    recorder.addEventListener("dataavailable", (event: BlobEvent) => {
      if (event.data.size === 0) return;
      const seq = current.seq;
      current.seq += 1;
      setPending((count) => count + 1);
      current.queue = current.queue.then(async () => {
        if (current.failed) return;
        try {
          await sendChunk(interviewId, current.id, seq, event.data);
        } catch (caught) {
          current.failed = true;
          setError(`Recording stopped: ${errorMessage(caught, "a part of it could not be uploaded")}. What was uploaded before that is saved.`);
          void stopRef.current();
        } finally {
          setPending((count) => count - 1);
        }
      });
    });
    // Sharing ended from the browser's own bar, or a camera unplugged.
    captured.stream.getTracks().forEach((track) => track.addEventListener("ended", () => {
      if (active.current === current) void stopRef.current();
    }));
    active.current = current;
    quietSince.current = null;
    stopListening.current = listen(captured.stream, hear);
    try {
      recorder.start(CHUNK_MS);
    } catch (caught) {
      active.current = null;
      stopListening.current();
      stopListening.current = () => {};
      captured.release();
      void recordingsApi.remove(interviewId, row.id).catch(() => {});
      setError(captureProblem(caught, source));
      setBusy(false);
      setStarting(false);
      return;
    }
    if (copy) {
      try { copy.recorder.start(CHUNK_MS); } catch { copy.failed = true; }
    }
    setLive({ id: row.id, kind, source, paused: false, marks: 0 });
    setElapsed(0);
    setWarning(captured.warning ?? "");
    setBusy(false);
    setStarting(false);
    // Device names are readable once the browser has been allowed to use them.
    void findDevices();
  }

  function togglePause() {
    const current = active.current;
    if (!current) return;
    const copy = current.sound && !current.sound.failed ? current.sound.recorder : null;
    if (current.pausedAt) {
      current.recorder.resume();
      copy?.resume();
      current.pausedTotal += Date.now() - current.pausedAt;
      current.pausedAt = null;
    } else {
      current.recorder.pause();
      copy?.pause();
      current.pausedAt = Date.now();
    }
    setLive((state) => state ? { ...state, paused: Boolean(current.pausedAt) } : state);
    setElapsed(recordedSeconds(current));
  }

  function markMoment() {
    const current = active.current;
    if (!current) return;
    const at = Math.floor(recordedSeconds(current));
    setLive((state) => state ? { ...state, marks: state.marks + 1 } : state);
    onMark?.(`[${clock(at)}] `);
    recordingsApi.mark(interviewId, current.id, at).catch((caught) => {
      setError(errorMessage(caught, "That moment could not be marked."));
    });
  }

  function chooseDevice(kind: keyof Devices, id: string) {
    const next = { ...devices, [kind]: id || undefined };
    setDevices(next);
    rememberDevices(next);
  }

  async function act(action: () => Promise<unknown>, fallback: string) {
    setError("");
    setBusy(true);
    try { await action(); } catch (caught) { setError(errorMessage(caught, fallback)); }
    setBusy(false);
    await reload();
  }

  async function answer(granted: boolean) {
    await act(async () => {
      if (!granted && active.current?.kind === "interview") await stop();
      await recordingsApi.consent(interviewId, granted);
      setAsking(false);
      setWithdrawing(false);
    }, "The candidate’s answer could not be saved.");
  }

  function seek(recording: Recording, seconds: number) {
    const player = players.current.get(recording.id);
    if (!player) return;
    player.currentTime = seconds;
    void player.play().catch(() => { /* The person presses play themselves. */ });
  }

  if (!recordingSupported()) {
    return <section className="panel interview-recorder" aria-label="Recordings">
      <h2>Recordings</h2>
      <p className="muted">This browser cannot record audio or video. Try a current version of Chrome, Edge, Firefox or Safari.</p>
    </section>;
  }
  if (loadError) {
    return <section className="panel interview-recorder" aria-label="Recordings">
      <h2>Recordings</h2>
      <p role="alert" className="error">{loadError}</p>
      <button type="button" className="secondary" onClick={() => { void reload(); }}>Try again</button>
    </section>;
  }
  if (!data) return <section className="panel interview-recorder" aria-label="Recordings"><p className="muted">Loading recordings…</p></section>;

  const consent = data.consent;
  const consented = consent?.granted === true;
  const saved = data.recordings.filter((recording) => recording.id !== live?.id);
  const mine = saved.filter((recording) => recording.mine);
  const theirs = saved.filter((recording) => !recording.mine);
  const mics = available.filter((device) => device.kind === "audioinput");
  const cameras = available.filter((device) => device.kind === "videoinput");
  const how = consent?.captured_via === "candidate_portal" ? "in their candidate portal" : "in the room";

  const toggleReading = (id: string) => setReading((current) => {
    const next = new Set(current);
    if (!next.delete(id)) next.add(id);
    return next;
  });

  const transcriptPart = (recording: Recording, label: string) => {
    const transcript = recording.transcript;
    const transcribe = () => { void act(() => recordingsApi.transcribe(interviewId, recording.id), "The transcript could not be asked for."); };
    if (transcript?.status === "done") {
      const open = reading.has(recording.id);
      return <div className="recording-transcript-block">
        <button type="button" className="link" aria-expanded={open} onClick={() => toggleReading(recording.id)}>
          {open ? "Hide transcript" : `Show transcript (${transcript.lines} ${transcript.lines === 1 ? "line" : "lines"})`}</button>
        {open && <RecordingTranscript interviewId={interviewId} recordingId={recording.id} label={label}
          player={() => players.current.get(recording.id)} seek={(seconds) => seek(recording, seconds)} onQuote={onMark} />}
      </div>;
    }
    if (transcript?.status === "queued" || transcript?.status === "working") {
      return <p className="muted recording-transcript-state">
        {data.transcription_problem
          ? <>Transcript waiting: {administers ? data.transcription_problem : "an administrator needs to finish setting up transcripts."}
            {settingsLink(TRANSCRIPT_SETTINGS, "Set up transcripts")}</>
          : transcript.status === "working" ? "Making the transcript…" : "Transcript on its way. It appears here in a minute or two."}
      </p>;
    }
    if (transcript?.status === "failed") {
      return <p className="recording-transcript-state">
        <span className="error">The transcript could not be made. {transcript.error}</span>
        {recording.mine && <> <button type="button" className="link" disabled={busy} onClick={transcribe}>Try again</button></>}
      </p>;
    }
    if (!data.transcripts || !recording.mine || recording.status !== "ready") return null;
    return recording.transcript_note
      ? <p className="muted recording-transcript-state">No transcript: {recording.transcript_note.charAt(0).toLowerCase() + recording.transcript_note.slice(1)}.</p>
      : <button type="button" className="link recording-transcript-state" disabled={busy} onClick={transcribe}>Make a transcript</button>;
  };

  const item = (recording: Recording) => {
    const label = recordingLabel(recording.kind, recording.source);
    const src = recordingsApi.mediaUrl(interviewId, recording.id);
    const keep = (element: HTMLMediaElement | null) => {
      if (element) players.current.set(recording.id, element); else players.current.delete(recording.id);
    };
    return <li key={recording.id}>
      <div className="recording-line">
        <strong>{label}</strong>
        <span className="muted">
          {!recording.mine && recording.author_name && `${recording.author_name} · `}
          {when(recording.created_at)}
          {recording.status === "ready" && recording.duration_seconds != null ? ` · ${clock(recording.duration_seconds)}` : " · interrupted, saved up to where it stopped"}
        </span>
      </div>
      {recording.source === "microphone"
        ? <audio ref={keep} controls preload="metadata" src={src} aria-label={label} />
        : <video ref={keep} controls preload="metadata" playsInline src={src} aria-label={label} />}
      {recording.markers.length > 0 && <div className="recording-markers" role="group" aria-label={`Moments marked in ${label}`}>
        {recording.markers.map((at, index) => <button key={`${at}-${index}`} type="button" className="chip"
          aria-label={`Play ${label} from ${clock(at)}`} onClick={() => seek(recording, at)}><Icon name="play" size={16}/> {clock(at)}</button>)}
      </div>}
      {transcriptPart(recording, label)}
      <div className="recording-line">
        <span className="muted">Deleted automatically on {new Date(recording.expires_at).toLocaleDateString(undefined, { dateStyle: "medium" })}</span>
        {recording.mine && <span className="recording-item-actions">
          {data.panel_sharing && <label className="check">
            <input type="checkbox" checked={recording.shared_with_panel}
              onChange={(event) => {
                const shared = event.target.checked;
                // Ticked at once; the reload that follows puts it back if the change was refused.
                setData((current) => current && { ...current, recordings: current.recordings.map((row) => row.id === recording.id ? { ...row, shared_with_panel: shared } : row) });
                void act(() => recordingsApi.share(interviewId, recording.id, shared), "Sharing could not be changed.");
              }} />
            Share with the panel</label>}
          <ConfirmRemove what={label} onConfirm={() => { void act(() => recordingsApi.remove(interviewId, recording.id), "The recording could not be removed."); }} />
        </span>}
      </div>
    </li>;
  };

  const interviewGroup = data.mode !== "all"
    ? <p className="muted">Your organization allows memos only, so the interview itself is not recorded.</p>
    : consented ? <>
      <p className="muted">{candidateName} agreed to recording {how} on {when(consent.occurred_at)}.</p>
      <div className="recording-actions">
        {callCaptureSupported() && <button type="button" className="secondary" disabled={busy || Boolean(live)} onClick={() => { void begin("interview", "call"); }}>Record the video call</button>}
        <button type="button" className="secondary" disabled={busy || Boolean(live)} onClick={() => { void begin("interview", "camera"); }}>Record in the room</button>
      </div>
      {withdrawing ? <div className="confirm-inline consent-withdraw" role="group" aria-label="Candidate asked to stop?">
        <p>This stops recording and deletes every recording of this interview, including other interviewers’. Memos stay.</p>
        <button type="button" className="danger-button" disabled={busy} onClick={() => { void answer(false); }}>Delete interview recordings</button>
        <button type="button" className="link" onClick={() => setWithdrawing(false)}>Keep</button>
      </div> : <button type="button" className="link danger-link" onClick={() => setWithdrawing(true)}>Candidate asked to stop</button>}
    </> : asking ? <div className="consent-script">
      <p className="muted">Read this to {candidateName}, then record their answer:</p>
      <blockquote>{data.consent_statement}</blockquote>
      <div className="recording-actions">
        <button type="button" disabled={busy} onClick={() => { void answer(true); }}>Candidate agreed</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => { void answer(false); }}>Candidate declined</button>
      </div>
      <button type="button" className="link" onClick={() => setAsking(false)}>Not now</button>
    </div> : <>
      <p className="muted">
        Recording the interview records {candidateName} too, so they must agree first.
        {consent && !consent.granted && ` They said no ${how} on ${when(consent.occurred_at)}.`}
      </p>
      {data.request && <p className="muted">
        Asked in their candidate portal on {when(data.request.requested_at)}
        {data.request.email_status ? `; the email was ${EMAIL_STATUS[data.request.email_status] ?? data.request.email_status}.` : ". No email went out (no address for them, or this site cannot send links yet), so they will see it next time they open the portal."}
      </p>}
      <div className="recording-actions">
        <button type="button" className="secondary" disabled={busy}
          onClick={() => { void act(() => recordingsApi.askCandidate(interviewId), "The candidate could not be asked."); }}>
          {data.request ? "Ask again by email" : "Ask by email first"}</button>
        <button type="button" className="secondary" onClick={() => setAsking(true)}>Ask in the room</button>
      </div>
    </>;

  return <section className="panel interview-recorder" aria-label="Recordings">
    <div className="recording-head"><h2>Recordings</h2>{administers && <Link to={RECORDING_SETTINGS} className="text-link">Recording settings</Link>}</div>
    {data.mode === "off" ? <p className="muted">Your organization has turned recording off. Recordings already made stay until they are deleted automatically.</p>
      : live ? <p className="muted">Recording now. The controls are at the bottom of the screen.{pending > 1 && ` Uploading… ${pending} parts waiting. Keep this page open.`}</p>
      : <>
        <div className="recording-group">
          <h3>Memos</h3>
          <p className="muted">Your own thoughts. Record them where the candidate can’t be heard or seen.</p>
          <div className="recording-actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => { void begin("memo", "microphone"); }}>Voice memo</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => { void begin("memo", "camera"); }}>Video memo</button>
          </div>
        </div>
        <div className="recording-group">
          <h3>The interview</h3>
          {interviewGroup}
        </div>
        {(mics.length > 0 || cameras.length > 0) && <details className="recording-devices">
          <summary>Microphone and camera</summary>
          {mics.length > 0 && <label>Microphone
            <select value={devices.mic ?? ""} onChange={(event) => chooseDevice("mic", event.target.value)}>
              <option value="">Default microphone</option>
              {mics.filter((device) => device.deviceId && device.deviceId !== "default").map((device, index) =>
                <option key={device.deviceId} value={device.deviceId}>{device.label || `Microphone ${index + 1}`}</option>)}
            </select></label>}
          {cameras.length > 0 && <label>Camera
            <select value={devices.camera ?? ""} onChange={(event) => chooseDevice("camera", event.target.value)}>
              <option value="">Default camera</option>
              {cameras.filter((device) => device.deviceId && device.deviceId !== "default").map((device, index) =>
                <option key={device.deviceId} value={device.deviceId}>{device.label || `Camera ${index + 1}`}</option>)}
            </select></label>}
        </details>}
      </>}
    {starting && <p role="status" className="muted">Starting recording… Follow the browser permission prompt if shown.</p>}
    {warning && <p role="alert" className="warning">{warning}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {mine.length > 0 && <ul className="recording-list" aria-label="Your recordings">{mine.map(item)}</ul>}
    {theirs.length > 0 && <>
      <h3>Shared with the panel</h3>
      <ul className="recording-list" aria-label="Shared with the panel">{theirs.map(item)}</ul>
    </>}
    {saved.length === 0 && !live && data.mode !== "off" && <p className="muted recording-empty">
      {data.panel_sharing ? "What you record here is yours until you share it with the panel." : "Only you can play what you record here."} Recordings are deleted {data.retention_days} days after the interview{data.transcripts ? ", with their transcripts" : ""}.
      </p>}
    {live && <div className="recording-bar" role="region" aria-label="Recording controls">
      <div role="status" className="recording-indicator">
        <span className={live.paused ? "recording-dot paused" : "recording-dot"} aria-hidden="true" />
        <strong>{live.paused ? "Paused" : "Recording"} {clock(elapsed)}</strong>
        <span className="muted">{recordingLabel(live.kind, live.source)}{live.marks > 0 && ` · ${live.marks} marked`}</span>
      </div>
      <span className="recording-level" aria-hidden="true"><span style={{ width: `${Math.round(level * 100)}%` }} /></span>
      {silent && <p role="alert" className="recording-silent">No sound is reaching the recording. Check that the right microphone is chosen and not muted.</p>}
      <div className="recording-bar-actions">
        <button type="button" className="secondary" disabled={busy || live.paused} onClick={markMoment}>Mark moment</button>
        <button type="button" className="secondary" disabled={busy} onClick={togglePause}>{live.paused ? "Resume" : "Pause"}</button>
        <button type="button" className="danger-button" disabled={busy} onClick={() => { void stop(); }}>Stop recording</button>
      </div>
    </div>}
  </section>;
}

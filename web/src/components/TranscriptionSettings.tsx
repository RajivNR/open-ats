import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { errorMessage } from "../api/client";
import {
  interviewRecordingsApi as api, type TranscriptionServiceInput, type TranscriptionSetup,
} from "../api/interviewRecordings";
import { formatDate, formatDateTime } from "../dates";
import { Icon } from "./ui";

type Provider = TranscriptionServiceInput["provider"];

function Step({ number, title, done, children }: { number: number; title: string; done: boolean; children: ReactNode }) {
  return <li className={done ? "transcript-step done" : "transcript-step"}>
    <span className="transcript-step-mark" aria-hidden="true">{done ? <Icon name="check" size={16} /> : number}</span>
    <div>
      <h4>{title}{done && <span className="sr-only"> (done)</span>}</h4>
      {children}
    </div>
  </li>;
}

/**
 * Settings → Interview recording → Transcripts: choose the speech-to-text
 * service, prove it answers, approve it in the AI register, then switch
 * transcripts on. Each step says what it is waiting for.
 */
export function TranscriptionSettings() {
  const [setup, setSetup] = useState<TranscriptionSetup | null>(null);
  const [provider, setProvider] = useState<Provider>("openai");
  const [url, setUrl] = useState("");
  const [model, setModel] = useState("whisper-1");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [test, setTest] = useState<{ ok: boolean; problem: string | null } | null>(null);
  const section = useRef<HTMLElement>(null);
  const { hash } = useLocation();

  const show = (next: TranscriptionSetup) => {
    setSetup(next);
    const service = next.service;
    if (service && service.source === "organization") {
      setProvider(service.provider);
      setUrl(service.provider === "custom" ? service.url : "");
      setModel(service.model);
    }
  };

  useEffect(() => {
    api.transcription().then(show).catch((caught) => setError(errorMessage(caught, "Could not load the transcript setup.")));
  }, []);

  // Linked to from the notes page, the AI register and Integrations.
  useEffect(() => {
    if (setup && hash === "#transcripts") section.current?.scrollIntoView?.({ block: "start" });
  }, [setup, hash]);

  async function run(action: () => Promise<TranscriptionSetup>, fallback: string, done?: string) {
    setBusy(true); setError(""); setMessage("");
    try {
      show(await action());
      if (done) setMessage(done);
    } catch (caught) {
      setError(errorMessage(caught, fallback));
    } finally {
      setBusy(false);
    }
  }

  async function saveService(event: FormEvent) {
    event.preventDefault();
    setTest(null);
    await run(() => api.saveTranscriptionService({
      provider, url: provider === "custom" ? url.trim() : null, model: model.trim(),
      ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
    }), "Could not save the service.", "Service saved.");
    setApiKey("");
  }

  async function testService() {
    setBusy(true); setError(""); setMessage(""); setTest(null);
    try {
      const outcome = await api.testTranscriptionService();
      show(outcome.setup);
      setTest({ ok: outcome.ok, problem: outcome.problem });
    } catch (caught) {
      setError(errorMessage(caught, "Could not test the service."));
    } finally {
      setBusy(false);
    }
  }

  const service = setup?.service ?? null;
  const fromServer = service?.source === "server";
  const approval = setup?.approval ?? null;
  const approved = approval?.status === "active";
  const keyMissing = Boolean(service?.needs_api_key && !service.has_api_key);
  const serviceDone = Boolean(service) && !keyMissing;

  return <section ref={section} id="transcripts" className="card notes-card settings-section transcript-setup" aria-label="Transcripts">
    <h3>Transcripts</h3>
    <p className="section-intro">
      A speech-to-text service turns each finished recording into text interviewers can search, play from any line and quote
      in their notes. A transcript is visible to whoever can play its recording and is deleted with it. Candidates are told
      about transcripts before they agree to a recording.
    </p>
    {!setup ? !error && <p className="muted">Loading…</p>
      : setup.locked ? <p className="muted">{setup.locked}</p>
      : <ol className="transcript-steps">
        <Step number={1} title="Choose the speech-to-text service" done={serviceDone}>
          {fromServer && service ? <p className="muted">
            Whoever runs this server chose the service for every organization: <strong>{service.url}</strong>, model{" "}
            <strong>{service.model}</strong>. It is changed in the server’s settings.
          </p> : <form className="transcript-service" aria-label="Speech-to-text service" onSubmit={(event) => void saveService(event)}>
            <fieldset>
              <legend className="sr-only">Service</legend>
              <label className="check recording-mode">
                <input type="radio" name="transcript-provider" checked={provider === "openai"} onChange={() => setProvider("openai")} />
                <span><strong>OpenAI</strong><span className="muted">Recordings are sent to OpenAI’s speech-to-text API. Needs an API key from your OpenAI account.</span></span>
              </label>
              <label className="check recording-mode">
                <input type="radio" name="transcript-provider" checked={provider === "custom"} onChange={() => setProvider("custom")} />
                <span><strong>Your own service</strong><span className="muted">A Whisper server you run, or any service that accepts OpenAI’s transcription requests. Recordings stay with you.</span></span>
              </label>
            </fieldset>
            {provider === "custom" && <label>Service address
              <input type="url" required placeholder="https://whisper.example.com/v1" value={url} onChange={(event) => setUrl(event.target.value)} />
              <span className="muted">The address that ends before /audio/transcriptions.</span>
            </label>}
            <label>Model
              <input required value={model} onChange={(event) => setModel(event.target.value)} />
              <span className="muted">{provider === "openai" ? "whisper-1 gives timed lines. gpt-4o-transcribe gives text without times." : "As your service names it."}</span>
            </label>
            <label>API key
              <input type="password" autoComplete="off" value={apiKey} onChange={(event) => setApiKey(event.target.value)}
                placeholder={service?.has_api_key ? "Saved. Leave blank to keep it." : provider === "openai" ? "Required" : "If your service needs one"} />
              <span className="muted">Stored encrypted and never shown again. Changing the service or its address removes the saved key.</span>
            </label>
            <div className="recording-settings-actions">
              <button type="submit" disabled={busy}>Save service</button>
              {service && <button type="button" className="secondary" disabled={busy || keyMissing} onClick={() => void testService()}>Test connection</button>}
              {service?.has_api_key && <button type="button" className="link" disabled={busy}
                onClick={() => void run(() => api.saveTranscriptionService({ provider: service.provider, url: service.provider === "custom" ? service.url : null, model: service.model, api_key: "" }), "Could not remove the key.", "Key removed.")}>
                Remove the saved key</button>}
            </div>
          </form>}
          {fromServer && <button type="button" className="secondary" disabled={busy} onClick={() => void testService()}>Test connection</button>}
          {test ? <p role="status" className={test.ok ? "transcript-test ok" : "transcript-test error"}>
            {test.ok ? "Connected: the service answered with a transcript of one second of silence." : test.problem}</p>
            : service?.last_test_at && <p className="muted transcript-test">
              Last tested {formatDateTime(service.last_test_at)}: {service.last_test_ok ? "it worked." : service.last_test_error}</p>}
          <p className="muted">The test sends one second of silence, never a recording.</p>
          <p className="transcript-coverage">
            <strong>Video and long recordings: </strong>
            {setup.ffmpeg
              ? "this server has ffmpeg, so it sends only the sound of any recording, however long."
              : <>video recorded from now on carries a small sound-only copy, so it is transcribed at any length. This server
                has no ffmpeg, so a video recorded before, or a voice memo over about 50 minutes, is larger than the service
                takes in one go ({Math.round(setup.max_bytes / 1024 / 1024)} MB) and is not transcribed.</>}
          </p>
        </Step>

        <Step number={2} title="Approve it in the AI register" done={approved}>
          <p className="muted">
            Every AI system that handles candidate data needs an administrator’s approval, recorded in their name, before it runs.
            Each call is logged in the register without the words heard.
          </p>
          {approval && approval.status !== "draft" && approval.status !== "suspended"
            ? <p>{approval.status === "retired"
                ? `The register entry for ${approval.version} was retired, which is permanent. Choose another model to register.`
                : <>Approved{approval.approved_by_name && ` by ${approval.approved_by_name}`}{approval.approved_at && ` on ${formatDate(approval.approved_at)}`}.</>}{" "}
              <Link to={`/settings/ai-register#model-${approval.id}`}>View it in the AI register</Link></p>
            : <div className="recording-settings-actions">
              <button type="button" disabled={busy || !serviceDone} onClick={() => void run(api.approveTranscriptionService, "Could not approve the service.", "Approved.")}>
                {approval?.status === "suspended" ? `Approve ${service?.model ?? "it"} again` : `Approve ${service?.model ?? "the service"}`}</button>
              <span className="muted">
                {approval?.status === "suspended" ? "It was suspended in the AI register." : "Registers it as “Interview transcripts”, limited risk, approved by you."}
                {approval && <> <Link to={`/settings/ai-register#model-${approval.id}`}>Open the register entry</Link></>}
              </span>
            </div>}
        </Step>

        <Step number={3} title="Turn transcripts on" done={setup.on && !setup.problem}>
          {setup.on ? <p>Transcripts are on. Recordings finished from now on are transcribed; for one made earlier, its author
            asks for a transcript from the interview notes.</p>
            : <p className="muted">{setup.problem ?? "Ready. Recordings finished after this are transcribed."}</p>}
          <button type="button" className={setup.on ? "secondary" : undefined} disabled={busy || (!setup.on && Boolean(setup.problem))}
            onClick={() => void run(() => api.switchTranscripts(!setup.on), "Could not change transcripts.", setup.on ? "Transcripts are off." : "Transcripts are on.")}>
            {setup.on ? "Turn transcripts off" : "Turn transcripts on"}</button>
          {setup.on && setup.problem && <p className="error">Transcripts are waiting: {setup.problem}</p>}
        </Step>
      </ol>}
    {message && <p role="status" className="muted">{message}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

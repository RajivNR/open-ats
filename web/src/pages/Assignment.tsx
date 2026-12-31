/**
 * A candidate's assignment page, reached from their emailed link (migration 0120).
 *
 * No session and no workspace chrome, like the careers site. A timed test shows
 * its brief until the candidate presses Start, then the questions and a clock.
 * Work handed in after the clock or the due date is still taken, marked late.
 */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { assignmentsApi, type AssignmentPage as Page } from "../api/assignments";
import { BrandedPage } from "../components/CareersSite";

const CLOSED: Record<string, { heading: string; text: string }> = {
  submitted: { heading: "Handed in. Thank you", text: "The hiring team has your work and will be in touch. You can close this page." },
  expired: { heading: "The due date has passed", text: "Reply to the email you received if you would still like to do it, and the team can send a new link." },
  withdrawn: { heading: "This assignment is no longer needed", text: "Thank you all the same. You can close this page." },
};

const longDate = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: "long", day: "numeric", month: "long", hour: "numeric", minute: "2-digit" });

function Countdown({ endsAt }: { endsAt: string }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(timer); }, []);
  const left = Math.max(0, Math.round((new Date(endsAt).getTime() - now) / 1000));
  const minutes = Math.floor(left / 60);
  const text = left > 0 ? `${minutes}:${String(left % 60).padStart(2, "0")} left` : "Time is up. You can still hand in what you have; it will be marked late.";
  // Read out each minute, not each second.
  return <p className={`assignment-clock${left < 300 ? " assignment-clock-low" : ""}`} role="timer" aria-live={left % 60 === 0 ? "polite" : "off"}>{text}</p>;
}

export function AssignmentPage() {
  const { token = "" } = useParams();
  const [page, setPage] = useState<Page | null>(null);
  const [loadError, setLoadError] = useState("");
  const [answer, setAnswer] = useState("");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setPage(await assignmentsApi.page(token)); }
    catch (caught) {
      setLoadError(caught instanceof ApiError && caught.status !== 404
        ? caught.message : "This assignment link does not exist. Check the address in your email.");
    }
  }, [token]);
  useEffect(() => { document.title = "Your assignment"; void load(); }, [load]);

  async function act(work: () => Promise<Page>) {
    setBusy(true); setError("");
    try { setPage(await work()); }
    catch (caught) { setError(caught instanceof ApiError ? caught.message : "That did not go through. Please try again."); }
    finally { setBusy(false); }
  }

  if (loadError) return <div className="careers reference-page"><h1>Your assignment</h1><p role="alert">{loadError}</p></div>;
  if (!page) return <p className="centred muted">Loading…</p>;

  const closed = CLOSED[page.state];
  if (closed) {
    return <BrandedPage brand={page.brand} className="reference-page assignment-page">
      {!page.brand && <p className="muted">{page.organization}</p>}
      <h1>{closed.heading}</h1>
      <p>{closed.text}</p>
      {page.state === "submitted" && page.minutes_late ? <p className="muted">It arrived {page.minutes_late} minutes after the time allowed, and the team can see that.</p> : null}
    </BrandedPage>;
  }

  const waiting = page.state === "open" && page.time_limit_minutes != null;
  function submit(event: FormEvent) {
    event.preventDefault();
    void act(() => assignmentsApi.submit(token, answer, url.trim(), file));
  }

  return <BrandedPage brand={page.brand} className="reference-page assignment-page">
    {!page.brand && <p className="muted">{page.organization}</p>}
    <h1>{page.title}</h1>
    <p>Hello {page.first_name || "there"}. This is the next step for {page.job_title ? `the ${page.job_title} role` : "your application"} at {page.organization}.</p>
    <p className="muted">Please hand it in by {longDate(page.due_at)}.</p>

    {waiting ? <section aria-labelledby="before-you-start">
      <h2 id="before-you-start">Before you start</h2>
      <p>This is a timed test. Once you press Start you have <strong>{page.time_limit_minutes} minutes</strong>, and the questions appear. Start when you have that time free.</p>
      {page.brief && <p className="assignment-text">{page.brief}</p>}
      <button type="button" disabled={busy} onClick={() => void act(() => assignmentsApi.start(token))}>{busy ? "Starting…" : `Start the ${page.time_limit_minutes}-minute test`}</button>
    </section> : <>
      {page.ends_at && <Countdown endsAt={page.ends_at} />}
      <section aria-labelledby="the-task">
        <h2 id="the-task">{page.time_limit_minutes ? "The questions" : "What to do"}</h2>
        <p className="assignment-text">{page.instructions}</p>
      </section>
      <form className="apply assignment-form" onSubmit={submit} aria-label="Hand in your work">
        <h2>Your answer</h2>
        <label htmlFor="assignment-answer">Written answer</label>
        <textarea id="assignment-answer" rows={10} maxLength={50000} value={answer} onChange={(event) => setAnswer(event.target.value)} />
        <label htmlFor="assignment-url">A link, if your work lives somewhere (optional)</label>
        <input id="assignment-url" type="url" maxLength={500} placeholder="https://github.com/…" value={url} onChange={(event) => setUrl(event.target.value)} />
        <label htmlFor="assignment-file">A file (optional, up to {page.max_upload_mb}MB)</label>
        <input id="assignment-file" type="file" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        <p className="form-hint">You can hand in once. Check it is all there first.</p>
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" disabled={busy || (!answer.trim() && !url.trim() && !file)}>{busy ? "Handing in…" : "Hand it in"}</button>
      </form>
    </>}
    {waiting && error && <p className="error" role="alert">{error}</p>}
  </BrandedPage>;
}

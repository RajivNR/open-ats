import { useCallback, useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { sourcesApi, type TrackingLink, type TrackingLinks as Links } from "../api/sources";

/*
 * Tracking links (migration 0082): one link per place a job, or the careers
 * site, is shared. Everyone who applies after following one is counted here
 * and in Reports, under the link's source.
 */

const BOARDS = [
  ["linkedin", "LinkedIn"],
  ["indeed", "Indeed"],
  ["glassdoor", "Glassdoor"],
] as const;

type Board = (typeof BOARDS)[number][0];

function CopyLink({ url }: { url: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button type="button" className="secondary" onClick={() => {
      void navigator.clipboard?.writeText(url).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => undefined);
    }}>{copied ? "Copied" : "Copy link"}</button>
  );
}

function LinkRow({ link, canManage, busy, onChange }: {
  link: TrackingLink; canManage: boolean; busy: boolean; onChange: (retired: boolean) => void;
}) {
  return (
    <li className={`tracking-link${link.retired_at ? " retired" : ""}`}>
      <div className="tracking-link-main">
        <strong>{link.label}</strong>
        <span className="muted">{[link.source, link.campaign].filter(Boolean).join(" · ")}{link.retired_at ? " · Retired" : ""}</span>
        <code className="tracking-link-url">{link.url}</code>
      </div>
      <dl className="tracking-link-counts">
        <div><dt>Visits</dt><dd>{link.visits}</dd></div>
        <div><dt>Applied</dt><dd>{link.applications}</dd></div>
        <div><dt>Hired</dt><dd>{link.hires}</dd></div>
      </dl>
      <div className="tracking-link-actions">
        <CopyLink url={link.url} />
        {canManage && (link.retired_at
          ? <button type="button" className="link" disabled={busy} onClick={() => onChange(false)}>Restore</button>
          : <button type="button" className="link" disabled={busy} onClick={() => onChange(true)}
              aria-label={`Retire ${link.label}`}>Retire</button>)}
      </div>
    </li>
  );
}

export function TrackingLinks({ jobId, live = true }: { jobId: string | null; live?: boolean }) {
  const [data, setData] = useState<Links | null>(null);
  const [showRetired, setShowRetired] = useState(false);
  const [adding, setAdding] = useState(false);
  const [label, setLabel] = useState("");
  const [where, setWhere] = useState("");
  const [campaign, setCampaign] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    sourcesApi.links(jobId, showRetired)
      .then((links) => { setData(links); setError(""); })
      .catch((caught) => setError(errorMessage(caught, "Could not load the links.")));
  }, [jobId, showRetired]);
  useEffect(load, [load]);

  // The boards first, using their source if the organization already has one.
  const sources = data?.sources ?? [];
  const boardChoices = BOARDS.filter(([, name]) => !sources.some((source) => source.name === name));
  const firstBoard = boardChoices[0];
  const firstSource = sources[0];
  const choice = where || (firstBoard ? `board:${firstBoard[0]}` : firstSource ? `source:${firstSource.id}` : "");

  async function make(event: FormEvent) {
    event.preventDefault();
    if (!label.trim() || !choice) return;
    setBusy(true);
    setError("");
    try {
      const [kind, value] = choice.split(":");
      const links = await sourcesApi.makeLink({
        job_id: jobId,
        label: label.trim(),
        campaign: campaign.trim() || null,
        ...(kind === "board" ? { board: value as Board } : { source_id: value }),
      });
      setData(links);
      setAdding(false);
      setLabel("");
      setCampaign("");
      setWhere("");
    } catch (caught) {
      setError(errorMessage(caught, "Could not make the link."));
    } finally {
      setBusy(false);
    }
  }

  async function change(link: TrackingLink, retired: boolean) {
    setBusy(true);
    setError("");
    try {
      await sourcesApi.changeLink(link.id, { retired });
      load();
    } catch (caught) {
      setError(errorMessage(caught, "Could not change the link."));
    } finally {
      setBusy(false);
    }
  }

  const links = data?.links ?? [];
  return (
    <section className="card notes-card tracking-links" aria-label="Tracking links">
      <div className="integration-head">
        <h2>{jobId ? "Share and track" : "Links to your careers site"}</h2>
        {data?.can_manage && !adding && (
          <button type="button" className="secondary" onClick={() => setAdding(true)}>New link</button>
        )}
      </div>
      <p className="section-intro">
        Make a link for each place you share {jobId ? "this job" : "your careers site"}: a LinkedIn post,
        a newsletter, a campus fair. Everyone who applies after following it is counted here and under
        its source in Reports.
      </p>
      {!live && jobId && <p className="muted">The job is not on the careers site yet, so its links lead nowhere until it is published.</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {adding && (
        <form className="tracking-link-form" aria-label="New tracking link" onSubmit={(event) => void make(event)}>
          <label>Name
            <input required maxLength={100} value={label} placeholder="LinkedIn post, October"
              onChange={(event) => setLabel(event.target.value)} autoFocus />
          </label>
          <label>Where it will be shared
            <select value={choice} onChange={(event) => setWhere(event.target.value)}>
              {boardChoices.map(([board, name]) => <option key={board} value={`board:${board}`}>{name}</option>)}
              {sources.map((source) => <option key={source.id} value={`source:${source.id}`}>{source.name}</option>)}
            </select>
          </label>
          <label>Campaign (optional)
            <input maxLength={100} value={campaign} placeholder="Autumn hiring"
              onChange={(event) => setCampaign(event.target.value)} />
          </label>
          <div className="job-actions">
            <button type="submit" disabled={busy || !label.trim() || !choice}>{busy ? "Making…" : "Make link"}</button>
            <button type="button" className="link" onClick={() => setAdding(false)}>Cancel</button>
          </div>
        </form>
      )}

      {data && (links.length
        ? <ul className="tracking-link-list">
            {links.map((link) => <LinkRow key={link.id} link={link} canManage={data.can_manage} busy={busy}
              onChange={(retired) => void change(link, retired)} />)}
          </ul>
        : !adding && <p className="muted">{showRetired ? "No links yet." : "No links yet. Applicants who arrive another way are still counted by their source."}</p>)}
      {!data && !error && <p className="muted">Loading…</p>}

      <label className="check tracking-link-toggle">
        <input type="checkbox" checked={showRetired} onChange={(event) => setShowRetired(event.target.checked)} />
        Show retired links
      </label>
    </section>
  );
}

/**
 * Settings for the candidate's side (migration 0096): job alerts and the
 * talent community, and the words candidates see for each stage, with the
 * update sent to those who wait longer than usual.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { candidatesApi, type PoolChoice } from "../api/candidates";
import { careersSiteApi, type JobAlertSettings, type StageWordingRow } from "../api/careersSite";
import { formatDate } from "../dates";
import { ConfirmRemove } from "./ui";

export function JobAlertSettingsPanel() {
  const [settings, setSettings] = useState<JobAlertSettings | null>(null);
  const [pools, setPools] = useState<PoolChoice[]>([]);
  const [search, setSearch] = useState("");
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      careersSiteApi.alertSettings(search.trim() || undefined).then(setSettings)
        .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load job alerts."), error: true }));
    }, search ? 250 : 0);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => { candidatesApi.pools().then(setPools).catch(() => setPools([])); }, []);
  if (!settings) return message ? <p className="error">{message.text}</p> : <p>Loading…</p>;

  const save = (enabled: boolean, pool: string | null) => {
    setMessage(null);
    careersSiteApi.saveAlertSettings({ enabled, community_pool_id: pool })
      .then((next) => { setSettings({ ...next, people: settings.people }); setMessage({ text: "Saved.", error: false }); })
      .catch((caught) => setMessage({ text: errorMessage(caught, "That did not save."), error: true }));
  };
  const remove = (id: string) => careersSiteApi.removeAlert(id)
    .then(() => setSettings((s) => s && { ...s, people: s.people.filter((p) => p.id !== id) }))
    .catch((caught) => setMessage({ text: errorMessage(caught, "Could not remove them."), error: true }));

  return (
    <section className="card notes-card settings-section" id="job-alerts">
      <h2>Job alerts and the talent community</h2>
      <p className="muted">
        Visitors to your careers site can leave their email to hear about new roles, optionally for one department, a place, or
        some words. Nothing is sent until they confirm from the email we send; then they get at most one email a day listing new
        matching roles, each with a link to change or stop it. Sign-ups never confirmed are deleted after a week.
      </p>
      <p><strong>{settings.confirmed}</strong> signed up, <strong>{settings.pending}</strong> waiting to confirm,{" "}
        <strong>{settings.community}</strong> in the talent community.</p>
      <label className="check">
        <input type="checkbox" checked={settings.enabled} onChange={(e) => save(e.target.checked, settings.community_pool_id ?? null)} />
        <span>Offer job alerts on the careers site</span>
      </label>
      <label htmlFor="community-pool">Talent pool for people who join the community</label>
      <select id="community-pool" value={settings.community_pool_id ?? ""} onChange={(e) => save(settings.enabled, e.target.value || null)}>
        <option value="">None: keep them on file, in no pool</option>
        {pools.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      <p className="hint">People who tick "join our talent community" are kept on file with that consent recorded, and added to this pool.
        Make pools under <Link to="/talent-pools">Talent pools</Link>.</p>
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}

      <h3>People signed up</h3>
      <input type="search" aria-label="Find someone signed up" placeholder="Find by name or email" value={search}
        onChange={(e) => setSearch(e.target.value)} />
      {settings.people.length === 0 ? <p className="muted">{search ? "Nobody matches." : "Nobody yet."}</p> : (
        <ul className="alert-people">
          {settings.people.map((person) => (
            <li key={person.id}>
              <div>
                <strong>{person.name ?? person.email}</strong>{person.name && <span className="muted"> {person.email}</span>}
                <span className="muted">
                  {[person.department, person.place, person.keywords && `“${person.keywords}”`].filter(Boolean).join(" · ") || "Any new role"}
                  {" · "}
                  {person.confirmed_at ? `since ${formatDate(person.confirmed_at)}` : "not confirmed yet"}
                  {person.join_community ? " · talent community" : ""}
                </span>
              </div>
              {person.candidate_id && <Link to={`/candidates/${person.candidate_id}`}>Profile</Link>}
              <ConfirmRemove what={person.email} onConfirm={() => void remove(person.id)} />
            </li>
          ))}
        </ul>
      )}
      <p className="hint">Removing someone deletes their alert and address, for when they ask you directly. Their profile, if they
        have one, stays until you erase it under Privacy.</p>
    </section>
  );
}

export function CandidateStatusSettingsPanel() {
  const [stages, setStages] = useState<StageWordingRow[] | null>(null);
  const [updates, setUpdates] = useState(false);
  const [siteSet, setSiteSet] = useState(true);
  const [sent, setSent] = useState(0);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = (s: Awaited<ReturnType<typeof careersSiteApi.statusSettings>>) => {
    setStages(s.stages); setUpdates(s.updates_enabled); setSiteSet(s.site_address_set); setSent(s.updates_sent_30_days);
  };
  useEffect(() => {
    careersSiteApi.statusSettings().then(load)
      .catch((caught) => setMessage({ text: errorMessage(caught, "Could not load the wording."), error: true }));
  }, []);
  if (!stages) return message ? <p className="error">{message.text}</p> : <p>Loading…</p>;
  const change = (index: number, patch: Partial<StageWordingRow>) => {
    setStages((rows) => rows!.map((row, i) => (i === index ? { ...row, ...patch } : row)));
    setMessage(null);
  };
  const save = () => {
    setBusy(true);
    careersSiteApi.saveStatusSettings({
      stages: stages.map(({ stage_kind, label, explanation, typical_days }) => ({ stage_kind, label: label.trim(), explanation, typical_days })),
      updates_enabled: updates,
    }).then((s) => { load(s); setMessage({ text: "Saved. Candidates see this in their portal now.", error: false }); })
      .catch((caught) => setMessage({ text: errorMessage(caught, "That did not save."), error: true }))
      .finally(() => setBusy(false));
  };
  return (
    <section className="card notes-card settings-section" id="candidate-status">
      <h2>What candidates see</h2>
      <p className="muted">
        In the candidate portal, each open application shows the steps of its job's process, the step it is at in these words, what
        happens there and how long it usually takes. Your own stage names are never shown; each stage is put to candidates by its kind.
      </p>
      <ol className="stage-wording">
        {stages.map((stage, index) => (
          <li key={stage.stage_kind}>
            <div className="pair">
              <div>
                <label htmlFor={`wording-${stage.stage_kind}`}>{KIND_LABELS[stage.stage_kind]} stages are called</label>
                <input id={`wording-${stage.stage_kind}`} maxLength={60} value={stage.label} onChange={(e) => change(index, { label: e.target.value })} />
              </div>
              {stage.stage_kind !== "hired" && (
                <div>
                  <label htmlFor={`days-${stage.stage_kind}`}>Usually takes (days)</label>
                  <input id={`days-${stage.stage_kind}`} type="number" min={1} max={90} value={stage.typical_days ?? ""}
                    onChange={(e) => change(index, { typical_days: e.target.value ? Number(e.target.value) : null })} />
                </div>
              )}
            </div>
            <label htmlFor={`explain-${stage.stage_kind}`} className="sr-only">What happens at {stage.label}</label>
            <textarea id={`explain-${stage.stage_kind}`} rows={2} maxLength={1000} value={stage.explanation ?? ""}
              placeholder="What happens here, in a sentence" onChange={(e) => change(index, { explanation: e.target.value || null })} />
          </li>
        ))}
      </ol>
      <label className="check">
        <input type="checkbox" checked={updates} onChange={(e) => { setUpdates(e.target.checked); setMessage(null); }} />
        <span>Email candidates who wait longer than usual at a stage, once per stage, to say they have not been forgotten</span>
      </label>
      {updates && !siteSet && <p className="setup-warning">Updates link to the portal, so they wait until the site's address is set under
        Integrations, Email.</p>}
      {sent > 0 && <p className="hint">{sent} update{sent === 1 ? "" : "s"} sent in the last 30 days. Each shows in the candidate's activity.</p>}
      {message && <p className={message.error ? "error" : "muted"} role={message.error ? "alert" : "status"}>{message.text}</p>}
      <button type="button" onClick={save} disabled={busy || stages.some((s) => !s.label.trim())}>{busy ? "Saving…" : "Save wording"}</button>
    </section>
  );
}

const KIND_LABELS: Record<StageWordingRow["stage_kind"], string> = {
  applied: "Applied",
  review: "Review",
  screen: "Screening",
  assessment: "Assessment",
  interview: "Interview",
  offer: "Offer",
  hired: "Hired",
};

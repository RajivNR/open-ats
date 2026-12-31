/**
 * The voluntary equal opportunity survey and the diversity report (migration 0125).
 *
 * The survey is offered after an application is sent and never reaches the
 * people deciding. The report is for members given access to equal
 * opportunity data; groups under five are shown as "fewer than 5".
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import type { JobSummary } from "../api/client";

type Report = components["schemas"]["DiversityReport"];
type Settings = components["schemas"]["EeoSurveySettings"];
type PublicSurvey = components["schemas"]["PublicEeoSurvey"];
type Question = components["schemas"]["EeoQuestion"];

export const diversityApi = {
  report: (job: string) => request<Report>(`/diversity/report${job ? `?job_id=${job}` : ""}`),
  settings: () => request<Settings>("/settings/eeo-survey"),
  save: (body: Settings) => request<Settings>("/settings/eeo-survey", { method: "PUT", body: JSON.stringify(body) }),
  survey: (slug: string) => request<PublicSurvey | null>(`/careers/${slug}/eeo-survey`),
  answer: (token: string, declined: boolean, answers: Record<string, string>) =>
    request<void>("/careers/eeo-survey", { method: "POST", body: JSON.stringify({ token, declined, answers }) }),
};

const shown = (n: number | null | undefined) => (n == null ? "fewer than 5" : String(n));
const rate = (part: number | null | undefined, whole: number | null | undefined) =>
  part == null || !whole ? "" : ` (${Math.round((100 * part) / whole)}%)`;

export function DiversityReport({ jobs }: { jobs: JobSummary[] }) {
  const [job, setJob] = useState("");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    setError("");
    diversityApi.report(job).then((value) => { if (live) setReport(value); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the diversity report.")); });
    return () => { live = false; };
  }, [job]);

  return <section className="card notes-card" aria-labelledby="diversity-title">
    <h2 id="diversity-title">Diversity</h2>
    <p className="muted">From the voluntary equal opportunity survey candidates answer after applying. Nobody deciding sees an answer. Any group under five people shows as "fewer than 5", so nobody can be picked out.</p>
    <label htmlFor="diversity-job">Job</label>
    <select id="diversity-job" value={job} onChange={(event) => setJob(event.target.value)}>
      <option value="">Every job</option>
      {jobs.map((j) => <option key={j.job_id} value={j.job_id}>{j.title}</option>)}
    </select>
    {error && <p className="error" role="alert">{error}</p>}
    {report && <>
      <p>{report.total_applications} applications · {report.answered} answered the survey · {report.declined} chose not to.</p>
      {report.dimensions.map((dimension) => <div key={dimension.key} className="table-scroll">
        <table>
          <caption>{dimension.label}</caption>
          <thead><tr><th>Group</th><th>Applied</th><th>Interviewed</th><th>Offered</th><th>Hired</th></tr></thead>
          <tbody>{dimension.groups.map((group) => <tr key={group.group}>
            <th scope="row">{group.group}</th>
            <td>{shown(group.applied)}</td>
            <td>{shown(group.interviewed)}{rate(group.interviewed, group.applied)}</td>
            <td>{shown(group.offered)}{rate(group.offered, group.applied)}</td>
            <td>{shown(group.hired)}{rate(group.hired, group.applied)}</td>
          </tr>)}</tbody>
        </table>
      </div>)}
    </>}
  </section>;
}

/** Offered on the "application received" page, when the organization asks. */
export function EqualOpportunitySurvey({ slug, token }: { slug: string; token: string }) {
  const [survey, setSurvey] = useState<PublicSurvey | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [state, setState] = useState<"open" | "sent" | "declined">("open");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { diversityApi.survey(slug).then(setSurvey).catch(() => setSurvey(null)); }, [slug]);
  if (!survey) return null;
  if (state !== "open") return <p role="status">{state === "sent" ? "Thank you. Your answers are kept apart from your application." : "Understood. Nothing more is asked."}</p>;

  async function send(declined: boolean, event?: FormEvent) {
    event?.preventDefault();
    setBusy(true); setError("");
    try { await diversityApi.answer(token, declined, declined ? {} : answers); setState(declined ? "declined" : "sent"); }
    catch (caught) { setError(errorMessage(caught, "Your answers were not saved. Please try again.")); }
    finally { setBusy(false); }
  }

  return <form className="apply eeo-survey" onSubmit={(event) => void send(false, event)} aria-labelledby="eeo-title">
    <h2 id="eeo-title">An optional survey</h2>
    <p>{survey.intro || "These questions help us see whether our hiring is fair. They are optional, kept apart from your application, and never seen by the people deciding."}</p>
    {survey.questions.map((question: Question) => <fieldset key={question.key}>
      <legend>{question.label}</legend>
      {[...question.options, "Prefer not to say"].map((option) => <label key={option} className="check">
        <input type="radio" name={`eeo-${question.key}`} checked={answers[question.key] === option}
          onChange={() => setAnswers((current) => ({ ...current, [question.key]: option }))} />{option}
      </label>)}
    </fieldset>)}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="job-actions">
      <button type="submit" disabled={busy}>Send my answers</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => void send(true)}>I'd rather not</button>
    </div>
  </form>;
}

export function EqualOpportunitySettings() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { diversityApi.settings().then(setSettings).catch((caught) => setError(errorMessage(caught, "Could not load the survey."))); }, []);
  if (!settings) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;

  const update = (index: number, changes: Partial<Question>) =>
    setSettings({ ...settings, questions: settings.questions.map((q, i) => (i === index ? { ...q, ...changes } : q)) });

  async function save(event: FormEvent) {
    event.preventDefault(); setError(""); setStatus("");
    try { setSettings(await diversityApi.save(settings!)); setStatus("Saved."); }
    catch (caught) { setError(errorMessage(caught, "Could not save the survey.")); }
  }

  const unused = (["gender", "ethnicity", "disability_status", "veteran_status"] as const)
    .filter((key) => !settings.questions.some((q) => q.key === key));
  return <form className="card notes-card settings-stack" onSubmit={(event) => void save(event)} aria-labelledby="eeo-settings-title">
    <h2 id="eeo-settings-title">Equal opportunity survey</h2>
    <p className="muted">Offered to candidates after they apply, never as part of applying. Answers are kept apart and read only as totals in Reports → Diversity, by people you give access to equal opportunity data under Settings → Team. Write the answer lists your country uses.</p>
    <label className="check"><input type="checkbox" checked={settings.enabled} onChange={(event) => setSettings({ ...settings, enabled: event.target.checked })} />Offer the survey after people apply</label>
    <label htmlFor="eeo-intro">What candidates read first (optional)</label>
    <textarea id="eeo-intro" rows={2} maxLength={1000} value={settings.intro ?? ""} onChange={(event) => setSettings({ ...settings, intro: event.target.value })} />
    {settings.questions.map((question, index) => <fieldset key={question.key}>
      <legend>{question.key.replace("_", " ")}</legend>
      <label htmlFor={`eeo-label-${question.key}`}>Question</label>
      <input id={`eeo-label-${question.key}`} required maxLength={200} value={question.label} onChange={(event) => update(index, { label: event.target.value })} />
      <label htmlFor={`eeo-options-${question.key}`}>Answers, one per line ("Prefer not to say" is always added)</label>
      <textarea id={`eeo-options-${question.key}`} rows={4} value={question.options.join("\n")} onChange={(event) => update(index, { options: event.target.value.split("\n") })} />
      <button type="button" className="link" onClick={() => setSettings({ ...settings, questions: settings.questions.filter((_, i) => i !== index) })}>Stop asking this</button>
    </fieldset>)}
    {unused.length > 0 && <div className="entry-actions">{unused.map((key) => <button key={key} type="button" className="secondary"
      onClick={() => setSettings({ ...settings, questions: [...settings.questions, { key, label: `Your ${key.replace("_status", "").replace("_", " ")}`, options: ["", ""] }] })}>
      Ask about {key.replace("_status", "").replace("_", " ")}</button>)}</div>}
    <div className="form-actions"><button type="submit">Save survey</button>
      {status && <p role="status">{status}</p>}{error && <p className="error" role="alert">{error}</p>}</div>
  </form>;
}

/**
 * Job templates (migration 0092): roles hired again and again, kept ready to
 * start from. A template is saved from a job, which brings its pipeline,
 * scorecards, interview kits, application questions, places, team and posting
 * wording; starting a job from one gives a draft with all of that.
 *
 * Kept by the people who create jobs, so this lives with Jobs rather than in
 * Settings, which only administrators open. Settings links here.
 */

import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage, type JobDetail } from "../api/client";
import { jobTemplatesApi, type TemplateDetail, type TemplateSummary } from "../api/jobs";
import { FormattedTextEditor } from "../components/FormattedTextEditor";
import { PayRangeFields } from "../components/JobFields";
import { ConfirmRemove, EmptyState, ErrorState, Icon, LoadingState, PageHeading, Skeleton } from "../components/ui";
import { formatDate } from "../dates";
import { employmentLabel } from "../jobFacts";
import { payDraft, payFields, payProblem, type PayDraft } from "../pay";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "6 stages · 2 application questions · 3 on the team". */
export function templateSetUp(template: Pick<TemplateSummary, "stage_count" | "question_count" | "team_size">): string {
  return [
    plural(template.stage_count, "stage"),
    plural(template.question_count, "application question"),
    template.team_size ? `${template.team_size} on the team` : "no team yet",
  ].join(" · ");
}

export function JobTemplatesPage() {
  const [templates, setTemplates] = useState<TemplateSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [editing, setEditing] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setError(null);
    jobTemplatesApi.list()
      .then((rows) => { if (live) setTemplates(rows); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the templates.")); });
    return () => { live = false; };
  }, [attempt]);

  async function remove(template: TemplateSummary) {
    setNotice(null);
    try {
      await jobTemplatesApi.remove(template.id);
      setTemplates((rows) => rows?.filter((row) => row.id !== template.id) ?? null);
      setNotice(`Deleted “${template.name}”. Jobs started from it keep everything they took.`);
    } catch (caught) {
      setNotice(errorMessage(caught, "Could not delete it."));
    }
  }

  return (
    <div className="page job-templates">
      <Link className="back-link" to="/jobs"><Icon name="back" size={16}/>All jobs</Link>
      <PageHeading eyebrow="BUILD YOUR TEAM" title="Job templates"
        description="Roles you hire again and again, with their stages, scorecards, questions and team ready to go."
        actions={<Link className="button secondary" to="/jobs/new"><Icon name="plus" size={16}/>Create a job</Link>} />
      {error && <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />}
      {!templates && !error && <Skeleton label="Loading templates…" shape="rows" count={3} />}
      {notice && <p className="muted" role="status">{notice}</p>}
      {templates && !templates.length && (
        <EmptyState icon="file" title="No templates yet"
          description="Open a job you hire for often, then choose Save as template under Job details & publishing.">
          <Link className="button" to="/jobs">Go to Jobs</Link>
        </EmptyState>
      )}
      {templates && templates.length > 0 && (
        <ul className="template-list">
          {templates.map((template) => (
            <li key={template.id} className="card template-card">
              {editing === template.id
                ? <TemplateEditor templateId={template.id} onCancel={() => setEditing(null)}
                    onSaved={(saved) => {
                      setTemplates((rows) => rows?.map((row) => (row.id === saved.id ? saved : row)) ?? null);
                      setEditing(null);
                    }} />
                : <>
                  <div className="template-head">
                    <div>
                      <h2>{template.name}</h2>
                      {template.summary && <p className="muted">{template.summary}</p>}
                    </div>
                    <Link className="button" to={`/jobs/new?template=${template.id}`}>Start a job</Link>
                  </div>
                  <p className="template-role">
                    <strong>{template.title}</strong>
                    {" · "}{employmentLabel(template.employment_type)}
                    {template.department ? ` · ${template.department}` : ""}
                  </p>
                  <p className="muted">{templateSetUp(template)}</p>
                  <p className="muted template-meta">
                    {template.used ? `Started ${plural(template.used, "job")}` : "Not used yet"}
                    {" · "}updated {formatDate(template.updated_at)}{template.updated_by_name ? ` by ${template.updated_by_name}` : ""}
                    {template.source_job_id && <>{" · "}<Link to={`/jobs/${template.source_job_id}/settings`}>saved from a job</Link></>}
                  </p>
                  <div className="job-actions">
                    <button type="button" className="link" onClick={() => setEditing(template.id)}>Edit</button>
                    <ConfirmRemove what={template.name} onConfirm={() => void remove(template)} />
                  </div>
                </>}
            </li>
          ))}
        </ul>
      )}
      <p className="muted template-foot">
        To change a template's stages, questions or team, change them on a job and save that job over the template.
      </p>
    </div>
  );
}

function TemplateEditor({ templateId, onSaved, onCancel }: {
  templateId: string;
  onSaved: (template: TemplateDetail) => void;
  onCancel: () => void;
}) {
  const [template, setTemplate] = useState<TemplateDetail | null>(null);
  const [name, setName] = useState("");
  const [summary, setSummary] = useState("");
  const [title, setTitle] = useState("");
  const [openings, setOpenings] = useState(1);
  const [remote, setRemote] = useState(false);
  const [description, setDescription] = useState("");
  const [requirements, setRequirements] = useState("");
  const [posting, setPosting] = useState("");
  const [pay, setPay] = useState<PayDraft>(payDraft());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    jobTemplatesApi.get(templateId).then((found) => {
      setTemplate(found);
      setName(found.name);
      setSummary(found.summary ?? "");
      setTitle(found.title);
      setOpenings(found.openings);
      setRemote(found.is_remote);
      setDescription(found.description_md ?? "");
      setRequirements(found.requirements_md ?? "");
      setPosting(found.posting_body_md ?? "");
      setPay(payDraft(found));
    }).catch((caught) => setError(errorMessage(caught, "Could not load the template.")));
  }, [templateId]);
  if (!template) return error ? <p className="error" role="alert">{error}</p> : <LoadingState label="Loading the template…" />;

  const problem = payProblem(pay);
  return (
    <form aria-label={`Edit ${template.name}`} onSubmit={(event) => {
      event.preventDefault();
      if (problem) return;
      setBusy(true);
      setError(null);
      jobTemplatesApi.edit(templateId, {
        name: name.trim(), summary: summary.trim() || null, title: title.trim(), openings, is_remote: remote,
        description_md: description || null, requirements_md: requirements || null, posting_body_md: posting || null,
        ...payFields(pay),
      }).then(onSaved)
        .catch((caught) => setError(errorMessage(caught, "Could not save the template.")))
        .finally(() => setBusy(false));
    }}>
      <h2>Edit template</h2>
      <div className="pair">
        <div>
          <label htmlFor="template-name">Template name</label>
          <input id="template-name" required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} />
        </div>
        <div>
          <label htmlFor="template-title">Job title</label>
          <input id="template-title" required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} />
        </div>
      </div>
      <label htmlFor="template-summary">What it is for (optional)</label>
      <input id="template-summary" maxLength={500} value={summary} placeholder="Our mid-level backend hire, every quarter"
        onChange={(event) => setSummary(event.target.value)} />
      <div className="pair">
        <div>
          <label htmlFor="template-openings">Openings</label>
          <input id="template-openings" type="number" min={1} max={999} value={openings}
            onChange={(event) => setOpenings(Number(event.target.value) || 1)} />
        </div>
        <label className="check template-remote">
          <input type="checkbox" checked={remote} onChange={(event) => setRemote(event.target.checked)} />
          <span>Remote</span>
        </label>
      </div>
      <label htmlFor="template-description">Description</label>
      <FormattedTextEditor id="template-description" label="Description" rows={5} value={description} onChange={setDescription} />
      <label htmlFor="template-requirements">Requirements</label>
      <FormattedTextEditor id="template-requirements" label="Requirements" rows={4} value={requirements} onChange={setRequirements} />
      <PayRangeFields idPrefix="template-salary" value={pay} onChange={setPay} note="Jobs started from the template take this range." />
      <label htmlFor="template-posting">Careers site wording</label>
      <FormattedTextEditor id="template-posting" label="Careers site wording" rows={6} value={posting} onChange={setPosting} />
      <p className="hint">
        Stages: {template.stages.map((stage) => stage.name).join(" → ") || "the organization's default"}.
        {template.hiring_manager_name ? ` Hiring manager: ${template.hiring_manager_name}.` : ""}
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions">
        <button type="submit" disabled={busy || !name.trim() || !title.trim() || !!problem}>{busy ? "Saving…" : "Save template"}</button>
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

/** On a job: save it as a new template, or over the one it came from. */
export function SaveAsTemplate({ job, onCancel }: { job: JobDetail; onCancel: () => void }) {
  const [templates, setTemplates] = useState<TemplateSummary[]>([]);
  const [mode, setMode] = useState<"new" | "update">(job.from_template ? "update" : "new");
  const [target, setTarget] = useState(job.from_template?.id ?? "");
  const [name, setName] = useState(job.title);
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<TemplateDetail | null>(null);
  useEffect(() => {
    jobTemplatesApi.list().then((rows) => {
      setTemplates(rows);
      if (!job.from_template && rows.length === 0) setMode("new");
    }).catch(() => setTemplates([]));
  }, [job.from_template]);

  if (saved) return (
    <section className="card close-job" role="status">
      <h2>Saved as “{saved.name}”</h2>
      <p className="muted">{templateSetUp(saved)}. New jobs can start from it under Create a job.</p>
      <div className="job-actions">
        <Link className="button secondary" to="/jobs/templates">See templates</Link>
        <button type="button" className="link" onClick={onCancel}>Done</button>
      </div>
    </section>
  );

  return (
    <form className="card close-job" aria-label="Save as template" onSubmit={(event) => {
      event.preventDefault();
      setBusy(true);
      setError(null);
      const work = mode === "update"
        ? jobTemplatesApi.resaveJob(job.job_id, target)
        : jobTemplatesApi.saveJob(job.job_id, { name: name.trim(), summary: summary.trim() || null });
      work.then(setSaved)
        .catch((caught) => setError(errorMessage(caught, "Could not save the template.")))
        .finally(() => setBusy(false));
    }}>
      <h2>Save as a template</h2>
      <p className="muted">
        A template keeps this job's wording and pay, its stages with their scorecards and interview kits, its
        application questions, places, hiring team and careers site wording. Applicants are never part of it.
      </p>
      {templates.length > 0 && (
        <fieldset className="segmented-choice">
          <legend className="sr-only">New or existing template</legend>
          <label className="check"><input type="radio" name="template-mode" checked={mode === "new"} onChange={() => setMode("new")} />
            <span>A new template</span></label>
          <label className="check"><input type="radio" name="template-mode" checked={mode === "update"} onChange={() => setMode("update")} />
            <span>Update an existing one with this job</span></label>
        </fieldset>
      )}
      {mode === "new" ? <>
        <label htmlFor="new-template-name">Template name</label>
        <input id="new-template-name" required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} />
        <label htmlFor="new-template-summary">What it is for (optional)</label>
        <input id="new-template-summary" maxLength={500} value={summary} onChange={(event) => setSummary(event.target.value)} />
      </> : <>
        <label htmlFor="update-template">Template to update</label>
        <select id="update-template" required value={target} onChange={(event) => setTarget(event.target.value)}>
          <option value="">Choose a template</option>
          {templates.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <p className="hint">Its name and summary stay; everything else is replaced by this job's.</p>
      </>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="job-actions">
        <button type="submit" disabled={busy || (mode === "new" ? !name.trim() : !target)}>{busy ? "Saving…" : "Save template"}</button>
        <button type="button" className="link" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

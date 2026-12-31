/**
 * Hiring stages: the organization's pipelines (Settings → Hiring stages) and
 * one job's own stages (the job's Stages part). Both edit a list the same way
 * and send the whole ordered list back; the server works out the changes and
 * holds the rules (migration 0083): Hired comes last, and a stage anyone has
 * been in stays, keeping its kind.
 */
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import {
  STAGE_KINDS, stageKindLabels, stagesApi,
  type JobStages, type PipelineTemplateRow, type StageDraft, type StageKind,
} from "../api/stages";
import { ConfirmRemove } from "./ui";

export type StageRow = { key: string; id?: string | null; name: string; kind: StageKind; current?: number; ever?: number };

let fresh = 0;
const newKey = () => `new-${++fresh}`;

export function toRows(stages: { id: string; name: string; kind: StageKind; current?: number; ever?: number }[]): StageRow[] {
  return stages.map((stage) => ({ ...stage, key: stage.id }));
}

function toDrafts(rows: StageRow[]): StageDraft[] {
  return rows.map(({ id, name, kind }) => ({ id: id ?? null, name: name.trim(), kind }));
}

/** What stops the list being saved, worded for the person editing, or "". */
export function stageProblem(rows: StageRow[]): string {
  if (rows.some((row) => !row.name.trim())) return "Every stage needs a name.";
  const seen = new Set<string>();
  for (const row of rows) {
    const key = row.name.trim().toLowerCase();
    if (seen.has(key)) return `Two stages are called ${row.name.trim()}.`;
    seen.add(key);
  }
  if (rows.length < 2) return "Add at least one stage before Hired.";
  return "";
}

const kindsBeforeHired = STAGE_KINDS.filter((kind) => kind !== "hired");

/** The rows of an editable stage list. Hired is pinned last; a used stage keeps its kind and stays. */
export function StageListEditor({ rows, onChange, disabled = false, label }: {
  rows: StageRow[]; onChange: (rows: StageRow[]) => void; disabled?: boolean; label: string;
}) {
  const last = rows.length - 1;
  const update = (index: number, change: Partial<StageRow>) =>
    onChange(rows.map((row, at) => (at === index ? { ...row, ...change } : row)));
  const move = (index: number, by: -1 | 1) => {
    const next = [...rows];
    next.splice(index + by, 0, ...next.splice(index, 1));
    onChange(next);
  };
  const add = () => onChange([...rows.slice(0, last), { key: newKey(), name: "", kind: "interview" }, ...rows.slice(last)]);

  return <div className="stage-editor">
    <ol className="stage-editor-list" aria-label={label}>
      {rows.map((row, index) => {
        const hired = row.kind === "hired";
        const used = (row.ever ?? 0) > 0;
        const name = row.name.trim() || `stage ${index + 1}`;
        return <li key={row.key} className={hired ? "stage-row pinned" : "stage-row"}>
          <span className="stage-number" aria-hidden="true">{index + 1}</span>
          <input aria-label={`Name of stage ${index + 1}`} value={row.name} maxLength={60} disabled={disabled}
            placeholder="Stage name" autoFocus={!row.id && !row.name}
            onChange={(event) => update(index, { name: event.target.value })} />
          {hired
            ? <span className="stage-kind-fixed" title="Every pipeline ends here">Hired · always last</span>
            : <select aria-label={`Kind of ${name}`} value={row.kind} disabled={disabled || used}
                title={used ? "People have been in this stage, so its kind stays." : "Where this stage counts in reports and automation"}
                onChange={(event) => update(index, { kind: event.target.value as StageKind })}>
                {kindsBeforeHired.map((kind) => <option key={kind} value={kind}>{stageKindLabels[kind]}</option>)}
              </select>}
          <span className="stage-usage">{row.ever === undefined ? null
            : row.ever === 0 ? <span className="muted">Nobody yet</span>
              : hired ? <><strong>{row.ever}</strong> hired</>
                : <><strong>{row.current ?? 0}</strong> here now · {row.ever} so far</>}</span>
          <span className="stage-row-actions">
            {!hired && <>
              <button type="button" className="icon-button" aria-label={`Move ${name} up`} disabled={disabled || index === 0}
                onClick={() => move(index, -1)}>↑</button>
              <button type="button" className="icon-button" aria-label={`Move ${name} down`} disabled={disabled || index >= last - 1}
                onClick={() => move(index, 1)}>↓</button>
              {used
                ? <span className="muted stage-keeps" title="People have been in this stage, so it stays. Rename or move it instead.">Stays</span>
                : !disabled && <ConfirmRemove what={name} onConfirm={() => onChange(rows.filter((_, at) => at !== index))} />}
            </>}
          </span>
        </li>;
      })}
    </ol>
    {!disabled && <button type="button" className="link stage-add" onClick={add}>+ Add a stage before Hired</button>}
  </div>;
}

// ---------------------------------------------------------------------------
// Settings → Hiring stages
// ---------------------------------------------------------------------------

type Editing = { id: string | null; name: string; description: string; rows: StageRow[] };

export function PipelineSettings() {
  const [pipelines, setPipelines] = useState<PipelineTemplateRow[] | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(() => stagesApi.pipelines().then(setPipelines), []);
  useEffect(() => { load().catch((caught) => setError(errorMessage(caught, "Could not load the pipelines."))); }, [load]);

  async function run(work: () => Promise<unknown>, failure: string, done?: string): Promise<boolean> {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
      await load();
      if (done) setNotice(done);
      return true;
    } catch (caught) {
      setError(errorMessage(caught, failure));
      return false;
    } finally {
      setBusy(false);
    }
  }

  function startNew(from?: PipelineTemplateRow) {
    const source = from ?? pipelines?.find((pipeline) => pipeline.is_default);
    setEditing({
      id: null, name: from ? `${from.name} (copy)` : "", description: from?.description ?? "",
      rows: (source?.stages ?? [{ id: "", name: "Applied", kind: "applied" as StageKind }, { id: "", name: "Hired", kind: "hired" as StageKind }])
        .map((stage) => ({ key: newKey(), name: stage.name, kind: stage.kind })),
    });
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!editing) return;
    const fields = { name: editing.name.trim(), description: editing.description.trim() || null, stages: toDrafts(editing.rows) };
    const saved = await run(
      () => editing.id ? stagesApi.changePipeline(editing.id, fields) : stagesApi.createPipeline(fields),
      "Could not save the pipeline.", editing.id ? `Saved ${fields.name}.` : `Added ${fields.name}.`);
    if (saved) setEditing(null);
  }

  const problem = editing ? (editing.name.trim() ? stageProblem(editing.rows) : "Give the pipeline a name.") : "";

  return <section className="card notes-card settings-section hiring-stages" aria-label="Hiring stages">
    <div className="settings-list-head">
      <h3>Pipelines {pipelines && <span className="count-pill">{pipelines.length}</span>}</h3>
      {!editing && <button type="button" className="secondary" onClick={() => startNew()} disabled={!pipelines}>New pipeline</button>}
    </div>
    <p className="section-intro">
      A pipeline is the list of stages a new job starts with. Each job then has its own copy, which its team can
      change on the job’s Stages tab, so changing a pipeline here affects only jobs created afterwards. Every pipeline
      ends in Hired. A stage’s kind decides where it counts in reports and which automation rules apply to it.
    </p>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="notice">{notice}</p>}

    {editing && <form className="pipeline-form" onSubmit={(event) => void save(event)} aria-label={editing.id ? `Edit ${editing.name}` : "New pipeline"}>
      <div className="pipeline-form-fields">
        <label>Name *<input value={editing.name} maxLength={80} required autoFocus={!editing.id}
          onChange={(event) => setEditing({ ...editing, name: event.target.value })} placeholder="e.g. Engineering" /></label>
        <label>Description<input value={editing.description} maxLength={300}
          onChange={(event) => setEditing({ ...editing, description: event.target.value })} placeholder="When to use it" /></label>
      </div>
      <StageListEditor label="Stages" rows={editing.rows} onChange={(rows) => setEditing({ ...editing, rows })} />
      {problem && <p className="muted stage-problem">{problem}</p>}
      <div className="form-actions">
        <button type="submit" disabled={busy || Boolean(problem)}>{editing.id ? "Save pipeline" : "Add pipeline"}</button>
        <button type="button" className="link" onClick={() => setEditing(null)}>Cancel</button>
      </div>
    </form>}

    {pipelines === null ? !error && <p className="muted">Loading…</p>
      : <ul className="pipeline-list">{pipelines.map((pipeline) => <li key={pipeline.id} className="pipeline-card">
        <div className="pipeline-card-head">
          <div>
            <strong>{pipeline.name}</strong>
            {pipeline.is_default && <span className="status-badge">Default</span>}
            {pipeline.description && <p className="muted">{pipeline.description}</p>}
          </div>
          <span className="muted">{pipeline.jobs === 0 ? "No open jobs use it" : `${pipeline.jobs} open job${pipeline.jobs === 1 ? "" : "s"} started from it`}</span>
        </div>
        <ol className="stage-flow" aria-label={`Stages of ${pipeline.name}`}>
          {pipeline.stages.map((stage) => <li key={stage.id} data-kind={stage.kind}>{stage.name}</li>)}
        </ol>
        <div className="row-actions">
          <button type="button" className="link" disabled={busy} onClick={() => setEditing({
            id: pipeline.id, name: pipeline.name, description: pipeline.description ?? "", rows: toRows(pipeline.stages),
          })}>Edit</button>
          <button type="button" className="link" disabled={busy} onClick={() => startNew(pipeline)}>Duplicate</button>
          {!pipeline.is_default && <>
            <button type="button" className="link" disabled={busy}
              onClick={() => void run(() => stagesApi.makeDefault(pipeline.id), "Could not change the default.", `${pipeline.name} is now the default.`)}>
              Make default</button>
            <ConfirmRemove what={pipeline.name} busy={busy}
              onConfirm={() => void run(() => stagesApi.removePipeline(pipeline.id), "Could not delete the pipeline.", `Deleted ${pipeline.name}. Jobs made from it keep their stages.`)} />
          </>}
        </div>
      </li>)}</ul>}
  </section>;
}

// ---------------------------------------------------------------------------
// One job's stages
// ---------------------------------------------------------------------------

export function JobStagesEditor({ jobId, onSaved }: { jobId: string; onSaved?: () => void }) {
  const [data, setData] = useState<JobStages | null>(null);
  const [rows, setRows] = useState<StageRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const show = useCallback((found: JobStages) => { setData(found); setRows(toRows(found.stages)); }, []);
  useEffect(() => {
    stagesApi.forJob(jobId).then(show).catch((caught) => setError(errorMessage(caught, "Could not load the stages.")));
  }, [jobId, show]);

  const saved = data ? toRows(data.stages) : [];
  const dirty = JSON.stringify(toDrafts(rows)) !== JSON.stringify(toDrafts(saved));
  const problem = stageProblem(rows);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      show(await stagesApi.saveForJob(jobId, toDrafts(rows)));
      setNotice("Stages saved. The board shows them now.");
      onSaved?.();
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the stages."));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <section className="card notes-card job-stages" aria-label="Stages">
    {error ? <p role="alert" className="error">{error}</p> : <p className="muted">Loading…</p>}
  </section>;

  return <form className="card notes-card job-stages" aria-label="Stages" onSubmit={(event) => void save(event)}>
    <h2>Stages</h2>
    <p className="section-intro">
      The columns of this job’s board, in order.
      {data.pipeline_name ? ` It started from the ${data.pipeline_name} pipeline; changes here stay with this job.` : " Changes here stay with this job."}
      {" "}A stage people have been in stays and keeps its kind, because their history points at it; rename or move it instead.
    </p>
    {!data.can_edit && data.reason && <p className="notice">{data.reason}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="notice">{notice}</p>}
    <StageListEditor label="Stages of this job" rows={rows} onChange={(next) => { setRows(next); setNotice(""); }} disabled={!data.can_edit || busy} />
    {data.can_edit && <>
      {dirty && problem && <p className="muted stage-problem">{problem}</p>}
      <div className="form-actions">
        <button type="submit" disabled={busy || !dirty || Boolean(problem)}>Save stages</button>
        {dirty && <button type="button" className="link" onClick={() => setRows(saved)}>Undo changes</button>}
      </div>
    </>}
  </form>;
}

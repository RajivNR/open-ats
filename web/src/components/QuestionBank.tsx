/**
 * The interview question bank: the library administrators curate, and the kits
 * a job stage draws on.
 *
 * A question that has been asked is retired rather than deleted, so the notes
 * written against it keep the question they answer. The interface says which
 * questions are in that state instead of offering a delete that would fail.
 */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { request, errorMessage } from "../api/client";
import { QuestionDrafts } from "./QuestionDrafts";
import { ConfirmRemove } from "./ui";

type Question = {
  id: string; prompt: string; guidance: string | null; tags: string[];
  attribute_id: string | null; attribute_name: string | null; template_name: string | null;
  retired_at: string | null; asked: boolean; kit_count: number;
};
type KitQuestion = { id: string; prompt: string; retired_at: string | null; position: number };
type Kit = { id: string; name: string; description: string | null; is_active: boolean;
  size: number; questions: KitQuestion[] };
type Attribute = { id: string; name: string; template_name: string };
type Stage = { id: string; name: string; kind: string; job_id: string; job_title: string; job_reference: string; set_id: string | null };
type Data = { questions: Question[]; kits: Kit[]; attributes: Attribute[]; stages: Stage[] };

type View = "questions" | "kits" | "stages" | "drafts";

export function QuestionBank() {
  const [data, setData] = useState<Data | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [view, setView] = useState<View>("questions");
  const [editing, setEditing] = useState<{ question?: Question } | null>(null);
  const [editingKit, setEditingKit] = useState<{ kit?: Kit } | null>(null);
  const reload = () => setVersion(v => v + 1);
  useEffect(() => {
    let live = true;
    request<Data>("/settings/question-bank").then(value => {
      if (live) { setData(value); setError(""); }
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [version]);

  async function act(path: string, method: string, failure: string) {
    try { await request(path, { method }); reload(); }
    catch (e) { setError(errorMessage(e, failure)); }
  }

  const live = data?.questions.filter(q => !q.retired_at) ?? [];
  const retired = data?.questions.filter(q => q.retired_at) ?? [];
  // Stages grouped under their job, in the order the server sent them.
  const jobs = new Map<string, { title: string; reference: string; stages: Stage[] }>();
  for (const stage of data?.stages ?? []) {
    const job = jobs.get(stage.job_id) ?? { title: stage.job_title, reference: stage.job_reference, stages: [] };
    job.stages.push(stage);
    jobs.set(stage.job_id, job);
  }
  const views: [View, string][] = [
    ["questions", `Questions (${live.length})`], ["kits", `Kits (${data?.kits.length ?? 0})`],
    ["stages", `Kits by stage (${data?.stages.length ?? 0})`], ["drafts", "AI drafts"],
  ];

  return <section className="card notes-card question-bank">
    <div className="settings-list-head">
      <div><h2>Interview questions</h2>
        <p className="section-intro">Write each question once, with the guidance an interviewer needs, so a panel asks every candidate the same things.</p></div>
      {view === "questions" && <button type="button" onClick={() => setEditing({})}>Add question</button>}
      {view === "kits" && <button type="button" onClick={() => setEditingKit({})}>Create kit</button>}
    </div>
    <div className="segmented" role="group" aria-label="Show">
      {views.map(([key, label]) => <button key={key} type="button" aria-pressed={view === key} className={view === key ? "active" : ""}
        onClick={() => setView(key)}>{label}</button>)}
    </div>
    {error && <p className="error" role="alert">{error} <button onClick={reload}>Retry</button></p>}

    {view === "questions" && <>
      {editing && <QuestionEditor key={editing.question?.id ?? "new"} question={editing.question}
        attributes={data?.attributes ?? []} onCancel={() => setEditing(null)}
        onSaved={() => { setEditing(null); reload(); }} />}
      {!!live.length && <ul className="bank-list" aria-label="Questions">{live.map(question => <li key={question.id}>
        <div className="bank-item">
          <strong>{question.prompt}</strong>
          <span className="bank-meta">
            {question.attribute_name && <span>Scores <em>{question.attribute_name}</em> ({question.template_name})</span>}
            {question.kit_count > 0 && <span>In {question.kit_count} kit{question.kit_count === 1 ? "" : "s"}</span>}
            {question.asked && <span>Asked</span>}
          </span>
          {question.guidance && <p className="muted">{question.guidance}</p>}
          {!!question.tags.length && <ul className="skills bank-tags">{question.tags.map(tag => <li key={tag}>{tag}</li>)}</ul>}
        </div>
        <span className="row-actions">
          <button type="button" className="link" onClick={() => setEditing({ question })}>Edit</button>
          <button type="button" className="link" onClick={() => void act(`/settings/question-bank/questions/${question.id}/retire`, "POST", "Could not retire the question.")}>Retire</button>
          {!question.asked && question.kit_count === 0 &&
            <button type="button" className="link danger-link" onClick={() => void act(`/settings/question-bank/questions/${question.id}`, "DELETE", "Could not delete the question.")}>Delete</button>}
        </span>
      </li>)}</ul>}
      {!live.length && !error && data && <p className="muted">No questions yet.</p>}

      {!!retired.length && <details className="bank-retired"><summary>Retired questions ({retired.length})</summary>
        <p className="muted">A question that has been asked is retired, never deleted, so the notes written against it keep the question they answer. Retired questions stay out of new kits and panels.</p>
        <ul className="settings-list">{retired.map(question => <li key={question.id}>
          <span>{question.prompt}</span>
          <button type="button" className="link" onClick={() => void act(`/settings/question-bank/questions/${question.id}/restore`, "POST", "Could not restore the question.")}>Restore</button>
        </li>)}</ul>
      </details>}
    </>}

    {view === "kits" && <>
      <p className="section-intro">A kit is an ordered set of questions a job stage asks. Attach one to a stage and every panel at that stage starts from the same list.</p>
      {editingKit && <KitEditor key={editingKit.kit?.id ?? "new-kit"} kit={editingKit.kit}
        questions={live} onCancel={() => setEditingKit(null)}
        onSaved={() => { setEditingKit(null); reload(); }} />}
      {data?.kits.length ? <ul className="bank-list" aria-label="Kits">{data.kits.map(kit => <li key={kit.id}>
        <div className="bank-item">
          <strong>{kit.name}</strong>
          <span className="bank-meta"><span>{kit.size} question{kit.size === 1 ? "" : "s"}</span>{!kit.is_active && <span>Inactive</span>}
            <span>Used at {data.stages.filter(stage => stage.set_id === kit.id).length} stage{data.stages.filter(stage => stage.set_id === kit.id).length === 1 ? "" : "s"}</span></span>
          {kit.description && <p className="muted">{kit.description}</p>}
        </div>
        <span className="row-actions">
          <button type="button" className="link" aria-label={`Edit ${kit.name}`} onClick={() => setEditingKit({ kit })}>Edit</button>
          <ConfirmRemove what={`kit ${kit.name}`} onConfirm={() => void act(`/settings/question-bank/kits/${kit.id}`, "DELETE", "Could not delete the kit.")} />
        </span>
      </li>)}</ul> : data && <p className="muted">No kits yet.</p>}
    </>}

    {/* Attaching a kit is what makes every panel at that stage start from it. */}
    {view === "stages" && (!data?.stages.length
      ? <p className="muted">No open job has a screening, assessment or interview stage yet.</p>
      : <>
        <p className="section-intro">Choose the kit each stage asks. Interviewers at that stage see its questions to divide between them.</p>
        {[...jobs.entries()].map(([jobId, job]) => <div key={jobId} className="stage-kit-job">
          <h3>{job.title} <span className="muted">{job.reference}</span></h3>
          {job.stages.map(stage => <StageKit key={`${stage.id}-${version}`} stage={stage} kits={data.kits} />)}
        </div>)}
      </>)}

    {view === "drafts" && <QuestionDrafts onChanged={reload} />}
  </section>;
}

function StageKit({ stage, kits }: { stage: Stage; kits: Kit[] }) {
  const [value, setValue] = useState(stage.set_id ?? "");
  // What the server has now, so Save lights up only for a real change.
  const [saved, setSaved] = useState(stage.set_id ?? "");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const submitting = useRef(false);
  const label = `${stage.job_title} (${stage.job_reference}) / ${stage.name}`;
  return <form className="stage-kit" aria-label={label} onSubmit={async event => {
    event.preventDefault(); if (submitting.current) return;
    submitting.current = true; setBusy(true); setStatus("");
    try {
      await request(`/settings/question-bank/stages/${stage.id}`, { method: "PUT", body: JSON.stringify({ set_id: value || null }) });
      setSaved(value);
      setStatus(value ? "Saved. Panels at this stage now start from this kit." : "Saved. This stage has no kit.");
    } catch (e) { setStatus(errorMessage(e, "Could not attach the kit.")); }
    finally { submitting.current = false; setBusy(false); }
  }}>
    <span className="stage-kit-name">{stage.name}</span>
    <select aria-label={`Kit for ${stage.name}`} value={value} onChange={e => { setValue(e.target.value); setStatus(""); }}>
      <option value="">No kit</option>
      {kits.filter(kit => kit.is_active || kit.id === value).map(kit => (
        <option key={kit.id} value={kit.id} disabled={!kit.is_active}>{kit.name} · {kit.size} question{kit.size === 1 ? "" : "s"}{!kit.is_active ? " (inactive)" : ""}</option>
      ))}
    </select>
    <button className="secondary" disabled={busy || value === saved}>{busy ? "Saving…" : "Save"}</button>
    {status && <span role="status" className="muted">{status}</span>}
  </form>;
}

function QuestionEditor({ question, attributes, onSaved, onCancel }: {
  question?: Question; attributes: Attribute[]; onSaved: () => void; onCancel: () => void;
}) {
  const [prompt, setPrompt] = useState(question?.prompt ?? "");
  const [guidance, setGuidance] = useState(question?.guidance ?? "");
  const [tags, setTags] = useState((question?.tags ?? []).join(", "));
  const [attributeId, setAttributeId] = useState(question?.attribute_id ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (submitting.current) return;
    submitting.current = true; setBusy(true); setError("");
    try {
      await request(`/settings/question-bank/questions${question ? `/${question.id}` : ""}`, {
        method: question ? "PUT" : "POST",
        body: JSON.stringify({
          prompt, guidance: guidance || null,
          tags: tags.split(",").map(t => t.trim()).filter(Boolean),
          attribute_id: attributeId || null,
        }),
      });
      onSaved();
    } catch (e) { setError(errorMessage(e, "Could not save the question.")); }
    finally { submitting.current = false; setBusy(false); }
  }
  return <form className="note-form" onSubmit={submit}>
    <h3>{question ? "Edit question" : "New question"}</h3>
    <label>Question<textarea required maxLength={1000} value={prompt} onChange={e => setPrompt(e.target.value)} /></label>
    <label>What to listen for<textarea maxLength={4000} value={guidance} onChange={e => setGuidance(e.target.value)} />
      <span className="muted">Shown to the interviewer beside the question. A question without it leaves each interviewer to invent their own bar.</span></label>
    <label>Tags<input maxLength={400} value={tags} onChange={e => setTags(e.target.value)} placeholder="ownership, system design" />
      <span className="muted">Separated by commas. Used to find questions when building a kit.</span></label>
    <label>Scores which criterion?<select value={attributeId} onChange={e => setAttributeId(e.target.value)}>
      <option value="">No criterion — an opening or context question</option>
      {attributes.map(a => <option key={a.id} value={a.id}>{a.template_name} / {a.name}</option>)}
    </select></label>
    {error && <p role="alert" className="error">{error}</p>}
    <div className="entry-actions"><button type="submit" disabled={busy}>{busy ? "Saving…" : "Save question"}</button>
      <button type="button" disabled={busy} onClick={onCancel}>Cancel editing</button></div>
  </form>;
}

function KitEditor({ kit, questions, onSaved, onCancel }: {
  kit?: Kit; questions: Question[]; onSaved: () => void; onCancel: () => void;
}) {
  const [name, setName] = useState(kit?.name ?? "");
  const [description, setDescription] = useState(kit?.description ?? "");
  const [active, setActive] = useState(kit?.is_active ?? true);
  // Retired questions already in the kit are dropped: they cannot be saved back.
  const [chosen, setChosen] = useState<string[]>(
    (kit?.questions ?? []).filter(q => !q.retired_at).map(q => q.id));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const move = (index: number, by: number) => setChosen(rows => {
    const target = index + by;
    if (target < 0 || target >= rows.length) return rows;
    const next = [...rows];
    const [moved] = next.splice(index, 1);
    if (moved === undefined) return rows;
    next.splice(target, 0, moved);
    return next;
  });
  async function submit(event: FormEvent) {
    event.preventDefault(); if (submitting.current) return;
    submitting.current = true; setBusy(true); setError("");
    try {
      await request(`/settings/question-bank/kits${kit ? `/${kit.id}` : ""}`, {
        method: kit ? "PUT" : "POST",
        body: JSON.stringify({ name, description: description || null, is_active: active, question_ids: chosen }),
      });
      onSaved();
    } catch (e) { setError(errorMessage(e, "Could not save the kit.")); }
    finally { submitting.current = false; setBusy(false); }
  }
  const byId = new Map(questions.map(q => [q.id, q]));
  return <form className="note-form" onSubmit={submit}>
    <h3>{kit ? "Edit kit" : "New kit"}</h3>
    <label>Kit name<input required maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
    <label>Description<textarea maxLength={2000} value={description} onChange={e => setDescription(e.target.value)} /></label>
    <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />Active</label>
    <fieldset disabled={busy}><legend>Questions in order</legend>
      {chosen.map((id, i) => <div className="workflow-details" key={id}>
        {i + 1}. {byId.get(id)?.prompt ?? "(question unavailable)"}
        <div className="entry-actions">
          <button type="button" disabled={i === 0} onClick={() => move(i, -1)}>Move up</button>
          <button type="button" disabled={i === chosen.length - 1} onClick={() => move(i, 1)}>Move down</button>
          <button type="button" onClick={() => setChosen(rows => rows.filter(row => row !== id))}>Remove</button>
        </div>
      </div>)}
      {!chosen.length && <p className="muted">No questions yet.</p>}
      <label>Add a question<select value="" onChange={e => { if (e.target.value) setChosen(rows => [...rows, e.target.value]); }}>
        <option value="">Choose a question…</option>
        {questions.filter(q => !chosen.includes(q.id)).map(q =>
          <option key={q.id} value={q.id}>{q.prompt}</option>)}
      </select></label>
    </fieldset>
    {error && <p role="alert" className="error">{error}</p>}
    <div className="entry-actions"><button type="submit" disabled={busy}>{busy ? "Saving…" : "Save kit"}</button>
      <button type="button" disabled={busy} onClick={onCancel}>Cancel editing</button></div>
  </form>;
}

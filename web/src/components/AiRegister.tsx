import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { ai, purposeLabels, type ModelAction, type ModelFields, type RegisteredModel } from "../api/ai";
import { StatusBadge } from "./ui";
import { WorkflowForm } from "./WorkflowForm";
import { errorMessage } from "../api/client";
import { formatDate } from "../dates";

const purposes = Object.entries(purposeLabels).map(([value, label]) => ({ value, label }));
const tiers = [
  { value: "high", label: "High: ranks, filters or decides about people" },
  { value: "limited", label: "Limited: extracts or drafts, a person decides" },
  { value: "minimal", label: "Minimal: no effect on candidates" },
];
const statusLabels: Record<RegisteredModel["status"], string> = { draft: "needs_review", active: "active", suspended: "on_hold", retired: "cancelled" };
// Where the feature a registered system serves is set up, so the register links to it.
const usedFor: Partial<Record<RegisteredModel["purpose"], { label: string; to: string }>> = {
  transcription: { label: "Interview transcripts, set up under Interview recording", to: "/settings/interview-recording#transcripts" },
  question_generation: { label: "Drafting interview questions, under Interview questions", to: "/settings/question-bank" },
};

function fields(values: Record<string, string>): ModelFields {
  return {
    key: values.key ?? "", name: values.name ?? "", provider: values.provider ?? "", version: values.version ?? "",
    purpose: values.purpose as ModelFields["purpose"], risk_tier: values.risk_tier as ModelFields["risk_tier"],
    documentation_url: values.documentation_url || null,
  };
}

/** The AI register: which systems run against candidate data, at what risk, approved by whom. */
export function AiRegister() {
  const [models, setModels] = useState<RegisteredModel[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const reload = () => setVersion(v => v + 1);
  const { hash } = useLocation();
  // Linked to an entry (#model-…) from another screen: show it.
  useEffect(() => {
    if (models && hash.startsWith("#model-")) document.getElementById(hash.slice(1))?.scrollIntoView?.({ block: "start" });
  }, [models, hash]);
  useEffect(() => {
    let live = true;
    ai.models().then(rows => { if (live) { setModels(rows); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load the AI register.")); });
    return () => { live = false; };
  }, [version]);

  return <section className="card notes-card"><h2>AI register</h2>
    <p>Every AI system that processes candidate data, with its purpose and risk tier. A system cannot run until an administrator approves it, and approval is recorded in your name. Output from high-risk systems waits for human review.</p>
    {error && <p className="error" role="alert">{error} <button onClick={reload}>Retry</button></p>}
    <details><summary>Register an AI system</summary>
      <WorkflowForm key={`new-${version}`} fields={formFields()} submitLabel="Register system"
        onSubmit={async values => { await ai.registerModel(fields(values)); reload(); }} />
    </details>
    {models?.map(model => <ModelEntry key={`${model.id}-${version}`} model={model} onChanged={reload} linked={hash === `#model-${model.id}`} />)}
    {models && !models.length && <p>No AI systems are registered.</p>}
  </section>;
}

function formFields(model?: RegisteredModel) {
  return [
    { name: "name", label: "Name", required: true, value: model?.name },
    { name: "provider", label: "Provider", required: true, value: model?.provider },
    { name: "key", label: "Model identifier", required: true, value: model?.key },
    { name: "version", label: "Version", required: true, value: model?.version },
    { name: "purpose", label: "Purpose", required: true, value: model?.purpose, options: purposes },
    { name: "risk_tier", label: "Risk tier", required: true, value: model?.risk_tier ?? "high", options: tiers },
    { name: "documentation_url", label: "Documentation link", type: "url", value: model?.documentation_url ?? undefined },
  ];
}

function ModelEntry({ model, onChanged, linked }: { model: RegisteredModel; onChanged: () => void; linked: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmRetire, setConfirmRetire] = useState(false);
  const guard = useRef(false);
  const locked = model.runs > 0;
  async function act(action: ModelAction) {
    if (guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try { await ai.modelAction(model.id, action); onChanged(); }
    catch (e) { setError(errorMessage(e, "Could not update the register.")); }
    finally { guard.current = false; setBusy(false); }
  }
  const overrideRate = model.reviews ? Math.round((model.overrides / model.reviews) * 100) : null;

  const use = usedFor[model.purpose];
  return <details id={`model-${model.id}`} className="workflow-details" open={linked || undefined}><summary>{model.name} v{model.version} · {purposeLabels[model.purpose]} · {model.risk_tier} risk <StatusBadge value={statusLabels[model.status]} /></summary>
    <p>{model.provider} / {model.key}. {model.status === "draft" ? "Not approved." : model.approved_by_name ? `Approved by ${model.approved_by_name}${model.approved_at ? ` on ${formatDate(model.approved_at)}` : ""}.` : "Approved."}
      {model.retired_at && ` Retired on ${formatDate(model.retired_at)}.`}</p>
    {use && <p>Used for: <Link to={use.to}>{use.label}</Link></p>}
    <p>{model.runs} run{model.runs === 1 ? "" : "s"}{model.last_run_at && `, last ${formatDate(model.last_run_at)}`} · {model.reviews} human review{model.reviews === 1 ? "" : "s"}
      {overrideRate !== null && ` · ${overrideRate}% overridden`}{model.awaiting_review > 0 && ` · ${model.awaiting_review} awaiting review`}</p>
    {model.status !== "retired" && <div className="entry-actions">
      {model.status !== "active" && <button disabled={busy} onClick={() => void act("approve")}>Approve {model.name}</button>}
      {model.status === "active" && <button className="secondary" disabled={busy} onClick={() => void act("suspend")}>Suspend {model.name}</button>}
      {confirmRetire
        ? <><span>Retiring is permanent. Runs stay in the register.</span>
          <button disabled={busy} onClick={() => void act("retire")}>Confirm retirement</button>
          <button className="secondary" disabled={busy} onClick={() => setConfirmRetire(false)}>Keep {model.name}</button></>
        : <button className="secondary" disabled={busy} onClick={() => setConfirmRetire(true)}>Retire {model.name}</button>}
    </div>}
    {error && <p className="error" role="alert">{error}</p>}
    {model.status !== "retired" && <>
      {locked && <p className="muted">This system has run, so its identifier, version, provider, purpose and risk tier are fixed. Register a new version to change them.</p>}
      <WorkflowForm fields={formFields(model)} submitLabel="Save details"
        onSubmit={async values => { await ai.editModel(model.id, fields(values)); onChanged(); }} />
    </>}
  </details>;
}

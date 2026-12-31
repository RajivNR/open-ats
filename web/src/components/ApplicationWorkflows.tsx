import { useEffect, useState } from "react";
import { ReferencesPanel } from "./References";
import { AssignmentsPanel } from "./Assignments";
import { Link } from "react-router";
import { api, errorMessage, request, type ApplicationRow, type Profile, type ReasonCode, type StageColumn } from "../api/client";
import { post, workflows, type LifecycleAction, type Offer, type OfferAction, type OfferTerms } from "../api/workflows";
import { useAuth } from "../auth";
import { useOrganizationName } from "../organization";
import { fillTemplate } from "../templates";
import { MoreMenu, StatusBadge } from "./ui";
import { WorkflowForm } from "./WorkflowForm";
import { localeFor } from "../pay";
import { StepDecision } from "./RequisitionApproval";
import { SCHEDULE_EVENT } from "./Interviews";
import { OfferLetterPanel } from "./OfferLetters";
import { ApprovalSteps, CandidateAskForm, OfferHistory, StarterSummary } from "./OfferExtras";
import { RejectDialog } from "./RejectDialog";
import { formatDate } from "../dates";

const day = (iso: string) =>
  formatDate(iso);
const moment = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

/** What has happened to an offer, in order, from the dates the server keeps. */
function OfferTimeline({ offer, approver }: { offer: Offer; approver: string | null }) {
  const steps = [
    `Drafted ${day(offer.created_at)}`,
    approver ? `approved by ${approver}` : null,
    offer.extended_at ? `extended ${day(offer.extended_at)}` : null,
    offer.decided_at ? `${offer.status === "accepted" ? "accepted" : offer.status === "declined" ? "declined" : "closed"} ${day(offer.decided_at)}` : null,
  ].filter((step): step is string => !!step);
  return <p className="muted offer-timeline">{steps.join(" · ")}</p>;
}

export function ApplicationWorkflows({ profile, onChanged, compact = false }: { profile: Profile; onChanged: () => Promise<void>; compact?: boolean }) {
  const { identity } = useAuth();
  if (!identity || !["owner", "admin", "recruiter", "hiring_manager"].includes(identity.role)) return null;
  return <section className="card notes-card applications-section"><h2>{compact ? "Application decision" : "Applications and offers"}</h2>
    {!profile.applications.length && <p className="muted">Not in any hiring process yet. Add them to an open requisition to start one.</p>}
    {profile.applications.map(application =>
      <ApplicationCard key={application.application_id} application={application} onChanged={onChanged} compact={compact}
        candidateName={[profile.candidate.first_name, profile.candidate.last_name].filter(Boolean).join(" ") || "this candidate"}
        contact={{
          id: profile.candidate.id,
          firstName: profile.candidate.preferred_name || profile.candidate.first_name || "",
          email: profile.emails.find((row) => row.is_primary)?.email ?? profile.emails[0]?.email ?? null,
        }} />)}
    {!compact && <AssignCandidate candidateId={profile.candidate.id} onChanged={onChanged} />}
  </section>;
}

function AssignCandidate({ candidateId, onChanged }: { candidateId: string; onChanged: () => Promise<void> }) {
  const [jobs, setJobs] = useState<{ value: string; label: string }[]>([]);
  const [error, setError] = useState("");
  useEffect(() => { void api.jobs().then(rows => setJobs(rows.filter(j => j.status === "open").map(j => ({ value: j.job_id, label: j.title })))).catch(e => setError(e.message)); }, []);
  return <details className="assign-candidate"><summary>Add to a requisition</summary>{error && <p role="alert">{error}</p>}
    <WorkflowForm fields={[{ name: "job_id", label: "Open requisition", required: true, options: jobs }]}
      submitLabel="Add candidate" onSubmit={async v => { await post(`/candidates/${candidateId}/applications`, { job_id: v.job_id, is_prospect: true }); await onChanged(); }} />
  </details>;
}

/**
 * One application: where it stands before anything can be done to it. The
 * stages come from the job's board, so the strip shows the pipeline this job
 * actually has; without them the card still reads, only without the strip.
 */
type Contact = { id: string; firstName: string; email: string | null };

function ApplicationCard({ application, candidateName, contact, onChanged, compact = false }: { application: ApplicationRow; candidateName: string; contact?: Contact; onChanged: () => Promise<void>; compact?: boolean }) {
  // undefined while loading, null if the board could not be read.
  const [stages, setStages] = useState<StageColumn[] | null | undefined>(undefined);
  const [historyVersion, setHistoryVersion] = useState(0);
  useEffect(() => {
    let live = true;
    api.board(application.job_id).then(board => { if (live) setStages(board.columns); }).catch(() => { if (live) setStages(null); });
    return () => { live = false; };
  }, [application.job_id]);
  const titleId = `application-${application.application_id}`;
  const unmet = application.unmet_requirements;
  return <article className="application-card" aria-labelledby={titleId}>
    <header className="application-card-head">
      <div className="grow">
        <h3 id={titleId}><Link to={`/jobs/${application.job_id}`}>{application.job_title}</Link></h3>
        <p className="muted">{application.job_reference} · Applied {day(application.applied_at)}
          {application.source && <> · From {application.source}{application.campaign && <> ({application.campaign})</>}</>}</p>
      </div>
      <StatusBadge value={application.status} />
    </header>
    {stages && <StageProgress stages={stages} current={application.stage_name}
      closed={["rejected", "withdrawn"].includes(application.status)} />}
    {unmet > 0 && <p className="requirement-note">
      {unmet} answer{unmet === 1 ? "" : "s"} {unmet === 1 ? "misses" : "miss"} a requirement for this role. A person reviews it; nobody is rejected for it automatically.
    </p>}
    {/* The actions wait for the stages, so the buttons do not rearrange under a click. */}
    {stages === undefined ? null : application.can_manage
      ? <LifecycleActions application={application} stages={stages ?? []} candidateName={candidateName} contact={contact}
          onDone={async () => { setHistoryVersion(v => v + 1); await onChanged(); }} />
      : <p className="muted">You can view this application but not change it.</p>}
    {!compact && <>
      <DecisionHistory applicationId={application.application_id} version={historyVersion} />
      <OfferPanel application={application} />
      <AssignmentsPanel applicationId={application.application_id} canManage={application.can_manage} />
      {application.can_manage && <ReferencesPanel applicationId={application.application_id} />}
    </>}
  </article>;
}

/** The job's stages in order, with those passed, the one it is in, and those ahead. */
function StageProgress({ stages, current, closed }: { stages: StageColumn[]; current: string | null; closed: boolean }) {
  const at = stages.findIndex(stage => stage.stage_name === current);
  return <ol className={closed ? "stage-progress closed" : "stage-progress"} aria-label="Stages">
    {stages.map((stage, index) => {
      const state = index < at ? "done" : index === at ? "current" : "ahead";
      return <li key={stage.job_stage_id} className={state} aria-current={state === "current" ? "step" : undefined}>
        {stage.stage_name}
      </li>;
    })}
  </ol>;
}

type Choice = { action: LifecycleAction["action"]; label: string; submit: string };
// What can happen next, by where the application stands. Each is a named
// button; the reason or stage it needs is asked for only once it is chosen.
const CHOICES: Record<string, Choice[]> = {
  active: [
    { action: "hold", label: "Put on hold", submit: "Confirm hold" },
    { action: "withdraw", label: "Candidate withdrew", submit: "Record withdrawal" },
    { action: "hire", label: "Mark as hired", submit: "Record hire" },
  ],
  on_hold: [
    { action: "resume", label: "Resume", submit: "Resume application" },
    { action: "withdraw", label: "Candidate withdrew", submit: "Record withdrawal" },
  ],
};
const REOPEN: Choice[] = [{ action: "reopen", label: "Reopen", submit: "Reopen application" }];

function LifecycleActions({ application, stages, candidateName, contact, onDone }: {
  application: ApplicationRow; stages: StageColumn[]; candidateName: string; contact?: Contact; onDone: () => Promise<void>;
}) {
  // Rejecting here can tell the candidate too, from the organization's rejection template.
  const organization = useOrganizationName();
  const [rejectionTemplate, setRejectionTemplate] = useState<{ name: string; subject: string; body_md: string } | null>(null);
  useEffect(() => {
    if (!contact?.email) return;
    let live = true;
    request<{ name: string; subject: string; body_md: string; kind?: string }[]>("/email-templates")
      .then((rows) => { if (live) setRejectionTemplate(rows.find((row) => row.kind === "rejection") ?? null); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [contact?.email]);
  const [reasons, setReasons] = useState<ReasonCode[]>([]);
  const [chosen, setChosen] = useState<Choice | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  useEffect(() => {
    let live = true;
    api.reasonCodes().then(rows => { if (live) setReasons(rows); }).catch(e => { if (live) setError(errorMessage(e, "Could not load reasons.")); });
    return () => { live = false; };
  }, []);
  const choices = CHOICES[application.status] ?? REOPEN;
  const needsReason = chosen && ["hold", "withdraw"].includes(chosen.action);
  const reasonOptions = reasons
    .filter(r => r.category === (chosen?.action === "withdraw" ? "withdrawal" : "hold"))
    .map(r => ({ value: r.id, label: r.label + (r.requires_note ? " (note required)" : "") }));
  const stageOptions = stages
    .filter(s => chosen?.action === "hire" ? s.is_terminal : !s.is_terminal)
    .map(s => ({ value: s.job_stage_id, label: s.stage_name }));
  // The two moves a reviewer makes most, here as on the board, so stepping
  // through profiles one by one never needs a detour to the pipeline.
  const at = stages.findIndex(s => s.stage_name === application.stage_name);
  const next = application.status === "active" && at >= 0 ? stages[at + 1] : undefined;
  const canReject = application.status === "active" || application.status === "on_hold";
  // At an offer stage the offer below records the hire when it is signed or
  // accepted, so a bare "Mark as hired" waits under More actions there.
  const lastStep = !!next?.is_terminal && application.stage_kind !== "offer";
  const leading = choices.filter(c => c.action === "resume" || c.action === "reopen" || (lastStep && c.action === "hire"));
  const others = choices.filter(c => !leading.includes(c));
  const rejectButton = <button type="button" className="danger-button" disabled={busy} onClick={() => setRejecting(true)}>Reject</button>;
  async function act(work: () => Promise<unknown>, failed: string) {
    setBusy(true); setError("");
    try { await work(); await onDone(); } catch (caught) { setError(errorMessage(caught, failed)); } finally { setBusy(false); }
  }
  // In an interview stage with nothing booked, booking it is the next step, not moving on.
  const toSchedule = application.status === "active" && application.can_manage
    && application.stage_kind === "interview" && !application.stage_interview_planned;
  return <div className="application-actions">
    {error && <p role="alert" className="error">{error}</p>}
    <div className="action-row" role="group" aria-label="Change this application">
      {toSchedule && <Link className="button" to={`?tab=interviews&schedule=${application.application_id}`}
        onClick={() => window.dispatchEvent(new CustomEvent(SCHEDULE_EVENT, { detail: application.application_id }))}>Schedule interview</Link>}
      {next && !next.is_terminal && <button type="button" disabled={busy} className={toSchedule ? "secondary" : undefined}
        onClick={() => void act(() => api.advance(application.application_id, next.job_stage_id), "Could not move them on.")}>
        Move to {next.stage_name}</button>}
      {/* One clear next step, then Reject; the rarer turns wait under More actions.
          At the last stage before Hired, recording the hire is the next step, so it leads. */}
      {leading.map(choice => {
        const open = chosen?.action === choice.action;
        return <button key={choice.action} type="button" className={open ? "secondary active" : undefined}
          aria-expanded={open} onClick={() => setChosen(open ? null : choice)}>{choice.label}</button>;
      })}
      {canReject && rejectButton}
      {others.length > 0 && <MoreMenu label="More actions">
        {others.map(choice => <button key={choice.action} type="button" data-closes-menu
          aria-expanded={chosen?.action === choice.action} onClick={() => setChosen(choice)}>{choice.label}</button>)}
      </MoreMenu>}
    </div>
    {chosen && <div className="action-form">
      <WorkflowForm key={chosen.action + application.status} submitLabel={chosen.submit} fields={[
        ...(needsReason
          ? [{ name: "reason_code_id", label: "Reason", required: true, options: reasonOptions }]
          : [{ name: "to_stage_id", label: chosen.action === "hire" ? "Hired into" : "Stage", required: true, options: stageOptions,
              value: stageOptions.length === 1 ? stageOptions[0]!.value : undefined }]),
        { name: "note", label: "Note", type: "textarea" },
      ]} onSubmit={async v => {
        await workflows.lifecycle(application.application_id, {
          action: chosen.action, reason_code_id: v.reason_code_id || null, to_stage_id: v.to_stage_id || null, note: v.note || null,
        });
        setChosen(null);
        await onDone();
      }} />
      <button type="button" className="link" onClick={() => setChosen(null)}>Cancel</button>
    </div>}
    {rejecting && <RejectDialog candidate={candidateName} onCancel={() => setRejecting(false)}
      tellLabel={contact?.email && rejectionTemplate
        ? `Email ${contact.firstName || "them"} that this application is not going further (“${rejectionTemplate.name}”)` : undefined}
      onConfirm={(reasonCodeId, note, tell) => {
        setRejecting(false);
        void act(async () => {
          await api.reject(application.application_id, reasonCodeId, note);
          if (tell && contact?.email && rejectionTemplate) {
            const facts = { candidate_first_name: contact.firstName || "there", candidate_name: candidateName,
              job_title: application.job_title, organization_name: organization };
            await api.sendMessage(contact.id, { to: [contact.email], subject: fillTemplate(rejectionTemplate.subject, facts),
              body_text: fillTemplate(rejectionTemplate.body_md, facts) });
          }
        }, "Could not record the rejection.");
      }} />}
  </div>;
}

type HistoryRow = {
  id: string; decision_type: string; occurred_at: string; note: string | null; is_automated: boolean;
  reason_label: string | null; from_stage: string | null; to_stage: string | null;
  actor_name: string | null; actor_kind: string;
};

/** One line a person would write for each entry in the decision log. */
export function describeDecision(row: Pick<HistoryRow, "decision_type" | "from_stage" | "to_stage">): string {
  const { from_stage: from, to_stage: to } = row;
  switch (row.decision_type) {
    case "apply": return "Applied";
    case "advance": return from && to ? `Moved from ${from} to ${to}` : to ? `Moved to ${to}` : "Moved on";
    case "reject": return from ? `Rejected at ${from}` : "Rejected";
    case "hold": return "Put on hold";
    case "resume": return to ? `Resumed in ${to}` : "Resumed";
    case "withdraw": return "Withdrew";
    case "offer_extend": return "Offer extended";
    case "offer_accept": return "Offer accepted";
    case "offer_decline": return "Offer declined";
    case "hire": return "Hired";
    case "reopen": return to ? `Reopened in ${to}` : "Reopened";
    default: return row.decision_type.replace(/_/g, " ");
  }
}

function DecisionHistory({ applicationId, version }: { applicationId: string; version: number }) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<HistoryRow[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let live = true;
    setError("");
    api.history(applicationId)
      .then(result => { if (live) setRows(result as HistoryRow[]); })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load the decision history.")); });
    return () => { live = false; };
  }, [applicationId, open, version]);
  return <div className="decision-history">
    <button type="button" className="link" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {open ? "Hide decision history" : "Show decision history"}
    </button>
    {open && error && <p role="alert" className="error">{error}</p>}
    {open && rows && <ol className="history-timeline">{rows.map(row => <li key={row.id}>
      <strong>{describeDecision(row)}</strong>
      <span className="muted">
        {moment(row.occurred_at)} · {row.actor_name ?? (row.actor_kind === "user" ? "A former member" : row.actor_kind.replace(/_/g, " "))}
        {row.is_automated ? " · automated" : ""}
      </span>
      {row.reason_label && <span>Reason: {row.reason_label}</span>}
      {row.note && <p>{row.note}</p>}
    </li>)}</ol>}
  </div>;
}

const OFFER_ACTION_LABELS: Record<string, string> = {
  submit: "Submit for approval", approve: "Approve", return_to_draft: "Return to draft", rescind: "Rescind",
  extend: "Extend to the candidate", accept: "Record acceptance", decline: "Record decline",
};

const PRIMARY_LABELS = { submit: "Submit for approval", approve: "Approve offer" } as const;
const PRIMARY_HINTS = {
  submit: "Approvers are told by email and see it on their Overview.",
  approve: "Once approved, the offer letter can go to the candidate.",
} as const;

function OfferPrimaryAction({ label, hint, onAct }: { label: string; hint: string; onAct: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return <div className="offer-primary-action">
    <button type="button" disabled={busy} onClick={async () => {
      setBusy(true); setError("");
      try { await onAct(); } catch (e) { setError(errorMessage(e, "Could not save.")); } finally { setBusy(false); }
    }}>{busy ? "Saving…" : label}</button>
    <span className="hint">{hint}</span>
    {error && <p role="alert" className="error">{error}</p>}
  </div>;
}

function OfferPanel({ application }: { application: ApplicationRow }) {
  const { identity } = useAuth();
  const [offers, setOffers] = useState<Offer[]>([]);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [reasons, setReasons] = useState<ReasonCode[]>([]);
  const [members, setMembers] = useState<Record<string, string>>({});
  useEffect(() => {
    // Only to name who approved an offer; the offers still show without it.
    let live = true;
    api.members()
      .then(rows => { if (live) setMembers(Object.fromEntries(rows.map(m => [m.user_id, m.full_name ?? m.email]))); })
      .catch(() => undefined);
    return () => { live = false; };
  }, []);
  useEffect(() => {
    let live = true;
    void Promise.all([workflows.offers(application.application_id), api.reasonCodes("offer_declined")]).then(([o, r]) => { if (live) { setOffers(o); setReasons(r); setError(""); } }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [application.application_id, version]);
  // An offer starts in the currency and period the job advertises, not a fixed one.
  // The draft form waits for that answer (or its failure) rather than changing
  // under someone already typing into it.
  const [jobPay, setJobPay] = useState<{ currency: string | null; interval: string | null } | undefined>(undefined);
  useEffect(() => {
    let live = true;
    api.job(application.job_id)
      .then(job => { if (live) setJobPay({ currency: job.salary_currency ?? null, interval: job.salary_interval ?? null }); })
      .catch(() => { if (live) setJobPay({ currency: null, interval: null }); });
    return () => { live = false; };
  }, [application.job_id]);
  const liveOffer = offers.find(o => !["declined", "rescinded"].includes(o.status));
  const canAct = application.can_manage;
  const canDraft = canAct && !liveOffer && application.status === "active";
  // Nothing to show and nothing to do: say nothing, rather than an empty heading.
  if (!offers.length && !canDraft && !error) return null;
  const termsFields = [
    { name: "base_salary", label: "Base pay", type: "number", required: true, min: "0" },
    { name: "currency", label: "Currency (three letters)", required: true, value: jobPay?.currency ?? "GBP" },
    { name: "pay_interval", label: "Pay interval", required: true, value: jobPay?.interval ?? "year", options: ["hour", "day", "week", "month", "year"].map(value => ({ value, label: `Per ${value}` })) },
    { name: "bonus", label: "Bonus", type: "number", min: "0" },
    { name: "equity", label: "Equity" }, { name: "start_date", label: "Start date", type: "date" },
    { name: "expires_at", label: "Expires at (local time)", type: "datetime-local" },
  ];
  const terms = (v: Record<string, string>): OfferTerms => ({ base_salary: v.base_salary ?? "", currency: (v.currency ?? "").toUpperCase(), pay_interval: v.pay_interval as OfferTerms["pay_interval"], bonus: v.bonus || null, equity: v.equity || null, start_date: v.start_date || null, expires_at: v.expires_at ? new Date(v.expires_at).toISOString() : null });
  return <div className="offer-panel"><h4>Offers</h4>{error && <p role="alert" className="error">{error}</p>}
    {canDraft && jobPay && <details className={application.stage_kind === "offer" && !offers.length ? "draft-offer leads" : "draft-offer"}><summary>Draft an offer</summary>
      <WorkflowForm fields={termsFields} submitLabel="Create draft" onSubmit={async v => { await workflows.createOffer(application.application_id, terms(v)); setVersion(n => n + 1); }} /></details>}
    {offers.map(offer => {
      // An offer in an approval chain is approved step by step, under Approvals, not here.
      const chained = (offer.approval_steps ?? []).some(step => step.status === "pending");
      const actions: OfferAction["action"][] = !canAct ? [] : offer.status === "draft" ? ["submit", "rescind"] : offer.status === "pending_approval" ? ["return_to_draft", "rescind", ...(!chained && ["owner", "admin"].includes(identity?.role ?? "") && offer.created_by !== identity?.user_id ? ["approve" as const] : [])] : offer.status === "approved" ? ["extend", "return_to_draft", "rescind"] : offer.status === "extended" ? ["accept", "decline", "return_to_draft", "rescind"] : [];
      // Submitting a draft, or approving one's turn, is what nearly everyone came to do.
      const primary = actions.find((action): action is "submit" | "approve" => action === "submit" || action === "approve");
      const others = actions.filter(action => action !== primary);
      return <article className="workflow-details offer-card" key={offer.id}>
        <header className="offer-card-head">
          <strong>{offer.currency} {Number(offer.base_salary).toLocaleString(localeFor(offer.currency))} per {offer.pay_interval}</strong>
          <StatusBadge value={offer.status} />
        </header>
        {offer.start_date && <p>Start date: {day(offer.start_date)}</p>}{offer.equity && <p>Equity: {offer.equity}</p>}
        <OfferTimeline offer={offer} approver={offer.approved_by ? members[offer.approved_by] ?? "a former member" : null} />
        {offer.status === "pending_approval" && chained && <p className="hint">Approved in turn by each step below; whoever's turn it is can decide here or on their Overview.</p>}
        {offer.status === "pending_approval" && !chained && !actions.includes("approve") && <p className="hint">
          Waiting for an owner or administrator, other than whoever drafted it, to approve it. It is on their Overview.</p>}
        <ApprovalSteps steps={offer.approval_steps ?? []} />
        {/* The approver whose turn it is reads the terms here, so they decide here too. */}
        {offer.status === "pending_approval" && (offer.approval_steps ?? []).some(step => step.current && step.approver_id === identity?.user_id) &&
          <StepDecision offerId={offer.id} onDecided={() => setVersion(n => n + 1)} />}
        {canAct && offer.status === "draft" && <details><summary>Edit draft terms</summary><WorkflowForm key={offer.created_at + version} fields={[...termsFields.map(f => ({ ...f, value: f.name === "expires_at" ? "" : String(offer[f.name as keyof Offer] ?? f.value ?? "") })),
          { name: "reason", label: "Why the terms are changing (kept in the offer's history)", type: "textarea" }]} submitLabel="Save terms" onSubmit={async v => { await request(`/applications/${application.application_id}/offers/${offer.id}`, { method: "PUT", body: JSON.stringify({ ...terms(v), reason: v.reason || null }) }); setVersion(n => n + 1); }} /></details>}
        {canAct && ["pending_approval", "approved", "extended"].includes(offer.status) && <details className="candidate-ask-details"><summary>The candidate came back</summary>
          <CandidateAskForm applicationId={application.application_id} offer={offer} onRecorded={() => setVersion(n => n + 1)} /></details>}
        {offer.status === "accepted" && <StarterSummary applicationId={application.application_id} />}
        <details className="offer-history-details"><summary>History</summary>
          <OfferHistory applicationId={application.application_id} offerId={offer.id} version={version} /></details>
        {/* The step that moves the offer on is a button of its own; the rest wait under "Other offer actions". */}
        {primary && <OfferPrimaryAction label={PRIMARY_LABELS[primary]} hint={PRIMARY_HINTS[primary]}
          onAct={async () => { await workflows.offerAction(application.application_id, offer.id, { action: primary, expected_status: offer.status, reason_code_id: null, note: null }); setVersion(n => n + 1); }} />}
        {!!others.length && <details className="offer-more-actions"><summary>Other offer actions</summary><WorkflowForm fields={[
          { name: "action", label: "Offer action", required: true, options: others.map(value => ({ value, label: OFFER_ACTION_LABELS[value] ?? value.replace(/_/g, " ") })) },
          { name: "reason", label: "Why they declined", required: true, options: reasons.map(r => ({ value: r.id, label: r.label })),
            showWhen: values => values.action === "decline" },
          { name: "note", label: "Note", type: "textarea" },
        ]} submitLabel="Record offer action" onSubmit={async v => { await workflows.offerAction(application.application_id, offer.id, { action: v.action as OfferAction["action"], expected_status: offer.status, reason_code_id: v.reason || null, note: v.note || null }); setVersion(n => n + 1); }} /></details>}
        <OfferLetterPanel applicationId={application.application_id} offer={offer} canAct={canAct} onChanged={() => setVersion(n => n + 1)} />
        <p className="muted">Sending a letter extends the offer. The candidate's signature accepts it and records the hire. Record an outcome here only when the candidate answered another way.</p>
      </article>;
    })}
  </div>;
}

/**
 * Creating a requisition, in three short steps, or in one from a job template
 * (migration 0092), which brings the rest of the set-up with it.
 */

import { roleWord } from "../roles";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Icon, PageHeading } from "../components/ui";
import { ApiError, api, errorMessage, type JobOptions, type OrgMember } from "../api/client";
import { jobTemplatesApi, type TemplateSummary } from "../api/jobs";
import { arrange, indent } from "../departments";
import { templateSetUp } from "./JobTemplates";
import { payDraft, payFields, payProblem, type PayDraft } from "../pay";
import { employmentLabel } from "../jobFacts";
import { FormattedTextEditor } from "../components/FormattedTextEditor";
import { LocationsFields, PayRangeFields, locationFields, locationProblem, type LocationDraft } from "../components/JobFields";

const NEW_JOB_STEPS = ["Basics", "Description", "Pay and location"];

/**
 * The department select's value when a name is being typed instead of chosen.
 *
 * Not an identifier, and could not be one: the department does not exist yet.
 * It is created with the job, in the same transaction, so abandoning this form
 * leaves no half-made reference data behind.
 */
const NEW_DEPARTMENT = "new";

export function NewJob() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [options, setOptions] = useState<JobOptions | null>(null);
  // Starting from a job template: chosen here, or arriving from Job templates.
  const [templates, setTemplates] = useState<TemplateSummary[]>([]);
  const [jobTemplate, setJobTemplate] = useState(params.get("template") ?? "");
  const [startFrom, setStartFrom] = useState<"blank" | "template">(params.get("template") ? "template" : "blank");
  const [fillBy, setFillBy] = useState("");
  const [reference, setReference] = useState("");
  const [title, setTitle] = useState("");
  const [employmentType, setEmploymentType] = useState("full_time");
  const [openings, setOpenings] = useState(1);
  const [remote, setRemote] = useState(false);
  const [confidential, setConfidential] = useState(false);
  const [department, setDepartment] = useState("");
  const [departmentName, setDepartmentName] = useState("");
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [hiringManager, setHiringManager] = useState("");
  const [description, setDescription] = useState("");
  const [requirements, setRequirements] = useState("");
  const [template, setTemplate] = useState("");
  const [pay, setPay] = useState<PayDraft>(payDraft());
  const [places, setPlaces] = useState<LocationDraft[]>([{ city: "", region: "", country_code: "" }]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Three short steps rather than one long form. Every field stays mounted, so
  // going back never loses anything typed.
  const [step, setStep] = useState(0);

  useEffect(() => {
    api.jobOptions().then((loaded) => {
      setOptions(loaded);
      // Open filled in, never over anything already typed.
      if (loaded.suggested_reference) setReference((typed) => typed || loaded.suggested_reference!);
      if (loaded.default_currency) setPay((typed) => typed.currency ? typed : { ...typed, currency: loaded.default_currency! });
    }).catch(() => setOptions(null));
    api.members().then(setMembers).catch(() => setMembers([]));
    jobTemplatesApi.list().then((rows) => {
      setTemplates(rows);
      const chosen = rows.find((row) => row.id === params.get("template"));
      if (chosen) setTitle((typed) => typed || chosen.title);
      // A template since deleted, or none at all: the ordinary form.
      else setStartFrom("blank");
    }).catch(() => { setTemplates([]); setStartFrom("blank"); });
    // Read once, on arrival.
  }, []);
  const chosenTemplate = templates.find((row) => row.id === jobTemplate) ?? null;

  async function startFromTemplate(event: FormEvent) {
    event.preventDefault();
    if (!chosenTemplate || !reference.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await jobTemplatesApi.startJob(chosenTemplate.id, {
        reference: reference.trim(),
        title: title.trim() || null,
        target_filled_by: fillBy || null,
      });
      // The set-up came with it; the details tab is where to check it before opening.
      navigate(`/jobs/${created.job_id}/settings`);
    } catch (caught) {
      setError(errorMessage(caught, "Could not create it."));
    } finally {
      setBusy(false);
    }
  }

  const problem = payProblem(pay) ?? locationProblem(places);
  // Choosing "+ Add a department" and leaving the name empty is not a job
  // filed under nothing by accident: it is an unfinished sentence.
  const namingDepartment = department === NEW_DEPARTMENT;
  const basicsDone = !!reference.trim() && !!title.trim()
    && (!namingDepartment || !!departmentName.trim());
  const last = NEW_JOB_STEPS.length - 1;

  async function submit(event: FormEvent) {
    event.preventDefault();
    // Enter in an earlier step moves on rather than creating a half-filled job.
    if (step < last) { if (basicsDone) setStep(step + 1); return; }
    if (problem) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createJob({
        reference: reference.trim(),
        title: title.trim(),
        employment_type: employmentType,
        openings,
        is_remote: remote,
        is_confidential: confidential,
        department_id: namingDepartment ? null : department || null,
        department_name: namingDepartment ? departmentName.trim() : null,
        pipeline_template_id: template || null,
        description_md: description || null,
        requirements_md: requirements || null,
        ...payFields(pay),
        locations: locationFields(places, remote),
        target_filled_by: fillBy || null,
        hiring_manager_id: hiringManager || null,
      });
      navigate(`/jobs/${created.job_id}`);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not create it.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="jobs narrow">
      <Link className="back-link" to="/jobs"><Icon name="back" size={16}/>All jobs</Link><PageHeading title="Create a job" description="Start with the essentials. You can publish when you’re ready."/>
      {templates.length > 0 && (
        <nav className="segmented start-from" aria-label="Start from">
          <button type="button" aria-pressed={startFrom === "blank"} className={startFrom === "blank" ? "active" : ""}
            onClick={() => setStartFrom("blank")}>A blank job</button>
          <button type="button" aria-pressed={startFrom === "template"} className={startFrom === "template" ? "active" : ""}
            onClick={() => setStartFrom("template")}>From a template <span className="seg-count">{templates.length}</span></button>
        </nav>
      )}
      {startFrom === "template" ? (
        <form className="apply form-card" onSubmit={startFromTemplate} aria-label="Create a job from a template">
          <label htmlFor="job-template">Template</label>
          <select id="job-template" required value={jobTemplate} onChange={(event) => {
            setJobTemplate(event.target.value);
            const next = templates.find((row) => row.id === event.target.value);
            if (next) setTitle(next.title);
          }}>
            <option value="">Choose a template</option>
            {templates.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
          {chosenTemplate && <p className="hint">
            {chosenTemplate.summary ? `${chosenTemplate.summary}. ` : ""}{templateSetUp(chosenTemplate)}, with its scorecards,
            interview kits, places and careers site wording.
          </p>}
          <div className="pair">
            <div>
              <label htmlFor="template-ref">Reference</label>
              <input id="template-ref" required placeholder="ENG-001" value={reference} onChange={(event) => setReference(event.target.value)} />
            </div>
            <div>
              <label htmlFor="template-fill-by">Fill by (optional)</label>
              <input id="template-fill-by" type="date" value={fillBy} onChange={(event) => setFillBy(event.target.value)} />
            </div>
          </div>
          <label htmlFor="template-job-title">Title</label>
          <input id="template-job-title" required value={title} onChange={(event) => setTitle(event.target.value)} />
          <p className="hint">It starts as a draft, published nowhere, and goes through approval like any other job. <Link to="/jobs/templates">Manage templates</Link></p>
          {error && <p className="error">{error}</p>}
          <div className="step-actions">
            <button type="submit" disabled={busy || !chosenTemplate || !reference.trim() || !title.trim()}>
              {busy ? "Creating…" : "Create draft job"}
            </button>
          </div>
        </form>
      ) : <>
      <ol className="steps" aria-label="Steps">
        {NEW_JOB_STEPS.map((label, index) => (
          <li key={label} className={index === step ? "current" : index < step ? "done" : ""}>
            <button type="button" aria-current={index === step ? "step" : undefined} disabled={index > 0 && !basicsDone}
              onClick={() => setStep(index)}>
              <span className="step-number">{index < step ? <Icon name="check" size={16}/> : index + 1}</span>{label}
            </button>
          </li>
        ))}
      </ol>

      <form className="apply form-card" onSubmit={submit} aria-label="Create a job">
        <div className="form-step" hidden={step !== 0}>
        <div className="pair">
          <div>
            <label htmlFor="ref">Reference</label>
            <input
              id="ref"
              required
              placeholder="ENG-001"
              value={reference}
              onChange={(event) => setReference(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="openings">Openings</label>
            <input
              id="openings"
              type="number"
              min={1}
              value={openings}
              onChange={(event) => setOpenings(Number(event.target.value) || 1)}
            />
          </div>
        </div>

        <label htmlFor="title">Title</label>
        <input
          id="title"
          required
          autoFocus
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />

        <label htmlFor="fill-by">Fill by (optional)</label>
        <input id="fill-by" type="date" value={fillBy} onChange={(event) => setFillBy(event.target.value)} />
        <p className="hint">The jobs list warns a week before this date, and once it has passed with openings still to fill.</p>

        <div className="pair">
          <div>
            <label htmlFor="type">Employment type</label>
            <select
              id="type"
              value={employmentType}
              onChange={(event) => setEmploymentType(event.target.value)}
            >
              {(options?.employment_types ?? ["full_time"]).map((value) => (
                <option key={value} value={value}>
                  {employmentLabel(value)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="dept">Department</label>
            <select
              id="dept"
              value={department}
              onChange={(event) => setDepartment(event.target.value)}
            >
              <option value="">Not set</option>
              {/* In tree order and indented: a department can sit inside
                  another, and two called the same thing under different
                  parents are otherwise indistinguishable here. */}
              {arrange((options?.departments ?? []).map((row) => ({
                id: String(row.id), name: String(row.name),
                parent_id: row.parent_id ? String(row.parent_id) : null,
              }))).map(({ entry, depth }) => (
                <option key={entry.id} value={entry.id}>
                  {indent(depth)}{entry.name}
                </option>
              ))}
              {/* The list a workspace starts with (migration 0147) covers most
                  organizations and no list covers all of them. Sending someone
                  to Settings mid-requisition is how a job ends up under
                  nothing, so the name can be given here and is created with
                  the job. */}
              <option value={NEW_DEPARTMENT}>+ Add a department…</option>
            </select>
            {department === NEW_DEPARTMENT && (
              <div className="field-addition">
                <label htmlFor="dept-name">New department name</label>
                <input
                  id="dept-name"
                  value={departmentName}
                  maxLength={200}
                  autoFocus
                  placeholder="Clinical"
                  onChange={(event) => setDepartmentName(event.target.value)}
                />
                <p className="hint">
                  Added to this workspace when the job is created. A department
                  of this name already here is used instead of a second one.
                </p>
              </div>
            )}
          </div>
        </div>

        {members.length > 0 && (
          <>
            <label htmlFor="hiring-manager">Hiring manager (optional)</label>
            <select id="hiring-manager" value={hiringManager} onChange={(event) => setHiringManager(event.target.value)}>
              <option value="">Not set</option>
              {managerChoices(members).map((member) => (
                <option key={member.user_id} value={member.user_id}>
                  {member.full_name ?? member.email} ({roleWord(member.role)})
                </option>
              ))}
            </select>
            <p className="hint">They join the hiring team, see every applicant, and approve offers wherever an approval chain asks for the hiring manager.</p>
          </>
        )}

        {(options?.pipeline_templates.length ?? 0) > 1 && (
          <>
            <label htmlFor="template">Hiring pipeline</label>
            <select id="template" value={template} onChange={(event) => setTemplate(event.target.value)}>
              <option value="">Organization default</option>
              {options!.pipeline_templates.map((row) => (
                <option key={String(row.id)} value={String(row.id)}>
                  {String(row.name)}{row.is_default ? " (default)" : ""}
                </option>
              ))}
            </select>
          </>
        )}
        </div>

        <div className="form-step" hidden={step !== 1}>
        <label htmlFor="description">Description</label>
        <FormattedTextEditor id="description" label="Description" rows={6} value={description} onChange={setDescription} />

        <label htmlFor="requirements">Requirements</label>
        <FormattedTextEditor id="requirements" label="Requirements" rows={5} value={requirements} onChange={setRequirements} />
        <p className="hint">Both are optional now, and you can edit them later.</p>
        </div>

        <div className="form-step" hidden={step !== 2}>
        <PayRangeFields idPrefix="salary" value={pay} onChange={setPay} />

        <label className="check">
          <input
            type="checkbox"
            checked={remote}
            onChange={(event) => setRemote(event.target.checked)}
          />
          <span>Remote</span>
        </label>

        <LocationsFields idPrefix="location" remote={remote} value={places} onChange={setPlaces} />

        <label className="check">
          <input
            type="checkbox"
            checked={confidential}
            onChange={(event) => setConfidential(event.target.checked)}
          />
          <span>
            Confidential. It will not appear on the careers site and cannot be
            published while this is set.
          </span>
        </label>
        <p className="hint">It starts as a draft. Open it when you are ready to work it, and publish it separately when it should appear on the careers site.</p>
        </div>

        {error && <p className="error">{error}</p>}

        <div className="step-actions">
          {step > 0 && <button type="button" className="secondary" onClick={() => setStep(step - 1)}>Back</button>}
          {step < last
            // Separate keys make these two different elements. Reusing one would turn the
            // clicked "Next" into a submit button mid-click and create the job a step early.
            ? <button key="next" type="button" disabled={!basicsDone} onClick={() => setStep(step + 1)}>Next: {NEW_JOB_STEPS[step + 1]}</button>
            : <button key="create" type="submit" disabled={busy || !basicsDone || !!problem}>{busy ? "Creating…" : "Create draft job"}</button>}
          {/* A greyed-out button says nothing on its own. */}
          {!basicsDone && <p className="hint" id="new-job-missing">
            {!reference.trim() && !title.trim() ? "Add a reference and a title to go on."
              : !reference.trim() ? "Add a reference to go on: any short code your team will recognize, such as JOB-001."
              : "Add a title to go on."}</p>}
        </div>
      </form>
      </>}
    </div>
  );
}

/** Hiring managers first, then everyone else who could be one, by name. */
function managerChoices(members: OrgMember[]): OrgMember[] {
  const name = (member: OrgMember) => member.full_name ?? member.email;
  return members
    .filter((member) => member.role !== "interviewer")
    .sort((a, b) => Number(b.role === "hiring_manager") - Number(a.role === "hiring_manager") || name(a).localeCompare(name(b)));
}

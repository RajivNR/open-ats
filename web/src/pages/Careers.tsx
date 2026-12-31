import { Icon } from "../components/ui";
/**
 * The public careers site.
 *
 * No session, no navigation chrome from the recruiter application. This is what
 * a candidate sees, and the two things it does differently from an incumbent
 * careers page are the whole point:
 *
 * 1. The form fills itself in from the CV. Nobody retypes a document they just
 *    uploaded, and they are told plainly that a machine read it and that
 *    correcting it here is what fixes it.
 * 2. Consent is asked for, unticked, and split. Agreeing to be considered for
 *    this role is not the same as agreeing to be kept on file, so they are two
 *    boxes rather than one.
 */

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import {
  api,
  errorMessage,
  type CareersJob,
  type CareersJobDetail,
  type CareersJobList,
  type Draft,
  type ParsedEducation,
  type ParsedWorkExperience,
} from "../api/client";
import { FormattedText } from "../formatting";
import { formatPlace } from "../places";
import { QuestionFields, unansweredRequired, type AnswerValue } from "../components/ApplicationQuestions";
import { CareersContent, CareersHero, CareersPage } from "../components/CareersSite";
import { arrivalFor, countStep, noteArrival } from "../careersArrival";
import { JobAlertSignUp } from "../components/JobAlerts";
import { jobFacts } from "../jobFacts";
import { arrange, indent } from "../departments";
import { EqualOpportunitySurvey } from "../components/Diversity";

// Kept here for the pages and tests that have always imported them from here.
export { brandStyle, CareersHeader } from "../components/CareersSite";

export { employmentLabel, jobFacts } from "../jobFacts";


/**
 * The departments a job sits under, outermost first, ending with its own.
 *
 * Falls back to the job's own department when the path is missing, which is
 * what a posting cached before the path existed looks like: one name is a
 * worse filter than a tree, but it is the filter this page has always had.
 */
function departmentPath(job: Pick<CareersJob, "department" | "department_path">): string[] {
  if (job.department_path?.length) return job.department_path;
  return job.department ? [job.department] : [];
}

/** "today", "3 days ago", "5 weeks ago": how fresh a role is matters more than
 * its date, and one way of saying it reads evenly down a list. */
export function postedAgo(iso: string): string {
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 63) return `${Math.floor(days / 7)} weeks ago`;
  const months = Math.floor(days / 30);
  return months < 12 ? `${months} months ago` : "over a year ago";
}

/** A posting's text with its formatting: see formatting.tsx for what is supported. */
export function JobBody({ text }: { text: string }) {
  return <FormattedText text={text} />;
}

/**
 * Google for Jobs reads a JobPosting from JSON-LD in the page. The server sends
 * it in the HTML when a job page is loaded directly (src/ats/api/site.py); this
 * keeps it right when the candidate arrives from the list instead, and takes it
 * away when they leave the role so it never describes a different page.
 */
function useJobPostingMarkup(markup: CareersJobDetail["structured_data"] | undefined) {
  useEffect(() => {
    // Take over the server's element rather than add a second posting.
    const existing = document.getElementById("job-posting");
    if (!markup) {
      existing?.remove();
      return;
    }
    const script = existing ?? document.createElement("script");
    script.id = "job-posting";
    script.setAttribute("type", "application/ld+json");
    // Set as text, never parsed as HTML, so a description cannot close the tag.
    script.textContent = JSON.stringify(markup);
    document.head.appendChild(script);
    return () => script.remove();
  }, [markup]);
}

/** The browser tab says where the candidate is, as they move between pages. */
function useTitle(title: string | null) {
  useEffect(() => {
    if (title) document.title = title;
  }, [title]);
}

/** The open roles, as the administrator chose to list them. */
export function JobList({ slug, jobs, layout }: { slug: string | undefined; jobs: CareersJob[]; layout?: string }) {
  return (
    <ul className={`job-list layout-${layout ?? "cards"}`} aria-label="Open roles">
      {jobs.map((job) => (
        <li key={job.job_id}>
          <div className="job-list-text">
            <Link to={`/careers/${slug}/jobs/${job.job_id}`}>{job.title}</Link>
            <span className="muted">
              {jobFacts(job).join(" · ") || " "}
            </span>
            {job.published_at && <span className="muted job-posted">Posted {postedAgo(job.published_at)}</span>}
          </div>
          {/* The title is the link; this only says so, so it is hidden from
              assistive technology rather than announced as a second link. */}
          <span className="job-list-cue" aria-hidden="true">View role <Icon name="arrow" size={16}/></span>
        </li>
      ))}
    </ul>
  );
}

export function CareersList() {
  const { slug } = useParams();
  const [jobs, setJobs] = useState<CareersJob[]>([]);
  const [org, setOrg] = useState<CareersJobList["organization"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [attempt, setAttempt] = useState(0);
  // Filters live in the address, so a candidate can share "remote engineering roles".
  const [params, setParams] = useSearchParams();
  const text = params.get("q") ?? "";
  const department = params.get("department") ?? "";
  const place = params.get("location") ?? "";
  const remoteOnly = params.get("remote") === "true";

  useEffect(() => {
    if (slug) noteArrival(slug);
  }, [slug]);

  useEffect(() => {
    if (!slug) return;
    let live = true;
    setError(null);
    setLoaded(false);
    api
      .careersJobs(slug)
      .then((data) => {
        if (!live) return;
        setJobs(data.jobs);
        setOrg(data.organization);
        setLoaded(true);
        countStep(slug, "list_view");
      })
      .catch(() => { if (live) setError("There is no careers site at this address."); });
    return () => { live = false; };
  }, [slug, attempt]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next, { replace: true });
  }

  // The departments offered as the tree they are, built from the names each job
  // sits under. Choosing "Engineering" then finds the Platform roles as well,
  // because Platform's jobs carry both names: someone who asks about
  // Engineering means the whole of it, not the roles filed at its top level.
  const departments = useMemo(() => {
    const parents = new Map<string, string | null>();
    for (const job of jobs) {
      const path = departmentPath(job);
      path.forEach((name, index) => {
        // A department sits in one place, so the first path to mention it
        // settles where it is drawn.
        if (!parents.has(name)) parents.set(name, index === 0 ? null : path[index - 1]!);
      });
    }
    return arrange([...parents].map(([name, parent]) => ({ id: name, name, parent_id: parent })));
  }, [jobs]);
  const places = [...new Set(jobs.flatMap((job) => job.locations.map(formatPlace)))].sort();
  const words = text.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const shown = jobs.filter((job) =>
    (!department || departmentPath(job).includes(department)) &&
    (!place || job.locations.some((row) => formatPlace(row) === place)) &&
    (!remoteOnly || job.is_remote) &&
    // Searching matches the names above a job's department too, so typing
    // "engineering" finds what the Engineering filter would.
    words.every((word) => [job.title, ...departmentPath(job), ...jobFacts(job)].join(" ").toLocaleLowerCase().includes(word)));
  const filtered = !!(text || department || place || remoteOnly);
  useTitle(org ? org.site?.meta_title || `Jobs at ${org.name}` : null);

  if (error) return <CareersPage org={null}><div className="careers-empty" role="alert"><h1>Careers site unavailable</h1><p>{error}</p><button type="button" className="secondary" onClick={() => setAttempt(value => value + 1)}>Try again</button></div></CareersPage>;

  const roles = (
    <>
      {jobs.length > 0 && (
        <div className="careers-filters" role="search">
          <label className="careers-search-label">
            <span>Search roles</span>
            <span className="search-field"><Icon name="search" size={20}/>
            <input type="search" placeholder="Search roles" value={text} onChange={(event) => setFilter("q", event.target.value)} />
            </span>
          </label>
          {departments.length > 1 && (
            <label><span>Department</span><select aria-label="Department" value={department} onChange={(event) => setFilter("department", event.target.value)}>
              <option value="">All departments</option>
              {departments.map(({ entry, depth }) => (
                <option key={entry.id} value={entry.name}>{indent(depth)}{entry.name}</option>
              ))}
            </select></label>
          )}
          {places.length > 1 && (
            <label><span>Location</span><select aria-label="Location" value={place} onChange={(event) => setFilter("location", event.target.value)}>
              <option value="">All locations</option>
              {places.map((name) => <option key={name}>{name}</option>)}
            </select></label>
          )}
          {jobs.some((job) => job.is_remote) && (
            <label className="check inline">
              <input type="checkbox" checked={remoteOnly} onChange={(event) => setFilter("remote", event.target.checked ? "true" : "")} />
              <span>Remote only</span>
            </label>
          )}
        </div>
      )}

      {loaded && jobs.length === 0 && <p className="muted">Nothing open just now. Check back for new roles.</p>}
      {jobs.length > 0 && (
        <p className="muted careers-count" aria-live="polite">
          {shown.length} {shown.length === 1 ? "role" : "roles"}{filtered ? ` of ${jobs.length}` : ""}
          {filtered && <> · <button type="button" className="link" onClick={() => setParams({}, { replace: true })}>Clear filters</button></>}
        </p>
      )}
      <JobList slug={slug} jobs={shown} layout={org?.site?.job_layout} />
      {loaded && jobs.length > 0 && shown.length === 0 && <div className="careers-empty"><h3>No matching roles</h3><p className="muted">Try a different title or location, or clear the filters to see all open roles.</p><button type="button" className="secondary" onClick={() => setParams({}, { replace: true })}>Show all roles</button></div>}
      {loaded && slug && <JobAlertSignUp slug={slug} open={jobs.length === 0} />}
    </>
  );

  return (
    <CareersPage org={org} navigation={org && <nav className="careers-navigation" aria-label="Careers navigation"><a href="#roles">Open roles</a><Link className="button secondary" to={`/careers/${slug}/portal`}>My applications</Link></nav>}>
      {org ? <CareersHero org={org}><p className="muted careers-returning">Already applied? <Link to={`/careers/${slug}/portal`}>See your applications</Link></p></CareersHero> : <h1>Open roles</h1>}
      {!loaded && <div className="careers-loading" role="status"><span className="sr-only">Loading open roles…</span><span aria-hidden="true"/><span aria-hidden="true"/><span aria-hidden="true"/></div>}
      {loaded && <CareersContent site={org?.site} roles={roles} />}
    </CareersPage>
  );
}

export function CareersJobPage() {
  const { slug, jobId } = useParams();
  const [job, setJob] = useState<CareersJobDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [draft, setDraft] = useState<Draft | null>(null);
  const [reading, setReading] = useState(false);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [consent, setConsent] = useState(false);
  const [pool, setPool] = useState(false);
  // Separate and unticked: may the team text or WhatsApp this number (0121).
  const [textOk, setTextOk] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [answers, setAnswers] = useState<Record<string, AnswerValue>>({});
  const [done, setDone] = useState<string | null>(null);
  const [surveyToken, setSurveyToken] = useState<string | null>(null);
  // The form in short steps: details (with the CV), the team's questions if
  // there are any, then consent. Every field stays mounted, so nothing typed
  // is lost going back.
  const [step, setStep] = useState(0);
  // The phone-only "Apply" bar gets out of the way once the form is on screen.
  const [formInView, setFormInView] = useState(false);
  const formLoaded = !!job;
  useEffect(() => {
    const form = document.getElementById("apply");
    if (!form || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setFormInView(!!entry?.isIntersecting));
    observer.observe(form);
    return () => observer.disconnect();
  }, [formLoaded, done]);

  // What the applicant is asked to check before it is saved to their profile.
  // Seeded from the parse, then theirs to edit or remove entirely -- nothing
  // here reaches the database unless they submit it.
  const [workExperience, setWorkExperience] = useState<ParsedWorkExperience[]>([]);
  const [education, setEducation] = useState<ParsedEducation[]>([]);
  const [skills, setSkills] = useState<string[]>([]);
  const [newSkill, setNewSkill] = useState("");

  useEffect(() => {
    if (slug) noteArrival(slug);
  }, [slug]);

  useEffect(() => {
    if (!slug || !jobId) return;
    api
      .careersJob(slug, jobId)
      .then((found) => {
        setJob(found);
        countStep(slug, "job_view", jobId);
      })
      .catch(() => setError("That role is no longer open."));
  }, [slug, jobId]);

  // How far people get through the form, counted once a visit (0096).
  const stepName = (job ? ["Your details", ...(job.questions?.length ? ["Questions"] : []), "Send"] : [])[step];
  useEffect(() => {
    if (!slug || !jobId) return;
    if (stepName === "Questions") countStep(slug, "step_questions", jobId);
    if (stepName === "Send") countStep(slug, "step_send", jobId);
  }, [slug, jobId, stepName]);

  useJobPostingMarkup(job?.structured_data);
  useTitle(job ? `${job.title} at ${job.organization.name}` : null);

  const onFile = useCallback(
    async (file: File) => {
      if (!slug) return;
      setReading(true);
      setError(null);
      try {
        const result = await api.careersDraft(slug, file);
        setDraft(result);
        // Pre-fill, but only where the candidate has not already typed. Their
        // own input always wins over the machine's reading.
        const parsed = result.parsed;
        if (parsed) {
          setFirstName((v) => v || parsed.first_name || "");
          setLastName((v) => v || parsed.last_name || "");
          setEmail((v) => v || parsed.emails?.[0] || "");
          setPhone((v) => v || parsed.phones?.[0] || "");
          setWorkExperience(parsed.work_experience ?? []);
          setEducation(parsed.education ?? []);
          setSkills(parsed.skills ?? []);
        }
      } catch (caught) {
        setError(errorMessage(caught, "We could not read that file."));
      } finally {
        setReading(false);
      }
    },
    [slug],
  );

  const steps = ["Your details", ...(job?.questions?.length ? ["Questions"] : []), "Send"];
  const lastStep = steps.length - 1;

  function stepProblem(index: number): string | null {
    if (steps[index] === "Your details") {
      if (reading) return "Wait a moment while we read your CV.";
      if (!firstName.trim() || !lastName.trim()) return "Add your first and last name.";
      if (!/^\S+@\S+\.\S+$/.test(email.trim())) return "Add an email address we can reach you at.";
    }
    if (steps[index] === "Questions") {
      const missing = unansweredRequired(job?.questions ?? [], answers);
      if (missing) return `Answer the question "${missing.prompt}".`;
    }
    return null;
  }

  function goToStep(index: number) {
    for (let earlier = 0; earlier < index; earlier++) {
      const problem = stepProblem(earlier);
      if (problem) { setStep(earlier); setError(problem); return; }
    }
    setError(null);
    setStep(index);
    document.getElementById("apply")?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!slug || !jobId) return;
    // Enter in an earlier step moves on rather than sending half an application.
    if (step < lastStep) { goToStep(step + 1); return; }
    const missing = unansweredRequired(job?.questions ?? [], answers);
    if (missing) {
      setError(`Answer the question "${missing.prompt}".`);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await api.careersApply(slug, jobId, {
        draft_token: draft?.draft_token ?? null,
        first_name: firstName,
        last_name: lastName,
        email,
        phone: phone || null,
        consent_to_processing: consent,
        join_talent_pool: pool,
        text_consent: textOk && !!phone.trim(),
        answers: (job?.questions ?? []).map((question) => ({
          question_id: question.id,
          value: answers[question.id] ?? null,
        })),
        // Only present once there is something to have reviewed: their
        // absence tells the server no review step ran, so it keeps storing
        // the raw parse rather than marking it candidate-confirmed.
        ...(draft ? { work_experience: workExperience, education, skills } : {}),
        // How they reached the site: a tracking link, campaign tags, a board.
        arrival: arrivalFor(slug),
      });
      setSurveyToken(result.survey_token ?? null);
      setDone(result.message);
    } catch (caught) {
      setError(errorMessage(caught, "That did not go through."));
    } finally {
      setSubmitting(false);
    }
  }

  function updateWork(index: number, patch: Partial<ParsedWorkExperience>) {
    setWorkExperience((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }
  function removeWork(index: number) {
    setWorkExperience((rows) => rows.filter((_, i) => i !== index));
  }
  function updateEducation(index: number, patch: Partial<ParsedEducation>) {
    setEducation((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }
  function removeEducation(index: number) {
    setEducation((rows) => rows.filter((_, i) => i !== index));
  }
  function removeSkill(index: number) {
    setSkills((rows) => rows.filter((_, i) => i !== index));
  }
  function addSkill() {
    const value = newSkill.trim();
    if (value) setSkills((rows) => [...rows, value]);
    setNewSkill("");
  }

  if (error && !job) return <p className="centred muted">{error}</p>;
  if (!job) return <p className="centred muted">Loading…</p>;

  if (done) {
    return (
      <CareersPage org={job.organization} to={`/careers/${slug}`}>
        <h1>Application received</h1>
        <p className="lead">Your application for {job.title} is in.</p>
        <p>{done}</p>
        <p>You can follow how it is going, and send or update documents, in your{" "}
          <Link to={`/careers/${slug}/portal`}>candidate portal</Link>. Sign in there with the email you applied with.</p>
        {surveyToken && slug && <EqualOpportunitySurvey slug={slug} token={surveyToken} />}
        <Link to={`/careers/${slug}`}>See other roles</Link>
      </CareersPage>
    );
  }

  const facts = jobFacts(job);
  return (
    <CareersPage org={job.organization} to={`/careers/${slug}`} navigation={<nav className="careers-navigation" aria-label="Careers navigation"><Link to={`/careers/${slug}`}>Open roles</Link><Link className="button secondary" to={`/careers/${slug}/portal`}>My applications</Link></nav>}>
      <div className="careers-job">
      <article className="careers-job-main">
      <p className="muted careers-back">
        <Link to={`/careers/${slug}`}><Icon name="back" size={16}/>All roles at {job.organization.name}</Link>
      </p>
      <h1>{job.title}</h1>
      <p className="muted">{facts.join(" · ")}</p>
      {job.published_at && (
        <p className="muted">Posted {postedAgo(job.published_at)}</p>
      )}
      <JobBody text={job.body_md} />

      {job.ai_notice && (
        <aside className="notice">
          <strong>How your application is read</strong>
          <p>{job.ai_notice}</p>
        </aside>
      )}

      <form className="apply" id="apply" onSubmit={submit} aria-label="Apply"
        onFocus={() => { if (slug && jobId) countStep(slug, "apply_start", jobId); }}>
        <h2>Apply for this role</h2>
        <ol className="steps" aria-label="Application steps">
          {steps.map((label, index) => (
            <li key={label} className={index === step ? "current" : index < step ? "done" : ""}>
              <button type="button" aria-current={index === step ? "step" : undefined} onClick={() => goToStep(index)}>
                <span className="step-number">{index + 1}</span>{label}
              </button>
            </li>
          ))}
        </ol>

        <div className="form-step" hidden={steps[step] !== "Your details"}>
        <label htmlFor="cv">Your CV</label>
        <input
          id="cv"
          type="file"
          accept=".pdf,.docx,.txt"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void onFile(file);
          }}
        />
        <p className="hint">PDF, Word (.docx) or plain text. We fill in what we can from it, and you can check it before sending.</p>
        {reading && <p className="muted">Reading your CV…</p>}
        {draft && (
          <p className="muted prefilled">
            {draft.notice}
            {draft.parse_status === "failed" &&
              " We could not read this one, so please fill the form in yourself."}
          </p>
        )}

        <div className="pair">
          <div>
            <label htmlFor="first">First name</label>
            <input
              id="first"
              required
              value={firstName}
              onChange={(event) => setFirstName(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="last">Last name</label>
            <input
              id="last"
              required
              value={lastName}
              onChange={(event) => setLastName(event.target.value)}
            />
          </div>
        </div>

        <label htmlFor="email">Email</label>
        <input
          id="email"
          type="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />

        <label htmlFor="phone">Phone (optional)</label>
        <input id="phone" value={phone} onChange={(event) => setPhone(event.target.value)} />

        {draft && draft.parse_status !== "failed" && (
          <div className="review">
            <p className="muted">
              Check what we read from your CV. Edit or remove anything before you submit.
            </p>

            {workExperience.length > 0 && (
              <fieldset className="review-group">
                <legend>Work experience</legend>
                {workExperience.map((row, index) => (
                  <div className="review-entry" key={index}>
                    <div className="pair">
                      <input
                        aria-label="Company"
                        placeholder="Company"
                        value={row.company}
                        onChange={(event) => updateWork(index, { company: event.target.value })}
                      />
                      <input
                        aria-label="Title"
                        placeholder="Title"
                        value={row.title ?? ""}
                        onChange={(event) => updateWork(index, { title: event.target.value })}
                      />
                    </div>
                    <div className="pair">
                      <input
                        aria-label="Start date"
                        placeholder="Start (e.g. 2021 or 2021-06)"
                        value={row.start_date ?? ""}
                        onChange={(event) =>
                          updateWork(index, { start_date: event.target.value })
                        }
                      />
                      <input
                        aria-label="End date"
                        placeholder="End, blank if current"
                        value={row.end_date ?? ""}
                        disabled={row.is_current}
                        onChange={(event) => updateWork(index, { end_date: event.target.value })}
                      />
                    </div>
                    <label className="check inline">
                      <input
                        type="checkbox"
                        checked={row.is_current}
                        onChange={(event) =>
                          updateWork(index, { is_current: event.target.checked })
                        }
                      />
                      <span>I currently work here</span>
                    </label>
                    <textarea
                      aria-label="Description"
                      placeholder="Responsibilities and achievements"
                      value={row.description ?? ""}
                      onChange={(event) =>
                        updateWork(index, { description: event.target.value })
                      }
                    />
                    <button
                      type="button"
                      className="review-remove"
                      onClick={() => removeWork(index)}
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </fieldset>
            )}

            {education.length > 0 && (
              <fieldset className="review-group">
                <legend>Education</legend>
                {education.map((row, index) => (
                  <div className="review-entry" key={index}>
                    <div className="pair">
                      <input
                        aria-label="Institution"
                        placeholder="Institution"
                        value={row.institution}
                        onChange={(event) =>
                          updateEducation(index, { institution: event.target.value })
                        }
                      />
                      <input
                        aria-label="Degree"
                        placeholder="Degree"
                        value={row.degree ?? ""}
                        onChange={(event) =>
                          updateEducation(index, { degree: event.target.value })
                        }
                      />
                    </div>
                    <div className="pair">
                      <input
                        aria-label="Field of study"
                        placeholder="Field of study"
                        value={row.field_of_study ?? ""}
                        onChange={(event) =>
                          updateEducation(index, { field_of_study: event.target.value })
                        }
                      />
                      <input
                        aria-label="Grade"
                        placeholder="Grade (optional)"
                        value={row.grade ?? ""}
                        onChange={(event) => updateEducation(index, { grade: event.target.value })}
                      />
                    </div>
                    <button
                      type="button"
                      className="review-remove"
                      onClick={() => removeEducation(index)}
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </fieldset>
            )}

            <fieldset className="review-group">
              <legend>Skills</legend>
              <div className="skill-tags">
                {skills.map((skill, index) => (
                  <span className="skill-tag" key={`${skill}-${index}`}>
                    {skill}
                    <button
                      type="button"
                      aria-label={`Remove ${skill}`}
                      onClick={() => removeSkill(index)}
                    >
                      <Icon name="close" size={16}/>
                    </button>
                  </span>
                ))}
              </div>
              <div className="pair">
                <input
                  aria-label="Add a skill"
                  placeholder="Add a skill"
                  value={newSkill}
                  onChange={(event) => setNewSkill(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      addSkill();
                    }
                  }}
                />
                <button type="button" onClick={addSkill}>
                  Add
                </button>
              </div>
            </fieldset>
          </div>
        )}
        </div>

        <div className="form-step" hidden={steps[step] !== "Questions"}>
        <QuestionFields
          questions={job.questions ?? []}
          values={answers}
          onChange={(id, value) => setAnswers((current) => ({ ...current, [id]: value }))}
        />
        </div>

        <div className="form-step" hidden={steps[step] !== "Send"}>
        <dl className="apply-summary">
          <dt>Name</dt><dd>{`${firstName} ${lastName}`.trim() || "—"}</dd>
          <dt>Email</dt><dd>{email || "—"}</dd>
          {phone.trim() && <><dt>Phone</dt><dd>{phone.trim()}</dd></>}
          <dt>CV</dt><dd>{draft ? "Attached" : "Not attached"}</dd>
          {!!job.questions?.length && <><dt>Questions</dt><dd>{job.questions.filter((q) => answers[q.id] !== undefined && answers[q.id] !== "" && answers[q.id] !== null).length} of {job.questions.length} answered</dd></>}
        </dl>
        {/* Two boxes, both unticked. Bundling these is how consent stops
            meaning anything, and pre-ticking is not consent at all. */}
        <label className="check">
          <input
            type="checkbox"
            checked={consent}
            onChange={(event) => setConsent(event.target.checked)}
          />
          <span>I agree to my details being used to consider me for this role.</span>
        </label>

        <label className="check">
          <input
            type="checkbox"
            checked={pool}
            onChange={(event) => setPool(event.target.checked)}
          />
          <span>Keep me on file for other roles. Optional, and you can withdraw it.</span>
        </label>
        {job.texts && phone.trim() && <label className="check">
          <input type="checkbox" checked={textOk} onChange={(event) => setTextOk(event.target.checked)} />
          <span>You may text or WhatsApp me about this application. Optional; reply STOP at any time.</span>
        </label>}
        </div>

        {error && <p className="error" role="alert">{error}</p>}

        <div className="step-actions">
          {step > 0 && <button type="button" className="secondary" onClick={() => { setError(null); setStep(step - 1); }}>Back</button>}
          {/* Separate keys: one reused element would turn a clicked Next into Submit mid-click. */}
          {step < lastStep
            ? <button key="next" type="button" onClick={() => goToStep(step + 1)}>Next: {steps[step + 1]}</button>
            : <button key="submit" type="submit" disabled={submitting || reading || !consent}>
                {submitting ? "Sending…" : "Submit application"}
              </button>}
          {/* A greyed-out button says nothing on its own. */}
          {step === lastStep && !consent && <p className="hint">Tick the first box to send your application.</p>}
        </div>
      </form>
      </article>

      {/* The way to apply, always in reach while reading. The facts are under the title,
          so the card does not list them a second time beside it. */}
      <aside className="careers-job-side" aria-label="Apply for this role">
        <div className="careers-side-card">
          <strong>{job.title}</strong>
          <a className="button" href="#apply">Apply now</a>
        </div>
      </aside>
      </div>
      {!formInView && <a className="button careers-apply-bar" href="#apply">Apply for this role</a>}
    </CareersPage>
  );
}

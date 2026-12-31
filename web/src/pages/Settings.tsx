import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Navigate, useParams } from "react-router";
import { request } from "../api/client";
import { WorkflowForm } from "../components/WorkflowForm";
import { useAuth } from "../auth";
import { QuestionLibrary } from "../components/ApplicationQuestions";
import { ScorecardSettings } from "../components/ScorecardSettings";
import { QuestionBank } from "../components/QuestionBank";
import { AiRegister } from "../components/AiRegister";
import { AutomationSettings } from "../components/AutomationSettings";
import { OrganizationTwoFactor } from "../components/TwoFactorSettings";
import { EmailTemplates, ReferenceData, TeamSettings, type Entry, type TeamData } from "../components/SettingsLists";
import { NotForRole } from "../components/NotForRole";
import { EmptyState, Icon, PageHeading, Skeleton, type IconName } from "../components/ui";
import { ApprovalPolicySettings } from "../components/RequisitionApproval";
import { OfferLetterTemplates } from "../components/OfferLetters";
import { CareersBrandingSettings } from "../components/CareersBranding";
import { AuditLog } from "../components/AuditLog";
import { TagSettings } from "../components/CandidateTags";
import { InterviewerPoolSettings } from "../components/InterviewerPools";
import { ReferenceQuestionSettings } from "../components/References";
import { AssignmentTemplateSettings } from "../components/AssignmentTemplates";
import { EqualOpportunitySettings } from "../components/Diversity";
import { AccessSettings } from "../components/AccessSettings";
import { AccessRoleSettings } from "../components/AccessRoles";
import { BlindReviewSettings } from "../components/BlindReviewSettings";
import { SurveySettings } from "../components/ExperienceSurvey";
import { RecordingSettings } from "../components/RecordingSettings";
import { PipelineSettings } from "../components/HiringStages";
import { JobHealthSettings } from "../components/JobHealth";
import { OfferApprovalSettings, OnboardingChecklistSettings } from "../components/OfferSettings";
import { CandidateStatusSettingsPanel, JobAlertSettingsPanel } from "../components/CareersSettings";
import { QuietHoursSettings, SnippetsPanel } from "../components/EmailKit";
import { browserTimeZone, timeZones, zoneOption } from "../api/scheduling";
import { CustomFieldSettings } from "../components/CustomFields";

type SettingsData = { organization: { name: string; slug: string; primary_timezone: string; primary_locale: string;
    careers_intro: string | null; brand_color: string | null; logo_url: string | null }; email_backend: string;
  department: Entry[]; location: Entry[]; candidate_source: Entry[]; email_template: Entry[] };
// `to` sends a section elsewhere: Integrations has its own page.
type SectionInfo = { id: string; title: string; description: string; icon: IconName; to?: string };
// Settings shows one section at a time; the overview tiles and the side menu are both built from these groups.
const groups: { label: string; sections: SectionInfo[] }[] = [
  { label: "Workspace", sections: [
    { id: "organization", title: "Organization", description: "Name, default timezone and locale.", icon: "home" },
    { id: "team", title: "Team", description: "Invite people and manage their access.", icon: "people" },
    { id: "roles", title: "Roles", description: "Custom roles, and access by department or location.", icon: "shield" },
    { id: "references", title: "Reference data", description: "Departments, locations and candidate sources.", icon: "file" },
    { id: "tags", title: "Candidate tags", description: "Labels your team puts on people, and their colors.", icon: "bookmark" },
    { id: "careers-site", title: "Careers site", description: "Your public jobs page: header, sections, look, links and domain.", icon: "globe" },
    { id: "job-alerts", title: "Job alerts", description: "Emails about new roles, and the talent community.", icon: "mail" },
    { id: "candidate-status", title: "What candidates see", description: "How each stage is put to candidates, and a word when they wait.", icon: "people" },
  ] },
  { label: "Hiring process", sections: [
    { id: "hiring-stages", title: "Hiring stages", description: "The pipelines new jobs start with.", icon: "arrow" },
    { id: "job-templates", title: "Job templates", description: "Roles you hire again and again, ready to start from.", icon: "jobs", to: "/jobs/templates" },
    { id: "job-health", title: "Job health", description: "When a job is flagged as needing attention.", icon: "clock" },
    { id: "approvals", title: "Approvals", description: "Who signs off before a job opens.", icon: "check" },
    { id: "scorecards", title: "Scorecards", description: "Interview rubrics and the stages that use them.", icon: "chart" },
    { id: "question-bank", title: "Interview questions", description: "The question bank and interview kits.", icon: "search" },
    { id: "interviewer-pools", title: "Interviewer pools", description: "Who interviews for what, and training by shadowing.", icon: "people" },
    { id: "interview-recording", title: "Interview recording", description: "Whether interviews are recorded, for how long, who sees them, and transcripts.", icon: "shield" },
    { id: "question-library", title: "Application questions", description: "Questions your jobs ask applicants.", icon: "file" },
    { id: "reference-questions", title: "Reference checks", description: "What every referee is asked.", icon: "check" },
    { id: "equal-opportunity", title: "Equal opportunity survey", description: "Voluntary questions after people apply, read only as totals.", icon: "chart" },
    { id: "assignments", title: "Assignments", description: "Take-home tasks and timed tests to send candidates.", icon: "file" },
    { id: "offer-approvals", title: "Offer approvals", description: "Who approves offers, in what order, and when.", icon: "check" },
    { id: "offer-letters", title: "Offer letters", description: "Templates for the offers candidates sign.", icon: "file" },
    { id: "onboarding-checklist", title: "Start checklist", description: "What each new starter gets ready for, the team's and their own.", icon: "check" },
  ] },
  { label: "Messages and automation", sections: [
    { id: "templates", title: "Email templates", description: "Reusable messages and snippets for the composer.", icon: "mail" },
    { id: "messaging", title: "Quiet hours", description: "Hold email written late or at the weekend until the candidate's morning.", icon: "clock" },
    { id: "automation", title: "Automation", description: "Rules that act when something happens.", icon: "clock" },
    { id: "experience-survey", title: "Candidate survey", description: "Ask candidates, anonymously, how the process was.", icon: "chart" },
  ] },
  { label: "Security", sections: [
    { id: "custom-fields", title: "Custom fields", description: "Your own fields on candidates and jobs.", icon: "file" },
    { id: "blind-review", title: "Blind review", description: "Review candidates without seeing who they are.", icon: "eye" },
    { id: "access", title: "Access", description: "Allowed networks, invitable email domains and sign-in alerts.", icon: "shield" },
    { id: "two-factor", title: "Two-factor sign-in", description: "Require a code from an app on password accounts.", icon: "shield" },
    { id: "audit-log", title: "Audit log", description: "Who changed what, and when.", icon: "clock" },
  ] },
  { label: "Connections and AI", sections: [
    { id: "integrations", title: "Integrations", description: "Calendars, email, single sign-on, job boards, API keys and webhooks.", icon: "plug", to: "/integrations" },
    { id: "ai-register", title: "AI governance", description: "The AI register and human review.", icon: "shield" },
    { id: "speech-to-text", title: "Speech to text", description: "The service that transcribes interview recordings.", icon: "file", to: "/settings/interview-recording#transcripts" },
  ] },
];
const sections = groups.flatMap(group => group.sections);
// Sections that moved to Integrations, so old links still land in the right place.
const moved: Record<string, string> = { integrations: "/integrations/api", "single-sign-on": "/integrations/single-sign-on" };
export function SettingsPage() {
  const { identity } = useAuth();
  const { section: sectionId } = useParams();
  const current = sections.find(item => item.id === sectionId);
  const [data, setData] = useState<SettingsData | null>(null);
  const [team, setTeam] = useState<TeamData | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const reload = () => setVersion(v => v + 1);
  const administers = !!identity && ["owner", "admin"].includes(identity.role);
  useEffect(() => {
    // Both endpoints are administrators' only; anyone else is shown why below.
    if (!administers) return;
    let live = true;
    void Promise.all([request<SettingsData>("/settings"), request<TeamData>("/team")]).then(([s, t]) => { if (live) { setData(s); setTeam(t); setError(""); } }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [version, administers]);
  // On narrow screens the menu is a sideways strip; keep the open section in view.
  // Only the strip moves: scrollIntoView would also scroll the window down to
  // the menu item on wide screens, hiding the page heading.
  useEffect(() => {
    const nav = document.querySelector<HTMLElement>(".settings-nav");
    const active = nav?.querySelector<HTMLElement>("a.active");
    if (!nav || !active || nav.scrollWidth <= nav.clientWidth) return;
    const left = active.getBoundingClientRect().left - nav.getBoundingClientRect().left + nav.scrollLeft;
    nav.scrollLeft = left - (nav.clientWidth - active.offsetWidth) / 2;
  }, [sectionId, data]);
  if (!identity) return null;
  if (!administers) return <NotForRole role={identity.role} title="Settings are for administrators"
    description="Owners and administrators set up the team, stages and templates. Your own details, password and notifications are under Account."
    to="/account" action="Go to Account" />;
  if (sectionId && moved[sectionId]) return <Navigate to={moved[sectionId]} replace />;
  if (sectionId && !current) return <Navigate to="/settings" replace />;
  const words = query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
  const visibleGroups = groups.map(group => ({ ...group, sections: group.sections.filter(item =>
    words.every(word => `${group.label} ${item.title} ${item.description}`.toLocaleLowerCase().includes(word))) })).filter(group => group.sections.length);
  const matches = visibleGroups.reduce((total, group) => total + group.sections.length, 0);
  if (!current) return <div className="page settings-page"><PageHeading title="Settings and team" description="Choose what you want to change." />
    <div className="settings-search">
      <label className="search-field"><Icon name="search" size={20}/><span className="sr-only">Find a setting</span>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search settings, team, templates…" />
      </label>
      {query && <button type="button" className="link" onClick={() => setQuery("")}>Clear search</button>}
      <span className="muted" role="status">{words.length ? `${matches} matching setting${matches === 1 ? "" : "s"}` : `${sections.length} settings`}</span>
    </div>
    {!matches && <EmptyState title="No matching settings" description="Try a different word, such as calendar, approvals or team."><button type="button" className="secondary" onClick={() => setQuery("")}>Show all settings</button></EmptyState>}
    <div className="settings-overview">{visibleGroups.map(group => <section key={group.label} aria-label={group.label}><h2 className="settings-group-label">{group.label}</h2>
      <div className="settings-tiles">{group.sections.map(item => <Link key={item.id} to={item.to ?? `/settings/${item.id}`} className="settings-tile">
        <span className="settings-tile-icon"><Icon name={item.icon} size={16}/></span>
        <span className="settings-tile-copy"><strong>{item.title}</strong>{" "}<span>{item.description}</span></span>
        <Icon name="chevron" size={16}/></Link>)}</div>
    </section>)}</div>
  </div>;
  const panels: Record<string, () => ReactNode> = data ? {
    organization: () => <section id="organization" className="card notes-card settings-section"><h2>Organization</h2>
      <WorkflowForm key={`org-${version}`} fields={[
        { name: "name", label: "Organization name", required: true, value: data.organization.name },
        { name: "primary_timezone", label: "Time zone", required: true, value: data.organization.primary_timezone,
          options: timeZones(data.organization.primary_timezone).map(zone => ({ value: zone, label: zone === browserTimeZone() ? `${zoneOption(zone)} (this browser)` : zoneOption(zone) })) },
      ]} submitLabel="Save organization" onSubmit={async values => {
        await request("/settings/organization", { method: "PUT", body: JSON.stringify(values) });
        setData(current => current ? { ...current, organization: { ...current.organization, ...values } } : current);
      }} />
      <p className="hint">Interview times, due dates, reports and quiet hours follow this time zone.</p>
      <p>Email delivery: <strong>{data.email_backend === "smtp" ? "Set up" : "Not set up, so messages wait in the outbox"}</strong>. <Link to="/integrations/email">Email settings</Link></p>
    </section>,
    team: () => <TeamSettings team={team} setTeam={setTeam} reload={reload} />,
    references: () => <ReferenceData lists={data} reload={reload} />,
    tags: () => <TagSettings />,
    "hiring-stages": () => <PipelineSettings />,
    "job-health": () => <JobHealthSettings />,
    "offer-approvals": () => <OfferApprovalSettings />,
    "onboarding-checklist": () => <OnboardingChecklistSettings />,
    templates: () => <><EmailTemplates templates={data.email_template} reload={reload} /><SnippetsPanel shared /></>,
    messaging: () => <QuietHoursSettings />,
    "careers-site": () => <CareersBrandingSettings />,
    "job-alerts": () => <JobAlertSettingsPanel />,
    "candidate-status": () => <CandidateStatusSettingsPanel />,
    "audit-log": () => <AuditLog />,
    "two-factor": () => <section id="two-factor" className="settings-section"><OrganizationTwoFactor /></section>,
    "offer-letters": () => <section id="offer-letters" className="settings-section"><OfferLetterTemplates /></section>,
    scorecards: () => <section id="scorecards" className="settings-section"><ScorecardSettings /></section>,
    "question-library": () => <section id="question-library" className="settings-section"><QuestionLibrary /></section>,
    "question-bank": () => <section id="question-bank" className="settings-section"><QuestionBank /></section>,
    "interviewer-pools": () => <InterviewerPoolSettings />,
    "interview-recording": () => <RecordingSettings />,
    "reference-questions": () => <ReferenceQuestionSettings />,
    assignments: () => <AssignmentTemplateSettings />,
    "equal-opportunity": () => <EqualOpportunitySettings />,
    access: () => <AccessSettings />,
    roles: () => <section id="roles" className="settings-section"><AccessRoleSettings departments={data.department} locations={data.location} /></section>,
    "blind-review": () => <BlindReviewSettings />,
    "custom-fields": () => <CustomFieldSettings />,
    "experience-survey": () => <SurveySettings />,
    automation: () => <section id="automation" className="settings-section"><AutomationSettings key={`automation-${version}`} templates={data.email_template} /></section>,
    approvals: () => <section id="approvals" className="settings-section"><ApprovalPolicySettings /></section>,
    "ai-register": () => <section id="ai-register" className="settings-section"><AiRegister /></section>,
  } : {};
  return <div className="page settings-page"><PageHeading eyebrow="Settings" title={current.title} description={current.description} />{error && <p role="alert" className="error">{error} <button onClick={reload}>Retry</button></p>}
    <div className="settings-layout"><nav className="settings-nav" aria-label="Settings sections">
      <Link to="/settings" className="settings-back"><Icon name="back" size={16}/>All settings</Link>
      {groups.map(group => <div key={group.label} className="settings-nav-group"><span className="settings-nav-label">{group.label}</span>
        {group.sections.map(item => item.to
          // Sections that live on another screen are links out, never shown as the one open here.
          ? <Link key={item.id} to={item.to}>{item.title}</Link>
          : <NavLink key={item.id} to={`/settings/${item.id}`}>{item.title}</NavLink>)}</div>)}
    </nav><div className="settings-sections">
      {!data && !error && <Skeleton label="Loading settings…" shape="rows" count={3} />}
      {data && panels[current.id]?.()}
    </div></div>
  </div>;
}

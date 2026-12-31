/**
 * Integrations: everything openATS connects to, one section at a time.
 *
 * Everyone sees Calendar, to connect their own calendar. Owners and
 * administrators also set up the calendar providers, email, chat channels
 * channels, single sign-on,
 * API keys and webhooks, AI assistants, and see job boards, with an overview of how each
 * stands. Search indexing is configured on the server, so its section reports
 * rather than changes it. Speech to text, which makes interview transcripts,
 * is set up with the rest of interview recording, under Settings; its card
 * here says how it stands and links there.
 */

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, NavLink, useParams } from "react-router";
import { useAuth } from "../auth";
import { errorMessage } from "../api/client";
import { integrations, type IntegrationStatus } from "../api/integrations";
import { CalendarConnection } from "../components/CalendarConnection";
import { ChatChannels } from "../components/ChatChannels";
import { CalendarProviders, StatePill, providerState } from "../components/CalendarProviders";
import { EmailSettings } from "../components/EmailSettings";
import { IntegrationsSettings } from "../components/IntegrationsSettings";
import { JobBoardFeeds } from "../components/JobBoardFeeds";
import { ScimSettings } from "../components/ScimSettings";
import { SsoSettings } from "../components/SsoSettings";
import { TrackingLinks } from "../components/TrackingLinks";
import { VideoMeetingSettings } from "../components/VideoMeetingSettings";
import { TextMessageSettings } from "../components/TextMessageSettings";
import { EsignSettings } from "../components/EsignSettings";
import { AiAssistants } from "../components/AiAssistants";
import { Icon, PageHeading, type IconName } from "../components/ui";
import { formatDateTime } from "../dates";
import { TRANSCRIPT_SETTINGS } from "../api/interviewRecordings";

type SectionId = "calendar" | "video" | "email" | "texts" | "chat" | "esign" | "single-sign-on" | "job-boards" | "api" | "ai-assistants" | "speech-to-text";
// `to` sends a section elsewhere: it is set up on another screen.
type Section = { id: SectionId; title: string; description: string; icon: IconName; adminOnly: boolean; to?: string };

const SECTIONS: Section[] = [
  { id: "calendar", title: "Calendar", description: "Google Workspace and Microsoft 365 calendars, for scheduling around busy time.", icon: "calendar", adminOnly: false },
  { id: "video", title: "Video meetings", description: "Zoom and Jitsi links made for interviews. Google Meet and Teams come from connected calendars.", icon: "video", adminOnly: true },
  { id: "email", title: "Email", description: "The account your email is sent through, and the address its links open at.", icon: "mail", adminOnly: true },
  { id: "texts", title: "Text messages", description: "SMS and WhatsApp to candidates who agreed, through Twilio or Meta.", icon: "message", adminOnly: true },
  { id: "chat", title: "Chat channels", description: "Hiring updates posted to Slack, Teams, Discord or Telegram.", icon: "message", adminOnly: true },
  { id: "esign", title: "E-signature", description: "Offer letters signed through DocuSeal instead of in openATS.", icon: "file", adminOnly: true },
  { id: "single-sign-on", title: "Single sign-on", description: "Sign in with your company’s identity provider.", icon: "shield", adminOnly: true },
  { id: "job-boards", title: "Job boards", description: "Google for Jobs, Indeed, LinkedIn and Naukri feeds, and links that show where applicants come from.", icon: "globe", adminOnly: true },
  { id: "api", title: "API keys and webhooks", description: "Connect your own systems to openATS.", icon: "code", adminOnly: true },
  { id: "ai-assistants", title: "AI assistants", description: "Ask Claude, Cursor or VS Code about your hiring, answered from openATS.", icon: "message", adminOnly: true },
  { id: "speech-to-text", title: "Speech to text", description: "Transcripts of interview recordings, set up under Settings → Interview recording.", icon: "file", adminOnly: true, to: TRANSCRIPT_SETTINGS },
];

type Card = { section: SectionId; title: string; tone: string; label: string; detail: string };
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** One card per integration, for the overview and the side menu's dots. */
function cards(status: IntegrationStatus): Card[] {
  const { email, single_sign_on: sso, job_boards: jobs, developers, transcripts } = status;
  // An older server does not report video meetings; Jitsi works there all the same.
  const texting = status.texting ?? null;
  const video = status.video_meetings ?? { zoom: "unset", zoom_error: null, jitsi_base_url: "https://meet.jit.si" };
  return [
    ...status.calendar.providers.map(provider => ({
      section: "calendar" as const, title: provider.name, ...providerState(provider),
      detail: provider.source === "none" ? "Not set up yet." : `${count(provider.connected_members, "person", "people")} connected.`,
    })),
    email.ready && !email.background_running
      ? { section: "email" as const, title: "Outgoing email", tone: "failed", label: "Needs attention",
          detail: "Background work is not running, so queued email waits." }
      : { section: "email" as const, title: "Outgoing email", tone: email.ready ? "active" : email.outgoing === "disabled" ? "cancelled" : "failed",
          label: email.ready ? "Sending" : email.outgoing === "disabled" ? "Off" : "Needs attention",
          detail: email.ready ? `${count(email.waiting, "email")} waiting to send.` : email.problem ?? "" },
    { section: "email", title: "Incoming replies", tone: email.incoming === "imap" ? "active" : "cancelled",
      label: email.incoming === "imap" ? "On" : "Off",
      detail: email.incoming === "imap" ? `Replies arrive at ${email.reply_address ?? "the reply mailbox"}.` : "Candidate replies are not collected." },
    { section: "video", title: "Zoom", tone: video.zoom === "ok" ? "active" : video.zoom === "error" ? "failed" : "none",
      label: video.zoom === "ok" ? "On" : video.zoom === "error" ? "Needs attention" : "Not set up",
      detail: video.zoom === "error" ? video.zoom_error ?? "Zoom refused the last request." : video.zoom === "ok" ? "Meetings made in your Zoom account." : "Add your organization's Zoom app." },
    { section: "video", title: "Jitsi", tone: "active", label: "On", detail: `Rooms on ${new URL(video.jitsi_base_url).host}.` },
    { section: "texts", title: "SMS and WhatsApp",
      tone: texting?.provider ? (texting.status === "error" ? "failed" : "active") : "none",
      label: texting?.provider ? (texting.status === "error" ? "Needs attention" : "On") : "Not set up",
      detail: texting?.provider
        ? texting.status === "error" ? texting.last_error ?? "The provider refused the last message."
          : `${[texting.sms && "SMS", texting.whatsapp && "WhatsApp"].filter(Boolean).join(" and ")} through ${texting.provider === "twilio" ? "Twilio" : "Meta"}.`
        : "Text candidates who agreed, and read their replies." },
    { section: "esign", title: "DocuSeal", tone: status.esign?.on ? (status.esign.status === "error" ? "failed" : "active") : "none",
      label: status.esign?.on ? (status.esign.status === "error" ? "Needs attention" : "On") : "Off",
      detail: status.esign?.on ? (status.esign.status === "error" ? status.esign.last_error ?? "DocuSeal refused the last request." : "Candidates sign offer letters in DocuSeal.") : "Candidates sign offer letters in openATS." },
    { section: "single-sign-on", title: "Single sign-on", tone: sso.active ? "active" : sso.providers ? "cancelled" : "none",
      label: sso.active ? "On" : sso.providers ? "Off" : "Not set up",
      detail: sso.providers ? `${count(sso.active, "provider")} on, ${count(sso.verified_domains, "verified domain")}.` : "People sign in with a password." },
    { section: "job-boards", title: "Google for Jobs", tone: "active", label: "On",
      detail: `${count(jobs.published_jobs, "job")} on your careers site, each marked up for Google.` },
    { section: "job-boards", title: "Google Indexing API", tone: jobs.indexing === "on" ? (jobs.failed ? "failed" : "active") : "cancelled",
      label: jobs.indexing === "on" ? (jobs.failed ? "Needs attention" : "On") : "Off",
      detail: jobs.indexing === "on" ? `${count(jobs.notified_last_month, "update")} sent to Google in 30 days.` : "Google finds changes on its own schedule." },
    { section: "job-boards", title: "Indeed feed", tone: jobs.indeed_feed ? "active" : "cancelled", label: jobs.indeed_feed ? "On" : "Off",
      detail: jobs.indeed_feed ? "Indeed reads your jobs from the feed." : "Your jobs are not sent to Indeed." },
    { section: "job-boards", title: "LinkedIn feed", tone: jobs.linkedin_feed ? "active" : "cancelled", label: jobs.linkedin_feed ? "On" : "Off",
      detail: jobs.linkedin_feed ? "Ready for LinkedIn Limited Listings." : "Your jobs are not sent to LinkedIn." },
    { section: "job-boards", title: "Naukri feed", tone: jobs.naukri_feed ? "active" : "cancelled", label: jobs.naukri_feed ? "On" : "Off",
      detail: jobs.naukri_feed ? "Ready for Naukri XML posting." : "Your jobs are not sent to Naukri." },
    { section: "api", title: "API keys", tone: developers.active_api_keys ? "active" : "none",
      label: developers.active_api_keys ? "In use" : "None", detail: `${count(developers.active_api_keys, "active key")}.` },
    { section: "api", title: "Webhooks", tone: developers.failed_deliveries ? "failed" : developers.active_webhooks ? "active" : "none",
      label: developers.failed_deliveries ? "Needs attention" : developers.active_webhooks ? "On" : "None",
      detail: developers.failed_deliveries ? `${count(developers.failed_deliveries, "delivery", "deliveries")} failed.` : `${count(developers.active_webhooks, "active endpoint")}.` },
    { section: "ai-assistants", title: "AI assistants", tone: "none", label: "Ready",
      detail: "Read-only questions from Claude, Cursor or VS Code." },
    { section: "speech-to-text", title: "Interview transcripts",
      tone: transcripts.on ? (transcripts.problem ? "failed" : "active") : transcripts.service_host ? "cancelled" : "none",
      label: transcripts.on ? (transcripts.problem ? "Needs attention" : "On") : transcripts.service_host ? "Off" : "Not set up",
      detail: transcripts.on && !transcripts.problem ? `Recordings are transcribed by ${transcripts.service_host}.`
        : transcripts.problem ?? "Ready to turn on." },
  ];
}

/** The side menu's dot for a section: the most urgent of its cards. */
function sectionTone(all: Card[], section: SectionId): string | null {
  const tones = all.filter(card => card.section === section).map(card => card.tone);
  if (tones.includes("failed")) return "failed";
  if (tones.includes("active")) return "active";
  return null;
}

export function IntegrationsPage() {
  const { identity } = useAuth();
  const { section: sectionId } = useParams();
  const [status, setStatus] = useState<IntegrationStatus | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const admin = !!identity && ["owner", "admin"].includes(identity.role);
  const reload = useCallback(() => setVersion(v => v + 1), []);

  useEffect(() => {
    if (!admin) return;
    let live = true;
    integrations.status().then(value => { if (live) { setStatus(value); setError(""); } })
      .catch(caught => { if (live) setError(errorMessage(caught, "Could not load integrations.")); });
    return () => { live = false; };
  }, [admin, version]);

  const visible = SECTIONS.filter(section => admin || !section.adminOnly);
  const current = visible.find(section => section.id === sectionId);
  if (!identity) return null;
  if (!sectionId && !admin) return <Navigate to="/integrations/calendar" replace />;
  if (sectionId && !current) return <Navigate to="/integrations" replace />;
  const all = status ? cards(status) : [];

  const panels: Record<SectionId, () => ReactNode> = {
    calendar: () => <div className="settings-stack">
      {admin && <CalendarProviders onChange={reload} />}
      <CalendarConnection key={version} />
    </div>,
    video: () => <VideoMeetingSettings onChange={reload} />,
    email: () => status ? <EmailSettings status={status} onChange={reload} /> : !error && <p className="muted">Loading…</p>,
    texts: () => <TextMessageSettings onChange={reload} />,
    chat: () => <ChatChannels />,
    esign: () => <EsignSettings onChange={reload} />,
    "single-sign-on": () => <div className="settings-stack"><SsoSettings /><ScimSettings /></div>,
    "job-boards": () => status ? <JobBoardsSection status={status} defaultEmail={identity.email} /> : !error && <p className="muted">Loading…</p>,
    api: () => <IntegrationsSettings />,
    "ai-assistants": () => <AiAssistants />,
    "speech-to-text": () => <Navigate to={TRANSCRIPT_SETTINGS} replace />,
  };

  return <div className="page settings-page integrations-page">
    <PageHeading eyebrow="Integrations" title={current?.title ?? "Integrations"}
      description={current?.description ?? "Connect openATS to the calendars, email and systems your team already uses."} />
    {error && <p role="alert" className="error">{error} <button onClick={reload}>Retry</button></p>}
    <div className={visible.length > 1 ? "settings-layout" : ""}>
      {visible.length > 1 && <nav className="settings-nav integrations-nav" aria-label="Integrations">
        {admin && <NavLink to="/integrations" end><Icon name="plug" size={16}/>Overview</NavLink>}
        {visible.map(section => {
          const tone = sectionTone(all, section.id);
          return <NavLink key={section.id} to={section.to ?? `/integrations/${section.id}`}><Icon name={section.icon} size={16}/>{section.title}
            {tone && <span className={`nav-state status-${tone}`} aria-label={tone === "failed" ? "needs attention" : "on"}/>}</NavLink>;
        })}
      </nav>}
      <div className="settings-sections">
        {current ? panels[current.id]() : status ? <Overview cards={all} /> : !error && <p className="muted">Loading integrations…</p>}
      </div>
    </div>
  </div>;
}

function Overview({ cards: all }: { cards: Card[] }) {
  return <div className="settings-overview">
    {SECTIONS.map(section => <section key={section.id} aria-label={section.title}>
      <h2 className="settings-group-label">{section.title}</h2>
      <div className="integration-cards">{all.filter(card => card.section === section.id).map(card =>
        <Link key={card.title} to={section.to ?? `/integrations/${section.id}`} className="integration-card">
          <span className="settings-tile-icon"><Icon name={section.icon} size={16}/></span>
          <span className="settings-tile-copy"><strong>{card.title}</strong>{" "}<span>{card.detail}</span></span>
          <StatePill tone={card.tone} label={card.label}/>
        </Link>)}</div>
    </section>)}
  </div>;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function JobBoardsSection({ status, defaultEmail }: { status: IntegrationStatus; defaultEmail: string }) {
  const jobs = status.job_boards;
  return <div className="settings-stack">
    <section className="card notes-card" aria-label="Google for Jobs">
      <div className="integration-head"><h2>Google for Jobs</h2><StatePill tone="active" label="On"/></div>
      <p className="section-intro">Every job on your careers site carries Google’s job posting markup, so Google can show it in job search. Nothing to set up.</p>
      <dl className="provider-facts">
        <Fact label="On your careers site">{count(jobs.published_jobs, "job")}</Fact>
      </dl>
      <a href={jobs.careers_path} target="_blank" rel="noreferrer">View your careers site <Icon name="external" size={16}/><span className="sr-only"> (opens in a new tab)</span></a>
    </section>
    <section className="card notes-card" aria-label="Google Indexing API">
      <div className="integration-head"><h2>Google Indexing API</h2>
        <StatePill tone={jobs.indexing === "on" ? (jobs.failed ? "failed" : "active") : "cancelled"} label={jobs.indexing === "on" ? (jobs.failed ? "Needs attention" : "On") : "Off"}/></div>
      <p className="section-intro">Tells Google as soon as a posting goes up, changes or comes down, so new roles appear quickly and closed ones stop collecting applications.</p>
      {jobs.indexing_problem && <p className="muted">To turn it on: {jobs.indexing_problem}</p>}
      {jobs.indexing === "on" && <dl className="provider-facts">
        <Fact label="Sent in 30 days">{count(jobs.notified_last_month, "update")}</Fact>
        <Fact label="Waiting">{jobs.waiting}</Fact>
        <Fact label="Failed">{jobs.failed}</Fact>
        <Fact label="Last sent">{jobs.last_notified_at ? formatDateTime(jobs.last_notified_at) : "Never"}</Fact>
      </dl>}
      {jobs.last_error && <p className="error">Last failure: {jobs.last_error}</p>}
    </section>
    <JobBoardFeeds defaultEmail={defaultEmail} />
    <TrackingLinks jobId={null} />
  </div>;
}

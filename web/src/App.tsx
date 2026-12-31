import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useLocation, useParams } from "react-router";
import { sessionChecked, useAuth } from "./auth";
import { api, errorMessage, type Membership } from "./api/client";
import { Avatar, BrandLockup, ErrorState, Icon, LoadingState, type IconName } from "./components/ui";
import { roleLabel } from "./components/RoleWorkspacePanel";
import { NotForRole } from "./components/NotForRole";
import { profileIdOf, rememberListAround } from "./candidateBrowse";
import { PinnedViews } from "./components/WorkspaceViews";
import { WorkspaceFinder } from "./components/WorkspaceFinder";

/*
 * Every page loads when it is first opened rather than with the app, so a
 * candidate on the careers site downloads the careers pages and not the
 * recruiter workspace, and the workspace starts with only the page asked for.
 */
const CandidateProfile = lazy(() => import("./pages/CandidateProfile").then((m) => ({ default: m.CandidateProfile })));
const CareersList = lazy(() => import("./pages/Careers").then((m) => ({ default: m.CareersList })));
const CareersJobPage = lazy(() => import("./pages/Careers").then((m) => ({ default: m.CareersJobPage })));
const JobAlertConfirmPage = lazy(() => import("./components/JobAlerts").then((m) => ({ default: m.JobAlertConfirmPage })));
const JobAlertManagePage = lazy(() => import("./components/JobAlerts").then((m) => ({ default: m.JobAlertManagePage })));
const JobList = lazy(() => import("./pages/Jobs").then((m) => ({ default: m.JobList })));
const JobPage = lazy(() => import("./pages/Jobs").then((m) => ({ default: m.JobPage })));
const NewJob = lazy(() => import("./pages/NewJob").then((m) => ({ default: m.NewJob })));
const DuplicatesPage = lazy(() => import("./components/CandidateDuplicates").then((m) => ({ default: m.DuplicatesPage })));
const DebriefPage = lazy(() => import("./pages/Debrief").then((m) => ({ default: m.DebriefPage })));
const InterviewerLoadPage = lazy(() => import("./components/InterviewerLoad").then((m) => ({ default: m.InterviewerLoadPage })));
const OnboardingPage = lazy(() => import("./pages/Onboarding").then((m) => ({ default: m.OnboardingPage })));
import { useInboxCount } from "./inboxCount";
import { sourcing } from "./api/sourcing";
import { DemoBanner } from "./demo";
import { SourceCodeLink } from "./components/SourceCodeLink";
const InboxPage = lazy(() => import("./pages/Inbox").then((m) => ({ default: m.InboxPage })));
const JobTemplatesPage = lazy(() => import("./pages/JobTemplates").then((m) => ({ default: m.JobTemplatesPage })));
const Search = lazy(() => import("./pages/Search").then((m) => ({ default: m.Search })));
const NewCandidatePage = lazy(() => import("./pages/Search").then((m) => ({ default: m.NewCandidatePage })));
const Login = lazy(() => import("./pages/Login").then((m) => ({ default: m.Login })));
const Reports = lazy(() => import("./pages/Reports").then((m) => ({ default: m.Reports })));
const ImportCandidates = lazy(() => import("./pages/ImportCandidates").then((m) => ({ default: m.ImportCandidates })));
const SettingsPage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.SettingsPage })));
const AccountSetup = lazy(() => import("./pages/AccountSetup").then((m) => ({ default: m.AccountSetup })));
const Dashboard = lazy(() => import("./pages/Dashboard").then((m) => ({ default: m.Dashboard })));
const AiReviews = lazy(() => import("./pages/AiReviews").then((m) => ({ default: m.AiReviews })));
const PrivacyPage = lazy(() => import("./pages/Privacy").then((m) => ({ default: m.PrivacyPage })));
const ReferralsPage = lazy(() => import("./pages/Referrals").then((m) => ({ default: m.ReferralsPage })));
const SourcingPage = lazy(() => import("./pages/Sourcing").then((m) => ({ default: m.SourcingPage })));
const InterviewsPage = lazy(() => import("./pages/InterviewsPage").then((m) => ({ default: m.InterviewsPage })));
const InterviewNotesPage = lazy(() => import("./pages/InterviewNotesPage").then((m) => ({ default: m.InterviewNotesPage })));
const AccountPage = lazy(() => import("./pages/Account").then((m) => ({ default: m.AccountPage })));
const SchedulePage = lazy(() => import("./pages/Schedule").then((m) => ({ default: m.SchedulePage })));
const ReferencePage = lazy(() => import("./pages/Reference").then((m) => ({ default: m.ReferencePage })));
const AssignmentPage = lazy(() => import("./pages/Assignment").then((m) => ({ default: m.AssignmentPage })));
const SurveyPage = lazy(() => import("./pages/Survey").then((m) => ({ default: m.SurveyPage })));
const OutreachStopPage = lazy(() => import("./pages/OutreachStop").then((m) => ({ default: m.OutreachStopPage })));
const AgenciesPage = lazy(() => import("./pages/Agencies").then((m) => ({ default: m.AgenciesPage })));
const AgencyHome = lazy(() => import("./components/AgencyPortal").then((m) => ({ default: m.AgencyHome })));
const AgencyLinkExchange = lazy(() => import("./components/AgencyPortal").then((m) => ({ default: m.AgencyLinkExchange })));
const AgencySignIn = lazy(() => import("./components/AgencyPortal").then((m) => ({ default: m.AgencySignIn })));
const OutreachPage = lazy(() => import("./components/Outreach").then((m) => ({ default: m.OutreachPage })));
const TalentPoolsPage = lazy(() => import("./pages/TalentPools").then((m) => ({ default: m.TalentPoolsPage })));
const IntegrationsPage = lazy(() => import("./pages/Integrations").then((m) => ({ default: m.IntegrationsPage })));
const OfferSigningPage = lazy(() => import("./components/OfferLetters").then((m) => ({ default: m.OfferSigningPage })));
const PortalHome = lazy(() => import("./components/CandidatePortal").then((m) => ({ default: m.PortalHome })));
const PortalLinkExchange = lazy(() => import("./components/CandidatePortal").then((m) => ({ default: m.PortalLinkExchange })));
const PortalSignIn = lazy(() => import("./components/CandidatePortal").then((m) => ({ default: m.PortalSignIn })));

/**
 * Routing lives here rather than in query strings now that there is more than
 * one screen. The API is mounted under /api precisely so these paths are free.
 */

function BoardRoute() {
  const { jobId } = useParams();
  const { search } = useLocation();
  // The job page opens on this same board, under the job's title and tabs.
  return <Navigate to={jobId ? `/jobs/${jobId}${search}` : "/"} replace />;
}

function CandidateRoute() {
  const { candidateId } = useParams();
  return candidateId ? <CandidateProfile key={candidateId} candidateId={candidateId} /> : <Navigate to="/" replace />;
}



/**
 * Which organization this session is working in, and the way to another one.
 *
 * Switching repoints the session on the server, then reloads: every screen's
 * data belongs to one organization, and a reload is the one way to be sure
 * nothing from the previous one is still on the page.
 */
function WorkspaceSwitcher({ orgId }: { orgId: string }) {
  const [memberships, setMemberships] = useState<Membership[]>([]);
  const [switching, setSwitching] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api.organizations().then(rows => { if (live) setMemberships(rows); }).catch(() => { if (live) setMemberships([]); });
    return () => { live = false; };
  }, [orgId]);
  const current = memberships.find(m => m.org_id === orgId);
  const name = current?.org_name ?? "Hiring workspace";
  const symbol = name.trim().charAt(0).toUpperCase() || "W";

  async function change(target: string) {
    if (target === orgId) return;
    setSwitching(true); setError("");
    try {
      await api.switchOrganization(target);
      window.location.assign("/");
    } catch (caught) {
      setError(errorMessage(caught, "Could not switch organization."));
      setSwitching(false);
    }
  }

  return <div className="workspace-label"><span className="workspace-symbol" aria-hidden="true">{symbol}</span>
    <div><strong>{name}</strong>
      {memberships.length > 1
        ? <label><span className="sr-only">Switch organization</span><select value={orgId} disabled={switching} onChange={e => void change(e.target.value)}>
            {memberships.map(m => <option key={m.org_id} value={m.org_id}>{m.org_name}</option>)}
          </select></label>
        : <span>Your team, connected</span>}
      {error && <span role="alert" className="error">{error}</span>}
    </div>
  </div>;
}

/** The recruiter application: everything behind a session. */
function Internal() {
  const { identity, loading, error: authError, refresh, signOut } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const [signOutError, setSignOutError] = useState("");
  const menuButton = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const sidebar = useRef<HTMLElement>(null);
  const location = useLocation();
  const section = location.pathname.startsWith("/talent-pools") ? "Talent pools" : location.pathname.startsWith("/inbox") ? "Inbox" : location.pathname.startsWith("/onboarding") ? "New starters" : location.pathname.startsWith("/outreach") ? "Outreach" : location.pathname.startsWith("/agencies") ? "Agencies" : location.pathname.startsWith("/candidates") || location.pathname.startsWith("/applications") ? "Candidates" : location.pathname.startsWith("/jobs") ? "Jobs" : location.pathname.startsWith("/settings") ? "Settings" : location.pathname.startsWith("/integrations") ? "Integrations" : location.pathname.startsWith("/reports") ? "Reports" : location.pathname.startsWith("/ai-reviews") ? "AI reviews" : location.pathname.startsWith("/referrals") ? "Referrals" : location.pathname.startsWith("/sourcing") ? "Sourcing" : location.pathname.startsWith("/interviews") ? "Interviews" : location.pathname.startsWith("/privacy") ? "Privacy" : location.pathname.startsWith("/account") ? "Account" : "Overview";
  useEffect(() => {
    const closeOnDesktop = () => { if (window.innerWidth >= 761) setMenuOpen(false); };
    window.addEventListener("resize", closeOnDesktop);
    return () => window.removeEventListener("resize", closeOnDesktop);
  }, []);
  useEffect(() => {
    if (menuOpen) {
      setMenuOpen(false);
      document.getElementById("main-content")?.focus();
    }
    document.title = `${section} · openATS`;
    // Closing on navigation is tied to the path, rather than the menu state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname, section]);
  // On a short screen the navigation scrolls on its own; keep the page you are
  // on in sight there, without moving the page itself.
  useEffect(() => {
    const nav = sidebar.current?.querySelector<HTMLElement>(".side-nav");
    const active = nav?.querySelector<HTMLElement>("a.active");
    if (!nav || !active) return;
    const box = nav.getBoundingClientRect(), item = active.getBoundingClientRect();
    if (item.bottom > box.bottom) nav.scrollTop += item.bottom - box.bottom + 8;
    else if (item.top < box.top) nav.scrollTop -= box.top - item.top + 8;
  }, [location.pathname]);
  // Arrived from a candidate page, which does not look for a session.
  useEffect(() => { if (!sessionChecked()) void refresh().catch(() => {}); }, [refresh]);
  useEffect(() => {
    if (!menuOpen) return;
    const priorOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButton.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setMenuOpen(false);
        menuButton.current?.focus();
      } else if (event.key === "Tab") {
        const focusable = Array.from(sidebar.current?.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), select:not([disabled])',
        ) ?? []);
        const first = focusable[0];
        const last = focusable.at(-1);
        if (!first || !last) return;
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = priorOverflow;
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  // Wherever a candidate is opened from a list, the profile can step through
  // the rest of it (candidateBrowse.ts). Captured on the way down, because some
  // links stop the click from bubbling, and read before the page changes.
  useEffect(() => {
    function remember(event: MouseEvent) {
      const link = (event.target as Element | null)?.closest?.("a[href]");
      if (!link || !profileIdOf(link.getAttribute("href"))) return;
      rememberListAround(link, window.location.pathname + window.location.search);
    }
    document.addEventListener("click", remember, true);
    return () => document.removeEventListener("click", remember, true);
  }, []);

  // Replies wait on recruiters, hiring managers and administrators (0097).
  // Counted before any early return, so the hooks run the same every render.
  const inboxCount = useInboxCount(!!identity && ["owner", "admin", "recruiter", "hiring_manager"].includes(identity.role));
  // Sourcing is a role on a job's hiring team, not an account role, so the
  // menu asks which roles this person sources for rather than reading it off
  // their account. Asked again when they switch organization.
  const [sources, setSources] = useState(false);
  useEffect(() => {
    if (!identity) { setSources(false); return; }
    let live = true;
    sourcing.jobs().then(rows => { if (live) setSources(rows.length > 0); }).catch(() => { if (live) setSources(false); });
    return () => { live = false; };
  }, [identity?.user_id, identity?.org_id]); // eslint-disable-line react-hooks/exhaustive-deps

  // An Employee (the limited role) sees jobs only through a hiring team or an
  // interview panel. Without one, Jobs, Candidates, Interviews and Reports are
  // empty, so the menu leaves them out until there is something in them.
  const employee = identity?.role === "limited";
  const [onATeam, setOnATeam] = useState(true);
  useEffect(() => {
    if (!employee) { setOnATeam(true); return; }
    let live = true;
    api.jobs().then(rows => { if (live) setOnATeam(rows.length > 0); }).catch(() => { if (live) setOnATeam(true); });
    return () => { live = false; };
  }, [employee, identity?.user_id, identity?.org_id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (loading) return <LoadingState />;
  if (authError) return <main className="narrow"><ErrorState message={authError} onRetry={() => { void refresh().catch(() => {}); }} /></main>;
  if (!identity) return <Login />;
  const canAdminister = ["owner", "admin"].includes(identity.role);
  const canReview = ["owner", "admin", "recruiter", "hiring_manager"].includes(identity.role);
  const canManagePools = ["owner", "admin", "recruiter"].includes(identity.role);
  const readsInbox = canReview;
  // Jobs and candidates are created by the same people who keep talent pools.
  const canCreate = canManagePools;
  const notFor = (title: string, description: string, to: string, action: string) =>
    <NotForRole role={identity.role} title={title} description={description} to={to} action={action} />;
  const recruitersOnly = notFor("Talent pools and outreach are kept by recruiters",
    "Recruiters and administrators look after them. You can still find anyone from Candidates.",
    "/candidates", "Go to Candidates");
  const addingPeople = notFor("Adding candidates is for recruiters",
    "Recruiters and administrators add and import candidates. To suggest someone you know, refer them instead.",
    "/referrals", "Refer someone");

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      {menuOpen && <button className="nav-backdrop" aria-label="Close navigation" onClick={() => { setMenuOpen(false); menuButton.current?.focus(); }}/>}
      <aside id="workspace-navigation" ref={sidebar} className={`sidebar${menuOpen ? " is-open" : ""}`}
        role={menuOpen ? "dialog" : undefined} aria-modal={menuOpen ? true : undefined} aria-label={menuOpen ? "Workspace navigation" : undefined}
        onClick={event => {
          if (menuOpen && (event.target as Element).closest("a[href]")) {
            setMenuOpen(false);
            document.getElementById("main-content")?.focus();
          }
        }}>
        <div className="sidebar-header"><Link to="/" className="brand" aria-label="openATS home"><BrandLockup/></Link>
          <button ref={closeButton} type="button" className="icon-button sidebar-close" aria-label="Close navigation"
            onClick={() => { setMenuOpen(false); menuButton.current?.focus(); }}><Icon name="close" size={20}/></button></div>
        <WorkspaceSwitcher orgId={identity.org_id} />
        <span className="nav-caption">Workspace</span>
        <nav className="side-nav" aria-label="Primary navigation">
          {([["/", "Overview", "home"], ...(onATeam ? [["/jobs", "Jobs", "jobs"], ["/candidates", "Candidates", "people"], ["/interviews", "Interviews", "calendar"]] : [])] as [string, string, IconName][]).map(([to, label, icon]) => <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => isActive ? "active" : ""}><Icon name={icon}/>{label}</NavLink>)}
          {readsInbox && <NavLink to="/inbox" className={({ isActive }) => isActive ? "active" : ""}><Icon name="mail"/>Inbox
            {!!inboxCount?.mine && <span className="nav-count" aria-label={`${inboxCount.mine} waiting on you`}>{inboxCount.mine}</span>}</NavLink>}
          {canManagePools && <NavLink to="/talent-pools" className={({ isActive }) => isActive ? "active" : ""}><Icon name="bookmark"/>Talent pools</NavLink>}
          {canManagePools && <NavLink to="/onboarding" className={({ isActive }) => isActive ? "active" : ""}><Icon name="starter"/>New starters</NavLink>}
          {canManagePools && <NavLink to="/outreach" className={({ isActive }) => isActive ? "active" : ""}><Icon name="send"/>Outreach</NavLink>}
          {canManagePools && <NavLink to="/agencies" className={({ isActive }) => isActive ? "active" : ""}><Icon name="globe"/>Agencies</NavLink>}
          {sources && <NavLink to="/sourcing" className={({ isActive }) => isActive ? "active" : ""}><Icon name="search"/>Sourcing</NavLink>}
          <NavLink to="/referrals" className={({ isActive }) => isActive ? "active" : ""}><Icon name="referral"/>Referrals</NavLink>
          {onATeam && <NavLink to="/reports" className={({ isActive }) => isActive ? "active" : ""}><Icon name="chart"/>Reports</NavLink>}
          {canReview && <NavLink to="/ai-reviews" className={({ isActive }) => isActive ? "active" : ""}><Icon name="shield"/>AI reviews</NavLink>}
          {/* Everyone connects their own calendar here; administrators also set up the rest. */}
          <span className="nav-caption">Manage</span>
          <NavLink to="/integrations" className={({ isActive }) => isActive ? "active" : ""}><Icon name="plug"/>Integrations</NavLink>
          {canAdminister && <><NavLink to="/settings" className={({ isActive }) => isActive ? "active" : ""}><Icon name="settings"/>Settings & team</NavLink><NavLink to="/privacy" className={({ isActive }) => isActive ? "active" : ""}><Icon name="shield"/>Privacy</NavLink></>}
        </nav>
        <PinnedViews sidebar />
        <div className="sidebar-bottom">{onATeam && <div className="sidebar-tip"><Icon name="search" size={16}/><strong>A quicker way to find people</strong><p>Search names, skills or companies from one place.</p><Link to="/candidates">Find a candidate <Icon name="arrow" size={16}/></Link></div>}
          <div className="account-menu"><Avatar name={identity.full_name || identity.email}/><Link to="/account" className="account-copy" title={identity.full_name || identity.email}><strong>{identity.full_name || identity.email}</strong>{" "}<span>{identity.role === "owner" ? "Owner" : roleLabel(identity.role)}<span className="sr-only">, your account</span></span></Link><button type="button" className="icon-button" aria-label="Sign out" onClick={() => void signOut().catch(() => setSignOutError("Could not sign out. Please try again."))}><Icon name="logout" size={16}/></button></div>
          {signOutError && <p className="error" role="alert">{signOutError}</p>}
        </div>
      </aside>
      <div className="workspace-main">
        <header className="workspace-top"><div className="top-breadcrumb"><button ref={menuButton} className="icon-button mobile-menu" aria-label={menuOpen ? "Close navigation" : "Open navigation"} aria-expanded={menuOpen} aria-controls="workspace-navigation" onClick={() => setMenuOpen(v => !v)}><Icon name="menu"/></button><span>Workspace</span><Icon name="chevron" size={16}/><strong>{section}</strong></div><WorkspaceFinder role={identity.role}/></header>
      <main id="main-content" tabIndex={-1}>
        <DemoBanner />
        {/* Inside the shell, so the menu stays put while a page loads. */}
        <Suspense fallback={<LoadingState />}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/jobs" element={<JobList />} />
          <Route path="/jobs/new" element={canCreate ? <NewJob /> : notFor("Creating jobs is for recruiters",
            "Recruiters and administrators open new jobs. You can see the jobs you're part of under Jobs.",
            "/jobs", "Go to Jobs")} />
          <Route path="/jobs/templates" element={canCreate ? <JobTemplatesPage /> : notFor("Job templates are for recruiters",
            "Recruiters and administrators keep the templates new jobs start from. You can see the jobs you're part of under Jobs.",
            "/jobs", "Go to Jobs")} />
          <Route path="/jobs/:jobId" element={<JobPage tab="pipeline" />} />
          <Route path="/jobs/:jobId/applications" element={<JobPage tab="applications" />} />
          <Route path="/jobs/:jobId/health" element={<JobPage tab="health" />} />
          <Route path="/jobs/:jobId/rediscover" element={<JobPage tab="rediscover" />} />
          <Route path="/jobs/:jobId/settings" element={<JobPage tab="settings" />} />
          {/* The board had this URL before requisition management existed. */}
          <Route path="/jobs/:jobId/board" element={<BoardRoute />} />
          <Route path="/candidates" element={<Search />} />
          <Route path="/candidates/new" element={canCreate ? <NewCandidatePage /> : addingPeople} />
          <Route path="/candidates/duplicates" element={canAdminister ? <DuplicatesPage /> : notFor("Duplicates are reviewed by administrators",
            "Owners and administrators merge records that belong to one person. You can search everyone you work with under Candidates.",
            "/candidates", "Go to Candidates")} />
          <Route path="/candidates/import" element={canCreate ? <ImportCandidates /> : addingPeople} />
          <Route path="/talent-pools" element={canManagePools ? <TalentPoolsPage /> : recruitersOnly} />
          <Route path="/talent-pools/:poolId" element={canManagePools ? <TalentPoolsPage /> : recruitersOnly} />
          <Route path="/outreach" element={canManagePools ? <OutreachPage /> : recruitersOnly} />
          <Route path="/agencies" element={canManagePools ? <AgenciesPage /> : notFor("Agencies are kept by recruiters",
            "Recruiters and administrators decide which agencies work on which roles. People an agency sent you appear under Candidates like anyone else.",
            "/candidates", "Go to Candidates")} />
          <Route path="/reports" element={<Reports />} />
          <Route path="/referrals" element={<ReferralsPage canReview={canReview} />} />
          <Route path="/sourcing" element={<SourcingPage />} />
          <Route path="/interviews" element={<InterviewsPage />} />
          <Route path="/interviews/load" element={<InterviewerLoadPage />} />
          <Route path="/onboarding" element={<OnboardingPage />} />
          <Route path="/inbox" element={readsInbox ? <InboxPage /> : recruitersOnly} />
          <Route path="/applications/:applicationId/debrief" element={<DebriefPage />} />
          <Route path="/interviews/:interviewId/notes" element={<InterviewNotesPage />} />
          <Route path="/ai-reviews" element={<AiReviews />} />
          <Route path="/privacy" element={canAdminister ? <PrivacyPage /> : notFor("Privacy requests are handled by administrators",
            "Owners and administrators answer data requests and set how long records are kept.",
            "/candidates", "Go to Candidates")} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/settings/:section" element={<SettingsPage />} />
          <Route path="/integrations" element={<IntegrationsPage />} />
          <Route path="/integrations/:section" element={<IntegrationsPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="/candidates/:candidateId" element={<CandidateRoute />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
      </main>
      <footer className="workspace-footer"><span>openATS</span><SourceCodeLink /></footer>
      </div>
    </div>
  );
}

export function App() {
  // The careers routes sit outside the session gate on purpose. A candidate has
  // no account and must never be shown a sign-in form. So does a scheduling link.
  return (
    <BrowserRouter>
      <Suspense fallback={<LoadingState />}>
      <Routes>
        <Route path="/careers/:slug" element={<CareersList />} />
        <Route path="/accept-invitation" element={<AccountSetup mode="invitation" />} />
        <Route path="/forgot-password" element={<AccountSetup mode="forgot" />} />
        <Route path="/reset-password" element={<AccountSetup mode="reset" />} />
        <Route path="/careers/:slug/jobs/:jobId" element={<CareersJobPage />} />
        <Route path="/schedule/:token" element={<SchedulePage />} />
        <Route path="/reference/:token" element={<ReferencePage />} />
        <Route path="/assignment/:token" element={<AssignmentPage />} />
        <Route path="/survey/:token" element={<SurveyPage />} />
        <Route path="/outreach/stop/:token" element={<OutreachStopPage />} />
        <Route path="/offer/sign" element={<OfferSigningPage />} />
        <Route path="/careers/:slug/portal" element={<PortalSignIn />} />
        <Route path="/careers/:slug/alerts/confirm" element={<JobAlertConfirmPage />} />
        <Route path="/careers/:slug/alerts" element={<JobAlertManagePage />} />
        <Route path="/portal/sign-in" element={<PortalLinkExchange />} />
        <Route path="/portal" element={<PortalHome />} />
        <Route path="/agency/sign-in" element={<AgencyLinkExchange />} />
        <Route path="/agency/:slug" element={<AgencySignIn />} />
        <Route path="/agency" element={<AgencyHome />} />
        <Route path="*" element={<Internal />} />
      </Routes>
      </Suspense>
    </BrowserRouter>
  );
}

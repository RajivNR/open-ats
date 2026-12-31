import { Link } from "react-router";
import { Icon, type IconName } from "./ui";

type RolePanel = {
  label: string;
  title: string;
  description: string;
  icon: IconName;
  actions: { label: string; to: string; icon: IconName }[];
};

const PANELS: Record<string, RolePanel> = {
  owner: {
    label: "Organization owner", title: "Organization owner workspace", description: "Manage access and hiring operations within this organization.", icon: "shield",
    actions: [{ label: "Organization & team", to: "/settings", icon: "settings" }, { label: "Review reports", to: "/reports", icon: "chart" }],
  },
  admin: {
    label: "Admin", title: "Admin panel", description: "Keep the hiring workspace configured, secure, and ready for the team.", icon: "settings",
    actions: [{ label: "Settings & team", to: "/settings", icon: "settings" }, { label: "Review reports", to: "/reports", icon: "chart" }],
  },
  recruiter: {
    label: "Recruiter", title: "Recruiter panel", description: "Build strong pipelines and keep every candidate conversation moving.", icon: "people",
    // "Create a job" is already the page's main button, so it is not repeated here.
    actions: [{ label: "Add a candidate", to: "/candidates/new", icon: "people" }, { label: "Open pipelines", to: "/jobs", icon: "jobs" }],
  },
  hiring_manager: {
    label: "Hiring Manager", title: "Hiring Manager panel", description: "Focus on the candidates and decisions for the roles you own.", icon: "jobs",
    actions: [{ label: "Review pipelines", to: "/jobs", icon: "jobs" }, { label: "Browse candidates", to: "/candidates", icon: "people" }],
  },
  interviewer: {
    label: "Interviewer", title: "Interviewer panel", description: "Prepare for assigned interviews and leave structured, useful feedback.", icon: "calendar",
    actions: [{ label: "My interviews", to: "/interviews?who=mine", icon: "calendar" }, { label: "Feedback I owe", to: "/interviews?view=feedback", icon: "check" }],
  },
  limited: {
    label: "Employee", title: "Help us hire", description: "See the roles that are open and refer people you would like to work with.", icon: "referral",
    actions: [{ label: "Open roles", to: "/referrals?tab=roles", icon: "jobs" }, { label: "My referrals", to: "/referrals", icon: "referral" }],
  },
};

export function roleLabel(role: string): string {
  return PANELS[role]?.label ?? role.replace(/_/g, " ");
}

// One slim row on the overview: which hat you are wearing, and where to start.
export function RoleWorkspacePanel({ role }: { role: string }) {
  const panel = PANELS[role] ?? PANELS.limited!;
  return <section className={`role-strip role-${role}`} aria-labelledby="role-panel-title">
    <span className="role-strip-icon"><Icon name={panel.icon} size={20}/></span>
    <div className="role-strip-copy"><h2 id="role-panel-title">{panel.title}</h2><p>{panel.description}</p></div>
    <div className="role-strip-actions">{panel.actions.map(action => <Link key={action.label} className="button secondary" to={action.to}><Icon name={action.icon} size={16}/>{action.label}</Link>)}</div>
  </section>;
}

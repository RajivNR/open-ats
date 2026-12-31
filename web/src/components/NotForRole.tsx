import { Link } from "react-router";
import { roleLabel } from "./RoleWorkspacePanel";
import { EmptyState } from "./ui";

/**
 * A page this person's role does not use. Rather than a blank page, a silent
 * bounce to the Overview, or a form that is refused only once it is filled in,
 * say whose page it is and offer the nearest thing they can do.
 */
export function NotForRole({ role, title, description, to, action }: {
  role: string;
  title: string;
  description: string;
  to: string;
  action: string;
}) {
  return <div className="page narrow">
    <section className="card not-for-role">
      <EmptyState icon="shield" title={title}
        description={`${description} You're signed in as ${article(roleLabel(role))}; an owner or administrator can change that under Settings & team.`}>
        <div className="not-for-role-actions">
          <Link className="button" to={to}>{action}</Link>
          <Link className="button secondary" to="/">Back to Overview</Link>
        </div>
      </EmptyState>
    </section>
  </div>;
}

function article(label: string): string {
  const word = label.toLowerCase();
  return `${/^[aeiou]/.test(word) ? "an" : "a"} ${word}`;
}

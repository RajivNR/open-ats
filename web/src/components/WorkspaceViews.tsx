import { Icon } from "./ui";
import { useState } from "react";
import { Link, useLocation } from "react-router";
import { useWorkspacePreference } from "../workspacePreferences";

type PinnedView = { name: string; href: string; scope: string };
const validViews = (value: unknown): value is PinnedView[] => Array.isArray(value) && value.length <= 50 && value.every(item =>
  item && typeof item.name === "string" && typeof item.scope === "string" && typeof item.href === "string"
  && /^\/(?:jobs|candidates)(?:[/?]|$)/.test(item.href));
export function usePinnedViews() {
  return useWorkspacePreference<PinnedView[]>("pinned-views", [], validViews);
}

/** Pinning only saves a route; the destination enforces its usual permissions. */
export function SavedWorkspaceViews({ scope }: { scope: string }) {
  const location = useLocation();
  const [views, setViews] = usePinnedViews();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const current = views.filter(view => view.scope === scope);
  return <section className="workspace-views" aria-label="Saved workspace views">
    {current.map(view => <span className="workspace-view" key={view.href}>
      <Link to={view.href}>{view.name}</Link>
      <button type="button" className="icon-button" aria-label={`Unpin ${view.name}`} onClick={() => setViews(views.filter(v => v.href !== view.href))}><Icon name="close" size={16}/></button>
    </span>)}
    {!naming && <button type="button" className="link pin-view-button" disabled={views.length >= 50} title="Keep this filter one click away. Saved for you in this browser." onClick={() => setNaming(true)}><Icon name="plus" size={16}/>Pin this view</button>}
    {naming && <form className="pin-view-form" onSubmit={event => {
      event.preventDefault();
      const href = location.pathname + location.search;
      setViews([...views.filter(v => v.href !== href), { name: name.trim(), href, scope }]);
      setNaming(false); setName("");
    }}>
      <label>View name<input autoFocus maxLength={60} value={name} onChange={event => setName(event.target.value)} /></label>
      <button type="submit" disabled={!name.trim()}>Pin view</button>
      <button type="button" className="link" onClick={() => setNaming(false)}>Cancel</button>
      <span className="workspace-view-note">Saved for you in this browser.</span>
    </form>}
  </section>;
}

export function PinnedViews({ sidebar = false }: { sidebar?: boolean }) {
  const [views] = usePinnedViews();
  if (!views.length) return null;
  return <nav className={sidebar ? "pinned-navigation" : "pinned-overview"} aria-label="Pinned views">
    {sidebar ? <span className="nav-caption">PINNED VIEWS</span> : <h2>Your pinned views</h2>}
    {views.map(view => <Link key={view.href} to={view.href} title={view.name}>{view.name}</Link>)}
  </nav>;
}

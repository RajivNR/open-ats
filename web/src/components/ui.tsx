import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useFrameThrottled } from "../timing";

export type IconName = "home" | "jobs" | "people" | "chart" | "settings" | "search" | "plus" | "arrow" | "back" | "check" | "clock" | "mail" | "calendar" | "upload" | "download" | "file" | "menu" | "close" | "logout" | "chevron" | "chevron-down" | "globe" | "shield" | "eye" | "referral" | "bookmark" | "plug" | "code" | "message" | "external" | "warning" | "play" | "video" | "send" | "starter";
const paths: Record<IconName, ReactNode> = {
  home: <><path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/><path d="M9 21v-8h6v8"/></>,
  jobs: <><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V4h8v3M3 12a23 23 0 0 0 18 0M10 12v3h4v-3"/></>,
  people: <><circle cx="9" cy="8" r="3"/><path d="M3 21v-3a6 6 0 0 1 12 0v3M16 5a3 3 0 0 1 0 6m2 4a5 5 0 0 1 3 5"/></>,
  chart: <><path d="M4 3v18h17M8 16v-4m5 4V8m5 8V5"/></>,
  settings: <><path d="m10 3-1 3-3 1-3 3 2 2-1 4 3 2 3-1 3 3 3-2 1-3 3-1v-4l-3-1-1-3-3-2Z"/><circle cx="12" cy="12" r="3"/></>,
  search: <><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></>,
  plus: <path d="M12 5v14M5 12h14"/>,
  arrow: <path d="M4 12h16m-6-6 6 6-6 6"/>,
  back: <path d="M20 12H4m6-6-6 6 6 6"/>,
  check: <path d="m5 12 4 4L19 6"/>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  mail: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 6 9 7 9-7"/></>,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18m-14 4h2m3 0h2m3 0h1m-11 3h2m3 0h2"/></>,
  upload: <><path d="M12 16V3m-5 5 5-5 5 5M4 15v6h16v-6"/></>,
  download: <><path d="M12 3v13m-5-5 5 5 5-5M4 15v6h16v-6"/></>,
  file: <><path d="M14 3H5v18h14V8Zm0 0v5h5M8 12h8m-8 4h6"/></>,
  menu: <path d="M4 6h16M4 12h16M4 18h16"/>,
  close: <path d="m6 6 12 12M6 18 18 6"/>,
  logout: <><path d="M10 4H4v16h6m4-12 4 4-4 4m-5-4h12"/></>,
  chevron: <path d="m9 5 7 7-7 7"/>,
  "chevron-down": <path d="m5 9 7 7 7-7"/>,
  globe: <><circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/></>,
  shield: <><path d="m12 3 8 3v6c0 4-4 7-8 9-4-2-8-5-8-9V6Z"/><path d="m8 12 3 3 5-6"/></>,
  eye: <><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></>,
  referral: <><circle cx="9" cy="8" r="3"/><path d="M3 21v-3a6 6 0 0 1 10-4.5M18 14v6m-3-3h6"/></>,
  bookmark: <path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1Z"/>,
  plug: <path d="M9 3v5m6-5v5M6 8h12v3a6 6 0 0 1-12 0Zm6 9v4"/>,
  code: <path d="m8 7-5 5 5 5m8-10 5 5-5 5M14 4l-4 16"/>,
  message: <><path d="M4 5h16v11H10l-5 4v-4H4Z"/><path d="M8 9h8M8 12h5"/></>,
  external: <><path d="M14 3h7v7m0-7L10 14M10 3H3v18h18v-7"/></>,
  warning: <><path d="m12 3 10 18H2Z"/><path d="M12 9v5m0 3h.01"/></>,
  play: <path d="m8 4 12 8-12 8Z"/>,
  video: <><rect x="2" y="6" width="14" height="12" rx="2"/><path d="m16 10 6-3.5v11L16 14"/></>,
  send: <><path d="m21 3-7 18-3.5-7.5L3 10Z"/><path d="M21 3 10.5 13.5"/></>,
  starter: <><circle cx="9" cy="8" r="3"/><path d="M3 21v-3a6 6 0 0 1 10-4.5"/><path d="m15 18 2 2 4-4.5"/></>,
};
/** 16px for inline actions, 20px for navigation, 24px for empty states. Label the containing control. */
export function Icon({ name, size = 20 }: { name: IconName; size?: 16 | 20 | 24 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false" className="icon" data-icon={name}>{paths[name]}</svg>;
}
export function BrandLockup() {
  return <><img className="brand-mark" src="/ats-mark.svg" width="32" height="32" alt="" aria-hidden="true"/><span className="brand-wordmark">open<strong>ATS</strong></span></>;
}
export function Avatar({ name, large = false }: { name: string; large?: boolean }) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join("").toUpperCase();
  const tone = Array.from(name).reduce((sum, letter) => sum + letter.charCodeAt(0), 0) % 4;
  return <span aria-hidden="true" className={`avatar avatar-${tone}${large ? " avatar-large" : ""}`}>{initials || "?"}</span>;
}
export function PageHeading({ title, description, actions }: { eyebrow?: string; title: string; description?: string; actions?: ReactNode }) {
  return <header className="page-heading"><div><h1>{title}</h1>{description && <p className="page-description">{description}</p>}</div>{actions && <div className="heading-actions">{actions}</div>}</header>;
}
export function EmptyState({ icon = "search", title, description, children }: { icon?: IconName; title: string; description: string; children?: ReactNode }) {
  return <div className="empty-state"><span className="empty-icon"><Icon name={icon} size={24}/></span><h2>{title}</h2><p>{description}</p>{children}</div>;
}
export function LoadingState({ label = "Loading your workspace…" }: { label?: string }) {
  return <div className="loading-state" role="status"><span className="spinner"/>{label}</div>;
}
/**
 * The shape of what is coming, while it comes.
 *
 * A spinner says only "wait". A skeleton says what is about to be there, and
 * because it occupies the same room as the real thing, the page does not jump
 * when it arrives -- which is the actual complaint about a spinner on a list:
 * not the waiting, the lurch at the end of it.
 *
 * Use it where the shape is known before the data (a list of rows, a table, a
 * grid of cards). Keep `LoadingState` for a wait with no shape to promise: a
 * dialog saving, a one-line lookup, a whole page bootstrapping.
 *
 * `label` is what a screen reader hears; the blocks themselves are hidden from
 * it, since "rectangle rectangle rectangle" helps nobody. The shimmer is
 * declared only under `prefers-reduced-motion: no-preference`, so it is not
 * merely slowed for people who asked for less movement -- it is absent.
 */
export function Skeleton({ label, shape = "rows", count = 3 }: {
  label: string;
  shape?: "rows" | "cards" | "table" | "text" | "columns";
  count?: number;
}) {
  return <div className={`skeleton skeleton-${shape}`} role="status">
    <span className="sr-only">{label}</span>
    {Array.from({ length: count }, (_, index) => <span key={index} className="skeleton-block" aria-hidden="true"/>)}
  </div>;
}
export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return <div className="error-state" role="alert"><strong>Something didn’t load</strong><p>{message}</p>{onRetry && <button className="secondary" onClick={onRetry}>Try again</button>}</div>;
}
export function StatusBadge({ value }: { value: string }) {
  const labels: Record<string, string> = { pending_approval: "Awaiting approval", on_hold: "On hold", unscheduled: "Not scheduled", no_show: "No-show", held: "Held", in_progress: "In progress" };
  return <span className={`status-badge status-${value}`}><span className="status-dot"/><span className="status-label">{labels[value] ?? value.replace(/_/g, " ")}</span></span>;
}
/** A "More" button that opens a short list of less-used actions; closes on an outside click or Escape. */
export function MoreMenu({ label = "More", children }: { label?: string; children: ReactNode }) {
  const menu = useRef<HTMLDetailsElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const position = useCallback(() => {
    const element = menu.current;
    const list = panel.current;
    if (!element?.open || !list) return;
    const anchor = element.querySelector("summary")!.getBoundingClientRect();
    const viewport = window.visualViewport;
    const left = viewport?.offsetLeft ?? 0;
    const top = viewport?.offsetTop ?? 0;
    const width = viewport?.width ?? window.innerWidth;
    const height = viewport?.height ?? window.innerHeight;
    const gap = 8;
    list.style.maxWidth = `${Math.max(0, width - gap * 2)}px`;
    // Prefer below; flip above when that leaves more room for the actions.
    const below = top + height - anchor.bottom - gap * 2;
    const above = anchor.top - top - gap * 2;
    const upwards = list.scrollHeight > below && above > below;
    list.style.maxHeight = `${Math.max(0, upwards ? above : below)}px`;
    const bounds = list.getBoundingClientRect();
    list.style.left = `${Math.max(left + gap, Math.min(anchor.right - bounds.width, left + width - bounds.width - gap))}px`;
    list.style.top = `${upwards ? Math.max(top + gap, anchor.top - bounds.height - gap) : Math.max(top + gap, anchor.bottom + gap)}px`;
  }, []);
  /**
   * Following a scroll, once per frame.
   *
   * The scroll listener is a capturing one, so it hears every scrolling
   * container on the page, and each call measures the panel and then moves it
   * -- reading layout after writing it, which forces the browser to settle the
   * page again. Several of those inside one frame all but the last are thrown
   * away before anyone sees them.
   */
  const reposition = useFrameThrottled(position);
  useEffect(() => {
    const element = menu.current;
    const list = panel.current;
    if (!element || !list) return;
    // The top layer escapes scrolling tables and clipped workspace canvases.
    // Keep native details/summary semantics and normal Tab order for mixed
    // content such as the column picker; this is not an ARIA action menu.
    const topLayer = typeof list.showPopover === "function";
    if (topLayer) list.setAttribute("popover", "manual");
    function toggle() {
      if (element!.open) {
        if (topLayer && !list!.matches(":popover-open")) list!.showPopover();
        position();
      } else if (topLayer && list!.matches(":popover-open")) list!.hidePopover();
    }
    const close = (event: Event) => {
      if (!element!.open) return;
      if (event instanceof KeyboardEvent) {
        if (event.key !== "Escape") return;
        event.preventDefault();
        element!.open = false;
        element!.querySelector("summary")?.focus();
      } else if (!element!.contains(event.target as Node)) element!.open = false;
    };
    const focusOut = (event: FocusEvent) => {
      if (event.relatedTarget instanceof Node && !element.contains(event.relatedTarget)) element.open = false;
    };
    element.addEventListener("toggle", toggle);
    element.addEventListener("focusout", focusOut);
    document.addEventListener("click", close);
    document.addEventListener("keydown", close);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    window.visualViewport?.addEventListener("resize", reposition);
    return () => {
      element.removeEventListener("toggle", toggle);
      element.removeEventListener("focusout", focusOut);
      document.removeEventListener("click", close);
      document.removeEventListener("keydown", close);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      window.visualViewport?.removeEventListener("resize", reposition);
    };
  }, [position, reposition]);
  return <details className="more-menu" ref={menu}><summary className="button secondary">{label}<Icon name="chevron-down" size={16}/></summary>
    <div ref={panel} className="more-menu-list" onClick={event => { if ((event.target as HTMLElement).closest("[data-closes-menu]") && menu.current) { menu.current.open = false; menu.current.querySelector("summary")?.focus(); } }}>{children}</div>
  </details>;
}
/** "Remove", then an inline "Confirm remove" / "Keep": no browser dialog, and no removal on a single stray click. */
export function ConfirmRemove({ what, busy = false, onConfirm }: { what: string; busy?: boolean; onConfirm: () => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking) return <button type="button" className="link" aria-label={`Remove ${what}`} onClick={() => setAsking(true)}>Remove</button>;
  return <span className="confirm-inline" role="group" aria-label={`Remove ${what}?`}>
    <button type="button" className="link danger-link" disabled={busy} autoFocus onClick={() => { setAsking(false); onConfirm(); }}>Confirm remove</button>
    <button type="button" className="link" onClick={() => setAsking(false)}>Keep</button>
  </span>;
}

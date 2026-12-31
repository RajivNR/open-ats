/**
 * The careers site's look and content: the frame every careers page sits in,
 * the header image and headline, the sections an administrator writes, and
 * the footer. Drawn the same way for candidates and for the preview in
 * Settings, so what an administrator sees there is what candidates get.
 */

import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router";
import type { CareersOrganization, CareersSection, CareersSite } from "../api/client";
import { FormattedText } from "../formatting";
import { safeHref } from "../safeHref";
import { SourceCodeLink } from "./SourceCodeLink";

/**
 * Fonts already on the visitor's device. A web font service would learn who
 * is looking at the jobs, so none is used; each stack falls back gracefully.
 */
export const CAREERS_FONTS = [
  { value: "system", label: "Clean sans-serif", stack: '"Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, "Helvetica Neue", sans-serif' },
  { value: "serif", label: "Classic serif", stack: 'Charter, "Bitstream Charter", "Sitka Text", Cambria, Georgia, serif' },
  { value: "humanist", label: "Friendly humanist", stack: 'Seravek, "Gill Sans Nova", Ubuntu, Calibri, "DejaVu Sans", source-sans-pro, sans-serif' },
  { value: "geometric", label: "Geometric", stack: 'Avenir, Montserrat, Corbel, "URW Gothic", source-sans-pro, sans-serif' },
  { value: "rounded", label: "Rounded", stack: 'ui-rounded, "Hiragino Maru Gothic ProN", Quicksand, Comfortaa, Manjari, "Arial Rounded MT", "Arial Rounded MT Bold", Calibri, source-sans-pro, sans-serif' },
] as const;

export const SOCIAL_LABELS: Record<string, string> = {
  linkedin: "LinkedIn",
  x: "X",
  instagram: "Instagram",
  facebook: "Facebook",
  youtube: "YouTube",
  tiktok: "TikTok",
  github: "GitHub",
  glassdoor: "Glassdoor",
};

// The dark theme's page colour; see .careers-page[data-theme=dark].
const DARK_PAGE = "#10161d";
const HEX = /^#[0-9a-f]{6}$/i;

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const channel = parseInt(hex.slice(i, i + 2), 16) / 255;
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

export function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light! + 0.05) / (dark! + 0.05);
}

type Styled = Pick<CareersOrganization, "brand_color"> & { site?: Partial<Pick<CareersSite, "accent_color" | "font">> | null };

/**
 * The organization's colours and font, used only where they stay readable.
 * Buttons and links take the brand colour when white text on it (and it on
 * white) passes WCAG AA. On the dark theme, links take it only when it is
 * readable on the dark page. A pale brand colour still colours the header
 * line, and the accent colour is decoration only: rules, quote marks, bands.
 */
export function brandStyle(org: Styled | null): CSSProperties | undefined {
  const style: Record<string, string> = {};
  const color = org?.brand_color;
  if (color && HEX.test(color)) {
    style["--brand"] = color;
    if (contrast("#ffffff", color) >= 4.5) Object.assign(style, { "--accent": color, "--accent-strong": color });
    if (contrast(color, DARK_PAGE) >= 4.5) style["--link-dark"] = color;
  }
  const accent = org?.site?.accent_color;
  if (accent && HEX.test(accent)) style["--highlight"] = accent;
  const font = CAREERS_FONTS.find((option) => option.value === org?.site?.font);
  if (font && font.value !== "system") style["--careers-font"] = font.stack;
  return Object.keys(style).length ? (style as CSSProperties) : undefined;
}

/** "auto" follows the visitor's device; the page only ever draws light or dark. */
function darkQuery(): MediaQueryList | null {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-color-scheme: dark)")
    : null;
}

export function useResolvedTheme(theme: string | undefined): "light" | "dark" {
  const [prefersDark, setPrefersDark] = useState(() => !!darkQuery()?.matches);
  useEffect(() => {
    const query = darkQuery();
    if (!query || theme !== "auto") return;
    setPrefersDark(query.matches);
    const listen = (event: MediaQueryListEvent) => setPrefersDark(event.matches);
    query.addEventListener?.("change", listen);
    return () => query.removeEventListener?.("change", listen);
  }, [theme]);
  if (theme === "dark") return "dark";
  if (theme === "auto" && prefersDark) return "dark";
  return "light";
}

/** The organization's name and logo at the top of every careers page. */
export function CareersHeader({ org, to }: { org: CareersOrganization | null; to?: string }) {
  if (!org) return <div className="careers-brand" aria-hidden="true" />;
  const mark = org.logo_url
    ? <img className="careers-logo" src={org.logo_url} alt={`${org.name} logo`} referrerPolicy="no-referrer" />
    : <span className="careers-mark" aria-hidden="true">{org.name.slice(0, 1).toUpperCase()}</span>;
  const content = <>{mark}<span className="careers-brand-name">{org.name}</span></>;
  return <header className="careers-brand">{to ? <Link to={to}>{content}</Link> : content}</header>;
}

/** Every careers page: the organization's theme, font, header and footer around its content. */
export function CareersPage({ org, to, className, navigation, preview = false, children }: {
  org: CareersOrganization | null;
  to?: string;
  className?: string;
  navigation?: ReactNode;
  /** Drawn inside the workspace (Settings), which already has the page's one <main>. */
  preview?: boolean;
  children: ReactNode;
}) {
  const site = org?.site;
  const theme = useResolvedTheme(site?.theme);
  return (
    <div className="careers-page" data-theme={theme} data-font={site?.font ?? "system"}
      data-buttons={site?.button_shape ?? "rounded"} style={brandStyle(org)}>
      <div className={`careers careers-wide branded${className ? ` ${className}` : ""}`}>
        <div className="careers-site-header"><CareersHeader org={org} to={to} />{navigation}</div>
        {preview ? <div className="careers-main">{children}</div>
          : <main id="main-content" className="careers-main" tabIndex={-1}>{children}</main>}
        {org && <CareersFooter org={org} />}
        <p className="source-offer">Runs on openATS. <SourceCodeLink /></p>
      </div>
    </div>
  );
}

/** The top of the jobs page: a banner, the headline and the introduction. */
export function CareersHero({ org, children }: { org: CareersOrganization; children?: ReactNode }) {
  const site = org.site;
  const rolesComeLater = (site?.sections ?? []).some((section, index) => section.kind === "jobs" && index > 0);
  return (
    <div className={`careers-hero${site?.hero_image_url ? " has-image" : ""}`}>
      <div className="careers-hero-copy">
        <h1>{site?.headline || `Roles at ${org.name}`}</h1>
        {org.careers_intro && <p className="careers-intro">{org.careers_intro}</p>}
        {rolesComeLater && <a className="button careers-hero-action" href="#roles">See open roles</a>}
        {children}
      </div>
      {site?.hero_image_url && <img className="careers-hero-image" src={site.hero_image_url} alt="" />}
    </div>
  );
}

/**
 * The sections in the administrator's order, with the open roles where they
 * put them. Without a place chosen, the roles come first. First, they need no
 * heading of their own: the page's headline already introduces them.
 */
export function CareersContent({ site, roles }: { site: CareersSite | undefined; roles: ReactNode }) {
  const sections = site?.sections ?? [];
  const placed = sections.some((section) => section.kind === "jobs");
  return (
    <>
      {!placed && <div id="roles" className="careers-roles">{roles}</div>}
      {sections.map((section, index) => section.kind === "jobs" && index === 0
        ? <div key={index} id="roles" className="careers-roles">{roles}</div>
        : section.kind === "jobs"
        ? (
          <section key={index} id="roles" className="careers-roles careers-section" aria-labelledby={`careers-section-${index}`}>
            <h2 id={`careers-section-${index}`}>{section.title}</h2>
            {roles}
          </section>
        )
        : <CareersSectionView key={index} id={`careers-section-${index}`} section={section} />)}
    </>
  );
}

function Portrait({ url, name }: { url?: string | null; name: string }) {
  if (url) return <img className="careers-portrait" src={url} alt="" />;
  return <span className="careers-portrait careers-portrait-initial" aria-hidden="true">{(name || "?").slice(0, 1).toUpperCase()}</span>;
}

export function CareersSectionView({ section, id }: { section: CareersSection; id: string }) {
  const items = section.items ?? [];
  return (
    <section className={`careers-section careers-section-${section.kind}`} aria-labelledby={id}>
      <h2 id={id}>{section.title}</h2>
      {section.body_md && <FormattedText text={section.body_md} className="job-body careers-section-body" />}
      {(section.kind === "benefits" || section.kind === "values") && (
        <ul className="careers-cards">
          {items.map((item, index) => (
            <li key={index}><strong>{item.heading}</strong>{item.body && <p>{item.body}</p>}</li>
          ))}
        </ul>
      )}
      {section.kind === "team" && (
        <ul className="careers-people">
          {items.map((item, index) => (
            <li key={index}>
              <Portrait url={item.image_url} name={item.heading} />
              <strong>{item.heading}</strong>
              {item.subheading && <span className="muted">{item.subheading}</span>}
              {item.body && <p>{item.body}</p>}
            </li>
          ))}
        </ul>
      )}
      {section.kind === "testimonials" && (
        <div className="careers-quotes">
          {items.map((item, index) => (
            <figure key={index}>
              <blockquote>{item.body}</blockquote>
              {item.heading && (
                <figcaption>
                  <Portrait url={item.image_url} name={item.heading} />
                  <span><strong>{item.heading}</strong>{item.subheading && <span className="muted">{item.subheading}</span>}</span>
                </figcaption>
              )}
            </figure>
          ))}
        </div>
      )}
      {section.kind === "faq" && (
        <div className="careers-faq">
          {items.map((item, index) => (
            <details key={index}>
              <summary>{item.heading}</summary>
              <p>{item.body}</p>
            </details>
          ))}
        </div>
      )}
    </section>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** Where else to find the organization, and what it wants every visitor to read. */
export function CareersFooter({ org }: { org: CareersOrganization }) {
  const site = org.site;
  const links = [
    ...(site?.website_url ? [{ label: hostOf(site.website_url), url: site.website_url }] : []),
    ...(site?.social_links ?? []).map((link) => ({ label: SOCIAL_LABELS[link.kind] ?? link.kind, url: link.url })),
  ];
  if (!site?.footer_text && links.length === 0) return null;
  return (
    <footer className="careers-footer">
      <div>
        <strong>{org.name}</strong>
        {site?.footer_text && <p className="muted">{site.footer_text}</p>}
      </div>
      {links.length > 0 && (
        <nav aria-label={`${org.name} elsewhere`}>
          <ul>
            {links.map((link) => (
              <li key={link.url}><a href={safeHref(link.url)} target="_blank" rel="noopener noreferrer">{link.label}</a></li>
            ))}
          </ul>
        </nav>
      )}
    </footer>
  );
}

/**
 * A page a candidate, referee or person contacted opens from a link (scheduling,
 * a reference, the survey, the portal, offer signing): in the organization's own
 * careers look, at a reading width, rather than openATS's.
 */
export function BrandedPage({ brand, className, children }: {
  brand: CareersOrganization | null | undefined;
  className?: string;
  children: ReactNode;
}) {
  return <CareersPage org={brand ?? null} className={`careers-narrow${className ? ` ${className}` : ""}`}>{children}</CareersPage>;
}

/**
 * Settings → Careers site: how the public jobs page looks and what it says.
 *
 * Four tabs, one thing at a time: the header, the sections, the look, and the
 * links and search details. Every change shows in a live preview drawn by the
 * same components candidates see, and nothing reaches them until Save.
 */

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import {
  api,
  errorMessage,
  type CareersDesign,
  type CareersDesignInput,
  type CareersJob,
  type CareersOrganization,
  type CareersSectionInput,
} from "../api/client";
import { JobList } from "../pages/Careers";
import { CareersImageField, careersImageUrl, CareersUploadContext } from "./CareersImageField";
import { CareersSectionsEditor } from "./CareersSectionsEditor";
import { CareersStyleTemplates } from "./CareersStyleTemplates";
import { CAREERS_FONTS, CareersContent, CareersHero, CareersPage, SOCIAL_LABELS, contrast } from "./CareersSite";

type Tab = "header" | "sections" | "look" | "links";
const TABS: { id: Tab; label: string }[] = [
  { id: "header", label: "Header" },
  { id: "sections", label: "Sections" },
  { id: "look", label: "Look and feel" },
  { id: "links", label: "Links and search" },
];

type Draft = Omit<CareersDesignInput, "sections" | "social_links"> & {
  sections: CareersSectionInput[];
  social_links: Record<string, string>;
};

const HEX = /^#[0-9a-f]{6}$/i;
const HTTPS = /^https:\/\/\S+$/;

// Shown in the preview until the organization publishes a job of its own.
const SAMPLE_JOBS: CareersJob[] = [
  { job_id: "sample-1", title: "Senior Product Engineer", reference: "", employment_type: "full_time", is_remote: true, locations: [], department: "Engineering", salary_min: null, salary_max: null, salary_currency: null, salary_interval: null, published_at: new Date().toISOString() },
  { job_id: "sample-2", title: "Customer Success Lead", reference: "", employment_type: "full_time", is_remote: false, locations: [{ name: "London", city: "London", region: null, country_code: "GB" }], department: "Customer Success", salary_min: null, salary_max: null, salary_currency: null, salary_interval: null, published_at: new Date().toISOString() },
];

function toDraft(view: CareersDesign): Draft {
  const sections = view.sections.map((section) => ({ ...section, items: section.items ?? [] }));
  // The roles always have a place in the list, first unless moved.
  if (!sections.some((section) => section.kind === "jobs")) {
    sections.unshift({ kind: "jobs", title: "Open roles", body_md: null, items: [], is_visible: true });
  }
  return {
    careers_intro: view.careers_intro ?? "",
    brand_color: view.brand_color ?? "",
    logo_url: view.logo_url ?? "",
    headline: view.headline ?? "",
    logo_image_id: view.logo_image_id ?? null,
    hero_image_id: view.hero_image_id ?? null,
    share_image_id: view.share_image_id ?? null,
    accent_color: view.accent_color ?? "",
    font: view.font ?? "system",
    theme: view.theme ?? "light",
    button_shape: view.button_shape ?? "rounded",
    job_layout: view.job_layout ?? "cards",
    website_url: view.website_url ?? "",
    social_links: { ...(view.social_links ?? {}) } as Record<string, string>,
    footer_text: view.footer_text ?? "",
    meta_title: view.meta_title ?? "",
    meta_description: view.meta_description ?? "",
    custom_domain: view.custom_domain ?? "",
    sections,
  };
}

const blank = (value: string | null | undefined) => (value ?? "").trim() || null;

function toBody(draft: Draft): CareersDesignInput {
  return {
    ...draft,
    careers_intro: blank(draft.careers_intro),
    brand_color: blank(draft.brand_color),
    logo_url: blank(draft.logo_url),
    headline: blank(draft.headline),
    accent_color: blank(draft.accent_color),
    website_url: blank(draft.website_url),
    footer_text: blank(draft.footer_text),
    meta_title: blank(draft.meta_title),
    meta_description: blank(draft.meta_description),
    custom_domain: blank(draft.custom_domain),
    social_links: Object.fromEntries(
      Object.entries(draft.social_links).map(([kind, url]) => [kind, url.trim()]).filter(([, url]) => url),
    ),
    sections: draft.sections.map((section) => ({
      ...section,
      title: section.title.trim(),
      items: (section.items ?? []).map((item) => ({ ...item, heading: item.heading ?? "" })),
    })),
  };
}

/** The draft as a candidate would receive it, for the preview. */
function previewOrg(name: string, slug: string, draft: Draft): CareersOrganization {
  const hex = (value: string | null | undefined) => (value && HEX.test(value) ? value : null);
  const https = (value: string | null | undefined) => (value && HTTPS.test(value.trim()) ? value.trim() : null);
  return {
    name,
    slug,
    careers_intro: blank(draft.careers_intro),
    brand_color: hex(draft.brand_color),
    logo_url: careersImageUrl(draft.logo_image_id) ?? https(draft.logo_url),
    site: {
      headline: blank(draft.headline),
      hero_image_url: careersImageUrl(draft.hero_image_id),
      accent_color: hex(draft.accent_color),
      font: draft.font ?? "system",
      theme: draft.theme ?? "light",
      button_shape: draft.button_shape ?? "rounded",
      job_layout: draft.job_layout ?? "cards",
      website_url: https(draft.website_url),
      social_links: Object.keys(SOCIAL_LABELS)
        .filter((kind) => https(draft.social_links[kind]))
        .map((kind) => ({ kind, url: draft.social_links[kind]!.trim() })),
      footer_text: blank(draft.footer_text),
      meta_title: blank(draft.meta_title),
      sections: draft.sections
        .filter((section) => section.is_visible)
        .map((section) => ({
          kind: section.kind,
          title: section.title,
          body_md: blank(section.body_md),
          items: (section.items ?? [])
            .filter((item) => item.heading?.trim() || item.body?.trim())
            .map((item) => ({ heading: item.heading ?? "", subheading: blank(item.subheading), body: blank(item.body), image_url: careersImageUrl(item.image_id) })),
        })),
    },
  };
}

/** Pydantic prefixes a model's own message; the person only needs the message. */
function plain(message: string): string {
  return message.replace(/^Value error, /, "");
}

function CareersPreview({ org, jobs }: { org: CareersOrganization; jobs: CareersJob[] }) {
  return (
    // Inert: a click on a role in the preview must not leave the settings page.
    <div className="careers-preview-page" ref={(node) => node?.setAttribute("inert", "")}>
      <CareersPage org={org} preview>
        <CareersHero org={org} />
        <CareersContent site={org.site} roles={<JobList slug={org.slug} jobs={jobs} layout={org.site.job_layout} />} />
      </CareersPage>
    </div>
  );
}

function ColourField({ id, label, value, onChange, fallback, hint }: {
  id: string; label: string; value: string; onChange: (value: string) => void; fallback: string; hint: ReactNode;
}) {
  const problem = value && !HEX.test(value) ? "Use a color like #1a7f5a." : "";
  return (
    <div>
      <label htmlFor={id}>{label}</label>
      <div className="color-field">
        <input type="color" aria-label={`Pick the ${label.toLowerCase().replace(/ \(optional\)$/, "")}`} value={HEX.test(value) ? value : fallback}
          onChange={(event) => onChange(event.target.value)} />
        <input id={id} placeholder={fallback} value={value} aria-invalid={!!problem}
          onChange={(event) => onChange(event.target.value.trim())} />
      </div>
      {problem && <p className="error">{problem}</p>}
      <p className="hint">{hint}</p>
    </div>
  );
}

function Choice<T extends string>({ legend, name, value, options, onChange }: {
  legend: string; name: string; value: T;
  options: { value: T; label: string; sample: ReactNode }[];
  onChange: (value: T) => void;
}) {
  return (
    <fieldset className="choice-cards">
      <legend>{legend}</legend>
      <div className="choice-card-row">
        {options.map((option) => (
          <label key={option.value} className={`choice-card${value === option.value ? " chosen" : ""}`}>
            <input type="radio" name={name} value={option.value} checked={value === option.value} onChange={() => onChange(option.value)} />
            <span className="choice-sample" aria-hidden="true">{option.sample}</span>
            <span>{option.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Counter({ value, max }: { value: string | null | undefined; max: number }) {
  const used = (value ?? "").length;
  return <span className={`char-count${used > max * 0.9 ? " near" : ""}`}>{used}/{max}</span>;
}

export function CareersBrandingSettings() {
  const [view, setView] = useState<CareersDesign | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [savedBody, setSavedBody] = useState("");
  const [jobs, setJobs] = useState<CareersJob[] | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = TABS.find(entry => entry.id === searchParams.get("tab"))?.id ?? "header";
  const setTab = (value: Tab) => setSearchParams(previous => {
    const next = new URLSearchParams(previous);
    next.set("tab", value);
    return next;
  });
  const [busy, setBusy] = useState(false);
  const [uploads, setUploads] = useState(0);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [domainError, setDomainError] = useState("");
  const [saved, setSaved] = useState(false);
  const [fullPreview, setFullPreview] = useState(false);

  function load(next: CareersDesign, submitted: Draft | null = null) {
    const fresh = toDraft(next);
    setView(next);
    // A response only replaces the version that was submitted.
    setDraft(current => current === submitted ? fresh : current);
    setSavedBody(JSON.stringify(toBody(fresh)));
  }

  useEffect(() => {
    api.careersDesign().then(load).catch((caught) => setError(errorMessage(caught, "Could not load the careers site.")));
  }, []);

  const slug = view?.slug;
  useEffect(() => {
    if (!slug) return;
    // The real roles when the site is live; examples until then.
    api.careersJobs(slug).then((list) => setJobs(list.jobs)).catch(() => setJobs([]));
  }, [slug]);

  useEffect(() => {
    if (!fullPreview) return;
    const close = (event: KeyboardEvent) => { if (event.key === "Escape") setFullPreview(false); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [fullPreview]);

  if (!view || !draft) {
    return (
      <section className="card notes-card settings-section" aria-label="Careers site">
        <h2>Careers site</h2>
        {error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>}
      </section>
    );
  }

  const set = (patch: Partial<Draft>) => {
    setDraft(current => current && { ...current, ...patch });
    setSaved(false);
  };
  const body = toBody(draft);
  const dirty = JSON.stringify(body) !== savedBody;
  const org = previewOrg(view.name, view.slug, draft);
  const previewJobs = jobs && jobs.length ? jobs.slice(0, 4) : SAMPLE_JOBS;

  const problems = [
    draft.brand_color && !HEX.test(draft.brand_color) ? "brand color" : "",
    draft.accent_color && !HEX.test(draft.accent_color) ? "accent color" : "",
    draft.logo_url && !HTTPS.test(draft.logo_url.trim()) ? "logo link" : "",
    draft.website_url && !HTTPS.test(draft.website_url.trim()) ? "website" : "",
    ...Object.entries(draft.social_links).filter(([, url]) => url.trim() && !HTTPS.test(url.trim())).map(([kind]) => SOCIAL_LABELS[kind] ?? kind),
  ].filter(Boolean);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || uploads || problems.length) return;
    setBusy(true); setError(""); setSaved(false);
    try {
      load(await api.saveCareersDesign(body), draft);
      setSaved(true);
    } catch (caught) {
      setError(plain(errorMessage(caught, "Could not save the careers site.")));
    } finally {
      setBusy(false);
    }
  }

  async function checkDomain() {
    setChecking(true); setDomainError("");
    try {
      const next = await api.verifyCareersDomain();
      setView({ ...view!, domain: next.domain });
    } catch (caught) {
      setDomainError(errorMessage(caught, "Could not check the domain."));
    } finally {
      setChecking(false);
    }
  }

  const brandPale = HEX.test(draft.brand_color ?? "") && contrast("#ffffff", draft.brand_color!) < 4.5;
  const savedDomain = view.domain;
  const domainChanged = (blank(draft.custom_domain) ?? "") !== (view.custom_domain ?? "");

  return (
    <section className="card notes-card settings-section careers-designer" aria-label="Careers site">
      <form onSubmit={submit}>
        <div className="designer-head">
          <div>
            <h2>Careers site</h2>
            <p className="section-intro">
              How your public jobs page looks and what it says. It is visible at{" "}
              <a href={`/careers/${view.slug}`} target="_blank" rel="noreferrer">/careers/{view.slug}</a> while at least one job is published.
            </p>
          </div>
          <div className="designer-actions">
            {dirty && <span className="status-badge unsaved">Unsaved changes</span>}
            <button type="button" className="secondary" onClick={() => setFullPreview(true)}>Preview full page</button>
            <button type="submit" disabled={busy || uploads > 0 || problems.length > 0}>{busy ? "Saving…" : "Save careers site"}</button>
          </div>
        </div>
        {problems.length > 0 && <p className="error" role="alert">Check the {problems.join(", ")}: links must start with https:// and colors look like #1a7f5a.</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {saved && !dirty && <p role="status" className="calendar-notice">Saved. Your careers site now shows this.</p>}

        <div className="segmented" role="tablist" aria-label="Careers site settings">
          {TABS.map((entry) => (
            <button key={entry.id} type="button" role="tab" disabled={uploads > 0} id={`careers-tab-${entry.id}`} aria-selected={tab === entry.id}
              aria-controls="careers-tab-panel" className={tab === entry.id ? "active" : ""} onClick={() => setTab(entry.id)}>
              {entry.label}
            </button>
          ))}
        </div>

        {tab === "look" && (
          <CareersStyleTemplates value={draft} company={view.name} headline={draft.headline?.trim() || `Roles at ${view.name}`}
            jobs={previewJobs} onChange={set} />
        )}

        <CareersUploadContext.Provider value={delta => setUploads(count => count + delta)}>
        <div className="designer">
          <div className="designer-form apply" role="tabpanel" id="careers-tab-panel" aria-labelledby={`careers-tab-${tab}`}>
            {tab === "header" && (
              <>
                <label htmlFor="careers-headline">Headline (optional)</label>
                <input id="careers-headline" maxLength={120} value={draft.headline ?? ""} placeholder={`Roles at ${view.name}`}
                  onChange={(event) => set({ headline: event.target.value })} />
                <p className="hint">The biggest words on the page. Leave blank for “Roles at {view.name}”.</p>

                <label htmlFor="careers-intro">Introduction (optional)</label>
                <textarea id="careers-intro" maxLength={1000} rows={3} value={draft.careers_intro ?? ""} placeholder="A sentence or two about who you are and how you work."
                  onChange={(event) => set({ careers_intro: event.target.value })} />

                <CareersImageField id="careers-hero" label="Banner image (optional)" value={draft.hero_image_id}
                  hint="Shown across the top of the jobs page. A wide photo works best, around 2400 × 800 pixels."
                  onChange={(hero_image_id) => set({ hero_image_id })} />

                <CareersImageField id="careers-logo" label="Logo (optional)" shape="logo" value={draft.logo_image_id}
                  hint="PNG, JPEG or WebP, up to 5MB. Photos lose their location and camera details when uploaded."
                  onChange={(logo_image_id) => set({ logo_image_id })} />
                {!draft.logo_image_id && (
                  <>
                    <label htmlFor="logo-url">Logo link (optional)</label>
                    <input id="logo-url" placeholder="https://example.com/logo.png" value={draft.logo_url ?? ""}
                      aria-invalid={!!draft.logo_url && !HTTPS.test(draft.logo_url.trim())}
                      onChange={(event) => set({ logo_url: event.target.value })} />
                    {draft.logo_url && !HTTPS.test(draft.logo_url.trim()) && <p className="error">Use an https:// link to an image.</p>}
                    <p className="hint">Or link to an image you host. With neither, your initial is shown.</p>
                  </>
                )}
              </>
            )}

            {tab === "sections" && (
              // Section photos target a row by position. Keep the list stable during upload.
              <fieldset disabled={uploads > 0} style={{ display: "contents" }}>
                <CareersSectionsEditor sections={draft.sections} onChange={(sections) => set({ sections })} />
              </fieldset>
            )}

            {tab === "look" && (
              <>
                <h3 className="careers-style-customize">Customize this look</h3>
                <div className="pair">
                  <ColourField id="brand-color" label="Brand color (optional)" value={draft.brand_color ?? ""} fallback="#0f766e"
                    onChange={(brand_color) => set({ brand_color })}
                    hint={brandPale ? "Too pale for white text, so it colors the header line and links on dark pages only." : "Buttons, links and the header line."} />
                  <ColourField id="accent-color" label="Accent color (optional)" value={draft.accent_color ?? ""} fallback="#f5b400"
                    onChange={(accent_color) => set({ accent_color })}
                    hint="Decoration only: section rules, quote marks and card edges." />
                </div>
                <Choice legend="Font" name="careers-font" value={draft.font ?? "system"} onChange={(font) => set({ font })}
                  options={CAREERS_FONTS.map((font) => ({ value: font.value, label: font.label, sample: <span style={{ fontFamily: font.stack }}>Aa</span> }))} />
                <p className="hint">Fonts already on the visitor’s device, so no font service learns who is looking at your jobs.</p>
                <Choice legend="Theme" name="careers-theme" value={draft.theme ?? "light"} onChange={(theme) => set({ theme })}
                  options={[
                    { value: "light", label: "Light", sample: <span className="theme-swatch light" /> },
                    { value: "dark", label: "Dark", sample: <span className="theme-swatch dark" /> },
                    { value: "auto", label: "Match the visitor’s device", sample: <span className="theme-swatch auto" /> },
                  ]} />
                <Choice legend="Buttons" name="careers-buttons" value={draft.button_shape ?? "rounded"} onChange={(button_shape) => set({ button_shape })}
                  options={[
                    { value: "rounded", label: "Rounded", sample: <span className="shape-swatch rounded" /> },
                    { value: "pill", label: "Pill", sample: <span className="shape-swatch pill" /> },
                    { value: "square", label: "Square", sample: <span className="shape-swatch square" /> },
                  ]} />
                <Choice legend="How roles are listed" name="careers-layout" value={draft.job_layout ?? "cards"} onChange={(job_layout) => set({ job_layout })}
                  options={[
                    { value: "cards", label: "Cards", sample: <span className="layout-swatch cards"><i /><i /></span> },
                    { value: "list", label: "Compact list", sample: <span className="layout-swatch list"><i /><i /><i /></span> },
                    { value: "grid", label: "Grid", sample: <span className="layout-swatch grid"><i /><i /><i /><i /></span> },
                  ]} />
              </>
            )}

            {tab === "links" && (
              <>
                <h3>Links</h3>
                <label htmlFor="website-url">Website (optional)</label>
                <input id="website-url" placeholder="https://example.com" value={draft.website_url ?? ""}
                  onChange={(event) => set({ website_url: event.target.value })} />
                <div className="social-grid">
                  {Object.entries(SOCIAL_LABELS).map(([kind, label]) => (
                    <div key={kind}>
                      <label htmlFor={`social-${kind}`}>{label}</label>
                      <input id={`social-${kind}`} placeholder="https://" value={draft.social_links[kind] ?? ""}
                        onChange={(event) => set({ social_links: { ...draft.social_links, [kind]: event.target.value } })} />
                    </div>
                  ))}
                </div>
                <label htmlFor="footer-text">Footer note (optional)</label>
                <textarea id="footer-text" rows={2} maxLength={500} value={draft.footer_text ?? ""}
                  placeholder="For example, your equal opportunity statement."
                  onChange={(event) => set({ footer_text: event.target.value })} />

                <h3>Search and sharing</h3>
                <label htmlFor="meta-title">Page title (optional) <Counter value={draft.meta_title} max={70} /></label>
                <input id="meta-title" maxLength={70} value={draft.meta_title ?? ""} placeholder={`Jobs at ${view.name}`}
                  onChange={(event) => set({ meta_title: event.target.value })} />
                <label htmlFor="meta-description">Description (optional) <Counter value={draft.meta_description} max={200} /></label>
                <textarea id="meta-description" rows={2} maxLength={200} value={draft.meta_description ?? ""}
                  placeholder={draft.careers_intro ? "Your introduction is used when this is blank." : "What search results and link previews say about the page."}
                  onChange={(event) => set({ meta_description: event.target.value })} />
                <CareersImageField id="share-image" label="Share image (optional)" value={draft.share_image_id}
                  hint="Shown when the page is shared in chat or on social networks. 1200 × 630 pixels is ideal; the banner is used when this is blank."
                  onChange={(share_image_id) => set({ share_image_id })} />
                <div className="search-snippet" aria-label="How the page may look in search results">
                  <span className="snippet-url">{savedDomain?.verified_at ? savedDomain.domain : window.location.host}/careers/{view.slug}</span>
                  <span className="snippet-title">{blank(draft.meta_title) ?? `Jobs at ${view.name}`}</span>
                  <span className="snippet-text">{blank(draft.meta_description) ?? blank(draft.careers_intro) ?? "Search engines will choose some text from the page."}</span>
                </div>

                <h3>Your own domain</h3>
                <label htmlFor="custom-domain">Domain (optional)</label>
                <input id="custom-domain" placeholder="jobs.example.com" value={draft.custom_domain ?? ""}
                  onChange={(event) => set({ custom_domain: event.target.value })} />
                <p className="hint">Serve the careers site at a domain you own. Save, then add the DNS records shown here.</p>
                {savedDomain && !domainChanged && (
                  <div className="domain-status">
                    <p>
                      <strong>{savedDomain.domain}</strong>{" "}
                      <span className={`status-badge ${savedDomain.verified_at ? "verified" : "waiting"}`}>{savedDomain.verified_at ? "Verified" : "Waiting for DNS"}</span>
                    </p>
                    <table className="dns-records">
                      <thead><tr><th>Type</th><th>Name</th><th>Value</th></tr></thead>
                      <tbody>
                        <tr><td>TXT</td><td><code>{savedDomain.record_name}</code></td><td><code>{savedDomain.record_value}</code></td></tr>
                        {savedDomain.points_to && <tr><td>CNAME</td><td><code>{savedDomain.domain}</code></td><td><code>{savedDomain.points_to}</code></td></tr>}
                      </tbody>
                    </table>
                    <p className="hint">
                      {savedDomain.points_to
                        ? "The TXT record proves the domain is yours; the CNAME sends visitors here."
                        : "The TXT record proves the domain is yours. Set the site address under Integrations → Email to see where to point the domain."}
                      {" "}Whoever runs this server also needs to issue an HTTPS certificate for the domain.
                    </p>
                    {!savedDomain.verified_at && (
                      <button type="button" className="secondary" disabled={checking} onClick={checkDomain}>{checking ? "Checking…" : "Check DNS"}</button>
                    )}
                    {domainError && <p className="error" role="alert">{domainError}</p>}
                  </div>
                )}
                {domainChanged && blank(draft.custom_domain) && <p className="hint">Save to see the DNS records for this domain.</p>}
              </>
            )}
          </div>

          <aside className="designer-preview" aria-label="Preview">
            <div className="designer-preview-head">
              <strong>Preview</strong>
              <span className="muted">{jobs && jobs.length ? "Your open roles" : "Example roles until a job is published"}</span>
            </div>
            <div className="designer-preview-frame">
              <CareersPreview org={org} jobs={previewJobs} />
            </div>
          </aside>
        </div>
        </CareersUploadContext.Provider>
      </form>

      {fullPreview && (
        <div className="careers-full-preview" role="dialog" aria-modal="true" aria-label="Full page preview">
          <div className="careers-full-preview-bar">
            <strong>Preview</strong>
            <span className="muted">This is how candidates will see your jobs page{dirty ? " once you save" : ""}.</span>
            <button type="button" className="secondary" autoFocus onClick={() => setFullPreview(false)}>Close preview</button>
          </div>
          <CareersPreview org={org} jobs={previewJobs} />
        </div>
      )}
    </section>
  );
}

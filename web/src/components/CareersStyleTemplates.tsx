import type { CSSProperties } from "react";
import type { CareersDesignInput, CareersJob } from "../api/client";
import { CAREERS_FONTS } from "./CareersSite";
import "./careers-style-templates.css";
import { CAREERS_STYLE_TEMPLATES, type CareersTemplateStyle } from "../careersStyleTemplates";

export function CareersStyleTemplates({ value, company, headline, jobs, onChange }: {
  value: CareersDesignInput;
  company: string;
  headline: string;
  jobs: CareersJob[];
  onChange: (style: CareersTemplateStyle) => void;
}) {
  const selected = CAREERS_STYLE_TEMPLATES.find(template =>
    Object.entries(template.style).every(([key, setting]) => value[key as keyof CareersTemplateStyle] === setting));

  return (
    <section className="careers-style-templates" aria-labelledby="careers-templates-title">
      <div className="careers-template-heading">
        <div>
          <h3 id="careers-templates-title">Find your careers site style</h3>
          <p className="hint" id="careers-templates-hint">Choose a starting point. Fine-tune the details below, then save to publish.</p>
        </div>
        <p className="careers-template-current" role="status">{selected ? `${selected.name} style selected.` : "Custom style. Choose a template or adjust the settings below."}</p>
      </div>
      <div className="careers-template-grid" role="group" aria-label="Style templates" aria-describedby="careers-templates-hint">
        {CAREERS_STYLE_TEMPLATES.map(template => {
          const { style } = template;
          const font = CAREERS_FONTS.find(font => font.value === style.font)!;
          return (
            <button type="button" className="careers-template" key={template.id}
              aria-pressed={selected?.id === template.id} aria-label={`Use ${template.name} template`}
              onClick={() => onChange({ ...style })}>
              <span className="careers-template-art" aria-hidden="true" data-theme={style.theme}
                data-layout={style.job_layout} data-buttons={style.button_shape}
                style={{ "--template-brand": style.brand_color, "--template-highlight": style.accent_color } as CSSProperties}>
                <span className="careers-template-company"><span className="careers-template-mark">{company.slice(0, 1)}</span>{company}</span>
                <span className="careers-template-headline" style={{ fontFamily: font.stack }}>{headline}</span>
                <span className="careers-template-roles">{jobs.slice(0, 2).map(job => (
                  <span className="careers-template-role" key={job.job_id}>
                    <strong>{job.title}</strong>
                    <span>{job.is_remote ? "Remote" : job.locations.map(location => location.name).join(", ") || job.department || "Open role"}</span>
                    <span className="careers-template-action">View role</span>
                  </span>
                ))}</span>
              </span>
              <span className="careers-template-title"><strong>{template.name}</strong><span>{selected?.id === template.id ? "Selected" : "Try style"}</span></span>
              <span className="careers-template-description">{template.description}</span>
              <span className="careers-template-details" aria-hidden="true">
                <span className="careers-template-palette"><i style={{ background: style.brand_color ?? undefined }} /><i style={{ background: style.accent_color ?? undefined }} /></span>
                {style.theme === "dark" ? "Dark" : "Light"}<span>·</span>{style.job_layout === "grid" ? "Grid" : style.job_layout === "list" ? "Compact list" : "Cards"}
              </span>
            </button>
          );
        })}
      </div>
      <p className="hint careers-template-scroll-hint">Scroll across to compare all six styles.</p>
      <p className="hint careers-template-note">Templates set colors, font, theme, buttons and role layout. Your content, images and section order stay as they are.</p>
    </section>
  );
}

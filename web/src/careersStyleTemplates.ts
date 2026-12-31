import type { CareersDesignInput } from './api/client';

export type CareersTemplateStyle = Required<Pick<CareersDesignInput,
  "brand_color" | "accent_color" | "font" | "theme" | "button_shape" | "job_layout">>;

// Presets use the existing saved design fields, so preview and published pages
// share the same rendering. They never replace employer content or images.
export const CAREERS_STYLE_TEMPLATES: { id: string; name: string; description: string; style: CareersTemplateStyle }[] = [
  { id: "studio", name: "Studio", description: "Crisp blue, geometric type and a grid of roles.",
    style: { brand_color: "#2458a6", accent_color: "#b7ceef", font: "geometric", theme: "light", button_shape: "rounded", job_layout: "grid" } },
  { id: "editorial", name: "Editorial", description: "Burgundy, classic serif and a compact role list.",
    style: { brand_color: "#803348", accent_color: "#dbbca2", font: "serif", theme: "light", button_shape: "square", job_layout: "list" } },
  { id: "meadow", name: "Meadow", description: "Forest green, friendly type and rounded buttons.",
    style: { brand_color: "#21634c", accent_color: "#b5c99b", font: "humanist", theme: "light", button_shape: "pill", job_layout: "cards" } },
  { id: "after-hours", name: "After hours", description: "A dark canvas, mint details and a grid of roles.",
    style: { brand_color: "#81d4bb", accent_color: "#81d4bb", font: "geometric", theme: "dark", button_shape: "rounded", job_layout: "grid" } },
  { id: "terracotta", name: "Terracotta", description: "Earthy red, rounded type and room for each role.",
    style: { brand_color: "#a04430", accent_color: "#e4b395", font: "rounded", theme: "light", button_shape: "pill", job_layout: "cards" } },
  { id: "noir", name: "Noir", description: "Dark, understated and serif-led, with a simple list.",
    style: { brand_color: "#e3c890", accent_color: "#e3c890", font: "serif", theme: "dark", button_shape: "square", job_layout: "list" } },
];

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "vitest";

/**
 * Colours, type sizes and corner radii belong in src/design-system.css; the
 * other stylesheets use them through var(--token). The values counted here are
 * the ones still written out by hand, mostly in rules the careers pages share.
 *
 * Each limit is the count on the day it was last lowered. Adding a raw value
 * fails this test: use a token, or add one to design-system.css. When you
 * remove raw values, lower the limit to match so it cannot drift back up.
 */
const LIMITS: Record<string, { colours: number; sizes: number; radii: number }> = {
  "styles.css": { colours: 0, sizes: 9, radii: 0 },
  "workspace.css": { colours: 115, sizes: 21, radii: 44 },
  "workspace-ux.css": { colours: 0, sizes: 1, radii: 0 },
  "studio.css": { colours: 1, sizes: 14, radii: 2 },
  "recruiter-workspace.css": { colours: 0, sizes: 0, radii: 0 },
};

function rawValues(file: string) {
  const css = readFileSync(join(__dirname, "..", "src", file), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const counts = { colours: 0, sizes: 0, radii: 0 };
  for (const match of css.matchAll(/[{;]\s*([a-z-]+)\s*:([^;{}]+)/g)) {
    const property = match[1]!;
    const value = match[2]!;
    if (property.startsWith("--")) continue;
    if (/#[0-9a-fA-F]{3,8}\b/.test(value) && !value.includes("url(")) counts.colours += 1;
    if (property === "font-size" && !value.includes("var(") && /\d(px|rem)\b/.test(value)) counts.sizes += 1;
    if (property === "border-radius" && !value.includes("var(")
      && /[1-9]\d*px/.test(value.replace(/999px/g, ""))) counts.radii += 1;
  }
  return counts;
}

test.each(Object.keys(LIMITS))("%s adds no hand-written colours, type sizes or radii", (file) => {
  const found = rawValues(file);
  const limit = LIMITS[file]!;
  expect(found.colours, "raw colours: use a colour token").toBeLessThanOrEqual(limit.colours);
  expect(found.sizes, "raw font sizes: use a --text-* token").toBeLessThanOrEqual(limit.sizes);
  expect(found.radii, "raw corner radii: use a --radius-* token").toBeLessThanOrEqual(limit.radii);
});

test("the limits are not looser than the stylesheets need", () => {
  for (const [file, limit] of Object.entries(LIMITS)) expect(rawValues(file), file).toEqual(limit);
});

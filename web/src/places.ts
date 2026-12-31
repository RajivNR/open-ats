/** Where a job is, shared by the requisition form and the careers site. */

export interface Place {
  city?: string | null;
  region?: string | null;
  country_code: string | null;
}

const regionNames = new Intl.DisplayNames(["en"], { type: "region" });

// Codes the browser can name that are not countries a person lives in:
// groupings, reserved or withdrawn codes, and test regions.
const NOT_COUNTRIES = new Set([
  "AC", "AN", "BU", "CP", "CQ", "CS", "DD", "DG", "DY", "EA", "EU", "EZ", "FX", "HV",
  "IC", "NH", "QO", "RH", "SU", "TA", "TP", "UK", "UN", "VD", "XA", "XB", "YD", "YU",
  "ZR", "ZZ",
]);

export function countryName(code: string): string {
  try {
    return regionNames.of(code.toUpperCase()) ?? code;
  } catch {
    return code;
  }
}

/** Every country by name, built from the browser rather than a copied list. */
export const COUNTRIES: { code: string; name: string }[] = (() => {
  const letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const found: { code: string; name: string }[] = [];
  for (const first of letters) {
    for (const second of letters) {
      const code = first + second;
      const name = countryName(code);
      if (name !== code && !NOT_COUNTRIES.has(code)) found.push({ code, name });
    }
  }
  return found.sort((a, b) => a.name.localeCompare(b.name));
})();

/** "London, England, United Kingdom", falling back to the saved name. */
export function formatPlace(place: Place & { name?: string }): string {
  const parts = [place.city, place.region, place.country_code ? countryName(place.country_code) : null]
    .filter((part): part is string => !!part);
  return parts.length ? parts.join(", ") : place.name ?? "";
}

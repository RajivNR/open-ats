/** Pay as a job states it, shared by the requisition and its public posting. */

export const PAY_INTERVALS = ["hour", "day", "week", "month", "year"] as const;
export type PayInterval = (typeof PAY_INTERVALS)[number];

/** Pay as typed into a form: text until it is sent. */
export interface PayDraft {
  min: string;
  max: string;
  currency: string;
  interval: PayInterval;
}

export function payDraft(job?: PayRange): PayDraft {
  const interval = PAY_INTERVALS.find(value => value === job?.salary_interval) ?? "year";
  return {
    min: job?.salary_min === null || job?.salary_min === undefined ? "" : String(job.salary_min),
    max: job?.salary_max === null || job?.salary_max === undefined ? "" : String(job.salary_max),
    currency: job?.salary_currency ?? "",
    interval,
  };
}

/**
 * Why the database would refuse this range, or null. It will not take a range
 * without a currency and an interval, or one that runs backwards; saying so in
 * the form saves a round trip to be told.
 */
export function payProblem(draft: PayDraft): string | null {
  const { min, max, currency } = draft;
  if (min.trim() === "" && max.trim() === "") return null;
  if (!/^[A-Za-z]{3}$/.test(currency.trim())) return "Give the pay range a three-letter currency code, such as GBP.";
  if (min.trim() && max.trim() && Number(max) < Number(min)) return "The maximum pay cannot be below the minimum.";
  return null;
}

/** The API's four pay fields. An empty range clears all of them. */
export function payFields(draft: PayDraft): PayRange & { salary_interval: PayInterval | null } {
  const stated = draft.min.trim() !== "" || draft.max.trim() !== "";
  return {
    salary_min: draft.min.trim() ? Number(draft.min) : null,
    salary_max: draft.max.trim() ? Number(draft.max) : null,
    salary_currency: stated ? draft.currency.trim().toUpperCase() : null,
    salary_interval: stated ? draft.interval : null,
  };
}

interface PayRange {
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  salary_interval: string | null;
}

/** Rupees read in lakhs and crores (30,00,000) whoever is reading. */
export const localeFor = (currency: string | null | undefined) => (currency?.toUpperCase() === "INR" ? "en-IN" : undefined);

function amount(value: number, currency: string): string {
  try {
    return new Intl.NumberFormat(localeFor(currency), { style: "currency", currency, maximumFractionDigits: 0 }).format(value);
  } catch {
    // An unrecognised code still reads correctly written out.
    return `${currency} ${value.toLocaleString(localeFor(currency))}`;
  }
}

/** "£60,000 – £75,000 per year", or null when the job states no pay. */
export function formatPay(job: PayRange): string | null {
  const { salary_min: min, salary_max: max, salary_currency: currency, salary_interval: interval } = job;
  if ((min === null && max === null) || !currency) return null;
  const range = min !== null && max !== null
    ? min === max ? amount(min, currency) : `${amount(min, currency)} – ${amount(max, currency)}`
    : min !== null ? `From ${amount(min, currency)}` : `Up to ${amount(max!, currency)}`;
  return interval ? `${range} per ${interval}` : range;
}

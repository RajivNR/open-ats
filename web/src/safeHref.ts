/**
 * A link from data someone else typed (a candidate, a CV, a calendar) only
 * becomes an href if it is a web address. React 18 still renders
 * "javascript:" URLs, so this is checked here as well as in the database.
 */
export function safeHref(url: string | null | undefined): string | undefined {
  if (!url) return undefined;
  const trimmed = url.trim();
  return /^https?:\/\/\S+$/i.test(trimmed) ? trimmed : undefined;
}

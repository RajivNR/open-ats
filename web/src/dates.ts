// One way of writing dates across the app, in the reader's own locale: "Sep 8, 2026"
// and "Sep 8, 2026, 4:05 PM". Seconds are never shown; nobody acts on them.
const day = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const dayAndTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

type When = string | number | Date;

export function formatDate(value: When): string {
  return day.format(new Date(value));
}

export function formatDateTime(value: When): string {
  return dayAndTime.format(new Date(value));
}

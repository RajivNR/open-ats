/**
 * What to know before booking a panel at a time: who is already busy then, and
 * who it takes past their weekly limit. It warns and never refuses, since the
 * person booking may know better than the calendar.
 */

import { useEffect, useState } from "react";
import { interviewsApi } from "../api/interviews";

export function PanelCheck({ panel, start, end, ignoreInterview, limits = true }: {
  panel: string[];
  /** As a datetime-local input holds them. */
  start: string;
  end: string;
  /** The interview being moved, whose own time is not a clash. */
  ignoreInterview?: string;
  /** Off where something else already says who is at their limit. */
  limits?: boolean;
}) {
  const [busy, setBusy] = useState<string[]>([]);
  const [pastLimit, setPastLimit] = useState<string[]>([]);
  const people = panel.join(",");

  useEffect(() => {
    if (!start || !people) { setBusy([]); setPastLimit([]); return; }
    let live = true;
    interviewsApi.checkLoad(people.split(","), new Date(start).toISOString(), {
      until: end ? new Date(end).toISOString() : undefined, ignoreInterview,
    }).then((rows) => {
      if (!live) return;
      setBusy(rows.filter((row) => row.clash).map((row) => row.name ?? "Someone"));
      setPastLimit(rows.filter((row) => row.over).map((row) => `${row.name ?? "Someone"} (${row.that_week} of ${row.weekly_limit})`));
    }).catch(() => { if (live) { setBusy([]); setPastLimit([]); } });
    return () => { live = false; };
  }, [people, start, end, ignoreInterview]);

  return <>
    {busy.length > 0 && <p className="setup-warning" role="status">
      Already busy at that time: {busy.join(", ")}. Choose another time, or book it anyway if they can make it.
    </p>}
    {limits && pastLimit.length > 0 && <p className="setup-warning" role="status">
      Already at their weekly interview limit that week: {pastLimit.join(", ")}. You can still book it.
    </p>}
  </>;
}

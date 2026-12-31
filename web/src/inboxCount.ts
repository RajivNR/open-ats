/** The menu's count of replies waiting on the caller (migration 0097). */

import { useEffect, useState } from "react";
import { communicationApi, type InboxCounts } from "./api/communication";

/** Tell the menu to count again, after something in the inbox changed. */
export const inboxChanged = () => window.dispatchEvent(new Event("ats:inbox-changed"));

/** How many threads wait on the caller, refreshed now and then, for the menu. */
export function useInboxCount(enabled: boolean): InboxCounts | null {
  const [counts, setCounts] = useState<InboxCounts | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const load = () => communicationApi.inboxCount().then((c) => { if (live) setCounts(c); }).catch(() => undefined);
    void load();
    const timer = window.setInterval(load, 60_000);
    const onChange = () => void load();
    window.addEventListener("ats:inbox-changed", onChange);
    return () => { live = false; window.clearInterval(timer); window.removeEventListener("ats:inbox-changed", onChange); };
  }, [enabled]);
  return counts;
}

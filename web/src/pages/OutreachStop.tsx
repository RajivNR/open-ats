/**
 * Stopping outreach emails, from the link in every one of them (migration 0080).
 *
 * One button, and no sign-in. Stopping is recorded as a withdrawal of consent
 * to be contacted about roles, so nobody can start the person on a sequence again.
 */

import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { BrandedPage } from "../components/CareersSite";
import { outreachApi, type OutreachStopPage } from "../api/outreach";

export function OutreachStopPage() {
  const { token = "" } = useParams();
  const [page, setPage] = useState<OutreachStopPage | null>(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setPage(await outreachApi.stopPage(token));
    } catch (caught) {
      setLoadError(caught instanceof ApiError && caught.status !== 404
        ? caught.message : "This link does not exist. Check the address in the email.");
    }
  }, [token]);

  useEffect(() => { document.title = "Stop these emails"; void load(); }, [load]);

  async function stop() {
    setBusy(true); setError("");
    try {
      setPage(await outreachApi.stopEmails(token));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "That did not go through. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  if (loadError) return <div className="careers outreach-stop"><h1>Stop these emails</h1><p role="alert">{loadError}</p></div>;
  if (!page) return <p className="centred muted">Loading…</p>;
  if (page.stopped) {
    return <BrandedPage brand={page.brand} className="outreach-stop">{!page.brand && <p className="muted">{page.organization}</p>}<h1>You will not hear from us again</h1>
      <p>{page.organization} will not contact you about roles. If you apply yourself one day, you will hear about that application only.</p></BrandedPage>;
  }
  return <BrandedPage brand={page.brand} className="outreach-stop">
    {!page.brand && <p className="muted">{page.organization}</p>}
    <h1>Stop these emails?</h1>
    <p>{page.organization} will stop emailing you about roles, now and in future.</p>
    {error && <p className="error" role="alert">{error}</p>}
    <button type="button" disabled={busy} onClick={() => void stop()}>{busy ? "Stopping…" : "Stop emailing me"}</button>
  </BrandedPage>;
}

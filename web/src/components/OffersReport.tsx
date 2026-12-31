/** Reports, Offers (migration 0095): how offers ended, how fast, and why they are lost. */

import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { offersApi, type OfferInsights } from "../api/offers";
import { formatDate } from "../dates";
import { BarList, ChartCard, StatTile } from "./charts";
import { ErrorState, LoadingState } from "./ui";

export function OffersReport({ days }: { days: number }) {
  const [found, setFound] = useState<OfferInsights | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    offersApi.insights(days).then((r) => { if (live) setFound(r); })
      .catch((caught) => { if (live) setError(errorMessage(caught, "Could not load the offers report.")); });
    return () => { live = false; };
  }, [days, attempt]);
  if (error) return <ErrorState message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!found) return <LoadingState label="Counting offers…" />;
  const rate = found.acceptance_rate == null ? "—" : `${Math.round(found.acceptance_rate * 100)}%`;
  return (
    <div className="analytics offers-report">
      <p className="muted">Offers made since {formatDate(`${found.since}T00:00:00`)}, across the jobs you manage.</p>
      <div className="stat-row">
        <StatTile label="Offers made" value={String(found.made)} detail={`${found.still_open} still open, ${found.rescinded} rescinded`} />
        <StatTile label="Accepted" value={rate} detail={`${found.accepted} accepted, ${found.declined} declined`} />
        <StatTile label="Time to answer" value={found.median_days_to_answer == null ? "—" : `${found.median_days_to_answer} days`} detail="Middle of the answers, from extending the offer" />
        <StatTile label="Negotiated" value={String(found.revised)} detail={`${found.asks} candidate ask${found.asks === 1 ? "" : "s"} recorded`} />
      </div>
      <ChartCard title="Why offers were declined" subtitle="The reason recorded with each decline."
        table={{ columns: ["Reason", "Declines"], rows: found.decline_reasons.map((r) => [r.label, r.count]) }}>
        <BarList bars={found.decline_reasons.map((r) => ({ label: r.label, value: r.count }))} empty="No offers were declined in this period." />
      </ChartCard>
    </div>
  );
}

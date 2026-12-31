/**
 * A job's applications as a list: everyone who applied, closed ones included,
 * with their contact details, searchable and in pages.
 */

import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Avatar, EmptyState, ErrorState, Skeleton, StatusBadge } from "./ui";
import { api, errorMessage, type JobApplicant } from "../api/client";
import { Unrecorded } from "./JobFields";
import { rememberList } from "../candidateBrowse";
import { formatDate } from "../dates";

/**
 * Everyone who applied to one job, as a flat table with the details a recruiter
 * works from: where they studied, where they are now, and how to reach them.
 *
 * The pipeline answers where people are. This answers who they are, so it keeps
 * the applications the board drops. That is also why each row carries its
 * status: without it a rejected candidate reads as someone still in play.
 */
const APPLICATIONS_PAGE = 25;
const STATUS_FILTERS: { value: string; label: string; matches: (status: string) => boolean }[] = [
  { value: "", label: "All", matches: () => true },
  { value: "active", label: "Active", matches: (status) => status === "active" },
  { value: "hired", label: "Hired", matches: (status) => status === "hired" },
  { value: "rejected", label: "Rejected", matches: (status) => status === "rejected" },
  { value: "other", label: "Other", matches: (status) => !["active", "hired", "rejected"].includes(status) },
];

export function JobApplications({ jobId }: { jobId: string }) {
  const [rows, setRows] = useState<JobApplicant[] | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  // The search and filter live in the URL, so a link or a Back press keeps them.
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const status = STATUS_FILTERS.some((item) => item.value === params.get("status")) ? params.get("status")! : "";
  const page = Math.max(0, Number(params.get("page") ?? 0) || 0);
  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries({ page: "", ...changes })) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next, { replace: true });
  };

  useEffect(() => {
    let live = true;
    setError("");
    api.jobApplications(jobId)
      .then((result) => { if (live) setRows(result); })
      .catch((caught) => {
        if (live) setError(errorMessage(caught, "Could not load the applications."));
      });
    return () => { live = false; };
  }, [jobId, version]);

  if (error) return <ErrorState message={error} onRetry={() => setVersion((v) => v + 1)} />;
  if (!rows) return <Skeleton label="Loading the applications…" shape="table" count={6} />;
  if (!rows.length) {
    return <EmptyState icon="people" title="Nobody has applied yet"
      description="Applications arrive here from the careers site, or when you add a candidate to this job." />;
  }

  const needle = query.trim().toLowerCase();
  const matching = rows.filter((row) => !needle ||
    [row.name, row.email, row.phone, row.current_company, row.college, row.stage_name]
      .some((value) => value?.toLowerCase().includes(needle)));
  const counts = Object.fromEntries(STATUS_FILTERS.map((item) =>
    [item.value, matching.filter((row) => item.matches(row.status)).length]));
  const filter = STATUS_FILTERS.find((item) => item.value === status)!;
  const shown = matching.filter((row) => filter.matches(row.status));
  const pages = Math.max(1, Math.ceil(shown.length / APPLICATIONS_PAGE));
  const current = Math.min(page, pages - 1);
  const visible = shown.slice(current * APPLICATIONS_PAGE, (current + 1) * APPLICATIONS_PAGE);

  return (
    <section className="panel">
      <header className="panel-head">
        <div>
          <h2>Applications <span className="count-pill">{rows.length}</span></h2>
          <p>Everyone who applied, including the people no longer in the running.</p>
        </div>
      </header>
      <div className="applications-toolbar">
        <input type="search" aria-label="Search applications" placeholder="Name, email, phone, company, college or stage…"
          value={query} onChange={(event) => update({ q: event.target.value })} />
        <div className="segmented" role="group" aria-label="Status">
          {STATUS_FILTERS.filter((item) => item.value === "" || item.value === status || counts[item.value]).map((item) => (
            <button key={item.value || "all"} type="button" aria-pressed={status === item.value}
              className={status === item.value ? "active" : ""} onClick={() => update({ status: item.value })}>
              {item.label} <span className="seg-count">{counts[item.value]}</span>
            </button>
          ))}
        </div>
      </div>
      {!shown.length ? <p className="muted applications-none">No applications match. <button type="button" className="link"
        onClick={() => update({ q: "", status: "" })}>Clear the search</button></p> : <>
      <div className="table-scroll">
        <table className="applicants-table">
          <thead>
            <tr>
              <th>Candidate</th>
              <th>Contact number</th>
              <th>Email ID</th>
              <th>Current company</th>
              <th>College</th>
              <th>Stage</th>
              <th>Applied</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <tr key={row.application_id}>
                <td>
                  <Link className="person-link" to={`/candidates/${row.candidate_id}`}
                    onClick={() => rememberList("Applications", shown.map((item) => item.candidate_id))}>
                    <Avatar name={row.name ?? "Candidate"} />
                    <strong>{row.name ?? "Unnamed candidate"}</strong>
                  </Link>
                </td>
                <td>
                  {row.phone
                    ? <a className="ref-code" href={`tel:${row.phone.replace(/[^+0-9]/g, "")}`}>{row.phone}</a>
                    : <Unrecorded />}
                </td>
                <td>
                  {row.email
                    ? <a href={`mailto:${row.email}`}>{row.email}</a>
                    : <Unrecorded />}
                </td>
                <td>{row.current_company ?? <Unrecorded />}</td>
                <td>{row.college ?? <Unrecorded />}</td>
                <td>
                  <StatusBadge value={row.status} />
                  {row.status === "active" && row.stage_name ? <small>{row.stage_name}</small> : null}
                  {row.unmet_requirements
                    ? <small className="requirement-note">{row.unmet_requirements} requirement{row.unmet_requirements === 1 ? "" : "s"} not met</small>
                    : null}
                </td>
                <td>{formatDate(row.applied_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <footer className="applications-footer">
        <span className="muted">{current * APPLICATIONS_PAGE + 1}–{current * APPLICATIONS_PAGE + visible.length} of {shown.length}</span>
        {pages > 1 && <span className="pager">
          <button type="button" className="secondary" disabled={current === 0} onClick={() => update({ page: String(current - 1) })}>Previous</button>
          <button type="button" className="secondary" disabled={current >= pages - 1} onClick={() => update({ page: String(current + 1) })}>Next</button>
        </span>}
      </footer>
      </>}
    </section>
  );
}


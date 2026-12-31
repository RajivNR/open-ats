# Performance fixes — 25 October 2026

Implemented against `bcaab66a682f88721038e5e8154ed2d05112b7bf`, following the [load review](2026-10-25-load-review.md). Changes are in the working tree. No existing installation was migrated or used for load testing.

## Changes

1. **Search:** materialized scopes carry IDs, filter fields and rank rather than complete candidate rows. Matching joins once into the scope shared by the exact count and page. Family activity aggregates independently; display fields and family enrichment load after pagination. Exact totals, ranking, merge families and RLS remain covered by regressions.
2. **Analytics:** stage history aggregates once per application for stalled/interview reach. Job summaries join that aggregate. Current-stage counts and total durations aggregate by stage before joining the stage vocabulary; the average across stages of the same kind remains weighted by application count.
3. **Job lists:** application counts, hires, latest application dates, stalled cases, overdue feedback and publishing state use grouped calculations. Nonterminal stage visibility is materialized once to prevent repeated RLS lookups per application. Empty jobs retain zero counts.
4. **Boards:** column statistics aggregate only the requested job, retaining empty columns. Card intermediates carry only the fields needed for filtering, ordering and display.
5. **Diagnostics:** request logs record a safe request ID, route template, HTTP status, total time, disconnect observation, authentication, admission, authentication/work-pool acquisition, SQL and read-cleanup time. Error classes are included. Timings accumulate across statements/transactions, and overlapping phases must not be added together. SQL time includes driver/network time; it is not identical to PostgreSQL execution time. SQL text, parameters, credentials and actual profile/link IDs are omitted from these timing records. Uvicorn's separate access log retains its existing behavior.
6. **Cancellation race:** an explicit completion event stops the disconnect watcher even if Starlette's AnyIO cancellation scope consumes task cancellation. Cleanup checks the event before cancelling a connection. A deterministic regression reproduces consumed cancellation and verifies prompt slot release without cancelling completed work.

The load generator sends request IDs and retains them in failure examples, including failures without an HTTP response. Search for the ID in `api.log` to correlate a failure; absence of an application timing record distinguishes failures that were not observed by the middleware, but does not establish their transport cause.

## Fresh confirmations

Same synthetic workload, fifty authenticated accounts/clients, twenty jobs, one API process, ten pooled connections (two for authentication), six expensive-read slots, 60-second request-start windows, ten-second SQL and twenty-second HTTP deadlines. Throughput includes completion/drain time. Foreign-tenant probes passed.

| Candidates | Before attempts / failures | After attempts / failures | Before p95 s | After p95 s | Before successes/s | After successes/s |
|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 8,308 / 0 | 14,003 / 0 | 0.758 | 0.455 | 137.31 | 232.18 |
| 50,000 | 545 / 41 | 1,051 / 0 | 11.848 | 6.332 | 7.15 | 16.05 |

Confirmed: the new large confirmation returned no 503s, SQL timeouts or HTTP timeouts. The earlier large confirmation had forty HTTP 503s and one HTTP timeout. These are separate runs; they establish observed improvement, not a guarantee of zero failures.

At 50,000 candidates, endpoint p95s were 0.984s for boards, 0.550s for jobs, 0.851s for profiles and 0.697s for notes. Search and analytics still exceed the two-second target. Server-side p95 admission waits were 5.67s for searches and 5.56s for analytics. Ordinary work still has measurable pool waits: profile 0.578s, board 0.773s and note 0.678s at p95. Separate phase percentiles cannot be summed to reconstruct a request percentile.

Raw evidence: `.runtime/load-fix-confirmation-six/results.json`, `api.log`, `postgres.log` and `timing-summary.json`. Totals and statuses were independently reconciled with the request timing records.

## Admission comparison

After reducing query cost, four and six read slots were compared sequentially on the retained isolated 50,000-candidate installation, with fresh API processes and sessions and 60-second windows.

| Read slots | Attempts | Successful requests/s | p95 s | Failures |
|---:|---:|---:|---:|---|
| 4 | 830 | 12.39 | 8.471 | One transport ReadError |
| 6 | 1,060 | 16.06 | 6.376 | One transport RemoteProtocolError |

Retained six slots and the existing pool/authentication reserve: lowering admission reduced useful throughput and increased waiting. No pool increase or memory-budget change was made. Neither comparison failure's request ID appeared in the application timing log, and neither was a twenty-second timeout or an HTTP 503. Their transport cause remains unresolved; they are counted as failures rather than retried or omitted.

Evidence: `.runtime/load-fix-admission-comparison/results.json`, `api-4.log`, `api-6.log`.

## Verification and remaining limits

Confirmed: **189 regression tests passed**, including search, analytics, job health, boards/pagination, authentication, HTTP boundaries, notes, hiring reports, hiring-team and adversarial/read permissions. Ruff passed; strict mypy passed across 135 source files. The timing tests also passed after formatting.

Before/after `EXPLAIN (ANALYZE, BUFFERS)` and output comparisons run as `ats_app` on the retained synthetic fixture. Blank/text/filtered searches, analytics, job summaries and boards returned identical results in one transaction. Search temporary writes fell substantially; analytics and jobs still have some temporary writes. Both empty and populated boards are checked separately from pagination/permission regressions.

Populated-job plan comparison (single executions, milliseconds; diagnostic rather than stable latency estimates):

| Query | Before execution ms | After execution ms | Before temporary blocks written | After temporary blocks written |
|---|---:|---:|---:|---:|
| Blank search | 531.95 | 433.26 | 5,283 | 934 |
| Text search | 589.92 | 445.07 | 2,991 | 0 |
| Filtered search | 349.71 | 293.28 | 1,124 | 0 |
| Analytics | 1,278.79 | 1,003.75 | 3,758 | 3,108 |
| Jobs | 725.10 | 224.25 | 0 | 361 |
| Populated board (all statements) | 377.15 | 279.26 | 456 | 0 |

Jobs trade a small materialized intermediate spill for substantially lower execution time. Plans/output checks are retained under `.runtime/load-fix-plans-populated/`; empty-job checks are under `.runtime/load-fix-plans/`.

The first diagnostic after adding logging caught two approximately twenty-second searches with less than 100ms of SQL and sub-second admission waits. Code inspection and a deterministic test confirmed a watcher-cleanup cancellation race. The fresh confirmation after the completion-event fix had no timeouts. **Likely:** this mechanism could also explain the historical isolated analytics timeout, because analytics uses the same dependency. Its historical cause cannot be confirmed without the missing request timing logs.

**Remaining:** the 50,000-candidate/50-active-client workload still misses the provisional two-second overall p95 target. All runs share one Windows host with the generator and database; background jobs, uploads, external providers, browser behavior and production infrastructure remain outside this test. This work does not certify production capacity.

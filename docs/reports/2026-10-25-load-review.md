# ATS load review - 25 October 2026

Application commit: `bcaab66a682f88721038e5e8154ed2d05112b7bf`. Application code was unchanged during testing.

Confirmed: a fresh 12-phase matrix and two fresh 60-second confirmation phases completed. Request, endpoint, status and failure totals were independently reconciled from JSON.

## Test setup

One local Windows host runs the HTTP generator, one API process and PostgreSQL 16. Invented profiles, 20 jobs, 50 authenticated accounts, ordinary recruiter/hiring-manager permissions and RLS are used. Every phase requires a foreign-tenant profile probe to return 404. Ten pooled connections include two reserved for authentication; six expensive reads may run concurrently. SQL timeout is 10 seconds, HTTP timeout 20 seconds, admission wait up to 10 seconds. Clients issue requests without think time. These are concurrent active clients, not human-user counts.

Request mix: 40% candidate search (blank/text/filtered), 20% profiles, 10% each boards, jobs, analytics and note writes. Random sampling varies the observed mix.

Provisional targets: overall p95 <= 2 seconds and failures < 1%. All-attempt percentiles include failures; useful throughput counts successful requests and includes drain time.

## Matrix

| Candidates | Clients | Window s | Attempts | Failures | p95 s | Success/s | Target |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1,000 | 1 | 15 | 706 | 0 (0.00%) | 0.074 | 46.99 | Pass |
| 1,000 | 10 | 15 | 3699 | 0 (0.00%) | 0.110 | 246.36 | Pass |
| 1,000 | 25 | 15 | 3467 | 0 (0.00%) | 0.237 | 228.03 | Pass |
| 1,000 | 50 | 15 | 2404 | 1 (0.04%) | 1.287 | 84.74 | Pass |
| 10,000 | 1 | 15 | 136 | 0 (0.00%) | 0.255 | 9.06 | Pass |
| 10,000 | 10 | 15 | 519 | 0 (0.00%) | 0.614 | 33.86 | Pass |
| 10,000 | 25 | 15 | 574 | 0 (0.00%) | 1.313 | 35.85 | Pass |
| 10,000 | 50 | 15 | 608 | 0 (0.00%) | 2.807 | 36.45 | Fail |
| 50,000 | 1 | 15 | 30 | 0 (0.00%) | 1.108 | 1.97 | Pass |
| 50,000 | 10 | 15 | 126 | 0 (0.00%) | 2.585 | 7.82 | Fail |
| 50,000 | 25 | 15 | 136 | 0 (0.00%) | 6.023 | 6.97 | Fail |
| 50,000 | 50 | 15 | 182 | 4 (2.20%) | 10.864 | 7.43 | Fail |

Raw evidence: `.runtime/load-review-20261025-matrix/results.json`; API/database logs are alongside it.

## Confirmation

| Candidates | Clients | Window s | Attempts | Failures | p95 s | Success/s | Target |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1,000 | 50 | 60 | 8308 | 0 (0.00%) | 0.758 | 137.31 | Pass |
| 50,000 | 50 | 60 | 545 | 41 (7.52%) | 11.848 | 7.15 | Fail |

Raw evidence: `.runtime/load-review-20261025-confirmation/results.json`; API/database logs are alongside it.

## Confirmation endpoint details

| Candidates | Endpoint | Attempts | Errors | All-attempt p95 s | Success p95 s | Statuses |
|---:|---|---:|---:|---:|---:|---|
| 1,000 | analytics | 799 | 0 | 0.865 | 0.865 | `{"200": 799}` |
| 1,000 | board | 809 | 0 | 0.126 | 0.126 | `{"200": 809}` |
| 1,000 | filtered_search | 853 | 0 | 0.730 | 0.730 | `{"200": 853}` |
| 1,000 | jobs | 852 | 0 | 0.143 | 0.143 | `{"200": 852}` |
| 1,000 | note | 799 | 0 | 0.079 | 0.079 | `{"201": 799}` |
| 1,000 | profile | 1663 | 0 | 0.112 | 0.112 | `{"200": 1663}` |
| 1,000 | search | 1704 | 0 | 0.728 | 0.728 | `{"200": 1704}` |
| 1,000 | text_search | 829 | 0 | 0.729 | 0.729 | `{"200": 829}` |
| 50,000 | analytics | 66 | 9 | 12.972 | 13.305 | `{"200": 57, "503": 9}` |
| 50,000 | board | 65 | 0 | 3.469 | 3.469 | `{"200": 65}` |
| 50,000 | filtered_search | 47 | 7 | 11.662 | 11.312 | `{"200": 40, "503": 6, "exception": 1}` |
| 50,000 | jobs | 54 | 0 | 3.642 | 3.642 | `{"200": 54}` |
| 50,000 | note | 46 | 0 | 2.846 | 2.846 | `{"201": 46}` |
| 50,000 | profile | 104 | 0 | 2.338 | 2.338 | `{"200": 104}` |
| 50,000 | search | 115 | 18 | 11.544 | 11.622 | `{"200": 97, "503": 18}` |
| 50,000 | text_search | 48 | 7 | 11.226 | 11.226 | `{"200": 41, "503": 7}` |

## Database evidence at 50,000 candidates / 50 clients

Confirmed: the confirmation phase recorded these most expensive SQL statements. SQL profiles include warmups; these are database execution times, excluding admission and pool waits.

| Query group | Calls | Total execution ms | Mean execution ms | Temporary blocks written |
|---|---:|---:|---:|---:|
| Search | 182 | 186985.49 | 1027.39 | 697846 |
| Analytics | 58 | 130213.30 | 2245.06 | 217964 |
| Job summaries | 55 | 95355.41 | 1733.73 | 0 |
| Board columns | 66 | 26935.16 | 408.11 | 30096 |
| Board cards | 66 | 20882.79 | 316.41 | 0 |

## Prioritized issues and proposed fixes

Fixes below are proposals; this task made no application or schema changes.

1. **P1 - search cost and temporary writes.** Confirmed: search contributes substantial SQL time and temporary-block writes; its latency rises at high concurrency. `src/ats/core/search.py:100-109` materializes full candidate rows twice. Likely: wide intermediate rows and matching/count work contribute to the cost; the profile alone cannot attribute every spill to a particular plan node. **Proposed fix:** obtain `EXPLAIN (ANALYZE, BUFFERS)` for blank, text and filtered searches under `ats_app`; carry only IDs, rank and filter fields through intermediate sets and enrich the selected page. Preserve exact totals, ranking, merged-family behavior and RLS. Recheck plans before any scoped memory tuning.

2. **P1 - analytics cost.** Confirmed: analytics has substantial SQL execution time, temporary writes and high-load tail latency. `src/ats/api/routers/analytics.py:384` contains a per-application stalled-history existence check over a materialized set. Likely: repeated history work contributes, but node-level plans are needed to prove its share. **Proposed fix:** pre-aggregate current/stalled history by application and job, then join once; inspect other aggregates in the same plan. If rollups are required, define freshness and preserve current permission checks before introducing them.

3. **P1 - queue saturation and 503 responses.** Confirmed: the short 50,000/50 phase returned four 503s near the configured ten-second admission wait. The longer confirmation returned 40 HTTP 503s and one filtered-search HTTP timeout, totaling 41 failures in 545 attempts (7.52%). Likely: admission saturation accounts for the 503s; request-level timing is needed to separate admission from pool waits. **Proposed fix:** reduce search/analytics SQL cost first, add timing for authentication, admission, pool acquisition and SQL, then tune the six-read budget against successful endpoint throughput and rejection rate. Retain bounded queues and reserved authentication connections.

4. **P2 - repeated job-summary work.** Confirmed: `src/ats/api/routers/jobs.py:233` uses separate correlated counts/history scans per job and consumes substantial SQL time. **Proposed fix:** aggregate active counts, hires, latest applications, stalled cases and overdue feedback over permitted jobs once, then join those results. Validate empty jobs and all workspace roles.

5. **P2 - board/profile/note latency under pressure.** Confirmed: the short 50,000/50 phase has p95 above two seconds for boards, profiles and notes despite successful responses. Likely: shared database contention contributes; this harness does not separately measure waits. **Proposed fix:** instrument waits, optimize board column aggregation, then assess the ordinary-work reserve under the full mix. Do not infer that a larger connection pool will increase useful throughput.

6. **P2 - isolated 20-second analytics timeout.** Confirmed: one of 224 analytics attempts timed out in the short 1,000/50 phase; no corresponding HTTP error response was recorded. It did not recur in the longer fresh 1,000/50 run: all 8,308 requests succeeded, including 799 analytics calls. The cause remains unresolved. **Proposed fix:** if it recurs, correlate request IDs with admission/pool/SQL/disconnect timing and enforce an end-to-end server deadline; individual wait and statement deadlines do not establish the root cause. Do not label it fixed solely because a rerun passes.

## Validation and limits

Confirmed: both harness runs exited successfully; successful harness exit means measurement completion, not that performance targets passed. Foreign-tenant probes passed in every completed phase. The matrix source manifest is retained in `run-context.json`. No migrations were applied to the existing development installation. Test API and PostgreSQL processes were shut down by the harness.

Assumption: the existing synthetic workload is the intended diagnostic scope. Browser rendering/retries, HTTPS, background jobs, uploads/scanning and external providers are excluded. Same-host load generation can affect results. Short phases and endpoint samples below 20 do not establish stable tail latency; zero observed failures does not guarantee zero failure probability. These findings do not certify production capacity. Final fixes require permission/correctness regressions, the same load rerun, and longer tests on intended deployment infrastructure.

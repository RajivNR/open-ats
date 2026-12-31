# Local API load testing

The latest measurements (Reports cache, administrator visibility shortcut,
mixed and administrator callers) are in
[22 November search and Reports load](reports/2026-11-22-search-and-reports-load.md).

The previous 100,000-profile / 20-client confirmation is in
[30 October performance fixes](reports/2026-10-30-performance-fixes.md).

Earlier query reductions, request timing and 60-second confirmations are in
[25 October performance fixes](reports/2026-10-25-performance-fixes.md).

Earlier P1 changes and before/after validation are recorded in
[P1 performance fixes](reports/2026-10-25-p1-performance-fixes.md), including the remaining
50,000-candidate latency limits.

Run the isolated test with the project's virtualenv Python:

```sh
python scripts/load_test.py --pg-bin /usr/lib/postgresql/16/bin
```

On Windows:

```powershell
.venv/Scripts/python.exe scripts/load_test.py --pg-bin .tools/postgres/pgsql/bin
```

It creates a new loopback-only PostgreSQL cluster, applies the migrations,
seeds invented people, starts a real API process and drives it over HTTP. It
never uses the caller's `DATABASE_URL` or an existing installation. Processes
are stopped on exit. The generated database, API/database logs and JSON/Markdown
results remain under `.runtime/load-test-<UTC time>/` for inspection.

A small harness check:

```sh
python scripts/load_test.py --pg-bin /usr/lib/postgresql/16/bin --sizes 100 --clients 1 2 --seconds 2 --jobs 5
```

Use `--sizes`, `--clients`, `--seconds`, `--jobs` and `--output` to set a larger
run. `--output` must name a new directory. PostgreSQL must include
`pg_stat_statements`, which is enabled only in this new test cluster.
`--accounts` keeps the seeded user count fixed when comparing different
concurrency settings; it must be at least the largest `--clients` value.
`--account-role` sets the measured callers' role: `mixed` (default, one hiring
manager to three recruiters, as in every earlier run), `admin`, `recruiter` or
`hiring_manager`. Owners and administrators skip the per-person visibility set
(0153), so compare like with like.
`--read-work-mem-mb` (16, from 1 to 64) controls the transaction-local
sort/hash memory for admitted search/report reads. It is per operation,
not a total memory limit; see the database budgeting notes in deployment.md.
Results record that setting and hashes of application and migration sources.

## Workload and interpretation

Defaults are 1,000, 10,000 and 50,000 candidates, twenty jobs, and 1, 10, 25 and
50 concurrent clients. Each measured phase starts requests for fifteen seconds
and waits for those attempts to finish. This is a short diagnostic test. After
addressing failures, use longer phases and a separate load-generator host for
capacity planning.

Each client has a distinct authenticated session. Callers are recruiters or
hiring managers assigned to the jobs, so ordinary row-level access checks apply.
The application uses a total ten-connection budget and one API process. The
current configuration reserves two connections for session checks and runs
up to seven expensive reads at once, leaving one ordinary work connection.
Use `--read-concurrency 6` to compare with the 25 October configuration.
Use `--read-concurrency 2` to retain the earlier two-read admission limit for
a controlled comparison. Earlier results below used that earlier limit.
Constraints, database triggers and audit logging remain enabled while seeding.
Profiles have email, phone, work experience, education and two skills. The
overall application mix is 70% active, 20% rejected and 10% hired. The synthetic
job assignment makes some boards larger than others; this is not a sample of
real customer traffic.

The request mix is 20% empty candidate search, 10% text search, 10% filtered
search, 20% profile reads, and 10% each for boards, job lists, analytics and
creating notes. There is no think time: concurrency means active API clients,
not a claimed number of human users. A foreign candidate probe checks the
tenant boundary before each phase.

Each SQL statement has a test-specific ten-second deadline and each HTTP
request a twenty-second timeout. Both are configurable. These limits bound an
overloaded run; error counts under these deadlines are not assertions that an
installation without those limits will return the same errors. The client,
API and database share one host. HTTPS, browser rendering, background jobs,
external services, uploads and antivirus scanning are excluded.

The provisional targets are p95 at or below two seconds and fewer than 1%
failed attempts. They are investigation thresholds, not a support guarantee.
Percentiles include failed and timed-out attempts. Sample counts matter:
phases or endpoints with fewer than twenty observations do not yield a stable
p95 estimate. `requests_per_second` includes failures;
`successful_requests_per_second` reports useful completions in the current
harness. Successful process exit means the measurement completed, not that
the performance targets passed.

`results.json` records aggregate and per-endpoint times, errors, response byte
counts, unmeasured warmups and the most expensive SQL statements. SQL profiles
include warmups. The current harness waits for outstanding database work to
drain between phases and records source hashes for the harness and fixture.

## First diagnostic run: 25 October 2026

Application commit: `2e4eddbc71f0bbc050b57ca978aa0c80cbe02f9d`.
The host was Windows with 24 logical processors and approximately 32 GiB RAM;
PostgreSQL had 128 MB shared buffers. This run used the workload and deadlines
above. It preceded the explicit between-phase drain check, so overloaded later
phases can include effects of outstanding requests. Use it to identify failure
modes, not to certify throughput or a production user limit.

The 1,000-candidate phases completed without errors. p95 grew from about
0.72 seconds with one client to 1.59 seconds with ten, 2.21 seconds with
twenty-five and 3.40 seconds with fifty. Throughput plateaued around 23 attempts
per second above ten clients.

At 10,000 candidates, the single-client phase completed only eight requests,
with an observed maximum of about seven seconds. Ten clients produced a p95
of about 17.35 seconds and one failure among 35 attempts. Twenty-five and fifty
clients produced extensive timeouts. The 50,000-candidate phases also timed out,
including a single-client analytics request. Low-completion phases do not
provide reliable percentile estimates.

Candidate search's result query and its count query dominated recorded SQL
execution time. Analytics also became expensive. Under concurrent load,
otherwise short profile/note requests became slow as well. This is consistent
with expensive queries occupying the shared connection pool; it does not by
itself prove that increasing the pool would improve useful throughput.

Priorities before larger deployments:

1. Inspect search plans under the application role and representative filters;
   reduce repeated per-candidate ranking, merge-family lookups and count work.
2. Profile analytics queries and reduce repeated scans of the same history.
3. Review unbounded board payloads and establish a practical paging/loading
   strategy for large pipelines.
4. Handle database cancellation cleanly under configured deadlines, with a
   retryable response rather than an unhandled server error.
5. Repeat the same workload after each change, preserving permissions and
   search behavior. Then run longer tests on the intended Linux deployment
   with a separate load generator and background work enabled.

## Diagnostic matrix

The first matrix below predates the following changes and remains the baseline.
The post-change matrix and confirmation are recorded in the rerun section:

- Search now scans each matching child table once, combines matches by canonical
  candidate, reuses the matching set for count and results, and enriches only
  the selected page. Merge-aware ranking, filters and RLS remain in force.
- Analytics uses one materialized, RLS-scoped application set shared by all
  aggregates. Weekly counts use grouped scans, and interview reach is computed
  once for source and campaign reports.
- Search and analytics share a per-process admission limit (default two active
  requests, one per person), applied after sign-in is checked and before a
  database connection is taken. Excess reads wait up to `DB_READ_WAIT_SECONDS`
  (10) for a turn, then receive 503 with `Retry-After: 2`, which the web app
  retries. A read whose client has gone gives up its turn, and a running one
  has its query cancelled. Pool queues and waits are also bounded; they return
  503. The results below were measured before reads waited for a turn, when
  excess reads were refused at once, so their 503 counts overstate refusals.
- Search and analytics statements default to a 15-second database deadline.
  Cancellation rolls back the transaction and returns 504 without database
  details. Other requests, including exports, bulk actions and erasure, and
  background work keep the server's own setting.
- Boards return at most 50 cards per stage by default; a reload after a change
  asks for as many as were showing (maximum 1000) and pins the moved card so it
  stays in view. Stage totals cover the full board. Load-more controls follow a
  cursor per stage, so cards moved in between are neither skipped nor
  repeated, and fetch only cards. Name, tag and waiting filters search the full
  matching board.

These changes have correctness coverage. The rerun reports successful request
throughput and 503/504 rates separately: rejecting excess work is backpressure,
not evidence that the same workload now succeeds. Production capacity remains
unvalidated. Pool and admission limits are per API process; increasing worker
count increases total database demand.

The p95 column includes timeouts; low-count rows are observations, not stable percentile estimates.

| Candidates | Clients | Attempts | p95 seconds | Errors |
|---:|---:|---:|---:|---:|
| 1,000 | 1 | 78 | 0.72 | 0 (0.00%) |
| 1,000 | 10 | 374 | 1.59 | 0 (0.00%) |
| 1,000 | 25 | 396 | 2.21 | 0 (0.00%) |
| 1,000 | 50 | 403 | 3.40 | 0 (0.00%) |
| 10,000 | 1 | 8 | 6.99 | 0 (0.00%) |
| 10,000 | 10 | 35 | 17.35 | 1 (2.86%) |
| 10,000 | 25 | 54 | 20.01 | 12 (22.22%) |
| 10,000 | 50 | 70 | 20.04 | 33 (47.14%) |
| 50,000 | 1 | 3 | 20.01 | 1 (33.33%) |
| 50,000 | 10 | 26 | 20.02 | 10 (38.46%) |
| 50,000 | 25 | 35 | 20.02 | 22 (62.86%) |
| 50,000 | 50 | 69 | 20.03 | 58 (84.06%) |

## Independent confirmation

A fresh 10,000-candidate installation was tested for a 60-second request-start
window with ten clients and fifty accounts. The current harness explicitly
waited for outstanding database work to drain. This run completed 144 attempts:
126 succeeded and 18 failed (12.5%). Observed p95 was 17.74 seconds, with about
1.84 successful requests per second including client completion time. It missed
both provisional targets. The same ten-second SQL and twenty-second HTTP
deadlines applied. These results independently confirm the need to optimize
this workload; they remain local API measurements.

## Rerun after performance changes: 25 October 2026

The twelve-phase local matrix was repeated on application commit `737e88c`,
followed by a fresh 60-second confirmation at 10,000 candidates and ten clients.
Both used fifty authenticated accounts, twenty jobs, one API process, the
ten-connection pool, a ten-second SQL deadline and a twenty-second HTTP timeout.
All databases were new synthetic installations; tenant probes passed.

The changes improved useful throughput and kept notes and profiles responsive,
but the workload still fails the provisional latency/error targets. Large
numbers of requests are rejected with 503; some admitted work times out with
504. Faster rejection is not successful service capacity.

### Repeated diagnostic matrix

Useful throughput counts successful completions and includes completion time
in the denominator. p95 below includes failed attempts. These short phases
are diagnostic, and low sample counts cannot establish tail latency.

| Candidates | Clients | Before success/s | After success/s | Before p95 s | After p95 s | Before failures | After failures |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 1 | 5.19 | 6.11 | 0.72 | 0.54 | 0.00% | 0.00% |
| 1,000 | 10 | 23.81 | 155.09 | 1.59 | 0.13 | 0.00% | 49.21% |
| 1,000 | 25 | 23.77 | 154.20 | 2.21 | 0.24 | 0.00% | 49.62% |
| 1,000 | 50 | 22.58 | 36.74 | 3.40 | 0.48 | 0.00% | 93.84% |
| 10,000 | 1 | 0.52 | 0.99 | 6.99 | 4.56 | 0.00% | 0.00% |
| 10,000 | 10 | 1.37 | 9.24 | 17.35 | 2.27 | 2.86% | 51.18% |
| 10,000 | 25 | 1.24 | 10.30 | 20.01 | 3.40 | 22.22% | 45.71% |
| 10,000 | 50 | 1.10 | 9.92 | 20.04 | 0.06 | 47.14% | 97.74% |
| 50,000 | 1 | 0.08 | 0.13 | 20.01 | 10.03 | 33.33% | 33.33% |
| 50,000 | 10 | 0.47 | 3.18 | 20.02 | 7.34 | 38.46% | 47.15% |
| 50,000 | 25 | 0.42 | 2.74 | 20.02 | 0.02 | 62.86% | 96.39% |
| 50,000 | 50 | 0.33 | 2.36 | 20.03 | 0.03 | 84.06% | 99.60% |

### Independent 60-second confirmation

Before: 126 successful requests out of 144, 1.84 successes/s, 12.50% failures, and 17.74s p95 across all attempts.
After: 1250 successful requests out of 2590, 19.82 successes/s (10.74 times the earlier useful throughput), 51.74% failures, and 1.34s p95 across all attempts.
After-run p95 for successful requests only: 1.49s. The earlier harness did not capture that statistic, so a direct successful-only
p95 comparison is unavailable.

After-run HTTP status counts: `{"200": 1005, "201": 245, "503": 1340}`.

| Endpoint | Before success/s | After success/s | After successes/attempts | After success-only p95 s | After 503 | After 504 |
|---|---:|---:|---:|---:|---:|---:|
| analytics | 0.161 | 0.063 | 4/264 | 9.404 | 260 | 0 |
| board | 0.234 | 4.249 | 268/268 | 0.873 | 0 | 0 |
| filtered_search | 0.102 | 0.079 | 5/247 | 7.067 | 242 | 0 |
| jobs | 0.161 | 3.630 | 229/229 | 1.579 | 0 | 0 |
| note | 0.220 | 3.884 | 245/245 | 0.020 | 0 | 0 |
| profile | 0.351 | 7.625 | 481/481 | 0.023 | 0 | 0 |
| search | 0.469 | 0.174 | 11/548 | 2.090 | 537 | 0 |
| text_search | 0.146 | 0.111 | 7/308 | 8.368 | 301 | 0 |

Successful throughput decreased for all four expensive endpoint groups
(blank, text and filtered search, plus analytics). The admission policy protects
lighter requests by rejecting most search/report attempts; overall throughput
gains must not be described as improved search/report capacity.

Endpoint percentiles with fewer than twenty successful observations remain
descriptive observations, not reliable p95 estimates. The admission limit
changes the successful workload mix: many expensive reads are refused while
lighter requests complete. Boards also now return bounded pages. Higher total
useful throughput therefore does not prove higher search/report capacity.

Next work is to reduce the remaining permission-aware search, analytics, job
summary and board-summary costs, then tune admission using successful endpoint
throughput and rejection rates. Keep controlled timeout/overload handling.

The current harness additionally records successful-only percentiles. This
measurement-only change was made after the matrix and before the confirmation;
each result records its harness hash. The original matrix lacked explicit
between-phase draining; the earlier and new confirmations both include it.
These are same-host local measurements, with HTTPS and background work disabled.

Local raw artifacts (ignored by Git):

- Matrix: `.runtime/load-after-737e88c-matrix-20261025T070937Z/`.
- Confirmation: `.runtime/load-after-737e88c-confirmation-20261025T071909Z/`.

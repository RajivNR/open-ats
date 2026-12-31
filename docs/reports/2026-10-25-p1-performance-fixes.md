# P1 performance fixes and validation - 25 October 2026

Implemented changes:

Measured application source matches commit `cd22a82`; source hashes are retained
with the raw results.

1. Search and analytics permissions: migration `0105_set_based_read_permissions.sql` computes permitted job/candidate IDs as sets. Profile and history read policies reuse those sets, retaining tenant isolation, merged-family visibility and the existing write rules. The helpers take no caller-supplied identity, use a fixed search path, and deny PUBLIC execution.
2. Search: matching shares one permitted-candidate set across all sources, canonicalizes matched aliases in a join, preserves ranking and exact totals, and enriches the selected page. Ranking tests now execute as ats_app with a real authenticated fixture identity.
3. Analytics: applications, stage history, decisions and permitted stages are materialized once with only required columns. Current-stage aggregation uses application status already carried in scoped history, eliminating a join that performed roughly 56 million comparisons for 7,000 active applications in the 10,000-candidate plan. Expensive-read transactions also force a custom plan for the current filter values: a genuinely prepared generic plan timed out after 20 seconds while the corresponding custom plan completed in 0.32 seconds. Ordinary transactions retain automatic planning.
4. Admission and pool protection: ordered waiting skips people already running, handles cancellation/disconnects and bounds queue length. Two of the ten total connections are reserved for session/API-key resolution. Six expensive reads can run concurrently, leaving two ordinary work connections at the defaults. No session or permission cache was added.

## Repeatable measurements

Confirmed: both final load runs completed, and request/status/error totals were independently checked. Every phase requires a foreign-candidate probe to return 404. The matrix uses 15-second request-start windows; confirmation uses a new database and a 60-second window. Fifty accounts, twenty jobs, one API process, 10-second SQL deadline and 20-second HTTP timeout apply throughout.

The previous run used two expensive-read slots and one ten-connection pool. The final run uses six expensive-read slots and a ten-connection total budget split into eight work and two authentication connections. Query, admission and pool changes are assessed together; these figures do not isolate each change.

| Candidates | Clients | Before p95 s | After p95 s | Before errors % | After errors % | Before success/s | After success/s |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 1 | 0.48 | 0.08 | 0.00 | 0.00 | 7.64 | 43.64 |
| 1,000 | 10 | 3.43 | 0.12 | 0.87 | 0.00 | 13.43 | 215.38 |
| 1,000 | 25 | 9.63 | 0.25 | 4.20 | 0.00 | 15.11 | 218.81 |
| 1,000 | 50 | 10.01 | 0.48 | 51.54 | 0.00 | 15.21 | 210.20 |
| 10,000 | 1 | 4.98 | 0.25 | 0.00 | 0.00 | 0.96 | 9.21 |
| 10,000 | 10 | 10.04 | 0.38 | 21.43 | 0.00 | 1.35 | 53.45 |
| 10,000 | 25 | 10.06 | 0.88 | 39.80 | 0.00 | 2.24 | 53.46 |
| 10,000 | 50 | 10.25 | 1.88 | 77.52 | 0.00 | 4.03 | 55.41 |
| 50,000 | 1 | 10.03 | 1.09 | 33.33 | 0.00 | 0.13 | 1.94 |
| 50,000 | 10 | 17.47 | 1.72 | 45.71 | 0.00 | 0.57 | 12.70 |
| 50,000 | 25 | 12.57 | 4.48 | 47.37 | 0.00 | 1.60 | 10.27 |
| 50,000 | 50 | 0.05 | 7.93 | 97.55 | 0.00 | 2.01 | 10.77 |

Confirmed: 10/12 matrix phases met both provisional targets (p95 <= 2s and failures < 1%).

## Independent 10,000-candidate / 10-client confirmation

Before: 135/172 succeeded, 21.51% failures, 10.06s p95, 1.94 successful requests/s.

After: 3274/3274 succeeded, 0.00% failures, 0.37s p95, 0.37s successful-only p95, 54.30 successful requests/s.

Final confirmation statuses: `{"200": 2948, "201": 326}`.

| Endpoint | Attempts | Failures | Successful p95 s | Status counts |
|---|---:|---:|---:|---|
| analytics | 344 | 0 | 0.41 | `{"200": 344}` |
| board | 349 | 0 | 0.17 | `{"200": 349}` |
| filtered_search | 302 | 0 | 0.24 | `{"200": 302}` |
| jobs | 308 | 0 | 0.42 | `{"200": 308}` |
| note | 326 | 0 | 0.08 | `{"201": 326}` |
| profile | 616 | 0 | 0.14 | `{"200": 616}` |
| search | 657 | 0 | 0.26 | `{"200": 657}` |
| text_search | 372 | 0 | 0.27 | `{"200": 372}` |

## Correctness checks

- Final rerun on the measured source: all 73 affected planning, permission, adversarial-access, search, analytics and capacity regressions passed (`.runtime/p1-final-regressions.log`).
- The initial broad backend run had 885 passes and one policy-helper planning failure. The helper was corrected; the previously failing guard passes in the final rerun.
- Lint, strict type checks and API type generation passed. The generated API schema was unchanged. Real request tests verify custom planning for expensive reads and automatic planning for ordinary requests.
- New regressions compare set-based permissions with the existing helpers for all six workspace roles, merged families, foreign candidates, team removal and membership deactivation, including prepared-plan reuse. They also check ordered/cancelled waiting and authentication while every work connection is held.

Raw artifacts: `.runtime/p1-validated-matrix/` and `.runtime/p1-validated-confirmation/`. The source manifest is `.runtime/p1-validated-matrix/run-context.json`. Earlier `p1-fixed-matrix` and `p1-load-diagnostic` runs are diagnostic iterations, superseded by these final runs.

## Deployment and remaining limits

Apply migration 0105 with the normal migration command before starting this application version. No existing installation was modified by this task. Settings and queue limits are documented in deployment.md and .env.example. Connection/read limits apply per API process; more workers increase total database demand.

These same-host Windows API tests exclude HTTPS, browser rendering/retries, uploads/scanning, external providers and background work. p95 includes failed attempts unless labelled successful-only. Endpoint samples below twenty do not establish stable tail latency. Successful throughput includes completion time in its denominator. Provisional target failures in the table remain capacity limits, not fixed or certified workloads. Long Linux tests with a separate generator and background jobs are still needed for deployment capacity planning.

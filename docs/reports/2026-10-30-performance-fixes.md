# Performance changes for 100,000 candidate profiles

These changes follow the [100,000-profile / 20-client load test](2026-10-30-load-test-100k-20-clients.md).

## Implementation

- Profile reads and search-page enrichment use a transaction-local candidate-ID scope. Migration 0110 narrows readable-ID construction to the requested families, applying the existing access helper to each. Broad searches retain set-based permissions. Nested reads restore the previous scope; transaction rollback removes local settings after SQL failures. No permissions are cached between statements or requests.
- Search matching, exact totals and page selection share one statement. Page enrichment then reads only the selected families under their current permissions. Contact, skill and experience changes between those two statements can appear in enrichment; totals and ordering describe the selection snapshot. Empty and out-of-range pages retain exact counts.
- Job, status and stage filters build a set of matching canonical candidates from permitted applications once. All three filters still refer to the same application. Simple searches avoid copying an additional full candidate scope; correlated child filters retain materialization to avoid the observed bad plan.
- Migration 0112 collects tenant-scoped matches before joining the readable-ID set once, then resolves child matches to their canonical profile. Full-text ranking and family visibility are retained.
- Analytics carries application timestamps through its shared history sets, removes repeated application joins and excludes decision types/time ranges unused by the charts. Results remain live; no cached report summaries or freshness delay are introduced.
- Migration 0111 evaluates the exact standard tenant-policy identity expression once per statement. It retains the tenant comparison and write check and leaves specialized policies intact. Prepared statements reevaluate identity on each execution.
- Admitted search/report reads use configurable `DB_READ_WORK_MEM_MB` (default 16, range 1–64). Ordinary transactions retain the database's setting. This is per sort/hash operation; total demand depends on the plan, hash-memory multiplier, concurrent reads and API processes. The load harness exposes the setting and records source hashes.

## Deployment

Apply migrations 0110–0112 using the normal migration runner before starting this version. Only isolated synthetic databases were migrated during development. See [deployment configuration](../deployment.md) for memory and connection budgeting.

## Fresh five-minute confirmation

Confirmed: 100,000 profiles were independently counted in the isolated database; 20 authenticated clients completed 3,519 measured requests with 0 failures (0.00%). The request-start window was 300 seconds; elapsed time including client drain was 302.75 seconds. Foreign-tenant access returned the required 404. All eight warmups succeeded.

| Metric | Before | After |
|---|---:|---:|
| Successful requests/s | 6.910 | 11.620 |
| p50 seconds | 1.413 | 0.920 |
| p95 seconds | 6.171 | 4.226 |
| p99 seconds | 6.814 | 5.001 |
| Error percent | 0.000 | 0.000 |

Useful throughput increased 1.68 times; observed p95 fell 31.51%. The provisional p95 <= 2 seconds target still failed; the errors < 1% target passed. No retries or failed attempts were removed from the measurements.

| Endpoint | Attempts | Errors | Before p95 s | After p95 s |
|---|---:|---:|---:|---:|
| analytics | 334 | 0 | 7.015 | 5.084 |
| board | 336 | 0 | 1.297 | 0.811 |
| filtered_search | 350 | 0 | 5.690 | 4.089 |
| jobs | 353 | 0 | 1.167 | 0.750 |
| note | 346 | 0 | 0.618 | 0.370 |
| profile | 735 | 0 | 1.309 | 0.397 |
| search | 707 | 0 | 5.628 | 3.944 |
| text_search | 358 | 0 | 5.957 | 4.864 |

## Admission and memory comparison

Sequential 60-second diagnostic windows on the retained synthetic fixture, with new API processes/sessions per phase and 20 clients. These are short comparisons rather than isolated causal estimates; the fresh five-minute run above validates the chosen configuration. The pool remains ten connections including two for authentication; seven read slots leave one ordinary-work connection.

| Read slots | Work memory MB | Success/s | p95 s | Errors |
|---:|---:|---:|---:|---:|
| 4 | 16 | 8.06 | 5.530 | 0 |
| 6 | 16 | 9.51 | 4.632 | 0 |
| 4 | 32 | 7.74 | 5.861 | 0 |
| 6 | 32 | 9.04 | 5.030 | 0 |
| 7 | 16 | 17.03 | 2.649 | 0 |

Retained seven read slots and 16 MB. Increasing memory to 32 MB did not improve the observed four/six-slot runs. Pool size and authentication reserve were not increased. The longer confirmation did not reproduce the short seven-slot phase's 17.03 successes/s or 2.649s p95; use the longer result for the before/after conclusion.

## Remaining latency limit

Confirmed: all four search/report groups still exceed the two-second p95 target. Server timings, including warmups, show p95 admission waits of 2.789 seconds for search and 2.783 seconds for analytics, with SQL p95 of 1.619 and 2.231 seconds respectively. These component percentiles cannot be added. Profiles, notes, boards and job lists remain below one second at p95 in this confirmation. Likely: further permission-aware search/aggregation work is needed to reduce occupied read slots and queue delays. This run does not establish that a larger pool would help, or that the application meets the provisional 100,000-profile / 20-client latency target.

## Verification and limits

Confirmed: 915 backend tests passed. The final search/scope refinements passed a subsequent 136-test focused rerun; the final admission default also received a separate capacity/permission rerun. Lint and strict typing passed. Old/new search, analytics, job-list and board outputs matched in a single transaction on the retained fixture. Tests include all six roles, merged families, foreign IDs, membership/team revocation, nested scope restoration, SQL-error rollback and generic prepared statements switching tenant/user identity.

Client endpoint/status/error/byte totals reconcile, and server response totals independently reconcile with measured client responses plus warmups. Application and migration hashes match the measured sources; the executed harness snapshot matches its recorded hash. Test processes stopped after the run.

Assumption: the original synthetic API mix is the intended workload. Both runs share one Windows host for generator, API and PostgreSQL, with no think time. Uploads/parsing/scanning, external services, background jobs, HTTPS and browser rendering are excluded. The seven-slot setting reduces the ordinary-work reserve from two to one within the unchanged pool. These results are local measurements, not production capacity certification; resource budgets need validation on the deployment host. Component timing percentiles cannot be added to reconstruct total p95.

Raw artifacts: `.runtime/load-100k-20users-fixed-confirmation-20261030/` (results, API/database logs, timing summary, source hashes, verification and executed harness/runner snapshots); tuning under `.runtime/100k-fix-tuning-final/` and `.runtime/100k-fix-tuning-seven/`; query comparisons under `.runtime/100k-comparison/`. The database was freshly seeded under `.runtime/load-100k-20users-fixed-20261030/`. Its initial measured phase overlapped an unintended read-only file traversal and is excluded from the before/after conclusion. The reported confirmation reused that fixture with a new API process and fresh authenticated sessions after the traversal stopped.

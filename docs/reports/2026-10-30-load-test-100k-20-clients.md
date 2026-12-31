# ATS load test: 100,000 profiles and 20 concurrent clients

Application commit: `2353ebc00ab8dd4738393849b80c2e086b1a7bc6`. Run started `2026-10-30T16:25:40.373104+00:00`.

Confirmed: the five-minute request-start window completed with 2,110 attempts, 0 failures (0.00%), 6.91 successful requests/second and 6.171s overall p95. Elapsed time including client drain: 305.25 seconds.

Provisional targets: p95 <= 2 seconds and failures < 1%. Latency: FAIL; error rate: PASS.

## Setup

Fresh loopback-only PostgreSQL installation with 100,000 synthetic profiles, 20 jobs, 20 authenticated client accounts and one API process. Normal constraints, triggers, audit logging and row-level permissions remain enabled. Ten pooled connections include two reserved for authentication; six expensive reads can run concurrently. SQL deadline: 10 seconds; HTTP timeout: 20 seconds; admission wait: up to 10 seconds. Clients issue requests without think time.

Mix: 20% blank search, 10% text search, 10% filtered search, 20% profiles, 10% each boards, jobs, analytics and note creation. Random sampling varies observed counts.

## Endpoint measurements

| Endpoint | Attempts | Errors | p50 s | p95 s | p99 s | Success/s |
|---|---:|---:|---:|---:|---:|---:|
| analytics | 213 | 0 | 6.107 | 7.015 | 7.385 | 0.70 |
| board | 214 | 0 | 0.724 | 1.297 | 1.478 | 0.70 |
| filtered_search | 201 | 0 | 4.713 | 5.690 | 6.236 | 0.66 |
| jobs | 200 | 0 | 0.658 | 1.167 | 1.347 | 0.66 |
| note | 208 | 0 | 0.112 | 0.618 | 0.710 | 0.68 |
| profile | 441 | 0 | 0.813 | 1.309 | 1.413 | 1.44 |
| search | 422 | 0 | 4.699 | 5.628 | 6.138 | 1.38 |
| text_search | 211 | 0 | 5.063 | 5.957 | 6.269 | 0.69 |

## Bottleneck evidence

Confirmed: search and analytics miss the two-second p95 target, while boards, job lists, profiles and notes pass it in this run. Server timing samples, including warmups, show p95 admission waits of 4.212 seconds for searches and 4.216 seconds for analytics. Their p95 SQL times are 1.707 and 2.739 seconds respectively. These component percentiles must not be summed to reconstruct total p95. Ordinary-work p95 pool waits range from 0.541 to 0.604 seconds across boards, jobs, profiles and notes.

Likely: reducing search/analytics execution cost would reduce occupied read slots and queue delays; this run does not establish that increasing pool or read concurrency would improve throughput. A controlled comparison is needed before changing those limits.

## Validation and evidence

Confirmed: all 200 seed batches completed, ending at 100,000 profiles. Endpoint request/error counts, HTTP status totals and the error percentage reconcile with the overall result. Server response counts reconcile independently with client responses plus the eight warmups. The foreign-tenant profile probe returned the required 404 before measurement. The harness completed and stopped its API and database processes.

Measured HTTP statuses: `{"200": 1902, "201": 208}`.

Artifacts: `.runtime/load-100k-20users-20261030/results.json`, `results.md`, `api.log`, `postgres.log`, `timing-summary.json`; console output: `.runtime/load-100k-20users-20261030-console.log`. Harness and fixture hashes are in the JSON.

## Limits

Assumption: "1L resumes" means 100,000 stored candidate profiles for this diagnostic. Resume files, upload/parse throughput, antivirus scanning, background jobs, browser rendering, HTTPS and external providers are excluded. API, database and generator share one Windows host. These measurements describe this local API workload and do not certify production capacity. Twenty continuously active clients do not directly represent twenty people with pauses between actions.

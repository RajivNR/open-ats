# Search and Reports under load: 22 November 2026

Application base: `42b2dca`. Changes measured: the Reports dashboard cache
(`ANALYTICS_CACHE_SECONDS`, `src/ats/api/report_cache.py`) and migration
`0153_cheaper_candidate_visibility.sql`. "After" runs used the uncommitted
working tree on that base; each `results.json` records source hashes.

All runs: fresh loopback-only PostgreSQL with 100,000 synthetic profiles,
20 jobs, 20 authenticated clients with no think time, one API process, ten
pooled connections (two reserved for sign-in), seven read slots, 16 MB read
work memory, five-minute request window. Client, API and database share one
Windows host, with HTTPS, background jobs and uploads excluded. These are local
diagnostic measurements, not a capacity certification.

## Starting point

A repeat of the 30 October workload on `42b2dca` (119 commits later) completed
3,348 requests with no errors: 11.04 successful requests/s, p95 3.97 s
(30 October: 11.62/s, 4.23 s). Profiles, notes, boards and job lists stayed
under one second at p95; the three searches and analytics were at 3.8–4.4 s.

## What the query plans showed

Each query alone, under the application role, at 100,000 profiles:

| Query | Time | Where it went |
|---|---:|---|
| Blank search | 510 ms | 175 ms building `readable_candidate_ids()` (every visible candidate), 350 ms building the full visible list that ordering needs; the exact count about 16 ms |
| Text search ("Python") | 850 ms | 405 ms in `candidate_search_matches`; the visible set built twice, inside the match function and again by the candidate policy |
| Analytics (90 days) | 900 ms | Spread over 13 aggregates; no single hot spot. A 12 MB materialized CTE spills once |

Consequences:

- **A capped count was not built.** Counting is about 3% of a search; the
  ordered page needs the full visible list either way.
- **The visible set cannot simply be built once per text search.** The match
  function has to check visibility before merging child profiles into their
  winner, or a match on an alias nobody may see would surface its winner.
- **A stored `last_activity_at` was not built.** Search orders by activity on
  applications the caller can see. A column holding activity across every
  application would reveal, through ordering, activity on jobs the caller
  cannot see (a confidential role, for example). That is a product decision.
- **A leaner `readable_candidate_ids()` for recruiters measured slower** (it
  read candidates once per application) and was dropped.

## Changes

1. **Reports dashboard cache.** One person's answer for one period and job is
   reused for `ANALYTICS_CACHE_SECONDS` (default 60; 0 turns it off). A repeat
   visit is answered before a read slot is taken. Keys include organization,
   user and parameters. Trade-off: Reports can be up to that long behind,
   including after a removed job assignment.
2. **Owners and administrators skip the visibility set (0153).**
   `reads_all_candidates()` is asked once per statement in the candidate policy
   and the seven profile-detail policies; only other people's queries build the
   set. `readable_candidate_ids()` already returned every candidate in the
   organization for these roles, so nobody's access changes. The match
   function skips its visibility join for them too.

Alternating old and new policies in one session (three rounds, medians):

| Caller | Query | Old | New |
|---|---|---:|---:|
| Admin | Blank search | 310 ms | 268 ms |
| Admin | Text search | 493 ms | 421 ms |
| Recruiter | Blank search | 558 ms | 487 ms |
| Recruiter | Text search | 947 ms | 835 ms |

The recruiter path is unchanged in code; its difference is within this host's
run-to-run variation.

## Load results

The harness gained `--account-role`; earlier runs and "mixed" are one hiring
manager to three recruiters.

| Run | Requests | Success/s | p50 s | p95 s | p99 s | Errors |
|---|---:|---:|---:|---:|---:|---:|
| Mixed, before | 3,348 | 11.04 | 0.94 | 3.97 | 4.35 | 0 |
| Mixed, after | 3,784 | 12.50 | 0.64 | 3.96 | 4.44 | 0 |
| Admin, before | 5,095 | 16.84 | 1.36 | 2.76 | 3.12 | 0 |
| Admin, after | 8,461 | 28.05 | 0.31 | 1.87 | 2.22 | 0 |

Per endpoint, p95 seconds (p50 in brackets for analytics):

| Endpoint | Mixed before | Mixed after | Admin before | Admin after |
|---|---:|---:|---:|---:|
| analytics | 4.07 (3.47) | 3.75 (0.01) | 3.27 (2.66) | 2.36 (0.01) |
| search | 3.78 | 3.83 | 2.51 | 1.92 |
| text_search | 4.44 | 4.56 | 2.90 | 2.13 |
| filtered_search | 4.08 | 4.23 | 2.55 | 1.88 |
| board | 0.91 | 1.07 | 0.51 | 0.43 |
| jobs | 0.64 | 0.75 | 0.55 | 0.50 |
| profile | 0.39 | 0.46 | 0.26 | 0.25 |
| note | 0.37 | 0.43 | 0.26 | 0.25 |

Confirmed:

- With administrators, the run met both provisional targets (p95 ≤ 2 s,
  errors < 1%) for the first time at this size: 1.67 times the useful
  throughput, p95 down 32%.
- Analytics' median fell to about 10 ms for both role mixes; its p95 is the
  first visit per person per minute, which still computes in full.
- For recruiters and hiring managers, overall throughput rose 13% and the
  median fell by a third, because analytics stopped occupying read slots. The
  three searches did not improve and still miss the target at about 3.8–4.6 s;
  lighter endpoints rose slightly as more requests completed.

Likely: further gains for non-administrators need a different approach to
ordering and counting under per-person visibility (see the stored-activity
decision above), not more connections or read slots.

## Validation

1,164 backend tests passed with both changes, including new tests for the
cache (a repeat visit takes no read slot, entries are per person and period,
the cache can be turned off) and for `reads_all_candidates()` across roles and
an inactive administrator, through both the candidate and profile-detail
policies. The existing role-by-role test that the live policy returns exactly
the expected set passed unchanged. Ruff and strict mypy passed.

Raw artifacts (ignored by Git): `.runtime/load-100k-20users-20261122/`,
`.runtime/load-after-mixed-20261122/`, `.runtime/load-before-admin-20261122/`,
`.runtime/load-after-admin-20261122/`; plans in `.runtime/explain-*.txt`.

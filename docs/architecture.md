# openATS architecture and maintenance boundaries

openATS is a modular monolith: one Python application, a React frontend, PostgreSQL,
and document storage. Keep those deployment boundaries while improving the
separation of responsibilities inside the application.

## Current dependency direction

```text
HTTP routers ──> core services and shared queries ──> database / storage
worker       ──> core services and shared queries ──> database / storage
React views  ──> typed API client ──> HTTP endpoints
```

- `src/ats/api/routers/` owns HTTP routing, dependencies, response assembly and
  translation of domain failures into HTTP responses.
- `src/ats/core/` owns reusable business operations, validated inputs, query
  projections and adapters. It must not import FastAPI, Starlette or `ats.api`.
- `src/ats/db.py` owns pooled connections and transaction-scoped tenant identity.
  Core services receive a connection/principal; their caller owns the transaction.
- `db/migrations/` owns schema, authoritative state transitions, constraints and
  row-level access policies. Application checks improve errors and UX; they do
  not replace database enforcement.
- `src/ats/worker.py` orchestrates background services. It must not call HTTP
  handlers or depend on router-owned response models.
- `web/src/api/` owns transport and generated API types. Pages and components
  consume that contract; generated declarations are not edited by hand.

The core boundary is checked by `db/test/test_architecture.py`, including imports
inside function bodies. Router-to-router coupling still exists and should be
reduced incrementally; this document does not claim that every router is thin.

## Shared operations extracted in the engineering review

- `core/candidate_creation.py`: one candidate input model, source validation,
  duplicate detection and creation operation for HTTP and background imports.
  It returns a candidate ID and domain errors. The HTTP adapter builds its
  response and maps duplicate/source failures to the existing status codes.
  Duplicate IDs are disclosed only when the caller's RLS-scoped lookup found them.
- `core/inbox_queries.py`: the tenant-scoped inbox projection used by the inbox,
  hiring reports and weekly summary. Callers remain responsible for tenant context.
- `core/storage_purges.py`: retryable deletion of files queued after committed
  erasure, used by both the worker and HTTP privacy workflows.

## States, and where their rules live

Anything that moves through states has a rulebook: which moves are allowed, and
what else has to change when one is made. The rule is only reliable where it is
written once, next to the data, rather than re-derived by each caller.

- **An application** has had this since 0024. Every move is an append-only
  `decision` row; `validate_decision`, `validate_transition` and
  `apply_decision` are the guard and the projection. Nothing writes
  `application.status` directly.
- **An interview** (0140) has a transition guard, one definition of when it
  ended (`interview_ends_at`), of whether it counts (`interview_counts`) and of
  whether feedback is owed (`interview_has_started`). The worker marks held
  interviews completed, so the column is true rather than inferred; permission
  checks still answer from the clock, so they do not wait on the worker.
- **An offer and its letter** (0141) each have a transition guard, and a
  deferred constraint trigger checks the two still agree at commit. Nine places
  move one of them; the order they write in is their own business.
- **A job and its postings** (0142): a role that is closed, filled or cancelled
  unpublishes its postings through a trigger, and nothing can be published for
  one. `job_zz_unpublishes_postings` is named to sort after `job_search_notify`,
  which recognises a page leaving the careers site by finding a posting still
  published; unpublish first and Google is never told.
- **What an outsider is told** about someone they put forward is
  `introduction_progress` (0143), shared by employee referrals and agencies.

Three patterns are repeated by design rather than shared, because merging them
would mean rewriting authentication or the send protocol. Each is held in place
by a test that fails when a new copy misses an invariant:

- **Single-use links** (`db/test/test_single_use_tokens.py`): sixteen tables,
  each storing only a hash, each with a unique index, an expiry and a consume
  that happens in the statement that checks it. The test records which tables
  call their expiry something else (`assignment.due_at`,
  `referee.link_expires_at`) and which predate `char(64)`.
- **Outboxes** (`db/test/test_outbox_protocol.py`): seven queues with four
  vocabularies. What matters is not the words but that each can mark an item as
  in flight and record a failure, which is what makes a crash mid-send safe.
- **Loading a screen** (`web/src/load.ts`): `useLoad` is the data/error/retry
  trio. Screens move onto it as they are touched.

## Execution and resource ownership

Disk operations and synchronous boto3 calls run off the async event loop. S3
response streams close after reads, including failed reads. A missing object is
different from a permission error or outage; only not-found responses mean
`exists()` is false.

The migration runner takes a PostgreSQL session advisory lock before creating or
reading migration history. It holds that lock across the migration transactions
and releases it when the connection closes. Replicas starting together therefore
do not apply the same migration concurrently. Applied migrations remain immutable.

The worker has separate delivery/reminder and import/transcription lanes, each
with its own advisory lock. Slow awaited batch work does not hold the delivery
lane. Blocking document validation and storage operations run off the event loop.
This is bounded orchestration rather than a general-purpose distributed job queue;
provider failures and recovery still require operational monitoring.

## Order for the next restructuring work

1. Preserve and regression-test the application/panel/approval access boundaries,
   request-origin protection and response headers during further changes.
2. Extract shared hiring transitions and message-queue operations from routers.
   Give the service an explicit input, tenant connection and result/error type;
   keep HTTP dependencies and status codes in the adapter.
3. Extend background-work metrics and job deadlines while preserving the separate
   delivery and batch lanes and their idempotency, claim and retry rules.
4. Organize frontend code by hiring feature as those features change. Separate
   directory search from candidate creation, and recording controls from the
   interview workflow. Preserve the existing API contract during each extraction.
5. Move component styles toward their owning feature and consume the shared
   design tokens. Avoid another stylesheet that broadly overrides earlier ones.
6. Reconcile historical stack decisions and dependency declarations with actual
   usage. SQLAlchemy and procrastinate are currently declared but not imported
   by application source; decide their role before retaining or removing them.

Use focused extractions with contract and workflow checks. A file's length is a
review signal, not sufficient reason to split it. Avoid creating interfaces,
repositories or services that merely forward an unchanged call without owning
a useful boundary.

## Review limits

This review inspected architecture and representative critical workflows, not
every source line. Security findings and deployed-infrastructure checks remain
separate obligations. See `SECURITY.md` for reporting and the production guide
for operational checks.

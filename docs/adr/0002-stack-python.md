# ADR 0002: Python backend, React frontend

Status: accepted, 2026-09-05
Supersedes: [0001](0001-stack.md)

## Context

ADR 0001 chose TypeScript across the whole system, on the argument that one
language is worth more than any single framework advantage when the project may
be built solo. That argument was heard and the call went the other way.

Everything else in 0001 stands: the database, the self-host constraint, the
rejected options. This ADR changes the language and the consequences that follow
from it.

The constraint that drove 0001 has not moved. This is an open source project
whose credibility depends on being genuinely self-hostable, and every managed
dependency is a tax on the self-hoster.

## Decision

**Python backend, React frontend, PostgreSQL underneath both.**

| Layer | Choice | Why this and not the obvious alternative |
| --- | --- | --- |
| Backend language | Python 3.12+ | Chosen by the project owner. It is also the strongest ecosystem for the resume parsing work, which is the intake spine's core mechanism and the part of the product most likely to need iteration. |
| Web framework | FastAPI | Django was the other candidate and its free admin is a real head start, but its ORM and migration system would fight a hand-written SQL schema at every step. FastAPI sits on top of SQL we own rather than generating it. Async also suits a request path dominated by waiting on Postgres and on model calls. |
| Database | PostgreSQL 16+ | Unchanged from 0001, and the one choice not open for discussion. The schema already depends on row-level security, partial unique indexes, generated columns, partitioning and triggers. |
| Schema source of truth | Hand-written SQL migrations | Unchanged. This is now more important, not less: it is the one artifact that survived a language change untouched. |
| Query layer | SQLAlchemy Core, not the ORM | Core is a SQL builder over a schema we already own. The ORM would want to own the schema itself, which is the mistake ADR 0001 rejected Prisma for. |
| Driver | psycopg 3 | Async support, and the connection-level `SET` needed to pass tenant context to row-level security on every request. |
| API contract | OpenAPI, generated to a TypeScript client | This is what buys back the cross-boundary type safety that a single-language stack gave for free. Pydantic models produce the schema, the schema produces the client, and a field rename breaks the frontend build rather than production. Treat regeneration as part of the change, not a follow-up. |
| Frontend | React with Vite | A separate single-page application, since the backend is no longer able to render it. Vite rather than Next.js: with a Python API there is no server-side rendering story worth the weight, and a static bundle is trivial for a self-hoster to serve. |
| Background jobs | procrastinate | The Python equivalent of the reasoning in 0001. Postgres-backed, so self-hosting still does not mean running Redis. Celery was rejected for exactly that: it needs a broker. |
| Auth | Authlib plus our own session layer | No Python equivalent of better-auth is mature enough to bet the enterprise path on. Sessions are not the hard part; SAML is, and python3-saml covers it when an in-house buyer asks. |
| Resume parsing | Claude via the Anthropic SDK, behind an adapter | Covered separately in ADR 0003. The adapter exists because self-hosters cannot be required to hold an API key, and many will not send candidate documents to a third party at all. |
| Blob storage | S3 API via boto3, MinIO in the compose file | Unchanged in substance from 0001. |
| Tests | pytest against a real PostgreSQL | See the consequence below. This is the one place where the language change cost us something concrete. |

## Consequences

**Accepted.**

- **Two languages, two toolchains, two dependency files.** This is the cost ADR
  0001 was trying to avoid and it is real. The OpenAPI-generated client is what
  keeps the boundary from becoming a source of silent bugs, so generating it has
  to be automatic rather than remembered.
- **The test suite now needs a running PostgreSQL.** Under TypeScript the schema
  tests ran against Postgres compiled to WebAssembly, in-process, with nothing
  to start. Python has no equivalent. Tests now require a real server, locally
  and in CI. This is a straight loss and worth knowing it was paid deliberately.
- **No free admin interface.** Choosing FastAPI over Django gives up the one
  thing Django would have handed us. Every back-office screen is now something
  we build.

**Unchanged from 0001.**

- Postgres still carries the queue, the search index and the audit store. Each
  has a better dedicated tool at scale and none justifies a second service yet.
- Domain logic stays in a framework-free package, callable from HTTP handlers,
  jobs and tests alike.

**Rejected.**

- **Django.** Its migrations and ORM would need to be told to keep their hands
  off a schema we maintain in SQL, which means fighting the framework's main
  value while still carrying its weight.
- **Celery.** Requires Redis or RabbitMQ. That is a third service in the compose
  file and a permanent line in every self-hosting guide.
- **The SQLAlchemy ORM.** Same objection as Prisma in ADR 0001: it wants to be
  the source of truth for the schema, and it is not.
- **Next.js.** Made sense when the backend could render it. With a Python API it
  is a Node server added to the deployment for no remaining benefit.

## Open decisions this does not settle

ADR 0001 assumed in-house talent teams, and that assumption is unchanged.

The README's second open decision, solo build or funded team, now matters more
rather than less. Two languages is a heavier load for one person than one was,
and it is the decision that would most change how this ADR reads in six months.

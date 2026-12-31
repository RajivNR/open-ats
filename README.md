# openATS

![openATS — better hiring, on your terms. An illustrated handoff moves through the hiring stages.](docs/assets/readme/hero.gif)

[View the still banner](docs/assets/readme/hero.svg).

[![Build & tests](https://github.com/RajivNR/open-ats/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/RajivNR/open-ats/actions/workflows/ci.yml?query=branch%3Amain) [![Security](https://github.com/RajivNR/open-ats/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/RajivNR/open-ats/actions/workflows/security.yml?query=branch%3Amain)

[AGPL-3.0-or-later](LICENSE) · [Self-hosted Docker beta](docs/beta-release.md)

An open-source, self-hosted applicant tracking system for in-house hiring teams.
Publish a branded careers site, review candidates, coordinate interviews and
prepare and sign offers from one workspace, on infrastructure you control.

**[Get started](#getting-started)** · **[Explore the features](docs/features.md)** ·
**[Read the docs](#documentation)** · **[Contribute](CONTRIBUTING.md)**

> **Public beta, built with AI coding tools:** see [how it was built](#how-openats-was-built).
> Start with a synthetic-data pilot. Use the
> [release and operator checklist](docs/beta-release.md) before accepting real
> applications. Live integrations and production capacity need verification on
> your installation.

## A hiring journey, kept together

![An illustrated candidate moves through application, review, interview, offer and hiring.](docs/assets/readme/hiring-flow.gif)

An animated illustration with an invented candidate.
[View the static diagram](docs/assets/readme/hiring-flow.svg).

<details>
<summary>Prefer a still image?</summary>

![Applied → Review → Interview → Offer → Hired. One connected hiring record.](docs/assets/readme/hiring-flow.svg)

</details>

Publish a role. Review the evidence. Bring the panel together. Approve an offer.
Welcome the new starter. The history stays with the person and their application.

## See the workspace

An animated tour of the running app, captured with synthetic demo data. Slides
show the workspace, hiring pipeline and candidate search; this is a screenshot
tour, with transitions between views.

![Animated screenshot tour of the recruiter workspace, job pipeline and candidate search.](docs/assets/readme/workspace-tour.gif)

Still views: [Workspace](docs/assets/readme/workspace.png) ·
[Pipeline](docs/assets/readme/pipeline.png) · [Candidates](docs/assets/readme/candidates.png).

The workspace uses a warm, responsive layout with role-based navigation. Weekly
hiring activity, waiting applications, interviews and feedback sit together on
the overview. Open **Find in workspace** or press **Ctrl/Cmd K** to jump to a page,
start an action or search for candidates. Owners and administrators see the next
unfinished setup step, with the full checklist available on demand.

<details>
<summary><strong>Explore the still screenshots</strong></summary>

### Start with the day's hiring activity

![Recruiter workspace with hiring activity, follow-ups and upcoming interviews.](docs/assets/readme/workspace.png)

### Keep the next decision visible

![Job pipeline with candidates grouped by hiring stage and clear actions for the hiring team.](docs/assets/readme/pipeline.png)

### Find people, then review them in context

![Candidate search with filters, a configurable table and links into each person's hiring record.](docs/assets/readme/candidates.png)

</details>

## Features

| Your team needs to… | openATS brings together… |
| --- | --- |
| **Plan the hire** | Requisition approvals, job templates, editable stages, hiring teams and job-health signals. |
| **Attract people** | Branded careers pages, application questions, source tracking, job alerts and referrals. |
| **Review candidates** | CV parsing with field provenance, search, screening views, tags, duplicate review and imports. |
| **Interview** | Scheduling, candidate booking, panel assignments, private notes, question kits, scorecards, debriefs and references. |
| **Make the offer** | Approval chains, letter templates, typed-name signing, counter-signatures and starter checklists. |
| **Keep people informed** | A candidate portal, team inbox, reusable messages, reminders, outreach and consent-based talent pools. |
| **Understand hiring** | Funnel and source reports, time in stage, offers, hiring plans and candidate-experience surveys. |
| **Control the record** | Tenant and role boundaries, SSO, two-factor sign-in, SCIM, audit logs and privacy workflows. |

### A careers site that belongs to your team

Start with one of six style templates: **Studio, Editorial, Meadow, After hours,
Terracotta or Noir**. Customize colours, typography, light or dark theme, buttons
and role layouts. Arrange company sections, FAQs, images and social links, preview
changes as you edit, then save to publish. Candidates can search and filter roles,
apply, sign up for job alerts and follow their application through the portal.

The **[complete feature guide](docs/features.md)** covers the details. Optional
connections include Google Workspace, Microsoft 365, SMTP/IMAP, Slack, Teams,
job-board feeds, an API and webhooks. They need operator configuration.

### Built for the people doing the hiring

Recruiters keep the process moving. Hiring managers review their roles.
Interviewers see the applications assigned to their live panels and submit
structured feedback. Candidates get their own portal. Owners and administrators
manage the workspace and access.

Additional job-wide team grants remain independent of panel access. See the
[access model](docs/schema.md) and [beta upgrade notes](docs/beta-release.md#upgrade-compatibility).

### AI stays optional. People keep the decision.

AI features are off by default. Parsing, question drafts and feedback summaries
have defined review steps; high-risk output goes through human oversight.
Automation can send messages and create tasks, but does not record hiring decisions.
The [product guide](docs/product-integrations.md) explains setup and limits.

## Getting started

### Self-host with Docker

On a Linux server with Docker Engine, Compose and a domain pointing to it:

```sh
git clone https://github.com/RajivNR/open-ats.git ats
ats/deploy/ats install
```

The installer asks for your domain, sets up the deployment and creates the first
owner. The bundled stack includes HTTPS through Caddy, PostgreSQL and ClamAV
upload scanning.

Read **[the deployment guide](docs/deployment.md)** for requirements, email setup,
upgrades and recovery. Configure the privacy notice and email, review access, and
complete an off-server backup/restore drill using the **[beta checklist](docs/beta-release.md)**.

### Try it locally

Use Python 3.12, the Node version in [`.nvmrc`](.nvmrc), and PostgreSQL 16.
The root Compose file provides PostgreSQL for development. From a new checkout:

```sh
git clone https://github.com/RajivNR/open-ats.git ats
cd ats
docker compose up -d postgres
cp .env.example .env
python -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]" -c constraints.txt
export DATABASE_URL=postgresql://ats:ats@localhost:5432/ats
python db/migrate.py
python db/seed_dev.py
python -m ats
```

In a second terminal:

```sh
cd web
npm ci
npm run dev
```

Open **http://localhost:5173**. The development seed creates
`dev@example.test` / `development-password`, plus accounts for the other roles.
Use these demo accounts only in a local test installation.

For a fuller synthetic workspace, run `python db/seed_demo_people.py --count 200`
against that demo database. It adds invented profiles, applications, interviews,
referrals and pools using `@demo.example.test` addresses.

<details>
<summary><strong>Windows PowerShell setup</strong></summary>

```powershell
# From the repository root:
docker compose up -d postgres
Copy-Item .env.example .env
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]" -c constraints.txt
$env:DATABASE_URL = 'postgresql://ats:ats@127.0.0.1:5432/ats'
.venv/Scripts/python.exe db/migrate.py
.venv/Scripts/python.exe db/seed_dev.py
.venv/Scripts/python.exe -m ats
```

Run `npm.cmd ci` and `npm.cmd run dev` from `web/` in another terminal. Use `python -m ats`
rather than calling uvicorn directly: the Windows entry point selects the event
loop psycopg needs.

</details>

**Upgrading?** Read the [upgrade notes](docs/product-integrations.md#upgrade-notes)
and [beta compatibility changes](docs/beta-release.md#upgrade-compatibility) first.
Existing installations can need more than a schema migration.

## How it is built

| Layer | Technology and responsibility |
| --- | --- |
| Web | React, TypeScript and Vite; an API client generated from OpenAPI. |
| API | Python 3.12 and FastAPI under `/api`; the same process can serve the built frontend. |
| Data | PostgreSQL 16, numbered SQL migrations and tenant row-level security under a non-owning application role. |
| Background work | Separate delivery/reminder and import/transcription lanes; embedded or run with `python -m ats.worker`. |
| Files | Local storage or an S3-compatible store; upload scanning in the bundled Docker deployment. |

No Redis, queue broker or separate search cluster is required. Application-stage
history is append-only, and rejection decisions require coded reasons. See the
[architecture](docs/architecture.md) and [schema](docs/schema.md).

## Development

Install dependencies from `constraints.txt` and `web/package-lock.json`. Backend
tests need a PostgreSQL login that can create scratch databases and assume `ats_app`;
without `DATABASE_URL`, database tests skip.

```sh
DATABASE_URL=postgresql://ats:ats@localhost:5432/postgres pytest db/test -q
ruff check src db/test
mypy src
cd web
npm run typecheck
npm test
npm run build
npx playwright install chromium
E2E_PRODUCTION=1 E2E_BROWSER_CHANNEL=chromium npm run test:e2e
npm run test:ux
```

Browser tests use synthetic data and disposable databases. Their local PostgreSQL
binaries, port overrides, production/dev modes and coverage boundaries are in
**[UI testing](docs/ui-testing.md)**. Run them only against a disposable database.

For local browser tests, place PostgreSQL 16 binaries in
`.tools/postgres/pgsql/bin` or set `E2E_POSTGRES_BIN` to their directory. Alternatively,
set `E2E_DATABASE_URL` to an existing empty test database. On Linux, install browser
system libraries with `npx playwright install --with-deps chromium` if needed.
CI uses the Chrome browser preinstalled on its Ubuntu 24.04 runner.

After API changes, regenerate the client with `python scripts/api_types.py` and the
docs API reference with `python scripts/docs_openapi.py`. CI checks both against
the backend, and tests the production image's install, antivirus, backup and restore.
The [Security workflow](.github/workflows/security.yml) checks Git history for
secrets and audits dependencies. See [Contributing](CONTRIBUTING.md) for the full workflow.

## Documentation

| Guide | Start here for… |
| --- | --- |
| [Deployment](docs/deployment.md) | Installation, HTTPS, backups, restoring and upgrades. |
| [Beta checklist](docs/beta-release.md) | Release gates, operator acceptance and known limitations. |
| [Features](docs/features.md) | The complete product tour. |
| [Product and integrations](docs/product-integrations.md) | Configuration, providers and feature limits. |
| [Architecture](docs/architecture.md) · [Decisions](docs/adr) | Structure and engineering choices. |
| [Schema](docs/schema.md) | Data, access boundaries and database constraints. |
| [UI testing](docs/ui-testing.md) | Browser journeys, responsive checks and live verification. |
| [Load testing](docs/load-testing.md) | Recorded workloads, measurements and their limits. |
| [Implementation status](docs/implementation-status.md) | What is built and remaining work. |
| [Reports](docs/README.md#reports) | Dated audits, load tests and the fixes that followed. |

The documentation site lives in `docs-site/` and builds its guide pages from
repository Markdown. Run `npm ci` and `npm run dev` there to preview it.

## Status

openATS is preparing a public repository and self-hosted Docker beta. It has
automated checks for the application, access boundaries and deployment/recovery
paths. This is not a production uptime or capacity guarantee: test the intended
workload and configure monitoring, backups and live providers on the target server.
Use the [beta checklist](docs/beta-release.md) to track that acceptance work.

## How openATS was built

openATS was built with AI coding tools. Most of the code, tests and documentation
was written by AI, including Claude Code, directed by Rajiv NR, who decided what to
build and how it should work.

What has been checked: automated tests, type checks, dependency audits and secret
scans run on every change, and a clean install, backup and restore are tested on the
production image. What has not: openATS has had no independent security audit and is
not yet proven in production. Review the code and try it with invented data before
you trust it with real candidates. If something looks wrong,
[tell us](https://github.com/RajivNR/open-ats/issues), or
[report it privately](SECURITY.md) if it is a security problem.

This is separate from the AI features inside openATS, which are optional and off by
default.

## Contributing and security

Bug reports, small fixes and feature discussions are welcome. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) and use synthetic or redacted reproduction data.
Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).
For vulnerabilities, follow [SECURITY.md](SECURITY.md); keep sensitive reports out
of public issues.

README artwork and screenshots can be regenerated using [the asset guide](docs/assets/readme/README.md).

## Licence

openATS is free software under the **[GNU Affero General Public License, version
3 or later](LICENSE)**. You may run, study, change and share it. If you run a changed
version for other people over a network, you must offer its source code under the
same licence. The workspace, sign-in and careers pages link to the source; set `SOURCE_CODE_URL` to point that
link at your version.

The Figtree font is included under the [SIL Open Font License](web/public/licenses/figtree-OFL.txt).

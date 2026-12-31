# Contributing to openATS

openATS is an early pilot. Bug reports, documentation fixes and focused pull
requests are welcome. Discuss a large feature in an issue before implementing
it so its scope and fit can be agreed. Everyone taking part follows the
[code of conduct](CODE_OF_CONDUCT.md).

## Reporting problems

For a bug, include the commit or version, operating system, installation method,
steps to reproduce, what you expected, and what happened. Use invented people
and a small reproduction. Remove personal data, credentials and session tokens
from logs and screenshots. Feature requests should describe the hiring problem
and who encounters it.

Report security vulnerabilities privately using [SECURITY.md](SECURITY.md).

## Set up a development checkout

Follow [Getting started](README.md#getting-started). Use Python 3.12,
Node 22.12 or later in the Node 22 line, and PostgreSQL 16. `.nvmrc` selects
Node 22; the frontend's `engines` field lists other supported Node versions.

Install the pinned dependencies with
`pip install -e ".[dev]" -c constraints.txt` and `npm ci` in `web/`.
Create a local `.env` from `.env.example`. Use only a disposable development
database with `db/seed_dev.py`; its accounts have published development
passwords. Keep real CVs, recordings, database dumps and credentials out of Git.

## Making changes

- Keep a pull request focused on one problem and explain the resulting behavior.
- Add a regression test for a bug or changed business rule. Documentation-only
  changes do not need new tests.
- Add a new numbered SQL migration for database changes. Leave migrations that
  have already shipped intact; application tables and grants belong in SQL.
- Preserve organization boundaries, row-level security, append-only decisions,
  and human review of AI output. Exercise permissions using the application role,
  because database-owner queries bypass row-level security.
- After an API change, run `python scripts/api_types.py`. Commit the generated
  `web/src/api/schema.d.ts`; resolve conflicts by regenerating it.
- Use invented data in tests. Keep candidate data out of issue reports and fixtures.

## Check a change

From the repository root, on a Unix shell:

```sh
DATABASE_URL=postgresql://ats:ats@127.0.0.1:5432/postgres pytest db/test -q
ruff check src db/test
mypy src
cd web
npm run typecheck
npm test
npm run build
npm run test:e2e
```

The PostgreSQL login must be able to create databases and assume `ats_app`.
Tests create and drop their own scratch databases. Without `DATABASE_URL`,
database tests skip; a skipped suite does not verify a backend change.
See [Development](README.md#development) for PowerShell commands and browser
setup. Browser tests need either the local PostgreSQL binaries documented
there or an explicitly supplied empty database.
See [UI testing coverage](docs/ui-testing.md) for the browser feature map,
responsive checks and provider-dependent acceptance work.

Upgrade/recovery tests also require PostgreSQL 16's `initdb`, `pg_ctl`, `pg_dump`
and `pg_restore`. Set `ATS_TEST_PG_BIN` to their directory if they are not in
`.tools/postgres/pgsql/bin` or `/usr/lib/postgresql/16/bin`. An explicitly
configured directory missing those tools fails the tests. Recovery tests make
their own source databases and a new PostgreSQL server bound to loopback, then
restore into a fresh database and file store. They never replace the database
named by `DATABASE_URL`. The restore-script guard tests use a fake Docker
command; Docker is not needed for those tests.

To run the focused reliability and permission checks:

```sh
pytest db/test/test_upgrade_recovery.py db/test/test_backup_guards.py db/test/test_adversarial_permissions.py -q
```

These cover a populated migration-0099 checkpoint and a same-schema upgrade,
real dump/restore, document bytes, encrypted settings and two-factor sign-in,
failed migration rollback and checksum refusal, damaged backup manifests,
cross-organization resource IDs, every workspace role, API keys and candidate
portal boundaries. They are included in the normal backend CI suite.

For manual scale checks, see [Local API load testing](docs/load-testing.md).
The harness creates an isolated installation and writes latency, error and SQL
profiles; its measurements do not certify production capacity.

CI also verifies generated API types and builds the production Docker image,
then tests installation, document scanning, backup and restore. Changes to
deployment must pass that job before release.

## Dependency and secret checks

The Security workflow scans Git history with Gitleaks, audits Python pins and
audits the complete npm lockfile. It runs on pull requests, pushes to `main`,
weekly, and on manual dispatch. An unavailable advisory service fails the job;
it does not count as a clean audit. Dependabot proposes weekly updates.

Before submitting dependency changes:

```sh
python -m venv .runtime/audit-venv
.runtime/audit-venv/bin/python -m pip install pip-audit==2.10.1
.runtime/audit-venv/bin/python -m pip_audit -r constraints.txt --no-deps --disable-pip
cd web
npm audit --audit-level=low
```

On Windows, use `.runtime/audit-venv/Scripts/python.exe` for the audit commands.
Gitleaks 8.30.1 can be installed from its
[official releases](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1).
Verify the release checksum, then run
`gitleaks git . --log-opts="--all" --redact` from the repository root. A local
history scan covers committed changes; CI checks the submitted commit too.

For Python updates, adjust direct requirements in `pyproject.toml` and
regenerate `constraints.txt` using the command in its header. Use
`--upgrade-package <name>` for a targeted update, then restore the explanatory
header. The file is resolved for all platforms, not just the machine doing the
update. For npm updates, commit both `web/package.json` and
`web/package-lock.json`. Rerun the checks above after upgrading.

Do not silence an advisory or secret finding merely to make CI pass. Investigate
it, update or remove the dependency, or explain a narrowly scoped exception
with evidence for review. If a real credential was committed, revoke or rotate
it before discussing history cleanup privately with a maintainer.

## Submitting a pull request

Include the problem, the final behavior, checks run and any checks you could not
run. Mention migrations or operator steps. For UI changes, add screenshots with
invented data. openATS is built with AI
coding tools and you may use them too: say so in the pull request, and only submit
changes you understand and have tested. Contributions are reviewed under the project's
[AGPL-3.0-or-later licence](LICENSE); only submit material you have the right to
contribute under that licence.

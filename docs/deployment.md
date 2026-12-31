# Deploying openATS

How to run openATS for real users on one Linux server with Docker, and how to back
it up, restore it and upgrade it. Running it on your own machine for
development is in the [README](../README.md#getting-started).

`deploy/compose.yml` runs four containers:

| Service  | What it is                                                        | Reachable from        |
| -------- | ----------------------------------------------------------------- | --------------------- |
| `app`    | openATS: the API, the background worker and the web app, one process  | the compose network   |
| `db`     | PostgreSQL 16                                                     | the compose network   |
| `clamav` | ClamAV, which checks every uploaded document before it is stored  | the compose network   |
| `caddy`  | HTTPS in front of openATS, with a certificate it gets and renews      | the internet, 80, 443 |

Uploaded files and openATS's own key live in the `ats_data` volume, and the
database in `postgres_data`. Back up both (see [Backups](#backups)).

## What you need

- A Linux server with Docker Engine and the Compose plugin (`docker compose
  version` prints 2.24 or later). 2 CPUs and 4 GB of memory is a comfortable
  start: ClamAV alone uses about 1.5 GB once its signatures are loaded.
- A domain or subdomain, such as `ats.example.com`, whose DNS A (and AAAA, if
  the server has IPv6) record points at the server.
- Ports 80 and 443 open to the internet, so Caddy can get a certificate and
  people can reach openATS.
- A mail account openATS can send from (Gmail, Microsoft 365, SendGrid or any SMTP
  server), set up in the app after the first sign-in.

## Install

On the server:

```sh
git clone https://github.com/RajivNR/open-ats.git ats
ats/deploy/ats install
```

`deploy/ats install` asks for your domain, writes `deploy/.env` with a new
random database password (readable only by you), checks the server, builds and
starts everything, and then asks for your organization and its first owner.
`deploy/ats doctor` runs the same checks on their own, before you start: Docker
and Compose versions, memory, disk space, and whether your domain resolves.

To answer its questions ahead, for a script, set `ATS_DOMAIN`, `ATS_ORG_NAME`,
`ATS_ORG_SLUG`, `ATS_OWNER_NAME`, `ATS_OWNER_EMAIL` and `ATS_OWNER_PASSWORD`,
and add `--yes`.

### The `ats` command

| Command | What it does |
| --- | --- |
| `deploy/ats install` | Settings, checks, build and start, and the first owner |
| `deploy/ats status` | What is running, and whether openATS answers inside the server and at your domain |
| `deploy/ats logs [service]` | Follows the logs of `app`, `db`, `clamav` or `caddy`, or all of them |
| `deploy/ats doctor` | Checks the server is ready, and says what to fix |
| `deploy/ats backup` | A backup, as described under [Backups](#backups) |
| `deploy/ats restore <folder>` | Puts everything back to a backup, as under [Restoring](#restoring) |
| `deploy/ats upgrade` | Backs up, pulls the new version, and rebuilds and restarts it |
| `deploy/ats create-owner` | Another organization and its first owner |

### Installing by hand

The command runs these steps, which also work on their own. In `deploy/`, copy
`.env.example` to `.env` and set `ATS_DOMAIN` to your domain and
`POSTGRES_PASSWORD` to a long random value of letters and digits
(`openssl rand -hex 24` makes one). Keep the file private. Then build and start
everything:

```sh
docker compose up -d --build --wait
```

The first start takes a few minutes: the image is built, the database is
created, every migration is applied, and ClamAV downloads its signatures.
`--wait` returns once all of it is up. `docker compose ps` shows each service;
`docker compose logs app` shows what openATS is doing.

Create your organization and its first owner. The password must be at least
12 characters:

```sh
docker compose run --rm --no-deps -e ATS_OWNER_PASSWORD='choose-a-long-password' app \
  create-owner --name "Acme" --slug acme --email you@acme.example --full-name "Your Name"
```

The slug is the organization's short name in addresses, such as the careers
site at `https://ats.example.com/careers/acme`.

Open `https://<your domain>` and sign in. Then:

1. **Integrations → Email**: enter the mail account and send a test email. The
   site address is already set from `ATS_DOMAIN`. Until email works, invitations
   and candidate emails wait in the outbox.
2. **Account → Sign-in and security**: turn on two-factor sign-in for the owner account.
3. **Settings → Team**: invite the rest of the team.
4. Set up the rest under **Settings** and **Integrations** as the
   [product guide](product-integrations.md) describes. Calendars, single
   sign-on, AI features and transcripts are all optional.

## Backups

Run this on the server, from the repository:

```sh
deploy/backup.sh
```

It makes `deploy/backups/ats-<time>/` while openATS keeps running, holding:

- `database.dump`: the whole database, in PostgreSQL's custom format.
- `files.tar.gz`: every uploaded document and offer letter, plus
  `secret.key`, openATS's own key. Without that key a restored database cannot open
  saved mail passwords, calendar connections or two-factor secrets.
- `SHA256SUMS`: checksums, so a damaged copy is refused before it is restored.

The newest 14 are kept; set `BACKUP_KEEP` in `deploy/.env` to keep a different
number. Backups hold candidates' personal data and the key: they are written
readable by their owner only, and should be kept as carefully as the server.

**Run it every day, and copy the backups off the server.** A backup on the same
disk is lost with it. For example, with cron (`crontab -e`):

```cron
15 2 * * * cd /home/you/ats && deploy/backup.sh >> deploy/backups/backup.log 2>&1
```

Then copy `deploy/backups/` elsewhere with whatever you already use (rsync to
another machine, `rclone` to object storage, your host's volume snapshots).
Keep backups only as long as your retention policy allows: openATS's own retention
settings erase old records from the live database, but not from backups.

With `STORAGE_BACKEND=s3`, documents are in the bucket rather than in
`files.tar.gz`. Turn on versioning for the bucket, or back it up with the
provider's own tools.

## Restoring

```sh
deploy/restore.sh deploy/backups/ats-20261025T021500Z
```

It checks the backup's checksums, asks you to type `restore`, stops openATS,
replaces the database and the stored files with the backup's, and starts openATS
again. Everything recorded after the backup is gone. Pass `--yes` as the last
argument to skip the question, for example in a script.

Both `database.dump` and `files.tar.gz` must exist and each must appear exactly
once in `SHA256SUMS`. A missing or duplicated checksum entry is refused before
Docker is called, as is a file whose checksum differs.

To move to a new server, install there as above (without creating an owner),
copy a backup across, and restore it. The organization, its people and their
sign-ins come with it.

**Test a restore** before you need one: restore last night's backup on a spare
machine every few months, and sign in to check it.

## Upgrading

```sh
deploy/ats upgrade
```

It backs up first, pulls the new version, and rebuilds and restarts openATS. By
hand, that is:

```sh
deploy/backup.sh
git pull
cd deploy && docker compose up -d --build --wait
```

openATS applies new migrations as it starts. Read the
[upgrade notes](product-integrations.md#upgrade-notes) newer than your
installation first: a few releases ask for more than this. If an upgrade goes
wrong, check out the previous version (`git checkout <commit>`), rebuild, and
restore the backup taken just before.

For the beta's access-policy changes, readiness checks and operator acceptance
steps, read the [beta release checklist](beta-release.md).

## Cloud hosts

`deploy/cloud/` has ready-made setups for hosts where you would rather not
prepare a server by hand: a `cloud-init.yaml` that installs this Compose stack
on any Ubuntu server (DigitalOcean, Hetzner, Lightsail, Linode, Vultr), a
Render Blueprint (`render.yaml` at the repository root), and configurations for
Railway and Fly.io. Each runs its own PostgreSQL with a superuser login rather
than the host's managed database. On first start the image creates the
organization and owner from `ATS_ORG_NAME`, `ATS_ORG_SLUG`, `ATS_OWNER_NAME`,
`ATS_OWNER_EMAIL` and `ATS_OWNER_PASSWORD`, once, and reads the public address
from the host when `PUBLIC_BASE_URL` is unset. Step-by-step instructions are in
`deploy/cloud/README.md`.

## A public demo

For a demo anyone can try, use a server holding nothing else:

```sh
cd deploy
docker compose -f compose.yml -f demo.compose.yml up -d
```

`DEMO_MODE=true` makes openATS read-only: every request that would change
something is refused with "This is a read-only demo", apart from signing in and
out. The sign-in page offers the demo team (recruiter, hiring manager,
interviewer, administrator) with one click, wrong passwords never lock those
accounts, and a banner in the workspace says it is a demo. The `demo-reset`
service drops everything, migrates afresh and loads the demo data on first
start and then every night at `DEMO_RESET_HOUR_UTC` (3 by default), so dates
stay current. Email is switched off. The reset deletes the whole database:
never set `DEMO_MODE` where real data lives. To reset by hand:
`docker compose -f compose.yml -f demo.compose.yml run --rm app demo-reset`.

## Running it differently

- **Your own reverse proxy.** Remove the `caddy` service, publish the app's
  port (`ports: ["127.0.0.1:8000:8000"]` under `app`), and proxy HTTPS to it,
  passing `X-Forwarded-For` and `X-Forwarded-Proto`. Set `FORWARDED_ALLOW_IPS`
  to the proxy's address. openATS needs HTTPS: its sign-in cookie is never sent over
  plain HTTP.
- **A managed database.** Remove the `db` service and set `DATABASE_URL` in
  `deploy/.env`. The login needs to create the `ats_app` role and the `citext`
  and `pg_trgm` extensions when migrations first run; the backup scripts
  assume the `db` service, so use the provider's backups instead.
- **S3 for documents.** Set `STORAGE_BACKEND=s3`, `S3_BUCKET`, and
  `S3_ENDPOINT_URL` for anything but AWS, with the credentials boto3 reads
  (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`).
- **Without the virus check.** Set `VIRUS_SCAN=off` under `app` and remove the
  `clamav` service. Not recommended: recruiters open what candidates upload.
- **A separate worker.** Set `RUN_WORKER=false` for `app` and add a second
  service from the same image with `command: worker`.

## Capacity settings

Candidate search and the reports dashboard are the two reads that can take
seconds on a large organization. Each API process runs at most
`DB_READ_CONCURRENCY` (7) of them at once, and one per person. Of the total
connection budget (`DB_POOL_MAX`, 10), `DB_AUTH_POOL_MAX` (2) connections are
reserved for session and API-key checks. Expensive reads also leave at least
one work connection available when the budget permits. Others wait in arrival
order, skipping callers already running, up to `DB_READ_WAIT_SECONDS` (10)
for a turn, and only then get HTTP 503 with
`Retry-After`, which the web app retries. A search someone has moved on from,
because they typed more or closed the tab, gives up its turn, and its query is
cancelled if it is already running. Those two reads stop after
`DB_STATEMENT_TIMEOUT_MS` (15000) with HTTP 504 and roll back; everything else,
including exports, bulk actions and erasure, runs to completion. Waits for a
pooled connection end after `DB_POOL_TIMEOUT_SECONDS` (5).
Search and analytics also use a custom query plan for the current filters;
this transaction-local setting avoids the generic prepared plans that caused
intermittent report timeouts. Ordinary work keeps automatic planning.
  Admitted search/report transactions also use `DB_READ_WORK_MEM_MB` (16,
  configurable from 1 to 64) for each PostgreSQL sort/hash operation. This is
  per operation, rather than a total per connection: several operations and
  admitted reads can allocate it simultaneously, and hash operations may use
  the server's hash-memory multiplier. Budget it with read concurrency, API
  worker count and available database RAM. Ordinary transactions retain the
  database's configured `work_mem`.
`DB_POOL_MAX_WAITING` (100) bounds each pool's queue, and
`DB_READ_MAX_WAITING` (100) bounds the expensive-read queue. Disconnects,
timeouts and task cancellation remove queued requests. A connection budget of
one shares authentication and work; setting `DB_AUTH_POOL_MAX=0` also shares
them. All budgets are per API process. See [load testing](load-testing.md) for
measurements; increasing workers multiplies total database demand.

The Reports dashboard reuses each person's answer for the same period and job
for `ANALYTICS_CACHE_SECONDS` (60). A repeat visit inside that window is
answered without a read slot or a database query. The cost is freshness: a
hire, a rejection or a removed job assignment can take that long to show in
Reports. Entries are per person, so nobody is shown a report computed under
someone else's access. Each API process keeps its own; `0` turns it off.

## Logs and error reports

openATS writes its log to standard error, so `deploy/ats logs` (or
`docker compose logs app`) shows it. Each line from the application has a time,
a level, the part of openATS that wrote it and the id of the request it belongs to:

```
2026-11-12 09:14:03,512 WARNING ats.core.mail_delivery request=- Could not reach the mail server
INFO: request_timing id=4f0c… method=GET route=/api/candidates/{candidate_id} status=500 total_ms=41.20 …
```

Every response carries the same id in its `X-Request-ID` header. When someone
reports an error, ask for the time and, if they can, that header; searching the
log for the id finds everything that request wrote. Background work (email,
reminders, imports) logs `request=-`. Lines name routes by their template, so
candidate ids, sign-in links and search text are not in the log.

**Error reports are optional and off.** To be told about errors instead of
finding them in the log, set a DSN from [Sentry](https://sentry.io) or anything
that accepts one, such as a [GlitchTip](https://glitchtip.com) you host
yourself, in `deploy/.env`:

```
SENTRY_DSN=https://<key>@<host>/<project>
# SENTRY_ENVIRONMENT=production
```

and restart (`deploy/ats restart`). An ATS holds CVs, messages and sign-in
links, and an error can carry any of them, so a report says where the code
failed and nothing about whom it failed for:

| Sent | Never sent |
| --- | --- |
| The exception's type | The exception's message (a database error quotes the row it refused) |
| The stack: file, function and line | Local variables and source lines |
| The route template and HTTP method | The URL, query string, headers, cookies and body |
| The request id and the openATS version | Who was signed in, and the server's host name |
| A log line's wording as written in the code | The values filled into it |

The message that was left out is in the server's log, on the lines with the
same request id. Reports cover requests that fail unexpectedly and background
work that fails; a refused sign-in, a busy server (503) and a search that ran
out of time (504) are answers, not errors, and are not reported. Unset, nothing
leaves the server. If you turn it on, say so in your privacy notice's list of
services, as you would for an email provider.

## What this does not cover yet

- The bundled proxy serves one installation domain. Verified careers domains
  require the operator to configure their DNS, certificates and proxy routing.
- Alert delivery is the operator's to set up. Use `GET /ready` for traffic
  readiness and `GET /health` for liveness, and see
  [Logs and error reports](#logs-and-error-reports) for errors.
  Docker checks readiness; also monitor worker activity, outboxes, antivirus,
  disk space and off-server backups. Integrations shows queued and failed work.
- Local load-test reports are in this repository, but do not establish the
  capacity of a different server or release. Repeat them for the intended workload.

CI builds this image and runs these steps on every change to `main`, through
`deploy/ats`: install, create an owner, sign in, upload a CV, have the EICAR test file refused, back
up, change something, restore, and check that the change is gone and the CV is
back (the `deploy` job in `.github/workflows/ci.yml`).

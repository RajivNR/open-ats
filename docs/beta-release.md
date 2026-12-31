# Self-hosted Docker beta

This beta is for a small hiring team running its own installation. AI services,
calendar providers and recording/transcription remain optional. Begin with
invented candidates before accepting real applications.

## Release gates

The exact release commit must pass CI and the Security workflow. In particular:

- Application access and scorecards respect tenant, job, panel and approval boundaries.
- A clean Docker installation creates its first owner without development seed accounts.
- A public application can be reviewed, interviewed, offered a role and hired; rejection,
  cancellation, duplicate submissions and expired links are also exercised.
- A populated database upgrades, and database, documents and the encryption key restore
  together onto a fresh server. Corrupt or incomplete backups are refused before changes.
- The production image serves the frontend, rejects the antivirus test file, and completes
  the backup/change/restore smoke test.
- Dependency and Git history secret scans pass. Generated API references match the backend.

Local PostgreSQL and browser tests do not replace the production-image job. Record the
release commit and successful workflow links before announcing the beta.

## Before publishing

Check that private vulnerability reporting is enabled on the repository and that the
reporting route in SECURITY.md works. Do not accept vulnerability details through public bug reports.

Tag a reviewed release, describe migrations and compatibility changes, and publish known
limitations. Keep screenshots, examples and test fixtures synthetic. Provide a supported
installation path and a way to report ordinary defects using the commit/tag and redacted
reproduction steps.

The application uses an AGPL licence; keep LICENSE and the source offer visible. The
maintainer should review the beta's supported scope and support expectations before launch.

## Before accepting applications

On the operator's actual server:

1. Follow the [installation guide](deployment.md#install), using a real domain and a strong,
   unique database password. Keep the database and application ports private behind HTTPS.
   Never run db/seed_dev.py in this installation.
2. Enable two-factor sign-in for privileged accounts and review the hiring-team roles.
   Interviewer access follows live panel assignments; an observer/coordinator/recruiting
   role is a separate job-wide applicant grant. Approvers do not get candidate browsing.
3. Configure and test outgoing email before inviting people or sending candidate links.
   Verify reply handling, delivery failures and retry behaviour against a test mailbox.
4. Set the organisation's privacy notice and retention policy to match actual use. Review
   access/export/erasure and recording consent. If enabling AI or transcription, review the
   provider and explain which candidate information leaves the installation.
5. Run a complete hiring journey on desktop and mobile, including keyboard-only use.
   Configure optional SSO/calendar/meeting integrations with test accounts before relying
   on them. Mock provider tests are not evidence that a particular account is configured.
6. Take an off-server backup and restore it on a spare server. Verify a candidate, CV,
   saved secrets and audit history. Choose acceptable recovery time and data loss, and
   measure the drill rather than assuming a backup file is sufficient.
7. Monitor HTTPS `/ready`, container health, disk space, backups, antivirus readiness,
   worker activity, and failed/aging outboxes. Connect alerts to the operator's own system
   and identify who responds. Do not put candidate documents, message bodies or tokens
   into monitoring events.

`/health` is a database-backed liveness check. `/ready` additionally verifies shipped
migrations and returns 503 when that state is unknown or incomplete. Custom packaged
deployments must set MIGRATIONS_DIR to the shipped SQL directory; the Docker image does so.
Readiness does not certify an email account, backup or external provider.

The external smoke tool verifies TLS by default and reads the password from
ATS_OWNER_PASSWORD rather than command arguments. Its --insecure flag is restricted to
loopback installations used for the container smoke test.

## Upgrade compatibility

Migration 0116 separates job/approval metadata from candidate application visibility.
An interviewer team row alone no longer exposes every applicant. Live interviewer/shadow
assignments grant access to their applications; cancellation, no-show and panel removal
remove that derived access. A separately authorised job-wide team role remains independent.
Review existing teams before upgrading; do not add observer grants just to restore previous
visibility without checking whether the person needs it.

Background delivery/reminders and long-running imports/transcription now use separate
worker lanes and database locks. RUN_WORKER=false disables both in the API process;
`python -m ats.worker` runs them separately. `--once` still performs a complete maintenance
pass and should be coordinated with normal worker operation.

The browser now checks origins on unsafe API requests. Normal same-origin requests and
cookie-free bearer clients work; SAML has a narrowly scoped callback exception with its
existing signed-response and browser-state validation. Preserve the browser's Host and
forwarded scheme when configuring a reverse proxy.

## Current limitations

The bundled proxy configuration serves one installation domain. Verified careers domains
also need suitable DNS, certificate and reverse-proxy configuration from the operator.

This is a beta, with no production uptime guarantee or universally validated capacity.
Published local load measurements describe their recorded configuration and commit; repeat
them for the intended hardware and workload. Keep deployment/retention policies, provider
configuration and ongoing alert response under operator ownership.

Common headers provide framing, base-URL, MIME and referrer protection. The baseline CSP
does not yet restrict every script/style source. Test a stricter policy against branded
careers pages, API documentation, PDFs and recording flows before tightening it.

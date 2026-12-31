# UI and end-to-end verification

Run browser journeys against synthetic data in a disposable database. A passing
screen-opening check establishes that the screen and its API requests work; it
does not establish that every setting or external provider works.

## Run the checks

From `web/`, after installing the backend and PostgreSQL browser-test binaries
as described in the README:

```sh
npm ci
npx playwright install chromium
npm test
npm run build
npm run test:e2e
npm run test:ux
```

CI runs the end-to-end suite against the production frontend served by FastAPI,
with `E2E_PRODUCTION=1`, after building it. To use that mode locally, build first,
then set `E2E_PRODUCTION=1` for `npm run test:e2e` (PowerShell:
`$env:E2E_PRODUCTION = "1"`). Clear the variable to use the Vite development server.
Production mode uses `E2E_API_PORT` for both the UI and API and skips Vite entirely.

The default end-to-end setup creates, migrates and seeds `ats_e2e` in the local
test cluster, then drops it and stops the cluster. If supplying
`E2E_DATABASE_URL`, supply only an empty disposable test database: setup writes
fixtures to it and teardown leaves that externally supplied database in place.
Never supply an installation containing real candidate data. Do not run two
database-backed suites concurrently against the same test cluster or ports.

`E2E_BROWSER_CHANNEL=chromium` selects the full Chromium browser, including its
native PDF viewer. The UX suite uses full Chromium by default and has no database.
`E2E_PYTHON`, `E2E_POSTGRES_BIN`, `E2E_API_PORT` and `E2E_WEB_PORT` support custom
local installations. Failed browser tests retain screenshots and traces under
`web/test-results`; CI also retains the browser report.

## Coverage map

These are workflows and screen checks, not an exhaustive combination of every
field, role, browser and provider. Component tests under `web/tests` cover many
additional validation, failure and permission branches.

| Area | Browser coverage |
| --- | --- |
| Sign-in and access | Seeded owner, administrator, recruiter, hiring manager and interviewer workspaces; invitation acceptance; password change and sign-in; two-factor setup, enforcement and reset; failed-session retry |
| Jobs | Creation and publication, requisition approval, every job tab and setup section, template editing/reuse/deletion, question library and requirements, branded careers search and posting preview |
| Candidates | Resume intake, CSV import, search and paged review, all profile tabs, pipeline movement, bulk disposition, duplicate-intake handoff, tag editing/assignment/removal, saved views and configurable columns |
| Talent and outreach | Pool creation/rename/deletion; multi-step outreach sequence creation/editing/deletion; workspace screens |
| Interviews | Scheduling and candidate booking, unavailable times, panel permission boundaries, private-note autosave/reload, scorecard submission, interviewer-load screen |
| Offers and starters | Independent approval, public signature and PDF download, counter-signature, accepted-offer handoff to onboarding, first-day details, task completion, HR export, failed-save draft preservation and retry |
| Candidate-facing workflows | Public application questions, portal sign-in/withdrawal/data request/documents/messages; referee response and saved-reference review; survey submission and completed state on reload |
| Communication and automation | Candidate correspondence, personal email template create/edit/delete, automation rules and follow-ups, referrals and team handoffs |
| Administration | Every settings tile and integration section opens against the real API; invitations and revocation, organization changes, privacy-request closure, AI review and register updates |
| Integrations | Read-only API key use and revocation; webhook configuration and queuing a test event; unconfigured provider screens |
| Reports | Dashboard, every report view and detailed report, drill-down/return/reload, CSV export |
| Responsive UX | Main workspace screens at desktop and 390px mobile widths; navigation open/escape/focus, overflow checks, screening/PDF screenshots, keyboard controls and icon/readability checks; failed page-module recovery by reloading |

## Checks that need a configured environment

- OAuth and SSO handshakes with real Google/Microsoft/identity-provider accounts,
  SCIM provisioning from an identity provider, calendar busy-time conflicts and
  meeting creation with those providers.
- SMTP/IMAP delivery and password-recovery email, Slack/Teams delivery, webhook
  receipt/retry, job-board ingestion, AI parsing and transcription providers.
- Actual recording devices and permissions, playback on supported physical
  mobile devices, Safari/Firefox and assistive-technology acceptance testing.
- Production Docker installation, HTTPS/proxy behaviour, antivirus and
  backup/restore smoke checks in CI, plus operator acceptance on the target server.

The public-feedback tests read only synthetic queued reference/survey mail in the
test database. They invoke the survey-queuing function explicitly because the
normal browser server runs with background workers disabled. These tests do not
claim that email was delivered to a mailbox. The onboarding failure scenarios
inject one failed response, then retry against the real API and verify persistence.

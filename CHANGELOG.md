# Changelog

## 0.1.0-beta.1 — unreleased

The first public beta, for self-hosting. Known limits are in
[the beta guide](docs/beta-release.md#current-limitations).

- Link to the source code from the workspace, sign-in and careers pages, as the AGPL asks; `SOURCE_CODE_URL` points
  the link at a changed copy's own source.
- Bind the development PostgreSQL and MinIO ports to this machine only.
- Restrict interviewer candidate access to live panel assignments; keep job-wide
  team grants independent and approval access separate from candidate browsing.
- Require eligible panel assignment for scorecard submission in both the API and database.
- Validate browser origins for unsafe API requests and add common response protections.
- Add schema-aware readiness checks and ship the migration path in the Docker image.
- Separate delivery/reminder work from long-running import/transcription work.
- Serialize concurrent migration startup, move blocking storage/validation off the event
  loop, and share candidate-creation, inbox and file-cleanup services across entry points.
- Add candidate table/screening workspaces and locally pinned views, and align profile
  actions with server-reported capabilities.
- Standardise typography, colours, focus indicators, control sizing and outline icons.
- Verify TLS by default in deployment smoke checks; pass passwords through the environment.
- Patch documentation dependencies and extend scheduled audits/update checks to docs and images.
- Add beta acceptance guidance, operator checks and redacted issue-reporting templates.
- Preserve onboarding drafts after failed saves and prevent overlapping checklist changes.
- Offer a reload recovery screen when a page module or render fails.
- Write the application's own log lines with a time, level and request id; they were
  dropped below a warning before. The undelivered-email line no longer names recipients.
- Add optional error reports (`SENTRY_DSN`, Sentry or GlitchTip) that carry the
  exception type, stack, route template and request id, and never messages, URLs,
  variables or people. Off unless set.
- Document SPF, DKIM and DMARC in the email guide.
- Let every commit on `main` finish its CI run instead of cancelling it for a newer one.
- Mark interviews as held once their time has passed, instead of leaving every
  reader to infer it from the clock, and refuse impossible moves between interview
  states (migration 0140).
- Guard the moves an offer and its letter can make, and check the two still agree
  when a transaction commits (migration 0141).
- Take a role off the careers site whenever it is closed, filled or cancelled,
  wherever that happens, and refuse to publish one that has ended (migration 0142).
- Tell referrers and agencies how their person is doing from one shared rule
  (migration 0143).
- Hold the single-use link and outbox patterns in place with tests, so a new copy
  cannot quietly miss an expiry, a unique index or a way to record a failure.
- Add recruitment agencies: an agency portal with emailed sign-in links where outside
  recruiters see only the roles they were given, submit people and follow a broad
  outcome; the team keeps agencies, contacts and roles under Agencies (migration 0138).
- Call the `limited` role "Employee" in the workspace and give every member an Open
  roles tab under Referrals, with the public post to read and share (migration 0139).
- Show "Continue with Google" and "Continue with Microsoft" on the sign-in page for an
  organization's own connected provider; an installation with one organization offers
  them before an address is typed (migration 0137).
- Call the product openATS wherever people read its name: the workspace, sign-in, emails,
  error messages, the API title, the Zapier app and the guides. Commands, settings and
  identifiers (`deploy/ats`, `ATS_DOMAIN`, the `ats` package, `ATS-Signature`) are unchanged.
  Migration 0136 changes the wording of four database messages. New authenticator and
  passkey entries are labelled openATS; existing ones keep the label they were saved with.
- Extend browser coverage across settings, reports, templates, outreach, invitations,
  interview notes, onboarding, reference responses and candidate surveys.
- Answer the click rather than the round trip: marking an inbox thread handled, passing
  it to a colleague, and adding or removing a candidate tag now change the screen at
  once and go back, with the reason, if the server refuses. Shared with the board,
  which already worked this way.
- Show the shape of what is loading on the screens where the shape is known — jobs,
  candidates, the board, interviews, the inbox, applications, referrals, talent pools,
  profiles and activity — instead of a spinner and a jump when it arrives. A new search
  keeps the previous results up rather than replacing them with grey blocks.
- Find people and jobs by name in the workspace finder (Ctrl/⌘ K), with the last few
  things chosen offered before anything is typed and results grouped by what they are.
  Fix two faults in it: the finder could not be reopened after choosing a result, and
  moving the mouse over a scrolling list fought with the keyboard's selection.
- Start a workspace with nine departments — Engineering, Product, Design, Sales,
  Marketing, Finance, HR, IT and Real Estate & Workplace (migration 0147). Nothing
  seeded them, so a new organization had none and every job was filed under nothing:
  no breakdown in the hiring plan, no filter on the careers site, no alert to
  subscribe to, and nothing for a department-scoped access role to cover. Each one is
  an ordinary row to rename, retire or put inside another, and an organization that
  already has departments is left alone.
- Name a department while creating a job, for the tenth one no list covers. It is
  created with the requisition, in the same transaction, so a form abandoned half way
  leaves nothing behind; a name that differs from an existing department only in case
  uses that department rather than splitting the reporting in two.
- Let a department sit inside another, under Settings → Reference data (migration 0146).
  `department.parent_id` has been in the schema since the first migration and nothing
  ever set it, while `access_role_jobs` walks it recursively and the Roles screen
  promises "sub-departments included" — a sentence that could not be true with every
  parent null. The database now refuses a department that is its own ancestor, or a
  parent in another organization, so the column cannot hold anything but a tree.
  Switching a sub-department off leaves it where it is: the reference list says
  nothing about a parent it was not asked to change.
- Draw departments as the tree they are wherever one is chosen: in Settings, on a new
  job, and on an access role, where ticking a department now shows the sub-departments
  that tick carries, each marked "already included". Ticking one used to look narrower
  than it was.
- Tell a caller who may not record a decision that they may not, rather than that the
  application is in another organization (migration 0149). `validate_decision` read the
  application as the caller, so anyone who cannot see it — a sourcer, whose part ends at
  the introduction — got a tenancy error about a row inside their own tenant. Its
  integrity checks now read as the owner and the restrictive `decision_insert` policy
  refuses, as it always would have: nothing is widened, since passing that policy
  already required being able to see the application, and a decision naming another
  organization's application is still refused.
- Make choosing a department mean choosing what is inside it everywhere, not only on
  an access role (migration 0148). A job alert on Engineering now reaches the roles
  filed under Platform — someone who asked about Engineering and heard nothing when
  "Platform Engineer" opened had been told a falsehood by omission — and the careers
  site's department filter offers the tree and includes the sub-departments of
  whatever is chosen, with the names a job sits under searchable too. Both forms that
  choose a department for an alert say that it includes the teams inside it. No alert
  is ever sent twice: jobs already emailed stay recorded as sent.
- Share the timing and optimistic-update patterns the workspace had been copying by
  hand (`timing.ts`, `optimistic.ts`), so a filter click no longer waits out the pause
  meant for the keyboard, and an action menu follows a scroll once a frame.
- Candidate search writes the address as you type and searches after the pause, rather
  than doing both on the same timer. Opening a candidate within that pause could put
  you back on the list: route components load lazily, so the list stays mounted while
  the profile loads and the waiting address write landed on top of it.

This section describes the pending release candidate. It is not a production deployment
or a claim that optional providers have been configured and tested by an operator.

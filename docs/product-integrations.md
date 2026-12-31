# Product integrations

Setup, configuration and limits for each feature that needs more than the
defaults. Running the project locally is covered in the [README](../README.md).

## Upgrading an installation

An installation run with `deploy/compose.yml` upgrades with
`docker compose up -d --build` in `deploy/`, after a backup; see
[Deploying openATS](deployment.md#upgrading). It applies migrations as it starts.
The upgrade notes below still apply to it. A checkout run by hand upgrades as
follows.

Install the Python dependencies with
`python -m pip install -e ".[dev]" -c constraints.txt`, then run
`python db/migrate.py` against the intended database. It applies, in order,
every migration in `db/migrations` that the database has not had yet, and
refuses to run if an applied file has changed since. Rebuild the frontend with
`npm run build` in `web/`, then restart the API (and the worker, if it runs on
its own). The regression
suite applies migrations to scratch databases; it does not upgrade an existing
deployment.

### Upgrade notes

Read the entries newer than your installation before upgrading. Each one names
what to do beyond the steps above.

- **2026-10-16, interview recording controls (migration 0090).** Run
  `python db/migrate.py` before starting the new API; until then, recording
  endpoints fail. Recording settings then live in the app under
  **Settings → Interview recording**, per organization: what may be recorded,
  how many days recordings are kept (30 by default), panel sharing, and asking
  in invitations. The `INTERVIEW_RECORDING_DAYS` environment variable no
  longer has any effect; remove it, and if it held something other than 30,
  enter that number in the new setting for each organization. See
  [Interview recordings](#interview-recordings).
- **2026-10-16, interview transcripts (migration 0091).** Run
  `python db/migrate.py`. Nothing else is needed: transcripts stay off until
  an administrator sets them up under **Settings → Interview recording →
  Transcripts** (see [Transcripts](#transcripts)). Back up `SECRET_KEY_FILE`
  with the database, as for email: it seals the speech-to-text API keys
  administrators save. Code that called the database
  functions `record_interview_recording_consent` or `portal_recording_consent`
  directly must pass the new last argument, whether the candidate was told
  about transcripts.
- **2026-10-17, job health, closing a job and job templates (migration 0092).**
  Run `python db/migrate.py`. Nothing else is needed. Open jobs start being
  flagged on the jobs list by the defaults (14 days without an applicant, 14
  days in one stage, feedback 2 days late), which administrators can change
  under **Settings → Job health**. See [Job health, closing and
  templates](#job-health-closing-and-templates).
- **2026-10-17, candidate activity, duplicates, saved searches and
  rediscovery (migration 0093).** Run `python db/migrate.py`. Nothing else is
  needed. Saved-search emails go out from the background worker like other
  team emails, so they need the site address and email set up under
  **Integrations → Email**. See [Candidate activity, duplicates, saved
  searches and rediscovery](#candidate-activity-duplicates-saved-searches-and-rediscovery).
- **2026-10-17, debriefs, candidate prep, interviewer load and interview days
  (migration 0094).** Run `python db/migrate.py`. Two behaviours change:
  - An interviewer who still owes feedback on an application no longer sees
    colleagues' scorecards on it until theirs is in.
  - The candidate's calendar invitation now names whom they will meet, by
    name and job title. Ask members to set their title under **Account →
    Interview availability**.

  See [Debriefs, candidate prep, interviewer load and interview
  days](#debriefs-candidate-prep-interviewer-load-and-interview-days).
- **2026-10-17, offer approval chains, negotiation and new starters
  (migration 0095).** Run `python db/migrate.py`. Nothing changes until an
  administrator adds steps under **Settings → Offer approvals**. Offers
  accepted from now start a new starter's checklist from **Settings → Start
  checklist**, which begins with a sensible default list. Webhook receivers
  can subscribe to the new **onboarding.started** event. See [Offer approval
  chains, negotiation and new starters](#offer-approval-chains-negotiation-and-new-starters).
- **2026-10-17, job alerts, where candidates stand, and careers site
  analytics (migration 0096).** Run `python db/migrate.py`. The careers site
  offers job alerts straight away. They need the site's address, set by
  `PUBLIC_BASE_URL` or under **Integrations → Email**, for the links in their
  emails. Choose a talent community pool under **Settings → Job alerts**. The
  portal shows each open application's stage in default words until you write
  your own under **Settings → What candidates see**. The update for candidates
  who wait stays off until you switch it on there. Careers site analytics count
  from the upgrade on. See [Job alerts, where candidates stand, and careers
  site analytics](#job-alerts-where-candidates-stand-and-careers-site-analytics).
- **2026-10-17, team inbox, bulk email, sending later and templates
  (migration 0097).** Run `python db/migrate.py`. The Inbox starts with
  replies already received that nobody has answered. Quiet hours stay off
  until an administrator sets them under **Settings → Quiet hours**.
  Existing templates become shared templates, and template names must now be
  unique among the shared ones and among each person's own. Messages that
  still contain a `{{placeholder}}` are refused rather than sent. See [Team
  inbox, bulk email, sending later and
  templates](#team-inbox-bulk-email-sending-later-and-templates).
- **2026-10-18, hiring plan, team activity and the weekly summary (migration
  0098).** Run `python db/migrate.py`. Nothing is emailed until someone asks
  for the weekly summary under Reports, and it needs the site's address for
  its links. The hiring plan forecasts from the past year's hires, so a new
  installation shows "too early to tell" until there are a few. See [Hiring
  plan, team activity and the weekly
  summary](#hiring-plan-team-activity-and-the-weekly-summary).
- **2026-10-25, Slack and Microsoft Teams channels (migration 0106).** Run
  `python db/migrate.py`. Nothing is posted until an administrator adds a
  channel under **Integrations → Slack and Teams**. Back up `SECRET_KEY_FILE`
  with the database, as for email: it seals the channel addresses. See [Slack
  and Microsoft Teams](#slack-and-microsoft-teams).
- **2026-11-08, Live updates (migration 0130).** Run `python db/migrate.py`. Behind
  nginx, turn off buffering for `/api/live`; see [Live updates](#live-updates).
- **2026-11-08, AI help with writing (migration 0129).** Run `python db/migrate.py`.
  Off unless `AI_ASSIST=true` and each assistant is approved; see [AI help with
  writing](#ai-help-with-writing).
- **2026-11-08, Custom fields (migration 0128).** Run `python db/migrate.py`.
  See [Custom fields](#custom-fields).
- **2026-11-08, Blind review (migration 0127).** Run `python db/migrate.py`.
  Off until an administrator picks roles; see [Blind review](#blind-review).
- **2026-11-08, Access controls (migration 0126).** Run `python db/migrate.py`.
  Sign-in alerts start on; see [Access](#access-networks-email-domains-and-sign-in-alerts).
- **2026-11-08, Equal opportunity survey (migration 0125).** Run
  `python db/migrate.py`. Off until an administrator switches it on; see
  [Equal opportunity survey and diversity report](#equal-opportunity-survey-and-diversity-report).
- **2026-11-08, REST hooks and the Zapier app.** Nothing to migrate. API keys
  may now use `/api/hooks`; see [Zapier, Make and n8n](#zapier-make-and-n8n).
- **2026-11-08, readiness review (migrations 0133 to 0135).** Run
  `python db/migrate.py`. Candidate links, interview video links, posting apply
  links and avatars must now be http(s) (any other value is removed first).
  DocuSeal and transcription servers on a private or internal address are
  refused unless the operator sets `INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES=true`;
  set it if yours runs beside openATS. AI writing help is capped per person per hour
  (`AI_ASSIST_PER_HOUR`, 30). `/robots.txt` and `/sitemap.xml` now describe the
  public careers pages. Request bodies over the largest upload or recording chunk
  plus 1MB (17MB by default) are refused with 413 before they are read; the
  production Caddyfile refuses over 18MB too.
- **2026-11-08, DocuSeal signing (migration 0123).** Run `python db/migrate.py`.
  Nothing changes until an administrator connects DocuSeal; see [Signing through
  DocuSeal](#signing-through-docuseal).
- **2026-11-08, Naukri feed and experience ranges (migration 0122).** Run
  `python db/migrate.py`. Jobs gain an optional experience range (years) under
  the job's settings, which the Naukri feed needs; see [Job board
  feeds](#job-board-feeds-and-where-applicants-come-from).
- **2026-11-08, SMS and WhatsApp (migration 0121).** Run `python db/migrate.py`.
  Nothing is sent until an administrator connects a provider; see [Text
  messages](#text-messages-sms-and-whatsapp).
- **2026-11-08, Assignments (migration 0120).** Run `python db/migrate.py`.
  See [Assignments](#assignments-take-home-tasks-and-timed-tests).
- **2026-11-08, Passkeys (migration 0119).** Run `python db/migrate.py` and
  reinstall (`pip install -e . -c constraints.txt`) for the `webauthn` package.
  Make sure `PUBLIC_BASE_URL` is the address people use; see [Passkeys](#passkeys).
- **2026-11-08, Discord and Telegram channels (migration 0118).** Run
  `python db/migrate.py`; see [Slack and Microsoft Teams](#slack-and-microsoft-teams).
- **2026-11-08, Zoom and Jitsi links (migration 0117).** Run
  `python db/migrate.py`. Jitsi works at once. Zoom needs its app saved under
  **Integrations → Video meetings**; see [Video meeting links](#video-meeting-links).
- **2026-11-08, AI provider choice.** Nothing to do for Anthropic. To use
  Ollama or another OpenAI-compatible server, set `AI_PROVIDER=openai`,
  `AI_BASE_URL` and `AI_MODEL`; see [Choosing the AI
  provider](#choosing-the-ai-provider). `RESUME_PARSER=claude` still works and
  is now also spelled `model`.
- **2026-10-25, Google Meet and Teams links (migration 0107).** Run
  `python db/migrate.py`. Nothing changes for interviews with a pasted link.
  Making a link needs someone on the panel to have connected a calendar that
  openATS may add events to. Members who connected read-only reconnect with
  **Also add, update, and remove my assigned interviews in this calendar**
  ticked. See [Video meeting
  links](#video-meeting-links).
- **2026-10-25, importing from Greenhouse, Lever, Ashby and Workable
  (migration 0108).** Run `python db/migrate.py`. Imports appear under
  **Candidates → Import candidates** for owners and administrators. Back up
  `SECRET_KEY_FILE` with the database, as for email: it seals the API key while
  an import runs. See [Importing from another
  system](#importing-from-another-system).
- **2026-10-25, SCIM provisioning (migration 0109).** Run `python db/migrate.py`.
  Nothing changes until an owner or administrator makes a SCIM token under
  **Integrations → Single sign-on**. See [SCIM
  provisioning](#scim-provisioning).
- **2026-10-31, a standard offer letter and the new applicant digest
  (migrations 0113 and 0114).** Run `python db/migrate.py`. Organizations with
  no offer letter template get "Standard offer"; ones with templates keep
  exactly theirs. From the next morning, each open job's hiring team is emailed
  who applied the day before, and it needs the site's address for its links.
  See [Email: what it needs, and what is
  sent](#email-what-it-needs-and-what-is-sent).

## Keys for stored secrets

openATS encrypts the secrets it stores: mail account passwords, calendar tokens and
client secrets, the authenticator secrets behind two-factor sign-in,
speech-to-text API keys, Slack and Teams channel addresses, and the API keys of
imports while they run. None needs configuring. Without keys from the server, openATS
makes one random key the first time it seals a secret, keeps it in
`SECRET_KEY_FILE` (`var/secret.key` by default) readable only by the account openATS
runs as, and derives a separate key from it for each kind of secret, so one
sealed for one purpose cannot be opened as another. **Back that file up with the
database**: secrets sealed under a lost key have to be entered again, and
members using two-factor sign-in need an administrator to reset it.

An operator who prefers to manage keys sets them per kind instead, as Fernet
keys, comma separated, the first encrypting and any decrypting, which is how a
key is rotated: `EMAIL_SECRET_KEYS`, `CALENDAR_TOKEN_KEYS`,
`TWO_FACTOR_SECRET_KEYS`, `TRANSCRIPTION_SECRET_KEYS`, `CHAT_SECRET_KEYS` and
`IMPORT_SECRET_KEYS`. A key set this way always comes first. Generate one with
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

## Virus checking of uploads

With `VIRUS_SCAN=clamav`, every document people upload is checked by ClamAV
before any of it is stored: CVs from the careers site, the team and referrers,
and documents candidates send through the portal. openATS talks to `clamd` at
`CLAMAV_HOST`:`CLAMAV_PORT` (3310 by default) and waits up to
`CLAMAV_TIMEOUT_SECONDS` (30) for an answer. The production compose file runs
ClamAV beside openATS and switches this on.

- A file ClamAV flags is refused with "This file did not pass the virus check,
  so it was not saved." The match is logged with the signature's name, not the
  file.
- While the scanner is switched on but cannot answer (starting, out of memory,
  stopped), uploads are refused with a request to try again in a few minutes,
  rather than stored unchecked. Applying without a CV still works.
- Careers site images are not scanned: they are decoded and written out again,
  so nothing of the original file is kept. Interview recordings come from the
  browser's recorder during the interview and are not scanned either.

Off (the default, for development), files are stored as they are, after the
same checks of type and size as always.

## Email: what it needs, and what is sent

Email is set up in the app (migration 0081). Under **Integrations → Email**, an
owner or administrator:

1. Chooses the email provider: Gmail or Google Workspace, Microsoft 365 or
   Outlook, SendGrid, Mailgun, Postmark, Amazon SES, or another. openATS fills in
   the mail server, port and security, and says what the provider asks for,
   such as an app password for Gmail or Microsoft 365.
2. Enters the username and password, the address emails come from and, if
   wanted, a name to show with it.
3. Sends a test email, which goes to the administrator through that account. A
   failure says what to fix: a password turned down, a server that cannot be
   reached, a secure connection that failed.
4. Sets the site address, the address people reach openATS at, filled in with the
   one the page is open at. Every emailed link is built on it.

The password is encrypted before it is stored (see
[Keys for stored secrets](#keys-for-stored-secrets)). It is never shown again, and the application's
database role cannot read it back. It is asked for again whenever the server or
username changes, so a saved password only ever goes to the server it was
entered for, and it is never sent over a connection without encryption. Mail
servers on this machine or a private network are refused, as webhooks are,
unless `MAIL_ALLOW_PRIVATE_SERVERS=true`.

Each organization sends through its own account. One that has set none up, or
has switched its own off, uses the server's account when the server's
environment has one:

```
EMAIL_BACKEND=smtp
SMTP_HOST=smtp.example.com       # e.g. smtp.gmail.com or smtp.office365.com
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_USERNAME=...
SMTP_PASSWORD=...                # an app password for Gmail or Microsoft 365
SMTP_FROM_ADDRESS=recruiting@example.com
```

`PUBLIC_BASE_URL`, when set, decides the site address, and the app shows it
read-only. Set it when one server hosts several organizations: no one
organization may decide where every other one's links lead, so the app offers
to change the address only while the server hosts a single organization.

### Keeping email out of spam: SPF, DKIM and DMARC

A test email that arrives proves the account works, not that candidates'
mail providers will trust it. Gmail, Outlook and Yahoo check three DNS records
on the domain in the address emails come from, and send mail that fails them to
spam or refuse it. Offers and interview invitations are the wrong emails to
lose, so check these before inviting people or sending candidate links:

- **SPF** is a TXT record on your domain listing who may send for it. It must
  include your email provider (Google Workspace: `include:_spf.google.com`;
  Microsoft 365: `include:spf.protection.outlook.com`; SendGrid, Mailgun,
  Postmark and Amazon SES each give their own). A domain has one SPF record:
  add the provider to the one you have rather than publishing a second.
- **DKIM** signs each email so the receiver can tell it was not altered. The
  provider gives you one or more DNS records (usually CNAMEs) to publish, then
  a switch to turn signing on. Google Workspace and Microsoft 365 leave it off
  until you do.
- **DMARC** is a TXT record at `_dmarc.<your domain>` saying what to do with
  mail that fails both. Start with `v=DMARC1; p=none; rua=mailto:<an address
  you read>` to receive reports without affecting delivery, and move to
  `quarantine` once the reports show your own mail passing.

Send from an address on the domain those records are on. An address at
`gmail.com` or `outlook.com` used through another provider will fail, and a
"from" address on a different domain from the account's is the commonest
reason openATS email lands in spam.

To check: send the test email to a Gmail address, open it, choose **Show
original**, and look for `SPF: PASS`, `DKIM: PASS` and `DMARC: PASS`. openATS does
not read these records itself; a pass there is the evidence. If you use
incoming replies, the reply address needs to be on a domain whose mail reaches
that mailbox.

Queued email is sent by background work, which runs inside the API process
(`RUN_WORKER`, on by default), so starting openATS is enough. With
`RUN_WORKER=false`, run `python -m ats.worker` beside the API instead. However
many processes run it, one at a time does the work, holding a database lock;
another takes over if that one stops. Integrations → Email says when it last
ran.

Nearly every email carries a link back into openATS, so nothing is delivered while
the site address is unset: messages wait in the outbox, and emails whose links
would not open are not written at all. An organization without an account
keeps its email in the outbox without holding up anyone else's. The
Integrations page and each candidate's Messages tab say what is missing
(`GET /api/email-status` reports `ready` and `problem`).

To candidates:

- Messages written on the profile, and follow-up automation's emails.
- **Application received** and **Not progressing** (migration 0071). Every
  organization starts with these two templates and a rule for each under
  Settings → Automation, switched off until an administrator has read them and
  turned them on. The rejection email waits a day, so a mistake can be undone
  first, and never gives the reason.
- Interview invitations, updates and cancellations; self-scheduling links.
- Offer letters to sign, and a reminder before one runs out.
- Portal sign-in links they ask for, portal links the team sends
  (**Email portal link**), documents the team asks them for, and requests to
  name referees.
- The candidate experience survey, once, when an organization switches it on.

To the team (migration 0072), one email to the one person something waits on:

- A follow-up assigned to them: a candidate's message, upload or ask to move an
  interview, an offer to sign back, or an automation rule.
- A requisition waiting for their approval, when it is their turn.
- An offer waiting for approval, to every owner and administrator but its author.
- Feedback they owe, an hour after an interview they sat on ends.
- A note that mentions them (migration 0076). The email names who wrote it and
  about whom, and links to the note; the note itself stays in openATS.

Each is sent once. Follow-ups, owed feedback and mentions count only while recent, so
switching this on does not announce a backlog. Anyone can turn these off under
Account → Sign-in and security. Team invitations are emailed to the person
invited as well as shown to the administrator to copy.

To each open job's hiring team (migration 0114), one email per job each
morning, from 08:00 in the person's time zone (else the organization's), listing
who applied in the day before, with a link to each and a count of everyone
still waiting in the first stage. A morning after nobody applied sends nothing.
The hiring team is the job's recruiters, coordinators and hiring managers, and
whoever created the job while it has no recruiter; interviewers, approvers and
observers are not told. Nobody is told about an application they added
themselves. Each email lists only applicants its reader can see. Anyone can turn
the digest off on its own under Account → Sign-in and security, and it stops
with the other team emails.

## CV reparsing

Reparsing compares incoming work and education entries with both the reviewed
record and its original extraction. Display position is no longer used as
identity. Names are normalized for case and punctuation; employer suffixes such
as Ltd and Inc are ignored. Roles with different known start dates stay separate.

Reviewed and manually added rows are preserved. New entries remain unconfirmed.
Corrected skill names are matched against their recorded original names as well;
punctuation remains significant so C and C++ are separate skills.
Matching is one-to-one: ambiguous matches are kept for review rather than silently
discarded. This can leave an apparent duplicate when the evidence is insufficient.
Legacy parses without a usable original profile have less matching evidence.
New parses store the normalized extraction separately from the provider's raw
response, and preserve its original row index independently of display order.

## Interview scorecards and calendar files

Settings → Interview scorecards supports creating, editing, copying, activating
and deactivating templates, with rating, yes/no and written criteria. Owners and
administrators can assign a template to a manageable job's stage. An unassigned
stage uses the oldest active organization template. An inactive stage template
also falls back to that default.
The scheduling form starts with the application's current stage and allows
choosing another stage or the organization default.

Once a template has feedback, its criteria cannot be edited through the API;
copy it for new criteria. An interview with existing feedback keeps that template
for later interviewers, even if the stage is reassigned or the template deactivated.
Names, descriptions and availability can still be maintained.

Scheduled interviews expose **Download calendar event** on the candidate profile.
The `.ics` file imports into calendar applications; downloading sends nothing.

### Emailed invitations

The scheduling form's **Email calendar invitations** option (on by default) sends
standard iTIP invitations, which Google Calendar, Outlook and Apple Calendar accept
from email with no account connection. **Send calendar invitations** turns them on
for an interview scheduled without them.

- The candidate and each interviewer receive separate invitations. The candidate's
  lists only the candidate and the organizer; interviewers' list the panel and link
  to the candidate profile when the site address is set.
- Every change queues only what differs: an updated invitation with a higher
  SEQUENCE for people whose event changed (time, title, location, video link or
  panel), a cancellation for anyone removed, and a cancellation to everyone when
  the interview is cancelled or marked a no-show. Saving without changes sends nothing.
- The event UID matches the calendar download, so a downloaded event and an
  invitation are the same event in a calendar.
- The organizer address is `IMAP_REPLY_ADDRESS`, else the organization's from
  address (Integrations → Email), else `SMTP_FROM_ADDRESS`, else the scheduler's
  own address. Responses (accept or decline) arrive there as ordinary
  email; they are not read back into openATS.
- A candidate who has withdrawn consent to processing, has no email address, or has
  been erased is not invited, and consent is checked again when sending. Erasing a
  candidate deletes the invitations about their interviews.
- Background work sends queued invitations with the rest of the outbox, through
  the organization's account. Until email is set up they stay queued, and each
  interview shows who holds an invitation and whether it was sent, queued or
  failed.

Members can also connect their own Google or Microsoft calendar so scheduling
sees their busy time there; see [calendar connections](#calendar-connections).

### Candidate self-scheduling

**Schedule interview → Let the candidate choose** creates the interview without a
time and a link the candidate books from. Choose what the link offers:

- **Times I pick**: up to 20 specific times. Only these are offered, so nothing is
  booked over a meeting openATS cannot see.
- **Any time the interviewers are free**: every time inside each interviewer's
  weekly hours, within a date range of up to about two months, less the
  interviews they already have in openATS and anything busy in a calendar they have
  connected, with an optional gap either side. Every interviewer on the panel has
  to be free.

Each interviewer sets their weekly hours under **Account → Interview hours**, in
their own time zone; 09:00 stays 09:00 across daylight-saving changes. A link
offering availability cannot be created until everyone on the panel has hours,
and **Check times** shows exactly what the candidate would see, including which
picked times clash with other interviews.

- The link is shown once and only its SHA-256 hash is stored. **Send a new link**
  replaces a lost one; the old one stops working. **Withdraw the link** stops it,
  and cancels the interview if nothing was booked.
- With **Email the link to the candidate**, the link goes to the candidate's email
  thread like any other message. This needs the site address, since the link must
  open the booking page; without it, copy the link instead.
- The booking page needs no account. It shows times in the candidate's own time
  zone, with any other zone one choice away, and hides the video link until a time
  is booked.
- Booking gives the interview its time and sends the usual calendar invitations.
  Two candidates cannot take the same interviewer's time: bookings that share an
  interviewer wait for each other and check again, and the second is asked to
  choose another time.
- Until the minimum notice before the interview, the candidate can move it (up to
  three times) or cancel it from the same link. A candidate who cannot make any
  offered time can say so. Either way the interview is cancelled, invitations are
  withdrawn, and the person who issued the link gets a follow-up on their overview.
- A link acts with the authority of the member who issued it. It stops working if
  that member can no longer manage the job, the candidate withdraws consent or is
  erased, or it expires unused (after 7 days by default).
- Working out who is busy reads only start and end times, across every job in the
  organization, through a database function. Neither the recruiter nor the
  candidate learns what the other interviews are. Busy time sits behind one
  interface in `ats/core/scheduling.py`, which reads both openATS interviews and
  connected calendars.

### Calendar connections

Each member connects one calendar under **Integrations → Calendar**: Google Calendar
or Microsoft Outlook. openATS then reads when they are busy there, and leaves those times
out of scheduling links and flags them in **Check times**. Only start and end
times are read, never titles or attendees.

Event writing is a separate, explicit opt-in. A member can select it while
connecting, or upgrade a read-only connection later. openATS then creates a private
event in that member's own calendar for every interview they are assigned to.
It updates the event when the interview moves or changes and removes it when the
member is removed or the interview is cancelled. These events contain no attendee
list, so providers do not send a second set of invitations; candidate and panel
invitations remain the existing iTIP email workflow.

Which providers members can connect is an administrator's choice, made on the
same page. For each of **Google Workspace** and **Microsoft 365**, an owner or
administrator registers an OAuth application with the provider and pastes its
client ID and secret there. The page shows the redirect URI to register,
`{site address}/api/calendar/callback/google` or `.../microsoft`, and the
steps in Google Cloud or Microsoft Entra. For Microsoft it also asks for the
directory: a tenant ID or domain limits connections to one company, and
`organizations` (the default) admits any work or school account.

- The client secret is encrypted before it is stored (migration 0070; see
  [Keys for stored secrets](#keys-for-stored-secrets)). It is write-only: the page shows that one is saved, and the
  application's database role cannot select it. Changes are audited by field name.
- An administrator can turn a provider off. Nobody can connect it while it is off,
  and calendars already connected through it are reported as unreadable rather
  than read. Members can still disconnect.
- A different client ID needs its own secret, and it disconnects everyone who
  connected through the old application: they reconnect from the same page.
- Without a workspace setup, the server's environment configuration below
  applies, so an operator can still configure one application for every
  organization on a deployment. A workspace's own setup takes precedence, and
  removing it falls back to the server's.

The deployment needs only the site address (set under Integrations → Email,
or `PUBLIC_BASE_URL`). The settings below are optional: the key, since openATS keeps
one of its own, and the client ID and secret once administrators set providers
up in the app:

```dotenv
# One or more Fernet keys, comma separated. The first encrypts; any decrypts.
CALENDAR_TOKEN_KEYS=
GOOGLE_CALENDAR_CLIENT_ID=
GOOGLE_CALENDAR_CLIENT_SECRET=
MICROSOFT_CALENDAR_CLIENT_ID=
MICROSOFT_CALENDAR_CLIENT_SECRET=
# common accepts work, school and personal accounts; a tenant ID limits it to one directory.
MICROSOFT_CALENDAR_TENANT=common
```

- Read-only connections ask Google for `calendar.freebusy`, and Microsoft for
  `Calendars.ReadBasic` and `offline_access`. Opting into event writing additionally
  asks Google for `calendar.events`, or Microsoft for `Calendars.ReadWrite`. A
  connection where the person withheld the requested access is refused rather
  than saved.
- The return from the provider completes only in the session that started it,
  once, within ten minutes, with PKCE.
- Refresh and access tokens are encrypted before they are stored, and the
  application's database role cannot select those columns. With
  `CALENDAR_TOKEN_KEYS`, rotate by putting a new key first and keeping the old one
  until every connection has refreshed. Losing every key means everyone reconnects.
- A calendar that cannot be read is reported, not guessed at: **Check times** names
  it, and the times offered are what they would be without a connection. A grant
  the provider no longer accepts marks the connection as needing reconnection,
  shown under **Integrations → Calendar**, and it is not tried again until then.
- Interview changes enqueue event work in the same database transaction. The
  worker claims it after commit, retries transient failures with backoff, and uses
  a stable Google event ID or Microsoft `transactionId` so a retry cannot create a
  duplicate. Account and interview screens show pending, successful, and failed
  sync state. Background work does the event sync.
- Disconnecting first removes known ATS-created events. If that cleanup cannot
  complete, openATS keeps the connection so the member can retry safely. It then
  deletes the tokens and asks Google to revoke the grant. Microsoft offers no
  equivalent grant-revocation endpoint; remove the app from the account's
  permissions to revoke it there.
- Tests use a fake provider behind the HTTP client. Live connections to Google and
  Microsoft need verification in the configured deployment, including Google's
  OAuth app verification for sensitive scopes once more than 100 people connect.

### Video meeting links

When scheduling an interview, or sending a candidate a link to pick a time,
**Video call** offers a pasted link, **Make a Google Meet link**, **Make a
Microsoft Teams link**, **Make a Jitsi link**, and **Make a Zoom link** once an
administrator has set up Zoom.

- The meeting is made through one panel member's own calendar connection: the
  person scheduling, when they are on the panel, otherwise the first panel
  member whose connected calendar is the right kind and lets openATS add events.
  Nobody on the panel with such a calendar, and scheduling says so and asks for
  a pasted link instead.
- Their private calendar event for the interview is written with the meeting
  attached, and the join link the provider returns becomes the interview's
  video link. From there it is in the invitations, the candidate's portal,
  everyone's calendar event and the **Join video call** button.
- Invitations wait for the link, for up to 15 minutes from when the interview
  gets its time, so the candidate's first email has it. For a self-scheduled
  interview the wait starts when the candidate books.
- Google is asked with the same request id every time the event is saved, so
  an edit keeps the meeting made the first time. Teams needs a work or school
  Microsoft account with Teams; a personal account gets the event without a
  meeting, and the interview says why.
- Pasting a link later stops the generated one being used. Changing the panel
  so the host leaves it moves the meeting to someone still on it, with a new
  link.

#### Jitsi

A Jitsi link is made at once, with no account: a room named
`interview-` and a random UUID, on the server under **Integrations → Video
meetings** (`https://meet.jit.si` unless you run your own). Nobody needs an
account to join. The public meet.jit.si asks the first person in to sign in
as moderator; a self-hosted Jitsi server can drop that.

#### Zoom

Zoom meetings are made in the organization's own Zoom account through a
Server-to-Server OAuth app:

1. In the Zoom App Marketplace choose **Develop → Build App →
   Server-to-Server OAuth**.
2. Add the scopes `meeting:write:meeting:admin` and
   `meeting:delete:meeting:admin` (older apps: `meeting:write:admin`), and
   activate the app.
3. Under **Integrations → Video meetings**, enter its account ID, client ID and
   client secret. openATS asks Zoom for a token before saving, so wrong details are
   refused there and then. The secret is sealed like a mail password and never
   shown again; back up `SECRET_KEY_FILE` (or set `MEETING_SECRET_KEYS`).

The worker makes the meeting once the interview has a time, on the app owner's
account with a waiting room and no joining before the host. Changing the time,
length or title moves the same meeting. Cancelling the interview, deleting it,
or switching it to another kind of link deletes the meeting in Zoom; a link
someone pasted in its place is kept. Invitations wait for the Zoom link as they
do for Meet. When Zoom keeps refusing, the interview shows why after the third
try and the Video meetings card says **Needs attention**. Removing Zoom stops new
meetings; meetings already made stay in Zoom.

## Interview recordings

The interview notes page records voice and video memos for the interviewer,
and with the candidate's consent, the interview itself (from the room's camera
and microphone, or a call in another browser tab). Recordings upload in chunks
while they run, so a closed tab loses at most the last ten seconds or so.

Administrators set the rules under **Settings → Interview recording**:

- **What may be recorded:** memos and interviews, memos only, or nothing.
- **Days kept:** 1 to 365, counted from the interview. The worker deletes
  recordings once they expire. Shortening the period also shortens recordings
  already made; lengthening it applies only to new ones.
- **Panel sharing:** when allowed, the interviewer can share a recording with
  the interview panel. Otherwise only the person who made it can play it.
  Turning sharing off withdraws every share.
- **Ask in invitations:** emailed interview invitations also ask the candidate
  about recording.
- **Transcripts:** a written transcript of each recording, once the server
  and the AI register allow it. See [Transcripts](#transcripts).

Consent comes from the candidate in their portal, through **Ask by email
first** or the invitation, or from the interviewer confirming that the
candidate agreed in the room. The wording the candidate sees follows the
settings above, and the exact text is kept with their answer. A "no" from
either place deletes that interview's recordings; memos stay.

Asking by email needs the site address set under **Integrations → Email**.
Without it, no email goes out, but the question still waits in the
candidate's portal.

`MAX_RECORDING_CHUNK_BYTES` (16 MB) and `MAX_RECORDING_BYTES` (2 GB) cap one
uploaded chunk and one whole recording.

### Transcripts

A speech-to-text service can turn each finished recording into timed lines of
text. On the interview notes page, the interviewer searches the transcript,
plays the recording from any line, and adds a quoted line to their notes.

Everything is set up in the app, under **Settings → Interview recording →
Transcripts**, in three steps. Each shows whether it is done and what it is
waiting for:

1. **Choose the speech-to-text service.** Either **OpenAI**, with an API key
   from the organization's OpenAI account, or **your own service**: a Whisper
   server you run, or anything else that accepts OpenAI's
   `/audio/transcriptions` request, so recordings never leave your network.
   Enter its address (the part before `/audio/transcriptions`) and the model
   name. The API key is write-only: it is encrypted before it is stored and
   never shown again, and changing the service or its address removes it, so
   a key only ever goes where it was entered for. **Test connection** sends
   one second of silence, never a recording.
2. **Approve it in the AI register.** One button registers the service as
   "Interview transcripts" (key `interview-transcriber`, the model as its
   version, purpose Transcription, limited risk) and approves it in the
   signed-in administrator's name. A link opens the entry under
   **Settings → AI register**, which links back here. Choosing another model
   needs another approval.
3. **Turn transcripts on.** This is possible only once the steps above are
   done.

**Integrations** shows a "Speech to text" card with how transcripts stand,
which links to the same place. Administrators also get links from the
interview notes page when a transcript is waiting on the setup.

Whoever runs the server can override this with environment variables. Without
them, every organization chooses its own service:

| Variable | Meaning |
| --- | --- |
| `INTERVIEW_TRANSCRIPTS=false` | No transcripts on this server. The settings say so. |
| `TRANSCRIPTION_URL`, `TRANSCRIPTION_API_KEY`, `TRANSCRIPTION_MODEL` | One service for every organization, shown read-only in the settings. Each organization still approves it and turns transcripts on. |
| `TRANSCRIPTION_SECRET_KEYS` | Fernet keys for saved API keys. Unset, openATS keeps its own in `SECRET_KEY_FILE`. |
| `TRANSCRIPTION_MAX_BYTES` | The largest file the service takes in one request, 25 MB by default (OpenAI's limit). |
| `FFMPEG_PATH` | Where ffmpeg is, `ffmpeg` by default. See below. |

What happens then:

- Every recording finished afterwards is queued, and the worker sends it to
  the service, one at a time. An earlier recording gets a transcript when its
  author asks for one.
- **Candidates are told.** The consent wording gains a sentence saying a
  transcript is made and deleted with the recording, and the consent log keeps
  whether it did. A recording of the interview is transcribed only when the
  candidate agreed to wording that mentioned transcripts. Memos are the
  interviewer's own voice and are transcribed whenever transcripts are on.
- **A transcript belongs to its recording.** Whoever can play the recording
  can read it, and it is deleted with the recording: on expiry, when its
  author deletes it, when the candidate says no, and when the candidate is
  erased.
- **Each call is logged** as a model run against the application. The run
  keeps what was sent and how it went (sizes, number of lines, any error) but
  never the words, because the run log outlives the recording.
- **Failures say why.** A service that is busy, rate limiting or unreachable
  is tried again later, up to three attempts. A refused key, a missing model
  or a file that is too large fails at once with the reason, and the author
  can try again once it is fixed.

**Video and long recordings.** A service takes only so much in one request
(25 MB at OpenAI), and an hour of interview video is about 450 MB, nearly all
of it pictures. Two things keep video within the limit:

- **A sound-only copy, recorded in the browser.** While recording video, the
  browser also records the sound alone at 32 kbps, about 14 MB an hour, and
  uploads it beside the video. That copy is what is transcribed. It is never
  played, adds nothing to the size shown, and is deleted with its recording.
  If any part of it fails to upload, the recording carries on, and the
  transcript is made from the video instead.
- **ffmpeg on the server**, when it is installed: openATS then takes the sound out
  of whatever it sends, as mono Opus files of at most 20 minutes each, so any
  recording fits, however long. On Windows, `winget install Gyan.FFmpeg`;
  on Debian or Ubuntu, `apt install ffmpeg`. Restart openATS afterwards.

Without ffmpeg, a recording without a sound copy is sent as it was made, so
only those under `TRANSCRIPTION_MAX_BYTES` are transcribed: video recorded
before the sound copy existed, and voice memos over about 50 minutes, are not.
Step 1 of the transcript setup says which applies to the server.

Not built yet: correcting a transcript's words by hand, telling speakers apart,
and searching across every interview's transcripts at once.

## Incoming candidate replies over IMAP

Outgoing email uses `IMAP_REPLY_ADDRESS`, when configured, for Reply-To,
whichever account sends it. Configure a mailbox dedicated to one organization:

```dotenv
INBOUND_EMAIL_BACKEND=imap
IMAP_HOST=your-imap-host
IMAP_PORT=993
IMAP_USERNAME=your-mailbox-user
IMAP_PASSWORD=your-mailbox-password-or-app-password
IMAP_MAILBOX=INBOX
IMAP_REPLY_ADDRESS=recruiting@example.com
IMAP_ORG_ID=your-organization-uuid
IMAP_USER_ID=your-worker-member-uuid
```

Keep credentials in deployment secrets or an untracked `.env`. The worker member
must be an active owner, administrator or recruiter; normal candidate access
policies still apply. Use a separate worker configuration for each organization.
TLS certificate validation is required. This adapter uses IMAP login credentials;
OAuth-only mailboxes need an app password if supported, or a future OAuth adapter.

Background work checks the mailbox on every pass; `python -m ats.worker --once`
runs a single pass. Only enable it after configuring the mailbox: a pass
connects to the actual mail service. The worker checks at most 50 messages per pass, with a bounded batch size.
`IMAP_MAX_MESSAGE_BYTES` defaults to 2 MiB. Mailbox UIDs and UIDVALIDITY are tracked
in PostgreSQL, and imported replies have a uniqueness constraint against duplicates.

Replies must reference an outgoing message through In-Reply-To or References, and
the sender must be one of that message's recipients. Organization and candidate
identity come from the existing thread, never from an email address alone. Outbound
message IDs are committed before SMTP starts, allowing a fast reply to thread even
while submission is finishing. An email address match is not proof of identity.

Replies appear in candidate correspondence; **Refresh messages** reloads the thread.
The composer offers saved email templates and displays the configured delivery state.
The worker reads the mailbox without changing read/unread flags or deleting mail.
Unmatched, oversized and unsupported messages stay in the original mailbox and
are logged by outcome without message content. They are skipped in subsequent
passes; an operator can reset that mailbox's checkpoint to reprocess them after
correcting configuration. Plain text is preferred; HTML is converted to text.
Attachments are not imported. Replies without a matching sent-message reference
do not create candidate records or new conversations.

## Two-factor sign-in

Members turn on two-factor sign-in under **Account → Two-factor sign-in**. After
their password, sign-in asks for a six-digit code from an authenticator app
(RFC 6238 time-based codes, which 1Password, Google Authenticator, Microsoft
Authenticator and similar apps produce), or one of ten recovery codes.

```dotenv
# Optional: without it, openATS keeps a key of its own (see Keys for stored secrets).
TWO_FACTOR_SECRET_KEYS=
# The name authenticator apps show beside the account.
TWO_FACTOR_ISSUER=openATS
```

- It needs no configuration: authenticator secrets are encrypted with
  `TWO_FACTOR_SECRET_KEYS` when the server sets them, and otherwise with a key
  openATS keeps of its own ([Keys for stored secrets](#keys-for-stored-secrets)).
- Setup asks for the password again, shows a QR code and the key for typing by
  hand, and turns on only after the first code from the app matches. Recovery
  codes are then shown once; only their SHA-256 hashes are stored. Turning it on
  signs the member out of their other sessions.
- A correct password with two-factor on issues no session. The response is 401
  with the code `two_factor_required` and a five-minute, single-use cookie scoped
  to the sign-in routes, so only that browser can finish at
  `POST /api/auth/login/two-factor`.
- Codes are accepted one thirty-second step either side of the server's clock,
  and each works once: a code from the same or an earlier step than the last one
  accepted is refused. Five wrong codes lock the second factor for
  `LOCKOUT_MINUTES`. The count belongs to the second factor rather than the
  password, so signing in again with a correct password does not reset it.
- Turning it off or replacing recovery codes needs the password and a current
  code or recovery code. Resetting a forgotten password by email does not turn it
  off.
- An owner or administrator can reset a member who lost their device from
  **Settings → Team**. The member is signed out everywhere and signs in with their
  password until they set it up again. Administrators cannot reset owners, their
  own account, or someone who also belongs to an organization they do not
  administer.
- Enabling, disabling, replacing codes, using a recovery code and an
  administrator's reset are recorded in the audit log.
- Secrets are encrypted before they are stored. With `TWO_FACTOR_SECRET_KEYS`,
  rotate by putting a new key first and keeping the old one while anyone still
  uses a secret stored under it. Losing every key locks out everyone using
  two-factor until an administrator resets them.
- Single sign-on is unaffected: the identity provider is where an organization
  using SAML or OIDC enforces multi-factor authentication, and a member without a
  password is told so on their account page.
- **Requiring it across an organization:** owners and administrators turn this on
  under **Settings → Two-factor sign-in**, which also shows how many people who
  sign in with a password have it on. Someone who has not set up their own cannot
  turn it on; they would be the first person it stopped.
  - A member with a password and no second factor is not refused. Their password
    is checked as usual, and instead of a session they get the pending sign-in
    cookie with the code `two_factor_setup_required`, set one up at
    `POST /api/auth/login/two-factor/setup`, and confirm it at
    `POST /api/auth/login/two-factor/enrol`, which issues the session and returns
    the recovery codes. No session exists until that is done, and every session
    the account had before is ended.
  - While an organization requires it, nobody in that organization can turn their
    own off; the refusal names the organizations asking for it, since a second
    factor protects every organization a person belongs to.
  - A session issued without a second factor cannot be switched into an
    organization that requires one.
  - Single sign-on accounts are counted separately and left alone, since this
    product cannot check what the identity provider asked for.
  - Turning the requirement on and off is recorded in the audit log.

## Passkeys

**Account → Sign-in and security → Passkeys.** Anyone can add a passkey and
then choose **Sign in with a passkey** on the sign-in page: no email, no
password, just their fingerprint, face or device PIN.

- A passkey is a key pair made by the person's phone, computer, security key
  or password manager (iCloud Keychain, Google Password Manager, 1Password,
  Bitwarden). openATS keeps only the public key. It works only at this site's
  address, so a look-alike site cannot use it.
- Adding one asks for the account password again, so a session left open on a
  shared computer cannot quietly add someone else's device. Each one can be
  named, renamed and removed; the list shows whether it is synced across
  devices and when it was last used. Adding and removing are in the audit log.
- Every passkey is made and used with user verification, so **a passkey
  sign-in counts as two-factor**: it skips the authenticator code and
  satisfies an organization that requires two-factor sign-in.
- Passkeys are made for the site address (`PUBLIC_BASE_URL`, or the one saved
  under Integrations → Email). Changing that address means adding passkeys
  again. Browsers allow passkeys only over https, or on localhost.
- A passkey whose counter goes backwards (a cloned security key) is refused,
  as is a replayed answer, one for another site, and one made without
  verifying the person.

## Access: networks, email domains and sign-in alerts

Migration 0126. **Settings → Access** (owners and administrators):

- **Allowed networks.** Addresses and ranges openATS may be used from. Every
  request by a person or an API key is checked, and so is signing in; from
  anywhere else openATS answers 403 and says how to get in. Saving a list that
  leaves out the address of the person saving it is refused. Behind a reverse
  proxy the server must see the real client address: the production compose
  file sets `FORWARDED_ALLOW_IPS` for Caddy. Changes reach every server
  process within 30 seconds.
- **Invitable email domains.** Invitations go only to addresses at these
  domains and their subdomains.
- **Sign-in alerts** (on by default). Each person is emailed when they sign in
  from a browser and network (by /24, or /48 for IPv6) not used in the last 90
  days. Only a hash of the two is kept, and forgotten after a year.

## Custom roles and department or location scopes

Migration 0132. **Settings → Roles** (owners and administrators) builds roles
from access openATS already has, so no check is invented or skipped:

- an **account role**: recruiter, hiring manager, interviewer or limited;
- whether the role can read **equal opportunity totals**;
- optional **job access**: a hiring-team place (recruiter, coordinator, hiring
  manager or observer) on every job in chosen departments, their
  sub-departments included, and/or locations. Ticking nothing in a list means
  any; both empty means every job.

Give a role to someone under **Team → Change**. They take its account role and
equal opportunity access, and the database adds them to the hiring team of each
matching job, marked as coming from their role. New jobs, a job moved to
another department and added or removed job locations are covered at once.
Editing a role re-applies it to everyone holding it; deleting one leaves its
members with the account role and removes the job access.

- A job's hiring team shows these places as "Through their role" and they
  cannot be removed there; change the role instead. Adding the same place by
  hand keeps it after the role goes.
- Owners and administrators cannot hold a custom role, since they already see
  everything. Choosing an account role by hand under Team replaces a member's
  custom role.
- API: `GET/POST /api/settings/roles`, `PUT/DELETE /api/settings/roles/{id}`,
  `PUT /api/team/members/{user_id}/role` with `{"access_role_id": ...}`.

This migration also fixes changing a member's account role under Team, which
failed with "infinite recursion detected in policy for relation membership".

## Signing in with Google or Microsoft

This is the organization's own single sign-on with a familiar button, not a
public "sign in with any Google account". An owner or administrator connects
the company's Google Workspace or Microsoft Entra ID under **Integrations →
Single sign-on** and verifies its email domain, exactly as for any other
provider. Nothing else is switched on.

- When someone types a work address that is routed to a provider, the next step
  reads **Continue with Google** or **Continue with Microsoft**, with the
  provider's mark. Any other provider keeps **Continue to single sign-on**.
- On an installation with one organization, the buttons also appear on the first
  screen, before an address is typed (at most four; a provider that is neither
  Google nor Microsoft is shown under the name its administrator gave it).
  Where several organizations share an installation the first screen stays as
  it was: showing the buttons there would tell a stranger which company uses
  which provider.

Only providers that are switched on and have a verified domain are offered. The
provider is recognised by the host of its issuer or sign-in URL
(`accounts.google.com`; `login.microsoftonline.com` and Microsoft's national
cloud hosts). Who may sign in is unchanged: the verified-domain, invitation and
membership rules decide that, whichever button was pressed.

## SAML single sign-on

SAML uses [python3-saml](https://github.com/SAML-Toolkits/python3-saml) with strict
validation and the configured IdP certificate. Set the site address (under
Integrations → Email, or `PUBLIC_BASE_URL`) to the externally reachable HTTPS
base URL.

Owners and administrators set providers up under **Integrations → Single
sign-on**, for OpenID Connect or SAML. For SAML they enter the identity
provider's entity ID, its HTTPS sign-in URL and signing certificate (PEM), and
the names of the email and name attributes (`email` and `name` by default). The
screen shows the reply address and each provider's metadata address to register
at the identity provider, and proves the organization's email domains by DNS
(**Check now**) before a provider is used. Under **Claims and new accounts**,
leave new accounts off unless people unknown to openATS should receive one, with the
role chosen there.

The metadata is also at:

```text
GET /api/auth/sso/saml/{provider_id}/metadata
```

Register the returned SP entity ID and assertion consumer URL at the IdP. The
consumer endpoint is `/api/auth/sso/saml/callback`. Configure the IdP to sign
**both the response and assertion**, use SHA-256 or a stronger supported algorithm,
and supply a stable NameID plus exactly one email attribute. Existing verified-domain,
invitation and membership rules govern account linking and access.

Sign-in starts through the same work-email flow as OIDC. The callback requires
the initiating browser's short-lived Secure/HttpOnly correlation cookie, exact
InResponseTo binding and a single-use stored request. It rejects invalid signatures,
wrong issuer/audience/destination, expired assertions and replayed callbacks.
Only the SAML correlation cookie uses SameSite=None for the cross-site POST;
the application session remains SameSite=Lax.

Supported scope is SP-initiated login, unsigned AuthnRequests and signed,
unencrypted responses/assertions. IdP-initiated login, signed AuthnRequests,
encrypted assertions and SAML single logout are not implemented.

## SCIM provisioning

**Integrations → Single sign-on → SCIM provisioning** (owners and
administrators). An identity provider such as Okta, Microsoft Entra ID or
Google adds people to the team, keeps their names and emails current, and
switches them off when they leave. Use it with single sign-on: people added by
SCIM have no password and sign in through it.

1. Choose the role people join as: interviewer, hiring manager, recruiter or
   administrator. SCIM never makes owners. Anyone's role can be changed
   afterwards under **Settings → Team**.
2. Make a SCIM token. It is shown once, starts with `scim_`, and only its hash
   is stored. Making a new one ends the old one at once.
3. In the identity provider, add a SCIM 2.0 app with the **SCIM base URL**
   shown (your site address followed by `/api/scim/v2`), the token as a bearer
   token, and `userName` as the person's email address.

What it does:

- **Adding someone** creates their account, or joins an existing openATS account
  to the organization, with the chosen role. Someone already a member is
  refused as a duplicate, which providers treat as already done.
- **Changing someone** updates their name, and their email, for a person who
  belongs to this organization only; an account shared with another
  organization keeps its name and email.
- **Deactivating or deleting someone** switches their membership off, which
  signs them out and stops them signing in. They are not deleted, so the
  hiring record keeps who did what. Turning them back on in the provider
  restores them. The last active owner cannot be switched off.
- Users are the only resource. Groups are listed as empty, and roles are kept
  in openATS. API key identities are never listed.

Providers' small differences are allowed for: Entra ID's capitalised `Replace`
and string values such as `"False"`, Okta's patches without a path, and
filters on `userName` or `externalId`. Stopping provisioning revokes the
token and leaves everyone already added as they are.

## Choosing the AI provider

Every AI feature (CV parsing with `RESUME_PARSER=model`, question drafting and
panel feedback summaries) goes through one module, `ats.core.llm`, which calls
the provider the server names:

| Setting | Meaning |
| --- | --- |
| `AI_PROVIDER=anthropic` | The default. Needs `ANTHROPIC_API_KEY`. PDFs go to the model as documents, so layout is kept. |
| `AI_PROVIDER=openai` | The OpenAI chat completions API, which Ollama, vLLM, LM Studio, OpenRouter, Gemini's OpenAI-compatible endpoint and OpenAI itself answer. |
| `AI_BASE_URL` | Where that server is, ending in `/v1`. Defaults to OpenAI. |
| `AI_MODEL` | The model to call. Required for `openai`; with `anthropic` it overrides each feature's default. |
| `AI_API_KEY` | Only when the server asks for one. A model on the same machine usually does not. |
| `AI_TIMEOUT_SECONDS` | How long to wait for an answer (default 180). Local models can be slow. |

To keep candidate data on your own hardware, run a model with Ollama and point
openATS at it:

```
AI_PROVIDER=openai
AI_BASE_URL=http://localhost:11434/v1
AI_MODEL=qwen3:14b
```

With an OpenAI-compatible provider, a PDF CV is turned into text on the server
first (that API has no common document type), and images go as images to a
vision model. The reply must match the same schema as with Anthropic; a reply
that does not is recorded as a failed run, never guessed at.

AI register entries are per feature, not per provider. Each run records the
provider and model that produced it, so when you change either, review the
feature's register entry and its recent runs before relying on the new model.

## AI register and human review

Settings → AI register lists every AI system processing candidate data. A newly
registered system is a draft and cannot run. **Approve** records the signed-in
administrator and time; the database overwrites any other approver supplied.
**Suspend** stops use and keeps the approval history; **Retire** is permanent.
After a system has recorded runs, its identifier, version, provider, purpose
and risk tier are fixed: register a new version instead. The resume parser must
still be registered with the key and version reported by the configured parser.

Model runs, score explanations and reviews are visible only to members who can see
the application (or candidate/document) the run concerns; administrators see all.
Reviews are append-only and are recorded as the signed-in user, who must be able
to manage the job.

**AI reviews** lists successful runs from high-risk systems on active applications
without a review. An integration producing scores writes a `model_run` with
`application_id`, `score` and `output`, and one `score_component` per factor with
its weight, value, contribution and quoted evidence. The review endpoint is:

```text
POST /api/ai/runs/{run_id}/reviews
{"action": "accepted" | "overridden" | "ignored", "rationale": "...",
 "decision": {"type": "advance" | "reject", "to_stage_id": "...", "reason_code_id": "...", "note": "..."}}
```

An override needs a rationale. With `accepted`, the decision is recorded as automated
and cites the review; with `overridden`, it is the reviewer's own decision, linked to
the run and review. `ignored` records no decision. The review and decision commit
together, and a refused decision leaves no review. The database refuses an automated
decision whose review did not accept the output, a run used on a different
application, and an automated decision from a run that did not succeed.

No scoring model ships with the project. `db/seed_dev.py` adds a high-risk
"Demo match scorer (seed data)" with one labelled run for development only.

## Privacy requests, retention and consent

**Privacy** (owners and administrators) has two tabs.

*Data requests.* Log a request on the day it arrives; the deadline is one month
from receipt. The request lists candidate records using the subject's email
address. Verify the requester's identity before linking one: an address match is
not proof. Deadlines can be extended to three months after receipt with a noted
reason, and a refusal needs a reason the subject can be given. Closed requests
accept further notes only.

Access and portability requests download a JSON export of the linked person:
profile, contact details, documents (metadata), applications with decisions,
interviews, feedback, offers, equality answers, all notes including private ones,
messages, referrals and who made them, consent history, and automated processing with explanations and human
reviews. Document files themselves are downloaded from the candidate profile.

An erasure request is completed only by erasing, which requires typing the
subject's email address. Erasure is anonymization of the whole merge family:

- Deleted: contact details, links, work history, education, skills, tags,
  referrals, notes, documents and their parses, careers drafts, equality answers.
- Blanked: name and profile fields; message addresses, subjects and bodies;
  scorecard text; interview titles, locations and links; offer equity text;
  merge snapshots; free text in decisions, model inputs and outputs, score
  evidence, review rationales, and consent IP address, user agent and evidence.
- Kept: the fact and timing of applications, decisions and reason codes, scores,
  consent given or withdrawn, the data request itself, and an audit entry.

Open applications are withdrawn through the decision log using an active
withdrawal reason. Queued outgoing messages are marked failed. Stored files are
queued in `storage_purge` and deleted once no document refers to the key, first
by the request and then by the worker. Erasure cannot be undone.

*Retention.* Each period applies to a person only when every application in
their merge family is past its period; someone who never applied is a prospect
timed from their last update. Standing talent-pool consent pauses the clock.
Policies only anonymize: the database refuses `hard_delete`, which would have to
delete the decision log. Review the due list, then erase it by typing the phrase
shown, or turn on automatic erasure. Automatic erasure is off by default for each
organization; with it on, background work erases due records about once an
hour and deletes purged files on every pass.

*Consent.* A candidate's **Privacy** tab shows current consent per purpose and its
history. Owners, administrators, recruiters and hiring managers who can edit the
candidate can record a change with a note of how it was communicated. Consent
records are visible only to members who can see the candidate.

Erasure, retention and export functions run as the schema owner. As with the
existing careers and SSO functions, that role must bypass row-level security.

## Requisition approvals

Owners and administrators set the rule under **Settings → Approvals**: whether
jobs need approval before they open, and a default chain of approvers in order.

- **Submit:** a draft job goes for approval from **Job details & publishing →
  Approval**. The chain starts from the default and can be changed for that job.
  The person submitting cannot be one of its approvers.
- **Decide:** approvers decide one at a time, in order. A job waiting on someone
  appears in the **Awaiting your approval** panel on their dashboard. The last
  approval opens the job. Sending it back needs a reason and returns the job to
  draft, and the remaining approvers are skipped.
- **Withdraw:** anyone who manages the job can withdraw a request to change the job,
  then submit it again. Every round is kept, with the terms approvers were shown:
  title, openings, employment type, department and pay.
- **What approvers can see:** they are added to the job's team as approvers, so they
  can open a job they otherwise have no part in.
- **Enforcement:** a trigger on `job` enforces the rules for every path, not only
  these screens:
  - With approval required, a draft job cannot open until a round is approved.
  - Nobody can set a job to *awaiting approval* by hand.
  - While a round is in review, the job's status and the terms above cannot change.
  - A job approved once can go on hold and reopen without another round.
- **Existing jobs:** turning the rule on does not affect jobs that are already open.
- **Audit log:** submitting, each approval, sending back, withdrawing and changes
  to the rule are recorded.
- **Not built yet:** chains chosen automatically by department or pay, and email
  reminders to approvers.

## Duplicating a job

**Job details & publishing → Duplicate job** starts a new requisition from one
you can see. Owners, administrators and recruiters can do it. The copy needs a
reference of its own, and can take a new title.

- **What comes across:** the pipeline; each stage's scorecards and interview
  kits that are still in use; the application questions still being asked, in
  order, each keeping its link to the question library; the places; the hiring
  team and hiring manager, without anyone who has left; and the posting's
  wording, as an unpublished draft.
- **What does not:** applications, notes, referrals, interviews, approval rounds,
  automation rules, and the original's approvers on the team.
- **Approval:** the copy is a draft. When the organization requires approval, it
  needs a round of its own. Until it is submitted, its chain starts from the one
  that last approved the original, less anyone who has left; otherwise it starts
  from the organization's default chain.
- **Where it came from:** the copy's header links to the original for anyone who
  can see it. Deleting the original only removes the link.

## Job health, closing and templates

Migration 0092 adds three things to jobs.

- **How a job is doing:** every job can have a **fill-by date**, set when it is
  created, under **Job details**, or on its **Health** tab. The jobs list shows
  how long each open job has been open and flags the ones that need attention,
  with a **Needs attention** filter and sort. A job is flagged when:
  - nobody has applied for a while (14 days by default);
  - someone has been in one stage too long (14 days);
  - an interviewer has not sent a scorecard after an interview (2 days);
  - its fill-by date is within a week, or has passed, with openings still to
    fill.

  Administrators change the three numbers under **Settings → Job health**.
  Closed jobs are never flagged. The **Health** tab shows days open (or time to
  fill once filled), hires against openings, new applicants in the last 30
  days, and how many people reached each stage. Each flag links to where it is
  dealt with: the posting, the pipeline, or the interviews whose feedback is
  owed.
- **Closing a job:** **Close job** asks how it ended (filled, cancelled,
  closed, or on hold) and lists everyone still in the pipeline. In one step,
  which either all happens or none of it does:
  - those ticked are rejected with a reason, and emailed from a template if
    one is chosen;
  - people who agreed to be kept on file can go to a talent pool, whether or
    not they are rejected;
  - the posting comes off the careers site (except on hold, which only hides
    it);
  - the hiring team, the job's creator and its hiring manager are emailed,
    unless they turned team emails off.

  If an active automation already emails people who are rejected, no email is
  chosen by default, so nobody hears twice. Closed and on-hold jobs have
  **Reopen job**; the posting then needs publishing again.
- **Job templates:** **Save as template** on a job keeps:
  - its wording and pay;
  - its stages, with their scorecards and interview kits;
  - the application questions it still asks;
  - its places, hiring team and hiring manager;
  - its careers site wording.

  **Create a job → From a template** (or **Start a job** on **Jobs →
  Templates**) makes a draft from one. Anything gone since (a retired
  scorecard, a person who left, a deleted place) is left out. The draft goes
  through approval like any other job. Templates are kept by owners,
  administrators and recruiters. Edit a template's wording and pay directly.
  To change its stages, questions or team, save a job over it. Deleting a
  template leaves the jobs started from it as they are.

## Candidate portal

Candidates follow their applications at `/portal`, with no account and no
password.

- **Signing in:** the careers site links to `/careers/{slug}/portal`, where a
  candidate enters the email they applied with. The answer is the same whether or
  not the address is known, and requests are limited to five per address and 30
  per network address every 15 minutes. A known address is emailed a single-use
  link that works for 15 minutes.
- **The link email:** it goes through a small outbox for email openATS sends on its own
  behalf (`system_email`), which background work delivers. The body is cleared
  once sent, and a link past its time is not sent at all. Until email is set up
  nothing is emailed.
- **Links from the team:** anyone who can see a candidate can create a portal link
  from the profile (**Candidate portal link**), valid once for three days. This is
  audited.
- **Sessions:** exchanging a link starts a seven-day session in its own cookie, sent
  only to `/api/portal`. The link is removed from the address bar as it is used.
- **Who the portal reaches:** the portal belongs to an organization and an email
  address. It shows every candidate record in that organization, including records
  merged into one, that carries the address. Removing the address removes the
  access.
- **What candidates see:** each application with a candidate's-eye status (Under
  review, Interviewing, Offer made, Offer accepted, Offer declined, Hired, Not
  progressing or Withdrawn), never an internal stage. Also upcoming interviews
  with their location or video link, and offer letters.
- **Offers:** candidates read and sign or decline offer letters in the portal, with
  the same checks and evidence as the emailed link.
- **Withdrawing:** candidates can withdraw an application with one of the
  organization's withdrawal reasons ("Lost contact" is left out). This is recorded
  as the candidate's decision and voids any unanswered offer letter.
- **Their data:** candidates can ask for a copy of their data or for it to be
  deleted. This opens a data request for administrators, due in a month; a second
  request of the same kind while one is open is not duplicated. They can also
  change whether they are kept on file for other roles, recorded as a consent
  change.
- **Documents the team asks for:** anyone who can reach the candidate can ask them
  for a document from the profile (**Documents asked for**), naming it and saying
  what is needed. The candidate sees the open request in the portal and sends the
  file against it; the request closes as it arrives, and only the candidate can
  close it. A request can be withdrawn while it is open, and one already fulfilled
  stays as it is.
- **Telling the candidate:** asking also emails the candidate's primary address:
  what is wanted, the note, any due date, and a single-use link into the portal
  that works for three days (migration 0068). It goes through the same outbox as
  portal sign-in links, so it waits until email is set up, and it is dropped
  rather than sent late once its link has
  expired, or once the request is withdrawn, fulfilled or erased. Each open
  request shows whether its email was sent. Someone with no address, or who has
  been erased, is not written to; the request still waits in their portal.
- **Documents candidates offer:** a candidate can also send something nobody asked
  for, choosing what it is (CV, cover letter, portfolio, transcript, right to
  work, reference or other). Offer letters and signed offers are not on the list:
  those are the organization's own documents.
- **What is accepted:** PDF, DOCX or UTF-8 text, validated as the careers site
  validates a CV, up to `MAX_UPLOAD_BYTES`, and limited to 20 files per address
  every 15 minutes. Where a file is going is decided before a byte is stored, so a
  file nobody can receive is never written. Files sent this way are marked as from
  the candidate on the profile, and the responsible member gets a follow-up.
- **Moving an interview:** where the team offered self-scheduling and the notice
  period has not passed, **Choose another time** mints a fresh scheduling link and
  opens it; the link that was emailed stops working, as when the team reissues one.
  Otherwise the candidate asks for a different time, with an optional note. The ask
  is recorded on the interview, shown to whoever opens it, and clears itself once
  the time or the status moves. Nothing is rescheduled without a person.
- **Messages:** candidates write to the hiring team about an application. The
  message arrives as inbound correspondence on the candidate's conversation, where
  every other word between them and the team already lives, and leaves the job's
  recruiter (else its hiring manager, else whoever opened it) a follow-up. The team
  replies from the profile as usual. Twenty messages per address every 15 minutes.
- **Enforcement:** every read and change goes through a database function that
  checks the session first. Erasure ends the person's portal sessions and links,
  and removes the requests made of them; an access export carries what was asked
  for and whether it was sent.

## Job alerts, where candidates stand, and careers site analytics

Migration 0096 adds three things to the candidate's side.

- **Job alerts and the talent community:** under the list of roles, a
  visitor can leave an email address to hear about new roles. They can narrow
  it to one department, a city or country (remote jobs always match), or some
  words to look for in the title or posting.
  - Nothing is sent until they follow the link in the confirmation email.
    Sign-ups never confirmed are deleted after a week.
  - Signing up an address that is already confirmed changes nothing until
    that address's owner confirms, so nobody can change or reset someone
    else's alert.
  - Background work emails each confirmed alert at most once a day, listing
    the new matching roles published since they signed up. Confidential
    roles, and roles not on the careers site, are never included.
  - Every alert email carries a link of its own to change what they hear
    about or stop. Stopping deletes the alert and the address.
  - A separate, unticked box joins the **talent community**. Confirming then
    keeps them on file as a candidate, records their consent to be kept on
    file (captured on the careers site), and adds them to the pool chosen
    under **Settings → Job alerts**.
  - **Settings → Job alerts** turns sign-ups off, chooses that pool, counts
    who is signed up, and lets an administrator find and remove someone who
    asks directly. Erasing a candidate also deletes their alerts.
- **Where candidates stand:** the candidate portal shows each open
  application's place in its job's process:
  - the steps ahead;
  - the step it is at, what happens there and how long it usually takes;
  - what comes next.

  The words come from **Settings → What candidates see**, one set per kind of
  stage (applied, review, screening, assessment, interview, offer, hired), so
  the team's own stage names are never shown. Changes are in the audit log.
  An administrator can also switch on a short email to candidates who wait at
  a stage longer than its usual time. It goes once per stage, only to
  candidates who have not withdrawn agreement to their application being
  processed, and only once the site's address is known. It is off by default,
  and each one shows in the candidate's activity.
- **Careers site analytics:** the careers pages count each step of a visit
  once:
  - the list of roles;
  - a job page;
  - starting to apply;
  - reaching the questions and the last step;
  - applying.

  Each count is kept per day, job and source: a tracking link, a known board,
  a campaign source tag, the referring site, or direct. No cookie is set, and
  nothing about any visitor is stored. **Reports → Careers site** shows:
  - the funnel from visit to application;
  - sources, with the hires among those who applied;
  - each job page's conversion;
  - how many are signed up for alerts.

  Confidential or unpublished jobs count only toward the site as a whole.

## Offer approval chains, negotiation and new starters

Migration 0095 adds three things to offers.

- **Approval chains:** **Settings → Offer approvals** lists who approves
  offers, in order. Each step is a named member or the job's hiring manager.
  A step can apply only from a base salary in one currency, or only to one
  department. Submitting an offer builds its chain from the steps that apply:
  - whoever drafted the offer is left out;
  - nobody is asked twice;
  - a hiring manager who has left is skipped.

  Each approver is emailed when it is their turn, and reminded a day later,
  and approves or sends it back (with a reason) from their Overview. The last
  approval approves the offer. Sending back returns it to draft, and
  resubmitting starts a new round with the rules as they then stand. With no
  steps, any owner or administrator other than the author approves, as
  before.
- **Negotiation:** every offer keeps a history, written by the database so no
  path is missed:
  - drafted and submitted;
  - each approval step;
  - sent back or returned to draft;
  - every change of terms, with what changed and why;
  - extended;
  - what the candidate asked for;
  - how it ended, including a candidate signing or declining in their portal.

  **The candidate came back** on an offer records their ask (in words, and
  the pay or start date they want). It can return the offer to draft to
  revise it, even once extended; any letter waiting for a signature is
  withdrawn. **Reports → Offers** shows offers made, the share accepted, how
  long candidates take to answer, how many were negotiated, and the reasons
  recorded with each decline.
- **New starters:** when an offer is accepted, by the team or by the
  candidate signing, the new hire's start checklist begins:
  - the start date comes from the offer;
  - the items come from **Settings → Start checklist**, each due some days
    before the start;
  - the team's items go to the job's recruiter.

  **New starters** lists everyone being prepared, soonest first. The team
  ticks off and assigns items, adds its own, and writes the first-day details
  and a welcome. The new hire sees those, and their own items, in their
  candidate portal, and ticks them off there. Whoever has open items is
  emailed a week and a day before the start. For the HR system:
  - the **onboarding.started** webhook carries identifiers and the start
    date, as every webhook does, never names or pay;
  - **Export for HR** downloads everyone being prepared, with their terms, as
    a spreadsheet, recorded in the audit log.

## Offer letters and signing

Owners and administrators keep letter templates under **Settings → Offer letters**.
A template is plain text with placeholders such as `{{candidate_first_name}}` and
`{{base_salary}}`. An unknown placeholder is refused when the template is saved,
rather than appearing blank in a letter.

- **Preparing:** on an offer, anyone who manages the job prepares a letter from a
  template. The offer's terms fill the placeholders, and the wording can be edited
  and previewed as a PDF while it is a draft.
- **Sending:** a letter can be sent once the offer is approved. Sending freezes the
  PDF and records its SHA-256, extends the offer through the decision log, and
  queues an email to the candidate's primary address with a private link. The
  person sending also sees the link, to share it themselves. Set the site
  address so the emailed link includes your address.
- **The link:** it opens `/offer/sign` with the token in the address's fragment, so
  it is not sent to servers or written to logs. Only the token's SHA-256 is stored.
  It works until the offer's expiry, or for 30 days if the offer has none.
- **Signing:** the candidate reads the letter, types their name and confirms that
  doing so signs it. This is a simple electronic signature. In one transaction the
  database checks the letter is unchanged since they opened it, records the
  signature, accepts the offer, writes the decision as the candidate's, and audits
  it with their IP address and browser. The signed copy adds a signature
  certificate with the document hash, the times, the address the link was sent to,
  the IP address and the browser.
- **Declining:** the candidate chooses one of the organization's offer-decline
  reasons, adding a note where the reason needs one. The offer is declined through
  the decision log.
- **Voiding:** voiding a letter, returning the offer to draft, rescinding it, or
  recording the outcome by hand stops the link working. Voiding asks why, and the
  offer lists each voided letter with when it was voided, whether it had been
  sent, and the reason.
- **Privacy:** access exports include letters and their signing evidence. Erasure
  deletes letters and their files. Where employment law requires keeping a signed
  contract, decide that before confirming an erasure.
- **Fonts:** PDFs use `OFFER_LETTER_FONT` (a TrueType font path) if set. Otherwise
  they use a DejaVu or Arial font already on the machine, and failing that a
  built-in font that covers Latin-1 only. The letter text stored and shown to the
  candidate is exact either way.
- **Counter-signature:** a template can say that its letters are complete only
  once the employer signs back (**Someone here signs it back before it is
  complete**). The letter carries that answer from the moment it is prepared, and
  it cannot change after the letter is sent, since it is part of what the
  candidate signs.
  - The candidate's signature is recorded exactly as it otherwise would be, and
    stops there: no acceptance decision, and the offer stays extended. The
    candidate is told the team signs it back. Whoever sent the letter gets a
    follow-up.
  - Anyone who manages the job then signs back from the offer, typing their name
    against the signed copy's hash. That writes the acceptance decision, accepts
    the offer, and completes the letter in one transaction.
  - The executed copy carries both names under the letter and one certificate
    covering both signatures, with each signer's time, IP address and browser.
    It is what both sides download from then on.
  - An access export records when the employer signed back, and as whom.
- **Reminders:** an organization can have one reminder sent to a candidate whose
  letter is running out of time, set under **Settings → Offer letters** as a number
  of days before the letter expires. Off unless it is set. The worker queues it as
  an ordinary message on the candidate's conversation, from whoever sent the
  letter, so the team sees it; the existing outbox delivers it. A letter earns
  exactly one, and only while the offer is live, the application is active, the
  person has not been erased and has not withdrawn consent to processing.
  - The reminder cannot carry the signing link: only that link's hash was ever
    stored, so nobody can reproduce it. It points at the candidate portal, where
    the letter is waiting behind a sign-in link the candidate asks for themselves.
- **Not built yet:** signing-provider integrations such as DocuSign or Dropbox
  Sign. These need a provider account, credentials and a callback address, so
  nothing here can be exercised without one; the built-in typed-name signature is
  the whole of what this product does today.

### Signing through DocuSeal

For employers who need a recognised e-signature service rather than openATS's own
typed-name signature (migration 0123). **Integrations → E-signature**: enter
DocuSeal's API address (`https://api.docuseal.com`, `https://api.docuseal.eu`,
or `https://your-docuseal-server/api` for a self-hosted DocuSeal) and an API
key. openATS checks the key with DocuSeal, seals it (back up `SECRET_KEY_FILE`, or
set `ESIGN_SECRET_KEYS`) and never shows it again.

- The candidate's offer page then offers **Sign with DocuSeal** instead of
  typing a name. openATS sends DocuSeal the same letter with signature and date
  fields for the candidate (DocuSeal's text tags), with DocuSeal's own emails
  off, and takes the candidate to the signing page. A second click reuses it.
- **Nothing DocuSeal sends is trusted.** The worker asks DocuSeal, with the
  organization's key, how each pending submission stands: every 2 minutes for
  the first hour, every 15 for a day, then hourly. When it is completed, the
  signed PDF DocuSeal returns becomes the signed copy, and the letter is signed
  through the same path as a typed signature, so counter-signing, the accept
  decision and the audit log are unchanged. The evidence names the DocuSeal
  submission.
- A decline in DocuSeal leaves a follow-up for whoever sent the letter rather
  than guessing a reason. A letter voided, declined in openATS or expired stops
  being checked.
- The portal keeps the typed signature; turning DocuSeal off goes back to it
  everywhere. Letters already signed stay signed.

## Application questions

Anyone who manages a job adds questions under **Job details & publishing →
Application questions**. The careers site asks them when someone applies, and
each candidate's profile shows the answers under the application.

- Six kinds: short answer, paragraph, yes or no, one choice, several choices, and
  number. Each can be required. A required question left unanswered refuses the
  whole application, so nothing is half-submitted.
- A question can set a requirement: the answer a yes/no question needs, the options
  of a one-choice question that meet it, or a minimum for a number. **An answer
  that misses a requirement never rejects anyone.** It is flagged on the pipeline
  card, in the Stage cell of the applications list, and on the profile, for a
  person to review. The application stays active. This keeps the careers site's
  promise that every rejection is recorded with a reason and reviewed by a person.
- Applicants see the questions, never the requirements.
- An answer keeps the question as it was asked, so rewording a question later does
  not change what earlier applicants appear to have answered. Option IDs are kept
  when options are relabelled.
- A question nobody has answered is deleted when removed. One with answers is
  retired: it leaves the careers site, and its answers stay on profiles. An answered
  question cannot change kind; add a new one instead.
- The database checks every answer's shape, the chosen options and required
  questions, and works out whether an answer meets the requirement. Answers are
  written only through `careers_record_answers`, in the transaction that creates
  the application.
- Access and portability exports include each answer and whether it met the
  requirement. Erasure deletes the answers.
- Confidential jobs are never on the careers site, so the editor is hidden for them.
- **The library shared across jobs:** owners and administrators curate the
  organization's questions under **Settings → Application questions**. Anyone who
  manages a job takes copies from it (**Add several questions → Your library**),
  and an administrator can push a question a job already asks the other way, into
  the library.
  - A copy is the job's own from then on. Editing the library never changes a job
    already asking it, and editing a job's copy never changes the library. That
    follows the rule answers already live by: what a person was asked stays what
    they were asked, and a live posting does not change under an applicant.
  - Each copy keeps a pointer back to the library question it came from, so a job
    shows which of its questions are shared and the library shows how many jobs
    ask each one. A job cannot take the same library question twice.
  - One live wording per question: the library refuses a second question with the
    same prompt, since asking the same thing two ways is what it exists to stop.
  - Removing a library question that jobs have copied retires it, so the copies
    keep their source; one nobody has taken is deleted.

## Interview question bank

Administrators keep the bank under **Settings → Interview questions**. It exists so
a question is written and reviewed once, away from the pressure of a live
interview, instead of being improvised per panel.

- A question carries **guidance** — what to listen for — shown to the interviewer
  beside the question. A question without it leaves each interviewer to invent a
  private bar, which is the thing structured interviewing exists to prevent.
- A question may name the **scorecard criterion** it produces evidence for. The
  link is optional: plenty of good questions open a conversation rather than score
  a criterion. Where it is set, a rating traces back to a question actually asked.
  Deleting a scorecard template clears the link and keeps the question.
- Questions carry free tags, used only to find them when assembling a kit.
- Only owners and administrators write the bank; every member reads it, because an
  interviewer needs the question and its guidance. Changes are audited.
- A **kit** is an ordered set of questions. Attaching one to a job stage fixes what
  that stage asks before anyone meets the candidate, mirroring how a scorecard
  template is fixed to a stage. Attaching is job management, not administration.
- Whoever schedules an interview divides its questions across the panel, on the
  interview itself: **Divide the questions across the panel** starts from the
  stage's kit, and for each question they choose an interviewer or the whole
  panel, put the questions in order, leave out any not wanted, or **Share out
  evenly**. **A question belongs to one interviewer per interview**, enforced by
  the database, so a four-person loop does not spend three of its slots on the
  same opening question. A question left unassigned belongs to the whole panel.
- An interviewer sees their own share inside the scorecard form and records what
  they heard. The note hangs off their own scorecard, so only its author may revise
  it — the same rule as the ratings beside it. Colleagues read the notes under
  **View answers** on the submitted scorecard.
- A note keeps the **prompt as it was asked**. Rewording a question later does not
  change what an earlier interviewer appears to have been answering.
- A question nobody has used is deleted outright. One that has been asked, or that
  a kit still lists, is **retired** instead: the database refuses the delete and
  says which of the two it was. Retired questions leave new kits and panels and can
  be restored.
- Not built yet: reporting on which questions actually separate strong candidates
  from weak ones.

## Drafting interview questions with a model

Off unless a deployment sets `QUESTION_DRAFTING=true`, has a model to call
(see Choosing the AI provider),
and has an approved `question_generation` entry in the AI register. All three,
deliberately: this is the one feature that calls a third party without a
candidate being involved.

- **The model reads the job, never a candidate.** Title, department, employment
  type, description, requirements, the active scorecard criteria, and the
  questions already in the bank so it does not repeat them. A model that never
  sees an applicant cannot rank one, which is what keeps drafting out of the
  Annex III tier that match scoring sits in.
- The prompt refuses the protected ground outright — age, race, religion, sex,
  gender, sexual orientation, marital or family status, pregnancy, disability,
  health, citizenship, national origin, criminal record, credit, union
  membership, salary history — and is told to draft around a job description
  that asks for any of it.
- **A draft is not a question.** It lands in `interview_question_draft` and stays
  there. Approving it writes the row to the bank; discarding writes nothing.
  Both are decisions a named administrator makes.
- Every draft carries the `model_run` that produced it, and **every decision
  writes a `human_review` against that run**: `accepted` when the wording stood,
  `overridden` when it was edited or discarded, with the reason. A discard must
  say why. The database refuses to mark a draft decided until the review row
  exists, so the evidence of oversight cannot be forgotten.
- A reviewer edits the wording, guidance, tags and criterion in place before
  approving. The editing fields are the point rather than a convenience: a
  reviewer who cannot change the wording tends to approve it unchanged.
- A decided draft is final. It records what a person did with a model's output,
  so it stops being editable once decided.
- A failed invocation is logged too, on its own connection so that reporting the
  failure does not roll the record back. An operator sees a model failing rather
  than a model going quiet.
- Not built yet: drafting from a stage rather than a whole job, and reporting on
  how often a model's drafts survive review.

## Panel feedback summaries

Off unless a deployment sets `FEEDBACK_SUMMARIES=true`, has a model to call
(see Choosing the AI provider),
and has an approved `summarization` entry in the AI register.

This is the highest-risk feature in the repository, so it is the most fenced.
Three rules live in the database rather than in the interface:

- **It never decides.** A summary helps someone read feedback that already
  exists. Nothing in the feature touches the `decision` table, the model is
  forbidden from recommending an outcome, and the screen says so under every
  summary it renders.
- **It is invisible until a person releases it.** A summary is written
  `pending_review` and only whoever can manage the job sees it in that state.
  Releasing it records a `human_review` against the model run; rejecting it
  records an override and must say why. The database refuses to mark a summary
  reviewed until the review row exists.
- **It is never visible to an interviewer who still owes feedback at that
  stage.** Independent assessment is the entire reason scorecards are
  structured; a synthesis read before submitting would anchor the interviewer to
  the panel's view, which is the specific harm the format prevents. The rule is
  `can_read_feedback_summary`, applied in the row-level policy, so it holds
  regardless of which query asks. It applies to a hiring manager on the panel
  too — managing the job buys no exemption from writing your own view first. A
  cancelled or no-show interview does not hold anyone back.

The failure mode worth designing against is not hallucination, it is averaging.
A synthesis that turns three yes votes and one serious reservation into
"generally positive" has destroyed the most useful thing in the file. So
disagreement is a separate column (`split`) rather than a paragraph, the prompt
is told that a lone dissenting voice is never a rounding error, and the screen
renders disagreement first.

- Only **submitted** scorecards are read. An unsubmitted draft is a half-formed
  thought, not a view.
- The model sees the feedback and nothing else: no resume, no candidate name, no
  prior decision. It is told never to repeat or infer a protected characteristic,
  and to route an interviewer comment that rests on one into `unresolved` as a
  comment needing review, without repeating the detail.
- A summary records exactly which scorecards it read, so **staleness is a fact
  rather than a guess**: feedback submitted afterwards is counted and shown.
- A failed invocation is logged on its own connection, so reporting the failure
  does not roll the record back.
- Not built yet: summarising across every stage of a pipeline rather than one,
  and reporting on how often a released summary is later contradicted.

## Debriefs, candidate prep, interviewer load and interview days

Migration 0094 adds four things to interviews.

- **Independent feedback:** nobody reads the panel's feedback on an
  application while they owe a scorecard of their own on it, including for an
  interview still ahead. They see that a colleague sent feedback, never what
  it says, until theirs is in. This is the same rule that already guarded
  feedback summaries, now applied to scorecards themselves.
- **Debrief:** each application has a **Debrief** page (linked from the
  Interviews tab once anyone has sent feedback). It shows:
  - who is on each panel and whose feedback is in;
  - every recommendation;
  - each criterion side by side across interviewers, with disagreements
    (ratings two or more apart, or yes against no) called out in words.

  Each person who may read the feedback votes (strong yes to strong no), and
  can change their vote; votes belong to the stage the candidate is at.
  Someone who manages the job records the decision: move forward to a stage,
  put on hold, or not progressing with a reason. It is a pipeline move like
  any other, in the decision log, with the votes as they stood kept beside it.
- **Preparing the candidate:** an interview can carry notes for the candidate
  (the agenda, what to bring, what to prepare). Members set their own job
  title under **Account → Interview availability**. The candidate's
  invitation and their portal then say whom they will meet, by name and
  title, never by email address, and what to prepare. From the portal, the
  candidate can ask for an adjustment: step-free access, extra time,
  captions, a sign language interpreter, a quiet room, breaks,
  screen-reader-friendly materials, or something they describe. Whoever booked
  the interview and the job's recruiters and coordinators are emailed. The
  request shows on the interview until someone who manages the job
  acknowledges it, with what will be done, which the candidate then sees.
- **Interviewer load and feedback speed:** **Interviews → Interviewer load**
  (owners and administrators) shows, for each week, everyone's interviews
  against their weekly limit, the week after, feedback owed and late, and how
  fast their feedback usually comes back. Everyone else sees their own line
  under Account. Scheduling warns before booking someone already at their
  limit that week, without refusing. Feedback later than the organization's
  limit (Settings → Job health, two days by default) is emailed once to the
  job's recruiters and whoever booked the interview.
- **Interview days:** **Plan an interview day** on the Interviews tab
  schedules several sessions back to back, each with its own panel, kind and
  length, with a break between them. **Find times** offers up to three starts
  a day where every panel is free in turn, from their weekly interview hours,
  less interviews already booked and their connected calendars. Interviewers
  are invited to their own session only. The candidate gets one invitation
  for the whole day with its itinerary. Moving any session updates the
  candidate's itinerary, and the portal shows the sessions under the day's
  name.

## AI help with writing

Migration 0129. Four assistants, each its own entry in the AI register, so each
is approved, paused and audited on its own. All are off unless the server sets
`AI_ASSIST=true`, has a model to call (see Choosing the AI provider), and an
administrator has registered and approved the entry (key below, version
`1.0.0`). Where one is available a **Draft with AI** button appears.

| Assistant | Register key | Purpose | Where | What the model sees |
| --- | --- | --- | --- | --- |
| Job description | `assist-job-description` | drafting | A job's Settings → Details | The job's facts. No candidate data. |
| Email to a candidate | `assist-candidate-email` | drafting | The candidate's Messages tab | The candidate's first name, the job title, the purpose. |
| Interview brief | `assist-interview-brief` | summarization | Interview notes | The job's requirements, the candidate's work history and skills, the questions assigned. **Never the candidate's name.** |
| Notes summary | `assist-notes-summary` | summarization | The candidate's Notes tab | The team's last 30 notes, as written. |

- Every answer is a draft in a box the person edits, copies or puts in place.
  Nothing is sent, saved to a record or decided by it. The model is told never
  to judge, score or rank anyone, never to speculate about protected
  characteristics, and to mark gaps rather than invent facts.
- Every call, including a failed one, is a model run in the register with what
  the model saw, so it can be reproduced or challenged.
- There is no AI scoring, ranking or chat agent that acts on records: those
  make an ATS a high-risk AI system, and openATS leaves decisions to people.

## Interviewer pools and training

An interviewer pool is a kind of interview your team trains people for, such as
*System design*. Owners, administrators and recruiters manage them under
**Settings → Interviewer pools** (migration 0077).

- **Members and stages:** each member is *shadowing*, *reverse shadowing* or
  *qualified*. Someone who already interviews well can join as qualified.
- **Training:** the pool says how many interviews a trainee shadows, watching a
  qualified interviewer, and how many they then lead while one watches. An
  interview counts once it has ended, if it was not cancelled, and only if they
  joined its panel after reaching their current stage.
- **Sign-off:** a person who manages pools moves each trainee on, and nobody can
  sign off their own training. Moving someone on before they have done what the
  pool asks needs a reason. Every step is kept, with who decided it, when, and
  whether it was early.
- **Scheduling from a pool:** choosing a pool in the schedule form lists its
  members, qualified people with the lightest week first, with each person's
  interviews that week and their limit. Trainees take their part
  automatically, whichever way they join the panel. A shadow joins in the
  shadow role and is invited. Someone reverse shadowing joins as an
  interviewer, owes feedback like any other, and has their training stage
  recorded beside them. A trainee cannot be on a panel without a qualified
  member of the same pool.
- **Weekly limits:** each person sets the most interviews they want in a week
  under **Account → Interview availability**, and an administrator can set it for
  anyone. Weeks run Monday to Sunday in the organization's time zone, and every
  interview counts whatever the job. Scheduling warns before someone goes over
  their limit but does not stop it.
- **Pools in use:** a pool someone has been scheduled from cannot be deleted,
  because its training record is kept. Switch it off instead, and it is no longer
  offered.

## Assignments: take-home tasks and timed tests

On any application, **Assignments → Send an assignment** (people who manage
the job). Write one for this candidate or start from a template under
**Settings → Assignments** (administrators keep those; sending copies one, so
editing a template never changes what was sent).

- **Take-home task:** the instructions show as soon as the candidate opens the
  link, and it is due by a date.
- **Timed test:** before starting, the candidate sees only a short brief and
  how long they will have. The questions appear when they press **Start**, and
  a clock counts down from then.
- The candidate gets a single-use link by email and answers in writing, with a
  link (a repository, a document) and with one file. Files are checked by the
  virus scanner like every upload and kept with the candidate's documents.
  They hand in once.
- **Lateness is recorded, never enforced against a dropped connection:** work
  after the time limit, or after the due date for a test already started, is
  taken and marked with the minutes over. An unstarted link closes at the due
  date; **Send again with a new date** sends a new link and the old one stops.
  **Withdraw** closes it for good.
- When work is handed in, whoever sent it (or the job's recruiter) gets a
  follow-up to review it. Anyone who can see the application can read and
  review it with a recommendation and notes. A reviewer sees the others'
  reviews only once their own is in, as with interview feedback; people who
  manage the job see them all.
- Erasing the candidate removes their answers; the team's reviews stay as the
  record of what was decided.

## Reference checks

Anyone who manages a job asks for references from the **References** section of
an application, on the candidate's **Applications & offers** tab (migration 0078).

- **Who is asked:** the team enters referees they already have, or emails the
  candidate a single-use portal link to name referees themselves, or both. A
  candidate cannot name themselves, or the same person twice.
- **The referee's form:** each referee is emailed a single-use link to
  `/reference/<token>`, valid for 14 days. It shows who the candidate is and the
  role, then the organization's reference questions. The referee answers, after
  agreeing that the hiring team will read the answers and that the candidate may
  see them and the referee's name if they ask for the data held about them. Or the
  referee declines, with an optional reason. Either way the link is used up.
- **Reading references:** only people who manage the job see references.
  Answers are kept with each question as it was asked. When a referee answers,
  the person who asked gets a follow-up (and so the team-notice email), or the
  job's recruiter if that person has left.
- **Chasing and stopping:** **Send a new link** replaces a link that has not been
  answered or has run out; the old one stops working. **Stop asking** ends a
  request: its open links stop working and emails not yet sent are dropped.
  Answers already given stay.
- **The candidate's view:** the portal lists each request with the referees named
  and whether each has answered, never what they said.
- **Questions:** owners and administrators set the questions under **Settings →
  Reference checks**. Each is a written answer or one of a few choices, and can be
  required. Every organization starts with six.
- **Privacy:** an access request's export includes the references, without the
  referees' email addresses. Erasing the candidate erases the references and the
  referees.
- **Needs:** email and the site address, set up under Integrations → Email;
  without the address a referee is recorded but not emailed, and the team is
  told why.

## Candidate experience survey

Owners and administrators switch the survey on under **Settings → Candidate
survey** (migration 0079). It is off until then.

- **Who is asked:** candidates not taken forward (by default only those who had
  an interview) and candidates who are hired, each once, a chosen number of days
  after the decision. Only applications closed since the survey was switched on
  are asked, so switching it on does not survey everyone already turned down.
  Switching it off and on again starts the clock again. Erased candidates and
  prospects are never asked.
- **The survey:** four questions on a page reached from the email. How likely
  they are to recommend applying (0 to 10), three statements about being kept
  informed, being treated well and the time it took (strongly disagree to
  strongly agree), and one thing to do better. The link works once, for 14 days.
- **Anonymity:** a response keeps the job, whether they were hired or not taken
  forward, whether they reached an interview, and the week it arrived: never the
  application, the person or the time. The invitation remembers only that it was
  answered. Nobody reads responses directly.
- **Totals:** owners, administrators and recruiters read them in **Reports →
  Candidate experience**, for a period and a job. That view shows the net promoter
  score, how many of those asked in the period answered, the three statements'
  averages, and the same for each group. Any group of fewer than five responses is
  held back, and comments appear only once at least five people have answered, in
  no particular order.
- **Privacy:** an access request's export lists the invitations sent to the
  person, not what anyone answered, since answers were never linked to them.
  Erasing the candidate removes their invitations; anonymous answers stay.
- **Needs:** email and the site address, set up under Integrations → Email.
  Background work sends the survey.

## Outreach sequences

Owners, administrators and recruiters write short email sequences on the
**Outreach** page and start people on them from a candidate's profile (migration
0080). They are for people who have not applied, such as someone sourced.

- **Sequences:** up to ten emails, each sent a number of days after the one
  before (the first, a number of days after starting). `{{first_name}}`,
  `{{job_title}}`, `{{sender_name}}` and `{{organization}}` are filled in for each
  person; anything else in double braces is refused, so nothing goes out with a
  gap in it. A sequence that names the role needs a job when someone is started
  on it. Editing a sequence changes the emails not yet sent. A sequence someone
  has been sent cannot be deleted, only switched off.
- **Sending:** each email goes from the person who started the sequence, as an
  ordinary message on the candidate's correspondence and through the same
  outbox. A reply threads back like any other. The worker sends the steps when
  they fall due.
- **Stopping:** before each email the sequence stops by itself if the person has
  replied, asked to stop, applied, or been erased, if they have no email
  address, or if whoever started it can no longer send outreach. The team can
  stop it at any time. A person is in one sequence at a time.
- **What every email says:** each carries a link to stop the emails. The first
  also says how the person's details were found and what is held, and that they
  can ask for it or for it to be deleted, which data protection law asks for
  when someone is contacted first.
- **Opting out:** the stop link needs no sign-in. Stopping is recorded as a
  withdrawal of marketing consent, with the date and the network address, on the
  candidate's **Privacy and consent** tab. Nobody can start that person on a
  sequence again until they give consent again.
- **Privacy:** an access request's export lists the sequences the person was sent
  and how far each got. The emails themselves are in their correspondence.
  Erasing the candidate removes their place in any sequence.
- **Needs:** email and the site address, set up under Integrations → Email.

## Hiring plan, team activity and the weekly summary

Migration 0098 adds three views to Reports.

- **Hiring plan:** every open job you can see, against its openings and
  fill-by date, with a forecast of the next hire. The forecast is
  deliberately simple, so anyone can check it:
  - the job's furthest-along active candidate;
  - how long the organization's own hires took, over the past year, from
    that kind of stage to a hire (the middle value, used only with at least
    three hires behind it);
  - otherwise the usual time to fill from opening, by department where there
    is enough history.

  Each job reads as on track, at risk (forecast after its fill-by date),
  past its target, filled, nobody in the running, or too early to tell, with
  the reason in words. The benchmarks are organization-wide counts and
  medians only, so a forecast is not limited to the jobs one person sees and
  no individual record is exposed. Departments roll up openings, hires,
  hires left and jobs at risk.
- **Team activity** (owners and administrators): per member over the chosen
  period, people moved on and turned down, interviews, scorecards and the
  usual time from an interview to its scorecard, offers, emails and the
  usual time to answer a candidate's reply; and now, feedback owed, replies
  waiting on them, their open jobs and active candidates. It is a workload
  view, not a ranking.
- **Weekly summary email:** anyone can ask for it from Reports, preview it,
  and stop it there. It goes on Monday from 07:00 in their own timezone (else
  the organization's), and counts only what they can see:
  - new applicants, by job;
  - people moved forward, interviews held, offers made and hires;
  - interviews booked for the week ahead;
  - replies waiting on them, scorecards they owe, and people stuck in a
    stage.

  A week with nothing in it sends nothing.

## Team inbox, bulk email, sending later and templates

Migration 0097 adds four things to writing to candidates.

- **Team inbox:** **Inbox** in the menu lists candidate replies waiting on
  someone, oldest first, with a count beside the menu item.
  - A thread waits when the candidate wrote last and nobody has replied or
    marked it handled since.
  - It waits on whoever it was given to, otherwise the recruiter on the
    candidate's newest open application (or the job's creator).
  - Reply in place, mark it handled, or give it to a recruiter, hiring
    manager or administrator.
  - Views: waiting on me, waiting on anyone, or every recent thread.
  - A reply left two working days is emailed once to the person it waits
    on, if their notifications are on.
- **Bulk email:** from the Candidates list ("Email them"), a talent pool
  ("Email everyone") or a job's pipeline bulk panel. Up to 200 people get
  their own copy, in their own thread, with the placeholders filled for
  each. A preview shows a few copies and who will be left out, and why:
  - no address;
  - erased;
  - asked not to be contacted (marketing consent withdrawn);
  - nothing to fill a placeholder, such as `{{job_title}}` for someone with
    no open application.

  Each send is kept as a batch: what went, to whom, and who was skipped.
- **Send later and quiet hours:** the composer can send at a set time in
  the candidate's own timezone (or the organization's, when theirs is not
  known). **Settings → Quiet hours** holds email a person writes late at
  night or at the weekend until the candidate's next morning. The composer
  says when it will go, and the writer can send it straight away instead.
  A message waiting to go is marked scheduled in the thread and can be
  cancelled; a cancelled one is kept, marked, and never sent. Automatic
  emails, such as "Application received", are not held.
- **Smarter templates:**
  - anyone who emails candidates can keep templates of their own under
    **Account → Email templates**, which only they see;
  - a template can be for a kind of stage, and is offered first when a
    candidate is at it;
  - snippets (directions, what to bring, a sign-off) drop into any email:
    shared ones are kept by administrators under **Settings → Email
    templates**, personal ones under Account;
  - placeholders now include `{{sender_name}}` and `{{sender_first_name}}`;
  - nothing is sent with a placeholder left in it, from the composer, the
    inbox or bulk email;
  - automation only sends shared templates.

## Notes and mentions

Notes are written on a candidate's **Notes** tab by anyone who can see the
candidate, including interviewers. Each note says who can read it:

- **Everyone who can see this candidate.**
- **Only me and the people I mention:** its author and the people it names,
  and nobody else, owners and administrators included.
- **Only me.**

Typing `@` in a note offers the colleagues who can see the candidate; choosing one
writes their name into the note. A note can mention only people who can see the
candidate, and a note only its author can read cannot mention anyone. Each person
mentioned gets one email (see [Email](#email-what-it-needs-and-what-is-sent)) and
finds the note under **Mentioned you** on their Overview for two weeks.

Row-level security enforces each of these. A mention is readable only alongside a
note the reader can see. Only the note's author can add one, when writing the
note, and nobody can change or remove one afterwards.

## Candidate review workspace

On **Candidates**, switch between **List** and **Table**. The table's **Columns**
menu chooses the visible fields, including role, location, email, skills, tags,
active applications, last activity and profile review. **Sort this page** changes
the current page's order by search order, name or recent activity.

Open a candidate and choose **Screening** to review an application beside its
original document. Select the application for the job you are reviewing and use
**Review document** to choose a CV or another upload. PDF and image previews keep
the evidence alongside application answers and the available workflow actions.
Decisions apply to the selected job and remain subject to its access rules.

On candidate and job workspaces, **Pin this view** saves a named shortcut to the
current address and filters. Pinned views appear in the sidebar and Overview.
Pins, layout choices and column preferences are saved for your account and
organization in this browser. They do not sync to another browser. Saved
searches with email alerts are a separate feature described below.

## Candidate activity, duplicates, saved searches and rediscovery

Migration 0093 and the routers around it add four things to candidates.

- **Activity:** a profile's **Activity** tab lists everything that happened to
  the person, newest first, grouped by day:
  - applications and every move, rejection (with its reason), hold and hire;
  - emails sent and received, notes, interviews and feedback;
  - documents, offers, consent given or withdrawn;
  - tags, talent pools, referrals, outreach and merges.

  Each entry opens the tab that holds it, and the list filters by kind. It
  shows nothing the person reading could not already see: private notes,
  correspondence on other jobs and pools they do not manage stay hidden.
  Offers show only to people who manage the job. Feedback shows who sent it,
  never their recommendation.
- **Possible duplicates:** **Candidates → Possible duplicates** (owners and
  administrators) lists pairs of records that share a phone number (the last
  nine digits), a LinkedIn profile, or a full name with a current employer.
  Each pair is shown side by side, with the record that has more history
  chosen to keep. **Merge** folds the other into it, as merging always did.
  **Not the same person** stops the pair being offered again; that decision is
  in the audit log. A pair whose records both have a live application to one
  job cannot be merged until one is closed. A profile with a likely twin says
  so to administrators.
- **Saved searches:** **Save this search** on the Candidates page keeps the
  search and filters under a name, for the person who saved it. Each shows how
  many people are new (added, or applied to anything) since it was last
  opened, and opening it shows just them first. **Email me when new people
  match** sends at most one email a day, to people who keep team emails on,
  with the first few names and a link. The search runs with the owner's own
  access, so it never names anyone they could not find themselves.
- **Acting on many people:** tick people in the Candidates list, or on a job's
  Rediscover tab, to tag them, keep them in a talent pool, add them to an open
  job as prospects, or start them on an outreach sequence. Each person goes
  through the same checks as one at a time, and whoever cannot be included is
  named with the reason. **Export CSV** downloads them as a spreadsheet;
  every export is recorded in the audit log, and values that a spreadsheet
  would run as formulas are written as text.
- **Rediscover:** a job's **Rediscover** tab (people who manage the job) lists
  people already in the database who may fit it. Nobody already in the job is
  listed. They are ranked by a rule shown on the page, with no model and
  nothing leaving the server:
  - 3 points for each skill the job's title, description or requirements
    name (up to 15);
  - 4 for each telling word of the job title in their current or an earlier
    title (up to 12). A generic word such as "engineer" adds 1, and only
    alongside something more telling;
  - 3 for living in one of the job's places;
  - 5 for reaching an offer, or 3 for reaching interviews, for another job;
  - 2 for being in a talent pool, and 1 for agreeing to be kept on file;
  - 3 off after two years without activity.

  Each person shows the reasons, whether they agreed to be kept on file, and
  whether they are in hiring elsewhere or were hired before.

## Importing from another system

**Candidates → Import candidates → From another system** (owners and
administrators).
Paste an API key from Greenhouse, Lever, Ashby or Workable, preview the first
ten people and what would happen to each, then start the import.

| System | What to paste |
| --- | --- |
| Greenhouse | A Harvest API key that can list candidates. openATS reads Harvest API v1 |
| Lever | An API key with read access to opportunities |
| Ashby | An API key with candidate read access, and file access for CVs |
| Workable | An access token with read candidates access, and the account name before `.workable.com` |

The import runs in the background, a page of 100 people each worker pass, as
the administrator who started it. The page shows its progress, and it can be
stopped at any time; everyone added so far stays. One import runs at a time.

- **Who is added.** Each person brings their name, email, phone, current title
  and company or headline, LinkedIn address and tags. They are recorded with
  the source "Imported from" and the system's name. Someone with no surname in
  the other system gets a dash for one. Applications, stages, notes and
  feedback are not brought over.
- **Who is not.** Anyone whose email is already in openATS is left as they are and
  counted as already in openATS, the same rule as the CSV import. Someone without
  an email address is skipped. Each person brought in is remembered, so an
  import run again, or resumed after a failure, adds nobody twice. Lever's
  people are matched by contact, so several opportunities for one person make
  one candidate.
- **CVs.** With **Bring CVs too** ticked, the latest CV comes along when the
  system has one. It goes through the same checks as an upload: a PDF, DOCX or
  text file of up to the upload limit, checked for viruses where that is on. A
  CV that fails them is left behind and the person is still added. A CV is
  fetched only from a public address.
- **The key.** It is checked by the preview, sealed while the import runs (see
  [Keys for stored secrets](#keys-for-stored-secrets)), and deleted when the
  import finishes, fails or is stopped. Only each system's own API host is
  called; Workable's next pages are followed only on the account's own host.
- **When something goes wrong.** A key the system refuses stops the import
  with the reason. A system that is busy or out of reach is tried again five
  minutes later. If the administrator who started the import loses that role,
  it stops.

What each system's API returns was taken from its public documentation, and
the tests check the import against stand-ins shaped like those answers. Try a
first import on a small or test account where you can.

## Candidate tags

A tag is a short label with a colour, such as *Silver medallist* or
*Relocating*. It belongs to the person rather than to one application, so it
shows wherever they do: on their profile, on their card on every board, and in
the Candidates list.

- **Tagging:** owners, administrators, recruiters and hiring managers tag people
  whose profile they can edit, from the profile (**+ Add tag**) or many at once
  from a board's **Bulk actions → Add a tag**. Typing a name nobody has used
  yet adds it to the organization's list. Bulk tagging names how many people
  could not be tagged instead of failing. Interviewers see tags but cannot change
  them.
- **Finding people:** the Candidates list and each board can be narrowed to one
  tag. The list keeps the tag in its address, and Previous and Next on a profile
  step through the same narrowed list.
- **The list:** owners and administrators rename, recolour and delete tags under
  **Settings → Candidate tags**, which changes them for everyone. Deleting a tag
  takes it off everyone who carries it and leaves the people alone. Names are
  matched without regard to case and are at most 40 characters; there are eight
  colours.
- **Access:** a tag on a person is read and written with the same row-level
  policies as the rest of their profile, and it is read across a merged
  person's records.
- **Records:** adding or removing a tag is recorded against the candidate in the
  audit log, by the tag's identifier; changes to the list are recorded against
  the tag. An access request's export lists the person's tags, and erasure
  removes them.

## Employee referrals

**Referrals** is in every member's navigation. Any active member can refer
someone to an open role, whatever their role: owners, recruiters, hiring
managers, interviewers, and everyone else in the company, invited with the
**Employee** role (`limited` in the API and database) for this purpose. With
single sign-on, **Claims and new accounts** can give that role to anyone who
signs in for the first time, so nobody has to be invited one by one.

The **Open roles** tab lists every open role with its team, place, kind of
work and how long it has been open (0139). Where the role has a post on the
careers site, an employee can read it and copy its address to pass on; a role
without one is being filled quietly, and offers only **Refer someone**, which
opens the form on that role. An employee's Overview starts with the same two
things: open roles and their own referrals. Confidential roles appear only to members who can already see them.
API keys cannot refer anyone.

A referral asks for the role, the person's name and email, and optionally their
phone, LinkedIn, resume, how the referrer knows them, and why they fit. The
referrer must confirm that the person knows about the referral and agreed to be
contacted. The server refuses a referral without that confirmation and records
it on the referral.

Submitting is a single database function:

- The person is matched by email, across merged records. A matched record is
  never edited, and the name the referrer typed is kept on the referral itself.
- Someone new is created with the organization's active *referral* source.
- Someone already live on that role keeps their existing application.
  Otherwise they get a new application with the referral source, entered through
  the decision log as the referrer, so the usual webhooks and "application
  arrives" automation apply.
- A second referral of the same person to the same role by the same member
  updates the first one. Referrals from different members are all kept.

A resume can be attached only by the referrer, and only within a day of
referring. It is validated like any other upload and stored against the person,
but not parsed, because parsing writes profile rows the referrer may not be
allowed to write. The hiring team downloads it from the profile.

Referrers see their own referrals with one of four outcomes:

- *Submitted*: nobody has acted on the application yet.
- *In process*: someone has acted on it.
- *Hired*.
- *Not progressing*: rejected or withdrawn.

They never see stages, notes, scores or reasons, and referring someone does not
give access to their profile. The worker emails the referrer once when a
referral reaches *In process*, *Hired* or *Not progressing* (0104), in the same
terms and with a link to **Referrals**. Members who switched off email
notifications under **Account** are not emailed, and switching them back on
sends nothing about changes already past. The hiring team (owners, administrators,
recruiters and hiring managers) has a **Referred to your roles** tab listing
referrals for people they can already see. That view shows the referrer, the
relationship, the note and where the person is in the pipeline. The profile
shows the same referrals under **Referred by**, and board cards carry a
*Referral* marker. Referrals are included in source reporting through the
application's source.

An access request's export lists each referral: who referred the person, for
which role, the name given, the relationship, the note, and whether they agreed.
Erasure deletes referrals, which also removes them from the referrer's list.

Bonuses and payouts are not tracked yet. A shared link is the ordinary public
post: someone who applies through it is not yet counted as that employee's
referral.

## Recruitment agencies

Outside recruiters put people forward for the roles they are given, and follow
what became of each, in a portal of their own (0138). An agency recruiter is
not a member of the organization and never signs in to the workspace: even the
most restricted member can read things a stranger should not, such as team
names and every open role.

**Setting up (owners, administrators and recruiters), under Agencies:**

- Add the agency, with optional terms (fee, replacement period). Only the
  team sees the terms.
- Add the people there who may sign in, by name and work email. One address
  belongs to one agency.
- Tick the roles the agency works on. A recruiter can give only roles they
  manage. The agency sees those roles' title, team, place and description, and
  nothing about any other role.
- **Invite** emails a contact a link that opens the portal, good once, for
  three days. After that they ask for a new link themselves at
  `/agency/<your careers address>`; the answer never says whether an address
  is registered. Both need the site address to be set (Integrations → Email).
- Switching a contact or an agency off ends their access at once.

**What the agency does:** chooses one of its roles and submits a person: name,
the person's own email, optionally phone, LinkedIn, a resume and notes. It must
confirm the person agreed to be put forward to this employer for this role; the
server refuses a submission without that.

**What happens to a submission** is one database function, as for a referral:

- The person is matched by email, across merged records. A matched record is
  never edited.
- Someone new is created with the organization's *Agency* source (made the
  first time it is needed), put on the role's first stage, and arrives like
  any other application, so the usual webhooks and automation apply.
- Someone you already had a record for, but not on this role, is added to the
  role and marked **You already had a record for this person**, so the team
  can decide whether the agency introduced them.
- Someone already live on the role stays as they are. The submission is kept,
  marked **Already on this role when submitted**, and the agency is told that
  and nothing more. Their resume is not accepted onto that record.
- The same agency sending the same person to the same role again changes
  nothing.

A resume can be added only within a day, is validated and virus-checked like
any other upload, and is not parsed.

**What the agency sees afterwards** is one of *Submitted*, *In process*,
*Hired*, *Not progressing* or *Already being considered*. Never stages, notes,
scores, reasons, the hiring team, or people from another agency. The hiring
team sees submissions for people they can already see under **Agencies →
Submitted to your roles** and on the profile under **Submitted by an agency**,
and source reports count them under the agency source.

An access request's export lists each submission: the agency, the role, the
name given, the notes, and that the person was said to have agreed. Erasure
deletes the submissions, which also takes them off the agency's list.

Not there yet: emails to the agency when an outcome changes, fees and invoices,
and a time limit on how long an introduction counts as the agency's.

## Follow-up automation

Settings → Automation (owners and administrators) holds rules of the form *when
something happens, email the candidate or create a follow-up*.

| When | Options |
|---|---|
| An application arrives | job |
| A candidate enters a stage | job, stage kind |
| A candidate has waited in a stage | job, stage kind, days |
| An application is rejected | job |
| Interview feedback is overdue | job, hours after the interview; follow-up for the interviewer only |
| An answer misses a requirement | job; follow-up only, never an email |

Actions are an email from an active template, or a follow-up assigned to the job's
creator, hiring manager, recruiter (falling back to the creator) or, for overdue
feedback, the interviewer who owes it. Either can wait up to 30 days first.
Templates may use `{{candidate_first_name}}`, `{{candidate_name}}`, `{{job_title}}`
and `{{organization_name}}`; follow-up titles may use `{{candidate_name}}` and
`{{job_title}}`. Activation refuses a template with any other placeholder.

A missed requirement is the one trigger that cannot email the candidate, in the
database as well as in the form: the careers site promises that a person reviews
every rejection, so the message about a missed requirement is that person's to
write. One application is one follow-up however many requirements it misses, and
the run is skipped if nothing on the application misses a requirement any more by
the time it is due.

Rules are created switched off. Switching one on records who did it; emails are
sent as that administrator, and the rule stops acting if they lose the role.
Only events after activation count: for waiting rules, the moment a stay became
long enough must itself follow activation, so enabling a rule does not reach back
into the pipeline. An active rule cannot be changed; switch it off (which cancels
anything waiting) and edit it. Each event produces at most one run per rule.

Immediately before acting, the run is checked again and skipped, with the reason
recorded, if the rule is off, the candidate was erased, the application closed
(or, for rejection rules, was reopened), the candidate left the stage, the feedback
arrived or the interview was cancelled, the administrator is no longer active, the
template is inactive or uses an unknown placeholder, the candidate has no email
address, or they withdrew consent to processing. Automation never records a
decision.

Background work runs rules about once a minute and delivers the emails they
queue with the rest of the outbox; **Run rules now** does the scheduling and
queueing immediately for one organization. Each rule's run log shows what it did
and why it skipped anything. Follow-ups appear on the assignee's overview until
marked done; administrators can read them but only the assignee completes one.

### Conditions, the otherwise step, test runs and history

Migration 0131. A rule can carry up to ten conditions under **Only when**, all
of which must hold: the application's source, the job's department or
location, a tag on the candidate, whether they are a sourced prospect, or a
candidate or job custom field (by its key; a list field matches when any item
does). Text matches ignore capital letters; each condition can be *is* or *is
not*. Conditions are checked when the run is due, not when the event happened.

When they do not hold, the rule takes its **Otherwise** step if it has one (an
email from another shared template, or a follow-up), or skips with "The rule's
conditions did not match". The otherwise step obeys the same limits as the main
one: overdue feedback still only reminds the interviewer, and a missed
requirement still never emails the candidate. Each run records the path it took.

**Test on a candidate** runs a rule against one of a candidate's applications
(the rule's job first) through the real execution path inside a transaction
that is always rolled back. It shows which step it would take, the email it
would queue (recipient, subject, body) or the follow-up it would create, or why
it would skip. Nothing is sent, created or recorded, and a rule that is off is
tested as if switched on. `POST /api/automation/rules/{id}/test` takes a
`candidate_id` or `application_id`.

**Run history across all rules** lists every rule's runs, newest first, with a
filter for waiting, done, skipped and cancelled (`GET /api/automation/runs`).

## Text messages: SMS and WhatsApp

**Integrations → Text messages** (owners and administrators). Connect one
provider:

- **Twilio** sends SMS and WhatsApp. Enter the Account SID and auth token, the
  number (or messaging service) SMS goes from, and the WhatsApp sender.
- **WhatsApp Cloud API from Meta** sends WhatsApp only. Enter the phone number
  ID, an access token with `whatsapp_business_messaging`, and the app secret.

openATS checks the details with the provider before saving, seals the secrets
(back up `SECRET_KEY_FILE`, or set `TEXTING_SECRET_KEYS`) and never shows them
again. Numbers written without a country code are taken to be in the country
set there (`+91` unless changed).

**Consent comes first.** A candidate is texted only after saying they may be:
a separate, unticked box on the careers form (shown only when they give a
phone number and texting is on), or the team recording a yes given another
way, with how. A reply of STOP (or STOPALL, UNSUBSCRIBE, CANCEL, END, QUIT)
withdraws it, and the team can record that too. Each is a consent record with
the purpose `text_messages`, in the candidate's privacy history.

**Texting.** The candidate's **Messages** tab shows the thread, both ways, and
a box to send by WhatsApp or SMS. Messages are queued and sent by the worker;
a failure shows the provider's reason on the message.

**WhatsApp's 24-hour rule.** A business may write freely only within 24 hours
of the person's last message. Outside it, openATS sends the organization's
approved template with the text as its one variable (`{{1}}`): a Twilio
Content SID, or a Meta template name and language. With no template, the
message is refused before sending and says why.

**Replies.** The settings page shows a webhook address to paste into Twilio
(the number's "A message comes in", HTTP POST) or Meta (callback URL, with the
verify token shown beside it). Twilio's `X-Twilio-Signature` and Meta's
`X-Hub-Signature-256` are checked; anything unsigned is refused. A reply is
matched to the candidate by the last ten digits of their number, lands on
their record, and leaves a follow-up for whoever looks after the application.
A message the provider sends twice is stored once.

**In India,** SMS to candidates needs your sender ID and message templates
registered on DLT with your telecom operator before an operator will deliver
them. WhatsApp has no such step.

Erasing a candidate deletes their text messages.

## Slack and Microsoft Teams

**Integrations → Chat channels** (owners and administrators). Add a Slack,
Teams, Discord or Telegram channel, choose what it hears, and send a test
message.

- **Slack:** add the Incoming Webhooks app to the channel and paste its webhook
  URL. Only addresses on `hooks.slack.com` are accepted.
- **Microsoft Teams:** in the channel's Workflows, use "Post to a channel when a
  webhook request is received" and paste the URL it gives. Messages arrive as
  an Adaptive Card. (Office 365 connectors, the older way, are retired by
  Microsoft.)
- **Discord** (migration 0118): in the channel's settings, Integrations →
  Webhooks → New Webhook, and paste its URL (`discord.com/api/webhooks/…`).
  Messages are plain text with Discord's formatting characters escaped and
  mentions switched off, so nothing in a job title or name can ping
  `@everyone` or a role.
- **Telegram** (migration 0118): make a bot with @BotFather, add it to the
  group or channel, and enter its token and the chat's ID (a group's starts
  with `-100`; a public channel can use its `@name`). openATS keeps them as the
  bot's sendMessage address, sealed, and shows only "Telegram chat …" with the
  chat's ID, never the token. Messages are plain text with link previews off.

A channel can hear: a new application, a move to another stage, a hold, a
rejection, a withdrawal, a hire, and an offer extended, accepted or declined,
and a new starter's preparations starting. Erasure is not among them; it is
for connected systems.

Each message names the job and links to it in openATS. **Candidate names are left
out unless the channel is set to include them**, because a channel is often
wider than the people who may see that candidate in openATS; with names on, the
message links to the candidate's profile instead. A person who has been erased
is never named, even in a message queued before the erasure.

The channel's address lets anyone who has it post there, so it is sealed
before it is stored (see [Keys for stored secrets](#keys-for-stored-secrets))
and shown again only as a hint such as `hooks.slack.com/…mnop`. Editing a
channel keeps its address unless a new one is pasted. Like webhook URLs, the
address is refused if it points at the server's own network, checked again
before every message, and redirects are not followed.

Messages are queued in the same transaction as the change they describe and
sent by the background worker on its next pass. A failed message is retried
on the webhook schedule, from a minute to a day apart, and given up after
eight attempts. The channel shows how many were posted and failed, and the
last problem, which never includes the address.

## Live updates

Migration 0130. Open pages refresh themselves when someone else changes what
they show: the board when an application on that job moves or is added, a
candidate's profile when anything about that candidate changes, the Interviews
list when an interview or feedback changes, and the Overview (at most every
five seconds).

- Changes announce themselves through PostgreSQL (`NOTIFY ats_live`) with
  identifiers only: organization, kind, job, candidate, application. Each API
  process holds one listening connection and passes announcements to that
  organization's open browser tabs over server-sent events at `/api/live`.
- The browser then re-reads through the normal endpoints, so nobody sees
  anything their role would not already show them, and nothing personal
  travels in an announcement.
- Behind a reverse proxy, server-sent events must not be buffered. Caddy, as
  in the production compose file, streams them as they are; for nginx set
  `proxy_buffering off` for `/api/live`.

## Connect AI agents (MCP)

openATS is a Model Context Protocol server at `/api/mcp`, so a team's own AI
tools (Claude Code, Claude Desktop, Cursor, VS Code and others) can answer
questions such as "who still owes feedback?" or "what's waiting on me today?"
from openATS, with no extra service to run.

- **Integrations → AI assistants** (owners and administrators) makes a
  read-only key and shows the setup for Claude Code, Claude Desktop, Cursor and
  VS Code, ready to copy. Any key from **API keys and webhooks** works too, as
  a bearer token: `{"type": "http", "url": "https://ats.example.com/api/mcp",
  "headers": {"Authorization": "Bearer atsk_..."}}`.
- Tools that read: `whats_waiting_on_me`, `list_jobs`, `get_job`,
  `job_pipeline`, `job_applicants`, `job_health`, `search_candidates`,
  `get_candidate`, `candidate_notes`, `who_owes_feedback`, `list_interviews`,
  `panel_feedback`, `approvals_waiting`, `candidate_replies_waiting`,
  `hiring_numbers`, `hiring_plan` and `weekly_summary`.
- One tool writes: `add_note`, for read and write keys only. A read-only key is
  not offered it, and the API refuses the key any change.
- Each tool is an ordinary API call made with the same key, so the key's
  member, their role, row-level security and the API key rules all apply. A
  tool never sees more than the key could see through the API.
- Keys may read the overview, interviews, analytics, approvals and the inbox
  (`/api/overview`, `/api/interviews`, `/api/analytics`, `/api/approvals`,
  `/api/inbox`) but never change them, whatever the key's access: approving,
  booking and answering candidates stay with people signed in to openATS.
- There is no tool to move, reject, hire, approve or make offers. An agent can
  prepare a decision as a note; people make it in openATS.
- Responses are plain JSON (streamable HTTP without a stream). Large answers
  are cut at about 60,000 characters with a note saying so.
- Revoke the key to disconnect the assistant.

## API keys and webhooks

**Integrations → API keys and webhooks** (owners and administrators).

### API keys

Issue a key with a name, read-only or read-write access and an optional expiry.
The token (`atsk_…`) is shown once; only its SHA-256 hash is stored. Send it as
`Authorization: Bearer <token>`; keys are not accepted as cookies. The API is
described by `/openapi.json`.

A key acts as its own service identity: an administrator membership that cannot
sign in, is not listed in the team or member pickers and cannot be edited there.
Row-level security applies to it as to any member, and decisions, notes and other
changes it makes are attributed to "API key: <name>". It has no access to equality
monitoring answers.

Keys may call only `/api/jobs`, `/api/applications`, `/api/candidates`,
`/api/candidate-options`, `/api/job-options`, `/api/reason-codes`, `/api/members`,
`/api/email-templates`, `/api/careers`, `/api/reports` (except data-request and
retention reports) and `/api/auth/me`. Administration, privacy requests, AI review,
automation, integrations and credentials are refused. A read-only key may use GET
only. Revoking a key, or its expiry, stops it on the next request; the list shows
when each key was last used.

### Webhooks

Add an endpoint URL and choose events:

| Event | When |
|---|---|
| `application.created` | An application is made |
| `application.stage_changed` | An application moves stage |
| `application.on_hold`, `application.resumed` | Hold and resume |
| `application.rejected` | Rejection, with its reason code |
| `application.withdrawn`, `application.reopened` | Withdrawal and reopening |
| `application.hired` | Hire |
| `offer.extended`, `offer.accepted`, `offer.declined` | Offer outcomes |
| `candidate.erased` | A candidate's data was erased; erase downstream copies |

Events are queued by database triggers in the transaction that records the change,
so an event exists exactly when the change committed. The body is JSON:
`{"id", "type", "created_at", "organization_id", "data"}`. `data` holds identifiers
(application, candidate, job, decision), stage id, name and kind, status, reason
code and whether the decision was automated. It never holds names, email addresses
or other contact details; fetch those with an API key if needed.

Each request carries `ATS-Event-Type`, `ATS-Event-Id` (stable across retries, for
deduplication), `ATS-Delivery-Id`, `ATS-Delivery-Attempt` and
`ATS-Signature: t=<unix seconds>,v1=<hex>`, where the hex is HMAC-SHA256 of
`<t>.<raw body>` keyed with the endpoint's `whsec_…` secret. Verify the signature
with a constant-time comparison and reject old timestamps. The secret is shown once
and can be rotated; it is stored so requests can be signed.

A 2xx response within 10 seconds counts as delivered; redirects are not followed.
Failures are retried after 1 and 5 minutes, 30 minutes, 2, 6, 12 and 24 hours; after
eight attempts the delivery is marked failed and can be retried from the delivery
log. **Send test event** queues a `ping`. Background work sends deliveries on
every pass.

Webhook URLs must use https and resolve only to public addresses; loopback,
private, link-local and reserved addresses are refused when saving and again
before each delivery. `WEBHOOK_ALLOW_PRIVATE_ADDRESSES=true` lifts this for local
development only.

### Zapier, Make and n8n

Connectors subscribe to events themselves, with an API key (read and write,
made by an owner or administrator), through REST hooks:

| Request | What it does |
| --- | --- |
| `GET /api/hooks/events` | The events there are to subscribe to. |
| `POST /api/hooks` with `{"target_url", "event", "connector"}` | Subscribes; answers with the hook's `id`. |
| `DELETE /api/hooks/<id>` | Unsubscribes. Only hooks a connector made can be removed this way. |
| `GET /api/hooks/sample/<event>` | One example delivery, for a connector's set-up screen. |

A hook is an ordinary webhook endpoint, listed on the webhooks screen as
"Connector: <name> · <event>", and receives the same signed deliveries. The
webhooks screen itself stays out of reach of API keys.

**Zapier.** `integrations/zapier` is a Zapier Platform app with an instant
trigger for every event. It is published from the openATS operator's own Zapier
developer account (`zapier push`; see its README), privately for their team
or for Zapier's public directory. CI checks it lists exactly the events openATS
emits.

## Careers site design

Administrators design the public jobs page under **Settings → Careers site**, in
four tabs with a live preview beside them and a full-page preview. Nothing
reaches candidates until **Save careers site**, which stores the whole design at
once (`PUT /api/settings/careers-site`, migration 0073).

- **Header:** a headline, the introduction, a banner image and a logo. A logo can
  be uploaded or linked; an uploaded one wins.
- **Sections:** about us, benefits, values, team, testimonials, FAQ and free
  text, in any order. The open roles are a row in the same list, so they can come
  first or after an introduction, but they cannot be removed. A section can be
  hidden without losing its content.
- **Look and feel:** brand and accent colours, a font, a light, dark or automatic
  theme, a button shape, and cards, a compact list or a grid for the roles. The
  brand colour is only used for text and buttons where it stays readable (WCAG
  AA); the accent colour is decoration only. Fonts are those already on the
  visitor's device, so no font service learns who looks at the jobs.
- **Links and search:** a website, profiles on eight networks and a footer note;
  the page title, description and share image; and a custom domain.

**Images** are uploaded as PNG, JPEG or WebP up to 5MB (`POST
/api/settings/careers-site/images`). They are re-encoded before they are stored:
metadata such as a photo's location is dropped, the camera's rotation is applied,
and anything wider or taller than 2400 pixels is scaled down. SVG is refused,
because images are served from the application's own origin. They are served
publicly at `/api/careers/images/{id}` with a long cache lifetime, and removed a
day after nothing uses them.

**Search and sharing:** when `python -m ats` serves the built web app, careers
pages carry their title, description, canonical address and Open Graph and
Twitter tags in the HTML it sends, since link previews in chat apps and social
networks never run the app. Job pages use the posting's opening words as their
description. The share image falls back to the banner, then the logo.
The site address (or the custom domain, once verified) makes those addresses
absolute. The Vite development server adds only the job markup below.

**A custom domain** such as `jobs.example.com` serves the careers site once it is
proven. After saving the domain, Settings shows two DNS records:

1. A TXT record at `_ats-verification.<domain>` with the value shown, which
   proves the domain is yours. **Check DNS** looks it up. Until it is verified,
   any organization may name the domain, so nobody can hold one hostage by
   claiming it first; once verified, it belongs to one organization only.
2. A CNAME from the domain to the host in the site address. Without it the
   page cannot know the server's public name and asks you to set it.

Requests arriving for a verified domain are sent to that organization's careers
site; the API and the careers pages themselves are served as usual. The
deployment must also terminate HTTPS for the domain (a certificate from your
reverse proxy or load balancer), which openATS cannot do for it. Changing the domain
starts verification again.

## Google for Jobs

A published job's careers page carries a schema.org `JobPosting` in JSON-LD,
which Google reads to list the role in its job search. The API builds it
(`structured_data` on the public job detail, from `ats.core.job_posting`). The
markup includes title, description, posting date, organization, reference,
employment type, pay range, a direct-apply flag, and where the work is.

The markup is in the HTML the server sends, not only added once the app has run,
because Google indexes job pages sooner that way. `python -m ats` serves the
built web app (`npm run build` in `web/`; `WEB_DIST` moves it) at every path
outside `/api`. For a careers job page it adds the markup to the page head, and it
answers 404 once the role is closed, unpublished or confidential, which is what
makes Google drop the listing. The Vite development server does the same, so
browser tests check the HTML as sent. When a candidate moves from the job list to
a role inside the app, the app keeps the markup current itself.

Google refuses a posting with no country, so jobs now have locations. Creating or
editing a job takes a list of places, each with an optional city and region and a
required country. For a remote job the places are the countries a hire may live
in, and the markup marks it `TELECOMMUTE` instead of giving an address. A job with
no country gets no markup at all, rather than markup Google would reject. The
place is saved to the organization's location list, reusing a matching entry.
Recruiters can do this without administrator rights, but they cannot edit or
remove entries other jobs use.

Google's Rich Results Test accepts the markup as a valid job posting, both for a
remote job and for an on-site job with a pay range. It lists some optional fields
as missing: `validThrough` (jobs have no closing date), and `streetAddress` and
`postalCode` (locations record city, region and country only).

### Indexing API notifications

Google recommends its Indexing API over sitemaps for job pages, because it
prompts a crawl soon after a change. Database triggers queue a notification in
the same transaction as the change: `URL_UPDATED` when a posting goes live or a
live job changes in a way its markup shows (title, pay, employment type, remote,
locations, posting wording), and `URL_DELETED` when it closes, is unpublished or
becomes confidential. Several changes before the worker runs become one
notification about the latest state, which matters because Google's default
quota is 200 a day. Background work sends them and retries failures with
the same back-off as webhooks.

To turn it on for a deployment:

1. Verify the careers site's domain as a property in Google Search Console.
2. In Google Cloud, enable the Web Search Indexing API, create a service account,
   and download a JSON key for it.
3. Add the service account's email address as an **Owner** of the Search Console
   property. Without this Google answers 403 for every URL, and the stored error
   says so.
4. Set `GOOGLE_INDEXING_CREDENTIALS_FILE` to the key's path and the site
   address to the address candidates use, then restart openATS.

Until both settings are present, the worker marks queued notifications as
skipped instead of keeping them, so turning the integration on later does not
replay old changes against the quota. Each notification's status, attempts, last
response code and error are in the `search_notification` table.

## Custom fields

Migration 0128. **Settings → Custom fields** (owners and administrators): your
own fields on candidates and jobs, such as a notice period, current pay, work
mode or a cost centre. Types: text (up to 500 characters), number, date, one of
a list, and yes or no.

- Candidates' fields show under **More details** on the profile's Applications
  tab; jobs' under the job's Settings → Details. Anyone who can edit the
  candidate, or manage the job, fills them in.
- Values are checked against the field's type on the server. A field's type
  cannot change once made, so saved values keep their meaning; archive a field
  to stop showing it, and restore it later.
- A candidate's values are personal data: erasure clears them.
- The API reads and writes them at `/api/candidates/<id>/custom-fields` and
  `/api/jobs/<id>/custom-fields`, keyed by each field's `key`.

## Blind review

Migration 0127. **Settings → Blind review** (owners and administrators): pick
the roles that review without seeing who candidates are: interviewers, hiring
managers, recruiters.

- People in those roles see "Candidate" and the last four characters of the
  candidate's id (such as "Candidate 4F2A") in place of a name, with no photo,
  contact details, links, current employer or city, on the board (including its
  search), the candidate's profile, the Interviews list, interview notes,
  debriefs and their Overview.
- **Show who this is** reveals one candidate to that person. The reveal is kept,
  so it is asked once, and written to the audit log as `candidate_revealed`.
- Owners and administrators always see everything.
- It hides identity on screen, as a review discipline, as other ATSs do. The
  data API still returns names to anyone allowed to read them, and documents
  such as a CV still say who wrote them.

## Equal opportunity survey and diversity report

Migration 0125. **Settings → Equal opportunity survey** (owners and
administrators): switch on a voluntary survey and write its questions and
answer lists in your country's terms. Up to four dimensions: gender,
ethnicity, disability and veteran status; "Prefer not to say" is always
offered.

- The survey is offered on the "application received" page, after the
  application is sent, never as part of applying. It is answered once through a
  one-time link handed back with the application, or declined.
- Answers are kept in `eeo_response`, which only members given access to equal
  opportunity data under **Settings → Team** can read; the database refuses
  everyone else. Nobody sees an individual's answers in openATS.
- **Reports → Diversity** (only for those members) shows, per group, how many
  applied, were interviewed, were offered and were hired, for every job or one.
  Any group under five people shows as "fewer than 5", and so does any stage
  count under five, so nobody can be picked out.

## Job board feeds and where applicants come from

Migration 0082. Two halves that only make sense together: feeds put the careers
site's jobs in front of Indeed and LinkedIn, and attribution records which board,
post or campaign brought each application, so Reports can answer "where do our
hires come from?" rather than "the careers site", which is where every applicant
ends up.

### Feeds

Under **Integrations → Job boards** an owner or administrator switches each
board's feed on. Each feed is an address the board's crawler reads,
`/api/careers/<slug>/feeds/indeed.xml`, `linkedin.xml` or `naukri.xml`. It lists every job
live on the careers site, the same set Google for Jobs sees, and answers 404
while switched off. A job that leaves the careers site leaves the feed, and so
the board, at its next read.

- **Indeed** (Indeed's [XML feed reference](https://docs.indeed.com/job-sync-xml/xml-feed)):
  one `<job>` per place, sharing the requisition id, with the posting as HTML,
  pay, job type and `remotetype` for a remote role. Every job carries the contact
  address the administrator gives. Since 31 March 2026 Indeed gives free
  listings to feeds only from systems without their own Indeed integration,
  which includes openATS; Indeed still decides what it lists. The administrator
  hands the address to Indeed from their employer account or contact.
- **LinkedIn Limited Listings** (LinkedIn's
  [feed guide](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/xml-feeds-development-guide)):
  the organization's numeric LinkedIn Page id and a poster email that LinkedIn
  verifies, an https apply address, up to seven alternate locations, and the
  posting reduced to the tags LinkedIn keeps (headings become bold paragraphs,
  numbered lists bullets, links their text and address). **LinkedIn reads feeds
  only from applicant tracking systems it has approved as partners**, so the
  feed is ready for that approval rather than a way around it; jobs appear once
  LinkedIn accepts it.
- **Naukri** (migration 0122): one `<PositionOpening>` per job in HR-XML terms,
  as Naukri's XML posting asks: the requisition id, title, organization, each
  city as a postal address, job type, work from home for a remote role, annual
  pay (a monthly range is multiplied by twelve), the **experience range in
  years**, the posting as HTML, and the apply address and contact email.
  Naukri has no public API or open schema: XML posting comes with a paid Naukri
  subscription, and your Naukri account manager (or xmlposting@naukri.com)
  switches it on, checks the feed in Naukri's "Test an XML" tool, and fetches
  it over HTTP. They may ask for tag changes for your account; the feed's code
  is in `ats.core.job_feeds.naukri_feed`.

A job missing something a board requires (a place with a country, a city for an
on-site role, a LinkedIn description of at least 100 characters, an experience
range for Naukri) is left out,
and the setup page names each one with the reason, rather than sending a job the
board would reject. Job addresses in a feed use the proven custom domain if
there is one, else the site address; without either the setup page says so.

### Where each applicant came from

Every job address in a feed carries `utm_source=<board>&utm_medium=job_board`.
The careers page notes what it was given on arrival, keeps it for the visit in
session storage so it survives moving from the job list to a job, and sends it
with the application:

- a **tracking link's** code (`?src=`),
- **campaign tags** (`utm_source`, `utm_medium`, `utm_campaign`, `utm_content`,
  `utm_term`),
- the **host** of the page that linked here, never the full address.

The application's source is then, in order: the tracking link's source; a board
recognised from the tag or the host (Indeed, LinkedIn, Glassdoor, and Google's
own `google_jobs_apply` tag); otherwise the careers site. Board sources are
created the first time someone arrives from one, from a fixed list, so a
made-up tag cannot add sources. The tags and host are kept beside the
application (`application_attribution`), so a campaign shows in Reports even
when its source is the careers site. Only an application created by that
request is attributed: applying again to a role someone is already in does not
rewrite where they first came from. The candidate's own source follows only
when the candidate was new.

**Tracking links** are made on a job's **Careers site** tab (anyone who manages
the job) or under Integrations → Job boards for the careers site as a whole
(owners, administrators and recruiters). Each has a name, a source and an
optional campaign, and shows visits (once per browser session), applications and
hires. Links are retired rather than deleted, because they are already out in
the world: a retired link still works and still counts; it only leaves the list.

**Reports → Where applicants come from** now shows how many from each source
reached an interview, and **Links and campaigns** lists applications by
tracking link or campaign tag. The candidate profile shows each application's
source and campaign.

## Verification boundary

Tests use temporary PostgreSQL databases, real local XML signatures, and simulated
SMTP/IMAP interactions. OpenID Connect tests sign their own tokens and mock the
provider's callback; validation follows the
[ID token validation rules](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation).
Frontend tests cover calendar visibility and recovery after a failed template
save. Live mailbox delivery, an external IdP, live model providers and
calendar-client imports need verification in the configured deployment.

# Feature guide

The full feature catalog for openATS. See the [README](../README.md) for a
product tour, installation and beta status. Optional providers need configuration.


- **Requisitions and postings:** jobs created in three steps, copied from an
  earlier one, or started from a saved template with its stages, kits,
  questions and team; a department chosen from the nine a workspace starts with
  (Engineering, Product, Design, Sales, Marketing, Finance, HR, IT, Real Estate
  & Workplace) or named on the form, which adds it to the workspace with the
  job; an approval chain set by the organization and editable
  per job; and publishing to a careers site that emits Google for Jobs markup
  and feeds jobs to Indeed, LinkedIn and Naukri, with an experience range in
  years where a job asks for one. Postings support a small Markdown
  subset. Each job shows how long it has been open, hires against openings and
  a fill-by date, and the jobs list flags jobs going quiet, people stuck in a
  stage and late feedback. Closing a job settles everyone still in it in one
  step: rejected with a reason and an email, kept on file, team told. Each job
  has a hiring team (hiring managers, recruiters, coordinators, interviewers,
  observers); anyone booked onto an interview panel joins it, and a new job
  says what it still needs before it takes applications.
- **Where applicants come from:** tracking links for each post, newsletter or
  fair a job is shared in, campaign tags and the referring board recorded with
  each application, and reports of applications, interviews and hires by
  source and by link.
- **Careers site design:** administrators set a headline, banner and logo,
  write sections (about, benefits, values, team, testimonials, FAQ) in the
  order they choose, pick a font, light or dark theme, button shape and job
  layout, and add links, search and sharing details and a domain of their own,
  all with a live preview. Every page a candidate or referee opens from a link
  (scheduling, references, the survey, the portal, offer signing) wears the
  same look. Uploaded photos lose their location data, and no font or image is
  fetched from a third party.
- **Candidates:** CV parsing with a source recorded on every field, and each
  parsed role, school or skill confirmed, corrected or removed where it is
  shown. CVs in PDF or image form open in place on the profile. One search box
  across names, contact details, skills, employers and schools, with filters
  for status, job, stage, source, skill and tag, saved with a daily email
  when new people match, and many people tagged, pooled, added to a job,
  started on outreach or exported at once. CSV import and imports from Greenhouse, Lever, Ashby and
  Workable (with CVs), likely duplicates found
  by phone, LinkedIn or name and employer and merged, one activity timeline
  per person, notes that @mention colleagues, email over SMTP with replies
  read back over IMAP, employee referrals, tags the team puts on people and
  filters by, talent pools that only hold people who agreed to be kept on
  file, each job's past candidates rediscovered by a readable rule, and
  outreach sequences for people who have not applied, which stop when they
  reply, apply or ask to stop.
- **Pipelines:** hiring stages an administrator keeps as named pipelines, each
  job starting from one and then editing its own: renamed, reordered, added or
  removed, while a stage anyone has been in stays. A keyboard-first board where
  advancing is one key and rejecting is two, the second being the reason. Cards drag between stages,
  columns show time in stage, and many applications can be moved or rejected at
  once. Follow-up automation sends emails and creates tasks but never records a
  hiring decision. Rules can have conditions (source, department, location, tag,
  custom fields) with an otherwise step, be tested on a candidate without
  sending anything, and show their run history in one list.
- **Structured interviews:** an Interviews page listing what is coming up,
  every scorecard you owe, what was held and what still needs a time, mine or
  everyone's. Scheduling with emailed calendar invitations and
  Google Meet, Teams, Zoom or Jitsi links made for the interview,
  candidate self-scheduling around each interviewer's busy time in Google
  Workspace or Microsoft 365, scorecards, a question bank whose kits are
  divided across a panel, and interviewer pools that train people by shadowing
  and suggest the qualified interviewer with the lightest week. Whole interview
  days scheduled as one, with one itinerary for the candidate. Feedback kept
  independent until each interviewer's own is in, then a debrief with every
  criterion side by side, disagreements named, votes and a recorded decision.
  Candidates are told whom they will meet and what to prepare, and can ask
  for adjustments. Each interviewer's load and feedback speed are shown, and
  late feedback goes to the recruiter.
- **Assignments:** take-home tasks and timed tests sent from a template or
  written for the candidate, answered from a single-use link in writing, with
  a link and a file. A timed test shows its questions only once the clock
  starts; late work is taken and marked late. Reviews stay independent until
  each reviewer's own is in.
- **References:** referees entered by the team or named by the candidate in
  their portal answer the organization's questions from a single-use link, or
  decline, and only people who manage the job read what they said.
- **Offers:** approval chains set by the organization (by member or hiring
  manager, pay threshold and department), each approver deciding in turn
  from their Overview, letters generated from templates, signing by typed name
  with the evidence recorded or through DocuSeal, optional counter-signature by the employer, and a
  reminder before a letter runs out of time. Every change and every candidate
  ask is kept as the offer's history, and a report shows how offers end and
  why they are lost. An accepted offer starts a new starter's checklist, with
  a welcome and first-day details in their portal and a handoff to the HR
  system.
- **Candidate portal:** passwordless sign-in to follow applications, sign or
  decline offers, upload requested documents, name referees, move an interview,
  message the hiring team, or withdraw. Each open application shows its steps,
  the one it is at, how long that usually takes and what comes next, in the
  organization's words, with an optional note to candidates kept waiting.
- **Job alerts and the talent community:** visitors sign up for emails about
  new roles by department, place or words. A department covers the ones inside
  it, so an alert on Engineering reaches the roles filed under Platform, and
  the careers site's department filter reads the same way. Nothing is sent until they confirm,
  and every email can change or stop the alert. They can also join a talent
  community, kept on file with their consent in a chosen pool. Cookie-free
  careers site analytics show where visitors drop off and which sources lead to
  hires.
- **Planning and oversight:** a hiring plan that forecasts each open job's
  next hire from the organization's own history and flags those at risk of
  missing their fill-by date, a team workload view for administrators, and a
  Monday summary email anyone can ask for.
- **Writing to candidates:** a team inbox of replies waiting on someone,
  answered in place, assigned to the job's recruiter and chased after two
  working days; one email to many people from a search, a pool or a
  pipeline, filled in for each with a preview of who is left out; sending
  later in the candidate's own timezone, quiet hours, and cancelling before
  it goes; personal and per-stage templates and snippets, and nothing sent
  with a placeholder left in it.
- **SMS and WhatsApp:** text candidates who agreed (a separate tick when
  applying, or recorded by the team), through Twilio or Meta's WhatsApp Cloud
  API, and read replies on their record. WhatsApp's 24-hour rule is handled
  with an approved template; STOP withdraws consent.
- **Email where something needs someone:** candidates are emailed the links
  they need (portal sign-in, documents asked for, offers to sign, times to
  book), with optional "Application received" and "Not progressing" emails,
  and a rejection can tell the candidate from the profile. New team members
  get their invitation by email and are signed straight in. Everyone gets one
  email when a follow-up, an approval or its outcome, a referral, a data
  request, their interview feedback or a note that mentions them is waiting on
  them, and when someone they referred is taken forward, hired or not progressing,
  which each person can switch off; one whose reason has gone is never sent.
- **Integrations:** one page, one section at a time, for calendars, email,
  Slack, Microsoft Teams, Discord and Telegram channels (names left out unless
  a channel shows them),
  single sign-on, job boards (Google, Indeed, LinkedIn and Naukri feeds), API keys and
  webhooks, REST hooks for Zapier, Make and n8n, and a Zapier app with an instant
  trigger for every hiring event. Administrators set up
  Google Workspace and Microsoft 365 calendars there with their own OAuth app,
  each person connects their own calendar, and the page shows how email and
  Google indexing stand.
- **Live updates:** the board, profiles, interviews and the Overview refresh
  when a teammate changes them, without anything personal leaving the server
  unasked.
- **AI agents over MCP:** openATS is a Model Context Protocol server, so Claude,
  Cursor and other AI tools can search candidates, read pipelines and leave
  notes with an API key, inside that key's permissions. They cannot move,
  reject or hire anyone.
- **Overview and reports:** a home screen showing the feedback you owe, who has
  waited longest and your next interviews, plus an analytics dashboard covering
  the funnel, current stages, time in stage, sources and rejection reasons, and
  an anonymous candidate experience survey read only as totals.
  Long lists (a job's applications, referrals received) can be searched,
  filtered by status and paged, with the view kept in the link.
- **Security:** row-level security on every tenant table, Argon2id passwords,
  sessions stored only as hashes, passkeys (fingerprint, face or device PIN,
  counted as two factors), two-factor sign-in that an organization can
  require, an IP allowlist and invitable email domains, alerts on sign-ins
  from somewhere new, single sign-on over OpenID Connect and SAML, SCIM provisioning
  from Okta, Entra ID or Google, scoped API keys,
  signed webhooks, mail passwords, calendar tokens and two-factor secrets
  encrypted at rest under keys openATS makes itself when the server names none,
  uploaded documents checked by ClamAV before they are stored, and an audit
  log screen.
- **Agencies:** outside recruiters get a portal of their own, with no account
  in the workspace: the roles you gave them, a form to put people forward
  (with the person's agreement), and a broad outcome for each. People you
  already had are marked, and someone already on the role stays yours.
- **Employees:** anyone in the company can be given the Employee role to see
  open roles, read and share the public post, refer people and follow what
  became of them.
- **Custom fields:** the organization's own fields on candidates and jobs,
  typed and checked, archived rather than deleted.
- **Custom roles:** named roles built from an account role, equal opportunity
  access and a hiring-team place on every job in chosen departments or
  locations, kept in step as jobs and roles change. A department can sit inside
  another, and a role scoped to one covers the jobs of everything under it.
- **Blind review:** chosen roles review candidates without seeing who they are,
  revealing one when they need to, with every reveal logged.
- **Diversity:** a voluntary equal opportunity survey offered after applying,
  in your country's terms, read only as totals in a diversity report with
  groups under five hidden, by people given that access.
- **Privacy:** consent recorded as events, data requests tracked against their
  deadline, access exports, erasure that anonymizes a person but keeps the
  decision log as evidence, and retention periods enforced per person.
- **AI under human oversight:** a register of approved AI systems, a review
  queue where a person accepts or overrides high-risk output, AI-drafted
  interview questions that never read a candidate, and panel feedback summaries
  that stay hidden until a person releases them. Every AI feature is off by
  default, help drafting job descriptions, emails, interview briefs (never
  naming the candidate) and notes summaries, and a failed model call says what to fix, such as a missing API
  key, rather than repeating the SDK's error. Models come from Anthropic or
  any OpenAI-compatible server, including Ollama on your own hardware, so
  candidate data never has to leave it.

# First-day walk: 30 October 2026

ATS was walked as a new customer would meet it. A fresh database got one organization created by `db/bootstrap.py`, the way a real install does. Every step after that went through the built app in a real browser: the owner, an invited recruiter, a hiring manager and an interviewer, and three candidates. Email went through SMTP to a local mail catcher, so every invitation, link and notice was read as it arrived.

The journey covered: the owner signs in → invites three people by email → they accept → the recruiter creates, opens and publishes a job → a candidate applies with a CV → screening → an interviewer is booked through a self-scheduling link → the candidate books a slot → feedback → offer → approval by email → offer letter → the candidate signs → hire → starter checklist → the candidate portal. Also walked: a second applicant rejected with an email, and the hiring manager's view.

The core loop worked end to end. What failed a new customer was the first day: things a fresh organization lacked, or screens that hid the next step.

## Fixed

| Where | Problem | Now |
|---|---|---|
| Overview (owners, administrators) | A new organization opened on empty counts with no word on what to set up. | A **Get set up** list with six steps: email, time zone, team, careers site, first published job, applicant emails. The next step is a button, each step is read from what exists, and the list goes away when all are done or someone hides it. `GET /api/overview/setup`. |
| Settings → Organization | Time zone and locale were free text that defaulted to `UTC` and `en`. The server stored anything, such as `IST`, even though reports and due dates hand the zone to PostgreSQL. The locale was stored but read nowhere. | A time zone list that marks this browser's zone and includes the names Chrome lists only in their old form (Asia/Kolkata). The server refuses a zone PostgreSQL does not know. The unused locale is no longer asked for, and is left unchanged when omitted. |
| Settings → Team | After an invitation the form kept the last email and role. "Invitation emailed" appeared while the email was only queued, even with no mail account set up. | The form clears for the next person. The message says the invitation is on its way, or why it is waiting (`email_problem`), so the link can be passed on meanwhile. |
| Create a job | On a fresh install the Reference box showed the placeholder `ENG-001` but was empty. "Next" stayed disabled with no reason given. | The first job is offered `JOB-001`. A disabled "Next" says what is missing. |
| Job page | "live on the careers site" was plain text, so there was no way from the job to its public posting. Once every opening was filled the job stayed open and published, and only the Health tab said so. | "live on the careers site ↗" opens the posting. A filled job says so in its header, with a link to close it. |
| Candidate profile | An application in an interview stage with nothing booked led with "Move to Offer". | **Schedule interview** leads and opens the scheduling form. `ApplicationRow.stage_interview_planned` says whether an interview is booked, or being booked, for the current stage. |
| Offers | Submitting and approving were options in an "Offer action" dropdown with a "Record offer action" button. The approver's only visible button was the application's red Reject. | **Submit for approval** and **Approve offer** are buttons of their own. Rarer actions sit under "Other offer actions". |
| Offer letters | A new organization had no letter template, so the first offer stopped at "An administrator needs to add an offer letter template". | Migration 0113 gives every organization a "Standard offer" template, the wording the template form already suggested. Organizations that already have templates are not changed. |
| New applicants | Nobody on the hiring team was emailed when someone applied. New applicants showed on the Overview and in the weekly summary, and nowhere else. | Each morning, each open job's recruiters, coordinators and hiring managers (or its creator, while it has no recruiter) get one email per job listing who applied the day before (migration 0114, added 31 October). It can be turned off on its own under Account. |
| Scorecards | The default ratings were bare numbers 1–4. | Each value says what it means, for example "3 · Meets the bar". Other scales name their lowest and highest values. |

## Not changed

- The "Application received" and "Not progressing" emails still start switched off (0071, by design). The setup list now points administrators at them.
- On Windows, a `STORAGE_ROOT` deep enough to push file paths past 260 characters makes CV uploads fail. This came from the walk's own setup, not from a supported deployment.

## Evidence

- Backend: `db/test/test_first_day.py` (setup steps and who may see them, time zone validation, first reference, default letter, the invitation's email problem, the interview-stage flag).
- Frontend: `web/tests/first-day.test.tsx` (setup list, rating labels, scheduling lead), plus `web/tests/hiring-journey.test.tsx` for the approve button.
- Browser scenarios were updated for the offer buttons, the posting link and the default letter template.

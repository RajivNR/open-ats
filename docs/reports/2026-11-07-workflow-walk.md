# Workflow walk: 7 November 2026

Every hiring workflow was walked end to end in a real browser on a fresh
install, with real email: an SMTP catcher on the machine received every
message, and each link in it was followed. Five people (owner, recruiter,
hiring manager, two interviewers) and three candidates (applied, rejected,
referred) took part. The database was checked after each step.

The journeys: email, time zone and team set up; invitations accepted; a job
created, approved by the hiring manager and published; two applications with
CVs; a rejection with an email; a self-scheduling link, booked by the candidate,
with calendar invitations; panel scorecards and a debrief; an offer through a
two-step approval chain; the offer letter signed by the candidate and the hire
recorded; a referral followed by its referrer; the candidate portal (status,
withdrawal, keep on file, a message to the team); reports.

The interviewer scoping from migrations 0115 and 0116 held: the interviewer on
the panel saw the candidate, and the one not on it did not.

## Fixed

| Where | Problem | Now |
| --- | --- | --- |
| Offer approval email | "It is your turn to approve" linked to the workspace home. | It links to the offer. |
| Offer card | The approver whose turn it was read "their turn" next to their own name, with nothing to press; the buttons were only on their Overview. | Approve and Send back are on the offer too, for that person. |
| Offer stage | "Mark as hired" led while the offer still waited for approval, although signing the letter records the hire. | At an offer stage it waits under More actions. |
| Rupee amounts | ₹3,000,000 on the careers site, INR 4500000 on Overview and in letters. | Lakhs and crores for INR wherever pay is shown: ₹30,00,000. |
| Candidate portal | The careers site's "See your applications" asked a signed-in candidate for their email again. | Someone already signed in goes straight to their applications. |
| Feedback summary | The button showed when summaries were switched off, and pressing it said "Set FEEDBACK_SUMMARIES=true". | No button while they are off. |
| Self-scheduling | A panel member without interview hours was reported twice, in two wordings. | Once, with the link to where hours are set. |
| CV reading | Separate points in a work history ran together into one sentence. | Each point keeps its own line; a sentence the PDF wrapped stays whole. |
| Candidate profile | An education with only an end year read "? – 2015"; the parse note read "partial · coverage 100%". | "2015"; "a first reading to check · found 100% of the main details". |
| Application form | The summary before sending left out the phone number. | It is listed. |
| Interview form | The no-stage option read "Organization default scorecard" in a list of stages. | "No stage (uses the default scorecard)". |
| Email dates | "works until 07 December 2026" in five kinds of email. | "7 December 2026". |
| Time zones | Asia/Calcutta and Asia/Kolkata (and four other pairs) listed side by side. | One name each; a retired one stays only when it is already the setting or the browser's own. |
| Charts | A count axis marked 2.5. | No half-way line when it is not a whole number. |
| Overview | "▲ 0 last week". | "none last week". |

## Left for a decision

- **The recruiter who creates a job is not on its hiring team.** Follow-ups
  (candidate messages, referrals, withdrawals) then go to the hiring manager,
  and the Inbox shows the recruiter "Waiting on me (0)" with the message
  "waiting on nobody yet (the job's recruiter)". Either add the creating
  recruiter to the team, or rank the creator before the hiring manager when
  choosing who a job's follow-ups go to.
- **No confirmation email to the candidate after signing.** The page offers the
  signed copy; nothing reaches their inbox.
- **A referral's CV is never read**, by design (0047), and there is no way for
  the hiring team to read it afterwards, so a referred profile starts empty.
- A follow-up to review a referral stays open after the candidate withdraws.
- Spelling is mixed ("Organisation owner workspace" next to "Organization &
  team"); tests pin both spellings in places.

## Evidence

- Walk scripts, screenshots and every email caught: session scratchpad
  `flows/` (f1-setup … f11-messages, `mail/`, `shots/`).
- Database: `ats_walk`, organization Lakeside Labs.

---
title: How it fits together
description: The parts of openATS, and the rules that hold them together.
---

openATS covers a hire from the job's approval to the new starter's first day. Everything happens in one place, and the candidate is kept informed the whole way.

## The parts

- **Jobs.** Created in three steps, copied from an earlier one, or started from a template. Approval chains decide who signs off before a job opens. Each job has a hiring team and shows how long it has been open, its hires against openings and its fill-by date. See [Jobs and requisitions](/docs/product/jobs/).
- **Careers site and job boards.** Your own design and domain, Google for Jobs markup, Indeed, LinkedIn and Naukri feeds, job alerts, and reports of where applicants come from. See [Careers site and job boards](/docs/product/careers-site/).
- **Candidates.** CV parsing with a source on every field, list and configurable table views, application screening beside the original CV, one search box with saved searches, duplicates found and merged, tags, talent pools, notes that mention colleagues, and one activity timeline per person. See [Candidates](/docs/product/candidates/).
- **Your workspace.** Overview brings together work needing attention and upcoming interviews. Pin candidate or job views for quick access in the sidebar and Overview. Pins and layout preferences are saved for your account in the current browser.
- **Pipelines.** Named hiring stages each job starts from and can change. On the board, moving someone on is one key, and a rejection needs a reason.
- **Interviews.** Invitations, self-scheduling around calendars, question banks and kits divided across a panel, scorecards, interview days, interviewer pools and training, and debriefs. See [Interviews and scheduling](/docs/product/interviews/).
- **Offers.** Approval chains, letters from templates, signing in the portal with optional countersignature, and the new starter's checklist. See [Offers and signatures](/docs/product/offers/).
- **The candidate portal.** Passwordless sign-in to follow applications, book or move interviews, send documents, name referees, sign offers, message the team or withdraw. See [Candidate portal](/docs/product/candidate-portal/).
- **Writing to candidates.** A team inbox, email to many people at once, sending later, quiet hours, templates and outreach sequences. See [Inbox and email](/docs/product/communication/).
- **Planning and reports.** The funnel, time in stage, sources and rejection reasons, a hiring plan that forecasts each job's next hire, and a weekly summary email. See [Reports and planning](/docs/product/reports/).

## The rules that hold it together

- **The hiring record can't be rewritten.** An application's stage comes from its history of decisions. A decision can't be edited afterwards, and a rejection can't be recorded without a coded reason. These are rules in the database, so no screen or API call can get around them.
- **Scoped access.** Owners and administrators can define custom roles and grant job access by department or location. Interviewer access follows live panel assignments, while job-wide team grants and approval access are independent. See [Two-factor sign-in and access](/docs/security/two-factor/).
- **People decide.** Automation sends emails and creates tasks, but never records a hiring decision. AI features are off until an administrator turns them on, and their output waits for a person. See [AI under human oversight](/docs/product/ai/).
- **Each person sees what their job needs.** Access is decided by the database for every query, so a recruiter sees their own jobs' candidates and an interviewer sees what their interviews need. See [Security overview](/docs/security/overview/).
- **Candidates are told.** What each stage means is written in plain words in their portal, and a candidate kept waiting can get a note saying so.

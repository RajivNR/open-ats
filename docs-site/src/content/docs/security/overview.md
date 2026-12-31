---
title: Security and privacy
description: How openATS decides who sees what, and how it protects candidates' data.
---

openATS stores hiring records on infrastructure you control. Optional email, calendar, AI and transcription providers receive the information needed for the connections you enable. Inside openATS, these are the protections in place.

## Who sees what

Account roles and job assignments control access within an organization:

| Role | In short |
| --- | --- |
| Owner | Everything, including the organization itself |
| Admin | Everything in the organization's hiring, and its settings |
| Recruiter | The jobs and candidates they work on |
| Hiring manager | Their own jobs and the people applying to them |
| Interviewer | Applications assigned to their live interview panels |
| Limited | Access supplied by their assigned jobs and custom role |

Owners and administrators can create custom roles under **Settings → Roles**, including job access scoped to departments and locations. Live panel assignments grant interviewer access to the relevant applications. Job-wide team grants remain independent, and approval access alone does not grant candidate browsing. See [Custom roles and scopes](/docs/security/two-factor/#custom-roles-and-department-or-location-scopes).

These limits are enforced by row-level security in PostgreSQL. The application connects as a database role that owns nothing, so every query is filtered by the database itself. A query that forgets to filter returns nothing, not another organization's candidates. Being on a job's hiring team widens what someone sees for that job only.

## Signing in

- Passwords are hashed with Argon2id, and sessions are stored only as hashes.
- Repeated wrong passwords lock the account for a while.
- Two-factor sign-in with an authenticator app, recovery codes and passkeys. An organization can require two-factor sign-in. See [Two-factor sign-in](/docs/security/two-factor/).
- Single sign-on over OpenID Connect and SAML, and SCIM so your identity provider switches people off when they leave. See [Single sign-on and SCIM](/docs/integrations/sso/).
- API keys are scoped and can be read-only. See [API keys and webhooks](/docs/developers/api-keys-and-webhooks/).

## Data at rest and uploads

- Saved mail passwords, calendar tokens and two-factor secrets are encrypted. See [Stored secrets and uploads](/docs/security/data-protection/).
- Every document people upload is checked by ClamAV before it is stored.
- HTTPS is set up for you by the install.

## Privacy

- Consent is recorded for each purpose, and candidates can withdraw it from their portal.
- Requests for a copy, a correction or deletion are tracked against their legal deadline.
- Erasure removes a person's details but keeps the decision log as evidence.
- Retention periods can be enforced, so people are erased when the period ends.

See [Privacy, retention and consent](/docs/security/privacy/).

## Accountability

An audit log shows administrators who changed what, and when. Every AI system is listed in a register before it runs, and every call it makes is logged. See [AI under human oversight](/docs/product/ai/).

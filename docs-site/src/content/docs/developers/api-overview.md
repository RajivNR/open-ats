---
title: API overview
description: Authenticating with an API key, what keys can reach, and how errors look.
---

The openATS API is the same JSON API the web app uses, under `/api`. An API key reaches the parts of it listed below.

## Authenticating

Owners and administrators make keys under **Integrations → API keys and webhooks**. Each key has a name, read-only or read-write access, and an optional expiry. The key starts with `atsk_` and is shown once; only a hash of it is stored. Send it as a bearer token:

```sh
curl https://ats.example.com/api/jobs \
  -H "Authorization: Bearer atsk_..."
```

A key is its own identity in the organization, with administrator access but no way to sign in. It doesn't appear in the team or in member pickers. Whatever it changes is recorded as "API key: " and its name. A read-only key may only use `GET`. Revoking a key, or its expiry, stops it on the next request, and the list shows when each key was last used.

## What a key can reach

| Area | Paths |
| --- | --- |
| Jobs, stages and the pipeline | `/api/jobs`, `/api/job-options` |
| Applications and decisions | `/api/applications` |
| Candidates | `/api/candidates`, `/api/candidate-options` |
| Rejection reasons | `/api/reason-codes` |
| Members | `/api/members` |
| Email templates | `/api/email-templates` |
| Careers site | `/api/careers` |
| Reports | `/api/reports`, except the privacy reports (data requests and retention), which stay with administrators |
| The key itself | `/api/auth/me` |

Everything else is refused with `403`, saying that API keys can't use that endpoint. The [API reference](/docs/api/) lists every operation a key can call, generated from the server itself.

## The same rules as the app

The API can't do anything the app wouldn't let the same person do. Row-level security applies to every request, a rejection still needs a reason, and decisions still can't be edited afterwards.

## Errors

Errors come back as JSON with a `detail` that says what went wrong in plain words, with the usual status codes: `401` for a missing, revoked or expired key, `403` for a path keys may not use or a write with a read-only key, `404` for something that doesn't exist or isn't visible, and `422` for a request the rules refuse. When a request body doesn't validate, `detail` is a list naming each field that failed. Search and reports may answer `503` with `Retry-After` when the server is busy; wait that long and try again.

## Webhooks

openATS can tell your own systems when something happens, with each delivery signed so you can check it came from your installation. See [API keys and webhooks](/docs/developers/api-keys-and-webhooks/).

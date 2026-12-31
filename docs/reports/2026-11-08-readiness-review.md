# Readiness review, 8 November 2026

ATS checked against a 102-item production-readiness checklist for apps built
with AI coding tools. Items about payments, plans, invoices, product analytics,
embeddings and vector search, autoscaling, CDNs, preview deploys and a public
status page were skipped: ATS is self-hosted, has no billing, and does not rank
people with AI.

## Fixed

| # | Item | What was wrong | Fix |
|---|---|---|---|
| 50, 91 | XSS, prompt injection | Links on a candidate's profile were rendered as `href` with no scheme check where they came from an AI reading a CV. Text in a CV could ask for a `javascript:` link, and React 18 renders those; one click would run it in a recruiter's session. | The parser keeps only `http(s)` links; migration 0133 adds checks on candidate links, interview video links, posting apply links and avatars; the web app passes every such link through `safeHref`. |
| 53 | SSRF | DocuSeal and transcription URLs, set by an organization's administrator, were fetched with no address check, and DocuSeal's signed-PDF download followed a URL from its response, redirects included, then stored the file for the organization to read. | `ats.core.outbound`: every request those clients make, each redirect included, must resolve to a public address unless the operator sets `INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES`. |
| 60 | Upload limits | Each upload route capped its file, but the form parser had already written the whole body to disk. The public careers form could be sent any size. | `ats.api.body_limit` refuses bodies over 17MB (declared or counted) with 413; the Caddyfile refuses over 18MB. |
| 93 | Spend caps | Nothing limited AI writing help per person. | `AI_ASSIST_PER_HOUR` (30) per person, counted from `model_run.requested_by` (migration 0134). |
| 20 | Timeouts | The Anthropic client ignored `AI_TIMEOUT_SECONDS` (SDK default ten minutes). | Passed to the client. |
| 97 | Provider rate limits | The OpenAI-compatible path did not retry 429 or 5xx. | Two retries, honouring `Retry-After` up to 20 seconds. |
| 1 | Indexes | 21 candidate, application, job and interview references had no index, so erasure and deletes scanned whole tables through each cascade. | Indexed in migration 0133. |
| 90 | SEO basics | `/robots.txt` and `/sitemap.xml` returned the app's HTML. | Real `robots.txt` (careers pages and what they load may be crawled; the workspace may not) and a sitemap of public careers pages (migration 0135). |

## Checked and fine

- **Database:** pooled connections; forward-only migrations with checksums (a restore is the rollback); backups and a restore tested in CI; transactions per request; row locks where reads decide writes; unique and foreign keys throughout; erasure instead of soft deletes for people; every timestamp has a time zone.
- **Reliability:** load tested at 100k candidates; background worker with a heartbeat; webhook deliveries retried with backoff; email is deliberately not retried automatically, so an offer or rejection is never sent twice; `/health` and `/ready`.
- **Security:** no SQL built from input (f-string SQL only interpolates fixed names); no `dangerouslySetInnerHTML`; email is plain text; same-origin check refuses cross-site writes (verified live: 403); session cookie HttpOnly, SameSite=Lax, Secure outside debug; argon2 passwords; logout revokes the session server-side; idle expiry; two-factor with recovery codes and passkeys; signed inbound webhooks; ClamAV on uploads; least-privilege `ats_app` role under row-level security; `pip-audit` and `npm audit` clean (also run weekly in CI).
- **Shipping:** branch workflow, CI, seed data, changelog, Compose as infrastructure, Caddy renews certificates.
- **People's data:** export and erasure of a candidate; privacy notice on the careers site; only the session cookie.
- **UI:** error boundary; unknown pages route to the app; WCAG AA pass.

## Not done, for later

- **Error tracking (34):** logs only; an optional Sentry DSN would help operators.
- **Request IDs in logs (35):** request timing lines carry an id; other log lines do not.
- **SPF and DKIM (76):** the email setup guide does not mention them yet.
- **AI fallback model and evals (95, 98):** no second provider on failure; drafts and parses have tests with fixed outputs but no quality evaluation set.

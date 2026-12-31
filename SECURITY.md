# Security policy

## Supported code

openATS is an early pilot. Security fixes target the current `main` branch;
there are no maintained older release branches or long-term support releases.
If reporting a problem in an older checkout, include its commit and whether
you can reproduce it on current `main`. Support is best effort; there is no
guaranteed response or remediation time.

## Report a vulnerability privately

Use GitHub's
[Report a vulnerability](https://github.com/RajivNR/open-ats/security/advisories/new)
form. The report is shared privately with the maintainers rather than posted as
a public issue. Do not disclose vulnerabilities in public issues, pull requests
or discussions. If the private form is unavailable, ask a maintainer for a
private reporting route without posting vulnerability details.

Include:

- The affected commit or version and installation method.
- Reproduction steps using a local test installation and invented data.
- Expected and observed behavior, and the permissions needed to trigger it.
- The impact you believe it has, and any suggested fix.

Test only installations you own or have permission to assess. Do not access
other organizations' candidate data to demonstrate a finding. Remove passwords,
cookies, API keys and personal data from reports, logs and screenshots.

Maintainers will assess the report, discuss reproduction and mitigation
privately, and coordinate a fix and disclosure with the reporter. A report is
not a promise of a bounty. If a credential has leaked, its owner should revoke
or rotate it immediately; deleting the file does not invalidate the credential.

## Running openATS

Use the [production deployment guide](docs/deployment.md), keep dependencies
current, and protect uploaded documents, database backups and `secret.key`.
The development seed has published passwords and must not be run in production.
Enable two-factor sign-in for privileged accounts and test a restore before
relying on backups. Third-party AI parsing and transcription are optional;
operators decide whether those services may receive candidate data.

## Maintainer checks before publication

GitHub private vulnerability reporting is available for public repositories.
As part of making this repository public, enable it under **Settings → Advanced
Security → Private vulnerability reporting**, then verify that **Security →
Report a vulnerability** and the form linked above are available. Do not treat
the private issue tracker as a vulnerability-reporting route after publication.
A monitored security email can be added as a second private route.

Run both CI and the Security workflow against the commit being released.
The Security workflow fails on detected secrets, known Python or npm dependency
advisories, or an audit service failure. Review Dependabot updates and scheduled
workflow failures; an earlier clean audit does not cover new advisories.

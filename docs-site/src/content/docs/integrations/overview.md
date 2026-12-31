---
title: Integrations
description: What openATS connects to, and where each connection is set up.
---

Connections are set up in the app, under **Integrations**, one section at a time. None of them is needed to start, except email for anything openATS sends.

| Connection | What it does | Where to read more |
| --- | --- | --- |
| Email | Sends invitations, portal links and candidate emails through your own account; reads candidates' replies back over IMAP | [Email](/docs/integrations/email/) |
| Slack, Microsoft Teams, Discord and Telegram | Posts hiring updates to your team's channels, with candidates' names left out unless you choose otherwise | [Team messaging](/docs/integrations/slack-and-teams/) |
| Calendars | Google Workspace and Microsoft 365: each person connects their own calendar, so interviews avoid busy times and invitations land in calendars | [Calendar connections](/docs/product/interviews/#calendar-connections) |
| Single sign-on and SCIM | OpenID Connect and SAML for your team, and SCIM so Okta, Entra ID or Google add and remove people | [Single sign-on and SCIM](/docs/integrations/sso/) |
| Job boards | Google for Jobs markup on every posting, and feeds for Indeed, LinkedIn and Naukri | [Careers site and job boards](/docs/product/careers-site/) |
| Speech to text | Written transcripts of interview recordings, from any service that answers OpenAI's transcription API | [Interview recordings](/docs/product/interview-recordings/) |
| SMS and WhatsApp | Text candidates who have consented, through Twilio or Meta, and receive replies | [SMS and WhatsApp](/docs/integrations/text-messages/) |
| AI agents over MCP | Read permitted jobs and candidates and add notes using a scoped API key | [MCP setup](/docs/developers/api-keys-and-webhooks/#connect-ai-agents-mcp) |
| API keys and webhooks | Scoped keys for your own tools, and signed webhooks when something happens | [API keys and webhooks](/docs/developers/api-keys-and-webhooks/) |

Server-wide settings, such as the mail account used when an organization hasn't set its own, are environment variables. See [Install on a server](/docs/self-hosting/install/).

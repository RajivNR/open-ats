# openATS for Zapier

Instant Zapier triggers for every hiring event openATS emits: new application,
stage change, hold, rejection, withdrawal, hire, offer extended, accepted or
declined, new starter, and erasure. Each is a REST hook: turning a Zap on
subscribes it in openATS, turning it off unsubscribes it, and events arrive as
they happen. What each event carries is in the webhooks guide
(docs/product-integrations.md); it is the same payload.

## Using it

1. In openATS, an owner or administrator makes an API key with read and write
   access: **Integrations → API keys and webhooks → New API key**.
2. In Zapier, connect openATS with that key and the address openATS is reached at.
   Zapier must be able to reach openATS over the internet.
3. Pick a trigger. The hooks Zapier makes show on the webhooks screen as
   "Connector: Zapier · <event>"; turning the Zap off deactivates them.

## Publishing it from your Zapier account

The app is published by whoever runs openATS, from their own Zapier developer
account. Nothing here talks to Zapier until you do this.

```
cd integrations/zapier
npm install
npx zapier-platform-cli login
npx zapier-platform-cli register "openATS"     # once
npx zapier-platform-cli validate
npx zapier-platform-cli push
```

It is then private to your account; invite your team, or submit it for the
public Zapier directory from the developer platform.

`npm test` checks the app against openATS's own event list without Zapier.

Make and n8n can use the same endpoints with an HTTP module:
`POST /api/hooks` with `{"target_url", "event", "connector": "Make"}` and
`DELETE /api/hooks/<id>`, using the API key as a Bearer token.

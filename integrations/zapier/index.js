/**
 * openATS for Zapier: instant triggers for every hiring event openATS emits.
 *
 * Built with the Zapier Platform CLI. Each trigger is a REST hook: turning a
 * Zap on subscribes it (POST /api/hooks), turning it off unsubscribes it
 * (DELETE /api/hooks/:id), and openATS posts each event to Zapier as it happens.
 * Sample data for the Zap editor comes from /api/hooks/sample/:event.
 *
 * Authentication is an openATS API key (Integrations → API keys and webhooks),
 * read and write, made by an owner or administrator, and the address openATS is
 * reached at. See README.md to publish it from your own Zapier account.
 */

const { version } = require("./package.json");
const platformVersion = require("zapier-platform-core/package.json").version;

// The events openATS emits (ats.core.webhooks.EVENT_TYPES), with Zapier's wording.
const EVENTS = [
  ["application.created", "New Application", "Triggers when someone applies, on the careers site or added by a recruiter."],
  ["application.stage_changed", "Application Moved Stage", "Triggers when an application moves to another stage."],
  ["application.on_hold", "Application Put on Hold", "Triggers when an application is put on hold."],
  ["application.resumed", "Application Resumed", "Triggers when an application on hold is resumed."],
  ["application.rejected", "Application Rejected", "Triggers when an application is rejected."],
  ["application.withdrawn", "Application Withdrawn", "Triggers when a candidate withdraws."],
  ["application.reopened", "Application Reopened", "Triggers when a closed application is reopened."],
  ["application.hired", "Candidate Hired", "Triggers when a candidate is hired."],
  ["offer.extended", "Offer Extended", "Triggers when an offer is extended."],
  ["offer.accepted", "Offer Accepted", "Triggers when a candidate accepts an offer."],
  ["offer.declined", "Offer Declined", "Triggers when a candidate declines an offer."],
  ["onboarding.started", "New Starter Preparing", "Triggers when an accepted offer starts a new starter's checklist."],
  ["candidate.erased", "Candidate Erased", "Triggers when a candidate's personal data is erased, so connected systems can erase theirs."],
];

const base = (bundle) => String(bundle.authData.base_url || "").replace(/\/+$/, "");

const authentication = {
  type: "custom",
  fields: [
    { key: "base_url", label: "openATS address", required: true, type: "string",
      helpText: "The address you reach openATS at, such as https://hiring.example.com" },
    { key: "api_key", label: "API key", required: true, type: "password",
      helpText: "In openATS: Integrations → API keys and webhooks → New API key, with read and write access. An owner or administrator makes it." },
  ],
  test: { url: "{{bundle.authData.base_url}}/api/auth/me", method: "GET" },
  connectionLabel: (z, bundle) => `${bundle.inputData.full_name || "openATS"} at ${base(bundle).replace(/^https?:\/\//, "")}`,
};

const addApiKey = (request, z, bundle) => {
  if (bundle.authData.api_key) {
    request.headers = { ...(request.headers || {}), Authorization: `Bearer ${bundle.authData.api_key}` };
  }
  return request;
};

const explainErrors = (response, z) => {
  if (response.status === 401) throw new z.errors.Error("openATS did not accept that API key. Check it has not been revoked or expired.", "AuthenticationError", 401);
  if (response.status === 403) throw new z.errors.Error("That API key cannot do this. Use a read and write key made by an owner or administrator.", "Forbidden", 403);
  return response;
};

function hookTrigger([event, label, description]) {
  const key = event.replace(/\./g, "_");
  return {
    key,
    noun: event.startsWith("offer") ? "Offer" : event.startsWith("candidate") ? "Candidate" : "Application",
    display: { label, description },
    operation: {
      type: "hook",
      performSubscribe: async (z, bundle) => {
        const response = await z.request({
          url: `${base(bundle)}/api/hooks`, method: "POST",
          body: { target_url: bundle.targetUrl, event, connector: "Zapier" },
        });
        return response.json;
      },
      performUnsubscribe: async (z, bundle) => {
        await z.request({ url: `${base(bundle)}/api/hooks/${bundle.subscribeData.id}`, method: "DELETE" });
        return {};
      },
      // openATS posts one event per request; Zapier wants a list.
      perform: (z, bundle) => [bundle.cleanedRequest],
      performList: async (z, bundle) => {
        const response = await z.request({ url: `${base(bundle)}/api/hooks/sample/${event}` });
        return response.json;
      },
      sample: { id: "01900000-0000-7000-8000-0000000000e1", type: event, created_at: "2026-11-08T10:00:00Z",
                organization_id: "01900000-0000-7000-8000-0000000000f1", data: {} },
    },
  };
}

const triggers = Object.fromEntries(EVENTS.map((event) => {
  const trigger = hookTrigger(event);
  return [trigger.key, trigger];
}));

module.exports = {
  version,
  platformVersion,
  authentication,
  beforeRequest: [addApiKey],
  afterResponse: [explainErrors],
  triggers,
  EVENTS,
};

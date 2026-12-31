/**
 * Checks the app's shape without Zapier's servers: every openATS event has a
 * trigger, subscribing and unsubscribing call the right openATS endpoints with the
 * API key, and deliveries come through as one item each.
 *
 * zapier-platform-core is replaced by a stand-in so this runs before
 * `npm install`; `zapier validate` checks the rest against Zapier's schema.
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");

const fakeCore = path.join(__dirname, "fake-core-package.json");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  if (request === "zapier-platform-core/package.json") return fakeCore;
  return resolve.call(this, request, ...rest);
};
fs.writeFileSync(fakeCore, JSON.stringify({ version: "15.5.1" }));
const app = require("../index.js");
fs.unlinkSync(fakeCore);

const ATS_EVENTS = fs.readFileSync(path.join(__dirname, "../../../src/ats/core/webhooks.py"), "utf8")
  .split("EVENT_TYPES = (")[1].split(")")[0].match(/"([a-z_.]+)"/g).map((s) => s.slice(1, -1));

test("every event openATS emits has a trigger, and nothing else does", () => {
  assert.deepStrictEqual(app.EVENTS.map(([event]) => event).sort(), [...ATS_EVENTS].sort());
  for (const trigger of Object.values(app.triggers)) {
    assert.strictEqual(trigger.operation.type, "hook");
    assert.ok(trigger.display.label && trigger.display.description.startsWith("Triggers when"));
  }
});

test("subscribing and unsubscribing reach openATS with the key", async () => {
  const calls = [];
  const z = { request: async (request) => { calls.push(app.beforeRequest[0]({ ...request }, z, bundle)); return { json: { id: "hook-1" } }; } };
  const bundle = { authData: { base_url: "https://ats.example.test/", api_key: "atsk_abc" },
                   targetUrl: "https://hooks.zapier.com/1/2", subscribeData: { id: "hook-1" } };
  const trigger = app.triggers.application_hired.operation;
  assert.deepStrictEqual(await trigger.performSubscribe(z, bundle), { id: "hook-1" });
  await trigger.performUnsubscribe(z, bundle);
  assert.strictEqual(calls[0].url, "https://ats.example.test/api/hooks");
  assert.deepStrictEqual(calls[0].body, { target_url: "https://hooks.zapier.com/1/2", event: "application.hired", connector: "Zapier" });
  assert.strictEqual(calls[0].headers.Authorization, "Bearer atsk_abc");
  assert.strictEqual(calls[1].url, "https://ats.example.test/api/hooks/hook-1");
  assert.strictEqual(calls[1].method, "DELETE");
  assert.deepStrictEqual(trigger.perform({}, { cleanedRequest: { type: "application.hired" } }), [{ type: "application.hired" }]);
});

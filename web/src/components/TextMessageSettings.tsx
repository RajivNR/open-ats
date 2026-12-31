/**
 * Text messages (migration 0121): connect Twilio (SMS and WhatsApp) or Meta's
 * WhatsApp Cloud API. Secrets are checked with the provider, sealed, and never
 * shown again; leaving a secret blank keeps the saved one.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage, request } from "../api/client";
import type { components } from "../api/schema";
import { StatePill } from "./CalendarProviders";

type Setup = components["schemas"]["TextSetup"];
type Settings = components["schemas"]["TextSettings"];

export const textSetupApi = {
  load: () => request<Setup>("/integrations/text-messages"),
  save: (body: Settings) => request<Setup>("/integrations/text-messages", { method: "PUT", body: JSON.stringify(body) }),
  remove: () => request<void>("/integrations/text-messages", { method: "DELETE" }),
};

const clean = (value: string) => value.trim() || null;

export function TextMessageSettings({ onChange }: { onChange?: () => void }) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [provider, setProvider] = useState<"twilio" | "meta">("twilio");
  const [sms, setSms] = useState(true);
  const [whatsapp, setWhatsapp] = useState(true);
  const [country, setCountry] = useState("+91");
  const [f, setF] = useState<Record<string, string>>({});
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const field = (name: string) => f[name] ?? "";
  const set = (name: string) => (event: { target: { value: string } }) => setF((current) => ({ ...current, [name]: event.target.value }));

  function show(value: Setup) {
    setSetup(value);
    setProvider(value.provider ?? "twilio");
    setSms(value.provider ? value.sms_enabled : true);
    setWhatsapp(value.provider ? value.whatsapp_enabled : true);
    setCountry(value.default_country_code);
    setF({
      twilio_account_sid: value.twilio_account_sid ?? "", twilio_sms_from: value.twilio_sms_from ?? "",
      twilio_whatsapp_from: value.twilio_whatsapp_from ?? "", twilio_content_sid: value.twilio_content_sid ?? "",
      meta_phone_number_id: value.meta_phone_number_id ?? "", meta_template_name: value.meta_template_name ?? "",
      meta_template_language: value.meta_template_language ?? "",
    });
  }

  useEffect(() => { textSetupApi.load().then(show).catch((caught) => setError(errorMessage(caught, "Could not load text message settings."))); }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setStatus("");
    const body: Settings = provider === "twilio"
      ? { provider, sms_enabled: sms, whatsapp_enabled: whatsapp, default_country_code: country,
          twilio_account_sid: clean(field("twilio_account_sid")), twilio_auth_token: clean(field("twilio_auth_token")),
          twilio_sms_from: sms ? clean(field("twilio_sms_from")) : null,
          twilio_whatsapp_from: whatsapp ? clean(field("twilio_whatsapp_from")) : null,
          twilio_content_sid: whatsapp ? clean(field("twilio_content_sid")) : null }
      : { provider, sms_enabled: false, whatsapp_enabled: true, default_country_code: country,
          meta_phone_number_id: clean(field("meta_phone_number_id")), meta_access_token: clean(field("meta_access_token")),
          meta_app_secret: clean(field("meta_app_secret")), meta_template_name: clean(field("meta_template_name")),
          meta_template_language: clean(field("meta_template_language")) };
    try { show(await textSetupApi.save(body)); setStatus("Saved. The provider accepted the details."); onChange?.(); }
    catch (caught) { setError(errorMessage(caught, "Could not save the text message settings.")); }
    finally { setBusy(false); }
  }

  if (!setup) return error ? <p className="error" role="alert">{error}</p> : <p className="muted">Loading…</p>;
  const saved = !!setup.provider;
  const secretHint = saved && setup.provider === provider && setup.has_secret ? "Saved. Enter a new one to replace it." : "";

  return <form className="settings-stack" onSubmit={(event) => void save(event)} aria-busy={busy}>
    <section className="card notes-card" aria-labelledby="texts-provider-title">
      <div className="integration-head"><h2 id="texts-provider-title">Text messages</h2>
        <StatePill tone={saved ? (setup.status === "error" ? "failed" : "active") : "none"} label={saved ? (setup.status === "error" ? "Needs attention" : "On") : "Not set up"} /></div>
      <p className="section-intro">Text candidates by SMS or WhatsApp from their profile, and read their replies there. Only candidates who have agreed are texted: they tick a box when applying, or the team records their yes. Replying STOP withdraws it.</p>
      {setup.status === "error" && setup.last_error && <p className="error" role="status">Last problem: {setup.last_error}</p>}
      <fieldset className="choice-row"><legend>Provider</legend>
        <label className="check"><input type="radio" name="texts-provider" checked={provider === "twilio"} onChange={() => setProvider("twilio")} />Twilio (SMS and WhatsApp)</label>
        <label className="check"><input type="radio" name="texts-provider" checked={provider === "meta"} onChange={() => setProvider("meta")} />WhatsApp Cloud API from Meta</label>
      </fieldset>
      <label htmlFor="texts-country">Country code for numbers written without one</label>
      <input id="texts-country" required pattern="\+[0-9]{1,4}" value={country} onChange={(event) => setCountry(event.target.value)} />

      {provider === "twilio" ? <>
        <div className="form-grid">
          <div><label htmlFor="twilio-sid">Account SID</label><input id="twilio-sid" required autoComplete="off" value={field("twilio_account_sid")} onChange={set("twilio_account_sid")} placeholder="AC…" /></div>
          <div><label htmlFor="twilio-token">Auth token</label><input id="twilio-token" type="password" autoComplete="new-password" value={field("twilio_auth_token")} onChange={set("twilio_auth_token")} placeholder={secretHint} /></div>
        </div>
        <label className="check"><input type="checkbox" checked={sms} onChange={(event) => setSms(event.target.checked)} />SMS</label>
        {sms && <><label htmlFor="twilio-sms">Send SMS from (a Twilio number, or a messaging service SID)</label>
          <input id="twilio-sms" required value={field("twilio_sms_from")} onChange={set("twilio_sms_from")} placeholder="+15005550006 or MG…" />
          <p className="hint">In India, SMS to candidates needs your sender ID and message template registered on DLT first.</p></>}
        <label className="check"><input type="checkbox" checked={whatsapp} onChange={(event) => setWhatsapp(event.target.checked)} />WhatsApp</label>
        {whatsapp && <><label htmlFor="twilio-wa">WhatsApp sender number</label>
          <input id="twilio-wa" required value={field("twilio_whatsapp_from")} onChange={set("twilio_whatsapp_from")} placeholder="+14155238886" />
          <label htmlFor="twilio-content">Approved template (Content SID) for starting conversations</label>
          <input id="twilio-content" value={field("twilio_content_sid")} onChange={set("twilio_content_sid")} placeholder="HX…" />
          <p className="hint">Make a template whose body is just {"{{1}}"} and get it approved. Without one, WhatsApp only goes to candidates who wrote in the last 24 hours.</p></>}
      </> : <>
        <div className="form-grid">
          <div><label htmlFor="meta-phone">Phone number ID</label><input id="meta-phone" required autoComplete="off" value={field("meta_phone_number_id")} onChange={set("meta_phone_number_id")} /></div>
          <div><label htmlFor="meta-token">Access token</label><input id="meta-token" type="password" autoComplete="new-password" value={field("meta_access_token")} onChange={set("meta_access_token")} placeholder={secretHint} /></div>
        </div>
        <label htmlFor="meta-secret">App secret (checks replies really come from Meta)</label>
        <input id="meta-secret" type="password" autoComplete="new-password" value={field("meta_app_secret")} onChange={set("meta_app_secret")} placeholder={secretHint} />
        <div className="form-grid">
          <div><label htmlFor="meta-template">Template for starting conversations</label><input id="meta-template" value={field("meta_template_name")} onChange={set("meta_template_name")} placeholder="hiring_update" /></div>
          <div><label htmlFor="meta-lang">Its language</label><input id="meta-lang" value={field("meta_template_language")} onChange={set("meta_template_language")} placeholder="en" /></div>
        </div>
        <p className="hint">A template whose body is one variable, {"{{1}}"}. Without one, WhatsApp only goes to candidates who wrote in the last 24 hours.</p>
      </>}
    </section>

    {saved && setup.inbound_url && <section className="card notes-card" aria-labelledby="texts-replies-title">
      <h2 id="texts-replies-title">Replies</h2>
      <p className="section-intro">{setup.provider === "twilio"
        ? "In Twilio, set this as the number's \"A message comes in\" webhook (HTTP POST), for SMS and for WhatsApp."
        : "In your Meta app's WhatsApp webhook settings, use this callback URL and verify token, and subscribe to messages."}</p>
      <label htmlFor="texts-inbound">Webhook address</label>
      <input id="texts-inbound" readOnly value={setup.inbound_url} onFocus={(event) => event.target.select()} />
      {setup.meta_verify_token && <><label htmlFor="texts-verify">Verify token</label>
        <input id="texts-verify" readOnly value={setup.meta_verify_token} onFocus={(event) => event.target.select()} /></>}
    </section>}

    <div className="form-actions">
      <button type="submit" disabled={busy}>{busy ? "Checking with the provider…" : "Save text messages"}</button>
      {saved && (confirmRemove
        ? <><button type="button" disabled={busy} onClick={() => void textSetupApi.remove().then(() => textSetupApi.load()).then((value) => { show(value); setConfirmRemove(false); setStatus("Texting turned off. Messages already on candidates' records stay."); onChange?.(); })}>Turn texting off</button>
            <button type="button" className="secondary" onClick={() => setConfirmRemove(false)}>Keep it</button></>
        : <button type="button" className="secondary" onClick={() => setConfirmRemove(true)}>Turn off…</button>)}
      {status && <p role="status">{status}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  </form>;
}

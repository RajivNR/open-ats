/**
 * Slack, Microsoft Teams, Discord and Telegram channels that hear what happens in hiring.
 *
 * The channel's webhook address is a secret: it is sent once, sealed on the
 * server, and only a short hint is ever shown again. Candidate names stay out
 * of messages unless a channel is set to include them. Telegram is a bot token
 * and a chat ID, put together here into the bot's sendMessage address.
 */

import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";
import { integrations, type ChatChannelFields, type ChatChannelRow, type EventInfo } from "../api/integrations";
import { formatDateTime } from "../dates";
import { StatusBadge } from "./ui";

const KIND_LABEL = { slack: "Slack", teams: "Microsoft Teams", discord: "Discord", telegram: "Telegram" } as const;
const KINDS = ["slack", "teams", "discord", "telegram"] as const;
const DEFAULT_EVENTS = ["application.created", "offer.accepted", "application.hired"];

const HOW_TO = {
  slack: "In Slack, add the Incoming Webhooks app to the channel, then copy its webhook URL. It starts with https://hooks.slack.com/.",
  teams: "In Teams, open the channel's Workflows and choose \"Post to a channel when a webhook request is received\", then copy the URL it gives you.",
  discord: "In Discord, open the channel's settings, then Integrations → Webhooks → New Webhook, and copy its URL. Messages never mention or ping anyone.",
  telegram: "Make a bot with @BotFather and copy its token. Add the bot to the group or channel, then use the chat's ID (a group's starts with -100) or a public channel's @name.",
} as const;

/** A Telegram bot's sendMessage address for one chat. */
export function telegramAddress(token: string, chat: string): string {
  return `https://api.telegram.org/bot${token.trim()}/sendMessage?chat_id=${encodeURIComponent(chat.trim())}`;
}

export function ChatChannels() {
  const [channels, setChannels] = useState<ChatChannelRow[] | null>(null);
  const [catalog, setCatalog] = useState<EventInfo[]>([]);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let live = true;
    Promise.all([integrations.chatChannels(), integrations.chatEvents()])
      .then(([rows, events]) => { if (live) { setChannels(rows); setCatalog(events); setError(""); } })
      .catch(e => { if (live) setError(errorMessage(e, "Could not load chat channels.")); });
    return () => { live = false; };
  }, [version]);
  const reload = () => setVersion(v => v + 1);

  return <div>
    <p className="muted">Post hiring updates to a Slack, Microsoft Teams, Discord or Telegram channel. Messages name the job and link to it in openATS. Candidate names are left out unless you choose to include them for a channel, because a channel is often wider than the people who may see that candidate here.</p>
    {error && <p role="alert" className="error">{error}</p>}
    {channels && !channels.length && !adding && <p>No channels yet.</p>}
    {adding
      ? <ChannelForm catalog={catalog} onCancel={() => setAdding(false)} onSaved={() => { setAdding(false); reload(); }} />
      : <button onClick={() => setAdding(true)}>Add a channel</button>}
    {channels?.map(channel => <ChannelEntry key={`${channel.id}-${version}`} channel={channel} catalog={catalog} onChanged={reload} />)}
  </div>;
}

function ChannelForm({ channel, catalog, onSaved, onCancel }: {
  channel?: ChatChannelRow; catalog: EventInfo[]; onSaved: () => void; onCancel: () => void;
}) {
  const [kind, setKind] = useState<ChatChannelFields["kind"]>(channel?.kind ?? "slack");
  const [name, setName] = useState(channel?.name ?? "");
  const [url, setUrl] = useState("");
  const [botToken, setBotToken] = useState("");
  const [chatId, setChatId] = useState("");
  const [events, setEvents] = useState<string[]>(channel?.events ?? DEFAULT_EVENTS);
  const [names, setNames] = useState(channel?.include_names ?? false);
  const [active, setActive] = useState(channel?.is_active ?? true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // A new address is needed when adding, or when the service changes.
  const needsUrl = !channel || kind !== channel.kind;

  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setBusy(true); setError("");
    const body: ChatChannelFields = {
      kind, name,
      url: kind === "telegram" ? (botToken.trim() || chatId.trim() ? telegramAddress(botToken, chatId) : null) : url.trim() || null,
      events: events as ChatChannelFields["events"],
      include_names: names, is_active: active,
    };
    try {
      if (channel) await integrations.editChatChannel(channel.id, body);
      else await integrations.addChatChannel(body);
      onSaved();
    } catch (e) { setError(errorMessage(e, "Could not save the channel.")); }
    finally { setBusy(false); }
  }
  const toggle = (type: string) => setEvents(rows => rows.includes(type) ? rows.filter(t => t !== type) : [...rows, type]);

  return <form className="note-form" onSubmit={submit} aria-label={channel ? "Edit channel" : "New channel"}><fieldset disabled={busy}>
    <fieldset><legend>Service</legend>
      {KINDS.map(option => <label className="check" key={option}>
        <input type="radio" name="chat-kind" id={`chat-kind-${option}`} checked={kind === option} onChange={() => setKind(option)} />{KIND_LABEL[option]}
      </label>)}
    </fieldset>
    <label>Name *<input required maxLength={100} value={name} onChange={e => setName(e.target.value)} placeholder="#hiring" /></label>
    {kind === "telegram"
      ? <div className="form-grid">
        <label>Bot token {needsUrl ? "*" : "(leave both empty to keep the current ones)"}
          <input required={needsUrl || !!chatId.trim()} value={botToken} onChange={e => setBotToken(e.target.value)}
            placeholder="123456789:AA…" autoComplete="off" spellCheck={false} /></label>
        <label>Chat ID {needsUrl ? "*" : ""}
          <input required={needsUrl || !!botToken.trim()} value={chatId} onChange={e => setChatId(e.target.value)}
            placeholder="-1001234567890 or @channel" autoComplete="off" spellCheck={false} /></label>
      </div>
      : <label>Webhook URL {needsUrl ? "*" : "(leave empty to keep the current one)"}
        <input type="url" required={needsUrl} value={url} onChange={e => setUrl(e.target.value)}
          placeholder={kind === "slack" ? "https://hooks.slack.com/services/…" : kind === "discord" ? "https://discord.com/api/webhooks/…" : "https://…"} autoComplete="off" />
      </label>}
    <p className="muted">{HOW_TO[kind]}</p>
    <fieldset><legend>Post when *</legend>
      {catalog.map(info => <label className="check" key={info.type}>
        <input type="checkbox" checked={events.includes(info.type)} onChange={() => toggle(info.type)} /><span>{info.description}</span>
      </label>)}
    </fieldset>
    <label className="check"><input type="checkbox" checked={names} onChange={e => setNames(e.target.checked)} />Include candidates' names</label>
    <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />Active</label>
    <div className="entry-actions">
      <button type="submit" disabled={!events.length}>{busy ? "Saving…" : "Save channel"}</button>
      <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
    </div>
  </fieldset>{error && <p role="alert" className="error">{error}</p>}</form>;
}

function ChannelEntry({ channel, catalog, onChanged }: { channel: ChatChannelRow; catalog: EventInfo[]; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  async function act(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true); setStatus("");
    try { setStatus(await run()); }
    catch (e) { setStatus(errorMessage(e, "Could not update the channel.")); }
    finally { setBusy(false); }
  }
  const described = (type: string) => catalog.find(info => info.type === type)?.description ?? type;

  return <details className="workflow-details">
    <summary>{channel.name} · {KIND_LABEL[channel.kind]} <StatusBadge value={channel.failed ? "failed" : channel.is_active ? "active" : "cancelled"} />
      {" "}· {channel.delivered} posted{channel.failed ? ` · ${channel.failed} failed` : ""}{channel.pending ? ` · ${channel.pending} waiting` : ""}
      {channel.last_delivery_at ? ` · last ${formatDateTime(channel.last_delivery_at)}` : ""}</summary>
    <p className="muted">Posts to {channel.url_hint}. {channel.include_names ? "Includes candidates' names." : "Leaves candidates' names out."}</p>
    <ul>{channel.events.map(type => <li key={type}>{described(type)}</li>)}</ul>
    {channel.last_error && <p className="error">Last problem: {channel.last_error}</p>}
    {editing
      ? <ChannelForm channel={channel} catalog={catalog} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); onChanged(); }} />
      : <div className="entry-actions">
        <button className="secondary" onClick={() => setEditing(true)}>Edit channel</button>
        <button className="secondary" disabled={busy || !channel.is_active} onClick={() => void act(async () => { await integrations.testChatChannel(channel.id); return "Test message queued. It should appear in the channel within a minute."; })}>Send a test message</button>
        {confirmRemove
          ? <><button disabled={busy} onClick={() => void act(async () => { await integrations.removeChatChannel(channel.id); onChanged(); return "Channel removed."; })}>Remove channel</button>
            <button className="secondary" onClick={() => setConfirmRemove(false)}>Keep it</button></>
          : <button className="secondary" onClick={() => setConfirmRemove(true)}>Remove…</button>}
      </div>}
    {status && <p role="status">{status}</p>}
  </details>;
}

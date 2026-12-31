import { request } from "./client";
import type { components } from "./schema";

export type ApiKeyRow = components["schemas"]["ApiKeyRow"];
export type IssuedApiKey = components["schemas"]["IssuedApiKey"];
export type NewApiKey = components["schemas"]["NewApiKey"];
export type WebhookRow = components["schemas"]["WebhookRow"];
export type WebhookWithSecret = components["schemas"]["WebhookWithSecret"];
export type WebhookFields = components["schemas"]["WebhookFields"];
export type DeliveryRow = components["schemas"]["DeliveryRow"];
export type EventInfo = components["schemas"]["EventInfo"];
export type ChatChannelRow = components["schemas"]["ChatChannelRow"];
export type ChatChannelFields = components["schemas"]["ChatChannelFields"];
export type IntegrationStatus = components["schemas"]["IntegrationStatus"];
export type CalendarSetup = components["schemas"]["CalendarSetup"];
export type CalendarProviderSetup = components["schemas"]["CalendarProviderSetup"];
export type CalendarProviderInput = components["schemas"]["CalendarProviderInput"];
export type EmailSetup = components["schemas"]["EmailSetup"];
export type EmailAccount = components["schemas"]["EmailAccount"];
export type EmailAccountInput = components["schemas"]["EmailAccountInput"];
export type EmailTestOutcome = components["schemas"]["EmailTestOutcome"];

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const integrations = {
  keys: () => request<ApiKeyRow[]>("/integrations/api-keys"),
  issueKey: (body: NewApiKey) => request<IssuedApiKey>("/integrations/api-keys", json("POST", body)),
  revokeKey: (id: string) => request<ApiKeyRow>(`/integrations/api-keys/${id}/revoke`, { method: "POST" }),
  events: () => request<EventInfo[]>("/integrations/events"),
  webhooks: () => request<WebhookRow[]>("/integrations/webhooks"),
  createWebhook: (body: WebhookFields) => request<WebhookWithSecret>("/integrations/webhooks", json("POST", body)),
  editWebhook: (id: string, body: WebhookFields) => request<WebhookRow>(`/integrations/webhooks/${id}`, json("PUT", body)),
  rotateSecret: (id: string) => request<WebhookWithSecret>(`/integrations/webhooks/${id}/rotate-secret`, { method: "POST" }),
  test: (id: string) => request<WebhookRow>(`/integrations/webhooks/${id}/test`, { method: "POST" }),
  deliveries: (id: string) => request<DeliveryRow[]>(`/integrations/webhooks/${id}/deliveries`),
  retry: (id: string) => request<DeliveryRow>(`/integrations/deliveries/${id}/retry`, { method: "POST" }),
  status: () => request<IntegrationStatus>("/integrations/status"),
  chatEvents: () => request<EventInfo[]>("/integrations/chat-events"),
  chatChannels: () => request<ChatChannelRow[]>("/integrations/chat-channels"),
  addChatChannel: (body: ChatChannelFields) => request<ChatChannelRow>("/integrations/chat-channels", json("POST", body)),
  editChatChannel: (id: string, body: ChatChannelFields) => request<ChatChannelRow>(`/integrations/chat-channels/${id}`, json("PUT", body)),
  removeChatChannel: (id: string) => request<void>(`/integrations/chat-channels/${id}`, { method: "DELETE" }),
  testChatChannel: (id: string) => request<ChatChannelRow>(`/integrations/chat-channels/${id}/test`, { method: "POST" }),
  calendarSetup: () => request<CalendarSetup>("/integrations/calendar"),
  saveCalendarProvider: (provider: CalendarProviderSetup["provider"], body: CalendarProviderInput) =>
    request<CalendarSetup>(`/integrations/calendar/${provider}`, json("PUT", body)),
  removeCalendarProvider: (provider: CalendarProviderSetup["provider"]) =>
    request<CalendarSetup>(`/integrations/calendar/${provider}`, { method: "DELETE" }),
  emailSetup: () => request<EmailSetup>("/integrations/email"),
  saveEmailAccount: (body: EmailAccountInput) => request<EmailSetup>("/integrations/email", json("PUT", body)),
  removeEmailAccount: () => request<EmailSetup>("/integrations/email", { method: "DELETE" }),
  sendTestEmail: () => request<EmailTestOutcome>("/integrations/email/test", { method: "POST" }),
  saveSiteAddress: (address: string) => request<EmailSetup>("/integrations/site-address", json("PUT", { address })),
};

/**
 * Talking to candidates, continued (migration 0097): when a message goes,
 * personal templates and snippets, quiet hours, the team inbox, and one email
 * to many people.
 */

import { request } from "./client";
import type { components } from "./schema";

export type SendTime = components["schemas"]["SendTime"];
export type MyTemplate = components["schemas"]["MyTemplate"];
export type MyTemplateRow = components["schemas"]["MyTemplateRow"];
export type Snippet = components["schemas"]["Snippet"];
export type SnippetRow = components["schemas"]["SnippetRow"];
export type Placeholder = components["schemas"]["Placeholder"];
export type MessageSettings = components["schemas"]["MessageSettings"];
export type MessageSettingsRow = components["schemas"]["MessageSettingsRow"];
export type InboxThread = components["schemas"]["InboxThread"];
export type InboxCounts = components["schemas"]["InboxCounts"];
export type BulkEmail = components["schemas"]["BulkEmail"];
export type BulkPreview = components["schemas"]["BulkPreview"];
export type BulkSent = components["schemas"]["BulkSent"];
export type InboxShow = "mine" | "waiting" | "all";

/** A template as the composer offers it: shared, or the caller's own. */
export interface ComposerTemplate {
  id: string;
  name: string;
  subject: string;
  body_md: string;
  kind: string;
  stage_kind: string | null;
  personal: boolean;
}

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const communicationApi = {
  sendTime: (candidateId: string) => request<SendTime>(`/candidates/${candidateId}/send-time`),
  cancel: (candidateId: string, messageId: string) =>
    request<unknown>(`/candidates/${candidateId}/messages/${messageId}/cancel`, { method: "POST" }),
  templates: () => request<ComposerTemplate[]>("/email-templates"),
  createTemplate: (body: MyTemplate) => request<MyTemplateRow>("/email-templates", json("POST", body)),
  changeTemplate: (id: string, body: MyTemplate) => request<MyTemplateRow>(`/email-templates/${id}`, json("PUT", body)),
  deleteTemplate: (id: string) => request<void>(`/email-templates/${id}`, { method: "DELETE" }),
  snippets: () => request<SnippetRow[]>("/email-snippets"),
  createSnippet: (body: Snippet) => request<SnippetRow>("/email-snippets", json("POST", body)),
  changeSnippet: (id: string, body: Snippet) => request<SnippetRow>(`/email-snippets/${id}`, json("PUT", body)),
  deleteSnippet: (id: string) => request<void>(`/email-snippets/${id}`, { method: "DELETE" }),
  placeholders: () => request<Placeholder[]>("/email-placeholders"),
  settings: () => request<MessageSettingsRow>("/settings/messaging"),
  saveSettings: (body: MessageSettings) => request<MessageSettingsRow>("/settings/messaging", json("PUT", body)),
  inbox: (show: InboxShow) => request<InboxThread[]>(`/inbox?show=${show}`),
  inboxCount: () => request<InboxCounts>("/inbox/count"),
  handled: (conversationId: string, handled: boolean) =>
    request<InboxThread>(`/inbox/${conversationId}/handled`, json("POST", { handled })),
  assign: (conversationId: string, userId: string | null) =>
    request<InboxThread>(`/inbox/${conversationId}/assignee`, json("PUT", { user_id: userId })),
  bulkPreview: (body: BulkEmail) => request<BulkPreview>("/messages/bulk/preview", json("POST", body)),
  bulkSend: (body: BulkEmail) => request<BulkSent>("/messages/bulk", json("POST", body)),
};

/** "Tue 08:00" in a timezone, for saying when a message will go. */
export function theirTime(iso: string, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone }).format(new Date(iso));
  } catch {
    return new Date(iso).toLocaleString();
  }
}

/** Templates in the order the composer offers them: this stage's, the caller's own, then shared. */
export function orderedTemplates(templates: ComposerTemplate[], stageKind: string | null | undefined): ComposerTemplate[] {
  const rank = (t: ComposerTemplate) => (stageKind && t.stage_kind === stageKind ? 0 : t.personal ? 1 : 2);
  return [...templates].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

// Email templates are written with {{placeholders}}; a message a person sends from
// a template must say who and what, never the braces. Unknown ones are left as
// written, so a mistake shows before it is sent, and the server refuses to send
// any that remain (migration 0097).
export type TemplateFacts = {
  candidate_first_name?: string;
  candidate_name?: string;
  job_title?: string;
  organization_name?: string;
  sender_name?: string;
  sender_first_name?: string;
};

export function fillTemplate(text: string, facts: TemplateFacts): string {
  return text.replace(/\{\{\s*(\w+)\s*\}\}/g, (whole, key: string) => facts[key as keyof TemplateFacts] || whole);
}

/** Placeholders still in the text, each once, in the order they appear. */
export function unfilledPlaceholders(...texts: string[]): string[] {
  const found: string[] = [];
  for (const text of texts) {
    for (const match of text.matchAll(/\{\{\s*([^}]*?)\s*\}\}/g)) {
      if (!found.includes(match[1]!)) found.push(match[1]!);
    }
  }
  return found;
}

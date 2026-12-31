/**
 * The formatting a job posting can carry, and how it is shown.
 *
 * A small, fixed subset of Markdown, so recruiters get headings, emphasis,
 * lists and links without anything that could run as code:
 *
 *   # Large heading      ## Medium heading      ### Small heading
 *   **bold**   *italic*   [link text](https://example.com)   (no _underscore_ italics)
 *   - bullet point       1. numbered point
 *
 * Blank lines separate paragraphs; a single line break is kept as one.
 * Everything is built from React elements, never HTML strings. The server
 * renders the same subset for Google for Jobs (src/ats/core/job_posting.py),
 * so the page and the search listing say the same thing.
 */

import { Fragment, type ReactNode } from "react";

export type Block =
  | { kind: "heading"; level: 1 | 2 | 3; text: string }
  | { kind: "paragraph"; lines: string[] }
  | { kind: "bullets" | "numbers"; items: string[] };

/** Split text into headings, paragraphs and lists. */
export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let list: { kind: "bullets" | "numbers"; items: string[] } | null = null;
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", lines: paragraph });
    if (list) blocks.push(list);
    paragraph = [];
    list = null;
  };
  for (const raw of text.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trim();
    if (!line) { flush(); continue; }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    const bullet = /^[-*•]\s+(.*)$/.exec(line);
    const number = /^\d{1,3}[.)]\s+(.*)$/.exec(line);
    if (heading) {
      flush();
      blocks.push({ kind: "heading", level: heading[1]!.length as 1 | 2 | 3, text: heading[2]! });
    } else if (bullet || number) {
      const kind = bullet ? "bullets" : "numbers";
      if (paragraph.length || (list && list.kind !== kind)) flush();
      list ??= { kind, items: [] };
      list.items.push((bullet ?? number)![1]!);
    } else {
      if (list) flush();
      paragraph.push(line);
    }
  }
  flush();
  return blocks;
}

/** Only web and email links; anything else stays as plain text. */
export function safeHref(url: string): string | null {
  return /^(https?:\/\/|mailto:)\S+$/i.test(url) ? url : null;
}

// Underscores are left alone: they appear in email addresses and names far more
// often than anyone means italics.
const INLINE = /\*\*(.+?)\*\*|\*(.+?)\*|\[([^\]]+)\]\(([^)\s]+)\)/g;

/** Bold, italic and links within a line. */
export function Inline({ text }: { text: string }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index ?? 0;
    if (at > last) parts.push(text.slice(last, at));
    const [whole, bold, italic, label, url] = match;
    const key = parts.length;
    if (bold !== undefined) parts.push(<strong key={key}><Inline text={bold} /></strong>);
    else if (italic !== undefined) parts.push(<em key={key}><Inline text={italic} /></em>);
    else {
      const href = safeHref(url!);
      parts.push(href ? <a key={key} href={href} target="_blank" rel="noopener noreferrer nofollow">{label}</a> : whole);
    }
    last = at + whole.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
}

/** Formatted posting text. The page title is the h1, so headings start at h2. */
export function FormattedText({ text, className = "job-body" }: { text: string; className?: string }) {
  return (
    <div className={className}>
      {parseBlocks(text).map((block, index) => {
        if (block.kind === "heading") {
          const Tag = (["h2", "h3", "h4"] as const)[block.level - 1]!;
          return <Tag key={index} className={`format-h${block.level}`}><Inline text={block.text} /></Tag>;
        }
        if (block.kind === "paragraph") {
          return <p key={index}>{block.lines.map((line, i) => <Fragment key={i}>{i > 0 && <br />}<Inline text={line} /></Fragment>)}</p>;
        }
        const List = block.kind === "bullets" ? "ul" : "ol";
        return <List key={index}>{block.items.map((item, i) => <li key={i}><Inline text={item} /></li>)}</List>;
      })}
    </div>
  );
}

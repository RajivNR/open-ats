// Builds the docs site's guide pages from the repository's own docs, so there
// is one source for each fact: docs/product-integrations.md and
// docs/deployment.md stay what engineers edit, and this splits them into
// pages, one topic each, before every dev and build run.
//
// Output goes to src/content/docs/from-repo/ (ignored by git). Each page sets
// its own `slug`, so the folder name never shows in a URL. Links between the
// original sections are rewritten to the page each section landed on.
//
//   node scripts/import-docs.mjs

import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repo = join(here, "..", "..");
const out = join(here, "..", "src", "content", "docs", "from-repo");

const sources = {
  guide: readFileSync(join(repo, "docs", "product-integrations.md"), "utf8"),
  deploy: readFileSync(join(repo, "docs", "deployment.md"), "utf8"),
  beta: readFileSync(join(repo, "docs", "beta-release.md"), "utf8"),
};

// Which sections make up each page, in order. A section is named by its
// "## " heading in the source file.
const pages = [
  // Product
  { slug: "product/jobs", title: "Jobs and requisitions", description: "Approvals, copies, templates, job health and closing a job, and the questions an application asks.", from: "guide",
    sections: ["Requisition approvals", "Duplicating a job", "Job health, closing and templates", "Application questions"] },
  { slug: "product/candidates", title: "Candidates", description: "Profiles, CV parsing, activity, duplicates, saved searches, rediscovery, tags and notes.", from: "guide",
    sections: ["Candidate review workspace", "Candidate activity, duplicates, saved searches and rediscovery", "CV reparsing", "Candidate tags", "Notes and mentions"] },
  { slug: "product/importing", title: "Moving from another system", description: "Bringing candidates and their CVs over from Greenhouse, Lever, Ashby or Workable.", from: "guide",
    sections: ["Importing from another system"] },
  { slug: "product/interviews", title: "Interviews and scheduling", description: "Scorecards, invitations, self-scheduling, calendars, question banks, debriefs and interviewer pools.", from: "guide",
    sections: ["Interview scorecards and calendar files", "Interview question bank", "Debriefs, candidate prep, interviewer load and interview days", "Interviewer pools and training"] },
  { slug: "product/interview-recordings", title: "Interview recordings and transcripts", description: "Recording interviews with consent, how long recordings are kept, and written transcripts.", from: "guide",
    sections: ["Interview recordings"] },
  { slug: "product/offers", title: "Offers and signatures", description: "Approval chains, offer letters, signing and countersigning, references and new starters.", from: "guide",
    sections: ["Offer approval chains, negotiation and new starters", "Offer letters and signing", "Assignments: take-home tasks and timed tests", "Reference checks"] },
  { slug: "product/candidate-portal", title: "Candidate portal", description: "What candidates can do and see, where they stand, and job alerts.", from: "guide",
    sections: ["Candidate portal", "Job alerts, where candidates stand, and careers site analytics"] },
  { slug: "product/careers-site", title: "Careers site and job boards", description: "Designing the careers site, Google for Jobs, Indeed and LinkedIn feeds, and where applicants come from.", from: "guide",
    sections: ["Careers site design", "Google for Jobs", "Job board feeds and where applicants come from"] },
  { slug: "product/communication", title: "Inbox and email", description: "The team inbox, bulk email, sending later, templates, outreach and the experience survey.", from: "guide",
    sections: ["Team inbox, bulk email, sending later and templates", "Outreach sequences", "Candidate experience survey"] },
  { slug: "product/referrals", title: "Employee referrals", description: "Referring someone, what the referrer is told, and what the hiring team sees.", from: "guide",
    sections: ["Employee referrals"] },
  { slug: "product/agencies", title: "Recruitment agencies", description: "Outside recruiters putting people forward in a portal of their own, the roles they are given, and what the team sees.", from: "guide",
    sections: ["Recruitment agencies"] },
  { slug: "product/automation", title: "Follow-up automation", description: "Rules that send emails and create tasks, and never make a hiring decision.", from: "guide",
    sections: ["Follow-up automation"] },
  { slug: "product/reports", title: "Reports and planning", description: "The hiring plan and forecast, team activity and the weekly summary email.", from: "guide",
    sections: ["Hiring plan, team activity and the weekly summary"] },
  { slug: "product/ai", title: "AI under human oversight", description: "The AI register, human review, question drafting and panel feedback summaries.", from: "guide",
    sections: ["Choosing the AI provider", "AI register and human review", "Drafting interview questions with a model", "Panel feedback summaries", "AI help with writing"] },
  // Integrations
  { slug: "integrations/email", title: "Email", description: "Setting up sending, what openATS sends and when, and reading candidates' replies.", from: "guide",
    sections: ["Email: what it needs, and what is sent", "Incoming candidate replies over IMAP"] },
  { slug: "integrations/text-messages", title: "SMS and WhatsApp", description: "Texting candidates who agreed, through Twilio or Meta, and reading their replies.", from: "guide",
    sections: ["Text messages: SMS and WhatsApp"] },
  { slug: "integrations/slack-and-teams", title: "Slack, Teams, Discord and Telegram", description: "Posting hiring updates to your team's channels, and keeping candidates' names out of them.", from: "guide",
    sections: ["Slack and Microsoft Teams"] },
  { slug: "integrations/sso", title: "Single sign-on and SCIM", description: "Signing in with Google or Microsoft, SAML single sign-on for your team, and SCIM provisioning from your identity provider.", from: "guide",
    sections: ["Signing in with Google or Microsoft", "SAML single sign-on", "SCIM provisioning"] },
  // Security
  { slug: "security/two-factor", title: "Two-factor sign-in and passkeys", description: "Authenticator apps, recovery codes, passkeys, and requiring two-factor for everyone.", from: "guide",
    sections: ["Two-factor sign-in", "Passkeys", "Access: networks, email domains and sign-in alerts", "Custom roles and department or location scopes"] },
  { slug: "security/privacy", title: "Privacy, retention and consent", description: "Data requests and their deadlines, retention periods, consent and erasure.", from: "guide",
    sections: ["Privacy requests, retention and consent", "Custom fields", "Blind review", "Equal opportunity survey and diversity report"] },
  { slug: "security/data-protection", title: "Stored secrets and uploads", description: "How saved passwords and tokens are encrypted, and how uploads are checked for viruses.", from: "guide",
    sections: ["Keys for stored secrets", "Virus checking of uploads"] },
  // Developers
  { slug: "developers/api-keys-and-webhooks", title: "API keys and webhooks", description: "Scoped API keys, what they can reach, and signed webhooks.", from: "guide",
    sections: ["API keys and webhooks", "Live updates", "Connect AI agents (MCP)"] },
  // Self-hosting
  { slug: "self-hosting/beta-checklist", title: "Beta release checklist", description: "Release gates, operator acceptance and known limitations for a self-hosted Docker beta.", from: "beta", intro: true,
    sections: ["Release gates", "Before publishing", "Before accepting applications", "Upgrade compatibility", "Current limitations"] },
  { slug: "self-hosting/install", title: "Install on a server", description: "What you need, and installing openATS with Docker Compose, PostgreSQL, ClamAV and Caddy.", from: "deploy",
    intro: true, sections: ["What you need", "Install"] },
  { slug: "self-hosting/backups", title: "Backups and restoring", description: "Nightly backups, what they hold, and putting an installation back to one.", from: "deploy",
    sections: ["Backups", "Restoring"] },
  { slug: "self-hosting/upgrading", title: "Upgrading", description: "Upgrading an installation, and the notes for each release.", from: "deploy",
    sections: ["Upgrading"], then: { from: "guide", sections: ["Upgrading an installation"] } },
  { slug: "self-hosting/options", title: "Other ways to run it", description: "Your own reverse proxy, a managed database, S3 for documents, a separate worker.", from: "deploy",
    sections: ["Cloud hosts", "A public demo", "Running it differently"] },
  { slug: "self-hosting/capacity", title: "Capacity and limits", description: "Search and report capacity settings, and what is not covered yet.", from: "deploy",
    sections: ["Capacity settings", "What this does not cover yet"], then: { from: "guide", sections: ["Verification boundary"] } },
  { slug: "self-hosting/logs-and-errors", title: "Logs and error reports", description: "What openATS logs, following one request by its id, and optional error reports that leave people's data out.", from: "deploy",
    sections: ["Logs and error reports"] },
];

/** Split a markdown file into its "## " sections, plus what comes before them. */
function split(text) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const sections = new Map();
  let name = "";
  let body = [];
  const flush = () => sections.set(name, body.join("\n").trim());
  for (const line of lines) {
    const heading = /^## (.+)$/.exec(line);
    if (heading) {
      flush();
      name = heading[1].trim();
      body = [];
    } else {
      body.push(line);
    }
  }
  flush();
  return sections;
}

// The same slugs Astro gives headings (github-slugger), so anchors keep working.
const slugify = (heading) =>
  heading
    .toLowerCase()
    .trim()
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .replace(/\s/g, "-");

const parsed = Object.fromEntries(Object.entries(sources).map(([name, text]) => [name, split(text)]));

// Every heading's anchor, mapped to the page it ends up on.
const anchorPage = Object.fromEntries(Object.keys(sources).map(name => [name, new Map()]));
for (const page of pages) {
  const parts = [{ from: page.from, sections: page.sections }, ...(page.then ? [page.then] : [])];
  for (const part of parts) {
    for (const section of part.sections) {
      const body = parsed[part.from].get(section);
      if (body === undefined) throw new Error(`No section "${section}" in ${part.from}`);
      anchorPage[part.from].set(slugify(section), page.slug);
      for (const match of body.matchAll(/^#{3,6} (.+)$/gm)) anchorPage[part.from].set(slugify(match[1]), page.slug);
    }
  }
}
// Sections nobody placed would vanish from the site: fail instead.
for (const [from, sections] of Object.entries(parsed)) {
  for (const name of sections.keys()) {
    if (name && !anchorPage[from].has(slugify(name))) throw new Error(`Section "${name}" in ${from} is on no page`);
  }
}

function rewriteLinks(text, from) {
  return text.replace(/\]\(([^)\s]+)\)/g, (whole, target) => {
    const [file, anchor] = target.split("#");
    let source = null;
    if (file === "") source = from;
    else if (/(^|\/)product-integrations\.md$/.test(file)) source = "guide";
    else if (/(^|\/)deployment\.md$/.test(file)) source = "deploy";
    else if (/(^|\/)beta-release\.md$/.test(file)) source = "beta";
    if (source) {
      if (!anchor) return `](/docs/${source === "deploy" ? "self-hosting/install" : source === "beta" ? "self-hosting/beta-checklist" : "product/overview"}/)`;
      const page = anchorPage[source].get(anchor);
      if (!page) throw new Error(`Link to #${anchor} (${from}) has no page`);
      return `](/docs/${page}/#${anchor})`;
    }
    if (/(^|\/)README\.md/.test(file)) return "](/docs/quickstart/)";
    // Engineering notes that stay in the repository: keep the words, drop the link.
    if (/\.md$/.test(file) || file.startsWith("adr/") || file.startsWith("../")) return "](#__unlink__)";
    return whole;
  }).replace(/\[([^\]]+)\]\(#__unlink__\)/g, "$1");
}

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

for (const page of pages) {
  const parts = [{ from: page.from, sections: page.sections }, ...(page.then ? [page.then] : [])];
  const blocks = [];
  if (page.intro) {
    const intro = parsed[page.from].get("").replace(/^# .+\n/, "").trim();
    if (intro) blocks.push(rewriteLinks(intro, page.from));
  }
  for (const part of parts) {
    for (const section of part.sections) {
      blocks.push(`## ${section}\n\n${rewriteLinks(parsed[part.from].get(section), part.from)}`);
    }
  }
  const frontmatter = [
    "---",
    `title: ${JSON.stringify(page.title)}`,
    `description: ${JSON.stringify(page.description)}`,
    `slug: ${page.slug}`,
    "editUrl: false",
    "---",
    "",
    "<!-- Generated by scripts/import-docs.mjs from the repository's docs/. Edit those files instead. -->",
    "",
  ].join("\n");
  const file = join(out, page.slug.replace(/\//g, "--") + ".md");
  writeFileSync(file, frontmatter + blocks.join("\n\n") + "\n");
}
console.log(`Imported ${pages.length} pages from docs/.`);

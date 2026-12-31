/**
 * Connect an AI assistant: openATS is an MCP server at /api/mcp, so Claude,
 * Cursor or VS Code can answer questions such as "who still owes feedback?"
 * from the team's own data. This makes a read-only key and shows the setup for
 * each tool, ready to paste. A read-only key is offered only the tools that
 * read, and the API refuses it anything else; decisions stay in openATS.
 */

import { useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { integrations } from "../api/integrations";

type Client = "claude-code" | "claude-desktop" | "cursor" | "vscode";

const CLIENTS: { id: Client; label: string; where: string }[] = [
  { id: "claude-code", label: "Claude Code", where: "Run this in a terminal." },
  { id: "claude-desktop", label: "Claude Desktop", where: "Add this to claude_desktop_config.json (Settings → Developer → Edit config), then restart Claude. It needs Node.js." },
  { id: "cursor", label: "Cursor", where: "Add this to ~/.cursor/mcp.json." },
  { id: "vscode", label: "VS Code", where: "Add this to .vscode/mcp.json in your project, or to your user MCP configuration." },
];

const QUESTIONS = [
  "Who still owes feedback, and for whom?",
  "What’s waiting on me today?",
  "How is the backend engineer job going?",
  "Which offers are waiting for my approval?",
  "Summarize last week’s hiring.",
];

export function setupText(client: Client, url: string, key: string): string {
  const header = `Bearer ${key}`;
  if (client === "claude-code") {
    return `claude mcp add --transport http openats ${url} --header "Authorization: ${header}"`;
  }
  if (client === "claude-desktop") {
    return JSON.stringify({ mcpServers: { openats: {
      command: "npx", args: ["-y", "mcp-remote", url, "--header", "Authorization:${OPENATS_AUTH}"],
      env: { OPENATS_AUTH: header },
    } } }, null, 2);
  }
  if (client === "cursor") {
    return JSON.stringify({ mcpServers: { openats: { url, headers: { Authorization: header } } } }, null, 2);
  }
  return JSON.stringify({ servers: { openats: { type: "http", url, headers: { Authorization: header } } } }, null, 2);
}

export function AiAssistants({ origin = window.location.origin }: { origin?: string }) {
  const url = `${origin}/api/mcp`;
  const [client, setClient] = useState<Client>("claude-code");
  const [key, setKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const chosen = CLIENTS.find(item => item.id === client)!;
  const text = setupText(client, url, key ?? "YOUR_KEY");

  async function makeKey() {
    setBusy(true);
    setError("");
    try {
      const issued = await integrations.issueKey({ name: "AI assistant", access: "read_only", expires_in_days: null });
      setKey(issued.token);
    } catch (caught) {
      setError(errorMessage(caught, "Could not make a key."));
    } finally {
      setBusy(false);
    }
  }

  function copy() {
    void navigator.clipboard?.writeText(text)
      .then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })
      .catch(() => undefined);
  }

  return <section className="card notes-card" aria-label="Connect an AI assistant">
    <h2>Connect an AI assistant</h2>
    <p>Ask Claude, Cursor or VS Code about your hiring in plain words, and get answers from openATS. For example:</p>
    <ul className="ai-questions">{QUESTIONS.map(question => <li key={question}>{question}</li>)}</ul>
    <p>The assistant uses a read-only key. It reads what you can see in openATS and nothing more, and it cannot move, reject, hire, approve or message anyone.</p>

    <h3>1. Make a key</h3>
    {key
      ? <div role="status">
          <p><strong>Your key is in the setup below.</strong> Copy it now: it won’t be shown again.</p>
        </div>
      : <p><button type="button" onClick={makeKey} disabled={busy}>{busy ? "Making a key…" : "Make a read-only key"}</button>{" "}
          <span className="muted">Or use a key you already have.</span></p>}
    {error && <p role="alert" className="error">{error}</p>}

    <h3>2. Add openATS to your assistant</h3>
    <div className="segmented" role="group" aria-label="Your assistant">
      {CLIENTS.map(item => <button key={item.id} type="button" className={item.id === client ? "active" : ""}
        aria-pressed={item.id === client} onClick={() => { setClient(item.id); setCopied(false); }}>{item.label}</button>)}
    </div>
    <p className="muted">{chosen.where}{!key && " Put your key where it says YOUR_KEY."}</p>
    <pre className="ai-setup"><code>{text}</code></pre>
    <p><button type="button" className="secondary" onClick={copy}>{copied ? "Copied" : "Copy"}</button></p>

    <p className="muted">Turn the assistant off by revoking its key under <Link to="/integrations/api">API keys and webhooks</Link>.</p>
  </section>;
}

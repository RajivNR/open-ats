import { useRef, useState } from "react";
import { Link } from "react-router";
import { workflows, type ImportResult } from "../api/workflows";
import { errorMessage } from "../api/client";
import { Icon } from "../components/ui";
import { SourceImport } from "../components/SourceImport";
import { useAuth } from "../auth";

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "Preview: 2 ready, 1 duplicate" before importing; what happened after. */
export function importSummary(result: ImportResult): string {
  const of = (status: string) => result.rows.filter(r => r.status === status).length;
  const parts = [
    result.dry_run ? `${of("ready")} ready to import` : `${of("imported")} imported`,
    of("duplicate") ? count(of("duplicate"), "duplicate") + " skipped" : "",
    of("invalid") ? count(of("invalid"), "row") + " with a problem" : "",
  ].filter(Boolean);
  return `${result.dry_run ? "Preview" : "Import complete"}: ${parts.join(", ")}.`;
}

export function ImportCandidates() {
  const { identity } = useAuth();
  const admin = !!identity && ["owner", "admin"].includes(identity.role);
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const guard = useRef(false);
  async function run(dryRun: boolean) {
    if (!file || guard.current) return;
    guard.current = true; setBusy(true); setError("");
    try { setResult(await workflows.import(file, dryRun)); }
    catch (e) { setError(errorMessage(e, "Import failed.")); }
    finally { guard.current = false; setBusy(false); }
  }
  const ready = result?.rows.filter(r => r.status === "ready").length ?? 0;
  return <div className="page"><Link className="back-link" to="/candidates"><Icon name="back" size={16}/>Candidates</Link><h1>Import candidates</h1>
    <p>Upload a UTF-8 CSV with first_name, last_name and email columns. You can add phone, headline, current_title, current_company, city, region, country_code and linkedin_url. Up to 1,000 rows per file.</p>
    <p>Preview checks each row. Duplicate addresses are skipped; invalid rows are shown with a reason.</p>
    <label>Candidate CSV<input disabled={busy} type="file" accept=".csv,text/csv" onChange={e => {
      setFile(e.target.files?.[0] ?? null); setResult(null); setError("");
    }} /></label>
    <div className="workflow-toolbar"><button disabled={busy || !file} onClick={() => void run(true)}>Preview import</button>
      {result?.dry_run && <button disabled={busy || !ready} onClick={() => void run(false)}>Import {count(ready, "candidate")}</button>}</div>
    {busy && <p role="status">Processing…</p>}{error && <p className="error" role="alert">{error}</p>}
    {result && <><p role="status">{importSummary(result)}</p>
      <div className="table-scroll"><table><thead><tr><th>Row</th><th>Email</th><th>Result</th><th>Details</th></tr></thead><tbody>
        {result.rows.map(row => <tr key={row.row}><td>{row.row}</td><td>{row.email}</td><td>{row.status}</td><td>
          {row.candidate_id ? <Link to={`/candidates/${row.candidate_id}`}>Open candidate</Link> : row.message}
        </td></tr>)}
      </tbody></table></div></>}
    {admin && <SourceImport />}
  </div>;
}

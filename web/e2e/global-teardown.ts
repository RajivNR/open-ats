import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { e2eSettings } from "./settings.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const postgresBin = process.env.E2E_POSTGRES_BIN
  ?? join(root, ".tools", "postgres", "pgsql", "bin");
const dataDirectory = join(root, ".runtime", "e2e-postgres");

function executable(name: string): string {
  return join(postgresBin, process.platform === "win32" ? `${name}.exe` : name);
}

function run(name: string, args: string[]) {
  execFileSync(executable(name), args, { stdio: "inherit" });
}

export default async function globalTeardown() {
  const settings = e2eSettings();
  // An external database belongs to whoever provided it.
  if (!settings.managesCluster || !existsSync(join(dataDirectory, "PG_VERSION"))) return;
  const port = String(settings.clusterPort);
  run("dropdb", ["--if-exists", "--force", "-h", "127.0.0.1", "-p", port, "-U", "postgres", "ats_e2e"]);
  run("pg_ctl", ["-D", dataDirectory, "-w", "stop"]);
}

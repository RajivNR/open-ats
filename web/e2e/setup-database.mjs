import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { e2eSettings } from "./settings.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const settings = e2eSettings();
const python = process.env.E2E_PYTHON
  ?? join(root, ".venv", process.platform === "win32" ? "Scripts" : "bin", process.platform === "win32" ? "python.exe" : "python");

function run(command, args, options = {}) {
  execFileSync(command, args, { cwd: options.cwd, env: { ...process.env, ...options.env }, stdio: "inherit" });
}

function prepare() {
  rmSync(join(root, ".runtime", "e2e-storage"), { recursive: true, force: true });
  run(python, ["db/migrate.py"], { cwd: root, env: { DATABASE_URL: settings.databaseUrl } });
  run(python, ["db/seed_dev.py"], { cwd: root, env: { DATABASE_URL: settings.databaseUrl } });
}

// A bare command name such as "python" is resolved on PATH when it runs.
if ((python.includes("/") || python.includes("\\")) && !existsSync(python)) {
  throw new Error(`Python was not found at ${python}. Set E2E_PYTHON.`);
}

if (!settings.managesCluster) {
  // CI and anyone with their own server: the database must exist and be empty.
  prepare();
} else {
  const dataDirectory = join(root, ".runtime", "e2e-postgres");
  const postgresBin = process.env.E2E_POSTGRES_BIN ?? join(root, ".tools", "postgres", "pgsql", "bin");
  const executable = name => join(postgresBin, process.platform === "win32" ? `${name}.exe` : name);
  const postgres = args => run(executable(args[0]), args.slice(1));
  const port = String(settings.clusterPort);

  if (!existsSync(executable("initdb"))) {
    throw new Error(`PostgreSQL binaries were not found at ${postgresBin}. Set E2E_POSTGRES_BIN, or E2E_DATABASE_URL to use an existing server.`);
  }
  if (!existsSync(join(dataDirectory, "PG_VERSION"))) {
    mkdirSync(dataDirectory, { recursive: true });
    postgres(["initdb", "-D", dataDirectory, "-U", "postgres", "-A", "trust", "--encoding", "UTF8"]);
  }
  const running = spawnSync(executable("pg_ctl"), ["-D", dataDirectory, "status"]).status === 0;
  if (!running) postgres(["pg_ctl", "-D", dataDirectory, "-o", `-p ${port}`, "-w", "start"]);
  try {
    postgres(["dropdb", "--if-exists", "--force", "-h", "127.0.0.1", "-p", port, "-U", "postgres", "ats_e2e"]);
    postgres(["createdb", "-h", "127.0.0.1", "-p", port, "-U", "postgres", "ats_e2e"]);
    prepare();
  } catch (error) {
    if (!running) postgres(["pg_ctl", "-D", dataDirectory, "-w", "stop"]);
    throw error;
  }
}

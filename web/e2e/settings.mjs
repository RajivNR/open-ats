// One place for the browser-test environment, shared by the Playwright config,
// database setup and teardown so the three cannot disagree about a port.

export function e2eSettings(env = process.env) {
  const apiPort = Number(env.E2E_API_PORT ?? 18000);
  const webPort = Number(env.E2E_WEB_PORT ?? 15173);
  const clusterPort = Number(env.E2E_POSTGRES_PORT ?? 55432);
  const external = env.E2E_DATABASE_URL;
  const production = env.E2E_PRODUCTION === "1";
  return {
    production,
    apiPort,
    webPort,
    clusterPort,
    apiUrl: `http://127.0.0.1:${apiPort}`,
    webUrl: `http://127.0.0.1:${production ? apiPort : webPort}`,
    // An external database is used as given and never dropped; the local
    // cluster's database is recreated for every run and removed afterwards.
    managesCluster: !external,
    databaseUrl: external ?? `postgresql://postgres@127.0.0.1:${clusterPort}/ats_e2e`,
  };
}

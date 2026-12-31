# openATS on cloud hosts

Four ways to run openATS without preparing a server by hand. Each runs the same
Docker image as `deploy/compose.yml`, with its own PostgreSQL that openATS fully
controls.

| Host | File | Database | Virus check | Backups |
|---|---|---|---|---|
| Any Ubuntu server (DigitalOcean, Hetzner, Lightsail, Linode, Vultr) | `cloud-init.yaml` | PostgreSQL container | ClamAV container | `deploy/ats backup` |
| Render | `render.yaml` (repository root) | private service with a disk | ClamAV private service | disk snapshots |
| Railway | `railway.json` | Railway PostgreSQL | optional ClamAV service | Railway volume backups |
| Fly.io | `fly.toml` | Fly Postgres | off unless added | Fly volume snapshots |

The whole Compose stack on a server of your own (`cloud-init.yaml`) is the
recommended route: it includes Caddy for HTTPS, ClamAV, and the tested backup,
restore and upgrade commands. The platform templates trade those for not
looking after a server.

**On first start**, if `ATS_OWNER_EMAIL` and `ATS_OWNER_PASSWORD` are set and
the database has no organization yet, openATS creates one (`ATS_ORG_NAME`,
`ATS_ORG_SLUG`) with that owner (`ATS_OWNER_NAME`). It does nothing once any
organization exists. Delete `ATS_OWNER_PASSWORD` from the host's settings after
you have signed in.

**The public address** is read from the host when `PUBLIC_BASE_URL` is not set:
`RENDER_EXTERNAL_URL` on Render, `RAILWAY_PUBLIC_DOMAIN` on Railway and
`<app>.fly.dev` on Fly.io. Set `PUBLIC_BASE_URL` yourself when you add your own
domain, because every emailed link is built on it.

**Why not the host's managed PostgreSQL?** openATS keeps each organization's data
apart with row-level security, and its database functions need a login that
bypasses it, as the `postgres` image's own user does. Managed databases whose
admin login is not a superuser have not been tested, so these templates do not
use them. Railway's and Fly.io's PostgreSQL run the standard image with its
superuser, which is what openATS needs.

## Any Ubuntu server: cloud-init

1. Point your domain's DNS at the server's address (create the server first
   with a reserved IP if your host offers one).
2. Create an Ubuntu 22.04 or 24.04 server with at least 4 GB of memory, and
   paste `cloud-init.yaml` as *user data*, with the values at the top filled in.
3. Wait about ten minutes, then open `https://<your domain>` and sign in.
   Progress is in `/var/log/ats-install.log`; the values file is deleted when
   the install finishes.

Afterwards it is an ordinary Compose install in `/opt/ats`: `deploy/ats status`,
`deploy/ats backup`, `deploy/ats upgrade`. See `docs/deployment.md`.

## Render

1. Fork the repository, then in Render choose **New → Blueprint** and pick the
   fork. Render reads `render.yaml` and creates three services: `ats`,
   `ats-db` and `ats-clamav`.
2. Fill in the five first-start values when Render asks for them.
3. When `ats` is live, open its `onrender.com` address and sign in. Add your
   own domain under the service's settings, then set `PUBLIC_BASE_URL` to it.

The Blueprint uses Render's Standard plan for each service; ClamAV needs about
3 GB of memory. To save money while trying it out, drop the `ats-clamav`
service, set `VIRUS_SCAN` to `off` and remove `CLAMAV_HOST`; recruiters then
open uploads unchecked.

## Railway

1. Create a project with a **PostgreSQL** service, then add a service from your
   fork of the repository. In its settings set **Config file path** to
   `deploy/cloud/railway.json`.
2. Give the openATS service a volume mounted at `/data`, and these variables:
   `DATABASE_URL` = `${{Postgres.DATABASE_URL}}`, `FORWARDED_ALLOW_IPS` = `*`,
   `VIRUS_SCAN` = `off`, and the five first-start values.
3. Generate a public domain under **Networking**, then sign in there.

For the virus check, add a service from the `clamav/clamav:stable` image with
at least 3 GB of memory, then set `VIRUS_SCAN` = `clamav` and `CLAMAV_HOST` to
its private host name (`${{ClamAV.RAILWAY_PRIVATE_DOMAIN}}`).

## Fly.io

From the repository root, with `flyctl` signed in:

```sh
fly apps create my-ats                     # then set app = "my-ats" in deploy/cloud/fly.toml
fly postgres create --name my-ats-db       # note the postgres password it prints
fly volumes create ats_data --app my-ats --size 10
fly secrets set --app my-ats \
  DATABASE_URL='postgres://postgres:<password>@my-ats-db.flycast:5432/postgres?sslmode=disable' \
  ATS_ORG_NAME='My company' ATS_ORG_SLUG=my-company ATS_OWNER_NAME='Your name' \
  ATS_OWNER_EMAIL=you@example.com ATS_OWNER_PASSWORD='at least twelve characters'
fly deploy --config deploy/cloud/fly.toml --dockerfile Dockerfile
```

Then open `https://my-ats.fly.dev`. Once signed in, run
`fly secrets unset ATS_OWNER_PASSWORD --app my-ats`. For the virus check, run
ClamAV as a second Fly app on the private network and set `VIRUS_SCAN=clamav`
and `CLAMAV_HOST=<that app>.flycast`.

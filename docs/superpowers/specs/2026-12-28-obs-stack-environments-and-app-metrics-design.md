# Monitoring stack: selectable environments and metrics of other applications

Status: implementation
Follow-ups: [a separate Prometheus for applications](2026-12-30-obs-apps-prometheus-design.md), [shared alerting](2026-12-31-shared-alerting-design.md)
Plan: [monitoring stack plan](../plans/2026-12-28-obs-stack.md)
Originates from: [observability](2026-11-19-observability/2026-11-19-observability-design.md), [issue #330](https://github.com/wtain/memes/issues/330)

## Intent

`memes-obs` is built but not running on the VPS. It could not start unless all three environments existed, and it has no way
to scrape the other applications behind the shared Caddy (`deploy/prod/edge/APPS.md`). The owner wants it deployed.

## Goals

- The stack starts with any subset of `metal`, `general`, `it`; only the selected environments are scrape targets.
- An application from another repository gets its metrics scraped by adding one small file on the server, without a change
  to this repository and without restarting Prometheus.
- Applications cannot read Prometheus, nor use the relay described below.
- Grafana runs on the workstation; the owner has exact commands for the VPS steps.

## Non-goals

- Dashboards or alerts for other applications (Explore only); alerts and uptime checks are #146.
- A password on Prometheus, or isolating the memes containers from it (unchanged, see `docs/observability.md`).

## Approaches

Which environments:

| | How | Trade-off |
|---|---|---|
| **A. One setting (chosen)** | `COMPOSE_PROFILES` selects the exporters and generates the Prometheus targets. | A short startup script. |
| B. DNS discovery | Scrape whatever resolves. | A stopped environment disappears instead of showing as down. |
| C. Profiles only | Static targets stay. | Absent environments show as down. |

Other applications:

| | How | Trade-off |
|---|---|---|
| **1. Relay through Caddy (chosen)** | Caddy, already on both networks, forwards Prometheus's scrapes to the app. | The access rule in the Caddyfile must be right. |
| 2. Prometheus joins `edge-apps` | Direct scrape. | Every app could read all metrics. |
| 3. Prometheus password | Direct scrape, authenticated. | A secret on the server and in Grafana. |

## Design

### Environments

- Each `postgres-exporter-<env>` has `profiles: [<env>]`. Compose ignores the external volume of an inactive profile (checked
  on Compose v5.3.0).
- `deploy/prod/env/obs.prod.env` (new example file beside it) holds `COMPOSE_PROFILES=metal,general,it`. The command becomes
  `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d`; without the setting compose refuses with a message.
- Prometheus gets the same value and runs `obs/entrypoint.sh`, which writes the `backend` and `postgres` target files for the
  listed environments into its tmpfs and then starts Prometheus. An unknown name stops it with a message.
  `prometheus.yml` reads those files with `file_sd_configs`, keeping the `env` label. `caddy` and `node` stay static.
- A selected environment that is down still shows as `up == 0` (backend) and `pg_up == 0` (database).

### Other applications

- Folder `/srv/obs/apps.d/` on the VPS (root-owned, created by `setup-host.sh`), mounted read-only into Prometheus. One file
  per application, the application joined to `edge-apps` (a metrics-only one too):

  ```yaml
  - targets: ["blog-web:8000"]     # service name and port, as on edge-apps
    labels: {app: blog}
  ```

- A job `apps` (`file_sd_configs` on `*.yml`, re-read automatically) relabels each target to
  `caddy:9181/<service>:<port>/metrics`; `instance` keeps `<service>:<port>`. `__metrics_path__` in the file's labels may name
  another path that ends in `/metrics`. `sample_limit: 5000` per target protects the memory budget.
- `edge/Caddyfile` gets an internal site `:9181`, never published. It answers only when all of this holds, else 404:
  - the connection comes from `memes-edge` (`172.30.0.0/24`), so applications (`172.30.1.0/24`) are refused;
  - `GET`, and a path ending in `/metrics`;
  - the upstream name has no dot (a Docker service name, never an address or an internet host) and is not `localhost`,
    `caddy`, `api-*`, `metrics-*` or `memes-*` (the containers of this repository).
- The applications are not trusted: the job follows no redirect and limits body size (2MB) and labels; the relay sends
  the application its own name as `Host`, and its server is named `relay` so the Caddy panel leaves its 502s out.
- The existing `:9180` site (Caddy's own metrics) gets the same source rule; today applications can read it.
- `APPS.md` gets a section on exposing metrics, including: the endpoint must hold no private data.

### Documentation

`docs/observability.md`, `deploy/prod/README.md`, `docs/sync/vps-first-rollout.md`, `APPS.md`, and a numbered rollout list for
the running host: copy `deploy/prod`, recreate Caddy, create the folder and `obs.prod.env`, `setup-host.sh --obs-key`,
`memes-prod-obs` alias, start `memes-obs`, tunnel, the "Verify on a real VPS" list.

### Tests

`tests/sync/test_prod_obs.py` and `test_prod_caddy_container.py`: profiles, the generated targets, the apps job, and container
tests that the relay serves a request from the edge subnet and refuses one from the apps subnet and a forbidden upstream.

### Grafana

After the merge: `deploy/observability/.env` with a generated password (git-ignored) in the main checkout, then
`docker compose up -d`. No data until the tunnel is up.

## Owner steps (not agents)

Everything on the VPS and the `memes-prod-obs` ssh alias. Issue #330 stays open until they are done.

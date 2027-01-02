# Shared infrastructure: what moves out of this repository

STATUS: DRAFT

Some of the production infrastructure in this repository serves every application on the VPS, not only memes. It is
expected to move into a dedicated repository later. Until then it lives here. This page says what is shared, what ties
it to memes today, and how to avoid adding ties.

The trigger for the move is not decided (candidates: a third application; the first time another application needs a
change in a shared file).

## What is shared

| Piece | Today | Used by other applications through |
|---|---|---|
| Edge proxy (Caddy, project `memes-edge`) | `deploy/prod/edge/`, `deploy/prod/host/install-site.sh` | network `edge-apps`, one site file each ([APPS.md](../deploy/prod/edge/APPS.md)) |
| Prometheus and node-exporter (project `memes-obs`) | `deploy/prod/obs/` | one target file each, scraped through the edge relay (APPS.md, "Metrics in the monitoring stack") |
| Alerting (Alertmanager in `memes-obs`: Telegram and the heartbeat) | `deploy/prod/obs/alertmanager/`, `obs/rules/shared.yml`, `obs/rules/apps-default.yml`, `deploy/prod/host/install-rules.sh` | one rule file each, labels `app` and `severity` (APPS.md, "Alerts") |

## What stays in memes

- The memes site blocks and the `memes_site` snippet, the backends and the web builds.
- The postgres exporters and backend metrics sidecars.
- Memes alert rules (`deploy/prod/obs/rules/memes.yml`), metrics and dashboards (`deploy/observability/dashboards/`).
- The backup heartbeat of `backup.sh` (other applications copy the pattern, not the script).
- Release, backup, restore and data sync.

## What ties the shared pieces to memes today

Each of these has to be split or parameterized by the move.

- **One Caddyfile** holds the global options, the metrics listeners and the three memes sites.
- **`snippets.caddy`** holds both `quiet_log` (generic, used by other applications) and `memes_site` (memes only). The
  local staging Caddyfile imports the same file.
- **The edge compose file** mounts the three memes web roots and requires `METAL_HOST`, `GENERAL_HOST` and `IT_HOST`.
- **The relay's refusal list** (port 9181) names memes containers (`api-*`, `metrics-*`, `memes-*`, `backend`).
- **The obs compose file** mixes Prometheus and node-exporter with the per-environment postgres exporters, and mounts
  their socket volumes. `prometheus.yml` mixes memes jobs with the `apps` job, and loads the shared and the memes rule files.
- **Alertmanager** lives in the obs compose file; its `ALERT_WATCHDOG_ORIGIN=memes` names the Prometheus whose `Watchdog` is the
  heartbeat, and `obs/rules/shared.yml` is evaluated by that same memes Prometheus.
- **`host/setup-host.sh`** creates the shared networks and folders next to the memes users and directories.
- **Tests and tools** read these files: `tests/sync/`, `tests/staging/`, `tools/staging_steps.py`, `deploy/staging/`.
  Some couple memes limits to the proxy (upload size, log size bounds), so they need a new home or a contract.

## What applications already depend on

A move must keep these, or change every application at the same time.

- Docker network `edge-apps` (`172.30.1.0/24`).
- Folders `/srv/edge/sites.d`, `/srv/obs/apps.d` and `/srv/obs/rules.d`.
- The alert labels `app` and `severity`, and the reserved name `Watchdog`.
- The script paths used in APPS.md: `~/memes/deploy/prod/host/install-site.sh` and `install-rules.sh`.
- The container name `memes-edge-caddy-1` and the snippet name `quiet_log`.

The project names also name Docker volumes. Renaming `memes-edge` would start Caddy with an empty certificate store,
and renaming `memes-obs` would start Prometheus without its history, unless the volumes are carried over.

## Rules until the move

- A new shared service gets its own directory and compose project, and imports nothing from memes code, settings or
  compose files.
- Applications connect only through a documented contract: network name, address, folder, required labels.
- A new memes-specific need goes into memes files, not into a shared one, where that is possible.
- When a shared piece is added or changed, update this page.

# Separate Prometheus for other applications: implementation plan

**Goal:** an application's metrics can exhaust only a Prometheus of their own.
**Spec:** [design](../specs/2026-12-30-obs-apps-prometheus-design.md)

## Global constraints

- `prometheus-apps`: the pinned image and hardening of `obs/compose.yaml`, 200 MB, 30 d / 1 GB, no published port, networks `edge` and `obs`.
- `prometheus`: 400 MB, `remote_read` with `read_recent: true` and `required_matchers: {job: apps}`.
- No change to ssh, `setup-host.sh`, the tunnel or the Grafana data source.

## Review focus

1. A memes query must not reach `prometheus-apps` (health panel regex on `job`).
2. `prometheus-apps` down: memes queries and scrapes keep working.
3. The new service name is refused by the relay.
4. `prometheus-apps` starts with a read-only root filesystem.
5. A host already running `memes-obs` has upgrade steps.

## Tasks

- [x] 1. Tests in `tests/sync/test_prod_obs.py` for the service, both configs, the relay name, the dashboard and two real Prometheus containers; see them fail.
- [x] 2. `obs/compose.yaml`, `obs/prometheus.yml`, new `obs/prometheus-apps.yml`, `edge/Caddyfile` (and its pinned hash), `health.json`; tests pass.
- [x] 3. `APPS.md`, `docs/observability.md`, `deploy/prod/README.md`.
- [x] 4. Run `tests/sync`, `docs`, `staging`, `tools`; start the real compose services under throwaway names; review; commit.

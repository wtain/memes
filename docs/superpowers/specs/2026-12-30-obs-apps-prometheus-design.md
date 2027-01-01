# A separate Prometheus for the metrics of other applications

Status: implementation
Plan: [implementation plan](../plans/2026-12-30-obs-apps-prometheus.md)
Originates from: [monitoring stack](2026-12-28-obs-stack-environments-and-app-metrics-design.md), [issue #340](https://github.com/wtain/memes/issues/340)

## Intent

One application whose label values keep changing must not stop the memes metrics. Today the `apps` job shares a 200 MB
Prometheus with them, and such an application gets it OOM-killed again and again.

## Goals

- What an application exposes can exhaust only the Prometheus of other applications.
- No change to ssh, the tunnel, `setup-host.sh` or Grafana's data source.
- Applications still cannot read either Prometheus or use the relay.

## Non-goals

- Keeping one application from taking down another application's metrics.
- Dashboards or alerts for other applications.

## Approaches

| | How | Trade-off |
|---|---|---|
| A | second Prometheus, own loopback port and Grafana data source | complete separation; needs `setup-host.sh` again for the tunnel account and a second forward |
| **B** | second Prometheus, read by the memes one over `remote_read` | one port and data source, no ssh change; a query on application data uses the memes Prometheus's memory |

The owner picked B. A larger limit on the single Prometheus only delays the crash.

## Design

```
Grafana ── tunnel ──> prometheus (memes) ── remote_read, queries with job="apps" ──> prometheus-apps ──> Caddy :9181 ──> app
```

- **`prometheus-apps`**, a new service of `memes-obs`: same pinned image and hardening, config `obs/prometheus-apps.yml`
  (the `apps` job as it is today), its own volume, 200 MB, 30 d / 1 GB, no published port, networks `memes-edge` (the relay
  answers only there) and `obs`. It mounts `/srv/obs/apps.d`.
- **`prometheus`** loses the `apps` job and the `apps.d` mount. It gains `remote_read` from `prometheus-apps` with
  `required_matchers: {job: apps}` and `read_recent: true` (without it, recent application data is not asked for), and a job
  `prometheus-apps` that scrapes the new instance, so a crash loop shows. Its memory limit goes from 200 MB to 400 MB.
- The relay also refuses the name `prometheus-apps`.
- The Health dashboard's targets panel shows `prometheus-apps`.
- `APPS.md`, `docs/observability.md` and `deploy/prod/README.md` follow, with an upgrade step for a host that already runs
  `memes-obs`.

No data is migrated: no application has been registered.

## What B does not protect against

Measured with Prometheus v3.5.0, both instances capped at 200 MB, one `count(...)` over an application with changing labels:

| Series held by `prometheus-apps` | Memes Prometheus after the query (of 200 MB) |
|---|---|
| 30,000 | 77 MB |
| 60,000 | 120 MB |
| 120,000 | 167 MB |

With 600,000 series (an uncapped source) the query OOM-killed it. `--storage.remote.read-sample-limit` on the serving side
did not prevent that.

So a query over a misbehaving application's data can restart the memes Prometheus. It happens once per such query, not in a
loop: scraping is unaffected, and nothing queries application data unless someone asks for it. The 400 MB limit is the margin
for this; it lowers the chance and does not remove it (older blocks can hold more series than the table).

## Behaviour to document

- A query sees application data only if it selects `job="apps"` (exactly that matcher). Without it the result is empty,
  and label browsing in Grafana does not list application labels.
- With `prometheus-apps` down, memes queries work and application queries return nothing.

## Testing

`tests/sync/test_prod_obs.py`: both configurations pass `promtool`; the service is unpublished, limited and hardened; with
real containers, a metric of an application is returned by the memes Prometheus with `job="apps"` and not without it, the
relay refuses `prometheus-apps`, and the memes Prometheus answers local queries while the other is down.

# Shared alerting: Telegram, heartbeats and outside checks for every application

Status: implementation

Plan: `../plans/2027-01-01-shared-alerting.md`

Originates from: `2026-12-28-obs-stack-environments-and-app-metrics-design.md`, issue #363 (also covers the alerting part of #146).

## Intent

Today nothing on the VPS tells anybody that something is wrong. A failed nightly backup, a dead container or a full disk
goes unnoticed. This adds one alerting mechanism in `memes-obs` that every application on the host can use, starting
from what `metalarchive` already does (a Telegram receiver and an always-firing `Watchdog` forwarded to a heartbeat
service).

The shared infrastructure is expected to move to a repository of its own (`docs/shared-infra.md`), possibly the whole
observability stack with it. Shared alerting must therefore stay apart from memes code and rules.

## Goals

- A problem on the host, in the monitoring stack or in an application reaches the owner's Telegram.
- A dead host or a broken alerting chain is noticed from outside.
- A scheduled job that stops or fails is noticed, even with monitoring down (the three memes backups first).
- A public site that cannot be reached from outside is noticed.
- An application of another repository adds its own rules without a change in this one.

## Non-goals

- Moving `metalarchive` to the shared alerting (its own session, #341, after the rollout).
- Log alerts or log search (#358), Grafana alerting (Grafana runs on the workstation), new dashboards (#357).
- New business or batch metrics.
- Escalation, on-call schedules, or a chat per application.

## Approaches

| Approach | Trade-off | Verdict |
|---|---|---|
| Alertmanager in `memes-obs` | One new service, existing rollout; restarting or breaking `memes-obs` takes alerting with it, which the heartbeat reports | **Chosen by the owner** |
| Separate project `memes-alerts` | Restarts and moves on its own; needs a network shared between projects and more rollout steps | Rejected: monitoring and alerting would move together anyway |
| Grafana alerting | Grafana runs on the workstation, which is not always on | Rejected |

How wide the heartbeat is was also the owner's choice: the shared `Watchdog`, **plus** a heartbeat per scheduled job,
**plus** an outside check per public site.

## Design

```
memes Prometheus   rules: shared + memes, Watchdog ──┐
                                                     ├──> Alertmanager ──> Telegram
prometheus-apps    rules: shared + /srv/obs/rules.d ─┘        └─ Watchdog ──> heartbeat service

backup.sh (per environment) ── ping on success or failure ──> heartbeat service
uptime service ── requests each public site ──> Caddy
```

### Alertmanager

- New service `alertmanager` in `deploy/prod/obs/compose.yaml`: `prom/alertmanager:v0.28.1` (the version `metalarchive`
  runs) pinned by digest, the hardening anchor, `mem_limit` 64 MB, no published port, network `obs` only. No application
  container can reach it, so none can forge or silence alerts. Clustering is off. Its data volume keeps silences.
- Silencing and looking: `docker exec memes-obs-alertmanager-1 amtool ...`, documented in `deploy/prod/README.md`.
- Configuration is a template rendered by an entrypoint, as in `metalarchive`. It and its template live in
  `deploy/prod/obs/alertmanager/` and name nothing of memes.
- Secrets are files in `/etc/obs/alerting/` on the host (`telegram_bot_token`, `telegram_chat_id`, `heartbeat_url`),
  created by the owner, readable by the Alertmanager user only, never in the repository or an env file. The folder is
  mounted, not the single files. With a file missing or malformed, only Alertmanager stops, with a message naming the
  file; metrics are not affected. Use Alertmanager's own `*_file` settings where this version has them.
- Routing: group by `alertname`, `app`, `env`; repeat every 4 h; resolved messages are sent. The message shows state,
  severity, `app`, `env`, the alert name, summary and description, as plain text.
- `Watchdog` goes to the heartbeat receiver only, every 5 minutes, and only when it has `origin="memes"`.

### Rule evaluation

Both Prometheus servers send to Alertmanager. Each stamps its alerts with `origin` (`memes` or `apps`) through
`alert_relabel_configs`, which changes alerts only, not stored series (`external_labels` would also change what
`remote_read` returns). Rules live next to their data: application rules in `prometheus-apps`.

Required labels of every alert: `app` and `severity` (`critical` or `warning`), and `env` where the series has one.

| File | Evaluated by | Content |
|---|---|---|
| `obs/rules/shared.yml` | memes Prometheus | `Watchdog`; a monitoring target down or restarting (Caddy, node, `prometheus-apps`, Alertmanager); 5xx share at the edge; disk and memory of the host; rule or reload failures of either Prometheus |
| `obs/rules/memes.yml` | memes Prometheus | per environment: backend down, database down, high 5xx share |
| `obs/rules/apps-default.yml` | `prometheus-apps` | `ApplicationDown`: any registered target whose scrapes mostly fail; `ApplicationRestarting`. Every application gets these with no work |
| `/srv/obs/rules.d/<app>.yml` | `prometheus-apps` | the application's own rules |

Starting thresholds (builder may tune, tests pin them): down for 5 min (application targets 10 min) is critical; disk
free under 15% is a warning and under 5% critical; memory available under 10% for 10 min is a warning; 5xx above 5% of
requests for 10 min, with at least 20 requests in that time, is a warning.

Down is judged by the share of good scrapes or health checks over a window, not by `up == 0` held for a time: one good answer
of a crash loop would start that wait again. The backend is judged by successful health checks only, as `/health` answers 503
without a database.

`Watchdog` stops firing while Telegram notifications are failing, so an alert that cannot be delivered shows up as a
missing heartbeat instead of silence. A revoked bot token is noticed only when an alert tries to use it. For this, and for
the failure rules, the memes Prometheus also scrapes Alertmanager and itself.

Alert text goes to a third party. The privacy rules of `docs/observability.md` apply to labels and annotations.

### Rules of other applications

`deploy/prod/host/install-rules.sh <app> <file>` (and `<app> --remove`), in the manner of `install-site.sh`:

1. checks the file with `promtool check rules` from the pinned image;
2. refuses it unless every alert has `app: <app>` and a valid `severity`, and refuses the name `Watchdog`;
3. installs it into `/srv/obs/rules.d/`, sends `prometheus-apps` a `SIGHUP` and checks that the reload succeeded;
4. puts the previous state back if it did not.

`setup-host.sh` creates the folder. `APPS.md` documents the contract: labels, one file per application, testing rules
with `promtool test rules`, and the `job="apps"` label of its series. A rule file is trusted input from the owner's own
repositories; the label check prevents mistakes, not a hostile author.

### Job heartbeats

`backup.sh` pings a URL after a successful run and the URL plus `/fail` after a failed one. The URL is in
`/etc/memes/<env>/backup.heartbeat-url` (0600, root), not in `backup.env`, which is handed to the database container. It
is passed to `curl` on standard input, so it does not show in the process list. No file means no ping and a note in the
log. A ping that fails never fails the backup.

One check per environment: period 1 day, grace 2 h. This needs neither `memes-obs` nor Alertmanager and can be rolled
out on its own. `APPS.md` describes the same pattern for other applications' jobs. This is also how scripts raise an
alert (asked for in #363): they do not call Alertmanager.

### Outside checks

No code. `deploy/prod/README.md` gets the steps for an external uptime service: for each public site, request its
address every few minutes and expect 200, with certificate expiry warnings. For memes the address is
`/api/diagnostics/health` of each environment, and the body must hold `"database":true`, as the route answers 200 either way. The service's notifications go to the owner directly, not through the VPS.

### Documentation

`docs/observability.md` (alerts, what each means and what to do), `deploy/prod/README.md` (secrets, heartbeat and uptime
setup, silencing, a test of the whole path), `APPS.md` (rules contract), `docs/shared-infra.md` (what is shared now, and
the new ties: `obs/compose.yaml` and `prometheus.yml` mix shared and memes parts; `obs/rules/memes.yml` stays in memes;
new things applications depend on: `/srv/obs/rules.d/`, the labels `app` and `severity`, `install-rules.sh`).

## Not covered

- Restarts of the backend, the database and applications without `process_start_time_seconds`, when they recover too quickly to
  fail health checks or scrapes. Seeing every container restart needs a collector with access to Docker (cAdvisor or the like),
  which costs memory and privileges. Issue #382.
- A failed release raises no alert: the owner runs it and reads its output. Issue #383.
- The edge 5xx alert does not name the site; per-host metrics of Caddy would be a change to the edge.
- For the move of `metalarchive` (#341): the `apps` scrape limit of 1000 samples (its middleware emits 17 per route, method and
  status), and its own `BackendDown` duplicating `ApplicationDown`.

## Constraints

- The VPS has 8 GB shared with other applications; this adds at most 64 MB.
- `memes-obs` is not running on the VPS yet. These changes join its first start; the steps also cover a host that runs it.
- The owner creates the bot, the heartbeat checks and the uptime checks, and runs the `sudo` steps. No secret reaches an
  agent or the repository. Service names are not fixed in code: any heartbeat service that takes a plain URL works.

## Testing

- `promtool check rules` and `promtool test rules` for every shipped rule file (fires, and does not fire).
- `amtool check-config` on the rendered configuration; refusal of each missing or malformed secret.
- Containers end to end with a local stand-in for Telegram and the heartbeat service: an alert from each Prometheus
  arrives with its labels, `Watchdog` pings only the heartbeat, a failing Telegram stops the heartbeat.
- `install-rules.sh`: accepted, each refusal, rollback after a failed reload.
- `backup.sh`: success ping, failure ping, no URL file, failing ping.
- Stack guards as for the other services (pinned, hardened, limits, not on the edge network).

Not testable here: the real Telegram API, the real heartbeat and uptime services, the VPS.

## Left to the builder

File layout inside `obs/`, how `install-rules.sh` reads the labels (with nothing the host does not already have, to be
checked), and the exact rule expressions within the thresholds above.

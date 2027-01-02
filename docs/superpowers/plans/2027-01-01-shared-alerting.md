# Shared Alerting Implementation Plan (#363)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Problems on the VPS reach the owner's Telegram, and a dead host, a dead alerting chain or a failed backup is noticed from outside.

**Architecture:** Alertmanager joins `memes-obs`, and both Prometheus servers send it alerts from rule files next to their data. Backups ping a heartbeat service directly. Other applications install rule files with a checking script.

**Tech Stack:** Docker Compose, Prometheus v3.5.0, Alertmanager v0.28.1, bash, python3 standard library, pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-shared-alerting-design.md`

## Global Constraints

- Work in worktree `.claude/worktrees/obs-alerting-363`. Tests: `H:\workspace_sandbox\memes\.venv311\Scripts\python.exe -m pytest tests/sync/` (and `tests/docs/`, `tests/staging/`), one root per command.
- `prom/alertmanager:v0.28.1` pinned by digest, hardening anchor, `mem_limit: 64m`, no published port, network `obs` only, clustering off.
- Alertmanager files in `deploy/prod/obs/alertmanager/` name nothing of memes.
- Every alert has `app` and `severity` (`critical` or `warning`), and `env` where the series has one.
- No secret in the repository or an env file. No private text in labels or annotations (`docs/observability.md`).
- Shell and container files are LF. Commits end with the session's attribution lines. No push or PR without the owner's word.

## Review Focus

- A secret file saved with CRLF or a trailing newline is accepted and trimmed (Task 2).
- A backup that fails before it reaches the database still sends `/fail` (Task 1).
- An application target without an `app` label still raises `ApplicationDown`, as `app="unknown"` (Task 3).
- A reload that fails, also because of another file, leaves `rules.d` as it was (Task 4).
- A heartbeat URL with a trailing slash does not produce `//fail` (Task 1).

## Before Task 1

- [ ] Copy this plan to `docs/superpowers/plans/2027-01-01-shared-alerting.md`, set the spec to `Status: planned` with a `Plan:` line, run `tests/docs/`, commit.

### Task 1: Backup heartbeat

**Files:** Modify `deploy/prod/backup.sh`. Create `tests/sync/test_backup_heartbeat.py`.

**Interfaces:** Produces the file `/etc/memes/<env>/backup.heartbeat-url` and the overrides `BACKUP_HEARTBEAT_URL_FILE`, `CURL`.

- [ ] Write failing tests with a fake `docker` (answers marker, server_version, pg_dump, both pg_restore calls) and a fake `curl` that records argv and stdin:
  - `test_success_pings_the_url`: exit 0, one call, stdin holds `url = "https://hb.example/abc"`.
  - `test_failed_dump_pings_fail` and `test_missing_env_file_pings_fail`: exit != 0, stdin holds `https://hb.example/abc/fail`.
  - `test_url_is_never_an_argument_or_output`: `hb.example` is in neither curl's argv nor stdout or stderr.
  - `test_trailing_slash`: URL `.../abc/` fails to `.../abc/fail`.
  - `test_no_url_file`: exit 0, no call, output says `no heartbeat`.
  - `test_failing_ping_does_not_fail_the_backup`: curl exits 22, backup exits 0. A malformed URL (space, quote, not http) is the same with no call.
- [ ] Run them; expect failures.
- [ ] Implement `ping_heartbeat "" | "/fail"`: `printf 'url = "%s"\n' "$url" | "${CURL:-curl}" -fsS -m 10 --retry 3 -o /dev/null -K -`, never changing the exit code.
  - Set one EXIT trap right after the environment name is checked, so early `die`s ping too; fold the existing `cleanup` into it (clean up only what was created, and never remove another run's lock).
- [ ] Run `tests/sync/test_backup_heartbeat.py tests/sync/test_prod_host.py`; all pass. Commit.

### Task 2: Alertmanager service

**Files:** Modify `deploy/prod/obs/compose.yaml`. Create `deploy/prod/obs/alertmanager/{entrypoint.sh,alertmanager.yml.template,telegram.tmpl}`, `tests/sync/test_prod_alerting.py`.

**Interfaces:** Produces service `alertmanager:9093`, volume `alertmanager_data`, secrets folder `${ALERTING_SECRETS_DIR:-/etc/obs/alerting}` mounted at `/etc/alerting`, env `ALERT_TELEGRAM_API_URL` (default `https://api.telegram.org`).

- [ ] Write failing tests:
  - Compose: image starts `prom/alertmanager:v0.28.1@sha256:`, `mem_limit == "64m"`, `cpus == 0.1`, `pids_limit == 50`, `networks == ["obs"]`, no `ports`, command has `--cluster.listen-address=`. The existing hardening tests in `test_prod_obs.py` cover the rest.
  - Template: root route `group_by: [alertname, app, env]`, `repeat_interval: 4h`; one child route matching `alertname="Watchdog"` and `origin="memes"` with `group_wait: 0s`, `group_interval: 1m`, `repeat_interval: 5m`, webhook with `send_resolved: false`. Telegram has `send_resolved: true` and `parse_mode: ''`.
  - No file in `alertmanager/` contains `memes`.
  - Docker: valid secrets (also with CRLF) render a config that `amtool check-config` accepts; each of the three files missing, empty or malformed exits 64 naming that file and never printing its value.
- [ ] Run; expect failures.
- [ ] Implement the entrypoint: check token `^[0-9]+:[A-Za-z0-9_-]+$`, chat id `^-?[0-9]+$`, URL `^https?://[^[:space:]]+$`; write trimmed token and URL to `/tmp/secrets/` for `bot_token_file` and `url_file`; substitute chat id and API URL into `/tmp/alertmanager.yml`; exec `/bin/alertmanager` with the given arguments.
  - The message shows state, severity, app, env, alert name, summary, description, one block per alert.
  - Healthcheck: `wget -q -O /dev/null http://127.0.0.1:9093/-/healthy`.
- [ ] Run `tests/sync/test_prod_alerting.py tests/sync/test_prod_obs.py`; all pass. Commit.

### Task 3: Rules and Prometheus wiring

**Files:** Create `deploy/prod/obs/rules/{shared,memes,apps-default}.yml`, `tests/sync/alert_rules/{shared,memes,apps-default}.test.yml`. Modify `obs/prometheus.yml`, `obs/prometheus-apps.yml`, `obs/compose.yaml`, `tests/sync/test_prod_obs.py`.

**Interfaces:** Consumes `alertmanager:9093`. Produces `/etc/prometheus/rules/` (shipped, read only) and `/etc/prometheus/rules.d/` in `prometheus-apps` from `${APPS_RULES_DIR:-/srv/obs/rules.d}`.

- [ ] Write failing tests: job set gains `alertmanager` and `prometheus` (`localhost:9090`); each server's `alerting` targets `alertmanager:9093` with `alert_relabel_configs` setting `origin` to `memes` or `apps`; no `external_labels`; every shipped rule has `app`, a valid `severity`, `summary` and `description`; `promtool check rules` and `promtool test rules` run on the pinned image.
- [ ] The `.test.yml` files pin, for each alert, one firing and one quiet case:
  - `shared.yml`, `app: infra`: `Watchdog` (quiet while `increase(alertmanager_notifications_failed_total{integration="telegram"}[15m]) > 0`); `MonitoringTargetDown` (caddy, node, prometheus-apps, alertmanager; 5m; critical); `HostDiskLow` (free 5 to 15%, warning) and `HostDiskCritical` (under 5%), ext4/xfs, 5m; `HostMemoryLow` (available under 10%, 10m, warning); `PrometheusRuleFailures` and `PrometheusReloadFailed` (both servers, warning).
  - `memes.yml`, `app: memes`: `BackendDown` (`up{job="backend"} == 0`, 5m); `DatabaseDown` (`pg_up == 0` or exporter down, 5m), both critical; `BackendErrors` (5xx share over 5% in a 10m window and at least 20 requests in it, per `env`, warning; quiet at 19 requests).
  - `apps-default.yml`: `ApplicationDown` (`up{job="apps"} == 0`, 10m, critical), with and without an `app` label on the target.
- [ ] Run; expect failures. Write the rules and wiring. Run `tests/sync/`; all pass. Commit.

### Task 4: install-rules.sh

**Files:** Create `deploy/prod/host/install-rules.sh`, `tests/sync/test_install_rules.py`. Modify `deploy/prod/host/setup-host.sh`, `tests/sync/test_prod_host.py`.

**Interfaces:** `install-rules.sh <app> <file>` or `<app> --remove`; exit 0 done, 1 refused, 2 usage. Overrides `APPS_RULES_DIR`, `DOCKER`, `PYTHON`.

- [ ] Write failing tests, in the manner of `test_install_site.py`:
  - Fake docker: installs as `<app>.yml` and sends `HUP`; bad app name; `--remove` of nothing; failed reload restores the previous file (or removes a new one) and reloads again; `prometheus-apps` not running installs and says so.
  - Real docker: a good file passes; refused with nothing changed: syntax error, alert without `app`, with another app's name, without or with unknown `severity`, alert named `Watchdog`. Recording rules are allowed.
  - `setup-host.sh` text creates `/srv/obs/rules.d` (0755 root) and `/etc/obs/alerting` (0700, 65534:65534).
- [ ] Run; expect failures.
- [ ] Implement, following `install-site.sh` (work copy, flock, atomic move, rollback). The host may lack a YAML library, so labels are read by Prometheus itself: after `promtool check rules`, start the pinned image with `--network none` on the candidate, read `/api/v1/rules` with `docker exec ... wget`, and check the JSON with python3.
  - Reload succeeded means `prometheus_config_last_reload_successful 1` with a newer success timestamp than before the `HUP`.
- [ ] Run `tests/sync/`; all pass. Commit.

### Task 5: End to end

**Files:** Create `tests/sync/test_alerting_e2e.py` (needs Docker).

**Interfaces:** Consumes Tasks 2 and 3 as shipped, with only intervals and `for` durations shortened in temporary copies.

- [ ] On a throwaway network run Alertmanager, both Prometheus and a python stand-in for Telegram and the heartbeat, then assert:
  - a down target of each Prometheus reaches Telegram with `app` and `severity`, each from its own server;
  - the heartbeat is pinged and no Telegram message mentions `Watchdog`;
  - after the stand-in starts refusing Telegram calls, heartbeat pings stop.
- [ ] Run it; fix what it shows in the shipped files, not in the assertions. Commit.

### Task 6: Documentation and checks

**Files:** Modify `docs/observability.md`, `deploy/prod/README.md`, `deploy/prod/edge/APPS.md`, `docs/shared-infra.md`.

- [ ] `observability.md`: each alert, what it means, what to do.
- [ ] Prod README: create the bot and the three secret files (owner, mode 0400); rerun `setup-host.sh` (installs the new `backup.sh`); heartbeat URL files and checks (1 day, grace 2 h); uptime checks on `/api/diagnostics/health` of each environment with certificate warnings; silencing with `amtool`; a test of the whole path; restart Alertmanager after changing a secret.
- [ ] `APPS.md`: labels, `install-rules.sh`, `promtool test rules`, `job="apps"`, the job heartbeat pattern. `shared-infra.md`: what the spec's Documentation section lists.
- [ ] Run `tests/sync/`, `tests/docs/`, `tests/staging/`. Commit.
- [ ] Review the branch against the spec, save `docs/superpowers/reviews/2027-01-01-shared-alerting-review.md`, fix findings once.

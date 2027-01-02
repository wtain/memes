# Observability: metrics, alerts and logs

Design: `docs/superpowers/specs/2026-11-19-observability/2026-11-19-observability-design.md` (status line there). Prod stack details: `deploy/prod/README.md`. Dev-side Grafana: `deploy/observability/README.md`. Ports: `environments/Environments.md`.

Metrics exist only on prod. The setting `observability.metrics.enabled` is `false` in `environments/settings.yaml` (dev and tests: no metrics middleware, `prometheus_client` is not even imported) and `true` in `environments/settings.prod.yaml`. The beacon route and the log files follow their own settings (`abuse.telemetry_per_min`, `observability.log_file.dir`, `observability.slow_request_ms`).

```
backend (2 gunicorn workers, prometheus multiprocess files in volume metrics_mp)
   -> metrics sidecar  metrics-<env>:9102   (memes-edge network, no published port, no Caddy route)
Caddy  caddy:9180 (/metrics, internal site)     node-exporter:9100     postgres-exporter-<env>:9187
   -> Prometheus (project memes-obs, VPS loopback 127.0.0.1:9090, 15 s scrape, 30 d / 2 GB retention)
applications of other repositories (network edge-apps) <- relay caddy:9181 <- prometheus-apps (job apps, 30 d / 1 GB)
   Prometheus reads prometheus-apps for queries with job="apps"
   both Prometheus -> alertmanager:9093 (memes-obs network only) -> Telegram, and the Watchdog -> heartbeat service
   -> ssh tunnel from the workstation (python -m sync.obs_tunnel, local port 19090)
   -> Grafana on the workstation (127.0.0.1:3300)
```

## What is scraped

- **Environments:** `COMPOSE_PROFILES` in `deploy/prod/env/obs.prod.env` (`metal,general,it`, no spaces) selects the
  `postgres-exporter-<env>` services and, through `obs/entrypoint.sh`, the targets of the `backend` and `postgres` jobs. List only
  environments whose stack was brought up once. A listed environment whose database is down shows `pg_up == 0` (the exporter still answers). The `backend` target is the metrics sidecar, which answers whether the backend runs or not: `up == 0` means the sidecar is gone, and a dead backend shows as `/health` counts that stop growing (the `BackendDown` rule). An unlisted environment is absent.
  After a change: `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d` from `obs/`; an exporter
  of an environment taken out of the list keeps running until removed with `docker rm -f memes-obs-postgres-exporter-<env>-1`.
- **Other applications:** one file per application in `/srv/obs/apps.d/`, scraped through the edge Caddy
  (`deploy/prod/edge/APPS.md`, "Metrics in the monitoring stack"). Job `apps`; their series never carry `env`, and the memes
  dashboards do not show them. They are collected and stored by a second Prometheus, `prometheus-apps`, so that an application
  whose labels keep changing cannot stop the memes metrics. The memes Prometheus reads them over `remote_read`, only for a
  selector with `job="apps"`; a query over much application data is held in its memory and can restart it once. The Health
  dashboard shows `up` of `prometheus-apps`.

## Opening it

1. `python -m sync.obs_tunnel` opens `127.0.0.1:19090` to the VPS Prometheus through the ssh alias `memes-prod-obs` (the dedicated key of the account `memesync-obs`, which can forward to `127.0.0.1:9090` and nothing else). `python -m sync.obs_tunnel --stop` closes it. `--env` only picks the settings overlay that names the ssh binary; it reads no env file. The alias lives in your ssh config; no credential is in the repository.
2. In `deploy/observability/`: `cp .env.example .env`, set `GRAFANA_ADMIN_PASSWORD` (the file is git-ignored), `docker compose up -d`.
3. Open http://127.0.0.1:3300, user `admin`, the password from `deploy/observability/.env`. Three provisioned dashboards (read-only in the UI): Performance, Usage, Health. Each has an `Environment` selector (metal, general, it); host disk, host memory and Caddy panels are host-wide and ignore it.

Prometheus itself is never published beyond the VPS loopback, and the exporters and Grafana are never reachable from the internet. The only new public route is the page-visit beacon.

## Metrics of the backend

Names are the ones Prometheus sees after `prometheus_client` suffixing (counters end in `_total`; each histogram exposes `_bucket`, `_sum` and `_count`). Prometheus adds `env` (metal, general, it), `job` and `instance` to every series. Definitions: `Backend/app/observability/metrics.py`; dashboards: `deploy/observability/dashboards/*.json`.

| Metric | Type | Labels | Meaning | Dashboard panel |
|---|---|---|---|---|
| `http_requests_total` | counter | `route`, `method`, `status_class` | Requests by route template (with the mount prefix, `/api/images/{image_id}`; `unmatched` for no matching route and for the prod 404 of a dev-only route), method (`OTHER` for unusual verbs), status class `1xx`..`5xx` (`other`) | Usage: Calls per route, Calls by status class; Health: Backend 5xx rate |
| `http_request_duration_seconds` | histogram | `route`, `method` | Request duration, buckets 5 ms to 10 s | Performance: p50, p95, p99 latency per route |
| `http_requests_in_flight` | gauge (livesum) | none | Requests being served right now | Performance: Requests in flight |
| `build_info` | gauge (max) | `git_sha`, `stage` | Always 1; the running build | none (use Explore to see which sha runs) |
| `image_served_total` | counter | `status_class` | Image file responses | Usage: Images served |
| `image_served_bytes_total` | counter | none | Body bytes of image file responses. Reads 0 for a response sent through the ASGI `pathsend` extension, so treat it as a lower bound | Usage: Image bytes served |
| `image_read_seconds` | histogram | none | Time to send one image file response | Performance: Image read seconds (p50 / p95) |
| `search_seconds` | histogram | `kind` (`smart`, `clip`, `meme_from_text`), `stage` (`total`, `parse`, `embed`, `retrieve`) | Search duration. `total` is also observed when the search raised | Performance: Search p95 per kind and stage |
| `search_degraded_total` | counter | `reason` (`unavailable`, `timeout`, `invalid_output`, `breaker_open`, `embed_unavailable`, `empty_input`, `other`) | Meme-from-text searches answered degraded; a combined fallback counts each part once | Performance: Search degraded answers by reason |
| `db_pool_checked_out` | gauge (livesum) | none | Database connections checked out of the pool | Performance: DB pool checked out and overflow |
| `db_pool_overflow` | gauge (livesum) | none | Connections beyond `pool_size` | Performance: DB pool checked out and overflow |
| `db_pool_wait_seconds` | histogram | none | Time to get a connection from the pool (includes creating one when needed) | Performance: DB pool wait (p50 / p95) |
| `rate_limited_total` | counter | `scope` (`saves`, `not_found`, `bug_reports`, `recording`, `telemetry`, `meme_search`, `body_limit`, `auth`, `contributions`, `guest_read`, `guest_search`, `guest_recording`) | Requests refused by an abuse limit. `guest_read` is the limit on signed-out visitors (`abuse.guest_reads_per_min`, 90); `guest_search` is their additional limit on searches and on the top images of a concept (`abuse.guest_search_per_min`, 20). `recording` and `guest_recording` refuse no request: the response is served and only its history or impression rows are skipped (`abuse.recording_per_min`, 1200; for signed-out visitors `abuse.guest_recording_per_min`, 200). `contributions` is the per-client limit shared by the four contribution POSTs (`POST /api/contributions/notes`, `/flags`, `/{id}/withdraw` and `/uploads`; `abuse.contributions_per_min`, 30; the per-user daily cap is no abuse limit and answers `429 daily_cap` without a count here); `auth` is the one per-client limit shared by the three sign-in routes (`GET /api/auth/login/google`, `GET /api/auth/callback/google`, `POST /api/auth/token/google`; `abuse.auth_per_min`, 10); `me` and `logout` are not limited | Health: Rate-limited requests by scope |
| `auth_signin_total` | counter | `outcome` (`ok`, `not_invited`, `disabled`, `invalid_token`, `unverified_email`, `rate_limited`, `other`) | Sign-in attempts (web callback and Android token exchange; a refused login start counts too). `ok`: a session was opened. `not_invited`: a verified Google account with no user and no open invite. `disabled`: the user is disabled. `invalid_token`: a bad ID token, a state or flow cookie that does not match or expired, a cancelled consent, or a code Google refused. `unverified_email`: Google says the email is not verified. `rate_limited`: refused by the `auth` limit (429). `other`: sign-in not configured, Google's token endpoint unreachable or truncated, a database race, or an unexpected error. The client learns only `not_invited` (also for `disabled`) or `refused`. The reason is in this outcome and in one log line per refusal, `sign-in refused client=<web\|android> outcome=<outcome> reason=<fixed text>` (for example `unknown azp`, `nonce not issued here`, a PyJWT exception type; never a claim, email or token) | none yet (use Explore) |
| `people_actions_total` | counter | `action` (`invite_created`, `invite_revoked`, `role_changed`, `user_disabled`, `user_enabled`, `sessions_revoked`, `other`) | People actions of the admin page (auth A2), one per audit row. Never an email, name or id | none yet (use Explore) |
| `contributions_total` | counter | `kind` (`note`, `flag`, `upload`, `other`), `outcome` (`created`, `superseded`, `withdrawn`, `refused`, `duplicate`, `other`) | Contributions of readers on prod (auth A4): a new one, one that replaced the pending one, a withdrawal, a refused submission or withdrawal (any error code). Uploads (auth A6, `kind="upload"`): `created` per stored file, `duplicate` per file already known (prod images, an earlier upload, the inbox), `refused` per failed file and per refused request (`too_large`, `too_many_files`, `daily_cap`, `inbox_full`, `inbox_unavailable`, `duplicate_check_unavailable`, `inbox_write_failed`; a body the edge proxy refuses with its own bare 413, at the same 45 MiB bound, never reaches the backend and is not counted). Never a note text, comment, id, user, file name or digest | none yet (use Explore) |
| `guest_requests_total` | counter | `kind` (`read`, `search`) | Requests of signed-out visitors served on prod (guest mode, #342). `read`: every request answered on a `GUEST` route, the page-view beacon included, also a rejected beacon (its 422 is one the handler returns rather than raises). `search`: the guest searches among them (`GET /api/images` with a query or facets, `GET /api/recommendations` with a text), `GET /api/images/{id}/similar` with a `source` other than `image`, and `GET /api/concepts/top-images`, which is no text search but costs as much and draws on the same limit, so opening a concept page raises `search` too. Each of them counts in both kinds. A request refused by `guest_read` or `guest_search` (see `rate_limited_total`), or one that ended in an error raised by the handler (422, 404, 5xx), counts in neither | Usage: Guest requests by kind |
| `pageviews_total` | counter | `client` (`web`, `android`, `other`), `page` (allowlist template or `other`) | Page visits reported by the clients | Usage: Page visits by client, by page, by client and page |

Metrics of the other targets used by the Health dashboard: `caddy_http_request_duration_seconds_count{code}` (Caddy 5xx rate, host-wide), `node_filesystem_avail_bytes` and `node_filesystem_size_bytes` (Host disk used), `node_memory_MemAvailable_bytes` and `node_memory_MemTotal_bytes` (Host memory available), `pg_stat_database_numbackends` (Postgres connections), `pg_database_size_bytes` (Postgres database size), and `up` (Scrape targets up).

There are no business metrics in this epic (deferred on purpose; see the tracker).

### What the page counts mean

`pageviews_total` is **advisory**. The clients send a fire-and-forget beacon (`POST /api/telemetry/pageview`, `{client, page}`, at most 1 KB, answers 204) when a page is shown. `page` must be one of the fixed templates in `PAGE_ALLOWLIST` (the web router templates such as `/`, `/search`, `/memes/:id`, and the Android destination names such as `search`, `detail`); anything else, and any other `client`, is counted under `other`. A visitor with many addresses can inflate the counts, which is accepted: the label set is bounded, so nothing else is harmed. The beacon is limited per client address by `abuse.telemetry_per_min` (120 on prod); the address is held in memory only. Visits without JavaScript, from blocked beacons, or from an older Android build are not counted. The web client sends only on a `VITE_STAGE=prod` build; Android stops sending for the rest of the session when the beacon answers 404.

## Alerts

Both Prometheus servers evaluate rules and send alerts to one Alertmanager, which writes to one Telegram chat (design:
`docs/superpowers/specs/2026-12-31-shared-alerting-design.md`; setup and silencing: `deploy/prod/README.md`, "Alerting"). A
message shows the state, severity, application, environment, alert name and a description. An alert that keeps firing repeats
every 4 hours. Every alert has the labels `app` and `severity`; `origin` (`memes` or `apps`) names the server that raised it.

| Alert | Fires when | What to do |
|---|---|---|
| `Watchdog` | always, except while Telegram refuses messages | Nothing: it goes to the heartbeat service only. A heartbeat reported missing means the VPS, `memes-obs` or Telegram delivery is broken: `docker compose -p memes-obs ... ps` and `logs alertmanager` |
| `MonitoringTargetDown` (critical) | Caddy, node-exporter, `prometheus-apps` or Alertmanager: most scrapes of the last 5 min failed | `docker ps`, `docker logs` of that service |
| `MonitoringTargetRestarting` | a Prometheus, Caddy, node-exporter, Alertmanager or a Postgres exporter started again 3 times in 15 min | `docker ps`, `docker logs` of that service |
| `EdgeErrors` | over 5% of the requests to the public sites answered 5xx in 10 min, at least 20 requests | the Caddy access log says which site (`docker logs` of `caddy`) |
| `PrometheusRuleFailures`, `PrometheusReloadFailed` | a rule fails to evaluate; a reload failed | the log of the server named in the alert; a rule file in `/srv/obs/rules.d` may be broken |
| `PrometheusAlertsNotDelivered` | `prometheus-apps` cannot hand its alerts to Alertmanager | `docker logs` of both |
| `HostDiskLow` (warning), `HostDiskCritical` | under 15% / 5% of a disk free for 5 min | `df -h`; old images (`docker system df`), backups, logs. A full disk stops the databases |
| `HostMemoryLow` | under 10% of memory available for 10 min | `docker stats` |
| `BackendDown` (critical) | fewer than half of a backend's health checks succeed (it is gone, crash-looping or cannot reach its database), or its metrics are unreadable, for about 5 min | `docker ps`, `docker logs` of the `memes-<env>` backend, metrics sidecar and `db` |
| `DatabaseDown` (critical) | `pg_up` 0, or its exporter down, for most of 5 min | `docker logs` of the `db` service and of the exporter |
| `BackendErrors` | over 5% of requests answered 5xx in 10 min, at least 20 requests (health checks not counted) | the backend log files (below), by request id |
| `ApplicationDown` (critical) | most scrapes of a target of `/srv/obs/apps.d` failed over 10 min | that application's container, or remove its target file |
| `ApplicationRestarting` | a target that exposes `process_start_time_seconds` started again 3 times in 15 min | that application's log |

Applications of other repositories add rules of their own (`deploy/prod/edge/APPS.md`, "Alerts"). The nightly backup is not an
alert: it pings a heartbeat URL itself, so it is noticed even with monitoring down. Whether a public site answers from outside
is watched by an external uptime service.

Not covered: restarts of the backend, the database or an application that does not expose `process_start_time_seconds` are seen only
when they are long or frequent enough to fail their health checks or scrapes (there is no container-level collector).

Alert text goes to a third party, so the privacy rules below apply to every label and annotation of a rule.

## Privacy rules

No search text, query string, image id, client address, header or body ever appears in a metric label, a metric value or a log line written by the application. A new metric label must be a bounded enum or a route template. Concretely:

- `route` is the route template, never the raw path; `page`, `client`, `kind`, `stage`, `reason`, `scope` and `outcome` are fixed sets. What happens to a value outside its set differs: `page`, `client`, `reason` and the `outcome`, `action` and `kind` of the sign-in, people and contribution counters count it under `other` (an unknown `method` is `OTHER`, an unmatched `route` is `unmatched`); the search `kind` and `stage`, the limiter `scope` and the `kind` of `guest_requests_total` have no `other`, and such a value is not counted at all.
- Sign-in (auth A1): no email, name, Google subject, ID token, authorization code, state, nonce, PKCE verifier or session token in a log line or a metric; a database error during sign-in is logged by its type only (its text carries the statement parameters). The Google callback's query string (`code`, `state`) and the `__Host-memes_oauth` / `__Host-memes_session` cookies are kept out of the Caddy logs by the same filter (container test `tests/sync/test_prod_caddy_container.py`).
- The beacon increments a counter and writes nothing else (no database row, no log line with the body).
- Postgres: `log_statement`, `log_min_duration_statement` and `log_connections` are never set; `log_min_error_statement = panic` and `log_error_verbosity = terse` keep statement text and bind parameters out. **Known residual:** the primary error message of a rejected cast can still name a value (for example an invalid uuid). Clients must therefore bind typed parameters (`CAST(:x AS uuid)` on validated input) rather than let the database parse free text. Never add custom `postgres_exporter` queries over `pg_stat_activity` or `pg_stat_statements`.
- Caddy: the file log and the stdout log carry the same filter (no `uri`, no request headers, no `tls`, no response headers (`resp_headers`: an image's `Content-Disposition` carries its file name), and `remote_ip`, `remote_port` and `client_ip` deleted). **Known accepted exception:** Caddy logs the request `path`, which can contain an image id (`/api/images/<id>`, `/memes/<id>`) and, since auth A2, a user or invite id (`/api/people/users/<uuid>/...`, `/api/people/invites/<uuid>/...`; admin-only routes, ids not emails) and, since auth A4, a contribution or image id (`/api/contributions/<uuid>/withdraw`, `/api/contributions/context/<image id>`; the note text and comment travel in the body, never in the path). It is not a search text and was already logged before this epic; it stays in the rotated Caddy file (60 MiB bound). This is an owner-visible decision: collapsing ids in the logged path would need Caddy `path_regexp` rewriting and was left out.
- Layered tests keep this true: config lint of `postgresql.conf` and the Caddyfile (no Docker), unit tests that capture the backend log records and `/metrics` output for a request carrying a distinctive string, and container tests (skipped without Docker, run by the owner).

## Logs

| Log | Where on the VPS | Bound |
|---|---|---|
| Backend (in addition to stdout and `docker logs`) | `/srv/memes/<env>/logs/backend/`: `backend-w0.log`, `backend-w1.log` (one per gunicorn worker slot, so restarts reuse the names), `backend-master.log` | worker slot files 10 MiB x 4 backups each (x 2 slots), master 5 MiB x 2 backups: 115 MiB per environment |
| Caddy | `/srv/memes/edge/logs/caddy/access.log` | `roll_size` 10 MiB, `roll_keep` 5: 60 MiB |
| Postgres | `/srv/memes/<env>/logs/postgres/` | a new file per rotation (20 MiB or one day); the hourly `memes-prune-logs@<env>.timer` (`postgres/prune_logs.py`) keeps the newest 10 files and 200 MiB. Between two prune runs the directory can exceed the bound by what Postgres writes in the meantime |

The Docker `json-file` logs stay as they were (10 MB x 3), so `docker logs` keeps working. The metrics sidecar logs to stdout only.

**Request id.** Every request gets a server-generated id (a client-supplied `X-Request-ID` is ignored), put on every log line of that request and returned as the `X-Request-ID` response header. Caddy records the response header as `request_id` in its access log, so a Caddy line and a backend line can be joined. A request slower than `observability.slow_request_ms` (2000 on prod, 0 = off) logs one warning with route template, status, duration and request id, never the path or query.

**Facts and the warning.** `memes-facts` writes `logs.{backend,postgres,caddy}_bytes` into `disk.json`; `python -m sync.verify` check A3 warns when a log directory exceeds 80% of its bound (bounds 115 MiB, 200 MiB, 60 MiB, so the warning starts at 92, 160 and 48 MiB).

**Open owner decision.** Rotated logs sit at 80 to 100% of their bound in steady state by design (rotated backend slots, the Caddy ring and a pruned Postgres directory all fill up to the bound and stay there). The A3 80% warning will therefore fire persistently once the logs have filled, and then no longer signals a rotation failure. Options: keep the 80% rule and accept the noise, or raise `LOG_WARN_FRACTION` (`sync/verify/runtime.py`) to warn above 100% or 110% of the bound. The design text says 80%, so it was built as written; the owner has to decide.

There is no log-volume Grafana panel: log sizes are doctor facts (A3), not Prometheus metrics.

**Sign-in and contributions: what to watch after a rollout (auth A8, no new metric).** In Grafana's Explore (the three metrics above have no dashboard panel yet),
per environment: `sum by (outcome) (increase(auth_signin_total[1d]))` (the day after the first sign-in the only outcomes should be `ok`, and a few `not_invited`
from people who were not invited; `invalid_token` or `other` in bulk means a wrong client id, redirect URI or secret); `sum by (action) (increase(people_actions_total[1d]))`
(who changed roles or invites); `sum by (kind, outcome) (increase(contributions_total[1d]))` (suggestions arriving, `refused` with a rising rate means a client or limit
problem); `sum by (scope) (increase(rate_limited_total{scope=~"auth|contributions"}[1d]))`. Alongside them `du -sh /srv/memes/<env>/contributions-inbox` on the VPS
(the pull is manual and nothing alarms on inbox size yet; A8 Task 4 decides whether `sync.verify` gets a warning).

## Operating rules

- **Prometheus inside `memes-edge` is unauthenticated.** It listens on `0.0.0.0:9090` in its container and joins `memes-edge` to scrape the sidecars and Caddy, so every backend, sidecar and Caddy container of all three environments can query it. The admin and lifecycle APIs are off (no `--web.enable-admin-api`, no `--web.enable-lifecycle`): such a container can read metrics, not delete series or reload the config. Only the VPS loopback `127.0.0.1:9090` is published.
- **Restart the backend with compose, never with `SIGHUP`.** A HUP makes gunicorn start new workers while the old ones are still being reaped, so they take the next free log slots (`w2`, `w3`) and the 115 MiB bound per environment no longer holds.
- **Ad hoc Python in the backend container** must unset the multiprocess directory: `docker compose ... exec backend sh -c 'unset PROMETHEUS_MULTIPROC_DIR; python ...'`. Otherwise the process writes its own metric files into `metrics_mp`, and the sidecar keeps adding them until the next backend restart.
- **Not counted:** CORS preflights (`OPTIONS` answered by the CORS middleware, which sits outside the metrics middleware). The image byte counter reads 0 under the ASGI `pathsend` extension (see the table). The pool metrics belong to the engine's pool object; a `dispose()` would replace it without them (the app never disposes it while serving).
- **500 body:** an unhandled exception is answered by the request-id middleware with `500` and the JSON body `{"detail":"Internal Server Error"}` plus `X-Request-ID`; the log line carries the exception class, the route template and the request id, never the message. A client that disconnected while its body was read is logged at INFO (`client disconnected type=ClientDisconnect`) and gets no response.

## Verify on a real VPS

None of this could be exercised without a VPS (agents have no prod access). Check, once, after the first deployment:

1. **Order of first start:** the host script FIRST (`setup-host.sh <env> --admin-user NAME ...` per environment, `--obs-key FILE` once): it creates the `memes-edge` network and the log directories. A stack started before it gets a `logs/postgres` that Docker created as root 0755; Postgres (`logging_collector = on`) then exits FATAL, `db` is unhealthy and the backend does not start. Then the `memes-<env>` stacks (they create the `pgsocket` volumes the exporters mount as external), then the edge project, then the `memes-obs` project last (the exporter of a listed environment fails to start if its volume does not exist yet). An existing host follows the checklist "Upgrading an existing host to observability" in `deploy/prod/README.md`.
2. **Role rollout:** `postgres/provision.sh grants <env>` run once per environment before the first release that contains the monitoring role `memes_<env>_mon` (otherwise `verify-grants` exits 3 with `missing role`); `provision.sh render` and a restart of `db` so the peer line and ident map take effect.
3. **systemd:** `memes-prune-logs@<env>.timer` (hourly), `memes-facts@<env>.timer`, `memes-sweep@<env>.timer` and `memes-backup@<env>.timer` are enabled and active (`systemctl list-timers`).
4. **Obs key:** the key was given with `setup-host.sh --obs-key`; `/etc/ssh/memes-keys/memesync-obs` exists and its line starts with `restrict,port-forwarding,permitopen="127.0.0.1:9090",command="/bin/false"`; the account is in `AllowUsers`; `python -m sync.obs_tunnel` connects and `curl 127.0.0.1:19090/-/ready` answers.
5. **Prometheus:** Status > Targets shows every target up: `backend` and `postgres` (one per listed environment), `caddy` (1), `node` (1), `prometheus-apps` (1), `prometheus` (1), `alertmanager` (1). Registered applications are targets of `prometheus-apps`; check them with the query `up{job="apps"}`. The Health panel "Scrape targets up" is all 1.
6. **Caddy `:9180`:** `caddy_http_request_duration_seconds_count` has samples (the `metrics` option is really live on the pinned image), and the public hostnames answer 404 to `/metrics`. From a container on `edge-apps`, `:9180` and `:9181` answer 404.
7. **postgres-exporter really connects:** over the read-only `pgsocket` volume shared across compose projects, as `memes_<env>_mon`; the default collectors are live (`pg_stat_database_numbackends` and `pg_database_size_bytes` have samples). The tests do not exercise the cross-project volume sharing.
8. **node-exporter:** filesystem metrics (`node_filesystem_avail_bytes`) appear for the host disks, not only for the container.
9. **Log directories:** ownership and modes as in the `deploy/prod/README.md` volume table (backend owned by the backend uid 10001, group `memesync-<env>` read only, 2750, Postgres owned by the postgres uid 0700, Caddy root); files appear after the first request; the filesystem (XFS or ext4) has room for the bounds above; `du` of each directory stays within its bound.
10. **Memory budget:** the whole addition should stay near 400 MB resident without application metrics, 600 MB with them (Prometheus about 150, the applications' one up to 200, node-exporter and three postgres-exporters about 80, three sidecars up to 64 MB each; the compose limits are higher than the expected use: Prometheus 400 MB, the applications' one 200 MB, node-exporter and each postgres-exporter 48 MB, each sidecar 64 MB). Check `docker stats`. If it is more, drop the per-environment sidecar in favour of one shared exporter first.
11. **Multiprocess:** after a backend restart `/metrics-mp` is emptied and the counters of both workers are summed (`http_requests_total` grows when you use the site).
12. **Beacon:** open a page on the production web build; `pageviews_total{client="web"}` grows in Prometheus.
13. **Alerting:** the test of the whole path in `deploy/prod/README.md` ("Alerting"): a test alert arrives in Telegram, the Watchdog check and each backup check of the heartbeat service are green, and the uptime service sees every site.

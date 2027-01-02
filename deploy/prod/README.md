# deploy/prod: the production VPS stacks

New host? Start with `docs/sync/vps-first-rollout.md` (the whole path in order). Another application on the same host: `edge/APPS.md`. Design: `docs/superpowers/specs/2026-11-12-environment-data-sync/2026-11-12-p5-prod-provisioning-and-hardening-design.md`, section P5d. Nothing here holds a secret; filled env files and passwords live on the VPS only.

## Stack map

| Project | Files | Services |
|---|---|---|
| `memes-edge` | `edge/compose.yaml`, `edge/Caddyfile` (which also loads `/srv/edge/sites.d/*.caddy`, the sites of other applications on network `edge-apps`, `172.30.1.0/24`), `edge/snippets.caddy` (the site snippets the Caddyfile imports; the staging Caddyfile imports them too), `env/edge.prod.env` | `caddy` (the only public ports, 80 and 443) |
| `memes-metal`, `memes-general`, `memes-it` | `compose.yaml`, `env/<env>.prod.env` | `db` (pgvector Postgres 18), `backend`, `metrics` (sidecar, port 9102, alias `metrics-<env>` on `memes-edge`), `migrate` (profile `ops`, a job) |
| `memes-obs` | `obs/compose.yaml`, `obs/prometheus.yml`, `obs/prometheus-apps.yml`, `obs/entrypoint.sh`, `obs/rules/`, `obs/alertmanager/`, `env/obs.prod.env` | `prometheus` (published on the host loopback `127.0.0.1:9090` only), `prometheus-apps` (other applications, not published), `node-exporter`, `postgres-exporter-metal`, `postgres-exporter-general`, `postgres-exporter-it`, `alertmanager` (see "Alerting") |

```
internet -> caddy (memes-edge network 172.30.0.0/24) -> backend alias api-<env>:8000 -> db (project network 172.31.<n>.0/24)
workstation -> ssh -L (host sshd) -> 127.0.0.1:<pg port> (published loopback port of db)
```

## Port and network table (fixed)

| Env | Compose project | Database | Postgres on host loopback | Workstation tunnel port | Backend alias on `memes-edge` | Project subnet |
|---|---|---|---|---|---|---|
| metal | `memes-metal` | `memes_metal` | `127.0.0.1:6432` | 16432 | `api-metal:8000` | `172.31.1.0/24` |
| general | `memes-general` | `memes_general` | `127.0.0.1:6434` | 16434 | `api-general:8000` | `172.31.2.0/24` |
| it | `memes-it` | `memes_it` | `127.0.0.1:6436` | 16436 | `api-it:8000` | `172.31.3.0/24` |

Only Caddy publishes beyond the loopback (Docker publishes bypass ufw). The backend publishes nothing; Postgres never joins `memes-edge`. `tests/sync/test_prod_compose.py` enforces both.

## Volumes and ownership

| Path (host) | Container | Owner |
|---|---|---|
| `/srv/memes/<env>/images` | backend `/data/images`, **read-only** | `memesync-<env>`, 755 (files 644) |
| `/srv/memes/<env>/bug-reports` | backend `/data/bug-reports`, read-write | uid 10001 (`SVC_UID`), group `memesync-<env>`, 2775 |
| `/srv/memes/<env>/contributions-inbox` (`CONTRIBUTIONS_INBOX_DIR`) | backend `/data/contributions-inbox` (`CONTRIBUTIONS_INBOX_PATH`), read-write: contributor uploads (auth A6), `<contribution id>.<ext>`; one request is at most 45 MiB (47,185,920 bytes) at the edge (`max_size 45MiB`: Caddy's `MB` is SI) and in the backend | uid 10001 (`SVC_UID`), group `memesync-<env>`, 2775 (setup-host.sh; optional quota target `contributions-inbox`). Transient files, not in the prod backup (a pulled file lives on dev). Disk to watch: it fills between pulls and is drained only by the owner's pull (`sync.pull` deletes a copy after dev verified it); bounded by the per-user `contributions.upload_daily_cap` (200 files a day), per request 10 files and 45 MiB, the inbox caps `upload_inbox_max_files` 2000 and `upload_inbox_max_total_mb` 2048 (`507 inbox_full`) and the 1 GiB free-space floor (`507`); `du -sh /srv/memes/<env>/contributions-inbox` shows the backlog, and the optional quota target caps the directory itself. Release order: re-run `setup-host.sh` (it also installs gate version 2, whose `pull-list inbox`, `pull-tar inbox` and `delete-verified inbox` serve this directory; an existing `gate.conf` section needs no edit, `contributions_inbox_dir` and the `inbox_max_*` caps default to this path and 20/200 MB), set `CONTRIBUTIONS_INBOX_DIR` in the env file, then deploy the compose (it refuses to start without the key) |
| `/srv/memes/<env>/pgdata` | db `/var/lib/postgresql` (PG18 layout; `PGDATA` is below it) | postgres uid |
| rendered Postgres config directory (`PGCONF_DIR`) | db `/etc/memes`, read-only | root |
| `/srv/memes/<env>/web` | caddy `/srv/memes/<env>/web`, read-only | root (written by `install-web.sh`) |
| `/srv/memes/<env>/logs/backend` (`LOGS_DIR`/backend) | backend `/var/log/memes`, read-write (log files, `observability.log_file.dir`) | backend uid 10001 (`SVC_UID`), group `memesync-<env>` (read only), 2750 (setup-host.sh) |
| `/srv/memes/<env>/logs/postgres`, `/srv/memes/edge/logs/caddy` | db `/var/log/postgresql`; caddy file log | postgres uid, 0700 (`PG_UID`); root, 0755. `memes-prune-logs@<env>.timer` (hourly) runs `prune_logs.py` on the Postgres one. `memes-facts` reports `logs.{backend,postgres,caddy}_bytes` in `disk.json`; `sync.verify` A3 warns above 80% of 115 MiB / 200 MiB / 60 MiB |
| Grafana tunnel account `memesync-obs` | `setup-host.sh <env> --obs-key FILE`; key line `restrict,port-forwarding,permitopen="127.0.0.1:9090",command="/bin/false"` | root-owned key file `/etc/ssh/memes-keys/memesync-obs` |
| named volume `metrics_mp` | backend `/metrics-mp` (prometheus multiprocess files, emptied by the gunicorn master at start), metrics `/metrics-mp` read-only | docker (mode 1777 from the image) |
| named volume `pgsocket` | db and migrate `/var/run/postgresql` (unix socket) | docker |
| named volumes `caddy_data`, `caddy_config` | caddy `/data`, `/config` (certificates) | docker |

The backend runs as `10001:<gid of memesync-<env>>` (`SVC_GID`), read-only root filesystem, `/tmp` tmpfs 256 MB (`noexec,nosuid`), all capabilities dropped, `no-new-privileges`, memory/cpu/pids limits, json-file logs rotated at 10 MB x 3, two gunicorn workers (config `/app/gunicorn.conf.py` from `deploy/prod/gunicorn.conf.py`, loaded by gunicorn from its working directory `/app` without `-c`: per-worker log slots, prometheus multiprocess hooks), no access log, warning log level, `--forwarded-allow-ips 172.30.0.0/24`.

The `metrics` service (same image, `python -m Backend.app.observability.exporter`, 64 MB, read-only volume `metrics_mp`) serves `/metrics` on port 9102 as alias `metrics-<env>` on the shared `memes-edge` network only (not on the project network, so it cannot reach Postgres), where the Prometheus of the `memes-obs` project scrapes it. It publishes no port and has no Caddy route.

**No host account may have uid 999.** That is `postgres` inside the db containers (no user namespace), so it owns `pgdata` and the postgres logs of every environment. `setup-host.sh` never hands it out. A host set up by an earlier version can have `memesync-<env>` on it (`id -u memesync-<env>`). To repair it, from `deploy/prod`:

```
docker compose -p memes-<env> --env-file env/<env>.prod.env stop     # for EVERY environment that runs on this host
sudo host/setup-host.sh <env> --skip-sshd                             # the environment whose account has uid 999; keys and sshd stay as they are
docker compose -p memes-<env> --env-file env/<env>.prod.env start    # for every environment again
```

The script moves the account to a free uid and takes its files with it; `pgdata` and `logs/postgres` stay with 999.

## Public hostnames

The domain is `ramiz.fyi` (DNS at Cloudflare). Each environment has its own host, `<env>.ramiz.fyi`, written in three places that must agree: `cors.origins` in `environments/settings.<env>.prod.yaml` (baked into the image), `sync.prod.api_url` in `environments/settings.<env>.yaml` (used by the dev tools) and `METAL_HOST`, `GENERAL_HOST`, `IT_HOST` in `env/edge.prod.env` on the server.

DNS: one `A` record per environment, `metal`, `general` and `it`, each pointing at the server, with the Cloudflare proxy **off** ("DNS only"). Behind the proxy Cloudflare terminates TLS and every request arrives from a Cloudflare address, so the per-client limits would count all visitors as a few clients. Add no `AAAA` record unless IPv6 is firewalled like IPv4. Other applications take their own subdomain (`edge/APPS.md`).

## Pinned images

- Postgres: `pgvector/pgvector:pg18-trixie` pinned by digest in `compose.yaml` (plain `postgres:18` has no pgvector). Update: `docker pull pgvector/pgvector:pg18-trixie`, read `docker inspect --format '{{index .RepoDigests 0}}' pgvector/pgvector:pg18-trixie`, replace the digest, run `tests/sync/`. Pinned on 2026-11-16 at PostgreSQL 18.7.
- Caddy: `caddy:2.10-alpine` pinned by digest in `edge/compose.yaml` (v2.10.2). The Caddyfile was checked with
  `docker run --rm -v <path>/Caddyfile:/etc/caddy/Caddyfile:ro -v <path>/snippets.caddy:/etc/caddy/snippets.caddy:ro -e ACME_EMAIL=... -e METAL_HOST=... -e GENERAL_HOST=... -e IT_HOST=... caddy:2.10-alpine@sha256:... caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`
  and, on a loopback port with plain-http site addresses, for the log filter (no `uri`, no `headers`, `path` appended), the 404 prefixes and the security headers. Repeat both after any Caddy bump.
- Backend and migrate images: `memes-backend:<git sha>` and `memes-migrate:<git sha>`, built on the workstation, never `latest`, loaded with `docker save | gzip | ssh <admin> docker load`.

## First provisioning of an environment (P5d-T4)

```
# once per host
docker network create --subnet 172.30.0.0/24 memes-edge
docker network create --subnet 172.30.1.0/24 edge-apps

# per environment <env>, on the VPS, from deploy/prod
cp env/<env>.prod.env.example env/<env>.prod.env        # fill in, chmod 600; the Google client and AUTH_STATE_SECRET first: see "Google sign-in (auth A1)" below
postgres/provision.sh render <env> "$PGCONF_DIR"        # writes pg_hba.conf, pg_ident.conf and postgresql.conf
docker compose -p memes-<env> --env-file env/<env>.prod.env up -d db
MEMES_PW_OWNER=... MEMES_PW_APP=... MEMES_PW_SYNC_W=... MEMES_PW_SYNC_R=... MEMES_PW_RO=... postgres/provision.sh apply <env>
# install compose.yaml and the env file for the release script ("The deploy directory"):
sudo install -m 0644 -o root -g root compose.yaml /opt/memes/deploy/compose.yaml
sudo install -m 0600 -o root -g root env/<env>.prod.env /opt/memes/deploy/env/<env>.prod.env && rm env/<env>.prod.env
# the first release (BACKEND_TAG in the env file is its sha) creates the schema, then:
postgres/provision.sh grants <env>
# after the first seed and the HNSW rebuild (checks the marker, the images and the indexes, then opens the database for serving):
postgres/provision.sh serving <env>
```

Passwords match `[A-Za-z0-9+/=_.~-]{24,}` (for example `openssl rand -hex 24`; not base64: a `/` or `+` breaks the URL in `DATABASE_URL`), travel on psql's standard input as a psql variable, and are never written to a file or an argument list. `apply` and `grants` are idempotent; `apply` creates the database, the `vector` and `pg_trgm` extensions (as the bootstrap superuser, `vector` is not a trusted extension), applies `sql/roles.<env>.sql`, sets the passwords and the markers `memes.environment` and `memes.state = 'seeding'` (set only when absent). The role grants file is generated by `python -m sync.roles --env <env>`.

## Google sign-in (auth A1)

Accounts are invite-only and sign in with Google (`backend_api.md`, "Authentication and roles"). Each environment is
independent: its own hostname, its own Google web client, its own users. Set up once per environment, before the first release
that contains auth (compose refuses to start the backend without the three secrets, and the backend refuses a state secret
shorter than 32 characters).

1. **Google Cloud project and consent screen** (Google Cloud console, APIs & Services, OAuth consent screen): user type
   **External**, scopes `openid`, `email`, `profile` (no sensitive scope, so no verification review). Leave it in publishing status
   **Testing** and add every invited person's Google account under **Test users**: in Testing only test users can sign in (at
   most 100). Switch to **In production** only when inviting people without adding them there; the app still admits only invited
   emails (the invite is the access control, the consent screen status only decides who Google lets reach the app).
2. **Web client** (Credentials, Create credentials, OAuth client ID, type *Web application*), one per environment:
   - Authorized redirect URI: `https://<host>/api/auth/callback/google`, where `<host>` is the environment's hostname (the
     first entry of `cors.origins` in `environments/settings.<env>.prod.yaml`; the backend builds the redirect URI from it, never
     from the request). No JavaScript origin is needed.
   - Its client id goes to `GOOGLE_OAUTH_CLIENT_ID` and its secret to `GOOGLE_OAUTH_CLIENT_SECRET`.
3. **Android client** (same project, type *Android*): package `com.memebrowser.app`, and the SHA-1 of each signing key that
   should sign in: the stable debug key committed as `AndroidClient/app/debug.keystore` (`keytool -list -v -keystore
   AndroidClient/app/debug.keystore -alias androiddebugkey -storepass android`) and the release key (the keystore of
   `ANDROID_KEYSTORE_BASE64`). One Android client per key (package + SHA-1 pair), **not per environment**: the same Android clients serve metal, general and it (and staging), and
   all of them must live in the same Google Cloud project as the web clients (`docs/sync/vps-first-rollout.md`, section 2). Debug builds install as a separate app,
   package `com.memebrowser.app.debug` (signed with the debug key), so they need one more Android client: that package with the
   debug key's SHA-1. The app asks Google for an ID token whose
   audience is the environment's **web** client id, which is what `POST /api/auth/token/google` checks; the Android client itself
   has no secret. Put the Android client ids, comma-separated, into `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` (optional, auth A7a): the
   token route then also requires the token's `azp` (the client that asked for it) to be one of them. Empty, `azp` is not checked
   (the audience and the server nonce still are). The app reads the web client id from `GET /api/diagnostics/capabilities`.
4. **`AUTH_STATE_SECRET`**: random, at least 32 characters, different per environment (`openssl rand -base64 48`). It signs the
   10-minute flow cookie; changing it only fails sign-ins that are in progress.
5. **Bootstrap admin**: put the owner's Google email in `AUTH_BOOTSTRAP_ADMIN_EMAIL` for the first start. While no admin exists,
   the backend keeps an admin invite open for that email at every start; the owner signs in once (web or app) and is the admin.
   Then empty the value (it is ignored once an admin exists, and an email need not stay in the env file).

The five values go into `env/<env>.prod.env` (keys in `env/<env>.prod.env.example`); `GOOGLE_OAUTH_CLIENT_ID`,
`GOOGLE_OAUTH_CLIENT_SECRET` and `AUTH_STATE_SECRET` are required by `compose.yaml`, `AUTH_BOOTSTRAP_ADMIN_EMAIL` and
`GOOGLE_OAUTH_ANDROID_CLIENT_IDS` are optional.
On an existing host add them to the env file before the release. Check after the release: `https://<host>/api/auth/me` answers
`{"user": null}`, and `https://<host>/api/auth/login/google` redirects to `accounts.google.com` with `redirect_uri` on `<host>`.
A refusal lands on `/signin?error=not_invited` (not invited, or disabled) or `/signin?error=refused` (anything else). The reason is in `auth_signin_total{outcome}` and the backend's `sign-in refused` log line
(`docs/observability.md`, never with a claim, email or token).

## Release runbook

The contract is the design's "Release runbook" (P5d); `sync.promote` refuses a prod whose `alembic_version` differs from dev's, or whose released code (the commit in the `memes.revision` marker) differs from the dev working tree in a path that matters to prod (handshake H10). Tool: `python -m sync.release` (`sync/release.py`), run in the `memes-migrate` image by the `migrate` service. Exit codes: 0 ok, 1 a step failed, 2 refused (APP_ENV differs from the database marker `memes.environment`, not connected as the owner role, a roles file that differs from what `sync.roles` generates from the registry of the image, no `DATABASE_URL`), 3 a grant differs from the registry.

Below, `<env>` is `it`, `metal` or `general` and `SHA` is the **full** 40 character commit (H10 refuses a marker that is not the full sha, unless it equals `HEAD`).

**0. Dev, before anything leaves the workstation.** The migration is additive between the migration and the restart (new columns nullable or with a server default, indexes `CONCURRENTLY`), so the old backend keeps working on the new schema. A migration that is not additive (drops or renames a column or table, adds a NOT NULL column without a default, rewrites a table under a lock) needs a maintenance window: stop the backend and run the release with `--no-rollback`, so that a failure stops it instead of starting the old image on the new schema. The tool does not analyse migrations; the author decides. `python -m sync.roles --env <env> --check` and `pytest tests/sync/` must pass: a new table needs its registry entry and a regenerated `deploy/prod/sql/roles.<env>.sql` in the same commit, or the grants step stops the release.

**1. Build and transfer (dev).** Tag with the commit, never `latest`:

```
SHA=$(git rev-parse HEAD)
docker build -f Dockerfile.backend -t memes-backend:$SHA .
docker build -f Dockerfile.migrate -t memes-migrate:$SHA .
docker save memes-backend:$SHA memes-migrate:$SHA | gzip | ssh <admin> 'gunzip | docker load'
```

**2. Release, one environment at a time** (canary order `it`, then `metal`, then `general`), on the VPS:

```
sudo /opt/memes/release.sh release <env> <SHA>                        # add --allow-migrations when it asks for it
curl -fsS https://<host>/api/diagnostics/health
curl -fsS https://<host>/api/diagnostics/capabilities                 # "environment" must equal <env>
```

Do the next environment only after this one is healthy. `release.sh` (`host/release.sh`, installed by `setup-host.sh`) stops at the first problem and does, in order:

1. Checks that both images of `<SHA>` are loaded, that compose accepts the configuration and that the database answers.
2. Asks the new migrate image for pending migrations. If there are any, it refuses without `--allow-migrations`; with it, `backup.sh <env>` runs first (not for a database that was never released to).
3. Runs the `migrate` service (`sync.release all`): `migrate` (`alembic upgrade head` as the owner; refuses unless `APP_ENV` equals `memes.environment` and the connection is the owner role of `memes_<env>`), `grants` (applies `roles.<env>.sql`: it revokes what the four service roles hold in schema `public`, grants exactly the registry's list and checks itself; one transaction) and `verify-grants` (compares the privileges of all four roles with the registry, and reports an unclassified or missing table). The job has no network, the socket volume is its only mount, and it never prints the url. The old backend keeps running.
4. Writes `BACKEND_TAG`, restarts `backend` and `metrics`, waits for their health checks (the backend refuses to start on a `memes.environment` mismatch) and sets the `memes.revision` marker. If that fails it goes back to the release the marker named (not with `--no-rollback`).

A release never starts or recreates `db`: after a change of its settings in `compose.yaml` or the env file, apply them yourself with `memes <env> up -d --wait db`. A dropped ssh session does not interrupt step 4; its output is also in `/var/lib/memes/<env>/release.log`.

| Exit | Meaning |
|---|---|
| 0 | released |
| 1 | a step failed; the running backend is unchanged (the schema may already be migrated) |
| 2 | refused, nothing was done: read the message |
| 3 | the new release failed after the restart and the previous one is running again |
| 5 | `ROLLBACK FAILED`, or the backend was stopped by `--no-rollback`: check that environment now |

`sudo /opt/memes/release.sh status <env>` prints the tag and the marker. The images need no `--compose-sha256`; that flag is for the automated deploy (`docs/superpowers/specs/2026-12-28-automated-prod-deploy-design.md`).

### The deploy directory

`release.sh` runs as root, so it reads only root-owned files: `/opt/memes/deploy/compose.yaml` and `/opt/memes/deploy/env/<env>.prod.env` (0600). Where this page says `docker compose -p memes-<env> --env-file env/<env>.prod.env`, on a host with these files use this shell function (put it in the admin's `~/.bashrc`):

```
memes() { local e=$1; shift; sudo docker compose -p "memes-$e" -f /opt/memes/deploy/compose.yaml --project-directory /opt/memes/deploy --env-file "/opt/memes/deploy/env/$e.prod.env" "$@"; }
memes it ps
```

**A changed `compose.yaml` is installed before its release**, from the copied tree: `sudo install -m 0644 -o root -g root compose.yaml /opt/memes/deploy/compose.yaml`.

**Moving an existing host** (once), from `deploy/prod` on the VPS, after `sudo bash host/setup-host.sh <env> --skip-sshd` installed the script (it also reinstalls the other programs of `/opt/memes` from the copied tree). First read the values of `PGCONF_DIR`, `LOGS_DIR` and the other directories in each env file: they must be absolute paths outside the admin's home (compose would resolve a relative one against `/opt/memes/deploy`).

```
sudo install -m 0644 -o root -g root compose.yaml /opt/memes/deploy/compose.yaml
# per environment <env>, it first
sudo install -m 0600 -o root -g root env/<env>.prod.env /opt/memes/deploy/env/<env>.prod.env
memes <env> up -d --wait db backend metrics     # may recreate the containers, database included: a short outage
memes <env> ps
rm env/<env>.prod.env                           # only when healthy, so that there is one copy
```

To undo, before or after the last line: `sudo cp /opt/memes/deploy/env/<env>.prod.env env/`, `sudo chown "$USER" env/<env>.prod.env`, `sudo rm /opt/memes/deploy/env/<env>.prod.env` (the script must not keep a second, stale copy), and run compose from `deploy/prod` as before.

**3. Dev: sync.** `python -m sync.run --env <env>` (dry run), then with `--apply --plan-hash <hash>`, from a working tree whose relevant code is the released one. H10 compares the two `alembic_version` values, and the released commit with `HEAD` over the relevant paths only: everything `Dockerfile.backend` and `Dockerfile.migrate` COPY, plus `sync/`, `Storage/`, the Dockerfiles and their ignore files (markdown under `environments/` aside). Merges that touch nothing else (docs, tests, frontend, Android, batch jobs outside the images) need no release. A relevant path must also have no uncommitted or untracked file. The released commit must be present in the local repository (`git fetch`). A taxonomy or settings change is a code deploy (steps 1 and 2), not a promote.

### Releasing contributor uploads (auth A6) on an existing host

Per environment (`metal`, `general`, `it`), in this order: (1) re-run `host/setup-host.sh <env> --admin-user NAME ...` (creates
`/srv/memes/<env>/contributions-inbox` and installs gate version 2); (2) set `CONTRIBUTIONS_INBOX_DIR=/srv/memes/<env>/contributions-inbox`
in `env/<env>.prod.env`; (3) deploy the compose (steps 1 and 2 above). Until step 1 has run for an environment, its gate is still version 1:
`sync.verify` check S4 reports `gate_version_differs`, the pull's inbox step is skipped (`contribution_inbox_gate_old`), and
`sync.run --apply` ends with exit 4 **after** its pull, files and data steps ran (the verify step fails). Nothing is lost; the fix is to
re-run `setup-host.sh` for that environment and run the sync again.

The contributions inbox is not in the prod backup (`backup.sh` covers class P tables and bug reports): uploads not yet pulled are lost with
the VPS while their `contributions` rows are restored from the backup (the owner then sees rows whose file never arrives). Pull often and
watch `du -sh /srv/memes/<env>/contributions-inbox`.

### Releasing guest access (#342)

- **Migration `b3e8d1a6c927`** adds `guest` to `search_history` and `meme_impressions`. The dev databases (metal, general, it)
  can be migrated from the branch **before** it is merged: the columns are additive with a server default, so the code of `main`
  keeps working on them. The catch: until the merge, `alembic` run from a checkout without this revision does not know the
  database's version and stops with "Can't locate revision". Migrate them at the latest as soon as this code is in the checkout
  the dev backends run from, or history and impression rows are lost (each failed write only logs a warning, the search itself
  still answers) and `GET /api/history` answers 500. Prod is migrated before the new backend starts: the first release of each
  environment that carries this migration needs `--allow-migrations` (step 2; `release.sh` refuses without it and takes a backup
  first with it). Every sync command (promote and verify too, not only pull) refuses an environment whose dev and prod
  databases are at different revisions, so from the dev migration until that environment's release nothing can be promoted
  to it; release all three soon after (releasing does not open them). The `ALTER TABLE` takes a brief exclusive lock; the
  migration gives up after 5 seconds if it cannot get it (`lock_timeout`), changes nothing, and can be run again.
- **Releasing does not open an environment.** Guest access is one variable of the environment's env file,
  `AUTH_ANONYMOUS_ACCESS`, which `compose.yaml` passes to the backend; without it the value is `closed`. So release first
  (steps 1 to 3 and the web build, `docs/sync/prod-operations.md`), and open later. The new `compose.yaml` must be installed
  ("The deploy directory" above): with the old one the variable is ignored.
- **Edge:** the `noindex` headers are in `edge/snippets.caddy`. Copy it to the VPS and recreate Caddy (from `edge/`:
  `docker compose -p memes-edge --env-file ../env/edge.prod.env up -d --force-recreate caddy`; validate first, as in step 4 of
  "Starting `memes-obs`") before the first environment is opened.

### Releasing the takedown switch (#343)

- **Migration `c9d4f2a7b1e5`** adds the table `hidden_images`, and nothing else. The first release of each environment that
  carries it needs `--allow-migrations`, and its step 3 applies the new grants from `roles.<env>.sql`. The same rule as for
  any migration applies: from the dev migration until that environment's release, every sync command refuses it (different
  `alembic_version`), so release all three soon after migrating dev.
- **Edge:** `edge/snippets.caddy` now covers `/api/hidden-images/*` with the same sandbox policy as `/api/images/*`. Copy it
  and recreate Caddy, as for the guest-access release above.
- **Images are now cached for a day with revalidation,** not for a year. Copies that a browser or app fetched before this
  release still carry the old `immutable` header and stay where they are.
- **The web build is released too** (`docs/sync/prod-operations.md`): without it there is no Hide button and no Hidden screen.
- **Backup list, after all three environments are released, and not before.** `backup.sh` reads `/opt/memes/backup.tables`,
  which only `setup-host.sh` installs; `release.sh` does not. Until it is installed, the backups succeed without
  `hidden_images`, and a restore from them would show every hidden meme again. The file is shared by the three environments,
  and installed earlier it fails the backup (the pre-migration one too) of an environment that has no such table yet. From
  the copied tree, then take a backup of each environment and check that its manifest (`*.meta.json`) counts `hidden_images`:

```
sudo install -m 0644 -o root -g root backup.tables /opt/memes/backup.tables
sudo /opt/memes/backup.sh <env>
```

### Hide a meme (takedown)

On the prod site, signed in as an admin. No VPS work, no release, and nothing is deleted.

1. Open the meme's page, press **Hide meme**, add a reason if you like (only admins see it) and confirm. An address or id of
   the meme is enough to reach its page: `https://<host>/memes/<id>`.
2. Check it in a private window: `https://<host>/api/images/<id>` and the share link (`https://<host>/api/share/<id>`)
   answer 404. The meme page says it is not found where guests may browse, and asks to sign in where they may not.
3. **Duplicates are separate memes.** Look for other copies (search for its words, open "similar" before hiding, or check
   the duplicate clusters on dev) and hide each one.
4. A browser or app that already holds the picture may show it for **up to a day**; after that it asks the server again and
   gets 404. Copies someone downloaded or forwarded cannot be called back.
5. **Undo:** the Undo button right after hiding, or **Admin → Hidden** → Unhide.

Hidden memes are listed under **Admin → Hidden** (with thumbnail, reason, who and when). The next `sync.pull` brings the list
to dev, where the memes stay visible and the list is read only. A promote does not undo a hide: the hidden list is a table
that only prod writes.

**Rolling back to a release from before the takedown switch shows every hidden meme again:** that code does not read the
table. If anything is hidden, roll forward instead, or stop the backend (`memes <env> stop backend`).
`AUTH_ANONYMOUS_ACCESS=closed` is not enough: the picture (`/api/images/<id>`) and the share page stay open to anyone with
the link.

**A restore can unhide.** `restore.sh` replaces `hidden_images` with what the dump holds, so a dump taken before a hide
brings that meme back. After any restore, compare **Admin → Hidden** with the list on dev (from the last pull) and hide
again what is missing, before the next pull replaces dev's list.

#### Guest access: open and close

Order: `it`, then `metal`, then `general`. Open an environment only after it runs a release that has guest access.

**Conditions for opening a site** (each one, every time):

- [#344](https://github.com/wtain/memes/issues/344) (takedown contact on the About page) is done and released.
- The environment runs a release with the takedown switch, and hiding and unhiding one meme has been rehearsed on it
  ("Hide a meme (takedown)" above).
- The environment's library has been checked for content you would not publish, and for GPS positions and other personal details in EXIF data (the
  files are served byte for byte; guests are not given file names).

```
sudoedit /opt/memes/deploy/env/<env>.prod.env          # open: AUTH_ANONYMOUS_ACCESS=guest    close: =closed, or remove the line
memes <env> up -d --no-deps --wait backend             # only the backend reads it; a few seconds of downtime
curl -s -o /dev/null -w '%{http_code}\n' 'https://<host>/api/images?limit=1'     # open: 200    closed: 401
```

No build, no release and no database change either way. The web asks the backend at run time, and the share page follows. A
value other than `guest` or `closed` stops the backend from starting (`--wait` reports it): correct the line and run `up` again.

**Before rolling back to an image from before guest access, close first** (and run `up`). Such an image receives the variable
from the new `compose.yaml` but knows only `closed` and `browse`: with `guest` it refuses to start
(`auth.anonymous_access must be one of closed, browse`).

- **Check signed out** after opening: search, a meme page, a `429` after the limit, `/about`, the `X-Robots-Tag` headers.
  **Signed in:** unchanged. The Android app still shows its sign-in screen.
- **Watch before the next environment**, for a few days:
  - Grafana: "Guest requests by kind" (Usage), refusals by scope (Health; `guest_read`, `guest_search`, `guest_recording`),
    bandwidth.
  - Growth of the rows guests write (see below):

    ```
    memes <env> exec -u postgres db psql -X -d memes_<env> \
      -c "select date(shown_at) as day, guest, count(*) from meme_impressions where shown_at > now() - interval '7 days' group by 1, 2 order by 1, 2" \
      -c "select date(searched_at) as day, guest, count(*) from search_history where searched_at > now() - interval '7 days' group by 1, 2 order by 1, 2" \
      -c "select relname, pg_size_pretty(pg_total_relation_size(relid)) from pg_stat_user_tables where relname in ('meme_impressions', 'search_history', 'search_history_tags')"
    ```
  - CPU of the database: `sudo docker stats --no-stream`, the `db` container of `memes-<env>`.
- **Before opening `general`, measure its slow reads there.** It has the most images. Signed in on the prod site, with
  `sudo docker stats` open on the VPS, read the duration of each request in the browser's network panel:
  - `GET /api/concepts/top-images`: compares every active image with every example image of the concept, without an index;
    open several concepts, also the ones with the most example images. A guest may make 20 a minute per worker
    (`abuse.guest_search_per_min`, shared with searches).
  - `GET /api/images/{id}/similar?source=description`: the description tab of a meme page (also under `guest_search`).
  - The browse feed (`GET /api/images` without a query, the Explore page): it counts the facets over the whole library. Only
    the general read limit applies (90 a minute per worker).
  - The unfiltered recommendations feed (`GET /api/recommendations` without a text): it sorts every image by an md5 of its id.
    Only the general read limit applies.

  If one takes seconds, do not open `general` before that query is cheaper.

#### Rows that guests add

There is no cap across addresses and nothing deletes the rows. One address can add, at most, about 576,000 impression rows a
day (`abuse.guest_recording_per_min`, 200 rows a minute in each of the two workers, history rows included) and about 57,600
history rows a day (the search limit), each with up to 10 `search_history_tags` rows. Many addresses add up. The text of a
guest's search (up to 512 characters) is kept with **no retention limit**, as signed-in searches are, and is pulled to dev.

- `sync.pull` refuses a table over **5,000,000 rows** (`row_ceiling:<table>`), which one busy address could reach in about nine
  days; it also refuses sudden growth (`growth:<table>`). `--allow-growth` on `sync.run` lifts both for that run (over the
  ceiling the report has only the counts of that table). To raise the ceiling for good: `sync.pull.max_rows_per_pull` in
  `environments/settings.yaml`. Each pull reads and hashes the whole table, so pulls get slower as it grows.
- `sync.verify` check A1 has its own ceiling on `meme_impressions` and `search_history`: an error over 5,000,000 rows or 2 GiB
  (`sync.verify.growth.hard_rows`, `hard_bytes`).
- Deleting rows on prod by hand is not free either: `meme_impressions` is append-only to the pull, so any shrink is refused
  until `--allow-shrink meme_impressions` (and the pull then removes the rows from dev too).

### First seed of an empty environment

State after provisioning is `memes.state = 'seeding'` (set by `provision.sh`; the only seeding marker). Order:

1. Steps 1 and 2 above on the empty database (with `--allow-migrations`) (the migration chain creates the schema and, being empty, all indexes cheaply). The `grants` step is the same as `provision.sh grants <env>`.
2. Optional, to make the bulk load faster: as the owner, drop the HNSW and GIN trigram indexes first, keeping their definitions: `select indexname, indexdef from pg_indexes where schemaname = 'public' and indexdef ~* 'using (hnsw|gin)'` (save the output), then `DROP INDEX` each. `sync_w` cannot do DDL, so this is an owner step.
3. Dev: `python -m sync.run --env <env> --first-seed` (dry run, then `--apply --plan-hash`). It is resumable: after an interruption run the same command again. The normal mode refuses `seeding`; `--first-seed` refuses `serving`. The report names the tables whose indexes the owner must rebuild.
4. Owner, one environment at a time (the others stay up): rebuild the indexes with a raised `maintenance_work_mem` (a 43k x 1024-dimensional HNSW build took 149 s at 64 MB and 30 s at 1 GB), either recreating them from the saved definitions (`SET maintenance_work_mem = '1GB'; CREATE INDEX ...`) or, if they were kept, `REINDEX INDEX CONCURRENTLY <name>`. `psql` over the socket as the OS user `postgres` is enough.
5. Last: `postgres/provision.sh serving <env>` (on the VPS, from `deploy/prod` in the copied tree, like the other `provision.sh` steps) (it checks the environment marker, that there are active images and that every HNSW and GIN index is there and valid, then sets `memes.state = 'serving'`; a second run changes nothing. It cannot tell whether the seed finished: read the last `sync.run --first-seed` report first, it must say the apply is complete). From then on `sync.run` works without `--first-seed`; verify with the `verify` step of `sync.run` (or `python -m sync.verify`).

### Rollback

- A release that fails after the restart rolls itself back. To go back later: `sudo /opt/memes/release.sh release <env> <previous SHA>`. It refuses when the database has been migrated past that image, or when the image is older than the script; then set `BACKEND_TAG` in `/opt/memes/deploy/env/<env>.prod.env` by hand, `memes <env> up -d backend metrics`, and set `memes.revision` back to that sha. The previous image works on the new schema only because the migration was additive (that is the whole reason for the rule).
- Across the observability change: compose starts gunicorn without `-c`, and gunicorn loads `./gunicorn.conf.py` from `/app` on its own, so an image from before observability (which has no such file) starts with the same command, only without the log slots and metrics hooks. That image has no `Backend.app.observability.exporter`, so when rolling back to a pre-observability sha also stop the sidecar: `docker compose -p memes-<env> --env-file env/<env>.prod.env stop metrics` (otherwise it restarts in a loop).
- Before going back to an image from before guest access, set `AUTH_ANONYMOUS_ACCESS=closed` or remove it ("Guest access: open and close"): such an image does not start with `guest`.
- The schema is not reversed. Do not run `alembic downgrade` on prod: a downgrade can drop columns that hold data, and many migrations of this chain have no safe downgrade. A bad migration is fixed forward with a new additive migration and a new release. A non-additive migration has no rollback except the backup (`backup.sh`, class P tables only; class D is rebuilt by a full promote).
- Grants are always reversible by running `grants` again (the file is the single description of them). A failed `grants` step rolls back by itself (one transaction).
- Not reversible: data the backend wrote into a class P column that a discarded schema change removed; restore from the newest backup (promote first, then restore, as `restore.sh` documents).

### When verify-grants fails

Exit 3 prints a table `kind / role / object / privilege`. Read it by kind:

| kind | meaning | what to do |
|---|---|---|
| `missing` | a role lacks a grant the registry gives it (a new table nobody granted, or a manual `REVOKE`) | run the `grants` step; if it persists the generated file is stale: run `python -m sync.roles --env <env>` on dev, commit, rebuild the image |
| `extra` | a role holds a privilege the registry does not give it (a manual `GRANT`, a default privilege, a privilege through PUBLIC) | run the `grants` step (it revokes first); then find out who granted it, because the registry is the only source |
| `unclassified table` | a table exists in `public` that `sync/registry.py` does not know | classify it in the registry (class D/P/X), run `python -m sync.render --write` and `python -m sync.roles --env <env>`, release again. Never grant by hand |
| `missing table` | a registry table is not in the database | the migration did not create it (or it was renamed): fix the migration, release again |
| `missing role` | one of the five roles does not exist | `provision.sh apply <env>` (superuser) creates them; then `grants` |
| `missing role`, `missing` or `extra` on `memes_<env>_mon` | the exporter role is absent or drifted (the release `grants` step does not touch it) | on the VPS, as the bootstrap superuser: `postgres/provision.sh grants <env>` (re-applies the roles file and the monitor role), then release again |

If `grants` itself fails with `permission denied for table X`, a table of `public` is not owned by the owner role (created by the superuser or another role): `ALTER TABLE X OWNER TO memes_<env>_owner` as the superuser, then run the step again (seen in the release test: the owner cannot revoke on a table it does not own, and the file rolls back as a whole). A failure of `migrate` normally leaves the database unchanged: `Storage/alembic/env.py` runs the whole upgrade in one transaction (PostgreSQL DDL is transactional), except steps a migration puts in an autocommit block (for example `CREATE INDEX CONCURRENTLY`), which stay committed; read the `alembic_version` it reports at the start of the next run, fix the migration, build a new tag and run the job again.

## Log suppression, backups and host accounts (security review P5d-g)

- Caddy: the global options carry their own `log` with the same filter as the sites, because a failed proxy request (`http.log.error`) goes to the DEFAULT logger and carries `request>uri` (the searched text) and request headers. Verified on the pinned image: before the change a 502 for `/api/images?q=SECRET` put `SECRET` into the container log; after it neither the query, a `Cookie`, `Authorization` nor `Referer` appears (`tests/sync/test_prod_caddy_container.py` repeats this against the real Caddyfile; skipped without docker). The edge also answers 404 to PUT, PATCH and DELETE under `/api/*` (the reader API has none, see `Backend/app/stage_policy.py`) and sends `X-Frame-Options: DENY` plus `frame-ancestors 'none'` on the SPA.
- `/srv/memes/<env>/backups` is `root:memesync-<env>` 0750: the gate account only reads it (`fetch-backup`). `backup.sh` builds everything in a root-only work directory under `/var/lib/memes/<env>` (and keeps its lock there), then `install`s the files into `backups/` as `root:memesync-<env>` 0640. `restore.sh` copies the dump, manifest and bug-reports archive into a root-only work directory before hashing and reading them, refuses a symlinked dump, and unpacks with `tar --no-same-owner --no-overwrite-dir`.
- The backend and migrate containers run as uid `10001` (`SVC_UID`, `BACKEND_UID` in `setup-host.sh`), not 1000 (the first human account on most VPSs). The image keeps its own default user; compose overrides it, and a uid without a passwd entry works (verified: import and `gunicorn --check-config` under `--read-only`, `--cap-drop ALL`, tmpfs `/tmp` with `noexec,nosuid`). The `/tmp` tmpfs of backend and migrate is `noexec,nosuid` (only the multipart spool uses it).
- `setup-host.sh` keeps every admin user already in the sshd drop-in's `AllowUsers` and adds the current `--admin-user` (a second run with another admin no longer locks the first one out). Remove an admin by editing `/etc/ssh/sshd_config.d/00-memes-sync.conf` by hand.

## Known limits / verify on a VPS

- `POSTGRES_PASSWORD` (the bootstrap superuser, first start only) sits in the env file and in the container environment (`docker inspect` shows it to root). Accepted: the file is 0600 and the host is single-owner. The alternative is `POSTGRES_PASSWORD_FILE` with a Docker secret or a 0400 file mounted into the db container; not implemented.
- **Rollout of the monitoring role:** a database provisioned before the postgres-exporter change has no `memes_<env>_mon`, so the release `all` (migrate, grants, verify-grants) exits 3 with `missing role` (the old backend keeps running). Before the FIRST release containing that change, run `postgres/provision.sh grants <env>` once as the superuser for each environment, and re-render `pg_hba.conf`/`pg_ident.conf` (`provision.sh render`) and restart `db` so the peer line and `ident_file` take effect.
- Postgres logs to files (`${LOGS_DIR}/postgres` on the host, owned by the postgres uid, created by setup-host.sh): `log_statement`, `log_min_duration_statement` and `log_connections` are never set, `log_min_error_statement = panic` and `log_error_verbosity = terse` keep statement text and key values out; a new file at every rotation (20 MiB or one day); Postgres does not limit the file count, `postgres/prune_logs.py` does (`provision.sh prune-logs <env>`, newest 10 files and 200 MiB per environment; the `sync.verify` 80% warning is therefore 160 MiB). Between two prune runs the directory can exceed the bound by what Postgres writes meanwhile. The metrics exporter reads the socket volume `memes-<env>_pgsocket` read-only as OS user nobody and connects as `memes_<env>_mon` (pg_monitor + CONNECT, no password; `provision.sh apply|grants` creates it, `sync.release verify-grants` checks it). Bring each environment's stack up before the obs project: the exporters mount those volumes as external.
- `pg_hba.conf` allows the three service roles from the environment's whole `/24` subnet, not only the gateway address; narrowing it to the backend's `/32` needs a real VPS test (fixed addresses in the compose network) and is not done.
- The `internal` networks are not `internal: true` (the backend needs the edge network for Caddy; the db network could be, but this needs a test of the published loopback Postgres port on a real VPS).
- `pip install` for the backend and migrate images does not use hash checking (`--require-hashes`); the requirement files pin versions only.
- The base image `python:3.11-slim` of `Dockerfile.backend` and `Dockerfile.migrate` is pinned by digest (`sha256:07d4824...`, a Debian-based 3.11 slim, 2026-11-16); apt packages inside it are not pinned. Update both together.

## Observability additions

Operator guide (metrics, dashboards, log bounds, privacy rules, verify list): `docs/observability.md`.

- **Services:** the `metrics` sidecar per environment (above); the `memes-obs` project: Prometheus (400 MB limit, retention 30 d / 2 GB, scrape 15 s), `prometheus-apps` for other applications (200 MB, 30 d / 1 GB), node-exporter (48 MB), one postgres-exporter per environment (48 MB each, over the read-only `memes-<env>_pgsocket` volume as the role `memes_<env>_mon`); Caddy's internal `:9180` metrics site (edge network only, never published); `alertmanager` (64 MB, `obs` network only, see "Alerting"). None of them has a public route.
- **Log volumes:** `/srv/memes/<env>/logs/backend` (115 MiB), `/srv/memes/<env>/logs/postgres` (200 MiB, pruned hourly by `memes-prune-logs@<env>.timer`), `/srv/memes/edge/logs/caddy` (60 MiB); see the volume table. The Docker `json-file` logs stay.
- **Memory budget:** about 400 MB resident for the whole addition (Prometheus about 150, node-exporter and the three postgres-exporters about 80, three sidecars up to 64 MB each); the compose limits sit above that. Measure with `docker stats` on the real VPS.
- **First-start order (new host):** (1) `host/setup-host.sh <env> --admin-user NAME ...` for each environment, FIRST, with `--obs-key FILE` once: it creates the `memes-edge` network (`--subnet 172.30.0.0/24`) and the log directories. If a stack starts before it, Docker creates the missing `logs/postgres` itself as root 0755, Postgres (`logging_collector = on`) exits FATAL, `db` is unhealthy and the backend does not start; (2) the `memes-<env>` stacks (they create the `pgsocket` volumes; see "First provisioning"); (3) the edge project (`docker compose -p memes-edge --env-file ../env/edge.prod.env up -d`, from `edge/`); (4) the `memes-obs` project last, after steps 1 to 5 of "Alerting" (without its secret files Alertmanager restarts again and again) (`cp env/obs.prod.env.example env/obs.prod.env`, list the environments in it, then `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d` from `obs/`): the exporter of a listed environment mounts its `pgsocket` volume as external and fails to start without it.
- **Prometheus is reachable inside `memes-edge`:** it listens on `0.0.0.0:9090` in its container and joins `memes-edge` (to scrape the sidecars and Caddy; `prometheus-apps` joins it for the relay, with the same consequence), so every backend, sidecar and Caddy container of all three environments can query it without authentication. Its admin and lifecycle APIs are off (no `--web.enable-admin-api`, no `--web.enable-lifecycle`), so such a container can read metrics but not delete series or reload the config. Only the VPS loopback `127.0.0.1:9090` is published.
- **Restart, never HUP, the backend:** change the backend with `docker compose ... up -d backend` or `restart backend`. A `SIGHUP` to gunicorn replaces the workers while the old ones are still being reaped, so the new ones take the next free log slots (`w2`, `w3`) and the per-environment log bound no longer holds.
- **Ad hoc Python in the backend container:** `docker compose ... exec backend sh -c 'unset PROMETHEUS_MULTIPROC_DIR; python ...'`. With the variable set, any process that imports the metrics module writes its own files into the shared `metrics_mp` volume, and the sidecar keeps summing them until the next backend restart.
- **What the metrics do not see:** a CORS preflight (`OPTIONS` answered by the CORS middleware) is not counted in `http_requests_total`. An unhandled exception now answers `500` with the JSON body `{"detail":"Internal Server Error"}` (and the `X-Request-ID` header) instead of Starlette's plain-text body.

### Upgrading an existing host to observability

A host that already runs the P5d stacks, in this order:

1. Copy the new `deploy/prod` tree to the VPS.
2. Add `LOGS_DIR` to the three `env/<env>.prod.env` files (`/srv/memes/<env>/logs`) and to `env/edge.prod.env` (`/srv/memes/edge/logs`). Every compose command of these projects refuses to run without it.
3. `host/setup-host.sh <env> --admin-user NAME ...` for each environment (with `--obs-key FILE` once): log directories, the `memesync-obs` account, the prune and facts timers.
4. `postgres/provision.sh render <env> "$PGCONF_DIR"` (the new `postgresql.conf` with the file logging, `pg_hba.conf` and `pg_ident.conf` with the monitor role's peer line) and `postgres/provision.sh grants <env>` as the bootstrap superuser (creates `memes_<env>_mon`). `grants` applies the new tree's roles SQL to the old schema; that is safe here because this change adds no table.
5. The release (Release runbook, steps 1 and 2) for each environment. The migrate job recreates and restarts `db`, because its mounts changed (log directory, config).
6. `docker compose -p memes-edge --env-file ../env/edge.prod.env up -d` from `edge/` (the new Caddyfile and the log mount).
7. `env/obs.prod.env` from its example (the environments that run here), then `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d` from `obs/`, last.

### Starting `memes-obs` on a host that runs everything else

For a host whose environments and edge already run with observability (the sidecars and the `:9180` site), but without `memes-obs`.
`<admin>` is your ssh login, `<vps>` the server.

1. Workstation, once: `ssh-keygen -t ed25519 -f ~/.ssh/memes-prod-obs` (no passphrase if the tunnel is to start unattended), and
   in `~/.ssh/config`:
   ```
   Host memes-prod-obs
       HostName <vps>
       User memesync-obs
       IdentityFile ~/.ssh/memes-prod-obs
       IdentitiesOnly yes
   ```
2. VPS: keep the running tree for a rollback: `cp -a deploy/prod deploy/prod.bak`. Then copy the new `deploy/prod` tree from the
   workstation (keep the filled `env/*.prod.env` files) and `~/.ssh/memes-prod-obs.pub` to `~/obs.pub` there. A copy from Windows
   may lose the modes: `chmod -R a+rX deploy/prod/edge deploy/prod/obs` (Prometheus runs unprivileged and must read its files).
3. VPS: `sudo bash host/setup-host.sh it --admin-user <admin> --obs-key ~/obs.pub`. It writes the key of `memesync-obs` and creates
   `/srv/obs/apps.d`, and installs whatever else changed in the copied tree; keep a second ssh session open, as for every run
   that may touch sshd.
4. VPS, the new Caddyfile (the relay), from `edge/`: validate it, then recreate Caddy (a few seconds without any site):
   `docker compose -p memes-edge --env-file ../env/edge.prod.env run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`,
   then `docker compose -p memes-edge --env-file ../env/edge.prod.env up -d --force-recreate caddy`. `curl -I` every environment and
   application. **Rollback** if a site is down: copy `deploy/prod.bak/edge/Caddyfile` and `edge/compose.yaml` back over the new ones
   and run the same `up -d --force-recreate caddy`.
5. VPS: first steps 1 to 5 of "Alerting" (Telegram bot, heartbeat checks, secret files; without them Alertmanager restarts
   again and again). Then `cp env/obs.prod.env.example env/obs.prod.env` and check `COMPOSE_PROFILES`; from `obs/`:
   `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d`.
6. VPS: `docker compose -p memes-obs --env-file ../env/obs.prod.env ps` and, after a minute,
   `curl -s 'http://127.0.0.1:9090/api/v1/query?query=up'` (every value `"1"`). A `postgres` target that answers but shows no
   database figures usually means the monitoring role is missing: `postgres/provision.sh grants <env>` ("Rollout of the monitoring role").
7. Workstation: `python -m sync.obs_tunnel`, then Grafana (`deploy/observability/README.md`).
8. The list "Verify on a real VPS" in `docs/observability.md`, then remove `deploy/prod.bak`.

To take `memes-obs` out again: `docker compose -p memes-obs --env-file ../env/obs.prod.env down` from `obs/` (without `-v`, which
deletes the metrics). Nothing else depends on it.

### Upgrading `memes-obs` to a separate Prometheus for applications

For a host that already runs `memes-obs` with one Prometheus (#340). No ssh or Grafana setting changes.

1. VPS: `cp -a deploy/prod deploy/prod.bak`, then copy the new `deploy/prod` tree (keep the filled `env/*.prod.env` files;
   `chmod -R a+rX deploy/prod/edge deploy/prod/obs` after a copy from Windows).
2. VPS, from `edge/`: validate and recreate Caddy as in step 4 above (the relay refuses the new service's name).
3. VPS, from `obs/`: `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d`, then `... ps`: `prometheus` and
   `prometheus-apps` are healthy, and `up{job="prometheus-apps"}` is 1. Then remove `deploy/prod.bak`.

A host that starts `memes-obs` for the first time gets both with the steps above. Series an application had already written
into the old single Prometheus stay there: queries still return them, with or without `job="apps"`, until its retention (30 days,
2 GB) removes them, and they take up its space and memory until then. No application should have been registered before this
upgrade, so normally there are none. The admin API is off, so they cannot be deleted one by one; deleting the volume
`memes-obs_prometheus_data` would delete the memes metrics too.

## Alerting

What fires and what to do: `docs/observability.md`, "Alerts". Alertmanager is part of `memes-obs`; without its three secret
files it restarts again and again and says which file is missing, while the metrics go on.

### Set up (owner, once)

1. **Telegram:** create a bot with `@BotFather`, send the bot a message from the chat that should get the alerts, and read the
   chat id from `https://api.telegram.org/bot<token>/getUpdates`.
2. **Heartbeat service** (any that expects a request on a URL, for example Healthchecks.io): one check for the Watchdog
   (period 5 min, grace 10 min) and one per environment for the backup (period 1 day, grace 2 h; the script also requests
   `<url>/fail` after a failed run). Its notifications must reach you directly, not through the VPS.
3. **VPS, the tree and the folders:** copy the new `deploy/prod` tree as for an upgrade, then
   `sudo bash host/setup-host.sh <env> --skip-sshd` (it makes `/etc/obs/alerting` and `/srv/obs/rules.d` and installs the new
   `backup.sh`).
4. **VPS, the secrets of Alertmanager** (`read -s` keeps them out of the shell history):
   ```bash
   for f in telegram_bot_token telegram_chat_id heartbeat_url; do
     read -rsp "$f: " v; echo
     printf '%s\n' "$v" | sudo install -m 0400 -o 65534 -g 65534 /dev/stdin "/etc/obs/alerting/$f"
   done
   unset v
   ```
5. **VPS, the backup checks**, per environment:
   ```bash
   read -rsp "backup check URL: " v; echo
   printf '%s\n' "$v" | sudo install -m 0600 -o root -g root /dev/stdin /etc/memes/<env>/backup.heartbeat-url
   sudo systemctl start memes-backup@<env>      # the check turns green
   ```
   This step and step 3 work without `memes-obs`.
6. **VPS, from `obs/`:** `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d`, then `... ps`: `alertmanager` is
   healthy. On a host that already ran `memes-obs`, both Prometheus are recreated with their rules.
7. **Uptime service:** for every environment, a GET of `https://<its hostname>/api/diagnostics/health` every few minutes,
   expecting 200 **and `"database":true` in the body** (the route answers 200 without a database too), with certificate expiry
   warnings; the same for the sites of other applications.

After changing a secret: `docker compose -p memes-obs --env-file ../env/obs.prod.env restart alertmanager`.

After copying a newer `deploy/prod` tree: rules and configuration files are read at start, and `up -d` alone does not notice that
they changed. From `obs/`:
`docker compose -p memes-obs --env-file ../env/obs.prod.env up -d --force-recreate prometheus prometheus-apps alertmanager`.

### Test the whole path

```bash
docker exec memes-obs-alertmanager-1 amtool alert add TestAlert severity=warning app=infra \
  --annotation=summary="test, ignore" --alertmanager.url=http://127.0.0.1:9093
```

The message arrives in Telegram within a minute and `RESOLVED` follows about 5 minutes later. The Watchdog check of the
heartbeat service turns green within 5 minutes of the start.

### Silence and look

```bash
am() { docker exec memes-obs-alertmanager-1 amtool "$@" --alertmanager.url=http://127.0.0.1:9093; }
am alert query                                       # what is firing
am silence add alertname=BackendDown env=it --duration=2h --author=owner --comment="release"
am silence query
am silence expire <id>
```

## Files owned elsewhere

`sshd/`, `systemd/`, `backup.sh`, `restore.sh` and `memesync-gate.py` belong to P5d-T5/T7 and P3.

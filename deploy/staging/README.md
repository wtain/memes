# Local staging stack (A0)

The real production configuration of environment `it` (Postgres, backend with `APP_STAGE=prod`, Caddy with TLS) running in Docker on
the workstation, built from overlays on `deploy/prod/compose.yaml` and `deploy/prod/edge/compose.yaml`. Design: section 13 of
`docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md`; plan:
`docs/superpowers/plans/2026-12-03-a0-staging-stack.md`. Every phase of the auth epic is accepted on this stack, not only by its
tests.

What it is for: rehearse a release, a sync and a prod-only feature against the real prod configuration before the VPS sees it. What it
is not: a second dev environment. It never touches the live dev databases except one read-only dump (`clone-dev`), and the sync tools
reach it only with `--profile staging`, whose guards refuse every live target (see [Sync profile](#the-sync-profile---profile-staging)).

## Commands (from the repo root, `.venv311`, `PYTHONIOENCODING=utf-8`)

```sh
python -m tools.staging init [--lan-ip 192.168.x.y]   # writes deploy/staging/env/staging.env (git-ignored) and the ssh keys; again: keeps both
python -m tools.staging up                            # build images + prod web build, provision, migrate, start, export the CA
python -m tools.staging export-ca                     # only copy Caddy's local root CA to state/caddy-root.crt (stack already up)
python -m tools.staging status                        # addresses and containers
python -m tools.staging down                          # remove the containers; data stays
python -m tools.staging reset                         # down -v + delete deploy/staging/state/ and the env file (type "reset staging")
python -m tools.staging clone-dev                     # dev clone database + environments/.env.it.staging(.sync), see below
                                                      # from a worktree: add --live-env-dir <main checkout>/environments
```

`up` runs, in order: `build-backend`, `build-migrate` (images `memes-backend:staging`, `memes-migrate:staging` from the current
checkout), `render-pgconf` (`provision.sh render it`), `db-up`, `provision-probe`, `provision-apply` (first provisioning only, see
below), `migrate` (the prod `migrate` service), `provision-grants`, `build-web` (`pnpm build` with `VITE_STAGE=prod`, same-origin API, into `state/web`), `stack-up`, `edge-up`,
`host-up` (the ssh host below, built from `host/`), `export-ca` (copies Caddy's local root CA,
`/data/caddy/pki/authorities/local/root.crt` of the edge project's `caddy` service, to `state/caddy-root.crt`, retrying for up to 30 s
because Caddy creates the CA on its first TLS start). A failed step stops `up` with one line `staging: step <name> failed`; `down`
removes whatever was started (the host is a service of the stack project, so the stack's `down` covers it).

`up` follows the VPS: first provisioning once, the release path after that. `provision-probe` asks the db container (as the bootstrap
superuser over its socket, like `provision.sh`) whether database `memes_it` exists and has `alembic_version`. It reads the real
database, not a marker file, so a removed volume or a first run that stopped before `migrate` is seen as it is.

- No database, or no `alembic_version` yet: first provisioning, as `deploy/prod/README.md` "First provisioning": `provision-apply`
  (`provision.sh apply it`: database, extensions, roles of `roles.it.sql`, monitor role, passwords, markers), `migrate`,
  `provision-grants`.
- A migrated database: the release path, as the VPS "Release runbook" step 2: `migrate` (`sync.release all`: migrate, grants as the
  owner, verify-grants), then `provision-grants` (the roles file as the superuser and the monitor role). `provision-apply` is skipped:
  its roles file would grant on the tables of a migration that has not run yet and stop with `relation "..." does not exist`.
- Anything else (the container is not running, psql fails): `up` stops at `provision-probe` and guesses no path.

The release path does not set passwords or create roles. Passwords only change with `reset` (which removes the database too). A
release that adds a role to the registry stops at `migrate` with `missing role`, as on the VPS ("When verify-grants fails"): the
migration is committed by then, so run `bash deploy/prod/postgres/provision.sh apply it` with `MEMES_DB_CONTAINER=memes-staging-it-db-1`,
`MEMES_PROJECT_SUBNET=172.31.13.0/24`, `MSYS_NO_PATHCONV=1` and the five `MEMES_PW_*` of `staging.env` in its environment (or `reset` and `up` again), then
`up` again.

## Runbook

### Prerequisites

- Docker Desktop (Linux containers) running.
- Git for Windows: `up` runs `deploy/prod/postgres/provision.sh` with Git Bash (the `bash` of System32 or WindowsApps is WSL's and
  cannot run `docker.exe`). OpenSSH (`ssh`, `sftp`) on `PATH`, as for the live sync.
- pnpm and the frontend dependencies installed (`pnpm install` in `Frontend/memes-frontend/`): `up` builds the web app with `VITE_STAGE=prod`.
- `.venv311`, from the repo root, with `PYTHONIOENCODING=utf-8` in the shell.
- For `clone-dev`: the live `environments/.env.it` (from a worktree, see [Running from a worktree](#running-from-a-worktree)) with
  `DATABASE_URL_READONLY`, and that read-only role able to read the sequences
  as well as the tables (pg_dump reads both). `python -m tools.dev_roles --env it --check` (read only) says whether it can; if not
  (`clone-dev` then fails with `permission denied for sequence`), the database owner runs `python -m tools.dev_roles --env it` once
  (applies `Storage/dev_roles.sql`; from a worktree add `--live-env-dir <main checkout>/environments`). Nothing else ever needs a
  write to a live database.
- The staging ports free (table under [What differs from prod](#what-differs-from-prod)); `init` checks them.
- On Windows, `init` restricts each private key in `state/keys/` (new or kept) to your account
  (`icacls <key> /inheritance:r /grant:r <USERNAME>:F`, steps `key-acl-<name>`): Windows OpenSSH refuses a key that other accounts can
  read ("Bad permissions ... Authenticated Users"). Run `init` again to fix an older state. The same way `init` restricts
  `deploy/staging/env/staging.env` (step `env-acl`) and `clone-dev` restricts `environments/.env.it.staging` and
  `environments/.env.it.staging.sync` (steps `clone-env-acl`, `clone-sync-acl`; the sync tools warn about a secrets file other
  accounts can read). `chmod 600` does that elsewhere.

### Running from a worktree

The live `environments/.env.{metal,general,it}` are git-ignored and exist only in the main checkout; never copy them into a worktree.
Point the tools at them instead:

```sh
python -m tools.staging clone-dev --live-env-dir <main checkout>/environments
python -m sync.doctor --env it --profile staging --live-env-dir <main checkout>/environments
```

`clone-dev` reads `.env.it` (and `.env.metal`/`.env.general` for the database-name check) from that directory, which must exist and
hold `.env.it` (exit 2 otherwise); the files it writes (`environments/.env.it.staging(.sync)`) stay in the worktree. Every sync command
takes `--live-env-dir` together with `--profile` (refused without one; DIR must hold `.env.it`, made absolute when parsed) for its live-database guard, and printed apply and resume
commands and `sync.run`'s steps carry it along.

### 1. Init

```sh
python -m tools.staging init                       # loopback only
python -m tools.staging init --lan-ip 192.168.x.y  # also publish HTTPS on this LAN address (for a phone)
```

A phone reaches the LAN address only if Windows Firewall lets inbound TCP to `STAGING_HTTPS_PORT` (default 18443) through; Docker
Desktop's own rules cover the Public profile only, and a home Wi-Fi is usually Private. On the workstation the dev ports already pass
through the inbound rule "Pet projects" (5173-5175, 8081-8083); add the staging port to it once, from an **admin** PowerShell:

```powershell
Set-NetFirewallRule -DisplayName 'Pet projects' -LocalPort 5173,5174,5175,8081,8082,8083,18443
(Get-NetFirewallRule -DisplayName 'Pet projects' | Get-NetFirewallPortFilter).LocalPort -join ','   # check: lists 18443
```

(`-LocalPort` replaces the whole list, so keep the existing ports in it.) Without a rule of your own:
`New-NetFirewallRule -DisplayName 'Memes staging' -Direction Inbound -Protocol TCP -LocalPort 18443 -Profile Private -Action Allow`.
Symptom when it is missing: the app shows a connection error and Caddy's access log (`/var/log/caddy/access.log` in the caddy
container) has no request from the phone.

Writes `deploy/staging/env/staging.env` (random passwords, absolute paths), generates the three ssh keys in `state/keys/` and prints a
`~/.ssh/config` block for `memes-staging-it`, `memes-staging-it-sync` and `memes-staging-it-up`. Add that block to your ssh config
once (the sync tools resolve the aliases with `ssh -G` and refuse any that does not point at the loopback). Running `init` again keeps
every existing value and key; it only fills in what is missing (for example a `--lan-ip` added later). An env file written before
a key existed is refused by every other command ("staging.env lacks <KEY>: run `python -m tools.staging init` again"); running
`init` adds the key and keeps everything else.

#### Google sign-in

The web sign-in page is at `https://<lan-ip>:18443/signin`.

Staging runs the prod backend, so it needs the three sign-in secrets. `init` generates `AUTH_STATE_SECRET` and writes
`not-configured` for `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`: the backend starts, but every sign-in lands on
`/signin?error=refused` until you fill in real values. `init` also writes `STAGING_BACKEND_CORS`, the backend's `cors` block
(env var `CORS` of `compose.staging.yaml`): `https://localhost:18443` first (the redirect URI is built from the first origin), plus
`https://<LAN address>:18443` after `init --lan-ip`; it is also the allow-list of the cookie `Origin` check. It follows
`STAGING_HTTPS_PORT` and the LAN address on every `init`.

To sign in on staging (see `deploy/prod/README.md`, "Google sign-in", for the consent screen and the Android client):

1. In the Google project, create a web client for staging with the authorized redirect URI
   `https://localhost:18443/api/auth/callback/google` (Google accepts `https` on localhost). A LAN address is not accepted as a
   redirect URI by Google, so sign in on the workstation's browser; a phone on the LAN can use the Android token exchange, which
   needs no redirect.
2. Put its id and secret into `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` in `deploy/staging/env/staging.env`, and
   your Google email into `AUTH_BOOTSTRAP_ADMIN_EMAIL` (you become the first admin at your first sign-in).
3. `python -m tools.staging up` again (recreates the backend with the new values), then open
   `https://localhost:18443/api/auth/login/google`.
4. For the Android app (optional): the Android OAuth client of the same Google project (package `com.memebrowser.app.debug` for a
   debug build, `com.memebrowser.app` for a release build; SHA-1 of the signing key, `AndroidClient/app/debug.keystore` for debug,
   see `deploy/prod/README.md`) needs no staging-specific setup; the app asks for a token for
   the staging web client id it reads from the capabilities. To also check `azp`, put the Android client id into
   `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` (empty: not checked). An env file from before auth A7a lacks that key: run `init` once
   before the next `up`.

### 2. Up

```sh
python -m tools.staging up
python -m tools.staging status    # addresses, then `docker compose ps` of both projects
```

`up` builds the backend and migrate images and the prod web build from the current checkout, provisions and migrates the staging
Postgres (database `memes_it`, the roles of `deploy/prod/sql/roles.it.sql`) and starts db, backend, metrics, host and Caddy. A rebuild
after a code change is `up` again. The database is now in state `seeding`, as a freshly provisioned VPS is.

Set the revision marker to the commit the images were built from (handshake H10 compares the relevant paths of that commit with `HEAD`; on the VPS
this is release step 3 of `deploy/prod/README.md`):

```sh
docker compose -p memes-staging-it exec -u postgres db \
    psql -X -d memes_it -c "ALTER DATABASE memes_it SET memes.revision = '<output of git rev-parse HEAD>'"
```

Do it again after every `up` from a new commit.

### 3. Clone dev

```sh
python -m tools.staging clone-dev
```

Copies the live dev `it` database, read-only, into `ocrdb_it_staging` (details under [The dev clone](#the-dev-clone-service-devclone-clone-dev))
and writes `environments/.env.it.staging` and `environments/.env.it.staging.sync`. The sync tools treat this clone as "dev", so a
staging run never reads or writes the live dev databases. Run it again for a fresh copy.

### 4. Sync into staging

Exactly the live procedure (`docs/sync/`), with `--profile staging` on every command. Reports go to `Storage/sync-state/staging-it/`,
never to the live `Storage/sync-state/it/`.

```sh
python -m sync.doctor --env it --profile staging
python -m sync.run    --env it --profile staging --first-seed     # dry run: read report.md of the printed run folder
python -m sync.run    --env it --profile staging --first-seed --apply --plan-hash <hash>
```

`--first-seed` only while the database is in state `seeding`. Once seeded, mark it serving, as step 5 of "First seed" in
`deploy/prod/README.md` does on the VPS (in PowerShell run the line in Git Bash: `& "C:\Program Files\Git\bin\bash.exe" -c '...'`); from then on `sync.run` runs without `--first-seed`:

```sh
MEMES_DB_CONTAINER=memes-staging-it-db-1 MSYS_NO_PATHCONV=1 deploy/prod/postgres/provision.sh serving it
```

`sync.run` promotes the image files too (its `files` step). The single tools work the same way, each with `--profile staging`:
`python -m sync.files promote --env it --profile staging` (dry run, then `--apply --plan-hash`), `sync.promote`, `sync.pull`,
`sync.verify`, `sync.fetch_backup`. Every apply or resume command a staging report prints already carries `--profile staging`; copy it
as printed.

`sync.verify --profile staging` reports A3 (disk) and S8 (containment) as `skipped` with reason `staging_no_container_facts`: on the VPS
both are judged from the facts files `memes-facts.py` writes (from `docker inspect` and `df`, on a systemd timer), and the staging host
container has neither docker nor that timer. Every other check runs as on the VPS, so a clean staging verify exits 0. Check the
containment by hand instead: `docker inspect memes-staging-it-backend-1` shows the read-only root, `no-new-privileges`, `cap_drop: ALL`
and loopback-only ports. The FIX commands it prints carry `--profile staging` (and `--live-env-dir`) like the apply commands.

### 5. Open it

- Browser on the workstation: `https://localhost:18443`. Caddy signs with its own local CA, whose root certificate `up` exports to
  `deploy/staging/state/caddy-root.crt` (`python -m tools.staging export-ca` exports it again without the rest of `up`). Trust that
  file (on Windows: double-click it, Install Certificate, Current User, "Trusted Root Certification Authorities"). The sync tools'
  `--profile staging` trust it without that: `deploy/staging/sync.it.yaml` sets `sync.prod.ca_file` to it (H5 and the verify https
  checks fail with `ca_file_missing` when the file is not there; empty for the live environments, which use the system store).
  The CA lives in the edge project's `caddy_data` volume: it survives `down`/`up`, and `reset` replaces it (trust the new one, `up`
  exports it). Without trusting it, `curl -k` works for quick checks.
- A phone on the LAN: run `init --lan-ip <the workstation's LAN address>` (before `up`, or `init` then `up` again), allow inbound TCP
  18443 on that address in the Windows firewall, install the same `caddy-root.crt` on the test phone (Android: Settings, Security,
  Encryption and credentials, Install a certificate, CA certificate) and open `https://<LAN address>:18443`. Use a test phone only: a
  trusted CA can sign for any site.
- The Android app on that phone: Android apps ignore user-installed CAs unless they opt in, and only **debug** builds of the app
  do (`AndroidClient/app/src/debug/res/xml/network_security_config.xml`; release builds trust the system CAs only). With the
  CA installed as above, install a debug build, add an environment in the app with the URL `https://<LAN address>:18443` (the
  address given to `init --lan-ip`) and sign in with Google from it (the token exchange, item 4 of "Google sign-in").
- Quick checks: `curl -k https://localhost:18443/api/diagnostics/capabilities` answers `"stage": "prod"` and `"environment": "it"`; a
  dev-only route such as `/api/admin/batches/runs` answers 404.

### Guest access

Staging is closed to signed-out visitors by default, like a VPS that was not opened (#342). To try guest access, set
`AUTH_ANONYMOUS_ACCESS=guest` in `deploy/staging/env/staging.env` and run `python -m tools.staging up`. A `staging.env` written
before this key existed is refused until `init` has added it (run `init` again, with the same `--lan-ip`, then edit). Empty or
`closed` closes it again, also after `up`.

With `--lan-ip`, "open" means that anyone on that LAN who trusts the certificate, or clicks through the warning, can view and
search the staging library without signing in. Close it when the trial is over.

### 6. Stop, start, remove

```sh
python -m tools.staging down     # containers go; Postgres data, the clone, the CA and state/ stay
python -m tools.staging up       # back as it was, the dev clone too once one exists (set memes.revision again only if the commit changed)
python -m tools.staging reset    # type "reset staging": down -v, deletes state/ and staging.env
```

`reset` removes both Postgres volumes, the Caddy CA, the ssh keys and every file under `state/`. It does not touch
`environments/.env.it.staging(.sync)` (the next `clone-dev` rewrites them), `Storage/sync-state/staging-it/` or your ssh config; delete
those by hand if you want them gone. After a `reset`, `init` generates new ssh keys and a new host key: remove the old
`[127.0.0.1]:12222` line from `~/.ssh/known_hosts` (`ssh-keygen -R "[127.0.0.1]:12222"`) and, after `up`, add the new one:
removing alone leaves the tunnel failing with `No ED25519 host key is known`. From the repo root in PowerShell:

```powershell
$key = ((Get-Content deploy/staging/state/host-keys/etc/ssh/ssh_host_ed25519_key.pub) -split ' ')[0..1] -join ' '
Add-Content -Encoding ascii "$env:USERPROFILE\.ssh\known_hosts" "[127.0.0.1]:12222 $key"
```

## The sync profile (`--profile staging`)

Every `sync.*` command line takes `--profile staging` except `sync.obs_tunnel` (refuses it: the observability tunnel reaches the VPS
only) and the generators (`sync.render`, `sync.roles`, `sync.backup`) and `sync.release`, which have no target. With it:

- the tracked overlay `deploy/staging/sync.it.yaml` is merged last over `environments/settings.yaml` and `settings.it.yaml`;
- dev is `environments/.env.it.staging` (never the shell or the live `.env.it`), the sync passwords come from
  `environments/.env.it.staging.sync`;
- state, lock and reports are under `Storage/sync-state/staging-it/`;
- pulled bug reports land in `deploy/staging/state/dev-bug-reports/` (`sync.pull.bug_reports.dev_dir` of the overlay; never the shell's
  `BUG_REPORTS_PATH` and never `<BASE_PATH>/bug_reports`: the `BASE_PATH` of `.env.it.staging` is the live `it` library folder, which
  the clone serves and the sync tools only read). `BUG_REPORTS_PATH` and `PATH_INGESTION_SOURCE` are removed from the process
  environment, like `DATABASE_URL` and `BASE_PATH`;
- pulled contribution uploads (auth A6) land in `deploy/staging/state/dev-contributions-inbox/` (`sync.pull.contribution_inbox.dev_dir` of
  the overlay; never the shell's `PATH_INGESTION_SOURCE`, the live library's ingestion inbox; a target overlapping it or `BASE_PATH` is
  refused). Nothing ingests that folder; empty it by hand after a check;
- the tunnel's local end is 127.0.0.1:17436 (`sync.prod.local_port`; `STAGING_TUNNEL_PORT` of `staging.env` only documents it, change
  both together).

Guards, checked before anything is opened (exit 2 with one line naming the problem): the overlay itself sets every target key (a key
left out would fall back to the live value); the three ssh aliases start with `memes-staging-` and `ssh -G` resolves them to the
loopback; `sync.prod.api_url` is a loopback URL; the local port is not a live tunnel port (16432, 16434, 16436); the state directory is
not the live one; `sync.dev.database` (`ocrdb_it_staging`) is named by no live `environments/.env.<env>` (read from `--live-env-dir DIR`
when given, e.g. `<main checkout>/environments` from a worktree), and both URLs of `environments/.env.it.staging` name it and nothing
else; `sync.pull.bug_reports.dev_dir` is under no `BASE_PATH` of those files.

## The ssh host (service `host`)

A Debian container that plays the VPS for the sync tools' `--profile staging`: on its first start `host/entrypoint.sh` runs the real
`deploy/prod/host/setup-host.sh it --admin-user staging --tunnel-key ... --verb-key ... --upload-key ... --skip-systemd` (deploy/prod
is mounted read-only; nothing of it is copied or changed), so the accounts, the sshd drop-in, the key files and `memesync-gate.py` are
those of the VPS. sshd listens on 127.0.0.1:12222 (`STAGING_SSH_PORT`). Inside, socat relays 127.0.0.1:6436 to `db:5432`, the one
target the tunnel key may forward to (as on the VPS, where Postgres publishes that loopback port).

`init` generates three ed25519 keys in `state/keys/` (`tunnel`, `verb`, `upload`; only missing ones, never replaced) and prints the
`~/.ssh/config` block for `memes-staging-it` (tunnel, `memesync-it`), `memes-staging-it-sync` (verb, `memesync-it`) and
`memes-staging-it-up` (upload, `memeup-it`), all `HostName 127.0.0.1`, `Port 12222`, `IdentitiesOnly yes`. The admin account
`staging` exists only because setup-host.sh demands one; its key's private half is thrown away, `docker exec` is the admin path.
The sshd host keys live in `state/host-keys/`, so recreating the container keeps the host key your `known_hosts` holds.

`state/files/` is one mount holding `images/`, `work/` and `retired/` (symlinked at `/srv/memes/it/{images,work,retired}`): the gate
renames from `work/` into `images/`, which fails with EXDEV across two bind mounts. `IMAGES_DIR` (the backend's images) is
`state/files/images`. Checked by `tests/staging/test_staging_host.py` (docker).

Note: handshake failing with `gate:free_space_below_floor` means the drive holding `state/files` has less free space than the gate's
floor. Staging's floor is `STAGING_GATE_FREE_FLOOR_PCT` of `staging.env` (default 2 %, applied to `[it]` of `/etc/memes/gate.conf` on
every start of the host; `up` recreates it after a change); prod keeps 10 %.

## The dev clone (service `devclone`, `clone-dev`)

The sync tools' `--profile staging` reads its dev side from `environments/.env.it.staging`, which must name the database
`ocrdb_it_staging` (`sync.dev.database` of `sync.it.yaml`) and nothing else. That database lives in the service `devclone`: the same
pinned `pgvector/pgvector:pg18-trixie` image as `db`, published on 127.0.0.1:15446 (`STAGING_DEVCLONE_PORT`), data in the named
volume `staging_devclone`, its own network (not the edge). It has the compose profile `devclone`: `up` starts it (step `devclone-up`,
after `host-up`) only once a clone exists, i.e. `environments/.env.it.staging` was written by `clone-dev`, so `down` then `up` brings
the clone back from its volume; `down` and `reset` name the profile, so they remove it (and `reset`'s `down -v` its volume).

`python -m tools.staging clone-dev` (after `init`) runs:

1. `devclone-up`: starts the service (superuser `ocr`, password `DEVCLONE_PASSWORD` of `staging.env`).
2. `devclone-dump`: `pg_dump --format=custom --no-owner --no-privileges` of the live dev `it` database, connecting with
   `DATABASE_URL_READONLY` of `environments/.env.it` and nothing else. The file is read into a dict, never exported; the write-capable
   `DATABASE_URL` is only compared (the read-only URL must differ from it, and neither may name `ocrdb_it_staging`). pg_dump and
   pg_restore run inside the devclone container (the image's own version 18 tools: the workstation needs no Postgres client, and an 18
   pg_dump reads an older server); a loopback host in the URL becomes `host.docker.internal`. The connection travels as libpq
   variables (`docker exec -e PGPASSWORD ...` takes each value from the tool's environment), never in an argument list.
3. `devclone-copy-out`: `docker cp` of the dump to `state/devclone.dump` (private data, git-ignored), kept there if a later step
   fails; deleted after a successful run.
4. `devclone-createdb`, `devclone-restore`: into a staged database `ocrdb_it_staging_new` (a leftover one is dropped first):
   `pg_restore --no-owner --no-privileges --exit-on-error --single-transaction` (objects owned by `ocr`, as on dev).
5. `devclone-readonly`: role `ocr_readonly` (password `DEVCLONE_RO_PASSWORD`, passed through `PGOPTIONS`) with CONNECT, USAGE and
   SELECT on every table and sequence of the staged database plus matching default privileges.
6. `devclone-swap`: only now `DROP DATABASE IF EXISTS ocrdb_it_staging WITH (FORCE)` and `ALTER DATABASE ocrdb_it_staging_new
   RENAME TO ocrdb_it_staging`. Running `clone-dev` again replaces the clone with a fresh copy; a run that fails before the swap
   leaves the previous clone and `environments/.env.it.staging` untouched (the message says so).
7. `devclone-cleanup`: removes the dump from the container; after a failure the tool runs it too, best effort.

Then it writes (both git-ignored, never committed) `environments/.env.it.staging` with `APP_ENV=it`, `DATABASE_URL` (`ocr`) and
`DATABASE_URL_READONLY` (`ocr_readonly`) on `127.0.0.1:15446/ocrdb_it_staging` and `BASE_PATH` = the live `it` BASE_PATH (the files
promote only reads it), and `environments/.env.it.staging.sync` with `SYNC_WRITER_PASSWORD`/`SYNC_READER_PASSWORD` =
`MEMES_PW_SYNC_W`/`MEMES_PW_SYNC_R` of `staging.env`. The live server's version (the dump source) is recorded in the acceptance
run (Task 5 of the plan).

## What differs from prod

| | prod (`it`) | staging |
|---|---|---|
| projects | `memes-it`, `memes-edge` | `memes-staging-it`, `memes-staging-edge` |
| edge network | `memes-edge` 172.30.0.0/24 (external) | `memes-staging-edge` 172.30.10.0/24 (created by `memes-staging-it`) |
| project subnet | 172.31.3.0/24 | 172.31.13.0/24 (`MEMES_PROJECT_SUBNET` hook of `provision.sh`) |
| Postgres loopback port | 6436 | 16446 |
| Caddy | 80/443 on every address, ACME | 127.0.0.1:18443 (+ the `--lan-ip` address), `tls internal` (local CA) |
| Caddy sites | `deploy/prod/edge/Caddyfile` | `deploy/staging/edge/Caddyfile`; both import `deploy/prod/edge/snippets.caddy` |
| data | `/srv/memes/it/...` | `deploy/staging/state/` (git-ignored); Postgres data in the named volumes `staging_pgdata` and `staging_devclone` (`reset` removes both) |
| backend origins (`cors`) | `environments/settings.it.prod.yaml` | `https://localhost:18443` (+ the `--lan-ip` origin), env var `CORS` from `STAGING_BACKEND_CORS` |
| Google sign-in | the `it` web client (redirect `https://<it host>/api/auth/callback/google`) | `not-configured` until you fill in a staging web client (redirect `https://localhost:18443/api/auth/callback/google`) |

**Rehearsed here and not rehearsed** (the A8 rollout, `docs/sync/vps-first-rollout.md`). Staging exercises the prod compose, the edge rules, the prod backend
(sign-in, roles, contributions, uploads), migrations and grants, the gate over ssh, the pull/promote cycle and the phone against a LAN address. It does **not**
exercise: a real sshd with `ChrootDirectory` and `setup-host.sh`, the systemd timers (backup, facts), Let's Encrypt and public DNS, XFS quotas, the Windows OpenSSH
path to a remote host, real latency and throughput, a release APK (release builds trust only system CAs, so they cannot reach this stack), and the prod web install
(`python -m tools.prod_web`; staging serves the build from `state/web`). The host layer is rehearsed on a throw-away Linux machine first
(`docs/superpowers/reviews/2026-12-07-a8-linux-host-rehearsal.md`).

The ssh host uses 12222, the dev clone 15446, the sync tunnel's local end 17436 (only while a `--profile staging` sync command
runs). `init` refuses a busy port
and the always-on dev ports (8081-8083, 5173-5175, 5432/5434/5436), the sync tunnels (16432/16434/16436), 19090 and 3300.

Every staging port binds 127.0.0.1, except the Caddy HTTPS port, which also binds the `--lan-ip` address (through
`edge/compose.lan.yaml`) when one was given.

## Files

- `compose.staging.yaml`: overlay of the prod stack (edge network, trusted proxy subnet) plus the services `host` and `devclone`.
- `edge/compose.staging.yaml`, `edge/compose.lan.yaml`, `edge/Caddyfile`: overlay and sites of the edge.
- `env/staging.env.example`: the keys; `env/staging.env` (written by `init`, never committed) holds the passwords and the sign-in secrets.
- `host/`: Dockerfile (debian:trixie-slim pinned by digest) and entrypoint of the ssh host.
- `state/`: `pgconf/`, `files/{images,work,retired}/`, `bug-reports/`, `logs/{backend,postgres,caddy}/`, `web/`, `web-unused/`,
  `keys/` (the three ssh keypairs), `host-keys/` (the host's sshd keys).
- `sync.it.yaml`: the `--profile staging` overlay of the sync tools.

# Local staging stack (A0)

The real production configuration of environment `it` (Postgres, backend with `APP_STAGE=prod`, Caddy with TLS) running in Docker on
the workstation, built from overlays on `deploy/prod/compose.yaml` and `deploy/prod/edge/compose.yaml`. Design: section 13 of
`docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md`; plan:
`docs/superpowers/plans/2026-12-03-a0-staging-stack.md`. (Task 5 of that plan completes this page.)

## Commands (from the repo root, `.venv311`, `PYTHONIOENCODING=utf-8`)

```sh
python -m tools.staging init [--lan-ip 192.168.x.y]   # writes deploy/staging/env/staging.env (git-ignored) and the ssh keys; again: keeps both
python -m tools.staging up                            # build images + prod web build, provision, migrate, start
python -m tools.staging status                        # addresses and containers
python -m tools.staging down                          # remove the containers; data stays
python -m tools.staging reset                         # down -v + delete deploy/staging/state/ and the env file (type "reset staging")
python -m tools.staging clone-dev                     # dev clone database + environments/.env.it.staging(.sync), see below
```

`up` runs, in order: `build-backend`, `build-migrate` (images `memes-backend:staging`, `memes-migrate:staging` from the current
checkout), `render-pgconf` (`provision.sh render it`), `db-up`, `provision-apply`, `migrate` (the prod `migrate` service),
`provision-grants`, `build-web` (`pnpm build` with `VITE_STAGE=prod`, same-origin API, into `state/web`), `stack-up`, `edge-up`,
`host-up` (the ssh host below, built from `host/`). A failed step stops `up` with one line `staging: step <name> failed`; `down`
removes whatever was started (the host is a service of the stack project, so the stack's `down` covers it).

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

## The dev clone (service `devclone`, `clone-dev`)

The sync tools' `--profile staging` reads its dev side from `environments/.env.it.staging`, which must name the database
`ocrdb_it_staging` (`sync.dev.database` of `sync.it.yaml`) and nothing else. That database lives in the service `devclone`: the same
pinned `pgvector/pgvector:pg18-trixie` image as `db`, published on 127.0.0.1:15446 (`STAGING_DEVCLONE_PORT`), data in the named
volume `staging_devclone`, its own network (not the edge). It has the compose profile `devclone`, so `up` never starts it; `down` and
`reset` name the profile, so they remove it (and `reset`'s `down -v` its volume).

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

The ssh host uses 12222, the dev clone 15446. Port reserved for a later task: 17436 (sync tunnel). `init` refuses a busy port
and the always-on dev ports (8081-8083, 5173-5175, 5432/5434/5436), the sync tunnels (16432/16434/16436), 19090 and 3300.

Every staging port binds 127.0.0.1, except the Caddy HTTPS port, which also binds the `--lan-ip` address (through
`edge/compose.lan.yaml`) when one was given.

## Files

- `compose.staging.yaml`: overlay of the prod stack (edge network, trusted proxy subnet) plus the services `host` and `devclone`.
- `edge/compose.staging.yaml`, `edge/compose.lan.yaml`, `edge/Caddyfile`: overlay and sites of the edge.
- `env/staging.env.example`: the keys; `env/staging.env` (written by `init`, never committed) holds the passwords.
- `host/`: Dockerfile (debian:trixie-slim pinned by digest) and entrypoint of the ssh host.
- `state/`: `pgconf/`, `files/{images,work,retired}/`, `bug-reports/`, `logs/{backend,postgres,caddy}/`, `web/`, `web-unused/`,
  `keys/` (the three ssh keypairs), `host-keys/` (the host's sshd keys).
- `sync.it.yaml`: the `--profile staging` overlay of the sync tools.

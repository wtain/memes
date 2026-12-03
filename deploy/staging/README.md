# Local staging stack (A0)

The real production configuration of environment `it` (Postgres, backend with `APP_STAGE=prod`, Caddy with TLS) running in Docker on
the workstation, built from overlays on `deploy/prod/compose.yaml` and `deploy/prod/edge/compose.yaml`. Design: section 13 of
`docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md`; plan:
`docs/superpowers/plans/2026-12-03-a0-staging-stack.md`. (Task 5 of that plan completes this page.)

## Commands (from the repo root, `.venv311`, `PYTHONIOENCODING=utf-8`)

```sh
python -m tools.staging init [--lan-ip 192.168.x.y]   # writes deploy/staging/env/staging.env (git-ignored); again: keeps values
python -m tools.staging up                            # build images + prod web build, provision, migrate, start
python -m tools.staging status                        # addresses and containers
python -m tools.staging down                          # remove the containers; data stays
python -m tools.staging reset                         # down -v + delete deploy/staging/state/ and the env file (type "reset staging")
```

`up` runs, in order: `build-backend`, `build-migrate` (images `memes-backend:staging`, `memes-migrate:staging` from the current
checkout), `render-pgconf` (`provision.sh render it`), `db-up`, `provision-apply`, `migrate` (the prod `migrate` service),
`provision-grants`, `build-web` (`pnpm build` with `VITE_STAGE=prod`, same-origin API, into `state/web`), `stack-up`, `edge-up`.
A failed step stops `up` with one line `staging: step <name> failed`; `down` removes whatever was started.

## What differs from prod

| | prod (`it`) | staging |
|---|---|---|
| projects | `memes-it`, `memes-edge` | `memes-staging-it`, `memes-staging-edge` |
| edge network | `memes-edge` 172.30.0.0/24 (external) | `memes-staging-edge` 172.30.10.0/24 (created by `memes-staging-it`) |
| project subnet | 172.31.3.0/24 | 172.31.13.0/24 (`MEMES_PROJECT_SUBNET` hook of `provision.sh`) |
| Postgres loopback port | 6436 | 16446 |
| Caddy | 80/443 on every address, ACME | 127.0.0.1:18443 (+ the `--lan-ip` address), `tls internal` (local CA) |
| Caddy sites | `deploy/prod/edge/Caddyfile` | `deploy/staging/edge/Caddyfile`; both import `deploy/prod/edge/snippets.caddy` |
| data | `/srv/memes/it/...` | `deploy/staging/state/` (git-ignored); Postgres data in the named volume `staging_pgdata` (`reset` removes it) |

Ports reserved for later tasks: 12222 (ssh host container), 15446 (dev clone Postgres), 17436 (sync tunnel). `init` refuses a busy port
and the always-on dev ports (8081-8083, 5173-5175, 5432/5434/5436), the sync tunnels (16432/16434/16436), 19090 and 3300.

Every staging port binds 127.0.0.1, except the Caddy HTTPS port, which also binds the `--lan-ip` address (through
`edge/compose.lan.yaml`) when one was given.

## Files

- `compose.staging.yaml`: overlay of the prod stack (edge network, trusted proxy subnet).
- `edge/compose.staging.yaml`, `edge/compose.lan.yaml`, `edge/Caddyfile`: overlay and sites of the edge.
- `env/staging.env.example`: the keys; `env/staging.env` (written by `init`, never committed) holds the passwords.
- `state/`: `pgconf/`, `images/`, `bug-reports/`, `logs/{backend,postgres,caddy}/`, `web/`, `web-unused/`, `keys/`.
- `sync.it.yaml`: the `--profile staging` overlay of the sync tools.

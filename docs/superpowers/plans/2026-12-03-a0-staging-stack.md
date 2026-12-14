# A0 Local Staging Stack Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the real production stack of environment `it` (Postgres, backend with `APP_STAGE=prod`, Caddy with TLS, a VPS-like ssh host with the gate) on the workstation, seeded from a clone of the dev `it` database through the real sync tools.

**Architecture:** `deploy/staging/` holds compose overlays on top of `deploy/prod/compose.yaml` and `deploy/prod/edge/compose.yaml`, a staging Caddyfile that imports the same site snippet as prod, a host container (sshd + `setup-host.sh` + the gate), and a dev-clone Postgres. `python -m tools.staging` drives init/up/down/reset/status/clone-dev. The sync tools gain `--profile staging`, which swaps in staging settings and secrets and refuses anything that could reach the live dev databases or the VPS.

**Tech Stack:** Docker Compose v2, Caddy 2.10 (`tls internal`), pgvector/pgvector:pg18, debian:trixie-slim + openssh-server, Python 3.11 stdlib + the existing `sync/` package, pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-auth-and-roles/2026-12-03-auth-and-roles-design.md` (section 13, layer 3) and `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md` (decisions made while planning).

## Global Constraints

- Staging runs environment `it` only: `APP_ENV=it`, `APP_STAGE=prod`, roles from `deploy/prod/sql/roles.it.sql`, marker `memes.environment = 'it'`.
- Reuse, never fork: services come from `deploy/prod/compose.yaml` and `deploy/prod/edge/compose.yaml` through `-f` overlays; the site rules come from one shared snippet file. Prod behaviour must not change (all `tests/sync/test_prod_*.py` keep passing).
- Never bind the always-on dev ports (8081-8083, 5173-5175, 5432/5434/5436), the sync tunnel ports (16432/16434/16436), 19090 or 3300 (`environments/Environments.md`). Staging defaults: HTTPS 18443, host sshd 12222, dev clone Postgres 15446, staging db loopback 16446, staging sync tunnel local port 17436. `init` checks each is free and fails naming the busy one.
- Every staging port binds 127.0.0.1 only, except the Caddy HTTPS port, which also binds the LAN address given at `init --lan-ip` (for the phone), and only when given.
- Docker project names: `memes-staging-it` (stack), `memes-staging-edge` (Caddy); networks `memes-staging-edge` (subnet 172.30.10.0/24) and the stack's internal network 172.31.13.0/24. Nothing named `memes-edge` or `memes-it` is ever created on the workstation.
- Secrets live only in untracked files: `deploy/staging/env/staging.env` and `environments/.env.it.staging` and `environments/.env.it.staging.sync` (all git-ignored; `init` refuses to write a path git tracks). Passwords match `[A-Za-z0-9+/=_.~-]{24,}`.
- The sync `staging` profile must refuse: an ssh alias that does not start with `memes-staging-`; an alias whose `ssh -G` HostName is not `127.0.0.1`/`localhost`; a `sync.dev.database` equal to the database name of `DATABASE_URL` in the live `environments/.env.<env>`.
- The dev clone is filled with `pg_dump` through `DATABASE_URL_READONLY` of `environments/.env.it` only; nothing in this plan writes to a live dev database.
- Windows workstation: shell scripts run in Git Bash; Python under `.venv311`; set `PYTHONIOENCODING=utf-8`.

## Review Focus

- **A sync command run without `--profile staging` while the staging files exist**: must behave exactly as today (live settings), never pick up staging files implicitly. Test in Task 1.
- **`--profile staging` with a missing or partial overlay** (no `prod.ssh_alias`, or `dev.database` empty): fails with exit 2 naming the key, before any connection. Test in Task 1.
- **`init` run twice**: keeps the existing passwords and ports (it would otherwise orphan the initialised Postgres volume); only `reset` regenerates. Test in Task 2.
- **Docker daemon not running / image pull without network**: `up` stops with one line naming the step, no stack trace, and leaves nothing half-started that `down` cannot remove. Test in Task 2 (fake runner).
- **The staging Caddy answers a request for an unknown Host header** (e.g. the phone using an IP not given at init): no fall-through to the SPA of another site; Caddy's default 404/TLS error is fine. Checked in Task 5's acceptance list.

---

### Task 1: `--profile staging` for the sync tools

**Files:**
- Modify: `sync/config.py` (`load_sync_settings`, `SyncSettings`, `load_settings`, `load_secrets`, new `add_profile_argument`, new `check_profile_targets`)
- Modify: `sync/connect.py` (`load_dev_urls`, `dev_ro`, `dev_rw` take the profile)
- Modify: every CLI that calls `load_settings`: `sync/doctor.py`, `sync/fetch_backup.py`, `sync/files/promote.py`, `sync/obs_tunnel.py` (refuses the staging profile: obs is VPS-only), `sync/promote/cli.py`, `sync/pull/cli.py`, `sync/run/cli.py`, `sync/verify/cli.py`
- Create: `deploy/staging/sync.it.yaml`
- Modify: `.gitignore` (`environments/.env.*.staging`, `environments/.env.*.staging.sync`, `deploy/staging/env/*.env`, `deploy/staging/state/`)
- Test: `tests/sync/test_profile.py`

**Interfaces:**
- Produces: `load_settings(env: str, root: Path | None = None, profile: str | None = None) -> SyncSettings`; `SyncSettings.profile: str | None`; `PROFILES = ("staging",)`; `add_profile_argument(parser: argparse.ArgumentParser) -> None` (adds `--profile {staging}`, default None); `load_secrets(env, root=None, profile=None)` reads `environments/.env.<env>.<profile>.sync` when profile is set; `load_dev_urls(env, base_dir=None, profile=None)` loads `environments/.env.<env>.<profile>` when profile is set; `check_profile_targets(settings: SyncSettings, ssh_resolver: Callable[[str], str] = resolve_ssh_hostname) -> None` raising `ConfigError` (exit 2).
- `deploy/staging/sync.it.yaml` holds a top-level `sync:` block merged LAST: `dev.database: ocrdb_it_staging`, `prod.database: memes_it`, `prod.writer_role: memes_it_sync_w`, `prod.reader_role: memes_it_sync_r` (the names in `deploy/prod/sql/roles.it.sql`), `prod.ssh_alias: memes-staging-it`, `prod.gate_alias: memes-staging-it-sync`, `prod.upload_alias: memes-staging-it-up`, `prod.local_port: 17436`, `prod.pg_host: 127.0.0.1`, `prod.pg_port: 6436` (as on the VPS: the host container forwards its loopback 6436 to `db:5432`, Task 3), `prod.api_url: https://localhost:18443`, `state_dir: Storage/sync-state/staging-{env}`.

- [ ] **Step 1: Write the failing tests** in `tests/sync/test_profile.py` (temporary `root` with fake `environments/` and `deploy/staging/` files, fake ssh resolver):

```python
def test_no_profile_ignores_staging_files(tmp_root):            # staging overlay present, profile None
    s = load_settings("it", root=tmp_root)
    assert s.profile is None and s.get("prod.ssh_alias") == "memes-prod-it"

def test_staging_profile_overlays_last(tmp_root):
    s = load_settings("it", root=tmp_root, profile="staging")
    assert s.get("prod.ssh_alias") == "memes-staging-it" and s.get("prod.local_port") == 17436
    assert s.get("tunnel.connect_timeout_s") == 20              # untouched keys still come from settings.yaml

def test_unknown_profile_rejected(tmp_root):
    with pytest.raises(ConfigError): load_settings("it", root=tmp_root, profile="prod")

def test_staging_secrets_file_name(tmp_root):
    assert load_secrets("it", root=tmp_root, profile="staging")["SYNC_WRITER_PASSWORD"] == "staging-pw"

@pytest.mark.parametrize("alias,host,ok", [
    ("memes-staging-it", "127.0.0.1", True), ("memes-staging-it", "localhost", True),
    ("memes-prod-it", "127.0.0.1", False), ("memes-staging-it", "203.0.113.5", False)])
def test_targets_must_be_local_staging_aliases(tmp_root, alias, host, ok): ...   # check_profile_targets with resolver -> host

def test_dev_database_must_differ_from_live(tmp_root):          # live .env.it DATABASE_URL db name == ocrdb_it_staging
    with pytest.raises(ConfigError, match="live dev database"): check_profile_targets(...)

def test_missing_overlay_key_exits_2(tmp_root):                 # overlay without prod.ssh_alias
    with pytest.raises(ConfigError, match="sync.prod.ssh_alias"): check_profile_targets(...)

def test_every_sync_cli_accepts_profile():                      # each CLI's build_parser()/parser has --profile
    ...

def test_obs_tunnel_refuses_staging_profile(): ...
```

- [ ] **Step 2: Run** `pytest tests/sync/test_profile.py -v` — expected FAIL (no `profile` parameter).
- [ ] **Step 3: Implement** the interfaces above. `resolve_ssh_hostname(alias)` runs `[ssh_bin, "-G", alias]` and returns the `hostname` line's value. Each CLI calls `add_profile_argument`, passes `args.profile` to `load_settings`, and, when a profile is set, calls `check_profile_targets` before opening anything. The tunnel/gate/upload code needs no change: it reads the aliases and ports from settings.
- [ ] **Step 4: Run** `pytest tests/sync/ -v` — expected PASS (the whole root: other sync tests must be unaffected).
- [ ] **Step 5: Commit** `feat(sync): --profile staging with local-only target guards`.

### Task 2: Staging stack definition and `tools.staging` init/up/down/reset/status

**Files:**
- Create: `deploy/prod/edge/snippets.caddy` (the `quiet_log` and `memes_site` snippets moved verbatim out of `deploy/prod/edge/Caddyfile`)
- Modify: `deploy/prod/edge/Caddyfile` (global options and site blocks stay; `import snippets.caddy` before the sites); `deploy/prod/edge/compose.yaml` (also mount `./snippets.caddy:/etc/caddy/snippets.caddy:ro`)
- Modify: `deploy/prod/postgres/provision.sh` (`subnet_of` honours `MEMES_PROJECT_SUBNET` when set, documented as a test/staging hook like `MEMES_DB_CONTAINER`)
- Create: `deploy/staging/compose.staging.yaml` (overlay of `deploy/prod/compose.yaml`), `deploy/staging/edge/compose.staging.yaml` (overlay of the edge compose), `deploy/staging/edge/Caddyfile`, `deploy/staging/env/staging.env.example`, `deploy/staging/README.md`
- Create: `tools/staging.py` (CLI) and `tools/staging_steps.py` (pure step builders, no subprocess calls)
- Test: `tests/staging/__init__.py`, `tests/staging/test_staging_definition.py`, `tests/staging/test_staging_cli.py`

**Interfaces:**
- Produces: `python -m tools.staging {init,up,down,reset,status} [--lan-ip IP]`; `tools.staging_steps.up_steps(cfg: StagingConfig) -> list[Step]` where `Step = (name: str, argv: list[str], env: dict[str, str])`; `StagingConfig` loaded from `deploy/staging/env/staging.env` (`load_config(path) -> StagingConfig`); `Runner` protocol `run(step) -> int` (real: subprocess; tests: fake).
- State directory `deploy/staging/state/` (git-ignored): `pgdata/`, `pgconf/`, `images/` (bind of the dev `it` BASE_PATH copy target, filled by the sync files promote, not by this task), `bug-reports/`, `logs/{backend,postgres,caddy}`, `web/`, `keys/`.
- Image tags: `memes-backend:staging`, `memes-migrate:staging` (built from `Dockerfile.backend` / `Dockerfile.migrate` at the current checkout).

- [ ] **Step 1: Write the failing definition tests** (`tests/staging/test_staging_definition.py`, YAML-level, no Docker):
  - `test_overlay_only_adds_staging_values`: merging `deploy/prod/compose.yaml` + `deploy/staging/compose.staging.yaml` (a small dict-merge helper following compose rules for maps) keeps every prod service's `read_only`, `cap_drop`, `security_opt`; backend `APP_STAGE == "prod"`, `APP_ENV` from `MEMES_ENV` (`it` in the example env).
  - `test_no_port_binds_beyond_loopback`: every `ports` entry in both merged files starts with `127.0.0.1:` or `${STAGING_LAN_BIND`… (the LAN bind is the only variable host part).
  - `test_network_names_are_staging_only`: edge network name `memes-staging-edge`; no `memes-edge`.
  - `test_staging_caddyfile_imports_shared_snippet`: `deploy/staging/edge/Caddyfile` contains `import snippets.caddy` and `import memes_site it api-it`, `tls internal`, and no `basic_auth`.
  - `test_prod_caddyfile_unchanged_in_effect`: the concatenation of `snippets.caddy` + prod `Caddyfile` minus the import line equals the pre-change file (store the pre-change file's sha256 in the test, computed in Step 3 before editing).
  - `test_example_env_has_every_variable`: every `${VAR:?…}` in the merged compose files has a line in `staging.env.example`.
- [ ] **Step 2: Write the failing CLI tests** (`tests/staging/test_staging_cli.py`, fake runner and fake port prober):
  - `test_init_writes_env_with_defaults_and_random_passwords` (ports 18443/12222/15446/16446/17436; five passwords matching the pattern; file not tracked by git)
  - `test_init_twice_keeps_values`; `test_init_refuses_busy_port_naming_it`; `test_init_refuses_tracked_path`
  - `test_up_step_order`: names equal `["build-backend", "build-migrate", "render-pgconf", "db-up", "provision-apply", "migrate", "provision-grants", "build-web", "stack-up", "edge-up", "host-up"]`; `provision-*` steps carry `MEMES_DB_CONTAINER` and `MEMES_PROJECT_SUBNET=172.31.13.0/24`; `build-web` runs `pnpm build` with `VITE_STAGE=prod` into `state/web`.
  - `test_up_stops_at_first_failure_with_one_line` (fake runner fails `db-up`: exit 1, stderr has `staging: step db-up failed`, no traceback)
  - `test_down_and_reset_targets`: `down` = compose `down` for both projects (no `-v`); `reset` = `down -v` + removal of `deploy/staging/state/` + the env file, after a typed confirmation `reset staging` (refused otherwise).
- [ ] **Step 3: Run** `pytest tests/staging/ -v` — FAIL. Record the sha256 of the current `deploy/prod/edge/Caddyfile` into `test_prod_caddyfile_unchanged_in_effect`.
- [ ] **Step 4: Implement** the files listed. The staging Caddyfile: global options copied from prod minus `email` (no ACME), plus `local_certs`; one site `https://localhost:{$STAGING_HTTPS_PORT}` and, when `STAGING_LAN_HOST` is set, `https://{$STAGING_LAN_HOST}:{$STAGING_HTTPS_PORT}`, each `tls internal` and `import memes_site it api-it`. The staging edge overlay maps only `{$STAGING_HTTPS_PORT}:443` (loopback, and the LAN bind when set), mounts `state/web` at `/srv/memes/it/web` and the shared snippet. `tools/staging.py` is argparse + `Runner`; all argv construction lives in `tools/staging_steps.py`.
- [ ] **Step 5: Run** `pytest tests/staging/ tests/sync/ -v` — PASS (includes the prod Caddy/compose guards).
- [ ] **Step 6: Commit** `feat(staging): staging stack overlays, shared Caddy snippet, tools.staging`.

### Task 3: VPS-like host container (sshd, accounts, gate)

**Files:**
- Create: `deploy/staging/host/Dockerfile` (debian:trixie-slim pinned by digest, `openssh-server openssh-client python3 findutils procps socat`), `deploy/staging/host/entrypoint.sh`
- Modify: `deploy/staging/compose.staging.yaml` (service `host`: build `deploy/staging/host`, port `127.0.0.1:${STAGING_SSH_PORT}:22`, networks `internal`; volumes: `state/images` → `/srv/memes/it/images`, `state/bug-reports` → `/srv/memes/it/bug-reports`, `deploy/prod` read-only at `/opt/deploy/prod`, `state/keys/*.pub` read-only)
- Modify: `tools/staging.py`, `tools/staging_steps.py` (`init` generates three ed25519 keypairs in `state/keys/` with `ssh-keygen -N ""` and prints the `~/.ssh/config` block for `memes-staging-it`, `memes-staging-it-sync`, `memes-staging-it-up`: `HostName 127.0.0.1`, `Port 12222`, `IdentityFile`, `IdentitiesOnly yes`, `User` per account as `setup-host.sh` names them)
- Test: `tests/staging/test_staging_host.py` (docker-marked: skips without a daemon or without the image locally, like `tests/integration/sync/test_host_container.py`)

**Interfaces:**
- Consumes: `deploy/prod/host/setup-host.sh it --admin-user staging --tunnel-key FILE --verb-key FILE --upload-key FILE --skip-systemd` (unchanged), `deploy/prod/memesync-gate.py`, the `deploy/prod/sshd/*` templates.
- Produces: an sshd on 127.0.0.1:12222 configured exactly as on the VPS: the tunnel key may only forward to 127.0.0.1:6436 (which `socat TCP-LISTEN:6436,bind=127.0.0.1,fork,reuseaddr TCP:db:5432` inside the container relays to the staging Postgres), the verb key reaches only the gate, the upload key is the chrooted sftp account.

- [ ] **Step 1: Write the failing test** `test_host_accounts_match_prod_rules`: build the image, start it with the three generated public keys, then from inside the container (as `tests/integration/sync/ssh_container_checks.sh` does) assert: tunnel key `-L` to `127.0.0.1:6436` allowed (and reaches Postgres through socat) and to any other target refused; verb key runs `pull-list` through the gate and a shell command is refused; upload key lands in the chroot; password auth refused.
- [ ] **Step 2: Run** `pytest tests/staging/test_staging_host.py -v -m docker` — FAIL (no Dockerfile).
- [ ] **Step 3: Implement** the Dockerfile and entrypoint (runs `setup-host.sh` once on first start (marker file), starts the socat relay, then `exec /usr/sbin/sshd -D -e`). `setup-host.sh` is not modified.
- [ ] **Step 4: Run** `pytest tests/staging/ -v -m docker` and `pytest tests/integration/sync/test_host_container.py -v` — PASS.
- [ ] **Step 5: Commit** `feat(staging): VPS-like ssh host container with the real gate`.

### Task 4: Dev clone database and `clone-dev`

**Files:**
- Modify: `deploy/staging/compose.staging.yaml` (service `devclone`: same pgvector image as dev `it` uses (read its version from `SELECT version()` on the clone source in Step 3, record it in README), port `127.0.0.1:${STAGING_DEVCLONE_PORT}:5432`, volume `state/devclone`, no edge network)
- Modify: `tools/staging.py`, `tools/staging_steps.py` (`clone-dev` subcommand)
- Test: `tests/staging/test_staging_clone.py`

**Interfaces:**
- Produces: `python -m tools.staging clone-dev` which (1) reads `DATABASE_URL_READONLY` and `BASE_PATH` from `environments/.env.it` without exporting them, (2) runs `pg_dump --format=custom --no-owner --no-privileges` through it into `state/devclone.dump`, (3) creates database `ocrdb_it_staging` in `devclone` and restores into it, (4) creates `ocr_readonly` there with SELECT grants, (5) writes `environments/.env.it.staging` with `APP_ENV=it`, `DATABASE_URL` and `DATABASE_URL_READONLY` pointing at 127.0.0.1:15446/ocrdb_it_staging, and `BASE_PATH` = the live `it` BASE_PATH (the files promote only reads it), and `environments/.env.it.staging.sync` with the `SYNC_WRITER_PASSWORD`/`SYNC_READER_PASSWORD` from `staging.env`.

- [ ] **Step 1: Write failing tests** (fake runner): `test_clone_uses_readonly_url_only` (no step argv or env contains the live `DATABASE_URL` value; the dump step's URL equals `DATABASE_URL_READONLY`); `test_clone_refuses_when_readonly_url_missing`; `test_written_env_points_at_devclone_and_untracked`; `test_clone_target_name_differs_from_live_db_name` (refuses if the live DB is itself named `ocrdb_it_staging`).
- [ ] **Step 2: Run** `pytest tests/staging/test_staging_clone.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/staging/ -v` — PASS.
- [ ] **Step 5: Commit** `feat(staging): dev-side clone database for sync rehearsal`.

### Task 5: Docs, port table and the acceptance run

**Files:**
- Modify: `deploy/staging/README.md` (full runbook: prerequisites (Docker Desktop, Git Bash, pnpm), `init` → add the printed ssh config → `up` → `clone-dev` → `python -m sync.run --env it --profile staging` → read the report → `--apply --plan-hash` → `python -m sync.files promote --env it --profile staging` → open `https://localhost:18443` (trust Caddy's root CA: `docker compose -p memes-staging-edge exec caddy cat /data/caddy/pki/authorities/local/root.crt`), the phone (LAN IP at init, install the CA on the test phone), `down`/`reset`)
- Modify: `environments/Environments.md` (a "Staging (workstation, Docker)" table with the five default ports and the project/network names; "agents must not bind them while staging is up")
- Modify: `docs/sync/commands.md` (the `--profile staging` flag and its guards), `CLAUDE.md` (one line under "Dev/prod data sync": staging profile and `python -m tools.staging`), `docs/superpowers/specs/2026-12-03-auth-and-roles/tracker.md` (A0 status)
- Create: `docs/superpowers/reviews/2026-12-03-a0-staging-acceptance.md` (filled by the controller during Step 2)

- [ ] **Step 1: Write the docs** above.
- [ ] **Step 2: Acceptance run (controller, not a subagent; needs Docker and the owner's go-ahead for the `clone-dev` read of the live `it` database through the read-only role).** Run the README end to end and record each result in the acceptance file:
  - `up` completes; `status` shows db, backend, metrics, host, caddy, devclone healthy.
  - `sync.doctor --env it --profile staging` passes; `sync.run` dry run writes a report; apply with the plan hash seeds; files promote copies the images; `sync.verify --profile staging` has no errors.
  - `curl -k https://localhost:18443/api/diagnostics/capabilities` answers `stage: prod, environment: it`; `/api/admin/batches/runs` answers 404; a PUT to `/api/images/x` answers 404 at the edge; the SPA loads and a search returns results.
  - A request with an unknown Host (`curl -k --resolve other.test:18443:127.0.0.1 https://other.test:18443/`) gets no site content.
  - `sync.pull --env it --profile staging` dry run reads class P tables from staging and plans only the clone.
  - `git status` shows no secret file; `down` then `up` keeps the data; `reset` removes everything.
- [ ] **Step 3: Commit** `docs(staging): runbook, port table, acceptance record`.

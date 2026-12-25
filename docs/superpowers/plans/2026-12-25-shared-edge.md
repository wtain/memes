# Shared edge and VPS bring-up: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use `- [ ]`.

**Goal:** one Caddy that other repositories' apps can plug into, then `it` running on the VPS.
**Architecture:** Caddy imports one file per app from `/srv/edge/sites.d/` and joins a second network, `edge-apps`.
**Stack:** Caddy 2.10, Docker Compose, Bash, pytest.
**Spec:** `docs/superpowers/specs/2026-12-25-shared-edge-for-other-apps-design.md` (branch `feat/shared-edge`, worktree `.claude/worktrees/shared-edge`)

## Global constraints

- `edge-apps` is `172.30.1.0/24`; other apps never join `memes-edge` and publish no port.
- The repo is public: no server address or address-bearing hostname is committed.
- You run every `sudo` command and type every secret. Log rules of the Caddyfile stay as they are.

## Review focus

- A site file that reuses a memes hostname is refused, and the live config stays.
- A bad app name (`../x`, empty, uppercase) is refused before anything is written.
- An empty or missing-files `sites.d` still lets Caddy start.
- A second app's install leaves the first app's file untouched.
- A site file can still proxy to `api-it`, because Caddy sees both networks: the guide says to read a file before installing it.

### Task 1: Caddy loads site files

Files: `deploy/prod/edge/{Caddyfile,compose.yaml}`, `deploy/prod/host/setup-host.sh`, `deploy/staging/edge/{compose.staging.yaml,sites.d/.gitkeep}`, `deploy/prod/README.md`, `tests/sync/{test_prod_compose,test_prod_caddy_container,test_prod_host,caddy_helpers}.py`.

- [ ] Commit this plan to `docs/superpowers/plans/2026-12-25-shared-edge.md`; set the spec to `implementation` and link it.
- [ ] Failing tests: Caddy's networks are `["edge", "apps"]`; `apps` is `{name: edge-apps, external: true}`; it mounts `/srv/edge/sites.d:/etc/caddy/sites.d:ro`; an empty folder validates; an added site answers.
- [ ] Add `import sites.d/*.caddy` at the end of the Caddyfile, plus the mount and network.
- [ ] `setup-host.sh` creates `/srv/edge/sites.d` (root, 0755) and `edge-apps`, safe to re-run.
- [ ] Staging overlay keeps only its own network and mounts the empty tracked folder.
- [ ] Run `pytest tests/sync/` and `pytest tests/staging/`; commit.

### Task 2: `install-site.sh`

Files: create `deploy/prod/host/install-site.sh` and `tests/sync/test_install_site.py`.

- [ ] Interface: `install-site.sh <app> <file>` or `<app> --remove`; `<app>` matches `^[a-z0-9][a-z0-9-]{0,30}$`; `EDGE_SITES_DIR` overrides the folder in tests.
- [ ] Failing tests: valid file installed; syntax error and duplicate hostname leave the folder unchanged; bad names refused; remove works; a failed reload restores the previous file.
- [ ] Implement: validate a temporary copy of all site files with a one-off container of the pinned image and `env/edge.prod.env`, then move into place and `caddy reload` in the running edge.
- [ ] Run the tests; commit.

### Task 3: guide for other repositories

- [ ] `deploy/prod/edge/APPS.md`: site file example, compose `edge-apps` example with a unique alias, install and remove commands, inherited limits (60 s write timeout, no access log unless `import quiet_log`). Link it from the README; commit.

### Task 4: bring up the VPS

- [ ] You: `ufw` (22, 80, 443), key-only ssh without root login, automatic updates, fail2ban, UTC, 4 GB swap. I give exact commands; test a second login before closing the first.
- [ ] Me: copy `deploy/prod` to the VPS. You: run `setup-host.sh` for all three environments (the edge needs their folders), with sync keys you generate.
- [ ] Me, after asking you: build the backend and migrate images at a clean commit and load them on the VPS.
- [ ] You: fill `env/it.prod.env` (placeholder Google values, real `AUTH_STATE_SECRET`), then Postgres, migrate, backend (runbook section 5, steps 2-4).
- [ ] Edge: `IT_HOST` is the `sslip.io` name; metal and general get `http://<env>.invalid` so no certificates are requested.
- [ ] Check: `https://<it-host>/api/diagnostics/health` answers, only 22/80/443 are open from outside, and `docker stats` and `free -h` are recorded.
- [ ] Web build and first seed: match dev's database revision and Postgres image first, then a dry run; you read the report before `--apply`. If the sync refuses the uncommitted `api_url`, stop and decide then.
- [ ] Write what differed into `docs/sync/vps-first-rollout.md`; commit.

Not in this plan: Google sign-in, `general`, `metal`, observability. They follow once there is a domain and the memory numbers.

# A0 staging stack: acceptance run

Plan: `docs/superpowers/plans/2026-12-03-a0-staging-stack.md` (Task 5, Step 2). Run by the controller on the owner's workstation,
2026-12-03/04, branch `feat/auth-a0-staging`. Owner go-ahead given for the `~/.ssh/config` entries and the read-only `clone-dev`.

## Before the run (owner requests)

- Backups of the three live dev databases with `Storage/backup.cmd`: `Storage/backups/ocrdb-2026-12-04-{metal,general,it}.dump`
  (799 MB, 196 MB, 8 MB; consistent with earlier dumps).
- `ocr_readonly` could read 0 of 9 sequences on the live `it` database (its grant covered tables only), so `pg_dump` through
  it would fail. With the owner's approval, on all three environments:
  `GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO ocr_readonly` and
  `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO ocr_readonly`. Verified: 9/9 readable, 0 with
  USAGE/UPDATE. Follow-up: these grants are tracked nowhere (extra task E2, `Storage/dev_roles.sql`).
- `~/.ssh/config` did not exist; created with only the three `memes-staging-it*` aliases printed by `init`.

## Results

| Check | Result |
|---|---|
| `init` | ok; ports 18443/12222/15446/16446/17436 free |
| `up` | ok after `pnpm install` in the worktree (fresh worktrees have no `node_modules`); provision, migrate to head `b7d2e9a4c316`, grants verified |
| `status` | db, backend, metrics, host, caddy healthy; every port on 127.0.0.1 only |
| capabilities | `stage: prod, environment: it`, dev-only features off |
| `/api/admin/batches/runs`, `/api/history` | 404 |
| PUT at the edge | 404 |
| health, SPA | 200 |
| HSTS | not sent (owner's dev frontends on `localhost` unaffected) |
| unknown Host | no site content (TLS handshake refused) |
| gate over ssh (`memes-staging-it-sync pull-list`) | ok, after restricting the private keys' Windows ACLs (now done by `init`, E1) |
| `clone-dev` | ok with `--live-env-dir <main checkout>/environments` (E1); live `it` is PostgreSQL 18.3; staged restore + swap |
| `sync.doctor --profile staging` | H1-H10 ok after: the staging CA trusted through `sync.prod.ca_file` (E3), `memes.revision` set, gate floor lowered for staging (E4: the workstation drive is 94 % full, prod floor 10 %) |
| `sync.run --first-seed` dry run | ok after E1 round 2 (apply-command printer rejected the absolute `--live-env-dir` path); the pull guards refuse to discard the clone's 169 dev-only class P rows, as documented |
| `sync.files promote` | 1413 files, 127 MB, complete |
| `sync.promote --first-seed` | 1408 images in 3 batches, built-in verify clean, 5 skipped by the completeness floor |
| `memes.state = 'serving'` | set |
| `sync.verify` | first run: D3 failed — a pre-existing verify bug, floor-skipped images counted on the dev side (E5). After E5: D1-D6, F1-F4, S0-S5, S7 ok (D3 16 tables, 88515 rows); P1 warns `first_pull` (expected); S8 fails and A3 is skipped because the host container cannot produce the container facts (no docker, no systemd timer for `memes-facts.py`) — `docker inspect` of the staging backend shows read-only root, `no-new-privileges`, `cap_drop: ALL`, loopback-only ports, i.e. the real settings are right |
| browse, search, image bytes, share page | 200 |
| `sync.pull` dry run | ok; guards refuse the dev-only discard (correct) |
| `down` then `up` | data kept (1408 images); `up` did not restart the dev clone (compose profile), so sync commands failed to connect until `clone-dev` ran again; fixed in the final fix wave: `up` now starts `devclone` (step `devclone-up`) whenever a clone exists |
| `git status` | no secret file tracked |

## Findings fixed on the branch

- E1: `--live-env-dir` (live env files read from the main checkout, never copied); Windows ACLs on the staging private keys;
  round 2: printed apply/resume commands accept the path value.
- E3: the sync tools trust the staging Caddy root (`sync.prod.ca_file`, `tools.staging export-ca`); private env files restricted
  on Windows.
- E4: staging gate free-space floor (`STAGING_GATE_FREE_FLOOR_PCT`, default 2; prod keeps 10).
- E5: `sync.verify` D3 ignores images the promote skipped by the completeness floor.
- Final fix wave: `up` brings the dev clone back after `down`; `sync.verify --profile staging` reports S8 and A3 as skipped
  (`staging_no_container_facts`) instead of failing; pulled bug reports land in `deploy/staging/state/dev-bug-reports/`, never in
  the live `it` library folder.

## Findings for the owner (not code)

- The `H:` drive is 94 % full (67 GB free); the prod gate floor is 10 %.
- On the real VPS first seed, `sync.run --first-seed` will also hit the pull's dev-discard guards while dev holds class P rows;
  use `sync.files promote` + `sync.promote --first-seed` as `docs/sync/first-seed-and-routine.md` says.
- H10 compares `memes.revision` with `git rev-parse HEAD`, so every commit during a staging session needs the marker set again.

## Not covered

- The phone over the LAN (`init --lan-ip`): left for A7.
- `reset` on the real stack (tested with the fake runner only); not run, to keep the seeded staging for A1.

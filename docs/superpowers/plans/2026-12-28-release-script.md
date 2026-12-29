# Release script and deploy directory (stage 1 of the automated deploy)

**Goal:** one command on the server releases one environment: `sudo /opt/memes/release.sh release <env> <sha>`.
**Spec:** `docs/superpowers/specs/2026-12-28-automated-prod-deploy-design.md` (merged in #338).
**Scope:** images are still built and copied from the workstation; GHCR, the SSH gate and the workflow come later.
**Constraints:** no env value in any output; compose project names stay `memes-<env>`; you run every `sudo` command.

**Review focus**
- A failure before the restart leaves the running backend and `BACKEND_TAG` as they were.
- A failed rollback says so loudly and exits differently from a clean one.
- Releasing the same commit twice is harmless; two releases at once are refused.

## Tasks (tests first, commit after each)

1. Branch from `main`; commit this plan to `docs/superpowers/plans/`; set the spec to `planned` (approved by you) and link it.
2. `python -m sync.release pending`: exit 0 if the database is at the image's head, 4 if migrations are pending.
   - Changes `sync/release.py`; tests in `tests/sync/test_release.py`.
3. `deploy/prod/host/release.sh`, tested with a fake `docker` in `tests/sync/test_release_script.py`.
   - `status <env>`: deployed commit and tag.
   - `release <env> <sha> [--allow-migrations] [--compose-sha256 H]`.
   - Order: lock, images present, compose hash (LF), `compose config -q`, pending check, backup if migrating, migrate.
   - Then: set `BACKEND_TAG`, `up -d --wait backend metrics`, set `memes.revision`.
   - On failure after the restart: restore the old tag and marker, restart, exit non-zero.
   - Exit codes: 0 done, 1 failed and nothing changed, 2 refused, 3 rolled back, 5 rollback failed.
4. `setup-host.sh` installs `release.sh` and creates root-owned `/opt/memes/deploy/env` (0700).
   - It never overwrites an existing `compose.yaml` or env file there; tests in `test_prod_host.py`.
5. Docs: rewrite the release runbook in `deploy/prod/README.md` around the script.
   - Add the one-time move of `compose.yaml` and env files, the new operator commands, and undoing the move.
6. Run `pytest tests/sync/ tests/docs/ tests/staging/`, one review of the branch, open the PR.

## After merge (on the server, `it` first)

- Copy the deploy tree; you re-run `setup-host.sh` and move the files with the commands I give you.
- The move may recreate the containers, database included, so expect a short outage per environment.
- Check that `PGCONF_DIR` does not point into your home directory; move it if it does.
- Release the current commit to `it`, check the site and a sync dry run, then `metal` and `general`.

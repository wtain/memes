# Automated production deploy from GitHub Actions

Status: implementation

Approved by the owner on 2026-12-28.

Delivery stage 1 (the release script, `deploy/prod/host/release.sh`) is merged and in use; stages 2 and 3 are not built (#136).

Originates from: GitHub issue #136 (comment "Status, and what is left"), `deploy/prod/README.md` "Release runbook"
(contract: `2026-11-12-environment-data-sync/2026-11-12-p5-prod-provisioning-and-hardening-design.md`).

## Intent

A release today is a list of commands typed on the workstation and on the VPS: build two images, copy them over SSH, edit
`BACKEND_TAG`, run `migrate`, restart, set `memes.revision`, build and install the web app, once per environment. It is
straightforward and easy to get wrong. The owner wants to start it from GitHub, approve it once, and have the same steps run
in the same order.

## Goals

- One manually started workflow releases a commit of `main` to `it`, `metal` and `general`, in that order, and stops at the
  first failure.
- Nothing runs on the VPS before the owner's approval.
- A stolen CI credential can at worst deploy a build of this repository. It cannot open a shell, read the env files or
  become root.
- The same server script works when run by hand, so a release does not depend on GitHub being up.

## Non-goals

- Automatic deploy on merge.
- `sync.*`: publishing images and data stays on the workstation, with its dry-run reading rule.
- The edge (`memes-edge`), monitoring (`memes-obs`), host setup, Postgres configuration and provisioning. They change rarely,
  some interrupt every site, and they stay manual.
- Other applications on the host, the Android app, a staging deploy.
- Reversing a schema migration.

## Approaches

| Approach | For | Against | |
|---|---|---|---|
| CI connects with SSH to one forced command; the server pulls images from GHCR | No new service on the host; the run shows the result; narrow credential | SSH stays reachable from GitHub's runners; a new account to maintain | **Chosen** |
| An agent on the VPS polls for a new release and applies it | No inbound credential in GitHub | A new root service to write and watch; approval and failure output are awkward; delay | Rejected |
| Self-hosted GitHub runner on the VPS | Little code | The repository is public: a runner on the production host that could be made to run a workflow from a pull request is too large a risk | Rejected |

## Design

### Workflow `.github/workflows/deploy-prod.yml`

`workflow_dispatch` only. Inputs: `sha` (default: head of `main`), `environments` (default `it,metal,general`),
`allow_migrations` (default false).

| Job | Does | Holds |
|---|---|---|
| `build` | Fails unless `sha` is an ancestor of `main`. Builds `Dockerfile.backend` and `Dockerfile.migrate` at `sha`, pushes both to GHCR, records their digests. Builds the three web archives with `python -m tools.prod_web --env <env>`. Writes a summary: commit, migration files changed since the previous successful deploy, whether `deploy/prod/compose.yaml` changed | `packages: write`. No deploy secret |
| `deploy` | Needs the `production` environment. For each environment: `release`, then `web` | The deploy key. It checks out nothing and runs no third-party action: only `ssh` and the downloaded archives |

The split matters: `pnpm install` and `pip install` run third-party code, so they never share a job with the key.

The `production` environment has the owner as required reviewer, allows deployments from `main` only, and holds
`DEPLOY_SSH_KEY`, `DEPLOY_HOST` and `DEPLOY_KNOWN_HOSTS`. The host address appears nowhere in the repository.
`concurrency: deploy-prod` prevents two runs at once. Actions are pinned by commit.

### Server side

A new account `memes-deploy`, not in the `docker` group (that group is root). Its key file is root-owned:
`restrict,command="/opt/memes/deploy-gate.py"`. The gate reads `SSH_ORIGINAL_COMMAND`, accepts exactly these forms, and
calls one root-owned script through a `sudoers` rule:

| Verb | Arguments | Effect |
|---|---|---|
| `status <env>` | | Prints the deployed commit and tag |
| `release <env> <sha> <backend digest> <migrate digest> <compose sha256> [allow-migrations]` | all validated by pattern | Backend release |
| `web <env> <archive sha256>` | archive on stdin, size-capped | Checks the hash, then `install-web.sh` |

Image names are fixed in the script (`ghcr.io/wtain/memes/backend`, `.../migrate`): the caller passes only digests.

`release` does, for one environment, under a lock:

1. Refuse unless the sha256 of the installed `compose.yaml` equals the one passed. A changed compose file is installed by
   the owner first; CI never sends one, because whoever writes a compose file is root.
2. Pull both images by digest and tag them `memes-backend:<sha>` and `memes-migrate:<sha>`, the names compose already uses.
3. `docker compose config -q` with the new tag, so a missing env key fails before anything changes.
4. Compare the database's alembic revision with the image's head. If they differ and `allow-migrations` is absent, refuse.
   If they differ and it is present, run `backup.sh <env>` first.
5. Run the `migrate` service (migrate, grants, verify-grants).
6. Write `BACKEND_TAG`, `up -d --wait backend metrics`, set `memes.revision`, check `/health` inside the backend.
7. If step 6 fails: restore the previous tag and marker, restart, exit non-zero. The schema stays; this is safe because
   migrations between releases are additive (runbook step 0).

A failure before step 6 leaves the running backend untouched. Output holds no env value.

Environments released before a failure stay on the new commit. Running the same commit again is safe: the migrate job
finds nothing to do and the other steps repeat. The compose hash is taken with LF line endings on both sides, so a file
copied from a Windows checkout does not read as changed.

Added while building stage 1: `run` and `up` use `--no-deps`, so a release never starts or recreates `db`; `HUP` is ignored during the
switch and compose writes to `release.log`; the previous release is the one the marker names; `--no-rollback` stops the backend
instead of starting an image that a non-additive migration has left behind. Stage 2's gate must pass `--compose-sha256`, and its
`sudoers` rule must not grant `SETENV`.

### Deploy directory

The release script runs as root, so it must not execute files a non-root account can edit. `compose.yaml` and the
environments' env files move from the admin's home to root-owned `/opt/memes/deploy` (env files 0600). This is a one-time
step; the compose project names (`-p memes-<env>`) keep volumes and networks. The plan must check what recreating the
containers costs and list the operator commands that change path. Edge and `obs` files stay where they are.

### Host setup

`setup-host.sh` gains `--deploy-key FILE`: the account, key file, `sudoers` rule, gate, release script, and `memes-deploy`
in `AllowUsers` (without it being carried over as an admin user). Re-running without the flag changes none of this.

### Images

GHCR packages `backend` and `migrate` are public, like the repository: they hold code and tracked settings, no `.env` file.
The VPS then needs no registry credential. A test asserts that neither image contains an `.env` file.
The existing `backend-docker.yml` is not changed.

## What the protections do and do not cover

- A stolen deploy key can redeploy any image already in this repository's registry, including an older one, and install a
  web archive. It cannot run other commands.
- Whoever controls the owner's GitHub account can push to `main`, approve and deploy their own code, which runs with the
  backend's database role and secrets, and in the migrate job with the schema owner's. Two-factor authentication on the
  account is the real protection; the approval mainly stops accidents.
- SSH must accept connections from GitHub's runners (assumed already true: port 22 is open in `ufw`; the plan confirms the
  Hetzner firewall).

## Testing

- Gate: every accepted form, and refusal of everything else (extra arguments, metacharacters, other environments, oversized
  input), as for `memesync-gate.py`.
- Release script with a fake `docker`: order of steps, each refusal, rollback on a failed health check, the lock, no env
  value in the output.
- Workflow: a test that the deploy job checks out nothing, uses no third-party action and alone references the environment.
- First real use: `it` only.

## Delivery

1. Release script and deploy directory, run by hand over the admin login. Useful on its own.
2. Gate, account, workflow for the backend.
3. Web archives in the workflow.

## Owner steps

Create the key pair, the `production` environment and its three secrets; make the two packages public; run `setup-host.sh`
with `--deploy-key`; do the deploy directory move.

## Open for review

These are the writer's calls; the owner may change them:

- One approval covers all three environments, rather than one each.
- Migrations need the `allow_migrations` input in addition to the approval.
- Compose file changes stay a manual step.
- The deploy directory moves to `/opt/memes/deploy`.

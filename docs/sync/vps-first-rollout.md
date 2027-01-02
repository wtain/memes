# First VPS rollout: the owner's runbook (secrets, host setup, release, sign-in)

Status: written 2026-12-07, **no VPS exists yet**, so every step below is untried on a real host. Treat the first environment (`it`) as the
acceptance run and write down what differs. This page is the **one place to follow, in order**; it does not repeat the detail that already
lives elsewhere, it links to it:

| Detail | Where |
|---|---|
| Port, volume, image and compose tables, release runbook, rollback, grants failures, Google sign-in setup | [deploy/prod/README.md](../../deploy/prod/README.md) |
| Bring-up order of a new VPS (the 11 steps this page expands), backups, what is untested | [prod-operations.md](prod-operations.md) |
| First seed (empty prod database) and the routine sync | [first-seed-and-routine.md](first-seed-and-routine.md) |
| Every sync flag and exit code | [commands.md](commands.md) |
| Failures | [troubleshooting.md](troubleshooting.md) |
| Metrics, log bounds, privacy rules | [../observability.md](../observability.md) |
| The same stack on the workstation (rehearse everything here first) | [deploy/staging/README.md](../../deploy/staging/README.md) |

**Rules that hold for every step.** A secret is never pasted into chat, a commit, an issue or an agent prompt: you type it on the VPS or
in a local, git-ignored file. Agents never get the `memes-prod-*` ssh aliases, the private keys or any prod credential. Every `python -m sync.*`
command is a dry run until `--apply`: read the report first. Canary order: **`it` first** (the smallest). The infrastructure
runbooks list `it`, `metal`, `general`; the auth rollout plan (A8) lists `it`, `general`, `metal`. Either is fine after `it`; pick one and use it
for every step of this page.

---

## 0. What to decide and buy first

| Decision | Notes |
|---|---|
| VPS size and provider | Floor 4 GB RAM, 8 GB recommended (three Postgres 18 instances with pgvector, three backends, Caddy, Prometheus). Plenty of disk: the image corpus is read-only on prod and has to fit under `/srv/memes/<env>/images`, plus Postgres data and 14 days of class P backups. A systemd Linux (Debian or Ubuntu LTS fits the images, which are Debian based) with Docker, Docker Compose v2, Python 3.9+ and `sudo`. XFS with project quotas is optional (`setup-host.sh --quota`). |
| Hostnames | **Three** public names, one per environment (for example `it.<domain>`, `general.<domain>`, `metal.<domain>`), A records pointing at the VPS (IPv4 only: create **no AAAA** records) **before** Caddy starts, because Caddy gets its certificates from Let's Encrypt on the first start. A wildcard record is fine. |
| Who is the admin | The Google address that becomes the first admin of each environment (`AUTH_BOOTSTRAP_ADMIN_EMAIL`). |
| An email for ACME | `ACME_EMAIL` of the edge (certificate expiry notices). |

Firewall: only 22, 80 and 443 open from outside (`ufw`); Docker publishes bypass `ufw`, which is why only Caddy publishes beyond the
loopback (a test enforces it). Add an admin user with sudo and docker rights and key-only ssh before anything else.

## 1. Secrets and keys: what exists, where it lives, how to make it

Nothing in this table is ever committed. "Generate" commands run on the machine named in the last column.

| Secret | One per | Where it lives | Generate | Made on |
|---|---|---|---|---|
| ssh **verb key** (`memes-prod-<env>-sync`), **tunnel key** (`memes-prod-<env>`), **upload key** (`memes-prod-<env>-up`) | environment, three keys each | private halves in `~/.ssh/` on the workstation, public halves given to `setup-host.sh` as files | `ssh-keygen -t ed25519 -N "" -f ~/.ssh/memes-prod-<env>-sync` (same for the other two; a passphrase is better if you use an agent) | workstation |
| ssh **observability key** (Grafana tunnel, `memesync-obs`) | host | public half to `setup-host.sh --obs-key`, private on the workstation | `ssh-keygen -t ed25519 -f ~/.ssh/memes-prod-obs` | workstation |
| Postgres **bootstrap superuser** password `POSTGRES_PASSWORD` | environment | `env/<env>.prod.env` on the VPS (0600); used at the first start only | `openssl rand -hex 24` | VPS |
| Role passwords `MEMES_PW_OWNER`, `MEMES_PW_APP`, `MEMES_PW_SYNC_W`, `MEMES_PW_SYNC_R`, `MEMES_PW_RO` (match `[A-Za-z0-9+/=_.~-]{24,}`; generate with `openssl rand -hex 24`, base64 can put a `/` or `+` into the URL of `DATABASE_URL`) | environment | typed once into `provision.sh apply`; then `MEMES_PW_APP` is inside `DATABASE_URL`, `MEMES_PW_OWNER` inside `DATABASE_URL_OWNER` (both in `env/<env>.prod.env`); `MEMES_PW_SYNC_W/R` also go to the workstation file below; `MEMES_PW_OWNER` also to `restore.env`; the sync reader one to `backup.env` | `openssl rand -hex 24` each | VPS |
| `/etc/memes/<env>/backup.env` (`PGPASSWORD=` of the sync reader role) and `restore.env` (`PGPASSWORD=` of the owner role) | environment | root-only 0600 files on the VPS, one line each | typed by hand with `umask 077` | VPS |
| `environments/.env.<env>.sync` (`SYNC_WRITER_PASSWORD`, `SYNC_READER_PASSWORD`) | environment | workstation, git-ignored, restricted permissions | the same values as `MEMES_PW_SYNC_W` / `MEMES_PW_SYNC_R` | workstation |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | environment | `env/<env>.prod.env` | Google Cloud console, section 2 below | browser |
| `AUTH_STATE_SECRET` (at least 32 characters; different per environment) | environment | `env/<env>.prod.env` | `openssl rand -base64 48` | VPS |
| `AUTH_BOOTSTRAP_ADMIN_EMAIL` | environment | `env/<env>.prod.env` (not secret, but private) | your Google address; **empty it after the first sign-in** | VPS |
| `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` | host (the same value for all three) | `env/<env>.prod.env` | Google Cloud console, section 2 | browser |
| `ACME_EMAIL`, the three `*_HOST` names | host | `env/edge.prod.env` | n/a | VPS |

Keep a copy of every value that cannot be re-derived (role passwords, client secrets) in your password manager. Losing `MEMES_PW_OWNER`
or the ssh private keys means re-provisioning access (`provision.sh apply` is idempotent and resets passwords; a lost ssh key means a new key
pair and a re-run of `setup-host.sh`).

## 2. Google Cloud: how many clients

**Per prod environment: one *Web application* client.** That is **three** web clients for the three VPS hosts (plus the one staging web
client you already have, whose redirect is the workstation's staging address). Each web client has its own redirect URI
`https://<host>/api/auth/callback/google`, its own client id and secret, and its own `GOOGLE_OAUTH_CLIENT_ID/SECRET` in that environment's
env file. The id token the backend checks has the environment's **web client id** as audience, so environments stay separate: a token for `it`
is refused by `general`.

**Android clients are not per environment.** An Android OAuth client is identified by *package name + signing-key SHA-1*; it has no secret
and no redirect. The app asks Google for a token whose audience is the *environment's web client*, and the Android client only proves the
app and key. You need at most **two Android clients for the whole epic**, both in the **same Google Cloud project** as the web clients (the
Credential Manager flow requires it):

| Android client | Package | SHA-1 of |
|---|---|---|
| release | `com.memebrowser.app` | the release key (the keystore of the `ANDROID_KEYSTORE_BASE64` secret) |
| debug | `com.memebrowser.app.debug` | `AndroidClient/app/debug.keystore` (committed; `keytool -list -v -keystore AndroidClient/app/debug.keystore -alias androiddebugkey -storepass android`) |

So the total for prod is **3 new web clients**, plus the **release Android client if it does not exist yet** (the debug one already
exists for staging if staging and prod live in the same project). Put the two Android client ids, comma-separated, in
`GOOGLE_OAUTH_ANDROID_CLIENT_IDS` of all three environments (it adds the `azp` check). Use one Google Cloud project for everything; if
staging lives in another project, create the prod web clients and both Android clients together in one project instead (a client cannot
be shared between projects).

Consent screen (project-wide): user type External, scopes `openid`, `email`, `profile`. In publishing status *Testing* only test users
can sign in (at most 100): add every invited person there, or publish the app (no sensitive scope, so no review). Details:
`deploy/prod/README.md`, "Google sign-in".

## 3. Workstation side, before touching the VPS

1. Hostnames are set (`<env>.ramiz.fyi`, `deploy/prod/README.md`, "Public hostnames"): create the DNS records named there.
   `sync.dev.database` is already set in `environments/settings.<env>.yaml`. A change to tracked settings is a code deploy (a new
   image), not a promote.
2. Generate the ssh keys of section 1. Add three `Host` blocks per environment to `~/.ssh/config` (aliases from `environments/Environments.md`:
   `memes-prod-<env>`, `memes-prod-<env>-sync`, `memes-prod-<env>-up`; separate `IdentityFile` each, `IdentitiesOnly yes`, `StrictHostKeyChecking yes`).
3. Build the images at a clean commit and keep the full sha: `docker build -f Dockerfile.backend -t memes-backend:$SHA .` and
   `docker build -f Dockerfile.migrate -t memes-migrate:$SHA .`.
4. Build the web app for prod and pack it: `python -m tools.prod_web --env <env>` (same build step as the staging stack: `VITE_STAGE=prod`,
   empty `VITE_BACKEND_API_URL`, same origin behind Caddy; `--out DIR` picks the work directory, `--no-build` packs an existing `dist`).
   It prints, and never runs, the two commands to copy the archive to the VPS and install it:
   `scp <archive> <admin>@<vps>:web-<env>.tar.gz` (your admin login on the VPS, not the `memes-prod-*` tunnel aliases), then `ssh -t <admin>@<vps> sudo /opt/memes/install-web.sh <env> web-<env>.tar.gz`
   (`setup-host.sh` puts `install-web.sh` under `/opt/memes`; on a host set up before that, copy `deploy/prod/host/install-web.sh` there
   or run it from the checkout). The installer refuses an archive without `index.html` or with absolute, `..` or link members, extracts
   into `web.new`, then writes the files into `/srv/memes/<env>/web` one by one (index.html last, stale files removed afterwards; the directory itself is never replaced, because the edge Caddy bind-mounts it; owned by root, 755/644); the previous build stays as `web.prev`, which
   is the rollback: `ssh -t <admin>@<vps> sudo /opt/memes/install-web.sh <env> --rollback`.
5. Rehearse the whole page on the staging stack first (`deploy/staging/README.md`, A8 rehearsal).

## 4. The VPS, once per host

As the admin user:

```
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 python3 ufw   # or Docker's own repository
sudo ufw default deny incoming && sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable
git clone <the repo> /opt/memes-src      # or copy only deploy/prod/ to the VPS (scp -r)
```

Only `deploy/prod/` is needed on the VPS; nothing else of the repo is.

Basic hardening of a public host (do it now, before the three environments; none of it is rehearsed by the staging stack):

```
sudo apt-get install -y unattended-upgrades fail2ban && sudo dpkg-reconfigure -plow unattended-upgrades   # security updates, ssh brute-force bans
sudo timedatectl set-timezone UTC                                                                       # the daily caps count UTC days
```

- ssh: key login only. `setup-host.sh` writes the sshd drop-in for the sync, upload and tunnel users; for your admin login set `PasswordAuthentication no` and
  `PermitRootLogin no` in a second drop-in named `/etc/ssh/sshd_config.d/00-hardening.conf` (sshd keeps the first value it reads, and
  `setup-host.sh`'s `00-memes-sync.conf` says `PermitRootLogin prohibit-password`, so your file has to sort before it), run `sudo sshd -t`, reload, and **test a new login from another terminal before closing the one you are in**.
- ufw does not filter ports that Docker publishes. The compose files publish Postgres on `127.0.0.1` only, the backend not at all (Caddy reaches it on the `memes-edge` network) and Caddy on 80/443; after bring-up
  check from outside (`nmap -Pn <vps>` from another network: only 22, 80, 443).
- Keep the admin login's ssh key and the provider's console/rescue access in your password manager: a locked-out sshd is recovered from the console.

## 5. The VPS, once per environment (`it` first)

From `deploy/prod/` on the VPS.

1. **Host setup** (root, safe to re-run). Copy the three public key files and the obs public key to the VPS first.
   ```
   sudo host/setup-host.sh it --admin-user <you> --verb-key it-sync.pub --tunnel-key it-tunnel.pub --upload-key it-up.pub --obs-key obs.pub
   sudo host/setup-host.sh it --print-config    # no changes, shows the fixed values
   ```
   `--obs-key` once for the whole host. Add `--quota images=40g` etc. only on XFS. It creates the users/groups, `/srv/memes/it/*` (images,
   bug-reports, **contributions-inbox**, work, pgdata, backups, web, logs), `/opt/memes` (gate, backup, restore), `/etc/memes/gate.conf`
   and `/etc/memes/it/` (0700), the sshd drop-in (**keep a second ssh session open and run `sshd -t` before reloading**), the systemd timers and the
   `memes-edge` docker network. Re-run it for `metal` and `general` the same way (without `--obs-key`).
2. **Env file.** `cp env/it.prod.env.example env/it.prod.env && chmod 600 env/it.prod.env`, then fill every key (the comments in the
   example name the fixed values: `MEMES_ENV`, `PG_PORT`, `PROJECT_SUBNET`, `EDGE_ALIAS`, the directories; `SVC_GID` is `getent group memesync-it`).
   Set the sign-in values of section 1 and `BACKEND_TAG` to the full sha of step 4. Then install the two files where the release script
   reads them: `sudo install -m 0644 -o root -g root compose.yaml /opt/memes/deploy/compose.yaml`,
   `sudo install -m 0600 -o root -g root env/it.prod.env /opt/memes/deploy/env/it.prod.env`, `rm env/it.prod.env`, and define the
   `memes` shell function (`deploy/prod/README.md`, "The deploy directory").
3. **Postgres.** `postgres/provision.sh render it <the PGCONF_DIR of the env file>`; `memes it up -d db`; then
   `MEMES_PW_OWNER=... MEMES_PW_APP=... MEMES_PW_SYNC_W=... MEMES_PW_SYNC_R=... MEMES_PW_RO=... postgres/provision.sh apply it`
   (passwords on standard input as the script does, never an argument). Put `backup.env` and `restore.env` into `/etc/memes/it/`.
4. **Images and migrate.** `docker save memes-backend:$SHA memes-migrate:$SHA | gzip | ssh <admin> 'gunzip | docker load'`; then on the VPS
   `sudo /opt/memes/release.sh release it <SHA> --allow-migrations` (migrate, grants, verify-grants, restart, the `memes.revision` marker;
   README, "Release runbook").
5. **Edge, once for the host.** Fill `env/edge.prod.env` (`ACME_EMAIL`, the three hosts, the `WEB_ROOT_*`, `LOGS_DIR`) and
   `docker compose -p memes-edge --env-file ../env/edge.prod.env up -d` from `edge/`. Check `curl -fsS https://<host>/api/diagnostics/health` and
   `https://<host>/api/diagnostics/capabilities` (`environment` = `it`, `stage` = `prod`).
6. **Observability, once.** First the Telegram bot, the heartbeat checks and the secret files (`deploy/prod/README.md`, "Alerting", steps 1 to 5). `cp env/obs.prod.env.example env/obs.prod.env` and list the environments that run (`COMPOSE_PROFILES`), then `docker compose -p memes-obs --env-file ../env/obs.prod.env up -d` from `obs/` (after their stacks and the edge), Grafana through `python -m sync.obs_tunnel`. Add each later environment to the list and run the same command again.
7. **Bring the dev database to head first** (found in the WSL2 rehearsal: live dev `it` was still at the A1 revision, so the doctor's H10 refused with `alembic_version_differs`): from the main checkout with the environment's `.env.<env>` loaded, `cd Storage; alembic current; alembic upgrade head`, after a dump as usual. The prod database is created at the image's head, so dev and prod must match before any sync. The same goes for the Postgres image: the dev containers must run the digest pinned in `deploy/prod/compose.yaml` (pgvector 0.8.7), see [first-seed-and-routine.md](first-seed-and-routine.md), "Before either flow".
8. **Sync access test from the workstation.** `ssh memes-prod-it-sync handshake`, then `python -m sync.doctor --env it` (before the first seed it exits 2 with exactly one failure, H9 `state_seeding_want_serving`: expected, the state becomes `serving` in step 9; anything else is a real problem), `python -m sync.verify --env it`.
9. **First seed** ([first-seed-and-routine.md](first-seed-and-routine.md)): dry run, read the report, apply, rebuild indexes, then on the VPS
   `postgres/provision.sh serving it` (from `deploy/prod` in the copied tree; it does not check that the seed finished, so read the seed report first).

### Bringing the stack up before there is a domain

Done once for `it` on 2026-12-25. What differs from the steps above:

- Edge: `IT_HOST` is `it.<server-ip>.sslip.io` (Caddy gets a real certificate for it); an environment that is not up yet gets
  `http://<env>.invalid`, so no certificate is requested. The hostname stays in `env/edge.prod.env` on the server, never in the repository.
- `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` are `not-configured`: the backend starts and refuses every sign-in.
  Only the anonymous routes answer. With guest access opened (`AUTH_ANONYMOUS_ACCESS=guest` in the env file, `deploy/prod/README.md`,
  "Guest access: open and close") the guest ones answer too, and anyone who has the address can view and search.
- `setup-host.sh` for an environment without its stack: no key options, with `--skip-systemd`.
- The backend logs `Control server error: [Errno 30] Read-only file system: '/.gunicorn'` once at start; requests are not affected.
- Memory with `it` and the edge running, before any data: about 1 GB used on the host (backend 190 MiB, Postgres 56 MiB,
  metrics 21 MiB, Caddy 13 MiB).

## 6. First sign-in and the day after

1. Open `https://<host>/api/auth/me`: `{"user": null}`. Open `https://<host>/`: the front page, open to signed-out visitors, with a
   "Sign in" link if guest access was opened (otherwise, the default, the sign-in page comes up). On the sign-in page "Sign in with Google" lands at Google with
   `redirect_uri` on your host (a `redirect_uri_mismatch` error means the web client's URI differs from `cors.origins`).
2. Sign in with the bootstrap address: you are admin. **Empty `AUTH_BOOTSTRAP_ADMIN_EMAIL`** (`sudoedit /opt/memes/deploy/env/it.prod.env`) and `memes it up -d backend`.
3. People page: invite one friend by email and role; the friend signs in with that Google account (and, in Testing, is a test user).
4. Phone: add the environment's URL as a custom environment, sign in. Release APK first; if Google shows a generic error, the
   release key's SHA-1 is not registered (section 2).
5. Next day: `docs/observability.md` panels (`auth_signin_total` by outcome, no surprise `not_invited`), `sync.verify`, `du -sh /srv/memes/it/contributions-inbox`,
   the backup timer (`systemctl list-timers 'memes-*'`, then `python -m sync.fetch_backup --env it`).
6. Only then repeat sections 5 and 6 for the next environment.

## 7. Locked out, or something looks wrong

| Sign | Likely cause | Recovery |
|---|---|---|
| `redirect_uri_mismatch` at Google | web client's redirect URI differs from `https://<first cors origin>/api/auth/callback/google` | fix the client in the console (no redeploy) |
| "Sign-in was refused." (`/signin?error=refused`, or in the app) | wrong client id, secret or redirect URI; a mistyped `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` (`reason=unknown azp`, and a warning at startup) | `docker compose ... logs backend`, lines `sign-in refused` and `GOOGLE_OAUTH_ANDROID_CLIENT_IDS` |
| `/signin?error=not_invited` for the owner | typo in `AUTH_BOOTSTRAP_ADMIN_EMAIL`, an admin already exists, or Testing mode without the test user | check the env value, `docker compose ... up -d backend`; with a shell on the VPS you can re-create the invite from the database as the owner role (see `deploy/prod/README.md`) |
| Backend does not start | a required secret is missing or `AUTH_STATE_SECRET` is under 32 characters | `docker compose ... logs backend` (no secrets are logged), fix the env file |
| Phone: generic Google error | release/debug key SHA-1 not registered, or the Android client is in another project than the web client | section 2 |
| Everyone is signed out after a restore | expected: `auth_sessions` are not backed up | sign in again |
| Caddy has no certificate | DNS does not resolve to the VPS yet, or 80/443 are blocked | fix DNS/firewall, `docker compose -p memes-edge ... restart caddy` |
| `sync.verify` S4 `gate_version_differs` | `setup-host.sh` was not re-run after a release that changed the gate | re-run it for that environment |

Rollback of a release: `deploy/prod/README.md`, "Rollback" (set `BACKEND_TAG` back; never `alembic downgrade`). Users, invites and
sessions in the database are harmless to older code.

# A8 Task 6: rehearsal of the VPS bring-up on a throw-away Linux host (WSL2)

Status: open, to be run by the owner. Written 2026-12-09 against main `b60755da` (branch `worktree-a8-rollout`). Nothing here has met a real host yet.

**What this proves.** The host layer that the staging stack cannot: `setup-host.sh` on a real Debian-family system (users, groups, modes, sshd drop-in, systemd timers),
a real sshd with `ChrootDirectory`, the three restricted ssh identities used from Windows OpenSSH, the prod compose files, migrate and grants, the gate, the
backup timer and `sync.fetch_backup`, and the new `install-web.sh`. **What it cannot prove:** XFS quotas, Let's Encrypt and public DNS, real latency, Google sign-in
(the Google values here are fake), and a release APK.

**Rules.**
- Throw-away: the Ubuntu distro here is destroyed at the end (section 9). Everything lives under the scratch folder `C:\Users\ramiz\rehearsal` (WSL: `/mnt/c/Users/ramiz/rehearsal`) and the `rehearsal` ssh keys.
- Never paste a password, key or token into chat; for each step write "ok" or what you saw. Passwords below are generated on the spot and exist only for this rehearsal.
- Workstation side is **read-only against dev**: `sync.doctor`, `sync.verify` and a dry run, **never `--apply` of pull, promote or a seed** (the tool would read or write the live dev `it` database). Section 6 points the tools at the WSL host with a temporary edit of `environments/settings.it.yaml` that you revert in section 9.
- Anything that does not work as written is a finding, not something to work around silently: note the exact command and message in the results table; I will fix the runbook from it.

Notation: `PS>` is PowerShell on Windows from the repo root of your worktree (`H:\workspace_sandbox\memes\.claude\worktrees\a8-rollout`), `U$` is the Ubuntu shell (`wsl -d Ubuntu`).

## 1. The Ubuntu distro

Use a **dedicated** distro so nothing of your existing Ubuntu is changed or destroyed: `PS> wsl --install -d Ubuntu-24.04 --name memes-rehearsal` (WSL 2.4 or newer; on an older WSL: `wsl --update`, or export a copy of your Ubuntu with `wsl --export` and `wsl --import` it as `memes-rehearsal`). Create the Linux user when asked, then open it with `PS> wsl -d memes-rehearsal`. Every `U$` below runs there.

1. `U$ systemctl is-system-running` must print `running` (or `degraded`). If it says `offline`/fails: `echo -e "[boot]\nsystemd=true" | sudo tee /etc/wsl.conf`, then `PS> wsl --shutdown` and start Ubuntu again.
2. **Docker Desktop must not serve this distro**, otherwise every container would run on your workstation's engine next to staging and the dev databases. Docker Desktop, Settings, Resources, WSL integration: `memes-rehearsal` **off** (new distros are only on if "enable integration with additional distros" is). Then `U$ which docker` must print nothing yet.
3. `U$ sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 openssh-server python3 unzip && sudo systemctl enable --now docker ssh`
4. sshd on port 2222 (so it cannot clash with anything on Windows): `U$ echo "Port 2222" | sudo tee /etc/ssh/sshd_config.d/10-port.conf && sudo systemctl daemon-reload && sudo systemctl restart ssh.socket ssh && sudo ss -ltnp | grep ':2222 '` (a plain `grep 2222` also matches the staging stack's port 12222; Ubuntu 24.04 starts sshd through `ssh.socket`; restarting only `ssh` keeps port 22. If `grep` prints nothing, tell me.)
5. Your Ubuntu login is the "admin user" of section 3. Note it: `U$ whoami`.

Record the Ubuntu version and `docker --version` in the results table.

## 2. Windows side: keys, images and the source

```powershell
PS> $R = "C:\Users\ramiz\rehearsal"; New-Item -ItemType Directory -Force $R | Out-Null
PS> foreach ($k in "admin","verb","tunnel","upload") { ssh-keygen -t ed25519 -N '""' -C "rehearsal-$k" -f "$R\$k" }
PS> $SHA = git rev-parse HEAD ; $SHA
PS> git archive -o "$R\deploy-prod.tar" HEAD deploy/prod
PS> docker build -f Dockerfile.backend -t memes-backend:$SHA .
PS> docker build -f Dockerfile.migrate -t memes-migrate:$SHA .
PS> docker save -o "$R\images.tar" memes-backend:$SHA memes-migrate:$SHA
```

If `ssh-keygen` complains about the empty passphrase quoting in your shell, give it an empty passphrase interactively. The `git archive` copy matters: copying the Windows
checkout would bring Windows line endings into the shell scripts. Builds take several minutes each.

```bash
U$ R=/mnt/c/Users/ramiz/rehearsal
U$ mkdir -p ~/memes-src && tar -xf $R/deploy-prod.tar -C ~/memes-src && cd ~/memes-src/deploy/prod
U$ sudo docker load -i $R/images.tar
U$ mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat $R/admin.pub >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
U$ file host/setup-host.sh        # must NOT say "CRLF"
```

## 3. Host setup (`setup-host.sh`)

Keep a **second terminal logged in** (`PS> ssh -i C:\Users\ramiz\rehearsal\admin -p 2222 <ubuntu user>@127.0.0.1` works from section 1 on) before you run this: it rewrites sshd.

```bash
U$ cd ~/memes-src/deploy/prod
U$ sudo host/setup-host.sh it --print-config
U$ sudo host/setup-host.sh it --admin-user "$(whoami)" --verb-key $R/verb.pub --tunnel-key $R/tunnel.pub --upload-key $R/upload.pub --obs-key $R/admin.pub
U$ sudo sshd -t && sudo systemctl reload ssh
U$ sudo host/setup-host.sh it --admin-user "$(whoami)" --verb-key $R/verb.pub --tunnel-key $R/tunnel.pub --upload-key $R/upload.pub    # second run: idempotent, no errors
U$ ls -ld /srv/memes/it /srv/memes/it/* /opt/memes /etc/memes /etc/memes/it; sudo systemctl list-timers 'memes-*' --no-pager
```

Check: the `ls` shows `contributions-inbox`, `web`, `staging/incoming` with the owners and modes the script header lists; four timers for `it` are active;
`/opt/memes` has `install-web.sh`. (`--obs-key` only needs a key file; the admin key stands in. No XFS quota is asked for: expected note.)
Open a **new** `PS> ssh -i $R\admin -p 2222 <ubuntu user>@127.0.0.1` (accept the host key) and confirm you still get in with the drop-in active.

## 4. Postgres, env file, migrate, backend

Generate the passwords with hex (see the note at the end of this section) and keep them in a scratch file on the Ubuntu side only:

```bash
U$ cd ~/memes-src/deploy/prod
U$ for n in POSTGRES OWNER APP SYNC_W SYNC_R RO; do echo "MEMES_PW_$n=$(openssl rand -hex 24)"; done > ~/rehearsal.pw; chmod 600 ~/rehearsal.pw
U$ sudo mkdir -p /srv/memes/it/pgconf
U$ sudo postgres/provision.sh render it /srv/memes/it/pgconf
U$ cp env/it.prod.env.example env/it.prod.env && chmod 600 env/it.prod.env
```

Edit `env/it.prod.env` (nano) to these values (names from the example's comments; `<POSTGRES>`, `<OWNER>`, `<APP>`, … are the `MEMES_PW_*` values of `~/rehearsal.pw`, read them with `cat` on the Ubuntu side only; **BACKEND_TAG is the tag of the images you loaded** (`sudo docker images | grep memes-backend`: 40 characters; if you built them earlier at another commit that is fine for this rehearsal)):

```
MEMES_ENV=it
PROJECT_SUBNET=172.31.3.0/24
PG_PORT=6436
EDGE_ALIAS=api-it
SVC_UID=10001
SVC_GID=<getent group memesync-it | cut -d: -f3>
BACKEND_TAG=<IMAGE_TAG>
POSTGRES_PASSWORD=<POSTGRES>
DATABASE_URL=postgresql+asyncpg://memes_it_app:<APP>@db:5432/memes_it
DATABASE_URL_OWNER=postgresql+asyncpg://memes_it_owner:<OWNER>@/memes_it?host=/var/run/postgresql
IMAGES_DIR=/srv/memes/it/images
BUG_REPORTS_DIR=/srv/memes/it/bug-reports
CONTRIBUTIONS_INBOX_DIR=/srv/memes/it/contributions-inbox
PGDATA_DIR=/srv/memes/it/pgdata
PGCONF_DIR=/srv/memes/it/pgconf
LOGS_DIR=/srv/memes/it/logs
GOOGLE_OAUTH_CLIENT_ID=rehearsal-not-configured
GOOGLE_OAUTH_CLIENT_SECRET=rehearsal-not-configured
AUTH_STATE_SECRET=<openssl rand -base64 48>
AUTH_BOOTSTRAP_ADMIN_EMAIL=
GOOGLE_OAUTH_ANDROID_CLIENT_IDS=
```

Then:

```bash
U$ sudo docker compose -p memes-it --env-file env/it.prod.env up -d db
U$ set -a; . ~/rehearsal.pw; set +a      # POSTGRES is not used by provision.sh apply; the other five are
U$ sudo --preserve-env=MEMES_PW_OWNER,MEMES_PW_APP,MEMES_PW_SYNC_W,MEMES_PW_SYNC_R,MEMES_PW_RO postgres/provision.sh apply it
U$ sudo docker compose -p memes-it --env-file env/it.prod.env --profile ops run --rm migrate
U$ sudo docker compose -p memes-it --env-file env/it.prod.env up -d backend metrics
U$ sudo docker compose -p memes-it --env-file env/it.prod.env ps
U$ sudo docker exec -u postgres memes-it-db-1 psql -X -d memes_it -c "ALTER DATABASE memes_it SET memes.revision = '<WORKTREE_HEAD>'"
```

`<WORKTREE_HEAD>` is `git rev-parse HEAD` of the worktree on Windows **at the time you run section 6** (handshake check H10 compares the marker with it, not with the image tag; a later commit makes `sync.doctor` say `revision_mismatch`, set the marker again).

(If the db container is not called `memes-it-db-1`, use `sudo docker ps`.) Expect: provision prints grants applied and verified, migrate ends "database is at f5c8a2d9e316",
the backend is healthy. `sudo docker compose ... logs backend | tail` shows no secret.

**Note on passwords.** The runbook suggests `openssl rand -base64 33` for the database passwords. A `/` or `+` in a password breaks the `DATABASE_URL`
(it is a URL). This rehearsal uses hex; if you want to confirm, try one base64 password in a scratch URL with python (`sqlalchemy.engine.make_url(...)`) and tell me what it does.
(I am changing the runbook to say hex.)

## 5. Edge and the web build

`*.localhost` hostnames get a local certificate from Caddy automatically (no public DNS, no ACME), so the real Caddyfile is used unchanged.

```bash
U$ cd ~/memes-src/deploy/prod && cp env/edge.prod.env.example env/edge.prod.env
```

`env/edge.prod.env`: `ACME_EMAIL=rehearsal@example.invalid`, `METAL_HOST=metal.localhost`, `GENERAL_HOST=general.localhost`, `IT_HOST=it.localhost`,
`WEB_ROOT_METAL=/srv/memes/metal/web`, `WEB_ROOT_GENERAL=/srv/memes/general/web`, `WEB_ROOT_IT=/srv/memes/it/web`, `LOGS_DIR=/srv/memes/edge/logs`.
(metal and general have no setup yet: create their `web` directories so the bind mounts exist: `sudo mkdir -p /srv/memes/metal/web /srv/memes/general/web`.)

```bash
U$ cd edge && sudo docker compose -p memes-edge --env-file ../env/edge.prod.env up -d && cd ..
U$ curl -sk https://it.localhost/api/diagnostics/health ; echo; curl -sk https://it.localhost/api/diagnostics/capabilities
```

Expect `environment: it`, `stage: prod`. (In Ubuntu `*.localhost` resolves to loopback; if curl cannot resolve it add `127.0.0.1 it.localhost` to `/etc/hosts`.)

The web install (new in A8 Task 3). On Windows, build and pack the prod SPA, then install it inside Ubuntu:

```powershell
PS> python -m tools.prod_web --env it --out C:\Users\ramiz\rehearsal\web
```

It builds (a minute or two) and prints an `scp` and an `ssh` line; **do not run those**, they name a host you do not have. Instead the archive is `…\rehearsal\web\it\web-it.tar.gz`; install it in Ubuntu:

```bash
U$ ls $R/web/it/
U$ sudo /opt/memes/install-web.sh it $R/web/it/web-it.tar.gz
U$ ls -l /srv/memes/it/web | head; curl -sk https://it.localhost/ | head -c 300
```

Expect the SPA's `index.html`, owner `root`. Then: `U$ ls -di /srv/memes/it/web` (note the number), run the install a **second** time: the number is **unchanged** (the directory itself must never be replaced: Caddy holds a bind mount on it), `/srv/memes/it/web.prev` now exists, and `curl -sk https://it.localhost/` still answers. Then `U$ sudo /opt/memes/install-web.sh it --rollback` (answers the previous build) and the failure case `U$ sudo /opt/memes/install-web.sh it /etc/hostname` (refused, "not a tar archive").

## 6. Workstation: ssh aliases, temporary settings, the tools

**ssh config.** Append these blocks to `C:\Users\ramiz\.ssh\config` between the two marker comment lines (you delete everything between them in section 9). They use their own alias names `memes-rehearsal-it*`, so they cannot shadow the real `memes-prod-it*` aliases; the settings below point the tools at them:

```
# --- REHEARSAL BEGIN (delete me) ---
Host memes-rehearsal-it
    HostName 127.0.0.1
    Port 2222
    User memesync-it
    IdentityFile C:/Users/ramiz/rehearsal/tunnel
    IdentitiesOnly yes
    StrictHostKeyChecking yes
Host memes-rehearsal-it-sync
    HostName 127.0.0.1
    Port 2222
    User memesync-it
    IdentityFile C:/Users/ramiz/rehearsal/verb
    IdentitiesOnly yes
    StrictHostKeyChecking yes
Host memes-rehearsal-it-up
    HostName 127.0.0.1
    Port 2222
    User memeup-it
    IdentityFile C:/Users/ramiz/rehearsal/upload
    IdentitiesOnly yes
    StrictHostKeyChecking yes
# --- REHEARSAL END ---
```

Accept the host key once the way you will on the real VPS: `PS> ssh -i C:\Users\ramiz\rehearsal\admin -p 2222 <ubuntu user>@127.0.0.1` (type `yes`, then `exit`).
Then:

```powershell
PS> ssh memes-rehearsal-it-sync handshake        # JSON from the gate (environment it, alembic revision, gate version)
PS> ssh memes-rehearsal-it-sync id               # must be refused by the gate, not run
PS> ssh -n memes-rehearsal-it-up id              # no shell: it prints nothing or an sftp protocol error and returns (Ctrl+C if it waits); it must never print a uid
PS> "hello" | Out-File $env:TEMP\r.txt; sftp memes-rehearsal-it-up    # at the prompt: cd incoming   then   put C:\Users\ramiz\AppData\Local\Temp\r.txt   then   ls   then   exit  (the chroot starts in the root-owned staging/, only incoming/ is writable)
PS> ssh -i C:\Users\ramiz\rehearsal\upload -p 2222 memesync-it@127.0.0.1 true   # the upload key must NOT work for the gate account: denied
PS> ssh -i C:\Users\ramiz\rehearsal\tunnel -p 2222 memesync-it@127.0.0.1 id      # the tunnel key runs nothing: refused
```

Write down exactly what each prints (the errors are the evidence). If `sftp` is not on your PATH, it ships with Windows OpenSSH (`C:\Windows\System32\OpenSSH`).

**Temporary settings.** Edit `environments/settings.it.yaml` (tracked; `git checkout -- environments/settings.it.yaml` reverts it in section 9) and add under the existing `sync:` key:

```yaml
sync:
  state_dir: Storage/sync-state/wsl-rehearsal-{env}   # keeps reports and backups away from the live Storage/sync-state/it
  dev:
    database: <the database name at the end of DATABASE_URL in environments/.env.it>   # read-only commands only
  prod:
    ssh_alias: memes-rehearsal-it
    gate_alias: memes-rehearsal-it-sync
    upload_alias: memes-rehearsal-it-up
    api_url: https://it.localhost
    ca_file: C:/Users/ramiz/rehearsal/caddy-root.crt
```

(merge with the existing `prod:` block, do not duplicate the key). **The tools read the dev connection from `environments/.env.it`, which a git worktree does not have:** copy it from the main checkout (`PS> Copy-Item H:\workspace_sandbox\memes\environments\.env.it environments\.env.it`; git-ignored, so it never shows in a commit; section 9 deletes the copy). It holds the live dev `it` database URL, which is why this rehearsal only runs read-only commands. Create `environments/.env.it.sync` (git-ignored) with `SYNC_WRITER_PASSWORD=<MEMES_PW_SYNC_W>` and `SYNC_READER_PASSWORD=<MEMES_PW_SYNC_R>` from `~/rehearsal.pw`, restricted to your account.
Export Caddy's root CA: `U$ sudo docker cp memes-edge-caddy-1:/data/caddy/pki/authorities/local/root.crt $R/caddy-root.crt` (container name from `sudo docker ps`).
If Windows cannot resolve `it.localhost`, add `127.0.0.1 it.localhost` to `C:\Windows\System32\drivers\etc\hosts` (administrator) and delete it in section 9.

```powershell
PS> python -m sync.doctor --env it        # before the first seed the ONLY expected failure is H9 `state_seeding_want_serving` (exit 2): provision sets `seeding`, the doctor wants `serving`. Anything else is a finding. Do NOT set `serving` to make it green
PS> python -m sync.verify --env it        # expect no errors; S4 may say gate_version_differs only if setup-host.sh was not re-run: it was
PS> python -m sync.run --env it --first-seed       # DRY RUN: read Storage\sync-state\wsl-rehearsal-it\runs\<id>\report.md, do NOT add --apply
```

Record the doctor and verify results line by line (any warning or error is a finding). Reading the dry-run report is the point; if it plans anything surprising, note it. The pull step may stop the dry run ("empty source": dev `it` has contribution/user rows and the new prod has none); that is expected, note it and read what the other steps plan. Never add `--allow-empty-source` together with `--apply` against the live dev `it`.

## 7. Backup, timers and fetch

```bash
U$ printf 'PGPASSWORD=%s\n' "$MEMES_PW_SYNC_R" | sudo tee /etc/memes/it/backup.env >/dev/null && sudo chmod 600 /etc/memes/it/backup.env
U$ sudo systemctl start memes-backup@it.service; sudo systemctl status memes-backup@it.service --no-pager | tail -5
U$ sudo ls -l /srv/memes/it/backups
U$ sudo systemctl list-timers 'memes-*' --no-pager; sudo cat /var/lib/memes/it/* 2>/dev/null | head -c 600
```

Expect a `.dump`, `.meta.json` and `.tar.gz` set; the facts files exist and the timers show next run times. Then from Windows:

```powershell
PS> python -m sync.fetch_backup --env it     # keeps the dump under Storage\sync-state\wsl-rehearsal-it\backups
PS> python -m sync.verify --env it           # S6 now sees a backup
```

(Restore is not rehearsed here: it needs images rows from a promote.)

## 8. Lockout and re-run checks

1. `U$ sudo host/setup-host.sh it --admin-user "$(whoami)" --verb-key … ` once more: still idempotent, and your admin ssh login still works afterwards.
2. `U$ sudo sshd -T -C user=memeup-it,host=x,addr=1.2.3.4 | grep -i -E 'chroot|forcecommand|allowtcp|passwordauth'` shows the chroot and internal-sftp, no password auth.
3. `U$ sudo docker compose -p memes-it --env-file env/it.prod.env restart backend` and `curl -sk https://it.localhost/api/diagnostics/health` recovers.
4. `U$ sudo docker stats --no-stream` (memory of backend and db against their limits) as a first look at sizing.

## 9. Tear down (all of it)

```powershell
PS> git checkout -- environments/settings.it.yaml ; Remove-Item environments\.env.it.sync, environments\.env.it
PS> # delete the REHEARSAL BEGIN..END block from C:\Users\ramiz\.ssh\config, and the it.localhost line from the hosts file if you added one
PS> # delete Storage\sync-state\wsl-rehearsal-it
PS> wsl --unregister memes-rehearsal   # destroys ONLY the rehearsal distro and everything in it; never run this with another name
PS> Remove-Item -Recurse C:\Users\ramiz\rehearsal ; ssh-keygen -R "[127.0.0.1]:2222"
PS> git status --short               # must show no environments/ change
```

Docker Desktop's WSL integration for your other distros is untouched (this distro never had it on).

## Results

One line per row: `ok`, or what you saw. Findings go to the section below.

| # | Check | Result |
|---|-------|--------|
| 1 | Ubuntu version / `docker --version` / `systemctl is-system-running` | open |
| 2 | Images built and loaded in Ubuntu; `file host/setup-host.sh` shows no CRLF | open |
| 3 | `setup-host.sh it` ran, second run idempotent; ownership and modes as the header says; `install-web.sh` in `/opt/memes` | open |
| 4 | sshd drop-in active: admin login still works in a new session; `sshd -t` clean | open |
| 5 | Four systemd timers active for `it`; first facts file written | open |
| 6 | `provision.sh render/apply`, migrate (`f5c8a2d9e316`), backend healthy | open |
| 7 | Edge up with `*.localhost`; capabilities say `environment it`, `stage prod` | open |
| 8 | `install-web.sh`: installed, `web.prev` on the second run, a non-tar refused | open |
| 9 | `handshake` through Windows OpenSSH works; `id` refused on the gate and upload aliases | open |
| 10 | sftp put lands in `incoming/`; the upload key and the tunnel key are refused on the gate account | open |
| 11 | `sync.doctor` exit 0; `sync.verify` clean; first-seed dry run report read | open |
| 12 | Backup timer service produced the three files; `sync.fetch_backup` kept the dump; `sync.verify` S6 happy | open |
| 13 | Everything in section 9 undone, `git status` shows no `environments/` change | open |

## Findings (deviations from the runbook, with the fix)

None yet.

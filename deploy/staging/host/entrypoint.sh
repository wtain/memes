#!/usr/bin/env bash
# Entrypoint of the staging ssh host (A0). Runs as root in the container; the VPS's own provisioning does the real work:
#
#   1. sshd host keys: kept in /var/lib/staging-host/hostkeys (state/host-keys on the workstation), so recreating the container does
#      not change the host key the operator's known_hosts holds; generated there on the first start.
#   2. the images layout: /srv/memes/it/files is ONE bind mount (state/files) holding images/, work/ and retired/. The gate renames
#      from work/ into images/ (renameat), which fails with EXDEV across two bind mounts even on the same drive; so images, work and
#      retired are symlinks into that one mount (the gate opens its root directories by path, so a symlinked root is followed).
#   3. first start only (marker file): an admin account `staging` whose only authorized key has no private half anywhere (setup-host.sh
#      requires an admin with a key; nobody logs in as it, `docker exec` is the admin path), then deploy/prod/host/setup-host.sh it
#      with the three public keys of `python -m tools.staging init`, unchanged, as on the VPS.
#   3b. every start: free_floor_pct of [it] in /etc/memes/gate.conf set to STAGING_GATE_FREE_FLOOR_PCT (default 2; prod keeps 10).
#   4. the Postgres relay: 127.0.0.1:6436 in this container -> db:5432 (the staging Postgres), so the tunnel key's only permitted
#      target (127.0.0.1:6436, as on the VPS where Postgres publishes that loopback port) reaches it.
#   5. exec sshd in the foreground, logging to stderr (docker logs).
set -euo pipefail

DEPLOY=/opt/deploy/prod
KEYS=/run/staging-keys
STATE=/var/lib/staging-host
HOSTKEYS=$STATE/hostkeys
MARKER=$STATE/setup.done
ENV_ROOT=/srv/memes/it

say() { echo "staging-host: $*"; }
die() { echo "staging-host: $*" >&2; exit 1; }

# The gate's free-space floor for staging (step 3b). Checked before anything else, so a bad value fails with this one line.
GATE_FLOOR=${STAGING_GATE_FREE_FLOOR_PCT:-2}
if ! [[ "$GATE_FLOOR" =~ ^[0-9]+(\.[0-9]+)?$ ]] || ! awk -v v="$GATE_FLOOR" 'BEGIN { exit !(v + 0 <= 100) }'; then
  die "STAGING_GATE_FREE_FLOOR_PCT must be a number between 0 and 100, got '$GATE_FLOOR'"
fi

[ -f "$DEPLOY/host/setup-host.sh" ] || die "$DEPLOY is not mounted (deploy/prod, read-only)"
for k in tunnel verb upload; do
  [ -s "$KEYS/$k.pub" ] || die "$KEYS/$k.pub missing: run \`python -m tools.staging init\` (it writes state/keys/)"
done

# 1. host keys
install -d -m 0700 "$HOSTKEYS"
mkdir -p "$HOSTKEYS/etc/ssh"
ssh-keygen -A -f "$HOSTKEYS" >/dev/null   # creates only the missing ones, under $HOSTKEYS/etc/ssh
for f in "$HOSTKEYS"/etc/ssh/ssh_host_*_key; do
  install -m 0600 -o root -g root "$f" "/etc/ssh/$(basename "$f")"
  install -m 0644 -o root -g root "$f.pub" "/etc/ssh/$(basename "$f").pub"
done
mkdir -p /run/sshd

# 2. images, work and retired in one mount
install -d -m 0755 -o root -g root /srv /srv/memes "$ENV_ROOT"
[ -d "$ENV_ROOT/files" ] || die "$ENV_ROOT/files is not mounted (state/files)"
chown root:root "$ENV_ROOT/files"; chmod 0755 "$ENV_ROOT/files"
for d in images work retired; do
  mkdir -p "$ENV_ROOT/files/$d"
  if [ ! -L "$ENV_ROOT/$d" ]; then
    [ -e "$ENV_ROOT/$d" ] && die "$ENV_ROOT/$d exists and is not the symlink into files/"
    ln -s "files/$d" "$ENV_ROOT/$d"
  fi
done

# 3. first start: the VPS provisioning, unchanged
if [ ! -f "$MARKER" ]; then
  if ! id staging >/dev/null 2>&1; then
    useradd -m -s /bin/bash staging
  fi
  install -d -m 0700 -o staging -g staging /home/staging/.ssh
  if [ ! -s /home/staging/.ssh/authorized_keys ]; then
    tmp=$(mktemp -d)
    ssh-keygen -q -t ed25519 -N '' -C staging-admin-unused -f "$tmp/k"
    install -m 0600 -o staging -g staging "$tmp/k.pub" /home/staging/.ssh/authorized_keys
    rm -rf "$tmp"   # the private half is thrown away
  fi
  bash "$DEPLOY/host/setup-host.sh" it --admin-user staging \
    --tunnel-key "$KEYS/tunnel.pub" --verb-key "$KEYS/verb.pub" --upload-key "$KEYS/upload.pub" --skip-systemd
  sshd -t
  touch "$MARKER"
  say "setup-host.sh done"
else
  say "already set up ($MARKER); setup-host.sh not run again"
fi

# 3b. every start: free_floor_pct of [it] in gate.conf = STAGING_GATE_FREE_FLOOR_PCT (default 2). setup-host.sh copies the example's
#     10 %, right for the VPS (where an operator edits gate.conf by hand to change a cap); state/files lives on a shared workstation
#     drive that may be fuller than that. Only that one value changes; other keys and sections, owner and mode stay. Idempotent.
python3 - /etc/memes/gate.conf "$GATE_FLOOR" <<'PY'
import os, re, sys
path, value = sys.argv[1], sys.argv[2]
lines = open(path, encoding="utf-8").read().splitlines(keepends=True)
out, section, done, last_it = [], None, False, None
for line in lines:
    head = re.match(r"\s*\[([^\]]+)\]", line)
    if head:
        section = head.group(1).strip()
    elif section == "it":
        m = re.match(r"(\s*free_floor_pct\s*=\s*)([^#\s]*)(.*)$", line, re.S)
        if m:
            line, done = m.group(1) + value + m.group(3), True
    out.append(line)
    if section == "it" and line.strip():
        last_it = len(out)
if last_it is None:
    sys.exit("staging-host: gate.conf has no [it] section")
if not done:
    if not out[last_it - 1].endswith("\n"):
        out[last_it - 1] += "\n"
    out.insert(last_it, "free_floor_pct   = %s\n" % value)
text = "".join(out)
if text != "".join(lines):
    tmp = path + ".staging-tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.chmod(tmp, 0o644); os.chown(tmp, 0, 0); os.replace(tmp, path)
PY
say "gate.conf [it] free_floor_pct = $GATE_FLOOR"

# 4. Postgres relay
socat TCP-LISTEN:6436,bind=127.0.0.1,fork,reuseaddr TCP:db:5432 &

# 5. sshd
exec /usr/sbin/sshd -D -e

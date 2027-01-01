#!/usr/bin/env bash
# backup.sh <metal|general|it> -- backup of the only data that exists on prod and nowhere else (epic environment-data-sync, P5d-T7).
#
# What it writes into /srv/memes/<env>/backups (names below; the gate verb fetch-backup serves the newest *.dump and its sidecar):
#   memes-<env>-classp-<UTC stamp>.dump        pg_dump -Fc --data-only of exactly the tables listed in backup.tables (class P and backed-up class Q, generated
#                                              from sync/registry.py by `python -m sync.backup`), taken through `docker exec` over the
#                                              Unix socket of the database container as the role memes_<env>_sync_r (SELECT only)
#   memes-<env>-bugreports-<UTC stamp>.tar.gz  the bug-reports directory
#   memes-<env>-classp-<UTC stamp>.meta.json   the manifest: sizes, sha256, rows per table, `pg_restore_list: "ok"` (what verify S6 reads)
# Everything is first written into a root-only work directory (mktemp -d under /var/lib/memes/<env>, mode 0700), never into backups/ itself,
# and then `install`ed into backups/ as root:memesync-<env> 0640 (backups/ is root-owned, 0750: the gate account only reads it; nothing it
# could plant there is ever followed or trusted by this script). Within backups/ the files appear as *.part and are renamed (the .dump
# last, so fetch-backup never sees half a set); sets older than 14 days are removed. The lock lives in the work base, outside backups/.
#
# Heartbeat: /etc/memes/<env>/backup.heartbeat-url (0600, root, optional) holds one URL of a heartbeat service. A good run requests it, a
# failed one requests <url>/fail; the URL goes to curl on standard input, never on a command line or into the output. No file, no ping;
# a ping that fails never fails the backup. It is not in backup.env, which is handed to the database container.
#
# The password is NOT on a command line: /etc/memes/<env>/backup.env (0600, root, put there by hand) holds `PGPASSWORD=...` and is handed to
# `docker exec --env-file`. Run as root (docker); the timer memes-backup@<env> does.
#
# Overrides, all for tests or an unusual stack: DOCKER (binary or a wrapper), DB_CONTAINER (default: the compose service `db` of project
# memes-<env>), CURL (curl), BACKUP_HEARTBEAT_URL_FILE, MEMES_ROOT (default /srv/memes), BACKUP_ENV_FILE, BACKUP_TABLES, PYTHON (python3), RETENTION_DAYS (14), PG_SOCKET_DIR, MEMES_VARLIB (default /var/lib/memes).
set -euo pipefail
umask 077
export MSYS_NO_PATHCONV=1   # Git Bash on Windows rewrites /paths in arguments; harmless elsewhere

die() { echo "backup: $*" >&2; exit 1; }
say() { echo "backup: $*"; }

[ $# -eq 1 ] || die "usage: backup.sh <metal|general|it>"
ENV_NAME=$1
case "$ENV_NAME" in metal|general|it) ;; *) die "unknown environment '$ENV_NAME'" ;; esac
HEARTBEAT_FILE=${BACKUP_HEARTBEAT_URL_FILE:-/etc/memes/$ENV_NAME/backup.heartbeat-url}

ping_heartbeat() {   # "" after a good run, "/fail" after a bad one
  local url="" re='^https?://[^"\\[:space:]]+$'
  if [ -f "$HEARTBEAT_FILE" ]; then url=$(tr -d '\r' < "$HEARTBEAT_FILE") || url=""; fi
  url=${url%/}
  [[ "$url" =~ $re ]] || { say "no heartbeat: $HEARTBEAT_FILE is absent or does not hold one http(s) URL"; return 0; }
  printf 'url = "%s%s"\n' "$url" "$1" | "${CURL:-curl}" -fsS -m 10 --retry 3 -o /dev/null -K - >/dev/null 2>&1 ||
    echo "backup: heartbeat ping failed (the backup itself is not affected)" >&2
}

# One EXIT trap from here on, so that a run that dies early is reported too. It removes only what this run has made.
# Success is what DONE says, not the exit status: when a signal ends the script (systemd's timeout) the trap can see the status 0 of the
# command before.
W=""; LOCK_HELD=""; PARTS=(); DONE=""
on_exit() {
  local rc=$?
  trap - EXIT
  [ "${#PARTS[@]}" -eq 0 ] || rm -f "${PARTS[@]}"
  [ -z "$W" ] || rm -rf "$W"
  [ -z "$LOCK_HELD" ] || rm -rf "$LOCK_HELD"
  if [ -n "$DONE" ] && [ "$rc" = 0 ]; then ping_heartbeat ""; else ping_heartbeat "/fail"; fi
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
DB="memes_$ENV_NAME"
ROLE="memes_${ENV_NAME}_sync_r"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT=${MEMES_ROOT:-/srv/memes}
DOCKER=${DOCKER:-docker}
PYTHON=${PYTHON:-python3}
ENV_FILE=${BACKUP_ENV_FILE:-/etc/memes/$ENV_NAME/backup.env}
TABLES_FILE=${BACKUP_TABLES:-$HERE/backup.tables}
RETENTION_DAYS=${RETENTION_DAYS:-14}
SOCK=${PG_SOCKET_DIR:-/var/run/postgresql}
BK="$ROOT/$ENV_NAME/backups"
WORKBASE="${MEMES_VARLIB:-/var/lib/memes}/$ENV_NAME"
BUGS="$ROOT/$ENV_NAME/bug-reports"

[ -d "$BK" ] || die "$BK does not exist (run host/setup-host.sh $ENV_NAME)"
[ ! -L "$BK" ] || die "$BK is a symlink; refusing"
mkdir -p "$WORKBASE"
if [ "$(id -u)" = 0 ]; then
  # as root, the work base must be root-owned and not writable by anybody else (setup-host.sh makes it so)
  [ "$(stat -c '%u' "$WORKBASE")" = 0 ] && [ -z "$(find "$WORKBASE" -maxdepth 0 -perm /022)" ] || die "$WORKBASE must be owned by root and not group/world writable"
fi
[ -f "$ENV_FILE" ] || die "$ENV_FILE not found (a file with the single line PGPASSWORD=<password of $ROLE>)"
if [ "$(uname -s)" = Linux ]; then
  mode=$(stat -c %a "$ENV_FILE"); [ "$mode" = 600 ] || [ "$mode" = 400 ] || die "$ENV_FILE must be mode 0600 (is $mode)"
fi
[ -f "$TABLES_FILE" ] || die "$TABLES_FILE not found"

TABLES=()
while IFS= read -r line; do
  case "$line" in ''|'#'*) continue ;; esac
  [[ "$line" =~ ^[a-z][a-z0-9_]*$ ]] || die "bad table name in $TABLES_FILE"
  TABLES+=("$line")
done < "$TABLES_FILE"
[ "${#TABLES[@]}" -gt 0 ] || die "no tables in $TABLES_FILE"

C=${DB_CONTAINER:-}
if [ -z "$C" ]; then
  C=$("$DOCKER" ps -q --filter "label=com.docker.compose.project=memes-$ENV_NAME" --filter "label=com.docker.compose.service=db")
fi
[ -n "$C" ] && [ "$(echo "$C" | wc -w)" = 1 ] || die "need exactly one running db container for memes-$ENV_NAME (set DB_CONTAINER to override)"

dexec() { "$DOCKER" exec -i --env-file "$ENV_FILE" "$C" "$@" < "${STDIN:-/dev/null}"; }
psqlq() { dexec psql -X -w -A -t -h "$SOCK" -U "$ROLE" -d "$DB" -c "$1"; }

# the database must be the one this environment name says (marker set by provision.sh)
marker=$(psqlq "select current_database() || ' ' || coalesce(current_setting('memes.environment', true), '')" | tr -d '\r')
[ "$marker" = "$DB $ENV_NAME" ] || die "database marker mismatch: got '$marker', want '$DB $ENV_NAME'; refusing to back up"
server_version=$(psqlq "show server_version" | tr -d '\r')

LOCK="$WORKBASE/.backup.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  pid=$(cat "$LOCK/pid" 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then die "another backup is running (pid $pid)"; fi
  rm -rf "$LOCK"; mkdir "$LOCK"
fi
LOCK_HELD=$LOCK
echo $$ > "$LOCK/pid"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BASE="memes-$ENV_NAME-classp-$STAMP"
DUMP="$BASE.dump"; META="$BASE.meta.json"; BUG="memes-$ENV_NAME-bugreports-$STAMP.tar.gz"
W=$(mktemp -d "$WORKBASE/backup.XXXXXX")   # mode 0700, root only
PARTS=("$BK/$DUMP.part" "$BK/$META.part" "$BK/$BUG.part")

targs=()
for t in "${TABLES[@]}"; do targs+=(-t "public.$t"); done

say "dumping ${#TABLES[@]} tables of $DB as $ROLE"
# --exclude-table-data='public.*_seq': PostgreSQL 18 pulls the owned sequence (meme_impressions_id_seq) in with its table, and the read role has no
# privilege on sequences (and should not get one). Sequence positions are not needed: restore.sh sets them past the highest restored id.
dexec pg_dump -w -h "$SOCK" -U "$ROLE" -d "$DB" -Fc -a --lock-wait-timeout=60s "${targs[@]}" --exclude-table-data='public.*_seq' > "$W/$DUMP"
[ -s "$W/$DUMP" ] || die "empty dump"

# the dump must be readable and hold exactly the listed tables (this is the `pg_restore --list` result the manifest records)
listing=$(STDIN="$W/$DUMP" dexec pg_restore --list | tr -d '\r')
for t in "${TABLES[@]}"; do
  grep -Eq "TABLE DATA public $t( |$)" <<< "$listing" || die "dump does not hold table data of $t"
done
extra=$(echo "$listing" | grep -E "TABLE DATA" | grep -Evc "TABLE DATA public ($(IFS='|'; echo "${TABLES[*]}"))( |$)" || true)
[ "$extra" = 0 ] || die "dump holds table data of $extra table(s) that are not in $TABLES_FILE"

# exact rows per table, counted from the dump itself (COPY blocks), so a restore can be checked against it
STDIN="$W/$DUMP" dexec pg_restore -a -f - | tr -d '\r' | awk '
  /^COPY / { split($2, a, "."); cur = a[2]; rows[cur] = 0; next }
  /^\\\.$/ { cur = ""; next }
  cur != "" { rows[cur]++ }
  END { for (t in rows) print t, rows[t] }' > "$W/$BASE.rows.tmp"

if [ -d "$BUGS" ]; then
  say "archiving bug reports"
  rc=0; tar -C "$ROOT/$ENV_NAME" -czf - bug-reports > "$W/$BUG" || rc=$?
  [ "$rc" -le 1 ] || die "tar failed with $rc"   # 1 = a file changed while it was read: the archive is still usable
else
  BUG=""
fi

sha() { sha256sum "$1" | cut -d' ' -f1; }
size() { wc -c < "$1" | tr -d ' '; }
dump_sha=$(sha "$W/$DUMP"); dump_size=$(size "$W/$DUMP")
bug_sha=""; bug_size=0
if [ -n "$BUG" ]; then bug_sha=$(sha "$W/$BUG"); bug_size=$(size "$W/$BUG"); fi

"$PYTHON" - "$W/$META" "$ENV_NAME" "$DUMP" "$dump_size" "$dump_sha" "$BUG" "$bug_size" "$bug_sha" "$server_version" "$W/$BASE.rows.tmp" <<'PY'
import json, sys, datetime
out, env, dump, dsize, dsha, bug, bsize, bsha, ver, rows_file = sys.argv[1:]
rows = {}
for line in open(rows_file, encoding="utf-8"):
    name, n = line.split()
    rows[name] = int(n)
doc = {
    "format": 1, "environment": env, "database": "memes_" + env,
    "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "server_version": ver, "pg_restore_list": "ok",
    "dump": {"name": dump, "size": int(dsize), "sha256": dsha},
    "bug_reports": ({"name": bug, "size": int(bsize), "sha256": bsha} if bug else None),
    "rows": rows,
}
with open(out, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(doc, fh, sort_keys=True, indent=1)
    fh.write("\n")
PY

# Publish into backups/: `install` creates a NEW file (it unlinks an existing destination, it never writes through a symlink) as
# root:memesync-<env> 0640, so the gate account can read it (fetch-backup) and nothing else; then the rename. The dump goes last.
publish() { # name
  local owner=()
  if [ "$(id -u)" = 0 ] && getent group "memesync-$ENV_NAME" >/dev/null 2>&1; then owner=(-o root -g "memesync-$ENV_NAME"); fi
  install -m 0640 ${owner[@]+"${owner[@]}"} "$W/$1" "$BK/$1.part"
  mv -f "$BK/$1.part" "$BK/$1"
}
[ -z "$BUG" ] || publish "$BUG"
publish "$META"
publish "$DUMP"      # last: the dump is what fetch-backup looks for
say "wrote $DUMP ($dump_size bytes, sha256 ${dump_sha:0:12}...)"

# rotation: sets older than RETENTION_DAYS go, and any .part left by a crash; the set just written is newer than both
find "$BK" -maxdepth 1 -type f \( -name "memes-$ENV_NAME-classp-*" -o -name "memes-$ENV_NAME-bugreports-*" \) -mtime "+$RETENTION_DAYS" -delete
find "$BK" -maxdepth 1 -type f -name "memes-$ENV_NAME-*.part" -mtime +1 -delete
say "done"
DONE=1

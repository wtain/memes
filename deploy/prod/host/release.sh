#!/usr/bin/env bash
# release.sh -- releases ONE environment to images already loaded on this host. Run as root on the VPS.
#
#   release.sh status  <metal|general|it>
#   release.sh release <metal|general|it> <full commit sha> [--allow-migrations] [--no-rollback] [--compose-sha256 HASH]
#
# Steps: images present, compose file, pending migrations (a backup first, with --allow-migrations), migrate, BACKEND_TAG,
# restart, memes.revision. A failure after the restart goes back to the previous release; the schema stays. --no-rollback (for a
# migration the old image cannot run on) stops the backend instead. The db service is never started or recreated here.
# Exit codes: 0 done, 1 failed with the running backend unchanged, 2 refused (nothing done), 3 rolled back, 5 ROLLBACK FAILED
# (or stopped by --no-rollback): look at that environment now.
# A dropped ssh session does not interrupt the restart: its output goes to <varlib>/<env>/release.log, and HUP is ignored.
#
# It runs from root-owned /opt/memes/deploy (compose.yaml, env/<env>.prod.env): a script run as root must not read files another
# account can edit. It never prints a value of an env file.
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows rewrites /paths in arguments; harmless elsewhere
exec </dev/null              # docker compose reads stdin: the caller's (a loop over environments) is not ours to consume

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR=${MEMES_DEPLOY_DIR:-/opt/memes/deploy}   # overridable for tests only, like the next three
VARLIB=${MEMES_VARLIB:-/var/lib/memes}
DOCKER=${DOCKER:-docker}
BACKUP=${BACKUP:-$HERE/backup.sh}
WAIT_SECONDS=180

# Printing is best effort: a terminal that went away must not change what the script does or how it exits.
say() { echo "release: $*" || true; }
warn() { echo "release: $*" >&2 || true; }
die() { local code=$1; shift; warn "$*"; exit "$code"; }
usage() { sed -n '2,5p' "${BASH_SOURCE[0]}" >&2; exit 2; }

[ $# -ge 2 ] || usage
VERB=$1
ENV_NAME=$2
shift 2
case "$ENV_NAME" in metal|general|it) ;; *) die 2 "unknown environment '$ENV_NAME' (metal, general, it)" ;; esac
SHA="" ALLOW_MIGRATIONS="" NO_ROLLBACK="" COMPOSE_HASH=""
case "$VERB" in
  status) [ $# -eq 0 ] || usage ;;
  release)
    [ $# -ge 1 ] || usage
    SHA=$1; shift
    [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die 2 "the commit must be the full 40 character sha"
    while [ $# -gt 0 ]; do
      case "$1" in
        --allow-migrations) ALLOW_MIGRATIONS=1; shift ;;
        --no-rollback) NO_ROLLBACK=1; shift ;;
        --compose-sha256) [ $# -ge 2 ] || usage; COMPOSE_HASH=$2; shift 2 ;;
        *) usage ;;
      esac
    done ;;
  *) usage ;;
esac

[ "$(id -u)" = 0 ] || [ -n "${MEMES_DEPLOY_DIR:-}" ] || die 2 "run as root"
ENV_FILE="$DIR/env/$ENV_NAME.prod.env"
[ -f "$DIR/compose.yaml" ] || die 2 "$DIR/compose.yaml not found (see deploy/prod/README.md, \"Release runbook\")"
[ -f "$ENV_FILE" ] || die 2 "$ENV_FILE not found"
unset BACKEND_TAG   # a shell variable would win over the env file

compose() {
  "$DOCKER" compose -p "memes-$ENV_NAME" -f "$DIR/compose.yaml" --project-directory "$DIR" --env-file "$ENV_FILE" "$@"
}
# the same with the new tag, before the env file is touched
with_new() { BACKEND_TAG=$SHA compose "$@"; }
sql() { compose exec -T -u postgres db psql -X -q -A -t -v ON_ERROR_STOP=1 -d "memes_$ENV_NAME" -c "$1"; }
# --no-deps: without it `run` recreates db when compose.yaml changed it, before anything was approved
job() { with_new --profile ops run --rm --no-deps -T migrate "$@"; }
current_tag() { sed -n 's/^BACKEND_TAG=//p' "$ENV_FILE" | tail -1 | tr -d '\r'; }
current_revision() { sql "select current_setting('memes.revision', true)" | tr -d '\r'; }

if [ "$VERB" = status ]; then
  revision=$(current_revision) || die 1 "cannot read the revision marker (is the db of memes-$ENV_NAME running?)"
  say "env=$ENV_NAME tag=$(current_tag) revision=$revision"
  exit 0
fi

# ---------------------------------------------------------------------------------------------------------------- one at a time
mkdir -p "$VARLIB/$ENV_NAME"
if command -v flock >/dev/null; then   # util-linux: always present on Debian/Ubuntu; the kernel drops the lock when we are gone
  exec 9>"$VARLIB/$ENV_NAME/release.lock"
  flock -n 9 || die 2 "another release of $ENV_NAME is running"
else
  say "NOTE no flock here: no protection against two concurrent releases"
fi

# ---------------------------------------------------------------------------------------------------------------- checks
for image in memes-backend memes-migrate; do
  "$DOCKER" image inspect "$image:$SHA" >/dev/null 2>&1 || die 2 "image $image:$SHA is not on this host (docker load it first)"
done
if [ -n "$COMPOSE_HASH" ]; then
  installed=$(tr -d '\r' < "$DIR/compose.yaml" | sha256sum | cut -d' ' -f1)
  [ "$installed" = "$COMPOSE_HASH" ] || die 2 "$DIR/compose.yaml differs from the one of this commit: install it first"
fi
with_new config -q || die 2 "compose refuses the configuration (a key missing in $ENV_FILE?)"
previous_tag=$(current_tag)
previous_revision=$(current_revision) || die 1 "cannot read the revision marker (is the db of memes-$ENV_NAME running?)"
# What to go back to. The marker is written after a release succeeded, so it wins over a tag left ahead by hand or by a cut run.
way_back=$previous_tag
if [[ "$previous_revision" =~ ^[0-9a-f]{40}$ ]] && [ "$previous_tag" != "$previous_revision" ]; then
  say "WARNING BACKEND_TAG (${previous_tag:-unset}) differs from memes.revision; a failure goes back to $previous_revision"
  way_back=$previous_revision
elif [ -z "$previous_revision" ] && [ "$previous_tag" = "$SHA" ]; then
  way_back=""
fi
if [ -n "$way_back" ] && ! "$DOCKER" image inspect "memes-backend:$way_back" >/dev/null 2>&1; then
  say "WARNING image memes-backend:$way_back is not on this host: there will be no way back"
  way_back=""
fi

code=0
job pending || code=$?
case "$code" in
  0) say "no pending migrations" ;;
  4) [ -n "$ALLOW_MIGRATIONS" ] || die 2 "this release has database migrations: read them, then add --allow-migrations"
     if [ -z "$previous_revision" ]; then
       say "pending migrations: no release was ever recorded here, so there is nothing to back up"
     else
       say "pending migrations: backing up first"
       "$BACKUP" "$ENV_NAME" || die 1 "the backup failed; nothing was migrated"
     fi ;;
  2) die 2 "the image refused the check, see the line above (a database ahead of it, or an image older than this script)" ;;
  *) die 1 "the migration check failed (exit $code); the running backend is unchanged" ;;
esac
job || die 1 "the migrate job failed; the running backend is unchanged (read the lines above)"

# ---------------------------------------------------------------------------------------------------------------- switch
set_tag() {  # rewrites BACKEND_TAG, keeping the file's owner and mode. Chained with &&: callers use it in a `||` list
  local tmp="$ENV_FILE.release.tmp"
  cp -p "$ENV_FILE" "$tmp" &&
    if grep -q '^BACKEND_TAG=' "$ENV_FILE"; then
      sed "s/^BACKEND_TAG=.*/BACKEND_TAG=$1/" "$ENV_FILE" > "$tmp"
    else
      { [ -z "$(tail -c1 "$ENV_FILE")" ] || echo >> "$tmp"; } && printf 'BACKEND_TAG=%s\n' "$1" >> "$tmp"
    fi &&
    mv -f "$tmp" "$ENV_FILE" || { rm -f "$tmp"; return 1; }
}

LOG="$VARLIB/$ENV_NAME/release.log"
{ : > "$LOG"; } 2>/dev/null || LOG=/dev/null
# compose writes to the log, not to the terminal: a dead terminal must not break it half way through a restart
logged() {
  local code=0 from
  from=$(wc -l < "$LOG" 2>/dev/null || echo 0)
  "$@" >>"$LOG" 2>&1 || code=$?
  tail -n "+$((from + 1))" "$LOG" 2>/dev/null || true
  return "$code"
}
# --wait: the /health healthcheck. --no-deps: the db is running and is not this script's to recreate.
start() { logged compose up -d --no-deps --wait --wait-timeout "$WAIT_SECONDS" backend metrics; }

switching=""
on_exit() {  # any way out of the switch that did not say where it left things
  local code=$?
  if [ -n "$switching" ]; then
    warn "ROLLBACK FAILED: stopped unexpectedly (exit $code) during the switch; check BACKEND_TAG and the backend of memes-$ENV_NAME"
    exit 5
  fi
}
finish() { switching=""; die "$@"; }

rollback() {
  trap '' HUP INT TERM PIPE
  warn "$1"
  if [ -n "$NO_ROLLBACK" ]; then
    logged compose stop backend metrics || true
    finish 5 "--no-rollback: the backend of memes-$ENV_NAME is stopped with BACKEND_TAG=$SHA; fix it and release again"
  fi
  if [ -z "$way_back" ] || [ "$way_back" = "$SHA" ]; then
    finish 5 "ROLLBACK FAILED: there is no previous release to go back to; look at the backend of memes-$ENV_NAME now"
  fi
  set_tag "$way_back" || finish 5 "ROLLBACK FAILED: cannot write $ENV_FILE (disk full?); it may still name $SHA"
  local marker="ALTER DATABASE memes_$ENV_NAME RESET memes.revision"
  [ -z "$previous_revision" ] || marker="ALTER DATABASE memes_$ENV_NAME SET memes.revision = '$previous_revision'"
  if start && sql "$marker"; then
    finish 3 "rolled back to $way_back; the schema stays as migrated"
  fi
  finish 5 "ROLLBACK FAILED: BACKEND_TAG is back to $way_back but memes-$ENV_NAME is not healthy; look at it now"
}

trap '' HUP PIPE   # from here a dropped session changes nothing: the switch ends in success or in a rollback
trap 'rollback "interrupted during the switch"' INT TERM
trap on_exit EXIT
switching=1
set_tag "$SHA" || finish 1 "cannot write $ENV_FILE (disk full?); the running backend is unchanged"
start || rollback "the new backend did not become healthy"
sql "ALTER DATABASE memes_$ENV_NAME SET memes.revision = '$SHA'" || rollback "could not set memes.revision"
switching=""
trap '' INT TERM
say "$ENV_NAME is on $SHA (before: ${previous_tag:-none})"
exit 0

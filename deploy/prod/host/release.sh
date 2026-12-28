#!/usr/bin/env bash
# release.sh -- releases ONE environment to images already loaded on this host. Run as root on the VPS.
#
#   release.sh status  <metal|general|it>
#   release.sh release <metal|general|it> <full commit sha> [--allow-migrations] [--compose-sha256 HASH]
#
# Steps: images present, compose file, pending migrations (a backup first, with --allow-migrations), migrate, BACKEND_TAG,
# restart, memes.revision. A failure after the restart goes back to the previous tag and marker; the schema stays.
# Exit codes: 0 done, 1 failed with the running backend unchanged, 2 refused (nothing done), 3 rolled back, 5 ROLLBACK FAILED.
#
# It runs from root-owned /opt/memes/deploy (compose.yaml, env/<env>.prod.env): a script run as root must not read files another
# account can edit. It never prints a value of an env file.
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows rewrites /paths in arguments; harmless elsewhere

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR=${MEMES_DEPLOY_DIR:-/opt/memes/deploy}   # overridable for tests only, like the next three
VARLIB=${MEMES_VARLIB:-/var/lib/memes}
DOCKER=${DOCKER:-docker}
BACKUP=${BACKUP:-$HERE/backup.sh}
WAIT_SECONDS=180

say() { echo "release: $*"; }
die() { local code=$1; shift; echo "release: $*" >&2; exit "$code"; }
usage() { sed -n '2,5p' "${BASH_SOURCE[0]}" >&2; exit 2; }

[ $# -ge 2 ] || usage
VERB=$1
ENV_NAME=$2
shift 2
case "$ENV_NAME" in metal|general|it) ;; *) die 2 "unknown environment '$ENV_NAME' (metal, general, it)" ;; esac
SHA="" ALLOW_MIGRATIONS="" COMPOSE_HASH=""
case "$VERB" in
  status) [ $# -eq 0 ] || usage ;;
  release)
    [ $# -ge 1 ] || usage
    SHA=$1; shift
    [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die 2 "the commit must be the full 40 character sha"
    while [ $# -gt 0 ]; do
      case "$1" in
        --allow-migrations) ALLOW_MIGRATIONS=1; shift ;;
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
current_tag() { sed -n 's/^BACKEND_TAG=//p' "$ENV_FILE" | tail -1 | tr -d '\r'; }
current_revision() { sql "select current_setting('memes.revision', true)" | tr -d '\r'; }

if [ "$VERB" = status ]; then
  revision=$(current_revision) || die 1 "cannot read the revision marker (is the db of memes-$ENV_NAME running?)"
  say "env=$ENV_NAME tag=$(current_tag) revision=$revision"
  exit 0
fi

# ---------------------------------------------------------------------------------------------------------------- one at a time
mkdir -p "$VARLIB/$ENV_NAME"
LOCK="$VARLIB/$ENV_NAME/.release.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  pid=$(cat "$LOCK/pid" 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then die 2 "another release of $ENV_NAME is running (pid $pid)"; fi
  rm -rf "$LOCK"; mkdir "$LOCK"
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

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

code=0
with_new --profile ops run --rm migrate pending || code=$?
case "$code" in
  0) say "no pending migrations" ;;
  4) [ -n "$ALLOW_MIGRATIONS" ] || die 2 "this release has database migrations: read them, then add --allow-migrations"
     if [ -z "$previous_revision" ]; then
       say "pending migrations: no release was ever recorded here, so there is nothing to back up"
     else
       say "pending migrations: backing up first"
       "$BACKUP" "$ENV_NAME" || die 1 "the backup failed; nothing was migrated"
     fi ;;
  2) die 2 "the image refused the check (a database ahead of it, or an image older than this script)" ;;
  *) die 1 "the migration check failed (exit $code); the running backend is unchanged" ;;
esac
with_new --profile ops run --rm migrate || die 1 "the migrate job failed; the running backend is unchanged (read the lines above)"

# ---------------------------------------------------------------------------------------------------------------- switch
set_tag() {  # rewrites BACKEND_TAG in place of the file, keeping its owner and mode
  local tmp="$ENV_FILE.release.tmp"
  cp -p "$ENV_FILE" "$tmp"
  if grep -q '^BACKEND_TAG=' "$ENV_FILE"; then
    sed "s/^BACKEND_TAG=.*/BACKEND_TAG=$1/" "$ENV_FILE" > "$tmp"
  else
    printf 'BACKEND_TAG=%s\n' "$1" >> "$tmp"
  fi
  mv -f "$tmp" "$ENV_FILE"
}
start() { compose up -d --wait --wait-timeout "$WAIT_SECONDS" backend metrics; }   # --wait: the /health healthcheck

rollback() {
  trap '' HUP INT TERM
  echo "release: $1" >&2
  if [ -z "$previous_tag" ]; then
    die 5 "ROLLBACK FAILED: there is no previous release to go back to; look at the backend of memes-$ENV_NAME now"
  fi
  set_tag "$previous_tag"
  local marker="ALTER DATABASE memes_$ENV_NAME RESET memes.revision"
  [ -z "$previous_revision" ] || marker="ALTER DATABASE memes_$ENV_NAME SET memes.revision = '$previous_revision'"
  if start && sql "$marker"; then
    die 3 "rolled back to $previous_tag; the schema stays as migrated"
  fi
  die 5 "ROLLBACK FAILED: BACKEND_TAG is back to $previous_tag but memes-$ENV_NAME is not healthy; look at it now"
}

trap 'rollback "interrupted during the switch"' HUP INT TERM
set_tag "$SHA"
start || rollback "the new backend did not become healthy"
sql "ALTER DATABASE memes_$ENV_NAME SET memes.revision = '$SHA'" || rollback "could not set memes.revision"
trap '' HUP INT TERM
say "$ENV_NAME is on $SHA (before: ${previous_tag:-none})"

#!/usr/bin/env bash
# install-web.sh -- installs the prod web build of ONE environment (A8 task 3). Run as root on the VPS.
#
#   install-web.sh <metal|general|it> <web-build.tar.gz>
#   install-web.sh <metal|general|it> --rollback          # puts web.prev (the build before the last install) back
#
# The archive is made on the workstation by `python -m tools.prod_web --env <env>`. It is copied into a root-only work directory, listed BEFORE
# anything is extracted and refused when index.html is missing, a member has an absolute path or a `..` component, a member is anything but a plain
# file or directory (links, devices), or the unpacked size is over WEB_MAX_MB (default 200). It is extracted into <srv>/<env>/web.new and the
# extracted tree is checked again.
#
# The edge Caddy bind-mounts <srv>/<env>/web itself, and a bind mount stays on the directory that existed when the container started: renaming
# directories (web -> web.prev, web.new -> web) would leave Caddy serving the old one. So the DIRECTORY NEVER CHANGES: every new file is written
# next to its place under a temporary name and renamed into it (each rename is atomic), index.html goes in last (until then the old index and the
# old hashed assets are still all there), then files that are not part of the new build are removed. Visitors see the old build or the new one,
# never a half copy. The previous content is kept as web.prev (a copy, outside the mount) for --rollback.
set -euo pipefail

SRV=${MEMES_SRV:-/srv/memes}          # overridable for tests only
MAX_MB=${WEB_MAX_MB:-200}

die() { echo "install-web: $*" >&2; exit 1; }
say() { echo "install-web: $*"; }

[ $# -eq 2 ] || { sed -n '2,5p' "${BASH_SOURCE[0]}" >&2; exit 2; }
ENV_NAME=$1
ARG=$2
case "$ENV_NAME" in
  metal|general|it) ;;
  *) die "unknown environment '$ENV_NAME' (metal, general, it)" ;;
esac
ENV_ROOT="$SRV/$ENV_NAME"
WEB="$ENV_ROOT/web"
[ -d "$ENV_ROOT" ] || die "$ENV_ROOT does not exist (run setup-host.sh first)"

# The tree is owned by root:root on purpose: this script runs as root and writes into it, so an account that owned web/ could plant a symlink
# and make root write or chown through it. Caddy only reads it. (setup-host.sh creates web/ as root; an older host: re-run setup-host.sh.)
if [ "$(id -u)" != 0 ] && [ -z "${MEMES_SRV:-}" ]; then
  die "run as root"
fi
[ ! -L "$WEB" ] || die "$WEB is a symbolic link"
if [ "$(id -u)" = 0 ] && [ "$(stat -c %U "$WEB" 2>/dev/null || echo root)" != root ]; then
  die "$WEB is not owned by root (re-run setup-host.sh $ENV_NAME): refusing to write into a tree another account owns"
fi
own=()

# one install at a time per environment
if command -v flock >/dev/null; then   # util-linux: always present on Debian/Ubuntu
  exec 9>"$ENV_ROOT/.install-web.lock"
  flock -n 9 || die "another install-web is running for $ENV_NAME"
else
  say "NOTE no flock here: no protection against two concurrent installs"
fi

[ -d "$WEB" ] || install -d -m 755 "$WEB"

# publish SRC_DIR: write every file of SRC_DIR into $WEB without ever replacing the directory, index.html last, then prune
publish() {
  local src=$1 rel dir tmp
  while IFS= read -r -d '' rel; do
    [ "$rel" = "./index.html" ] && continue
    dir=$(dirname "$rel")
    install -d -m 755 "$WEB/$dir"
    tmp="$WEB/$dir/.install-web.$$.tmp"
    install -m 644 "$src/$rel" "$tmp"
    mv -fT "$tmp" "$WEB/$rel"
  done < <(cd "$src" && find . -type f -print0)
  tmp="$WEB/.install-web.$$.tmp"
  install -m 644 "$src/index.html" "$tmp"
  mv -fT "$tmp" "$WEB/index.html"
  # files that are not part of the new build
  (cd "$src" && find . -type f -print0 | sort -z) > "$WORK/new.list"
  (cd "$WEB" && find . -type f -print0 | sort -z) > "$WORK/live.list"
  comm -z -13 "$WORK/new.list" "$WORK/live.list" | (cd "$WEB" && xargs -0 -r rm -f --)
  find "$WEB" -mindepth 1 -type d -empty -delete
}

keep_previous() {  # a copy of the live content, outside the mount
  rm -rf "$ENV_ROOT/web.prev"
  if [ -n "$(ls -A "$WEB")" ]; then
    cp -a "$WEB" "$ENV_ROOT/web.prev"
    say "previous build kept as web.prev"
  fi
}

WORK=$(mktemp -d "$ENV_ROOT/.install-web-work.XXXXXX")
trap 'rm -rf "$WORK" "$ENV_ROOT/web.new"; find "$WEB" -name ".install-web.*.tmp" -delete 2>/dev/null || true' EXIT

if [ "$ARG" = "--rollback" ]; then
  [ -d "$ENV_ROOT/web.prev" ] && [ -f "$ENV_ROOT/web.prev/index.html" ] || die "no web.prev with an index.html to go back to"
  cp -a "$WEB" "$WORK/current"          # becomes the new web.prev, so a rollback can be rolled back
  publish "$ENV_ROOT/web.prev"
  rm -rf "$ENV_ROOT/web.prev"
  mv "$WORK/current" "$ENV_ROOT/web.prev"
  say "rolled back to the previous build"
  exit 0
fi

TARBALL=$ARG
[ -f "$TARBALL" ] || die "archive $TARBALL not found"
cp -- "$TARBALL" "$WORK/in.tar.gz"      # the archive the checks and the extraction read cannot change under us
chmod 600 "$WORK/in.tar.gz"
A="$WORK/in.tar.gz"

# ------------------------------------------------------------------------------------------------------------- check the listing
names=$(tar --force-local -tf "$A") || die "cannot read $TARBALL as a tar archive"
long=$(tar --force-local --numeric-owner -tvf "$A") || die "cannot read $TARBALL as a tar archive"
[ -n "$names" ] || die "archive is empty"
total=0
while IFS= read -r line; do
  case "${line:0:1}" in
    -|d) ;;
    *) die "refused: member that is not a plain file or directory: $line" ;;
  esac
  size=$(awk '{print $3}' <<< "$line")
  case "$size" in ''|*[!0-9]*) die "refused: cannot read the size of a member: $line" ;; esac
  total=$((total + size))
done <<< "$long"
[ "$total" -le $((MAX_MB * 1024 * 1024)) ] || die "refused: the archive unpacks to more than $MAX_MB MB"
has_index=0
while IFS= read -r name; do
  case "$name" in
    /*) die "refused: absolute path in archive: $name" ;;
  esac
  case "/$name/" in
    */../*) die "refused: '..' component in archive: $name" ;;
  esac
  case "$name" in index.html|./index.html) has_index=1 ;; esac
done <<< "$names"
[ "$has_index" = 1 ] || die "refused: archive has no index.html at its top level"
say "archive checked"

# ------------------------------------------------------------------------------------------------------------- extract, check again, publish
NEW="$ENV_ROOT/web.new"
rm -rf "$NEW"
mkdir "$NEW"
(cd "$NEW" && tar --force-local -xf "$A" --no-same-owner --no-same-permissions) || die "extraction failed; the live web is untouched"
find "$NEW" -type d -exec chmod 755 {} +    # an archive may carry modes (a directory 0000) that would stop even the next steps
find "$NEW" -type f -exec chmod 644 {} +
[ -f "$NEW/index.html" ] || die "refused: no index.html after extraction"
[ -z "$(find "$NEW" ! -type f ! -type d -print -quit)" ] || die "refused: the extracted tree holds something that is not a plain file or directory"
say "extracted into $NEW"

keep_previous
publish "$NEW"
say "installed into $WEB (the directory itself is unchanged, so the edge sees it at once)"

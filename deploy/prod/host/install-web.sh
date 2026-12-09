#!/usr/bin/env bash
# install-web.sh -- installs the prod web build of ONE environment (A8 task 3). Run as root on the VPS.
#
#   install-web.sh <metal|general|it> <web-build.tar.gz>
#
# The archive is made on the workstation by `python -m tools.prod_web --env <env>`. It is listed BEFORE anything is extracted and refused
# when index.html is missing, a member has an absolute path or a `..` component, or a member is anything but a plain file or directory
# (links, devices). It is extracted into a fresh sibling <srv>/<env>/web.new, then swapped in with directory renames, so visitors see the
# old build or the new one, never a half copy; the previous build stays as web.prev. On any refusal the live web/ is not touched.
set -euo pipefail

SRV=${MEMES_SRV:-/srv/memes}          # overridable for tests only

die() { echo "install-web: $*" >&2; exit 1; }
say() { echo "install-web: $*"; }

[ $# -eq 2 ] || { sed -n '2,5p' "${BASH_SOURCE[0]}" >&2; exit 2; }
ENV_NAME=$1
TARBALL=$2
case "$ENV_NAME" in
  metal|general|it) ;;
  *) die "unknown environment '$ENV_NAME' (metal, general, it)" ;;
esac
[ -f "$TARBALL" ] || die "archive $TARBALL not found"
TARBALL="$(cd "$(dirname "$TARBALL")" && pwd)/$(basename "$TARBALL")"   # absolute: the extraction runs from another directory
OWNER="memesync-$ENV_NAME"
ENV_ROOT="$SRV/$ENV_NAME"
[ -d "$ENV_ROOT" ] || die "$ENV_ROOT does not exist (run setup-host.sh first)"

# ------------------------------------------------------------------------------------------------------------- check the listing
names=$(tar --force-local -tf "$TARBALL") || die "cannot read $TARBALL as a tar archive"
long=$(tar --force-local -tvf "$TARBALL") || die "cannot read $TARBALL as a tar archive"
[ -n "$names" ] || die "archive is empty"
while IFS= read -r line; do
  case "${line:0:1}" in
    -|d) ;;
    *) die "refused: member that is not a plain file or directory: $line" ;;
  esac
done <<< "$long"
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

# ------------------------------------------------------------------------------------------------------------- extract and swap
NEW="$ENV_ROOT/web.new"
rm -rf "$NEW"
mkdir "$NEW"
if ! (cd "$NEW" && tar --force-local -xf "$TARBALL" --no-same-owner --no-same-permissions); then
  rm -rf "$NEW"; die "extraction failed; the live web is untouched"
fi
[ -f "$NEW/index.html" ] || { rm -rf "$NEW"; die "refused: no index.html after extraction"; }
find "$NEW" -type d -exec chmod 755 {} +
find "$NEW" -type f -exec chmod 644 {} +
if [ "$(id -u)" = 0 ] && getent passwd "$OWNER" >/dev/null; then
  chown -R "$OWNER:$OWNER" "$NEW"
  say "owner $OWNER set"
elif [ -n "${MEMES_SRV:-}" ]; then
  say "NOTE owner not set (not root or no $OWNER account; test override)"
else
  rm -rf "$NEW"; die "run as root with the account $OWNER present (setup-host.sh creates it)"
fi
say "extracted into $NEW"

if [ -d "$ENV_ROOT/web" ]; then
  rm -rf "$ENV_ROOT/web.prev"
  mv "$ENV_ROOT/web" "$ENV_ROOT/web.prev"
  say "previous build kept as web.prev"
fi
if ! mv "$NEW" "$ENV_ROOT/web"; then
  # put the previous build back so the site is not left without a web directory
  [ -d "$ENV_ROOT/web.prev" ] && mv "$ENV_ROOT/web.prev" "$ENV_ROOT/web"
  die "swap failed; the previous build was restored"
fi
say "installed $ENV_ROOT/web"

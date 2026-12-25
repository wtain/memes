#!/usr/bin/env bash
# install-site.sh -- adds, replaces or removes the site file of ONE application of another repository on the edge Caddy (APPS.md).
# Run as root on the VPS, from a checkout of deploy/prod.
#
#   install-site.sh <app> <site-file>
#   install-site.sh <app> --remove
#
# The whole configuration (the edge Caddyfile, the installed site files and the new one) is validated by the pinned Caddy image first;
# a refused file changes nothing. Then the file moves into place and the running edge reloads; a failed reload puts the folder back.
# Do not copy files into the folder by hand: a bad one stops Caddy at its next restart, and every site with it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="$(dirname "$HERE")"                                   # deploy/prod
SITES=${EDGE_SITES_DIR:-/srv/edge/sites.d}                    # overridable for tests only
ENV_FILE=${EDGE_ENV_FILE:-$DEPLOY/env/edge.prod.env}
DOCKER=${DOCKER:-docker}

die() { echo "install-site: $*" >&2; exit 1; }
say() { echo "install-site: $*"; }

[ $# -eq 2 ] || { sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2; }
APP=$1
ARG=$2
LC_ALL=C
[[ "$APP" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || die "bad application name '$APP' (lower case letters, digits and '-', at most 31)"
if [ "$(id -u)" != 0 ] && [ -z "${EDGE_SITES_DIR:-}" ]; then
  die "run as root"
fi
[ -d "$SITES" ] || die "$SITES does not exist (run setup-host.sh first)"
[ -f "$ENV_FILE" ] || die "$ENV_FILE not found: validation needs the hostnames of the edge"
TARGET="$SITES/$APP.caddy"

if command -v flock >/dev/null; then
  exec 9>"$SITES/.install-site.lock"
  flock -n 9 || die "another install-site is running"
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"; rm -f "$SITES/.$APP.tmp"' EXIT
chmod 755 "$WORK"
mkdir -m 755 "$WORK/sites.d"
for f in "$SITES"/*.caddy; do
  if [ -f "$f" ]; then cp "$f" "$WORK/sites.d/"; fi
done

if [ "$ARG" = "--remove" ]; then
  [ -f "$TARGET" ] || die "no site of '$APP' is installed"
  rm "$WORK/sites.d/$APP.caddy"
else
  [ -f "$ARG" ] || die "site file $ARG not found"
  cp -- "$ARG" "$WORK/sites.d/$APP.caddy"      # what is validated is what gets installed
  chmod 644 "$WORK/sites.d/$APP.caddy"
fi

# ---------------------------------------------------------------------------------------------------------------- validate
IMAGE=$(sed -n 's/^[[:space:]]*image:[[:space:]]*\(caddy:[^[:space:]]*\).*/\1/p' "$DEPLOY/edge/compose.yaml")
[ -n "$IMAGE" ] || die "no caddy image in $DEPLOY/edge/compose.yaml"
hostpath() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else printf '%s' "$1"; fi; }   # Git Bash: the tests on Windows
MSYS_NO_PATHCONV=1 "$DOCKER" run --rm --network none --env-file "$(hostpath "$ENV_FILE")" \
  -v "$(hostpath "$DEPLOY/edge/Caddyfile"):/etc/caddy/Caddyfile:ro" \
  -v "$(hostpath "$DEPLOY/edge/snippets.caddy"):/etc/caddy/snippets.caddy:ro" \
  -v "$(hostpath "$WORK/sites.d"):/etc/caddy/sites.d:ro" \
  "$IMAGE" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >"$WORK/validate.log" 2>&1 ||
  { tail -n 5 "$WORK/validate.log" >&2; die "refused: the configuration with this change does not validate; nothing was changed"; }

# ---------------------------------------------------------------------------------------------------------------- apply and reload
had_previous=0
if [ -f "$TARGET" ]; then cp -p "$TARGET" "$WORK/previous"; had_previous=1; fi
put() {   # source file -> TARGET, atomically (the temporary name does not match *.caddy)
  cp "$1" "$SITES/.$APP.tmp"
  chmod 644 "$SITES/.$APP.tmp"
  mv -f "$SITES/.$APP.tmp" "$TARGET"
}
if [ "$ARG" = "--remove" ]; then rm "$TARGET"; else put "$WORK/sites.d/$APP.caddy"; fi

edge=$("$DOCKER" ps -q --filter label=com.docker.compose.project=memes-edge --filter label=com.docker.compose.service=caddy)
if [ -z "$edge" ]; then
  say "done; the edge is not running, it reads the folder at its next start"
  exit 0
fi
if ! MSYS_NO_PATHCONV=1 "$DOCKER" exec "$edge" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then
  if [ "$had_previous" = 1 ]; then put "$WORK/previous"; else rm -f "$TARGET"; fi
  die "the edge refused to reload; the folder is as it was and the old configuration keeps serving"
fi
say "done; the edge reloaded"

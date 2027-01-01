#!/usr/bin/env bash
# install-site.sh -- adds, replaces or removes the site file of ONE application of another repository on the edge Caddy (APPS.md).
# Run as root on the VPS, from a checkout of deploy/prod.
#
#   install-site.sh <app> <site-file>
#   install-site.sh <app> --remove
#
# The whole configuration (the edge Caddyfile, the installed site files and the new one) is validated by the pinned Caddy image first,
# under the limits of the running edge, and a file that claims a hostname somebody else serves (with any scheme, port or path) is
# refused; a refused file changes nothing. Then the file moves into place and the running edge reloads; a failed reload puts the folder back.
# Do not copy files into the folder by hand: a bad one stops Caddy at its next restart, and every site with it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="$(dirname "$HERE")"                                   # deploy/prod
SITES=${EDGE_SITES_DIR:-/srv/edge/sites.d}                    # overridable for tests only
ENV_FILE=${EDGE_ENV_FILE:-$DEPLOY/env/edge.prod.env}
DOCKER=${DOCKER:-docker}
PYTHON=${PYTHON:-python3}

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
  exec 9<"$SITES"                                              # the folder itself is the lock: no file left in it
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
# The same restrictions as edge/compose.yaml, so that what validates here also starts there (a log file outside the log directory, say).
caddy_tool() {   # <Caddyfile> <sites dir> <validate|adapt>
  MSYS_NO_PATHCONV=1 "$DOCKER" run --rm --network none --env-file "$(hostpath "$ENV_FILE")" \
    --read-only --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges:true \
    --tmpfs /data --tmpfs /config --tmpfs /var/log/caddy --tmpfs /tmp \
    -v "$(hostpath "$1"):/etc/caddy/Caddyfile:ro" \
    -v "$(hostpath "$DEPLOY/edge/snippets.caddy"):/etc/caddy/snippets.caddy:ro" \
    -v "$(hostpath "$2"):/etc/caddy/sites.d:ro" \
    "$IMAGE" caddy "$3" --config /etc/caddy/Caddyfile --adapter caddyfile
}
caddy_tool "$DEPLOY/edge/Caddyfile" "$WORK/sites.d" validate >"$WORK/validate.log" 2>&1 ||
  { tail -n 5 "$WORK/validate.log" >&2; die "refused: the configuration with this change does not validate; nothing was changed"; }

# Caddy only refuses some repetitions of an address: `host/path` or `http://host` takes over a part of a served host, and `host:443`
# or another spelling is silently merged. So compare the hosts the new file claims (read on its own) with those served without it.
if [ "$ARG" != "--remove" ]; then
  mkdir -m 755 "$WORK/base.d" "$WORK/own.d"
  for f in "$WORK/sites.d"/*.caddy; do
    if [ "$f" != "$WORK/sites.d/$APP.caddy" ]; then cp "$f" "$WORK/base.d/"; fi
  done
  cp "$WORK/sites.d/$APP.caddy" "$WORK/own.d/"
  printf 'import snippets.caddy\nimport sites.d/*.caddy\n' > "$WORK/own.Caddyfile"
  chmod 644 "$WORK/own.Caddyfile"
  caddy_tool "$DEPLOY/edge/Caddyfile" "$WORK/base.d" adapt >"$WORK/base.json" 2>"$WORK/validate.log" &&
    caddy_tool "$WORK/own.Caddyfile" "$WORK/own.d" adapt >"$WORK/own.json" 2>"$WORK/validate.log" ||
    { tail -n 5 "$WORK/validate.log" >&2; die "refused: cannot read the hostnames of this file; nothing was changed"; }
  "$PYTHON" - "$(hostpath "$WORK/base.json")" "$(hostpath "$WORK/own.json")" <<'PY' || die "refused: nothing was changed"
import json, sys

def hosts(path):
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    found = set()
    for server in config.get("apps", {}).get("http", {}).get("servers", {}).values():
        for route in server.get("routes", []):
            for match in route.get("match", []):
                found.update(h.lower() for h in match.get("host", []))
    return found

def covers(pattern, host):   # "*" stands for exactly one label
    a, b = pattern.split("."), host.split(".")
    return len(a) == len(b) and all(x in ("*", y) for x, y in zip(a, b))

served, claimed = hosts(sys.argv[1]), hosts(sys.argv[2])
taken = sorted({h for h in claimed for other in served if covers(h, other)})
if taken:
    sys.exit("install-site: refused: %s is already served by another site" % ", ".join(taken))
PY
fi

# ---------------------------------------------------------------------------------------------------------------- apply and reload
had_previous=0
if [ -f "$TARGET" ]; then cp -p "$TARGET" "$WORK/previous"; had_previous=1; fi
put() {   # source file -> TARGET, atomically (the temporary name does not match *.caddy)
  cp "$1" "$SITES/.$APP.tmp"
  chmod 644 "$SITES/.$APP.tmp"
  mv -f "$SITES/.$APP.tmp" "$TARGET"
}
if [ "$ARG" = "--remove" ]; then rm "$TARGET"; else put "$WORK/sites.d/$APP.caddy"; fi

edge=$("$DOCKER" ps -q --filter status=running --filter label=com.docker.compose.project=memes-edge --filter label=com.docker.compose.service=caddy)
if [ -z "$edge" ]; then
  say "done; the edge is not running (stopped or restarting), it reads the folder at its next start"
  exit 0
fi
if ! MSYS_NO_PATHCONV=1 "$DOCKER" exec "$edge" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then
  if [ "$had_previous" = 1 ]; then put "$WORK/previous"; else rm -f "$TARGET"; fi
  die "the edge refused to reload; the folder is as it was and the old configuration keeps serving"
fi
say "done; the edge reloaded"

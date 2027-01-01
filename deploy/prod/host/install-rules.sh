#!/usr/bin/env bash
# install-rules.sh -- adds, replaces or removes the alert rule file of ONE application of another repository (edge/APPS.md).
# Run as root on the VPS, from a checkout of deploy/prod.
#
#   install-rules.sh <app> <rule-file>
#   install-rules.sh <app> --remove
#
# The file is checked by the pinned Prometheus image: it must load, and every alert must carry `app: <app>` and `severity: critical` or
# `warning`; the name Watchdog is reserved. A refused file changes nothing. Then it moves into place and prometheus-apps reloads; a failed
# reload puts the folder back. The checks prevent mistakes; they are no defence against a hostile author.
# Do not copy files into the folder by hand: a bad one stops prometheus-apps at its next start, and the alerts of every application with it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="$(dirname "$HERE")"                                   # deploy/prod
RULES=${APPS_RULES_DIR:-/srv/obs/rules.d}                     # overridable for tests only
DOCKER=${DOCKER:-docker}
PYTHON=${PYTHON:-python3}
WAIT=${INSTALL_RULES_WAIT:-30}                                # seconds
export MSYS_NO_PATHCONV=1                                     # Git Bash: the tests on Windows

die() { echo "install-rules: $*" >&2; exit 1; }
say() { echo "install-rules: $*"; }

[ $# -eq 2 ] || { sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2; }
APP=$1
ARG=$2
LC_ALL=C
[[ "$APP" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || die "bad application name '$APP' (lower case letters, digits and '-', at most 31)"
if [ "$(id -u)" != 0 ] && [ -z "${APPS_RULES_DIR:-}" ]; then
  die "run as root"
fi
[ -d "$RULES" ] || die "$RULES does not exist (run setup-host.sh first)"
TARGET="$RULES/$APP.yml"

if command -v flock >/dev/null; then
  exec 9<"$RULES"                                             # the folder itself is the lock: no file left in it
  flock -n 9 || die "another install-rules is running"
fi

WORK=$(mktemp -d)
CHECKER=""
cleanup() {
  [ -z "$CHECKER" ] || "$DOCKER" rm -f "$CHECKER" >/dev/null 2>&1 || true
  rm -rf "$WORK"; rm -f "$RULES/.$APP.tmp"
}
trap cleanup EXIT
chmod 755 "$WORK"

hostpath() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

# ---------------------------------------------------------------------------------------------------------------- check
check() {
  local image
  image=$(sed -n 's/^[[:space:]]*image:[[:space:]]*\(prom\/prometheus:[^[:space:]]*\).*/\1/p' "$DEPLOY/obs/compose.yaml" | head -n 1)
  [ -n "$image" ] || die "no prometheus image in $DEPLOY/obs/compose.yaml"
  cp -- "$ARG" "$WORK/rules.yml"                              # what is checked is what gets installed
  printf 'rule_files: [/check/rules.yml]\n' > "$WORK/check.yml"
  chmod 644 "$WORK/rules.yml" "$WORK/check.yml"

  "$DOCKER" run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    -v "$(hostpath "$WORK/rules.yml"):/check/rules.yml:ro" --entrypoint promtool "$image" check rules /check/rules.yml \
    >"$WORK/check.log" 2>&1 || { tail -n 5 "$WORK/check.log" >&2; die "refused: the file does not load; nothing was changed"; }

  # The host has no YAML library to read the labels with, so Prometheus reads the file and says what it loaded.
  CHECKER=$("$DOCKER" run -d --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true --memory 200m \
    --tmpfs /prometheus:mode=1777 --tmpfs /tmp \
    -v "$(hostpath "$WORK/check.yml"):/etc/prometheus/prometheus.yml:ro" -v "$(hostpath "$WORK/rules.yml"):/check/rules.yml:ro" "$image")
  local i=0
  until "$DOCKER" exec "$CHECKER" wget -q -O - http://127.0.0.1:9090/api/v1/rules >"$WORK/rules.json" 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt "$WAIT" ] || die "refused: the checking Prometheus did not answer; nothing was changed"
    sleep 1
  done

  "$PYTHON" - "$(hostpath "$WORK/rules.json")" "$APP" <<'PY' || die "refused: nothing was changed"
import json, sys

with open(sys.argv[1], encoding="utf-8") as f:
    groups = json.load(f)["data"]["groups"]
app = sys.argv[2]
rules = [rule for group in groups for rule in group["rules"]]
problems = [] if rules else ["the file holds no rules"]
for rule in rules:
    if rule["type"] != "alerting":
        continue
    name, labels = rule["name"], rule.get("labels", {})
    if name == "Watchdog":
        problems.append("the alert name Watchdog is reserved for the heartbeat")
    if labels.get("app") != app:
        problems.append("%s: needs the label app: %s" % (name, app))
    if labels.get("severity") not in ("critical", "warning"):
        problems.append("%s: needs the label severity: critical or warning" % name)
if problems:
    sys.exit("\n".join("install-rules: " + p for p in problems))
PY
}

if [ "$ARG" = "--remove" ]; then
  [ -f "$TARGET" ] || die "no rules of '$APP' are installed"
else
  [ -f "$ARG" ] || die "rule file $ARG not found"
  check
fi

# ---------------------------------------------------------------------------------------------------------------- apply and reload
had_previous=0
if [ -f "$TARGET" ]; then cp -p "$TARGET" "$WORK/previous"; had_previous=1; fi
put() {   # source file -> TARGET, atomically (the temporary name does not match *.yml)
  cp "$1" "$RULES/.$APP.tmp"
  chmod 644 "$RULES/.$APP.tmp"
  mv -f "$RULES/.$APP.tmp" "$TARGET"
}
if [ "$ARG" = "--remove" ]; then rm "$TARGET"; else put "$WORK/rules.yml"; fi

apps=$("$DOCKER" ps -q --filter status=running --filter label=com.docker.compose.project=memes-obs --filter label=com.docker.compose.service=prometheus-apps)
if [ -z "$apps" ]; then
  say "done; prometheus-apps is not running, it reads the folder at its next start"
  exit 0
fi

metric() {   # <name> from the running prometheus-apps
  "$DOCKER" exec "$apps" wget -q -O - http://127.0.0.1:9090/metrics 2>/dev/null | sed -n "s/^$1 //p"
}
reload() {   # true once a reload after this HUP has succeeded
  local before i=0
  before=$(metric prometheus_config_last_reload_success_timestamp_seconds)
  # not `docker kill`: Docker would take the container for stopped by hand and not restart it after a crash or a reboot
  "$DOCKER" exec "$apps" kill -HUP 1 >/dev/null || return 1
  while [ "$i" -lt "$WAIT" ]; do
    if [ "$(metric prometheus_config_last_reload_success_timestamp_seconds)" != "$before" ] &&
       [ "$(metric prometheus_config_last_reload_successful)" = 1 ]; then
      return 0
    fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}
if ! reload; then
  if [ "$had_previous" = 1 ]; then put "$WORK/previous"; else rm -f "$TARGET"; fi
  reload || echo "install-rules: prometheus-apps still does not reload: see its log (another file may be broken)" >&2
  die "prometheus-apps did not reload; the folder is as it was"
fi
say "done; prometheus-apps reloaded"

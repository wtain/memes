#!/bin/sh
# Checks the three secrets of /etc/alerting, renders alertmanager.yml.template and starts Alertmanager with the arguments given.
# The secrets are files the owner puts on the host (../../README.md); no value is ever printed. A file that is absent or malformed stops
# Alertmanager only, with a message that names the file. They are read at start: restart the service after changing one.
set -eu
umask 077

here=$(dirname "$0")
secrets=/etc/alerting
api_url=${ALERT_TELEGRAM_API_URL:-https://api.telegram.org}
origin=${ALERT_WATCHDOG_ORIGIN:?set ALERT_WATCHDOG_ORIGIN to the origin label of the Prometheus whose Watchdog is the heartbeat}

refuse() {
  echo "alertmanager: $secrets/$1 $2" >&2
  exit 64
}

# read_secret <file> <extended regex of the whole value>: prints it without the surrounding white space an editor may have added
read_secret() {
  [ -r "$secrets/$1" ] || refuse "$1" "is missing or not readable by this user"
  value=$(tr -d '\r' < "$secrets/$1" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
  case $value in *[[:space:]]*) refuse "$1" "is malformed (one value, without spaces)" ;; esac
  printf '%s' "$value" | grep -Eq "$2" || refuse "$1" "is malformed or empty"
  printf '%s' "$value"
}

# (a refusal inside $(...) ends only that subshell: set -e passes its status on)
token=$(read_secret telegram_bot_token '^[0-9]+:[A-Za-z0-9_-]+$')
chat_id=$(read_secret telegram_chat_id '^-?[0-9]+$')
heartbeat_url=$(read_secret heartbeat_url '^https?://.+$')

mkdir -p /tmp/secrets
printf '%s' "$token" > /tmp/secrets/telegram_bot_token
printf '%s' "$heartbeat_url" > /tmp/secrets/heartbeat_url

sed -e "s|__DIR__|$here|g" -e "s|__API_URL__|$api_url|g" -e "s|__CHAT_ID__|$chat_id|g" -e "s|__WATCHDOG_ORIGIN__|$origin|g" \
  "$here/alertmanager.yml.template" > /tmp/alertmanager.yml

# Alertmanager writes the URL of a failed Telegram call, token included, into its log. Its output therefore passes through this shell,
# which replaces the token; the shell stays as the first process and hands the stop signal on.
mkfifo /tmp/log
redact() {
  while IFS= read -r line || [ -n "$line" ]; do
    while :; do
      case $line in
        *"$token"*) line="${line%%"$token"*}<redacted>${line#*"$token"}" ;;
        *) break ;;
      esac
    done
    printf '%s\n' "$line" >&2
  done
}
redact < /tmp/log &
filter=$!
/bin/alertmanager "$@" > /tmp/log 2>&1 &
am=$!
trap 'kill -TERM "$am" 2>/dev/null' TERM INT
rc=0
wait "$am" || rc=$?
# a signal ends the first wait early: wait again for Alertmanager itself
if kill -0 "$am" 2>/dev/null; then rc=0; wait "$am" || rc=$?; fi
wait "$filter" || true
exit "$rc"

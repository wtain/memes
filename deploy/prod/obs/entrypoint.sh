#!/bin/sh
# Writes the Prometheus targets of the environments this host runs, then starts Prometheus with the arguments given.
# OBS_ENVS is COMPOSE_PROFILES of env/obs.prod.env (compose.yaml passes it on), so that one setting selects both the
# postgres-exporter services and the targets. A database that is down shows as pg_up == 0 (its exporter still answers). The backend
# target is the metrics sidecar, which answers without the backend: rules/memes.yml judges the backend by its health check.
set -euf

refuse() {
  echo "obs: $1; set COMPOSE_PROFILES in env/obs.prod.env to a comma-separated list of metal, general, it (no spaces)" >&2
  exit 64
}

list=${OBS_ENVS:-}
case $list in *[[:space:]]*) refuse "spaces in '$list'" ;; esac

dir=/tmp/targets
mkdir -p "$dir"
find "$dir" -type f -name '*.yml' -exec rm {} +

found=0
IFS=,
for env in $list; do
  case $env in
    "") continue ;;
    metal|general|it) ;;
    *) refuse "unknown environment '$env'" ;;
  esac
  printf -- '- targets: ["metrics-%s:9102"]\n  labels: {env: %s}\n' "$env" "$env" > "$dir/backend-$env.yml"
  printf -- '- targets: ["postgres-exporter-%s:9187"]\n  labels: {env: %s}\n' "$env" "$env" > "$dir/postgres-$env.yml"
  found=1
done
unset IFS
[ "$found" = 1 ] || refuse "no environment is selected"

exec /bin/prometheus "$@"

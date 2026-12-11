#!/usr/bin/env bash
# Validate Grafana Cloud remote_write credentials before Alloy starts (or on
# the operator's machine before rollout). Never prints credential values.
#
# Usage:
#   check-env.sh --file /etc/alloy/grafana-cloud.env
#   check-env.sh   (validates GRAFANA_CLOUD_* already in the environment)
set -euo pipefail

die() { echo "check-env: error: $*" >&2; exit 1; }

env_file=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --file)
      [ "$#" -ge 2 ] || die "--file requires a path"
      env_file="$2"
      shift 2
      ;;
    -h | --help)
      echo "usage: $0 [--file PATH]" >&2
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

file_mode() {
  local path="$1"
  if stat -c '%a' "$path" >/dev/null 2>&1; then
    stat -c '%a' "$path"
  else
    stat -f '%Lp' "$path"
  fi
}

parse_env_file() {
  local path="$1" raw line key val
  while IFS= read -r raw || [ -n "$raw" ]; do
    line="${raw%$'\r'}"
    case "$line" in
      '' | [[:space:]]*'#') continue ;;
    esac
    if [[ ! "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      continue
    fi
    key="${BASH_REMATCH[1]}"
    val="${BASH_REMATCH[2]}"
    # Match systemd EnvironmentFile quoting (single or double quotes).
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    case "$key" in
      GRAFANA_CLOUD_PROM_URL) GRAFANA_CLOUD_PROM_URL="$val" ;;
      GRAFANA_CLOUD_PROM_USER) GRAFANA_CLOUD_PROM_USER="$val" ;;
      GRAFANA_CLOUD_API_KEY) GRAFANA_CLOUD_API_KEY="$val" ;;
    esac
  done <"$path"
}

if [ -n "$env_file" ]; then
  [ -f "$env_file" ] || die "credentials file not found: $env_file"
  [ -r "$env_file" ] || die "credentials file is not readable: $env_file"
  mode="$(file_mode "$env_file")"
  case "$mode" in
    *0) ;;
    *) die "$env_file has mode $mode; world access must be off (use 0600 or 0640)" ;;
  esac
  GRAFANA_CLOUD_PROM_URL=""
  GRAFANA_CLOUD_PROM_USER=""
  GRAFANA_CLOUD_API_KEY=""
  parse_env_file "$env_file"
fi

url="${GRAFANA_CLOUD_PROM_URL:-}"
user="${GRAFANA_CLOUD_PROM_USER:-}"
key="${GRAFANA_CLOUD_API_KEY:-}"

[ -n "$url" ] || die "GRAFANA_CLOUD_PROM_URL is empty"
case "$url" in
  https://*) ;;
  *) die "GRAFANA_CLOUD_PROM_URL must start with https://" ;;
esac
case "$url" in
  *[[:space:]]*) die "GRAFANA_CLOUD_PROM_URL must not contain whitespace" ;;
esac

[ -n "$user" ] || die "GRAFANA_CLOUD_PROM_USER is empty"
if [[ ! "$user" =~ ^[0-9]+$ ]]; then
  die "GRAFANA_CLOUD_PROM_USER must be a numeric Grafana Cloud instance ID"
fi

[ -n "$key" ] || die "GRAFANA_CLOUD_API_KEY is empty"
case "$key" in
  *[[:space:]]*) die "GRAFANA_CLOUD_API_KEY must not contain whitespace" ;;
  *REPLACE_ME* | *YOUR_* | *\<* | *\>* | *changeme*)
    die "GRAFANA_CLOUD_API_KEY still looks like a placeholder"
    ;;
esac
if [ "${#key}" -lt 20 ]; then
  die "GRAFANA_CLOUD_API_KEY is unexpectedly short (expected a Grafana Cloud access policy token)"
fi

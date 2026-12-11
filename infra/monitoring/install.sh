#!/usr/bin/env bash
# Install or update Grafana Alloy with the trimmed Linux host metrics config
# on an Ubuntu box. Idempotent: re-running updates config and drop-in, validates
# with `alloy validate`, and restarts alloy.service when credentials are present.
#
# Usage (as root, from a checkout of this repo):
#   infra/monitoring/install.sh [--upgrade] [--no-apt] [--remove-datadog]
#
#   --upgrade         Upgrade the alloy apt package when already installed.
#   --no-apt          Skip apt repository setup and package install.
#   --remove-datadog  After alloy.service is active, stop and disable all
#                     datadog-agent* units, scrub /opt/datadog lines from
#                     /etc/ld.so.preload, and purge datadog-* apt packages.
#                     Refuses to run unless alloy.service is active.
#
# Credentials live at /etc/alloy/grafana-cloud.env (root:alloy, mode 0640) and
# are never committed or printed. Without them, everything is installed and
# alloy.service is left stopped. See docs/MONITORING.md.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
prefix="${INSTALL_PREFIX:-}"
os_release="${OS_RELEASE:-/etc/os-release}"
alloy_bin="${ALLOY_BIN:-alloy}"
owner_uid="${INSTALL_OWNER_UID:-0}"
alloy_group="${INSTALL_ALLOY_GROUP:-alloy}"

etc_dir="$prefix/etc/alloy"
default_file="$prefix/etc/default/alloy"
config_file="$etc_dir/config.alloy"
env_file="$etc_dir/grafana-cloud.env"
lib_dir="$prefix/usr/local/lib/intent-monitoring"
dropin_dir="$prefix/etc/systemd/system/alloy.service.d"
dropin_file="$dropin_dir/intent-monitoring.conf"
keyring_dir="$prefix/etc/apt/keyrings"
keyring_file="$keyring_dir/grafana.gpg"
apt_list="$prefix/etc/apt/sources.list.d/grafana.list"
preload_file="$prefix/etc/ld.so.preload"

upgrade=0
no_apt=0
remove_datadog=0

log() { echo "install: $*"; }
die() { echo "install: error: $*" >&2; exit 1; }
usage() { echo "usage: $0 [--upgrade] [--no-apt] [--remove-datadog]" >&2; exit 2; }

parse_args() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --upgrade) upgrade=1 ;;
      --no-apt) no_apt=1 ;;
      --remove-datadog) remove_datadog=1 ;;
      -h | --help) usage ;;
      *) echo "install: unknown option: $1" >&2; usage ;;
    esac
    shift
  done
}

check_root() {
  if [ -z "$prefix" ] && [ "$(id -u)" -ne 0 ]; then
    die "must run as root"
  fi
}

check_os() {
  [ -r "$os_release" ] || die "cannot read $os_release"
  local id version
  # shellcheck disable=SC1090
  id="$(. "$os_release" && echo "${ID:-}")"
  # shellcheck disable=SC1090
  version="$(. "$os_release" && echo "${VERSION_ID:-unknown}")"
  [ "$id" = ubuntu ] || die "expected Ubuntu, found '${id:-unknown}' in $os_release"
  log "detected Ubuntu $version"
}

install_alloy_package() {
  [ "$no_apt" -eq 0 ] || { log "skipping apt setup (--no-apt)"; return 0; }
  if command -v "$alloy_bin" >/dev/null 2>&1 && [ "$upgrade" -eq 0 ]; then
    log "alloy is already installed (use --upgrade to update the package)"
    return 0
  fi
  log "configuring Grafana APT repository"
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq apt-transport-https curl gpg
  install -d -m 755 "$keyring_dir"
  curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor --yes -o "$keyring_file"
  chmod 644 "$keyring_file"
  printf 'deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main\n' >"$apt_list"
  chmod 644 "$apt_list"
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  if [ "$upgrade" -eq 1 ]; then
    log "installing/upgrading alloy package"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq alloy
  else
    log "installing alloy package"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq alloy
  fi
}

install_files() {
  install -d -m 755 "$etc_dir" "$lib_dir" "$dropin_dir" "$(dirname "$default_file")"
  install -m 644 "$here/config.alloy" "$config_file"
  install -m 755 "$here/check-env.sh" "$lib_dir/check-env.sh"
  install -m 644 "$here/alloy-override.conf" "$dropin_file"
  cat >"$default_file" <<'EOF'
# Managed by infra/monitoring/install.sh (see docs/MONITORING.md).
CONFIG_FILE="/etc/alloy/config.alloy"
CUSTOM_ARGS="--server.http.listen-addr=127.0.0.1:12345 --disable-reporting"
RESTART_ON_UPGRADE=true
EOF
  chmod 644 "$default_file"
  log "installed $config_file, $default_file, and $dropin_file"
}

validate_config() {
  command -v "$alloy_bin" >/dev/null 2>&1 || die "$alloy_bin not found in PATH"
  "$alloy_bin" validate "$config_file" || die "$config_file failed alloy validate"
  log "validated $config_file"
}

configure_service() {
  systemctl daemon-reload
  if [ ! -f "$env_file" ]; then
    log "no credentials at $env_file; leaving alloy.service stopped"
    log "place GRAFANA_CLOUD_PROM_URL, GRAFANA_CLOUD_PROM_USER, and GRAFANA_CLOUD_API_KEY in $env_file (mode 0640) and re-run"
    return 0
  fi

  if [ -z "$prefix" ]; then
    if getent group "$alloy_group" >/dev/null 2>&1; then
      chown "$owner_uid:$alloy_group" "$env_file"
      chmod 640 "$env_file"
    else
      chown "$owner_uid:$owner_uid" "$env_file"
      chmod 600 "$env_file"
    fi
  else
    chmod 640 "$env_file"
  fi

  "$lib_dir/check-env.sh" --file "$env_file" || die "invalid credentials in $env_file"
  systemctl enable alloy.service
  systemctl restart alloy.service
  systemctl is-active --quiet alloy.service || die "alloy.service failed to become active"
  log "alloy.service is active"
}

scrub_datadog_preload() {
  [ -f "$preload_file" ] || return 0
  if ! grep -q '/opt/datadog' "$preload_file" 2>/dev/null; then
    return 0
  fi
  local tmp
  tmp="$(mktemp)"
  grep -v '/opt/datadog' "$preload_file" >"$tmp" || true
  cat "$tmp" >"$preload_file"
  rm -f "$tmp"
  chmod 644 "$preload_file"
  log "removed /opt/datadog preload entries from $preload_file"
}

purge_datadog() {
  [ "$remove_datadog" -eq 1 ] || return 0
  if ! systemctl is-active --quiet alloy.service; then
    die "refusing --remove-datadog because alloy.service is not active; configure $env_file first"
  fi
  log "stopping and disabling Datadog services"
  local units unit
  units="$(systemctl list-unit-files 'datadog*' --no-legend --no-pager 2>/dev/null | awk '{print $1}' || true)"
  for unit in $units; do
    [ -n "$unit" ] || continue
    systemctl disable --now "$unit" >/dev/null 2>&1 || true
  done
  scrub_datadog_preload
  if [ "$no_apt" -eq 0 ]; then
    local pkgs
    pkgs="$(dpkg-query -W -f='${Package}\n' 'datadog-*' 2>/dev/null || true)"
    if [ -n "$pkgs" ]; then
      log "purging Datadog packages"
      # shellcheck disable=SC2086
      DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $pkgs
      DEBIAN_FRONTEND=noninteractive apt-get autoremove -y -qq
    else
      log "no datadog-* packages installed"
    fi
  fi
  log "Datadog removed"
}

main() {
  parse_args "$@"
  check_root
  check_os
  install_alloy_package
  install_files
  validate_config
  configure_service
  purge_datadog
}

main "$@"

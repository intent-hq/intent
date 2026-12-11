#!/usr/bin/env bash
# Roll this checkout's infra/monitoring (Grafana Alloy -> Grafana Cloud Free)
# out across the host fleet, one host at a time. The first failure stops the
# rollout and prints the command that resumes it. See docs/MONITORING.md.
#
# Usage (from a checkout, with root SSH to the hosts):
#   infra/monitoring/rollout.sh [--credentials-file FILE] [--upgrade] [--remove-datadog] [HOST...]
#
#   --credentials-file FILE
#                  Validate FILE locally (check-env.sh) and stream it over SSH
#                  stdin to /etc/alloy/grafana-cloud.env on each host before
#                  running install.sh. Credentials never appear in command args.
#   --upgrade      Upgrade the alloy apt package on hosts where it is already installed.
#   --remove-datadog
#                  After alloy.service is active on a host, disable and purge
#                  Datadog on that host (install.sh --remove-datadog).
#   HOST           Host in the fleet (every committed runner host from
#                  infra/runners/fleet_slots.py --hosts plus intent1). Default:
#                  every host.
#
# SC2029: the remote paths are meant to expand here, before ssh.
# shellcheck disable=SC2029
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fleet_script="${MONITORING_FLEET_SCRIPT:-$here/../runners/fleet_slots.py}"
extra_hosts="${MONITORING_EXTRA_HOSTS:-intent1}"
remote_dir=/root/infra/monitoring
remote_env=/etc/alloy/grafana-cloud.env
ssh_opts=(-o ConnectionAttempts=3 -o ConnectTimeout=30 -o ServerAliveInterval=30 -o ServerAliveCountMax=4)

log() { echo "rollout: $*"; }
die() { echo "rollout: error: $*" >&2; exit 1; }

credentials_file=""
install_flags=()
resume_flags=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --credentials-file)
      [ "$#" -ge 2 ] || die "--credentials-file requires a path"
      credentials_file="$2"
      resume_flags+=(--credentials-file "$2")
      shift 2
      ;;
    --upgrade)
      install_flags+=(--upgrade)
      resume_flags+=(--upgrade)
      shift
      ;;
    --remove-datadog)
      install_flags+=(--remove-datadog)
      resume_flags+=(--remove-datadog)
      shift
      ;;
    -h | --help)
      sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      die "unknown option $1 (see --help)"
      ;;
    *)
      break
      ;;
  esac
done

if [ -n "$credentials_file" ]; then
  "$here/check-env.sh" --file "$credentials_file" || die "local credentials check failed"
fi

# Runs on the operator's machine, so Bash 3.2 (stock macOS): no mapfile, and
# empty arrays expand through ${a[@]+...} under set -u.
fleet_out="$(python3 -S -B "$fleet_script" --hosts)" || die "fleet discovery failed ($fleet_script)"
fleet=()
while read -r host; do
  [ -n "$host" ] || continue
  fleet+=("$host")
done <<<"$fleet_out"
[ "${#fleet[@]}" -gt 0 ] || die "fleet discovery returned no hosts ($fleet_script)"
for extra in $extra_hosts; do
  case " ${fleet[*]} " in
    *" $extra "*) ;;
    *) fleet+=("$extra") ;;
  esac
done

hosts=()
[ "$#" -gt 0 ] && hosts=("$@")
[ "${#hosts[@]}" -gt 0 ] || hosts=("${fleet[@]}")
for host in "${hosts[@]}"; do
  case "$host" in -*) die "options go before the hosts: $host (see --help)" ;; esac
  case " ${fleet[*]} " in *" $host "*) ;; *)
    die "unknown host '$host'; expected one of: $(printf '%s\n' "${fleet[@]}" | sort | paste -sd, - | sed 's/,/, /g')"
    ;;
  esac
done

failed() {
  local resume_cmd="infra/monitoring/rollout.sh"
  local flag
  for flag in ${resume_flags[@]+"${resume_flags[@]}"}; do
    resume_cmd="$resume_cmd $flag"
  done
  echo "rollout: error: $1: $2 failed; resume with: $resume_cmd ${hosts[*]:$3}" >&2
  exit 1
}

for i in "${!hosts[@]}"; do
  host="${hosts[$i]}"
  log "$host: copying infra/monitoring"
  tar -C "$here/.." --exclude=__pycache__ -cf - monitoring \
    | ssh "${ssh_opts[@]}" "root@$host" "rm -rf $remote_dir && mkdir -p ${remote_dir%/*} && tar -x -f - -C ${remote_dir%/*}" \
    || failed "$host" copy "$i"
  if [ -n "$credentials_file" ]; then
    log "$host: pushing credentials to $remote_env"
    ssh "${ssh_opts[@]}" "root@$host" \
      "install -d -m 755 ${remote_env%/*} && tmp=\$(mktemp ${remote_env}.tmp.XXXXXX) && trap 'rm -f \"\$tmp\"' EXIT && (umask 077 && cat > \"\$tmp\") && if getent group alloy >/dev/null 2>&1; then chown 0:alloy \"\$tmp\" && chmod 640 \"\$tmp\"; else chmod 600 \"\$tmp\"; fi && mv -f \"\$tmp\" $remote_env && trap - EXIT" \
      <"$credentials_file" \
      || failed "$host" credentials "$i"
  fi
  log "$host: installing"
  ssh "${ssh_opts[@]}" "root@$host" "$remote_dir/install.sh" ${install_flags[@]+"${install_flags[@]}"} </dev/null \
    || failed "$host" install "$i"
  log "$host: done"
done
log "rolled out to ${hosts[*]}"

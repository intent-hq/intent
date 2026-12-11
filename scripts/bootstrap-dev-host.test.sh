#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/bootstrap-dev-host.sh"
temp_dir=$(mktemp -d)
bin_dir="$temp_dir/bin"
fixture="$temp_dir/repo"
intentd_dir="$fixture/packages/intentd"
fe_dir="$fixture/packages/cloudlands-fe"
pty_dir="$fe_dir/node_modules/node-pty"
output="$temp_dir/doctor.out"
mkdir -p "$bin_dir" "$intentd_dir" "$pty_dir/lib" "$temp_dir/home"
trap 'rm -rf "$temp_dir"' EXIT

fail() {
  echo "bootstrap-dev-host test failed: $*" >&2
  if [[ -f "$output" ]]; then
    echo "--- doctor output ---" >&2
    cat "$output" >&2
  fi
  exit 1
}

bash -n "$script" || fail "script does not parse"
bash --posix -n "$script" || fail "script does not parse under bash --posix"

for command in bash cat cksum date dirname grep head id mktemp pgrep rm sed sleep tr uname; do
  ln -s "$(command -v "$command")" "$bin_dir/$command"
done

: >"$intentd_dir/.git"
: >"$fe_dir/.git"

# write_package_json [engines.node]: a prettier-shaped package.json with the
# pinned packageManager and, when given, an engines block declaring the range.
write_package_json() {
  {
    echo '{'
    echo '  "name": "cloudlands-fe",'
    echo '  "packageManager": "pnpm@10.30.3",'
    if [[ $# -gt 0 ]]; then
      echo '  "engines": {'
      printf '    "node": "%s"\n' "$1"
      echo '  },'
    fi
    echo '  "devDependencies": {'
    echo '    "@types/node": "^24.10.0"'
    echo '  }'
    echo '}'
  } >"$fe_dir/package.json"
}
write_package_json

write_launcher() {
  printf '#!/usr/bin/env bash\n%s\n' "$2" >"$bin_dir/$1"
  chmod +x "$bin_dir/$1"
}

# The node shim answers --version with the version under test and hands
# everything else (the pty.node load probe) to the real node.
real_node=$(command -v node) || fail "a real node is required to exercise the pty.node load probe"
set_node_version() {
  write_launcher node "[ \"\$1\" = --version ] && { echo v$1; exit 0; }; exec \"$real_node\" \"\$@\""
}

host_platform=$(uname -s | tr '[:upper:]' '[:lower:]')
case "$(uname -m)" in
  x86_64|amd64) host_arch=x64 ;;
  arm64|aarch64) host_arch=arm64 ;;
  *) host_arch=$(uname -m) ;;
esac

# A loadable pty.node cannot be fabricated without a compiler; use the one the
# repository's frontend checkout built for this host when it exists. Any
# bundled prebuild for another platform serves as the foreign binary, with a
# Mach-O header as the stand-in when none is bundled.
loadable_pty=""
foreign_pty=""
for candidate in \
  "$repo_root/packages/cloudlands-fe/node_modules/node-pty/build/Release/pty.node" \
  "$repo_root/packages/cloudlands-fe/node_modules/node-pty/prebuilds/$host_platform-$host_arch/pty.node"; do
  if [[ -z "$loadable_pty" && -f "$candidate" ]]; then
    loadable_pty=$candidate
  fi
done
for candidate in "$repo_root"/packages/cloudlands-fe/node_modules/node-pty/prebuilds/*/pty.node; do
  case "$candidate" in
    */"$host_platform-$host_arch"/*) ;;
    *)
      if [[ -z "$foreign_pty" && -f "$candidate" ]]; then
        foreign_pty=$candidate
      fi
      ;;
  esac
done
if [[ -z "$foreign_pty" ]]; then
  foreign_pty="$temp_dir/foreign-pty.node"
  printf '\317\372\355\376\007\000\000\001\003\000\000\000' >"$foreign_pty"
fi

# set_pty_binaries [source=]path...: installs each path under node_modules/node-pty,
# copied from source when given and empty otherwise.
set_pty_binaries() {
  rm -rf "$pty_dir/build" "$pty_dir/prebuilds"
  local entry source path
  for entry in "$@"; do
    case "$entry" in
      *=*) source=${entry%%=*}; path=${entry#*=} ;;
      *) source=""; path=$entry ;;
    esac
    mkdir -p "$pty_dir/$(dirname "$path")"
    if [[ -n "$source" ]]; then
      cp "$source" "$pty_dir/$path"
    else
      : >"$pty_dir/$path"
    fi
  done
}

now_ms() {
  python3 -c 'import time; print(time.monotonic_ns() // 1000000)'
}

run_doctor() {
  local started finished
  started=$(now_ms)
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    BOOTSTRAP_PROBE_TIMEOUT=2 bash "$script" --check >"$output" 2>&1 || true
  finished=$(now_ms)
  elapsed_ms=$((finished - started))
}

expect_line() {
  grep -qF -- "$1" "$output" || fail "expected doctor output to contain: $1"
}

reject_line() {
  ! grep -qF -- "$1" "$output" || fail "expected doctor output not to contain: $1"
}

ok_dependencies="[ok]       frontend dependencies: packages/cloudlands-fe/node_modules with node-pty loadable on $host_platform-$host_arch"

# Healthy host: supported Node, a launcher that answers, node-pty loadable on this platform.
set_node_version 24.19.0
write_launcher corepack 'echo 0.35.0'
if [[ -n "$loadable_pty" ]]; then
  set_pty_binaries "$loadable_pty=build/Release/pty.node"
else
  echo "bootstrap-dev-host tests: no built pty.node in packages/cloudlands-fe/node_modules; loadable-binary assertions skipped" >&2
  set_pty_binaries build/Release/pty.node
fi
run_doctor
expect_line "[ok]       Node: v24.19.0"
expect_line "[ok]       Corepack: 0.35.0"
if [[ -n "$loadable_pty" ]]; then
  expect_line "$ok_dependencies"
fi
[[ "$elapsed_ms" -lt 5000 ]] || fail "healthy doctor took ${elapsed_ms}ms (expected under 5000ms)"

# Python must meet the status reporter's minimum, not merely exist on PATH.
for version in 3.8.20 3.9.0 3.10.0; do
  write_launcher python3 "echo Python $version"
  run_doctor
  if [[ "$version" == 3.8.20 ]]; then
    expect_line "[missing]  Python 3.9+: found Python $version; install a newer python3 and put it on PATH"
    reject_line "[ok]       Python:"
  else
    expect_line "[ok]       Python: Python $version"
  fi
done
write_launcher python3 'exit 1'
run_doctor
expect_line "[missing]  Python 3.9+:"
reject_line "[ok]       Python:"
rm -f "$bin_dir/python3"
run_doctor
expect_line "[missing]  Python 3.9+: required for workspace status; install a newer python3 and put it on PATH"

# A Corepack launcher that re-invokes itself fails within the probe timeout and names its path.
write_launcher corepack 'exec "$0" pnpm "$@"'
run_doctor
expect_line "[missing]  Corepack: 'corepack --version' did not finish within 2s: the launcher $bin_dir/corepack re-invokes itself or stalls."
reject_line "[ok]       Corepack:"
reject_line "Killed"
[[ "$elapsed_ms" -lt 10000 ]] || fail "recursive launcher doctor took ${elapsed_ms}ms (expected under 10000ms)"
! pgrep -f "$bin_dir/corepack" >/dev/null || fail "recursive corepack launcher was left running"

# A stalled launcher is killed together with its children.
stall_name="stalled-launcher-$(basename "$temp_dir")"
# timing-guard: placeholder lifetime
write_launcher corepack "bash -c 'exec -a $stall_name sleep 6543'; exit 1"
run_doctor
expect_line "[missing]  Corepack: 'corepack --version' did not finish within 2s: the launcher $bin_dir/corepack"
[[ "$elapsed_ms" -lt 10000 ]] || fail "stalled launcher doctor took ${elapsed_ms}ms (expected under 10000ms)"
sleep 1
! pgrep -f "$stall_name" >/dev/null || fail "stalled launcher's sleep child was left running"

# A launcher that exits non-zero reports the exit status and its first output line.
write_launcher corepack 'echo "SyntaxError: bad launcher" >&2; exit 1'
run_doctor
expect_line "[missing]  Corepack: 'corepack --version' failed with exit 1 via $bin_dir/corepack: SyntaxError: bad launcher"

# A host that injects tracing into Node logs its startup configuration to stdout
# before the launcher answers --version (intent-hq/intent#5509): the version is
# the semver-shaped line, not the first line.
dd_banner='DATADOG TRACER CONFIGURATION - {"date":"2026-09-20T00:00:00.000Z","lang":"nodejs","service":"intent"}'
write_launcher corepack "echo '$dd_banner'; echo 0.35.0"
run_doctor
expect_line "[ok]       Corepack: 0.35.0"
reject_line "[ok]       Corepack: DATADOG"

# node_modules without a pty.node for this platform is an incomplete install, not a pass.
write_launcher corepack 'echo 0.35.0'
set_pty_binaries
run_doctor
expect_line "[missing]  frontend dependencies: node-pty has no pty.node for $host_platform-$host_arch under packages/cloudlands-fe/node_modules"
expect_line "corepack pnpm install --frozen-lockfile, then corepack pnpm rebuild node-pty"

# Prebuilds for other platforms do not count; the host's own prebuild does.
set_pty_binaries prebuilds/win32-x64/pty.node prebuilds/win32-arm64/pty.node
run_doctor
expect_line "[missing]  frontend dependencies: node-pty has no pty.node for $host_platform-$host_arch"
if [[ -n "$loadable_pty" ]]; then
  set_pty_binaries "$loadable_pty=prebuilds/$host_platform-$host_arch/pty.node"
  run_doctor
  expect_line "$ok_dependencies"
fi

# A pty.node that exists but cannot be loaded (truncated build output) is a gap, not a pass.
set_pty_binaries build/Release/pty.node
run_doctor
expect_line "[missing]  frontend dependencies: node cannot load node-pty/build/Release/pty.node (exit 1: "
expect_line "(built for another platform or corrupted); run corepack pnpm rebuild node-pty in packages/cloudlands-fe"
reject_line "[ok]       frontend dependencies:"

# A binary built for another platform in the generic build/Release path is a gap too.
set_pty_binaries "$foreign_pty=build/Release/pty.node"
run_doctor
expect_line "[missing]  frontend dependencies: node cannot load node-pty/build/Release/pty.node (exit 1: "
reject_line "[ok]       frontend dependencies:"

# The load probe is bounded like the launcher probes.
# timing-guard: placeholder lifetime
write_launcher node "[ \"\$1\" = --version ] && { echo v24.19.0; exit 0; }; exec sleep 6543"
run_doctor
expect_line "[missing]  frontend dependencies: loading node-pty/build/Release/pty.node with node did not finish within 2s"
[[ "$elapsed_ms" -lt 10000 ]] || fail "stalled load probe doctor took ${elapsed_ms}ms (expected under 10000ms)"
set_node_version 24.19.0

# No node_modules at all keeps the install hint.
mv "$fe_dir/node_modules" "$temp_dir/node_modules.bak"
run_doctor
expect_line "[missing]  frontend dependencies: run corepack pnpm install --frozen-lockfile in packages/cloudlands-fe"
mv "$temp_dir/node_modules.bak" "$fe_dir/node_modules"

# The Node range comes from the frontend's engines.node; each ^X.Y.Z clause
# keeps its major and >=X is open-ended.
default_range="^22.22.2 || ^24.15.0 || >=26"
write_package_json "$default_range"
for version in 22.22.1 23.0.0 24.14.9 25.0.0; do
  set_node_version "$version"
  run_doctor
  expect_line "[missing]  Node: v$version is unsupported; the frontend native build (node-gyp 13) needs Node $default_range"
done
for version in 22.22.2 24.15.0 26.0.0; do
  set_node_version "$version"
  run_doctor
  expect_line "[ok]       Node: v$version (supported: $default_range)"
done

# A different declared range moves the floors and the printed requirement.
write_package_json "^20.19.0 || >=23.1"
set_node_version 20.19.0
run_doctor
expect_line "[ok]       Node: v20.19.0 (supported: ^20.19.0 || >=23.1)"
set_node_version 22.22.2
run_doctor
expect_line "[missing]  Node: v22.22.2 is unsupported; the frontend native build (node-gyp 13) needs Node ^20.19.0 || >=23.1"
set_node_version 23.1.0
run_doctor
expect_line "[ok]       Node: v23.1.0 (supported: ^20.19.0 || >=23.1)"

# Without an engines.node field, or with a clause the parser does not know,
# the built-in range applies.
set_node_version 24.15.0
write_package_json
run_doctor
expect_line "[ok]       Node: v24.15.0 (supported: $default_range)"
write_package_json ">=22 <25"
run_doctor
expect_line "[ok]       Node: v24.15.0 (supported: $default_range)"
set_node_version 24.14.9
run_doctor
expect_line "[missing]  Node: v24.14.9 is unsupported; the frontend native build (node-gyp 13) needs Node $default_range"

# Only the two-character || separates clauses: a single pipe, a trailing
# separator, or an empty clause makes the range unparseable and falls back to
# the built-in range instead of being silently normalized.
for range in "^20.19.0|>=23.1" "^22.22.2 ||" "^22.22.2 || || >=26"; do
  write_package_json "$range"
  set_node_version 24.14.9
  run_doctor
  expect_line "[missing]  Node: v24.14.9 is unsupported; the frontend native build (node-gyp 13) needs Node $default_range"
  reject_line "supported: $range"
  set_node_version 24.15.0
  run_doctor
  expect_line "[ok]       Node: v24.15.0 (supported: $default_range)"
done

# A missing package.json (submodule not initialized) keeps the Node check working.
mv "$fe_dir/package.json" "$temp_dir/package.json.bak"
set_node_version 24.15.0
run_doctor
expect_line "[missing]  frontend packageManager: cannot read packages/cloudlands-fe/package.json"
expect_line "[ok]       Node: v24.15.0 (supported: $default_range)"
mv "$temp_dir/package.json.bak" "$fe_dir/package.json"
write_package_json "$default_range"

rm -f "$bin_dir/node"
run_doctor
expect_line "[missing]  Node: $default_range is required"

# jq is required; without it the doctor names the suites that need it.
expect_line "[missing]  jq: required by the release-notifier test suites"
write_launcher jq '[ "$1" = --version ] && { echo jq-1.7.1; exit 0; }; exit 1'
run_doctor
expect_line "[ok]       jq: jq-1.7.1"
reject_line "[missing]  jq:"

# A jq on PATH that cannot run is a broken install, not a pass.
write_launcher jq 'echo "cannot execute" >&2; exit 1'
run_doctor
expect_line "[missing]  jq: $bin_dir/jq is on PATH but jq --version fails"
reject_line "[ok]       jq:"
rm -f "$bin_dir/jq"

# make lint-shell needs shellcheck; without it the doctor counts a required gap.
run_doctor
expect_line "[missing]  shellcheck: required by make lint-shell; run make bootstrap-dev-host"
reject_line "[ok]       shellcheck:"
gaps_without_shellcheck=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ -n "$gaps_without_shellcheck" ]] || fail "expected a gap summary without shellcheck"

# The version row reads the `version:` line, not the banner shellcheck prints first.
write_launcher shellcheck '[ "$1" = --version ] && { printf "ShellCheck - shell script analysis tool\nversion: 0.10.0\nlicense: GNU General Public License, version 3\n"; exit 0; }; exit 1'
run_doctor
expect_line "[ok]       shellcheck: 0.10.0"
reject_line "[missing]  shellcheck:"
gaps_with_shellcheck=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ "$gaps_with_shellcheck" == "$((gaps_without_shellcheck - 1))" ]] \
  || fail "shellcheck did not count as one required gap: $gaps_without_shellcheck without vs $gaps_with_shellcheck with"

# A shellcheck on PATH that cannot run is a broken install, not a pass.
write_launcher shellcheck 'echo "cannot execute" >&2; exit 1'
run_doctor
expect_line "[missing]  shellcheck: $bin_dir/shellcheck is on PATH but shellcheck --version fails"
reject_line "[ok]       shellcheck:"
rm -f "$bin_dir/shellcheck"

# make test defaults to HERMETIC=1 only with a working bwrap on Linux: an optional row that
# probes a real sandbox, never a required gap, and absent off Linux.
rm -f "$bin_dir/uname"
write_launcher uname '[ "$1" = -m ] && { echo x86_64; exit 0; }; echo Linux'
run_doctor
expect_line "[optional] bubblewrap: not installed, so make test keeps provider CLIs visible, unlike CI; Debian/Ubuntu: sudo apt-get install bubblewrap"
gaps_without_bwrap=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
write_launcher bwrap '[ "$*" = "--dev-bind / / --tmpfs /tmp --unshare-pid --proc /proc --die-with-parent true" ] && exit 0; exit 1'
run_doctor
expect_line "[optional] bubblewrap: installed (make test hides provider CLIs like CI by default; HERMETIC=0 opts out)"
gaps_with_bwrap=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ "$gaps_with_bwrap" == "$gaps_without_bwrap" ]] \
  || fail "bubblewrap changed the required gap count: $gaps_without_bwrap without vs $gaps_with_bwrap with"
write_launcher bwrap 'echo "bwrap: setting up uid map: Permission denied" >&2; exit 1'
run_doctor
expect_line "[optional] bubblewrap: $bin_dir/bwrap cannot create a sandbox (unprivileged user namespaces blocked?), so make test keeps provider CLIs visible, unlike CI"
reject_line "[optional] bubblewrap: installed"
write_launcher uname '[ "$1" = -m ] && { echo arm64; exit 0; }; echo Darwin'
run_doctor
reject_line "bubblewrap:"
rm -f "$bin_dir/bwrap" "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"

# nats-server is optional (intentd's NATS tests skip without it) and reported
# through intentd's own pinned installer; no installer, no row.
run_doctor
reject_line "nats-server:"
mkdir -p "$intentd_dir/scripts"
: >"$intentd_dir/scripts/install-nats-server.py"
write_launcher python3 'case "$*" in *--print-version*) echo 2.15.3 ;; *--check*) [ -f "'"$temp_dir"'/nats-installed" ] ;; *) exit 1 ;; esac'
run_doctor
expect_line "[optional] nats-server: v2.15.3 not installed, so intentd's NATS tests skip locally (CI requires them); run make bootstrap-dev-host"
gaps_without_nats=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
: >"$temp_dir/nats-installed"
run_doctor
expect_line "[optional] nats-server: v2.15.3 (intentd NATS tests)"
gaps_with_nats=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ "$gaps_with_nats" == "$gaps_without_nats" ]] \
  || fail "nats-server changed the required gap count: $gaps_without_nats without vs $gaps_with_nats with"
rm -f "$bin_dir/python3" "$intentd_dir/scripts/install-nats-server.py" "$temp_dir/nats-installed"

# cloudlands-fe pnpm run electron:headless needs xvfb-run on a Linux host with
# no display: an optional row naming that command, never a required gap, and
# absent off Linux.
rm -f "$bin_dir/uname"
write_launcher uname '[ "$1" = -m ] && { echo x86_64; exit 0; }; echo Linux'
run_doctor
expect_line "[optional] xvfb-run: not installed (only cloudlands-fe pnpm run electron:headless needs it, on a host with no display); run make bootstrap-dev-host, or Debian/Ubuntu: sudo apt-get install -y xvfb"
gaps_without_xvfb=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
write_launcher xvfb-run 'exit 0'
run_doctor
expect_line "[optional] xvfb-run: installed (cloudlands-fe pnpm run electron:headless uses it when the host has no display)"
reject_line "xvfb-run: not installed"
gaps_with_xvfb=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ "$gaps_with_xvfb" == "$gaps_without_xvfb" ]] \
  || fail "xvfb-run changed the required gap count: $gaps_without_xvfb without vs $gaps_with_xvfb with"
rm -f "$bin_dir/xvfb-run"
write_launcher uname '[ "$1" = -m ] && { echo arm64; exit 0; }; echo Darwin'
run_doctor
reject_line "xvfb-run:"
rm -f "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"

# cloudlands-fe lint:workflows pins actionlint exactly; absent, unrunnable, or
# another version is one required gap each, and only the pin is ready.
run_doctor
expect_line "[missing]  actionlint 1.7.12: required by cloudlands-fe pnpm run lint:workflows; run make bootstrap-dev-host"
reject_line "[ok]       actionlint:"
gaps_without_actionlint=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ -n "$gaps_without_actionlint" ]] || fail "expected a gap summary without actionlint"
write_launcher actionlint '[ "$1" = --version ] && { printf "1.7.12\ninstalled by downloading from release page\n"; exit 0; }; exit 1'
run_doctor
expect_line "[ok]       actionlint: 1.7.12"
reject_line "[missing]  actionlint"
gaps_with_actionlint=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
[[ "$gaps_with_actionlint" == "$((gaps_without_actionlint - 1))" ]] \
  || fail "actionlint did not count as one required gap: $gaps_without_actionlint without vs $gaps_with_actionlint with"
write_launcher actionlint '[ "$1" = --version ] && { echo v1.7.12; exit 0; }; exit 1'
run_doctor
expect_line "[ok]       actionlint: 1.7.12"
write_launcher actionlint '[ "$1" = --version ] && { echo 1.7.11; exit 0; }; exit 1'
run_doctor
expect_line "[missing]  actionlint: found 1.7.11; cloudlands-fe pins 1.7.12; run make bootstrap-dev-host"
reject_line "[ok]       actionlint:"
write_launcher actionlint 'echo "cannot execute" >&2; exit 1'
run_doctor
expect_line "[missing]  actionlint: $bin_dir/actionlint is on PATH but actionlint --version fails"
reject_line "[ok]       actionlint:"
rm -f "$bin_dir/actionlint"

# make bash3 compiles Bash 3.2, so on Linux the doctor requires a C compiler,
# make and a yacc: each missing tool is named, the row is one required gap, and
# cc / yacc stand in for gcc / bison. Stock macOS bash is already 3.2.
if [[ "$(uname -s)" == Darwin ]]; then
  run_doctor
  expect_line "[ok]       Bash 3.2 build tools: not needed (stock /bin/bash is already Bash 3.2)"
else
  run_doctor
  expect_line "[missing]  Bash 3.2 build tools: gcc make bison not found; required by make bash3 (the shell suites' 3.2 pass); run make bootstrap-dev-host"
  gaps_without_bash3_tools=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
  [[ -n "$gaps_without_bash3_tools" ]] || fail "expected a gap summary without the Bash 3.2 build tools"
  write_launcher gcc 'exit 0'
  write_launcher make 'exit 0'
  run_doctor
  expect_line "[missing]  Bash 3.2 build tools: bison not found; required by make bash3"
  write_launcher bison 'exit 0'
  run_doctor
  expect_line "[ok]       Bash 3.2 build tools: C compiler, make, bison"
  reject_line "[missing]  Bash 3.2 build tools:"
  gaps_with_bash3_tools=$(sed -n 's/^Doctor found \([0-9][0-9]*\) required gap(s)\.$/\1/p' "$output")
  [[ "$gaps_with_bash3_tools" == "$((gaps_without_bash3_tools - 1))" ]] \
    || fail "the Bash 3.2 build tools did not count as one required gap: $gaps_without_bash3_tools without vs $gaps_with_bash3_tools with"
  rm -f "$bin_dir/gcc" "$bin_dir/bison"
  write_launcher cc 'exit 0'
  write_launcher yacc 'exit 0'
  run_doctor
  expect_line "[ok]       Bash 3.2 build tools: C compiler, make, bison"
  rm -f "$bin_dir/cc" "$bin_dir/yacc" "$bin_dir/make"
fi

# install_actionlint downloads the pinned archive, refuses a checksum mismatch,
# and extracts the binary into $CARGO_HOME/bin; a ready pin is left alone.
bootstrap_funcs="$temp_dir/bootstrap-funcs.sh"
sed '/^if \[\[ "\$MODE" == check \]\]; then$/,$d' "$script" >"$bootstrap_funcs"
grep -q '^install_actionlint() {' "$bootstrap_funcs" || fail "could not extract install_actionlint"
actionlint_log="$temp_dir/actionlint.log"
actionlint_digest=$(bash -c 'funcs=$1; set --; source "$funcs"; actionlint_sha256 "$(actionlint_platform)"' bash "$bootstrap_funcs") \
  || fail "no pinned actionlint archive for $(uname -s) $(uname -m)"

# The pin and checksums must match the cloudlands-fe gate that consumes them
# (skipped until the pinned submodule carries scripts/check-workflows.mjs).
fe_gate="$repo_root/packages/cloudlands-fe/scripts/check-workflows.mjs"
if [[ -f "$fe_gate" ]]; then
  pinned_version=$(bash -c 'funcs=$1; set --; source "$funcs"; echo "$ACTIONLINT_VERSION"' bash "$bootstrap_funcs")
  grep -qF "export const ACTIONLINT_VERSION = '$pinned_version';" "$fe_gate" \
    || fail "bootstrap actionlint $pinned_version differs from $fe_gate"
  for platform in linux_amd64 linux_arm64 darwin_amd64 darwin_arm64; do
    digest=$(bash -c 'funcs=$1; platform=$2; set --; source "$funcs"; actionlint_sha256 "$platform"' bash "$bootstrap_funcs" "$platform")
    grep -qF "'${platform/_/-}': '$digest'," "$fe_gate" \
      || fail "bootstrap actionlint checksum for $platform differs from $fe_gate"
  done
fi
ln -sf "$(command -v mkdir)" "$bin_dir/mkdir"
ln -sf "$(command -v chmod)" "$bin_dir/chmod"
write_launcher curl 'echo "curl $*" >>"$TOOL_LOG"; [ "$(grep -c "^curl " "$TOOL_LOG")" -gt "${CURL_FAILURES:-0}" ] || { echo "curl: (56) Recv failure" >&2; exit 56; }; while [ $# -gt 0 ]; do [ "$1" = -o ] && { : >"$2"; break; }; shift; done'
write_launcher sha256sum 'echo "$ACTIONLINT_FIXTURE_DIGEST  $1"'
write_launcher tar 'echo "tar $*" >>"$TOOL_LOG"; printf "#!/usr/bin/env bash\necho 1.7.12\n" >"$4/actionlint"; chmod +x "$4/actionlint"'
run_install_actionlint() {
  : >"$actionlint_log"
  rm -rf "$temp_dir/home/.cargo/bin/actionlint"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$actionlint_log" \
    GITHUB_ACTIONS='' RETRY_DELAY=0 ACTIONLINT_FIXTURE_DIGEST="$1" \
    bash -c 'funcs=$1; scripts=$2; set --; source "$funcs"; SCRIPT_DIR=$scripts; install_actionlint' \
    bash "$bootstrap_funcs" "$repo_root/scripts" >"$output" 2>&1
}
# --install-actionlint (CI's workflow-lint job) runs the same installer alone.
run_install_actionlint_mode() {
  : >"$actionlint_log"
  rm -rf "$temp_dir/home/.cargo/bin/actionlint"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$actionlint_log" \
    GITHUB_ACTIONS='' RETRY_DELAY=0 ACTIONLINT_FIXTURE_DIGEST="$1" \
    bash "$script" --install-actionlint >"$output" 2>&1
}
run_install_actionlint "$actionlint_digest" || fail "install_actionlint failed with a matching checksum"
expect_line "[install] actionlint 1.7.12"
grep -q "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_" "$actionlint_log" \
  || fail "install_actionlint did not download the pinned release: $(cat "$actionlint_log")"
grep -q "^tar -xzf .* -C $temp_dir/home/.cargo/bin actionlint$" "$actionlint_log" \
  || fail "install_actionlint did not extract into CARGO_HOME/bin: $(cat "$actionlint_log")"
# A transient download failure is retried; the checksum is still verified once.
CURL_FAILURES=1 run_install_actionlint "$actionlint_digest" || fail "install_actionlint did not recover from one failed download"
expect_line "WARNING: retry.sh: attempt 1/3 failed (exit 56), retrying in 0s: curl"
[[ "$(grep -c '^curl ' "$actionlint_log")" == 2 ]] || fail "expected 2 actionlint download attempts: $(cat "$actionlint_log")"
grep -q '^tar ' "$actionlint_log" || fail "install_actionlint did not extract after a retried download"
run_install_actionlint_mode "$actionlint_digest" || fail "--install-actionlint failed with a matching checksum: $(cat "$output")"
expect_line "[install] actionlint 1.7.12"
[[ -x "$temp_dir/home/.cargo/bin/actionlint" ]] || fail "--install-actionlint did not install into CARGO_HOME/bin"
reject_line "[install] rustup"
reject_line "Doctor found"
! run_install_actionlint_mode 0000000000000000000000000000000000000000000000000000000000000000 \
  || fail "--install-actionlint accepted a checksum mismatch"
expect_line "ERROR: actionlint archive SHA-256 mismatch"
! run_install_actionlint 0000000000000000000000000000000000000000000000000000000000000000 \
  || fail "install_actionlint accepted a checksum mismatch"
expect_line "ERROR: actionlint archive SHA-256 mismatch"
grep -q '^tar ' "$actionlint_log" && fail "install_actionlint extracted an archive that failed verification"
write_launcher actionlint '[ "$1" = --version ] && { echo 1.7.12; exit 0; }; exit 1'
run_install_actionlint "$actionlint_digest" || fail "install_actionlint failed on a ready host"
expect_line "[skip] actionlint 1.7.12 already installed"
[[ ! -s "$actionlint_log" ]] || fail "ready actionlint was reinstalled: $(cat "$actionlint_log")"
# Without a pinned archive for the host, bootstrap warns instead of failing.
rm -f "$bin_dir/actionlint" "$bin_dir/uname"
write_launcher uname '[ "$1" = -m ] && { echo riscv64; exit 0; }; echo Linux'
run_install_actionlint "$actionlint_digest" || fail "install_actionlint failed on a host without a pinned archive"
expect_line "[warn] no actionlint 1.7.12 release archive for Linux riscv64"
[[ ! -s "$actionlint_log" ]] || fail "install_actionlint downloaded on an unsupported host: $(cat "$actionlint_log")"
# ...but --install-actionlint asked for that one binary, so it fails there.
! run_install_actionlint_mode "$actionlint_digest" || fail "--install-actionlint succeeded on a host without a pinned archive"
expect_line "ERROR: actionlint 1.7.12 is not installed; build it from https://github.com/rhysd/actionlint/releases/tag/v1.7.12"
rm -f "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"
rm -f "$bin_dir/actionlint" "$bin_dir/curl" "$bin_dir/sha256sum" "$bin_dir/tar" "$bin_dir/mkdir" "$bin_dir/chmod"
rm -rf "$temp_dir/home/.cargo/bin/actionlint"

# A caller cargo that does not run the pinned toolchain draws a warning naming
# the binary and both versions, without counting as a gap.
printf '[toolchain]\nchannel = "1.96.0"\ncomponents = ["rustfmt", "clippy"]\n' >"$intentd_dir/rust-toolchain.toml"
write_launcher cargo 'echo "cargo 1.98.0 (0123abcd 2026-01-01) (Homebrew)"'
run_doctor
expect_line "[warn]     cargo: plain cargo is $bin_dir/cargo (1.98.0), not the pinned Rust 1.96.0"
expect_line "put rustup's proxy directory first on PATH"
gaps_shadowed=$(grep -F 'Doctor found' "$output") || fail "expected a gap summary alongside the shadowed-cargo warning"

# A caller cargo honoring the pin is silent, and the warning above did not
# change the failure count.
write_launcher cargo 'echo "cargo 1.96.0 (0123abcd 2026-01-01)"'
run_doctor
reject_line "[warn]     cargo:"
gaps_matching=$(grep -F 'Doctor found' "$output") || fail "expected a gap summary with the matching cargo"
[[ "$gaps_shadowed" == "$gaps_matching" ]] || fail "shadowed-cargo warning changed the gap count: '$gaps_shadowed' vs '$gaps_matching'"

# Under make (MAKELEVEL set) the Makefile's rustup/cargo-bin PATH prepend is
# stripped, so the warning reflects the caller's own shell resolution even
# though the script itself sees the pinned toolchain first.
toolchain_bin="$temp_dir/rustup-toolchain/bin"
mkdir -p "$toolchain_bin"
printf '#!/usr/bin/env bash\necho "cargo 1.96.0 (feedface 2026-01-01)"\n' >"$toolchain_bin/cargo"
chmod +x "$toolchain_bin/cargo"
write_launcher rustup "[ \"\$1\" = which ] && { echo $toolchain_bin/cargo; exit 0; }; exit 1"
write_launcher cargo 'echo "cargo 1.98.0 (0123abcd 2026-01-01) (Homebrew)"'
make_path="$toolchain_bin/:$temp_dir/home/.cargo/bin:$bin_dir"
PATH="$make_path" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
  CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL=1 \
  BOOTSTRAP_PROBE_TIMEOUT=2 bash "$script" --check >"$output" 2>&1 || true
expect_line "[warn]     cargo: plain cargo is $bin_dir/cargo (1.98.0), not the pinned Rust 1.96.0"

# Without MAKELEVEL the same PATH is the caller's own: the pinned toolchain
# cargo is first, so the check is silent.
PATH="$make_path" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
  CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
  BOOTSTRAP_PROBE_TIMEOUT=2 bash "$script" --check >"$output" 2>&1 || true
reject_line "[warn]     cargo:"

# A caller-exported CARGO_BIN_DIR overrides the Makefile's default bin dir; the
# strip must honor it, or the make-injected prefix survives and the check goes
# silent on the pinned toolchain cargo instead of warning on the caller's.
custom_cargo_bin="$temp_dir/custom-cargo-bin"
mkdir -p "$custom_cargo_bin"
PATH="$toolchain_bin/:$custom_cargo_bin:$bin_dir" HOME="$temp_dir/home" \
  INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
  CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL=1 \
  CARGO_BIN_DIR="$custom_cargo_bin" \
  BOOTSTRAP_PROBE_TIMEOUT=2 bash "$script" --check >"$output" 2>&1 || true
expect_line "[warn]     cargo: plain cargo is $bin_dir/cargo (1.98.0), not the pinned Rust 1.96.0"
rm -f "$bin_dir/rustup" "$bin_dir/cargo"

# A non-exact channel pin (named or partial) is not comparable to
# `cargo --version` output: the check skips silently instead of warning
# permanently on a pin-honoring rustup proxy.
write_launcher cargo 'echo "cargo 1.98.0 (0123abcd 2026-01-01) (Homebrew)"'
for channel in stable 1.96; do
  printf '[toolchain]\nchannel = "%s"\ncomponents = ["rustfmt", "clippy"]\n' "$channel" >"$intentd_dir/rust-toolchain.toml"
  run_doctor
  reject_line "[warn]     cargo:"
done
printf '[toolchain]\nchannel = "1.96.0"\ncomponents = ["rustfmt", "clippy"]\n' >"$intentd_dir/rust-toolchain.toml"
run_doctor
expect_line "[warn]     cargo: plain cargo is $bin_dir/cargo (1.98.0), not the pinned Rust 1.96.0"
rm -f "$bin_dir/cargo"

# Coverage tooling is optional. A cargo that answers `llvm-cov --version` and a
# rustup listing the pin plus the llvm-tools component print the version row.
# The pinned probe only runs once `rustup toolchain list` names the pin.
toolchain_listed='[ "$1" = toolchain ] && [ "$2" = list ] && { echo "1.96.0-x86_64-unknown-linux-gnu (default)"; exit 0; }'
row_ready="[optional] cargo-llvm-cov: cargo-llvm-cov 0.9.0 with llvm-tools-preview (make coverage-e2e / coverage-all)"
row_no_llvm_tools="[optional] cargo-llvm-cov: cargo-llvm-cov 0.9.0, but llvm-tools-preview is missing; run rustup component add llvm-tools-preview --toolchain 1.96.0"
row_not_installed="[optional] cargo-llvm-cov: not installed (only make coverage-e2e / coverage-all need it); run BOOTSTRAP_COVERAGE=1 make bootstrap-dev-host, or cargo install cargo-llvm-cov --locked && rustup component add llvm-tools-preview --toolchain 1.96.0"
pinned_cargo='echo "cargo 1.96.0 (0123abcd 2026-01-01)"'
write_launcher cargo "[ \"\$1\" = llvm-cov ] && { echo \"cargo-llvm-cov 0.9.0\"; exit 0; }; $pinned_cargo"
write_launcher rustup "$toolchain_listed"'; [ "$1" = component ] && { echo "llvm-tools-x86_64-unknown-linux-gnu"; exit 0; }; exit 1'
run_doctor
expect_line "$row_ready"
reject_line "[missing]  cargo-llvm-cov"
gaps_coverage_ready=$(grep -F 'Doctor found' "$output") || fail "expected a gap summary with coverage tooling present"

# Without the llvm-tools component the row names the rustup command for the
# pinned toolchain, which is the one the probe checked.
write_launcher rustup 'exit 1'
run_doctor
expect_line "$row_no_llvm_tools"
reject_line "[missing]  cargo-llvm-cov"
gaps_no_llvm_tools=$(grep -F 'Doctor found' "$output") || fail "expected a gap summary without llvm-tools"

# The probe and the remediation agree on the pinned toolchain in both
# directions: a component present only on the pin is ready, one present only
# on the rustup default is not, and the command then targets the pin.
write_launcher rustup "$toolchain_listed"'; if [ "$1" = component ] && [ "$2" = list ]; then case " $* " in *" --toolchain 1.96.0 "*) echo "llvm-tools-x86_64-unknown-linux-gnu"; exit 0 ;; esac; fi; exit 1'
run_doctor
expect_line "$row_ready"
write_launcher rustup "$toolchain_listed"'; if [ "$1" = component ] && [ "$2" = list ]; then case " $* " in *" --toolchain "*) exit 1 ;; esac; echo "llvm-tools-x86_64-unknown-linux-gnu"; exit 0; fi; exit 1'
run_doctor
expect_line "$row_no_llvm_tools"

# Without a readable pin the probe falls back to the active toolchain and the
# command stays unqualified.
mv "$intentd_dir/rust-toolchain.toml" "$temp_dir/rust-toolchain.toml.bak"
run_doctor
expect_line "$row_ready"
write_launcher rustup 'exit 1'
run_doctor
expect_line "[optional] cargo-llvm-cov: cargo-llvm-cov 0.9.0, but llvm-tools-preview is missing; run rustup component add llvm-tools-preview"
mv "$temp_dir/rust-toolchain.toml.bak" "$intentd_dir/rust-toolchain.toml"

# A cargo without the llvm-cov subcommand (exit 101, as cargo reports an
# unknown command) yields the not-installed row naming both install routes.
# None of the three states prints [missing] or changes the gap count.
write_launcher rustup '[ "$1" = component ] && { echo "llvm-tools-x86_64-unknown-linux-gnu"; exit 0; }; exit 1'
write_launcher cargo "[ \"\$1\" = llvm-cov ] && { echo \"error: no such command: llvm-cov\" >&2; exit 101; }; $pinned_cargo"
run_doctor
expect_line "$row_not_installed"
reject_line "[missing]  cargo-llvm-cov"
gaps_coverage_missing=$(grep -F 'Doctor found' "$output") || fail "expected a gap summary with coverage tooling absent"
[[ "$gaps_coverage_ready" == "$gaps_coverage_missing" && "$gaps_coverage_ready" == "$gaps_no_llvm_tools" ]] \
  || fail "coverage tooling changed the gap count: '$gaps_coverage_ready' vs '$gaps_no_llvm_tools' vs '$gaps_coverage_missing'"

# Without any cargo the row degrades to not-installed instead of failing.
rm -f "$bin_dir/cargo" "$bin_dir/rustup"
run_doctor
expect_line "$row_not_installed"
reject_line "[missing]  cargo-llvm-cov"

# Recent rustup auto-installs a named-but-absent toolchain on `rustup run` and
# `rustup component list --toolchain`, and even `rustup toolchain list` when
# RUSTUP_AUTO_INSTALL is unset and the cwd pins an absent override. The doctor
# is read-only: with the pin absent from `rustup toolchain list` the
# toolchain-specific probes never run, and every rustup invocation sees
# RUSTUP_AUTO_INSTALL=0. Both sub-cases run the script with
# RUSTUP_AUTO_INSTALL=1 inherited so the sentinel only passes because the
# script exports 0 itself, not because the test runner already had it set.
# write_rustup_stub [toolchain...]: a rustup that logs each argv line (plus a
# sentinel when RUSTUP_AUTO_INSTALL is not 0), lists the given toolchains, and
# answers every probe as if the pin were complete.
rustup_log="$temp_dir/rustup.log"
rustup_toolchains="$temp_dir/rustup-toolchains"
write_rustup_stub() {
  : >"$rustup_toolchains"
  local toolchain
  for toolchain in "$@"; do
    printf '%s\n' "$toolchain" >>"$rustup_toolchains"
  done
  cat >"$bin_dir/rustup" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$rustup_log"
[ "\${RUSTUP_AUTO_INSTALL-unset}" = 0 ] || echo "RUSTUP_AUTO_INSTALL=\${RUSTUP_AUTO_INSTALL-unset}" >>"$rustup_log"
case "\$1 \${2-}" in
  "--version ") echo "rustup 1.29.0 (stub 2026-03-05)"; exit 0 ;;
  "toolchain list") cat "$rustup_toolchains"; exit 0 ;;
  "show active-toolchain") echo "1.96.0-x86_64-unknown-linux-gnu (default)"; exit 0 ;;
  "run 1.96.0") echo "rustc 1.96.0 (stub 2026-01-01)"; exit 0 ;;
  "component list") printf '%s\n' rustfmt-x86_64-unknown-linux-gnu clippy-x86_64-unknown-linux-gnu llvm-tools-x86_64-unknown-linux-gnu; exit 0 ;;
esac
exit 1
EOF
  chmod +x "$bin_dir/rustup"
}
write_launcher cargo "[ \"\$1\" = llvm-cov ] && { echo \"cargo-llvm-cov 0.9.0\"; exit 0; }; $pinned_cargo"
write_rustup_stub "stable-x86_64-unknown-linux-gnu" "1.95.0-x86_64-unknown-linux-gnu (active, default)"
: >"$rustup_log"
RUSTUP_AUTO_INSTALL=1 run_doctor
expect_line "[missing]  Rust toolchain: 1.96.0 with rustfmt and clippy"
reject_line "[ok]       Rust toolchain:"
expect_line "$row_no_llvm_tools"
reject_line "$row_ready"
grep -qx 'toolchain list' "$rustup_log" || fail "doctor did not consult rustup toolchain list: $(cat "$rustup_log")"
! grep -q '^run ' "$rustup_log" || fail "doctor ran rustup run against an absent pin: $(cat "$rustup_log")"
! grep -q 'component list --toolchain 1.96.0' "$rustup_log" || fail "doctor listed components of an absent pin: $(cat "$rustup_log")"
! grep -q '^RUSTUP_AUTO_INSTALL=' "$rustup_log" || fail "rustup ran without RUSTUP_AUTO_INSTALL=0: $(grep '^RUSTUP_AUTO_INSTALL=' "$rustup_log" | head -n 1)"

# With the pin installed the same probes run, so the gate does not silently
# disable the toolchain and coverage checks.
write_rustup_stub "stable-x86_64-unknown-linux-gnu" "1.96.0-x86_64-unknown-linux-gnu (active, default)"
: >"$rustup_log"
RUSTUP_AUTO_INSTALL=1 run_doctor
expect_line "[ok]       Rust toolchain: 1.96.0 with rustfmt and clippy"
expect_line "[ok]       active Rust toolchain: 1.96.0"
expect_line "$row_ready"
grep -qx 'run 1.96.0 rustc --version' "$rustup_log" || fail "doctor skipped rustup run on an installed pin: $(cat "$rustup_log")"
grep -qx 'component list --toolchain 1.96.0 --installed' "$rustup_log" || fail "doctor skipped component list on an installed pin: $(cat "$rustup_log")"
! grep -q '^RUSTUP_AUTO_INSTALL=' "$rustup_log" || fail "rustup ran without RUSTUP_AUTO_INSTALL=0: $(grep '^RUSTUP_AUTO_INSTALL=' "$rustup_log" | head -n 1)"
rm -f "$bin_dir/cargo" "$bin_dir/rustup"

# install_bash3_build_tools installs through the host's package manager, fails
# clearly without a supported one, and leaves a ready or macOS host alone.
bash3_tools_log="$temp_dir/bash3-tools.log"
run_install_bash3_tools() {
  : >"$bash3_tools_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$bash3_tools_log" BIN_DIR="$bin_dir" CHMOD_BIN="$(command -v chmod)" \
    bash -c 'funcs=$1; set --; source "$funcs"
      as_root() {
        echo "as_root $*" >>"$TOOL_LOG"
        [ -n "${BASH3_TOOLS_INSTALL_FAILS:-}" ] && return 0
        local tool
        for tool in gcc make bison; do
          printf "#!/bin/sh\nexit 0\n" >"$BIN_DIR/$tool"; "$CHMOD_BIN" +x "$BIN_DIR/$tool"
        done
      }
      install_bash3_build_tools' bash "$bootstrap_funcs" >"$output" 2>&1
  local status=$?
  rm -f "$bin_dir/gcc" "$bin_dir/make" "$bin_dir/bison"
  return "$status"
}
grep -q '^install_bash3_build_tools() {' "$bootstrap_funcs" || fail "could not extract install_bash3_build_tools"
rm -f "$bin_dir/uname"
write_launcher uname 'echo Linux'
write_launcher apt-get 'exit 0'
run_install_bash3_tools || fail "install_bash3_build_tools failed with apt-get"
expect_line "[install] Bash 3.2 build tools for make bash3 (missing: gcc make bison)"
[[ "$(cat "$bash3_tools_log")" == "as_root apt-get install -y build-essential bison" ]] \
  || fail "apt hosts should install build-essential and bison: $(cat "$bash3_tools_log")"
rm -f "$bin_dir/apt-get"
write_launcher dnf 'exit 0'
run_install_bash3_tools || fail "install_bash3_build_tools failed with dnf"
[[ "$(cat "$bash3_tools_log")" == "as_root dnf install -y gcc make bison" ]] \
  || fail "dnf hosts should install gcc, make and bison: $(cat "$bash3_tools_log")"
rm -f "$bin_dir/dnf"
write_launcher yum 'exit 0'
write_launcher gcc 'exit 0'
write_launcher make 'exit 0'
run_install_bash3_tools || fail "install_bash3_build_tools failed with yum"
expect_line "[install] Bash 3.2 build tools for make bash3 (missing: bison)"
[[ "$(cat "$bash3_tools_log")" == "as_root yum install -y gcc make bison" ]] \
  || fail "yum hosts should install gcc, make and bison: $(cat "$bash3_tools_log")"
! BASH3_TOOLS_INSTALL_FAILS=1 run_install_bash3_tools || fail "install_bash3_build_tools passed although the tools are still missing"
expect_line "ERROR: Bash 3.2 build tools still missing after install: gcc make bison"
rm -f "$bin_dir/yum"
! run_install_bash3_tools || fail "install_bash3_build_tools succeeded without a package manager"
expect_line "ERROR: unsupported Linux package manager; install a C compiler, make and bison"
write_launcher apt-get 'exit 0'
write_launcher gcc 'exit 0'
write_launcher make 'exit 0'
write_launcher bison 'exit 0'
run_install_bash3_tools || fail "install_bash3_build_tools failed on a ready host"
expect_line "[skip] Bash 3.2 build tools (C compiler, make, bison) already installed"
[[ ! -s "$bash3_tools_log" ]] || fail "a ready host ran an install: $(cat "$bash3_tools_log")"
rm -f "$bin_dir/uname"
write_launcher uname 'echo FreeBSD'
! run_install_bash3_tools || fail "install_bash3_build_tools succeeded on an unsupported OS"
expect_line "ERROR: only Linux and macOS are supported; install a C compiler, make and bison"
rm -f "$bin_dir/uname"
write_launcher uname 'echo Darwin'
run_install_bash3_tools || fail "install_bash3_build_tools failed on macOS"
expect_line "[skip] Bash 3.2 build tools: stock /bin/bash is already Bash 3.2"
[[ ! -s "$bash3_tools_log" ]] || fail "macOS ran an install: $(cat "$bash3_tools_log")"
rm -f "$bin_dir/apt-get" "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"

# install_xvfb installs xvfb-run through the host's package manager. It is
# optional, so an unsupported package manager or a failed install warns and
# returns success; a ready or macOS host is left alone.
xvfb_log="$temp_dir/xvfb.log"
run_install_xvfb() {
  : >"$xvfb_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$xvfb_log" BIN_DIR="$bin_dir" CHMOD_BIN="$(command -v chmod)" \
    bash -c 'funcs=$1; set --; source "$funcs"
      as_root() {
        echo "as_root $*" >>"$TOOL_LOG"
        [ -n "${XVFB_INSTALL_ERRORS:-}" ] && return 1
        [ -n "${XVFB_INSTALL_FAILS:-}" ] && return 0
        printf "#!/bin/sh\nexit 0\n" >"$BIN_DIR/xvfb-run"; "$CHMOD_BIN" +x "$BIN_DIR/xvfb-run"
      }
      install_xvfb' bash "$bootstrap_funcs" >"$output" 2>&1
  local status=$?
  rm -f "$bin_dir/xvfb-run"
  return "$status"
}
grep -q '^install_xvfb() {' "$bootstrap_funcs" || fail "could not extract install_xvfb"
rm -f "$bin_dir/uname"
write_launcher uname 'echo Linux'
write_launcher apt-get 'exit 0'
run_install_xvfb || fail "install_xvfb failed with apt-get"
expect_line "[install] xvfb-run for cloudlands-fe pnpm run electron:headless"
[[ "$(cat "$xvfb_log")" == "as_root apt-get install -y xvfb" ]] \
  || fail "apt hosts should install xvfb: $(cat "$xvfb_log")"
reject_line "[warn]"
rm -f "$bin_dir/apt-get"
write_launcher dnf 'exit 0'
run_install_xvfb || fail "install_xvfb failed with dnf"
[[ "$(cat "$xvfb_log")" == "as_root dnf install -y xorg-x11-server-Xvfb" ]] \
  || fail "dnf hosts should install xorg-x11-server-Xvfb: $(cat "$xvfb_log")"
rm -f "$bin_dir/dnf"
write_launcher yum 'exit 0'
run_install_xvfb || fail "install_xvfb failed with yum"
[[ "$(cat "$xvfb_log")" == "as_root yum install -y xorg-x11-server-Xvfb" ]] \
  || fail "yum hosts should install xorg-x11-server-Xvfb: $(cat "$xvfb_log")"
XVFB_INSTALL_FAILS=1 run_install_xvfb || fail "install_xvfb failed bootstrap although xvfb-run is optional"
expect_line "[warn] xvfb-run: still not on PATH after 'yum install -y xorg-x11-server-Xvfb'"
XVFB_INSTALL_ERRORS=1 run_install_xvfb || fail "install_xvfb failed bootstrap when the package install failed"
expect_line "[warn] xvfb-run: 'yum install -y xorg-x11-server-Xvfb' failed; pnpm run electron:headless needs it on a host with no display"
rm -f "$bin_dir/yum"
run_install_xvfb || fail "install_xvfb failed bootstrap without a package manager"
expect_line "[warn] xvfb-run: unsupported Linux package manager; install the package that provides xvfb-run"
[[ ! -s "$xvfb_log" ]] || fail "install_xvfb ran an install without a package manager: $(cat "$xvfb_log")"
write_launcher apt-get 'exit 0'
write_launcher xvfb-run 'exit 0'
run_install_xvfb || fail "install_xvfb failed on a ready host"
expect_line "[skip] xvfb-run already installed"
[[ ! -s "$xvfb_log" ]] || fail "a ready host ran an xvfb install: $(cat "$xvfb_log")"
rm -f "$bin_dir/uname"
write_launcher uname 'echo Darwin'
run_install_xvfb || fail "install_xvfb failed on macOS"
expect_line "[skip] xvfb-run: not needed outside Linux"
[[ ! -s "$xvfb_log" ]] || fail "macOS ran an xvfb install: $(cat "$xvfb_log")"

# A missing xvfb-run makes an otherwise ready Linux host worth bootstrapping
# when a package manager can install it, so existing hosts get offered it.
run_xvfb_gap() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    bash -c 'funcs=$1; set --; source "$funcs"
      for name in required_submodules_ready load_versions python_ready native_build_deps_ready rust_toolchain_ready active_toolchain_ready nextest_ready cargo_shear_ready node_ready pnpm_ready frontend_dependencies_ready gh_ready jq_ready shellcheck_ready bash3_build_tools_ready actionlint_ready; do
        eval "$name() { return 0; }"
      done
      installable_gap_exists' bash "$bootstrap_funcs" >"$output" 2>&1
}
for tool in rustup cargo corepack; do
  if [[ -e "$bin_dir/$tool" ]]; then mv "$bin_dir/$tool" "$temp_dir/saved-$tool"; fi
  write_launcher "$tool" 'exit 0'
done
rm -f "$bin_dir/uname"
write_launcher uname 'echo Linux'
write_launcher xvfb-run 'exit 0'
! run_xvfb_gap || fail "a host with xvfb-run was an installable gap"
rm -f "$bin_dir/xvfb-run"
run_xvfb_gap || fail "a missing xvfb-run with apt-get was not an installable gap"
rm -f "$bin_dir/apt-get"
! run_xvfb_gap || fail "a missing xvfb-run without a package manager was an installable gap"
rm -f "$bin_dir/uname"
write_launcher uname 'echo Darwin'
! run_xvfb_gap || fail "macOS without xvfb-run was an installable gap"

# A missing pinned nats-server makes an otherwise ready host worth bootstrapping
# once intentd ships its installer, so "nothing to do" never hides it.
run_nats_gap() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    bash -c 'funcs=$1; set --; source "$funcs"
      for name in required_submodules_ready load_versions python_ready native_build_deps_ready rust_toolchain_ready active_toolchain_ready nextest_ready cargo_shear_ready node_ready pnpm_ready frontend_dependencies_ready gh_ready jq_ready shellcheck_ready bash3_build_tools_ready actionlint_ready; do
        eval "$name() { return 0; }"
      done
      xvfb_installable_gap() { return 1; }
      installable_gap_exists' bash "$bootstrap_funcs" >"$output" 2>&1
}
rm -f "$bin_dir/uname"
write_launcher uname '[ "$1" = -m ] && { echo x86_64; exit 0; }; echo Linux'
write_launcher python3 'case "$*" in *--check*) [ -f "'"$temp_dir"'/nats-installed" ] ;; *) exit 1 ;; esac'
! run_nats_gap || fail "a host whose intentd has no nats-server installer was an installable gap"
mkdir -p "$intentd_dir/scripts"
: >"$intentd_dir/scripts/install-nats-server.py"
run_nats_gap || fail "a missing pinned nats-server was not an installable gap"
: >"$temp_dir/nats-installed"
! run_nats_gap || fail "an installed pinned nats-server was an installable gap"
rm -f "$temp_dir/nats-installed"
write_launcher uname '[ "$1" = -m ] && { echo riscv64; exit 0; }; echo Linux'
! run_nats_gap || fail "a host without a nats-server release archive was an installable gap"
rm -f "$bin_dir/python3" "$intentd_dir/scripts/install-nats-server.py" "$bin_dir/uname"
for tool in rustup cargo corepack; do
  rm -f "$bin_dir/$tool"
  if [[ -e "$temp_dir/saved-$tool" ]]; then mv "$temp_dir/saved-$tool" "$bin_dir/$tool"; fi
done
rm -f "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"

# install_coverage_tooling is a no-op unless opted in; opted in, it skips a
# complete host and runs cargo install / rustup component add for the gaps.
grep -q '^install_coverage_tooling() {' "$bootstrap_funcs" || fail "could not extract bootstrap functions for the install_coverage_tooling fixture"
tool_log="$temp_dir/tool.log"
# Resume's bounded group transport needs group() (nextest >= 0.9.133).
# Probe the Cargo-visible version, reject stale/broken launchers, and upgrade
# an already-installed old binary rather than reporting "nothing to do".
nextest_version_file="$temp_dir/nextest-version"
export NEXTEST_VERSION_FILE="$nextest_version_file"
write_launcher cargo '[ "$1" = nextest ] && { [ -s "$NEXTEST_VERSION_FILE" ] || exit 101; cat "$NEXTEST_VERSION_FILE"; exit 0; }; echo "cargo 1.96.0 (stub)"'
run_nextest_gap() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    bash -c 'funcs=$1; set --; source "$funcs"
      for name in required_submodules_ready load_versions python_ready native_build_deps_ready rust_toolchain_ready active_toolchain_ready cargo_shear_ready node_ready pnpm_ready frontend_dependencies_ready gh_ready jq_ready shellcheck_ready bash3_build_tools_ready actionlint_ready xvfb_ready; do
        eval "$name() { return 0; }"
      done
      installable_gap_exists' bash "$bootstrap_funcs" >"$output" 2>&1
}
write_launcher rustup 'exit 0'
for version in 0.9.132 0.9.133-rc.1 0.9.133 0.9.143 1.0.0 broken; do
  printf 'cargo-nextest %s\n' "$version" >"$nextest_version_file"
  run_doctor
  case "$version" in
    0.9.133|0.9.143|1.0.0)
      expect_line "[ok]       cargo-nextest: cargo-nextest $version"
      ! run_nextest_gap || fail "nextest $version was incorrectly an installable gap"
      ;;
    *)
      expect_line "[missing]  cargo-nextest >= 0.9.133"
      expect_line "run make bootstrap-dev-host"
      run_nextest_gap || fail "unsupported nextest $version was not an installable gap"
      ;;
  esac
done
: >"$nextest_version_file"
run_doctor
expect_line "[missing]  cargo-nextest >= 0.9.133"
run_nextest_gap || fail "missing nextest was not an installable gap"

ln -sf "$(command -v mkdir)" "$bin_dir/mkdir"
write_launcher curl 'echo "curl $*" >>"$TOOL_LOG"'
write_launcher tar 'echo "tar $*" >>"$TOOL_LOG"; printf "cargo-nextest %s\n" "${NEXTEST_INSTALLED_VERSION:-0.9.143}" >"$NEXTEST_VERSION_FILE"'
run_install_nextest() {
  : >"$tool_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$tool_log" \
    bash -c 'funcs=$1; set --; source "$funcs"; load_versions
      rust_toolchain_ready() { return 0; }
      active_toolchain_ready() { return 0; }
      install_rust' bash "$bootstrap_funcs" >"$output" 2>&1
}
for version in 0.9.132 0.9.133-rc.1 broken ''; do
  if [[ -n "$version" ]]; then printf 'cargo-nextest %s\n' "$version" >"$nextest_version_file"; else : >"$nextest_version_file"; fi
  run_install_nextest || fail "nextest upgrade failed for $version"
  expect_line "[install] cargo-nextest"
  grep -q 'https://get.nexte.st/0.9/' "$tool_log" || fail "nextest upgrade did not download official archive"
  grep -q '^tar -xzf ' "$tool_log" || fail "nextest upgrade did not extract archive"
  grep -qx 'cargo-nextest 0.9.143' "$nextest_version_file" || fail "old nextest was not upgraded"
done
run_install_nextest || fail "supported nextest was rejected"
expect_line "[skip] cargo-nextest"
[[ ! -s "$tool_log" ]] || fail "supported nextest was reinstalled"
printf 'cargo-nextest 0.9.132\n' >"$nextest_version_file"
! NEXTEST_INSTALLED_VERSION=0.9.132 run_install_nextest || fail "installer accepted an archive that still provides old nextest"
expect_line "ERROR: cargo-nextest >= 0.9.133"

# make check runs cargo shear --deny-warnings like intentd CI, whose unlinked-file
# detection needs cargo-shear >= 1.8.0. The doctor and the make check preflight
# (--check-cargo-shear) reject missing, broken and older binaries; bootstrap
# installs the latest prebuilt release, or compiles it without an archive.
shear_version_file="$temp_dir/shear-version"
export SHEAR_VERSION_FILE="$shear_version_file"
write_launcher cargo '[ "$1" = nextest ] && { echo "cargo-nextest 0.9.143"; exit 0; }
[ "$1" = shear ] && { [ -s "$SHEAR_VERSION_FILE" ] || exit 101; cat "$SHEAR_VERSION_FILE"; exit 0; }
[ "$1" = install ] && { echo "cargo $*" >>"$TOOL_LOG"; printf "Version: %s\n" "${SHEAR_INSTALLED_VERSION:-1.14.0}" >"$SHEAR_VERSION_FILE"; exit 0; }
echo "cargo 1.96.0 (stub)"'
run_shear_gap() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    bash -c 'funcs=$1; set --; source "$funcs"
      for name in required_submodules_ready load_versions python_ready native_build_deps_ready rust_toolchain_ready active_toolchain_ready nextest_ready node_ready pnpm_ready frontend_dependencies_ready gh_ready jq_ready shellcheck_ready bash3_build_tools_ready actionlint_ready xvfb_ready; do
        eval "$name() { return 0; }"
      done
      installable_gap_exists' bash "$bootstrap_funcs" >"$output" 2>&1
}
run_shear_preflight() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' \
    bash "$script" --check-cargo-shear >"$output" 2>"$temp_dir/shear-preflight.err"
}
for version in 'Version: 1.7.2' 'Version: 1.8.0-rc.1' 'Version: 1.8.0' 'Version: 1.14.0' 'cargo-shear 1.9.1' 'Version: unknown' ''; do
  printf '%s\n' "$version" >"$shear_version_file"
  [[ -n "$version" ]] || : >"$shear_version_file"
  run_doctor
  case "$version" in
    'Version: 1.8.0'|'Version: 1.14.0'|'cargo-shear 1.9.1')
      expect_line "[ok]       cargo-shear: ${version##* }"
      reject_line "[missing]  cargo-shear"
      ! run_shear_gap || fail "cargo-shear '$version' was incorrectly an installable gap"
      run_shear_preflight || fail "make check preflight rejected cargo-shear '$version'"
      [[ ! -s "$output" && ! -s "$temp_dir/shear-preflight.err" ]] || fail "make check preflight was not silent for cargo-shear '$version'"
      ;;
    *)
      if [[ "$version" == *[0-9].[0-9]* ]]; then
        expect_line "[missing]  cargo-shear >= 1.8.0: found ${version##* }; make check runs cargo shear --deny-warnings like intentd CI; run make bootstrap-dev-host"
      else
        expect_line "[missing]  cargo-shear >= 1.8.0: missing or unusable; make check runs cargo shear --deny-warnings like intentd CI; run make bootstrap-dev-host"
      fi
      run_shear_gap || fail "unsupported cargo-shear '$version' was not an installable gap"
      ! run_shear_preflight || fail "make check preflight accepted cargo-shear '$version'"
      grep -qF "[missing]  cargo-shear >= 1.8.0" "$temp_dir/shear-preflight.err" \
        || fail "make check preflight did not report cargo-shear '$version' on stderr"
      grep -qF "run make bootstrap-dev-host" "$temp_dir/shear-preflight.err" \
        || fail "make check preflight did not name make bootstrap-dev-host for cargo-shear '$version'"
      ;;
  esac
done

write_launcher tar 'echo "tar $*" >>"$TOOL_LOG"; printf "Version: %s\n" "${SHEAR_INSTALLED_VERSION:-1.14.0}" >"$SHEAR_VERSION_FILE"'
run_install_shear() {
  : >"$tool_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$tool_log" \
    GITHUB_ACTIONS='' RETRY_DELAY=0 \
    bash -c 'funcs=$1; scripts=$2; set --; source "$funcs"; SCRIPT_DIR=$scripts; install_cargo_shear' \
      bash "$bootstrap_funcs" "$repo_root/scripts" >"$output" 2>&1
}
set_uname() {
  rm -f "$bin_dir/uname"
  write_launcher uname "[ \"\$1\" = -m ] && { echo $2; exit 0; }; echo $1"
}
set_uname Linux x86_64
for version in 'Version: 1.7.2' 'broken' ''; do
  printf '%s\n' "$version" >"$shear_version_file"
  [[ -n "$version" ]] || : >"$shear_version_file"
  run_install_shear || fail "cargo-shear install failed from '$version'"
  expect_line "[install] cargo-shear (latest release, as intentd CI installs) from its prebuilt x86_64-unknown-linux-musl archive"
  grep -qF 'https://github.com/Boshen/cargo-shear/releases/latest/download/cargo-shear-x86_64-unknown-linux-musl.tar.gz' "$tool_log" \
    || fail "cargo-shear install did not download the latest release archive: $(cat "$tool_log")"
  grep -q "^tar -xzf .* -C $temp_dir/home/.cargo/bin cargo-shear\$" "$tool_log" \
    || fail "cargo-shear install did not extract into CARGO_HOME/bin: $(cat "$tool_log")"
  grep -qx 'Version: 1.14.0' "$shear_version_file" || fail "cargo-shear '$version' was not upgraded"
done
run_install_shear || fail "supported cargo-shear was rejected"
expect_line "[skip] cargo-shear 1.14.0 already installed (minimum 1.8.0)"
[[ ! -s "$tool_log" ]] || fail "supported cargo-shear was reinstalled: $(cat "$tool_log")"
printf 'Version: 1.7.2\n' >"$shear_version_file"
! SHEAR_INSTALLED_VERSION=1.7.2 run_install_shear || fail "installer accepted an archive that still provides old cargo-shear"
expect_line "ERROR: cargo-shear >= 1.8.0 is still unavailable after installation"
for platform in 'Linux aarch64:aarch64-unknown-linux-musl' 'Darwin arm64:universal-apple-darwin'; do
  : >"$shear_version_file"
  # shellcheck disable=SC2086  # split "os arch" into set_uname's two arguments
  set_uname ${platform%%:*}
  run_install_shear || fail "cargo-shear install failed on ${platform%%:*}"
  grep -qF "cargo-shear-${platform#*:}.tar.gz" "$tool_log" || fail "${platform%%:*} did not download the ${platform#*:} archive: $(cat "$tool_log")"
done
: >"$shear_version_file"
set_uname FreeBSD amd64
run_install_shear || fail "cargo-shear source install failed without a prebuilt archive"
expect_line "[install] cargo-shear (no prebuilt archive for FreeBSD amd64; cargo install compiles it from source)"
grep -qx 'cargo install cargo-shear --locked' "$tool_log" || fail "no-archive host did not cargo install cargo-shear: $(cat "$tool_log")"
rm -f "$bin_dir/uname"
ln -s "$(command -v uname)" "$bin_dir/uname"
unset SHEAR_VERSION_FILE
write_launcher cargo '[ "$1" = nextest ] && { [ -s "$NEXTEST_VERSION_FILE" ] || exit 101; cat "$NEXTEST_VERSION_FILE"; exit 0; }; echo "cargo 1.96.0 (stub)"'

# install_rust retries a toolchain download that fails transiently (rustup
# could not reach static.rust-lang.org) and gives up with a clear error. The
# extracted functions resolve SCRIPT_DIR from $0, so point it at scripts/.
write_launcher rustup '[ "$1 $2" = "toolchain install" ] || exit 0; echo "rustup $*" >>"$TOOL_LOG"; [ "$(grep -c . "$TOOL_LOG")" -gt "$RUSTUP_FAILURES" ] || { echo "error: could not download file" >&2; exit 1; }'
run_install_toolchain() {
  : >"$tool_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$tool_log" \
    GITHUB_ACTIONS='' RETRY_DELAY=0 RUSTUP_FAILURES="$1" \
    bash -c 'funcs=$1; scripts=$2; set --; source "$funcs"; SCRIPT_DIR=$scripts; load_versions
      rust_toolchain_ready() { return 1; }
      active_toolchain_ready() { return 0; }
      nextest_ready() { return 0; }
      nextest_version() { echo "cargo-nextest 0.9.143"; }
      install_rust' bash "$bootstrap_funcs" "$repo_root/scripts" >"$output" 2>&1
}
run_install_toolchain 1 || fail "install_rust did not recover from one failed toolchain download"
expect_line "[install] Rust 1.96.0 with rustfmt and clippy"
expect_line "WARNING: retry.sh: attempt 1/3 failed (exit 1), retrying in 0s: rustup toolchain install 1.96.0 --profile minimal --component rustfmt --component clippy"
[[ "$(grep -c . "$tool_log")" == 2 ]] || fail "expected 2 toolchain install attempts: $(cat "$tool_log")"
! run_install_toolchain 99 || fail "install_rust succeeded although every toolchain download failed"
expect_line "ERROR: retry.sh: giving up after 3 attempt(s), last exit 1: rustup toolchain install 1.96.0"
[[ "$(grep -c . "$tool_log")" == 3 ]] || fail "expected 3 toolchain install attempts: $(cat "$tool_log")"
rm -f "$bin_dir/cargo" "$bin_dir/rustup" "$bin_dir/curl" "$bin_dir/tar" "$bin_dir/mkdir"
unset NEXTEST_VERSION_FILE

run_install_coverage() {
  : >"$tool_log"
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' TOOL_LOG="$tool_log" BOOTSTRAP_COVERAGE="$1" \
    GITHUB_ACTIONS='' RETRY_DELAY=0 \
    bash -c 'funcs=$1; scripts=$2; set --; source "$funcs"; SCRIPT_DIR=$scripts; load_versions; install_coverage_tooling' \
      bash "$bootstrap_funcs" "$repo_root/scripts" >"$output" 2>&1 \
    || fail "install_coverage_tooling exited non-zero with BOOTSTRAP_COVERAGE=$1"
}
write_launcher cargo "[ \"\$1\" = install ] && { echo \"cargo \$*\" >>\"\$TOOL_LOG\"; exit 0; }; [ \"\$1\" = llvm-cov ] && exit 101; $pinned_cargo"
write_launcher rustup '[ "$1" = component ] && [ "$2" = add ] && { echo "rustup $*" >>"$TOOL_LOG"; exit 0; }; exit 1'
run_install_coverage 0
[[ ! -s "$output" ]] || fail "default bootstrap mentioned coverage tooling: $(cat "$output")"
[[ ! -s "$tool_log" ]] || fail "default bootstrap installed coverage tooling: $(cat "$tool_log")"
run_install_coverage 1
expect_line "[install] cargo-llvm-cov"
expect_line "[install] llvm-tools-preview component for Rust 1.96.0"
grep -qx 'cargo install cargo-llvm-cov --locked' "$tool_log" || fail "opt-in bootstrap did not run cargo install cargo-llvm-cov --locked: $(cat "$tool_log")"
grep -qx 'rustup component add --toolchain 1.96.0 llvm-tools-preview' "$tool_log" || fail "opt-in bootstrap did not add llvm-tools-preview: $(cat "$tool_log")"
write_launcher cargo "[ \"\$1\" = llvm-cov ] && { echo \"cargo-llvm-cov 0.9.0\"; exit 0; }; $pinned_cargo"
write_launcher rustup "$toolchain_listed"'; [ "$1" = component ] && [ "$2" = list ] && { echo "llvm-tools-x86_64-unknown-linux-gnu"; exit 0; }; exit 1'
run_install_coverage 1
expect_line "[skip] cargo-llvm-cov 0.9.0 with llvm-tools-preview already installed"
reject_line "[install]"
rm -f "$bin_dir/cargo" "$bin_dir/rustup"

# pnpm_ready (install mode) probes `pnpm --version` and compares the pinned
# version against the semver-shaped output line, so a tracer's startup log
# ahead of it (intent-hq/intent#5509) does not report pnpm as not ready.
run_pnpm_ready() {
  PATH="$bin_dir" HOME="$temp_dir/home" INTENTD_DIR="$intentd_dir" FE_DIR="$fe_dir" \
    CARGO_HOME="$temp_dir/home/.cargo" CARGO_INSTALL_ROOT='' MAKELEVEL='' BOOTSTRAP_PROBE_TIMEOUT=2 \
    bash -c 'funcs=$1; set --; source "$funcs"; load_versions; pnpm_ready; status=$?; printf "%s\n" "$PROBE_OUTPUT"; exit "$status"' bash "$bootstrap_funcs" >"$output" 2>&1
}
write_launcher corepack 'echo 0.35.0'
write_launcher pnpm "echo '$dd_banner'; echo 10.30.3"
run_pnpm_ready || fail "pnpm_ready rejected the pinned pnpm behind a startup banner: $(cat "$output")"
expect_line "10.30.3"
write_launcher pnpm "echo '$dd_banner'; echo 10.29.0"
! run_pnpm_ready || fail "pnpm_ready accepted pnpm 10.29.0 against the 10.30.3 pin"
expect_line "10.29.0"
write_launcher pnpm "echo '$dd_banner'"
! run_pnpm_ready || fail "pnpm_ready accepted a launcher that printed only a startup banner"
rm -f "$bin_dir/pnpm"

# A failed auth status is not evidence of invalid credentials: REST may be
# throttled while the GraphQL path used for PR reporting still works.
ln -s "$(command -v python3)" "$bin_dir/python3"
write_launcher gh '
case "$1 $2" in
  "--version ") echo "gh version 2.100.0" ;;
  "auth status") exit 1 ;;
  "api user") printf "HTTP/2.0 403 Forbidden\nX-RateLimit-Remaining: 0\nX-RateLimit-Reset: 1790587121\n\n{\"message\":\"API rate limit exceeded\"}\n"; exit 1 ;;
  "api graphql") printf "HTTP/2.0 200 OK\n\n{\"data\":{\"viewer\":{\"login\":\"fixture\"}}}\n" ;;
  *) exit 1 ;;
esac'
run_doctor
reject_line "gh auth login"
expect_line "REST rate limited"
expect_line "2026-09-28T09:18:41Z"
expect_line "GraphQL authenticated"

echo "bootstrap-dev-host tests passed"

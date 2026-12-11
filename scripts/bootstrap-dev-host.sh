#!/usr/bin/env bash

set -u

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
INTENTD_DIR=${INTENTD_DIR:-"$ROOT_DIR/packages/intentd"}
FE_DIR=${FE_DIR:-"$ROOT_DIR/packages/cloudlands-fe"}
TOOLCHAIN_FILE="$INTENTD_DIR/rust-toolchain.toml"
PACKAGE_FILE="$FE_DIR/package.json"
CARGO_HOME=${CARGO_HOME:-"$HOME/.cargo"}
# Recent rustup installs a named-but-absent toolchain behind implicit
# invocations (`rustup run`, `rustup component list --toolchain`, the cargo
# proxy, `rustup show`, even `rustup toolchain list` under an absent override
# pin). The doctor is read-only, so disable that for every rustup call this
# script makes; install mode is unaffected because it installs explicitly via
# rustup toolchain install / component add / default.
export RUSTUP_AUTO_INSTALL=0
# Caller-visible cargo, resolved BEFORE this script's own PATH prepend below.
# Under make (MAKELEVEL set) the Makefile has already prepended the pinned
# rustup toolchain dir and CARGO_BIN_DIR (see the PATH export in the Makefile);
# strip that exact prefix so the shadowing-cargo check still sees what a plain
# `cargo` resolves to in the caller's shell. A caller-exported CARGO_BIN_DIR
# overrides the Makefile's ?= default, so honor it here too; a `make
# CARGO_BIN_DIR=...` command-line override is not exported and stays invisible.
# The rustup probe is gated on a readable pin file exactly like the Makefile's,
# so the reconstructed prefix still matches on an uninitialized submodule
# (where `rustup which` would otherwise answer with the default toolchain).
CALLER_PATH="$PATH"
if [[ -n ${MAKELEVEL:-} ]]; then
  make_rustup_cargo=$([[ -r "$TOOLCHAIN_FILE" ]] && cd "${INTENTD_DIR}" 2>/dev/null && rustup which cargo 2>/dev/null)
  make_prefix="${make_rustup_cargo:+${make_rustup_cargo%cargo}:}${CARGO_BIN_DIR:-${CARGO_INSTALL_ROOT:-$CARGO_HOME}/bin}:"
  while [[ "$CALLER_PATH" == "$make_prefix"* ]]; do
    CALLER_PATH=${CALLER_PATH#"$make_prefix"}
  done
fi
# shellcheck disable=SC2030  # the subshell PATH is scoped on purpose: probe the caller's PATH without touching ours
CALLER_CARGO=$( (PATH="$CALLER_PATH"; command -v cargo) 2>/dev/null ) || CALLER_CARGO=""
# shellcheck disable=SC2031  # this is the real PATH edit; the subshell above never meant to change it
PATH="$CARGO_HOME/bin:$PATH"
export CARGO_HOME PATH

# Minimum GitHub CLI: `gh issue create --type` and a `gh pr edit` that survives
# the projectCards API deprecation both need this release or newer.
GH_MIN_VERSION="2.94.0"
GH_INSTALL_URL="https://github.com/cli/cli#installation"

# group() transports large resume exclusions without growing the command line.
NEXTEST_MIN_VERSION="0.9.133"

# make check runs cargo shear --deny-warnings in intentd like intentd CI's check
# job, which installs the latest release (taiki-e/install-action@cargo-shear).
# 1.8.0 added the unlinked-file detection and ignored-paths metadata that gate
# relies on (intentd#3021 lost a CI round to an unlinked tests/ui file).
# Bootstrap installs the latest prebuilt release, tracking CI.
CARGO_SHEAR_MIN_VERSION="1.8.0"
CARGO_SHEAR_RELEASE_URL="https://github.com/Boshen/cargo-shear/releases/latest/download"

# jq: the release-notifier test suites parse GitHub API fixtures with it
# (intentd scripts/test-notify-fixed-issues.sh via make test, cloudlands-fe pnpm test:unit).
JQ_INSTALL_URL="https://jqlang.github.io/jq/download/"

# make lint-shell runs shellcheck over scripts/*.sh.
SHELLCHECK_INSTALL_URL="https://github.com/koalaman/shellcheck#installing"

# cloudlands-fe pnpm run lint:workflows runs actionlint over its GitHub
# workflows. Exact pin: keep the version and checksums equal to
# packages/cloudlands-fe/scripts/check-workflows.mjs (from the release's
# actionlint_<version>_checksums.txt).
ACTIONLINT_VERSION="1.7.12"
ACTIONLINT_INSTALL_URL="https://github.com/rhysd/actionlint/releases/tag/v$ACTIONLINT_VERSION"

# Instrumented coverage (make coverage-e2e / coverage-all) needs cargo-llvm-cov
# plus the llvm-tools-preview rustup component. Neither is required by make
# test, so the doctor reports them as [optional] and bootstrap installs them
# only on request (--coverage / BOOTSTRAP_COVERAGE=1): cargo install compiles
# cargo-llvm-cov from source. The printed remediation comes from
# llvm_cov_install_command, which qualifies the rustup step with the pin.

# Supported Node: read from packages/cloudlands-fe/package.json engines.node by
# load_versions, so the frontend owns the range (its install builds node-pty
# with node-gyp 13, whose undici dependency throws on Node 20,
# intent-hq/intent#4669). The default serves a checkout without the submodule
# or the field. fe CI runs Node 24.
NODE_RANGE_DEFAULT="^22.22.2 || ^24.15.0 || >=26"
NODE_FLOORS=""
NODE_REQUIREMENT=""
NODE_INSTALL_MAJOR=24

# Corepack/pnpm launcher probes run under this bound (seconds) so a launcher that
# re-invokes itself or stalls fails with a diagnosis instead of hanging the doctor
# (intent-hq/intent#4635).
PROBE_TIMEOUT=${BOOTSTRAP_PROBE_TIMEOUT:-20}
PROBE_OUTPUT=""
PROBE_ERROR=""

MODE=install
ASSUME_YES=${BOOTSTRAP_YES:-0}
WITH_COVERAGE=${BOOTSTRAP_COVERAGE:-0}
FAILURES=0
TOOLCHAIN=""
PACKAGE_MANAGER=""
PNPM_VERSION=""
TEMP_FILE=""

cleanup() {
  if [[ -n "$TEMP_FILE" && -f "$TEMP_FILE" ]]; then
    rm -f -- "$TEMP_FILE"
  fi
}
trap cleanup EXIT

usage() {
  echo "Usage: $0 [--check] [--check-frontend] [--check-cargo-shear] [--install-actionlint] [--coverage] [--yes]"
  echo "  --check            Report missing requirements without changing the host"
  echo "  --check-frontend   Report only the frontend toolchain gaps (Corepack + pinned pnpm)"
  echo "                     that block the dev/sandbox targets; exit 0 silently when ready"
  echo "  --check-cargo-shear Report only a missing or too-old cargo-shear (the make check"
  echo "                     preflight); exit 0 silently when ready"
  echo "  --install-actionlint Install only the pinned, checksum-verified actionlint into"
  echo "                     \$CARGO_HOME/bin (no prompt; CI's workflow-lint job); fails when it cannot"
  echo "  --coverage         Also install cargo-llvm-cov and llvm-tools-preview for"
  echo "                     make coverage-e2e / coverage-all (env alias: BOOTSTRAP_COVERAGE=1)"
  echo "  --yes              Install without prompting"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) MODE=check ;;
    --check-frontend) MODE=check-frontend ;;
    --check-cargo-shear) MODE=check-cargo-shear ;;
    --install-actionlint) MODE=install-actionlint ;;
    --coverage) WITH_COVERAGE=1 ;;
    --yes) ASSUME_YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

ok() {
  printf '[ok]       %s\n' "$1"
}

missing() {
  printf '[missing]  %s\n' "$1"
  FAILURES=$((FAILURES + 1))
}

optional() {
  printf '[optional] %s\n' "$1"
}

warn() {
  printf '[warn]     %s\n' "$1"
}

load_versions() {
  if [[ -f "$TOOLCHAIN_FILE" ]]; then
    TOOLCHAIN=$(sed -n 's/^[[:space:]]*channel[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TOOLCHAIN_FILE")
  fi
  local node_range=""
  if [[ -f "$PACKAGE_FILE" ]]; then
    PACKAGE_MANAGER=$(sed -n 's/.*"packageManager"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$PACKAGE_FILE" | head -n 1)
    node_range=$(sed -n '/"engines"[[:space:]]*:/,/}/{s/.*"node"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p;}' "$PACKAGE_FILE" | head -n 1)
  fi
  case "$PACKAGE_MANAGER" in
    pnpm@*) PNPM_VERSION=${PACKAGE_MANAGER#pnpm@} ;;
    *) PNPM_VERSION="" ;;
  esac
  set_node_range "$node_range" || set_node_range "$NODE_RANGE_DEFAULT"
}

# node_range_floors <range>: prints one "<op> <version>" line per ||-separated
# clause of an engines.node range, or fails when the range is empty, a clause
# is empty (leading, trailing, or doubled separator; a single | is not a
# separator), or a clause is neither ^X.Y.Z (same major, at least that
# release) nor >=X[.Y[.Z]].
node_range_floors() {
  local clause count=0 re='^(\^|>=)([0-9]+(\.[0-9]+){0,2})$'
  local range=${1//[[:space:]]/}
  while IFS= read -r clause; do
    [[ "$clause" =~ $re ]] || return 1
    printf '%s %s\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
    count=$((count + 1))
  done <<<"${range//"||"/$'\n'}"
  [[ "$count" -gt 0 ]]
}

# set_node_range <range>: adopts a valid range, its parsed clauses as
# NODE_FLOORS and its normalized "a || b" form as NODE_REQUIREMENT.
set_node_range() {
  local floors op floor
  floors=$(node_range_floors "$1") || return 1
  NODE_FLOORS=$floors
  NODE_REQUIREMENT=""
  while read -r op floor; do
    NODE_REQUIREMENT="${NODE_REQUIREMENT:+$NODE_REQUIREMENT || }$op$floor"
  done <<<"$NODE_FLOORS"
}

required_submodules_ready() {
  [[ -e "$INTENTD_DIR/.git" && -e "$FE_DIR/.git" ]]
}

# The pin appears in `rustup toolchain list`, a pure listing under the
# RUSTUP_AUTO_INSTALL=0 exported above. Every probe that names the pin
# (`rustup run`, `rustup component list --toolchain`) is gated on it so an
# absent pin reports [missing] without touching the network.
toolchain_installed() {
  [[ -n "$TOOLCHAIN" ]] || return 1
  command -v rustup >/dev/null 2>&1 || return 1
  local listing line
  listing=$(rustup toolchain list 2>/dev/null) || return 1
  while IFS= read -r line; do
    line=${line%% *}
    [[ "$line" == "$TOOLCHAIN" || "$line" == "$TOOLCHAIN"-* ]] && return 0
  done <<<"$listing"
  return 1
}

rust_toolchain_ready() {
  toolchain_installed || return 1
  rustup run "$TOOLCHAIN" rustc --version >/dev/null 2>&1 || return 1
  rustup component list --toolchain "$TOOLCHAIN" --installed 2>/dev/null | grep -q '^rustfmt-' || return 1
  rustup component list --toolchain "$TOOLCHAIN" --installed 2>/dev/null | grep -q '^clippy-'
}

active_toolchain_ready() {
  [[ -n "$TOOLCHAIN" ]] || return 1
  command -v rustup >/dev/null 2>&1 || return 1
  [[ $(rustup show active-toolchain 2>/dev/null) == "$TOOLCHAIN"-* ]]
}

# The make targets prepend the pinned rustup toolchain to PATH, so only raw
# `cargo` outside make is exposed: a non-rustup cargo earlier on the caller's
# PATH (e.g. Homebrew's) ignores the rust-toolchain.toml pin. Advisory only —
# never counts toward FAILURES. Absence of any cargo stays covered by the
# existing checks.
report_shadowing_cargo() {
  [[ -n "$TOOLCHAIN" && -n "$CALLER_CARGO" ]] || return 0
  # `cargo --version` prints an exact X.Y.Z, so only an exact pin is
  # comparable; a named (stable) or partial (1.96) channel would warn
  # permanently even for a pin-honoring rustup proxy. Skip silently.
  [[ "$TOOLCHAIN" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 0
  local line version
  line=$( (cd "$INTENTD_DIR" 2>/dev/null && PATH="$CALLER_PATH" "$CALLER_CARGO" --version 2>/dev/null) | head -n 1 )
  version=${line#cargo }
  version=${version%% *}
  [[ "$version" == "$TOOLCHAIN" ]] && return 0
  warn "cargo: plain cargo is $CALLER_CARGO (${version:-version unknown}), not the pinned Rust $TOOLCHAIN; put rustup's proxy directory first on PATH, or rely on the make targets, which pin the toolchain"
}

node_version() {
  command -v node >/dev/null 2>&1 || return 1
  local line
  line=$(node --version 2>/dev/null) || return 1
  [[ "$line" =~ ^v?([0-9]+\.[0-9]+\.[0-9]+) ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

node_version_supported() {
  local op floor
  while read -r op floor; do
    [[ -n "$floor" ]] || continue
    if [[ "$op" == '^' && "${1%%.*}" != "${floor%%.*}" ]]; then
      continue
    fi
    version_ge "$1" "$floor" && return 0
  done <<<"$NODE_FLOORS"
  return 1
}

node_ready() {
  local version
  version=$(node_version) || return 1
  node_version_supported "$version"
}

python_version() {
  local line
  line=$(python3 --version 2>/dev/null) || return 1
  [[ "$line" =~ ^Python\ ([0-9]+\.[0-9]+\.[0-9]+) ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

python_ready() {
  local version
  version=$(python_version) || return 1
  # Keep aligned with dev-status.sh, which uses str.removeprefix.
  version_ge "$version" "3.9.0"
}

kill_process_tree() {
  local pid=$1 child
  kill -STOP "$pid" 2>/dev/null
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    kill_process_tree "$child"
  done
  kill -KILL "$pid" 2>/dev/null
}

# run_bounded <seconds> <dir> <command...>: runs the command in <dir> with stdin
# closed, leaves its combined output in PROBE_OUTPUT and returns its status, or
# 124 after killing its whole process tree once <seconds> have elapsed.
run_bounded() {
  local seconds=$1 dir=$2 output marker pid watchdog status
  shift 2
  output=$(mktemp "${TMPDIR:-/tmp}/bootstrap-probe.XXXXXX") || return 1
  marker="$output.timeout"
  (cd "$dir" && exec "$@") </dev/null >"$output" 2>&1 &
  pid=$!
  (
    trap - EXIT
    sleeper=""
    trap 'kill "$sleeper" 2>/dev/null; exit 0' TERM
    sleep "$seconds" &
    sleeper=$!
    wait "$sleeper"
    : >"$marker"
    kill_process_tree "$pid"
  ) </dev/null >/dev/null 2>&1 &
  watchdog=$!
  wait "$pid" 2>/dev/null
  status=$?
  kill -TERM "$watchdog" 2>/dev/null
  wait "$watchdog" 2>/dev/null
  PROBE_OUTPUT=$(cat "$output" 2>/dev/null)
  [[ -e "$marker" ]] && status=124
  rm -f -- "$output" "$marker"
  return "$status"
}

# launcher_probe <dir> <launcher> <args...>: runs a package-manager launcher under
# PROBE_TIMEOUT. On success PROBE_OUTPUT holds the last semver-shaped output
# line (falling back to the first line when there is none): a host that injects
# tracing into Node (Datadog, intent-hq/intent#5509) logs its startup
# configuration to stdout before the launcher answers `--version`. Otherwise
# PROBE_ERROR names the launcher path and what went wrong.
launcher_probe() {
  local dir=$1 launcher=$2 path status version
  shift 2
  PROBE_OUTPUT=""
  PROBE_ERROR=""
  path=$(command -v "$launcher" 2>/dev/null) || { PROBE_ERROR="$launcher is not on PATH"; return 1; }
  run_bounded "$PROBE_TIMEOUT" "$dir" "$@"
  status=$?
  case "$status" in
    0)
      version=$(printf '%s\n' "$PROBE_OUTPUT" | grep -E '^v?[0-9]+\.[0-9]+\.[0-9]+' | sed -n '$p')
      PROBE_OUTPUT=${version:-$(printf '%s\n' "$PROBE_OUTPUT" | head -n 1)}
      return 0
      ;;
    124)
      PROBE_ERROR="'$*' did not finish within ${PROBE_TIMEOUT}s: the launcher $path re-invokes itself or stalls. Inspect that file (a valid launcher execs Corepack's dist/corepack.js, never itself), restore it or reinstall Node, then re-run"
      return 1
      ;;
    *)
      PROBE_ERROR="'$*' failed with exit $status via $path: $(printf '%s\n' "$PROBE_OUTPUT" | head -n 1)"
      return 1
      ;;
  esac
}

host_platform() {
  case "$(uname -s)" in
    Darwin) echo darwin ;;
    Linux) echo linux ;;
    *) uname -s | tr '[:upper:]' '[:lower:]' ;;
  esac
}

host_arch() {
  case "$(uname -m)" in
    x86_64|amd64) echo x64 ;;
    arm64|aarch64) echo arm64 ;;
    *) uname -m ;;
  esac
}

# node-pty's loader (lib/utils.js) tries build/Release, build/Debug, then the
# prebuild for this platform and architecture; node-pty is a Node-API addon, so
# the same binary serves Node and Electron. An interrupted or script-less
# install leaves node_modules without any of them.
node_pty_binary() {
  local dir="$FE_DIR/node_modules/node-pty" candidate
  for candidate in \
    "$dir/build/Release/pty.node" \
    "$dir/build/Debug/pty.node" \
    "$dir/prebuilds/$(host_platform)-$(host_arch)/pty.node"; do
    if [[ -f "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

# node_pty_loadable: the binary node-pty would pick must actually load on this
# host. build/Release and build/Debug are not platform-specific paths, so a tree
# copied from another machine (or a truncated build output) passes the file
# check but fails dlopen at runtime. Loads it with node under PROBE_TIMEOUT;
# on failure PROBE_ERROR says why.
node_pty_loadable() {
  local binary relative status reason
  PROBE_ERROR=""
  binary=$(node_pty_binary) || { PROBE_ERROR="node-pty has no pty.node for $(host_platform)-$(host_arch)"; return 1; }
  relative=${binary#"$FE_DIR/node_modules/"}
  command -v node >/dev/null 2>&1 || { PROBE_ERROR="node is not on PATH, so $relative cannot be load-tested"; return 1; }
  run_bounded "$PROBE_TIMEOUT" "$FE_DIR" node -e 'require(process.argv[1])' "$binary"
  status=$?
  case "$status" in
    0) return 0 ;;
    124) PROBE_ERROR="loading $relative with node did not finish within ${PROBE_TIMEOUT}s" ;;
    *)
      reason=$(printf '%s\n' "$PROBE_OUTPUT" | grep '^Error: ' | head -n 1 | sed 's/^Error: //')
      [[ -n "$reason" ]] || reason=$(printf '%s\n' "$PROBE_OUTPUT" | grep -v '^$' | head -n 1)
      reason=${reason#"$binary: "}
      PROBE_ERROR="node cannot load $relative (exit $status${reason:+: $reason})"
      ;;
  esac
  return 1
}

frontend_dependencies_ready() {
  [[ -d "$FE_DIR/node_modules" ]] && node_pty_loadable
}

corepack_home() {
  if [[ -n ${COREPACK_HOME:-} ]]; then
    printf '%s\n' "$COREPACK_HOME"
  elif [[ -n ${XDG_CACHE_HOME:-} ]]; then
    printf '%s/node/corepack\n' "$XDG_CACHE_HOME"
  elif [[ -n ${LOCALAPPDATA:-} ]]; then
    printf '%s/node/corepack\n' "$LOCALAPPDATA"
  else
    printf '%s/.cache/node/corepack\n' "$HOME"
  fi
}

pnpm_ready() {
  [[ -n "$PNPM_VERSION" ]] || return 1
  command -v corepack >/dev/null 2>&1 || return 1
  # The `pnpm` shim is required everywhere except check-frontend mode: the
  # targets that mode guards run `corepack pnpm`, which resolves the pinned
  # version straight from the Corepack cache, so a host with Corepack installed
  # but never `corepack enable`d runs them fine. Doctor keeps requiring the shim
  # for the bare-`pnpm` targets (fe-launch, dev, run-fe-local).
  if [[ "$MODE" != check-frontend ]]; then
    command -v pnpm >/dev/null 2>&1 || return 1
  fi
  if [[ "$MODE" == check || "$MODE" == check-frontend ]]; then
    local metadata
    for metadata in "$(corepack_home)"/v*/pnpm/"$PNPM_VERSION"/.corepack; do
      [[ -f "$metadata" ]] && return 0
    done
    return 1
  fi
  COREPACK_ENABLE_DOWNLOAD_PROMPT=0 launcher_probe "$FE_DIR" pnpm pnpm --version || return 1
  [[ "$PROBE_OUTPUT" == "$PNPM_VERSION" ]]
}

# CMake builds whisper.cpp for intentd's local voice transcription.
native_build_deps_ready() {
  command -v pkg-config >/dev/null 2>&1 && pkg-config --exists openssl &&
    command -v cmake >/dev/null 2>&1
}

gh_version() {
  command -v gh >/dev/null 2>&1 || return 1
  local line
  line=$(gh --version 2>/dev/null | head -n 1)
  [[ "$line" =~ ^gh\ version\ ([0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?) ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

version_ge() {
  local IFS=.
  local -a have want
  read -r -a have <<<"$1"
  read -r -a want <<<"$2"
  local i
  for i in 0 1 2; do
    if (( 10#${have[i]:-0} > 10#${want[i]:-0} )); then return 0; fi
    if (( 10#${have[i]:-0} < 10#${want[i]:-0} )); then return 1; fi
  done
  return 0
}

gh_ready() {
  local version base
  version=$(gh_version) || return 1
  base=${version%%-*}
  version_ge "$base" "$GH_MIN_VERSION" || return 1
  # A prerelease sorts below its stable release: 2.94.0-rc.1 is still short of 2.94.0.
  [[ "$version" == "$base" || "$base" != "$GH_MIN_VERSION" ]]
}

nextest_version() {
  command -v cargo >/dev/null 2>&1 || return 1
  local output line
  output=$(cargo nextest --version 2>/dev/null) || return 1
  line=${output%%$'\n'*}
  [[ "$line" =~ ^cargo-nextest[[:space:]]([0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?)([[:space:]]|$) ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

nextest_ready() {
  local version base
  version=$(nextest_version) || return 1
  base=${version%%-*}
  version_ge "$base" "$NEXTEST_MIN_VERSION" || return 1
  # The minimum prerelease is not the supported stable release.
  [[ "$version" == "$base" || "$base" != "$NEXTEST_MIN_VERSION" ]]
}

# Probed through cargo like nextest, so a stale binary that no longer runs
# counts as absent. Releases print `Version: X.Y.Z`; a `cargo-shear X.Y.Z`
# banner is accepted too.
cargo_shear_version() {
  command -v cargo >/dev/null 2>&1 || return 1
  local output line
  output=$(cargo shear --version 2>/dev/null) || return 1
  line=${output%%$'\n'*}
  [[ "$line" =~ ^(Version:|cargo-shear)[[:space:]]+([0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?)([[:space:]]|$) ]] || return 1
  printf '%s\n' "${BASH_REMATCH[2]}"
}

cargo_shear_ready() {
  local version base
  version=$(cargo_shear_version) || return 1
  base=${version%%-*}
  version_ge "$base" "$CARGO_SHEAR_MIN_VERSION" || return 1
  # The minimum prerelease is not the supported stable release.
  [[ "$version" == "$base" || "$base" != "$CARGO_SHEAR_MIN_VERSION" ]]
}

report_cargo_shear() {
  local found
  if cargo_shear_ready; then
    ok "cargo-shear: $(cargo_shear_version)"
  elif found=$(cargo_shear_version); then
    missing "cargo-shear >= $CARGO_SHEAR_MIN_VERSION: found $found; make check runs cargo shear --deny-warnings like intentd CI; run make bootstrap-dev-host"
  else
    missing "cargo-shear >= $CARGO_SHEAR_MIN_VERSION: missing or unusable; make check runs cargo shear --deny-warnings like intentd CI; run make bootstrap-dev-host"
  fi
}

# cargo_shear_target: the prebuilt release archive target for this host, or
# failure (bootstrap then compiles it with cargo install).
cargo_shear_target() {
  case "$(uname -s):$(uname -m)" in
    Linux:x86_64|Linux:amd64) echo x86_64-unknown-linux-musl ;;
    Linux:aarch64|Linux:arm64) echo aarch64-unknown-linux-musl ;;
    Darwin:*) echo universal-apple-darwin ;;
    *) return 1 ;;
  esac
}

jq_version() {
  command -v jq >/dev/null 2>&1 || return 1
  local output
  output=$(jq --version 2>/dev/null) || return 1
  printf '%s\n' "${output%%$'\n'*}"
}

# A jq pathname on PATH is not enough: a broken or stale shim passes command -v
# but cannot run, so require jq --version to succeed.
jq_ready() {
  jq_version >/dev/null
}

# The --version output opens with a banner and carries the version on its own
# `version: X.Y.Z` line, so report that line rather than the first one.
shellcheck_version() {
  command -v shellcheck >/dev/null 2>&1 || return 1
  local output line
  output=$(shellcheck --version 2>/dev/null) || return 1
  while IFS= read -r line; do
    case "$line" in
      version:*)
        line=${line#version:}
        printf '%s\n' "${line# }"
        return 0
        ;;
    esac
  done <<<"$output"
  printf '%s\n' "${output%%$'\n'*}"
}

# Like jq_ready: a shellcheck pathname on PATH that cannot run is not ready.
shellcheck_ready() {
  shellcheck_version >/dev/null
}

# make bash3 compiles the pinned Bash 3.2 (scripts/install-ci-bash3.sh) for the
# shell suites' compatibility pass, which needs a C compiler, make and a yacc
# (bison). Stock macOS /bin/bash is already 3.2, so make bash3 builds nothing
# there and the tools are not needed.
bash3_build_tools_needed() {
  [[ "$(uname -s)" != Darwin ]]
}

# Prints the missing tools (space separated), or nothing when all are present.
bash3_build_tools_missing() {
  local gaps=""
  command -v gcc >/dev/null 2>&1 || command -v cc >/dev/null 2>&1 || gaps="$gaps gcc"
  command -v make >/dev/null 2>&1 || gaps="$gaps make"
  command -v bison >/dev/null 2>&1 || command -v yacc >/dev/null 2>&1 || gaps="$gaps bison"
  printf '%s\n' "${gaps# }"
}

bash3_build_tools_ready() {
  bash3_build_tools_needed || return 0
  [[ -z "$(bash3_build_tools_missing)" ]]
}

# cloudlands-fe pnpm run electron:headless re-runs itself under xvfb-run on a
# Linux host with no display (packages/cloudlands-fe/scripts/headless-electron.mjs).
# Nothing else needs it, so the doctor row is [optional] and a failed install
# only warns. macOS Electron needs no virtual display.
xvfb_needed() {
  [[ "$(uname -s)" == Linux ]]
}

xvfb_ready() {
  xvfb_needed || return 0
  command -v xvfb-run >/dev/null 2>&1
}

# Prints the package-manager command that provides xvfb-run on this host, or
# fails when bootstrap has no simple install for it.
xvfb_install_command() {
  if command -v apt-get >/dev/null 2>&1; then
    echo "apt-get install -y xvfb"
  elif command -v dnf >/dev/null 2>&1; then
    echo "dnf install -y xorg-x11-server-Xvfb"
  elif command -v yum >/dev/null 2>&1; then
    echo "yum install -y xorg-x11-server-Xvfb"
  else
    return 1
  fi
}

# Bootstrap can close the gap only with a known package manager.
xvfb_installable_gap() {
  ! xvfb_ready && xvfb_install_command >/dev/null
}

# The first line of actionlint --version is the version: bare for release
# archives, v-prefixed for a `go install ...@vX.Y.Z` build.
actionlint_version() {
  command -v actionlint >/dev/null 2>&1 || return 1
  local output
  output=$(actionlint --version 2>/dev/null) || return 1
  output=${output%%$'\n'*}
  output=${output#v}
  [[ -n "$output" ]] || return 1
  printf '%s\n' "$output"
}

# Exact pin, so a local run matches the cloudlands-fe CI result.
actionlint_ready() {
  [[ "$(actionlint_version)" == "$ACTIONLINT_VERSION" ]]
}

# actionlint_platform: the release archive suffix for this host, or failure.
actionlint_platform() {
  case "$(uname -s):$(uname -m)" in
    Linux:x86_64|Linux:amd64) echo linux_amd64 ;;
    Linux:aarch64|Linux:arm64) echo linux_arm64 ;;
    Darwin:x86_64) echo darwin_amd64 ;;
    Darwin:arm64) echo darwin_arm64 ;;
    *) return 1 ;;
  esac
}

actionlint_sha256() {
  case "$1" in
    linux_amd64) echo 8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8 ;;
    linux_arm64) echo 325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6 ;;
    darwin_amd64) echo 5b44c3bc2255115c9b69e30efc0fecdf498fdb63c5d58e17084fd5f16324c644 ;;
    darwin_arm64) echo aba9ced2dee8d27fecca3dc7feb1a7f9a52caefa1eb46f3271ea66b6e0e6953f ;;
    *) return 1 ;;
  esac
}

# sha256_of FILE: the hex digest with sha256sum (Linux) or shasum (macOS).
sha256_of() {
  local output
  if command -v sha256sum >/dev/null 2>&1; then
    output=$(sha256sum "$1") || return 1
  elif command -v shasum >/dev/null 2>&1; then
    output=$(shasum -a 256 "$1") || return 1
  else
    return 1
  fi
  printf '%s\n' "${output%% *}"
}

# Probed through cargo like the nextest check (not command -v), so a stale
# cargo-llvm-cov binary that no longer runs counts as absent.
llvm_cov_version() {
  command -v cargo >/dev/null 2>&1 || return 1
  local output
  output=$(cargo llvm-cov --version 2>/dev/null) || return 1
  [[ -n "$output" ]] || return 1
  printf '%s\n' "${output%%$'\n'*}"
}

llvm_cov_ready() {
  llvm_cov_version >/dev/null
}

# The coverage scripts run inside packages/intentd, so the component must be on
# the pinned toolchain; without a readable pin the active toolchain is checked.
llvm_tools_ready() {
  command -v rustup >/dev/null 2>&1 || return 1
  if [[ -n "$TOOLCHAIN" ]]; then
    toolchain_installed || return 1
    rustup component list --toolchain "$TOOLCHAIN" --installed 2>/dev/null | grep -q '^llvm-tools'
  else
    rustup component list --installed 2>/dev/null | grep -q '^llvm-tools'
  fi
}

coverage_tooling_ready() {
  llvm_cov_ready && llvm_tools_ready
}

# Printed remediations target the toolchain llvm_tools_ready probed: with a
# readable pin the component goes on that toolchain (the rustup default may
# differ), otherwise the unqualified command installs into the active one.
llvm_tools_install_command() {
  if [[ -n "$TOOLCHAIN" ]]; then
    printf 'rustup component add llvm-tools-preview --toolchain %s\n' "$TOOLCHAIN"
  else
    printf 'rustup component add llvm-tools-preview\n'
  fi
}

llvm_cov_install_command() {
  printf 'cargo install cargo-llvm-cov --locked && %s\n' "$(llvm_tools_install_command)"
}

installable_gap_exists() {
  required_submodules_ready || return 0
  load_versions
  command -v rustup >/dev/null 2>&1 || return 0
  command -v cargo >/dev/null 2>&1 || return 0
  python_ready || return 0
  native_build_deps_ready || return 0
  rust_toolchain_ready || return 0
  active_toolchain_ready || return 0
  nextest_ready || return 0
  cargo_shear_ready || return 0
  node_ready || return 0
  command -v corepack >/dev/null 2>&1 || return 0
  pnpm_ready || return 0
  frontend_dependencies_ready || return 0
  gh_ready || return 0
  jq_ready || return 0
  shellcheck_ready || return 0
  bash3_build_tools_ready || return 0
  # Without a pinned archive for this host bootstrap cannot close the gap.
  if actionlint_platform >/dev/null; then
    actionlint_ready || return 0
  fi
  if [[ "$WITH_COVERAGE" == 1 ]]; then
    coverage_tooling_ready || return 0
  fi
  xvfb_installable_gap && return 0
  nats_server_installable_gap && return 0
  return 1
}

# Optional row: never counts toward FAILURES, so doctorOk is unaffected.
report_coverage_tooling() {
  local version
  if version=$(llvm_cov_version); then
    if llvm_tools_ready; then
      optional "cargo-llvm-cov: $version with llvm-tools-preview (make coverage-e2e / coverage-all)"
    else
      optional "cargo-llvm-cov: $version, but llvm-tools-preview is missing; run $(llvm_tools_install_command)"
    fi
  else
    optional "cargo-llvm-cov: not installed (only make coverage-e2e / coverage-all need it); run BOOTSTRAP_COVERAGE=1 make bootstrap-dev-host, or $(llvm_cov_install_command)"
  fi
}

# Reports the Corepack and frontend-package-manager state shared by check_all
# (doctor) and check_frontend (the dev/sandbox preflight), so the two modes have
# a single wording source; scripts/dev-sandbox.test.sh guards them against
# drift. With a non-empty $1 the [ok] lines are suppressed: the preflight is
# silent when the toolchain is ready.
report_frontend_toolchain() {
  local quiet=${1:-}

  if ! command -v corepack >/dev/null 2>&1; then
    missing "Corepack: required to select the frontend pnpm version"
  elif launcher_probe "$ROOT_DIR" corepack corepack --version; then
    [[ -n "$quiet" ]] || ok "Corepack: $PROBE_OUTPUT"
  else
    missing "Corepack: $PROBE_ERROR"
  fi

  if [[ -z "$PACKAGE_MANAGER" ]]; then
    missing "frontend packageManager: cannot read packages/cloudlands-fe/package.json"
  elif pnpm_ready; then
    [[ -n "$quiet" ]] || ok "frontend package manager: $PACKAGE_MANAGER via Corepack"
  else
    missing "frontend package manager: expected $PACKAGE_MANAGER via Corepack"
  fi
}

# Preflight for the targets that shell out to `corepack pnpm` (dev-ui,
# dev-sandbox-ui|app|stack). It reports the same lines check_all prints for
# Corepack and the pinned package manager, never invokes the pnpm shim, and
# never populates the Corepack cache. node_modules is deliberately not checked:
# the targets install it themselves.
check_frontend() {
  FAILURES=0
  load_versions

  report_frontend_toolchain quiet

  [[ "$FAILURES" -eq 0 ]] && return 0
  echo "run: make bootstrap-dev-host"
  return 1
}

# The make check preflight: silent when cargo-shear is ready, otherwise the
# doctor row on stderr.
check_cargo_shear() {
  cargo_shear_ready && return 0
  report_cargo_shear >&2
  return 1
}

check_all() {
  FAILURES=0
  load_versions

  echo "Intent development host doctor"
  echo "Repository: $ROOT_DIR"
  echo

  if required_submodules_ready; then
    ok "git submodules: intentd and cloudlands-fe initialized"
  else
    missing "git submodules: initialize intentd and cloudlands-fe"
  fi

  if [[ -n "$TOOLCHAIN" ]]; then
    ok "Rust pin: $TOOLCHAIN (rustfmt, clippy)"
  else
    missing "Rust pin: cannot read packages/intentd/rust-toolchain.toml"
  fi

  if command -v rustup >/dev/null 2>&1; then
    ok "rustup: $(rustup --version 2>/dev/null | head -n 1)"
  else
    missing "rustup: required to install the pinned Rust toolchain"
  fi

  if command -v cargo >/dev/null 2>&1; then
    ok "cargo: $(cargo --version 2>/dev/null)"
  else
    missing "cargo: installed with rustup"
  fi
  report_shadowing_cargo

  if python_ready; then
    ok "Python: $(python3 --version 2>&1)"
    # One allocation, immediately closed: detect an already exhausted host
    # without changing sysctls or claiming headroom for a parallel test suite.
    if ! python3 "$SCRIPT_DIR/check_watch_capacity.py" 2>&1; then
      FAILURES=$((FAILURES + 1))
    fi
  else
    local python_found
    if python_found=$(python_version); then
      missing "Python 3.9+: found Python $python_found; install a newer python3 and put it on PATH"
    else
      missing "Python 3.9+: required for workspace status; install a newer python3 and put it on PATH"
    fi
  fi

  if native_build_deps_ready; then
    ok "pkg-config + OpenSSL development headers + CMake"
  else
    missing "pkg-config + OpenSSL development headers + CMake: Debian/Ubuntu run sudo apt-get install -y libssl-dev pkg-config cmake; macOS run brew install cmake"
  fi

  if rust_toolchain_ready; then
    ok "Rust toolchain: $TOOLCHAIN with rustfmt and clippy"
  elif [[ -n "$TOOLCHAIN" ]]; then
    missing "Rust toolchain: $TOOLCHAIN with rustfmt and clippy"
  fi

  if active_toolchain_ready; then
    ok "active Rust toolchain: $TOOLCHAIN"
  elif [[ -n "$TOOLCHAIN" ]]; then
    missing "active Rust toolchain: expected $TOOLCHAIN at the repository root"
  fi

  local nextest_found
  if nextest_ready; then
    ok "cargo-nextest: cargo-nextest $(nextest_version)"
  elif nextest_found=$(nextest_version); then
    missing "cargo-nextest >= $NEXTEST_MIN_VERSION: found $nextest_found; required for resumable test filters; run make bootstrap-dev-host"
  else
    missing "cargo-nextest >= $NEXTEST_MIN_VERSION: missing or unusable; required for resumable test filters; run make bootstrap-dev-host"
  fi
  report_cargo_shear
  report_coverage_tooling

  local node_found
  if node_ready; then
    ok "Node: v$(node_version) (supported: $NODE_REQUIREMENT)"
  elif node_found=$(node_version); then
    missing "Node: v$node_found is unsupported; the frontend native build (node-gyp 13) needs Node $NODE_REQUIREMENT"
  else
    missing "Node: $NODE_REQUIREMENT is required (node-gyp 13 builds the frontend native modules)"
  fi

  report_frontend_toolchain

  if [[ ! -d "$FE_DIR/node_modules" ]]; then
    missing "frontend dependencies: run corepack pnpm install --frozen-lockfile in packages/cloudlands-fe"
  elif ! node_pty_binary >/dev/null; then
    missing "frontend dependencies: node-pty has no pty.node for $(host_platform)-$(host_arch) under packages/cloudlands-fe/node_modules (interrupted or script-less install); run corepack pnpm install --frozen-lockfile, then corepack pnpm rebuild node-pty if it is still missing"
  elif node_pty_loadable; then
    ok "frontend dependencies: packages/cloudlands-fe/node_modules with node-pty loadable on $(host_platform)-$(host_arch)"
  else
    missing "frontend dependencies: $PROBE_ERROR under packages/cloudlands-fe/node_modules (built for another platform or corrupted); run corepack pnpm rebuild node-pty in packages/cloudlands-fe"
  fi

  local gh_found
  if ! command -v gh >/dev/null 2>&1; then
    missing "GitHub CLI: gh >= $GH_MIN_VERSION is required (gh pr edit, gh issue create --type); run make bootstrap-dev-host"
  elif ! gh_ready; then
    gh_found=$(gh_version || echo unknown)
    missing "GitHub CLI: gh $gh_found is below the required $GH_MIN_VERSION; run make bootstrap-dev-host (apt via https://cli.github.com/packages, dnf via gh-cli repo, or brew upgrade gh)"
  else
    gh_found=$(gh_version)
    ok "GitHub CLI: gh $gh_found (>= $GH_MIN_VERSION)"
    # Status already runs the shared classifier and reports its result. Avoid
    # spending the same quota twice when it invokes this doctor as a child.
    if [[ ${DEV_STATUS_SKIP_GITHUB:-0} != 1 ]]; then
      local github_detail
      if command -v python3 >/dev/null 2>&1 && github_detail=$(bash "$SCRIPT_DIR/github-readiness.sh" --human 2>/dev/null); then
        optional "GitHub CLI: $github_detail"
      else
        optional "GitHub CLI: readiness unavailable"
      fi
    fi
  fi

  if ! command -v jq >/dev/null 2>&1; then
    missing "jq: required by the release-notifier test suites (intentd scripts/test-notify-fixed-issues.sh via make test, cloudlands-fe pnpm test:unit); run make bootstrap-dev-host"
  elif ! jq_ready; then
    missing "jq: $(command -v jq) is on PATH but jq --version fails; reinstall it (run make bootstrap-dev-host)"
  else
    ok "jq: $(jq_version)"
  fi

  if ! command -v shellcheck >/dev/null 2>&1; then
    missing "shellcheck: required by make lint-shell; run make bootstrap-dev-host"
  elif ! shellcheck_ready; then
    missing "shellcheck: $(command -v shellcheck) is on PATH but shellcheck --version fails; reinstall it (run make bootstrap-dev-host)"
  else
    ok "shellcheck: $(shellcheck_version)"
  fi

  if ! bash3_build_tools_needed; then
    ok "Bash 3.2 build tools: not needed (stock /bin/bash is already Bash 3.2)"
  elif bash3_build_tools_ready; then
    ok "Bash 3.2 build tools: C compiler, make, bison"
  else
    missing "Bash 3.2 build tools: $(bash3_build_tools_missing) not found; required by make bash3 (the shell suites' 3.2 pass); run make bootstrap-dev-host"
  fi

  local actionlint_found
  if ! command -v actionlint >/dev/null 2>&1; then
    missing "actionlint $ACTIONLINT_VERSION: required by cloudlands-fe pnpm run lint:workflows; run make bootstrap-dev-host"
  elif ! actionlint_found=$(actionlint_version); then
    missing "actionlint: $(command -v actionlint) is on PATH but actionlint --version fails; reinstall it (run make bootstrap-dev-host)"
  elif [[ "$actionlint_found" != "$ACTIONLINT_VERSION" ]]; then
    missing "actionlint: found $actionlint_found; cloudlands-fe pins $ACTIONLINT_VERSION; run make bootstrap-dev-host"
  else
    ok "actionlint: $actionlint_found"
  fi

  if [[ "$(uname -s)" == Linux ]]; then
    if ! command -v bwrap >/dev/null 2>&1; then
      optional "bubblewrap: not installed, so make test keeps provider CLIs visible, unlike CI; Debian/Ubuntu: sudo apt-get install bubblewrap"
    # Same probe as the Makefile HERMETIC default (HERMETIC_PROBE).
    elif bwrap --dev-bind / / --tmpfs /tmp --unshare-pid --proc /proc --die-with-parent true >/dev/null 2>&1; then
      optional "bubblewrap: installed (make test hides provider CLIs like CI by default; HERMETIC=0 opts out)"
    else
      optional "bubblewrap: $(command -v bwrap) cannot create a sandbox (unprivileged user namespaces blocked?), so make test keeps provider CLIs visible, unlike CI"
    fi
  fi
  report_nats_server
  if xvfb_needed; then
    if xvfb_ready; then
      optional "xvfb-run: installed (cloudlands-fe pnpm run electron:headless uses it when the host has no display)"
    else
      optional "xvfb-run: not installed (only cloudlands-fe pnpm run electron:headless needs it, on a host with no display); run make bootstrap-dev-host, or Debian/Ubuntu: sudo apt-get install -y xvfb"
    fi
  fi
  if command -v sccache >/dev/null 2>&1; then
    optional "sccache: installed"
  else
    optional "sccache: not installed (build cache only)"
  fi
  if command -v playwright-cli >/dev/null 2>&1; then
    optional "playwright-cli: installed, but not needed on a remote host; screenshots go through the client's embedded browser"
  else
    optional "playwright-cli: not needed on a remote host; screenshots go through the client's embedded browser"
  fi

  echo
  if [[ "$FAILURES" -eq 0 ]]; then
    echo "Doctor passed: this host is ready for intentd + cloudlands-fe development."
    return 0
  fi
  echo "Doctor found $FAILURES required gap(s)."
  return 1
}

as_root() {
  if [[ $(id -u) -eq 0 ]]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "ERROR: installing system packages requires root privileges; sudo is unavailable" >&2
    return 1
  fi
}

install_python() {
  if python_ready; then
    echo "[skip] Python 3.9+ already installed"
    return
  fi

  echo "[install] Python 3.9+"
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || { echo "ERROR: Homebrew is required to install Python on macOS" >&2; exit 1; }
      brew install python || exit 1
      ;;
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        as_root apt-get install -y python3 || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        as_root dnf install -y python3 || exit 1
      elif command -v yum >/dev/null 2>&1; then
        as_root yum install -y python3 || exit 1
      else
        echo "ERROR: unsupported Linux package manager; install Python 3 and re-run" >&2
        exit 1
      fi
      ;;
    *) echo "ERROR: only Linux and macOS are supported" >&2; exit 1 ;;
  esac
  hash -r
}

install_native_build_dependencies() {
  if native_build_deps_ready; then
    echo "[skip] pkg-config, OpenSSL development headers and CMake already installed"
    return
  fi
  if [[ $(uname -s) == Linux ]] && command -v apt-get >/dev/null 2>&1; then
    # build-essential supplies make and a C/C++ toolchain: node-gyp needs them
    # to build node-pty, and cargo needs cc as its linker. CMake builds
    # whisper.cpp.
    echo "[install] pkg-config, OpenSSL development headers, CMake and build-essential"
    as_root apt-get install -y libssl-dev pkg-config cmake build-essential || exit 1
    return
  fi
  if [[ $(uname -s) == Darwin ]] && command -v brew >/dev/null 2>&1 && ! command -v cmake >/dev/null 2>&1; then
    echo "[install] CMake"
    brew install cmake || exit 1
    native_build_deps_ready && return
  fi
  echo "[manual] install pkg-config, OpenSSL development headers and CMake for your platform, then re-run make doctor"
}

install_submodules() {
  if required_submodules_ready; then
    echo "[skip] git submodules already initialized"
    return
  fi
  echo "[install] initializing intentd and cloudlands-fe submodules"
  git -C "$ROOT_DIR" submodule update --init --recursive packages/intentd packages/cloudlands-fe || exit 1
}

# Bounded retries for the Rust downloads: a brief static.rust-lang.org blip
# otherwise fails the whole bootstrap (and the bootstrap-install queue job).
retry_download() {
  bash "$SCRIPT_DIR/retry.sh" -- "$@"
}

install_rust() {
  if ! command -v rustup >/dev/null 2>&1; then
    command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install rustup" >&2; exit 1; }
    echo "[install] rustup and Rust $TOOLCHAIN"
    TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/rustup-init.XXXXXX") || exit 1
    retry_download curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o "$TEMP_FILE" || exit 1
    retry_download sh "$TEMP_FILE" -y --profile minimal --default-toolchain "$TOOLCHAIN" --component rustfmt --component clippy || exit 1
    rm -f -- "$TEMP_FILE"
    TEMP_FILE=""
    hash -r
  fi

  if ! rust_toolchain_ready; then
    echo "[install] Rust $TOOLCHAIN with rustfmt and clippy"
    retry_download rustup toolchain install "$TOOLCHAIN" --profile minimal --component rustfmt --component clippy || exit 1
  else
    echo "[skip] Rust $TOOLCHAIN with rustfmt and clippy already installed"
  fi

  if ! active_toolchain_ready; then
    echo "[install] setting default Rust toolchain to $TOOLCHAIN"
    rustup default "$TOOLCHAIN" || exit 1
  else
    echo "[skip] Rust $TOOLCHAIN already active"
  fi

  if nextest_ready; then
    echo "[skip] cargo-nextest $(nextest_version) already installed (minimum $NEXTEST_MIN_VERSION)"
  else
    command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install cargo-nextest" >&2; exit 1; }
    echo "[install] cargo-nextest >= $NEXTEST_MIN_VERSION from its official prebuilt archive"
    case "$(uname -s):$(uname -m)" in
      Linux:x86_64) nextest_platform=linux ;;
      Linux:aarch64|Linux:arm64) nextest_platform=linux-arm ;;
      Darwin:*) nextest_platform=mac ;;
      *) echo "ERROR: no cargo-nextest prebuilt archive for $(uname -s) $(uname -m)" >&2; exit 1 ;;
    esac
    TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/cargo-nextest.XXXXXX") || exit 1
    curl -LsSf "https://get.nexte.st/0.9/$nextest_platform" -o "$TEMP_FILE" || exit 1
    mkdir -p "$CARGO_HOME/bin" || exit 1
    tar -xzf "$TEMP_FILE" -C "$CARGO_HOME/bin" || exit 1
    rm -f -- "$TEMP_FILE"
    TEMP_FILE=""
    hash -r
    nextest_ready || { echo "ERROR: cargo-nextest >= $NEXTEST_MIN_VERSION is still unavailable after installation; check Cargo's PATH or run cargo install cargo-nextest --locked" >&2; exit 1; }
  fi
}

install_cargo_shear() {
  if cargo_shear_ready; then
    echo "[skip] cargo-shear $(cargo_shear_version) already installed (minimum $CARGO_SHEAR_MIN_VERSION)"
    return
  fi
  local target
  if target=$(cargo_shear_target); then
    command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install cargo-shear" >&2; exit 1; }
    echo "[install] cargo-shear (latest release, as intentd CI installs) from its prebuilt $target archive"
    TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/cargo-shear.XXXXXX") || exit 1
    retry_download curl --proto '=https' --tlsv1.2 -LsSf "$CARGO_SHEAR_RELEASE_URL/cargo-shear-$target.tar.gz" -o "$TEMP_FILE" || exit 1
    mkdir -p "$CARGO_HOME/bin" || exit 1
    tar -xzf "$TEMP_FILE" -C "$CARGO_HOME/bin" cargo-shear || exit 1
    rm -f -- "$TEMP_FILE"
    TEMP_FILE=""
  else
    echo "[install] cargo-shear (no prebuilt archive for $(uname -s) $(uname -m); cargo install compiles it from source)"
    cargo install cargo-shear --locked || exit 1
  fi
  hash -r
  cargo_shear_ready || { echo "ERROR: cargo-shear >= $CARGO_SHEAR_MIN_VERSION is still unavailable after installation; check Cargo's PATH or run cargo install cargo-shear --locked" >&2; exit 1; }
}

# Opt-in (--coverage / BOOTSTRAP_COVERAGE=1): a default bootstrap never
# mentions coverage tooling, so an otherwise-complete host still reports
# "nothing to do".
install_coverage_tooling() {
  [[ "$WITH_COVERAGE" == 1 ]] || return 0

  if coverage_tooling_ready; then
    echo "[skip] $(llvm_cov_version) with llvm-tools-preview already installed"
    return
  fi

  if ! llvm_cov_ready; then
    echo "[install] cargo-llvm-cov (cargo install compiles it from source)"
    cargo install cargo-llvm-cov --locked || exit 1
    hash -r
  else
    echo "[skip] $(llvm_cov_version) already installed"
  fi

  if ! llvm_tools_ready; then
    echo "[install] llvm-tools-preview component for Rust $TOOLCHAIN"
    retry_download rustup component add --toolchain "$TOOLCHAIN" llvm-tools-preview || exit 1
  else
    echo "[skip] llvm-tools-preview already installed"
  fi
}

install_node() {
  if node_ready; then
    echo "[skip] Node v$(node_version) is supported ($NODE_REQUIREMENT)"
    return
  fi

  echo "[install] Node $NODE_INSTALL_MAJOR (supported: $NODE_REQUIREMENT)"
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || { echo "ERROR: Homebrew is required to install Node on macOS" >&2; exit 1; }
      brew install node || exit 1
      ;;
    Linux)
      command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install Node" >&2; exit 1; }
      TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/nodesource.XXXXXX") || exit 1
      if command -v apt-get >/dev/null 2>&1; then
        curl -fsSL "https://deb.nodesource.com/setup_$NODE_INSTALL_MAJOR.x" -o "$TEMP_FILE" || exit 1
        as_root bash "$TEMP_FILE" || exit 1
        as_root apt-get install -y nodejs || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        curl -fsSL "https://rpm.nodesource.com/setup_$NODE_INSTALL_MAJOR.x" -o "$TEMP_FILE" || exit 1
        as_root bash "$TEMP_FILE" || exit 1
        as_root dnf install -y nodejs || exit 1
      elif command -v yum >/dev/null 2>&1; then
        curl -fsSL "https://rpm.nodesource.com/setup_$NODE_INSTALL_MAJOR.x" -o "$TEMP_FILE" || exit 1
        as_root bash "$TEMP_FILE" || exit 1
        as_root yum install -y nodejs || exit 1
      else
        echo "ERROR: unsupported Linux package manager; install Node $NODE_REQUIREMENT and re-run" >&2
        exit 1
      fi
      rm -f -- "$TEMP_FILE"
      TEMP_FILE=""
      hash -r
      ;;
    *) echo "ERROR: only Linux and macOS are supported" >&2; exit 1 ;;
  esac
}

install_gh() {
  if gh_ready; then
    echo "[skip] GitHub CLI $(gh_version) satisfies >= $GH_MIN_VERSION"
    return
  fi

  echo "[install] GitHub CLI >= $GH_MIN_VERSION"
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || { echo "ERROR: Homebrew is required to install the GitHub CLI on macOS; see $GH_INSTALL_URL" >&2; exit 1; }
      # A gh on PATH may come from Nix, MacPorts, or a manual install; only the formula can be upgraded.
      if brew list --versions gh >/dev/null 2>&1; then
        brew upgrade gh || exit 1
      else
        brew install gh || exit 1
      fi
      ;;
    Linux)
      command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install the GitHub CLI" >&2; exit 1; }
      if command -v apt-get >/dev/null 2>&1; then
        TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/githubcli-archive-keyring.XXXXXX") || exit 1
        curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o "$TEMP_FILE" || exit 1
        as_root install -D -m 0644 "$TEMP_FILE" /usr/share/keyrings/githubcli-archive-keyring.gpg || exit 1
        printf 'deb [arch=%s signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main\n' \
          "$(dpkg --print-architecture)" | as_root tee /etc/apt/sources.list.d/github-cli.list >/dev/null || exit 1
        as_root apt-get update || exit 1
        as_root apt-get install -y gh || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/gh-cli.repo.XXXXXX") || exit 1
        curl -fsSL https://cli.github.com/packages/rpm/gh-cli.repo -o "$TEMP_FILE" || exit 1
        as_root install -D -m 0644 "$TEMP_FILE" /etc/yum.repos.d/gh-cli.repo || exit 1
        if rpm -q gh >/dev/null 2>&1; then
          as_root dnf update -y gh --repo gh-cli || exit 1
        else
          as_root dnf install -y gh --repo gh-cli || exit 1
        fi
      else
        echo "ERROR: unsupported Linux package manager; install gh >= $GH_MIN_VERSION from $GH_INSTALL_URL and re-run" >&2
        exit 1
      fi
      rm -f -- "$TEMP_FILE"
      TEMP_FILE=""
      ;;
    *) echo "ERROR: only Linux and macOS are supported; install gh >= $GH_MIN_VERSION from $GH_INSTALL_URL" >&2; exit 1 ;;
  esac
  hash -r
  gh_ready && return

  local gh_path gh_found
  gh_path=$(command -v gh || echo "no gh on PATH")
  gh_found=$(gh_version || echo unknown)
  echo "ERROR: gh $gh_found ($gh_path) is still below $GH_MIN_VERSION after install." >&2
  echo "       A gh not installed by the package manager sits earlier on PATH and shadows the new one; remove it or move the package-manager gh ahead of it on PATH, then re-run. See $GH_INSTALL_URL" >&2
  exit 1
}

install_jq() {
  if jq_ready; then
    echo "[skip] jq $(jq_version) already installed"
    return
  fi

  echo "[install] jq"
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || { echo "ERROR: Homebrew is required to install jq on macOS; see $JQ_INSTALL_URL" >&2; exit 1; }
      brew install jq || exit 1
      ;;
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        as_root apt-get install -y jq || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        as_root dnf install -y jq || exit 1
      elif command -v yum >/dev/null 2>&1; then
        as_root yum install -y jq || exit 1
      else
        echo "ERROR: unsupported Linux package manager; install jq from $JQ_INSTALL_URL and re-run" >&2
        exit 1
      fi
      ;;
    *) echo "ERROR: only Linux and macOS are supported; install jq from $JQ_INSTALL_URL" >&2; exit 1 ;;
  esac
  hash -r
}

install_shellcheck() {
  if shellcheck_ready; then
    echo "[skip] shellcheck $(shellcheck_version) already installed"
    return
  fi

  echo "[install] shellcheck"
  case "$(uname -s)" in
    Darwin)
      command -v brew >/dev/null 2>&1 || { echo "ERROR: Homebrew is required to install shellcheck on macOS; see $SHELLCHECK_INSTALL_URL" >&2; exit 1; }
      brew install shellcheck || exit 1
      ;;
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        as_root apt-get install -y shellcheck || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        as_root dnf install -y ShellCheck || exit 1
      elif command -v yum >/dev/null 2>&1; then
        as_root yum install -y ShellCheck || exit 1
      else
        echo "ERROR: unsupported Linux package manager; install shellcheck from $SHELLCHECK_INSTALL_URL and re-run" >&2
        exit 1
      fi
      ;;
    *) echo "ERROR: only Linux and macOS are supported; install shellcheck from $SHELLCHECK_INSTALL_URL" >&2; exit 1 ;;
  esac
  hash -r
}

# Installs the tools make bash3 needs to compile Bash 3.2 (see
# bash3_build_tools_ready); macOS needs none.
install_bash3_build_tools() {
  if ! bash3_build_tools_needed; then
    echo "[skip] Bash 3.2 build tools: stock /bin/bash is already Bash 3.2"
    return
  fi
  if bash3_build_tools_ready; then
    echo "[skip] Bash 3.2 build tools (C compiler, make, bison) already installed"
    return
  fi

  echo "[install] Bash 3.2 build tools for make bash3 (missing: $(bash3_build_tools_missing))"
  case "$(uname -s)" in
    Linux)
      if command -v apt-get >/dev/null 2>&1; then
        as_root apt-get install -y build-essential bison || exit 1
      elif command -v dnf >/dev/null 2>&1; then
        as_root dnf install -y gcc make bison || exit 1
      elif command -v yum >/dev/null 2>&1; then
        as_root yum install -y gcc make bison || exit 1
      else
        echo "ERROR: unsupported Linux package manager; install a C compiler, make and bison, then re-run" >&2
        exit 1
      fi
      ;;
    *) echo "ERROR: only Linux and macOS are supported; install a C compiler, make and bison, then re-run" >&2; exit 1 ;;
  esac
  hash -r
  bash3_build_tools_ready || {
    echo "ERROR: Bash 3.2 build tools still missing after install: $(bash3_build_tools_missing)" >&2
    exit 1
  }
}

# Optional: an unsupported package manager or a failed install warns and lets
# bootstrap continue, since only pnpm run electron:headless needs xvfb-run.
install_xvfb() {
  if ! xvfb_needed; then
    echo "[skip] xvfb-run: not needed outside Linux"
    return
  fi
  if xvfb_ready; then
    echo "[skip] xvfb-run already installed"
    return
  fi

  local install_command
  if ! install_command=$(xvfb_install_command); then
    echo "[warn] xvfb-run: unsupported Linux package manager; install the package that provides xvfb-run for cloudlands-fe pnpm run electron:headless"
    return
  fi
  local -a install_args
  read -r -a install_args <<<"$install_command"
  echo "[install] xvfb-run for cloudlands-fe pnpm run electron:headless"
  if ! as_root "${install_args[@]}"; then
    echo "[warn] xvfb-run: '$install_command' failed; pnpm run electron:headless needs it on a host with no display"
    return
  fi
  hash -r
  xvfb_ready || echo "[warn] xvfb-run: still not on PATH after '$install_command'"
}

# intentd owns the nats-server pin and checksums (scripts/install-nats-server.py,
# which its CI uses too); an intentd checkout without it reports nothing.
nats_installer() {
  local installer="$INTENTD_DIR/scripts/install-nats-server.py"
  [[ -f "$installer" ]] && command -v python3 >/dev/null 2>&1 || return 1
  printf '%s\n' "$installer"
}

# Optional, but worth a bootstrap run: missing, with an installer and a release
# archive for this host (the same platforms as actionlint's).
nats_server_installable_gap() {
  local installer
  installer=$(nats_installer) || return 1
  actionlint_platform >/dev/null || return 1
  ! python3 -I -B "$installer" --check --dir "$CARGO_HOME/bin" >/dev/null 2>&1
}

# Optional: the NATS fixture tests skip without it locally; intentd CI requires it.
report_nats_server() {
  local installer version
  installer=$(nats_installer) || return 0
  version=$(python3 -I -B "$installer" --print-version 2>/dev/null) || version=pinned
  if python3 -I -B "$installer" --check --dir "$CARGO_HOME/bin" >/dev/null 2>&1; then
    optional "nats-server: v$version (intentd NATS tests)"
  else
    optional "nats-server: v$version not installed, so intentd's NATS tests skip locally (CI requires them); run make bootstrap-dev-host"
  fi
}

# Best effort: a failed download only leaves the NATS tests skipping.
install_nats_server() {
  local installer
  installer=$(nats_installer) || return 0
  python3 -I -B "$installer" --dir "$CARGO_HOME/bin" \
    || echo "[warn] nats-server: $installer failed; intentd's NATS tests skip until it is installed"
}

# The pinned release binary goes to $CARGO_HOME/bin, which this script already
# puts on PATH; the archive is verified against the pinned checksum first.
install_actionlint() {
  if actionlint_ready; then
    echo "[skip] actionlint $ACTIONLINT_VERSION already installed"
    return
  fi

  local platform expected actual
  if ! platform=$(actionlint_platform); then
    echo "[warn] no actionlint $ACTIONLINT_VERSION release archive for $(uname -s) $(uname -m); build it from $ACTIONLINT_INSTALL_URL"
    return
  fi
  expected=$(actionlint_sha256 "$platform") || exit 1
  command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required to install actionlint" >&2; exit 1; }
  echo "[install] actionlint $ACTIONLINT_VERSION from its release archive"
  TEMP_FILE=$(mktemp "${TMPDIR:-/tmp}/actionlint.XXXXXX") || exit 1
  retry_download curl --proto '=https' --tlsv1.2 -LsSf \
    "https://github.com/rhysd/actionlint/releases/download/v$ACTIONLINT_VERSION/actionlint_${ACTIONLINT_VERSION}_$platform.tar.gz" \
    -o "$TEMP_FILE" || exit 1
  actual=$(sha256_of "$TEMP_FILE") || { echo "ERROR: sha256sum or shasum is required to verify actionlint" >&2; exit 1; }
  if [[ "$actual" != "$expected" ]]; then
    echo "ERROR: actionlint archive SHA-256 mismatch (expected $expected, got $actual)" >&2
    exit 1
  fi
  mkdir -p "$CARGO_HOME/bin" || exit 1
  tar -xzf "$TEMP_FILE" -C "$CARGO_HOME/bin" actionlint || exit 1
  rm -f -- "$TEMP_FILE"
  TEMP_FILE=""
  hash -r
  actionlint_ready || { echo "ERROR: $CARGO_HOME/bin/actionlint does not report version $ACTIONLINT_VERSION after installation (found: $(actionlint_version || echo unrunnable))" >&2; exit 1; }
}

install_frontend() {
  if ! command -v corepack >/dev/null 2>&1; then
    command -v npm >/dev/null 2>&1 || { echo "ERROR: npm is required to install Corepack" >&2; exit 1; }
    echo "[install] Corepack"
    npm install --global corepack || as_root npm install --global corepack || exit 1
    hash -r
  fi
  launcher_probe "$ROOT_DIR" corepack corepack --version || { echo "ERROR: Corepack: $PROBE_ERROR" >&2; exit 1; }

  if pnpm_ready; then
    echo "[skip] $PACKAGE_MANAGER already available via Corepack"
  else
    echo "[install] enabling Corepack and $PACKAGE_MANAGER"
    corepack enable || as_root corepack enable || exit 1
    corepack install --global "$PACKAGE_MANAGER" || exit 1
    hash -r
    pnpm_ready || { echo "ERROR: frontend package manager: expected $PACKAGE_MANAGER via Corepack${PROBE_ERROR:+; $PROBE_ERROR}" >&2; exit 1; }
  fi

  if frontend_dependencies_ready; then
    echo "[skip] frontend dependencies already installed"
  else
    echo "[install] frontend dependencies"
    (cd "$FE_DIR" && corepack pnpm install --frozen-lockfile) || exit 1
    if ! node_pty_loadable; then
      echo "[install] node-pty native module for $(host_platform)-$(host_arch): $PROBE_ERROR"
      (cd "$FE_DIR" && corepack pnpm rebuild node-pty) || exit 1
      node_pty_loadable || { echo "ERROR: frontend dependencies: $PROBE_ERROR after corepack pnpm rebuild node-pty" >&2; exit 1; }
    fi
  fi
}

if [[ "$MODE" == check-frontend ]]; then
  check_frontend
  exit $?
fi

if [[ "$MODE" == check-cargo-shear ]]; then
  check_cargo_shear
  exit $?
fi

if [[ "$MODE" == check ]]; then
  check_all
  exit $?
fi

# make lint-workflows needs only actionlint, so CI installs just that pin
# instead of the whole host. Unlike a full bootstrap, a host without a pinned
# archive is an error here: the caller asked for this one binary.
if [[ "$MODE" == install-actionlint ]]; then
  install_actionlint
  actionlint_ready || { echo "ERROR: actionlint $ACTIONLINT_VERSION is not installed; build it from $ACTIONLINT_INSTALL_URL" >&2; exit 1; }
  exit 0
fi

if ! installable_gap_exists; then
  echo "All installable development dependencies are already present; nothing to do."
  check_all
  exit $?
fi

if [[ "$ASSUME_YES" != 1 ]]; then
  if [[ ! -t 0 ]]; then
    echo "ERROR: bootstrap needs confirmation; re-run with --yes or BOOTSTRAP_YES=1" >&2
    exit 2
  fi
  printf 'Install missing intentd + cloudlands-fe development dependencies? [y/N] '
  read -r reply
  case "$reply" in
    y|Y|yes|YES) ;;
    *) echo "Cancelled."; exit 1 ;;
  esac
fi

install_submodules
load_versions
[[ -n "$TOOLCHAIN" ]] || { echo "ERROR: cannot read Rust toolchain pin" >&2; exit 1; }
[[ -n "$PNPM_VERSION" ]] || { echo "ERROR: expected a pnpm packageManager entry" >&2; exit 1; }
install_python
install_native_build_dependencies
install_rust
install_cargo_shear
install_coverage_tooling
install_node
install_frontend
install_gh
install_jq
install_shellcheck
install_bash3_build_tools
install_actionlint
install_nats_server
install_xvfb

echo
check_all

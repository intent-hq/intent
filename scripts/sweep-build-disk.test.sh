#!/usr/bin/env bash
#
# Hermetic suite for scripts/sweep-build-disk.sh (intent-hq/intent#10489).
# Temp dirs only: a fake build disk mirrors a fake worktree parent. With cargo
# on PATH, an end-to-end case builds a real crate into a symlinked external
# target, deletes the worktree, sweeps, and records the disk state
# (SWEEP_E2E_ARTIFACT=<file> keeps it).

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/sweep-build-disk.sh"
sweep_bash="${SWEEP_BUILD_DISK_TEST_BASH:-$(command -v bash)}"
temp_dir=$(mktemp -d)
trap 'chmod -R u+w "$temp_dir" 2>/dev/null; rm -rf "$temp_dir"' EXIT
output="$temp_dir/sweep.out"

fail() {
  echo "sweep-build-disk test failed: $*" >&2
  if [[ -f "$output" ]]; then
    echo "--- sweep output ---" >&2
    cat "$output" >&2
  fi
  exit 1
}

bash -n "$script" || fail "script does not parse"
grep -q '^sweep-build-disk:' "$repo_root/Makefile" || fail "Makefile has no sweep-build-disk target"

# A path with a space proves quoting end to end.
base="$temp_dir/host space"
builds="$base/builds"
worktrees="$base/workspaces"
outside="$base/outside"
mkdir -p "$builds" "$worktrees" "$outside"
echo keep >"$outside/precious"

old() { find "$1" -exec touch -h -t 202001010000 {} + ; }

# workspace NAME: a live worktree with a repo checkout.
workspace() { mkdir -p "$worktrees/$1/intent/.git"; }
# mirror NAME: build output for <NAME>/intent, aged past the grace period.
mirror() {
  mkdir -p "$builds/$1/intent/packages/intentd/target/debug"
  echo bin >"$builds/$1/intent/packages/intentd/target/debug/intentd"
  old "$builds/$1"
}

sweep() {
  env -u APPLY -u GRACE_HOURS BUILD_ROOT="$builds" WORKTREES="$worktrees" "$@" \
    "$sweep_bash" "$script" >"$output" 2>&1
}

workspace live
mirror live
mirror orphan
# A recreated workspace: same path, mirror untouched for a long time.
workspace recreated
mirror recreated
# Deleted, but its mirror changed recently (an in-progress create).
mirror fresh
touch "$builds/fresh/intent/packages/intentd/target/debug/intentd"
# Shared caches and stray entries next to the mirrors.
mkdir -p "$builds/sccache/a1" && echo c >"$builds/sccache/a1/obj" && old "$builds/sccache"
mkdir -p "$builds/odd/intent" && echo f >"$builds/odd/loose-file" && old "$builds/odd"
ln -s "$outside" "$builds/linked-out"
# An orphan holding a symlink out of the build disk.
mirror escapee
ln -s "$outside" "$builds/escapee/intent/packages/intentd/target/out"
old "$builds/escapee"

# Dry run: lists, totals, removes nothing.
sweep || fail "dry run exited non-zero"
grep -q "would remove $builds/orphan " "$output" || fail "dry run does not list the orphan"
grep -q "would remove $builds/escapee " "$output" || fail "dry run does not list the escapee"
grep -q 'would free about [0-9]* MiB in 2 orphaned mirror(s)' "$output" || fail "dry run has no total"
[[ -d "$builds/orphan" ]] || fail "dry run removed the orphan"

APPLY_OUT=$(sweep APPLY=1 && cat "$output") || fail "apply run exited non-zero"
[[ ! -e "$builds/orphan" ]] || fail "APPLY=1 kept the orphan"
[[ ! -e "$builds/escapee" ]] || fail "APPLY=1 kept the escapee"
[[ -f "$outside/precious" ]] || fail "a symlink out of the build disk was followed"
[[ -f "$builds/live/intent/packages/intentd/target/debug/intentd" ]] || fail "a live mirror was removed"
[[ -f "$builds/recreated/intent/packages/intentd/target/debug/intentd" ]] || fail "a recreated workspace's mirror was removed"
[[ -f "$builds/fresh/intent/packages/intentd/target/debug/intentd" ]] || fail "a mirror inside the grace period was removed"
[[ -f "$builds/sccache/a1/obj" ]] || fail "a shared cache was removed"
[[ -f "$builds/odd/loose-file" ]] || fail "a non-mirror entry was removed"
[[ -L "$builds/linked-out" ]] || fail "a symlinked entry was removed"
grep -q 'freed about [0-9]* MiB in 2 orphaned mirror(s)' <<<"$APPLY_OUT" || fail "apply run has no total"

# GRACE_HOURS is configurable: a 0-hour grace removes the fresh orphan.
sweep APPLY=1 GRACE_HOURS=0 || fail "GRACE_HOURS=0 run exited non-zero"
[[ ! -e "$builds/fresh" ]] || fail "GRACE_HOURS=0 kept the fresh orphan"
[[ -d "$builds/live" ]] || fail "GRACE_HOURS=0 removed a live mirror"

# Refusals exit 2 and remove nothing.
mirror orphan
refused() {
  local why=$1
  shift
  set +e
  env -u APPLY -u GRACE_HOURS -u BUILD_ROOT -u WORKTREES APPLY=1 "$@" "$sweep_bash" "$script" >"$output" 2>&1
  local code=$?
  set -e
  [[ "$code" == 2 ]] || fail "$why: exit $code, want 2"
  grep -q 'REFUSED' "$output" || fail "$why: no refusal message"
  [[ -d "$builds/orphan" ]] || fail "$why: the orphan was removed"
}
refused "unset BUILD_ROOT" WORKTREES="$worktrees"
refused "unset WORKTREES" BUILD_ROOT="$builds"
refused "empty BUILD_ROOT" BUILD_ROOT= WORKTREES="$worktrees"
refused "missing BUILD_ROOT" BUILD_ROOT="$base/nope" WORKTREES="$worktrees"
refused "missing WORKTREES" BUILD_ROOT="$builds" WORKTREES="$base/nope"
mkdir -p "$base/empty-worktrees/ws-without-repo"
refused "no workspace checkouts" BUILD_ROOT="$builds" WORKTREES="$base/empty-worktrees"
refused "BUILD_ROOT is /" BUILD_ROOT=/ WORKTREES="$worktrees"
refused "BUILD_ROOT is HOME" HOME="$builds" BUILD_ROOT="$builds" WORKTREES="$worktrees"
refused "BUILD_ROOT inside WORKTREES" BUILD_ROOT="$worktrees/live" WORKTREES="$worktrees"
refused "WORKTREES inside BUILD_ROOT" BUILD_ROOT="$base" WORKTREES="$worktrees"
refused "bad GRACE_HOURS" BUILD_ROOT="$builds" WORKTREES="$worktrees" GRACE_HOURS=1h
refused "bad APPLY" BUILD_ROOT="$builds" WORKTREES="$worktrees" APPLY=yes
git -c init.defaultBranch=main init -q "$base/checkout"
mkdir -p "$base/checkout/builds/orphan/intent" && old "$base/checkout/builds"
refused "BUILD_ROOT in a git checkout" BUILD_ROOT="$base/checkout/builds" WORKTREES="$worktrees"
[[ -d "$base/checkout/builds/orphan" ]] || fail "a build root in a checkout was swept"

# A removal that fails exits 1 and names the mirror.
if [[ "$(id -u)" != 0 ]]; then
  chmod 555 "$builds/orphan/intent/packages/intentd/target"
  if sweep APPLY=1; then
    fail "an unremovable mirror did not fail the run"
  fi
  grep -q "could not fully remove $builds/orphan" "$output" || fail "the failure does not name the mirror"
  chmod 755 "$builds/orphan/intent/packages/intentd/target"
fi
rm -rf "$builds/orphan"

# End to end: a real Cargo build into an external target, then delete.
if command -v cargo >/dev/null 2>&1 && [[ -z "${SWEEP_BUILD_DISK_TEST_BASH:-}" ]]; then
  ws="$worktrees/e2e/intent"
  crate="$ws/packages/intentd"
  ext="$builds/e2e/intent/packages/intentd/target"
  mkdir -p "$ws/.git" "$crate/src" "$ext"
  printf '[package]\nname = "sweep-e2e"\nversion = "0.1.0"\nedition = "2021"\n\n[workspace]\n' >"$crate/Cargo.toml"
  echo 'fn main() {}' >"$crate/src/main.rs"
  ln -s "$ext" "$crate/target"
  (cd "$crate" && env -u CARGO_TARGET_DIR -u CARGO_BUILD_TARGET_DIR -u RUSTC_WRAPPER -u CARGO_BUILD_RUSTC_WRAPPER \
    CARGO_BUILD_BUILD_DIR="$crate/target" cargo build -q --offline --target-dir "$crate/target") \
    >"$output" 2>&1 || fail "cargo build into the external target failed"
  [[ -e "$ext/debug/sweep-e2e" ]] || fail "cargo did not write through the target symlink"
  state() {
    echo "== $1"
    (cd "$builds" && find . -maxdepth 5 ! -path '*/target/*' | LC_ALL=C sort)
    printf 'e2e target exists: %s\n' "$([[ -d "$ext" ]] && echo yes || echo no)"
    printf 'e2e built binary exists: %s\n' "$([[ -e "$ext/debug/sweep-e2e" ]] && echo yes || echo no)"
  }
  artifact="$temp_dir/e2e-disk-state.txt"
  {
    state "after build"
    printf 'e2e target KiB > 0: %s\n' "$([[ "$(du -sk "$ext" | awk '{ print $1 }')" -gt 0 ]] && echo yes || echo no)"
  } >"$artifact"
  rm -rf "$worktrees/e2e"
  state "after worktree delete" >>"$artifact"
  sweep APPLY=1 || fail "e2e sweep within grace exited non-zero"
  [[ -e "$ext/debug/sweep-e2e" ]] || fail "e2e: a just-built mirror was removed inside the grace period"
  old "$builds/e2e"
  sweep APPLY=1 || fail "e2e sweep exited non-zero"
  { state "after sweep"; echo "== sweep output"; sed "s#$builds#<BUILD_ROOT>#g" "$output"; } >>"$artifact"
  [[ ! -e "$builds/e2e" ]] || fail "e2e: the deleted workspace's build output survived the sweep"
  [[ -d "$builds/live" && -f "$builds/sccache/a1/obj" ]] || fail "e2e: the sweep touched a live mirror or shared cache"
  if [[ -n "${SWEEP_E2E_ARTIFACT:-}" ]]; then
    cp "$artifact" "$SWEEP_E2E_ARTIFACT"
    echo "sweep-build-disk e2e disk state: $SWEEP_E2E_ARTIFACT"
  fi
elif [[ -z "${SWEEP_BUILD_DISK_TEST_BASH:-}" ]]; then
  echo "sweep-build-disk tests: cargo not found; end-to-end build case skipped"
fi

echo "sweep-build-disk tests passed${SWEEP_BUILD_DISK_TEST_BASH:+ under $SWEEP_BUILD_DISK_TEST_BASH}"
[[ -z "${SWEEP_BUILD_DISK_TEST_BASH:-}" ]] || exit 0

# Stock macOS /bin/bash is 3.2, so rerun the cases under a real Bash 3 when one
# can be found; REQUIRE_BASH3 (CI) makes a missing one a failure.
# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"
if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  :
elif bash3=$(find_bash3); then
  SWEEP_BUILD_DISK_TEST_BASH="$bash3" bash "${BASH_SOURCE[0]}"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint))"
else
  echo "sweep-build-disk tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped"
fi

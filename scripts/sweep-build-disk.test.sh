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

# ctime cannot be set back, so removal runs pass GRACE_HOURS=0 and the grace
# cases use entries changed just now.
workspace live
mirror live
mirror orphan
# A recreated workspace: same path, mirror untouched for a long time.
workspace recreated
mirror recreated
# Shared caches and stray entries next to the mirrors.
mkdir -p "$builds/sccache/a1" && echo c >"$builds/sccache/a1/obj" && old "$builds/sccache"
mkdir -p "$builds/odd/intent" && echo f >"$builds/odd/loose-file" && old "$builds/odd"
ln -s "$outside" "$builds/linked-out"
# An orphan holding a symlink out of the build disk.
mirror escapee
ln -s "$outside" "$builds/escapee/intent/packages/intentd/target/out"
old "$builds/escapee"

# Default grace: every orphan was just written (ctime is now), even though
# mtimes are old as after cp -a, so nothing goes.
sweep APPLY=1 || fail "default-grace run exited non-zero"
grep -q "kept $builds/orphan: changed in the last 24h" "$output" || fail "an orphan with old mtimes but a fresh ctime was not kept"
[[ -d "$builds/orphan" && -d "$builds/escapee" ]] || fail "the default grace period did not keep fresh orphans"
sweep APPLY=1 GRACE_HOURS=010 || fail "GRACE_HOURS=010 run exited non-zero"
grep -q "changed in the last 10h" "$output" || fail "GRACE_HOURS=010 was not read as 10 hours"
sweep APPLY=1 GRACE_HOURS=08 || fail "GRACE_HOURS=08 run exited non-zero"
[[ -d "$builds/orphan" ]] || fail "GRACE_HOURS=08 removed a fresh orphan"

# An unreadable part of an orphan keeps it: its age cannot be proven.
if [[ "$(id -u)" != 0 ]]; then
  mkdir -p "$builds/orphan/intent/sealed" && echo n >"$builds/orphan/intent/sealed/new"
  chmod 000 "$builds/orphan/intent/sealed"
  sweep APPLY=1 GRACE_HOURS=1 || fail "unreadable-orphan run exited non-zero"
  grep -q "kept $builds/orphan: not all of it could be read" "$output" || fail "an unreadable orphan was not kept"
  chmod 755 "$builds/orphan/intent/sealed"
  rm -rf "$builds/orphan/intent/sealed"
fi

# Dry run: lists, totals, removes nothing.
sweep GRACE_HOURS=0 || fail "dry run exited non-zero"
grep -q "would remove $builds/orphan " "$output" || fail "dry run does not list the orphan"
grep -q "would remove $builds/escapee " "$output" || fail "dry run does not list the escapee"
grep -q 'would free about [0-9]* MiB in 2 orphaned mirror(s)' "$output" || fail "dry run has no total"
[[ -d "$builds/orphan" ]] || fail "dry run removed the orphan"

APPLY_OUT=$(sweep APPLY=1 GRACE_HOURS=0 && cat "$output") || fail "apply run exited non-zero"
[[ ! -e "$builds/orphan" ]] || fail "APPLY=1 kept the orphan"
[[ ! -e "$builds/escapee" ]] || fail "APPLY=1 kept the escapee"
[[ -f "$outside/precious" ]] || fail "a symlink out of the build disk was followed"
[[ -f "$builds/live/intent/packages/intentd/target/debug/intentd" ]] || fail "a live mirror was removed"
[[ -f "$builds/recreated/intent/packages/intentd/target/debug/intentd" ]] || fail "a recreated workspace's mirror was removed"
[[ -f "$builds/sccache/a1/obj" ]] || fail "a shared cache was removed"
[[ -f "$builds/odd/loose-file" ]] || fail "a non-mirror entry was removed"
[[ -L "$builds/linked-out" ]] || fail "a symlinked entry was removed"
grep -q 'freed about [0-9]* MiB in 2 orphaned mirror(s)' <<<"$APPLY_OUT" || fail "apply run has no total"

# Refusals exit 2 and remove nothing. keep: ':'-separated paths that must
# survive.
mirror orphan
refused() {
  local why=$1 path keep
  IFS=: read -r -a keep <<<"$2"
  shift 2
  set +e
  env -u APPLY -u GRACE_HOURS -u BUILD_ROOT -u WORKTREES APPLY=1 GRACE_HOURS=0 "$@" "$sweep_bash" "$script" >"$output" 2>&1
  local code=$?
  set -e
  [[ "$code" == 2 ]] || fail "$why: exit $code, want 2"
  grep -q 'REFUSED' "$output" || fail "$why: no refusal message"
  for path in "$builds/orphan" ${keep[@]+"${keep[@]}"}; do
    [[ -e "$path" ]] || fail "$why: $path was removed"
  done
}
refused "unset BUILD_ROOT" "" WORKTREES="$worktrees"
refused "unset WORKTREES" "" BUILD_ROOT="$builds"
refused "empty BUILD_ROOT" "" BUILD_ROOT= WORKTREES="$worktrees"
refused "missing BUILD_ROOT" "" BUILD_ROOT="$base/nope" WORKTREES="$worktrees"
refused "missing WORKTREES" "" BUILD_ROOT="$builds" WORKTREES="$base/nope"
mkdir -p "$base/empty-worktrees/ws-without-repo"
refused "no workspace checkouts" "" BUILD_ROOT="$builds" WORKTREES="$base/empty-worktrees"
refused "BUILD_ROOT is /" "" BUILD_ROOT=/ WORKTREES="$worktrees"
refused "BUILD_ROOT is HOME" "" HOME="$builds" BUILD_ROOT="$builds" WORKTREES="$worktrees"
refused "BUILD_ROOT inside WORKTREES" "" BUILD_ROOT="$worktrees/live" WORKTREES="$worktrees"
refused "WORKTREES inside BUILD_ROOT" "" BUILD_ROOT="$base" WORKTREES="$worktrees"
refused "bad GRACE_HOURS" "" BUILD_ROOT="$builds" WORKTREES="$worktrees" GRACE_HOURS=1h
refused "huge GRACE_HOURS" "" BUILD_ROOT="$builds" WORKTREES="$worktrees" GRACE_HOURS=153722867280912931
refused "GRACE_HOURS over the cap" "" BUILD_ROOT="$builds" WORKTREES="$worktrees" GRACE_HOURS=100001
refused "bad APPLY" "" BUILD_ROOT="$builds" WORKTREES="$worktrees" APPLY=yes
git -c init.defaultBranch=main init -q "$base/checkout"
mkdir -p "$base/checkout/builds/orphan/intent" && old "$base/checkout/builds"
refused "BUILD_ROOT in a git checkout" "$base/checkout/builds/orphan" BUILD_ROOT="$base/checkout/builds" WORKTREES="$worktrees"

# WORKTREES that does not match BUILD_ROOT (no live mirror) refuses.
other="$base/other-workspaces"
mkdir -p "$other/elsewhere/intent/.git"
refused "unmatched WORKTREES" "$builds/live" BUILD_ROOT="$builds" WORKTREES="$other"

# A BUILD_ROOT holding checkouts, not build output, refuses the whole run on
# a dry run and with APPLY=1, before removing even the real orphan.
ckroot="$base/checkouts"
mkdir -p "$ckroot/live" "$ckroot/gone-dir" "$ckroot/gone-file" "$ckroot/gone-deep/intent/a/b/c"
git -c init.defaultBranch=main init -q "$ckroot/live/intent"
git -c init.defaultBranch=main init -q "$ckroot/gone-dir/intent"
mkdir -p "$ckroot/gone-file/intent" && echo 'gitdir: /nowhere' >"$ckroot/gone-file/intent/.git"
mkdir -p "$ckroot/gone-deep/intent/a/b/c/.git"
mkdir -p "$ckroot/orphan/intent/target"
old "$ckroot"
for case_dir in gone-dir gone-file gone-deep; do mv "$ckroot/$case_dir" "$base/parked-$case_dir"; done
for case_dir in gone-dir gone-file gone-deep; do
  mv "$base/parked-$case_dir" "$ckroot/$case_dir"
  must_keep="$ckroot/orphan:$ckroot/$case_dir/intent"
  refused "dry run: .git in $case_dir" "$must_keep" APPLY= BUILD_ROOT="$ckroot" WORKTREES="$worktrees"
  grep -q "$ckroot/$case_dir/intent.*/.git is a git checkout" "$output" || fail "$case_dir: refusal does not name the .git"
  refused "APPLY=1: .git in $case_dir" "$must_keep" BUILD_ROOT="$ckroot" WORKTREES="$worktrees"
  mv "$ckroot/$case_dir" "$base/parked-$case_dir"
done

# A removal that fails exits 1 and names the mirror.
if [[ "$(id -u)" != 0 ]]; then
  chmod 555 "$builds/orphan/intent/packages/intentd/target"
  if sweep APPLY=1 GRACE_HOURS=0; then
    fail "an unremovable mirror did not fail the run"
  fi
  grep -q "could not fully remove $builds/orphan" "$output" || fail "the failure does not name the mirror"
  chmod 755 "$builds/orphan/intent/packages/intentd/target"
fi
# A workspace recreated after the scan keeps its mirror: the worktree is
# checked again right before the removal (a du stub recreates it mid-run).
stub="$temp_dir/stub"
mkdir -p "$stub"
printf '#!/bin/sh\nmkdir -p "%s/orphan"\necho 4\n' "$worktrees" >"$stub/du"
chmod +x "$stub/du"
sweep APPLY=1 GRACE_HOURS=0 PATH="$stub:$PATH" || fail "recreated-mid-run sweep exited non-zero"
[[ -d "$builds/orphan" ]] || fail "a workspace recreated during the sweep lost its mirror"
grep -q "kept $builds/orphan: its workspace was recreated" "$output" || fail "the recheck was not reported"
rm -rf "$worktrees/orphan" "$builds/orphan"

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
  sweep APPLY=1 GRACE_HOURS=0 || fail "e2e sweep exited non-zero"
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

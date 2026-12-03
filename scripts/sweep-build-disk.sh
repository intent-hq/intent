#!/usr/bin/env bash
#
# Remove orphaned workspace mirrors from an external build disk
# (intent-hq/intent#10489).
#
#   make sweep-build-disk BUILD_ROOT=<dir> WORKTREES=<dir> [GRACE_HOURS=24] [APPLY=1]
#
# A host can keep each worktree's build output on a build disk that mirrors
# worktree paths: <WORKTREES>/<workspace>/<repo>/packages/intentd/target is a
# symlink to <BUILD_ROOT>/<workspace>/<repo>/packages/intentd/target. The
# archiveScript (scripts/workspace-archive.sh) empties that destination, but a
# failed or skipped run, or a workspace deleted before it existed, leaves it.
# This sweep finds them by path. Nothing runs it automatically.
#
# A <BUILD_ROOT>/<workspace> mirror is removed only when all hold:
#   * <WORKTREES>/<workspace> does not exist, checked again just before the
#     removal (so a recreated workspace keeps its mirror);
#   * every entry in it is a directory named like a repo checkout found in a
#     live workspace (so a shared cache such as sccache/ never matches);
#   * nothing in it was modified or changed (mtime or ctime: a copy can keep
#     old mtimes) in the last GRACE_HOURS (default 24, at most 100000), and
#     every entry could be read, so an in-progress create is never touched.
# It refuses to run, removing nothing, when BUILD_ROOT or WORKTREES is unset
# or missing; WORKTREES holds no workspace checkout; no BUILD_ROOT entry
# mirrors a live workspace (the pair does not match); BUILD_ROOT is /, $HOME,
# in a git checkout, or overlaps WORKTREES; or any mirror it would remove holds
# a .git (BUILD_ROOT then holds checkouts, not build output). It never follows
# symlinks and removes only direct children of BUILD_ROOT.
#
# Dry run by default: prints each mirror it would remove and the total size.
# APPLY=1 removes them. Exit 0 on success, 1 when a removal failed, 2 on a
# refusal (nothing is removed).
# Tests: scripts/sweep-build-disk.test.sh. Bash 3.2 compatible.

set -u

say() { printf '[sweep-build-disk] %s\n' "$*"; }
refuse() {
  say "REFUSED: $*" >&2
  exit 2
}

unset GIT_DIR GIT_WORK_TREE

[ -n "${BUILD_ROOT:-}" ] || refuse "BUILD_ROOT is not set"
[ -n "${WORKTREES:-}" ] || refuse "WORKTREES is not set"
[ -d "$BUILD_ROOT" ] || refuse "BUILD_ROOT $BUILD_ROOT is not a directory"
[ -d "$WORKTREES" ] || refuse "WORKTREES $WORKTREES is not a directory"
grace_hours=${GRACE_HOURS:-24}
case "$grace_hours" in '' | *[!0-9]*) refuse "GRACE_HOURS must be a whole number of hours" ;; esac
if [ "${#grace_hours}" -gt 6 ] || [ $((10#$grace_hours)) -gt 100000 ]; then
  refuse "GRACE_HOURS must be at most 100000"
fi
grace_hours=$((10#$grace_hours))
apply=0
case "${APPLY:-}" in '' | 0) ;; 1) apply=1 ;; *) refuse "APPLY must be 1 or unset" ;; esac
command -v git >/dev/null 2>&1 || refuse "git is needed to check BUILD_ROOT is not in a checkout"

root=$(cd -P -- "$BUILD_ROOT" && pwd -P) || refuse "cannot resolve BUILD_ROOT"
worktrees=$(cd -P -- "$WORKTREES" && pwd -P) || refuse "cannot resolve WORKTREES"
home=""
[ -n "${HOME:-}" ] && [ -d "$HOME" ] && home=$(cd -P -- "$HOME" && pwd -P)

[ "$root" != / ] || refuse "BUILD_ROOT resolves to /"
[ "$root" != "$home" ] || refuse "BUILD_ROOT resolves to \$HOME"
case "$root/" in "$worktrees"/*) refuse "BUILD_ROOT $root is inside WORKTREES" ;; esac
case "$worktrees/" in "$root"/*) refuse "WORKTREES $worktrees is inside BUILD_ROOT" ;; esac
# git alone misses a checkout owned by another user ("dubious ownership").
dir=$root
while [ -n "$dir" ] && [ "$dir" != / ]; do
  [ ! -e "$dir/.git" ] || refuse "BUILD_ROOT $root is in a git checkout ($dir)"
  dir=${dir%/*}
done
if git -c safe.directory='*' -C "$root" rev-parse --git-dir >/dev/null 2>&1; then
  refuse "BUILD_ROOT $root is in a git checkout"
fi

# Repo directory names of live checkouts (<WORKTREES>/<workspace>/<repo>/.git),
# newline-delimited and framed by newlines for whole-line matching.
repos=$'\n'
for checkout in "$worktrees"/*/*; do
  if [ ! -d "$checkout" ] || [ -L "$checkout" ]; then continue; fi
  [ -e "$checkout/.git" ] || continue
  name=${checkout##*/}
  case "$repos" in *$'\n'"$name"$'\n'*) ;; *) repos="$repos$name"$'\n' ;; esac
done
[ "$repos" != $'\n' ] || refuse "WORKTREES $worktrees holds no workspace checkout (<workspace>/<repo>/.git)"

# mirror_shaped DIR: DIR is non-empty and holds only real directories named
# like a live repo checkout.
mirror_shaped() {
  local entry seen=0
  for entry in "$1"/* "$1"/.[!.]* "$1"/..?*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    if [ ! -d "$entry" ] || [ -L "$entry" ]; then return 1; fi
    case "$repos" in *$'\n'"${entry##*/}"$'\n'*) ;; *) return 1 ;; esac
    seen=1
  done
  [ "$seen" = 1 ]
}

worktree_exists() { [ -e "$worktrees/$1" ] || [ -L "$worktrees/$1" ]; }

errors=$(mktemp) || refuse "cannot create a temp file"
trap 'rm -f -- "$errors"' EXIT

# first_match DIR FIND-TESTS...: print the first path under DIR matching the
# tests, without following symlinks. Fails when find could not read it all.
first_match() {
  local dir=$1 hit
  shift
  hit=$(find "$dir" "$@" -print 2>"$errors" | head -n 1)
  [ ! -s "$errors" ] || return 1
  printf '%s' "$hit"
}

# Pass 1 decides; nothing is removed until every candidate passes the .git
# check.
grace_minutes=$((grace_hours * 60))
live_mirrors=0
candidates=()
for mirror in "$root"/*; do
  if [ ! -d "$mirror" ] || [ -L "$mirror" ]; then continue; fi
  name=${mirror##*/}
  if worktree_exists "$name"; then
    live_mirrors=$((live_mirrors + 1))
    continue
  fi
  if ! mirror_shaped "$mirror"; then
    say "kept $mirror: not a workspace mirror"
    continue
  fi
  if [ "$grace_minutes" -gt 0 ]; then
    if ! recent=$(first_match "$mirror" \( -mmin "-$grace_minutes" -o -cmin "-$grace_minutes" \)); then
      say "kept $mirror: not all of it could be read"
      continue
    fi
    if [ -n "$recent" ]; then
      say "kept $mirror: changed in the last ${grace_hours}h"
      continue
    fi
  fi
  candidates[${#candidates[@]}]=$mirror
done

[ "$live_mirrors" -gt 0 ] || refuse "no BUILD_ROOT entry mirrors a workspace in WORKTREES; check that the two match"

for mirror in ${candidates[@]+"${candidates[@]}"}; do
  if ! git_path=$(first_match "$mirror" -name .git); then
    refuse "could not read all of $mirror to check it holds no .git"
  fi
  [ -z "$git_path" ] || refuse "$git_path is a git checkout: BUILD_ROOT holds checkouts, not build output"
done

total_kib=0
count=0
failures=0
for mirror in ${candidates[@]+"${candidates[@]}"}; do
  kib=$(du -sk "$mirror" 2>/dev/null | awk '{ print $1 }')
  case "$kib" in '' | *[!0-9]*) kib=0 ;; esac
  if [ "$apply" = 1 ]; then
    if worktree_exists "${mirror##*/}"; then
      say "kept $mirror: its workspace was recreated"
      continue
    fi
    if rm -rf -- "$mirror" 2>/dev/null && [ ! -e "$mirror" ]; then
      say "removed $mirror ($((kib / 1024)) MiB)"
    else
      say "WARNING: could not fully remove $mirror" >&2
      failures=$((failures + 1))
      continue
    fi
  else
    say "would remove $mirror ($((kib / 1024)) MiB)"
  fi
  total_kib=$((total_kib + kib))
  count=$((count + 1))
done

verb="would free"
[ "$apply" = 1 ] && verb="freed"
say "$verb about $((total_kib / 1024)) MiB in $count orphaned mirror(s)"
[ "$apply" = 1 ] || [ "$count" = 0 ] || say "dry run: rerun with APPLY=1 to remove them"
if [ "$failures" -gt 0 ]; then
  say "$failures removal(s) failed" >&2
  exit 1
fi
exit 0

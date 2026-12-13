#!/usr/bin/env bash
#
# Intent workspace archive cleanup (.intent/config.json archiveScript).
#
# Intent runs this in the workspace folder when the workspace is archived (or an
# active one is deleted). It frees disk at once by deleting regenerable build
# output; unarchiving means rebuilding (rerun `make ensure-submodules`, pnpm
# install, cargo build as needed).
#
# What goes, in the monorepo and every initialized submodule:
#   * whole directories that git ignores and whose name is a known artifact
#     (is_artifact): Rust target/, node_modules/, dist/, .svelte-kit/, ...
#   * the contents of an artifact symlink's destination on a build disk that
#     mirrors worktree paths (clean_mirrored); the link and directory stay
#   * this checkout's Rust gate trees (intent-gates/<sha256 of packages/intentd>,
#     also under parallel-t*/) when Cargo's target or build dir is outside the
#     worktree. Cargo resolves it from its config files; the daemon's
#     environment, not your shell profile, supplies any CARGO_TARGET_DIR.
#   * this checkout's per-worktree wrapper folder(s) under the shared Cargo
#     build cache (.worktree-wrappers/<sha256(packages/intentd)[:24]>, including
#     v-* and parallel-t* subdirs); shared compiled artifacts and other
#     worktrees' wrappers stay (prune old shared cache artifacts with
#     `make sweep-shared-cache`).
# What stays: tracked files, untracked work that is not itself ignored (a
# user's dist/ holding only a .env), ignored state (.intent/, .dev/, .env*,
# .demo-artifacts/), artifact directories that are git checkouts, and shared
# caches (sccache, a shared target dir). Files owned by another user (a
# privileged docker build) are reported and left; any other failure exits 1,
# which the workspace card shows.
#
# "freed about" counts only the worktree's volume.
# Tests: scripts/workspace-archive.test.sh. Bash 3.2 compatible.

set -u

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$ROOT_DIR" || exit 1
CHECKOUT_SUFFIX="$(basename -- "$(dirname -- "$ROOT_DIR")")/$(basename -- "$ROOT_DIR")"

CARGO_HOME_BIN="${CARGO_HOME:-$HOME/.cargo}/bin"
CARGO_INSTALL_BIN="${CARGO_INSTALL_ROOT:-${CARGO_HOME:-$HOME/.cargo}}/bin"
export PATH="$PATH:$CARGO_INSTALL_BIN:$CARGO_HOME_BIN"

say() { printf '[archive] %s\n' "$*"; }

failures=0

is_artifact() {
  case "$1" in
    target | node_modules | .pnpm-store | dist | dist-electron | out | .svelte-kit | .cache | \
      coverage | test-results | test-results-quarantine | test-reports | playwright-report | \
      playwright-report-quarantine | ct-full-runs | e2e-reports | __pycache__ | .pytest_cache | \
      .mypy_cache | .ruff_cache | build | .build | DerivedData | Pods | work | sidecar)
      return 0 ;;
  esac
  return 1
}

fail() {
  say "WARNING: $*" >&2
  failures=$((failures + 1))
}

remove() {
  local path=$1 foreign
  if [ -e "$path/.git" ]; then
    say "kept ${path#"$ROOT_DIR"/}: it is a git checkout"
    return 0
  fi
  if rm -rf -- "$path" 2>/dev/null; then
    say "removed ${path#"$ROOT_DIR"/}"
    return 0
  fi
  foreign=$(find "$path" ! -user "$(id -u)" -print 2>/dev/null | head -n 1)
  if [ -n "$foreign" ]; then
    say "partly removed ${path#"$ROOT_DIR"/}: files owned by another user remain (e.g. $foreign)" >&2
  else
    fail "could not remove $path"
  fi
}

free_kib() { df -Pk . 2>/dev/null | awk 'NR == 2 { print $4 }'; }

sha256() { { sha256sum 2>/dev/null || shasum -a 256; } | cut -d' ' -f1; }

# clean_repo DIR: delete DIR's ignored artifact directories. `--directory`
# reports an ignored directory once, so nothing inside .intent/ or .dev/ is
# ever considered. It also reports an untracked directory whose files are all
# ignored, so check-ignore confirms the directory itself is ignored.
clean_repo() {
  local repo=$1 list="$TEMP_DIR/ignored" entry
  if ! git -C "$repo" ls-files -z --others --ignored --exclude-standard --directory >"$list"; then
    fail "could not list ignored files in $repo"
    return 0
  fi
  while IFS= read -r -d '' entry; do
    case "/${entry%/}/" in */../* | //*) continue ;; esac
    case "$entry" in
      */)
        entry=${entry%/}
        is_artifact "${entry##*/}" || continue
        git -C "$repo" check-ignore -q -- "$entry/" || continue
        remove "$repo/$entry"
        ;;
      *)
        # git lists a symlink as a file.
        [ -L "$repo/$entry" ] || continue
        is_artifact "${entry##*/}" || continue
        git -C "$repo" check-ignore -q -- "$entry" || continue
        clean_mirrored "$repo/$entry"
        ;;
    esac
  done <"$list"
}

# clean_mirrored LINK: a host can keep each worktree's build output on a build
# disk that mirrors worktree paths, with an artifact symlink pointing there
# (intent-hq/intent#10489: .../<workspace>/intent/packages/intentd/target
# under /srv/intent-builds). Removing the worktree removes only the link, so
# empty the resolved destination when its path ends in this checkout's own
# <workspace>/<repo>/<path> and is in no git checkout, keeping the directory so
# the link still works after unarchive. Any other destination may be shared.
# Mirrors this misses (failed runs, older deletes): make sweep-build-disk.
clean_mirrored() {
  local link=$1 rel dest
  rel=${link#"$ROOT_DIR"/}
  [ "$rel" != "$link" ] || return 0
  dest=$(cd -P -- "$link" 2>/dev/null && pwd -P) || return 0
  case "$dest" in "$ROOT_DIR" | "$ROOT_DIR"/*) return 0 ;; esac
  case "$dest" in */"$CHECKOUT_SUFFIX/$rel") ;; *) return 0 ;; esac
  # A same-named checkout under another root is not a build disk.
  if git -C "$(dirname -- "$dest")" rev-parse --git-dir >/dev/null 2>&1; then
    return 0
  fi
  if [ -e "$dest/.git" ]; then
    say "kept $dest: it is a git checkout"
    return 0
  fi
  # Empty it in place: the directory keeps its owner, mode and ACLs.
  local child
  for child in "$dest"/* "$dest"/.[!.]* "$dest"/..?*; do
    [ -e "$child" ] || [ -L "$child" ] || continue
    remove "$child"
  done
}

# Remove this checkout's per-worktree Cargo wrapper folder inside one cache
# root, verifying every traversed component is a real directory (not a symlink).
remove_wrapper_under() {
  local dir=$1 wt_key=$2 wrappers wrapper
  if [ ! -d "$dir" ] || [ -L "$dir" ]; then return 0; fi
  wrappers="$dir/.worktree-wrappers"
  if [ ! -d "$wrappers" ] || [ -L "$wrappers" ]; then return 0; fi
  wrapper="$wrappers/$wt_key"
  if [ -d "$wrapper" ] && [ ! -L "$wrapper" ]; then
    remove "$wrapper"
  fi
  return 0
}

# Remove this checkout's per-worktree Cargo wrapper folder(s) inside a shared
# Cargo build cache root (scripts/shared_build_dir.py), never traversing any
# symlinked base, variant, parallel, or .worktree-wrappers container and never
# touching shared artifacts or other checkouts' wrappers.
remove_shared_wrappers_in() {
  local base=$1 wt_key=$2 vdir pdir
  if [ ! -d "$base" ] || [ -L "$base" ]; then return 0; fi
  remove_wrapper_under "$base" "$wt_key"
  for vdir in "$base"/v-*; do
    if [ ! -d "$vdir" ] || [ -L "$vdir" ]; then continue; fi
    remove_wrapper_under "$vdir" "$wt_key"
  done
  for pdir in "$base"/parallel-t*; do
    if [ ! -d "$pdir" ] || [ -L "$pdir" ]; then continue; fi
    remove_wrapper_under "$pdir" "$wt_key"
    for vdir in "$pdir"/v-*; do
      if [ ! -d "$vdir" ] || [ -L "$vdir" ]; then continue; fi
      remove_wrapper_under "$vdir" "$wt_key"
    done
  done
  return 0
}

# Clean this checkout's wrapper folders under the default shared Cargo build
# cache (${XDG_CACHE_HOME:-$HOME/.cache}/intent/cargo-build-dir) and any
# explicit shared build-dir env vars, without requiring cargo on PATH.
clean_shared_build_wrappers() {
  [ -d packages/intentd ] || return 0
  local intentd owner wt_key xdg home base dir parent
  intentd=$(cd -P -- packages/intentd && pwd -P) || return 0
  owner=$(printf '%s' "$intentd" | sha256)
  case "$owner" in *[!0-9a-f]* | '') return 0 ;; esac
  [ "${#owner}" = 64 ] || return 0
  wt_key=${owner:0:24}

  xdg=$(printf '%s' "${XDG_CACHE_HOME:-}" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
  home=$(printf '%s' "${HOME:-}" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
  base=""
  if [ -n "$xdg" ]; then
    base="$xdg/intent/cargo-build-dir"
  elif [ -n "$home" ]; then
    base="$home/.cache/intent/cargo-build-dir"
  fi
  if [ -n "$base" ]; then
    remove_shared_wrappers_in "$base" "$wt_key"
  fi

  for dir in "${INTENT_SHARED_BUILD_BASE:-}" "${CARGO_BUILD_BUILD_DIR:-}"; do
    [ -n "$dir" ] || continue
    remove_shared_wrappers_in "$dir" "$wt_key"
    case "$(basename -- "$dir")" in
      v-* | parallel-t*)
        parent=$(dirname -- "$dir")
        remove_shared_wrappers_in "$parent" "$wt_key"
        ;;
    esac
  done
  return 0
}

# The Rust gates build into <target dir>/intent-gates/<sha256 of the resolved
# packages/intentd path> (scripts/resumable_nextest.py isolated_output_args).
# In-tree target dirs go with clean_repo; this covers an external one.
clean_external_gates() {
  [ -f packages/intentd/Cargo.toml ] || return 0
  command -v cargo >/dev/null 2>&1 || return 0
  local intentd meta owner wt_key key dir gate parent
  intentd=$(cd -P -- packages/intentd && pwd -P) || return 0
  meta=$(cd packages/intentd && RUSTUP_AUTO_INSTALL=0 cargo metadata --no-deps --format-version 1 --offline 2>/dev/null) || return 0
  owner=$(printf '%s' "$intentd" | sha256)
  case "$owner" in *[!0-9a-f]* | '') return 0 ;; esac
  [ "${#owner}" = 64 ] || return 0
  wt_key=${owner:0:24}
  for key in target_directory build_directory; do
    dir=$(printf '%s' "$meta" | grep -o "\"$key\":\"[^\"]*\"" | head -n 1 | sed "s/^\"$key\":\"//; s/\"\$//")
    case "$dir" in /*) ;; *) continue ;; esac
    # Makefile PARALLEL=1 builds into <dir>/parallel-t<N>.
    for gate in "$dir/intent-gates/$owner" "$dir"/parallel-t*/intent-gates/"$owner"; do
      [ -d "$gate" ] && [ ! -L "$gate" ] && remove "$gate"
    done
    if [ "$key" = build_directory ]; then
      remove_shared_wrappers_in "$dir" "$wt_key"
      case "$(basename -- "$dir")" in
        v-* | parallel-t*)
          parent=$(dirname -- "$dir")
          remove_shared_wrappers_in "$parent" "$wt_key"
          ;;
      esac
    fi
  done
  return 0
}

TEMP_DIR=$(mktemp -d) || exit 1
trap 'rm -rf -- "$TEMP_DIR"' EXIT

before=$(free_kib)
clean_shared_build_wrappers
clean_external_gates
clean_repo "$ROOT_DIR"
if git submodule foreach --quiet --recursive 'printf "%s\0" "$PWD"' >"$TEMP_DIR/submodules"; then
  while IFS= read -r -d '' submodule; do
    clean_repo "$submodule"
  done <"$TEMP_DIR/submodules"
else
  fail "could not list submodules"
fi
after=$(free_kib)

if [ -n "$before" ] && [ -n "$after" ] && [ "$after" -ge "$before" ]; then
  freed=$((after - before))
  if [ "$freed" -ge 1048576 ]; then
    say "freed about $((freed / 1048576)) GiB"
  else
    say "freed about $((freed / 1024)) MiB"
  fi
fi
if [ "$failures" -gt 0 ]; then
  say "$failures step(s) failed" >&2
  exit 1
fi
exit 0

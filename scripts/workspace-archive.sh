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
#   * git-ignored directories whose name is a known artifact (ARTIFACT_NAMES):
#     Rust target/, node_modules/, dist/, .svelte-kit/, __pycache__/, ...
#   * this checkout's Rust gate tree (intent-gates/<sha256 of packages/intentd>)
#     when Cargo's target or build dir lives outside the worktree.
# What stays: tracked files, untracked files that are not ignored, and ignored
# paths that are state rather than build output (.intent/, .dev/, .env*,
# .demo-artifacts/). Shared caches (sccache, a shared target dir) are left alone.
#
# Tests: scripts/workspace-archive.test.sh. Bash 3.2 compatible.

set -u

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$ROOT_DIR" || exit 1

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

remove() {
  if rm -rf -- "$1"; then
    say "removed ${1#"$ROOT_DIR"/}"
  else
    say "WARNING: could not remove $1" >&2
    failures=$((failures + 1))
  fi
}

free_kib() { df -Pk . 2>/dev/null | awk 'NR == 2 { print $4 }'; }

sha256() { { sha256sum 2>/dev/null || shasum -a 256; } | cut -d' ' -f1; }

# clean_repo DIR: delete DIR's ignored artifact directories. `--directory`
# reports an ignored directory once, so nothing inside .intent/ or .dev/ is
# ever considered.
clean_repo() {
  local repo=$1 entry
  while IFS= read -r -d '' entry; do
    case "$entry" in */) ;; *) continue ;; esac
    entry=${entry%/}
    case "/$entry/" in */../* | //*) continue ;; esac
    is_artifact "${entry##*/}" || continue
    remove "$repo/$entry"
  done < <(git -C "$repo" ls-files -z --others --ignored --exclude-standard --directory 2>/dev/null)
}

# The Rust gates build into <target dir>/intent-gates/<sha256 of the resolved
# packages/intentd path> (scripts/resumable_nextest.py isolated_output_args).
# In-tree target dirs go with clean_repo; this covers an external one.
clean_external_gates() {
  [ -f packages/intentd/Cargo.toml ] || return 0
  command -v cargo >/dev/null 2>&1 || return 0
  local intentd meta owner key dir
  intentd=$(cd packages/intentd && pwd -P) || return 0
  meta=$(cd packages/intentd && RUSTUP_AUTO_INSTALL=0 cargo metadata --no-deps --format-version 1 --offline 2>/dev/null) || return 0
  owner=$(printf '%s' "$intentd" | sha256)
  case "$owner" in *[!0-9a-f]* | '') return 0 ;; esac
  [ "${#owner}" = 64 ] || return 0
  for key in target_directory build_directory; do
    dir=$(printf '%s' "$meta" | grep -o "\"$key\":\"[^\"]*\"" | head -n 1 | sed "s/^\"$key\":\"//; s/\"\$//")
    case "$dir" in /*) ;; *) continue ;; esac
    [ -d "$dir/intent-gates/$owner" ] && remove "$dir/intent-gates/$owner"
  done
  return 0
}

before=$(free_kib)
clean_external_gates
clean_repo "$ROOT_DIR"
while IFS= read -r -d '' submodule; do
  clean_repo "$submodule"
done < <(git submodule foreach --quiet --recursive 'printf "%s\0" "$PWD"' 2>/dev/null)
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
  say "$failures path(s) could not be removed" >&2
  exit 1
fi
exit 0

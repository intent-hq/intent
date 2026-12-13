#!/usr/bin/env bash
#
# Hermetic suite for scripts/workspace-archive.sh (the .intent/config.json
# archiveScript). A fixture repo with a submodule holds ignored artifact
# directories next to tracked, untracked and ignored-but-precious paths; the
# script must delete only the first kind, in every initialized repo, plus this
# checkout's Rust gate tree when Cargo builds outside the worktree.

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/workspace-archive.sh"
archive_bash="${WORKSPACE_ARCHIVE_TEST_BASH:-$(command -v bash)}"
temp_dir=$(mktemp -d)
trap 'rm -rf "$temp_dir"' EXIT
output="$temp_dir/archive.out"

fail() {
  echo "workspace-archive test failed: $*" >&2
  if [[ -f "$output" ]]; then
    echo "--- archive output ---" >&2
    cat "$output" >&2
  fi
  exit 1
}

bash -n "$script" || fail "script does not parse"

grep -q '"archiveScript": *"[^"]*scripts/workspace-archive.sh' "$repo_root/.intent/config.json" \
  || fail ".intent/config.json archiveScript does not run scripts/workspace-archive.sh"

git_quiet() { git -c user.name=t -c user.email=t@t -c protocol.file.allow=always "$@" >/dev/null 2>&1; }

# A path with a space proves quoting end to end.
work="$temp_dir/work space"
upstream="$work/upstream-sub"
fixture="$work/repo"
shared_target="$work/shared-target"
mkdir -p "$upstream" "$fixture/scripts"

git_quiet init -q "$upstream"
printf 'node_modules\ndist\n.env\n' >"$upstream/.gitignore"
git_quiet -C "$upstream" add .gitignore
git_quiet -C "$upstream" commit -qm init

git_quiet init -q "$fixture"
cp "$script" "$fixture/scripts/"
printf '/target\n__pycache__/\n.dev/\n.intent/\n.env\n*.log\n.cache/\n' >"$fixture/.gitignore"
mkdir -p "$fixture/build"
echo tracked >"$fixture/build/icon.txt"
git_quiet -C "$fixture" add .gitignore scripts build
git_quiet -C "$fixture" submodule add -q "$upstream" packages/sub
git_quiet -C "$fixture" submodule add -q "$upstream" packages/uninitialized
git_quiet -C "$fixture" commit -qm init
git_quiet -C "$fixture" submodule deinit -q -f packages/uninitialized

mk() { mkdir -p "$fixture/$1" && echo x >"$fixture/$1/f"; }
# Removed: ignored, artifact-named.
mk target/debug/deps
mk scripts/__pycache__
mk packages/sub/node_modules/pkg
mk packages/sub/src/nested/node_modules
mk packages/sub/dist
# Kept: ignored but not an artifact, tracked, or untracked user work.
mk .dev/state
mk .intent/attachments
echo secret >"$fixture/.env"
echo secret >"$fixture/packages/sub/.env"
mk notes/dist
# git lists an untracked directory holding only ignored files as if it were
# ignored; this user folder is not, so its secret must survive.
mkdir -p "$fixture/dist/sub"
echo secret >"$fixture/dist/.env"
echo log >"$fixture/dist/sub/a.log"
# An ignored artifact directory that is itself a clone is someone's work.
mkdir -p "$fixture/.cache/.git"

# Cargo resolves its target dir outside the worktree: only this checkout's
# gate tree (sha256 of the resolved packages/intentd path) and shared-cache
# wrapper folders (first 24 hex chars) belong to it.
mkdir -p "$fixture/packages/intentd"
touch "$fixture/packages/intentd/Cargo.toml"
owner=$(cd "$fixture/packages/intentd" && pwd -P | tr -d '\n' | { sha256sum 2>/dev/null || shasum -a 256; } | cut -d' ' -f1)
wt_key=${owner:0:24}
other_wt_key="000000000000000000000000"
xdg_cache="$work/xdg cache"
shared_cache="$xdg_cache/intent/cargo-build-dir"
shared_build="$work/shared-build"
mkdir -p "$shared_target/intent-gates/$owner/debug" "$shared_target/intent-gates/$(printf '%064d' 0)" "$shared_target/debug" \
  "$shared_target/parallel-t4/intent-gates/$owner" "$shared_build/intent-gates/$owner" \
  "$shared_build/.worktree-wrappers/$wt_key/bin" \
  "$shared_build/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/.worktree-wrappers/$wt_key/bin" \
  "$shared_cache/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/v-deadbeef12345678/.worktree-wrappers/$wt_key/bin" \
  "$shared_cache/v-deadbeef12345678/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/parallel-t8/.worktree-wrappers/$wt_key/bin" \
  "$shared_cache/parallel-t8/v-deadbeef12345678/.worktree-wrappers/$wt_key/bin" \
  "$shared_cache/debug/deps" \
  "$shared_cache/v-deadbeef12345678/debug/deps"
echo x >"$shared_cache/debug/deps/libext-0123456789abcdef.rlib"
echo x >"$shared_cache/v-deadbeef12345678/debug/deps/libext-0123456789abcdef.rlib"
stub_bin="$work/bin"
mkdir -p "$stub_bin"
cat >"$stub_bin/cargo" <<EOF
#!/usr/bin/env bash
[ "\$1" = metadata ] || exit 1
printf '{"packages":[],"target_directory":"%s","build_directory":"%s","workspace_root":"x"}\n' "$shared_target" "$shared_build"
EOF
chmod +x "$stub_bin/cargo"

run_archive() {
  (cd "$fixture" && XDG_CACHE_HOME="$xdg_cache" PATH="$stub_bin:$PATH" "$archive_bash" scripts/workspace-archive.sh) >"$output" 2>&1
}

run_archive || fail "script exited non-zero"

for gone in target scripts/__pycache__ packages/sub/node_modules packages/sub/src/nested/node_modules packages/sub/dist; do
  [[ ! -e "$fixture/$gone" ]] || fail "artifact $gone was not removed"
done
for gone in \
  "$shared_target/intent-gates/$owner" \
  "$shared_target/parallel-t4/intent-gates/$owner" \
  "$shared_build/intent-gates/$owner" \
  "$shared_build/.worktree-wrappers/$wt_key" \
  "$shared_cache/.worktree-wrappers/$wt_key" \
  "$shared_cache/v-deadbeef12345678/.worktree-wrappers/$wt_key" \
  "$shared_cache/parallel-t8/.worktree-wrappers/$wt_key" \
  "$shared_cache/parallel-t8/v-deadbeef12345678/.worktree-wrappers/$wt_key"; do
  [[ ! -e "$gone" ]] || fail "this checkout's external build/wrapper dir $gone was not removed"
done

for kept in build/icon.txt .dev/state/f .intent/attachments/f .env packages/sub/.env notes/dist/f dist/.env dist/sub/a.log .cache/.git scripts/workspace-archive.sh; do
  [[ -e "$fixture/$kept" ]] || fail "$kept was removed"
done
[[ -d "$shared_target/intent-gates/$(printf '%064d' 0)" ]] || fail "another checkout's gate tree was removed"
[[ -d "$shared_target/debug" ]] || fail "the shared target dir was removed"
for kept_shared in \
  "$shared_build/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/v-deadbeef12345678/.worktree-wrappers/$other_wt_key/bin" \
  "$shared_cache/debug/deps/libext-0123456789abcdef.rlib" \
  "$shared_cache/v-deadbeef12345678/debug/deps/libext-0123456789abcdef.rlib"; do
  [[ -e "$kept_shared" ]] || fail "shared cache entry $kept_shared was removed"
done
grep -q 'target' "$output" || fail "output does not name removed paths"

# Idempotent: nothing left to remove is still a success.
run_archive || fail "second run exited non-zero"

# Without a working cargo the repo and default shared-cache wrappers are still cleaned.
printf '#!/usr/bin/env bash\nexit 1\n' >"$stub_bin/cargo"
mk target/debug
mkdir -p "$shared_cache/v-nocargo/.worktree-wrappers/$wt_key/bin"
run_archive || fail "a failing cargo made the script exit non-zero"
[[ ! -e "$fixture/target" ]] || fail "target was not removed when cargo failed"
[[ ! -e "$shared_cache/v-nocargo/.worktree-wrappers/$wt_key" ]] || fail "shared wrapper was not removed when cargo failed"

# Symlinked wrapper entries AND symlinked ancestor containers (base, v-*, parallel-t*,
# .worktree-wrappers) must never be traversed or deleted, and HOME/.cache fallback works
# when XDG_CACHE_HOME is unset.
wrapper_symlink_target="$work/do-not-delete-wrapper-target"
mkdir -p "$wrapper_symlink_target/.worktree-wrappers/$wt_key/bin"
echo keep >"$wrapper_symlink_target/file"
echo keep >"$wrapper_symlink_target/.worktree-wrappers/$wt_key/bin/cargo"
# 1. Symlinked leaf <wt_key>
ln -s "$wrapper_symlink_target" "$shared_cache/.worktree-wrappers/$wt_key"
# 2. Symlinked v-* variant dir
ln -s "$wrapper_symlink_target" "$shared_cache/v-symlinkedvariant"
# 3. Symlinked parallel-t* dir
ln -s "$wrapper_symlink_target" "$shared_cache/parallel-t99"
# 4. Symlinked .worktree-wrappers container
mkdir -p "$shared_cache/v-linkcontainer"
ln -s "$wrapper_symlink_target/.worktree-wrappers" "$shared_cache/v-linkcontainer/.worktree-wrappers"
# 5. Symlinked cache root base via INTENT_SHARED_BUILD_BASE
symlink_base="$work/symlinked-cache-base"
ln -s "$wrapper_symlink_target" "$symlink_base"

alt_home="$work/alt home"
mkdir -p "$alt_home/.cache/intent/cargo-build-dir/v-home/.worktree-wrappers/$wt_key/bin"
(cd "$fixture" && env -u XDG_CACHE_HOME HOME="$alt_home" PATH="$stub_bin:$PATH" "$archive_bash" scripts/workspace-archive.sh) >"$output" 2>&1 \
  || fail "HOME fallback run exited non-zero"
[[ ! -e "$alt_home/.cache/intent/cargo-build-dir/v-home/.worktree-wrappers/$wt_key" ]] \
  || fail "HOME/.cache shared wrapper was not removed"
(cd "$fixture" && XDG_CACHE_HOME="$xdg_cache" INTENT_SHARED_BUILD_BASE="$symlink_base" PATH="$stub_bin:$PATH" "$archive_bash" scripts/workspace-archive.sh) >"$output" 2>&1 \
  || fail "symlinked wrapper/ancestor run exited non-zero"
[[ -L "$shared_cache/.worktree-wrappers/$wt_key" && -f "$wrapper_symlink_target/file" ]] \
  || fail "symlinked wrapper or its target was removed"
[[ -f "$wrapper_symlink_target/.worktree-wrappers/$wt_key/bin/cargo" ]] \
  || fail "symlinked ancestor container was traversed and its target child was removed"
rm "$shared_cache/.worktree-wrappers/$wt_key" "$shared_cache/v-symlinkedvariant" "$shared_cache/parallel-t99" "$shared_cache/v-linkcontainer/.worktree-wrappers" "$symlink_base"
rmdir "$shared_cache/v-linkcontainer"

# A symlinked target is a file to git: neither the link nor its target goes.
ln -s "$shared_target" "$fixture/target"
run_archive || fail "symlinked target run exited non-zero"
[[ -L "$fixture/target" && -d "$shared_target/debug" ]] || fail "symlinked target or its destination was removed"
rm "$fixture/target"

# A host can move each worktree's build output to a build disk that mirrors
# the worktree path (intent-hq/intent#10489:
# /srv/intent-builds/<...>/<workspace>/intent/packages/intentd/target). A link
# whose destination ends in this checkout's own <workspace>/<repo>/<path> is
# this workspace's output: it is emptied and the link kept usable. Any other
# destination is shared and stays.
builds="$temp_dir/builds"
fixture_parent=$(cd "$fixture/.." && pwd -P)
mirror="$builds${fixture_parent}/repo"
mkdir -p "$mirror/target/debug/deps" "$mirror/packages/sub/node_modules/pkg" \
  "$builds/other space/repo/target/debug" "$builds/elsewhere/target/debug"
echo x >"$mirror/target/debug/deps/f"
echo x >"$mirror/packages/sub/node_modules/pkg/f"
ln -s "$mirror/target" "$fixture/target"
ln -s "$mirror/packages/sub/node_modules" "$fixture/packages/sub/node_modules"
run_archive || fail "mirrored build dir run exited non-zero"
[[ ! -e "$mirror/target/debug" ]] || fail "this workspace's external target was not emptied"
[[ ! -e "$mirror/packages/sub/node_modules/pkg" ]] || fail "this workspace's external submodule artifact was not emptied"
[[ -L "$fixture/target" && -d "$fixture/target" ]] || fail "the target link no longer resolves to a directory"
grep -q "$mirror/target" "$output" || fail "output does not name the external directory"
rm "$fixture/target" "$fixture/packages/sub/node_modules"
# Another workspace's mirror, or one that does not mirror this path, stays.
for other in "$builds/other space/repo/target" "$builds/elsewhere/target"; do
  ln -s "$other" "$fixture/target"
  run_archive || fail "foreign external target run exited non-zero"
  [[ -d "$other/debug" ]] || fail "external target $other of another checkout was removed"
  rm "$fixture/target"
done
# A same-named checkout under another root is someone's in-tree target, not a
# build disk mirror.
twin="$temp_dir/elsewhere/work space/repo"
mkdir -p "$twin/target/debug"
git_quiet init -q "$twin"
ln -s "$twin/target" "$fixture/target"
run_archive || fail "same-named checkout run exited non-zero"
[[ -d "$twin/target/debug" ]] || fail "another checkout's in-tree target was removed"
rm "$fixture/target"
# The destination keeps its own mode while it is emptied.
chmod 2775 "$mirror/target"
mkdir -p "$mirror/target/debug" && touch "$mirror/target/.rustc_info.json"
ln -s "$mirror/target" "$fixture/target"
run_archive || fail "mode run exited non-zero"
[[ -z "$(ls -A "$mirror/target")" ]] || fail "the external target was not emptied"
[[ -g "$mirror/target" ]] || fail "emptying the external target reset its mode"
rm "$fixture/target"
# The destination is resolved fully: a mirror reached through another link
# still counts.
ln -s "$mirror" "$builds/alias"
mkdir -p "$mirror/target/debug"
ln -s "$builds/alias/target" "$fixture/target"
run_archive || fail "aliased mirror run exited non-zero"
[[ ! -e "$mirror/target/debug" ]] || fail "a mirror reached through a link was not emptied"
rm "$fixture/target"

# A directory that cannot be removed fails the run so the card shows it.
if [[ "$(id -u)" != 0 ]]; then
  mk target/locked
  chmod 555 "$fixture/target/locked"
  if run_archive; then
    chmod 755 "$fixture/target/locked"
    fail "an unremovable directory did not fail the run"
  fi
  chmod 755 "$fixture/target/locked"
  grep -q 'could not remove' "$output" || fail "the failure does not name the path"
  rm -rf "$fixture/target"
fi

# A git failure is a failure, not a silent "freed 0".
echo junk >"$fixture/.git/index"
if run_archive; then
  fail "a broken git index did not fail the run"
fi

echo "workspace-archive tests passed${WORKSPACE_ARCHIVE_TEST_BASH:+ under $WORKSPACE_ARCHIVE_TEST_BASH}"
[[ -z "${WORKSPACE_ARCHIVE_TEST_BASH:-}" ]] || exit 0

# Stock macOS /bin/bash is 3.2 and runs the archiveScript there, so rerun the
# cases under a real Bash 3 when one can be found; REQUIRE_BASH3 (CI) makes a
# missing one a failure.
# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"
if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  :
elif bash3=$(find_bash3); then
  WORKSPACE_ARCHIVE_TEST_BASH="$bash3" bash "${BASH_SOURCE[0]}"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint))"
else
  echo "workspace-archive tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped"
fi

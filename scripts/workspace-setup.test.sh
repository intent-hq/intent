#!/usr/bin/env bash
#
# Hermetic suite for scripts/workspace-setup.sh (the .intent/config.json
# setupScript). Every network, package-manager and cargo call is a stub on a
# minimal PATH, so this proves the branching: a host with Rust is left alone,
# a fresh node gets rustup + the cargo tools, and a node that cannot install
# them still finishes setup with a clear note. The real installers run in the
# workspace-setup job of .github/workflows/bootstrap-install.yml.

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/workspace-setup.sh"
# The interpreter setup runs under; the Bash 3.2 rerun at the end sets it.
setup_bash="${WORKSPACE_SETUP_TEST_BASH:-$(command -v bash)}"
temp_dir=$(mktemp -d)
trap 'rm -rf "$temp_dir"' EXIT
output="$temp_dir/setup.out"
log="$temp_dir/calls.log"

fail() {
  echo "workspace-setup test failed: $*" >&2
  if [[ -f "$output" ]]; then
    echo "--- setup output ---" >&2
    cat "$output" >&2
  fi
  if [[ -f "$log" ]]; then
    echo "--- recorded calls ---" >&2
    cat "$log" >&2
  fi
  exit 1
}

bash -n "$script" || fail "script does not parse"

# The config must delegate to the script, so the job that runs the real
# setupScript exercises this file.
grep -q 'scripts/workspace-setup.sh' "$repo_root/.intent/config.json" \
  || fail ".intent/config.json setupScript does not run scripts/workspace-setup.sh"

# A stub prebuilt cargo-nextest archive, served by the curl stub.
nextest_src="$temp_dir/nextest-src"
mkdir -p "$nextest_src"
printf '#!/usr/bin/env bash\necho "cargo-nextest $*" >>"$CALL_LOG"\n' >"$nextest_src/cargo-nextest"
chmod +x "$nextest_src/cargo-nextest"
tar -czf "$temp_dir/nextest.tar.gz" -C "$nextest_src" cargo-nextest

# reset_case: a fresh fixture repo, HOME and PATH holding only base tools.
reset_case() {
  case_dir="$temp_dir/case"
  rm -rf "$case_dir"
  fixture="$case_dir/repo"
  bin_dir="$case_dir/bin"
  home="$case_dir/home"
  main_checkout="$case_dir/main"
  mkdir -p "$fixture/scripts" "$bin_dir" "$home" "$main_checkout"
  cp "$script" "$repo_root/scripts/retry.sh" "$fixture/scripts/"
  ln -s "$setup_bash" "$bin_dir/bash"
  for command in sh awk cat chmod cp cut dirname env grep head mkdir mktemp mv rm sed tar gzip uname; do
    ln -s "$(command -v "$command")" "$bin_dir/$command"
  done
  : >"$log"
  : >"$output"
}

stub() {
  rm -f "$bin_dir/$1"
  printf '#!/usr/bin/env bash\n%s\n' "$2" >"$bin_dir/$1"
  chmod +x "$bin_dir/$1"
}

# Stubs that record every call; cargo install drops a binary like the real one.
stub_make() { stub make 'echo "make $*" >>"$CALL_LOG"'; }
stub_git() { stub git 'echo "git $*" >>"$CALL_LOG"'; }
# cargo also records its terminal settings and, like the real one, colors
# its output unless told not to.
cargo_stub_body='echo "cargo $*" >>"$CALL_LOG"
echo "cargo-term progress=${CARGO_TERM_PROGRESS_WHEN:-} color=${CARGO_TERM_COLOR:-}" >>"$CALL_LOG"
[ "${CARGO_TERM_COLOR:-}" = never ] || printf "\033[1;32m   Compiling\033[0m stub\n"
if [ "$1" = install ]; then
  root="${CARGO_INSTALL_ROOT:-${CARGO_HOME:-$HOME/.cargo}}/bin"; mkdir -p "$root"
  printf "#!/usr/bin/env bash\nexit 0\n" >"$root/$2"; chmod +x "$root/$2"
fi'
stub_rust() {
  stub cargo "$cargo_stub_body"
  stub rustup 'echo "rustup $*" >>"$CALL_LOG"'
  stub rustc 'exit 0'
}
stub_cc() { stub cc 'exit 0'; }
# curl -o FILE URL in any order: the rustup installer writes cargo/rustup
# stubs into CARGO_HOME/bin, nexte.st serves the archive above.
stub_curl() {
  stub curl "out=''; url=''
while [ \$# -gt 0 ]; do
  case \"\$1\" in -o) out=\$2; shift 2 ;; http*) url=\$1; shift ;; *) shift ;; esac
done
echo \"curl \$url\" >>\"\$CALL_LOG\"
case \"\$url\" in
  https://sh.rustup.rs)
    cat >\"\$out\" <<'INSTALLER'
echo \"rustup-init \$*\" >>\"\$CALL_LOG\"
bin=\"\${CARGO_HOME:-\$HOME/.cargo}/bin\"; mkdir -p \"\$bin\"
cp \"\$STUB_CARGO\" \"\$bin/cargo\"
printf '#!/usr/bin/env bash\necho \"rustup \$*\" >>\"\$CALL_LOG\"\n' >\"\$bin/rustup\"
chmod +x \"\$bin/cargo\" \"\$bin/rustup\"
INSTALLER
    ;;
  https://get.nexte.st/*) cp \"$temp_dir/nextest.tar.gz\" \"\$out\" ;;
  *) exit 22 ;;
esac"
}
# sudo -n succeeds and runs the command; apt-get installs nothing but records.
stub_root_apt() {
  stub sudo '[ "$1" = -n ] && shift; [ "$1" = true ] && exit 0; exec "$@"'
  stub apt-get 'echo "apt-get $*" >>"$CALL_LOG"'
}

printf '#!/usr/bin/env bash\n%s\n' "$cargo_stub_body" >"$temp_dir/stub-cargo"
chmod +x "$temp_dir/stub-cargo"

run_setup() {
  set +e
  env -i PATH="$bin_dir" HOME="$home" TMPDIR="$case_dir" CALL_LOG="$log" \
    STUB_CARGO="$temp_dir/stub-cargo" RETRY_DELAY=0 MAIN_CHECKOUT="$main_checkout" \
    FAKE_UID="${FAKE_UID:-1000}" \
    "$setup_bash" "$fixture/scripts/workspace-setup.sh" >"$output" 2>&1
  status=$?
  set -e
}

# id reports a non-root user unless a case opts in.
stub_id() { stub id '[ "$1" = -u ] && { echo "$FAKE_UID"; exit 0; }; exit 1'; }

assert_status() { [[ "$status" -eq "$1" ]] || fail "$2: expected exit $1, got $status"; }
assert_called() { grep -qF -- "$1" "$log" || fail "$2: expected call '$1'"; }
assert_not_called() { if grep -qF -- "$1" "$log"; then fail "$2: unexpected call '$1'"; fi; }
assert_output() { grep -qF -- "$1" "$output" || fail "$2: expected output '$1'"; }
assert_no_output() { if grep -qF -- "$1" "$output"; then fail "$2: unexpected output '$1'"; fi; }
assert_no_escapes() { if grep -q "$(printf '\033')" "$output"; then fail "$1: output has ANSI escapes"; fi; }
# assert_step_times STEP...: each step printed a start line and a timed end
# line, and the run ended with its total time.
assert_step_times() {
  local case_name=$1 name
  shift
  for name in "$@"; do
    assert_output "[setup] $name ..." "$case_name"
    grep -qE "^\[setup\] $name done in [0-9]+s\$" "$output" || fail "$case_name: no timed end line for $name"
  done
  grep -qE '^\[setup\] workspace setup complete in [0-9]+s$' "$output" || fail "$case_name: no total time"
}

# 1. A host that already has Rust and the cargo tools: no installer runs.
reset_case
stub_id; stub_make; stub_git; stub_rust; stub_cc; stub_curl
stub cargo-nextest 'exit 0'
stub cargo-sweep 'exit 0'
printf 'X=1\n' >"$main_checkout/.env"
run_setup
assert_status 0 "ready host"
assert_called "make ensure-submodules" "ready host"
assert_not_called "curl" "ready host"
assert_not_called "cargo install" "ready host"
assert_not_called "rustup-init" "ready host"
[[ -f "$fixture/.env" ]] || fail "ready host: .env was not copied from MAIN_CHECKOUT"

# 2. A fresh node without Rust (the exit-127 regression): rustup is installed
#    into HOME with clippy + rustfmt, cargo is on PATH for the rest of the run,
#    cargo-nextest comes from its prebuilt archive and cargo-sweep from cargo.
reset_case
stub_id; stub_make; stub_git; stub_cc; stub_curl
run_setup
assert_status 0 "fresh node"
assert_called "curl https://sh.rustup.rs" "fresh node"
assert_called "rustup-init -y --profile minimal --default-toolchain stable --component clippy --component rustfmt --quiet" "fresh node"
assert_called "curl https://get.nexte.st/" "fresh node"
assert_called "cargo install cargo-sweep --locked --quiet" "fresh node"
assert_not_called "cargo install cargo-nextest" "fresh node"
# Non-TTY output is a plain log: per-step times, no progress bars or colors.
assert_step_times "fresh node" "env files" "system tools" "submodules" "rust toolchain" "cargo-nextest" "cargo-sweep"
assert_called "cargo-term progress=never color=never" "fresh node"
assert_no_escapes "fresh node"
[[ -x "$home/.cargo/bin/cargo-nextest" ]] || fail "fresh node: cargo-nextest not unpacked into ~/.cargo/bin"
[[ -x "$home/.cargo/bin/cargo-sweep" ]] || fail "fresh node: cargo-sweep not installed into ~/.cargo/bin"

# 2b. A second run on that node is a no-op.
: >"$log"
run_setup
assert_status 0 "fresh node rerun"
assert_not_called "curl" "fresh node rerun"
assert_not_called "cargo install" "fresh node rerun"

# 3. A minimal node with root: missing make, curl and a C compiler come from
#    apt (one update, non-interactive), then setup proceeds through make.
reset_case
stub_id; stub_git; stub_root_apt
stub apt-get 'echo "apt-get $*" >>"$CALL_LOG"
case " $* " in *" install "*)
  echo "(Reading database ... 5%"
  echo "W: stub apt warning" >&2
  d=$(dirname "$0")
  for p in "$@"; do case "$p" in
    make) printf "#!/usr/bin/env bash\necho \"make \$*\" >>\"\$CALL_LOG\"\n" >"$d/make"; chmod +x "$d/make" ;;
    curl) cp "$d/curl.real" "$d/curl" ;;
    build-essential) printf "#!/usr/bin/env bash\nexit 0\n" >"$d/cc"; chmod +x "$d/cc" ;;
  esac; done ;;
esac'
stub_curl; mv "$bin_dir/curl" "$bin_dir/curl.real"
run_setup
assert_status 0 "minimal root node"
assert_called "apt-get update" "minimal root node"
assert_called "apt-get install -y" "minimal root node"
for package in make curl ca-certificates build-essential; do
  grep -E "apt-get install .* $package( |$)" "$log" >/dev/null || fail "minimal root node: $package not installed via apt"
done
[[ $(grep -c "apt-get update" "$log") -eq 1 ]] || fail "minimal root node: apt-get update ran more than once"
assert_called "make ensure-submodules" "minimal root node"
assert_called "rustup-init" "minimal root node"
assert_called "cargo install cargo-sweep --locked --quiet" "minimal root node"
assert_called "-o Dpkg::Use-Pty=0" "minimal root node"
assert_no_output "Reading database" "minimal root node"
assert_output "W: stub apt warning" "minimal root node"
assert_step_times "minimal root node" "system tools" "submodules" "rust toolchain" "cargo-nextest" "cargo-sweep"

# 3b. A failed apt install shows dpkg's captured output, then a note.
reset_case
stub_id; stub_git; stub_root_apt
stub apt-get 'echo "apt-get $*" >>"$CALL_LOG"
case " $* " in *" install "*) echo "dpkg: error processing package stub"; exit 100 ;; esac'
run_setup
assert_status 0 "apt failure"
assert_output "dpkg: error processing package stub" "apt failure"
assert_output "NOTE: could not install" "apt failure"

# 4. No root, no curl, no make, no cc: required submodules still initialize
#    through git, Rust is skipped with a clear note, and setup succeeds.
reset_case
stub_id; stub_git
run_setup
assert_status 0 "locked-down node"
assert_called "git submodule update --init --recursive packages/intentd packages/cloudlands-fe" "locked-down node"
assert_output "NOTE: Rust" "locked-down node"
assert_output "make bootstrap-dev-host" "locked-down node"
assert_not_called "cargo" "locked-down node"

# 5. Rust present but no C compiler: cargo-sweep (a source build) is skipped
#    with a note instead of failing setup.
reset_case
stub_id; stub_make; stub_git; stub_rust; stub_curl
stub cargo-nextest 'exit 0'
run_setup
assert_status 0 "no compiler"
assert_not_called "cargo install cargo-sweep" "no compiler"
assert_output "NOTE: cargo-sweep" "no compiler"

# 6. A failed rustup download is a note, not a setup failure.
reset_case
stub_id; stub_make; stub_git; stub_cc
stub curl 'echo "curl $*" >>"$CALL_LOG"; exit 22'
run_setup
assert_status 0 "rustup download failure"
assert_output "NOTE: Rust" "rustup download failure"

# 7. Submodule initialization is required: its failure fails setup.
reset_case
stub_id; stub_git; stub_rust; stub_cc; stub_curl
stub make 'echo "make $*" >>"$CALL_LOG"; exit 2'
run_setup
assert_status 1 "submodule failure"
grep -qE '^\[setup\] submodules failed after [0-9]+s$' "$output" || fail "submodule failure: no timed failure line"
assert_not_called "cargo install" "submodule failure"

# 8. rustup without a working toolchain (a host restored from an image):
#    setup selects stable and adds clippy + rustfmt instead of reinstalling.
reset_case
stub_id; stub_make; stub_git; stub_cc; stub_curl
stub rustup 'echo "rustup $*" >>"$CALL_LOG"'
stub cargo 'echo "cargo $*" >>"$CALL_LOG"; exit 1'
stub cargo-nextest 'exit 0'
stub cargo-sweep 'exit 0'
run_setup
assert_status 0 "rustup without toolchain"
assert_called "rustup --quiet default stable" "rustup without toolchain"
assert_called "rustup --quiet component add clippy rustfmt" "rustup without toolchain"
assert_not_called "rustup-init" "rustup without toolchain"

# 9. Under a terminal (util-linux script provides the PTY; skipped elsewhere)
#    an interactive run keeps cargo's defaults, while an Intent remote machine,
#    whose PTY output is only logged, still gets a plain log.
if script -qec true /dev/null >/dev/null 2>&1; then
  run_setup_pty() {
    local command
    command=$(printf '%q ' env -i PATH="$bin_dir" HOME="$home" TMPDIR="$case_dir" CALL_LOG="$log" \
      STUB_CARGO="$temp_dir/stub-cargo" RETRY_DELAY=0 FAKE_UID=1000 "$@" \
      "$setup_bash" "$fixture/scripts/workspace-setup.sh")
    set +e
    script -qec "$command" /dev/null </dev/null 2>&1 | tr -d '\r' >"$output"
    status=${PIPESTATUS[0]}
    set -e
  }
  reset_case
  stub_id; stub_make; stub_git; stub_rust; stub_cc; stub_curl
  stub cargo-nextest 'exit 0'
  run_setup_pty
  assert_status 0 "interactive terminal"
  assert_called "cargo-term progress= color=" "interactive terminal"
  reset_case
  stub_id; stub_make; stub_git; stub_rust; stub_cc; stub_curl
  stub cargo-nextest 'exit 0'
  run_setup_pty INTENT_REMOTE_MACHINE=1
  assert_status 0 "remote machine terminal"
  assert_called "cargo-term progress=never color=never" "remote machine terminal"
  assert_no_escapes "remote machine terminal"
  assert_step_times "remote machine terminal" "rust toolchain" "cargo-sweep"
else
  echo "workspace-setup tests: util-linux script is unavailable; PTY cases skipped"
fi

# 7. The Node the callback fixture pins (Linux only) is unpacked under
#    ~/.nvm/versions/node once; a checksum mismatch installs nothing and still
#    finishes setup with a note.
if [[ "$(uname -s)" == Linux ]] && command -v sha256sum >/dev/null 2>&1; then
  node_version=24.1.0
  case "$(uname -m)" in aarch64|arm64) node_arch=arm64 ;; *) node_arch=x64 ;; esac
  node_name="node-v$node_version-linux-$node_arch"
  node_src="$temp_dir/node-src/$node_name/bin"
  mkdir -p "$node_src"
  printf '#!/usr/bin/env bash\necho v%s\n' "$node_version" >"$node_src/node"
  chmod +x "$node_src/node"
  tar -czf "$temp_dir/node.tar.gz" -C "$temp_dir/node-src" "$node_name"
  node_sum=$(sha256sum "$temp_dir/node.tar.gz" | cut -d' ' -f1)
  # stub_node_case SHA256: the SHASUMS256.txt line the curl stub serves.
  stub_node_case() {
    local sum=$1
    reset_case
    stub_id; stub_make; stub_git; stub_rust; stub_cc
    stub cargo-nextest 'exit 0'
    stub cargo-sweep 'exit 0'
    ln -s "$(command -v sha256sum)" "$bin_dir/sha256sum"
    mkdir -p "$fixture/packages/intentd/scripts"
    printf '{\n  "node_version": "%s"\n}\n' "$node_version" >"$fixture/packages/intentd/scripts/claude-callback-runtime.json"
    stub curl "out=''; url=''
while [ \$# -gt 0 ]; do
  case \"\$1\" in -o) out=\$2; shift 2 ;; http*) url=\$1; shift ;; *) shift ;; esac
done
echo \"curl \$url\" >>\"\$CALL_LOG\"
case \"\$url\" in
  */$node_name.tar.gz) cp \"$temp_dir/node.tar.gz\" \"\$out\" ;;
  */SHASUMS256.txt) printf '%s  $node_name.tar.gz\n' \"$sum\" >\"\$out\" ;;
  *) exit 22 ;;
esac"
  }
  stub_node_case "$node_sum"
  run_setup
  assert_status 0 "pinned node"
  assert_called "curl https://nodejs.org/dist/v$node_version/$node_name.tar.gz" "pinned node"
  [[ -x "$home/.nvm/versions/node/v$node_version/bin/node" ]] || fail "pinned node: not unpacked under ~/.nvm"
  assert_step_times "pinned node" "pinned node"
  : >"$log"
  run_setup
  assert_status 0 "pinned node rerun"
  assert_not_called "curl" "pinned node rerun"

  # assert_no_node_leftovers CASE: no download, checksum list, staging folder
  # or install is left behind.
  assert_no_node_leftovers() {
    local leftover
    [[ ! -e "$home/.nvm/versions/node/v$node_version" ]] || fail "$1: a bad download was installed"
    for leftover in "$case_dir"/node.* "$case_dir"/node-sums.* "$home/.nvm/versions/node"/.v*; do
      [[ ! -e "$leftover" ]] || fail "$1: left $leftover behind"
    done
  }

  stub_node_case "$(printf '0%.0s' $(seq 64))"
  run_setup
  assert_status 0 "pinned node checksum mismatch"
  assert_output "Node $node_version could not be installed" "pinned node checksum mismatch"
  assert_no_node_leftovers "pinned node checksum mismatch"

  # A tarball that matches its checksum but does not unpack (a truncated
  # mirror file) installs nothing and leaves no staging folder.
  printf 'not a tarball' >"$temp_dir/node.tar.gz"
  stub_node_case "$(sha256sum "$temp_dir/node.tar.gz" | cut -d' ' -f1)"
  run_setup
  assert_status 0 "pinned node bad tarball"
  assert_output "Node $node_version could not be installed" "pinned node bad tarball"
  assert_no_node_leftovers "pinned node bad tarball"

  # A version folder without bin/node (an interrupted nvm install) is left
  # alone: nothing is downloaded and nothing is deleted.
  stub_node_case "$node_sum"
  mkdir -p "$home/.nvm/versions/node/v$node_version/lib"
  run_setup
  assert_status 0 "pinned node partial folder"
  assert_output "exists without bin/node" "pinned node partial folder"
  assert_not_called "curl https://nodejs.org" "pinned node partial folder"
  [[ -d "$home/.nvm/versions/node/v$node_version/lib" ]] || fail "pinned node: deleted a folder it did not create"
fi

# 10. Missing origin/main refs are fetched in the monorepo and initialized
#     submodules (skipping uninitialized ones), skipped on rerun once present,
#     and non-fatal when offline or unreachable.
real_git=$(command -v git)
real_git_env() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com \
    GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com \
    "$real_git" "$@"
}

make_bare_origin() {
  local bare=$1 seed=$2
  real_git_env init --bare -q "$bare"
  real_git_env -C "$bare" symbolic-ref HEAD refs/heads/main
  real_git_env init -q "$seed"
  real_git_env -C "$seed" symbolic-ref HEAD refs/heads/main
  printf 'seed\n' >"$seed/README.md"
  real_git_env -C "$seed" add README.md
  real_git_env -C "$seed" commit -q -m "initial"
  real_git_env -C "$seed" push -q "$bare" HEAD:refs/heads/main
}

init_checkout_without_origin_main() {
  local dir=$1 origin_url=$2 refspec=${3:-+refs/heads/*:refs/remotes/origin/*}
  mkdir -p "$dir"
  real_git_env init -q "$dir"
  real_git_env -C "$dir" remote add origin "$origin_url"
  real_git_env -C "$dir" config remote.origin.fetch "$refspec"
}

stub_recording_git() {
  stub git "echo \"git \$*\" >>\"\$CALL_LOG\"
exec env GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \"$real_git\" \"\$@\""
}

# 10a. Absent origin/main is fetched in the monorepo and initialized submodule
#      (even with a single-branch refspec), while uninitialized submodules are skipped.
reset_case
stub_id; stub_make; stub_recording_git; stub_rust; stub_cc; stub_curl
stub cargo-nextest 'exit 0'
stub cargo-sweep 'exit 0'
origin_mono="$case_dir/origin-mono.git"
origin_sub="$case_dir/origin-sub.git"
make_bare_origin "$origin_mono" "$case_dir/seed-mono"
make_bare_origin "$origin_sub" "$case_dir/seed-sub"
mono_sha=$(real_git_env -C "$origin_mono" rev-parse refs/heads/main)
sub_sha=$(real_git_env -C "$origin_sub" rev-parse refs/heads/main)
init_checkout_without_origin_main "$fixture" "$origin_mono"
init_checkout_without_origin_main "$fixture/packages/sub-init" "$origin_sub" "+refs/heads/feature:refs/remotes/origin/feature"
mkdir -p "$fixture/packages/sub-uninit"
cat >"$fixture/.gitmodules" <<EOF
[submodule "packages/sub-init"]
	path = packages/sub-init
	url = $origin_sub
[submodule "packages/sub-uninit"]
	path = packages/sub-uninit
	url = $case_dir/origin-uninit.git
EOF
run_setup
assert_status 0 "fetch missing origin/main"
assert_step_times "fetch missing origin/main" "origin/main refs"
assert_output "fetching origin/main in monorepo" "fetch missing origin/main"
assert_output "fetching origin/main in packages/sub-init" "fetch missing origin/main"
assert_no_output "NOTE:" "fetch missing origin/main"
[[ "$(real_git_env -C "$fixture" rev-parse refs/remotes/origin/main)" == "$mono_sha" ]] \
  || fail "fetch missing origin/main: monorepo origin/main was not created"
[[ "$(real_git_env -C "$fixture/packages/sub-init" rev-parse refs/remotes/origin/main)" == "$sub_sha" ]] \
  || fail "fetch missing origin/main: submodule origin/main was not created"
assert_not_called "packages/sub-uninit" "fetch missing origin/main"
[[ ! -e "$fixture/packages/sub-uninit/.git" ]] \
  || fail "fetch missing origin/main: uninitialized submodule was touched"

# 10b. Once refs/remotes/origin/main exists, setup skips fetching even when the
#      origin remote is unreachable.
rm -rf "$origin_mono" "$origin_sub"
: >"$log"
run_setup
assert_status 0 "origin/main already present"
assert_not_called " fetch " "origin/main already present"
assert_no_output "fetching origin/main" "origin/main already present"
assert_no_output "NOTE:" "origin/main already present"

# 10c. Offline / unreachable origins log a clear note, do not fail setup, and
#      do not block fetching remaining reachable submodules.
reset_case
stub_id; stub_make; stub_recording_git; stub_rust; stub_cc; stub_curl
stub cargo-nextest 'exit 0'
stub cargo-sweep 'exit 0'
origin_ok="$case_dir/origin-ok.git"
make_bare_origin "$origin_ok" "$case_dir/seed-ok"
ok_sha=$(real_git_env -C "$origin_ok" rev-parse refs/heads/main)
init_checkout_without_origin_main "$fixture" "$case_dir/missing-mono.git"
init_checkout_without_origin_main "$fixture/packages/sub-offline" "$case_dir/missing-sub.git"
init_checkout_without_origin_main "$fixture/packages/sub-online" "$origin_ok"
cat >"$fixture/.gitmodules" <<EOF
[submodule "packages/sub-offline"]
	path = packages/sub-offline
	url = $case_dir/missing-sub.git
[submodule "packages/sub-online"]
	path = packages/sub-online
	url = $origin_ok
EOF
run_setup
assert_status 0 "offline origin/main"
assert_step_times "offline origin/main" "origin/main refs"
assert_output "NOTE: could not fetch origin/main in monorepo" "offline origin/main"
assert_output "NOTE: could not fetch origin/main in packages/sub-offline" "offline origin/main"
assert_no_output "could not fetch origin/main in packages/sub-online" "offline origin/main"
[[ "$(real_git_env -C "$fixture/packages/sub-online" rev-parse refs/remotes/origin/main)" == "$ok_sha" ]] \
  || fail "offline origin/main: reachable submodule was not fetched after offline failure"

echo "workspace-setup tests passed under $("$setup_bash" -c 'echo "bash $BASH_VERSION"')"
[[ -z "${WORKSPACE_SETUP_TEST_BASH:-}" ]] || exit 0

# Stock macOS /bin/bash is 3.2 and runs the setupScript there, so rerun the
# cases under a real Bash 3 when one can be found; REQUIRE_BASH3 (CI) makes a
# missing one a failure.
# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"
if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  :
elif bash3=$(find_bash3); then
  WORKSPACE_SETUP_TEST_BASH="$bash3" bash "${BASH_SOURCE[0]}"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint))"
else
  echo "workspace-setup tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped"
fi

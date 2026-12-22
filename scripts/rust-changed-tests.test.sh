#!/usr/bin/env bash

set -euo pipefail

# Monorepo-owned changed-tests behaviour only: the `make test-changed` and
# `make coverage-changed` recipes wrapping intentd's scripts/changed-tests.sh,
# and the --runner hand-off into scripts/resumable_nextest.py (record/resume).
# The path -> crate mapping, fallback and grouping cases live in intentd's
# scripts/test-changed-tests.sh.

# The caller's environment must not steer the recipes under test (a shell with
# BASE=HEAD or DRY_RUN=1 exported would change every expected argv), so the
# suite reruns itself with only the shared allow-list and its Bash 3 knobs.
# shellcheck source=scripts/make-fixture-env.sh
. "$(dirname "${BASH_SOURCE[0]}")/make-fixture-env.sh"
make_fixture_env_reexec --forward REQUIRE_BASH3 --forward BASH3_BIN --forward BASH3_CACHE_DIR \
  --forward XDG_CACHE_HOME --forward RUST_CHANGED_TESTS_TEST_BASH -- "${BASH_SOURCE[0]}" "$@"

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
intentd_script="$repo_root/packages/intentd/scripts/changed-tests.sh"
# The interpreter the intentd script runs under (its `#!/usr/bin/env bash`
# resolves to $bin_dir/bash) defaults to the one running this suite; the Bash
# 3.2 compatibility pass at the end re-executes the suite with a real Bash 3.
script_bash=${RUST_CHANGED_TESTS_TEST_BASH:-$BASH}
temp_dir=$(cd "$(mktemp -d)" && pwd -P)
bin_dir="$temp_dir/bin"
mkdir -p "$bin_dir"
trap 'rm -rf "$temp_dir"' EXIT

fail() {
  echo "rust-changed-tests test failed: $*" >&2
  exit 1
}

[[ -f "$intentd_script" ]] \
  || fail "$intentd_script is missing; initialize the intentd submodule (git submodule update --init packages/intentd)"

ln -s "$script_bash" "$bin_dir/bash"
# env: changed-tests.sh starts every test child (cargo, llvm-cov, the --runner
# exec) through env to restore the caller's LC_ALL (intentd#2720).
for command in dirname env mktemp rm sort grep; do
  ln -s "$(command -v "$command")" "$bin_dir/$command"
done
# python3 runs the real record-writing runner in the end-to-end cases below;
# those are skipped when it is missing.
python3=$(command -v python3 2>/dev/null) || python3=""
[[ -z "$python3" ]] || ln -s "$python3" "$bin_dir/python3"
ln -s "$(command -v git)" "$bin_dir/git"
ln -s "$(command -v node)" "$bin_dir/node"

# Stub cargo: every invocation is appended to CARGO_TEST_LOG as "<cwd>: <argv>";
# the subcommand named by CARGO_STUB_MISSING fails like an uninstalled cargo
# subcommand (`cargo llvm-cov --version` without cargo-llvm-cov), everything
# else exits 0.
cat >"$bin_dir/cargo" <<'SH'
#!/usr/bin/env bash
printf '%s: %s\n' "$PWD" "$*" >>"$CARGO_TEST_LOG"
if [[ "${1-}" == build && "$*" == *intentd-router* ]]; then
  echo '{"reason":"compiler-artifact","target":{"name":"intent-store"},"executable":null}'
  echo '{"reason":"compiler-artifact","target":{"name":"intentd-router"},"executable":"/built/intentd-router"}'
  echo '{"reason":"build-finished","success":true}'
fi
if [[ -n "${CARGO_STUB_MISSING-}" && "${1-}" == "$CARGO_STUB_MISSING" ]]; then
  echo "error: no such command: $1" >&2
  exit 101
fi
SH
chmod +x "$bin_dir/cargo"

# Stub make, standing in for the recipe's $(MAKE) re-entry: records its argv.
cat >"$bin_dir/make-stub" <<'SH'
#!/usr/bin/env bash
{ echo "make:"; printf '%s\n' "$@"; } >>"$PLANNER_TEST_LOG"
printf '%s\n' "${MAKEFLAGS-}" >"$PLANNER_TEST_LOG.makeflags"
SH
chmod +x "$bin_dir/make-stub"

export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid

# The recipes run from a copy of the real Makefile in a checkout whose path
# carries an apostrophe (the runner line must hand such paths over as whole
# words; nested quotes used to make the recipe itself fail to parse with exit
# 2). make -n cannot check this: the test-changed logical line contains
# $(MAKE), so -n executes it anyway. A stub planner in place of intentd's
# scripts/changed-tests.sh records its argv, the knobs the recipe exports and,
# when NEXTEST_RUNNER is set, the words the script's eval would hand the
# runner. The Makefile prepends the rustup-pinned cargo dir and CARGO_BIN_DIR
# (default ~/.cargo/bin) to every recipe's PATH, so a host cargo would outrank
# the stub; pointing CARGO_BIN_DIR at the stub dir and blanking RUSTUP_CARGO
# keeps the preflights hermetic on any host.
mk="$temp_dir/reviewer's checkout"
mkdir -p "$mk/scripts" "$mk/packages/intentd/scripts" "$mk/packages/intentd/.git"
cp "$repo_root/Makefile" "$mk/Makefile"
cp "$repo_root/scripts/check_watch_capacity.py" "$mk/scripts/"
cp "$repo_root/scripts/intentd_tree_preflight.py" "$mk/scripts/"
# The Postgres feature hint logs its argv; HINT_STUB_EXIT makes it fail.
cat >"$mk/scripts/postgres_store_hint.py" <<'PY'
import os, sys
with open(os.environ["PLANNER_TEST_LOG"] + ".hint", "a") as log:
    log.write("\n".join(sys.argv[1:]) + "\n")
sys.exit(int(os.environ.get("HINT_STUB_EXIT", "0")))
PY
# PG=1's scratch Postgres wrapper logs its own argv, then runs the rest.
cat >"$mk/scripts/scratch_postgres.py" <<'PY'
import os, sys
split = sys.argv.index("--")
with open(os.environ["PLANNER_TEST_LOG"] + ".scratch", "a") as log:
    log.write("\n".join(sys.argv[1:split]) + "\n")
os.execvp(sys.argv[split + 1], sys.argv[split + 1:])
PY
cat >"$mk/packages/intentd/scripts/changed-tests.sh" <<'SH'
#!/usr/bin/env bash
{
  echo "call:"
  printf '%s\n' "$@"
  for knob in BASE DRY_RUN BUILD_JOBS TEST_THREADS NEXTEST_SHOW_PROGRESS CARGO_TERM_PROGRESS_WHEN; do
    printf 'env %s=%s\n' "$knob" "${!knob-}"
  done
  [[ -z "${INTENTD_ROUTER_BIN-}" ]] || echo "router: $INTENTD_ROUTER_BIN"
  if [[ -n "${NEXTEST_RUNNER-}" ]]; then
    eval "set -- $NEXTEST_RUNNER"
    echo "runner:"
    printf '%s\n' "$@"
  fi
} >>"$PLANNER_TEST_LOG"
exit "${PLANNER_STUB_EXIT:-0}"
SH
chmod +x "$mk/packages/intentd/scripts/changed-tests.sh"

make_bin=$(command -v make 2>/dev/null) || make_bin=""

# Env prefixes on the call (PLANNER_STUB_EXIT=3 run_make ...) reach the stubs;
# make variables go on the command line after the target.
run_make() {
  : >"$temp_dir/planner.log"
  : >"$temp_dir/planner.log.hint"
  : >"$temp_dir/planner.log.scratch"
  : >"$temp_dir/cargo.log"
  set +e
  PATH="$bin_dir" PLANNER_TEST_LOG="$temp_dir/planner.log" CARGO_TEST_LOG="$temp_dir/cargo.log" \
    "$make_bin" -C "$mk" --no-print-directory "$@" CARGO_BIN_DIR="$bin_dir" RUSTUP_CARGO= \
    >"$temp_dir/stdout" 2>"$temp_dir/stderr" </dev/null
  status=$?
  set -e
  stdout=$(<"$temp_dir/stdout")
  stderr=$(<"$temp_dir/stderr")
  planner_log=$(<"$temp_dir/planner.log")
  cargo_log=$(<"$temp_dir/cargo.log")
  hint_log=$(<"$temp_dir/planner.log.hint")
  scratch_log=$(<"$temp_dir/planner.log.scratch")
}

expect_make_ok() {
  [[ "$status" -eq 0 ]] || fail "$case_name: make exited $status: $stderr"
}

# $1 = the planner argv line(s), $2.. = the knob values in the stub's order.
expect_planner() {
  local expected="call:"$'\n'"$1" knob
  shift
  for knob in BASE DRY_RUN BUILD_JOBS TEST_THREADS NEXTEST_SHOW_PROGRESS CARGO_TERM_PROGRESS_WHEN; do
    expected+=$'\n'"env $knob=$1"
    shift
  done
  [[ "$planner_log" == "$expected"* ]] || fail "$case_name: planner log was"$'\n'"$planner_log"$'\n'"expected to start with"$'\n'"$expected"
}

if [[ -z "$make_bin" ]]; then
  echo "rust-changed-tests tests: make not found; Makefile recipe cases skipped"
else
  case_name="test-changed recipe survives an apostrophe in GATE_CACHE_DIR"
  run_make test-changed GATE_CACHE_DIR="$mk/gate runs" RESUME=1
  expect_make_ok
  [[ "$cargo_log" == *": nextest --version" ]] \
    || fail "$case_name: stub cargo did not serve the preflight; cargo log: '$cargo_log'"
  expect_planner "" "" "" -2 -2 none never
  expected="runner:"$'\n'"python3"$'\n'"scripts/resumable_nextest.py"$'\n'"--repo-root"$'\n'"$mk"$'\n'"--intentd-dir"$'\n'"packages/intentd"$'\n'"--cache-dir"$'\n'"$mk/gate runs"$'\n'"--resume"$'\n'"1"$'\n'"--force"$'\n'"0"$'\n'"--no-fail-fast"$'\n'"0"
  [[ "$planner_log" == *$'\n'"$expected" ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"$'\n'"expected to end with"$'\n'"$expected"

  case_name="test-changed recipe passes BASE, DRY_RUN, BUILD_JOBS, TEST_THREADS and GATE_FORCE through"
  run_make test-changed BASE=other DRY_RUN=1 BUILD_JOBS=2 TEST_THREADS=1 GATE_FORCE=1
  expect_make_ok
  expect_planner "" other 1 2 1 none never
  [[ "$planner_log" == *$'\n'"--resume"$'\n'"0"$'\n'"--force"$'\n'"1"$'\n'"--no-fail-fast"$'\n'"0" ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"
  [[ "$stdout" != *"NO_FAIL_FAST=1"* ]] || fail "$case_name: knob line printed with NO_FAIL_FAST unset: $stdout"

  no_fail_fast_line="[test-changed] NO_FAIL_FAST=1: nextest runs with --no-fail-fast"
  # The branch's Postgres store tests need a feature test-changed never
  # enables; the hint names them (intentd#3672) and cannot fail the run.
  case_name="test-changed recipe runs the Postgres feature hint with its BASE"
  expected_hint="--label"$'\n'"test-changed"$'\n'"--intentd-dir"$'\n'"packages/intentd"$'\n'"--base"$'\n'"other"
  [[ "$hint_log" == "$expected_hint" ]] || fail "$case_name: hint argv was"$'\n'"$hint_log"
  HINT_STUB_EXIT=1 run_make test-changed
  expect_make_ok
  [[ "$hint_log" == *$'\n'"--base"$'\n'"origin/main" ]] || fail "$case_name: default base missing: $hint_log"
  expect_planner "" "" "" -2 -2 none never

  # PG=1 runs the planned tests inside one throwaway Postgres; DRY_RUN=1
  # only prints the plan, so it starts none.
  case_name="test-changed PG=1 wraps the planner in the scratch Postgres"
  run_make test-changed PG=1 FEATURES=intent-store/postgres
  expect_make_ok
  [[ "$scratch_log" == "--label"$'\n'"test-changed" ]] || fail "$case_name: scratch argv was '$scratch_log'"
  expect_planner "--features"$'\n'"intent-store/postgres" "" "" -2 -2 none never
  case_name="test-changed PG=1 under DRY_RUN=1 starts no Postgres"
  run_make test-changed PG=1 FEATURES=intent-store/postgres DRY_RUN=1
  expect_make_ok
  [[ -z "$scratch_log" ]] || fail "$case_name: scratch ran: '$scratch_log'"
  case_name="test-changed PG=1 without a postgres FEATURES is refused"
  run_make test-changed PG=1
  [[ "$status" -ne 0 && "$stderr" == *"FEATURES=intent-store/postgres"* ]] || fail "$case_name: status $status, stderr: $stderr"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"
  # An exported PG=1 was dropped without a word, so a run reported as
  # Postgres skipped every Postgres test (intentd#4594).
  for knob in PG=1 FEATURES=intent-store/postgres LINTS=0; do
    case_name="test-changed refuses $knob from the environment"
    export "${knob?}"
    run_make test-changed
    unset "${knob%%=*}"
    [[ "$status" -ne 0 && "$stderr" == *"pass $knob as a make argument"* ]] || fail "$case_name: status $status, stderr: $stderr"
    [[ -z "$planner_log$scratch_log$cargo_log" ]] || fail "$case_name: work ran: $planner_log$scratch_log$cargo_log"
  done
  # replica_two_process_e2e spawns the intentd-router binary, which a plan
  # for intentd-server alone never builds.
  router_build="packages/intentd: build -p intentd-router --bin intentd-router --features postgres -j 3 --message-format=json-render-diagnostics"
  case_name="test-changed PG=1 with the server feature builds the router binary first"
  run_make test-changed PG=1 FEATURES=intentd-server/postgres BUILD_JOBS=3
  expect_make_ok
  [[ "$cargo_log" == *"$router_build" ]] || fail "$case_name: cargo log: '$cargo_log'"
  [[ "$stdout" == *"builds intentd-router"* ]] || fail "$case_name: no note: $stdout"
  # The runner tests in its own --target-dir, so the binary goes by path.
  [[ "$planner_log" == *$'\n'"router: /built/intentd-router"$'\n'* ]] || fail "$case_name: planner log: $planner_log"
  for args in "FEATURES=intentd-server/postgres BUILD_JOBS=3" "PG=1 FEATURES=intent-store/postgres BUILD_JOBS=3" \
    "PG=1 FEATURES=intentd-server/postgres DRY_RUN=1 BUILD_JOBS=3"; do
    case_name="test-changed $args builds no router binary"
    # shellcheck disable=SC2086 # one make argument per word
    run_make test-changed $args
    expect_make_ok
    [[ "$cargo_log" != *"intentd-router"* && "$planner_log" != *"router: "* ]] || fail "$case_name: cargo log: '$cargo_log'"
  done

  case_name="test-changed recipe passes NO_FAIL_FAST=1 through without announcing it outside DRY_RUN"
  run_make test-changed NO_FAIL_FAST=1
  expect_make_ok
  [[ "$planner_log" == *$'\n'"--force"$'\n'"0"$'\n'"--no-fail-fast"$'\n'"1" ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"
  [[ "$stdout" != *"$no_fail_fast_line"* ]] || fail "$case_name: knob line printed outside DRY_RUN: $stdout"

  case_name="test-changed recipe announces NO_FAIL_FAST=1 under DRY_RUN=1"
  run_make test-changed DRY_RUN=1 NO_FAIL_FAST=1
  expect_make_ok
  [[ "$stdout" == *"$no_fail_fast_line"* ]] || fail "$case_name: knob line missing: $stdout"
  [[ "$planner_log" == *$'\n'"--no-fail-fast"$'\n'"1" ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"

  # Exit 3 (build-wide change) defers to the full `make test`: announced only
  # under DRY_RUN=1, re-entered through $(MAKE) otherwise. Any other failure
  # is the recipe's own.
  case_name="test-changed recipe announces the fallback under DRY_RUN=1"
  PLANNER_STUB_EXIT=3 run_make test-changed DRY_RUN=1 MAKE="$bin_dir/make-stub"
  expect_make_ok
  [[ "$stdout" == *"[test-changed] DRY_RUN: would fall back to the full 'make test'" ]] || fail "$case_name: stdout: $stdout"
  [[ "$planner_log" != *"make:"* ]] || fail "$case_name: re-entered make: $planner_log"

  case_name="test-changed recipe falls back to the full make test on exit 3"
  PLANNER_STUB_EXIT=3 run_make test-changed MAKE="$bin_dir/make-stub"
  expect_make_ok
  [[ "$stdout" == *"[test-changed] falling back to the full 'make test'" ]] || fail "$case_name: stdout: $stdout"
  [[ "$planner_log" == *$'\n'"make:"$'\n'"--no-print-directory"$'\n'"test" ]] || fail "$case_name: make re-entry argv was"$'\n'"$planner_log"

  # make test takes no FEATURES, so a build-wide change with FEATURES falls
  # back to the whole workspace through test-select, which builds with them
  # (its runner argv is pinned by scripts/test_test_select_target.py), with
  # LINTS=0: all() already runs every source lint.
  case_name="test-changed recipe keeps FEATURES on the full-suite fallback"
  PLANNER_STUB_EXIT=3 run_make test-changed MAKE="$bin_dir/make-stub" "FEATURES=intentd-server/postgres,a'b"
  expect_make_ok
  [[ "$stdout" == *"[test-changed] falling back to the full suite with FEATURES='intentd-server/postgres a'\\''b': make test-select E='all()'"* ]] || fail "$case_name: stdout: $stdout"
  [[ "$planner_log" == *$'\n'"make:"$'\n'"--no-print-directory"$'\n'"test-select"$'\n'"E=all()"$'\n'"FEATURES=intentd-server/postgres a'b"$'\n'"LINTS=0" ]] || fail "$case_name: make re-entry argv was"$'\n'"$planner_log"
  PLANNER_STUB_EXIT=3 run_make test-changed DRY_RUN=1 MAKE="$bin_dir/make-stub" FEATURES=intentd-server/postgres
  expect_make_ok
  [[ "$stdout" == *"[test-changed] DRY_RUN: would fall back to the full suite with FEATURES='intentd-server/postgres': make test-select E='all()'" ]] || fail "$case_name: dry-run stdout: $stdout"
  [[ "$planner_log" != *"make:"* ]] || fail "$case_name: dry run re-entered make: $planner_log"

  case_name="test-changed recipe propagates other planner failures"
  PLANNER_STUB_EXIT=5 run_make test-changed MAKE="$bin_dir/make-stub"
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stderr" == *"Error 5"* ]] || fail "$case_name: stderr: $stderr"
  [[ "$stdout" != *"falling back"* && "$planner_log" != *"make:"* ]] || fail "$case_name: fell back: $stdout $planner_log"

  case_name="coverage-changed recipe passes --instrumented and the knobs"
  run_make coverage-changed BASE=other BUILD_JOBS=2 TEST_THREADS=1
  expect_make_ok
  [[ "$cargo_log" == *": nextest --version"$'\n'*": llvm-cov --version" ]] \
    || fail "$case_name: stub cargo did not serve both preflights; cargo log: '$cargo_log'"
  expect_planner "--instrumented" other "" 2 1 none never
  [[ "$planner_log" != *"runner:"* ]] || fail "$case_name: NEXTEST_RUNNER was set: $planner_log"

  case_name="coverage-changed recipe fails without cargo-llvm-cov"
  CARGO_STUB_MISSING=llvm-cov run_make coverage-changed
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stdout" == *"[coverage-changed] ERROR: cargo-llvm-cov is not installed"* ]] || fail "$case_name: stdout: $stdout"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"

  case_name="coverage-changed recipe skips the preflight under DRY_RUN=1"
  CARGO_STUB_MISSING=llvm-cov run_make coverage-changed DRY_RUN=1
  expect_make_ok
  [[ -z "$cargo_log" ]] || fail "$case_name: cargo was invoked: $cargo_log"
  expect_planner "--instrumented" "" 1 -2 -2 none never

  # FEATURES reaches the planner as --features (intentd's changed-tests.sh
  # puts it in the plans of the crates that have it) and the Postgres hint,
  # as for test-select; an exported FEATURES fails there too.
  case_name="test-changed recipe passes FEATURES to the planner and the hint"
  run_make test-changed DRY_RUN=1 FEATURES=intentd-server/postgres
  expect_make_ok
  expect_planner "--features"$'\n'"intentd-server/postgres" "" 1 -2 -2 none never
  [[ "$hint_log" == *$'\n'"--features"$'\n'"intentd-server/postgres" ]] || fail "$case_name: hint argv was"$'\n'"$hint_log"

  case_name="test-changed recipe passes a FEATURES list with an apostrophe as one word"
  run_make test-changed "FEATURES=intent-store/postgres,a'b"
  expect_make_ok
  expect_planner "--features"$'\n'"intent-store/postgres a'b" "" "" -2 -2 none never

  case_name="coverage-changed recipe passes FEATURES to the planner"
  run_make coverage-changed DRY_RUN=1 FEATURES=' intentd-server/postgres , '
  expect_make_ok
  expect_planner "--instrumented"$'\n'"--features"$'\n'"intentd-server/postgres" "" 1 -2 -2 none never

  # HERMETIC=1 wraps the runner in intentd's no-provider-CLI sandbox script
  # (intentd#2551), after a Linux + bwrap preflight that runs before planning.
  # Until here PATH has no uname or bwrap, so the earlier cases ran with the
  # off-Linux default HERMETIC=0. Every run prints one line naming its mode.
  hermetic_off_default="[test-changed] HERMETIC=0 (default on this host; hermetic mode needs Linux with a working bwrap): tests see this host's provider CLIs, unlike CI"
  case_name="test-changed recipe defaults to HERMETIC=0 without uname or bwrap"
  run_make test-changed
  expect_make_ok
  [[ "$stdout" == *"$hermetic_off_default"* ]] || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"

  printf '#!/usr/bin/env bash\necho Linux\n' >"$bin_dir/uname"
  printf '#!/usr/bin/env bash\nexit 0\n' >"$bin_dir/bwrap"
  chmod +x "$bin_dir/uname" "$bin_dir/bwrap"
  hermetic_line="[test-changed] HERMETIC=1 (set explicitly; HERMETIC=0 opts out): tests run with every provider CLI hidden, as on CI (packages/intentd/scripts/test-without-provider-clis.sh)"
  hermetic_default_line="[test-changed] HERMETIC=1 (default on this host; HERMETIC=0 opts out): tests run with every provider CLI hidden, as on CI (packages/intentd/scripts/test-without-provider-clis.sh)"
  hermetic_runner="runner:"$'\n'"env"$'\n'"INTENT_GATE_HERMETIC=1"$'\n'"CARGO_BUILD_JOBS="

  case_name="test-changed recipe wraps the runner under HERMETIC=1"
  run_make test-changed HERMETIC=1 BUILD_JOBS=3
  expect_make_ok
  [[ "$stdout" == *"$hermetic_line"* ]] || fail "$case_name: mode not announced: $stdout"
  expected="runner:"$'\n'"env"$'\n'"INTENT_GATE_HERMETIC=1"$'\n'"CARGO_BUILD_JOBS=3"$'\n'"bash"$'\n'"packages/intentd/scripts/test-without-provider-clis.sh"$'\n'"python3"$'\n'"scripts/resumable_nextest.py"$'\n'"--repo-root"$'\n'"$mk"
  [[ "$planner_log" == *"$expected"* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"

  case_name="test-changed recipe defaults to HERMETIC=1 on Linux with a working bwrap"
  run_make test-changed
  expect_make_ok
  [[ "$stdout" == *"$hermetic_default_line"* ]] || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"$hermetic_runner"* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"

  case_name="test-changed recipe announces the HERMETIC=1 default under DRY_RUN=1"
  run_make test-changed DRY_RUN=1
  expect_make_ok
  [[ "$stdout" == *"$hermetic_default_line"* ]] || fail "$case_name: stdout: $stdout"

  case_name="HERMETIC=0 opts out on a host that defaults to HERMETIC=1"
  run_make test-changed HERMETIC=0
  expect_make_ok
  [[ "$stdout" == *"[test-changed] HERMETIC=0 (set explicitly; "*"tests see this host's provider CLIs, unlike CI"* ]] \
    || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* && "$stdout" != *"HERMETIC=1"* ]] \
    || fail "$case_name: runner argv was"$'\n'"$planner_log"

  case_name="HERMETIC=0 from the environment opts out too"
  HERMETIC=0 run_make test-changed
  expect_make_ok
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* && "$stdout" != *"HERMETIC=1"* ]] \
    || fail "$case_name: runner argv was"$'\n'"$planner_log"

  # A nested container can allow a plain mount namespace but refuse the fresh
  # /proc the wrapper mounts: the default must probe the wrapper's namespaces.
  case_name="test-changed recipe defaults to HERMETIC=0 when bwrap cannot mount the wrapper's /proc"
  printf '#!/usr/bin/env bash\n[ "$*" = "--dev-bind / / true" ] && exit 0\necho "bwrap: Can'"'"'t mount proc on /newroot/proc: Operation not permitted" >&2; exit 1\n' >"$bin_dir/bwrap"
  run_make test-changed
  expect_make_ok
  [[ "$stdout" == *"$hermetic_off_default"* ]] || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"

  case_name="test-changed recipe defaults to HERMETIC=0 when bwrap cannot create a sandbox"
  printf '#!/usr/bin/env bash\necho "bwrap: setting up uid map: Permission denied" >&2; exit 1\n' >"$bin_dir/bwrap"
  run_make test-changed
  expect_make_ok
  [[ "$stdout" == *"$hermetic_off_default"* ]] || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"
  printf '#!/usr/bin/env bash\nexit 0\n' >"$bin_dir/bwrap"

  case_name="test-changed recipe announces HERMETIC=1 under DRY_RUN=1"
  run_make test-changed HERMETIC=1 DRY_RUN=1
  expect_make_ok
  [[ "$stdout" == *"$hermetic_line"* ]] || fail "$case_name: stdout: $stdout"

  case_name="test-changed recipe carries HERMETIC=1 into the full make test fallback"
  PLANNER_STUB_EXIT=3 run_make test-changed HERMETIC=1 MAKE="$bin_dir/make-stub"
  expect_make_ok
  [[ "$(<"$temp_dir/planner.log.makeflags")" == *"HERMETIC=1"* ]] \
    || fail "$case_name: MAKEFLAGS were: $(<"$temp_dir/planner.log.makeflags")"

  case_name="test-changed recipe refuses HIDE_NODE=1 with HERMETIC=1 before planning"
  run_make test-changed HERMETIC=1 HIDE_NODE=1
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stderr" == *"[test-changed] ERROR: HIDE_NODE=1 is not supported with HERMETIC=1"*"or pass HERMETIC=0"* ]] || fail "$case_name: stderr: $stderr"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"

  case_name="test-changed recipe refuses HERMETIC=1 without bwrap before planning"
  rm -f "$bin_dir/bwrap"
  run_make test-changed HERMETIC=1
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stderr" == *"[test-changed] ERROR: HERMETIC=1 needs bwrap"* ]] || fail "$case_name: stderr: $stderr"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"

  case_name="test-changed recipe refuses HERMETIC=1 off Linux before planning"
  printf '#!/usr/bin/env bash\necho Darwin\n' >"$bin_dir/uname"
  run_make test-changed HERMETIC=1
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stderr" == *"[test-changed] ERROR: HERMETIC=1 is Linux only"* ]] || fail "$case_name: stderr: $stderr"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"

  case_name="test-changed recipe defaults to HERMETIC=0 off Linux even with bwrap"
  printf '#!/usr/bin/env bash\nexit 0\n' >"$bin_dir/bwrap"
  chmod +x "$bin_dir/bwrap"
  run_make test-changed
  expect_make_ok
  [[ "$stdout" == *"$hermetic_off_default"* ]] || fail "$case_name: mode not announced: $stdout"
  [[ "$planner_log" == *"runner:"$'\n'"python3"$'\n'* ]] || fail "$case_name: runner argv was"$'\n'"$planner_log"
  rm -f "$bin_dir/uname" "$bin_dir/bwrap"

  case_name="HERMETIC accepts only 0 or 1"
  run_make test-changed HERMETIC=true
  [[ "$status" -ne 0 ]] || fail "$case_name: make exited 0"
  [[ "$stderr" == *"HERMETIC must be 0 or 1, got 'true'"* ]] || fail "$case_name: stderr: $stderr"
  [[ -z "$planner_log" ]] || fail "$case_name: planner ran: $planner_log"
fi

# End to end through the real `make test-changed`: intentd's changed-tests.sh
# hands the plan to the real record-writing runner. A fixture intentd checkout
# (alpha has a lib and one integration test) carries scripts/changed-tests.sh
# as a committed symlink to the real script, so the script resolves the
# fixture as its repo root and the symlink is not an untracked change. The
# fixture monorepo carries a copy of the Makefile and the runner, and
# packages/intentd as a symlink to the fixture checkout so the runner's
# --intentd-dir resolves as the Makefile passes it. A fake cargo answers
# `nextest list` with a canned suite listing and `nextest run` with libtest
# events and JUnit for those tests (using the runner's tool config and profile
# to resolve the native JUnit destination); rustc/cargo stubs feed the tree key.
if [[ -z "$python3" || -z "$make_bin" ]]; then
  echo "rust-changed-tests tests: python3 or make not found; record/resume end-to-end cases skipped"
else
  e2e_bin="$temp_dir/e2e-bin"
  mono="$temp_dir/e2e/mono"
  repo="$mono/packages/intentd"
  cache="$temp_dir/gate runs"
  mkdir -p "$e2e_bin" "$repo/scripts" "$repo/crates/alpha/src" "$repo/crates/alpha/tests" "$mono/packages" "$mono/scripts"
  printf '[workspace]\n' >"$repo/Cargo.toml"
  mkdir -p "$repo/.config"
  for file in Cargo.lock rust-toolchain.toml .config/nextest.toml \
    crates/alpha/Cargo.toml crates/alpha/src/lib.rs crates/alpha/tests/one.rs; do
    printf '%s\n' "$file" >"$repo/$file"
  done
  ln -s "$intentd_script" "$repo/scripts/changed-tests.sh"
  ln -s "$repo_root/packages/intentd/scripts/with-test-policy.sh" "$repo/scripts/with-test-policy.sh"
  cp "$repo_root/packages/intentd/Makefile" "$repo/Makefile"
  g() {
    git -C "$repo" "$@"
  }
  g init -q
  g add -A
  g commit -q -m base
  g update-ref refs/remotes/origin/main HEAD
  g checkout -q -b feature
  cp "$repo_root/Makefile" "$mono/Makefile"
  cp "$repo_root/scripts/resumable_nextest.py" "$mono/scripts/resumable_nextest.py"
  cp "$repo_root/scripts/gate_storage.py" "$mono/scripts/gate_storage.py"
  cp "$repo_root/scripts/required_features.py" "$mono/scripts/required_features.py"
  cp "$repo_root/scripts/check_watch_capacity.py" "$mono/scripts/"
  cp "$repo_root/scripts/intentd_tree_preflight.py" "$mono/scripts/"
  cp "$repo_root/scripts/postgres_store_hint.py" "$mono/scripts/"
  cp "$repo_root/scripts/check-transfer-selection-contract.mjs" "$mono/scripts/"
  mkdir -p "$mono/docs/protocol/fixtures"
  cp -R "$repo_root/docs/protocol/fixtures/transfer-selection" "$mono/docs/protocol/fixtures/"
  cp -R "$repo_root/scripts/_vendor" "$mono/scripts/_vendor"
  printf '[submodule "packages/intentd"]\n\tpath = packages/intentd\n\turl = https://example.invalid/intentd.git\n' >"$mono/.gitmodules"
  git -C "$mono" init -q
  git -c advice.addEmbeddedRepo=false -C "$mono" add -A
  git -C "$mono" commit -q -m mono
  printf '%s\n' '{"rust-suites":{"alpha::one":{"package-name":"alpha","binary-name":"one","binary-id":"alpha::one","testcases":{"passes":{"ignored":false,"filter-match":{"status":"matches"}},"also_passes":{"ignored":false,"filter-match":{"status":"matches"}}}}}}' >"$temp_dir/listing.json"
  printf '%s\n' '{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"alpha","test_binary":"one","kind":"test"}}' \
    '{"type":"test","event":"started","name":"alpha::one$passes"}' \
    '{"type":"test","event":"ok","name":"alpha::one$passes"}' \
    '{"type":"test","event":"started","name":"alpha::one$also_passes"}' \
    '{"type":"test","event":"ok","name":"alpha::one$also_passes"}' \
    '{"type":"suite","event":"ok","passed":2,"failed":0,"ignored":0,"nextest":{"crate":"alpha","test_binary":"one","kind":"test"}}' >"$temp_dir/events.jsonl"
  export NEXTEST_STUB_LISTING="$temp_dir/listing.json" NEXTEST_STUB_EVENTS="$temp_dir/events.jsonl"
  export NEXTEST_STUB_SCRIPTS="$mono/scripts"
  export CARGO_COMPACT_LOG="$temp_dir/compact.log"
  printf '#!/usr/bin/env bash\necho "rustc 1.99.0 (stub)"\n' >"$e2e_bin/rustc"
  cat >"$e2e_bin/cargo" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
printf '%s: %s\n' "$PWD" "$*" >>"$CARGO_TEST_LOG"
printf '%s: incremental=%s flags=%s encoded=%s\n' "$*" "${CARGO_INCREMENTAL-}" "${RUSTFLAGS-}" "${CARGO_ENCODED_RUSTFLAGS-}" >>"$CARGO_COMPACT_LOG"
if [[ "$1" == -V ]]; then echo "cargo 1.99.0 (stub)"; exit 0; fi
if [[ "$1" == metadata ]]; then
  python3 -c 'import json, os; print(json.dumps({"target_directory": os.path.join(os.getcwd(), "target")}))'
  exit 0
fi
[[ "$1" == nextest ]] || { echo "cargo stub: unexpected argv: $*" >&2; exit 99; }
case "$2" in
  --version) echo "cargo-nextest 0.9.99 (stub)" ;;
  list)
    [[ "${NEXTEST_STUB_LIST_EXIT:-0}" == 0 ]] || exit "$NEXTEST_STUB_LIST_EXIT"
    while IFS= read -r line; do printf '%s\n' "$line"; done <"$NEXTEST_STUB_LISTING" ;;
  run)
    [[ "${INTENTD_ASSERT_BOUND_CALLER-}" == 1 ]] || { echo "cargo stub: caller policy is not armed" >&2; exit 97; }
    config=""
    for arg in "$@"; do
      case "$arg" in intent-gate:*) config=${arg#intent-gate:} ;; esac
    done
    [[ -n "$config" && -f "$config" ]] || { echo "cargo stub: --tool-config-file is missing: '$config'" >&2; exit 98; }
    python3 -S -B - "$config" "$@" <<'PY'
import json, os, sys
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, os.environ['NEXTEST_STUB_SCRIPTS'])
from _vendor import tomli

config = tomli.loads(Path(sys.argv[1]).read_text())
profile = sys.argv[sys.argv.index('--profile') + 1]
settings = config['profile'][profile]
# These cases execute the entire selection or take the completed shortcut.
assert 'default-filter' not in settings, settings
junit = Path(config['store']['dir']) / profile / settings['junit']['path']
failed = os.environ.get('NEXTEST_STUB_EXIT', '0') != '0'
root = ET.Element('testsuites')
suite = ET.SubElement(root, 'testsuite', name='alpha::one', tests='2', failures=str(int(failed)))
for line in Path(os.environ['NEXTEST_STUB_EVENTS']).read_text().splitlines():
    event = json.loads(line)
    if failed and event.get('name') == 'alpha::one$also_passes' and event['event'] == 'ok':
        event['event'] = 'failed'
    if failed and event['type'] == 'suite' and event['event'] == 'ok':
        event.update(event='failed', passed=1, failed=1)
    if event['type'] == 'test' and event['event'] in ('ok', 'failed'):
        case = ET.SubElement(suite, 'testcase', name=event['name'].split('$', 1)[1])
        if event['event'] == 'failed':
            ET.SubElement(case, 'failure', message='controlled test failure')
    print(json.dumps(event), flush=True)
ET.ElementTree(root).write(junit, encoding='utf-8', xml_declaration=True)
PY
    exit "${NEXTEST_STUB_EXIT:-0}"
    ;;
  *) echo "cargo stub: unexpected argv: $*" >&2; exit 99 ;;
esac
SH
  chmod +x "$e2e_bin/rustc" "$e2e_bin/cargo"

  # Snapshot every historical attempt before each invocation. A later resume,
  # force, failure or full run must not rewrite, replace or add receipt files.
  cat >"$temp_dir/check-immutable.py" <<'PY'
import hashlib, json, sys
from pathlib import Path

def snapshot(directory):
    return {str(path.relative_to(directory)): [path.stat().st_ino,
            hashlib.sha256(path.read_bytes()).hexdigest()]
            for path in directory.rglob('*') if path.is_file()}

cache, saved = map(Path, sys.argv[2:])
if sys.argv[1] == 'save':
    directories = (path for path in cache.rglob('*')
                   if path.is_dir() and path.parent.name == 'attempts')
    saved.write_text(json.dumps({str(path): snapshot(path) for path in directories}))
else:
    for path, before in json.loads(saved.read_text()).items():
        assert snapshot(Path(path)) == before, f'historical receipt changed: {path}'
PY

  cat >"$temp_dir/check-receipt.py" <<'PY'
import json, re, sys
from pathlib import Path

directory, cache, saved = map(Path, sys.argv[1:])
assert str(directory) not in json.loads(saved.read_text()), 'invocation reused an attempt'
receipt = json.loads((directory / 'run.json').read_text())
proof = json.loads((directory / 'coverage.json').read_text())
identities = [['alpha::one', 'also_passes'], ['alpha::one', 'passes']]
assert re.fullmatch(r'[0-9a-f]{32}', directory.name), directory
scope = directory.parent.parent
tree = cache / receipt['tree_key']
expected_scope = tree / 'changed' / receipt['plan_key'] if receipt['plan_key'] else tree
assert scope == expected_scope and directory.parent.name == 'attempts', directory
assert receipt['attempt_id'] == proof['attempt_id'] == directory.name
assert proof['tree_key'] == receipt['tree_key'] and proof['plan_key'] == receipt['plan_key']
assert receipt['exit_code'] == 0 and receipt['started_at'] and receipt['finished_at']
assert proof['complete'] and proof['membership_complete'] and not proof['errors'], proof
assert proof['active'] == identities and proof['inactive_filtered'] == []
assert receipt['selection_membership'] == [identities]
assert proof['kind'] == receipt['kind']
assert not (directory / 'complete').exists()
shortcut = receipt['kind'] == 'completed-resume'
category = 'resumed-passed' if shortcut else 'executed-passed'
assert proof['categories'] == {key: identities if key == category else [] for key in
    ('executed-passed', 'resumed-passed', 'ignored', 'failed', 'unfinished')}, proof
if shortcut:
    source = scope / 'attempts' / receipt['resume_source_attempt']
    assert source != directory and str(source) in json.loads(saved.read_text())
    assert proof['source_attempt'] == str(source.relative_to(tree))
    assert receipt['results'] == [] and receipt['passed'] == receipt['failed'] == receipt['ignored'] == 0
    assert receipt['skipped_resumed'] == 2 and receipt['resumed_tests'] == identities
    assert receipt['resume_requested'] and not receipt['force']
    assert (directory / 'listing-1.json').read_bytes() == (source / 'listing-1.json').read_bytes()
    assert not list(directory.glob('events-*')) and not list(directory.glob('junit*'))
    original = json.loads((source / 'coverage.json').read_text())
    assert proof['selections'] == original['selections'], 'shortcut must retain source evidence provenance'
    refs = proof['resume_sources']
    assert sorted([[row['binary_id'], row['test']] for row in refs]) == identities
    journal = [json.loads(line) for line in (tree / 'passed.jsonl').read_text().splitlines()]
    events = (source / 'events-1.jsonl').read_text().splitlines()
    for row in refs:
        assert row in journal and row['attempt'] == proof['source_attempt'] and row['selection_index'] == 1
        event = json.loads(events[row['event_line'] - 1])
        assert event['event'] == 'ok' and event['name'] == row['binary_id'] + '$' + row['test']
else:
    source = directory
    assert receipt['kind'] == 'execution' and receipt['resume_source_attempt'] is None
    assert receipt['passed'] == 2 and receipt['failed'] == receipt['ignored'] == receipt['skipped_resumed'] == 0
    assert receipt['resumed_tests'] == proof['resume_sources'] == []
    assert len(receipt['results']) == 1
    result = receipt['results'][0]
    assert result['exit_code'] == result['native_exit_code'] == 0
    assert result['started_at'] and result['finished_at'] and result['selection_index'] == 1
    assert result['junit'] == ('junit-1.xml' if receipt['plan_key'] else 'junit.xml')
    assert (directory / result['junit']).is_file()
assert (scope / 'complete').read_text().strip() == source.name, 'shortcut must not replace execution pointer'
assert len(proof['selections']) == 1
selection = proof['selections'][0]
assert selection['evidence_attempt'] == source.name and selection['selection_index'] == 1
assert selection['junit'] == 'validated' and selection['native_exit_code'] == 0
assert selection['active'] == identities and selection['unfinished'] == []
assert [row['identity'] for row in selection['outcomes']] == identities
for row in selection['outcomes']:
    assert row['outcome'] == 'ok' and row['source'] == 'raw'
    assert len(row['events']) == 1 and row['events'][0]['outcome'] == 'ok'
PY

  # $1 = RESUME, $2 = GATE_FORCE. CARGO_BIN_DIR puts the e2e stubs ahead of the
  # plain ones on the recipe's PATH.
  # Cases pin the ordinary mode unless they pass COMPACT themselves (the last
  # command-line assignment wins); E2E_COMPACT_DEFAULT= exercises the default.
  e2e_make() {
    local resume=$1 force=$2 compact_default=${E2E_COMPACT_DEFAULT-COMPACT=0}
    shift 2
    : >"$temp_dir/cargo.log"
    : >"$temp_dir/compact.log"
    "$python3" "$temp_dir/check-immutable.py" save "$cache" "$temp_dir/receipts.json"
    set +e
    PATH="$bin_dir" CARGO_TEST_LOG="$temp_dir/cargo.log" \
      "$make_bin" -C "${E2E_CWD:-$mono}" --no-print-directory "${E2E_GOAL:-test-changed}" CARGO_BIN_DIR="$e2e_bin" RUSTUP_CARGO= \
      GATE_CACHE_DIR="$cache" RESUME="$resume" GATE_FORCE="$force" BUILD_JOBS=2 TEST_THREADS=1 \
      ${compact_default:+"$compact_default"} "$@" \
      >"$temp_dir/stdout" 2>"$temp_dir/stderr" </dev/null
    status=$?
    set -e
    stdout=$(<"$temp_dir/stdout")
    stderr=$(<"$temp_dir/stderr")
    cargo_log=$(<"$temp_dir/cargo.log")
    "$python3" "$temp_dir/check-immutable.py" check "$cache" "$temp_dir/receipts.json" \
      || fail "$case_name: historical receipt bytes or inodes changed"
    if [[ "$status" -eq 0 && "$stdout" == *"] record: "* ]]; then
      "$python3" "$temp_dir/check-receipt.py" "${stdout##*"] record: "}" "$cache" "$temp_dir/receipts.json" \
        || fail "$case_name: receipt/coverage contract mismatch"
    fi
  }
  expect_ok() {
    [[ "$status" -eq 0 ]] || fail "$case_name: exited $status: $stderr"
    [[ -z "$stderr" ]] || fail "$case_name: unexpected stderr: $stderr"
  }
  summary_line="[test-changed] summary: 2 passed, 0 failed, 0 skipped/ignored, 0 resumed (tests already passed for this tree); test time limits x3 (INTENTD_TEST_TIMEOUT_MULTIPLIER=3)"
  expect_recorded_run() {
    expect_ok
    [[ "$stdout" == *"[test-changed] cargo nextest run -p alpha --test one --build-jobs 2 --test-threads 1"$'\n'* ]] || fail "$case_name: plan line missing: $stdout"
    [[ "$stdout" == *$'\n'"$summary_line"$'\n'"[test-changed] record: $cache/"* ]] || fail "$case_name: summary/record lines missing: $stdout"
    record_dir=${stdout##*"[test-changed] record: "}
    [[ "$record_dir" == "$cache"/*/changed/*/attempts/* && -d "$record_dir" ]] || fail "$case_name: record dir '$record_dir' is not <cache>/<tree-key>/changed/<plan-key>/attempts/<attempt-id>"
    cargo_output_args=$("$python3" -c 'import json, sys; print(" ".join(json.load(open(sys.argv[1]))["args"]))' "$record_dir/cargo-outputs.json")
    [[ "$cargo_output_args" == "--target-dir $repo/target/intent-gates/"* ]] || fail "$case_name: missing isolated Cargo output: $cargo_output_args"
    [[ "$cargo_log" == *"$repo: metadata --no-deps --format-version 1"* ]] || fail "$case_name: Cargo metadata was not queried"
    [[ "$cargo_log" == *"$repo: nextest list -p alpha --test one --build-jobs 2 --message-format json $cargo_output_args"$'\n'"$repo: nextest run -p alpha --test one --build-jobs 2 --test-threads 1 --tool-config-file intent-gate:$record_dir/nextest-1.toml --profile "*" --message-format libtest-json-plus --message-format-version 0.1 $cargo_output_args"* ]] || fail "$case_name: cargo argv was"$'\n'"$cargo_log"
  }

  case_name="end to end: first run writes the plan record"
  echo "// changed" >>"$repo/crates/alpha/tests/one.rs"
  e2e_make 0 0
  expect_recorded_run
  for file in run.json summary.txt coverage.json listing-1.json events-1.jsonl nextest-1.toml junit-1.xml; do
    [[ -f "$record_dir/$file" ]] || fail "$case_name: $record_dir/$file is missing"
  done
  grep -q '^path = "junit-1.xml"$' "$record_dir/nextest-1.toml" || fail "$case_name: junit-1.xml is not configured: $(<"$record_dir/nextest-1.toml")"
  [[ "$(<"$record_dir/summary.txt")" == "$summary_line" ]] || fail "$case_name: summary.txt: $(<"$record_dir/summary.txt")"
  for field in '"label": "test-changed"' '"base": "origin/main"' '"-p alpha --test one"' '"exit_code": 0' '"passed": 2'; do
    grep -qF "$field" "$record_dir/run.json" || fail "$case_name: run.json lacks $field: $(<"$record_dir/run.json")"
  done
  tree_dir=${record_dir%/changed/*}
  scope_dir=${record_dir%/attempts/*}
  [[ "$(<"$scope_dir/complete")" == "${record_dir##*/}" && ! -e "$record_dir/complete" ]] || fail "$case_name: completion marker must point to the execution attempt from its scope"
  [[ ! -e "$tree_dir/complete" ]] || fail "$case_name: a planned run wrote the full-suite complete marker"
  [[ "$(grep -c . "$tree_dir/passed.jsonl")" -eq 2 ]] || fail "$case_name: passed.jsonl: $(<"$tree_dir/passed.jsonl")"
  first_record=$record_dir

  case_name="end to end: RESUME=1 on the unchanged tree skips the run"
  e2e_make 1 0
  expect_ok
  [[ "$stdout" == *"[test-changed] cargo nextest run -p alpha --test one"*$'\n'"resumed: skipped 2 tests already passed for this tree"$'\n'"[test-changed] record: $scope_dir/attempts/"* ]] || fail "$case_name: stdout: $stdout"
  [[ "$cargo_log" != *"nextest list"* && "$cargo_log" != *"nextest run"* ]] || fail "$case_name: cargo was invoked: $cargo_log"

  case_name="end to end: RESUME=1 after a tracked edit runs the plan again"
  echo "// changed" >>"$repo/crates/alpha/tests/one.rs"
  e2e_make 1 0
  expect_recorded_run
  [[ "$stdout" == *"[test-changed] no passed-test record for this tree; running every planned test"* ]] || fail "$case_name: stdout: $stdout"
  [[ "${record_dir%/changed/*}" != "${first_record%/changed/*}" ]] || fail "$case_name: the tree identity did not change after a tracked edit"
  changed_record=$record_dir

  case_name="end to end: GATE_FORCE=1 ignores the matching record"
  e2e_make 1 1
  expect_recorded_run
  [[ "$stdout" == *"[test-changed] GATE_FORCE=1: running every planned test"* ]] || fail "$case_name: stdout: $stdout"
  [[ "$record_dir" != "$changed_record" && "${record_dir%/attempts/*}" == "${changed_record%/attempts/*}" ]] || fail "$case_name: force must create a new attempt in the same scope: $record_dir"

  case_name="compact changed run never resumes a default record"
  e2e_make 1 0 COMPACT=1
  expect_ok
  [[ "$stdout" == *"COMPACT=1"* && "$stdout" == *"no passed-test record"* ]] || fail "$case_name: $stdout"
  [[ "$cargo_log" == *"nextest list -p alpha --test one"* && "$cargo_log" == *"nextest run -p alpha --test one"* ]] || fail "$case_name: $cargo_log"
  [[ "$(grep -c -- '^nextest .*--config profile.dev.debug=0' "$temp_dir/compact.log")" -eq 2 ]] || fail "$case_name: list/run missing profile overrides"
  [[ "$(grep -c '^nextest .*incremental=0' "$temp_dir/compact.log")" -eq 2 ]] || fail "$case_name: list/run missing incremental override"
  compact_record=${stdout##*"[test-changed] record: "}
  [[ "${compact_record%/changed/*}" != "${changed_record%/changed/*}" ]] || fail "$case_name: default/compact tree identities collide"

  case_name="default changed run is compact and resumes the compact record"
  E2E_COMPACT_DEFAULT='' e2e_make 1 0
  expect_ok
  [[ "$stdout" == *"COMPACT=1"* && "$stdout" == *"resumed: skipped 2 tests"* && "$cargo_log" != *"nextest run"* ]] || fail "$case_name: $stdout $cargo_log"

  case_name="compact changed resume skips matching record through the real component forwarder"
  E2E_CWD="$mono/packages/intentd" e2e_make 1 0 COMPACT=1
  expect_ok
  [[ "$stdout" == *"resumed: skipped 2 tests"* && "$cargo_log" != *"nextest run"* ]] || fail "$case_name: $stdout $cargo_log"

  case_name="compact force and no-fail-fast survive forwarder and runner"
  E2E_CWD="$mono/packages/intentd" e2e_make 1 1 COMPACT=1 NO_FAIL_FAST=1
  expect_ok
  [[ "$stdout" == *"GATE_FORCE=1"* && "$cargo_log" == *"--no-fail-fast"* ]] || fail "$case_name: $stdout $cargo_log"

  case_name="compact list compiler failure is preserved"
  NEXTEST_STUB_LIST_EXIT=101 e2e_make 1 1 COMPACT=1
  [[ "$status" -ne 0 && "$stderr" == *"Error 101"* && "$cargo_log" != *"nextest run"* ]] || fail "$case_name: $stdout $stderr $cargo_log"

  case_name="compact test failure is preserved"
  NEXTEST_STUB_EXIT=100 e2e_make 1 1 COMPACT=1
  [[ "$status" -ne 0 && "$stderr" == *"Error 100"* ]] || fail "$case_name: $stdout $stderr"
  "$python3" - "${stdout##*"[test-changed] record: "}" <<'PY'
import json, sys
from pathlib import Path
directory = Path(sys.argv[1])
receipt = json.loads((directory / 'run.json').read_text())
proof = json.loads((directory / 'coverage.json').read_text())
assert receipt['exit_code'] == receipt['results'][0]['native_exit_code'] == 100
assert not proof['complete'] and proof['errors'] == []
assert proof['categories'] == {'executed-passed': [['alpha::one', 'passes']],
    'failed': [['alpha::one', 'also_passes']], 'unfinished': [], 'ignored': [], 'resumed-passed': []}
assert proof['selections'][0]['junit'] == 'validated'
assert not (directory.parent.parent / 'complete').exists()
PY

  case_name="COMPACT=0 still resumes the default record"
  e2e_make 1 0 COMPACT=0
  expect_ok
  [[ "$stdout" == *"resumed: skipped 2 tests"* && "$cargo_log" != *"nextest run"* ]] || fail "$case_name: $stdout $cargo_log"

  # Affected plans fail before any compiling Cargo command; dry-run/no-change
  # planning must not inspect the fixture at all.
  g checkout -- crates/alpha/tests/one.rs
  case_name="no-change plan needs no callback fixture"
  e2e_make 0 0
  expect_ok
  [[ "$stdout" == *"nothing to test"* ]] || fail "$case_name: $stdout"
  mkdir -p "$repo/crates/intent-acp/src"
  echo "// callback change" >"$repo/crates/intent-acp/src/lib.rs"
  case_name="affected selected library rejects missing fixture before compiling"
  e2e_make 1 0
  [[ "$status" -ne 0 && "$stderr" == *"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"* ]] || fail "$case_name: $stdout $stderr"
  [[ "$cargo_log" != *"nextest list"* && "$cargo_log" != *"nextest run"* && "$cargo_log" != *"metadata"* ]] || fail "$case_name: $cargo_log"
  case_name="affected selected dry run needs no fixture"
  e2e_make 0 0 DRY_RUN=1
  expect_ok
  [[ "$stdout" == *"-p intent-acp --lib --bins --tests"* && "$cargo_log" != *"nextest list"* ]] || fail "$case_name: $stdout $cargo_log"
  rm -rf "$repo/crates/intent-acp"
  echo "changed lockfile" >>"$repo/Cargo.lock"
  case_name="full fallback rejects missing fixture before compiling"
  e2e_make 1 0
  [[ "$status" -ne 0 && "$stderr" == *"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"* ]] || fail "$case_name: $stdout $stderr"
  [[ "$stdout" == *"falling back to the full 'make test'"* && "$cargo_log" != *"nextest list"* && "$cargo_log" != *"metadata"* ]] || fail "$case_name: $stdout $cargo_log"
  case_name="full fallback dry run needs no fixture"
  e2e_make 0 0 DRY_RUN=1
  [[ "$status" -eq 0 && "$stdout" == *"DRY_RUN: would fall back"* && "$cargo_log" != *"nextest list"* ]] || fail "$case_name: $stdout $stderr $cargo_log"
  for goal in test test-intentd gate; do
    case_name="$goal rejects missing fixture before compiling, including parallel gate"
    E2E_GOAL="$goal" e2e_make 0 0 -j4 -o check
    [[ "$status" -ne 0 && "$stderr" == *"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"* ]] || fail "$case_name: $stdout $stderr"
    [[ "$cargo_log" != *"nextest list"* && "$cargo_log" != *"metadata"* ]] || fail "$case_name: $cargo_log"
  done

  # Only the launch plumbing is under test here. Canonical integrity/runtime
  # checks have real-verifier coverage in test_resumable_nextest.py.
  cat >"$repo/scripts/prepare-acp-callback-fixture.py" <<'PY_STUB'
from pathlib import Path
DEFAULT_DESCRIPTOR = Path(__file__)
class InvalidFixture(Exception):
    pass
def platform_check():
    pass
def configuration(path):
    return {"manifest": {"sha256": "stub"}}, {}
def validate_fixture(root, descriptor, manifest):
    assert root.is_dir()
def environment(work):
    return {}
def node_tool(descriptor, work, env):
    return Path(__file__)
def digest(path):
    return "stub"
PY_STUB
  export INTENT_ACP_CALLBACK_ADAPTER_FIXTURE="$repo"
  case_name="lockfile full fallback retains compact settings and full selection"
  echo "changed lockfile" >>"$repo/Cargo.lock"
  e2e_make 0 0 COMPACT=1
  [[ "$status" -eq 0 && "$stderr" == *"build-wide change(s)"* ]] || fail "$case_name: $stdout $stderr"
  [[ "$stdout" == *"falling back to the full 'make test'"* ]] || fail "$case_name: $stdout"
  [[ "$cargo_log" == *"nextest list --workspace"* && "$cargo_log" == *"nextest run --workspace"* && "$cargo_log" == *"--config profile.test.debug=0"* ]] || fail "$case_name: $cargo_log"
  [[ "$(grep -c '^nextest .*incremental=0' "$temp_dir/compact.log")" -eq 2 ]] || fail "$case_name: recursive make lost compact settings"

  for goal in test test-intentd gate; do
    case_name="compact $goal runs the full suite (gate recursively invokes test)"
    E2E_GOAL="$goal" e2e_make 0 0 COMPACT=1 -o check
    expect_ok
    [[ "$cargo_log" == *"nextest run --workspace"* && "$cargo_log" == *"--config profile.test.debug=0"* ]] || fail "$case_name: $cargo_log"
  done

  case_name="root mixed goals reject compact coverage before any Cargo, even in parallel"
  E2E_GOAL="test" e2e_make 0 0 COMPACT=1 coverage-changed -j4
  [[ "$status" -ne 0 && "$stderr" == *"COMPACT=1 is incompatible with coverage"* ]] || fail "$case_name: $stdout $stderr"
  [[ -z "$cargo_log" ]] || fail "$case_name: $cargo_log"

  # Older component forwarders may run test before forwarding coverage-changed;
  # combined-goal forwarders reject both at root parse time, before any Cargo.
  case_name="forwarded coverage rejects before instrumentation (earlier forwarded goals may run)"
  E2E_CWD="$mono/packages/intentd" E2E_GOAL=test e2e_make 0 0 COMPACT=1 coverage-changed
  [[ "$status" -ne 0 && "$stderr" == *"COMPACT=1 is incompatible with coverage"* ]] || fail "$case_name: $stdout $stderr"
  [[ "$cargo_log" != *"llvm-cov"* ]] || fail "$case_name: $cargo_log"
fi

echo "rust-changed-tests tests passed under $("$script_bash" -c 'echo "bash $BASH_VERSION"')"
[[ -z "${RUST_CHANGED_TESTS_TEST_BASH:-}" ]] || exit 0

# Stock macOS /bin/bash is 3.2 (intent-hq/intent#4706). `bash -n` alone
# accepts Bash 4+ builtins and expansions, so reject them by pattern too,
# then rerun the fixtures under a real Bash 3 when one can be found (shared
# lookup in find-bash3.sh; `make bash3` builds one). intentd's script has its own Bash 3 gate in
# scripts/test-changed-tests.sh; this suite's rerun feeds it a Bash 3 through
# $bin_dir/bash. A missing Bash 3 is a skip notice by default; set
# REQUIRE_BASH3 to a non-empty value (CI) to make it a failure instead.
bash -n "${BASH_SOURCE[0]}" || fail "rust-changed-tests.test.sh does not parse"
bash4_constructs='(^|[^A-Za-z0-9_])(declare|local|typeset)([[:blank:]]+-[A-Za-z]+)*[[:blank:]]+-[A-Za-z]*[An][A-Za-z]*([^A-Za-z]|$)|(^|[^A-Za-z0-9_])(mapfile|readarray|coproc)([^A-Za-z0-9_]|$)|\$\{([A-Za-z_][A-Za-z_0-9]*|[0-9]+|[@*#?!$-])(\[[^]]*\])?(\^\^?|,,?)[^}]*\}|&>>|\|&|;;?&'
# Full-line comments, the pattern itself and the gate_sample calls below are
# not scanned.
gate_matches() {
  grep -nE "$bash4_constructs" "$@" | grep -vE '^([^:]*:)?[0-9]+:[[:blank:]]*#' |
    grep -v -F -e 'bash4_constructs' -e 'gate_sample' || true
}
gate_sample() {
  local expected=$1 sample=$2 hit
  hit=$(printf '%s\n' "$sample" | gate_matches)
  case "$expected:${hit:+hit}" in
    hit:hit | miss:) ;;
    *) fail "gate regex $expected sample misclassified: $sample" ;;
  esac
}
gate_sample hit 'declare -A m=()'
gate_sample hit 'local -n ref=x'
gate_sample hit 'mapfile -t a'
gate_sample hit 'echo ${var,,}'
gate_sample hit 'cmd |& tee'
gate_sample hit 'x) y ;;&'
gate_sample miss 'local path=$1 rest crate sub name'
gate_sample miss 'echo ${rest%%/*}'
gate_sample miss 'echo ${path##* -> }'
gate_sample miss 'x) y ;;'
gate_sample miss '# mapfile is unavailable on Bash 3'
gate_hits=$(gate_matches "${BASH_SOURCE[0]}")
[[ -z "$gate_hits" ]] || fail "Bash 4+ constructs found (stock macOS bash is 3.2):"$'\n'"$gate_hits"

# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"

if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  : # the fixtures above already ran under Bash 3
elif bash3=$(find_bash3); then
  RUST_CHANGED_TESTS_TEST_BASH="$bash3" "$bash3" "${BASH_SOURCE[0]}"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint); or unset REQUIRE_BASH3 to skip the real 3.2 run)"
else
  echo "rust-changed-tests tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped, static gate only"
fi

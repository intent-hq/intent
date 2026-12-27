# Contributing to Intent

Thanks for your interest in Intent!

## CI before and inside the merge queue

PRs run Linux metadata, formatting, static consumer contracts and workflow-policy
checks, plus each component's fast Linux correctness checks: intentd's `check`
(clippy, source lints, `cargo shear`) and `coverage-changed` (the PR's changed tests),
and the frontend's type/lint checks and unit tests. The queue reruns those on the
merged tree and adds the rest: native builds, full instrumented coverage, frontend
builds and integration tests, browser suites, and native runtime checks. In
particular, daemon lifecycle (Linux/macOS/Windows), Pi (Linux/Windows and both
supported Node versions), and PowerShell installer tests do not run on PR updates.

The frontend's path-selected browser and macOS fixture suites run in the queue;
validated release-only diffs keep their existing exemptions. Shared consumer checks
run static contracts on PRs and the connected Rust/frontend proof in the queue.
Monorepo runtime script suites and relevant clean-host bootstrap installation are
also queue checks. Manual diagnostics and scheduled maintenance remain available.

`CI Gate` remains required and rejects failed, cancelled, missing, or unexpectedly
skipped checks. A green PR gate means the code compiles, passes lint and passes its
changed or unit tests, and is ready for queued validation; it does not mean runtime
validation has completed.

## Contribution posture

<!-- This section states the current posture. When the project opens up to
     external pull requests, update this section only — the rest of this
     document already describes the workflow that contributions will follow. -->

Development happens in the `intent-hq` repositories at high velocity, largely
driven by AI agents working against a shared workflow. At launch, the public
repository is a **read-only snapshot mirror** of that development.

- **Bug reports and feature requests are very welcome.** Please file them via
  the [issue forms](https://github.com/intent-hq/intent/issues/new/choose) on
  [intent-hq/intent](https://github.com/intent-hq/intent/issues), the single
  tracker for all components.
- **External pull requests are not being accepted yet.** PRs will be closed
  with thanks. We expect this posture to change post-launch as the project
  matures — if you want to work on something in the meantime, open an issue so
  we can discuss it.

The rest of this document describes how changes flow through the repositories, so
that issue discussions and any future contributions match the project's workflow.

## Repository structure

This monorepo tracks the Intent component repositories as git submodules; the code
lives in the submodule repos:

| Path | Repository | Component |
|------|------------|-----------|
| `packages/intentd` | [intent-hq/intentd](https://github.com/intent-hq/intentd) | Rust backend daemon |
| `packages/cloudlands-fe` | [intent-hq/cloudlands-fe](https://github.com/intent-hq/cloudlands-fe) | Electron + SvelteKit desktop frontend |
| `packages/ios` | [intent-hq/ios](https://github.com/intent-hq/ios) | SwiftUI iOS companion app (private) |
| `packages/intent-apps` | [intent-hq/intent-apps](https://github.com/intent-hq/intent-apps) | Intent apps SDK and manifest schema (in development) |
| `packages/intent-os` | [intent-hq/intent-os](https://github.com/intent-hq/intent-os) | Intent OS images and session |

`packages/ios` is private and marked `update = none` in `.gitmodules`, so
recursive clones and submodule updates skip it by default; internal developers
with access initialize it via `make ensure-ios-submodule`.

The durable engineering docs live in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
(backend architecture) and [docs/protocol/](docs/protocol/README.md) (the canonical
wire contract); see [docs/README.md](docs/README.md) for the docs index.

## Two-phase change workflow

Changes that touch a submodule land in two phases:

1. **Phase 1 — submodule PR.** Make scoped, conventional commits on a feature
   branch in the submodule repo (e.g. `intent-hq/intentd`), open a PR there, and
   merge it (squash merge preferred).
2. **Phase 2 — automated monorepo pin advance.** The `auto-bump-submodules`
   workflow advances pins via one rolling auto-merged PR on `auto/submodule-bump`.
   Triggers are `repository_dispatch` from submodule merges, a 30-minute cron
   backstop, manual `workflow_dispatch`, and monorepo `main` pushes changing
   submodule gitlinks; this continuation picks up deferred tips after a queued
   bump merges. **Do not file manual submodule bump PRs** — for an urgent bump,
   dispatch the workflow manually
   (`gh workflow run auto-bump-submodules.yml`) instead of opening a PR.

Monorepo-only changes (docs, Makefile, CI, scripts, templates) are unaffected by
the automation and need only a single normal monorepo PR.

## Conventional commits

Commit messages and PR titles follow
[Conventional Commits](https://www.conventionalcommits.org/). CI validates PR
titles against these types: `feat`, `fix`, `chore`, `docs`, `refactor`, `test`,
`ci`, `perf`.

PRs are squash-merged (rebase is also allowed). On squash, the commit title
defaults to the commit message (or the PR title as fallback), so on
single-commit PRs make sure the branch commit message is itself a valid
conventional commit before pushing.

## CI expectations

Keep the relevant checks green before opening a PR:

- **intentd**: `cargo fmt --check`, `cargo shear --deny-warnings`,
  `cargo clippy -- -D warnings`, the source lints, and `cargo build` — the
  monorepo-root `Makefile` wraps these as `make check` (fmt + cargo-shear +
  clippy + source lints, like intentd CI's `check` job) and `make build`;
  run `make test` for the test suite. `make bootstrap-dev-host` installs
  cargo-shear and `make doctor` verifies it.
- **cloudlands-fe**: `pnpm run check` and `pnpm vitest run`.
- **ios**: build + test targets passing.

### Local Rust gates

`make gate` runs `make check` followed by the full nextest suite. `make check-changed`
runs `cargo fmt --check`, `cargo shear --deny-warnings`, and
`cargo clippy --no-deps --all-targets -- -D warnings`
for only the crates changed against `BASE` (default `origin/main`) and their
dependents (plus the matching feature-gated clippy passes when `intentd`,
`intent-store`, or `intentd-server` is selected), falling back to `make check`
on manifest, lockfile, toolchain, or build-script changes (`DRY_RUN=1` prints the plan;
CI still runs the full check).
`make test` runs tests only; `make test-changed` selects tests changed against `BASE`
(default `origin/main`) and falls back to the full suite for build-wide changes;
`make test-select E='<nextest filterset>'` runs just the matching tests.
`test-select` and `test-stress` take `FEATURES=<crate>/<feature>` for tests
behind a Cargo feature, such as `FEATURES=intent-store/postgres` for the
Postgres store tests, which build as empty binaries without it. Both fail when
`E` selects no runnable test (none matched, or only `#[ignore]` ones), and the
error names `FEATURES`. Feature builds keep resume records of their own, so
`RESUME=1` never credits a pass across feature sets.

`PG=1` on `test-select`, `test-changed` or `test-stress` runs the Postgres tests
that read `INTENT_STORE_TEST_PG_URL` against a throwaway server, with skipping
off, and deletes it afterwards (the Neki tests still need `INTENT_STORE_NEKI_URL`):
`make test-select PG=1 FEATURES=intentd-server/postgres E='binary(tenant_settings)'`.
`scripts/scratch_postgres.py` makes a cluster in a temp folder (fsync off, a
free `127.0.0.1` port, a random password; Postgres refuses to run as root,
so `PG=1` fails in root sandboxes), sets `INTENT_STORE_TEST_PG_URL` and
`INTENT_STORE_REQUIRE_PG=1` as CI's `store-postgres` job does, and stops and
deletes it when the run ends, fails or is interrupted; the next run removes a
folder left by a killed run. It uses the first of `PG_BIN`, `pg_config`,
`initdb` on `PATH`, a distro or Homebrew install, and the `pgserver` wheel
through `uv`. Without `PG=1`, a run with the postgres feature and no
`INTENT_STORE_TEST_PG_URL` passes those tests by skipping them, and the
target warns.

Every Rust gate first prints the intentd tree it tests:
`[<goal>] testing intentd: <path> <branch>@<sha> (<pin state>, <lag>)`. It stops,
naming the fix, when the default `packages/intentd` is off the monorepo pin
(a branch with your commits on top of the pin is fine) or more than `INTENTD_BEHIND_LIMIT` (default 250) commits behind its `origin/main`:
gates once tested a shared checkout left on another branch. To test your own
worktree, set `INTENTD_DIR=/path/to/intentd` on the make command line or in the
environment (the command line wins). Passing
`INTENTD_DIR=packages/intentd`, or running make from inside that checkout,
accepts it as it is. `DRY_RUN=1` only warns. Attempt `run.json` and stress
`summary.json` records store the tested tree as `"intentd"` (path, HEAD, branch).
The stress record also stores `dirty`; in `run.json`, `head` excludes uncommitted
changes (the opening `testing intentd:` line names them).

`make test-stress E='<nextest filterset>' COUNT=200 LOAD=1` repeats the
matching tests `COUNT` times (default 100) with retries off, through the same
runner and fixtures as `test-select`. Use it to show a test fails only under
load, to prove a flake fix, or to check whether a CI failure is an unrelated
flake. `LOAD=1` starts `LOAD_CPUS` `yes` spinners plus an fsync disk writer
once the build is done, and stops them when the run ends. On Linux the load
and the tests under stress share `LOAD_CORES` CPUs (default a quarter of the
usable CPUs, at least two; spinners default to twice that), so the tests see
2:1 contention while other workspaces on a shared dev host keep the remaining
cores. An unpinned run once held a 32-core host at a load of 95-120 for three
hours and turned another workspace's 12-minute component-test check into 225
timeouts. `LOAD_CORES=all` restores the whole-host load; use it only on a host
you have to yourself. `STALL=1` (Linux) instead mimics a briefly frozen CI
runner: at random gaps averaging `STALL_EVERY_MS` (default 2000) it freezes
every test process (and their children, but not nextest) with `SIGSTOP` for
`STALL_MS` (default 1000), then resumes them with `SIGCONT`. Use it for a flake
that needs one long pause at an exact point: the attachment-reclaim flake fixed
in intentd#2917 passed 200/200 under `LOAD=1` but needed a single pause over
0.75 s. Raise `STALL_MS` past the margin the test assumes; lower
`STALL_EVERY_MS` (or raise `COUNT`) for short tests, since a `STALL=1` run in
which no stall froze a test is reported `INVALID` (exit 3), like a load worker
that died. The two combine. The run prints one comparable line, for example
`[test-stress] stress: 200/200 iterations (120 failed), 1 test, LOAD=1 (16 cpu + fsync on 8 cores), STALL=0: 80 passed, 120 failed; failures: workspace_lifecycle.rs:68 ×116, workspace_lifecycle.rs:59 ×4`,
and keeps the full output under `$(GATE_CACHE_DIR)/stress/` (with `STALL=1`,
`stall.log` lists every stall and the summary names their count and longest
pause). It never writes resume records, so `RESUME`, `GATE_FORCE` and
`NO_FAIL_FAST` do not apply. When the host's 1-minute load is already at least
1.5 times its CPU count, the run starts with a warning naming the busiest
commands (and a failed summary line repeats it), because timeouts then may come
from another workspace; the same check is `python3 scripts/host_load.py`.

`make flake-triage RUN=<merge_group run URL> COUNT=200 LOAD=1` answers whose
fault a merge-queue ejection is in one step. It reads the run's failed logs
with `gh`, takes the tests whose final status failed (a test that passed on
retry did not eject the PR; a test that a `cargo test` step failed counts too,
as in `make test-transfer-selection-contract`) and the PR from the queue branch name, then runs
`make test-stress` on three intentd revisions, each in its own worktree: main,
main merged with the PR, and the PR alone. With `RUN` it replays the queue
entry itself: main is the commit the entry was built on (named in the
`gh-readonly-queue/main/pr-<N>-<sha>` branch) and merged is the commit the run
tested, so later pushes and PRs queued ahead do not change the comparison.
Setting `BASE`, or passing `E='<nextest filterset>'` and `PR=<n>` (or
`BRANCH=<ref>`) instead of `RUN`, merges the PR head onto `BASE` (default a
fresh `origin/main`). It prints a Markdown table of failures per revision and
test, and one verdict: `fails on main`, `caused by this PR` or `inconclusive`.
"Caused by this PR" needs the merged tree to fail significantly more often
than main (one-sided Fisher exact test, p < 0.05), so 1/200 against 0/200
stays inconclusive. Tests that never failed anywhere take no part. intentd#3560
was ejected by a script-list race that failed 28/100 on its queue base and
30/100 merged (fixed in intentd#3565): `fails on main`. The stress knobs (`COUNT`, `LOAD`,
`STALL`, `FEATURES`, `PG`, ...) apply to all three runs. A postgres `FEATURES`
turns on `PG=1` unless `PG` or `INTENT_STORE_TEST_PG_URL` is set, so each run
stresses the Postgres tests against its own throwaway database instead of
skipping them. A revision with the same tree
as one already stressed is not run again. Each worktree under
`$(GATE_CACHE_DIR)/flake-triage/worktrees/` holds its own Cargo build (13-20
GiB), so the run deletes them when it ends, even when it fails; `KEEP=1` keeps
them so a repeat run builds incrementally. Each run also deletes other
checkouts' worktrees idle for seven days unless a triage is using them. The report (`report.md`, `report.json`) and each
run's output are kept under `$(GATE_CACHE_DIR)/flake-triage/runs/` for seven
days.

These four (and `make test-intentd`, which `make test` runs, and the test
phase of `make gate`) default `INTENTD_TEST_TIMEOUT_MULTIPLIER` to `3`, the
value coverage CI and `make coverage-changed` already use, so tests'
hang-guard time limits stretch 3x. At 1x, a busy shared dev host makes correct
tests time out at budgets such as 15 s. The cost: a real hang takes 3x longer
to fail, and the few waits built from the multiplier take longer. A value you
set yourself wins unchanged, from the environment or the make command line:
`make test-select E='...' INTENTD_TEST_TIMEOUT_MULTIPLIER=1` checks the strict
budgets. Each run prints its multiplier (`[<label>] test time limits x3 ...`)
and records it in the summary and `run.json`. Resume credit is kept separate
per effective multiplier, so a pass at 3x never resumes a 1x run (or the
reverse); `3` and `3.0` share it.

Local gates build smaller artifacts by default (`COMPACT=1`); opt out with:

```bash
COMPACT=0 make gate
COMPACT=0 make test-changed
make -C packages/intentd test COMPACT=0
```

Compact and ordinary gates support **Python 3.10+**. The runner uses a bundled
TOML 1.1 parser offline, including under `python3 -S`; no parser installation is
needed. Compact applies to the compiler steps in `check`, `check-changed`, `test`,
`test-changed`, `test-select` and `gate`, and to `clippy` and `lint-sources`.
It sets `CARGO_INCREMENTAL=0` and dev/test profile `debug=0`, including discovered
package and build overrides. `strip=none` preserves the existing macOS
proc-macro workaround. Test selection, changed-test fallback and failure handling
are unchanged; release profiles are unaffected. It is the default because line
tables are about 40% of every test executable (for example 336 of 822 MB in
`intent_services`), and the per-worktree gate trees of a busy shared host filled
its disk. Panic messages still carry `file:line:column`; only backtrace frames
and debuggers lose source lines, so use `COMPACT=0` when you need those.

These are Cargo profile/environment settings. Caller Rust flags are preserved
with Cargo's normal precedence, including `RUSTFLAGS`,
`CARGO_ENCODED_RUSTFLAGS`, `CARGO_BUILD_RUSTFLAGS` and target/build flags in Cargo
configuration. An effective explicit `-C debuginfo=2` can therefore retain debug
information, and `-C incremental=/path` can re-enable incremental artifacts even
though compact sets `CARGO_INCREMENTAL=0`. Conflicting flags reduce or remove the
storage benefit. Disabling incremental compilation can make rebuilds slower
(hosts that use sccache already disable it). Switching modes in one target
directory keeps artifacts from both until pruning or the
[gate build storage](#gate-build-storage) policy removes them; use a task-owned
`CARGO_TARGET_DIR` when measuring or isolating builds.

`RESUME=1 make test` (or `make test-changed`) skips tests recorded as passed for
the same worktree and effective build settings; `GATE_FORCE=1` runs them again.
Use `COMPACT=0 RESUME=1 make test` to resume an ordinary (non-compact) run. Compact/default runs
have separate resume identities, including profile/incremental settings and
effective Cargo config contents, so switching modes cannot reuse the other
mode's passes. Records live under `GATE_CACHE_DIR` (default
`$HOME/.cache/intent/gate-runs`). `NO_FAIL_FAST=1`
continues past failures while preserving the nonzero exit status. `make gate`
always reruns its checks before the resumable test phase.

Coverage targets (`coverage-changed`, `coverage-e2e`, `coverage-all`) default to
`COMPACT=0`, as does every goal of a make invocation that includes one, and
reject an explicit `COMPACT=1` before instrumentation. At the monorepo
root, even mixed goals such as `make test coverage-all COMPACT=1` reject before
any recipe runs. The unchanged `packages/intentd` forwarder invokes separate
root makes per goal: `make -C packages/intentd test coverage-changed COMPACT=1` may
run the noncoverage goal before rejecting coverage. It still never starts compact
coverage. Use separate invocations with the appropriate mode for each goal.

`DRY_RUN=1` on any coverage target prints its plan and exits without starting
cargo. `make check-dry-run-targets` (CI: `scripts/check-dry-run-targets.test.sh`)
runs every target that documents or reads `DRY_RUN`, and every `coverage-*`,
with a stub cargo and fails on any cargo call, so a new target cannot accept
the flag and still start real work.

#### Gate build storage

Each checkout's gate builds live in `intent-gates/<checkout-id>` under Cargo's
target directory (`packages/intentd/target/intent-gates/...` by default), and
Cargo never deletes superseded outputs. To keep a shared host's disk bounded,
the gate runner (`scripts/gate_storage.py`) applies two rules before every
build of `make test`, `test-changed`, `test-select` and `test-stress`:

- **Size cap.** If this checkout's tree is larger than `GATE_TREE_MAX_GB`
  (default 60; a fresh compact tree is far smaller), the gate deletes it and
  builds fresh. With sccache that costs mostly linking.
- **Low-disk sweep.** If the filesystem has less than `GATE_SWEEP_LOW_GB`
  (default 150) GiB free, the gate deletes idle trees, oldest first, until
  `GATE_SWEEP_GOAL_GB` (default 300) GiB are free. It looks in its own
  `intent-gates` directory and in every worktree under `WORKSPACES_DIR`
  (default `~/intent/workspaces`). A tree counts as idle when no gate has
  started or finished in it for `GATE_SWEEP_MIN_IDLE_MINUTES` (default 60). A
  gate never deletes its own tree for space.

`make sweep-gates` deletes every tree idle for `GATE_SWEEP_IDLE_HOURS` (default
24) from a cron job or by hand; `FREE_GB=N` stops once N GiB are free and
`DRY_RUN=1` only lists. `make sweep` / `sweep-all` (cargo-sweep) work from
day-granular access times and cannot reclaim trees that fill a disk within hours.

A tree is deleted only while its gate lock (an exclusive `flock` on the tree
directory, which every gate holds shared from before its build until its tests
finish) and every Cargo build lock inside it are free, its idle stamp is
re-checked under that lock, and no process executes, has open or has its
working directory in a file under it. Platforms without `flock` or `/proc`
never delete. The tree is renamed aside before deletion, so a gate that was
waiting for the lock starts a fresh tree. With a separately configured Cargo
`build-dir`, gates lock both trees and the size cap does not apply.
`GATE_SWEEP=0` turns the cap and the sweep off.

#### Shared Cargo build directory across worktrees

Local non-CI builds (`make build`, `make check`, `make check-changed`, `make dev-daemon`, `make dev-sandbox-stack`, `make live-rig`) default `CARGO_BUILD_BUILD_DIR` to `${XDG_CACHE_HOME:-$HOME/.cache}/intent/cargo-build-dir` so new worktrees reuse compiled external crates and C/C++ build scripts while final binaries still land in each worktree's `target/`. `scripts/shared_build_dir.py` keys workspace crates per worktree via `RUSTC_WORKSPACE_WRAPPER` and keys `vendor/` path crates by tree hash so concurrent or sequential worktree builds never reuse another worktree's local crate artifacts. Archiving a workspace (`scripts/workspace-archive.sh`) removes its own per-worktree wrapper folder; run `make sweep-shared-cache` (`DRY_RUN=1` lists, `SHARED_CACHE_DAYS=3`, optional `MAX_GB=N`) to safely prune stale units and orphaned wrappers while respecting active Cargo build locks. Isolated gate test targets (`make gate`, `make test*`) keep their single-root `target/intent-gates/` tree so `gate_storage` and `make sweep-gates` reclaim them cleanly. Set `SHARED_BUILD_DIR=0` (or an explicit `CARGO_TARGET_DIR` / `CARGO_BUILD_BUILD_DIR`) to opt out.

On Linux, a shared target that blocks on another worktree's build-dir lock prints a `[build-dir-lock]` line after 5 seconds (`LOCK_WAIT_GRACE`) and then every minute with the wait time and the holder's PID, make target, worktree and age. After `LOCK_WAIT_HINT` minutes (default 10) it prints the fallbacks (`make test-select E=...`, `SHARED_BUILD_DIR=0 make <target>`, or CI). Set `LOCK_WAIT_MAX=<minutes>` to stop the blocked command and exit 75 instead of waiting on; `LOCK_WAIT_WATCH=0` turns the watcher off.

#### Parallel compiler front end

Opt in to rustc's multi-threaded front end for local debug builds with:

```bash
PARALLEL=1 make build
PARALLEL=1 make check            # also check-changed, clippy, lint-sources, gate
PARALLEL=1 make test-changed     # also test, test-select
PARALLEL=1 PARALLEL_THREADS=4 make build
```

It sets `RUSTC_WRAPPER` to `scripts/rustc-parallel.sh`, which adds
`-Zthreads=$PARALLEL_THREADS` (default 8) and `RUSTC_BOOTSTRAP=1` only to rustc
invocations for crates under `packages/intentd`. Registry and git dependencies,
their build-script probes and Cargo's `-vV`/`--print` probes run unchanged, so
dependency feature detection matches CI. A global `RUSTC_BOOTSTRAP=1
RUSTFLAGS=-Zthreads=8` would instead turn on nightly-only code in `anyhow`,
`thiserror` and `proc-macro2`; do not use it.

Measured on intentd at 1.96.0 (32-core shared host, paired against the default):
clean debug builds are about 35–40% faster; rebuilding after an
`intent-services/src/lib.rs` body edit is about 25% faster incremental and about
40% faster with `CARGO_INCREMENTAL=0`; edits to small crates and the link-heavy
`cargo test --no-run` gain little (≈0% and ≈10%). It costs 15–30% more total CPU
and 1–2 GB more peak memory per rustc process, so lower `PARALLEL_THREADS` (or
leave it off) on machines with little RAM. The nightly matching 1.96 crashed
incremental `intent-services` rebuilds even without threads, so use the pinned
stable toolchain, not nightly.

Only `PARALLEL=1` enables it; any other value, including an unrelated
`PARALLEL` from GNU parallel, is ignored. Release, coverage and other goals
reject `PARALLEL=1` before any recipe runs, and both the Makefile and the
wrapper refuse to run when `CI` or `GITHUB_ACTIONS` is set: CI and release
builds never use it. A `RUSTC_WRAPPER` you set in the environment (for example
`sccache`) is chained after the wrapper, but a `rustc-wrapper` from Cargo
configuration is bypassed while `PARALLEL=1` is on; set `RUSTC_WRAPPER=sccache`
explicitly to keep it. Cargo does not fingerprint flags added by a wrapper, so
each thread count builds into its own `parallel-tN` tree under intentd's target directory
(under your `CARGO_TARGET_DIR` when set, in the environment or on the make
command line; a `CARGO_BUILD_BUILD_DIR` likewise gets its own `parallel-tN`
child, otherwise the build-dir follows the target dir), and
switching on, off or to another count never reuses the other setting's artifacts.
The first `PARALLEL=1` build is therefore a full build, binaries land in
its `debug/` subdirectory, and each tree takes its own disk space; delete it to
reclaim it. Resume records for `make test` are kept separate per thread count. A compiler crash under `PARALLEL=1` should be retried without it
before it is reported.

#### Linux x64 callback gates

The full Rust suite uses the canonical ACP callback adapter fixture, which currently
supports **Linux x64 only**, with the descriptor's exact Node version. Native
macOS callback gates are not supported. Mac contributors can run the full gates on
an **existing authorized Linux x64 host** (for example, their Intent daemon host).
Use that host's normal access method; the commands below run in **Bash on Linux**,
not in the Mac terminal. This recipe does not create a host or install a native
provider. The callbacks exercise the frozen adapter/SDK with a scripted query
process, without provider credentials or a native Claude login.

Start with a complete monorepo checkout on Linux at the revision you intend to
validate. For a new checkout, replace the revision below with its full commit SHA:

```bash
set -euo pipefail
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] || {
  echo "Run this recipe on the authorized Linux x64 host." >&2
  exit 1
}
git clone https://github.com/intent-hq/intent.git intent-linux-gates
cd intent-linux-gates
git checkout --detach "<intended-monorepo-commit>"
git submodule update --init --recursive
git rev-parse HEAD
git submodule status
make bootstrap-dev-host
make doctor
```

The recorded gitlinks select the component revisions; do not advance them to
latest main or copy a Mac `node_modules` directory. Private iOS is intentionally
skipped. When testing an unmerged component change, use its reviewed branch/SHA
in this isolated checkout and record that SHA too; no manual pin-bump PR is needed.
Keep the monorepo's `docs/protocol/fixtures/transfer-selection` intact: full gates
also validate those canonical fixtures before Cargo and pass their path to tests.

Bootstrap supplies the repository Rust pin (with rustfmt/Clippy), nextest and host
prerequisites. Use **Python 3.10+** for the gate runner, even if doctor's host-status
minimum is lower. Bootstrap checks the frontend's supported Node range; it does
not promise the callback descriptor's exact version. Activate that exact Node
version using the host's existing tool manager or installed toolchain, put its
`bin` directory on `PATH`, then check it below. The descriptor currently pins
Node `v24.21.0`, npm `11.19.0` and TypeScript `6.0.3`; the checked-out descriptor is
the authority. An available npm launcher is required for the source route; the
provisioner obtains its pinned npm privately when necessary and installs the
locked TypeScript dependencies without package lifecycle scripts.

Continue in the same Linux shell from the monorepo root:

```bash
set -euo pipefail
python3 -I -B -S -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required"'
callback_node=$(python3 -I -B -S -c 'import json; print(json.load(open("packages/intentd/crates/intent-acp/tests/fixtures/claude-callback-adapter.json"))["tools"]["node"])')
[ "$(node --version)" = "$callback_node" ] || {
  echo "Activate descriptor-pinned Node $callback_node on this Linux host first." >&2
  exit 1
}
command -v npm

# New private directory: this run must build, not reuse an existing fixture.
callback_run=$(mktemp -d "$HOME/intent-callback-gates.XXXXXX")
callback_cache="$callback_run/cache"
printf 'Keep setup logs and test receipts under %s\n' "$callback_run"
# env -u NODE_OPTIONS: the provisioner refuses host Node preloads (e.g. a
# monitoring tracer injected into every shell); the gates clear it themselves.
INTENT_ACP_CALLBACK_ADAPTER_FIXTURE=$(env -u NODE_OPTIONS python3 -I -B -S \
  packages/intentd/scripts/prepare-acp-callback-fixture.py \
  --cache-dir "$callback_cache" --build-from-source \
  2>"$callback_run/source-build.log")
export INTENT_ACP_CALLBACK_ADAPTER_FIXTURE

# Revalidate the same cache without acquisition; stdout is only the fixture path.
callback_offline=$(env -u NODE_OPTIONS python3 -I -B -S \
  packages/intentd/scripts/prepare-acp-callback-fixture.py \
  --cache-dir "$callback_cache" --offline \
  2>"$callback_run/offline.log")
[ "$callback_offline" = "$INTENT_ACP_CALLBACK_ADAPTER_FIXTURE" ]
make check-callback-fixture check-transfer-fixture

GATE_CACHE_DIR="$callback_run/gate-runs"
export GATE_CACHE_DIR
make gate 2>&1 | tee "$callback_run/gate.log"
```

The explicit source build needs network access to the descriptor's pinned upstream
archive and npm registry. It verifies archive, patched source, lockfile, packed
artifact and runtime inventory before publishing a ready cache. Keep assignment
and `export` separate as above: `export VAR=$(...)` hides a failed provisioner's
exit status. With `set -euo pipefail`, preparation or gate failure stops the recipe
and remains a failure even through `tee`. Inspect the retained log before retrying.

For later runs, reuse the saved `callback_cache` path with `--offline`, assign and
export its returned fixture path, and rerun preflight. With the fixture variable
unset, `make test`, `make test-changed`, `make test-select`, `make gate`, `make coverage-all`
and `make coverage-changed` do all of this themselves: they use the ready cache under
`~/.cache/intent/acp-callback-fixture`, build it once from verified source like CI when it
is missing (network required; one `~/.cache/intent/acp-callback-fixture-build-*.log` per build), and
put an installed descriptor-pinned Node (for example under nvm) first on PATH when the shell's
default Node differs. Gate preflight also hides host `NODE_OPTIONS` (such as a Datadog preload)
from its checks. A failed build stops the target with one message naming its log; it never
repairs an existing cache. Corrupt caches, mismatched manifests/Node and injected
`NODE_OPTIONS` refuse too when you run the prepare script directly, so prefix it with
`env -u NODE_OPTIONS` on such hosts. Do not bypass validation or edit a ready cache to make it
pass. The optional `--bundle /path/to/pinned-bundle.tar.gz` route requires an
independently supplied matching local bundle; no published download URL exists.

`make gate` includes the full `make test` phase; do not repeat a successful suite.
Use `make test` when only tests are needed, or `RESUME=1 make test` to continue an
interrupted attempt with the same source/settings. The gate owns caller assertions
and validates fixtures before Cargo or resume credit. Keep the printed `record:`
path under `$GATE_CACHE_DIR` with `gate.log`, `source-build.log` and `offline.log`;
[attempt receipts](#test-attempt-receipts-and-resume-coverage) describe how to inspect
completion and failures. A preflight/check failure before the test phase has no
nextest attempt receipt. A callback-only pass does not establish a full-gate pass;
retain unrelated failures as failures.

### Test attempt receipts and resume coverage

Every invocation that resolves a tree/plan identity creates a new attempt:

- Full suite: `GATE_CACHE_DIR/<tree-key>/attempts/<attempt-id>/`
- Changed plan: `GATE_CACHE_DIR/<tree-key>/changed/<plan-key>/attempts/<attempt-id>/`

Normal exits, handled failures and interruptions print `[<label>] record: <path>`.
The terminal shows nextest's readable status lines and the summary; the raw JSON
test events go only to the attempt's `events-N.jsonl`, so run the target directly
and trust its exit code instead of piping it through `tail` or `grep`. A fully resumed run also creates and prints its new record, alongside
`resumed: skipped N tests already passed for this tree`; it has no child results
or new JUnit file. Failures before identity resolution have no attempt. SIGKILL
or daemon loss can prevent final output, so inspect the attempt directories.
An active attempt can update its own files; later invocations never rewrite its
bytes or replace its files, including unfinished attempts and legacy records.
Retention is unchanged: at startup the runner prunes whole tree directories
untouched for seven days; each invocation touches its tree directory. This is
not a separate seven-day lifetime for each attempt.

`run.json` records invocation settings, selections, membership, commands,
configuration paths and observed process statuses. Top-level `exit_code` is the
runner outcome. Each result's `native_exit_code` is the observed child wait
status (negative for a signal); its `exit_code` can remain null if streaming
raised even when cleanup reaped the child. For example, an interrupted runner
can return 143 while nextest returns 100 and writes cancellation JUnit.
`finished_at` and status fields remain null when unobserved. SIGKILL may leave
only an initial receipt and partial raw events, without `coverage.json`, JUnit,
a summary or a finish time; a later run does not invent those missing facts.

`coverage.json` is the test-membership and completion authority, not a Rust code
coverage report. It reconciles exact `[binary_id, test_name]` identities from
`listing-N.json`, `events-N.jsonl`, available JUnit and eligible historical
receipts. `run.json` counters and `summary.txt` are per-child diagnostics and may
count overlapping selections more than once. The report partitions `active`
into disjoint categories:

| Category | Meaning |
|---|---|
| `executed-passed` | Passed in this invocation with no failed or unfinished selection obligation |
| `resumed-passed` | Skipped using a compatible, directly traceable recorded pass |
| `ignored` | Skipped by the selection's ignored-test policy, not merely annotated ignored |
| `failed` | An observed failure in any required selection |
| `unfinished` | Selected but not fully accounted for, including interrupted work |

`inactive_filtered` lists identities excluded from every selection. An ignored
annotation alone does not determine the category: `--run-ignored all` can execute
annotated tests and `--run-ignored only` can skip ordinary ones. Overlap counts
once globally, but every selection must satisfy its own obligations. Inspect
`membership_complete`, `complete`, `errors` and per-selection `unfinished`;
a native zero exit alone cannot prove completion.

`resume_sources` references the shared journal's tree-relative `attempt`,
1-based `selection_index` and raw `event_line` for each credited pass.
Per-selection outcomes retain retry events and identify their source as `raw`,
`junit` or `suite-summary`. JUnit is `absent`, `validated`, or
`validated-partial`: the last means cancellation JUnit corroborates captured
passes and additionally records failures for known started tests whose terminal
stdout was not captured. Those JUnit-only failures invalidate prior pass credit
via `failure_evidence` with `source: junit`; they never manufacture positive
credit or raw event references. Missing JUnit does not erase reliable streamed
passes, but cannot supply unobserved completion. The generated tool config routes
JUnit to this attempt's `junit.xml` (full) or `junit-N.xml` (planned).

Partial resume requires cargo-nextest 0.9.133 or newer. Receipt schema 3 stores
resumed identities in a tool-owned test group in the attempt's TOML, so large
histories do not exceed OS command-line limits. Only resumed tests change groups;
project default filters, user filter unions and pending tests' settings remain
in effect. The generated config and `make doctor` enforce the minimum version;
`make bootstrap-dev-host` upgrades older installations (or run
`cargo install cargo-nextest --locked`). Receipt schemas 1 and 2
remain readable under their original command/config validation, without rewriting
their files or weakening the tree fingerprint.

The tree's `passed.jsonl` and scope-level `complete` pointers are mutable
coordination state. Resume checks compatibility and raw evidence again;
a later failure invalidates earlier credit and completion. Legacy journal rows
or completion markers without verifiable attempt references cause conservative
reruns; old receipts are retained, not upgraded. A completed shortcut revalidates
its source and writes `kind: completed-resume`, `source_attempt` and each
selection's `evidence_attempt` in the coverage report. Its pass categories are
resumed, while native outcomes still belong to that referenced source attempt.

`make test-scripts` checks receipt/resume behavior using captured nextest fixtures
and tiny Python child processes; it needs Python 3.10+, without Rust, nextest or
initialized submodules.

## Filing issues

- Use the [issue forms](https://github.com/intent-hq/intent/issues/new/choose)
  (bug report / feature request) and pick the affected component(s). The forms
  set the issue **Type** (Bug / Feature / Task) — that field is the
  classification; do not add a `bug` or `enhancement` label.
- **Search first** — check existing open *and* closed issues and comment on or
  link an existing issue instead of filing a duplicate.
- Issues are triaged with `component:*` labels, the issue **Type** field, and a
  severity taxonomy that maps onto the issue **Priority** field (Urgent
  crash/data-loss, High broken feature, Medium degraded behavior, Low papercut)
  described in [docs/README.md](docs/README.md).

## Local setup

```bash
git submodule update --init --recursive   # skips the private packages/ios by design
make check
make test
```

## Security issues

Please do not report security vulnerabilities through public issues — see
[SECURITY.md](SECURITY.md). Maintainers landing a fix for a private report follow
[Landing a security fix](docs/RELEASING.md#landing-a-security-fix).

## License

By contributing, you agree that your contributions will be licensed under the
[Apache License 2.0](LICENSE).

### Local Rust compiler cache

Install sccache 0.17 or newer and point it at the team's self-hosted cache
([runbook](docs/SCCACHE_SERVER.md)) with the **read-only** token, which a
maintainer shares with you out of band:

```bash
export SCCACHE_WEBDAV_ENDPOINT=https://172.96.141.217
export SCCACHE_WEBDAV_TOKEN=<read-only-cache-token>
export SCCACHE_WEBDAV_RW_MODE=READ_ONLY
make build
```

`make build` uses the configured cache when `sccache` is on `PATH`; otherwise it
builds normally. An explicitly set `RUSTC_WRAPPER` (including an empty value)
takes precedence. Keep tokens out of tracked files. If changing the endpoint
or credentials while a local sccache server is running, stop that server first
with `sccache --stop-server` so the next build picks up the new environment.

CI writes to the same cache with its own read-write token (see
[docs/RELEASING.md](docs/RELEASING.md)); its `INTENT_SCCACHE_*` settings apply
only to CI jobs. Local builds get the read-only token so developer machines
cannot write into the shared cache. sccache keys include absolute
paths, so a local build only hits entries compiled at the same checkout path;
expect a low hit rate unless your path matches a CI runner's.

### Bash 3 compatibility checks

The `shell-tests-bash3` CI job runs on GitHub-hosted Linux with a checksum-verified
Bash 3.2.57 build. It tests the shell language compatibility needed by macOS
users without consuming a macOS runner. CI restores that build from the Actions cache
through `.github/actions/setup-bash3` (filled on `main` by `bash3-cache.yml`)
and compiles it only on a cache miss. CI runs the shell suites only in the
merge queue, so a local run is the only check before a 3.2-only breakage ejects
the PR. Run it before opening a PR that touches `scripts/*.sh`:

```bash
make bash3   # one-time build (a few minutes; make bootstrap-dev-host installs gcc, make and bison)
REQUIRE_BASH3=1 bash scripts/consumer-checks.test.sh
```

`make bash3` builds the same pinned interpreter into
`${XDG_CACHE_HOME:-~/.cache}/intent-bash3` and does nothing once it is built.
Export `BASH3_CACHE_DIR` (an absolute path) to move the cache. The suites find
the cache through the shared lookup in `scripts/find-bash3.sh`, so `BASH3_BIN`
is only needed for an interpreter elsewhere. On macOS the stock `/bin/bash` is
already 3.2, so the target builds nothing. Without `REQUIRE_BASH3`, a missing interpreter is a skip
notice rather than a failure. `scripts/dev-sandbox.test.sh` has no lookup and
must be started by the interpreter itself, as CI does:
`REQUIRE_BASH3=1 DEV_SANDBOX_TEST_STARTUP_ONLY=1 ~/.cache/intent-bash3/bash scripts/dev-sandbox.test.sh`.
The interpreter is isolated; the build does not replace the system shell.

### Script checks for your change

CI runs the shell suites only in the merge queue, and the Python unit tests
(`make test-scripts`) only once a PR is pushed, so a broken test or a new
shellcheck finding otherwise shows up after a push. Before pushing changes to
`scripts/`, the `Makefile` or `.github/workflows/ci.yml`, run:

```bash
make test-scripts-changed            # changed vs origin/main, incl. uncommitted work
DRY_RUN=1 make test-scripts-changed  # print the plan only
FULL=1 make test-scripts-changed     # run every shell suite
BASE=<ref> make test-scripts-changed # compare with another base
```

It always runs `make lint-shell`. From the `test-scripts` recipe in the
`Makefile` it picks, for each changed `.sh` or `.py` script directly under
`scripts/`, the unittest modules that are the script itself, its own
`test_<name>.py` or a file that names it, and runs them with that recipe's
command. A shared helper, a script another script names, also gets the
modules and suites of every script that uses it, directly or through other
scripts, instead of a full run. Only top-level scripts count as users, so a
check that reaches the script only through a `Makefile` recipe is not picked;
the merge queue still runs it. It runs all of `make test-scripts` for `FULL=1`
and for any other changed file that matches the pathspec of the ci.yml
`python-tests` "Select Python test changes" step (read from that step, so the
lists cannot drift), and skips them when no module names the script.
On pull requests, CI runs `make test-scripts` only when a file in that pathspec
changed; `scripts/test-ci-event-policy.py` fails when a module names a tracked
file (such as the vendored tomli `LICENSE`) the pathspec misses. Test classes
that read `packages/intentd` use `skip_unless_intentd` from
`scripts/intentd_checkout.py`: they skip without the submodule, but when a file
in the "Select intentd test changes" pathspec changes, python-tests checks
intentd out and sets `INTENT_REQUIRE_INTENTD=1`, so a missing file fails instead.
From the ci.yml `shell-tests` job (read from
that job, so the lists cannot drift) it picks, for each changed `.sh` or `.py`
script directly under `scripts/`, the suites that are the script itself, its
own test (`<name>.test.sh` or `test_<name>.py`) or a file that names it; a changed `scripts/*.test.sh` also runs
`lint-fixed-sleeps.sh`. It prints why each suite was picked. It runs every
suite when the `Makefile`, `ci.yml` or `scripts/fixtures/` changed, when neither a
suite nor a `test-scripts` module names a changed script (or, for a shared
helper, any script that uses it), or with `FULL=1`. The merge queue still runs every
suite. For each changed `scripts/*.mjs` with a sibling `.test.mjs`, it runs
that test with `node --test`. Every step runs; the failures are listed at the
end. Like CI it needs node, shellcheck and the `packages/intentd`
submodule. Once the suites' Bash 3 lookup finds an interpreter (after
`make bash3`, or the stock macOS `/bin/bash`), the selected suites rerun their
own checks under it, and it also runs the lines of the ci.yml
`shell-tests-bash3` job that start a selected suite under `"$BASH3_BIN"`
itself (`dev-sandbox.test.sh`, `rustc-parallel.test.sh`); without one it
prints a skip notice. It skips the sccache and runner steps that download tools.

After editing anything under `.github/`, run `make lint-workflows`. It runs the
pinned actionlint (with shellcheck over `run:` scripts) over
`.github/workflows`, and CI's `workflow-lint` job runs the same check on every
PR. Main is kept finding-free, so a finding in a file you touched is new: fix
it, or add a path- and message-scoped ignore to `.github/actionlint.yaml` for a
confirmed false positive. (shellcheck is not pinned, so a newer local copy can
flag an untouched workflow that CI's does not.) `make bootstrap-dev-host` installs actionlint and shellcheck.

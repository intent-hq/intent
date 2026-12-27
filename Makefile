# Intent Monorepo Makefile
#
# Four postures for local work:
#   1. `make dev-daemon` — default dev seat. intentd on an isolated data dir,
#      serving UDS + insecure TCP (`--insecure`) bound on 0.0.0.0:$(DEV_TCP_PORT)
#      (reachable from loopback and LAN). Pairs with `make dev-fe` (which pins
#      the FE to the dev seat's UDS socket) and with the iOS app (`make ios-info`).
#   2. `make release-daemon` — occasional "debug the release app with its own
#      state" seat. intentd on the real data dir, UDS-always and no
#      `--insecure`. No TCP port is bound unless the persisted
#      `server.wsApi.enabled` setting is true, in which case the secure WSS
#      listener binds `server.wsApi.port` (default 5181, outside the derived
#      $(DEV_TCP_PORT) range); if another process holds it, the bind failure
#      is non-fatal and UDS keeps serving.
#   3. `make dev-fe` / `make ios-open` / `make ios-info` — clients pointed at
#      the dev daemon.
#   4. `make dev-prod` — FE dev build connected to the already-running packaged
#      app daemon, showing the same workspaces and agents without starting a
#      second daemon against production state.
#
# `make help` lists every documented target (any recipe whose header ends in
# `## <description>`).

.DEFAULT_GOAL := all

# Local Rust gates build compact artifacts by default (dev/test debug=0,
# CARGO_INCREMENTAL=0): test executables are ~40% debug info, and per-worktree
# gate trees filled the shared dev host's disk (CONTRIBUTING.md -> "Local Rust
# gates"). COMPACT=0 restores line-table debug info. Coverage needs its own
# debug/instrumentation settings, so any coverage goal defaults to COMPACT=0 and
# an explicit COMPACT=1 is rejected before running ANY recipe, including
# parallel/mixed gate + coverage goals.
ifneq ($(filter coverage-%,$(MAKECMDGOALS)),)
COMPACT ?= 0
else
COMPACT ?= 1
endif
# Export only to the Rust compiler/gate recipes (see COMPACT_TARGETS below):
# a global export of the default would leak COMPACT=1 into unrelated recipes
# and into any make they start, where a coverage goal then rejects it.
COMPACT_TARGETS := gate check check-changed clippy clippy-postgres check-windows check-macos lint-sources build-intentd test test-intentd test-changed test-select test-stress list-tests coverage-changed coverage-e2e coverage-all
$(COMPACT_TARGETS): export COMPACT := $(COMPACT)
ifeq ($(COMPACT),1)
ifneq ($(filter coverage-%,$(MAKECMDGOALS)),)
$(error COMPACT=1 is incompatible with coverage targets; rerun coverage with COMPACT=0)
endif
endif
# Expand only for compact compiler recipes; ordinary invocations stay identical.
COMPACT_CARGO = $(if $(filter 1,$(COMPACT)),python3 "$(CURDIR)/scripts/resumable_nextest.py" --compact-cargo)
# Keep a configured shared sccache daemon on a durable host temp dir and restart
# it automatically if an existing daemon points at a deleted or broken folder.
SCCACHE_PREFLIGHT = { [ ! -f "$(CURDIR)/scripts/with-sccache.sh" ] || bash "$(CURDIR)/scripts/with-sccache.sh" --ensure-server --cwd "$(INTENTD_DIR)"; }

# The intentd tree every Rust target uses. The environment form
# (`INTENTD_DIR=<worktree> make test-stress`) chooses it like the make-argument
# form; a plain `=` here once overrode it, so gates silently tested
# packages/intentd instead of the agent's worktree. An empty value is the default.
INTENTD_DIR ?= packages/intentd
ifeq ($(strip $(INTENTD_DIR)),)
INTENTD_DIR = packages/intentd
endif
# INTENTD_DIR as an absolute path; an absolute INTENTD_DIR stays as it is.
INTENTD_ABS = $(if $(filter /%,$(firstword $(INTENTD_DIR))),$(INTENTD_DIR),$(CURDIR)/$(INTENTD_DIR))

# Shared Cargo intermediate build-dir across local worktrees (Cargo build.build-dir):
# lets every worktree reuse compiled external crates and C/C++ build scripts
# while keeping each worktree's final binaries isolated under its own target/.
# Scoped to build, lint, and dev-sandbox goals only — isolated gate test goals
# (`gate`, `test`, `test-intentd`, `test-changed`, `test-select`, `test-stress`)
# keep a single-root `target/intent-gates/<id>` tree so `gate_storage` size caps
# and `make sweep-gates` reclaim them cleanly. Disabled in CI, when the caller
# sets an explicit target/build dir, or via SHARED_BUILD_DIR=0.
SHARED_BUILD_DIR ?= 1
SHARED_BUILD_DIR_GOALS := all build build-intentd check check-changed clippy clippy-postgres lint-sources dev-daemon dev-sandbox-stack live-rig
SHARED_BUILD_DIR_ACTIVE :=
ifeq ($(CI)$(GITHUB_ACTIONS),)
ifneq ($(SHARED_BUILD_DIR),0)
ifeq ($(filter-out $(SHARED_BUILD_DIR_GOALS),$(or $(MAKECMDGOALS),all)),)
ifeq ($(CARGO_BUILD_BUILD_DIR)$(CARGO_TARGET_DIR)$(CARGO_BUILD_TARGET_DIR),)
ifneq ($(or $(XDG_CACHE_HOME),$(HOME)),)
export CARGO_BUILD_BUILD_DIR := $(or $(XDG_CACHE_HOME),$(HOME)/.cache)/intent/cargo-build-dir
export INTENT_SHARED_BUILD_DIR := 1
SHARED_BUILD_DIR_ACTIVE := 1
endif
else ifeq ($(INTENT_SHARED_BUILD_DIR),1)
SHARED_BUILD_DIR_ACTIVE := 1
endif
endif
endif
endif
# Per-worktree isolation for workspace and vendored path crates inside the
# shared Cargo build dir (scripts/shared_build_dir.py); expands only when
# SHARED_BUILD_DIR is active, with no parse-time side effects. On Linux it also
# reports a wait on another worktree's build-dir lock (holder, target, age) every
# minute, prints fallbacks after LOCK_WAIT_HINT minutes (10), and exits 75 after
# LOCK_WAIT_MAX minutes when set.
SHARED_BUILD_CARGO = $(if $(SHARED_BUILD_DIR_ACTIVE),python3 -S -B "$(CURDIR)/scripts/shared_build_dir.py" --intentd-dir "$(INTENTD_ABS)" --target "$@" --)

# PARALLEL=1: opt-in rustc parallel front end (-Zthreads=PARALLEL_THREADS,
# default 8) for intentd's own crates in local debug builds, through the
# scripts/rustc-parallel.sh RUSTC_WRAPPER (CONTRIBUTING.md -> "Parallel
# compiler front end"). Only `1` enables it, so an unrelated PARALLEL in the
# environment (GNU parallel reads it as options) is ignored, and PARALLEL=1 is
# kept out of recipe environments (MAKEFLAGS still reaches sub-makes). Release, coverage and every other goal reject it before
# any recipe runs, as does CI. A recursive make (gate -> test) inherits the
# wrapper; INNER keeps a caller's own RUSTC_WRAPPER (e.g. sccache) chained.
PARALLEL_THREADS ?= 8
PARALLEL_GOALS := all build build-intentd check check-changed clippy clippy-postgres lint-sources gate test test-intentd test-changed test-select test-stress
PARALLEL_WRAPPER := $(CURDIR)/scripts/rustc-parallel.sh
ifeq ($(PARALLEL),1)
ifneq ($(CI)$(GITHUB_ACTIONS),)
$(error PARALLEL=1 is for local developer builds only; it is rejected under CI)
endif
ifneq ($(filter-out $(PARALLEL_GOALS),$(or $(MAKECMDGOALS),all)),)
$(error PARALLEL=1 supports only: $(PARALLEL_GOALS); rerun $(filter-out $(PARALLEL_GOALS),$(MAKECMDGOALS)) without it)
endif
ifneq ($(RUSTC_WRAPPER),$(PARALLEL_WRAPPER))
export INTENT_PARALLEL_INNER_WRAPPER := $(RUSTC_WRAPPER)
endif
export INTENT_PARALLEL_ROOT := $(INTENTD_ABS)
export INTENT_PARALLEL_THREADS := $(PARALLEL_THREADS)
export RUSTC_WRAPPER := $(PARALLEL_WRAPPER)
# Cargo does not fingerprint flags a RUSTC_WRAPPER adds, so artifacts built with
# and without -Zthreads (or with another count) would each look Fresh to the
# other. Give every thread count its own output tree under the caller's target
# dir (and build-dir, when one is set); a recursive make reuses the recorded
# bases instead of nesting another level. `override` also beats command-line
# CARGO_TARGET_DIR=/CARGO_BUILD_BUILD_DIR= assignments, which are kept as bases.
PARALLEL_TARGET_BASE := $(or $(INTENT_PARALLEL_TARGET_BASE),$(CARGO_TARGET_DIR),$(CARGO_BUILD_TARGET_DIR),$(INTENTD_ABS)/target)
PARALLEL_BUILD_BASE := $(if $(INTENT_PARALLEL_BUILD_BASE),$(filter-out -,$(INTENT_PARALLEL_BUILD_BASE)),$(CARGO_BUILD_BUILD_DIR))
override export INTENT_PARALLEL_TARGET_BASE := $(PARALLEL_TARGET_BASE)
override export INTENT_PARALLEL_BUILD_BASE := $(or $(PARALLEL_BUILD_BASE),-)
override export CARGO_TARGET_DIR := $(PARALLEL_TARGET_BASE)/parallel-t$(PARALLEL_THREADS)
override export CARGO_BUILD_BUILD_DIR := $(or $(PARALLEL_BUILD_BASE),$(PARALLEL_TARGET_BASE))/parallel-t$(PARALLEL_THREADS)
unexport PARALLEL
endif
# An overridden FE_DIR may hold spaces for the FE recipes only; SUBMODULES is a
# make word list, so the submodule targets need the default path.
FE_DIR = packages/cloudlands-fe
IOS_DIR = packages/ios
INTENT_APPS_DIR = packages/intent-apps
INTENT_OS_DIR = packages/intent-os

# FE dependency freshness guard shared by every target that needs an installed
# frontend tree. pnpm writes the lockfile it installed from to
# node_modules/.pnpm/lock.yaml, so the tree is stale when that copy is missing
# or no longer byte-identical to pnpm-lock.yaml. Use as `$(FE_DEPS_FRESH) || (...)`.
FE_DEPS_FRESH = [ -f "$(FE_DIR)/node_modules/.pnpm/lock.yaml" ] && cmp -s "$(FE_DIR)/pnpm-lock.yaml" "$(FE_DIR)/node_modules/.pnpm/lock.yaml"
FE_DEPS_INSTALL_MSG = installing/refreshing FE deps (lockfile changed or node_modules missing)

# cargo install may place subcommands outside PATH when cargo itself comes from
# a distro package. Make every recipe discover the effective install bin dir.
CARGO_BIN_DIR ?= $(or $(CARGO_INSTALL_ROOT),$(CARGO_HOME),$(HOME)/.cargo)/bin
# Route every Rust recipe through the rustup toolchain pinned by
# packages/intentd/rust-toolchain.toml, even when another cargo (Homebrew,
# distro) is first on the caller's PATH. `rustup which` resolves the pin from
# $(INTENTD_DIR) without triggering a toolchain download (RUSTUP_AUTO_INSTALL=0
# guards rustup >= 1.28 auto-install). When rustup or the toolchain is absent
# this expands to empty and behavior is unchanged. cargo-nextest and other
# installed subcommands stay discoverable via $(CARGO_BIN_DIR).
#
# Resolution is deferred (recursive `=`), not parse-time (`:=`): on a fresh
# clone $(INTENTD_DIR) is an empty submodule dir until
# `ensure-intentd-submodule` runs, so a parse-time probe leaves the FIRST
# fmt/clippy/check of a clone unpinned. Make rebuilds the exported environment
# per recipe, so a deferred probe runs after prerequisites and sees the
# populated submodule. The probe requires rust-toolchain.toml to be readable —
# without it `rustup which` silently answers with the caller's DEFAULT
# toolchain, which is exactly the unpinned cargo this export exists to bypass.
# ORIG_PATH snapshots the caller's PATH so the recursive export never
# references itself, and $(addsuffix) keeps the export to a single
# $(RUSTUP_CARGO) expansion — one ~10ms `rustup which` per recipe, which no
# cargo invocation notices. An $(eval) memo does not help: an assignment made
# while make builds a recipe's environment does not outlive that expansion.
ORIG_PATH := $(PATH)
RUSTUP_CARGO = $(shell cd $(INTENTD_DIR) 2>/dev/null && [ -r rust-toolchain.toml ] && RUSTUP_AUTO_INSTALL=0 rustup which cargo 2>/dev/null)
export PATH = $(addsuffix :,$(dir $(RUSTUP_CARGO)))$(CARGO_BIN_DIR):$(ORIG_PATH)

# `ensure-submodules` covers ALL submodules (intentd + FE + iOS + intent-apps +
# intent-os), initializing any that are missing. intent-apps and intent-os are
# public and small, so they initialize like intentd and the FE. The FE and iOS submodules are heavy and not needed for
# backend-only workflows, so those workflows use the narrower per-submodule
# targets instead: `ensure-intentd-submodule` for every Rust target
# (build/test/fmt/clippy/check), and `ensure-fe-submodule` /
# `ensure-ios-submodule` on demand (same idempotent init-if-missing contract).
SUBMODULES = $(INTENTD_DIR) $(FE_DIR) $(IOS_DIR) $(INTENT_APPS_DIR) $(INTENT_OS_DIR)

# Dev-seat data + ports (overridable, e.g. `make dev-daemon DEV_TCP_PORT=6181`).
#
# DEV_DATA_DIR is a dedicated, gitignored dir under the monorepo so the dev
# seat never touches the packaged app's real data dir (Config::resolve in
# packages/intentd/crates/intent-core/src/config.rs honours INTENTD_DATA_DIR).
#
# DEV_TCP_PORT is the intentd TCP/WebSocket base port for the dev seat's
# insecure plain-ws:// listener. It serves the iOS app (`make ios-info`) and
# any client pointed at it explicitly via INTENTD_WS_URL — not the FE's
# default: the FE's zero-config default is UDS at the platform data-dir
# socket, honoring INTENTD_DATA_DIR (resolveBackendConfig in
# packages/cloudlands-fe/src/features/backend/main/backend-connection.ts),
# and `make dev-fe` pins the FE to the dev seat's UDS socket. The daemon
# reads it via the INTENTD_TCP_PORT env seam (ws_options_from_env in
# packages/intentd/crates/intentd/src/main.rs).
#
# DEV_PORT is a separate FE-only knob: the Electron dev launcher uses it to
# namespace its userData directory (resolveDevUserDataDirName in
# packages/cloudlands-fe/src/main/utils/resolve-dev-instance.ts), keeping
# parallel dev Electrons off each other's SingletonLock. It has nothing to do
# with intentd's TCP port and is passed through to the FE unchanged.
DEV_DATA_DIR ?= $(CURDIR)/.dev/intentd
# Resolve one stable, free port block for this worktree when a target first
# expands a port variable. The memoized result keeps non-listener targets such
# as doctor, bootstrap-dev-host, and sandbox-stop independent of port tooling
# and availability. The `?=` assignments preserve exact overrides.
DEV_PORT_VALUES =
resolve_dev_ports = $(if $(strip $(DEV_PORT_VALUES)),,$(eval DEV_PORT_VALUES := $(shell DEV_PORT= DEV_TCP_PORT= BRIDGE_PORT= CDP_PORT= scripts/dev-ports.sh || printf '__DEV_PORTS_ERROR__=1\n')))$(if $(filter __DEV_PORTS_ERROR__=1,$(DEV_PORT_VALUES)),$(error Could not resolve development ports; see the dev-ports error above))
dev_port_value = $(call resolve_dev_ports)$(patsubst $(1)=%,%,$(filter $(1)=%,$(DEV_PORT_VALUES)))
DEV_PORT ?= $(call dev_port_value,DEV_PORT)
DEV_TCP_PORT ?= $(call dev_port_value,DEV_TCP_PORT)
SANDBOX_READY_TIMEOUT ?= 60
SANDBOX_WARM_TIMEOUT ?= 60
INTENTD_PROFILE ?= dev
# Injectable platform seam for dev-prod's packaged-daemon socket default.
# An explicit INTENTD_SOCKET always takes precedence.
DEV_PROD_PLATFORM ?= $(shell uname -s)
# BRIDGE_PORT is the loopback port for `make uds-to-unauthed-wss-bridge` — the
# source-only dev shim that exposes the installed daemon's UDS socket as an
# UNAUTHENTICATED plain ws:// endpoint on 127.0.0.1. Its derived default stays
# clear of 5181 (held by the daemon's authed WSS for iOS). Overridable, e.g.
# `make uds-to-unauthed-wss-bridge BRIDGE_PORT=5182`.
BRIDGE_PORT ?= $(call dev_port_value,BRIDGE_PORT)
CDP_PORT ?= $(call dev_port_value,CDP_PORT)
# Injectable platform seam for the bridge's installed-daemon socket default.
# An explicit INTENTD_SOCKET always takes precedence.
BRIDGE_PLATFORM ?= $(shell uname -s)

.PHONY: check-app-ui-targets check-provider-profile-bases check-app-guide-sources check-app-guide check-agent-feature-toggles check-keybindings-doc check-transfer-methods check-protocol-status-labels check-doc-links check-note-truncated-read-contract check-browser-routing-contract check-condensed-timeline-contract check-suggested-prompts-contract check-turn-start-contract check-fixture-copies check-agent-worker-contract test-transfer-selection-contract check-transfer-selection-contract check-backend-keychain-contract ports status consumer-checks docs-check check-protocol-catalog check-mcp-bindings mcp-bindings-doc check-makefile-targets check-protocol-field-parity check-rulesets event-catalog-check shipped-in pin-includes release-status runner-rollout monitoring-rollout rpc agent-eval agent-eval-metrics
ports: ## Print this worktree's resolved development ports
	@set -- .dev/sandbox/*.json; if [ -e "$$1" ]; then \
		echo "[ports] Note: these ports are for the next start; read running ports from 'make sandbox-status' or .dev/sandbox/<mode>.json." >&2; \
	fi
	@printf '%s\n' "DEV_PORT=$(DEV_PORT)" "DEV_TCP_PORT=$(DEV_TCP_PORT)" "BRIDGE_PORT=$(BRIDGE_PORT)" "CDP_PORT=$(CDP_PORT)"

status: ## Show host, ports, sandboxes, submodule/PR state, and overlapping open PRs (STATUS_JSON=1 for JSON; DEV_STATUS_PORT_TIMEOUT=<seconds> bounds the port probe and DEV_STATUS_PROBE_TIMEOUT=<seconds> every other probe, default 10 each)
	@DEV_PORT="$(DEV_PORT)" DEV_TCP_PORT="$(DEV_TCP_PORT)" BRIDGE_PORT="$(BRIDGE_PORT)" CDP_PORT="$(CDP_PORT)" \
		STATUS_JSON="$(STATUS_JSON)" scripts/dev-status.sh

# Every monorepo consumer check the ci.yml docs-check job runs, as one runner
# that keeps going past a failure and ends with a per-check table naming the
# monorepo file(s) to update. The upstream (intentd / cloudlands-fe) consumer
# job calls the same script, so the two lists cannot drift. Advisory checks:
# CONSUMER_CHECKS_ADVISORY="<targets>"; CONSUMER_CHECKS_CONTEXT=upstream adds
# the fix-order line. See scripts/consumer-checks.sh for the mechanism.
consumer-checks: ## Run every monorepo consumer check (docs, catalogs, field parity) and print a per-check fix-path summary
	@MAKE="$(MAKE)" scripts/consumer-checks.sh

test-transfer-selection-contract: ensure-intentd-submodule ensure-fe-submodule ## Regenerate the transfer-selection contract and feed fresh responses to ModelPicker (requires both pinned harnesses and installed FE deps)
	@node scripts/test-transfer-selection-contract.mjs

check-transfer-selection-contract: ## Validate transfer-selection fixtures and provenance without compiling components
	@node scripts/check-transfer-selection-contract.mjs

check-app-ui-targets: ## Check Assistant navigation against the frontend registry
	@node scripts/check-app-ui-targets.mjs

# Every file intentd's assistant-app-guide.md cites in a `<!-- Sources: ... -->`
# comment must exist in the component it names at the recorded gitlink (git
# objects only; packages/ios citations are skipped). The upstream consumer job
# sets CHECK_APP_GUIDE_SOURCES_UPSTREAM=1: each checkout's HEAD is read, and a
# missing cloudlands-fe file only warns there (docs leading or trailing the
# pin); the auto/submodule-bump PR stays strict. Both modes also parse the
# checked-out guide (uncommitted edits included) and fail on malformed
# comments; intentd's pr-static job runs that parse alone (--format-only).
CHECK_APP_GUIDE_SOURCES_UPSTREAM ?=
check-app-guide-sources: ensure-intentd-submodule ensure-fe-submodule ## Check that the assistant app guide's Sources comments are well formed in the checked-out guide and cite files present at the pinned components (CHECK_APP_GUIDE_SOURCES_UPSTREAM=1 reads checkout HEADs and warns for cloudlands-fe)
	@node scripts/check-app-guide-sources.mjs $(if $(filter 1,$(CHECK_APP_GUIDE_SOURCES_UPSTREAM)),--upstream)

# Local gate counterpart to CI's guide consumer checks: when intentd's
# assistant-app-guide.md differs from BASE (default origin/main), run
# check-app-ui-targets and check-app-guide-sources so wording, route, version,
# and citation mistakes fail in `make check` before CI (intentd#4128).
check-app-guide: ensure-intentd-submodule ensure-fe-submodule ## Run guide checks (check-app-ui-targets + check-app-guide-sources) when intentd's assistant-app-guide.md differs from BASE (default origin/main)
	@node scripts/check-app-guide.mjs --intentd-dir '$(subst ','\'',$(INTENTD_DIR))' --fe-dir '$(subst ','\'',$(FE_DIR))'$(if $(BASE), --base '$(subst ','\'',$(BASE))')

check-doc-links: ## Check agent-facing Markdown links, paths, and heading anchors (CI: repo-hygiene without submodules, docs-check with the component pins)
	@node --test scripts/check-doc-links.test.mjs
	@node scripts/check-doc-links.mjs

check-note-truncated-read-contract: ## Validate the truncated note read vectors (no component runtime proof)
	@node --test docs/protocol/fixtures/notes/*.test.mjs

check-browser-routing-contract: ## Validate the browser-routing cases against REV-2 and intentd's copy (no component runtime proof)
	@node --test docs/protocol/fixtures/browser-routing/contract.test.mjs
	@node scripts/browser-routing-contract.mjs check

check-suggested-prompts-contract: ## Validate the shared suggested-prompts block cases and any adopted component copies (no component runtime proof)
	@node --test scripts/suggested-prompts-contract.test.mjs
	@node scripts/suggested-prompts-contract.mjs check

check-condensed-timeline-contract: ## Validate the shared condensed-timeline classification cases and any adopted component copies (no component runtime proof)
	@node --test scripts/condensed-timeline-contract.test.mjs
	@node scripts/condensed-timeline-contract.mjs check

check-turn-start-contract: ## Check the turn-start events fixture against event-types.json and the 06-events.md §6.6 table (no component runtime proof)
	@node --test scripts/turn-start-contract.test.mjs
	@node scripts/check-turn-start-contract.mjs

check-provider-profile-bases: ## Check the provider-profiles.md profile-base table and base-only reserved keys against intentd's provider registry golden
	@node --test scripts/check-provider-profile-bases.test.mjs
	@node scripts/check-provider-profile-bases.mjs

check-fixture-copies: ## Fail when a component copies a docs/protocol fixture without the shared fixture-copy tool, then check every registered copy
	@node --test scripts/lib/fixture-copy.test.mjs scripts/check-fixture-copies.test.mjs scripts/hello-capabilities-contract.test.mjs
	@node scripts/check-fixture-copies.mjs

check-agent-worker-contract: ## Validate synthetic worker observation goldens, model and regression sensitivity
	@node scripts/agent-worker-contract.mjs
	@node --test scripts/agent-worker-contract.test.mjs scripts/agent-worker-contract-sensitivity.test.mjs

check-backend-keychain-contract: ## Validate canonical backend Keychain fixtures and any adopted component mirrors without compilation
	@node scripts/backend-keychain-contract.mjs check

# Every docs/protocol/fixtures/**/*.test.mjs, discovered by
# scripts/protocol-fixture-tests.mjs (no hand-kept list). It fails when a file
# under docs/protocol/ imports node:test without matching that pattern, so no
# fixture test is silently skipped. docs-check depends on it and the ci.yml
# docs-check job calls it, so a local pass means the CI step passes too.
check-protocol-fixture-tests: ## Run every docs/protocol/fixtures/**/*.test.mjs (found by glob) and fail on node:test files nothing runs
	@node --test scripts/protocol-fixture-tests.test.mjs
	@node scripts/protocol-fixture-tests.mjs

# A capability the pinned intentd advertises in client.hello server.capabilities
# must not be labelled "prepared" or "not implemented" in docs/protocol/. Labels
# that were already stale are grandfathered in
# scripts/protocol-status-labels-baseline.txt (ratchets down); an accurate label
# on an unfinished part of a shipped feature gets a reasoned UNFINISHED entry in
# the script. Docs lead the pin: drop the label before the intentd PR that
# starts advertising the capability.
check-protocol-status-labels: ensure-intentd-submodule ## Check that docs/protocol does not label a capability the pinned intentd advertises as "prepared" or "not implemented" (baseline scripts/protocol-status-labels-baseline.txt)
	@node --test scripts/check-protocol-status-labels.test.mjs
	@node scripts/check-protocol-status-labels.mjs --intentd-dir "$(INTENTD_DIR)"

# check-doc-links is a prerequisite so a local docs-check gives the answer of
# the ci.yml docs-check job's doc link check before a push (PR #8244 passed
# locally, then failed CI on placeholder paths read as real ones).
docs-check: event-catalog-check check-mcp-bindings check-protocol-fixture-tests check-protocol-status-labels check-doc-links ## Check documented development targets, knobs, remote-host guidance, doc links, protocol-doc line lengths, protocol table cell counts, every protocol fixture test, and protocol status labels against the pinned intentd capabilities
	@scripts/docs-check.sh
	@node scripts/check-doc-line-length.mjs
	@node --test scripts/check-doc-line-length.test.mjs
	@node --test scripts/lib/markdown-tables.test.mjs
	@node scripts/check-doc-table-cells.mjs
	@node --test scripts/check-doc-table-cells.test.mjs

check-protocol-catalog: ## Check docs/protocol method catalog against methods/*.md and intentd's catalog.rs
	@node scripts/check-protocol-catalog.mjs

# The MCP `ws.*` binding surface is documented only by the help-text constants
# in intentd's tools.rs; docs/protocol/methods/mcp-bindings.md is the generated
# signature index, and prose mentions under docs/protocol/ must match it.
# The help text is read from the packages/intentd checkout (the run names the
# checkout and the recorded pin, and warns when they differ); PINNED=1 reads it
# from the recorded gitlink through git objects instead. A missing packages/intentd
# checkout fails the check (and so docs-check / consumer-checks); set
# ALLOW_MISSING_INTENTD=1 only when running without the submodule on purpose.
PINNED ?=
ALLOW_MISSING_INTENTD ?=
check-mcp-bindings: ## Check docs/protocol ws.* MCP binding index and prose against intentd's help text (PINNED=1 reads the recorded gitlink instead of the checkout; fails without packages/intentd unless ALLOW_MISSING_INTENTD=1)
	@node scripts/check-mcp-bindings.mjs $(if $(PINNED),--pinned) $(if $(filter 1,$(ALLOW_MISSING_INTENTD)),--allow-missing-intentd)

mcp-bindings-doc: ## Regenerate docs/protocol/methods/mcp-bindings.md from intentd's help text (PINNED=1 reads the recorded gitlink instead of the checkout)
	@node scripts/check-mcp-bindings.mjs --write $(if $(PINNED),--pinned)

# Every `cargo ... -p <crate> --test <name>` this Makefile runs inside
# INTENTD_DIR must exist at the pinned intentd gitlink; a Makefile change that
# depends on an unmerged intentd PR must wait for the auto-bump.
# CHECK_MAKEFILE_TARGETS_GITLINK=<rev> checks another intentd commit instead
# (the upstream consumer-checks job passes HEAD, the caller's own head).
CHECK_MAKEFILE_TARGETS_GITLINK ?=
check-makefile-targets: ensure-intentd-submodule ## Check Makefile-referenced intentd crates and --test targets exist at the pinned gitlink
	@node scripts/check-makefile-targets.mjs --intentd-dir "$(INTENTD_DIR)" $(if $(CHECK_MAKEFILE_TARGETS_GITLINK),--gitlink $(CHECK_MAKEFILE_TARGETS_GITLINK))

# Every wire field an intentd row struct emits (AgentLite, Workspace) must be
# present in the cloudlands-fe type that consumes it, or listed in the script's
# ignore manifest with a reason; a stale ignore entry is a warning, not a failure.
# When a component checkout is off its recorded pin, a missing field is compared
# again against PARITY_BASE (default origin/main; empty when CI is set and not
# false/0) the way
# the upstream monorepo-consumer-checks job compares a component PR against
# monorepo main; a field that passes there is a pin-drift warning, not an error.
# PARITY_BASE= keeps the strict comparison against this worktree's docs and pins.
PARITY_BASE ?= $(if $(filter-out false 0,$(CI)),,origin/main)
CHECK_PROTOCOL_FIELD_PARITY_UPSTREAM ?=
check-protocol-field-parity: ensure-intentd-submodule ensure-fe-submodule ## Check intentd row struct fields and wire enum values against the cloudlands-fe types that consume them (PARITY_BASE=<ref> for off-pin checkouts, default origin/main; CHECK_PROTOCOL_FIELD_PARITY_UPSTREAM=1 warns on docs-only row-field mismatches)
	@node scripts/check-protocol-field-parity.mjs --intentd-dir "$(INTENTD_DIR)" --fe-dir "$(FE_DIR)" $(if $(PARITY_BASE),--base "$(PARITY_BASE)") $(if $(filter 1,$(CHECK_PROTOCOL_FIELD_PARITY_UPSTREAM)),--upstream)$(CHECK_DEFER_PARITY)

# Every agentFeatures.* setting intentd registers for settings.list must have a
# Settings -> Agent features toggle in cloudlands-fe (FEATURE_PATHS / FEATURES),
# or an EXEMPT entry with a reason in the script, landed before the intentd PR.
# An FE-only toggle or a stale EXEMPT entry warns; see docs/README.md.
check-agent-feature-toggles: ensure-intentd-submodule ensure-fe-submodule ## Check every intentd agentFeatures.* setting has a cloudlands-fe Agent features toggle (or a reasoned EXEMPT entry) and appears in the settings.md Agent features list
	@node scripts/check-agent-feature-toggles.mjs --intentd-dir "$(INTENTD_DIR)" --fe-dir "$(FE_DIR)"

# Every cloudlands-fe SHORTCUT_DEFAULTS id needs a docs/fe/KEYBINDINGS.md row
# showing its chord; a docs-first chord change needs a PENDING entry in the
# script. See docs/fe/KEYBINDINGS.md#moving-a-shortcut.
check-keybindings-doc: ensure-fe-submodule ## Check docs/fe/KEYBINDINGS.md lists every cloudlands-fe SHORTCUT_DEFAULTS shortcut with its current chord
	@node scripts/check-keybindings-doc.mjs --fe-dir "$(FE_DIR)"

check-transfer-methods: ensure-intentd-submodule ensure-fe-submodule ## Check every intentd BulkTransfer method the app calls rides a cloudlands-fe transfer connection (TRANSFER_METHODS / BROWSER_TRANSFER_METHODS), and that neither lists a capped read
	@node scripts/check-transfer-methods.mjs --intentd-dir "$(INTENTD_DIR)" --fe-dir "$(FE_DIR)"

# The live main-branch rulesets of intent, intentd and cloudlands-fe (required
# CI Gate check, thread resolution, merge queue) are snapshotted under
# .github/rulesets/; a silent edit on GitHub shows up as drift. UPDATE=1
# accepts the live rules into the snapshots; a token avoids the unauthenticated
# rate limit. With RULESET_ADMIN_TOKEN set (administration read on the three
# repositories) the rulesets' bypass actors are compared with
# .github/rulesets/*.bypass.json too; without it they are skipped with a warning.
check-rulesets: ## Check live GitHub main branch rulesets against .github/rulesets/*.json (UPDATE=1 rewrites them; RULESET_ADMIN_TOKEN adds bypass actors)
	@node scripts/check-rulesets.mjs $(if $(UPDATE),--update)

# The event-type catalog is vendored on three surfaces: the intentd golden
# (source of truth), the protocol sidecar docs/protocol/event-types.json, and
# the iOS test fixture. A copy whose submodule is not initialized is skipped.
event-catalog-check: ## Check the protocol event-type sidecar against the intentd golden, the iOS fixture, and 06-events.md
	@node scripts/check-event-catalog.mjs

# Release tracking: which cloudlands-releases alpha first carries one or more
# merged commits. Pass one pair as COMPONENT=... SHA=..., or several as
# PAIRS="intentd:<sha> cloudlands-fe:<sha>" (space-separated component:sha
# tokens, forwarded as positional pairs; the tag must carry every pair). The
# script exits 3 for "not shipped yet", 5 when additionally a human must act
# (re-run a failed intentd Release-plz run, or fix it when the same error
# repeats across main commits; or re-run a cloudlands-fe Release Alpha job
# queued past SHIPPED_IN_STALL_MINUTES, default 30; 0 disables that probe),
# 6 when release-plz confirmed the intentd commits need no release (they ride
# the next one), and 4 for a transient
# GitHub failure (rate limit, 5xx, network) worth retrying (make reports them
# as `Error 3` / `Error 5` / `Error 6` / `Error 4`); background hooks should
# invoke scripts/shipped-in.sh directly so they can branch on those codes.
# `LIMIT=N` widens the scan window past the newest 10 releases.
shipped-in: ## Print the first cloudlands-releases tag (plus the sitter-v release for intentd sitter commits) carrying COMPONENT=intentd|cloudlands-fe SHA=<commit>, or every pair in PAIRS="intentd:<sha> cloudlands-fe:<sha>" (script exit 3 = not yet, 5 = not yet and a person must re-run a release run or fix a repeated failure, 6 = no intentd release needed, 4 = transient gh failure)
	@set -- $(if $(COMPONENT)$(SHA),"$(COMPONENT)" "$(SHA)",); \
	for pair in $(PAIRS); do \
		case "$$pair" in \
			*:*) set -- "$$@" "$${pair%%:*}" "$${pair#*:}" ;; \
			*) echo "shipped-in: PAIRS entries must be <component>:<sha>, got '$$pair'" >&2; exit 2 ;; \
		esac; \
	done; \
	scripts/shipped-in.sh "$$@" $(if $(LIMIT),--limit "$(LIMIT)",)

# Does the monorepo main pin of a component include a commit yet? A monorepo PR
# that calls a component change (a Makefile flag, a documented method) merges
# only after the auto-bump pins it (intent#8512 waited on cloudlands-fe#4146).
# Same COMPONENT/SHA and PAIRS arguments as shipped-in; pass the component's
# merge commit on main. The script exits 3 while any commit is not pinned yet
# and 4 for a transient GitHub failure (make reports `Error 3` / `Error 4`);
# background hooks should invoke scripts/pin-includes.sh directly so they can
# branch on those codes.
pin-includes: ## Check that the intent-hq/intent main pin of COMPONENT=intentd|cloudlands-fe includes SHA=<commit>, or every pair in PAIRS="intentd:<sha> cloudlands-fe:<sha>" (script exit 3 = not pinned yet, 4 = transient gh failure)
	@set -- $(if $(COMPONENT)$(SHA),"$(COMPONENT)" "$(SHA)",); \
	for pair in $(PAIRS); do \
		case "$$pair" in \
			*:*) set -- "$$@" "$${pair%%:*}" "$${pair#*:}" ;; \
			*) echo "pin-includes: PAIRS entries must be <component>:<sha>, got '$$pair'" >&2; exit 2 ;; \
		esac; \
	done; \
	scripts/pin-includes.sh "$$@"

# Read-only release train snapshot for intentd and cloudlands-fe; every lookup
# is fail-soft (a failed one prints `unavailable`). See docs/RELEASING.md →
# Where to look.
release-status: ## Print the release train: latest tags, channel versions, fe daemon pin, release PRs with CI and merge-queue state, merge queue head, unshipped commits, last auto-cut decision, last auto-pin run, @intent-hq/web npm dist-tag drift, runner overrides (STATUS_JSON=1 for JSON; NO_LOGS=1 skips the slow run-log fetch)
	@STATUS_JSON="$(STATUS_JSON)" scripts/release-status.sh $(if $(NO_LOGS),--no-logs,)

# Roll this checkout's infra/runners out to the self-hosted runner fleet, host
# by host (needs root SSH to them). See docs/GITHUB_RUNNERS.md → Install or update.
runner-rollout: ## Copy infra/runners to each runner host, install, check the image and restart idle slots, stopping at the first failure (HOSTS="intent-ci1 intent-ci2" for some; default every host; REPLACE_CONFIG=1 applies the committed runners.env)
	@infra/runners/rollout.sh $(if $(filter 1,$(REPLACE_CONFIG)),--replace-config) $(HOSTS)

# Roll this checkout's infra/monitoring (Grafana Alloy -> Grafana Cloud Free)
# out across the host fleet (needs root SSH). See docs/MONITORING.md.
monitoring-rollout: ## Roll out Grafana Alloy monitoring to the fleet (HOSTS="..." for a subset; CREDENTIALS_FILE=... pushes /etc/alloy/grafana-cloud.env; UPGRADE=1 upgrades alloy; REMOVE_DATADOG=1 purges Datadog after Alloy is active)
	@infra/monitoring/rollout.sh $(if $(CREDENTIALS_FILE),--credentials-file "$(CREDENTIALS_FILE)") $(if $(filter 1,$(UPGRADE)),--upgrade) $(if $(filter 1,$(REMOVE_DATADOG)),--remove-datadog) $(HOSTS)

# Build-artifact GC (cargo-sweep). Rust target/ dirs grow without bound as
# deps and toolchains churn; `sweep` prunes artifacts older than SWEEP_DAYS
# days in this worktree's intentd, and `sweep-all` does the same across every
# sibling worktree under WORKSPACES_DIR (the per-worktree checkouts live at
# $(WORKSPACES_DIR)/<name>/intent, or <name>/monorepo in older layouts). Both
# need cargo-sweep (`cargo install cargo-sweep --locked`). cargo-sweep goes by
# day-granular access times, so it cannot reclaim gate trees that filled a disk
# within hours; `sweep-gates` deletes whole idle intent-gates/<checkout-id>
# trees instead (scripts/gate_storage.py). Gates also apply that policy before
# each build, tuned by environment knobs: GATE_TREE_MAX_GB (default 60) caps
# the checkout's own tree, and below GATE_SWEEP_LOW_GB (150) free they reclaim
# trees idle GATE_SWEEP_MIN_IDLE_MINUTES (60) until GATE_SWEEP_GOAL_GB (300)
# is free; GATE_SWEEP=0 disables both. Overridable, e.g. `make sweep SWEEP_DAYS=7`,
# `make sweep-all WORKSPACES_DIR=/elsewhere/workspaces` or
# `make sweep-gates GATE_SWEEP_IDLE_HOURS=6 FREE_GB=300 DRY_RUN=1`.
WORKSPACES_DIR ?= $(HOME)/intent/workspaces
SWEEP_DAYS ?= 3
GATE_SWEEP_IDLE_HOURS ?= 24

# Parallelism caps shared by the Rust build/test/coverage targets
# (build-intentd, check-changed, clippy, clippy-postgres, test-intentd, test-changed, test-select, test-stress, coverage-changed,
# coverage-e2e, coverage-all).
# Negative values mean "logical CPUs minus N" (clamped to at least 1):
# cargo-nextest accepts them for test threads (NEXTEST_TEST_THREADS /
# --test-threads) and cargo for build jobs (CARGO_BUILD_JOBS / --jobs) —
# verified with the pinned cargo 1.96.0 (packages/intentd/rust-toolchain.toml)
# and nextest 0.9.143. The -2 defaults leave two
# cores of headroom so local runs do not saturate a laptop; override for
# full speed, e.g. `make test TEST_THREADS=num-cpus BUILD_JOBS=default`
# or `make coverage-all TEST_THREADS=num-cpus BUILD_JOBS=default`.
TEST_THREADS ?= -2
BUILD_JOBS ?= -2

# Progress rendering for the Rust gate targets. Agents run these as saved
# command-mode ws.script entries, which are PTY-backed, so nextest and cargo
# see an interactive stderr and redraw their progress bars into the captured
# buffer (one full-suite run produced ~530 KB of cursor-control sequences
# and overflowed an agent's context). Default to line-oriented output; a
# human at a terminal can restore the bars with
# `make test NEXTEST_SHOW_PROGRESS=bar CARGO_TERM_PROGRESS_WHEN=auto`.
# CI already sets CI=true, under which both tools are non-interactive anyway.
gate test test-intentd test-changed test-select test-stress coverage-changed coverage-e2e coverage-all list-tests: export NEXTEST_SHOW_PROGRESS ?= none
gate check check-changed clippy clippy-postgres check-windows check-macos lint-sources build-intentd test test-intentd test-changed test-select test-stress coverage-changed coverage-e2e coverage-all list-tests: export CARGO_TERM_PROGRESS_WHEN ?= never
# Pagers on the same targets. A saved-script PTY has no keyboard, so any
# git/gh step that pages to `less` stalls forever waiting for a keypress.
# nextest ignores PAGER (only --no-pager / user config disable its paging),
# hence the explicit --no-pager on list-tests.
gate check check-changed clippy clippy-postgres check-windows check-macos lint-sources build-intentd test test-intentd test-changed test-select test-stress coverage-changed coverage-e2e coverage-all list-tests: export PAGER ?= cat
gate check check-changed clippy clippy-postgres check-windows check-macos lint-sources build-intentd test test-intentd test-changed test-select test-stress coverage-changed coverage-e2e coverage-all list-tests: export GIT_PAGER ?= cat
# The gate runner's low-disk sweep also reclaims idle sibling worktrees' trees.
gate test test-intentd test-changed test-select test-stress: export WORKSPACES_DIR := $(WORKSPACES_DIR)

# Test time limits on the local test targets. Hang-guard budgets in intentd
# tests scale with INTENTD_TEST_TIMEOUT_MULTIPLIER (intentd-test-support's
# test_timeout; fixed_deadline_lint enforces it). Coverage CI already runs at
# 3 (coverage-e2e.sh, coverage-all.sh, changed-tests.sh --instrumented, hence
# coverage-changed); at 1 a busy shared dev host timed out three correct tests
# at their 15 s budget across two make test-changed runs, each passing alone.
# The local targets therefore default to 3 too. An explicit value, from the
# environment or the make command line, wins unchanged, including
# `make test INTENTD_TEST_TIMEOUT_MULTIPLIER=1` for the strict budgets.
# `gate` gets it through its recursive `make test`; its check/clippy steps and
# other targets keep the caller's environment. The runner prints the value and
# keys resume records by the effective stretch, so passes never mix across
# multipliers.
test test-intentd test-changed test-select test-stress: export INTENTD_TEST_TIMEOUT_MULTIPLIER ?= 3

# Resumable local test runs are opt-in. Records are keyed by the complete
# monorepo + intentd worktree state and kept outside the checkout. Each invocation
# prints its own attempt path, including fully resumed runs; see CONTRIBUTING.md.
RESUME ?= 0
GATE_FORCE ?= 0
# NO_FAIL_FAST=1 keeps nextest (and fe-verify-changed) running past a known
# flake so the remaining tests still run and are recorded (the run still exits
# non-zero).
NO_FAIL_FAST ?= 0
GATE_CACHE_DIR ?= $(HOME)/.cache/intent/gate-runs
# HERMETIC=1 runs test / test-changed / test-select / test-stress the way CI's
# runners see the machine: intentd's scripts/test-without-provider-clis.sh hides
# every provider CLI (codex, claude, opencode, ...) in a private mount
# namespace, so a test that only passes because the host has them fails here
# instead of on CI (intentd#2462, intentd#3792). It is the default on Linux
# when bwrap can create the wrapper's sandbox (probed only by these targets);
# HERMETIC=0 opts out, and other hosts default to 0. Node stays visible, as on
# CI: the gates' fixture checks need it, so HIDE_NODE=1 is refused here (run
# the script directly around cargo nextest for a Node-free run). Resume
# records are kept separate per mode. The wrapper's discovery self-check builds
# with $(BUILD_JOBS) jobs.
HERMETIC_ORIGIN := $(origin HERMETIC)
# The probe uses the namespaces the wrapper needs (a nested container can
# allow a mount namespace but refuse a fresh /proc); keep it in sync with
# scripts/bootstrap-dev-host.sh. Recursive, so only the test recipes run it.
HERMETIC_PROBE = bwrap --dev-bind / / --tmpfs /tmp --unshare-pid --proc /proc --die-with-parent true
HERMETIC_DETECTED = $(shell [ "$$(uname -s 2>/dev/null)" = Linux ] && $(HERMETIC_PROBE) >/dev/null 2>&1 && echo 1 || echo 0)
HERMETIC ?= $(HERMETIC_DETECTED)
ifneq ($(HERMETIC_ORIGIN),undefined)
ifneq ($(filter-out 0 1,$(HERMETIC)),)
$(error HERMETIC must be 0 or 1, got '$(HERMETIC)')
endif
endif
HERMETIC_WRAP = $(if $(filter 1,$(HERMETIC)),env INTENT_GATE_HERMETIC=1 CARGO_BUILD_JOBS=$(BUILD_JOBS) bash "$(INTENTD_DIR)/scripts/test-without-provider-clis.sh",)
HERMETIC_RUNNER_WRAP = $(if $(filter 1,$(HERMETIC)),env INTENT_GATE_HERMETIC=1 CARGO_BUILD_JOBS=$(BUILD_JOBS) bash "$$INTENTD_DIR/scripts/test-without-provider-clis.sh" ,)
HERMETIC_HOW = $(if $(filter undefined,$(HERMETIC_ORIGIN)),default on this host,set explicitly)
# Fail before planning or building when HERMETIC=1 cannot run here, and print
# one line naming the mode the run uses (also under DRY_RUN=1).
HERMETIC_PREFLIGHT = if [ "$(HERMETIC)" = 1 ]; then \
		[ "$$(uname -s 2>/dev/null)" = Linux ] || { echo "[$@] ERROR: HERMETIC=1 is Linux only (it hides provider CLIs in a bwrap mount namespace)" >&2; exit 1; }; \
		command -v bwrap >/dev/null 2>&1 || { echo "[$@] ERROR: HERMETIC=1 needs bwrap; run make doctor (Debian/Ubuntu: sudo apt-get install bubblewrap)" >&2; exit 1; }; \
		[ "$${HIDE_NODE:-0}" != 1 ] || { echo "[$@] ERROR: HIDE_NODE=1 is not supported with HERMETIC=1: the gates' callback and transfer fixture checks need Node. For a Node-free run use $(INTENTD_DIR)/scripts/test-without-provider-clis.sh around cargo nextest, or pass HERMETIC=0 for an unwrapped run" >&2; exit 1; }; \
		echo "[$@] HERMETIC=1 ($(HERMETIC_HOW); HERMETIC=0 opts out): tests run with every provider CLI hidden, as on CI ($(INTENTD_DIR)/scripts/test-without-provider-clis.sh)"; \
	else \
		echo "[$@] HERMETIC=0 ($(HERMETIC_HOW); hermetic mode needs Linux with a working bwrap): tests see this host's provider CLIs, unlike CI"; \
	fi

# Node heap ceiling (MB) for the FE production build. The renderer's vite build
# OOMs at Node's default heap (~2-4 GB) and often still OOMs at 8 GB on this
# app; default to 16 GB. dist-mac exports this via NODE_OPTIONS so every child
# Node process (vite, tsc, electron-builder) gets the bump. Overridable, e.g.
# make dist-mac FE_BUILD_HEAP_MB=24576.
FE_BUILD_HEAP_MB ?= 16384

.PHONY: all help doctor bootstrap-dev-host ensure-submodules ensure-intentd-submodule ensure-fe-submodule ensure-ios-submodule \
	ensure-fe-toolchain fe-verify-changed \
	update \
	build build-intentd build-sidecar warm-cache gate test test-intentd test-scripts test-scripts-changed mine-ws-usage test-changed test-select test-stress method-registries update-method-goldens update-surface-goldens flake-triage list-tests coverage-changed coverage-e2e coverage-all \
	fmt clippy clippy-postgres shear check-windows check-macos lint-sources lint-repo-slug lint-event-types lint-fixed-sleeps lint-raw-child lint-shell-sleeps lint-shell lint-workflows bash3 check check-changed clean clean-dev \
	sweep sweep-all sweep-gates sweep-shared-cache sweep-build-disk seed-dev-providers seed-dev-workspaces dev-daemon release-daemon \
	run-intentd dev-ui dev-sandbox-ui dev-sandbox-app dev-sandbox-stack dev-fe fe-launch \
	sandbox-status sandbox-stop sandbox-shot sandbox-seed \
	live-rig live-rig-down live-rig-status live-rig-call live-rig-relay live-rig-smoke \
	run-fe-local uds-to-unauthed-wss-bridge dev-web-live dev dev-prod \
	ios-open ios-info ios-build-ios ios-build-visionos ios-test dist-mac

all: build

help: ## List documented targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@printf '\nLocal Rust gates: make gate (also check, check-changed, test, test-changed, test-select, test-stress; Python 3.10+) build compact.\n'
	@printf '  Default COMPACT=1: dev/test debug=0 and CARGO_INCREMENTAL=0; COMPACT=0 keeps line-table debug info.\n'
	@printf '  Caller Rust flags retain precedence. Compact/default resume records are separate; coverage defaults to COMPACT=0.\n'
	@printf '  See CONTRIBUTING.md for debugging tradeoffs and the component mixed-goal boundary.\n'
	@printf 'Opt-in faster local compiles: PARALLEL=1 make build (also check, check-changed, clippy, clippy-postgres, lint-sources, gate, test, test-changed, test-select, test-stress).\n'
	@printf '  rustc -Zthreads=N (PARALLEL_THREADS=N, default 8) for intentd crates only; ~1-2 GB more RAM per rustc; builds into target/parallel-tN; never CI or release (CONTRIBUTING.md).\n'

doctor: ## Report missing intentd + cloudlands-fe development prerequisites
	@scripts/bootstrap-dev-host.sh --check

bootstrap-dev-host: ## Install missing development prerequisites (BOOTSTRAP_YES=1 for non-interactive use; BOOTSTRAP_COVERAGE=1 adds cargo-llvm-cov + llvm-tools-preview)
	@scripts/bootstrap-dev-host.sh $(if $(filter 1 yes true,$(BOOTSTRAP_YES)),--yes,) $(if $(filter 1 yes true,$(BOOTSTRAP_COVERAGE)),--coverage,)

# Frontend-toolchain preflight for the targets that shell out to
# `corepack pnpm`. Fails fast with doctor's [missing] wording plus
# `run: make bootstrap-dev-host` instead of a mid-run "corepack: command not
# found". Port-independent like doctor: it must never expand DEV_PORT. It reads
# the frontend package.json for the pinned pnpm version, so it must not race
# the submodule checkout under `make -j`: order it after ensure-fe-submodule
# rather than relying on the sibling prerequisite lists, which make is free to
# run in parallel.
ensure-fe-toolchain: ensure-fe-submodule
	@scripts/bootstrap-dev-host.sh --check-frontend

# The iOS submodule is private and marked `update = none` in .gitmodules, so
# the generic `git submodule update --init` would silently skip it while
# claiming success. Its leg passes `--checkout` to override `update = none`,
# and fails soft (warning, not error) when the clone fails — e.g. no access to
# the private repo. GIT_TERMINAL_PROMPT=0 makes that failure fast and
# non-interactive (no `Username for https://github.com:` prompt when no
# credentials are cached); internal devs who want to authenticate
# interactively can use `make ensure-ios-submodule`, which still prompts.
ensure-submodules: ## Initialize any missing submodules — intentd, FE, iOS, intent-apps, intent-os (idempotent; iOS is fail-soft)
	@for sm in $(SUBMODULES); do \
		if [ ! -e "$$sm/.git" ]; then \
			echo "[ensure-submodules] initializing $$sm"; \
			if [ "$$sm" = "$(IOS_DIR)" ]; then \
				GIT_TERMINAL_PROMPT=0 git submodule update --init --checkout --recursive "$$sm" \
					|| echo "[ensure-submodules] WARNING: could not initialize $$sm (private repo; skipping — check GitHub access if you need it)"; \
			else \
				git submodule update --init --recursive "$$sm" || exit 1; \
			fi; \
		else \
			echo "[ensure-submodules] $$sm already initialized — leaving as-is"; \
		fi; \
	done

# Narrow init for the intentd submodule — the only one Rust targets
# (build/test/fmt/clippy/check and the daemon seats) need, keeping
# backend-only workflows fast.
ensure-intentd-submodule:
	@if [ ! -e "$(INTENTD_DIR)/.git" ]; then \
		echo "[ensure-intentd-submodule] initializing $(INTENTD_DIR)"; \
		git submodule update --init --recursive "$(INTENTD_DIR)"; \
	else \
		echo "[ensure-intentd-submodule] $(INTENTD_DIR) already initialized — leaving as-is"; \
	fi

# Every Rust gate first prints the intentd tree it tests (path, branch, commit,
# pin and origin/main lag), and refuses the default packages/intentd when it is
# off the monorepo pin (neither the pin nor a branch on top of it) or more than INTENTD_BEHIND_LIMIT commits behind its
# origin/main, unless INTENTD_DIR is on the make command line or in the
# environment, or make started inside that tree (the packages/intentd forwarder). Gates had tested a shared
# checkout left on another branch. DRY_RUN=1 only warns. A recursive make
# (gate -> test, the test-changed fallback) gets INTENTD_TREE_CHECKED and skips
# it; at MAKELEVEL 0 a stray exported value is ignored. See scripts/intentd_tree_preflight.py.
INTENTD_BEHIND_LIMIT ?= 250
INTENTD_TREE_GATES := fmt shear clippy clippy-postgres check-changed lint-sources check-windows check-macos test-intentd test-changed test-select test-stress coverage-changed coverage-e2e coverage-all
.PHONY: intentd-tree-preflight
intentd-tree-preflight: ensure-intentd-submodule ## Print the intentd tree the Rust gates test; refuse an off-pin or stale default packages/intentd (INTENTD_DIR=<path> chooses one, DRY_RUN=1 only warns)
	@python3 scripts/intentd_tree_preflight.py --repo-root '$(subst ','\'',$(CURDIR))' \
		--intentd-dir '$(subst ','\'',$(INTENTD_DIR))' --origin '$(origin INTENTD_DIR)' \
		--caller-cwd '$(subst ','\'',$(value PWD))' --label '$(or $(firstword $(MAKECMDGOALS)),all)' \
		--behind-limit '$(INTENTD_BEHIND_LIMIT)' --dry-run '$(DRY_RUN)' \
		--checked '$(subst ','\'',$(INTENTD_TREE_CHECKED))' --make-level '$(MAKELEVEL)'
$(INTENTD_TREE_GATES): intentd-tree-preflight
INTENTD_TREE_CHECKED_ENV = INTENTD_TREE_CHECKED='$(subst ','\'',$(INTENTD_DIR))'

# On-demand init for the FE submodule — pulled in only by targets that need it
# (`dev-fe`, `build-sidecar`, `dev`), so backend-only workflows stay fast.
ensure-fe-submodule:
	@if [ ! -e "$(FE_DIR)/.git" ]; then \
		echo "[ensure-fe-submodule] initializing $(FE_DIR)"; \
		git submodule update --init --recursive "$(FE_DIR)"; \
	else \
		echo "[ensure-fe-submodule] $(FE_DIR) already initialized — leaving as-is"; \
	fi

# On-demand init for the iOS submodule — pulled in only by targets that need
# it (`ios-open`); backend-only workflows stay fast. `--checkout` overrides the
# `update = none` in .gitmodules (set so external clones skip this private
# repo) so it still initializes on machines with access.
ensure-ios-submodule:
	@if [ ! -e "$(IOS_DIR)/.git" ]; then \
		echo "[ensure-ios-submodule] initializing $(IOS_DIR)"; \
		git submodule update --init --checkout --recursive "$(IOS_DIR)"; \
	else \
		echo "[ensure-ios-submodule] $(IOS_DIR) already initialized — leaving as-is"; \
	fi

# Pull/rebase the monorepo branch and every submodule onto its configured
# remote branch (.gitmodules `branch = main` for all three today). Unlike
# `ensure-submodules` (init-if-missing only) and bare `git submodule update`
# (reset to the monorepo-recorded pin), this advances tips.
#
# Monorepo: fetch + pull --rebase --autostash on the current branch's upstream
# (fails if detached HEAD or no upstream).
# Each submodule: fetch, checkout the configured branch (creates a local
# tracking branch from origin/<branch> when detached/missing), then
# pull --rebase --autostash. Stops on the first conflict so you can fix and
# re-run. Does not commit submodule pointer bumps in the monorepo — after a
# successful update, `git status` will show dirty pins if you want a bump PR.
update: ## git pull --rebase monorepo + each submodule onto its .gitmodules branch
	@set -e; \
	if ! git rev-parse -q --verify HEAD >/dev/null; then \
		echo "[update] ERROR: monorepo has no HEAD"; \
		exit 1; \
	fi; \
	if [ "$$(git rev-parse --abbrev-ref HEAD)" = "HEAD" ]; then \
		echo "[update] ERROR: monorepo is detached HEAD — checkout a branch first (e.g. git checkout main)"; \
		exit 1; \
	fi; \
	if ! git rev-parse -q --abbrev-ref '@{u}' >/dev/null 2>&1; then \
		echo "[update] ERROR: monorepo branch '$$(git rev-parse --abbrev-ref HEAD)' has no upstream"; \
		exit 1; \
	fi; \
	echo "[update] monorepo $$(git rev-parse --abbrev-ref HEAD) ← $$(git rev-parse --abbrev-ref '@{u}') (pull --rebase --autostash)"; \
	git fetch --prune; \
	git pull --rebase --autostash; \
	git submodule sync --recursive; \
	git submodule update --init --recursive; \
	for sm in $(SUBMODULES); do \
		branch=$$(git config -f .gitmodules --get "submodule.$$sm.branch" 2>/dev/null || echo main); \
		if [ ! -e "$$sm/.git" ]; then \
			if [ "$$(git config -f .gitmodules --get "submodule.$$sm.update" 2>/dev/null)" = "none" ]; then \
				echo "[update] $$sm is not initialized (update = none) — skipping"; \
				continue; \
			fi; \
			echo "[update] ERROR: $$sm is not initialized after submodule update --init"; \
			exit 1; \
		fi; \
		echo "[update] $$sm → $$branch (pull --rebase --autostash)"; \
		git -C "$$sm" fetch --prune origin; \
		cur=$$(git -C "$$sm" rev-parse --abbrev-ref HEAD); \
		if [ "$$cur" = "HEAD" ] || [ "$$cur" != "$$branch" ]; then \
			if git -C "$$sm" show-ref --verify --quiet "refs/heads/$$branch"; then \
				git -C "$$sm" checkout "$$branch"; \
			elif git -C "$$sm" show-ref --verify --quiet "refs/remotes/origin/$$branch"; then \
				git -C "$$sm" checkout -B "$$branch" "origin/$$branch"; \
			else \
				echo "[update] ERROR: $$sm has no local or origin/$$branch"; \
				exit 1; \
			fi; \
		fi; \
		if ! git -C "$$sm" rev-parse -q --abbrev-ref '@{u}' >/dev/null 2>&1; then \
			git -C "$$sm" branch --set-upstream-to="origin/$$branch" "$$branch"; \
		fi; \
		git -C "$$sm" pull --rebase --autostash; \
	done; \
	echo "[update] done."; \
	echo "[update] monorepo $$(git rev-parse --abbrev-ref HEAD) @ $$(git rev-parse --short HEAD)"; \
	for sm in $(SUBMODULES); do \
		if [ -e "$$sm/.git" ]; then \
			echo "[update]   $$sm $$(git -C $$sm rev-parse --abbrev-ref HEAD) @ $$(git -C $$sm rev-parse --short HEAD)"; \
		else \
			echo "[update]   $$sm (not initialized — skipped)"; \
		fi; \
	done; \
	if ! git diff --quiet -- $(SUBMODULES) 2>/dev/null \
		|| ! git diff --cached --quiet -- $(SUBMODULES) 2>/dev/null; then \
		echo "[update] submodule pointers differ from the monorepo commit (expected after advancing tips)."; \
		echo "[update] stage and commit when you want a monorepo pin bump PR."; \
	fi

build: build-intentd ## Build the Rust workspace (packages/intentd)

build-intentd: ensure-intentd-submodule
	cd $(INTENTD_DIR) && bash "$(CURDIR)/scripts/with-sccache.sh" $(SHARED_BUILD_CARGO) cargo build --workspace --jobs $(BUILD_JOBS)

# Intent runs this (.intent/config.json cacheWarmScript) in a fresh clone of its
# repo cache, so copy-on-write workspace checkouts start with FE deps and a
# built intentd target/.
warm-cache: ensure-submodules build-intentd ## Install FE deps and build intentd (the repo cache warm script)
	@$(FE_DEPS_FRESH) || (echo "[warm-cache] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)

fmt: ensure-intentd-submodule ## cargo fmt --check
	cd "$(INTENTD_DIR)" && cargo fmt --check

# The second pass mirrors intentd CI's Clippy step: default-feature clippy never
# compiles intentd tests behind repository-test-fixtures (intentd#3846).
clippy: ensure-intentd-submodule ## cargo clippy --all-targets -- -D warnings, plus intentd tests with repository-test-fixtures
	@$(SCCACHE_PREFLIGHT)
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy --workspace --all-targets --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd --tests --features repository-test-fixtures --jobs $(BUILD_JOBS) -- -D warnings

# The local twin of intentd CI store-postgres-clippy's Clippy steps. The
# workspace clippy builds intent-store without its `postgres` feature, so the
# Postgres backend and its tests compile to nothing there: an unused doc
# comment on a parity_test! call passed make check and failed that job
# (intentd#3672). intentd-server and intentd-router build only with that
# feature, so their code and tests are invisible to the workspace lint too: an
# orchestrator test stopped compiling and failed the merge queue after make
# check passed (intentd#3855), and intentd-router was missed locally during
# intentd#4501 after intentd#4492 added it to CI. Separate passes keep the
# feature out of the workspace lint; the server, intent-services server/nats
# (intentd#4701), router, account API and repository service
# (intent-repo-engine, intentd-repos; intentd#4662) passes use --no-deps as CI
# does, since the workspace pass lints the other members in their shipped
# feature set.
clippy-postgres: ensure-intentd-submodule ## clippy every CI store-postgres-clippy step (postgres crates + intent-services server/nats feature set)
	@$(SCCACHE_PREFLIGHT)
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-store --features postgres --all-targets --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-server --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-services --no-default-features --features nats --lib --no-deps --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-router --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-accounts --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-repo-engine --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
	cd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-repos --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings

# The local twin of intentd CI's check-job step "Unused dependencies
# (cargo-shear)": unused dependencies and .rs files no crate includes (e.g. a
# trybuild tests/ui file missing from [package.metadata.cargo-shear]
# ignored-paths; intentd#3021 lost a CI round to one). CI installs the latest
# release; the preflight fails naming make bootstrap-dev-host when cargo-shear
# is missing or older than bootstrap's minimum.
shear: ensure-intentd-submodule ## cargo shear --deny-warnings (unused deps + unlinked files, like intentd CI; make bootstrap-dev-host installs cargo-shear)
	@scripts/bootstrap-dev-host.sh --check-cargo-shear
	cd "$(INTENTD_DIR)" && cargo shear --deny-warnings

# The Windows GNU target's production `cargo check` and `--all-targets`
# Clippy, from Linux or macOS: the local twin of intentd CI's PR-time
# `windows-cross-lint` job (the check covers production arms that test
# fixture features hide from Clippy). Run it before queueing a
# change that touches cfg(unix) / cfg(windows) code: the Linux `clippy` never
# compiles that code for Windows, and the queue's native `windows-lint` would
# eject the PR an hour later (intentd#2672). Not part of `check`: it needs a
# MinGW-w64 C compiler for the target's build scripts. The rustup target is
# added on demand (no privilege needed); the compiler must be installed.
WINDOWS_LINT_TARGET := x86_64-pc-windows-gnu
check-windows: ensure-intentd-submodule ## cargo check + clippy for Windows (x86_64-pc-windows-gnu) like CI's windows-cross-lint; needs MinGW-w64
	@command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1 || { \
		echo "make check-windows: x86_64-w64-mingw32-gcc not found. Install MinGW-w64:" >&2; \
		echo "  Debian/Ubuntu: sudo apt-get install gcc-mingw-w64-x86-64" >&2; \
		echo "  macOS:         brew install mingw-w64 (untested; CI covers Linux only)" >&2; \
		exit 2; }
	@cd "$(INTENTD_DIR)" && RUSTUP_AUTO_INSTALL=0 rustup which cargo >/dev/null 2>&1 || { echo "make check-windows: the rustup toolchain pinned in $(INTENTD_DIR)/rust-toolchain.toml is not installed (run make bootstrap-dev-host)" >&2; exit 2; }
	@cd "$(INTENTD_DIR)" && { RUSTUP_AUTO_INSTALL=0 rustup target list --installed | grep -qx '$(WINDOWS_LINT_TARGET)' || RUSTUP_AUTO_INSTALL=0 rustup target add $(WINDOWS_LINT_TARGET); } || { echo "make check-windows: could not add the $(WINDOWS_LINT_TARGET) rustup target to the pinned toolchain (offline?); run: cd $(INTENTD_DIR) && rustup target add $(WINDOWS_LINT_TARGET)" >&2; exit 2; }
	@$(SCCACHE_PREFLIGHT)
	cd "$(INTENTD_DIR)" && $(COMPACT_CARGO) cargo check --workspace --target $(WINDOWS_LINT_TARGET) --jobs $(BUILD_JOBS)
	cd "$(INTENTD_DIR)" && $(COMPACT_CARGO) cargo clippy --workspace --all-targets --target $(WINDOWS_LINT_TARGET) --jobs $(BUILD_JOBS) -- -D warnings

# Check + Clippy for macOS (aarch64-apple-darwin): the local twin of intentd
# CI's PR-time `macos-cross-lint` job. The Linux `clippy` never compiles
# `cfg(target_os = "macos")` code, so a macOS-only lint (clippy::unused_async
# on a fn whose only await is cfg(linux)) passed every PR check and ejected
# intentd#3002 from the merge queue. On Linux, intentd's
# scripts/macos-lint-cc.sh stands in for the darwin C compiler the -sys build
# scripts call (check/clippy never link, so its empty objects suffice; no
# macOS SDK needed). On macOS the native compiler is used as is. The rustup
# target is added on demand (no privilege needed).
MACOS_LINT_TARGET := aarch64-apple-darwin
MACOS_LINT_CC := $(INTENTD_ABS)/scripts/macos-lint-cc.sh
check-macos: ensure-intentd-submodule ## cargo check + clippy for macOS (aarch64-apple-darwin) like CI's macos-cross-lint; works from Linux
	@cd "$(INTENTD_DIR)" && RUSTUP_AUTO_INSTALL=0 rustup which cargo >/dev/null 2>&1 || { echo "make check-macos: the rustup toolchain pinned in $(INTENTD_DIR)/rust-toolchain.toml is not installed (run make bootstrap-dev-host)" >&2; exit 2; }
	@cd "$(INTENTD_DIR)" && { RUSTUP_AUTO_INSTALL=0 rustup target list --installed | grep -qx '$(MACOS_LINT_TARGET)' || RUSTUP_AUTO_INSTALL=0 rustup target add $(MACOS_LINT_TARGET); } || { echo "make check-macos: could not add the $(MACOS_LINT_TARGET) rustup target to the pinned toolchain (offline?); run: cd $(INTENTD_DIR) && rustup target add $(MACOS_LINT_TARGET)" >&2; exit 2; }
	@if [ "$$(uname -s)" != Darwin ] && [ ! -x "$(MACOS_LINT_CC)" ]; then \
		echo "make check-macos: $(INTENTD_DIR)/scripts/macos-lint-cc.sh is missing; update the intentd submodule (git submodule update --init $(INTENTD_DIR))" >&2; exit 2; fi
	@if [ "$$(uname -s)" != Darwin ]; then for tool in cc ar perl make; do command -v "$$tool" >/dev/null 2>&1 || { \
		echo "make check-macos: $$tool not found; the stub compiler and openssl-src's build need it (run make bootstrap-dev-host)" >&2; exit 2; }; done; fi
	@$(SCCACHE_PREFLIGHT)
	cd "$(INTENTD_DIR)" && if [ "$$(uname -s)" != Darwin ]; then export CC_$(subst -,_,$(MACOS_LINT_TARGET))="$(MACOS_LINT_CC)" CXX_$(subst -,_,$(MACOS_LINT_TARGET))="$(MACOS_LINT_CC)" AR_$(subst -,_,$(MACOS_LINT_TARGET))=ar DOCS_RS=1; fi; \
		$(COMPACT_CARGO) cargo check --workspace --target $(MACOS_LINT_TARGET) --jobs $(BUILD_JOBS) && \
		$(COMPACT_CARGO) cargo clippy --workspace --all-targets --target $(MACOS_LINT_TARGET) --jobs $(BUILD_JOBS) -- -D warnings

# Source lints are discovered by convention: every `tests/*_lint.rs` in any
# intentd crate is a cargo test target whose name ends in `_lint`, and cargo's
# native --test glob selects all of them across the workspace. Adding a lint
# in intentd therefore needs no change here. Mirrors the intentd `check` CI
# job so local gates match CI. Arm the shared test-only caller policy at the
# child boundary, including compact mode; do not export it to build/dev targets.
lint-sources: ensure-intentd-submodule ## Run every intentd source lint (tests/*_lint.rs in any intentd crate)
	@$(SCCACHE_PREFLIGHT)
	cd "$(INTENTD_DIR)" && bash scripts/with-test-policy.sh $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo test --workspace --test '*_lint' --jobs $(BUILD_JOBS)

# Deprecated aliases of lint-sources, kept for one release so existing local
# scripts keep working; each now runs the full source-lint set.
lint-repo-slug: lint-sources ## Deprecated alias of lint-sources
lint-event-types: lint-sources ## Deprecated alias of lint-sources
lint-fixed-sleeps: lint-sources ## Deprecated alias of lint-sources
lint-raw-child: lint-sources ## Deprecated alias of lint-sources

# Fixed sleeps in scripts/*.test.sh must carry a `# timing-guard: <reason>`
# marker or be grandfathered in scripts/fixed-sleep-baseline.txt, which only
# ratchets down. Pure shell + awk; needs no submodule.
lint-shell-sleeps: ## Check scripts/*.test.sh fixed sleeps are marked or baselined
	@scripts/lint-fixed-sleeps.sh

# shellcheck over scripts/*.sh (the *.test.sh suites match the same glob); -x
# follows `source` lines into the sibling scripts. Rule policy lives in the
# repo-root .shellcheckrc. Not part of `make check` yet: dev hosts that have not
# re-run `make bootstrap-dev-host` lack the binary, so this fails fast with
# doctor's [missing] wording instead of falling back to npx.
lint-shell: ## Run shellcheck and pipefail grep -q lint over repo shell scripts (needs shellcheck; make bootstrap-dev-host installs it)
	@command -v shellcheck >/dev/null 2>&1 || { \
		echo "[missing]  shellcheck: required by make lint-shell; run make bootstrap-dev-host" >&2; exit 1; }
	@shellcheck -x scripts/*.sh
	@scripts/lint-pipefail-grep-q.sh

# actionlint over .github/workflows (with its shellcheck pass over run:
# scripts) at the pin in scripts/bootstrap-dev-host.sh. Main is kept clean, so
# any finding is new; CI's workflow-lint job runs this. Not part of `make
# check`, for the same missing-binary reason as lint-shell.
lint-workflows: ## Run the pinned actionlint over .github/workflows (needs actionlint + shellcheck; make bootstrap-dev-host installs them)
	@bash scripts/lint-workflows.sh

# Bash 3.2 for the scripts/*.test.sh compatibility passes (stock macOS bash is
# 3.2). CI builds it only for the merge queue, so build it once here and the
# suites' shared lookup (scripts/find-bash3.sh) finds this cache on its own.
# The no-op check pins the full 3.2.57 version so a pin change rebuilds.
# Export BASH3_CACHE_DIR (absolute) to move it; the suites read the same variable.
BASH3_CACHE_DIR ?= $(or $(XDG_CACHE_HOME),$(HOME)/.cache)/intent-bash3

bash3: ## Build Bash 3.2 for the shell suites' 3.2 pass into BASH3_CACHE_DIR (default ~/.cache/intent-bash3; no-op once built; make bootstrap-dev-host installs its build tools)
	@if "$(BASH3_CACHE_DIR)/bash" -c '[ "$${BASH_VERSION%%(*}" = 3.2.57 ]' >/dev/null 2>&1; then \
		echo "bash3: $(BASH3_CACHE_DIR)/bash is already built"; \
	elif /bin/bash -c '[ "$${BASH_VERSINFO[0]}" -eq 3 ]' >/dev/null 2>&1; then \
		echo "bash3: /bin/bash is already Bash 3 (stock macOS); the suites use it, nothing to build"; \
	else \
		echo "bash3: building Bash 3.2.57 into $(BASH3_CACHE_DIR) (a few minutes)"; \
		env -u GITHUB_ENV bash scripts/install-ci-bash3.sh "$(BASH3_CACHE_DIR)"; \
	fi

RUST_CHECK_TARGETS := check-makefile-targets check-protocol-field-parity check-app-guide lint-shell-sleeps fmt shear clippy clippy-postgres lint-sources

# make check / gate / the test goals run other steps first (Makefile target and
# field-parity checks, the fixture checks); order them after it as well. Only
# under those goals, so a standalone consumer check never needs a pinned tree.
ifneq ($(filter check gate test test-intentd test-changed test-select test-stress,$(MAKECMDGOALS)),)
$(RUST_CHECK_TARGETS) check-callback-fixture check-transfer-fixture: | intentd-tree-preflight
endif

.PHONY: check-callback-fixture
check-callback-fixture: ensure-intentd-submodule ## Validate the callback test fixture before Rust gates (explicit, or the ~/.cache entry, built from verified source once when missing)
	@python3 scripts/check_watch_capacity.py --quiet
	@python3 scripts/resumable_nextest.py --check-callback-fixture "$(INTENTD_DIR)"

# coverage-all and coverage-changed run their own cargo, so they export what
# the nextest wrapper sets: the verified fixture and its Node first on PATH.
# Unsupported hosts print nothing and keep the unset-variable test panics.
# $(call CALLBACK_FIXTURE_EXPORT,soft) only warns on failure: coverage-changed
# may select no callback crate, and must not fail for an unrelated change.
CALLBACK_FIXTURE_EXPORT = fixture_env=$$(python3 scripts/resumable_nextest.py --callback-fixture-env "$(INTENTD_DIR)") || \
	$(if $(1),{ echo "[$@] WARNING: callback fixture unavailable (above); selected callback tests will fail" >&2; fixture_env=; },exit $$?); \
	if [ -n "$$fixture_env" ]; then \
		INTENT_ACP_CALLBACK_ADAPTER_FIXTURE=$$(printf '%s\n' "$$fixture_env" | sed -n 1p); \
		node_dir=$$(printf '%s\n' "$$fixture_env" | sed -n 2p); \
		if [ -n "$$node_dir" ]; then PATH="$$node_dir:$$PATH"; fi; \
		export INTENT_ACP_CALLBACK_ADAPTER_FIXTURE PATH; unset NODE_OPTIONS; \
	fi

# Ordering each leaf, not merely check itself, prevents -j from compiling
# before fixture validation. Standalone make check needs no callback fixture.
ifneq ($(filter gate,$(MAKECMDGOALS)),)
$(RUST_CHECK_TARGETS): | check-callback-fixture
endif

.PHONY: check-transfer-fixture
check-transfer-fixture: ## Preflight canonical transfer fixtures before Rust gates
	@python3 scripts/check_watch_capacity.py --quiet
	@python3 scripts/resumable_nextest.py --check-transfer-fixture "$(CURDIR)"

# Order every check leaf so parallel explicit full-test goals cannot compile first.
# Standalone check, changed dry runs and unrelated selections need no fixtures.
ifneq ($(filter test test-intentd gate,$(MAKECMDGOALS)),)
$(RUST_CHECK_TARGETS): | check-transfer-fixture
endif

# Under make check / make gate a failed check-protocol-field-parity is recorded
# instead of stopping make, so fmt, shear, clippy and the source lints still run; the
# check recipe then reports it and fails, and gate stops before the tests.
# Standalone make check-protocol-field-parity / consumer-checks fail directly.
# The record is named after this make process ($$PPID of $(shell)), so
# concurrent runs in one worktree cannot clear each other's failure; it is
# reset before parity in case a crashed run with a reused PID left one behind.
ifneq ($(filter check gate,$(MAKECMDGOALS)),)
CHECK_DEFERRED := $(or $(TMPDIR),/tmp)/intent-check-deferred.$(shell echo $$PPID)
CHECK_DEFER_PARITY = || { echo check-protocol-field-parity >> "$(CHECK_DEFERRED)" && echo "make check: check-protocol-field-parity failed; continuing with the remaining check steps, check fails at the end" >&2; }
check-protocol-field-parity: | check-deferred-reset
endif

.PHONY: check-deferred-reset
check-deferred-reset:
	@[ -z "$(CHECK_DEFERRED)" ] || rm -f "$(CHECK_DEFERRED)"

check: $(RUST_CHECK_TARGETS) ## Makefile target check + protocol field parity + assistant guide checks (when changed) + shell sleep lint + fmt + cargo-shear + clippy + Postgres store clippy + source lints (a parity failure is reported at the end)
	@if [ -s "$(CHECK_DEFERRED)" ]; then \
		failed=$$(tr '\n' ' ' < "$(CHECK_DEFERRED)"); rm -f "$(CHECK_DEFERRED)"; \
		echo "make check: FAILED: $${failed}(output above); every other check step passed" >&2; \
		exit 1; \
	fi; rm -f "$(CHECK_DEFERRED)"

# Fast local lint gate: cargo fmt --check, cargo shear --deny-warnings
# (unused dependencies and unlinked files, after the cargo-shear preflight),
# plus cargo clippy --no-deps (-D warnings) for only the crates changed vs
# BASE (default origin/main) and their transitive dependents, reusing
# intentd's scripts/changed-tests.sh --print-edges. Falls back to the full
# `make check` on manifest, lockfile, toolchain, config, or build.rs changes
# (exit 3); CI still runs the full check.
check-changed: ensure-intentd-submodule ## Run fmt + cargo-shear + clippy (-D warnings) for only the crates changed vs BASE and their dependents, falling back to make check on manifest/lockfile changes (BASE=<ref>, DRY_RUN=1 prints the plan)
	@python3 -S -B scripts/check_changed.py \
		--repo-root '$(subst ','\'',$(CURDIR))' \
		--intentd-dir '$(subst ','\'',$(INTENTD_DIR))' \
		--base '$(subst ','\'',$(or $(BASE),origin/main))' \
		--build-jobs '$(BUILD_JOBS)' \
		--compact '$(COMPACT)' \
		--dry-run '$(DRY_RUN)'; status=$$?; \
	if [ "$$status" -ne 3 ]; then exit "$$status"; fi; \
	if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then \
		echo "[check-changed] DRY_RUN: would fall back to the full 'make check'"; exit 0; \
	fi; \
	echo "[check-changed] falling back to the full 'make check'"; \
	$(INTENTD_TREE_CHECKED_ENV) exec $(MAKE) --no-print-directory check

gate: check | check-callback-fixture check-transfer-fixture ## Run all local Rust gates (fmt, cargo-shear, clippy, Postgres store clippy, source lints, then nextest)
	@$(INTENTD_TREE_CHECKED_ENV) $(MAKE) --no-print-directory test

test: test-intentd ## Run Rust tests; after interruption use RESUME=1 (GATE_FORCE=1 runs all, NO_FAIL_FAST=1 continues past failures; hides provider CLIs like CI by default on Linux with bwrap, HERMETIC=0 opts out)

test-scripts: ## Run the Python script unit tests (Python 3.10+, no submodules needed)
	python3 -S -B -m unittest -v scripts.test_resumable_nextest scripts.test_compact_gate scripts.test_gate_storage scripts.test_rust_test_policy scripts.test_intentd_checkout scripts.test_seed_dev_providers scripts.test_seed_dev_workspaces scripts.test_cleanup_prereleases scripts.test_script_test_target scripts.test_check_changed scripts.test_intentd_makefile_forwarder scripts.test_shared_build_dir scripts.test_sweep_shared_build_dir scripts.test_test_select_target scripts.test_test_stress_target scripts.test_postgres_store_hint scripts.test_scratch_postgres scripts.test_flake_triage scripts.test_nextest_stress scripts.test_required_features scripts.test_host_load scripts.test_watch_capacity scripts.test_intentd_tree_preflight scripts.test_sandbox_shot_target scripts.test_live_rig scripts.test_make_fixture_env scripts.test_run_parallel_suites scripts.test_update_method_goldens scripts.test_update_surface_goldens

# DRY_RUN must never start real work: run every target whose help or recipe
# mentions DRY_RUN, plus every coverage-*, with DRY_RUN=1 and stub cargo/rustup,
# and fail on any cargo call or hang. Self-test: scripts/check-dry-run-targets.test.sh.
check-dry-run-targets: ensure-intentd-submodule ## Check every DRY_RUN target (and coverage-*) exits under DRY_RUN=1 without running cargo
	@bash scripts/check-dry-run-targets.sh

# The script checks CI would run for this change (lint-shell, the affected
# test-scripts modules, the ci.yml shell-tests suites, node:test for changed
# scripts/*.mjs); see CONTRIBUTING.md.
test-scripts-changed: ## Run the script checks a change affects vs BASE (default origin/main; DRY_RUN=1 prints the plan, FULL=1 runs every suite)
	@BASE="$(BASE)" DRY_RUN="$(DRY_RUN)" FULL="$(FULL)" bash scripts/changed-script-tests.sh

# Ranks ws.* calls in the local intentd database (opened read-only) to pick the
# hot set the compact workspace_api reference keeps inline. MINE_ARGS passes
# --db, --top, --json and --limit through. Needs Node 22.13+ (node:sqlite).
MINE_ARGS ?=
mine-ws-usage: ensure-intentd-submodule ## Rank ws.* method calls in the local intentd DB (read-only) and print the hot set (MINE_ARGS="--top 30 --json out.json")
	@node --test scripts/agent-context/mine-ws-usage.test.mjs
	@node scripts/agent-context/mine-ws-usage.mjs $(MINE_ARGS)

# Runs under nextest so local full-suite runs pick up the same
# .config/nextest.toml protections CI uses (timing-serial test group,
# retries, slow-timeout). nextest does not run doctests; the workspace has
# none, so nothing is lost.
# Capped to $(TEST_THREADS) test threads / $(BUILD_JOBS) build jobs (CPUs-2
# by default) so a local run leaves CPU headroom; override for full speed,
# e.g. `make test TEST_THREADS=num-cpus BUILD_JOBS=default`. Progress bars
# are off by default (see NEXTEST_SHOW_PROGRESS / CARGO_TERM_PROGRESS_WHEN
# above); `make test NEXTEST_SHOW_PROGRESS=bar` restores nextest's.
# Apply the shared caller policy before the runner fingerprints resume evidence.
# Changed/coverage scripts apply this same wrapper at their test boundaries.
# test-select and test-stress reuse this exact invocation, so their knobs cannot drift from test.
RUST_TEST_RUNNER = bash "$(INTENTD_DIR)/scripts/with-test-policy.sh" $(HERMETIC_WRAP) \
	python3 scripts/resumable_nextest.py --repo-root "$(CURDIR)" --intentd-dir "$(INTENTD_DIR)" \
	--cache-dir "$(GATE_CACHE_DIR)" --resume "$(RESUME)" --force "$(GATE_FORCE)" \
	--no-fail-fast "$(NO_FAIL_FAST)" --build-jobs "$(BUILD_JOBS)" --test-threads "$(TEST_THREADS)"
test-intentd: ensure-intentd-submodule | check-transfer-fixture
	@python3 scripts/check_watch_capacity.py --quiet
	@cargo nextest --version >/dev/null 2>&1 || { \
		echo "[test-intentd] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
		exit 1; \
	}
	@$(HERMETIC_PREFLIGHT)
	@$(SCCACHE_PREFLIGHT)
	@$(RUST_TEST_RUNNER)

# Pre-queue gate when the full suite is impractical: runs only the nextest
# targets the intentd checkout changed vs BASE (default origin/main). The
# selection is intentd's $(INTENTD_DIR)/scripts/changed-tests.sh (see its
# header for the path → crate mapping; the same script drives intentd's
# pull_request `coverage-changed` job), executed through
# scripts/resumable_nextest.py, so the run writes the same gate-run record as
# `make test` (per-attempt run.json, coverage.json and available JUnit under
# GATE_CACHE_DIR; record path printed even on a fully resumed invocation).
# RESUME=1 / GATE_FORCE=1 apply unchanged. Reverse dependencies are
# propagated in full only from intent-core (to every crate depending on it,
# directly or transitively) and otherwise only in the narrow cases the
# script's header lists, so `make test` stays the complete gate. Like test and
# test-select it stretches test time limits 3x unless the caller sets
# INTENTD_TEST_TIMEOUT_MULTIPLIER (see its export above).
# The script exits 3 when a build-wide file (Cargo.toml/Cargo.lock, nextest
# config, toolchain) changed; the target then announces the fallback and runs
# the full `make test` (skipped under DRY_RUN=1, which only prints the plan).
# make test takes no FEATURES, so with FEATURES that fallback is instead the
# whole workspace through `make test-select E='all()' FEATURES=...` (same
# runner and fixtures, built with the features; LINTS=0, as all() has them), not a run without them.
# The runner line names its paths as "$VAR" references that the script's eval
# expands, so apostrophes or spaces in CURDIR/GATE_CACHE_DIR never reach a
# nested quote; the script execs the runner from this directory, so the
# relative scripts/ path resolves against the monorepo root.
test-changed: ensure-intentd-submodule ## Run only the Rust tests the intentd branch changed vs BASE, recording the run (FEATURES=<crate/feature> and PG=1 as for test-select, RESUME=1 resumes, NO_FAIL_FAST=1 continues past failures, HERMETIC as for test, DRY_RUN=1 prints the plan)
	@if [ -z "$(DRY_RUN)" ] || [ "$(DRY_RUN)" = 0 ]; then \
		python3 scripts/check_watch_capacity.py --quiet || exit $$?; \
		cargo nextest --version >/dev/null 2>&1 || { \
			echo "[test-changed] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
			exit 1; \
		}; \
		$(SCCACHE_PREFLIGHT); \
	fi
	@if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ] && [ "$(NO_FAIL_FAST)" = 1 ]; then \
		echo "[test-changed] NO_FAIL_FAST=1: nextest runs with --no-fail-fast"; \
	fi
	@$(HERMETIC_PREFLIGHT)
	@$(PG_HINT_ENV)$(POSTGRES_STORE_HINT)$(TEST_SELECT_FEATURES) || true
	@$(if $(PG_BUILDS_ROUTER),$(PG_ROUTER_PREBUILD)) \
	INTENTD_DIR="$(INTENTD_DIR)" BASE="$(BASE)" DRY_RUN="$(DRY_RUN)" \
		BUILD_JOBS="$(BUILD_JOBS)" TEST_THREADS="$(TEST_THREADS)" \
		GATE_REPO_ROOT="$(CURDIR)" GATE_CACHE_DIR="$(GATE_CACHE_DIR)" \
		RESUME="$(RESUME)" GATE_FORCE="$(GATE_FORCE)" NO_FAIL_FAST="$(NO_FAIL_FAST)" \
		NEXTEST_RUNNER='$(HERMETIC_RUNNER_WRAP)python3 scripts/resumable_nextest.py --repo-root "$$GATE_REPO_ROOT" --intentd-dir "$$INTENTD_DIR" --cache-dir "$$GATE_CACHE_DIR" --resume "$$RESUME" --force "$$GATE_FORCE" --no-fail-fast "$$NO_FAIL_FAST"' \
		$(if $(filter-out 0,$(DRY_RUN)),,$(PG_WRAP))"$(INTENTD_DIR)/scripts/changed-tests.sh"$(TEST_SELECT_FEATURES); status=$$?; \
	if [ "$$status" -ne 3 ]; then exit "$$status"; fi; \
	if [ -n '$(TEST_CHANGED_FEATURES)' ]; then \
		if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then \
			echo "[test-changed] DRY_RUN: would fall back to the full suite with FEATURES='$(TEST_CHANGED_FEATURES_SHOWN)': make test-select E='all()'"; exit 0; \
		fi; \
		echo "[test-changed] falling back to the full suite with FEATURES='$(TEST_CHANGED_FEATURES_SHOWN)': make test-select E='all()'"; \
		$(INTENTD_TREE_CHECKED_ENV) exec $(MAKE) --no-print-directory test-select E='all()' FEATURES='$(TEST_CHANGED_FEATURES)' LINTS=0; \
	fi; \
	if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then \
		echo "[test-changed] DRY_RUN: would fall back to the full 'make test'"; exit 0; \
	fi; \
	echo "[test-changed] falling back to the full 'make test'"; \
	$(INTENTD_TREE_CHECKED_ENV) exec $(MAKE) --no-print-directory test

# Frontend counterpart of test-changed: cloudlands-fe's `pnpm run
# verify:changed` (selection, records and --resume are documented in
# $(FE_DIR)/AGENTS.md → Verification). With no BASE it verifies the working
# tree, or the commits since origin/main on a clean branch ahead of it; BASE is
# a cloudlands-fe ref. DRY_RUN=1 maps to --resolved-plan, which lists every
# selected unit-test file without running checks (cloudlands-fe#3876's missed
# two-window console test was in that list). RESUME=1 maps to --resume, which
# reuses passing receipts from earlier attempts and runs only what remains, as
# RESUME=1 does for the Rust targets (with DRY_RUN=1 it previews the
# continuation). NO_FAIL_FAST=1 maps to --keep-going: every selected check still
# runs and records its result after one fails, then the run fails listing them
# all. A CT-contract edit (e.g. src/app.css) or wide fan-out (>40 specs)
# defers the ~2h15m full component suite by default while still running changed
# CT specs and recording the skip in coverage.json; `pnpm run verify:changed`
# has the same default. CT_FULL=1 or SKIP_CT_FULL=0 maps to --ct-full, which
# runs the full suite inline (or run `pnpm run test:ct:full` separately). The
# default still passes --skip-ct-full, which names it: a frontend checkout from
# before that default would otherwise run the suite.
# Nothing masks the exit status:
# pnpm passes the script's code through to make ("Error 2" = empty change set). FE_VERIFY_BASE escapes
# apostrophes for the single-quoted hand-off; scripts/fe-verify-changed.test.sh
# pins the mapping. The frontend finds the shared transfer-selection fixtures at
# ../../../docs, which only resolves inside packages/, so a FE_DIR worktree
# elsewhere gets this checkout's copy unless the caller already set one.
SKIP_CT_FULL ?= 1
FE_VERIFY_BASE = $(subst ','\'',$(BASE))
fe-verify-changed: export TRANSFER_SELECTION_FIXTURE_ROOT ?= $(CURDIR)/docs/protocol/fixtures/transfer-selection
fe-verify-changed: ensure-fe-submodule ensure-fe-toolchain ## Run only the frontend checks and unit tests the cloudlands-fe branch changed (BASE=<fe ref>, DRY_RUN=1 lists the selected tests, RESUME=1 resumes after a failed run, NO_FAIL_FAST=1 runs every check past a failure, SKIP_CT_FULL=1 defers the full component suite [default], CT_FULL=1 or SKIP_CT_FULL=0 runs it)
	@$(FE_DEPS_FRESH) || (echo "[fe-verify-changed] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@set --; \
	if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then set -- "$$@" --resolved-plan; fi; \
	if [ -n "$(RESUME)" ] && [ "$(RESUME)" != 0 ]; then set -- "$$@" --resume; fi; \
	if [ -n "$(NO_FAIL_FAST)" ] && [ "$(NO_FAIL_FAST)" != 0 ]; then set -- "$$@" --keep-going; fi; \
	if [ "$(CT_FULL)" != 1 ] && [ -n "$(SKIP_CT_FULL)" ] && [ "$(SKIP_CT_FULL)" != 0 ]; then set -- "$$@" --skip-ct-full; else set -- "$$@" --ct-full; fi; \
	if [ -n '$(FE_VERIFY_BASE)' ]; then set -- "$$@" --base '$(FE_VERIFY_BASE)'; fi; \
	cd "$(FE_DIR)" && exec corepack pnpm run verify:changed -- "$$@"

# A chosen subset of the Rust tests, e.g. while fixing one test before the full
# gate: E is one nextest filterset, run across the workspace
# (`make test-select E='test(/repository_selection/)'`,
# `E='package(intent-acp) & test(/callback/)'`). It goes through the same runner,
# caller policy and fixture preparation as `make test` (raw `cargo nextest`
# leaves the callback/transfer fixture variables unset, so fixture tests fail
# in bulk) and writes a gate-run record of its own (RESUME=1, GATE_FORCE=1,
# NO_FAIL_FAST=1, HERMETIC and COMPACT=1 apply unchanged). $(value E) keeps
# `$` (regex anchors) literal; apostrophes are escaped for the single-quoted
# hand-off below, so E reaches nextest byte-for-byte. E must come from the make
# command line (a stray exported E is not a selection) and is unexported, so it
# never reaches Cargo or test processes.
# FEATURES=<Cargo features> (test-select and test-stress) builds the selection
# with them, e.g. FEATURES=intent-store/postgres for the Postgres store tests,
# which compile to empty binaries without it. When E matches a target with
# Cargo required-features (e.g. intentd::e2e_wss_gitlab_auth requiring
# repository-test-fixtures), non-Postgres features are enabled automatically
# before building; an empty run on any still-disabled required-features target
# fails naming the exact FEATURES=<crate/feature> to rerun with. Like E, only a
# make-line or makefile FEATURES counts: an exported one fails the run.
# test-changed and coverage-changed hand FEATURES to intentd's changed-tests.sh
# as --features: it joins the plans of the crates that have each feature, and a
# plan whose targets all build empty without a feature that is off fails before
# running, naming the FEATURES value to use
# (FEATURES=intentd-server/postgres for the orchestrator's tests).
TEST_SELECT_E = $(subst ','\'',$(value E))
# PG, FEATURES and LINTS count only as make arguments. These targets used to
# drop an exported one without a word, so `PG=1 make test-changed` reported
# 20,281 passes "on Postgres" with no Postgres test run (intentd#4594); now
# they fail and name the make argument. Other targets still ignore them.
MAKE_ARGUMENT_GOALS := test-select test-stress test-changed coverage-changed flake-triage
MAKE_ARGUMENT_GOAL = $(firstword $(filter $(MAKE_ARGUMENT_GOALS),$(MAKECMDGOALS)))
ifneq ($(MAKE_ARGUMENT_GOAL),)
MAKE_ARGUMENT_FROM_ENV := $(firstword $(foreach v,PG FEATURES LINTS,$(if $(findstring environment,$(origin $(v))),$(if $(strip $($(v))),$(v)))))
ifneq ($(MAKE_ARGUMENT_FROM_ENV),)
$(error $(MAKE_ARGUMENT_FROM_ENV) came from the environment, which make $(MAKE_ARGUMENT_GOAL) does not read: pass $(MAKE_ARGUMENT_FROM_ENV)=$(strip $($(MAKE_ARGUMENT_FROM_ENV))) as a make argument (make $(MAKE_ARGUMENT_GOAL) $(MAKE_ARGUMENT_FROM_ENV)=$(strip $($(MAKE_ARGUMENT_FROM_ENV))) ...) and unset the exported one)
endif
endif
ifneq ($(findstring environment,$(origin FEATURES)),)
FEATURES :=
endif
# Commas become spaces, so FEATURES=' , ' is no features rather than a bad list.
COMMA := ,
FEATURES_GIVEN = $(strip $(subst $(COMMA), ,$(FEATURES)))
# replica_two_process_e2e (intentd-server) spawns the intentd-router binary,
# which builds only with intentd-router/postgres: without it 11 tests failed
# under PG=1 with "intentd-router binary not found". test-select and
# test-stress (--workspace) add the feature; test-changed's per-crate plans
# never build that binary, so it builds it first.
PG_ADDS_ROUTER = $(if $(PG_ON),$(if $(filter intentd-server/postgres,$(FEATURES_GIVEN)),$(if $(filter intentd-router/postgres postgres,$(FEATURES_GIVEN)),,1)))
PG_BUILDS_ROUTER = $(if $(PG_ON),$(filter intentd-server/postgres postgres,$(FEATURES_GIVEN)))
PG_ROUTER_NOTE = [$@] PG=1 with $(firstword $(PG_BUILDS_ROUTER))
# The runner builds the tests in its own --target-dir, so the binary is handed
# over by path: router_bin() reads INTENTD_ROUTER_BIN first.
PG_ROUTER_ARTIFACT = python3 -c 'import json, sys; print(next((m["executable"] for m in (json.loads(l) for l in sys.stdin if l.strip()) if m.get("reason") == "compiler-artifact" and m.get("executable") and m["target"]["name"] == "intentd-router"), ""))'
PG_ROUTER_PREBUILD = if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then \
		echo "[test-changed] DRY_RUN: $(PG_ROUTER_NOTE) would build intentd-router first"; \
	else \
		echo "$(PG_ROUTER_NOTE) builds intentd-router first: replica_two_process_e2e spawns it"; \
		artifacts=$$(cd "$(INTENTD_DIR)" && cargo build -p intentd-router --bin intentd-router --features postgres \
			-j '$(BUILD_JOBS)' --message-format=json-render-diagnostics) || exit $$?; \
		INTENTD_ROUTER_BIN=$$(printf '%s\n' "$$artifacts" | $(PG_ROUTER_ARTIFACT)) || exit $$?; \
		[ -n "$$INTENTD_ROUTER_BIN" ] || { echo "[test-changed] ERROR: cargo build named no intentd-router binary" >&2; exit 1; }; \
		export INTENTD_ROUTER_BIN; \
	fi;
PG_ROUTER_ADD_NOTE = $(if $(PG_ADDS_ROUTER),echo "$(PG_ROUTER_NOTE) adds intentd-router/postgres: replica_two_process_e2e spawns the intentd-router binary",:)
TEST_SELECT_FEATURES_LIST = $(FEATURES_GIVEN)$(if $(PG_ADDS_ROUTER), intentd-router/postgres)
TEST_SELECT_FEATURES = $(if $(TEST_SELECT_FEATURES_LIST), --features '$(subst ','\'',$(TEST_SELECT_FEATURES_LIST))')
unexport E FEATURES
# test-changed's fallback hands FEATURES on inside single quotes; the shown
# form is the same list as a shell word would print it inside double quotes.
TEST_CHANGED_FEATURES = $(subst ','\'',$(TEST_SELECT_FEATURES_LIST))
TEST_CHANGED_FEATURES_SHOWN = $(subst ','\\'',$(TEST_SELECT_FEATURES_LIST))
# The Postgres store tests build only with FEATURES=intent-store/postgres, so a
# filtered run without it leaves them out silently (intentd#3672 lost a new
# parity test from a 365-test test-select). The hint warns when the intentd
# branch changes them or E names them; it never fails the run.
POSTGRES_STORE_HINT = python3 scripts/postgres_store_hint.py --label '$@' \
	--intentd-dir '$(subst ','\'',$(INTENTD_DIR))' --base '$(subst ','\'',$(or $(BASE),origin/main))'
TEST_SELECT_HINT = $(POSTGRES_STORE_HINT) --features '$(subst ','\'',$(TEST_SELECT_FEATURES_LIST))' --filterset '$(TEST_SELECT_E)'
# PG=1 (test-select, test-changed, test-stress) runs the tests inside one
# throwaway Postgres from scripts/scratch_postgres.py: a temp-folder cluster
# with fsync off on a free 127.0.0.1 port, INTENT_STORE_TEST_PG_URL pointed at
# it and INTENT_STORE_REQUIRE_PG=1 as on CI's store-postgres job, so no
# INTENT_STORE_TEST_PG_URL test skips (the Neki tests still need their own
# INTENT_STORE_NEKI_* service); it is stopped and deleted after the run, also on failure
# or Ctrl-C. Five agents set up their own database by hand, and a run without
# one passed every Postgres test by skipping it. Like FEATURES, only a make-line
# PG counts, and PG=1 needs a postgres FEATURES (the tests build without it as
# empty binaries). DRY_RUN=1 starts nothing.
ifneq ($(findstring environment,$(origin PG)),)
PG :=
endif
unexport PG
PG_ON = $(filter 1,$(strip $(PG)))
PG_WRAP = $(if $(PG_ON),python3 scripts/scratch_postgres.py --label '$@' -- )
PG_HINT_ENV = $(if $(PG_ON),INTENT_STORE_REQUIRE_PG=1 )
ifneq ($(filter test-select test-stress test-changed,$(MAKECMDGOALS)),)
ifneq ($(strip $(PG)),)
ifneq ($(words $(PG))$(filter 0 1,$(PG)),1$(strip $(PG)))
$(error make $(firstword $(filter test-select test-stress test-changed,$(MAKECMDGOALS))) needs PG=0 or PG=1, got '$(PG)')
endif
endif
ifneq ($(PG_ON),)
ifeq ($(findstring postgres,$(FEATURES)),)
$(error PG=1 starts Postgres for the postgres-feature tests, which build only with FEATURES=intent-store/postgres or FEATURES=intentd-server/postgres; add one)
endif
endif
endif
# The source lints (crates/*/tests/*_lint.rs) scan other crates' source and CI's
# check job runs them all, but a filtered run skipped them: intentd#4018 failed
# CI twice on lints after a passing test-select. When the intentd branch
# changes crates/ (vs BASE, default origin/main), test-select runs every one
# after E as a second selection (minus E's tests), the set intentd's
# changed-tests.sh --print-lints lists (also after a build-wide change); E alone
# still fails when it matches nothing. LINTS=0 skips them. Like PG, only a
# make-line LINTS counts.
ifneq ($(findstring environment,$(origin LINTS)),)
LINTS :=
endif
unexport LINTS
SOURCE_LINT_SELECTION = python3 scripts/source_lint_selection.py --label '$@' \
	--intentd-dir '$(subst ','\'',$(INTENTD_DIR))' --base '$(subst ','\'',$(or $(BASE),origin/main))'
ifneq ($(filter test-select,$(MAKECMDGOALS)),)
ifneq ($(strip $(LINTS)),)
ifneq ($(words $(LINTS))$(filter 0 1,$(LINTS)),1$(strip $(LINTS)))
$(error make test-select needs LINTS=0 or LINTS=1, got '$(LINTS)')
endif
endif
endif
ifneq ($(filter test-select test-stress,$(MAKECMDGOALS)),)
ifneq ($(origin E),command line)
$(error make $(firstword $(filter test-select test-stress,$(MAKECMDGOALS))) needs E='<nextest filterset>' on the make command line, e.g. make $(firstword $(filter test-select test-stress,$(MAKECMDGOALS))) E='test(/repository_selection/)')
endif
ifeq ($(strip $(value E)),)
$(error make $(firstword $(filter test-select test-stress,$(MAKECMDGOALS))) needs a non-empty E='<nextest filterset>', e.g. make $(firstword $(filter test-select test-stress,$(MAKECMDGOALS))) E='test(/repository_selection/)')
endif
endif

test-select: ensure-intentd-submodule | check-transfer-fixture ## Run only the Rust tests matching E='<nextest filterset>' through the make test runner (fixtures, records; a crates/ change also runs every source lint, LINTS=0 skips them; FEATURES=<crate/feature> enables Cargo features; PG=1 runs them against a throwaway Postgres with skipping off; RESUME=1, NO_FAIL_FAST=1, HERMETIC as for test)
	@python3 scripts/check_watch_capacity.py --quiet
	@cargo nextest --version >/dev/null 2>&1 || { \
		echo "[test-select] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
		exit 1; \
	}
	@$(HERMETIC_PREFLIGHT)
	@$(SCCACHE_PREFLIGHT)
	@$(PG_HINT_ENV)$(TEST_SELECT_HINT) || true
	@$(PG_ROUTER_ADD_NOTE)
	@lints=; $(if $(filter 0,$(strip $(LINTS))),,lints=$$($(SOURCE_LINT_SELECTION)) || exit $$?;) \
	$(PG_WRAP)$(RUST_TEST_RUNNER) --label test-select --filterset '$(TEST_SELECT_E)'$(TEST_SELECT_FEATURES) \
		$${lints:+--extra-filterset "$$lints"}

# Names every table, golden and test list a daemon method is missing from, in
# one report and without a build (intentd scripts/method-registries.py; intentd
# CI's release-scripts job runs it on PRs and in the merge queue). METHOD=<name>
# reports one method, ok or missing per list.
method-registries: ensure-intentd-submodule ## List every registry a daemon method is missing from, with the fix for each (METHOD=<name> for one method; no build)
	@python3 -I -B "$(INTENTD_DIR)/scripts/method-registries.py" $(if $(value METHOD),--method='$(subst ','\'',$(value METHOD))')

# Adding a daemon method changes several reviewed snapshots; each surfaced as
# its own failed run (intentd#3972 took four ~25-minute changed-tests rounds).
# This reruns the method snapshot tests with INTENTD_UPDATE_GOLDENS=1 (and the
# client.hello fixture test with UPDATE_HELLO_CAPABILITIES=1 when it drifts)
# through test-select, then lists the files that changed.
update-method-goldens: ensure-intentd-submodule ## Refresh every snapshot a new daemon method touches (method catalog, agent RPC classes, node-mode refusals, method access, cloud tenant, replica decision, resource class and deadline goldens, client.hello capabilities) and list the changed files
	@python3 scripts/update_method_goldens.py

# Adding an additive bound ws.* command in tools.rs touches the session-surface
# goldens, per-provider context ceilings, condensed-reference budget, and
# bound-method checks (intentd#4106 took four extra CI rounds). This refreshes
# the goldens and exceeded ceilings/budgets with INTENTD_UPDATE_GOLDENS=1,
# verifies all four checks pass in normal mode, and prints the deltas.
update-surface-goldens: ensure-intentd-submodule ## Refresh ws.* help-text goldens and exceeded ceilings/budgets, print the deltas, and verify all surface checks pass
	@$(if $(filter-out file default undefined,$(origin INTENTD_DIR)),INTENTD_DIR="$(INTENTD_DIR)" )python3 scripts/update_surface_goldens.py

# Repeat the tests matching E COUNT times with retries off (nextest
# --stress-count), optionally under a built-in load, to prove a flake or its fix
# (`make test-stress E='test(/watchdog_ends_control_once/)' COUNT=200 LOAD=1`)
# or to check whether a CI failure is an unrelated flake. Same runner, caller
# policy, fixtures, HERMETIC/COMPACT/BUILD_JOBS/TEST_THREADS and 3x time-limit
# default as test-select; E is validated and unexported as above. LOAD=1 runs
# LOAD_CPUS `yes` spinners (default 2 x LOAD_CORES) plus an fsync writer after
# the build, and stops them when the run ends. On Linux the load and the tests
# under stress are pinned to LOAD_CORES CPUs (default a quarter of the usable
# CPUs, at least 2; LOAD_CORES=all for the whole host) so other workspaces on a
# shared dev host keep the rest: an unpinned run held one 32-core host at a
# load of 95-120 for three hours and timed out another workspace's component
# tests. STALL=1 (Linux) freezes every test process with SIGSTOP for STALL_MS
# (default 1000) and resumes it, at random gaps averaging STALL_EVERY_MS
# (default 2000), like a briefly frozen CI runner: it reproduces flakes that
# need one long pause at an exact point, which LOAD rarely produces
# (intentd#2917). A host already far busier than its CPU count is reported
# first. Concurrent runs share a host instead of stacking (five runs once put
# 80 spinners on the same 8 of 32 CPUs, at load 140, and agents stopped
# answering): a pinned run claims its CPUs from the top half of the host and
# waits while other runs hold them; the tests and the load run at NICE
# (default 10, below intentd's agents at 5); the fsync writer is held to
# LOAD_IO_MBPS (default 32; 0 = unbounded, which once took 249 MB/s); and the
# run stops after MAX_FAILS failed test runs (default 10; all = never) or
# MAX_MINUTES (default 60; 0 = no limit), saying so on the summary line; a
# clean run the time budget cut short exits 6 (incomplete), not 0.
# Prints one summary line (iterations, passes, failures, distinct panic
# locations, load and stall settings) and the record path; never writes resume
# records, so RESUME/GATE_FORCE/NO_FAIL_FAST do not apply.
COUNT ?= 100
LOAD ?= 0
LOAD_CPUS ?=
LOAD_CORES ?=
STALL ?= 0
STALL_MS ?=
STALL_EVERY_MS ?=
MAX_FAILS ?=
MAX_MINUTES ?=
NICE ?=
LOAD_IO_MBPS ?=
unexport COUNT LOAD LOAD_CPUS LOAD_CORES STALL STALL_MS STALL_EVERY_MS MAX_FAILS MAX_MINUTES NICE LOAD_IO_MBPS
# Non-empty when $(1) is one positive decimal integer (checked without a shell).
POSITIVE_INT = $(and $(strip $(1)),$(if $(word 2,$(1)),,ok),$(if $(filter 0%,$(1)),,ok),$(if $(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$(1))))))))))),,ok))
ifneq ($(filter test-stress,$(MAKECMDGOALS)),)
ifeq ($(call POSITIVE_INT,$(COUNT)),)
$(error make test-stress needs COUNT to be a positive integer, got '$(COUNT)')
endif
ifneq ($(words $(LOAD))$(filter 0 1,$(LOAD)),1$(strip $(LOAD)))
$(error make test-stress needs LOAD=0 or LOAD=1, got '$(LOAD)')
endif
ifneq ($(strip $(LOAD_CPUS)),)
ifeq ($(call POSITIVE_INT,$(LOAD_CPUS)),)
$(error make test-stress needs LOAD_CPUS to be a positive integer, got '$(LOAD_CPUS)')
endif
endif
ifneq ($(strip $(LOAD_CORES)),)
ifeq ($(if $(call POSITIVE_INT,$(LOAD_CORES)),ok,$(if $(filter-out all,$(LOAD_CORES)),,$(if $(word 2,$(LOAD_CORES)),,ok))),)
$(error make test-stress needs LOAD_CORES to be a positive integer or all, got '$(LOAD_CORES)')
endif
endif
ifneq ($(words $(STALL))$(filter 0 1,$(STALL)),1$(strip $(STALL)))
$(error make test-stress needs STALL=0 or STALL=1, got '$(STALL)')
endif
ifneq ($(strip $(STALL_MS)),)
ifeq ($(call POSITIVE_INT,$(STALL_MS)),)
$(error make test-stress needs STALL_MS to be a positive integer, got '$(STALL_MS)')
endif
endif
ifneq ($(strip $(STALL_EVERY_MS)),)
ifeq ($(call POSITIVE_INT,$(STALL_EVERY_MS)),)
$(error make test-stress needs STALL_EVERY_MS to be a positive integer, got '$(STALL_EVERY_MS)')
endif
endif
ifneq ($(strip $(MAX_FAILS)),)
ifeq ($(if $(call POSITIVE_INT,$(MAX_FAILS)),ok,$(if $(filter-out all,$(MAX_FAILS)),,$(if $(word 2,$(MAX_FAILS)),,ok))),)
$(error make test-stress needs MAX_FAILS to be a positive integer or all, got '$(MAX_FAILS)')
endif
endif
ifneq ($(strip $(MAX_MINUTES)),)
ifeq ($(if $(call POSITIVE_INT,$(MAX_MINUTES)),ok,$(if $(word 2,$(MAX_MINUTES)),,$(filter 0,$(strip $(MAX_MINUTES))))),)
$(error make test-stress needs MAX_MINUTES to be 0 or a positive integer, got '$(MAX_MINUTES)')
endif
endif
ifneq ($(strip $(NICE)),)
ifeq ($(if $(word 2,$(NICE)),,$(filter 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19,$(strip $(NICE)))),)
$(error make test-stress needs NICE to be an integer from 0 to 19, got '$(NICE)')
endif
endif
ifneq ($(strip $(LOAD_IO_MBPS)),)
ifeq ($(if $(call POSITIVE_INT,$(LOAD_IO_MBPS)),ok,$(if $(word 2,$(LOAD_IO_MBPS)),,$(filter 0,$(strip $(LOAD_IO_MBPS))))),)
$(error make test-stress needs LOAD_IO_MBPS to be 0 or a positive integer, got '$(LOAD_IO_MBPS)')
endif
endif
endif

test-stress: ensure-intentd-submodule | check-transfer-fixture ## Repeat the Rust tests matching E='<filterset>' COUNT times (default 100) with retries off (FEATURES=<crate/feature> enables Cargo features, PG=1 a throwaway Postgres; fails when E selects nothing), LOAD=1 adds CPU + disk load pinned to LOAD_CORES CPUs it claims from other stress runs, STALL=1 freezes tests at random (STALL_MS, STALL_EVERY_MS); runs at NICE (10), stops after MAX_FAILS (10) failures or MAX_MINUTES (60); prints passes, failures and panic locations, and the kept temp folder and log tails of each test killed for running too long
	@python3 scripts/check_watch_capacity.py --quiet
	@cargo nextest --version >/dev/null 2>&1 || { \
		echo "[test-stress] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
		exit 1; \
	}
	@$(HERMETIC_PREFLIGHT)
	@$(SCCACHE_PREFLIGHT)
	@$(PG_HINT_ENV)$(TEST_SELECT_HINT) || true
	@$(PG_ROUTER_ADD_NOTE)
	@$(PG_WRAP)$(RUST_TEST_RUNNER) --label test-stress --filterset '$(TEST_SELECT_E)'$(TEST_SELECT_FEATURES) \
		--stress-count '$(COUNT)' --load '$(strip $(LOAD))'$(if $(strip $(LOAD_CPUS)), --load-cpus '$(strip $(LOAD_CPUS))')$(if $(strip $(LOAD_CORES)), --load-cores '$(strip $(LOAD_CORES))') \
		--stall '$(strip $(STALL))'$(if $(strip $(STALL_MS)), --stall-ms '$(strip $(STALL_MS))')$(if $(strip $(STALL_EVERY_MS)), --stall-every-ms '$(strip $(STALL_EVERY_MS))') \
		$(if $(strip $(MAX_FAILS)), --max-fails '$(strip $(MAX_FAILS))')$(if $(strip $(MAX_MINUTES)), --max-minutes '$(strip $(MAX_MINUTES))')$(if $(strip $(NICE)), --nice '$(strip $(NICE))')$(if $(strip $(LOAD_IO_MBPS)), --load-io-mbps '$(strip $(LOAD_IO_MBPS))')

# Whose fault is a merge-queue ejection? Runs make test-stress on main (BASE,
# default a fresh origin/main), main merged with the intentd PR, and the PR
# alone, each in its own worktree, and prints a table with a verdict per test:
# "fails on main", "caused by this PR" or "inconclusive"
# (`make flake-triage RUN=<merge_group run URL> COUNT=200 LOAD=1`). RUN reads
# the failing tests and the PR from the run with gh; otherwise pass E and PR
# (or BRANCH). The stress knobs pass on to test-stress. The worktrees and their
# builds are deleted when the run ends; KEEP=1 (any value but 0) keeps them
# for a warm rerun.
# E, PR, BRANCH, RUN, BASE, KEEP and the knobs count only from the make command
# line. See the header of scripts/flake_triage.py.
FLAKE_TRIAGE_ARGS = COUNT LOAD LOAD_CPUS LOAD_CORES STALL STALL_MS STALL_EVERY_MS MAX_FAILS MAX_MINUTES NICE LOAD_IO_MBPS PG HERMETIC TEST_THREADS BUILD_JOBS
CLI_VALUE = $(if $(filter command line,$(origin $(1))),$(subst ','\'',$(value $(1))))
unexport PR BRANCH RUN KEEP
flake-triage: ensure-intentd-submodule ## Stress E='<filterset>' (or the failing tests of RUN=<merge_group run URL>) on main, main + PR=<n> (or BRANCH=<ref>) and the PR alone, then print whether it fails on main or is caused by the PR (BASE, COUNT, LOAD, STALL, FEATURES, PG as for test-stress; a postgres FEATURES defaults to PG=1; KEEP=1 keeps the builds)
	@python3 scripts/flake_triage.py --repo-root '$(subst ','\'',$(CURDIR))' \
		--intentd-dir '$(subst ','\'',$(INTENTD_DIR))' --cache-dir '$(subst ','\'',$(GATE_CACHE_DIR))' \
		--filterset '$(call CLI_VALUE,E)' --pr '$(call CLI_VALUE,PR)' --branch '$(call CLI_VALUE,BRANCH)' \
		--run '$(call CLI_VALUE,RUN)' --base '$(call CLI_VALUE,BASE)'$(if $(filter-out 0,$(call CLI_VALUE,KEEP)), --keep-worktrees)$(foreach v,$(FLAKE_TRIAGE_ARGS),$(if $(filter command line,$(origin $(v))), --stress-arg '$(v)=$(subst ','\'',$(strip $($(v))))')) \
		$(if $(TEST_SELECT_FEATURES_LIST),--stress-arg 'FEATURES=$(subst ','\'',$(TEST_SELECT_FEATURES_LIST))')

# Local equivalent of intentd's pull_request `coverage-changed` CI job: the
# same changed-tests.sh selection as test-changed, run under the cargo-llvm-cov
# instrumentation the merge queue's coverage-e2e / coverage-all jobs use
# (INTENTD_TEST_TIMEOUT_MULTIPLIER=3, the local test targets' default too;
# auggie_context_e2e excluded), so a test that only fails instrumented
# (intent-hq/intentd#1947) fails here before the queue. No report or floor
# is produced; a build-wide change runs the mapped crates/ selection instead
# of falling back. No gate-run record is written
# (the instrumented run is not resumable). The script does not install
# cargo-llvm-cov / llvm-tools itself, hence the preflight (skipped under
# DRY_RUN=1, which only prints the plan).
coverage-changed: ensure-intentd-submodule ## Run only the Rust tests the intentd branch changed vs BASE under llvm-cov, as intentd's PR coverage-changed job does (FEATURES=<crate/feature> as for test-select, DRY_RUN=1 prints the plan)
	@if [ -z "$(DRY_RUN)" ] || [ "$(DRY_RUN)" = 0 ]; then \
		python3 scripts/check_watch_capacity.py --quiet || exit $$?; \
		cargo nextest --version >/dev/null 2>&1 || { \
			echo "[coverage-changed] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
			exit 1; \
		}; \
		cargo llvm-cov --version >/dev/null 2>&1 || { \
			echo "[coverage-changed] ERROR: cargo-llvm-cov is not installed — run 'cargo install cargo-llvm-cov --locked' and 'rustup component add llvm-tools-preview'"; \
			exit 1; \
		}; \
		$(call CALLBACK_FIXTURE_EXPORT,soft); \
		$(SCCACHE_PREFLIGHT); \
	fi; \
	BASE="$(BASE)" DRY_RUN="$(DRY_RUN)" BUILD_JOBS="$(BUILD_JOBS)" TEST_THREADS="$(TEST_THREADS)" \
		$(INTENTD_DIR)/scripts/changed-tests.sh --instrumented$(TEST_SELECT_FEATURES)

# nextest ignores PAGER, so --no-pager is passed explicitly (see the pager
# export above). ARGS passes through, e.g. `make list-tests ARGS="-p intentd"`.
list-tests: ensure-intentd-submodule ## List nextest tests without a pager (ARGS="-p <crate>" to narrow)
	@cargo nextest --version >/dev/null 2>&1 || { \
		echo "[list-tests] ERROR: cargo-nextest is not installed — run 'cargo install cargo-nextest --locked'"; \
		exit 1; \
	}
	@$(SCCACHE_PREFLIGHT)
	cd $(INTENTD_DIR) && cargo nextest list --no-pager $(ARGS)

# Local reproduction of the CI coverage jobs (packages/intentd
# .github/workflows/ci.yml: coverage-e2e / coverage-all), wrapping the same
# scripts CI runs. These are instrumented (cargo-llvm-cov) full-suite runs —
# slow, and deliberately NOT part of `make test`. The scripts install
# cargo-llvm-cov / cargo-nextest / llvm-tools if missing.
# NEXTEST_TEST_THREADS / CARGO_BUILD_JOBS carry the $(TEST_THREADS) /
# $(BUILD_JOBS) caps into the scripts so local coverage runs also leave CPU
# headroom by default (override e.g. TEST_THREADS=num-cpus BUILD_JOBS=default).
# Optional COVERAGE_FLOOR passes the scripts' positional fail-under-lines
# floor (CI uses 40), e.g. `make coverage-e2e COVERAGE_FLOOR=40`; when unset
# it expands to nothing and no floor is enforced locally.
# DRY_RUN=1 prints the plan and exits before the watch-capacity check and the
# script: the scripts themselves ignore DRY_RUN, and a dry run once started an
# untracked hour-long instrumented run on a shared host.
# scripts/check-dry-run-targets.sh runs every DRY_RUN target with a stub cargo.
COVERAGE_SCOPE_coverage-e2e = intentd's integration-test binaries (crates/intentd/tests), minus auggie_context_e2e
COVERAGE_SCOPE_coverage-all = every workspace test (unit + integration + e2e)
define COVERAGE_RECIPE
@if [ -n "$(DRY_RUN)" ] && [ "$(DRY_RUN)" != 0 ]; then \
	echo "[$@] DRY_RUN: nothing started. Without DRY_RUN this target would:"; \
	echo "  1. check inotify watch capacity (scripts/check_watch_capacity.py)"; \
	echo "  2. run, from $(INTENTD_DIR):"; \
	echo "       NEXTEST_TEST_THREADS=$(TEST_THREADS) CARGO_BUILD_JOBS=$(BUILD_JOBS) ./scripts/$@.sh $(COVERAGE_FLOOR)"; \
	echo "     which installs cargo-llvm-cov / cargo-nextest / llvm-tools if missing, wipes the existing"; \
	echo "     coverage data (cargo llvm-cov clean --workspace), runs $(COVERAGE_SCOPE_$@)"; \
	echo "     instrumented under nextest (slow), and prints a line-coverage summary to"; \
	echo "     $(INTENTD_DIR)/coverage-summary.txt$(if $(strip $(COVERAGE_FLOOR)), failing below $(strip $(COVERAGE_FLOOR))% lines, with no coverage floor)"; \
	for tool in cargo-llvm-cov cargo-nextest; do \
		command -v "$$tool" >/dev/null 2>&1 || echo "  note: $$tool is not on PATH; the script would install it"; \
	done; \
	exit 0; \
fi; \
python3 scripts/check_watch_capacity.py --quiet || exit $$?; \
$(SCCACHE_PREFLIGHT); \
$(if $(filter coverage-all,$@),$(CALLBACK_FIXTURE_EXPORT); )\
echo "cd $(INTENTD_DIR) && NEXTEST_TEST_THREADS=$(TEST_THREADS) CARGO_BUILD_JOBS=$(BUILD_JOBS) ./scripts/$@.sh $(COVERAGE_FLOOR)"; \
cd $(INTENTD_DIR) && NEXTEST_TEST_THREADS=$(TEST_THREADS) CARGO_BUILD_JOBS=$(BUILD_JOBS) \
	./scripts/$@.sh $(COVERAGE_FLOOR)
endef

coverage-e2e: ensure-intentd-submodule ## Reproduce CI e2e coverage locally (slow, instrumented; not part of make test; DRY_RUN=1 prints the plan)
	$(COVERAGE_RECIPE)

coverage-all: ensure-intentd-submodule ## Reproduce CI full-workspace coverage locally (slow, instrumented; not part of make test; DRY_RUN=1 prints the plan)
	$(COVERAGE_RECIPE)

clean: ## Remove cargo build artifacts (packages/intentd/target)
	rm -rf $(INTENTD_DIR)/target

clean-dev: ## Wipe the dev-seat state dir (.dev/)
	rm -rf "$(CURDIR)/.dev"

# `sweep` deliberately has no ensure-intentd-submodule prerequisite:
# initializing the submodule just to sweep a target/ dir that cannot exist yet
# would be overkill, so it short-circuits with a friendly no-op instead.
sweep: ## Prune intentd build artifacts older than $(SWEEP_DAYS) days (needs cargo-sweep)
	@cargo sweep --version >/dev/null 2>&1 || { \
		echo "[sweep] ERROR: cargo-sweep is not installed — run 'cargo install cargo-sweep --locked'"; \
		exit 1; \
	}
	@if [ -d "$(INTENTD_DIR)/target" ]; then \
		cd $(INTENTD_DIR) && cargo sweep --time $(SWEEP_DAYS); \
	else \
		echo "[sweep] nothing to sweep — $(INTENTD_DIR)/target does not exist"; \
	fi

sweep-all: ## Sweep intentd build artifacts in every worktree under $(WORKSPACES_DIR)
	@cargo sweep --version >/dev/null 2>&1 || { \
		echo "[sweep-all] ERROR: cargo-sweep is not installed — run 'cargo install cargo-sweep --locked'"; \
		exit 1; \
	}
	@for dir in $(WORKSPACES_DIR)/*/monorepo/$(INTENTD_DIR) $(WORKSPACES_DIR)/*/intent/$(INTENTD_DIR); do \
		[ -d "$$dir" ] || continue; \
		if [ -d "$$dir/target" ]; then \
			echo "[sweep-all] sweeping $$dir"; \
			(cd "$$dir" && cargo sweep --time $(SWEEP_DAYS)) \
				|| echo "[sweep-all] WARNING: sweep failed in $$dir — continuing"; \
		else \
			echo "[sweep-all] skipping $$dir (no target/ dir)"; \
		fi; \
	done

sweep-gates: ## Delete Rust gate build trees (intent-gates/<checkout-id>) idle $(GATE_SWEEP_IDLE_HOURS)h+ here and under $(WORKSPACES_DIR) (FREE_GB=N stops at N GiB free, DRY_RUN=1 lists)
	@python3 scripts/gate_storage.py --workspaces-dir "$(WORKSPACES_DIR)" \
		--parent "$(or $(CARGO_TARGET_DIR),$(INTENTD_ABS)/target)/intent-gates" \
		--idle-hours "$(GATE_SWEEP_IDLE_HOURS)" $(if $(FREE_GB),--free-gb "$(FREE_GB)") \
		$(if $(filter 1,$(DRY_RUN)),--dry-run)

SHARED_CACHE_DAYS ?= $(SWEEP_DAYS)
sweep-shared-cache: ## Prune stale artifacts and orphaned worktree wrappers from the shared Cargo build cache (SHARED_CACHE_DAYS=$(SWEEP_DAYS), MAX_GB=N caps size, DRY_RUN=1 lists)
	@python3 -S -B scripts/sweep_shared_build_dir.py \
		$(if $(SHARED_BUILD_DIR_PATH),--build-dir "$(SHARED_BUILD_DIR_PATH)") \
		--days "$(SHARED_CACHE_DAYS)" \
		$(if $(MAX_GB),--max-gb "$(MAX_GB)") \
		$(if $(MIN_IDLE_MINUTES),--min-idle-minutes "$(MIN_IDLE_MINUTES)") \
		$(if $(filter 1,$(DRY_RUN)),--dry-run) \
		$(if $(filter 1,$(VERBOSE)),--verbose)

# Manual and opt-in: nothing runs it on a schedule (intent-hq/intent#10489).
sweep-build-disk: ## Remove orphaned workspace mirrors from an external build disk (BUILD_ROOT=<dir> WORKTREES=<dir>; dry run unless APPLY=1; GRACE_HOURS=24)
	@BUILD_ROOT="$(BUILD_ROOT)" WORKTREES="$(WORKTREES)" GRACE_HOURS="$(or $(GRACE_HOURS),24)" APPLY="$(APPLY)" \
		bash scripts/sweep-build-disk.sh

# Optional: inherit non-secret provider choices from the packaged seat into an
# empty $(DEV_DATA_DIR). Existing contents always win; missing prod config is a
# no-op. Not wired into `dev` / `dev-daemon` — run explicitly when you want it:
#   make seed-dev-providers
#   make seed-dev-providers DEV_DATA_DIR=...
seed-dev-providers: ## Seed provider prefs from packaged intentd into empty $(DEV_DATA_DIR)
	@python3 scripts/seed_dev_providers.py --dev-data-dir "$(DEV_DATA_DIR)"

# Optional: copy workspace rows from the packaged intentd SQLite DB into the
# dev seat. Creates/migrates $(DEV_DATA_DIR)/intentd.db via `intentd doctor`
# when missing, then inserts Active (default) workspace metadata only — not
# agents, notes, messages, or assets. Skips ids already present; does not
# touch the on-disk worktrees (paths point at the shared ~/intent/workspaces).
# Not wired into `dev` / `dev-daemon` — run explicitly, ideally with the dev
# daemon stopped so WAL/locking stays quiet:
#   make seed-dev-workspaces
#   make seed-dev-workspaces SEED_INCLUDE_ARCHIVED=1
#   make seed-dev-workspaces SEED_SOURCE_DB=/path/to/intentd.db
SEED_INCLUDE_ARCHIVED ?= 0
seed-dev-workspaces: ensure-intentd-submodule ## Seed workspace rows from packaged intentd.db into $(DEV_DATA_DIR)
	@mkdir -p "$(DEV_DATA_DIR)"
	@if [ ! -f "$(DEV_DATA_DIR)/intentd.db" ]; then \
		echo "[seed-dev-workspaces] initializing empty dev DB via intentd doctor..."; \
		$(SCCACHE_PREFLIGHT); \
		INTENTD_DATA_DIR="$(DEV_DATA_DIR)" \
			cargo run -q -p intentd --manifest-path $(INTENTD_DIR)/Cargo.toml -- doctor >/dev/null; \
	fi
	@python3 scripts/seed_dev_workspaces.py --dev-data-dir "$(DEV_DATA_DIR)" \
		$(if $(filter 1,$(SEED_INCLUDE_ARCHIVED)),--include-archived) \
		$(if $(SEED_SOURCE_DB),--source "$(SEED_SOURCE_DB)")

dev-daemon: ensure-intentd-submodule ## Dev seat: intentd on isolated data dir, UDS + insecure TCP on $(DEV_TCP_PORT)
	@mkdir -p "$(DEV_DATA_DIR)"
	@echo "[dev-daemon] intentd dev data dir: $(DEV_DATA_DIR) (UDS: $(DEV_DATA_DIR)/intentd.sock, TCP: 0.0.0.0:$(DEV_TCP_PORT))"
	@echo "[dev-daemon] INTENTD_LEGACY_IMPORT_ROOTS=\"\" (legacy import disabled for the dev seat)"
	@echo "[dev-daemon] WARNING: --insecure binds ws:// on 0.0.0.0:$(DEV_TCP_PORT) with no TLS and no auth — anyone on your LAN can reach it. Only run on a trusted network."
	# `--insecure` serves the local UDS socket AND a plain ws:// listener on
	# 0.0.0.0:$(DEV_TCP_PORT) with no TLS and no bearer-token auth — serves
	# the iOS simulator/hardware seat and any explicit INTENTD_WS_URL client;
	# the FE pairs over UDS via `make dev-fe`.
	# The daemon fails fast if $(DEV_TCP_PORT) is already bound.
	# INTENTD_LEGACY_IMPORT_ROOTS="" disables the legacy import hook: the dev
	# seat starts with a fresh $(DEV_DATA_DIR) DB, so first boot would otherwise
	# scan the shared ~/intent/workspaces root.
	@$(SCCACHE_PREFLIGHT)
	if [ -n "$(SHARED_BUILD_DIR_ACTIVE)" ]; then \
		$(SHARED_BUILD_CARGO) cargo build -p intentd --manifest-path "$(INTENTD_DIR)/Cargo.toml" --jobs $(BUILD_JOBS) && \
		INTENTD_DATA_DIR="$(DEV_DATA_DIR)" INTENTD_TCP_PORT=$(DEV_TCP_PORT) \
			INTENTD_LEGACY_IMPORT_ROOTS="" \
			env -u CARGO_BUILD_BUILD_DIR -u INTENT_SHARED_BUILD_DIR -u INTENT_SHARED_BUILD_BASE -u RUSTC_WORKSPACE_WRAPPER \
			"$(INTENTD_DIR)/target/debug/intentd" serve --insecure; \
	else \
		INTENTD_DATA_DIR="$(DEV_DATA_DIR)" INTENTD_TCP_PORT=$(DEV_TCP_PORT) \
			INTENTD_LEGACY_IMPORT_ROOTS="" \
			cargo run -p intentd --manifest-path "$(INTENTD_DIR)/Cargo.toml" -- serve --insecure; \
	fi

release-daemon: ensure-intentd-submodule ## Release-state debug seat: intentd on real data dir, UDS-always, no --insecure
	# Runs intentd against its DEFAULT data dir (no dev override): Config::resolve picks
	# $$HOME/Library/Application Support/intentd on macOS for the socket + SQLite DB.
	# The UDS listener always serves; the secure WSS listener starts only when
	# the persisted `server.wsApi.enabled` setting is true (config.toml or the
	# runtime toggle), on `server.wsApi.port` (5181 unless INTENTD_TCP_PORT is
	# set). A WSS bind failure at boot is non-fatal (e.g. when `make dev-daemon`
	# already holds 5181): the daemon logs a warning and keeps serving UDS;
	# toggle `server.wsApi.enabled` to retry. No `--insecure`: the WSS listener,
	# when enabled, serves wss:// with TLS + bearer auth as the packaged app
	# expects.
	@$(SCCACHE_PREFLIGHT)
	cargo run -p intentd --manifest-path $(INTENTD_DIR)/Cargo.toml -- serve

run-intentd: ## DEPRECATED alias for release-daemon
	@echo "[run-intentd] DEPRECATED: use 'make release-daemon' (or 'make dev-daemon' for the dev seat)."
	@$(MAKE) release-daemon

dev-ui: ensure-fe-submodule ensure-fe-toolchain ## Run the fast browser-only frontend UI preview
	@$(FE_DEPS_FRESH) || (echo "[dev-ui] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@script=$$(node -e 'const scripts = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")).scripts || {}; if (scripts["dev:ui"]) process.stdout.write("dev:ui"); else if (scripts["dev:web"]) process.stdout.write("dev:web"); else process.exit(1)' "$(FE_DIR)/package.json") || { \
		echo "[dev-ui] ERROR: frontend package.json defines neither dev:ui nor dev:web"; \
		exit 1; \
	}; \
	if [ "$$script" = "dev:ui" ]; then \
		echo "[dev-ui] using optimized browser-only dev:ui preview"; \
	else \
		echo "[dev-ui] dev:ui is unavailable on this frontend pin; falling back to browser-only dev:web"; \
	fi; \
	cd "$(FE_DIR)" && DEV_PORT="$(DEV_PORT)" corepack pnpm run "$$script"

dev-sandbox-ui: ensure-fe-submodule ensure-fe-toolchain ## UI preview sandbox on this worktree's derived DEV_PORT
	@$(FE_DEPS_FRESH) || (echo "[dev-sandbox-ui] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@DEV_PORT="$(DEV_PORT)" DEV_TCP_PORT="$(DEV_TCP_PORT)" SANDBOX_READY_TIMEOUT="$(SANDBOX_READY_TIMEOUT)" \
		DEV_PORT_ORIGIN="$(origin DEV_PORT)" DEV_TCP_PORT_ORIGIN="$(origin DEV_TCP_PORT)" \
		FE_DIR="$(CURDIR)/$(FE_DIR)" exec scripts/dev-sandbox.sh ui

dev-sandbox-app: ensure-fe-submodule ensure-fe-toolchain ## Web renderer sandbox connected to the installed intentd
	@$(FE_DEPS_FRESH) || (echo "[dev-sandbox-app] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@DEV_PORT="$(DEV_PORT)" DEV_TCP_PORT="$(DEV_TCP_PORT)" SANDBOX_READY_TIMEOUT="$(SANDBOX_READY_TIMEOUT)" \
		DEV_PORT_ORIGIN="$(origin DEV_PORT)" DEV_TCP_PORT_ORIGIN="$(origin DEV_TCP_PORT)" \
		SANDBOX_WARM_TIMEOUT="$(SANDBOX_WARM_TIMEOUT)" \
		FE_DIR="$(CURDIR)/$(FE_DIR)" exec scripts/dev-sandbox.sh app

dev-sandbox-stack: ensure-intentd-submodule ensure-fe-submodule ensure-fe-toolchain ## Dev-profile intentd + renderer (INTENTD_PROFILE=release, INTENTD_BIN=/path, MOCK_AGENT=1)
	@$(FE_DEPS_FRESH) || (echo "[dev-sandbox-stack] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@DEV_PORT="$(DEV_PORT)" DEV_TCP_PORT="$(DEV_TCP_PORT)" DEV_DATA_DIR="$(DEV_DATA_DIR)" \
		DEV_PORT_ORIGIN="$(origin DEV_PORT)" DEV_TCP_PORT_ORIGIN="$(origin DEV_TCP_PORT)" \
		SANDBOX_TCP="$(SANDBOX_TCP)" SANDBOX_READY_TIMEOUT="$(SANDBOX_READY_TIMEOUT)" \
		SANDBOX_WARM_TIMEOUT="$(SANDBOX_WARM_TIMEOUT)" BUILD_JOBS="$(BUILD_JOBS)" \
		INTENTD_PROFILE="$(INTENTD_PROFILE)" INTENTD_BIN="$(INTENTD_BIN)" MOCK_AGENT="$(MOCK_AGENT)" \
		INTENTD_DIR="$(INTENTD_ABS)" FE_DIR="$(CURDIR)/$(FE_DIR)" \
		exec scripts/dev-sandbox.sh stack

sandbox-status: ## Show live sandbox state (SANDBOX_JSON=1 for JSON)
	@SANDBOX_JSON="$(SANDBOX_JSON)" scripts/dev-sandbox.sh status

sandbox-stop: ## Stop sandboxes in this worktree (optionally MODE=ui|app|stack)
	@MODE="$(MODE)" scripts/dev-sandbox.sh stop

sandbox-seed: ## Seed the running stack sandbox with a workspace whose Spec has sample links (MIRROR=1|agent adds another computer's tab, MIRROR_HOLD=1 keeps it online; SEED_JSON=1 for JSON)
	@SEED_JSON="$(SEED_JSON)" MIRROR="$(MIRROR)" MIRROR_HOLD="$(MIRROR_HOLD)" node scripts/sandbox-seed.mjs

# Only command-line values count, so an exported THEME or WIDTH in the caller's
# shell never changes a capture. Self-test: scripts/test_sandbox_shot_target.py.
SANDBOX_SHOT_ARG = $(if $(filter command line,$(origin $(1))),$($(1)))

sandbox-shot: ensure-fe-submodule ensure-fe-toolchain ## PNG of a named preview (PREVIEW=<id> STATE=<state>, optional THEME, WIDTH, OUT)
	@[ -n "$(call SANDBOX_SHOT_ARG,PREVIEW)" ] && [ -n "$(call SANDBOX_SHOT_ARG,STATE)" ] || { echo "[sandbox-shot] usage: make sandbox-shot PREVIEW=<id> STATE=<state> [THEME=system|light|dark] [WIDTH=<px>] [OUT=<png>]" >&2; exit 2; }
	@$(FE_DEPS_FRESH) || (echo "[sandbox-shot] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && corepack pnpm install --frozen-lockfile)
	@echo "[sandbox-shot] output paths are relative to $(FE_DIR)" >&2
	@cd "$(FE_DIR)" && corepack pnpm --silent sandbox:shot "$(call SANDBOX_SHOT_ARG,PREVIEW)" --state "$(call SANDBOX_SHOT_ARG,STATE)" \
		$(if $(call SANDBOX_SHOT_ARG,THEME),--theme "$(call SANDBOX_SHOT_ARG,THEME)") \
		$(if $(call SANDBOX_SHOT_ARG,WIDTH),--width "$(call SANDBOX_SHOT_ARG,WIDTH)") \
		$(if $(call SANDBOX_SHOT_ARG,OUT),--out "$(call SANDBOX_SHOT_ARG,OUT)")

# Live cloud and relay checks: a throwaway intentd with copied host credentials.
# Only command-line values count (LIVE_RIG_FLAG), so a stray PROFILE or CLOUD
# in the caller's shell never changes the rig. Self-test: scripts/test_live_rig.py.
LIVE_RIG_FLAG = $(if $(filter command line,$(origin $(1))),--$(2) '$(subst ','\'',$($(1)))')
LIVE_RIG = python3 -B scripts/live_rig.py

live-rig: ensure-intentd-submodule ## Throwaway intentd for live cloud/relay checks; run as a service (CLOUD=, PROFILES=, RELAY=fake|derper, INTENTD_BIN=)
	@$(LIVE_RIG) up $(call LIVE_RIG_FLAG,INTENTD_BIN,intentd-bin) $(call LIVE_RIG_FLAG,RIG_INTENTD_DIR,intentd-dir) \
		$(call LIVE_RIG_FLAG,INTENTD_PROFILE,build-profile) $(call LIVE_RIG_FLAG,BUILD_JOBS,build-jobs) \
		$(call LIVE_RIG_FLAG,TAILCAT_BIN,tailcat-bin) $(call LIVE_RIG_FLAG,PROFILES,profiles) $(call LIVE_RIG_FLAG,CLOUD,cloud) \
		$(call LIVE_RIG_FLAG,SIZE,size) $(call LIVE_RIG_FLAG,IDLE_PAUSE,idle-pause) $(call LIVE_RIG_FLAG,RELAY,relay) \
		$(call LIVE_RIG_FLAG,RELAY_HOST,relay-host) $(call LIVE_RIG_FLAG,RELAY_PORT,relay-port) \
		$(call LIVE_RIG_FLAG,RELAY_MAP_PORT,relay-map-port) $(call LIVE_RIG_FLAG,DERPER_BIN,derper-bin) \
		$(call LIVE_RIG_FLAG,RIG_ROOT,rig-root) $(call LIVE_RIG_FLAG,READY_TIMEOUT,ready-timeout) \
		$(if $(filter 1,$(call SANDBOX_SHOT_ARG,ORCHESTRATOR)),--orchestrator)

live-rig-down: ## Remove the live rig: stop its agents, prove 0 sandboxes, delete copied secrets, check host config (FORCE=1)
	@$(LIVE_RIG) down $(if $(filter 1,$(call SANDBOX_SHOT_ARG,FORCE)),--force) $(call LIVE_RIG_FLAG,SANDBOX_TIMEOUT,sandbox-timeout) \
		$(call LIVE_RIG_FLAG,READY_TIMEOUT,ready-timeout)

live-rig-status: ## Show the live rig's state, machines and backend id as JSON
	@$(LIVE_RIG) status

live-rig-call: ## One JSON-RPC call to the live rig daemon (METHOD=<method> PARAMS='<json>')
	@[ -n "$(call SANDBOX_SHOT_ARG,METHOD)" ] || { echo "[live-rig] usage: make live-rig-call METHOD=<method> [PARAMS='<json>']" >&2; exit 2; }
	@$(LIVE_RIG) call '$(METHOD)' $(if $(call SANDBOX_SHOT_ARG,PARAMS),'$(subst ','\'',$(PARAMS))')

live-rig-relay: ## Take the live rig's relay node down or bring it back (ACTION=down|up)
	@$(LIVE_RIG) relay '$(call SANDBOX_SHOT_ARG,ACTION)'

live-rig-smoke: ## One cloud agent on the live rig, one turn, timings as evidence (CLOUD_ENTRY=, PROFILE=)
	@$(LIVE_RIG) smoke $(call LIVE_RIG_FLAG,CLOUD_ENTRY,cloud-entry) $(call LIVE_RIG_FLAG,PROFILE,profile) \
		$(call LIVE_RIG_FLAG,SMOKE_TIMEOUT,timeout)

dev-fe: ensure-fe-submodule ## Run the FE dev stack against dev-daemon's UDS socket (two-terminal pair)
	# Two-terminal counterpart of `make dev-daemon`: launches only the FE dev
	# stack (vite + Electron) pinned to the dev seat's isolated daemon via
	# INTENTD_SOCKET=$(DEV_DATA_DIR)/intentd.sock — the highest-precedence
	# transport override (resolveBackendConfig in
	# packages/cloudlands-fe/src/features/backend/main/backend-connection.ts).
	# The pin is needed because the FE's zero-config default is UDS at the
	# PLATFORM data-dir socket (honoring INTENTD_DATA_DIR) — i.e. the installed
	# daemon, not the dev seat. The FE does NOT spawn intentd; start
	# `make dev-daemon` in another terminal first, or use `make dev` for the
	# one-command sidecar mode. Other clients:
	#   `make run-fe-local` → dev FE against the installed daemon's UDS socket.
	#   `make dev-prod`     → same, with the packaged app's live daemon.
	# Long-running; does not exit until you stop it (Ctrl-C).
	# The -S pre-check is skipped on Windows (MSYS/MINGW/CYGWIN), where the
	# daemon socket path is not a filesystem entry — the win32 FE derives a
	# named pipe from it and reports the connection failure itself (same
	# rationale as run-fe-local's is_windows guard below).
	@is_windows=0; \
	case "$$(uname -s)" in \
		MINGW*|MSYS*|CYGWIN*) is_windows=1 ;; \
	esac; \
	if [ "$$is_windows" -eq 0 ] && [ ! -S "$(DEV_DATA_DIR)/intentd.sock" ]; then \
		echo "[dev-fe] ERROR: no dev daemon socket at $(DEV_DATA_DIR)/intentd.sock"; \
		echo "[dev-fe] Start the dev seat first in another terminal: make dev-daemon"; \
		exit 1; \
	fi
	@INTENTD_SOCKET="$(DEV_DATA_DIR)/intentd.sock" $(MAKE) fe-launch

# Internal FE-launch helper shared by dev-fe and dev-prod (not listed in
# `make help`): FE_DEPS_FRESH install guard + `pnpm run dev`, inheriting the
# caller's INTENTD_SOCKET and resolving DEV_PORT only when the launcher runs.
fe-launch: ensure-fe-submodule
	@$(FE_DEPS_FRESH) || (echo "[fe-launch] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && pnpm install)
	cd "$(FE_DIR)" && DEV_PORT="$(DEV_PORT)" pnpm run dev

run-fe-local: ensure-fe-submodule ## Run the FE against the locally INSTALLED intentd's UDS socket
	# Like `dev-fe`, but points the FE at the installed Intent daemon's default
	# socket path (<data_dir>/intentd.sock, per directories::ProjectDirs):
	#   macOS   → $$HOME/Library/Application Support/intentd/intentd.sock
	#   Linux   → $${XDG_DATA_HOME:-$$HOME/.local/share}/intentd/intentd.sock
	#   Windows → $$APPDATA/intentd/data/intentd.sock — not a filesystem entry:
	#             the win32 FE derives the named pipe \\.\pipe\intentd-<hash16>
	#             from the resolved socket path (intentd-pipe-name.ts; requires
	#             an fe checkout that includes acbb0408), so the existence
	#             pre-check is skipped there and the FE reports the connection
	#             failure itself if no daemon is running.
	# An INTENTD_SOCKET already set in the caller's environment wins over the
	# platform default. Setting INTENTD_SOCKET is the highest-precedence
	# transport override (resolveBackendConfig in
	# packages/cloudlands-fe/src/features/backend/main/backend-connection.ts)
	# and any transport override also disables sidecar spawning
	# (intentd-spawn-policy.ts) — so only the daemon connection changes; the
	# dev FE keeps its own DEV_PORT-namespaced userData dir.
	# Long-running; does not exit until you stop it (Ctrl-C).
	@$(FE_DEPS_FRESH) || (echo "[run-fe-local] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && pnpm install)
	@sock="$$INTENTD_SOCKET"; \
	is_windows=0; \
	case "$$(uname -s)" in \
		MINGW*|MSYS*|CYGWIN*) is_windows=1 ;; \
	esac; \
	if [ -n "$$sock" ]; then \
		echo "[run-fe-local] using caller-provided INTENTD_SOCKET"; \
	else \
		case "$$(uname -s)" in \
			Darwin) sock="$$HOME/Library/Application Support/intentd/intentd.sock" ;; \
			Linux) sock="$${XDG_DATA_HOME:-$$HOME/.local/share}/intentd/intentd.sock" ;; \
			MINGW*|MSYS*|CYGWIN*) sock="$$APPDATA/intentd/data/intentd.sock" ;; \
			*) echo "[run-fe-local] ERROR: unsupported platform $$(uname -s) — no known installed-daemon socket path."; \
			   echo "[run-fe-local] Point the FE at a reachable daemon instead, e.g.: cd '$(FE_DIR)' && INTENTD_WS_URL=ws://host:5181/ws pnpm run dev"; \
			   exit 1 ;; \
		esac; \
	fi; \
	if [ "$$is_windows" -eq 0 ] && [ ! -S "$$sock" ]; then \
		echo "[run-fe-local] ERROR: no UDS socket at '$$sock' — is the installed Intent daemon running?"; \
		exit 1; \
	fi; \
	echo "[run-fe-local] INTENTD_SOCKET=$$sock"; \
	cd "$(FE_DIR)" && DEV_PORT="$(DEV_PORT)" INTENTD_SOCKET="$$sock" pnpm run dev

uds-to-unauthed-wss-bridge: ## Expose the installed intentd's UDS as an UNAUTHENTICATED plain ws:// endpoint on 127.0.0.1:$(BRIDGE_PORT)
	# Runs scripts/uds-ws-bridge.mjs (zero-dependency, Node >= 20): each WS
	# client on ws://127.0.0.1:$(BRIDGE_PORT)/ws gets its own dedicated UDS
	# connection to the installed daemon, with 1:1 JSON-RPC frame translation
	# (docs/PROTOCOL.md). The daemon's own auth posture — authed WSS on 5181
	# for iOS — is untouched; despite the target name, the endpoint is plain
	# ws:// (no TLS). Socket resolution matches the script's own
	# defaultSocketPath(): an explicit INTENTD_SOCKET always takes precedence,
	# then an INTENTD_DATA_DIR-derived path ($$INTENTD_DATA_DIR/intentd.sock),
	# then the platform default (BRIDGE_PLATFORM is the injectable `uname -s`
	# seam). The target errors if the resolved socket does not exist.
	# Long-running; does not exit until you stop it (Ctrl-C).
	@socket="$$INTENTD_SOCKET"; \
		if [ -z "$$socket" ] && [ -n "$$INTENTD_DATA_DIR" ]; then \
			socket="$$INTENTD_DATA_DIR/intentd.sock"; \
		fi; \
		if [ -z "$$socket" ]; then \
			case "$(BRIDGE_PLATFORM)" in \
				Darwin) socket="$$HOME/Library/Application Support/intentd/intentd.sock" ;; \
				Linux) socket="$${XDG_DATA_HOME:-$$HOME/.local/share}/intentd/intentd.sock" ;; \
				*) echo "[uds-to-unauthed-wss-bridge] ERROR: unsupported platform '$(BRIDGE_PLATFORM)'; set INTENTD_SOCKET explicitly."; \
				   exit 1 ;; \
			esac; \
		fi; \
		if [ ! -S "$$socket" ]; then \
			echo "[uds-to-unauthed-wss-bridge] ERROR: daemon socket not found at $$socket"; \
			echo "[uds-to-unauthed-wss-bridge] Start the installed Intent daemon first, or set INTENTD_SOCKET to its socket path."; \
			exit 1; \
		fi; \
		echo "[uds-to-unauthed-wss-bridge] Bridging installed daemon socket: $$socket"; \
		echo "[uds-to-unauthed-wss-bridge] WARNING: this exposes the FULL UNAUTHENTICATED daemon API as plain ws:// on 127.0.0.1:$(BRIDGE_PORT) — no TLS, no auth. Loopback-only by design; any process on this machine can drive the daemon while the bridge runs."; \
		INTENTD_SOCKET="$$socket" BRIDGE_PORT=$(BRIDGE_PORT) node scripts/uds-ws-bridge.mjs

# One-shot JSON-RPC probe of a running intentd via scripts/uds-rpc.mjs
# (zero-dependency, Node >= 20). Prints each received frame as one JSON line;
# default mode exits when the response matching the request id arrives
# (nonzero if it is a JSON-RPC error), SUBSCRIBE=1 keeps the connection open
# until MAX_FRAMES frames printed or TIMEOUT_MS elapses. Socket resolution is
# left to the script: an explicit INTENTD_SOCKET always takes precedence, then
# an INTENTD_DATA_DIR-derived path, then the platform default. PARAMS is read
# from the recipe's environment (make exports command-line variables) so its
# JSON quoting survives expansion.
rpc: ## Send one JSON-RPC request to the running intentd: make rpc METHOD=workspace.list [PARAMS='{...}'] [SUBSCRIBE=1] [MAX_FRAMES=N] [TIMEOUT_MS=MS]
	@if [ -z "$(METHOD)" ]; then \
		echo "[rpc] ERROR: METHOD is required."; \
		echo "[rpc] usage: make rpc METHOD=<jsonrpc-method> [PARAMS='{...}'] [SUBSCRIBE=1] [MAX_FRAMES=N] [TIMEOUT_MS=MS]"; \
		exit 1; \
	fi; \
	set -- "$(METHOD)"; \
	if [ -n "$$PARAMS" ]; then set -- "$$@" "$$PARAMS"; fi; \
	if [ -n "$(filter 1 yes true,$(SUBSCRIBE))" ]; then set -- "$$@" --subscribe; fi; \
	if [ -n "$(MAX_FRAMES)" ]; then set -- "$$@" --max-frames "$(MAX_FRAMES)"; fi; \
	if [ -n "$(TIMEOUT_MS)" ]; then set -- "$$@" --timeout "$(TIMEOUT_MS)"; fi; \
	node scripts/uds-rpc.mjs "$$@"

# Agent eval (scripts/agent-eval/run.mjs): isolated intentd daemons, one per
# harness version (eval-only stamp INTENTD_AGENT_EVAL=1 +
# INTENTD_EVAL_HARNESS_VERSION), drive real agents through user-phrased tasks
# with state checkers and write a side-by-side report under .dev/agent-eval/.
# The provider signs in once into a dedicated config dir (the runner prints the
# command); it never reads ~/.claude or ~/.codex. Each run copies only that
# sign-in into a fresh dir with the skill/plugin sync roots blocked, re-checks it
# after every task-run, and fails the report if anything appeared (Claude Code
# re-syncs account skills mid-run). claude.ai account connectors are turned off
# (ENABLE_CLAUDEAI_MCP_SERVERS=false) and the report fails if an agent was
# offered or called one anyway. MOCK_AGENT=1 runs the scripted smoke CI
# uses: no credentials, every task must pass and every negative control hold.
AGENT_EVAL_BIN ?= $(or $(INTENTD_BIN),$(INTENTD_DIR)/target/debug/intentd)
agent-eval: ## Compare harness versions with real agents: make agent-eval PROVIDER=claude-code MODEL=opus [HARNESS="3.9 3.10"] [N=1] [QUICK=1] [TASKS=a,b] [INTENTD_BIN=path] [MOCK_AGENT=1]
	@set -- --intentd-bin "$(AGENT_EVAL_BIN)" --n "$(or $(N),1)"; \
	if [ -n "$(filter 1 yes true,$(MOCK_AGENT))" ]; then set -- "$$@" --provider mock --expect-pass; \
	else set -- "$$@" --provider "$(or $(PROVIDER),claude-code)"; fi; \
	if [ -n "$(MODEL)" ]; then set -- "$$@" --model "$(MODEL)"; fi; \
	if [ -n "$(HARNESS)" ]; then set -- "$$@" --harness "$(HARNESS)"; fi; \
	if [ -n "$(filter 1 yes true,$(QUICK))" ]; then set -- "$$@" --quick; fi; \
	if [ -n "$(TASKS)" ]; then set -- "$$@" --tasks "$(TASKS)"; fi; \
	if [ -n "$(OUT)" ]; then set -- "$$@" --out "$(OUT)"; fi; \
	if [ -n "$(CONFIG_DIR)" ]; then set -- "$$@" --config-dir "$(CONFIG_DIR)"; fi; \
	if [ -n "$(filter 1 yes true,$(REUSE_BASELINE))" ]; then set -- "$$@" --reuse-baseline; fi; \
	node scripts/agent-eval/run.mjs "$$@"

agent-eval-metrics: ## ws.* error, unknown-method and ws.help rates per harness version from stored conversations: make agent-eval-metrics [DB=path] [SINCE=YYYY-MM-DD] [PROVIDER=codex] [JSON=1]
	@set --; \
	if [ -n "$(DB)" ]; then set -- "$$@" --db "$(DB)"; fi; \
	if [ -n "$(SINCE)" ]; then set -- "$$@" --since "$(SINCE)"; fi; \
	if [ -n "$(PROVIDER)" ]; then set -- "$$@" --provider "$(PROVIDER)"; fi; \
	if [ -n "$(filter 1 yes true,$(JSON))" ]; then set -- "$$@" --json; fi; \
	node scripts/agent-eval/metrics.mjs "$$@"

dev-web-live: ## DEPRECATED alias for dev-sandbox-app
	@echo "[dev-web-live] DEPRECATED: use 'make dev-sandbox-app'."
	@$(MAKE) dev-sandbox-app

build-sidecar: ensure-intentd-submodule ensure-fe-submodule ## Build intentd release + stage the sidecar binary for FE packaging
	# Builds the intentd release binary (may take several minutes on first build) and
	# runs the FE copy-sidecar script to stage it for electron-builder. This is the
	# prerequisite for `pnpm run dist:mac` in packages/cloudlands-fe.
	# Ensure FE node_modules first so a fresh checkout does not fail when any
	# staging helper (or a future copy-sidecar dep) expects an installed tree —
	# and so `dist-mac` (which depends on this target) does not install after
	# the sidecar step.
	@$(FE_DEPS_FRESH) || (echo "[build-sidecar] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && pnpm install)
	@echo "[build-sidecar] Building intentd release binary..."
	cd $(INTENTD_DIR) && bash "$(CURDIR)/scripts/with-sccache.sh" cargo build --release --workspace
	@echo "[build-sidecar] Staging sidecar binary for FE packaging..."
	cd "$(FE_DIR)" && node scripts/copy-sidecar.cjs

dist-mac: update ## Pull/rebase monorepo+submodules, then package Intent.app into $(FE_DIR)/dist-electron
	# End-to-end macOS packaging. Always starts with `update` (pull --rebase
	# monorepo + each submodule onto its .gitmodules branch) so the package
	# reflects current tips, not a stale pin. Then `build-sidecar` ensures FE
	# deps, builds the intentd release binary, and stages it under
	# $(FE_DIR)/resources/sidecar; finally the FE's dist:mac script runs
	# (build -> ensure-native-deps -> copy-sidecar -> electron-builder --mac).
	# Output artifacts (arm64 dmg + zip, each containing Intent.app) land in
	# $(FE_DIR)/dist-electron.
	#
	# `build-sidecar` is invoked via a nested $(MAKE) (not a peer prerequisite)
	# so it cannot race `update` under make -j.
	#
	# Code signing + notarization run only when the Apple credentials are present
	# in the environment (APPLE_ID, APPLE_APP_SPECIFIC_PASSWORD, APPLE_TEAM_ID);
	# without them electron-builder produces an unsigned/ad-hoc build. See
	# packages/cloudlands-fe/electron-builder.yml.
	#
	# NODE_OPTIONS raises Node's heap ceiling to $(FE_BUILD_HEAP_MB) MB so the
	# renderer's vite build does not OOM; it is inherited by every child Node
	# process. A pre-existing NODE_OPTIONS in the environment is preserved and
	# wins (Node applies the last --max-old-space-size), so callers can override.
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[dist-mac] ERROR: requires macOS (electron-builder --mac). Detected $$(uname -s)."; \
		exit 1; \
	fi
	@$(MAKE) build-sidecar
	@echo "[dist-mac] Packaging Intent.app (electron-builder --mac, Node heap $(FE_BUILD_HEAP_MB)MB)..."
	cd "$(FE_DIR)" && NODE_OPTIONS="--max-old-space-size=$(FE_BUILD_HEAP_MB) $$NODE_OPTIONS" CSC_IDENTITY_AUTO_DISCOVERY=false pnpm run dist:mac
	@echo "[dist-mac] Done. Artifacts in $(FE_DIR)/dist-electron"

dev: ensure-intentd-submodule ensure-fe-submodule ## One-command dev: launch the FE with intentd as a sidecar (INTENTD_SIDECAR=1)
	# Launches the FE with sidecar spawning enabled (INTENTD_SIDECAR=1). The FE will
	# spawn and supervise its own intentd binary, giving a one-command dev stack.
	# Always runs the intentd release build first so the sidecar reflects the
	# current sources; cargo's freshness check makes it a fast no-op when nothing
	# changed. This is an alternative to the two-terminal flow (dev-daemon +
	# dev-fe); use whichever fits your workflow.
	# Long-running; does not exit until you stop it (Ctrl-C).
	#
	# Pins the sidecar to two absolute paths so it does not depend on Electron's cwd:
	#   INTENTD_BIN=$(INTENTD_ABS)/target/release/intentd — the release binary
	#     just built above; consumed by resolveIntentdBinaryPath in
	#     packages/cloudlands-fe/src/features/backend/main/intentd-sidecar.ts
	#     (env override wins over the packaged/dev cwd walk).
	#   INTENTD_DATA_DIR=$(DEV_DATA_DIR) — the isolated dev data dir; keeps the
	#     sidecar off the packaged app's real data dir and pairs with the UDS
	#     socket at $(DEV_DATA_DIR)/intentd.sock (resolveSocketPath in the same file).
	#   INTENTD_LEGACY_IMPORT_ROOTS="" — disables the legacy import hook: the dev
	#     seat starts with a fresh $(DEV_DATA_DIR) DB, so the sidecar's first boot
	#     would otherwise scan the shared ~/intent/workspaces root.
	@$(FE_DEPS_FRESH) || (echo "[dev] $(FE_DEPS_INSTALL_MSG)" && cd "$(FE_DIR)" && pnpm install)
	@echo "[dev] Building intentd release binary (no-op if already fresh)..."
	cd $(INTENTD_DIR) && bash "$(CURDIR)/scripts/with-sccache.sh" cargo build --release --workspace
	@mkdir -p "$(DEV_DATA_DIR)"
	@echo "[dev] Launching FE with sidecar mode enabled (INTENTD_SIDECAR=1)"
	@echo "[dev]   INTENTD_BIN=$(INTENTD_ABS)/target/release/intentd"
	@echo "[dev]   INTENTD_DATA_DIR=$(DEV_DATA_DIR) (UDS: $(DEV_DATA_DIR)/intentd.sock)"
	@echo "[dev]   INTENTD_LEGACY_IMPORT_ROOTS=\"\" (legacy import disabled for the dev seat)"
	cd "$(FE_DIR)" && DEV_PORT="$(DEV_PORT)" INTENTD_SIDECAR=1 \
		INTENTD_BIN="$(INTENTD_ABS)/target/release/intentd" \
		INTENTD_DATA_DIR="$(DEV_DATA_DIR)" \
		INTENTD_LEGACY_IMPORT_ROOTS="" \
		pnpm run dev

dev-prod: ensure-fe-submodule ## Run the dev FE against the packaged app's live daemon and production state
	@socket="$$INTENTD_SOCKET"; \
		if [ -z "$$socket" ]; then \
			case "$(DEV_PROD_PLATFORM)" in \
				Darwin) socket="$$HOME/Library/Application Support/intentd/intentd.sock" ;; \
				Linux) socket="$${XDG_DATA_HOME:-$$HOME/.local/share}/intentd/intentd.sock" ;; \
				*) echo "[dev-prod] ERROR: unsupported platform '$(DEV_PROD_PLATFORM)'; set INTENTD_SOCKET explicitly."; \
				   exit 1 ;; \
			esac; \
		fi; \
		if [ ! -S "$$socket" ]; then \
			echo "[dev-prod] ERROR: production daemon socket not found at $$socket"; \
			echo "[dev-prod] Start the packaged app first, or set INTENTD_SOCKET to its socket path."; \
			exit 1; \
		fi; \
		echo "[dev-prod] Launching dev FE against production daemon: $$socket"; \
		INTENTD_SOCKET="$$socket" $(MAKE) fe-launch

ios-open: ensure-ios-submodule ## Open the iOS Xcode project (packages/ios/Intent.xcodeproj)
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[ios-open] ERROR: requires macOS (Xcode). Detected $$(uname -s)."; \
		exit 1; \
	fi
	open "$(IOS_DIR)/Intent.xcodeproj"

# Blessed xcodebuild wrappers — every iOS build/test runs through the ios
# repo's single entry point (scripts/xcodebuild.sh, from intent-hq/ios#219) so
# destinations, signing flags, and SDK selection cannot diverge. The
# missing-script guard covers a recorded iOS pin that still predates that PR:
# `ensure-ios-submodule` only initializes the submodule at the recorded pin,
# it does not advance it.
ios-build-ios: ensure-ios-submodule ## Build the iOS app for the iOS Simulator (blessed xcodebuild entry point)
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[ios-build-ios] ERROR: requires macOS (xcodebuild). Detected $$(uname -s)."; \
		exit 1; \
	fi
	@if [ ! -x "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
		if [ -e "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
			echo "[ios-build-ios] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh exists but is not executable — fix with: chmod +x $(IOS_DIR)/scripts/xcodebuild.sh"; \
		else \
			echo "[ios-build-ios] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh not found — the recorded iOS pin predates intent-hq/ios#219."; \
			echo "[ios-build-ios] Wait for auto-bump-submodules to advance the pin, or check out a newer ios ref: git -C $(IOS_DIR) fetch origin && git -C $(IOS_DIR) checkout origin/main"; \
		fi; \
		exit 1; \
	fi
	cd $(IOS_DIR) && scripts/xcodebuild.sh build-ios

ios-build-visionos: ensure-ios-submodule ## Build the iOS app for the visionOS Simulator (blessed xcodebuild entry point)
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[ios-build-visionos] ERROR: requires macOS (xcodebuild). Detected $$(uname -s)."; \
		exit 1; \
	fi
	@if [ ! -x "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
		if [ -e "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
			echo "[ios-build-visionos] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh exists but is not executable — fix with: chmod +x $(IOS_DIR)/scripts/xcodebuild.sh"; \
		else \
			echo "[ios-build-visionos] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh not found — the recorded iOS pin predates intent-hq/ios#219."; \
			echo "[ios-build-visionos] Wait for auto-bump-submodules to advance the pin, or check out a newer ios ref: git -C $(IOS_DIR) fetch origin && git -C $(IOS_DIR) checkout origin/main"; \
		fi; \
		exit 1; \
	fi
	cd $(IOS_DIR) && scripts/xcodebuild.sh build-visionos

ios-test: ensure-ios-submodule ## Run the iOS unit tests on a simulator (blessed xcodebuild entry point)
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[ios-test] ERROR: requires macOS (xcodebuild). Detected $$(uname -s)."; \
		exit 1; \
	fi
	@if [ ! -x "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
		if [ -e "$(IOS_DIR)/scripts/xcodebuild.sh" ]; then \
			echo "[ios-test] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh exists but is not executable — fix with: chmod +x $(IOS_DIR)/scripts/xcodebuild.sh"; \
		else \
			echo "[ios-test] ERROR: $(IOS_DIR)/scripts/xcodebuild.sh not found — the recorded iOS pin predates intent-hq/ios#219."; \
			echo "[ios-test] Wait for auto-bump-submodules to advance the pin, or check out a newer ios ref: git -C $(IOS_DIR) fetch origin && git -C $(IOS_DIR) checkout origin/main"; \
		fi; \
		exit 1; \
	fi
	cd $(IOS_DIR) && scripts/xcodebuild.sh test-ios

ios-info: ## Print how to point the iOS app at the local dev daemon
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "[ios-info] ERROR: requires macOS (uses ipconfig getifaddr). Detected $$(uname -s)."; \
		exit 1; \
	fi
	@echo "iOS ↔ intentd dev seat (pairs with 'make dev-daemon' on port $(DEV_TCP_PORT)):"
	@echo ""
	@echo "  Simulator: host 127.0.0.1  port $(DEV_TCP_PORT)"
	@lan_ip=$$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null); \
		if [ -n "$$lan_ip" ]; then \
			echo "  Hardware:  host $$lan_ip  port $(DEV_TCP_PORT)   (Mac + iPhone on the same LAN)"; \
		else \
			echo "  Hardware:  <no LAN IP on en0/en1 — connect Wi-Fi/Ethernet and re-run 'make ios-info'>"; \
		fi
	@echo ""
	@echo "  dev-daemon runs '--insecure' (plain ws://, no TLS, no bearer auth)."
	@echo "  In the iOS 'Manual Connection' sheet, enter the host + port above; the"
	@echo "  token field can be any non-empty value (the daemon does not enforce it"
	@echo "  in insecure mode)."
	@echo ""
	@echo "  For the secure pairing posture (TLS + bearer auth + QR pairing),"
	@echo "  run intentd WITHOUT '--insecure' and enable the WSS listener via the"
	@echo "  'server.wsApi.enabled' setting (config.toml or runtime toggle), e.g."
	@echo "    cargo run -p intentd --manifest-path $(INTENTD_DIR)/Cargo.toml -- serve"
	@echo "  then use the iOS 'Scan QR Code' or 'Manual Connection' flows."

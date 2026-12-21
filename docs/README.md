# Documentation

Index of the `docs/` tree for the Intent monorepo.

## Architecture — `ARCHITECTURE.md`

**[ARCHITECTURE.md](./ARCHITECTURE.md)** records the durable architecture of the
`intentd` Rust backend: system overview, crate layout and dependency rules,
persistence, transports, and the ACP agent runtime.

**[orchestrator-state-snapshot.md](./orchestrator-state-snapshot.md)** is a
dated, unmaintained snapshot that classifies `intent_services::Services` state
for running more than one orchestrator process per tenant. The design that uses
it is in ARCHITECTURE.md, "Owner work vs request writes".

## Wire Contract — `protocol/`

**[protocol/](./protocol/README.md)** is the **canonical, versioned wire contract**
between Intent clients (desktop, iOS, CLI) and the Intent backend daemon (`intentd`):
a living specification covering transport, authentication, JSON-RPC 2.0 envelope
rules, the complete method catalog, event subscriptions, agent streaming, the
permission flow, error codes, and thin-client guidance. It is split into per-section
files with § numbering preserved; [protocol/README.md](./protocol/README.md) carries
the § → file map, and the version history + compatibility policy live in
[protocol/versioning.md](./protocol/versioning.md). The method surface is enforced by
golden tests in the `intent-transport` crate. [PROTOCOL.md](./PROTOCOL.md) remains as
a redirect stub so legacy "PROTOCOL.md §N.M" citations stay meaningful.

[protocol/backend-keychain.md](./protocol/backend-keychain.md) documents the
separate owner-backend Keychain v1 contract shared by desktop and iOS, its
canonical fixture corpus, and immutable component-copy verification.

To debug live daemon state against this contract, `scripts/uds-rpc.mjs` (wrapped as
`make rpc METHOD=... [PARAMS='{...}'] [SUBSCRIBE=1]`) sends a one-shot JSON-RPC
request — or holds a subscription open — on the running daemon's UDS socket and
prints each received frame as a JSON line.

The rows the daemon emits and the frontend types that read them are kept in step by
`scripts/check-protocol-field-parity.mjs` (`make check-protocol-field-parity`, part of
`make check` and the `docs-check` CI job). It compares the serde fields of an intentd
row struct in `packages/intentd/crates/intent-core/src/model.rs` with the top-level
members of the cloudlands-fe type that consumes it — today `AgentLite` ↔ `AgentSession`
(`src/shared/types/agent-session.ts`) and `Workspace` ↔ `Workspace`
(`src/shared/types.ts`) — and fails when an emitted field is missing on the FE side. To
cover another row, add a pair to the manifest constant at the top of the script; to
exempt a field the FE intentionally does not consume, add it to that pair's `ignore`
map with a one-line reason. A daemon-first field the FE will adopt later is instead a row
of the [staged row fields table](./protocol/versioning.md#staged-row-fields-app-adoption-pending),
added with the field's docs before the intentd PR (documenting a new `AgentLite` or
`Workspace` field in `docs/protocol/` that the pinned FE type lacks fails until it is
staged there); the check reports it as a warning until the FE declares it. A stale ignore
entry or staged row — its field is no longer emitted or is now present in the FE type —
is reported as a warning, not a failure, so an FE PR that declares the field does not
have to wait for the monorepo entry to be removed; `auto-bump-submodules` drops stale
staged rows automatically in the `packages/cloudlands-fe` bump commit, and stale ignore
entries are removed in a follow-up.

Wire enum values are checked the same way through `ENUM_PAIRS`: every value a daemon
serde enum or `&str` const array in `packages/intentd/crates/intent-core/src/machines.rs`
emits (such as `CLOUD_PROVIDER_KINDS`) must be a member of the matching cloudlands-fe
string union (such as `CloudProviderKind`), an ignore entry, or a row of the
[staged enum values table](./protocol/versioning.md#staged-enum-values-app-adoption-pending).

A local run whose component checkout is off its recorded pin (an intentd branch newer
than the pin, say) compares like the upstream `monorepo-consumer-checks` job: a missing
field is checked again against `PARITY_BASE` (default `origin/main`) — that ref's staged
table, the off-pin checkout as the PR head, and the other component at that ref's pin.
A field that passes there is a `pin drift` warning (this monorepo worktree is older
than `origin/main`; rebase it to compare locally); a field the checkout itself adds
still fails, with a note to `git fetch origin main` if that ref may be stale.
`PARITY_BASE=` keeps the strict local comparison, and it is off when `CI` is set. Under
`make check` / `make gate` a parity failure no longer stops make: fmt, cargo-shear, clippy
and the source lints still run, and `check` fails at the end naming the parity step.

Every `agentFeatures.*` setting intentd registers for `settings.list` (`definitions()` in
`packages/intentd/crates/intent-services/src/settings.rs`) must have a Settings → Agent
features toggle in cloudlands-fe (`FEATURE_PATHS` and `FEATURES` in
`src/lib/components/settings/agent-feature-definitions.ts`). This is checked by
`scripts/check-agent-feature-toggles.mjs` (`make check-agent-feature-toggles`, part of
`make consumer-checks`). It also fails when `FEATURE_PATHS` and `FEATURES` disagree, or
when the `agentFeatures.*` entries of intentd's `KNOWN_PATHS` differ from what it read in
`definitions()`, so an unrecognized registration form fails instead of being skipped. A
setting without a toggle fails both here and on the upstream intentd PR. For a setting
that intentionally has no toggle, or whose toggle lands later, add it with a one-line
reason to the script's `EXEMPT` map, and land that change before the intentd PR. A
toggle the daemon does not register, or a stale `EXEMPT` entry, is only a warning.
The same check fails when a registered setting is missing from the Agent features list
in `docs/protocol/methods/settings.md` (the paths before "— booleans"). For a docs-first
addition, a `(prepared addition)` bullet that opens with the path also counts; once the
daemon registers that setting, the check warns until the path is in the list.

The chords `docs/fe/KEYBINDINGS.md` shows for configurable shortcuts (rows with a
shortcut id in their `ID` cell) must match `SHORTCUT_DEFAULTS` in cloudlands-fe
`src/lib/utils/shortcut-bindings.ts`. This is checked by `scripts/check-keybindings-doc.mjs`
(`make check-keybindings-doc`, part of `make consumer-checks`), so a cloudlands-fe PR that
moves or adds a shortcut fails until the doc agrees. Land the doc row with a `PENDING` entry in
the script first; see [Moving a shortcut](./fe/KEYBINDINGS.md#moving-a-shortcut). A table
shortcut with no row fails too, so a new shortcut's row lands before its cloudlands-fe PR. An
id the table lacks, or a stale `PENDING` entry, is only a warning.

A capability the pinned intentd advertises in `client.hello` `server.capabilities` (the
`server_json()` literal in `packages/intentd/crates/intent-transport/src/client.rs`) must
not be described as "prepared" or "not implemented" anywhere under `docs/protocol/`. This
is checked by `scripts/check-protocol-status-labels.mjs` (`make check-protocol-status-labels`,
part of `make docs-check` and `make consumer-checks`). A label's subject is the first
capability code span in its sentence (or the next sentence after an emphasized lead-in),
from its table cell to the end of a row, or in a heading's section; a `§N.N` reference or
a link counts as the capability that dominates the referenced section. Fixture JSON whose
`status` starts with `prepared` is checked too. Drop a stale label when the feature ships;
for a part of a shipped feature that really is unfinished, add a reasoned `UNFINISHED`
entry to the script. Labels that were already stale when the check was added are
grandfathered in `scripts/protocol-status-labels-baseline.txt`, which only ratchets
down. Docs lead the pin: an intentd PR that starts advertising a capability fails its
`monorepo-consumer-checks` job until the monorepo docs drop the label.

## Harness Versioning — `HARNESS.md`

**[HARNESS.md](./HARNESS.md)** explains the harness versioning system: the permanent
creation-time `harnessVersion` / `harnessFeatures` stamp on agent sessions, the
doctrine-vs-reference split, the versioned `Harness` trait and doctrine bundles in
`intentd`, golden-test byte pinning, the steps for minting a new version, and the
read-only frontend surface.

## Frontend — `fe/`

Durable documentation for the `cloudlands-fe` desktop frontend (Electron + SvelteKit),
migrated from `packages/cloudlands-fe/docs/` after an accuracy audit:

**Architecture & state**

- [fe/STATE_MANAGEMENT.md](./fe/STATE_MANAGEMENT.md) — Redux/Themis state architecture and side-effect ownership
- [fe/EVENT_SYSTEM.md](./fe/EVENT_SYSTEM.md) — workspace event system and renderer IPC event handling
- [fe/COMPONENTS_DESIGN.md](./fe/COMPONENTS_DESIGN.md) — Svelte 5 + Redux component design guidance
- [fe/MODULE_BOUNDARY_GUIDE.md](./fe/MODULE_BOUNDARY_GUIDE.md) — directory roles and module placement rules
- [fe/TYPE_SYSTEM_GUIDE.md](./fe/TYPE_SYSTEM_GUIDE.md) — IPC type-system contracts, validation, and codegen
- [fe/agent-message-dedup-and-stream-sagas.md](./fe/agent-message-dedup-and-stream-sagas.md) — agent message dedup and stream saga ownership

**Guides**

- [fe/DEVELOPER_GUIDE.md](./fe/DEVELOPER_GUIDE.md) — project structure, agent factory, tab registry, provider system
- [fe/TROUBLESHOOTING_GUIDE.md](./fe/TROUBLESHOOTING_GUIDE.md) — common issues and debugging workflow
- [fe/IPC_DEBUG_GUIDE.md](./fe/IPC_DEBUG_GUIDE.md) — IPC debug tooling and adding new channels
- [fe/ERROR_HANDLING_SYSTEM.md](./fe/ERROR_HANDLING_SYSTEM.md) — error handler, reporter, and toast utilities
- [fe/KEYBINDINGS.md](./fe/KEYBINDINGS.md) — keyboard shortcut reference, checked against the shortcut table
- [fe/PR_DESCRIPTION_GUIDE.md](./fe/PR_DESCRIPTION_GUIDE.md) — PR description conventions
- [fe/RULES_SYSTEM.md](./fe/RULES_SYSTEM.md) — agent instruction layers and rules loading

**Features**

- [fe/BROWSER_PANEL_SPEC.md](./fe/BROWSER_PANEL_SPEC.md) — embedded browser panel
- [fe/CDP_MCP_TOOLS.md](./fe/CDP_MCP_TOOLS.md) — Chrome DevTools Protocol MCP tools
- [fe/MULTI_BACKEND_CONNECT.md](./fe/MULTI_BACKEND_CONNECT.md) — multi-backend connections and switching
- [fe/PANEL_TAB_UX_SPEC.md](./fe/PANEL_TAB_UX_SPEC.md) — panel/tab UX design spec (leader-key system)
- [fe/panel-system-refactoring.md](./fe/panel-system-refactoring.md) — tab-type registry architecture
- [fe/code-review-ui.md](./fe/code-review-ui.md) — code review panel design
- [fe/tasks-block-syntax.md](./fe/tasks-block-syntax.md) — `@@@task` block syntax
- [fe/workspaces-link-handler.md](./fe/workspaces-link-handler.md) — `intent://` link handling

**Release engineering**

- [RELEASING.md](./RELEASING.md) — cross-component release pipeline (channels, workflows, secrets, ordering, guardrails, release notifier and how to link fix PRs to issues, landing security fixes)
- [fe/RELEASING.md](./fe/RELEASING.md) — release process (beta/stable channels)
- [fe/DEPLOYING.md](./fe/DEPLOYING.md) — deployment infrastructure, runners, and feeds
- [SCCACHE_SERVER.md](./SCCACHE_SERVER.md) — self-hosted sccache WebDAV cache server: provisioning, tokens and rotation, prune tuning, health check, rollback (config in `infra/sccache/`)
- [GITHUB_RUNNERS.md](./GITHUB_RUNNERS.md) — self-hosted GitHub Actions runner slots on the cache box: install, credential and rotation, slots, drain, runner upgrades, troubleshooting (config in `infra/runners/`)
- [MONITORING.md](./MONITORING.md) — Grafana Cloud Free host monitoring via Grafana Alloy's trimmed Unix exporter: series budget, rollout, credentials, Datadog cutover (config in `infra/monitoring/`)
- [Server stack on AWS EKS](../infra/server/terraform/README.md) — Terraform for the router, server, accounts and NATS stack: VPC, EKS, router NLB (TLS passthrough), accounts ALB with WAF, DNS, PlanetScale PrivateLink, secrets; plan, apply and destroy runbook

## Initial porting phase — **COMPLETE (historical)**

The **initial port of Intent's backend to a headless Rust daemon** (`intentd`)
completed on **2026-07-13**, with self-hosting cutover: the effort was built entirely
with the reference app (`augmentcode/intent`), and development has since moved onto the
Intent stack (`intentd` + `cloudlands-fe`) itself. The porting chronicle (implementation
spec, porting-era protocol, breadcrumbs log, and supporting notes) has been removed from
the tree; its durable content lives on in [ARCHITECTURE.md](./ARCHITECTURE.md) and
the [protocol docs](./protocol/README.md), and the original documents remain available
in git history.

## `01_stabilizing/` — **CONCLUDED**

The **stabilization and hardening phase** ran post-initial-port as file-based issue
tracking (`STABILIZATION.md` + `KNOWN_ISSUES.md`) while development moved onto the
self-hosted Intent stack (`intentd` + `cloudlands-fe`). The phase concluded on
2026-07-22: all open items were migrated to
[GitHub issues](https://github.com/intent-hq/intent/issues) and the directory was
removed. Bugs are now filed directly as GitHub issues on `intent-hq/intent`.

Durable conventions carried forward from that phase:

- **Classification** is the issue **Type** field (Bug / Feature / Task), not a
  label — the `bug` / `enhancement` type labels are retired.
- **Severity taxonomy** for triage (maps 1:1 onto the issue **Priority** field —
  Urgent / High / Medium / Low, formerly P0–P3):
  - **Urgent** — crash, data loss, or corruption; blocks shipping to external users
  - **High** — broken feature; app still usable but with significant workaround required
  - **Medium** — degraded behavior; should be fixed, but impact is limited
  - **Low** — papercut; annoying but does not block workflows
- **Regression coverage** expected with each fix:
  - **intentd**: `make check` + `make test` green
  - **cloudlands-fe**: `pnpm run check` + `pnpm vitest run` green
  - **ios**: build + test targets passing

## Workflow

For the agent commit/PR workflow and issue tracking, see the root
[AGENTS.md](../AGENTS.md). Bugs and open work are tracked as
[GitHub issues](https://github.com/intent-hq/intent/issues).

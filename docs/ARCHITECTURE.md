# Architecture

> Audience: engineers working on the `intentd` Rust backend
> (`packages/intentd`). Companion document: [PROTOCOL.md](./PROTOCOL.md) — the
> wire-protocol reference (transport, JSON-RPC envelope, method catalog,
> events). This page records the durable architecture and dependency rules;
> the historical porting spec (IMPLEMENTATION_SPEC.md) has been removed from
> the tree and remains available in git history.

## System overview

`intentd` is a long-lived local daemon that is the single source of truth for
Intent's domain model. Clients (the desktop UI, a mobile app, a CLI, or
another agent acting as an MCP client) connect over a JSON-RPC 2.0 API and
drive everything: workspaces, notes, tasks, comments, agents, git, pull
requests, scripts, terminals, files, and events.

The daemon embeds:

- A **JSON-RPC router** serving the full method catalog (see the
  [protocol docs](./protocol/README.md)),
  reusing one set of **service** implementations across every transport.
- An **ACP client** that spawns provider CLIs (auggie, claude-code, codex, … —
  see the `intent-providers` registry for the full set) over piped stdio and
  multiplexes many concurrent agent sessions.
- An **MCP server** exposed *back to* the agents so an agent can call the same
  workspace API the FE uses (`note.*`, `task.*`, `agent.delegate`, …) — the
  agent→BE callback loop. Every agent gets its **own** bridge address so tool
  calls are attributable to the calling agent. How the bridge reaches the
  provider CLI is a per-provider capability in the `intent-providers` registry
  — four delivery mechanisms today: a `--mcp-config` temp file (auggie), an
  `OPENCODE_CONFIG_CONTENT` env `mcp` block (opencode, and unsloth, which
  rides the opencode binary — see "Local models" below), ACP `session/new`
  `mcpServers` (claude-code, codex, droid, grok), and — for pi, which has no
  native MCP support and whose pi-acp adapter drops `session/new`
  `mcpServers` — a per-agent wrapper script (set as `PI_ACP_PI_COMMAND`) that
  launches pi with a bundled extension (`pi -e`); the extension connects to
  the agent's bridge via `INTENTD_MCP_BRIDGE_ADDR` from the inherited
  environment and registers the workspace tools through `pi.registerTool`.
  `workspace_api` results are shaped by the `workspaceApi.*` settings — TOON
  encoding of object/array results plus an oversized-output redirect to the
  workspace folder's `tool-outputs/` directory (PROTOCOL.md §5.12 / §5.22).
- A **provider-agnostic source-control** client (the `SourceControl` trait;
  `GitHubSourceControl` via octocrab) for PR/issue/review/check-run/mergeability.
- An optional **context engine** abstraction whose only current implementation
  shells out to `auggie`, degrading gracefully when unavailable.
- A **persistence layer** (SQLite + a file tree) that owns all durable state.
- An **event bus + append-only event log** delivered to subscribers as
  JSON-RPC notifications.

The overriding invariant, carried over from the original Intent Electron app:
**transports are thin; services are shared.** Every transport (the local
listener — UDS on Unix, a named pipe on Windows — TCP/TLS, the agent-facing
MCP server) dispatches into the same service layer. The Windows pipe name is
derived from the resolved socket path (`\\.\pipe\intentd-<hash16>`, first 16
hex chars of SHA-256 over the normalized path — `intent-transport`'s
`pipe_name_for_socket_path`, mirrored byte-for-byte by cloudlands-fe's
`intentd-pipe-name.ts`; see PROTOCOL.md §1.1); framing and protocol are
identical on both local transports.

## Crate layout

A single Cargo workspace with one binary crate `intentd` and library crates:

```text
packages/intentd/               # cargo workspace root
├── Cargo.toml                  # [workspace] members
└── crates/
    ├── intentd/                # binary: CLI + daemon entrypoint (clap)
    ├── intent-core/            # domain model, ids, errors, config, events (leaf)
    ├── intent-store/           # SQLite + file-tree persistence (repositories)
    ├── intent-services/        # business logic (the shared service surface)
    ├── intent-acp/             # ACP client, session multiplexing, agent→BE MCP server
    ├── intent-providers/       # provider registry, launch arg/env assembly
    ├── intent-sourcecontrol/   # SourceControl trait + GitHubSourceControl (octocrab)
    ├── intent-git/             # git wrappers + worktree/CoW-checkout create/lock + repo cache
    ├── intent-context/         # ContextEngine trait + auggie impl
    ├── intent-pty/             # unified PTY host: terminals + scripts, scrollback, attach
    ├── intent-search/          # BE-owned search: ripgrep-equivalent content/path search
    │                           #   + adapters over store/session/event/memory/note data
    ├── intent-js/              # JavaScript execution engine for agent-supplied code
    │                           #   (QuickJS via rquickjs), async host bindings, timeouts
    ├── intent-linear/          # LinearEngine + DTOs for the linear.* surface
    ├── intent-sentry/          # SentryEngine + DTOs for the sentry.* surface
    └── intent-transport/       # local (UDS / Windows named pipe) + TCP/TLS
                                #   listeners, JSON-RPC router, auth,
                                #   client.hello → clientId mapping
```

Several cross-cutting features are **service modules** rather than crates,
wired per the dependency rules below: drafts (`services::drafts` over a store
table), client identity (a transport concern plus a small `client` store
table), the Code Changes Review domain (`services::file_tracking`,
`services::diffs`, `services::accept_changes`, `services::metrics`), the
Agent-Ecosystem modules (`services::rules`, `services::specialists`,
`services::mcp_servers`, `services::memories`), and the Integrations & Ops
modules (`services::token_usage`, `services::session_stats`,
`services::setup_scripts`, `services::repo_config`). They depend only on the
lower layers (store, git, sourcecontrol, context, providers) and the event
bus — never on the transport or on each other directly.

## Module responsibilities

| Module / crate | Responsibility | May depend on |
| --- | --- | --- |
| intentd (bin) | CLI parsing (serve/call/status/stop/doctor), daemonization, wiring | every crate |
| intent-core | WorkspaceId/NoteId/AgentId newtypes, Error/Result, Config, event types, traits | (none — leaf) |
| intent-store | SQLite pool, migrations, repositories, file layout, locking | core |
| intent-services | note/task/comment/workspace/agent/git/pr/script/file/event/draft logic plus the Agent-Ecosystem, Code-Changes-Review, and Integrations & Ops service modules | core, store, git, sourcecontrol, acp, context, providers, pty, search, linear, sentry |
| intent-acp | spawn providers over stdio, handshake, session new/load/prompt/cancel, streaming, client-served fs/terminal/permission, agent→BE MCP server | core, providers, pty, js; calls back into services via a trait |
| intent-providers | ProviderConfig registry, arg/env builder, capability/quirks (no static model catalogs — model discovery is dynamic via `models.list`, and no provider carries a default designation) | core |
| intent-sourcecontrol | SourceControl trait + GitHubSourceControl (octocrab): PR/issue/review/check-run/mergeability, retry | core |
| intent-git | status/stage/commit/branches, worktree create + lock, CoW reflink probe/clone (macOS `clonefile(2)` whole-tree fast path with best-effort walk fallback, Linux `ioctl(FICLONE)`) for cache-hydrated CoW workspace checkouts, hidden repo cache (`repo_cache`) of read-only GitHub clones backing cache-hydrated workspace creation | core |
| intent-context | ContextEngine trait + AuggieContextEngine + discovery | core |
| intent-pty | unified portable-pty host for terminals **and** scripts: scrollback ring buffers (script output is also copied by an output sink to per-run logs under `<data_dir>/script-output/`, which `script.output` reads, so it survives restart and archive), multi-client attach, service/command modes, auto-restart, URL/port detection | core |
| intent-search | BE-owned `search.*`: ripgrep-equivalent content search (grep + ignore + globset), path/glob search, adapters over persisted sessions/events/memories/notes/codebase; per-request cancellation | core, store |
| intent-js | QuickJS-based JavaScript engine for agent-supplied code: async host bindings, wall-clock timeouts | (none — leaf) |
| intent-linear | LinearEngine + DTOs for the `linear.*` surface (typed GraphQL over reqwest) | core |
| intent-sentry | SentryEngine + DTOs for the `sentry.*` surface (REST over reqwest) | core |
| intent-transport | local (UDS on Unix, named pipe on Windows) + TCP listeners, TLS, bearer auth, origin allow-list, JSON-RPC router, heartbeat, lifecycle, `client.hello` handshake + live-connection→`clientId` map | core, services |

## Phase 1 node execution (prepared architecture)

The [node contract](protocol/methods/nodes.md), [private node link](protocol/node-link.md)
and [checkpoint format](protocol/node-checkpoints.md) define the approved target;
they are **not implemented at the current pins**. Phase 1 includes static remote
nodes, the in-process local node, hub durability/recovery and full per-agent CoW
retirement. Per-agent CoW retirement does not wait for the local node. Current
sandbox behavior is recorded separately below until removal.

Head owns durable orchestration: SQLite, transcripts, permissions, placement,
leases, prompts, hub refs, notes/tasks, event delivery and explicit publication.
Node owns everything touching a checkout or provider process: ACP and its
fs/terminal callbacks, provider CLI, QuickJS workspace API, stdio MCP, scripts,
process accounting, idle reap, journal and checkpoint capture. A remote agent
never leaves a child handle or ACP connection in head's AgentHandle. Remote PIDs
are never sampled by head's ProcessRegistry. The same installed intentd binary
has a node composition root; phase 1 installs matching versions manually.

The local node is a service composed in head's process over an in-memory link,
without another daemon, listener or token. It implements the same admission,
scope, journal, checkpoint and merge semantics. Default local/shared/worktree
execution remains available; explicit isolated placement always creates its own
checkout. clonefile/FICLONE accelerates that creation, with a standalone repo-cache
Git clone fallback on unsupported filesystems. It never inherits the legacy
sandbox's shared-checkout fallback. An isolated path on a multi-agent static host
does not imply a security boundary; exclusive placement reserves a whole static
node when requested.

### Dependency-safe execution seams

| Location | Future responsibility and boundary |
| --- | --- |
| intent-core | Transport-independent AgentRuntime/NodeLink interfaces, lease/placement/checkpoint DTOs and scoped caller envelope; no dependency on services or transport |
| intent-services | Orchestration, placement, hub transactions, interruption/resume; consumes interfaces injected by the binary; never imports transport |
| intent-acp + intent-js | Existing ACP/fs/terminal and QuickJS implementation runs on node; MCP bindings in `intent-acp/src/mcp_server/bindings` split operation routing through WorkspaceApi implementations, not a services-only proxy |
| intent-git | Non-mutating checkpoint codec extracted from transfer WIP/index representation, local checkout creation, scoped hub refs and Git helper; no orchestration or socket ownership |
| intent-store | Node/lease identities, journal ingestion identity/watermark, checkpoint pointer, stop/resume/publication operation records and idempotency |
| intent-nodes (new) | Static/local provider adapters and node runtime composition helpers using core interfaces and lower-level acp/git/pty/providers; no services or transport import |
| intent-transport | Concrete authenticated WSS multiplexing endpoints implementing core interfaces; persistence occurs through service interfaces, not direct store access |
| intentd binary | Wires head and node composition roots, in-memory or TLS endpoints, local runtime implementation and CLI/helper entry points |

The first extraction wraps today's `agent_manager` spawn/prompt/cancel/stop/reap
and memory operations behind AgentRuntime without changing local semantics.
Remote implementation uses the injected NodeLink, not `transport` types. Scope
travels with each operation: a node's agent cannot acquire administrator/daemon
authority by forwarding a call, including a hook. Preserve `intent-core::Caller`
and shared-host membership checks rather than treating a lease token as a user.

### Durable work and recovery

Head's bare hub is keyed by forge host/provider/repo identity and borrows only
head-local cache objects. Node has a separate cache and checkout; no head/node
shared filesystem or remote alternates path exists. Git packs and verified blobs
carry unpublished commits, dirty WIP, original index, submodule repositories and
portable provider session state. Transfer's existing `snapshot_wip` mutates the
live index/HEAD, so periodic capture must extract its format into a temporary-index
codec with a proven capture barrier. A failed capture retains the last successful
checkpoint and never reports new durability.

Node fsyncs journal records before forwarding; head transactionally commits the
dedup identity, transcript/events and contiguous ack watermark. Checkpoint success
is separate: immutable Git/blob anchors are durable before the SQLite checkpoint
pointer advances. Reconnect fences old connections, replays records, applies stop
tombstones and reconciles one resume attempt before delivering any new prompt.
Checkpoint advancement also compares a durable assignment epoch/capture revision;
late older uploads cannot replace newer recovery state, even at the same journal
watermark. Isolated children hydrate the parent's captured dirty contents through
an immutable inherited baseline without editing the parent. Merge/publication
exclude that baseline from the child's attributable delta; private synthetic
ancestry is normalized away before a forge push, or publication is blocked.
Loss notices state the successful checkpoint's actual capture time; the periodic
five-minute attempt is not a loss bound during an outage or failed capture.

Public `hub.publish` plus a bound node CLI command provides the explicit head-owned
forge push. Agent state never creates forge branches implicitly. Existing MCP
git helpers remain commit/root operations and PR helpers remain snapshot/monitor;
PR creation uses `gh`, with a bounded argv/body bridge for node callers. No removed
Git push or PR-create MCP binding is resurrected. Hub merge runs on the target
node, protecting its actual dirty/index state and using the same completion
semantics for local and remote parents.

### Reconciliation and phase boundary

The closed [microVM backend PR #873](https://github.com/intent-hq/intentd/pull/873)
and [docs PR #5918](https://github.com/intent-hq/intent/pull/5918) used host-driven
guest exec, execution-environment profiles and host/guest filesystem access.
Those runtime/profile assumptions are not the phase 1 foundation. Useful VM
lifecycle/image work may later implement NodeProvider with `intentd node` in the
guest; head must not launch provider CLIs remotely or mount a guest checkout.
The source proposal's read-only virtio-fs cache exception is also superseded:
base objects come from each node's own cache/forge or hub transport, never shared
head filesystem paths. Cloud adapters, images, Windows qualification, local Mac
microVMs, freeze/fork, automatic sitter upgrades and credential administration
are outside phase 1.

Retirement order is additive docs → backend per-agent CoW deletion and frontend
cleanup → canonical catalog cleanup after automatic pins. Backend node/hub support,
local parity and the replacement frontend follow independently; until the local
node ships, agents that are not placed remotely share the workspace checkout.
Each merge requires human authorization. Keep workspace
`checkoutMode: cow`, reflink primitives and repo-cache coverage throughout. Remove
per-agent isolation selection and merge/discard routes without aliases. No live
sandboxes exist, so the removal drops the sandbox store rows and session sandbox
fields without a recovery path and never touches files on disk.

## Workspace checkouts (CoW)

This section describes **current pinned behavior**. Per-agent sandboxes were
removed in protocol 16. Protocol 17 retired the `workspace.cowIsolation` setting,
`workspace.duplicate` and the `cowSupported` capability, so copy-on-write is used only
to hydrate checkouts from the repo cache.

Wire contract: PROTOCOL.md §5.1 (`checkoutMode`). Architectural split of responsibilities:

- **Provisioning (`workspace.create`).** `intent-services` provisions a create from a
  local repository as a linked worktree (`intent_git::worktree::provision_worktree`)
  under the per-repository worktree lock. A create that arrives with a `githubUrl` and
  no `clonePath` hydrates a standalone checkout from the repo cache instead (below):
  a CoW reflink probe from the cache into the workspace dir (`intent_git::cow_probe`)
  picks a CoW clone (`cow`) or a plain local clone (`direct`). The persisted
  `checkoutMode` is immutable per workspace; rows created as `cow` copies of a local
  repository before protocol 17 keep working.
- **Unified provisioning progress.** `intent-services::create_progress` owns the
  per-create progress reporter armed by a `workspace.create { progressId }` (PROTOCOL
  §5.1/§6.5): it echoes the client-minted id on every `git:clone:progress`/`git:clone:done`
  frame, normalizes percent across the whole pipeline (network clone, cache
  ensure/refresh, submodule population, CoW copy / worktree add / branch checkout,
  finalizing) onto one monotonically non-decreasing 0–100 scale, and dedupes identical
  consecutive frames. The `workspace.create` wrapper owns the exactly-one terminal
  `git:clone:done` per create (success and every error path; idempotent replays emit
  nothing). `clone_ops::SubmoduleAwareParser` folds a `--recurse-submodules` stderr
  stream into one aggregated `submodules` phase — the create-orchestrated clone recurses
  submodules ([intent-hq/intentd#1069](https://github.com/intent-hq/intentd/pull/1069));
  the standalone `git.clone` RPC does not. Without a `progressId` every path keeps its
  legacy framing (the field is additive).
- **Repo cache & cache-hydrated creation.** `intent-git::repo_cache` owns a hidden,
  daemon-managed cache of read-only GitHub clones at
  `<workspaces_root>/.repo-cache/<owner>/<repo>` (dot-prefixed so it stays invisible to
  users and to recent-repo derivation; the module never reads config — the caller passes
  the cache root). `ensure_cached_repo` is the single entry point: it serializes callers
  on a per-repo lock, then clones fresh (miss; `--recurse-submodules`, so the cache
  carries populated submodule work trees and their module git dirs) or refreshes
  (`git fetch --prune`, `remote set-head origin --auto` so an upstream default-branch
  change is re-resolved, hard reset to that branch, `submodule sync` + `submodule update
  --init --recursive --force` so gitlink bumps, URL changes, and newly added submodules
  are followed, then `git clean -ffdx` plus a per-submodule recursive clean so untracked
  pollution — including orphaned submodule checkouts — is never byte-copied into
  hydrated checkouts). **Refresh never fails the flow** — any anomaly
  (diverged history, corrupt object store, an interrupted prior clone, a vanished
  `origin/HEAD`, a mismatched `origin`) deletes the cache dir and re-clones; only a
  failed clone surfaces as an error. `intent-services` uses the cache to hydrate
  `workspace.create` when a `githubUrl` arrives without a `clonePath` (PROTOCOL §5.1):
  the checkout is always **standalone** — a CoW clone of the cache (`cow`) or a plain
  local `git clone` of it (`direct`) — never a linked worktree against the cache, whose
  hard-reset/re-clone refresh would corrupt linked worktrees. Both paths populate
  submodule work trees from the cache's local module git dirs alone (the CoW byte copy
  carries them; `direct` copies `.git/modules` before the update), and the populating
  `submodule update` runs **strictly offline** (`--no-fetch`, every clone transport
  refused): hydration never touches the network — a gitlink the cache does not hold
  degrades to an unpopulated submodule with a warning, and no submodule anomaly ever
  fails `workspace.create`. Provisioning holds the per-repo cache lock, and afterwards
  `origin` is retargeted at the real URL (submodule URLs re-synced to their
  `.gitmodules` resolution) so the checkout is fully self-contained and the cache is
  always safe to delete. Network git here shells out to system `git` (fail-fast
  `GIT_TERMINAL_PROMPT=0`, wall-clock deadline kill) with any token offered through the
  env-backed credential helper, never argv; the helper config propagates to submodule
  child fetches during cache clone/refresh via `GIT_CONFIG_PARAMETERS`, the token only
  via the inherited env var.
- **Deletion.** `workspace.delete` first closes data-producer admission for the
  target workspace, waits for already admitted operations, and stops its runtime
  writers. Store cleanup removes one session at a time and sweeps histories and
  other growing dependent data in bounded batches, releasing the SQLite writer
  between steps. Each batch commits independently: failure or interruption can
  leave a live workspace row with partially removed data, and a retry finishes the
  remaining cleanup. Cancellation does not roll back committed batches or guarantee
  that already-started database work stops. Only the final workspace-row deletion
  and deleted-ID tombstone share the terminal transaction. Normal immediate-delete
  success and `workspace:deleted` follow that commit; filesystem cleanup stays
  asynchronous. See [the deletion contract](protocol/methods/workspace.md) for
  retry, grace-window and event semantics.
  The git-metadata phase is checkout-mode aware: a
  worktree checkout gets registration prune + guarded branch delete + rename to a
  trash path, while a `cow` or `direct` checkout — a standalone clone with no
  registration in the source repo — goes through
  `intent_git::worktree::detach_checkout_dir`, which only
  renames the directory to a trash path (filesystem work, never opens a repository).
  The standalone rename is gated on the daemon-owned
  `<root>/<workspaceId>/<repo-slug>` layout: an `isNewRepo` direct checkout —
  where the checkout IS the user's chosen repository folder, outside that
  layout — is never renamed or removed; deletion removes only the workspace
  row. The recursive removal of the trash directory runs in the background
  outside the lock in both modes.
- **Agent sandboxes (removed in protocol 16).** Per-agent CoW sandboxes,
  their merge-back and the `sandbox.cow.*` routes were removed; every agent that is
  not placed on a remote machine works in the workspace checkout. Store migration
  `0187` dropped the `sandbox` table and the session sandbox columns.

## Agent default-model resolution (daemon-owned)

Wire contract: PROTOCOL.md §5.5 ("Creation-time default-model resolution") and
§5.11 (`resolvedModel`/`resolvedProvider` previews). Architecturally:

- **One resolver, daemon-side.** `agent_ops::resolve_agent_default_model` in
  `intent-services` is the single resolver behind every agent-creation path
  (`agent.create`, `agent.delegate`, `agent.wakeOrCreate`, `workspace.create`
  `initialAgent`) **and** behind the `specialist.get`/`specialist.list` preview
  decoration — so previews match what a no-model create actually pins. Clients
  are pass-through: they send a model only when the user explicitly picked one
  and never pre-resolve defaults.
- **Provider boundaries.** The model-tier concept (`fast`/`balanced`/`smart`)
  and the static per-provider tier tables are removed (intentd#922): all model
  discovery is dynamic (`models.list` probes, cached per provider), and every
  resolved candidate — specialist frontmatter `model` or a settings default —
  is provider-guarded against the cached dynamic catalogs, so a model owned by
  another provider falls through to the next step instead of leaking across
  providers. The **default provider** is settings-derived (the provider prefix
  of `model.default` when compound and registry-valid, else `providers.active`),
  bottoming out at the first registered provider as a neutral positional last
  resort — no provider carries a hardcoded default designation.
- **Pinning.** The resolved model is persisted to `session.model` at creation
  time and fixed for the session's lifetime; later settings/specialist changes
  only affect subsequently created agents (`agent.setModel` is the explicit
  mutation path). Bundled specialists carry no frontmatter `model` and inherit
  the user's configured default (or the provider CLI default).

## Settings state reconciliation

The daemon is the authority for backend-owned settings. Each committed mutation is an
atomic state transition identified by the process-local `revision` described in protocol
§5.12. A provider/model default selection that crosses providers is therefore one batch:
`providers.active` and the complete `model.providerDefaults` map are written together.
Frontend code must not persist those paths independently or treat the map as a patch.

Each client connection maintains a highest-applied settings revision. A numbered
`settings.list` snapshot, mutation result, or `settings:changed` event is applied only when
its revision is at least that watermark; lower revisions are stale. Equal revisions are
the response/event views of one commit and must be harmless to apply more than once. This
ordering rule lets optimistic UI survive delayed snapshots while still converging on the
daemon's committed state. A rejected batch leaves both authoritative state and the
watermark unchanged; the client rolls back or rehydrates instead of synthesizing a partial
success.

The watermark belongs to a backend connection generation, not to durable frontend state.
On disconnect, reconnect, or backend/daemon switch, invalidate in-flight work from the old
generation, clear the watermark, and hydrate from a fresh `settings.list` before accepting
that generation's events. This is required because a restarted daemon begins again at
revision `0`. For compatibility with older daemons, an absent revision selects the legacy
arrival-order path; it is never coerced to `0` or compared with a numbered watermark.

## Local models: the unsloth provider

The `unsloth` provider runs Unsloth GGUF models fully locally. It has no agent
CLI of its own — the registry entry **rides the opencode binary** (`opencode
acp`) as its ACP runtime, pointing it at a daemon-managed local server. Three
pieces:

- **Managed server (`services::unsloth_server::UnslothServerManager`).** The
  daemon owns a singleton Unsloth server (one loaded model at a time — a
  llama.cpp constraint): on the first spawn of an unsloth agent it runs
  `unsloth run --model <repo>:<quant> --disable-tools -p <port>` (quant
  auto-picked mirroring the CLI's `--gguf-variant` defaults: `UD-Q4_K_XL` for
  `unsloth/*` repos, else `Q4_K_M`), waits for the HTTP surface, then probes
  the authed `/v1/models` endpoint until the model is loaded (the server
  requires auth even on `/v1/models`, so a 401/403 during probing is expected
  warmup — up-but-not-ready — not a credential failure; the model-ready window is
  generous because first use can mean a multi-GB download, with progress
  surfaced as `agent:stream:status` launch-phase events — PROTOCOL §6.5). The server is reused while it serves
  the requested repo, killed + respawned on model switch or a dead child, and
  killed on daemon shutdown — a shutdown latch aborts an in-flight startup at
  its next probe tick, so shutdown never waits out a download. A missing
  `unsloth` binary degrades gracefully: the spawn fails with an install hint
  (`InvalidInput`, so the message survives the JSON-RPC envelope).
- **Endpoint injection.** The daemon mints the opencode auth material via
  `unsloth start opencode --no-launch --model <repo>` and reads the generated
  `opencode.json` (baseURL, apiKey, per-model token limits);
  `build_provider_env_with_unsloth` then injects
  a custom OpenAI-compatible `provider.unsloth-studio` block (the id Unsloth
  itself generates; `npm: "@ai-sdk/openai-compatible"`) plus `model` /
  `small_model` defaults and an optional `compaction` block into
  `OPENCODE_CONFIG_CONTENT` — the same env mechanism opencode's MCP block
  already uses.
- **Catalog.** The `unsloth` model-catalog source is an HTTP fetch of the
  Hugging Face `unsloth` org's GGUF repos — one row per repo (never per
  quant), ranked by downloads, fit-filtered against ~70% of total system RAM
  via a parameter-count heuristic, with a `warning` reporting how many repos
  were hidden (wire contract: PROTOCOL §5.30).

## GitHub credential flow

Wire contract: PROTOCOL.md — `system.gitCredential` fast-path (§5, v2.5),
`github.*` auth model (§5.27), source-control settings keys (§5.12), clone
credential injection (§5.6). One token, three consumption paths, one trust
boundary:

- **One stored token.** The GitHub token lands in the file-backed secrets
  store (`~/intent/.secrets.json`, `0600`) under account
  `sourceControl.github.token`, written by the daemon-owned OAuth device flow
  (`github.connect`) and deleted by `github.revoke`. Every consumer resolves
  it through one chain (`intent_sourcecontrol::token::resolve`, per
  `sourceControl.github.tokenSource`): `auto` (the default) tries secrets
  store → `GITHUB_TOKEN`/`GH_TOKEN` env → `gh auth token`.
- **Daemon-internal git ops** (clone/fetch/pull/push in `intent-git`): the
  resolved token is offered to the spawned `git` as a github.com-scoped
  credential helper built in-process (`intent_git::auth`). The helper config
  entry contains no token bytes — the token travels only in the
  `INTENT_GIT_GITHUB_TOKEN` environment variable of that one child, never on
  argv. The entry is appended (via `-c` or `GIT_CONFIG_PARAMETERS`) after any
  configured helpers, so the user's own helpers still win, and
  `GIT_TERMINAL_PROMPT=0` turns a would-be credential prompt into a fast
  error instead of a hang.
- **Child spawns** (PTY terminals via `services::terminal_ops`, agent
  provider processes via `services::agent_manager`): daemon-backed **helper
  mode** — zero token bytes in the child environment. The spawn appends a
  `credential.https://github.com.helper=!<intentd> git-credential` entry to
  the child's `GIT_CONFIG_PARAMETERS` (inherited entries preserved, so
  ambient user helpers keep winning); `<intentd>` is the running daemon's own
  binary (`current_exe`, sh-quoted). An unresolvable binary path or the gate
  being off simply yields no injection — a spawn never fails or blocks on it.
- **The `intentd git-credential` helper** (hidden subcommand,
  `crates/intentd/src/git_credential.rs`): speaks the line-oriented
  git-credential protocol on stdin/stdout and answers only `get` for
  `protocol=https` + `host=github.com`, fetching the credential from the
  running daemon over the UDS `system.gitCredential` RPC on each invocation.
  The RPC is UDS-only — a remote (TCP/WSS) caller is rejected with `-32001`,
  so the credential never crosses the network. Every other case —
  `store`/`erase`, other hosts, daemon not running, gate off, no token — is a
  silent exit 0, letting git fall through to its remaining helpers/prompt
  rules. The daemon audit-logs each grant/denial with the helper's
  self-reported pid; the token value is never logged.
- **Gating & revocation.** `sourceControl.github.exposeGitCredentialToChildren`
  (boolean, default `true`) gates both the child-env injection and the
  `system.gitCredential` grant. Children resolve on every `get` rather than
  holding a token snapshot, so toggling the setting off or calling
  `github.revoke` takes effect immediately — including in already-open
  terminals.
- **Security invariants.** The token never appears on argv or in logs; the
  only environment carrying it is that of the daemon's own short-lived git
  subprocesses (`INTENT_GIT_GITHUB_TOKEN`) — never a terminal or agent
  process. It is never exported as `GITHUB_TOKEN`/`GH_TOKEN` (those keys stay
  on the MCP child-env secret denylist, `intent_acp::mcp_env`, which is
  unaffected by helper injection). The trust
  boundary is the Unix-domain socket — same host, same user, filesystem
  permissions — which is why the credential surface is deliberately absent
  from WSS: remote clients drive git through the `git.*` RPCs instead.

## Background hooks

Wire contract: PROTOCOL.md §5.40 (`hook.*` methods), §6.5 (`hook:*` events).
A background hook is a small agent-authored JS script the daemon runs on a
fixed interval until it dispatches (wakes its owner), fails (evicted), or is
cancelled — letting an agent watch for a condition without burning turns
polling. The subsystem lives in `intent-services`
(`services::hook_manager`):

- **Scheduler.** Each active hook (`scheduled`/`running`) owns one keyed
  `hook` job row (class `Hook`, key = hook id; `HookRunJob` in
  `intent-svc-runtime::hook_jobs`, [intentd#4194](https://github.com/intent-hq/intentd/pull/4194)).
  The row is written in the hook's insert transaction and deleted by every
  terminal write (`dispatched`, `evicted`, `expired`, `cancelled`), guarded by
  `state IN ('scheduled', 'running')`. A run re-reads the hook, executes it
  inline under the job lease (TTL 90 s, renewed by the runner's `LeaseKeeper`),
  and schedules the next due time capped at `expiresAt`; expiry is a run.
  `hook.cancel` is the same guarded write, so an in-flight run on any process
  fails its next guarded write and stops; `hook.runNow` wakes the job
  (`Services::wake_job`). Shutdown or lease loss drops the run before the
  lease is released, so no two processes run a hook at once and the row stays
  for the next process. Scheduling is MCP-only (`ws.hook.schedule` — hooks are
  agent-authored per the PROTOCOL §6.8 principle); the FE wire surface is
  read/trigger/cancel only (`hook.list` / `hook.runNow` / `hook.cancel`). The
  first run happens **immediately at schedule time as validation**: a failing
  script rejects the call, a dispatching one wakes the owner without
  persisting a schedule — except for a perpetual hook, which persists and
  schedules anyway (see below).
- **Execution.** Scripts evaluate in QuickJS (`intent_js::eval`) with the
  exact same `ws.*` prelude + host dispatch the `workspace_api` MCP tool
  installs — including `ws.host.exec` — with the hook's workspace/agent
  pinned as the caller and a 60 s wall-clock budget. The return value is the
  contract: `{ dispatch: true, message }` wakes the owning agent and
  terminates the hook — unless the hook is perpetual, which counts the fire
  and returns to `scheduled`; `{ dispatch: false }` / `undefined` sleeps and
  re-runs; a throw or the 60 s timeout evicts the hook, persists
  `last_error`, and wakes the owner with the reason.
- **Perpetual hooks** ([intent-hq/intentd#979](https://github.com/intent-hq/intentd/pull/979)).
  The optional `perpetual` schedule param (default `false` — one-shot
  behavior is unchanged) makes dispatch **non-terminal**: the run wakes the
  owner as usual, bumps `dispatch_count`, and re-arms the hook to `scheduled`
  with a fresh `next_run_at`, so it keeps running on its cadence until TTL
  expiry, cancel, or eviction. The re-armed wake's state note says the hook
  remains active until its `expiresAt` with a `ws.hook.cancel` pointer —
  replacing the one-shot retired-with-reschedule-pointer note — and dispatch
  wakes carry the `hookStillActive` boolean in the `hook_wake`
  messageMetadata (`true` only for the re-armed perpetual branch; absent on
  non-dispatch wakes) so consumers need not parse the note text
  ([intent-hq/intentd#1027](https://github.com/intent-hq/intentd/pull/1027));
  a dispatch landing at/after `expiresAt` still wins but terminalizes the
  hook (dispatch wake, then the expiry notice), and keeps the one-shot
  phrasing so the two notices cannot contradict each other. Both paths
  resolve and
  persist the post-dispatch state before emitting `hook:run-completed` /
  `hook:dispatched`, so those payloads carry the real outcome. `perpetual`
  and `dispatch_count` persist as defaulted columns
  (`0084_hook_perpetual.sql`) and surface on `hook.list` plus every `hook:*`
  payload as `perpetual` / `dispatchCount`; the TTL-expiry notice reports
  "N runs, M dispatches" for a perpetual hook.
- **Ownership scoping.** Hooks are agent-owned, and `hook_cancel` takes the
  cancelling agent as `caller: Option<AgentId>`. The MCP binding passes the
  calling agent's id (`Some`) — and, like `ws.hook.schedule`, rejects a call
  with no agent caller context outright — so an agent can only cancel its
  own hooks; a non-owner cancel is rejected with an error naming the owning
  agent, before any state change. The FE wire path (`hook.cancel`) passes
  `None`: it may cancel any hook in the workspace. Cancels are visible in
  exactly one direction: an owner's own cancel delivers no self-wake, while
  a `None`-caller cancel wakes the owner with a notice
  ([intent-hq/intentd#953](https://github.com/intent-hq/intentd/pull/953)).
- **Owner wakes** are written to `hook.pending_wake` inside the transition's
  transaction with deterministic ids (`hook-wake:<hook>:<dispatch_count>` for
  dispatches, `hook-wake:<hook>:<reason>` for terminal `evicted`/`expired`/
  `cancelled` notices) and delivered through the automatic-delivery
  `agent.sendMessage` path — queued behind an in-flight turn, archived-workspace
  park respected. A wake is cleared from the outbox only after delivery is
  confirmed durable (saved queue or owner message) while shutdown has not
  begun, or when the owner is gone; every other failure keeps it. Delivery
  uses that id as the queue entry and message id and skips an already-delivered
  one (queue, draining or history), and the `hook.wake-outbox` upkeep job
  (every 5 min, wakes older than 60 s) redelivers anything left; delivery is
  at least once.
- **Persistence & reconciliation.** Schedules persist in the `hook` table
  (migrations `0075_hook.sql`, `0076_hook_last_logs.sql`,
  `0084_hook_perpetual.sql`, and `0217` for the outbox/job triggers; rows
  cascade with their agent session). There is no boot rehydration step
  (guarded by `intent-app/tests/hooks_are_jobs.rs`): `jobs.reconcile-keyed`
  creates rows for hooks from before this design (and imports) and prunes
  orphans, while terminal rows (`dispatched`/`evicted`/`cancelled`) stay for
  inspection.
- **Limits.** `[hooks] maxPerAgent` (config.toml, default 5) caps
  concurrently active (scheduled/running) hooks per agent; `delayMs` has a
  10 s floor and hook names — user-facing, human-readable descriptions of
  what the hook is waiting for — are capped at 50 characters — all enforced
  at schedule time.

## Centralized PR monitoring

Wire contract: PROTOCOL.md §5.42 (`prMonitor.*` methods, the
merge-requirements checklist) and §6.5 (`prMonitor:*` events). The subsystem
lives in `intent-services` (`services::pr_monitor`, `services::pr_monitor_job`):
agents register monitors via the MCP `ws.pr.monitor` binding (registration is
MCP-only, like `ws.hook.schedule`; the FE wire surface is `prMonitor.list` /
`cancel` / `flush`), and background polling runs through the shared job runner
as keyed `pr.monitor` jobs (`PrMonitorPollJob`, `JobClass::Forge`,
`JobPlacement::RuntimeHost`,
[intentd#4247](https://github.com/intent-hq/intentd/pull/4247),
[intentd#4257](https://github.com/intent-hq/intentd/pull/4257)), one key per
distinct monitored PR (`<provider>:<instance>/<project>#<n>`, GitHub project
path lowercased, GitLab verbatim). SQL triggers on `pr_monitor` (SQLite
`0220_pr_monitor_job.sql`, Postgres `0001_schema.sql`) keep each key's job row
in step with active target-resolved monitors across inserts, state/target
transitions, and deletes; `jobs.reconcile-keyed` repairs any drift. Kicks
(`observe_pr_record`, `seed_or_observe_pr_record`), workspace activity
(`pull_pr_monitors_on_activity`), and idle nudges (`nudge_workspace_pr_monitors`)
wake or pull the PR's job row due without making forge calls. Each run cancels
owner-gone monitors without touching the forge, draws from the shared
`forge_budget` (cost 3, deferring cleanly without failure or `lastError` on an
empty bucket, list hold, or rate-limit pause), performs stateless catch-up
(skipping debounce) when the PR's newest `lastPolledAt` is missing or older
than `2 × interval`, and shares one fetch across every active sibling monitor
on that PR. When a `changed` wake is queued for a busy owner, the run persists
the queued entry id and its reported emit baseline on the `pr_monitor` row
(`queued_wake_message_id`, `queued_wake_baseline`) under its job lease write
guard (`inherit_lease_write_guards` + optimistic `updated_at` guard,
[intentd#4274](https://github.com/intent-hq/intentd/pull/4274)), replacing the
process-local `pr_monitor_queued_wakes` map so a newer `changed` or `completed`
wake replaces the still-pending entry across restarts and owner takeovers
(falling back to normal delivery if already done or stale; re-register,
adoption, transfer, and cancel clear the columns atomically, and transfer
import clears them to `NULL`). Qualified review monitor delivery records
(`review_monitor_deliveries` / `review_monitor_authorities`) stay process-local
by design, guarded by `pr.monitor`'s `JobPlacement::RuntimeHost` registration. Explicit Check/Flush controls (`prMonitor.flush`, both legacy
GitHub and qualified native paths) run inline under the same `job.pr.monitor`
lease (`LeaseKeeper::guard_writes` + `lease.fired()` fencing), waiting up to
10 s (`PR_MONITOR_FLUSH_LEASE_WAIT`) when another poll or flush holds the
lease and returning `Error::StoreBusy` (`"PR monitor check is already in
progress"`) on timeout ([intentd#4251](https://github.com/intent-hq/intentd/pull/4251)).
The legacy in-memory cadence planner (`effective_pr_monitor_interval_secs`,
`plan_quota_cadence`, `pr_monitor_fetches_per_tick`, `QuotaWindow`,
`LoggedCadence`, `select_due_pr_monitors`), `spawn_pr_monitor_loop`, and
`rehydrate_pr_monitors` are deleted and guarded by
`intent-app/tests/pr_monitor_is_a_job.rs`; all background PR monitor pacing is
governed by the shared [forge budget](#background-jobs) (`prMonitor.hourlyRequestBudget`,
`prMonitor.quotaSharePercent`) and workspace idle tiers.

`workspace_check_cadence` adds a workspace floor of 120/300/600/900 seconds
from 15 minutes/1 hour/6 hours/24 hours without meaningful content work.
The default active interval is 60 seconds; explicit `pollSeconds` remains the
active interval and floor. A bounded store projection reads `last_content_activity`
(or creation time without content history), while live agent work restores active
cadence. Note/conversation activity counts; polling, metadata and merely opening
views do not. Missing, malformed or future clocks use active cadence. For a shared
PR the fastest interested workspace wins, and the existing shared fetch updates
all siblings. Idle delay never shortens global budget/quota limits or bypasses a
pause. Registration, stateless catch-up, explicit checks, debounce and terminal
notification behavior remain unchanged.

The background PR refresh is the keyed `pr.refresh` job (`PrRefreshJob`,
`JobClass::Forge`, [intentd#4219](https://github.com/intent-hq/intentd/pull/4219)),
one row per served workspace (not archived, remote, a plain folder, retired,
the chief workspace or a home record). Triggers on the `workspace` table write
and delete the row in the workspace's own write on both backends;
`jobs.reconcile-keyed` repairs drift. A run refreshes the workspace's PR and
then each git root's PR under the job lease, setting the next due time to the
workspace's automatic check interval so more recently active workspaces are
due sooner and the cadence survives a restart. Each forge read takes its own
cost from the shared forge budget (a repository list waits with the hold; a
deferral is not a failure), and a rate limit opens the shared pause, which
defers every run. An automatic `pr.refresh` call from the app runs the same
job inline under its lease (`Services::run_job_now`) when the row is due or
the last run is older than the current interval; otherwise it returns
persisted linkage. An agent starting in a workspace pulls the row due within
the active interval, and an agent going idle (`Services::refresh_prs_on_agent_idle`
in `idle_pr_refresh.rs`, called directly from `Services::agent_completion_triggers`
with no bus loop, [intentd#4274](https://github.com/intent-hq/intentd/pull/4274))
pulls it due unless it ran within the idle gate (`max(60 s, pollSeconds)`). Explicit refreshes bypass the job and
the budget but still wait out the pause. Local git-root maintenance is the
separate `git.root-maintenance` job: every 180 s for active workspaces, about
every 30 minutes (every 10th run) for all ([intentd#4205](https://github.com/intent-hq/intentd/pull/4205)).

On GitHub one poll is a single GraphQL `pr_observation` (PR record,
merge-requirement signals, reviews and review
threads within bounded windows, conversation-comment count; `rateLimit.cost`
1) plus a REST `branch_rules` read — 2 reads where the per-signal sequence
cost 6 (intentd#1949); an outgrown window takes the paged per-signal read
for that piece only, a failed folded read (other than quota exhaustion) falls
back to the per-signal reads, and a fingerprint-unchanged cheap poll reuses
the previous full fetch for up to 5 polls / 15 minutes. All background
forge-touching jobs (`pr.monitor` and `pr.refresh`) share the store-backed
`forge_budget` rate-limit pause (`paused_until`,
[intentd#4189](https://github.com/intent-hq/intentd/pull/4189),
[intentd#4201](https://github.com/intent-hq/intentd/pull/4201)): a
quota-exhausted forge read — the observation or PR read itself or any
secondary checklist / branch-rules / comment read, except the branch-rules
read nested inside GitHub's per-signal `merge_requirements` probe, which
degrades every failure to `rulesKnown: false` without pausing (monorepo#5281)
— pauses all forge-touching job work until the forge-reported reset plus a
30 s margin (clamped into [60 s, 2 h]; a fixed 5 min without a reported reset),
stamping the pause deadline as `lastError` on every active monitor across
workspaces in the same transaction under the `forge_budget` row lock. While
paused, `pr.monitor` and `pr.refresh` runs re-probe `rate_limit` for free
(`claim_forge_probe`) and lift the pause early once `remaining ≥ max(500, 10%
of limit)` (`lift_forge_budget_pause`, compare-and-set on the deadline read),
clearing the monitor pause annotations in the same transaction; `pausedUntil`
is read from the shared `forge_budget` row (`Services::sweeps_rate_limited`,
with a per-process `forge_pause_seen` cache for synchronous per-attempt
checks), and monitor writes that carry an earlier pause call
`reconcile_pr_monitor_pauses_with_forge` under the same row lock so no
concurrent transition can land between them. A poll's guarded write-back lands
only its genuine error part, composed in SQL with the row's current unexpired
annotation (`PrMonitorPollUpdate::last_error`), never introducing, moving,
or resurrecting one. Every `PrMonitor` wire projection carries the deadline as
`pausedUntil` on ACTIVE rows while the pause is active, monitor wakes carry it
in their metadata, and `ws.pr.snapshot` samples it after its awaited forge
reads (intentd#1954). Each poll diffs the merge-requirements checklist
(checks, reviews, threads, mergeability, branch rules — composed in
`pr_ops::merge_requirements` / `merge_requirements_from_observation` with
per-signal, never-fatal degradation) against
the monitor's persisted **emit baseline** (the PR state as of the last
delivered wake, or registration), and wakes the owning agent with a single
consolidated notification once the PR has been quiet for
`prMonitor.debounceSeconds` (with a max-latency bound so a never-quiet PR
whose pending set stays continuously non-empty is late, never starved — a
full revert empties the set and re-arms the clock, by design). The pending
set is a coalesced net diff, recomputed
against the emit baseline on every poll rather than accumulated as a log: a
field that moved A→B→C reports one initial→final line, a reverted field drops
out, and a PR that fully reverts within the debounce window empties the set —
anchors reset, no wake sent. Each delivered wake advances the baseline to the
delivered snapshot. Monitors persist in the `pr_monitor` table
(migration `0085_pr_monitor.sql`, rows cascade with their agent session; the
emit baseline column arrived in `0089_pr_monitor_baseline.sql`, and the keyed
job triggers in `0220_pr_monitor_job.sql`),
survive daemon restarts via their `pr.monitor` job rows and stateless catch-up,
and terminalize on merge/close with an immediate final wake (`completed` rows
are retained so merged PRs stay visible). Store writes are guarded
compare-and-swap (and under the `job.pr.monitor` lease for polls and flushes)
so concurrent flush / cancel / re-register / poll never clobber each other;
owner wakes go through the same automatic-delivery path as hook wakes. The
agent surface (`ws.pr.monitor` / `ws.pr.unmonitor` / `ws.pr.monitors`) is
gated by `agentFeatures.prMonitor`; `ws.pr.snapshot` stays un-gated and always
carries its `requirements` block — the toggle only scrubs the "prefer
`ws.pr.monitor`" cross-references from the surviving doc entries.

## Multi git root tracking

Wire contract: PROTOCOL.md §5.6 ("Multi git root tracking" — the
`gitRoot.list` method, the `gitRootId?` param on the git reads, the
`WorkspaceGitRoot` wire shape) and §6.5 (`gitRoot:*` events). A workspace can
track **secondary git roots** — agent-created subtree checkouts, initialized
submodules, or sibling clones anywhere on the host — alongside its implicit
primary worktree. Rows persist in the SQLite `workspace_git_root` table
(migration `0093_workspace_git_root.sql`, `intent-store`'s
`workspace_git_root_repo`; rows cascade with their workspace), keyed by
canonicalized absolute path and idempotent per `(workspaceId, path)`.
Registration is MCP-only (`ws.git.registerRoot` / `ws.git.unregisterRoot` /
`ws.git.listRoots` in `intent-acp`'s git bindings, per the §6.8 principle) —
the FE reads via `gitRoot.list` and subscribes to `gitRoot:registered` /
`gitRoot:updated` / `gitRoot:unregistered`. The `git.root-maintenance` job ([Background jobs](#background-jobs))
auto-detects each worktree's initialized submodules as `source: "auto"` rows,
auto-prunes rows whose path vanished from disk and backfills a missing
registration commit, fail-soft per root. Each workspace's `pr.refresh` job
runs the same per-branch PR discovery on each root as on the primary workspace
root (the row's PR fields mirror the `Workspace` PR fields), fail-soft per
root, forge work only. Six git reads (`git.status`, `git.changes`,
`git.diffs`, `git.commits`, `git.showFile`, `git.branchStatus`) accept an
optional `gitRootId` that re-points the read at the registered root's path;
an unknown or foreign-workspace id is `-32602` with an identical message, so
roots are not probeable across workspaces.

## Agent completion settlement & deferrals

Wire contract: PROTOCOL.md §Completion-watch persistence and the §6.5
`agent:idle` notes. The settlement machinery lives in `intent-services`
(`deliver_completion_to_watches` in `lib.rs`, the completion-watch registry in
`agent_subscriptions.rs`): an `agent:idle` only counts as the agent's
completion — firing its watchers' deliver-once wakes and recording `after_all`
group settlement — when the agent has genuinely settled. Four deferral
classes gate this, all probed **live at delivery time** (never from emit-time
event stamps):

- **Queue/busy interim** — ready-to-send queued messages, or a worker already
  busy in a new turn. Defers ungrouped watch delivery only; grouped watches
  are exempt (group accounting must see every completion).
- **Hook-waiting** — the agent owns active background hooks. Defers both
  watch delivery and grouped settlement records; TTL-bounded by hook expiry.
- **PR-monitor-waiting** (unified external-wait; intentd#1002) — the agent
  owns active PR monitors (§Centralized PR monitoring). Defers watch delivery
  and grouped settlement records exactly like hook-waiting, but has **no
  TTL** of its own (PR monitors don't expire) — it resolves only via the
  monitor's own terminal transitions (completion, owner `ws.pr.unmonitor`,
  external `prMonitor.cancel`, the `workspace.archive` sweep cancel
  (intentd#1067), or restart rehydration), each of which re-runs the
  redelivery backstop.
- **Agent-waiting** (monorepo#1468) — the agent itself holds live outgoing
  completion watches on other, unsettled agents (ungrouped or grouped; a
  coordinator with an open delegation group is waiting on its children).
  Defers watch delivery and grouped settlement records, like hook-waiting.

Two interim notions are deliberately split: `seal_interim`
(queue/busy/hook/PR-monitor) also blocks sealing the agent's own open
`after_all` group, while agent-waiting does **not** — an `after_all`
coordinator always holds grouped outgoing watches on its own children, so
gating the seal on agent-waiting would deadlock every group. The waiting
classification (`Services::agent_is_waiting_on_agents` /
`classify_agent_waiting`) bakes in a **2-cycle deadlock guard**: a mutual
watch pair whose both sides are idle is not a waiting reason (the pair
delivers as before); deeper cycles (A→B→C→A) are an accepted limitation,
deferring until an external event breaks the cycle. Never deferred by any
class: `agent:failed` / `agent:deleted`, the immediate `reportToParent`
wake, and the attention (blocker/discussion) fan-out.

Deferred idles record an interim-skip marker, and **redelivery backstops**
re-run the deferred completion when the deferral reason disappears without a
fresh idle: queue retraction/edit (queue interim), terminal hook transitions
(hook-waiting), terminal PR-monitor transitions (PR-monitor-waiting), and —
for agent-waiting — `agent.unwatch`, `agent.cancelSubscriptions`, and
`after_all` group settlement, each of which may remove the agent's last
outgoing watch. Restart paths share the same predicates: the startup watch
reconcile, registration-time reconciliation (re-arming a watch on an
already-idle target), and group rehydration all skip the synthetic
completion for a deferred child — group rehydration via a durable variant
that reads persisted `completion_watch` rows, since groups rehydrate before
the in-memory watch registry loads.

## Agent feature toggles (`[agentFeatures]`)

Wire contract: PROTOCOL.md §5.12 (settings catalog). Booleans under the
`[agentFeatures]` config.toml table — `backgroundHooks`, `hostExec`, `scripts`,
`terminalAccess`, `browserAutomation`, `richChatBlocks`, `structuredQuestions`,
`attentionRequests`, `stateSnapshot`, `prMonitor`, `taskGraph`, `peerAgents`,
`mcpTools`. All default `true` except the opt-in `peerAgents` (default
`false`). Each toggle removes
an agent-exposed feature from the agent's system prompt, its MCP tool surface,
or (for `stateSnapshot`) its per-turn prompt decoration. `taskGraph` is a
docs/prompt-only gate: it never dispatch-denies `tasks` or `greedy`, and its
unblocked-wake teaching uses the value captured when the parent session is
created rather than the live setting at wake delivery. `mcpTools` gates the
`ws.mcp.*` namespace (external MCP server tool forwarding,
[intentd#1483](https://github.com/intent-hq/intentd/pull/1483)) and is both
captured at bridge creation like the other toggles AND enforced live
server-side on every forwarded call in the services layer — which also honors
the `mcp.enableUserServers` master switch and the per-server disabled state
(`enabled: false` / `mcp.disabledServers`) — so the bridge-creation capture is
defense in depth for that toggle.

- **Three MCP gating layers per feature** (defense in depth): (a) the
  `workspace_api` **tool description** is assembled from per-namespace segments
  at bridge creation (`tools::workspace_api_description`), so a disabled
  feature's docs never reach the agent; (b) the **JS prelude** omits the gated
  namespace installers (`bindings::prelude_for`), so a call fails with a clear
  `TypeError` instead of silently dispatching; (c) the **dispatch layer**
  denies the method outright (`tools::denied_feature`) with an explicit
  `disabled in settings (agentFeatures.<key> = false)` error. Parity tests in
  `tools.rs` keep description ↔ bindings segment-aware. Gating is
  namespace-level except `attentionRequests` and `prMonitor`, which are
  method-level (`ws.agent.reportBlocker` / `ws.agent.requestDiscussion` only —
  `ws.agent.reportToParent` and the rest of `ws.agent.*` stay un-gated; and
  `ws.pr.monitor` / `ws.pr.unmonitor` / `ws.pr.monitors` only —
  `ws.pr.snapshot` stays un-gated).
- **Sub-agent question gate — top-level-only `ws.app.question.ask`
  ([intentd#1063](https://github.com/intent-hq/intentd/pull/1063)).** The same
  three layers also enforce a caller-identity gate (not a settings toggle):
  `WorkspaceMcpServer` carries an `is_sub_agent` flag (`with_sub_agent`),
  threaded into the workspace-host dispatch via
  `make_workspace_host_for_bridge`, derived once at bridge creation in
  `agent_manager` from
  the persisted session (`parent_agent_id.is_some() || is_background`; same
  spawn-time snapshot semantics as the toggle capture — `is_background` can
  flip via `agent.update`, but the bridge keeps its surface until the next
  respawn). For layers (a) and (b) the flag reuses the toggle machinery: a
  sub-agent bridge's *effective* features force `structuredQuestions` off
  (`effective_agent_features`), pruning the `ws.app.question.*` docs from the
  description and omitting the prelude installer (`ws.app.question` is
  `undefined`). Layer (c) checks `is_sub_agent` FIRST and denies
  `app.question.*` frames with the redirect error naming
  `ws.agent.requestDiscussion` / `ws.agent.reportToParent`
  (`dispatch::SUB_AGENT_QUESTION_DENIED`), so a sub-agent never sees the
  misleading "disabled in settings" denial; `ws.help("app.question")` takes
  the same branch and returns the honest top-level-only reason. Hook runs
  re-derive the owner's sub-agent status per run
  (`hook_manager::hook_owner_is_sub_agent`) and thread it through the
  `prelude_for_bridge` / `make_workspace_host_for_bridge` entry points, so a
  sub-agent-owned hook gets the same pruning and denial as its owner's
  bridge. A genuinely disabled `structuredQuestions` toggle keeps the
  settings error for every top-level caller, and a top-level bridge with the
  toggle on is byte-identical to the pre-gate assembly.
- **Dynamic delegate-docs segment (specialist `modelOptions`).** The same
  per-bridge description assembly carries one dynamic segment: each visible
  specialist's `modelOptions` (PROTOCOL §5.11) is resolved through the 3-tier
  fold at bridge creation (`Services::specialist_model_options_for_workspace`
  → `specialist_model_options`, project tier derived from the stored workspace
  record — worktree path, else repository path) and injected as
  continuation-indented lines of the `ws.agent.delegate` doc entry
  (`tools::workspace_api_description_with_model_options`), composing with the
  feature pruning above. Snapshot semantics match the `[agentFeatures]`
  toggles — captured once at bridge creation, never live-read — and when no
  specialist carries options (the default) the assembled description is
  byte-identical to the plain assembly by construction.
- **Prompt-section gating.** `rules::assemble_system_prompt` threads the
  captured flags into instruction assembly (`intent-services/instructions.rs`):
  disabled features drop their bundled-instruction sections (e.g. common.md's
  "Waiting on External Conditions", "Rich Chat Rendering", and "Raising
  Attention" sections, workspace-agent.md's dev-server script guidance) and
  the rules.rs-assembled "Asking the User Questions" section
  (`structuredQuestions`). With all defaults the assembled prompt and tool
  description are byte-identical to the pre-toggle output.
- **Hook runtime.** `hook.schedule` is additionally rejected in the services
  layer when `backgroundHooks` is off, and that check reads the effective
  settings **live**. For sessions created after the flip, the MCP dispatch
  deny (captured flags) blocks the call first and the services check is
  redundant defense in depth; for pre-flip sessions — whose captured surface
  still advertises `ws.hook.*` and whose dispatch layer lets the frame
  through — the live services check is what denies it. Net effect: flipping
  `backgroundHooks` off denies new schedules immediately from **all** sessions.
  **Already-active hooks are unaffected by the toggle and run to their terminal
  state/TTL**.
  Hook script runs build their `ws.*` prelude from the effective flags read
  fresh per run — a hook outlives sessions and daemon restarts, so a hook run
  honors the same gates (e.g. `hostExec`) a newly created session would.
- **Per-turn state-snapshot injection (`stateSnapshot`).** The one toggle that
  gates neither a prompt section nor a tool: it governs only the
  `current ws.agent.snapshot() => {…}` line that
  `AgentManager::build_turn_prompt` prefixes to outbound turn prompts
  (PROTOCOL §5.5 "Per-turn agent state snapshot"). `stateSnapshot` is resolved
  in `Services::agent_state_snapshot_line` from the session's captured harness
  feature snapshot (`Services::session_agent_features`) like every other
  toggle ([intentd#1273](https://github.com/intent-hq/intentd/pull/1273)), so
  a flip applies to new sessions only; a legacy NULL-snapshot row falls back
  to the live settings until its first-activation freeze. The
  `ws.agent.snapshot()` MCP binding is deliberately never gated (no
  description/prelude/dispatch pruning), so the tool stays callable either way.
  The line is rebuilt per turn from live sources (hook store, watch registry,
  queue registry, event subscriptions, unsettled-children aggregate, pending
  questions, the session's attention request), skipped when the snapshot is
  trivial, and never persisted — the transcript row keeps the undecorated
  content, and all three skip paths (toggle off, trivial snapshot, build
  failure) leave the prompt byte-identical to pre-feature output.
- **New sessions only (except the live services-layer checks).** Flags are captured once
  at agent-session creation (the assembled system prompt is persisted
  per-session) and at per-agent MCP bridge creation — never live-read per call
  (deliberately unlike `workspaceApi.toonOutput`) — so a settings change
  applies only to sessions created afterwards; existing sessions keep the
  surface they were created with. The two exceptions above (`hook.schedule`'s
  `backgroundHooks` check and the per-call `mcpTools` check on forwarded
  `ws.mcp.*` calls) act on existing sessions immediately.

## Agent process-tree memory: characteristics & tuning knobs

Wire contract: PROTOCOL.md §5 (`system.status` — child-process tree fields).
The daemon's cost to the machine is its **descendant process tree**, not its
own heap: a 183 MB `intentd` binary was measured owning a 21.5 GB / 95-process
tree (monorepo#2063). An operator diagnosing memory pressure reads
`childProcesses` / `childMemoryBytes`; `memoryBytes` covers only the daemon
binary and understates the real footprint by more than an order of magnitude.
Each claim below carries the issue holding the capture it came from
(monorepo#2062, #2063, #2107, #2109), so a reader can check the method without
re-deriving the numbers. The handful of figures that are **arithmetic on**
those captures rather than captures themselves — a 20-agent seat's ~12 GB,
three concurrent test runs at ~29 GB, the 256-adapter ~156 GB ceiling — are
marked as projections where they appear.

**What an agent costs.** Per-agent cost spans a 22× range, so agent count is
not a predictor of memory and `agents.maxConcurrent` is a **concurrency cap,
not a resource cap** (monorepo#2063):

| Subtree | RSS | Notes |
| --- | ---: | --- |
| Idle / conversing agent (median of 7) | **~660 MB** | range 436–756 MB; `npm exec` → node ACP adapter → provider CLI → mcp-bridge |
| — provider CLI alone | 427–518 MB | |
| Agent running `vitest` | **9,617 MB** | 19 procs; 6 node workers at 0.8–2.3 GB each |
| Agent running `cargo check --workspace` | 2,087 MB | 24 procs |
| Agent running `pnpm run test:unit` | 1,154 MB | 10 procs |
| Ephemeral adapter chain (one-shot completion / model probe) | **~610 MB** | monorepo#2062; holds no agent slot, bounded lifetime |

A single agent therefore spans 0.44 GB → 9.6 GB, and the top of that range is
reached by an agent doing exactly what agents are for — three concurrent test
runs projects to ~29 GB (3 × the measured 9.6 GB, not itself a capture), an
ordinary coordinator fan-out.

**The tree is retained, not leaked.** Every agent touched inside the
`agents.idleReapMinutes` window stays resident (monorepo#2109, measured on
real `claude-code` chains, 10 agents driven to idle then left alone):

| `idleReapMinutes` | After idle | Result |
| --- | --- | --- |
| **30 (default until monorepo#2109)** | 10 minutes | **40 procs / 5.85 GB, flat — zero processes exited** |
| 2 | 122 s after last turn | **0 procs / 0 GB — drained completely** |

Retention claims in this section describe the **idle-reap sweep** in isolation.
The shipped default for `memoryBudgetMb` is auto (a RAM-derived budget), which
adds a second, independent eviction path: `ProcessRegistry::evict_idle` takes
no TTL and drops the LRU idle subtree to admit a spawn, so an idle tree can go
before its TTL and none of the retention figures below are guaranteed floors.
To observe the sweep-only behavior (no budget eviction), set
`memoryBudgetMb = 0`.

The reaper works; it was simply not asked to run for half an hour. That
measurement is what moved the shipped default to **10 minutes**: the same tree
begins draining once the window passes rather than holding 5.85 GB for a
further 20 minutes, and the 30-minute row above now describes the old default
rather than the shipped one.

> **On upgrade, an existing seat keeps the value its `config.toml` already
> carries — permanently.** The 10-minute default applies to **new installs**:
> the config template is written only when the file is absent, and every
> install created before this change has an explicit `idleReapMinutes = 30` in
> it, which wins over the shipped default. There is **no migration** — that 30
> stays until someone edits the file, by decision (monorepo#2109): a boot
> rewrite cannot tell a deliberate 30 from one the old template baked in, and
> silently overriding the former was judged worse than leaving the latter.
>
> So if your seat is accumulating memory right now, **upgrading will not change
> that — open `config.toml` and set `idleReapMinutes` yourself.**

An agent
becomes a candidate at the TTL and is picked up by the next sweep (interval
`ttl/4` clamped to `[30s, 300s]`, `reap_timings` in the `intentd` binary
crate), so **selection** is bounded by TTL + one sweep — but release is not
the same instant: `ProcessRegistry::evict_idle_older_than` awaits each kill
serially and each carries a SIGTERM→SIGKILL grace plus a descendant sweep, so
a large idle set drains over a tail rather than all at once. Only processes
idle past the TTL are candidates, and the sweep skips any agent the manager
reports busy when it checks (`AgentManager::reap_idle_older_than`'s
eligibility predicate).
Consequence for sizing: with the budget off, a seat that touches 20 agents
within the window holds all 20 subtrees at once even if only one is active —
projecting to ~12 GB at the measured ~0.6 GB idle median, more if any of them
ran a test suite.

**The knobs**, all under the `[agents]` table in `config.toml` (each is
self-described at the point of use in `DEFAULT_CONFIG_TEMPLATE`,
`intent-core/src/settings_file.rs`; all take effect on daemon restart):

| Knob | Default | Bounds |
| --- | --- | --- |
| `idleReapMinutes` | `10` (new installs; an existing `config.toml` keeps its own value — see above) | How long an idle agent subtree is retained (`0` disables the idle-reap **sweep** — it does not guarantee idle trees survive, since a non-zero `memoryBudgetMb` can still evict them at admission). **The lever for a memory-constrained seat.** |
| `memoryBudgetMb` | auto: `(RAM − 8 GB) / 2`, min 4 GB (absent key); small hosts lower it, see below | Aggregate RSS of the whole child tree, as a soft admission gate on new spawns — binding only while the tree is over budget **and** host available memory is below the host reserve (8 GiB + one provisional agent; less on small hosts); see the headroom rule below. Absent key (the default) = auto (RAM-derived); explicit `0` = off (preserved for existing config files); positive value = budget in MB. Catalog max is the machine's own physical RAM, capped at 1,024,000 MB. |
| `maxConcurrentAdapters` | `6` (on) | Concurrently live ephemeral adapter chains (quick actions, model probes). |
| `maxConcurrent` | `0` (auto from RAM) | Agent **slots**. Not a memory bound — see the 22× range above. |
| `workloadMemoryMaxMb` | auto: RAM (or a lower parent cgroup limit) less a daemon reserve (15 % of it, the reserve clamped to 768 MiB–2 GiB; absent key) | Linux only: the hard `memory.max` of the shared cgroup box every workload runs in (below). `0` = no box; positive = MB. |

**Small hosts** ([intent-hq/intent#9809](https://github.com/intent-hq/intent/issues/9809)).
Below 12 GiB of `MemTotal` (`SMALL_HOST_BYTES`), the auto values above are each
the **lower** of today's formula and a small-host one, so they can only drop:
with `smallReserve = clamp(MemTotal / 2, 1 GiB, 8 GiB)`, the slot cap is
`clamp((MemTotal − smallReserve) / 1 GiB, 2, 100)`, the budget
`max((MemTotal − smallReserve) / 2, 512 MiB)`, and the host reserve
`smallReserve + PROVISIONAL_AGENT_BYTES` (`host_memory_reserve_bytes`). A
3.8 GiB host gets 2 slots, a ~0.95 GiB budget and a ~2.5 GiB reserve; at 12 GiB
and above (and when RAM is unknown) every value is unchanged.

**Workload containment** ([intent-hq/intent#9809](https://github.com/intent-hq/intent/issues/9809)).
The knobs above gate *new* spawns; nothing in them bounds a process that is
already running. On a 4 GB host with no swap, one test run could thrash the VM
until the daemon, its SQLite pool and every client stalled. So on Linux the
daemon builds a cgroup v2 hierarchy at startup (`intent_core::workload`):
`<domain>/{supervisor, daemon, workloads}`, where `domain` is its own cgroup
(a systemd unit with `Delegate=memory pids`) or `intentd-<hash>` under the root
cgroup (root in a VM). The sitter moves to `supervisor`, the daemon to
`daemon`, and `workloads` gets `memory.max` = the ceiling and
`memory.swap.max = 0`, with `memory.high` left at `max`: without swap, a
`memory.high` throttle cannot reclaim a runaway's anonymous memory, so it
stalled the process just under the limit for minutes instead of letting the
kernel kill it (measured: ~105k `high` events, no kill), and swapping
workloads would stall the daemon as surely as running out of RAM. Every workload — agent CLIs, adapter chains, MCP and model servers,
scripts, setup and archive scripts, terminals, `host.exec` — runs in its own
leaf `workloads/<kind>-<pid>-<seq>`, joined **before it runs any code**: a
`pre_exec` hook for `std`/`tokio` commands (so a missing program still fails
the spawn) and the `intentd cgroup-exec` shim for PTY commands, which have no
`pre_exec`. When the box is full the kernel OOM-kills the largest process
inside it (`memory.oom.group` stays 0, so a test worker dies, not its agent);
a script, `host.exec` or terminal killed that way reports
`exitReason: "memoryLimit"`, and an agent leaf's kill is logged with the
agent's id. Stopping a script or terminal kills its whole leaf, which also
catches `setsid` escapees. A sitter respawn starts in `supervisor` and
re-adopts the hierarchy; startup sweeps empty leaves.
Where the cgroup is not usable (not delegated, shared with other processes,
read-only) the daemon falls back to `oom_score_adj` (800 for scripts,
terminals and `host.exec`, 500 for agent-type roots) and reports why in
`system.status.workloadContainment`. `workload_spawn_lint` classifies every
spawn site as workload or internal. The daemon reserve's 768 MiB floor comes
from a measured 438 MB daemon RSS on a busy host plus OS and page-cache room.

- **The budget binds only when the host is short — a two-condition rule**
  ([intent-hq/intentd#1947](https://github.com/intent-hq/intentd/pull/1947)).
  `budget_admits` in `intent-services/src/agent_manager.rs` refuses a spawn
  (and `evict_while_over_budget` drains idle trees) only while **both** hold:
  the charged tree total is over budget **and** the host's available memory
  (`sysinfo` available memory, read in the same published `system.status`
  sweep as the tree) is below `HOST_MEMORY_RESERVE_BYTES` = 8 GiB +
  `PROVISIONAL_AGENT_BYTES`.
  The tree total double-counts shared pages and includes every daemon
  descendant (dev servers, test runs, headless browsers started through
  `ws.script` / `host.exec`), so on a large host it crosses the budget —
  auto or an explicit small value alike — while tens of gigabytes are still
  free; an over-budget tree with that headroom is admitted without queueing
  or eviction. **Strict fallback:** when a published tree sample carries no
  headroom reading (`available_memory: None` — the host's available-memory
  sampling is unsupported or failed, so `sysinfo` reported zero) the budget
  denies on the tree alone, exactly the pre-#1947 behaviour. This is
  distinct from having no tree sample yet: before the first published sweep
  lands, `budget_denies` returns no denial at all, so the gate stays inert
  rather than strict. One `TreeMemoryProbe::sample()` returns bytes, sample
  id and headroom from the same sweep, so a decision never pairs one sweep's
  total with the next sweep's headroom. The idle-reap sweep
  (`idleReapMinutes`) is independent of this rule and still drains idle
  trees on its own TTL.
- **The idle-reap sweep keeps agents with running provider workers**
  ([intent-hq/intentd#2573](https://github.com/intent-hq/intentd/pull/2573)).
  An idle agent whose current connection is continuous and has a §5.5b worker
  row still `running` (a `run_in_background` dev server, say) is skipped by
  the TTL sweep, because killing its process would kill the worker with it. The
  keep-alive is bounded by `WORKER_KEEPALIVE_CAP` (24 h past the TTL, for a
  worker whose end report never arrives). Slot-cap admission and the
  memory-budget drain can still evict such an agent, but only after every
  idle agent without a running worker (`KeepAliveFn` in
  `intent-services/src/agent_manager.rs`).
- **`memoryBudgetMb` is a soft admission gate, not a ceiling**
  (monorepo#2063, validated end-to-end against real agents **under the strict
  policy** — the tree-only criterion that is now the fallback above; on a
  host with headroom the gate does not engage, so these figures describe the
  host-short regime, not the common case on a large seat). Set to 1500 MB,
  a 20-agent simultaneous burst peaked at **3.06 GB** against **12.37 GB**
  unbounded, and settled at 1.73 GB against 11.56 GB; the same-budget 8-agent
  burst peaked at 2.47 GB and 3.09 GB across two runs — i.e. **the bound does
  not scale with demand**, a 4× larger request peaks the same (3.06 vs 3.09
  GB). The costs: transient overshoot of **65–105%** and
  steady state **~16% over**. The overshoot is structural rather than
  accidental (`live == 0` always admits, the provisional charge is a fixed
  `PROVISIONAL_AGENT_BYTES` = 660 MB, and `budget_pending_bytes` resets when a
  new sample seq lands while a just-spawned agent's RSS is still ramping —
  `ProcessRegistry` in `intent-services/src/agent_manager.rs`), so it is a
  **fixed offset, not proportional to demand**: when the gate is engaged,
  budget for roughly 2× the configured value as the transient. That sizing
  rule covers the **admission** transient the measurement exercised — a burst
  of comparable agents with the host short — and is not a runtime ceiling.
  The gate runs at spawn only: an already-admitted
  agent whose own workload grows (the 9.6 GB `vitest` case above) is never
  re-checked and can carry the tree past the budget by itself, and the gate's
  only lever against that is refusing later spawns and evicting idle trees.
  Admission only — nothing running is ever killed, and all turns complete.
  The settings catalog advertises the bound as `min 0` / `max` = detected
  physical RAM in MB, **capped at 1,024,000 MB** — which is also the value used
  where detection is unavailable (it is Linux/macOS only) and the static bound
  `config.toml` parsing enforces. So a client renders a slider over the range
  the setting can meaningfully take, and on a seat with more than ~1 TB of RAM
  the cap binds instead of the RAM figure. The cap is not cosmetic: the
  catalog bound must never exceed the parse bound, or `settings.update` would
  accept a value that the same schema then rejects on the way to disk. The
  parse bound itself stays static and machine-independent, so a `config.toml`
  written on one seat still parses on another — meaning the divergence runs
  one way only, and a config carrying a budget above *this* machine's RAM
  still loads and is reported with a `value` above the advertised `max`.
- **`maxConcurrentAdapters` closes the quick-action burst path**
  (monorepo#2062). One-shot completions and model probes never enter
  `ProcessRegistry`, so they consume no `maxConcurrent` slot and do not appear
  in `system.status.agents` — before the bound the only ceiling was
  `server.maxOutstandingRpcs` (256), which projects to ~156 GB of adapter
  chains. **Once a burst exceeds the cap**, peak live chains equal the cap
  exactly and are invariant to how much bigger the burst is (a 16-call burst
  at cap 6 peaked at 3.57 GB); a burst smaller than the cap is unaffected and
  simply peaks at its own size. Over-limit callers queue FIFO on the
  semaphore in `intent-services/src/acp_adapter.rs` and, if their own timeout
  expires first, fail with `-32603` and
  `error.data.code = "adapter-busy"` **having spawned nothing** — a retry is
  always safe.

**Caveat: do not judge a burst from `childMemoryPeakBytes`** until
monorepo#2107 is fixed. The high-water mark is a maximum over 5 s samples
(`CHILD_TREE_SAMPLE_SECS`), so a burst that peaks between ticks is never seen.
Measured against a 1 Hz `ps` descendant walk:

| Run | `ps` @ 1 Hz | `childMemoryPeakBytes` | Under-report |
| --- | ---: | ---: | ---: |
| bounded (cap 6, 16 calls) | 3.57 GB | 3.57 GB | 0% |
| unbounded (cap 64, 16 calls) | 7.00 GB | 3.48 GB | **−50%** |
| unbounded (cap 64, 16 calls, repeat) | 8.97 GB | 5.43 GB | **−39%** |

Read from telemetry alone, **the unbounded run looks cheaper than the bounded
one** — the inverted conclusion. Steady state is accurate (a running soak read
5.85 GB by both methods); the field aliases only on transients, which is
precisely the case it was introduced for.

**`idleReapMinutes` now defaults to 10, not 30** — on new installs; see the
upgrade note above for why an existing seat is unaffected (monorepo#2109,
reversing the earlier decision on that issue to leave defaults alone). The
reasoning that originally argued for holding still is unchanged and is what
keeps the new default off the floor: reaping earlier costs every user a warm
process on next
use, and the measured accumulation is a function of how many agents a seat
touches — which differs enormously between a single-agent user and a
coordinator fanning out a dozen. What changed is the read on where the
midpoint sits. 30 minutes is long enough that the two cases converge in the
worst direction — with the budget off, the coordinator holds every subtree it
touched anywhere in that half-hour window, re-extending it on each fan-out (the
5.85 GB flat row above measured 10 minutes of that, not a whole session), while
the single-agent
user gains a warm process they were unlikely to return to that late anyway. 10
minutes keeps the warm path for the case that actually re-enters an agent while
bounding what a fan-out retains, and `0` still turns the sweep off entirely for
anyone who wants the old behaviour — with the caveat above that `0` stops the
sweep, not every path that can reclaim an idle tree. A seat still hitting the
accumulation path should reach for `idleReapMinutes` first, then
`memoryBudgetMb`.

## File watching: shared OS watchers & Linux host limits

Wire contract: PROTOCOL.md §5 (`system.status` — file-watch coverage fields).
File events (`file:*`, plus the skills/specialists rescans) come from recursive
`notify` watchers over watch roots. Watchers are **shared streams**: one OS
watcher serves many roots, with a demux narrowing each event to the
subscriber's own root. Grouping is per platform — on macOS (FSEvents) roots
group per parent directory; on **Linux (inotify) ALL roots share a single
global stream** ([intent-hq/intentd#1550](https://github.com/intent-hq/intentd/pull/1550)).
That matters because every `notify` watcher costs one inotify **instance**
(one fd, capped by `fs.inotify.max_user_instances`, default 128): the earlier
per-parent-directory grouping made the instance count scale with the workspace
count and exhausted the cap on multi-workspace hosts
([intent-hq/intent#3708](https://github.com/intent-hq/intent/issues/3708));
the single global stream keeps it at one instance total.

Recursive **watches** still scale with directory count: on Linux each watched
directory consumes one slot of `fs.inotify.max_user_watches` (default 8192 on
many distros, 65536 on newer kernels) regardless of how streams are grouped,
so a host with many or large checkouts can exhaust the watch cap even with a
single inotify instance.

**Tuning a multi-workspace Linux host:**

- Raise `fs.inotify.max_user_watches` — e.g. `1048576` (each slot costs ~1 KB
  of kernel memory only while in use):

  ```bash
  sudo sysctl fs.inotify.max_user_watches=1048576
  echo fs.inotify.max_user_watches=1048576 | sudo tee /etc/sysctl.d/60-inotify.conf
  ```

- Check the daemon's open-file limit (`ulimit -n` / `nofile`): the global
  watch group holds inotify instances at one, but sockets, PTYs, and child
  pipes still consume fds — a low `nofile` (1024 on some distros) surfaces as
  the same class of resource failures on busy multi-workspace hosts.

**Symptoms of exhausted limits.** Watch-coverage degradation is WARN-logged;
the creation/registration WARNs carry the live `/proc/sys/fs/inotify` limits
(as `os_watch_limits: inotify max_user_instances=… max_user_watches=…`) so an
operator can judge at a glance whether a failure is cap exhaustion:

- `"shared watcher creation failed; roots in this group are unwatched until a
  retry succeeds"` — the OS watcher itself could not be created (e.g. inotify
  instance exhaustion). Creation is retried with capped exponential backoff
  (about once a minute at the cap), and the group's roots are re-registered
  once it succeeds.
- `"shared watch registration failed"` — one root's recursive registration
  failed (e.g. `ENOSPC` watch-slot exhaustion, or the directory vanished).
- `"shared watcher callback error; events may be missed"` — the live watcher
  reported an error on its event stream (e.g. `notify`'s "OS file watch limit
  reached").

The same degradation is surfaced on the wire as the `system.status`
`fileWatch` object (`failedRoots > 0`, or `activeStreams` below the expected
count — `0` while `totalRoots > 0` under creation failure), so coverage loss
is visible to clients, not just in the daemon log.

## Tool payload storage, replay & retention

Multi-MB `tool_result.output` / `tool_use.input` bodies do not live in the
`agent_message.content` JSON column. The message write path extracts any
such body over a 4 KiB inline ceiling into the `agent_message_payload` side
table (migration 0108, intent-hq/intent#3884; zlib-compressed when that is
smaller; one row per `(message, block_ordinal, kind)`, `kind` =
`tool_use_input` / `tool_result_output`) and leaves the slim-projection
preview plus the `inputTruncated` / `outputTruncated` (+ `*Bytes`) flags in
the field's position — the same transform the serve-time slim projection
applies, so a slim page read (`agent.getConversation`) serves straight from
the content column with **no side-table access**. Full-fidelity reads
(`agent.getMessageBlock`) splice the original body back before the content
leaves the store, and legacy rows with inline bodies hydrate as no-ops:
splicing is driven purely by side-row presence.
(`intent-store/src/message_payload.rs`.)

Three mechanisms sit on top of that table
([intent-hq/intentd#1757](https://github.com/intent-hq/intentd/pull/1757)):

**Bounded replay.** When a lost ACP session is rebuilt, the recovery replay
(`intent-services/src/history_xml.rs`) renders each `tool_use` input and
`tool_result` output middle-truncated to `agents.historyReplayToolContentChars`
(default `4000`, `500..=100000`, read live from the settings snapshot at
replay time — previously a hard-coded constant). The store's replay read
(`Store::get_agent_messages_for_replay`) never materializes a whole
transcript's full bodies: side rows are paged by rowid in small batches and
each full body is decoded → stringified → truncated as soon as it is read,
then spliced in as the **replay-preview block contract**
(`intent-core/src/replay_preview.rs`: the heavy field becomes the truncated
preview string, plus the additive `inputReplayOriginalChars` /
`outputReplayOriginalChars` count). The formatter renders such a block
exactly as it would render the full body at the current cap — if the live
cap is smaller than the stored preview it re-truncates, and it never expands.

**Retention sweep.** `agents.toolPayloadRetentionDays` (default `0` =
disabled, max `3650`) is enforced by the existing stream-retention loop
(`spawn_stream_retention_loop` in the `intentd` binary crate — the loop
keeps ticking, hourly at most, even when the event sweep is disabled). On
each tick, with the setting non-zero, `Store::compact_tool_payloads_before`
compacts every **full-body** side row whose owning message `created_at` is
older than the window into its `*_replay` kind (`tool_use_input_replay` /
`tool_result_output_replay`) holding exactly the replay-shaped preview at the
current cap (`{"text": <preview>, "originalChars": N}`, `encoding` none|zlib
and transfer handling exactly like every other side row), and **deletes the
full row — irreversibly**: setting the window back to `0` stops further
compaction but restores nothing, and raising the replay cap afterwards
cannot recover characters already deleted. Bodies already under the cap are
converted too, so every pruned block has one shape. Work is chunked (≤ 500 rows per scan plus
one write transaction per chunk; the CPU-bound decode/truncate runs on a
blocking thread before the transaction opens) so the sweep never holds the
write lock for long; delete + insert in one transaction keep the
`conversation_bytes` triggers balanced; a re-run finds nothing left to
convert (idempotent); the join on `agent_message` means 0109 staged rows and
thumbnails rows are never touched. Both settings are read live from the
settings snapshot per tick, so a value set from the Settings UI takes effect
on the next tick without a restart.

**What a pruned block serves.** Two preview shapes coexist and serve
different readers: the **write-time slim preview** (the head of the body
left inline in `agent_message.content` with the `*Truncated` / `*Bytes`
flags — what `agent.getConversation` pages and, once pruned,
`agent.getMessageBlock` return) and the **replay preview** (the head/tail
middle-truncated string + original char count in the `*_replay` side row —
consumed only by the recovery replay, never returned over the wire). Normal
hydration ignores replay kinds, so a pruned block keeps serving its inline
slim preview + flags — the `agent.getConversation` page is byte-identical
before and after the sweep, and so is the recovery replay at the cap in
effect at compaction (`splice_replay_preview` emits the same block contract
from a full row or a replay row). That equivalence is cap-relative: a later
**smaller** cap re-truncates a compacted preview exactly as it would a full
body, but a later **larger** cap renders a longer preview from a full row
while a `*_replay` row cannot expand past the characters it kept. The one
visible change is `agent.getMessageBlock`: the full
body no longer exists, so the block is served as the stored slim preview,
flags intact, plus the additive `inputPruned: true` / `outputPruned: true`.
Compaction is durable across transcript edits: `agent.editAndRegenerate`
truncates suffix-only (`Store::truncate_agent_messages_from` deletes rows at
`seq >=` the edited message in one write transaction, cascading only the
dropped rows' side rows through the 0109 trigger), so the kept prefix keeps
its ids, `seq` and every side row — full and `*_replay` alike — untouched
and a pruned block stays pruned (flags and replay preview intact) rather
than degrading to the inline head preview. The FE-driven
`agent.replaceMessages` swap still remints the whole transcript. That flag is decided from
store-side compaction metadata read from the **same snapshot** as the body
(`Store::get_agent_message_by_id_with_pruned` — a sweep committing between
two separate reads would otherwise stamp a just-served full body as pruned),
never inferred from surviving `*Truncated` flags: a retained full row that
fails to decode, or a body that arrived pre-flagged and was never
externalized, is served as before and never flagged. With the sweep disabled
the served block is exactly what it was before the sweep existed.

## Read-path performance principles

Hot read RPCs — the methods clients poll or fan out on focus (`workspace.list`
/ `workspace.get`, `agent.list` / `agent.get`, conversation pagination, event
reads) — obey one invariant: **cost is O(rows returned)**. Work is
proportional to the size of the response, never to transcript length, blob
size, repository size, or history depth — and no unbounded filesystem or git
work (workdir walks, `git diff`, reflink probes) runs inline on these paths.
Every recent performance regression attached unbounded-cost computation to a
bounded-expectation read path (monorepo#958, #963, #1010, #1061, #1395/#1396);
this section records the design that prevents the next one.

Derived or enriched fields on hot read paths sit on a three-rung ladder —
prefer the highest rung that fits:

1. **Stored on write.** Maintain the derived value in the same transaction as
   the write that changes it; the read path only selects columns. Embodiment:
   the persisted `last_assistant_preview` / `last_user_preview` /
   `last_message_role` columns on `agent_session` (migrations 0066/0070) —
   `agent.list` previews are written at message-append time, so the read path
   never hydrates or decodes transcript bodies (#958).
2. **Cached with invalidation.** Compute off the hot path and serve from a
   shared cache with explicit invalidation or a TTL. Embodiments: the
   `agent.list` projection cache (`agent_list_cache.rs` — event-driven
   invalidation on transcript writes, epoch-guarded against stale in-flight
   loads), and the disk-usage cache (`disk_usage.rs` — ~60 s TTL,
   stale-while-revalidate: an expired entry is served immediately while a
   single-flight background walk, guarded by `single_flight.rs`, refreshes it).
3. **On-demand RPC.** If a field cannot be made cheap, it does not belong on
   a list payload: give it its own method the client calls when it actually
   needs the value. Embodiment: `diffSummary` was removed from workspace
   metadata payloads (its per-workspace `head_diff_rollup` pinned the
   blocking pool on every list poll, #963) in favor of on-demand `git.diffs`.

Two corollaries:

- **Degrade by omission, never by blocking.** When a cached aggregate is
  cold or over budget, the read omits the optional field and lets a detached
  task backfill the cache for the next poll (disk usage's
  first-poll omission) — a hot RPC never waits out a probe or a
  filesystem walk.
- **Window before materializing.** Pagination selects and decodes only the
  requested page inside SQLite (`get_agent_messages_page`; the preview
  window query runs on a covering index and never fetches `content`), rather
  than hydrating the full log and slicing in memory (#1010).

New enrichment fields on hot read paths carry the burden of proof: they must
name their rung on this ladder before they land. The companion agent-facing
contract lives in the intentd repo's AGENTS.md.

## Stateless orchestrator groundwork

**Status:** on intentd `main` (merged 2026-11-25 to 2026-11-27). This section
describes the seams those PRs add and their known limits. The
design that uses them is in
[Owner work vs request writes](#owner-work-vs-request-writes-orchestrator-mode).
Nothing here runs more than one process per tenant yet. The desktop daemon
(SQLite) behaves as before.

| Seam | intentd PR | Main files |
|---|---|---|
| Event fabric | [intentd#3783](https://github.com/intent-hq/intentd/pull/3783), [#4196](https://github.com/intent-hq/intentd/pull/4196), [#4224](https://github.com/intent-hq/intentd/pull/4224), [#4263](https://github.com/intent-hq/intentd/pull/4263) | `intent-services/src/events/bus/fabric.rs`, `events/bus.rs` (`event_lag.rs` retired in [#4276](https://github.com/intent-hq/intentd/pull/4276)) |
| NATS event fabric (off by default) | [intentd#4358](https://github.com/intent-hq/intentd/pull/4358), [#4361](https://github.com/intent-hq/intentd/pull/4361), [#4357](https://github.com/intent-hq/intentd/pull/4357), [#4368](https://github.com/intent-hq/intentd/pull/4368), [#4379](https://github.com/intent-hq/intentd/pull/4379) | `intent-services/src/events/bus/sequencer.rs`, `bus/sequenced.rs`, `bus/nats/`, `intent-store` `postgres/events.rs` (`insert_events_linked`), `intentd-server/src/lib.rs` (`NATS_URL_ENV`) |
| Event seq cursor | [intentd#3778](https://github.com/intent-hq/intentd/pull/3778) | `intent-store/src/event_repo.rs`, `postgres/events.rs` |
| Process-local state snapshot | none (docs only) | [orchestrator-state-snapshot.md](./orchestrator-state-snapshot.md) |
| Leases (replace work claims, [intentd#3779](https://github.com/intent-hq/intentd/pull/3779)) | [intentd#3793](https://github.com/intent-hq/intentd/pull/3793) | `intent-store/src/lease_repo.rs`, `lease_keeper.rs`, `postgres/leases.rs`, `intent-services/src/lease_keeper.rs` |
| Machine link ownership on leases | [intentd#3794](https://github.com/intent-hq/intentd/pull/3794) | `intent-node-connections/src/ownership/leased.rs`, `intent-store/src/postgres/nodes.rs`, `intent-svc-remote/src/lib.rs` |
| Tenant ownership as a lease | [intentd#3800](https://github.com/intent-hq/intentd/pull/3800) | `intent-store/src/postgres/lease.rs` (`TenantLeaseKeeper`), `lease_repo.rs`, `intentd-server/src/serve.rs` |
| Delivery claims as leases | [intentd#3801](https://github.com/intent-hq/intentd/pull/3801) | `intent-store/src/completion_watch_repo.rs`, `postgres/completion_watches.rs`, `postgres/leases.rs` |
| Lifecycle gates as leases | [intentd#3808](https://github.com/intent-hq/intentd/pull/3808) | `intent-store/src/lifecycle_leases.rs` |
| Single-flight gates as leases | [intentd#3809](https://github.com/intent-hq/intentd/pull/3809) | `intent-store/src/lease_keeper.rs` (`guard_writes`), GitLab credential refresh in `intent-services` (PR refresh and PR monitor moved to job leases) |
| Lease-guarded wake send | [intentd#3810](https://github.com/intent-hq/intentd/pull/3810) | `intent-services/src/agent_ops.rs`, `agent_subscriptions.rs` |
| Fenced lifecycle work | [intentd#3835](https://github.com/intent-hq/intentd/pull/3835) | `intent-store/src/lifecycle_leases.rs`, retirement, archive and deletion paths in `intent-services` |
| Tenant state | [intentd#3836](https://github.com/intent-hq/intentd/pull/3836) | `intent-store/src/tenant_state.rs`, `postgres/lease.rs`, `intentd-server/src/serve.rs` |
| Settings and GitLab pair in the store | [intentd#3780](https://github.com/intent-hq/intentd/pull/3780) | `intent-services/src/settings_registry.rs`, `settings_store_follower.rs`, `intent-store/src/postgres/tenant_config.rs` |
| Agent queues from the store | [intentd#3782](https://github.com/intent-hq/intentd/pull/3782) | `intent-store/src/agent_queue_merge.rs`, `agent_queue_repo.rs`, `intent-services/src/agent_ops.rs` |
| Background jobs | [intentd#4078](https://github.com/intent-hq/intentd/pull/4078), [#4084](https://github.com/intent-hq/intentd/pull/4084), [#4089](https://github.com/intent-hq/intentd/pull/4089), [#4101](https://github.com/intent-hq/intentd/pull/4101), [#4141](https://github.com/intent-hq/intentd/pull/4141), [#4157](https://github.com/intent-hq/intentd/pull/4157), [#4159](https://github.com/intent-hq/intentd/pull/4159), [#4163](https://github.com/intent-hq/intentd/pull/4163), [#4171](https://github.com/intent-hq/intentd/pull/4171), [#4156](https://github.com/intent-hq/intentd/pull/4156), [#4181](https://github.com/intent-hq/intentd/pull/4181), [#4189](https://github.com/intent-hq/intentd/pull/4189), [#4194](https://github.com/intent-hq/intentd/pull/4194), [#4201](https://github.com/intent-hq/intentd/pull/4201), [#4205](https://github.com/intent-hq/intentd/pull/4205), [#4206](https://github.com/intent-hq/intentd/pull/4206), [#4219](https://github.com/intent-hq/intentd/pull/4219), [#4247](https://github.com/intent-hq/intentd/pull/4247), [#4251](https://github.com/intent-hq/intentd/pull/4251), [#4257](https://github.com/intent-hq/intentd/pull/4257), [#4260](https://github.com/intent-hq/intentd/pull/4260), [#4261](https://github.com/intent-hq/intentd/pull/4261), [#4262](https://github.com/intent-hq/intentd/pull/4262), [#4263](https://github.com/intent-hq/intentd/pull/4263), [#4274](https://github.com/intent-hq/intentd/pull/4274), [#4276](https://github.com/intent-hq/intentd/pull/4276), [#4283](https://github.com/intent-hq/intentd/pull/4283) | `intent-store/src/job_repo.rs`, `keyed_job_repo.rs`, `forge_budget_repo.rs`, `postgres/jobs.rs`, `postgres/keyed_jobs.rs`, `intent-services/src/jobs.rs`, `jobs/runner.rs`, `forge_budget.rs`, `retention.rs`, `git_root_maintenance.rs`, `tracked_changes_sweep.rs`, `auto_commit.rs`, `pr_refresh_job.rs`, `pr_monitor_job.rs`, `idle_pr_refresh.rs`, `completion_jobs.rs`, `event_subscriptions.rs`, `agent_resume_job.rs`, `push_relay.rs`, `intent-svc-runtime/src/hook_jobs.rs`, `intent-app/src/tenant.rs` (`shared_jobs`, `seed_startup_jobs`) |
| Graceful owner hand-off (off by default) | [intentd#4100](https://github.com/intent-hq/intentd/pull/4100) | `intentd-server/src/lib.rs` (`HANDOFF_ENV`, `StopMode`), `src/main.rs` (`stop_all`, `release`), `intent-app/src/tenant.rs` (`JobRunnerSlot`), `tests/owner_handoff.rs` |
| Request-write scope and method labels (off by default) | [intentd#3920](https://github.com/intent-hq/intentd/pull/3920), [#3939](https://github.com/intent-hq/intentd/pull/3939), [#3944](https://github.com/intent-hq/intentd/pull/3944), [#3996](https://github.com/intent-hq/intentd/pull/3996), [#4009](https://github.com/intent-hq/intentd/pull/4009), [#4013](https://github.com/intent-hq/intentd/pull/4013), [#4016](https://github.com/intent-hq/intentd/pull/4016) | `intent-core/src/request_scope.rs`, `intent-transport/src/request_role.rs`, `intent-services/src/request_role_inventory.rs`, `intent-store/src/postgres/mod.rs` (`write_role`), `intentd-server/tests/request_write_scope.rs` |
| Replica mode (off by default) | [intentd#4053](https://github.com/intent-hq/intentd/pull/4053), [#4060](https://github.com/intent-hq/intentd/pull/4060), [#4061](https://github.com/intent-hq/intentd/pull/4061), [#4051](https://github.com/intent-hq/intentd/pull/4051), [#4050](https://github.com/intent-hq/intentd/pull/4050), [#4056](https://github.com/intent-hq/intentd/pull/4056), [#4063](https://github.com/intent-hq/intentd/pull/4063), [#4064](https://github.com/intent-hq/intentd/pull/4064), [#4223](https://github.com/intent-hq/intentd/pull/4223), [#4229](https://github.com/intent-hq/intentd/pull/4229), [#4240](https://github.com/intent-hq/intentd/pull/4240) | `intentd-server/src/serve.rs` (`serve_replica`, `ServedReplica`), `intent-transport/src/replica_gate.rs`, `intent-services` (`Services::with_replica`, `reply_activity`, `delivery_tasks.rs`), `intent-store/src/note_write_lock.rs` (`NoteWriteTx`), `intentd-server/tests/replica_two_process_e2e.rs` |
| Tenant router (phase 1, holder-sticky) | [intentd#4485](https://github.com/intent-hq/intentd/pull/4485), [#4486](https://github.com/intent-hq/intentd/pull/4486), [#4492](https://github.com/intent-hq/intentd/pull/4492), [#4497](https://github.com/intent-hq/intentd/pull/4497) | `intent-store/src/postgres/server_process.rs`, `postgres/tenant_tls_cert.rs`, `intent-transport/src/http_head.rs`, `intentd-server/src/listen/multi_tenant.rs`, `intentd-router/src/{config,certs,holder,proxy}.rs`, `intentd-server/tests/replica_two_process_e2e/router_takeover.rs` |

### Event fabric

1. `EventFabric` (`events/bus/fabric.rs`) is the transport under `EventBus`.
   It has `publish(envelope)`, `receiver()` (raw stream, cursor,
   `FenceHandle`, controls), `receiver_count()` and `commit_ticket()` (a
   no-op on `LocalFabric`; see the publish barrier in
   [NATS event fabric](#nats-event-fabric)).
2. `LocalFabric` is the former `RawBus`: one `tokio::broadcast` ring and a
   raw cursor. Every build uses it. The orchestrator's
   [NATS event fabric](#nats-event-fabric) is a `SequencedFabric` over a
   `LocalFabric`.
3. `EventBus` holds `Arc<dyn EventFabric>`. `EventBus::new` builds a
   `LocalFabric`; `EventBus::with_fabric` takes another one.
4. `delivery_task`, filters, batching, fences and `Delivery::Lagged` do not
   change.
5. **Durable event sequence on broadcast & direct triggers.**
   `BroadcastEvent::Public` carries an optional event link (`Some` for durable
   events written through `insert_events_linked` / `CommittedEvents`, `None` for
   transient events; wire `Event` is unchanged,
   [intentd#4263](https://github.com/intent-hq/intentd/pull/4263)), letting live
   event-subscription delivery advance its persisted `delivered_seq` cursor
   monotonically. The former lagged-bus replay helper
   (`intent-services/src/event_lag.rs`) and its three internal bus loops
   (`spawn_completion_delivery_loop`, `spawn_auto_commit_loop`,
   `spawn_idle_pr_refresh_loop`) are deleted
   ([intentd#4261](https://github.com/intent-hq/intentd/pull/4261),
   [#4274](https://github.com/intent-hq/intentd/pull/4274),
   [#4276](https://github.com/intent-hq/intentd/pull/4276)): those triggers now
   run directly from `Services::publish_agent_event` /
   `Services::publish_agent_mutation_event` → `Services::agent_completion_triggers`
   after publish returns, so a lagged broadcast ring cannot drop completion
   wakes, idle PR nudges, or auto-commits.

Limits:

1. The `Monitor` and `HistoryChanged` lanes are local-only. A non-local
   fabric still delivers them in-process. The home tap stays off the
   fabric. No client on another process misses them: both recipients
   (`events.subscribe`'s monitor recipient, `chat.subscribe`'s history
   recipient) come from the native repository wire, which a Postgres store
   refuses (no repository lifecycle observer), so no process of a
   multi-process tenant has one; a replica also refuses `chat.subscribe`
   ([intentd#4389](https://github.com/intent-hq/intentd/pull/4389) pins
   this). Two changes must first carry these lanes across processes, with
   the receiving process re-checking authority itself: enabling the
   repository lifecycle observer on Postgres, or serving `chat.subscribe`
   on a replica.
2. Fence receipts are an in-process barrier. A fence requested while this
   process's envelopes wait in a networked fabric completes after them.
3. Without `INTENTD_NATS_URL`, an event published in one process reaches
   only that process's subscribers. With it, see
   [NATS event fabric](#nats-event-fabric).

### NATS event fabric

**Status:** on intentd `main` (merged 2026-12-11 to 2026-12-12), off by
default, for the orchestrator only. The work merged in
[intentd#4358](https://github.com/intent-hq/intentd/pull/4358) (NATS test
fixtures), [#4361](https://github.com/intent-hq/intentd/pull/4361) (event
chain), [#4357](https://github.com/intent-hq/intentd/pull/4357) (local-origin
filter), [#4368](https://github.com/intent-hq/intentd/pull/4368)
(`NatsFabric`) and [#4379](https://github.com/intent-hq/intentd/pull/4379)
(two-daemon e2e). The code is in `intent-services/src/events/bus/sequencer.rs` (the
sequencer, a pure state machine), `bus/sequenced.rs` (`SequencedFabric` and
its log driver), `bus/nats/` (connection, publisher, receiver, envelope).

**What it does.**

1. Every orchestrator process that serves a tenant (the owner and its
   replicas) sees all of the tenant's events, whichever process published
   them. A client of a replica sees the owner's events, and the reverse.
2. Each process keeps its own local ring (`LocalFabric`). A per-tenant
   `SequencedFabric` places this process's envelopes and the other
   processes' envelopes on that ring in one order. `EventBus`,
   `delivery_task`, filters, batching and fences do not change.
3. Postgres stays the only durable log and the source of truth. NATS only
   carries envelopes between processes. A process that misses an envelope
   reads the durable event from the log (`events_after` on the primary).
4. It uses core NATS, not JetStream: at-most-once delivery, order per
   connection per subject, no second log and no second retention policy.

**What it does not do.**

1. It does not make transient events durable. A transient event that NATS
   drops is lost. The receiver reports the loss (see Ordering, item 8).
2. It does not send the local-only lanes (`Monitor`, `HistoryChanged`,
   `Lost`) or the home-record tap to other processes. No process of a
   Postgres tenant has a `Monitor` or `HistoryChanged` recipient (see
   Limits, item 1, under [Stateless orchestrator groundwork](#stateless-orchestrator-groundwork)).
3. It does not route clients; see [Tenant router (phase 1)](#tenant-router-phase-1).
4. It changes no wire protocol and no `docs/protocol/` file. The NATS
   envelope is an internal format between orchestrator processes.

**Config.**

1. `INTENTD_NATS_URL`: a comma-separated list of `nats://host:port`,
   `tls://host:port` or `host:port` servers. Unset or blank: the process
   keeps `LocalFabric`, and each process sees only its own events.
2. `INTENTD_NATS_CREDS`: optional path to a `.creds` file (JWT and NKey).
   It is an error without `INTENTD_NATS_URL`. The server certificate is
   checked against the system roots (rustls-native-certs): for a private
   CA, set `SSL_CERT_FILE` to the system bundle and `SSL_CERT_DIR` to a
   directory holding the CA, as the server Helm chart does.
3. A server that is not on loopback must use `tls://` (event payloads carry
   user data). A `tls://` server makes the connection require TLS.
4. `intentd-server` reads both once at start (`nats_from_env` in
   `intentd-server/src/lib.rs`). An invalid value exits at start,
   before anything connects. A `.creds` file that cannot be read fails the
   NATS connect step, before any tenant is claimed.
5. The code is behind the `nats` cargo feature of `intent-services`. The
   orchestrator's `postgres` feature turns it on. The desktop `intentd`
   never links `async-nats` and never reads these variables.
6. One NATS connection per process (`NatsLink`), shared by every tenant
   bus. One subscription per tenant on `intentd.ev.v1.t_<hex(tenant)>`
   (`v1` is the envelope version).
7. Replica mode without NATS stays allowed. The process then logs a WARN:
   `INTENTD_NATS_URL is unset: a replica's clients see only this process's
   events`. In every mode, a process with NATS set logs an INFO line,
   `INTENTD_NATS_URL is set: tenant events go through NATS`, with its origin.
8. NATS down at start is not fatal. The process waits 2 s for the first
   connection, logs a WARN, serves degraded and keeps retrying.

**Envelope.** JSON, one NATS message per envelope, with the origin repeated
in the `Intent-Origin` header. Fields: `origin`, `oseq`, `tenant`, `kind`
(`durable` or `transient`), `seq` and `prev` (durable only), and `event`
(the full broadcast payload).

1. Each bus has its own origin: the instance id, a random boot nonce and a
   bus number. Two processes never share an origin.
2. `oseq` counts every envelope a bus sends, also one it later drops.
3. The size limit is the server's `max_payload` (1 MiB when the server
   does not say) minus 512 bytes for the header. A durable envelope over
   the limit goes without `event`
   (a reference). The receiver reads that row from the log. The stored copy
   of an `agent:tool:call` is cut to 16 KiB, so the receiver gets the cut
   copy.
4. A transient envelope over the limit is not sent. Its `oseq` is spent, so
   receivers see the gap.

**Ordering.**

1. **The event chain.** Every Postgres event row has `event.prev_seq`: the
   tenant's previous event seq. A `BEFORE INSERT` trigger sets it from
   `tenant_writer.last_event_seq` and moves that value forward, under the
   tenant writer lock. So every insert path (the bus writer, `WriteTx`
   appends, `insert_event_on`) keeps the chain. `Store::insert_events_linked`
   returns `EventLink { seq, prev }`, and `BroadcastEvent::Public` carries it.
   SQLite returns `prev = None`.
2. Event seqs are not contiguous (all tables share `row_seq`), but they are
   in commit order. When a receiver sees an event with `prev = P`, every
   event up to `P` is already committed. So one log read always fills a gap.
3. **The sequencer.** One per tenant bus. It keeps a cursor (the last
   durable seq it placed) and a FIFO queue per origin. It places a durable
   event when its `prev` is at or below the cursor, and drops one whose
   `seq` is at or below the cursor (a duplicate). A transient event, a
   local-only lane or a fence waits only behind a durable event of its own
   origin. So durable events reach the ring in seq order, and each
   publisher keeps its order.
4. **Gap repair.** A durable event whose `prev` is above the cursor waits
   `GAP_GRACE` (50 ms). Then the driver reads `events_after(cursor)` in pages
   of 500 on the primary, up to the highest seq a waiting entry needs. It
   places a waiting envelope from memory (full payload) and the rest from
   the log. The repair starts immediately when more than 4096 envelopes
   wait, or when a reference (see Envelope, item 3) is at the head of its
   queue. Past 10 000 rows the driver places a `Lost` marker and moves the
   cursor to the log's head (this process's own waiting events are placed
   from memory after the marker).
5. **Local publish.** `publish()` never waits. When no earlier local
   envelope waits, it places the envelope immediately, as before. When a
   remote durable event is missing, this process's durable event waits, and
   its later envelopes and fences queue behind it. `GAP_GRACE` is the delay
   before the repair starts. Usually the wait is `GAP_GRACE` plus the log
   reads, but it has no upper bound: a failed log read is retried without a
   limit, and the publish barrier (item 6) waits for a stalled local writer.
   "Placed" in the `EventFabric` contract means "in the fabric's total
   order".
6. **The publish barrier.** Before the driver applies a log page, it waits
   until the domain writes that held the tenant's writer slot have handed
   off their events, and every bus-writer batch that started before the
   read returned has published (`EventFabric::commit_ticket`). So a log
   copy is placed only for another process's event; this process's own
   events are always placed from memory, with local origin. A wait over
   1 s logs one WARN, and the wait continues: the driver never skips the
   barrier.
7. **Tail checks and polls.** A durable event whose envelope never arrives
   and that no later envelope names would wait forever. So the driver reads
   the log's head on a timer: every 5 s while connected, every 500 ms while
   disconnected, and after a reconnect or a slow-consumer drop immediately,
   then twice 500 ms apart. Each read places only events up to the head the previous read saw,
   so an envelope still on its way wins over the log copy. While
   connected, a lost last event arrives within about 10 s; while
   disconnected, within about 1 s. These times apply only when the log
   reads succeed and this process's writers have settled.
8. **Lost markers.** The sequencer places one local-only
   `BroadcastEvent::Lost` for an `oseq` gap, a transient envelope whose
   body does not decode, a
   reconnect, a slow-consumer drop, a reference whose row is gone, or a
   repair past the cap. `delivery_task` turns it into `Delivery::Lagged`,
   and clients that opted in get `events.lost`
   ([event-stream-recovery.md](./protocol/event-stream-recovery.md)).
   Markers are not merged. A reconnect or a lag resets each origin's `oseq`
   baseline. A `local_origin_only` subscriber skips `Lost` and remote
   envelopes.
9. **Echo.** The connection is `no_echo`, and the receiver drops envelopes
   from this process's origins (header check before decode). Two buses of
   one tenant in one process (a replica that claimed its tenant, beside the
   new owner) hand envelopes to each other in process.
10. **Tenant check.** The receiver drops an envelope whose `tenant` field
    differs from its subscription, with an ERROR log.
11. **Start.** Subscribe first (NATS buffers), wait until the server has
    the subscription, then set the cursor to `max_event_seq()`. Buffered
    durable envelopes at or below it are duplicates. The wait is a server
    round trip on the same connection. A flush only writes the socket, the
    client has no ping, and `no_echo` keeps the connection's own messages
    away. So the bus requests a reply on a new subject that nobody serves
    (`intentd.ev.v1.q_<id>`, reply on `intentd.ev.v1.r_<id>`), and the server
    itself answers "no responders". The server handles one connection's
    commands in order, so the answer comes after the subscribe. The bus
    waits 2 s for it (see Failure modes).

**Owner-side consumers** ([intentd#4357](https://github.com/intent-hq/intentd/pull/4357)).
Most consumers want remote events: the agent-locks loop, the
execution-context loop, persisted event subscriptions, the push publisher,
the watch registry, repository read retirements and client subscriptions.
The git status refresher sets the internal
`SubscriptionFilter.local_origin_only`: the origin process already refreshed
for a remote `file:*` event. Persisted event subscriptions pin
`delivered_seq` on `Delivery::Lagged` (`Subscription::recv_batch_or_lag`), so
the next start's catch-up job replays from it.

**Router spreading mode.** `INTENTD_ROUTER_MODE=spread` on `intentd-router`
spreads a tenant's `/ws` upgrades over its holder and forwarding replicas
([intentd#4542](https://github.com/intent-hq/intentd/pull/4542),
[#4556](https://github.com/intent-hq/intentd/pull/4556)). The default,
`holder-sticky`, keeps the phase 1 code path; an unknown value fails router
startup.

| Variable | Binary | Default | Purpose |
|---|---|---|---|
| `INTENTD_ROUTER_MODE` | router | `holder-sticky` | `holder-sticky` or `spread` |

Each `intentd-server` now also records in its `server_process` row:

- `nats_healthy` (`NOT NULL DEFAULT true`): written on every 10 s heartbeat and
  at once on each NATS connect or disconnect; `true` when NATS is not
  configured.
- `forwarding` (`NOT NULL DEFAULT false`): whether the process runs with
  `INTENTD_SERVER_FORWARDING=1`. The default fails safe: a row written by older
  code is never a spread target.

In spread mode:

1. **Candidates.** A `/ws` upgrade may go to the tenant's live holder or to any
   live, protocol-compatible process whose row has `forwarding = true` and
   `nats_healthy = true`. An expired row is never a candidate, whatever its
   last `nats_healthy`. The router reads the process directory on its 1 s poll
   (and on an upgrade when the snapshot is older than 2 s).
2. **Selection.** Least connections, using the router's own per-instance
   counts (including picks still dialling), with a random tie-break.
3. **Refused dial.** If a replica answers `421`, speaks an incompatible
   protocol, or cannot be reached, the router puts `(tenant, instance)` in a
   5 s negative cache and retries once on the next candidate. A refusing
   holder is never negative-cached: the router looks the holder up again and
   retries around the new one. With no candidate left it answers `503
   Retry-After: 1`.
4. **`/invite` and `/tunnel` stay holder-sticky.** They always go to the tenant
   holder and close with `1001` (`"tenant holder changed"`) when it changes.
   Spread `/ws` connections stay open across a clean hand-off: replicas
   re-resolve the holder on their next forwarded call.
5. **Holder loses NATS.** The tenant falls back to holder-sticky: only the
   holder takes new upgrades. The holder is never drained or made ineligible,
   since it serves its own clients without NATS. A cluster-wide NATS outage is
   the same case for every tenant, so no tenant is blackholed.
6. **Drains.** A replica stops getting new upgrades as soon as the router sees
   it NATS-unhealthy. Its connections close with `1001` (`"replica degraded"`)
   once it, or the tenant holder, has been NATS-unhealthy continuously for the
   5 s grace (`RouterConfig::nats_unhealthy_grace`, not an env var), or once it
   stops forwarding. They close with `"server process gone"` when its row
   expires or it re-registers at another address. A blip shorter than the grace
   closes nothing.

**Readiness.** The router's own `GET /ready` and `GET /health` are unchanged.
On `intentd-server`, `GET /health` reports `"nats": "not_used" | "connected" |
"disconnected"`, and `GET /ready` returns `503 {"status":"degraded","nats":
"disconnected"}` only while all three hold: the process holds no tenant lease,
its NATS link has been down for 5 s, and another live process reports NATS
healthy (checked with a 1 s timeout; a slow check keeps the process ready).
A holder, a process without NATS, and every process during a cluster-wide NATS
outage stay ready.

**Failure modes.**

| Cause | Effect | Recovery |
|---|---|---|
| NATS drops a message (network, slow consumer) | Durable: a chain gap. Transient: an `oseq` gap | Durable: log repair after `GAP_GRACE`. Transient: `Lost` → `Delivery::Lagged` → `events.lost`. A slow consumer also gives one `Lost` and two fast polls |
| Publisher crashes after commit, before the NATS send | Receivers wait on `prev`; a last event has no later `prev` | Gap repair from the log; a tail check places a last event within two intervals |
| NATS down while running | No envelopes in or out; the publisher sends nothing while disconnected (`oseq` still spent) | Log poll every 500 ms; on reconnect one `Lost` and two fast polls. Local events reach local clients as before |
| NATS unreachable at start | Degraded start after a 2 s wait, WARN | As NATS down; the client keeps retrying |
| The server does not confirm a new bus's subscription in 2 s (a slow server, or another client subscribed to all of `intentd.ev.v1.>` takes the request) | The bus starts after the wait, WARN. It can miss the envelopes sent before the server has the subscription | Durable: a tail check places them within two intervals. Transient: lost, with no `Lost` marker |
| An envelope arrives after its log copy | Duplicate | `seq` at or below the cursor: dropped |
| More than 4096 envelopes wait | Memory growth | Immediate repair from the log |
| A gap over 10 000 events | Long repair | `Lost`, cursor jumps to the log's head; this process's waiting events are kept |
| Envelope over the payload limit | Cannot send | Durable: sent as a reference; the receiver reads the row (tool-call payload cut to 16 KiB). Transient: skipped; `oseq` gap → `Lost` |
| Outbound queue full (8192) | Envelope not sent, WARN | `oseq` gap at receivers, as a dropped message |
| Log read fails during repair | Gap stays open | Retry with backoff from 100 ms to 5 s, WARN; envelopes wait |
| Undecodable envelope (bad data, another version) | Bad head: dropped, WARN. Bad body: the event is not in the envelope | Bad head: its origin's next `oseq` shows the gap → `Lost`. Bad body: a durable event is read from the log; a transient one gives `Lost`. The versioned subject keeps `v1` and a later version apart |
| Envelope for another tenant on a subject | Cross-tenant leak risk | `tenant` field check drops it, ERROR log |
| A waiting reference's row is gone (retention) | The event cannot be placed | `Lost` |
| A remote durable event is missing when this process publishes | This process's later envelopes and fences wait | Repair starts after `GAP_GRACE`. No upper bound: the wait lasts while log reads fail (retried with backoff) or a local writer stalls (publish barrier) |
| Own writer still publishing during a repair read | A log copy could overtake the local event | Publish barrier: the driver waits for the writer slot and commit tickets |

**Known limits.**

1. The `Monitor` and `HistoryChanged` lanes stay local. A client on another
   process does not get these signals. Carrying them across processes is
   planned and not built.
2. A lagged persisted event subscription does not catch up live. It pins
   `delivered_seq`, and the catch-up job replays the gap at the next start
   or takeover.
3. The fabric does not move the bus writer's event appends into the
   request's own write: that is separate work, not built. The bus writer
   still appends after the domain write commits, as before (see the
   `event_writer` gate in [Request-write scope](#request-write-scope)). The
   chain orders what the log holds; it does not change when an event is
   appended.
4. NATS credentials are fleet-wide: one NATS user (`INTENTD_NATS_CREDS`)
   for every orchestrator process. Give it publish and subscribe on
   `intentd.ev.v1.>`, subscribe on `intent.auth.revocations` and
   `intent.tenant.provisioned` (cloud accounts), and no credentials to
   clients. The router's and the account API's users are separate
   (`infra/server/terraform/README.md`, step 5). All processes
   already share Postgres access to all tenants, so per-tenant NATS limits
   add no isolation today. Per-shard subject limits are planned for when
   tenants are split across process pools.
5. NATS loss does not fail readiness. The process serves and polls the log.
   Phase 1 of the [tenant router](#tenant-router-phase-1) keeps this behavior
   (all clients of a tenant sit on the single lease holder, so failing
   readiness on a global NATS outage would drop every client with no
   replacement).
6. The fence stays an in-process barrier: it does not wait for other
   processes' events that have not arrived. They come later as live events.
7. Transient events lost during an outage are not replayed. Clients get
   `events.lost` and recover from the durable log.
8. Do not subscribe another client to all of `intentd.ev.v1.>` (for
   example to debug): it takes the confirmation requests, and each tenant
   bus then starts 2 s late with a WARN. Subscribe to one tenant's subject.
9. The start confirmation covers the server this process is connected to.
   In a NATS cluster the other servers learn the subscription a moment
   later, so a new bus can still miss an envelope published through
   another server in that moment (durable events: tail check).

**Tests.** The sequencer is tested as a state machine with a paused clock
and a log in memory (`sequencer_tests.rs`, `sequenced_tests.rs`). The NATS
tests (`bus/nats/tests.rs`) run a real `nats-server` through
`intentd-test-support::nats` (`NatsServer`, `FaultProxy`). They skip without
the binary unless `INTENTD_REQUIRE_NATS=1`, which CI sets.
`intentd-server/tests/nats_fabric.rs` runs two `EventBus::with_nats`
buses on one Postgres and one NATS.
`intentd-server/tests/replica_two_process_e2e/nats_events.rs` runs two
orchestrator binaries on one Postgres and one NATS: each client sees every
event once, in log order, a NATS cut loses and repeats no durable event, and
neither log has a process-local gate line for `event_fanout`.

### Tenant router (phase 1)

**Status:** on intentd `main` ([intentd#4485](https://github.com/intent-hq/intentd/pull/4485),
[#4486](https://github.com/intent-hq/intentd/pull/4486),
[#4492](https://github.com/intent-hq/intentd/pull/4492),
[#4497](https://github.com/intent-hq/intentd/pull/4497)). Server-only:
`intentd-router` lives in its own workspace crate (`crates/intentd-router`,
`required-features = ["postgres"]`, `publish = false`, `dist = false`), built
alongside `intentd-server` and never linked into the desktop `intentd` binary
(enforced by `cargo tree -p intentd` in tests).

**Architecture decisions.**

1. **Per-resource lease holders are the target.** Making replicas serve more
   methods locally is a nice-to-have; the horizontal-scaling path is spreading
   connections across `intentd-server` processes and forwarding owner-required
   work to the holder of the bound resource (phase 2 below).
2. **Phase 1 is holder-sticky.** Clients connect to one stable address per
   tenant (`<tenant>.<domain>:<port>`). `intentd-router` terminates TLS,
   selects the tenant, looks up the tenant's live lease holder in Postgres, and
   proxies raw WebSocket frames for `/ws`, `/tunnel`, and `/invite` to that
   `intentd-server` over an internal mTLS hop. It does not parse JSON-RPC
   frames and holds no tenant client credentials.
3. **Public endpoints and `/node/*`.** The public listener serves `/ws`,
   `/tunnel`, `/invite`, `GET /health`, and `GET /ready`. Every other path —
   including `/node/*` (`intentd-server` dials outbound to execution machines;
   machines never dial into the router) — returns `404 Not Found`. `GET /ready`
   returns `200` when Postgres responds to `ping_pool` (within 2 s) and the
   router is not draining, and `503` otherwise; NATS loss never fails `/ready`
   in phase 1. The standalone `intentd-router` binary connects to NATS only
   for cloud revocations ([Cloud accounts and cloud tenants](#cloud-accounts-and-cloud-tenants))
   and always reports `"nats": "not_used"` in `GET /health` (`"connected"` and
   `"disconnected"` are emitted only when a library caller explicitly reports
   NATS status via `RouterHandle::set_nats_health`).
4. **No public wire protocol changes.** `/ws`, `/tunnel`, `/invite`, pairing and
   invite links, certificate pinning, and WebSocket close code `1001` are
   unchanged; no `docs/protocol/` or `cloudlands-fe` change is required for
   phase 1.

**Config.** `intentd-router` reads its configuration once at startup, calls
`prctl(PR_SET_DUMPABLE, 0)` on Linux, and clears `INTENTD_POSTGRES_URL` and
`INTENTD_SECRETS_KEY` from the process environment before spawning threads.
Internal mTLS is required unless `--insecure-internal` (CLI flag) or
`INTENTD_ROUTER_INSECURE_INTERNAL=1` is explicitly set.

| Variable | Binary | Default | Purpose |
|---|---|---|---|
| `INTENTD_POSTGRES_URL` | router, server | *(required)* | Postgres connection URL (`postgres://...`; pool size 16) |
| `INTENTD_SECRETS_KEYS_FILE` + `INTENTD_SECRETS_ACTIVE_KEY` (or `INTENTD_SECRETS_KEY` + `INTENTD_SECRETS_KEY_ID`) | router, server | *(required)* | Keyring for sealing/unsealing `tenant_tls_cert` private keys (keys file must be mode `0600` on Unix) |
| `INTENTD_ROUTER_BIND` | router | `127.0.0.1` | Comma-separated public listener bind addresses |
| `INTENTD_ROUTER_PORT` | router | `5191` | Public listener port |
| `INTENTD_ROUTER_PUBLIC_DOMAIN` | router | *(unset)* | Public router domain (`<tenant>.<domain>`); unset in single-tenant dev mode |
| `INTENTD_ROUTER_PUBLIC_HOSTS` | router | *(empty)* | Comma-separated extra bare public hostnames routed to `INTENTD_ROUTER_DEFAULT_TENANT` |
| `INTENTD_ROUTER_DEFAULT_TENANT` | router | *(unset)* | Tenant selected on bare IP, `localhost`, bare domain, or `INTENTD_ROUTER_PUBLIC_HOSTS` |
| `INTENTD_ROUTER_TLS_DIR` | router | *(unset)* | Directory holding `ws-cert.pem` / `ws-key.pem` for single-tenant dev mode when `INTENTD_ROUTER_PUBLIC_DOMAIN` is unset |
| `INTENTD_ROUTER_INTERNAL_CERT` | router | *(required unless insecure-internal)* | PEM client certificate for the internal router → server mTLS hop; must carry the URI SAN `urn:intent:peer:router` |
| `INTENTD_ROUTER_INTERNAL_KEY` | router | *(required unless insecure-internal)* | PEM client private key for the internal mTLS hop |
| `INTENTD_ROUTER_INTERNAL_CA` | router | *(required unless insecure-internal)* | PEM cluster CA certificate used to verify `intentd-server` |
| `INTENTD_ROUTER_INTERNAL_SERVER_NAME` | router | *(host part of `internal_addr`)* | Optional TLS SNI override when verifying `intentd-server`'s internal certificate |
| `INTENTD_ROUTER_INSECURE` | router | `0` | Dev/test only: `1`/`true` accepts plain `ws://` on the public listener (loopback bind only) |
| `INTENTD_ROUTER_INSECURE_INTERNAL` (or `--insecure-internal`) | router | `0` | Dev/test only: `1`/`true` uses plain TCP on the internal hop (loopback bind and loopback `internal_addr` only) |
| `INTENTD_SERVER_INTERNAL_ADDR` | server | *(unset)* | Dialable `host:port` (or `[ipv6]:port`, non-zero port) advertised in `server_process`; unset skips registration |
| `INTENTD_SERVER_PUBLIC_DOMAIN` | server | *(unset)* | Public router domain (`<tenant>.<domain>`) for tenant selection, origin allow-list, and pairing/invite links |
| `INTENTD_SERVER_PUBLIC_PORT` | server | *(bound WSS port)* | Public router port advertised in pairing info and invite links |
| `INTENTD_SERVER_DEFAULT_TENANT` | server | `default` when `INTENTD_POSTGRES_TENANTS` is unset, else *(unset)* | Fallback tenant on bare IP / `localhost` / bare domain requests to the server's public listener |
| `INTENTD_SERVER_INTERNAL_BIND` | server | `127.0.0.1` | Comma-separated bind addresses for the internal router mTLS listener |
| `INTENTD_SERVER_INTERNAL_PORT` | server | *(unset)* | Port for the internal mTLS listener (`0` for ephemeral); setting any internal mTLS var requires port, cert, key, and CA |
| `INTENTD_SERVER_INTERNAL_CERT` | server | *(unset)* | PEM server certificate for the internal mTLS listener |
| `INTENTD_SERVER_INTERNAL_KEY` | server | *(unset)* | PEM server private key for the internal mTLS listener |
| `INTENTD_SERVER_INTERNAL_CA` | server | *(unset)* | PEM cluster CA certificate verifying `intentd-router` client certificates (and server peers unless `INTENTD_SERVER_PEER_CA` is set; see phase 2) |

**Dev-only insecure flags and loopback limits.** Both `INTENTD_ROUTER_INSECURE=1`
(plain public WS) and `--insecure-internal` / `INTENTD_ROUTER_INSECURE_INTERNAL=1`
(plain internal hop) are rejected at startup if any `INTENTD_ROUTER_BIND`
address is non-loopback (`RouterConfig::validate`). In addition,
`--insecure-internal` refuses to dial any `server_process.internal_addr` whose
host is not loopback (`localhost`, `127.0.0.1`, `::1`). On `intentd-server`,
`INTENTD_SERVER_INSECURE=1` disables TLS and bearer auth on the public listener
for local development only, matching `intentd serve --insecure`.

**Tenant selection and internal hop.**

1. **Public listener (router and server):** tenant selection uses the hostname
   (`<tenant>.<domain>`), not a URL path prefix, because `cloudlands-fe`
   hardcodes `/ws`, `/invite`, and `/tunnel` and `intent://pair` /
   `intent://invite` carry `host=` and `port=` without a path. Both TLS SNI and
   the HTTP `Host` header (stripped of `:port`) are inspected: if both are
   present and disagree, the listener returns `421 Misdirected Request`. Invalid
   hostnames or tenants absent from Postgres (`tenant_exists`, cached in memory
   on the router) return `404 Not Found`. Bare IP, `localhost`, the bare
   configured domain, and `PUBLIC_HOSTS` select `DEFAULT_TENANT` when set.
2. **Internal mTLS hop (`router → intentd-server`):** the router sets
   `X-Intent-Tenant`, `X-Forwarded-For` (client peer IP), and
   `X-Intent-Router-Protocol: 1` from its own state (never forwarded from client
   headers), and forwards `Origin`, `Authorization`, `Sec-WebSocket-Protocol`,
   `Cookie`, and binding headers. `intentd-server` honors `X-Intent-Tenant` and
   `X-Forwarded-For` **only** on its authenticated mTLS internal listener
   (`HopKind::RouterMtls`), never on its public listener (where those headers
   are ignored). The server rejects a missing or mismatched
   `X-Intent-Router-Protocol` with `426 Upgrade Required` and an unmounted
   tenant with `421 Misdirected Request`.
3. **Pairing and invite links:** `pairing.getInfo`, `pairing.getSelfInfo`,
   `server.pairingInfo`, `workspace.invite.create`, and `host.invite.create`
   advertise `<tenant>.<domain>`, `INTENTD_SERVER_PUBLIC_PORT` (or the bound
   WSS port), and the tenant's router certificate fingerprint from
   `tenant_tls_cert`.

**Per-tenant TLS certificate.** (Cloud hosts use one public wildcard certificate instead; see [Cloud accounts and cloud tenants](#cloud-accounts-and-cloud-tenants).) `cloudlands-fe` pins the server's SHA-256
certificate fingerprint (`rejectUnauthorized: false`) and keys saved connections
and guest sessions by fingerprint. One shared router certificate would cause
pairing a second tenant on the same router to overwrite the first tenant's saved
connection, and a rotating CA certificate would trigger certificate-mismatch
prompts. Instead, each tenant gets one self-signed EC P-256 certificate (SAN
`[<tenant>.<domain>]`, or `[<tenant>]` without a domain) stored in the
`tenant_tls_cert` table with its private key sealed by `SecretKeyring`
(insert-if-absent + re-read so concurrent routers or servers never mint
different fingerprints). `intentd-router` therefore holds the `SecretKeyring` to
unseal tenant TLS private keys (it still holds no tenant client credentials).
Incoming TLS handshakes resolve certificates asynchronously per `ClientHello`
via `tokio_rustls::LazyConfigAcceptor` (`TenantCertManager`) and cache them in
memory; unknown or invalid SNI names receive an ephemeral fallback certificate
without writing to Postgres so the router can complete TLS and return `404` or
`421` (and serve `/health` and `/ready` over HTTPS).

**Holder discovery and startup compatibility.**

1. **`server_process` table:** cluster-scoped table (no `tenant_id`, allowlisted
   for Neki's default shard group) recording `instance_id`, `internal_addr`,
   `router_protocol_version`, `build_commit`, `started_at`, and `expires_at`.
   Each `intentd-server` with `INTENTD_SERVER_INTERNAL_ADDR` registers at start
   (advancing `started_at` strictly monotonically on `instance_id` conflict so a
   superseded process cannot renew or delete its successor), renews every 10 s
   with a 30 s DB-clock TTL (`PROCESS_HEARTBEAT_INTERVAL` /
   `PROCESS_HEARTBEAT_TTL`), and deletes its row on clean shutdown (1 s budget).
2. **Two-step lookup (no cross-shard JOIN for Neki):** `HolderResolver` queries
   (1) the tenant shard for the live tenant lease holder (`instance_id`), then
   (2) the default shard group for `server_process WHERE instance_id = $1 AND
   expires_at > clock_timestamp()`. Results are cached for 2 s
   (`DEFAULT_ROUTE_CACHE_TTL`). If an upstream server answers `421 Misdirected
   Request`, the router invalidates the cached route and retries once if a
   different live `(instance_id, internal_addr)` exists.
3. **Startup compatibility:** before binding listeners, `intentd-router` runs
   `check_schema` and `incompatible_server_processes` — schema checksum
   mismatches or any live `server_process` row with a different
   `router_protocol_version` fail startup loudly. Differing `build_commit`
   values with matching `router_protocol_version` log a `WARN` and continue
   routing (safe rolling deploys).

**Takeover behavior and timings.** A background poller checks active tenants
every 1 s (`DEFAULT_HOLDER_POLL_INTERVAL`), polling **only** tenants with live
proxied connections. When a tenant's live `(instance_id, internal_addr)` changes
or disappears, or when the upstream TCP socket drops, the router invalidates the
cached route and closes proxied client WebSockets with `1001 Going Away`
(`"tenant holder changed"`). During a no-holder gap (or while draining / on
protocol mismatch), the router refuses new upgrades with `HTTP 503 Service
Unavailable` and `Retry-After: 1` (`Retry-After: 2` when Postgres is unreachable
with no stale cache). Clients reconnect automatically and recover missed durable
events via `events.lost` / `events_after`:

- **Clean hand-off (`INTENTD_SERVER_HANDOFF=1`):** ~2–5 s (old owner drains,
  closes with `1001`, releases lease; standby claims within 1 s; router closes
  any remaining sockets with `1001`; client reconnects).
- **Holder crash (`SIGKILL` / host loss):** ~32–35 s (bounded by 30 s
  `LEASE_TTL` + 1 s standby claim poll + client retry).
- **Router restart (`SIGTERM`):** ~1–3 s (`Router::stop` marks `/ready` `503`,
  stops accepting, sends `1001` `"router shutting down"`, and drains in-flight
  connection tasks up to 3 s).

**Failure modes.**

| Failure mode | Detection | Router action | Client experience | Recovery bound |
|---|---|---|---|---|
| **Holder crash** (`SIGKILL`, OOM, host loss) | Upstream TCP EOF/RST, relay send timeout (10 s), or 1 s holder poll sees lease/`server_process` expiry | Invalidate route; close tenant's proxied sockets with `1001`; answer `503 Retry-After: 1` until a new holder registers | Auto-reconnects; replays missed durable events via `events.lost` | `LEASE_TTL` (30 s) + 1 s poll + client retry (~32–35 s) |
| **Clean hand-off** (`SIGTERM` with `INTENTD_SERVER_HANDOFF=1`) | Upstream closes with `1001` or returns `421`; 1 s poll sees new `(instance_id, internal_addr)` | Close remaining proxied sockets for that tenant with `1001`; retry once on `421`; route new upgrades to new holder | Auto-reconnects; zero lost durable events | ~2–5 s |
| **Router restart** (rolling deploy or crash) | `SIGTERM` or process death | On `SIGTERM`: `/ready` → `503`, stop accepting, send `1001` `"router shutting down"`, drain up to 3 s. On crash: TCP reset. | Auto-reconnects to surviving/restarted router replica; same pinned cert | ~1–3 s |
| **Postgres slow or briefly down** | Pool/query error (`StoreUnavailable`) or `/ready` 2 s `ping_pool` timeout | Keep existing proxied connections open; serve new upgrades from stale cached route if holder TCP is healthy, else `503 Retry-After: 2`; `/ready` → `503` | Live sessions stay up; new connects retry cleanly | Immediate once Postgres responds |
| **NATS down** | `intentd-server` NATS client disconnects (standalone `intentd-router` uses NATS only for cloud revocations, which fall back to the 30 s catch-up; library callers may supply `NatsHealth::Disconnected` via `RouterHandle::set_nats_health`) | Phase 1: no route change; `/ready` stays `200`. Standalone binary keeps reporting `"nats": "not_used"` in `/health` (`"disconnected"` only when set via `RouterHandle::set_nats_health`) | None in phase 1 (holder delivers locally) | Automatic NATS reconnect + Postgres tail catch-up |

**Known limits (phase 1).**

1. **Temporary desktop `503` copy during failover.** `cloudlands-fe` maps any
   `503` on WebSocket upgrade to `ConnectionLimitError` and retries after
   `Retry-After` seconds. `Retry-After: 1` keeps failover retries fast, but the
   desktop UI may briefly display "connection limit" wording during a no-holder
   gap until a follow-up frontend change separates failover `503` copy.
2. **Holder-sticky only.** Every client connection for a tenant lands on the
   single lease holder; replicas act as warm standbys until phase 2.
3. **Router holds the keyring.** Per-tenant SNI certs require `intentd-router`
   to hold `SecretKeyring` to unseal `tenant_tls_cert` private keys (it holds no
   client bearer credentials).
4. **In-flight RPCs on crash.** Requests in flight when a holder crashes fail on
   socket close; missed durable events replay on reconnect, transient events do
   not.

**Phase 2.** Forwarding from replicas to resource holders is described in
[Tenant router (phase 2): forwarding](#tenant-router-phase-2-forwarding).

**Tests.** `intentd-router/tests/router_e2e.rs` covers SNI/Host selection,
per-tenant certs, mTLS, `421`/`426`/`503`, `/health`/`/ready`, and desktop
dependency isolation (`cargo tree -p intentd`).
`intentd-server/tests/replica_two_process_e2e/router_takeover.rs`
([intentd#4497](https://github.com/intent-hq/intentd/pull/4497)) exercises real
`intentd-router` + `intentd-server` binaries across holder crash, clean
hand-off, durable event replay via `events.lost`, router restart, and two-tenant
isolation.

### Tenant router (phase 2): forwarding

**Status:** on intentd `main` behind `INTENTD_SERVER_FORWARDING` (off by default):
peer link and holder checks ([intentd#4503](https://github.com/intent-hq/intentd/pull/4503)),
unary forwarding ([#4505](https://github.com/intent-hq/intentd/pull/4505)),
resource resolver ([#4515](https://github.com/intent-hq/intentd/pull/4515)),
reverse calls ([#4517](https://github.com/intent-hq/intentd/pull/4517)),
channels and app sessions ([#4518](https://github.com/intent-hq/intentd/pull/4518)),
streams and `/tunnel` ([#4527](https://github.com/intent-hq/intentd/pull/4527)),
NATS health in `server_process` ([#4542](https://github.com/intent-hq/intentd/pull/4542)),
router spreading mode ([#4556](https://github.com/intent-hq/intentd/pull/4556)),
fixes from the end-to-end suite ([#4558](https://github.com/intent-hq/intentd/pull/4558),
[#4560](https://github.com/intent-hq/intentd/pull/4560),
[#4562](https://github.com/intent-hq/intentd/pull/4562),
[#4570](https://github.com/intent-hq/intentd/pull/4570)), and that suite
([#4571](https://github.com/intent-hq/intentd/pull/4571)).
Server-only: the code lives in `intentd-server` (`crates/intentd-server/src/forward/`)
and `intentd-router` (`crates/intentd-router/src/spread.rs`), never linked into
desktop `intentd`. The router stays holder-sticky unless `INTENTD_ROUTER_MODE=spread`
(below). No public wire protocol, `docs/protocol/`, or `cloudlands-fe` change.

With forwarding on, a replica (`INTENTD_SERVER_REPLICA=1`, tenant lease held
elsewhere) still serves the replica-safe methods locally (96 in
`intent-transport/tests/goldens/replica_methods.txt`: 78 `local`, 18
`local-unscoped`) and forwards the other **487** (`forward`: 479 unary, 5
channels, 3 streams) plus `/tunnel` to the resource holder. With forwarding off,
those methods keep the phase 1 refusal (`-32003`, `data.code: "owner-required"`).

```mermaid
flowchart LR
  C[Client] -->|WSS| RT[intentd-router]
  RT -->|RouterMtls| RH[intentd-server holder]
  RT -.->|RouterMtls spread mode| RP
  RP[intentd-server replica] -->|96 local methods| PG[(Postgres primary)]
  RP <-->|ServerPeerMtls internal forward and tunnel| RH
  RH --> PG
  RP <-->|events| N[(NATS)]
  RH <-->|events| N
```

**Internal peer link.** Forwarding reuses each server's internal mTLS port
(`INTENTD_SERVER_INTERNAL_*`, advertised as `server_process.internal_addr`).
Every client certificate on that port must carry exactly one role URI SAN;
a CA-signed certificate with neither role, or both, is refused at the TLS
handshake.

| Peer class (`HopKind`) | Leaf cert SAN | Verified by | Allowed paths |
|---|---|---|---|
| `RouterMtls` | `urn:intent:peer:router` | `INTENTD_SERVER_INTERNAL_CA` | `/ws`, `/tunnel`, `/invite`; `/internal/*` → `403` |
| `ServerPeerMtls` | `urn:intent:peer:server` | `INTENTD_SERVER_PEER_CA` if set, else `INTENTD_SERVER_INTERNAL_CA` | `/internal/forward`, `/internal/tunnel`; anything else → `403` |
| `Public` (public listener) | — | — | `/internal/*` → `404` |

`intentd-router` refuses to start if its `INTENTD_ROUTER_INTERNAL_CERT` lacks the
router SAN. A server dials peers with its own `INTENTD_SERVER_INTERNAL_CERT`, so
that certificate must carry the server SAN; the server does not check this at
startup, and a peer refuses an unlabelled one at the handshake. A peer upgrade
must send `X-Intent-Peer-Protocol: 1` (else `426`) and `X-Intent-Peer-Instance`
(missing → `400`; no live `server_process` row → `403`). With forwarding off,
`/internal/*` is not mounted and every hop kind gets `404`.

Each replica keeps one pooled WebSocket mux per peer `(instance_id,
internal_addr)` on `/internal/forward` (10 s ping, 20 s pong timeout, 1024-frame
outbound queue, frames up to 40 MiB + 64 KiB so a 40 MiB JSON-RPC message
fits). Each forwarded `/tunnel` gets its own `/internal/tunnel` connection, so
tunnel bytes never queue behind RPCs.

| Variable | Default | Purpose |
|---|---|---|
| `INTENTD_SERVER_FORWARDING` | `0` | `1`/`true` mounts `/internal/forward` and `/internal/tunnel`, forwards refused calls on replica mounts, and registers desktops in `desktop_connection`; requires internal mTLS (port, cert, key, CA) |
| `INTENTD_SERVER_FORWARD_MAX_INFLIGHT` | `256` | Per-replica cap on in-flight forwarded calls (positive integer); separate from the local `RpcLimiter` |
| `INTENTD_SERVER_PEER_CA` | *(unset)* | Optional dedicated CA for server peer certificates, so routers and servers can use separate CAs; also used to verify peers when dialing |
| `INTENTD_SERVER_PEER_SERVER_NAME` | *(host part of `internal_addr`)* | Optional TLS SNI override when dialing peer servers |

Fixed (not configurable): holder-gap grace 2 s (polled every 200 ms), resolver
cache 2 s (bounded to 4096 entries), per-channel queue 256 frames, peer-link
drain grace 2 s.

**Forward deadlines.** Each forwarded unary method has its own deadline for the
holder's reply, sent to the holder as `deadline_ms`:
`max(60 s, holder budget + 30 s)`, where the budget comes from the holder's own
timeout constants (or an approved cap for unbounded work) and, for calls routed
to a workspace's home machine, the home-routing waits. 411 methods keep the
60 s default; the longest are `host.exec` (1610 s), `providers.authFlow.start`
(690 s), and `git.pull` (650 s). Resolving, dialling, and queueing stay bounded
by 60 s. The golden `intent-transport/tests/goldens/replica_forward_deadlines.txt`
lists every method and fails CI if one is missing or shorter than its budget
plus margin.

When the client goes away (`Cancel` after the replica's deadline,
`ParentConnDropped`, the holder's own deadline, or peer-link loss), the holder
does what a direct disconnect does: read-only methods are dropped, and every
other method is detached and runs to completion. Channel, stream, and
app-session opens and reverse calls are still aborted.

**Caller trust.** The replica builds the forward envelope only from its own
connection state (tenant, authenticated caller, `client_id`, `device_name`,
`DesktopConnection`, client IP), never from client headers or JSON-RPC
`params`. The holder trusts none of it without a check:

1. **Credential and membership, on every call.** A principal caller is
   re-checked with `replica_credential_current(principal_id, token_hash,
   host_role)`, one indexed Postgres read (measured p50 ≈ 0.4 ms, p99 1.8–9.2 ms
   on local Postgres 16, [intentd#4505](https://github.com/intent-hq/intentd/pull/4505)).
   A legacy owner token is checked against the holder's token store and primary
   principal. A revoked credential, removed member, or changed host role returns
   `AuthRevoked`, and the replica closes the client WebSocket with `1008 Policy
   Violation`. Service handlers still apply their own workspace membership
   checks. Forwarded channels, streams, app sessions, and tunnels keep watching
   revocation, host-member changes, and token rotation while open.
2. **Desktop identity.** A forwarded `DesktopConnection` must name the same
   principal as the caller. A forwarded unary call also carries the
   connection's hello'd identity (`clientId`, name, capabilities, host) from the
   replica's reverse registry, never from `params`. The holder binds it on the
   call's reverse guard with the direct-hello rules, and only if the `clientId`
   is scoped to the re-verified caller and matches the envelope; otherwise the
   call runs un-hello'd. This is what lets a replica desktop host browser tabs
   and send `backends.report`. One deliberate difference: a non-administrator
   whose hello'd id predates a demotion must re-hello before hosting through a
   replica.
3. **`is_tcp` is always `true`** on forwarded calls, so local-only guards
   (`!is_tcp_connection()`) never pass across a hop.
4. **App and invite callers** are refused on `/internal/forward`; app sockets
   reach the holder only through a forwarded `app.session.attach`.
5. **Guest seats** are taken once, at the client's upgrade on the replica (the
   seats are already tenant-wide in Postgres).

**One hop.** A process never forwards an envelope it received from a peer. A
replica, a fenced ex-holder, or a process without the tenant answers
`NotHolder`, and only before any side effect: holdership is checked before and
after the credential read, and nothing after dispatch may return `NotHolder`.
The replica's single retry depends on this.

**Resource resolver.** Every forwarded method maps statically to a resource
class (`intent-transport/src/replica_resource.rs`; golden
`tests/goldens/replica_resource_classes.txt` fails CI for an unmapped method).
The replica resolves the holder from Postgres (lease row on the tenant shard,
then `server_process` on the default shard, like the router):

| Class | Methods | Key | Holder |
|---|---:|---|---|
| `tenant` | 204 | — | Tenant lease holder |
| `machine-link` | 143 | `machineId` / `nodeId` (6), `workspaceId` / `targetWorkspaceId` (96), unscoped (41) | Live `machine-link` lease holder for the machine; a workspace key first reads `workspace_home.node_id`. Falls back to the tenant holder when there is no live link lease, its `server_process` row is dead, the lease is held by the caller itself, the workspace is unplaced, or the method is unscoped |
| `agent-runtime` | 68 | `agentId`, `sessionId`, `workspaceId`, or unscoped | Tenant holder (reserved slot for a per-agent lease) |
| `connection-affine` | 49 | — | Tenant holder |
| `script` | 16 | `scriptId`, `monitorId`, `workspaceId` | Tenant holder (reserved slot) |
| `terminal` | 7 | `terminalId`, `workspaceId` | Tenant holder (reserved slot) |

The machine-link holder can differ from the tenant holder only briefly, while a
crashed holder's link lease (30 s TTL) outlives its tenant lease. If the
resolved holder answers `NotHolder`, the replica re-resolves without the cache,
excludes that instance, and retries once within the 2 s grace window.
`/internal/tunnel` always goes to the tenant holder.

**Error contract.** Forwarding failures use `-32603` with a typed `data.code`,
never `-32003`, which `cloudlands-fe` treats as a permanent permission denial.

| Failure | Client sees |
|---|---|
| No live holder after the 2 s grace window, or `NotHolder` twice | `-32603`, `data: { code: "holder-unavailable", retryable: true }` |
| Holder lost after the call was sent (peer link drop, post-dispatch fence, or a clean hand-off's drain cutting off the call) | `-32603`, `data: { code: "holder-changed", retryable: false, outcome: "unknown" }`; never retried, since a write may have committed |
| 60 s passes before the call was sent | `-32603`, `data: { code: "forward-timeout", retryable: true }` |
| The method's forward deadline passes after the call was sent | `-32603`, `data: { code: "forward-timeout", retryable: false, outcome: "unknown" }`; the replica sends `Cancel`, and a non-read-only call keeps running on the holder |
| Replica's forward cap full | `-32011 Server overloaded`, `data: { code: "server-overloaded", retryable: true }`; local methods on the same socket keep working |
| Holder returns any JSON-RPC result or error (including its own `-32011`, `-32010`) | Passed through unchanged |
| Credential revoked or member removed | WebSocket close `1008` |

**Channels, streams, and `/tunnel`.** Each forwarded channel, stream, and app
session is keyed on the peer link by `(tenant_id, parent_conn_id, stream_id)`,
so a shared link never leaks frames across tenants or connections. When the
client WebSocket closes, the replica sends `ParentConnDropped`, and the holder
ends that connection's channels, streams, app sessions, and connection-scoped
state, as it would for a direct socket.

| Shape | Holder loss | Other behavior |
|---|---|---|
| Channels: `agent.subscribe`, `agent.workers.subscribe`, `chat.subscribe`, `workspace.subscribe` | Client WebSocket closed with `1001` (`"holder changed"`); the desktop reconnects and re-subscribes | `agent.workers` subscription cap enforced on the replica. A client that fills its 256-frame queue is closed with `1001` without blocking the peer link |
| `app.session.attach` (first frame on an app socket) | App WebSocket closed with `1001` | Socket switches to forwarded-app mode: every later frame goes to the holder. Sessions from `app.session.open` end when the parent connection drops |
| Streams: `host.execStream`, `terminal.create` | Synthetic exit event (`host:exec:exit` with `ok: false`, or `terminal:exit` with `exitCode: null`; both `exitReason: "holder-changed"`); the main WebSocket stays open | The holder subscribes before dispatch so early output is not lost. Follow-up calls (`host.execStream.{write,cancel}`, `terminal.{write,resize,kill,readOutput,getBuffer}`) are pinned to the holder that opened the stream |
| Stream: `remoteLinkTraffic.start` | One synthetic `remoteLinkTraffic:records` shaped like a `stop` (`records: []`, `capture.active: false`), unless a real stop was already relayed; the main WebSocket stays open | `remoteLinkTraffic.{stop,snapshot}` pinned to the same holder |
| `/tunnel` | Client `/tunnel` closed with `1001`; the desktop reconnects it on the next local connection | Replica checks bearer, `Origin`, guest `?workspaceId=` preview, and guest caps; the holder re-checks the caller and preview access. Revocation closes with `1008` |

Stream events go only to the originating connection's matching
`events.subscribe` entries, never onto the replica's tenant event bus.

**Hand-off drain.** A stopping `intentd-server` drains its peer links last,
after every tenant has stopped (2 s grace). Each link answers new opening
envelopes (unary, channel, stream, app-session opens, reverse calls) with
`NotHolder` without dispatching them, keeps writing replies to calls it already
dispatched, then stops reading and sends one `Goaway { may_have_run }` naming
every call it read but did not answer (including calls the replica abandoned
with `Cancel` or `ParentConnDropped`, which may still run). The link is
ordered, so the replica can tell the two cases apart:

- a pending call named in `may_have_run` stays `holder-changed` with
  `outcome: "unknown"` and is never retried;
- a pending call not named was never read, so the replica treats it as
  `NotHolder` and retries it once on the re-resolved holder (an unnamed reverse
  call may try another desktop).

A call registered after the `Goaway` is refused before send and takes the same
retry. Links that end any other way (crash, heartbeat loss, a fence that
overruns its budget and exits with `FENCE_OVERRAN_EXIT`) still fail every
pending call as `holder-changed`. `Goaway` is an additive peer frame with no
peer protocol bump: an older replica cannot parse it and drops the link, as it
did before.

**Reverse calls to desktops.** An agent on the holder can reach a desktop
connected to another process for `browser.exec`, `desktop.control`,
`host.openExternal`, and `backends.relayCall`. Each process with forwarding on
records its hello'd desktops in the tenant table `desktop_connection` (keyed by
`(tenant_id, connection_epoch)`, tagged with its `instance_id`; 30 s TTL,
batched renewal every 10 s, deleted on close; a process renews and deletes only
its own rows). The holder tries local connections first, then live remote rows
(cache refreshed every 2 s), and sends `ReverseCall` over the peer link. The
receiving process checks the exact `(connection_epoch, client_id)` socket is
still live, and checks authority against that socket's own authenticated
channel, not the row: non-admin members never receive `desktop.control`,
`host.openExternal`, `backends.relayCall`, or unscoped `browser.exec`. A gone
target returns `ReverseTargetGone` and the holder tries the next candidate; a
call already sent is never retried on another desktop. Presence and candidate
views (`browser.listTabs`, desktop-control candidates) merge local and remote
entries. Existing reverse-call timeouts are unchanged.

**Read-your-writes and ordering.** The holder commits a forwarded write before
it replies, so a later local read on the replica sees it. That holds only if
every `intentd-server` process reads the Postgres primary: while forwarding is
on, do not point any process at an asynchronous read replica. Durable events
from a forwarded write travel over NATS, separately from the reply, so a client
may see the event just before or just after the reply (as on a single process);
per-tenant `EventSeq` order and `events.lost` recovery are unchanged.

**Failure modes.**

| Failure | Detection | Action | Client experience |
|---|---|---|---|
| Holder crash mid-unary | Peer link EOF or 20 s heartbeat timeout | Fail in-flight calls on that link; evict link and cached route | `holder-changed` (`outcome: "unknown"`); next calls wait up to 2 s, then `holder-unavailable` until a new holder claims (~32 s after a crash, ~2–5 s on hand-off) |
| Clean hand-off | Pre-dispatch `NotHolder`, or `Goaway` from the draining holder | Re-resolve and retry once for calls the old holder never read | Transparent for unread calls; a call the holder had read gets `holder-changed` (`outcome: "unknown"`) |
| Holder crash mid-channel or app session | Peer link EOF or fence | Close the client WebSocket | `1001`, reconnect and re-subscribe |
| Holder crash mid-stream | Peer link EOF or fence | Synthetic exit or stop event, drop binding | Command or terminal ends with `exitReason: "holder-changed"`; a traffic capture gets a stop; connection stays up |
| Holder crash with `/tunnel` open | Peer link EOF or fence | Close client `/tunnel` | `1001`; tunnel reconnects lazily |
| Replica crash | Holder sees peer link EOF; router or client sees socket drop | Holder ends that replica's channels, streams, and app sessions; its `desktop_connection` rows expire within 30 s | Client reconnects |
| Desktop gone during reverse call | No live socket for the epoch on the receiving process | `ReverseTargetGone`; next candidate | Agent sees the existing offline error if none is left |
| Slow holder | Per-method forward deadline | `Cancel` to the holder; non-read-only work runs to completion | `forward-timeout` (`outcome: "unknown"`) |
| Replica forward cap full | Semaphore | Reject the call only | `-32011`; local reads continue |
| Slow channel client | 256-frame queue full | Drop channel, close client | `1001` |
| Replica loses NATS (spread mode) | `server_process.nats_healthy = false` | No new upgrades at once; drain after 5 s; that replica's `/ready` → `503` | `1001` `"replica degraded"`, reconnect to a healthy process |
| Holder or whole cluster loses NATS (spread mode) | Holder row `nats_healthy = false` | Tenant falls back to holder-sticky; replicas drained after 5 s; holder stays ready | `1001`, reconnect lands on the holder |
| Replica row expires or moves (spread mode) | 1 s directory poll | Close its connections | `1001` `"server process gone"` |

**Known limits.**

1. **Spreading is opt-in and `/ws` only.** The router default is still
   `holder-sticky`; `/invite` and `/tunnel` always land on the holder.
2. **`/invite` is not forwarded.** A replica still refuses `invite.*` on
   `/invite` with `-32003 owner-required`: the nonce table and redeem throttle
   are single-process.
3. **Late hand-off drain.** Peer links drain only after every tenant has
   stopped, so a call already dispatched when the tenant's own drain cuts it
   off still ends `holder-changed`; starting the link drain earlier could turn
   more of those into clean retries. During a rolling deploy an older replica
   logs one malformed-frame warning per drained link.
4. **Channel failover reconnects.** Holder loss closes the client WebSocket
   rather than re-binding the channel, because the four channels have no
   per-channel `lost` marker.
5. **Unknown outcomes are the caller's to resolve.** `holder-changed` and a
   post-send `forward-timeout` do not say whether a write committed.
6. **Per-call credential read.** Every forwarded call costs one indexed
   Postgres read on the holder; a NATS-invalidated cache is a possible later
   change.
7. **Per-agent, per-script, and per-terminal leases** do not exist yet; those
   classes resolve to the tenant holder.

**Tests** (`crates/intentd-server/tests/`, Postgres): `server_forwarding_mux.rs`
(peer classes, `404`/`403`/`426`/`400`, one hop, `NotHolder` before side
effects, `is_tcp` clamp), `server_forwarding_e2e.rs` (unary, error contract,
revocation, caller-injection immunity, credential-check benchmark),
`resource_resolver_e2e.rs`, `server_reverse_forwarding_e2e.rs`,
`server_forwarding_channels.rs`, and `server_forwarding_streams_tunnel.rs`.
Spreading: `crates/intentd-router/tests/router_spread_e2e.rs` (distribution,
single-replica and cluster-wide NATS loss, holder NATS loss, short blips,
non-forwarding and expired processes, `/invite` and `/tunnel` on the holder,
holder retry) and `crates/intentd-server/tests/tenant_selection.rs` `nats_loss_*` tests for server readiness.

**End-to-end results** ([intentd#4571](https://github.com/intent-hq/intentd/pull/4571),
`crates/intentd-server/tests/replica_two_process_e2e/phase2_spread.rs`): a real
`intentd-router` in spread mode, three `intentd-server` processes with
forwarding and mTLS, Postgres, and NATS behind one fault proxy per server.

| Case | Asserts |
|---|---|
| `p6_a` replica client full session | Unary calls with read-your-writes, a `workspace.subscribe` snapshot and live update, a `host.execStream`, tab hosting under the desktop's own hello'd id, and a reverse `browser.exec` from the holder answered through the replica |
| `p6_b` holder `SIGKILL` | In-flight call gets `holder-changed`/unknown and does not run again; channel client gets `1001` and resubscribes; a client on the surviving replica keeps its socket; events stay ordered with no gap; open stream gets a failed exit; a traffic capture gets exactly one stop |
| `p6_c` clean hand-off | In-flight call gets `holder-changed`/unknown and runs once; the surviving replica's socket stays open; no call started after the old holder's fence ends unknown |
| `p6_d` NATS loss | Single replica drained after the grace (`1001 "replica degraded"`); cluster-wide loss falls back to holder-sticky; both recover |
| `p6_e` `/invite` and `/tunnel` | Reach only the holder, close with `1001` at hand-off, and reach the new holder after |
| `p6_f` long call | A 66 s forwarded `host.exec` returns its own result and runs once |

Every case checks that the router presents the same tenant certificate
fingerprint. Stress: `p6_a`–`p6_e` 500/500 with `LOAD=1` and 500/500 with
`LOAD=1 STALL=1`; `p6_f` 10/10 each; the tightened `p6_c` 100/100 under each
after the hand-off drain. Six production mutants each turned a case red. The
suite also records that a promoted replica closes its own clients with `1001`,
that the router reports upstream `1001` closes as `"tenant holder changed"`,
and that the holder learns remote desktops on its 2 s cache refresh.

### Cloud accounts and cloud tenants

**Status:** on intentd `main`, not deployed and not live. Cloud tenants need
one thing that is **not built yet**, and they must not serve real users
until it exists:

1. **Repository checkouts off the server.** `workspace.create` with a
   `githubUrl` and no machine home still checks the repository out on the
   shared `intentd-server` host, and `file.*` / `git.*` read that checkout.
   Until it moves, the clone URL is vetted (https, no credentials, no
   private or metadata address) and redirects are off.

The client contract (sign-in, tokens, endpoints, error codes, tenant
connections) is [docs/protocol/cloud-accounts.md](./protocol/cloud-accounts.md).
This section covers the server side.

| Piece | intentd PRs | Main files |
|---|---|---|
| Token crate | [intentd#4584](https://github.com/intent-hq/intentd/pull/4584), [#4619](https://github.com/intent-hq/intentd/pull/4619) | `intent-cloud-auth/src/{claims,verify,cache,revocation,feed,client}.rs` |
| Account API (`intentd-accounts`) | [intentd#4585](https://github.com/intent-hq/intentd/pull/4585), [#4587](https://github.com/intent-hq/intentd/pull/4587), [#4590](https://github.com/intent-hq/intentd/pull/4590), [#4597](https://github.com/intent-hq/intentd/pull/4597), [#4601](https://github.com/intent-hq/intentd/pull/4601), [#4602](https://github.com/intent-hq/intentd/pull/4602), [#4611](https://github.com/intent-hq/intentd/pull/4611), [#4614](https://github.com/intent-hq/intentd/pull/4614), [#4618](https://github.com/intent-hq/intentd/pull/4618), [#4636](https://github.com/intent-hq/intentd/pull/4636), [#4642](https://github.com/intent-hq/intentd/pull/4642) | `intent-accounts/src/{http,service,store,orgs,invites,keys,revocations,internal,provisioning,env}.rs`, `intent-accounts/migrations/` |
| Tenant provisioning (store side) | [intentd#4616](https://github.com/intent-hq/intentd/pull/4616), [#4642](https://github.com/intent-hq/intentd/pull/4642) | `intent-store/src/postgres/` (`provision_tenant`, `PROVISIONER_GRANTS`) |
| Router cloud auth | [intentd#4621](https://github.com/intent-hq/intentd/pull/4621) | `intentd-router/src/cloud.rs`, `proxy.rs`, `config.rs`, `main.rs` |
| Server cloud caller | [intentd#4620](https://github.com/intent-hq/intentd/pull/4620), [#4623](https://github.com/intent-hq/intentd/pull/4623), [#4624](https://github.com/intent-hq/intentd/pull/4624) | `intentd-server/src/cloud_auth.rs`, `intent-services/src/{cloud_admission,cloud_membership_job}.rs`, `intent-core/src/cloud_session.rs`, `intent-transport/src/ws.rs` |
| Cloud-tenant hardening | [intentd#4594](https://github.com/intent-hq/intentd/pull/4594) | `intent-core/src/tenant_kind.rs`, `intent-transport/src/catalog.rs` (`CLOUD_TENANT_REFUSED_METHODS`), `tests/goldens/cloud_tenant_methods.txt`, `intent-services/tests/cloud_head_execution_lint.rs` |
| Images | [intentd#4598](https://github.com/intent-hq/intentd/pull/4598) | `packaging/server/Dockerfile`, `.github/workflows/server-images.yml` |

The desktop `intentd` binary links none of `intent-accounts`,
`intent-cloud-auth`, `intentd-router` or `intentd-server` (`cargo tree -p intentd`).

```mermaid
flowchart LR
  D[Desktop] -->|sign-in, tenant token| A[intentd-accounts]
  D -->|WSS, Bearer tenant token, wildcard cert| R[intentd-router]
  R -->|mTLS, Authorization passed through| S[intentd-server holder]
  S -->|verify token again, mirror member| T[(Tenant store)]
  A --> ADB[(Account database)]
  A -->|provision_tenant| T
  A -->|revocations, tenant provisioned| N[(NATS)]
  N --> R
  N --> S
  R -->|internal mTLS: keys, revocations| A
  S -->|internal mTLS: keys, revocations, members| A
```

**Architecture decisions.**

1. **The server verifies the token itself.** The router checks the token at
   the upgrade as an early filter and closes sockets on revocation, but
   `intentd-server` verifies the same JWT again. No identity header is
   trusted: the router strips every client `x-intent-*` header on a cloud
   upgrade and passes the token only as `Authorization: Bearer`.
2. **One verifier crate.** `intent-cloud-auth` holds the claims, the ES256
   verifier with a JWKS cache, the revocation set and the revocation feed.
   The account API, the router and the server all use it.
3. **Separate databases.** The account database (users, identities,
   sessions, orgs, tenants, memberships, signing keys, revocations, outbox) is
   its own Postgres database. Routers and servers never connect to it; they
   read keys, revocations and members from the account API's internal
   listener. The account API's only write to the tenant database is
   `provision_tenant`.
4. **Roles map onto host roles.** A tenant `admin` is a host member with
   `host_member.role = 'admin'`, which reads as `HostRole::Owner`, so every
   existing administrator gate works for several admins. A tenant `member`
   is `HostRole::Member`. An org owner or admin is `admin` on every tenant of
   the org.
5. **Token expiry closes nothing.** A tenant token is checked only at the
   upgrade. Revocation, not expiry, closes open sockets, with `1008`.

**Account API (`intentd-accounts`).** One binary with `serve` (default) and
`migrate` (applies `intent-accounts/migrations/` to the account database).
It serves the public HTTP API in the protocol doc on `INTENTD_ACCOUNTS_LISTEN`
and, when configured, an **internal listener** for routers and servers.
`serve` creates the first signing key and runs a key rotation step every
5 minutes. The rest runs in background loops:

| Loop | What it does |
|---|---|
| Key rotation | ES256 keys, private half sealed under the account keyring. A `next` key is published 24 h before the 30-day mark and becomes `active` at 30 days; a retired key stays published 25 h. Only one process rotates at a time (advisory lock) |
| Outbox publisher | Sends outbox rows in id order to NATS: revocations on `intent.auth.revocations`, provisioned tenants on `intent.tenant.provisioned`. Marks rows published only after a round trip proves NATS has them (at least once; consumers drop repeated ids). One publisher at a time. Woken by each write, polls every 1 s, backs off to 30 s. Prunes revocations older than 25 h and published rows older than 1 h every 10 min. Without NATS it logs a warning; revocations are still served for catch-up |
| Tenant provisioner | Takes `provisioning` tenants (oldest first, 50 per pass, 4 at a time), calls `provision_tenant` on the tenant database, then in one account transaction marks the tenant `active` and queues the `intent.tenant.provisioned` nudge. Each pass also syncs suspended and resumed tenants: a suspension or resume sets `tenant.placement_pending` in its transaction, and the provisioner sets the tenant's `tenant_placement` row to `suspended` (adding a suspended row when the tenant has none, so a seed that lands later keeps it suspended) or back to `active` (then queues the `intent.tenant.provisioned` nudge, so a server claims it at once), then clears the mark. The account row is held through the write, so a later change marks it again. Woken by tenant creation, suspension or resume on the same replica, else every minute. Failures back off per tenant from 1 s to 60 s, and tenants that failed go after the rest of the batch. Without a tenant database URL, new tenants stay `provisioning`, suspended tenants stay served and resumed ones stay unserved |

`provision_tenant` adds the tenant's `tenant_placement` row (`kind='cloud'`),
then its `tenant_writer` row, each `INSERT … ON CONFLICT DO NOTHING`, so a
retry is safe and a suspended row stays suspended. The router reaches a
tenant only once its writer row exists (`tenant_exists`). Use a database role
with exactly `PROVISIONER_GRANTS`: column-level `INSERT (tenant, kind,
status)`, `SELECT (tenant, status)` and `UPDATE (status)` on
`tenant_placement`, and
`INSERT (tenant_id)` and `SELECT (tenant_id)` on `tenant_writer`. A trigger
on `tenant_placement` keeps `deleted` final (rows move between `active` and
`suspended`, or to `deleted`), so the role cannot reopen a deleted tenant or
touch the holder hint or kind. Column grants are verified on plain
Postgres, not yet on Neki.

**Internal listener.** A separate port, never behind the public load
balancer. Peers authenticate with mTLS: the client certificate must chain to
`INTENTD_ACCOUNTS_INTERNAL_CA` and carry exactly one URI SAN,
`urn:intent:peer:router` or `urn:intent:peer:server` (the same role
certificates the router → server hop uses). Certificates are read at start;
a renewed certificate needs a restart.

| Request | Peers | Answer |
|---|---|---|
| `GET /internal/v1/revocations?after=<id>&limit=<n>` | router, server | Revocations after the cursor, oldest first |
| `GET /internal/v1/jwks` | router, server | The same keys as the public `/.well-known/jwks.json` |
| `GET /internal/v1/tenants/{id}/members` | server only (router `403`) | `{tenant: {id, status, generation}, members: [{user, role}]}`; org owners and admins appear as `admin`, disabled accounts are left out, unknown tenant `404` |

**Revocation.** A change that takes access away writes a `revocation` row and
an outbox row in the same transaction. Revocations commit in id order (an
advisory transaction lock), so `after=<id>` always reads a committed prefix.

| Change | Revokes |
|---|---|
| Sign-out, refresh-token reuse | That session (`sid`) |
| Account disabled | The user on every tenant |
| Tenant role changed or member removed | The user on that tenant |
| Org role changed or member removed | The user on each tenant of the org |
| Tenant suspended | Everyone on that tenant |

A token is covered when every field the revocation sets (`user`, `tenant`,
`sid`) matches its `sub`, `tid` and `sid`, and its `iat` is before
`not_before`. `not_before` is the next whole second after the change holds
its locks, so a token minted later (for example after a role change) still
works. Joining a tenant, or setting the role it already has, revokes nothing.

Routers and servers keep a `RevocationSet` (25 h of events, deduplicated by
id) filled by `run_revocation_feed`: it subscribes to
`intent.auth.revocations` and reads `/internal/v1/revocations` at start,
after every NATS reconnect and every 30 s. Only catch-up reads move the
cursor. A failed read keeps the cached set (fail open). Without NATS,
revocations arrive by the 30 s catch-up alone.

**Router (cloud hosts).** Hosts under `INTENTD_ROUTER_CLOUD_DOMAIN` are cloud
tenants; other domains keep the behavior in
[Tenant router (phase 1)](#tenant-router-phase-1).

1. **Credential.** `Authorization: Bearer <jwt>`, or the subprotocol
   `intent.bearer.<jwt>` (prefix in any case) beside `intent.v1`. A `?token=`
   query, both forms at once, two bearers, or a bearer subprotocol without
   `intent.v1` answer `400`.
2. **Checks, in order:** tenant from the host → signature and `kid` →
   `aud == tenant:<host tenant>` → `exp`/`nbf` with 60 s skew → revocation set →
   tenant exists. A token failure is a bare `401` with
   `WWW-Authenticate: Bearer`. The tenant is checked after the token, so
   tenant ids cannot be probed (`404` only with a valid token).
3. **Tenant kind.** A tenant whose `tenant_placement.kind` is `cloud` is
   reachable only as `<tenant>.<cloud domain>`; through the public domain, a
   public host or the default tenant it answers `404`, and the router never
   mints a `tenant_tls_cert` row for it. A self-hosted tenant through the
   cloud domain also answers `404`.
4. **Upstream.** The token goes upstream only as `Authorization: Bearer`.
   The bearer subprotocol, every client `x-intent-*` header and `Cookie` are
   dropped. With a subprotocol bearer, `intent.v1` is not offered upstream
   (the server picks none); the `101` selects the upstream's pick, else
   `intent.v1`, and never echoes the bearer.
5. **Certificate.** One wildcard certificate from `INTENTD_ROUTER_CLOUD_CERT`
   and `INTENTD_ROUTER_CLOUD_KEY` (a cert-manager Secret), checked for a change
   every 30 s; a bad new pair keeps the old one. Desktops check it normally,
   with no fingerprint pin.
6. **Keys and readiness.** The JWKS comes from the internal listener at start,
   every 10 min, and every 5 s while the router has none. Until keys are
   loaded **and** the first revocation read is done, cloud upgrades answer
   `503` with `Retry-After: 5` and `/ready` answers `503`. After that,
   `/ready` fails open. Self-hosted hosts are served throughout.
7. **Revocation.** Each proxied cloud connection keeps its token's `sub`,
   `tid`, `sid` and `iat`. A covering revocation closes it with `1008`
   (`access revoked`). The set is checked again after the connection is
   registered, so an event that lands mid-upgrade is not missed.
8. **TLS only.** A cloud domain with `INTENTD_ROUTER_INSECURE=1` is a startup
   error; the cloud domain must not overlap `INTENTD_ROUTER_PUBLIC_DOMAIN`.

The standalone router connects to NATS only for cloud revocations; NATS loss
never fails `/ready`, and `/health` still reports `"nats": "not_used"`.

**Server (cloud caller).** A tenant's `TenantKind` (`Cloud` or `SelfHosted`)
is fixed when the server opens it: dynamic placement reads it from the
`tenant_placement` row and fails closed (a row it cannot read is not
claimed); every static entry point opens `SelfHosted`.

1. **Admission.** A cloud tenant accepts only `Authorization: Bearer <jwt>`
   over the router mTLS hop. Any other hop gets `403`. A missing, bad,
   expired or revoked token, any `?token=` and any `intent.bearer.*`
   subprotocol get `401`; a token for another tenant gets `403`. Until the
   revocation set has caught up, or when `INTENTD_ACCOUNTS_INTERNAL_URL` is
   unset, cloud sign-ins get `503`.
2. **Mirror.** A verified token mirrors the user as a host member with the
   token's role (`Store::mirror_host_member_at`, keyed by the identity
   `provider='intent'`, `host='cloud.intentapp.dev'`, `external id = sub`),
   refreshes the profile, and binds the connection to
   `WireCredential::Cloud { principal_id, session }`. A role change bumps the
   roster revision and `authorization_generation`. A sign-in whose token
   generation (`gen`) is older than the stored one and whose role differs
   from the stored role gets `401`.
3. **Re-check.** Every cloud connection, on the holder and on replicas,
   re-checks its session and role every 2 s and closes with `1008` once
   either changes. A forwarded call carries `ForwardedCaller::Cloud`; the
   holder re-checks it and refuses a cloud caller on a self-hosted tenant
   and the other way round.
4. **Membership reconcile.** The keyed job `cloud.membership.reconcile` (owner
   only) reads `/internal/v1/tenants/{id}/members` when the tenant opens,
   every 10 min, and at once when a revocation names one of the tenant's
   users. Mirrored members the list no longer has are removed through
   `host.members.remove` as `Caller::Daemon` (the existing removal path, so
   connections close on the holder and every replica); changed roles are
   mirrored. `host_member.directory_generation` makes a newer sign-in win
   over an older list. A user listed but never signed in has no principal
   until the first sign-in.
5. **JWKS.** The server fetches keys at start and again on an unknown `kid`,
   at most once per 30 s.

**Paths off for cloud tenants.**

| Path | Cloud tenant |
|---|---|
| Legacy owner token, `principal_credential` bearer, `?token=`, credential-less dev seat | Refused at the upgrade; the mount never creates or loads an owner token |
| `/invite` | `404` |
| `/tunnel` | `403` |
| Default (local socket) tenant | Mount refused |
| Membership, invites, pairing, server tokens, host-path reads, server-only execution (`CLOUD_TENANT_REFUSED_METHODS`) | `-32003` with `data.code: "cloud-managed"`, before any handler runs |
| `terminal.create`, `script.start`, `script.run`, `script.restart`, `host.exec`, `host.execStream` | Served when the workspace has a machine home; `cloud-managed` only where they would run on the server host |
| Repository setup and archive scripts | Never run on the server host |
| Head checkouts: a repository `workspace.create` with no machine or sandbox home, reviving a retired checkout with no home, a `workspace.import.commit` whose archive carries a repository | `cloud-managed` before anything is written; a chat-only create is not a checkout |
| `sourceControl.checkout.warm` | Checks the selection, fills no server cache, answers `cached: false` |
| `githubUrl` of a create with a home | The server's hub clone admits only `https` URLs that do not reach the server's own network |
| `app.network.fetch` with `allowPrivateNet` | The grant is ignored |
| `plugin.install`, `plugin.update`, `plugin.uninstall`, `plugin.toggle` | `cloud-managed` (in `CLOUD_TENANT_REFUSED_METHODS`, and refused again in the services): the plugin folder is the server process's own, shared by every tenant. `plugin.list` answers `{ plugins: [] }`; no plugin skill or plugin MCP server reaches its agents. Plugins return for cloud tenants after MVP, with per-tenant storage |
| Skills from the server's disk (user tiers `~/.agents/skills`, `~/.claude/skills`, `~/.augment/skills`, `~/.intent/skills`, and plugin skills) | Not read for a cloud tenant: `skill.list`, `skill.read`, prompt skills catalogs and specialist `missingSkills` keep only project skills and the skills Intent ships |
| Local agents, stdio MCP servers | Already off on every server tenant |

The golden `intent-transport/tests/goldens/cloud_tenant_methods.txt` gives
every client-callable method a cloud class (`served`, `head-gated` or
`refused:<class>`), so a new method fails CI until it is classified. The
source lint `intent-services/tests/cloud_head_execution_lint.rs` lists every
place that starts a workload with the gate that keeps it off the server, and
classifies every job kind. The source lint
`intent-services/tests/cloud_head_checkout_lint.rs` lists every place that
clones, checks out or initializes a repository on the daemon's disk with the
gate that refuses it for a cloud tenant without a home.

Limit: a workspace with a home still has its hub repository and a read-only
mirror worktree on the server (`methods/nodes.md`, "The home checkout"):
`workspace.create`'s clone and worktree, the hub operations (`git.push`,
`git.getConfig`, `git.getRemoteUrl`, `git.removeLockFile`, pull request
create, merge and publish) and `accept-changes.*`. They are not head
checkouts a client can write;
[Repository service (cloud tenants)](#repository-service-cloud-tenants) moves
them off the server.

**Config.**

| Variable | Binary | Default | Purpose |
|---|---|---|---|
| `INTENTD_ACCOUNTS_DATABASE_URL` | accounts | *(required)* | Account database (secret, cleared after reading) |
| `INTENTD_ACCOUNTS_LISTEN` | accounts | `127.0.0.1:8080` | Public listener |
| `INTENTD_ACCOUNTS_PUBLIC_URL` | accounts | `https://accounts.intentapp.dev/` | Public base URL |
| `INTENTD_ACCOUNTS_ISSUER` | accounts, router, server | `https://accounts.intentapp.dev` | Token issuer (`iss`): an https origin with no path. intentd-accounts refuses to start unless it is the origin of `INTENTD_ACCOUNTS_PUBLIC_URL`; the router and server refuse tokens from any other issuer |
| `INTENTD_CLOUD_DOMAIN` | accounts (router checks it) | `cloud.intentapp.dev` | Tenant domain: tenant `host` is `<id>.<domain>`. intentd-accounts refuses an account host under it; the router refuses to start when it is set and differs from, or is set without, `INTENTD_ROUTER_CLOUD_DOMAIN` |
| `INTENTD_ACCOUNTS_EXTRA_REDIRECT_URIS` | accounts | *(empty)* | Client redirect URIs accepted besides loopback |
| `INTENTD_ACCOUNTS_KEEP_ALIVE_IDLE_SECS` | accounts | `75` | Idle keep-alive; keep it above the load balancer's idle timeout (60 s on the AWS ALB) |
| `INTENTD_ACCOUNTS_{GITHUB,GOOGLE}_CLIENT_ID` / `_CLIENT_SECRET` | accounts | *(at least one provider)* | OAuth app per provider: both or neither (secret cleared after reading) |
| `INTENTD_ACCOUNTS_KEYS_FILE` + `INTENTD_ACCOUNTS_ACTIVE_KEY` (or `INTENTD_ACCOUNTS_KEY` + `INTENTD_ACCOUNTS_KEY_ID` for local runs) | accounts | *(required)* | Keyring sealing the signing keys (server key-file format, mode `0600`) |
| `INTENTD_ACCOUNTS_NATS_URL`, `INTENTD_ACCOUNTS_NATS_CREDS` | accounts | *(unset)* | Outbox publishing (`tls://`, or `nats://` on loopback) |
| `INTENTD_ACCOUNTS_INTERNAL_LISTEN`, `_CERT`, `_KEY`, `_CA` | accounts | *(unset)* | Internal mTLS listener: all four or none; its port must differ from the public one |
| `INTENTD_ACCOUNTS_TENANT_DATABASE_URL` | accounts | *(unset)* | Tenant database for the provisioner, as a `PROVISIONER_GRANTS` role (secret) |
| `INTENTD_ROUTER_CLOUD_DOMAIN` | router | *(unset)* | Cloud tenant domain, e.g. `cloud.intentapp.dev`; unset: no cloud hosts |
| `INTENTD_ROUTER_CLOUD_CERT`, `INTENTD_ROUTER_CLOUD_KEY` | router | *(required with the domain)* | Wildcard certificate and key (PEM files) |
| `INTENTD_ROUTER_ACCOUNTS_INTERNAL_URL` | router | *(required with the domain)* | Account API internal listener, reached with `INTENTD_ROUTER_INTERNAL_CERT` |
| `INTENTD_ROUTER_NATS_URL`, `INTENTD_ROUTER_NATS_CREDS` | router | *(unset)* | Revocation feed; unset: catch-up only. Needs the cloud domain |
| `INTENTD_ACCOUNTS_INTERNAL_URL` | server | *(unset)* | Account API internal listener, reached with `INTENTD_SERVER_INTERNAL_CERT`/`_KEY`/`_CA`; unset: cloud tenants admit no sign-in (`503`). The server's revocation feed uses its `INTENTD_NATS_URL` connection |

**Known limits.**

1. The principal identity host (`provider='intent'`, `host='cloud.intentapp.dev'`)
   is a fixed namespace stored in principal rows, not the DNS domain: it does
   not follow `INTENTD_CLOUD_DOMAIN`. Staging (same images, `INTENTD_ACCOUNTS_ISSUER`
   and `INTENTD_CLOUD_DOMAIN` set to its own names) has its own databases.
2. Rate limits are left to the edge (WAF on the accounts load balancer).
3. Workspace guests from outside the org are not supported on cloud tenants.
4. The not-yet-built items at the top of this section.

**Tests.** `intent-accounts/tests/` (sign-in flows, orgs, revocations,
provisioning, internal API, keep-alive), `intent-cloud-auth/tests/revocation_feed.rs`
(real `nats-server`), `intentd-router/tests/router_cloud_e2e.rs`,
`intentd-server/tests/tenant_selection.rs` (cloud sign-ins, removal on holder
and replica, reconcile), `server_forwarding_mux.rs` (forwarded cloud caller),
and the cloud-tenant golden and lint above.

### Repository service (cloud tenants)

**Status:** built (staging drill pending D4 bring-up). A separate stateless service,
`intentd-repos`, holds every cloud tenant's repositories so `intentd-server`
keeps no repository data on its disk and git runs on untrusted repository
content in a pod without the tenant keyring, account secrets, or Postgres write
access outside the repository tables.

```mermaid
flowchart LR
  N[Machine or sandbox: home, remote agents] -->|node link git session| S[intentd-server holder]
  D[Desktop] -->|WSS via router| S
  S -->|internal mTLS, tenant, fence, token per call| R[intentd-repos replica]
  R -->|packs: GET and PUT, tenant prefix| B[(S3 us-east-2, SSE-KMS)]
  R -->|refs and pack list: CAS transaction| P[(Tenant DB, Neki)]
  R -->|git fetch and push, REST| G[GitHub]
  S -->|PR create and merge, REST| G
```

**Storage layout (S3 and Postgres).**

- **S3 packfiles.** One shared tenant-objects bucket per environment
  (`intent-<env>-objects` in `us-east-2`) stores per-tenant objects under
  `tenants/<tenant>/<kind>/...` (repositories under `repos/`; other kinds such
  as attachments and note assets share the bucket under their own kind prefix).
  Repository packfiles and their indices are immutable and content-addressed:

  ```text
  tenants/<tenant>/repos/<repo id>/packs/pack-<sha>.pack
  tenants/<tenant>/repos/<repo id>/packs/pack-<sha>.idx
  ```

  `<repo id>` is a random id, not the GitHub name, so object keys and logs do
  not leak repository names. The same GitHub repository in two tenants is
  stored twice (no cross-tenant object sharing).
- **Postgres tables (tenant database, Neki, shard key `tenant_id`).**

  ```sql
  repository(tenant_id, repo_id, provider, host, owner, name, hub_key, remote_url,
             default_branch, bytes_stored, state, created_at,
             last_full_repack_at, unused_since)                         -- PK (tenant_id, repo_id)
  repository_pack(tenant_id, repo_id, pack_sha, bytes, objects, generation,
                  created_at, retired_at)                              -- PK (tenant_id, repo_id, pack_sha)
  repository_ref(tenant_id, repo_id, name, target, updated_at)         -- PK (tenant_id, repo_id, name)
  ```

  `workspace` adds a nullable `repo_id`; a cloud workspace with a home has
  `repo_id` and no `repository_path` or `worktree_path` on the server. The
  service's database role has read/write grants on the three repository tables
  and read on the tenant lease row only, with no access to tenant secrets or
  the keyring.

**Write order, fencing, and hub operations.**

- **Pack upload then CAS ref transaction.** Every write uploads the new `.pack`
  and `.idx` to S3 first, then commits in **one** Postgres transaction that:
  1. checks the server's tenant-lease epoch fence (as an owner write does, see
     [Tenant ownership as a lease](#tenant-ownership-as-a-lease)),
     failing a stale holder with `fenced`;
  2. inserts the `repository_pack` row;
  3. compare-and-swaps each ref (`UPDATE … WHERE target = $old`, or insert for
     create-only), creating `home/rewritten/<old sha>` in the same transaction
     for a superproject home push.

  A ref therefore never points at an object missing from a committed pack. An
  upload whose ref transaction fails leaves an orphan pack swept later.
- **Registration and git sessions.** Cloud `workspace.create` validates the
  clone URL and repository size, then calls `repos.ensure` instead of cloning a
  hub or creating a mirror worktree on the server (one copy per `(tenant_id,
  hub_key)`). Node and home git sessions (`uploadPack` / `receivePack`) stream
  through the server to `intentd-repos` with a typed ref policy (a Rust
  `pre-receive` step replacing the shell `UPDATE_HOOK`), running in a
  per-session scratch repository whose `objects/info/alternates` points at the
  replica cache and that holds only the session's visible refs. Forge sessions
  call `repos.fetch` (with 5 s per-repository coalescing) then `uploadPack`.
- **Hub operations and mirror removal.** For a cloud workspace with a home,
  `git.push` and `accept-changes` push ask the home for a synchronous push and
  then call `repos.pushToForge`; PR create and merge stay on the GitHub REST
  API; `git.getRemoteUrl` and `git.getConfig` answer from the `repository` row;
  `git.removeLockFile` is a no-op; `accept-changes` working-tree edits run on
  the home; and the server's mirror follow (`settle_home_push` worktree reset),
  git metadata watcher, git-root maintenance, git status cache, and attachment
  short-circuit are off.

**Replica cache and routing.** Each `intentd-repos` replica keeps
`cache/<tenant>/<repo>/objects/pack/*` on a local ephemeral volume (`emptyDir`
in Helm, default 10 GiB budget), reads the live pack list from Postgres,
downloads missing packs in parallel, and evicts LRU by repository under a
per-replica disk budget. Refs are never cached; losing the cache costs only a
re-download. Any replica can serve any repository; `intentd-server` connects to
`INTENTD_REPOS_URL` (the internal ClusterIP `Service` in Kubernetes, which
distributes traffic across healthy replicas; per-repository rendezvous routing
over the process address registry is deferred).

**Compaction, retention, deletion, and orphan sweep.**

- **Compaction.** A keyed job per repository merges small packs geometrically
  when a repository exceeds 32 packs or 256 MiB in packs under 16 MiB, uploads
  the merged pack, and in one transaction inserts the new `repository_pack` row
  and sets `retired_at` on the merged packs. A full repack runs at most weekly
  after a connectivity check from all refs.
- **Retention.** Retired packs are deleted 7 days after `retired_at`; bucket
  versioning keeps noncurrent versions for 7 days.
- **Deletion and orphan sweep.** Workspace deletion removes its
  `refs/intent/ws/<ws>/*` rows; a repository with no workspace and no refs
  outside `refs/heads` and `refs/remotes` for 30 days is deleted; tenant
  deletion removes `tenants/<tenant>/repos/` after the tenant's repository rows. A daily orphan
  sweep deletes S3 packs older than 24 h that have no `repository_pack` row.

**Security (mTLS, IRSA + STS session tags, SSE-KMS, credentials).**

- **Internal mTLS.** HTTP/2 on its own port, never behind a load balancer,
  using the same cert-manager CA Issuer and single URI SAN rule as the account
  API's internal listener. `intentd-server` presents `urn:intent:peer:server`;
  `intentd-repos` presents `urn:intent:peer:repos` and accepts only
  `urn:intent:peer:server`. A Kubernetes `NetworkPolicy` admits only server
  pods. Every path names the tenant and loads by `(tenant_id, repo_id)`
  (cross-tenant lookups return `404`).
- **GitHub token per call.** The server resolves the tenant's GitHub token and
  passes it only on calls that talk to GitHub (`ensure`, `fetch`,
  `pushToForge`). The service holds it in memory (`Zeroizing`) for that
  operation only, hands it to git through the env-backed credential helper, and
  never logs or stores it.
- **IRSA + STS session tag per tenant.** The `intentd-repos` service account's
  base IAM role can only call `sts:AssumeRole` and `sts:TagSession` on a second
  role, `repos-tenant`, with session tag `tenant=<id>` (cached up to 1 h).
  `repos-tenant` grants `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`, and
  `s3:AbortMultipartUpload` on
  `arn:aws:s3:::intent-<env>-objects/tenants/${aws:PrincipalTag/tenant}/repos/*`,
  a separate `s3:ListBucket` statement on the bucket ARN
  `arn:aws:s3:::intent-<env>-objects` with an `s3:prefix` condition scoped to
  `tenants/${aws:PrincipalTag/tenant}/repos/*` (so `intentd-repos` cannot reach
  other object kinds in the shared bucket), and `kms:GenerateDataKey` and
  `kms:Decrypt` on the bucket key (with `kms:ViaService` restricted to S3).
- **SSE-KMS with Bucket Keys and VPC endpoint.** The bucket blocks public
  access, enforces `BucketOwnerEnforced`, denies non-TLS and non-VPC-endpoint
  requests, enables versioning, and encrypts with one customer-managed KMS key
  (rotation on) and S3 Bucket Keys (per-tenant KMS keys are not in v1). An S3
  **gateway** VPC endpoint keeps pack traffic off the NAT gateway.

**Limits per tenant.** Quotas are counted from `repository_pack.bytes`. Wire
error codes are defined in
[docs/protocol/09-error-codes.md](./protocol/09-error-codes.md#repository-service-errors).

| Limit | Default | Error |
|---|---|---|
| Repository size at registration (GitHub `size`) | 5 GiB | `repository-too-large` |
| Stored bytes per tenant (all packs) | 20 GiB | `repository-quota` |
| Repositories per tenant | 100 | `repository-quota` |
| Clone time | 10 min | `repository-clone-timeout` |
| Fetch or push to GitHub time | 5 min | `repository-timeout` |
| Pack per push from a node | 1 GiB (`MAX_RECEIVE_BYTES`) | git refusal |
| Concurrent git operations per tenant per replica | 4; wait up to 30 s | `repository-busy` (retryable) |
| Clone URL | `https` only, no private/loopback/link-local host; GitHub hosts only for cloud v1 | `cloud-managed` |

**Failover.**

| Event | Result |
|---|---|
| Server holder dies or hands off | New holder has nothing to rebuild (refs in Postgres, packs in S3); PR create and merge work immediately with zero clones; in-flight node push fails and is retried by the node |
| Old holder still running after losing the tenant | Its ref writes fail the tenant-lease fence |
| `intentd-repos` replica dies | Subsequent calls route to a healthy replica, which downloads missing packs from S3; in-flight git sessions fail and are retried; uploads without a committed transaction are swept later |
| Two writers race on one ref | One CAS wins; the other fails like a non-fast-forward |
| S3 unavailable | Repository operations fail with `repository-unavailable` (retryable); chats, notes, and homes keep working; homes keep their checkouts and retry backups (`backupWarning` after 15 min) |
| Postgres unavailable | Same as for the rest of the tenant |

**Self-hosted tenants and the desktop are unchanged.** The choice is per
tenant: `TenantKind::Cloud` on a server configured with `INTENTD_REPOS_URL`
uses `intentd-repos`; a cloud tenant on a server without `INTENTD_REPOS_URL`
refuses repository workspaces with `cloud-managed` (fail closed, no fallback to
the local disk). Self-hosted tenants and the desktop daemon keep
`LocalGitStorage`, the hub, and the read-only mirror unchanged. The desktop
`intentd` binary does not link the S3 client or the repository service crates.

**Implementation and verification.** Implemented across `intent-object-store`
(filesystem + S3/STS backends), `intent-repo-engine` (scratch repos, alternates,
typed `intent-repo-pre-receive` hook, compaction/retention/sweep), `intentd-repos`
(internal HTTP/2 mTLS service, limits, metrics, `/ready`, keyed maintenance jobs),
`intentd-server/src/repos.rs` (`ReposServiceClient` and `ReposServiceHost`),
`intent-services` (`RepositoryHost` port and `hub_entry_points_lint` golden), and
Terraform/Helm (`infra/server/helm/intentd/templates/repos/`). End-to-end
coverage lives in `intentd-server/tests/repos_service_e2e.rs` (unconfigured-cloud
fail-closed refusal, self-hosted host selection, cloud workspace lifecycle,
hub operations, stale-epoch fencing, and cold-cache config lookup over Postgres
and MinIO).

### Tenant object storage (cloud tenants)

**Status:** on intentd `main`
([intentd#4656](https://github.com/intent-hq/intentd/pull/4656),
[#4676](https://github.com/intent-hq/intentd/pull/4676),
[#4679](https://github.com/intent-hq/intentd/pull/4679),
[#4686](https://github.com/intent-hq/intentd/pull/4686),
[#4688](https://github.com/intent-hq/intentd/pull/4688),
[#4690](https://github.com/intent-hq/intentd/pull/4690),
[#4692](https://github.com/intent-hq/intentd/pull/4692),
[#4697](https://github.com/intent-hq/intentd/pull/4697),
[#4707](https://github.com/intent-hq/intentd/pull/4707),
[#4710](https://github.com/intent-hq/intentd/pull/4710)) with Helm/IRSA
templates ([intent#11936](https://github.com/intent-hq/intent/pull/11936));
active when `INTENTD_OBJECTS_S3_BUCKET` is set on `intentd-server`. Cloud
tenants are not live. Staging drill pending staging bring-up. A cloud tenant keeps nothing durable on
the `intentd-server` pod. The pod's data folder is an `emptyDir`, so a file
written there is lost when the pod restarts or the tenant moves to another
server. Every byte a cloud tenant stores goes to S3 as an immutable object, and
a row in the tenant database points at it.

```mermaid
flowchart LR
  D[Desktop] -->|WSS via router| S[intentd-server holder]
  A[Remote agent or home] -->|node link: attachment pieces, publish| S
  S -->|put, ranged get, delete: server-tenant STS session| B[(S3 intent-env-objects, SSE-KMS)]
  S -->|pointer rows, fenced writes| P[(Tenant DB)]
  R[intentd-repos] -->|repos-tenant STS session| B
```

**Where each kind of data goes.**

| Data | Cloud tenant |
|---|---|
| Attachments (placed, uploaded, `workspace.create`, imported) | S3 object plus the `attachments` row (`object_key`, `sha256`) |
| Note assets, workspace status images, published files and remote-agent artifacts | S3 object plus a `note_assets` row (replaces the `<asset id>.meta.json` sidecar) |
| App library bundles | S3 objects; the app record lists each file path with its sha256 |
| Script output logs | Live log on scratch; S3 snapshots with a `script_output_snapshot` pointer row |
| Provider profile metadata, remote choices, user specialists | Postgres rows in the tenant database |
| Upload and import/export staging, the model list cache, `ws.file.pull` snapshots | Scratch |
| Agent logs, configs and temp files, agent session files, archive script logs | Never written on the server: providers and archive scripts run on machines |
| Assistant workspace files other than attachments | Refused (`cloud-managed`) |
| Secrets, settings, rules overrides, logs, terminal scrollback | Already in Postgres or memory |
| Repositories | The [repository service](#repository-service-cloud-tenants) |

**Objects and pointers.** Keys share the repository service's bucket
(`intent-<env>-objects`), KMS key and tenant prefix. Every segment is a random
id or a content hash, so no file name appears in a key or a log:

```text
tenants/<tenant>/attachments/<workspace id>/<attachment id>
tenants/<tenant>/note-assets/<workspace id>/<asset id>
tenants/<tenant>/apps/<app id>/<bundle hash>/<file sha256>
tenants/<tenant>/script-output/<workspace id>/<script id>/<run id>/<seq>.log
```

Objects never change. A write uploads the object first (using S3 create-only
conditional puts, `If-None-Match: *`, on collision-checked and idempotent-retry
paths such as note assets and retried home attachment copies so an existing
object is never overwritten), then commits the row on the tenant write path, so
a stale holder's row write fails the tenant-lease fence
([What a request write checks instead](#what-a-request-write-checks-instead)).
A failed row write leaves an orphan object that the daily sweep deletes. Data
that changes (a running script's log, an app replaced at a new hash) writes a
new object, moves the pointer in one fenced transaction, then deletes the old
object. Tenant stored bytes are tracked in `tenant_object_usage` with
reservation-safe reconciliation across concurrent writes, deletions, and the
daily orphan sweep.

**Ports by tenant kind.** Attachments, assets, app bundles and script output
archives each go through a port chosen when the tenant's services are built: a
local implementation (today's folders) for self-hosted tenants and the desktop,
an object implementation for cloud tenants. A cloud tenant's services get no
durable disk root, and the source lint `server_disk_roots_lint` lists every
place that gets a disk root with its cloud class, so a new one fails the lint
until it is classified.

**Scratch.** A cloud tenant's folder on the server holds only `scratch/`. The
server deletes and recreates it when the tenant opens and deletes it on close.
Upload staging has a per-process budget (8 GiB by default), so many tenants
cannot fill the pod.

**Behaviour.**

- **Attachments.** With a machine home, the home places the file as on a
  self-hosted tenant and the server uploads its copy to S3; the call fails if
  that upload fails, and a retry with the same idempotency key replays the home
  placement and uploads again.
  Without a home (the Assistant, chat-only workspaces), the attachment is in S3
  only. Reads by id come from S3. A read by path (`.intent/attachments/<name>`)
  goes to the home while it is attached, and to S3 only when the home is
  detached or the workspace has none.
- **Note assets.** `note.saveAsset`, status images and published files upload an
  object and insert the row. Asset ids and `workspace-asset://` URLs are
  unchanged.
- **App bundles.** Each file is an object; `app.readBundle` reads one object.
  `app.install` from a workspace path is refused for a cloud tenant; package
  installs work.
- **Script output.** The live log stays on scratch. The server uploads a
  snapshot when a run ends and at most every 60 s or 1 MiB while it runs; a new
  holder serves `script.output` from the latest snapshot, so a failover loses at
  most the last 60 s of a running script's output.
- **Assistant files.** Other `file.*` writes in the Assistant workspace are
  refused with `cloud-managed`; its agents run on machines with their own
  folders.
- **Fail closed.** A cloud tenant on a server without object storage configured
  refuses attachment, asset, publish, app install and import writes with
  `cloud-managed` and never falls back to the disk.
  `/ready` reports object storage health.

**Security.** The server's IRSA base role may only assume a second role,
`server-tenant`, with session tag `tenant=<id>`. `server-tenant` may get, put
and delete objects, and abort multipart uploads, only under
`tenants/${aws:PrincipalTag/tenant}/{attachments,note-assets,apps,script-output}/`,
and list only those prefixes. It has no access to `repos/`, and the repository
service's role has none to these kinds.

**Deletion and limits.** Wire error codes are defined in
[docs/protocol/09-error-codes.md](./protocol/09-error-codes.md#tenant-object-storage-errors).

| Item | Rule |
|---|---|
| Workspace hard delete | Rows, then every object under the workspace's attachment, note-asset and script-output prefixes |
| Tenant deletion | The server deletes its four kinds with its own role; the repository service deletes `repos/` |
| Orphan sweep | Daily: objects older than 24 h with no row are deleted |
| Attachment size | 1 GiB |
| Published file | 100 MiB |
| Stored bytes per tenant (these kinds) | 20 GiB, `storage-quota` |
| Upload staging per server process | 8 GiB, `storage-busy` (retryable) |
| S3 unavailable | `storage-unavailable` (retryable); chats, notes and homes keep working |

**Self-hosted tenants and the desktop are unchanged.** They keep today's
folders through the local implementations. The desktop `intentd` binary does
not link the object store crate. Every `intentd-server` tenant, self-hosted
ones included, keeps its provider profiles and user specialists in the tenant
database rather than in files on the pod, which is shared by its tenants and
lost on restart.

**End-to-end coverage.** Integration tests live in
`intentd-server/tests/cloud_tenant_census_and_failover.rs` over Postgres and
MinIO: `cloud_tenant_disk_census` (every served write plus deletion/orphan sweep
asserting zero files outside `tenants/<escaped>/scratch/`),
`cloud_tenant_failover_e2e` (in-process fence and fresh-disk reopen byte
parity), and `cloud_tenant_process_kill_failover_e2e` (real OS `SIGKILL` of a
child `intentd-server` holder plus data-dir wipe, verifying kill-after-upload
byte parity, kill-mid-upload retry and quota consistency, and a clean disk
census on the replacement holder). Script output tests seed a settled script run
and S3 snapshot directly; a live machine-home script through S3 snapshot upload
and real pod-kill failover will be exercised in the staging drill (pending
staging bring-up).

### Dynamic tenant placement

**Status:** on intentd `main` ([intentd#4603](https://github.com/intent-hq/intentd/pull/4603),
kind wiring in [#4594](https://github.com/intent-hq/intentd/pull/4594)), off by
default. `INTENTD_SERVER_PLACEMENT=dynamic` makes `intentd-server` claim
tenants at runtime from the cluster-scoped `tenant_placement` table and
ignore `INTENTD_POSTGRES_TENANTS`. The static list stays the default.

**Schema (default shard group, beside `server_process`).**
`tenant_placement(tenant, kind 'cloud'|'static', status
'active'|'suspended'|'deleted', holder_hint, hint_at, created_at)`. The key
column is `tenant`, not `tenant_id`, so the Neki topology and schema lints
keep it cluster-scoped. `server_process` gains `max_tenants` (NULL for a
static server, never a candidate), `served_tenants` and `draining`.

**Rules** (`intentd-server/src/placement.rs` decides, `dynamic.rs` acts):

1. **No tenant served twice.** Only the tenant lease holder serves, and the
   lease with its epoch fence is the only authority. Two servers that both
   decide to claim race on the lease; one sees it held. `holder_hint` is a
   hint only, refreshed every 10 s.
2. **None orphaned.** Every 2 s (or at once on an `intent.tenant.provisioned`
   NATS message) a server reads one snapshot. An `active` row is orphaned
   when its hint is missing, names no live server, is older than 60 s, or is
   the server's own hint after a restart. The server that ranks first by
   rendezvous hash (SHA-256 of tenant and instance) among live, non-draining
   servers with room, preferring those under the target load, claims it.
   After 10 s orphaned, any server with room may claim it.
3. **Capacity.** `INTENTD_SERVER_MAX_TENANTS` (default 50). A server at
   capacity claims nothing.
4. **Rebalance.** Target = active tenants / live non-draining servers,
   rounded up and at least 1. A server serving
   more than 1.2 × target hands off one tenant another candidate ranks first
   for, at most once per `INTENTD_SERVER_REBALANCE_SECS` (default 30), through
   the graceful hand-off. Its clients see `1001` and reconnect.
5. **Drain.** On SIGTERM the server marks itself draining, deregisters and
   hands every tenant off; others claim them on their next tick.
6. **Suspend or delete.** A tenant whose row is `suspended`, `deleted` or gone
   is closed and unmounted by its holder on its next tick, and no server
   claims it; setting it back to `active` makes it claimable again.
   Suspending a tenant in the account API writes `suspended` through the
   tenant provisioner, and resuming it writes `active` (see
   [Cloud accounts and cloud tenants](#cloud-accounts-and-cloud-tenants)).
7. **Holder-sticky only.** `INTENTD_SERVER_REPLICA` with dynamic placement is
   a startup error, and dynamic placement needs `INTENTD_SERVER_INTERNAL_ADDR`.
   A dynamic server answers `GET /ready` `200` with no tenant mounted.

The audit log lines `placement: serving tenant` (after the claim, before the
mount) and `placement: stopped serving tenant` (after the work stopped,
before the release), both with the lease epoch, bracket each serving
interval. The end-to-end tests check from them that no two intervals of one
tenant overlap.

| Variable | Default | Purpose |
|---|---|---|
| `INTENTD_SERVER_PLACEMENT` | `static` | `dynamic` claims from `tenant_placement` |
| `INTENTD_SERVER_MAX_TENANTS` | `50` | Most tenants one dynamic server holds |
| `INTENTD_SERVER_REBALANCE_SECS` | `30` | Least time between two rebalance hand-offs of one server |

**Tests.** `intentd-server/tests/dynamic_placement.rs` (real processes, fresh
database each): a tenant added at runtime is claimed within 3 s; a server at
capacity claims nothing; scale-out from 1 to 2 servers moves 6 tenants to 3
and 3; SIGTERM hands every tenant to the other server; a suspended tenant is
unmounted; a `cloud` and a `static` row are served with their kinds. The
store side is `intent-store/tests/postgres_backend/tenant_placement.rs`.

### Cloud operations runbook

Infrastructure (Terraform, DNS, secrets) is in
[infra/server/terraform/README.md](../infra/server/terraform/README.md). These
steps cover the services.

| Task | How | Check |
|---|---|---|
| First deploy | Run `intentd-server migrate` (tenant database, direct port) and `intentd-accounts migrate` (account database) as one-shot jobs; deploy images whose `ghcr.io/intent-hq/intentd-server:complete-<sha>` tag exists | `/readyz` on accounts, `/ready` on router and servers |
| Router not ready after start | It waits for the account API's keys and first revocation read; check `INTENTD_ROUTER_ACCOUNTS_INTERNAL_URL` and that the router certificate has `urn:intent:peer:router` | `/ready` answers `503` with `"cloud":"keys"` or `"cloud":"revocations"`; router log `cloud signing keys not loaded yet` |
| A service refuses to start over cloud names | The issuer is not the origin of `INTENTD_ACCOUNTS_PUBLIC_URL`, the account host is under the cloud domain, `INTENTD_CLOUD_DOMAIN` differs from (or is set without) `INTENTD_ROUTER_CLOUD_DOMAIN`, or a value is malformed. Set the same `INTENTD_ACCOUNTS_ISSUER` and `INTENTD_CLOUD_DOMAIN` on accounts, router and server | The start error names the variables |
| Cloud sign-ins get `503` on the server | `INTENTD_ACCOUNTS_INTERNAL_URL` is unset, or the server's revocation set has not caught up | Server log `cloud sign-ins enabled` at start |
| New tenant stays `provisioning` | `INTENTD_ACCOUNTS_TENANT_DATABASE_URL` is unset or its role lacks `PROVISIONER_GRANTS`; the provisioner retries with backoff | Accounts log; `GET /v1/tenants` shows `status` |
| New tenant not served | No dynamic server has room, or none runs with `INTENTD_SERVER_PLACEMENT=dynamic` | `tenant_placement.holder_hint` is NULL; servers' `placement: serving tenant` log |
| Remove a user's access | Remove them from the tenant or org (`DELETE /v1/tenants/{id}/members/{user}`, `DELETE /v1/orgs/{id}/members/{user}`), or disable the account. Revocation closes their sockets with `1008` | Router and server logs; the user's next upgrade gets `401` |
| Suspend a tenant | `DELETE /v1/tenants/{id}` (org owner or admin): revokes every token (open sockets close with `1008`), refuses new ones, and the provisioner sets its `tenant_placement` row to `suspended`, so its holder unmounts it | Mint answers `409 tenant_unavailable`; `tenant.placement_pending` false and `tenant_placement.status` `suspended`; holder logs `placement: stopped serving tenant` |
| Resume a tenant | `POST /v1/tenants/{id}/resume` (org owner or admin): members can get tokens again, and the provisioner sets its `tenant_placement` row back to `active` and nudges the servers. A tenant suspended before it was set up goes back to `provisioning`. A deleted tenant cannot be resumed (`409 tenant_deleted`) | `GET /v1/tenants` shows `active`; `tenant.placement_pending` false and `tenant_placement.status` `active`; a server logs `placement: serving tenant` |
| Move tenants off a server | Send SIGTERM; the server hands every tenant off | Other servers log `placement: serving tenant` |
| Signing-key rotation | Automatic; no manual or emergency rotation command exists yet | `GET /.well-known/jwks.json` lists `next` and `active` keys |
| Renew internal certificates | Restart `intentd-accounts` (it reads its internal certificates at start). The router reloads the wildcard certificate files on its own | TLS handshake from a router |

### Event seq cursor

1. `EventSeq = u64` is a durable event's per-tenant log position. It is never
   0. On Postgres it strictly increases in commit order; on SQLite see the
   first limit.
2. `Store::insert_event_seq` and `Store::insert_events_seq` return each event
   with its seq. `insert_event(s)` delegate to them with the old signatures.
3. `Store::events_after(after, limit)` reads events with seq greater than
   `after`, in seq order. `Store::max_event_seq()` returns the highest seq, or
   0. Neither filters by caller visibility.
4. Postgres uses `row_seq` (`RETURNING row_seq`, set under the tenant writer
   lock), with index `idx_event_row_seq`. SQLite uses `rowid`.

Limits:

1. **A SQLite seq is not a safe cursor on its own.** SQLite reuses a deleted
   maximum `rowid`, even within one process: retention deletes by timestamp
   and can remove the newest row, and the next insert takes its seq again. A
   consumer at that cursor then skips the new event. A SQLite cursor is safe
   only while nothing deletes the newest row between reads; a full `VACUUM`
   can also renumber rows. A durable cursor needs an `AUTOINCREMENT` seq.
2. **Postgres seqs have gaps.** All tables of a tenant share `row_seq`. Treat a
   gap as normal. Do not detect loss by checking for seq + 1.
3. The bus writer calls `insert_events_linked`, which also returns each
   event's chain link (`prev`, Postgres only; see
   [NATS event fabric](#nats-event-fabric)). No seq reaches the client wire.

### Process-local state snapshot

[orchestrator-state-snapshot.md](./orchestrator-state-snapshot.md) classifies
every `Services` field (231) and every tenant restore, sweep and loop in
`intent-app/src/tenant.rs` (26), taken 2026-11-25. Classes: `owner`, `gate`,
`volatile`, `cache`, `connection`, `config`, `test`, `durable`. A `gate` row
names its invariant and says if the Postgres tenant writer lock covers it.

| Class | Fields | Loops |
|---|---|---|
| owner | 31 | 25 |
| gate | 35 (12 partial, 23 no) | 0 |
| volatile | 45 | 0 |
| cache | 26 | 1 |
| connection / config / test | 8 / 36 / 50 | 0 |

It is a dated snapshot, not maintained, and no CI check keeps it current: a
guard test that failed on every new `Services` field was dropped as too
costly (the struct changed in 29 commits over the 30 days before the
snapshot). Re-check a row against the code before relying on it. Lasting
protection belongs in types, for example process-local state reachable only
through owner-only handles.

### Leases

One lease mechanism replaces the work claims of intentd#3779. A lease does
not depend on which process owns the tenant.

1. A lease is a row keyed by `(scope, key)`. `Store::acquire_lease(scope,
   key, ttl)` returns `Some(Lease)` when the key is free or expired by the
   database clock. Each new holder gets a higher `token`, a fencing counter
   per key.
2. `Store::renew_lease` returns `false` when the lease is lost.
   `Store::release_lease` frees the key only if it still names this lease.
   `Store::lease_is_held` checks the lease id, the token and the expiry.
3. A write that must not land after the lease is lost calls `guard_lease`
   inside its own write transaction. On Postgres it takes a `FOR SHARE` lock
   on the lease row; a lost lease fails the write with `Error::LeaseLost`.
   `guard_lease` is crate-private, so guarded writes are `intent-store`
   methods.
4. Postgres: table `lease`, primary key `(tenant_id, scope, lease_key)`;
   release keeps the row so the token keeps counting. Acquire, renew and
   release take the tenant writer lock with `Fence::LeaseOnly`: no tenant
   owner check, so a tenant takeover neither voids nor fences a lease.
   `postgres_backend_lint` allows `Fence::LeaseOnly` only in
   `postgres/leases.rs`. SQLite: an in-process map with the same rules.
5. `LeaseKeeper` (`intent-store/src/lease_keeper.rs`, re-exported by
   `intent_services::lease_keeper`) renews at half the TTL. Each renewal is
   bounded by the lease's remaining time. When the lease is lost or a
   renewal does not answer before expiry, its `LeaseFence` fires and the
   held work stops. `release` frees the key on a clean stop.
6. Users:
   1. Machine link ownership (scope `"machine-link"`, below).
   2. Tenant ownership (scope `"tenant"`, below).
   3. Delivery claims (scopes `"completion-watch"` and
      `"delegation-group"`, below).
   4. Lifecycle gates (`intent-store/src/lifecycle_leases.rs`, Postgres
      only): scopes `"agent-retirement"`, `"workspace-retirement"`,
      `"archive-fence"` and `"workspace-deletion"`, taken after the
      in-process lock. While the deletion lease is live, it refuses agent
      inserts and user messages from other processes in that workspace.
      The work is fenced (intentd#3835): its store writes run under
      `guard_writes` and fail with `Error::LeaseLost` once the lease is
      lost, and a retry takes the lease again. Limits: a crashed holder, or
      an acquire that was granted and then cancelled, blocks the key until
      the TTL; work outside the store (stopping runtimes, publishing events,
      deleting folders) stops only at the next lease check. SQLite keeps
      the local gates and takes no lifecycle lease.
   5. Single-flight work: `"gitlab-credential-refresh"` (per host, plus a
      version check on the stored refresh token; a token a peer already
      rotated is a transient error, not a disconnect). The former
      `"pr-refresh"` and `"pr-monitor-poll"` scopes are gone, replaced by the
      `"job.pr.refresh"` and `"job.pr.monitor"` job leases.
   6. Background jobs (scopes `"job.<kind>"`, see
      [Background jobs](#background-jobs)): taken only through the job
      store, under the job cap. The token-usage scan is one of them; its
      own `"token-usage-scan"` scope is gone.
   7. Push relay publisher (scope `"push-publisher"`, key `""` — one per
      tenant, TTL 30 s — `PUSH_PUBLISHER_LEASE_TTL`, renewed at half TTL by
      `LeaseKeeper`, [intentd#4262](https://github.com/intent-hq/intentd/pull/4262)):
      held by the runtime-host `push_publisher` background loop
      (`Services::spawn_push_publisher`). The loop publishes to the push relay
      only while it holds the lease (with secret writes guarded by
      `keeper.guard_writes`), steps down immediately if the lease fence fires,
      retries acquire every 30 s (`PUSH_PUBLISHER_LEASE_RETRY`) when another
      process holds it, releases the lease on graceful stop
      (`settings_tasks.closed()`, joined with a 2 s
      `COOPERATIVE_LOOP_STOP_BUDGET` in `stop_loops`), and refuses to start on
      replicas (`refuse_owner_start`).
7. `LeaseKeeper::guard_writes(fut)` makes every owner-checked Postgres
   write inside `fut` guard the lease in its own transaction, so work that
   lost its lease writes nothing late.

Limits:

1. Four of the five loops remaining in `BACKGROUND_LOOPS`
   (`intent-app/src/tenant.rs`: `agent_locks`, `script_output_sweep`,
   `auto_compact`, `execution_context`) do not use leases (`push_publisher`
   holds the `"push-publisher"` lease). The work in the
   [jobs table](#background-jobs) runs as jobs.
2. The SQLite `guard_lease` is a check when the write starts, not a row
   lock. That is enough for one process.

### Background jobs

Background work that any process of a tenant can run is kept as rows of the
`job` table, one per `(kind, job_key)` (`intent-store/src/job_repo.rs`,
Postgres `postgres/jobs.rs`). A row holds the schedule: `period_ms` (NULL for
a one-shot job), `due_at`, `attempt` (runs since the last success),
`last_error`, `last_token` and `last_lease_id` (the run's lease, matched by
`finish_job`, so a run records one result and a restarted process cannot
finish a dead process's run), and `state` (`scheduled` or `dead`). It has no
live lease columns: the lease is the `lease` row `("job.<kind>", job_key)`.

1. `Store::ensure_job` creates the row, due after its first delay, or updates
   only its period, so the due time and attempt survive a restart or a tenant
   takeover. It refuses to change a kind between one-shot and periodic; a
   kind whose shape changes takes a new name.
2. `Store::due_jobs(kinds, limit)` and `Store::next_job_due_in(kinds)` read
   due rows of the given kinds by the store's clock (the database clock on
   Postgres; the wall clock on SQLite, one process per file).
3. `Store::acquire_class_job_lease(kind, key, ttl, JobCap { kinds, cap })`
   acquires the job lease unless the tenant already holds `cap` live leases
   of the class's kinds (`job.<kind>` scopes). Postgres counts them in the
   acquire's own transaction, under the tenant writer lock, so the cap holds
   across processes; SQLite counts them under the in-process lease map's
   lock. (`Store::acquire_job_lease(kind, key, ttl, cap)` counts every job
   lease, for tests, tools, and explicit PR monitor flushes.)
   `Store::acquire_lease` refuses `job.*` scopes, so every job lease is
   capped, and a job lease renews only before its TTL passes, so a lapsed
   one cannot take back a cap place. Every delay is bounded by
   `JOB_DELAY_MAX` (10 years).
4. `Store::start_job(lease, retry_after)` re-checks under the lease that the
   row is still due, counts the attempt, records the lease token and moves
   `due_at` to the retry time. A run that never finishes (crash, lost lease)
   is due again then, as its next attempt, so a crashing job backs off
   instead of spinning every TTL.
5. `Store::finish_job(lease, result)` records `Done` (next due time, attempt
   reset; a one-shot row is deleted), `Failed` (error up to 2 KiB, retry
   time) or `Dead` (one-shot only; kept for diagnostics, never due).
6. `start_job` and `finish_job` guard the job lease in their transaction, so
   a runner whose lease lapsed writes nothing (`Error::LeaseLost`). Job writes
   are owner work: they take the owner fence and refuse a request handle.
7. Delivery is at least once. Every handler must be safe to repeat, and its
   own writes run under `LeaseKeeper::guard_writes`.
8. **Keyed jobs** (`keyed_job_repo.rs`, Postgres `postgres/keyed_jobs.rs`,
   [intentd#4181](https://github.com/intent-hq/intentd/pull/4181),
   [intentd#4257](https://github.com/intent-hq/intentd/pull/4257),
   [intentd#4261](https://github.com/intent-hq/intentd/pull/4261),
   [intentd#4276](https://github.com/intent-hq/intentd/pull/4276),
   [intentd#4283](https://github.com/intent-hq/intentd/pull/4283)). A keyed
   kind has one row per resource. The resource's own write (or a SQL trigger
   on its table) creates, moves and deletes it in the same transaction
   (`ensure_keyed_job` / `ensure_keyed_job_tx`: `due_at = LEAST(due_at, new)`,
   never later, lowers `wake_due_at`, accepts an optional JSON payload
   replacing on conflict, and revives `dead` one-shot keyed rows;
   `delete_keyed_job_tx`; `delete_keyed_jobs_by_kind`). Additional keyed
   helpers support event-driven work and resumes: `ensure_keyed_job_add_member`
   performs an order-preserving deduplicated JSON string-array union on both
   SQLite and Postgres (reviving `dead` rows); `remove_keyed_job_members`
   removes handled members under the job lease's write guard while preserving
   members added during the run (and keeps the row due when `wake_due_at` is
   set); `job_rows_exist` is a read-only batch check for `scheduled` rows of a
   kind; `has_pending_completion_recovery_jobs` checks for scheduled
   `completion.child` / `completion.group` rows with `origin = "recovery"`;
   `set_job_payload_if_unwoken` and `set_completion_child_retry_payload` update
   a running one-shot job's retry payload without clobbering a concurrent wake
   or superseding event. A run whose resource is gone returns
   `JobResult::Remove`, which deletes the row unless a concurrent write lowered
   `wake_due_at` during the run (in which case the row stays due at
   `wake_due_at` so the next run re-reads a recreated resource).
   `jobs.reconcile-keyed` (upkeep, hourly, first at once) runs each
   `KeyedKind`'s two statements (insert the missing rows of active resources,
   delete the rows of gone ones) in one owner write; the kinds are listed in
   `KEYED_KINDS` (`hook`, `pr.monitor`, `pr.refresh`, `completion.child`,
   `completion.group`, `agent.resume` — `agent.resume` prunes orphaned rows
   whose `interrupted_agent` row is resolved or absent).
9. **Wakes are writes.** `Store::wake_job(kind, key)` sets
   `due_at = LEAST(due_at, now)` and lowers `wake_due_at` to `now`;
   `Store::pull_job_due(kind, key, within)` and `ensure_keyed_job_tx` also
   move `due_at` earlier and lower `wake_due_at` to their requested bound.
   `start_job` clears `wake_due_at`, and `finish_job` keeps the row due no
   later than `wake_due_at`: a wake, pull, or resource write during a run
   is never lost (`Done` and `Failed` clamp `due_at` to `wake_due_at`, a
   one-shot row stays for it, and `Remove` keeps the row when `wake_due_at`
   is set). `Services::wake_job` / `pull_job_due` also notify this
   process's runner (`job_wake`); another process sees the row within
   `poll_max`.
10. **Fair due page.** `Store::due_jobs_fair(kinds, per_kind)` returns at
    most `per_kind` due rows of each kind (`ROW_NUMBER() OVER (PARTITION BY
    kind ORDER BY due_at)`, index `idx_job_kind_due`), in turns: every
    kind's oldest, then every kind's second.

**The runner** (`intent-services/src/jobs.rs`, loop in `jobs/runner.rs`). A
`JobHandler` names its job (`JobSpec`: kind, key, class, `JobPlacement`, period
or one-shot, first delay, lease TTL of 60 s by default, `retry_base` of 30 s
by default — `DEFAULT_RETRY_BASE`, lowerable per kind such as 1 s for
agent-class jobs — `max_attempts` of 5 for one-shot jobs, payload;
`JobSpec::keyed(kind, class)` registers a keyed kind's handler without a seed)
and does one run, returning `JobNext::Period`, `JobNext::After(delay)`, or
`JobNext::Remove` (`Remove` from a seeded, unkeyed job is recorded as a
failure). `Services::spawn_job_runner(handlers, JobLimits)` filters out
`JobPlacement::RuntimeHost` handlers when `Services::hosts_runtimes()` is
`false` (node mode, replicas, or a non-host pool runner — enforcement is by
handler registration with no stored placement column, guarded by
`crates/intent-app/tests/job_placement.rs`), seeds every remaining unkeyed
handler's job, then on each pass reads the due jobs of its registered kinds
(`due_jobs_fair`, a page of twice the largest class cap per kind, kinds in
turn). Each job belongs to a class (`JobClass`: `Upkeep`, `Forge`, `Hook`,
`Agent`; `JobCaps` default 2/2/4/4, the tenant total their sum,
[intentd#4257](https://github.com/intent-hq/intentd/pull/4257)) so event-driven
agent wakes and catch-up do not wait behind long sweeps or forge backlogs. For
each job whose class has a free local slot (one semaphore per class; a full
class skips its jobs, the others still run), it acquires the job lease under
the class cap, keeps it with a `LeaseKeeper`, calls `start_job` with the
retry time, and runs the handler on its own task inside `guard_writes`. The
result goes to `finish_job`, then the lease is released. The runner sleeps
until the next due time, clamped to `poll_min` (1 s) and `poll_max` (30 s),
until a run ends, or until this process wakes a job (`job_wake`).

1. **Backoff:** `retry_base` (30 s default, 1 s for `Agent`-class kinds)
   doubling, capped at the period (1 h for a one-shot job), with ±10 % jitter.
   A periodic job never goes dead.
2. **Seeding:** a seed the store refuses for a shape change drops that kind
   with a WARN; the other kinds run. `JobHandler::wanted` (default true) is
   asked once per runner start, before the seed: a handler that is not
   wanted seeds nothing. A job with `JobSpec::with_revive_dead` is made
   `scheduled` again on each runner start when it is `dead`
   (`Store::revive_dead_job`: attempt 0, due after its first delay); a
   pending row keeps its due time and attempts. One-shot startup jobs
   (event-subscription catch-up, completion recovery, and interrupted-agent
   resumes) are seeded by `intent_app::tenant::seed_startup_jobs`
   (`seed_startup_jobs_with_resume` on `intentd`) after `restore_registries`
   and before the job runner starts in both `TenantRuntime::start_with_sweeps`
   and `intentd` main (refused on replicas via `refuse_owner_start`).
3. **Held jobs (lease-expiry wake):** when a pass leaves a due job untaken
   because another runner holds its job lease or the cap has no free place,
   the runner sleeps until the tenant's earliest live job lease lapses
   (`Store::next_job_lease_expiry_in`, any job kind, any process; the
   database clock on Postgres, the in-process lease map on SQLite), clamped
   to `poll_min` and `poll_max`. A lease that lapsed during the pass, or no
   live job lease, gives `poll_min`. A live holder renews before its expiry,
   so the runner finds the job held again and sleeps again. After a failed
   take (a store error, or a job no longer due at its start) or a read
   error, it sleeps `poll_max`, so a write that keeps failing is not retried
   every second. A job of a killed runner therefore runs again soon after
   its lease TTL (60 s), not up to `poll_max` later.
4. **Stopping:** the settings drain stops taking jobs, cancels running
   handlers at their next await and releases their leases within
   `stop_grace` (5 s); a cancelled run records nothing and is due again at
   its retry time. A take the stop cuts short releases its lease too: the
   runner picks the lease id before the acquire and remembers it until the
   run owns the lease, and the stop frees a remembered lease by that id
   (`Store::release_job_lease_by_id`), even one whose acquire committed
   just before the stop ([intentd#4309](https://github.com/intent-hq/intentd/pull/4309)).
   That release is best effort: one the fence refuses, or that does not
   finish within `stop_grace`, leaves the lease to lapse by its TTL.
   A run still going when the grace ends is aborted and keeps its lease
   until the TTL, so no successor runs a job this process may still run.
   `Services::run_job_now` does the same for a call dropped anywhere outside
   its run, from the acquire's commit to the release; a call dropped while
   its run is in flight leaves the lease to lapse by its TTL
   ([intentd#4315](https://github.com/intent-hq/intentd/pull/4315)).
   The tenant's self-fence and a `NotOwner` refusal stop the
   runner. While the tenant is not `open`, the runner takes no job and polls
   every `poll_max`.
5. **Graceful stop:** the runner is held in a `JobRunnerSlot`
   (`intent-app/src/tenant.rs`). `JobRunnerSlot::stop` starts the settings
   drain and waits for the runner to end, so its runs release their job
   leases and the next owner takes those jobs at once. Past
   `2 × stop_grace + 1 s` it aborts the runner, and its leases lapse after
   their TTL. The orchestrator's tenant drain (`ServedTenant::drain`) and the
   desktop daemon's drain call it before they abort the loops, on a close and
   on a hand-off. The self-fence aborts the runner and does not wait for this
   join; the fence refuses the releases.
6. **Replicas** never run jobs: `spawn_job_runner` calls `refuse_owner_start`
   first and returns `None`.

**Shared forge budget** (`intent-store/src/forge_budget_repo.rs`, policy in
`intent-services/src/forge_budget.rs`,
[intentd#4189](https://github.com/intent-hq/intentd/pull/4189),
[intentd#4201](https://github.com/intent-hq/intentd/pull/4201),
[intentd#4206](https://github.com/intent-hq/intentd/pull/4206)). Background
forge jobs draw from a `forge_budget` row per tenant per forge instance
(`forge_key` = `<provider>:<instance base URL>`), a token bucket shared by
every process of the tenant. Each write locks the row in an owner write and
applies one pure transition at the database clock: `take_forge_budget`
refills (`prMonitor.hourlyRequestBudget` per hour, lowered while a quota
probe younger than 5 minutes says `prMonitor.quotaSharePercent` of the probed
remaining quota cannot serve it) and grants the cost or returns `Wait` /
`Paused`; `settle_forge_budget` refunds or charges the difference after the
run counted its HTTP attempts (`request_budget::with_admission_tracking`,
floor `-capacity`; a cancelled run's reservation settles on drop). Capacity
is a tenth of the hourly rate, at least 50 (`FORGE_BUDGET_MIN_CAPACITY`).
Costs: a PR monitor poll 3 (`PR_MONITOR_POLL_COST`), a background PR record
read 4 (`RECORD_READ_COST`, charged per read made by a `pr.refresh` run), a
repository list 40 (`REPOSITORY_LIST_COST`). On-demand forge calls take no
tokens; the probe counts them.

A rate-limited call closes the bucket with `pause_forge_budget` (never
earlier; one WARN on `opened`), a recovered probe reopens it with
`lift_forge_budget_pause` (a compare-and-set on the deadline read), and
`claim_forge_probe` lets one process probe per interval while
`record_forge_probe` shares the result. The rate-limit pause is the row's
`paused_until`, read by every process (`Services::sweeps_rate_limited`,
`pausedUntil` on PR monitor surfaces; a per-process `forge_pause_seen` cache
serves synchronous per-attempt checks). A pause or lift writes the PR
monitors' pause annotation in the same transaction under the row lock, so no
other process's transition can land between them; monitor writes carrying an
earlier pause call `reconcile_pr_monitor_pauses_with_forge`, which sets every
annotation to the deadline in force (none when open) under the same lock. An
empty bucket skips the forge call with no error recorded.

A repository list cannot be starved by small takes. When a take of at least
the list cost (`ForgeBudgetPolicy::hold_min_cost`, the repository list
reservation) is denied, it marks the row with its cost (`waiting_cost`,
`waiting_since`, `waiting_until`). While the mark is live, a smaller take is
granted only if the bucket still holds the list's cost after it (capped at
capacity), so the bucket refills to the list's cost and the list is served at
its next retry. With no list waiting, small takes have the whole bucket. A
granted take at least as large clears the mark. Each denied retry renews it
until its reported wait plus `hold_ttl` (two discovery windows,
`FORGE_LIST_HOLD_TTL`), so a waiter whose process died stops holding small
takes back once the mark expires.

**Jobs today.** A tenant runtime starts one job runner
(`intent_app::tenant::start_job_runner`) with the orchestrator's two store
sweeps (`intent-services/src/retention.rs`) and the shared jobs
(`intent_app::tenant::shared_jobs`). The desktop daemon starts one runner
with the shared jobs only (`start_daemon_job_runner`, no switch). The shared
jobs that need orchestration (`orchestration` admission) do not run in node
mode; there the desktop runner runs only the attachment sweep and the
identity refresh.

| Kind | Handler | Runs on | First run | Next run |
|---|---|---|---|---|
| `store.event-retention` | `EventRetentionJob`: one retention tick with the live `events.streamRetentionHours` and tool-payload settings | orchestrator | 30 s after the row is first seeded | the retention interval for the hours read on that run (period 1 h) |
| `store.idempotency-reap` | `IdempotencyReapJob`: one reap of idempotency keys and usage-rate buckets past their retention | orchestrator | at once | its period, 1 h |
| `store.attachment-idempotency-sweep` | `AttachmentIdempotencySweepJob`: deletes expired attachment idempotency bindings (7-day retention), never the attachment rows | both daemons, node mode too | 30 s after the row is first seeded | its period, 24 h |
| `identity.primary-refresh` (one-shot) | `PrimaryIdentityRefreshJob`: a linked primary principal needs nothing; an unlinked one gets one bounded identity refresh from the selected forge | both daemons, node mode too, only while the daemon holds a forge credential (`wanted`, a local lookup) | at once | none: success deletes the row; a failure backs off and goes `dead` after 5 attempts; revived on the next runner start |
| `usage.token-scan` | `TokenUsageScanJob`: one token-usage reconciliation sweep (watermark skip, zero-regression guard, 50 ms pause between workspaces) | both daemons, with orchestration | 300 s after the row is first seeded | its period, 300 s |
| `workspace.auto-archive` | `AutoArchiveJob`: one sweep with the live `workspace.autoArchiveIdleAfterDays` (0: archives nothing) | both daemons, with orchestration | 180 s after the row is first seeded | its period, 1 h |
| `workspace.auto-retire` | `AutoRetireJob`: one purge sweep with the live `workspace.purgeArchivedAfterDays` (absent: purges nothing) | both daemons, with orchestration | 120 s after the row is first seeded | its period, 1 h |
| `git.root-maintenance` | `GitRootMaintenanceJob`: local git-root maintenance — registers initialized submodules as `source: "auto"` roots, prunes roots whose path vanished (`NotFound`/`NotADirectory` only), backfills NULL `registered_commit_sha`. Covers workspaces active in the last 30 min; first run after start and every 10th covers all (process-local count). No forge calls | both daemons, with orchestration (`Upkeep` class, `RuntimeHost`) | 60 s after the row is first seeded | its period, 180 s |
| `git.tracked-changes-sweep` | `TrackedChangesSweepJob`: prunes stale `tracked_changes` rows after two clean passes (`CleanRows` in process memory, minimum confirmation age `DEFAULT_TRACKED_CHANGES_SWEEP_INTERVAL`, atomic memory commit on uninterrupted pass; per-workspace prune tasks inherit job lease write guards and check `LeaseFence::is_fired()`, [intentd#4260](https://github.com/intent-hq/intentd/pull/4260)) | both daemons, with orchestration (`Upkeep` class, `RuntimeHost`) | 120 s after the row is first seeded (`DEFAULT_TRACKED_CHANGES_SWEEP_START_DELAY`) | its period, 30 min (`DEFAULT_TRACKED_CHANGES_SWEEP_INTERVAL`) |
| `git.auto-commit` (keyed: workspace id, one-shot) | `AutoCommitJob`: commits task-linked working-stage (`unstaged`/`staged`) tracked changes for pending agent ids unioned onto the workspace row on `agent:idle` via `ensure_keyed_job_add_member`; checks `ctx.fence().is_fired()` per agent, skips agents with no working-stage rows before LLM commit-message generation, and removes handled members via `remove_keyed_job_members` under the job lease ([intentd#4276](https://github.com/intent-hq/intentd/pull/4276)) | both daemons, with orchestration (`Upkeep` class, `RuntimeHost`) | at once when `agent:idle` enqueues an agent | one-shot; stays due if concurrent `agent:idle` additions arrive during the run |
| `jobs.reconcile-keyed` | `ReconcileKeyedJobsJob`: reconciles the rows of `KEYED_KINDS` (`hook`, `pr.monitor`, `pr.refresh`, `completion.child`, `completion.group`, `agent.resume`) | both daemons, with orchestration (`Upkeep` class, `Any`) | at once | its period, 1 h |
| `pr.refresh` (keyed: workspace id) | `PrRefreshJob`: refreshes the workspace's linked or discovered PR, then the PR of each git root, in one run; reads draw from the shared forge budget (`workspace` triggers + `jobs.reconcile-keyed`) | both daemons, with orchestration (`Forge` class, `Any`) | at once when the workspace is created or becomes served; within 60 s when reconcile inserts it | the workspace's automatic check interval (idle tiers); during a rate-limit pause, `min(pause left, interval)` + up to 10 % jitter; period 15 min caps failure retry |
| `pr.monitor` (keyed: `<provider>:<instance>/<project>#<n>`) | `PrMonitorPollJob`: polls one distinct monitored PR across all active sibling monitors, cancels owner-gone monitors without forge calls, draws from `forge_budget` (cost 3), performs stateless catch-up from stored `lastPolledAt`, and persists queued-wake replacement records on `pr_monitor` (`pr_monitor` triggers + `jobs.reconcile-keyed`) | both daemons, with orchestration (`Forge` class, `RuntimeHost`) | at once on monitor insert | effective PR interval (fastest interested workspace idle tier, floor `pollSeconds`), or deferred on empty budget / list hold / pause |
| `hook` (keyed: hook id) | `HookRunJob` (`intent-svc-runtime::hook_jobs`): runs one active background hook inline under a 90 s job lease, writes owner wakes to `hook.pending_wake` (`hook` write + `jobs.reconcile-keyed`); a run's outcome (run count, logs, carried state, error, dispatch count, next run or terminal state, wakes) is one guarded write (`Store::record_hook_run`, [intentd#4306](https://github.com/intent-hq/intentd/pull/4306)), so a stop mid-record never leaves the count and the state apart | both daemons, with orchestration (`Hook` class, `Any`) | at schedule time (after validation) | next cadence fire, capped at `expiresAt`; deleted on terminal transition |
| `hook.wake-outbox` | `HookWakeOutboxJob`: redelivers persisted `hook.pending_wake` entries older than 60 s (`HOOK_WAKE_REDELIVERY_AGE`) using deterministic wake ids | both daemons, with orchestration (`Upkeep` class, `Any`) | at once | its period, 5 min (`HOOK_WAKE_OUTBOX_PERIOD`) |
| `completion.child` (keyed: child agent id, one-shot) | `CompletionChildJob`: delivers ungrouped completion wakes and startup completion recovery under `completion-watch` leases and deterministic wake ids (`completion-wake:<watch>`, [intentd#4261](https://github.com/intent-hq/intentd/pull/4261)) | both daemons, with orchestration (`Agent` class, `RuntimeHost`, `retry_base` 1 s) | at once on child completion event or `seed_startup_jobs` | one-shot; `PendingScriptWake` defers `0.5 s .. 5 s`, contended claim retries in 1 s, failures use 1 s retry base |
| `completion.group` (keyed: group id, one-shot) | `CompletionGroupJob`: delivers aggregated `after_all` delegation-group wakes under `delegation-group` leases and deterministic wake ids (`completion-group-wake:<group>`, [intentd#4261](https://github.com/intent-hq/intentd/pull/4261)) | both daemons, with orchestration (`Agent` class, `RuntimeHost`, `retry_base` 1 s) | at once on group seal, grouped child completion, or `seed_startup_jobs` | one-shot; deleted in `settle_delegation_group_after_delivery` / `delete_delegation_group` |
| `event-subscription.catch-up` (keyed: subscription id, one-shot) | `EventSubscriptionCatchUpJob`: scans `events_after` in pages for a restored subscription lagging the event log head, delivers at most one wake (`event-sub-wake:<subscription>:<to_seq>`, capped at 200 events plus `and N more`), and advances `delivered_seq` under the job lease ([intentd#4263](https://github.com/intent-hq/intentd/pull/4263)) | both daemons, with orchestration (`Agent` class, `RuntimeHost`, `retry_base` 1 s) | at once from `seed_startup_jobs` when `delivered_seq` lags log head | one-shot; chains newer events via `next_to_seq` while preserving any unfinished `(from_seq, to_seq]` range |
| `agent.resume` (keyed: agent id, one-shot) | `AgentResumeJob`: resumes one pending interrupted agent (excluding `node_restart` rows) through `settings_tasks.spawn_draining`; defers 1 s behind pending startup completion recovery (`has_pending_completion_recovery_jobs`), deletes the row before `startupRecoveryFailed` on normal failure/hold, and preserves the row for takeover on lease/ownership loss or graceful shutdown ([intentd#4283](https://github.com/intent-hq/intentd/pull/4283)) | both daemons, with orchestration (`Agent` class, `RuntimeHost`, `retry_base` 1 s) | at once from `seed_startup_jobs` / `seed_startup_jobs_with_resume` when resume-on-start/claim is enabled (cleared via `delete_keyed_jobs_by_kind` when disabled) | one-shot; defers 1 s while completion recovery rows are pending; retries with 1 s base on lease/ownership loss |

1. **Repeats are safe.** The store sweeps delete by cutoff in bounded
   batches, so a repeated run deletes nothing extra. A refresh writes the
   profile the forge returns. Each archive takes the per-workspace
   `"archive-fence"` lease, and a retired workspace is not due again, so a
   repeated or overlapping pass archives or purges nothing twice.
2. **Failures.** A failed store sweep is logged at WARN and the run still
   succeeds. The archive and purge sweeps log and count each failed
   workspace, and the run still succeeds.
3. **Writes under the job lease.** The scan's tally write, each archive and
   each purge flip run on a store writer task that inherits the job lease's
   write guard (`inherit_lease_write_guards`). On Postgres, a run whose job
   lease was lost writes nothing (`Error::LeaseLost`), and the sweep stops
   before the next workspace. The archive and purge sweeps also stop once
   the job fence fired or the drain began. A run that the runner drops does
   not cut a started archive or purge short: it ends on its own task.
4. **Steps after the commit.** Once an archive or a purge flip has
   committed, its later steps do not guard the job lease (an archive's
   cleanup guards only the archive fence; a purge's later steps run with no
   caller lease guard). A lost job lease therefore cannot leave a
   workspace archived with its monitors still live, or retired with its
   agents not stopped or its folder still on disk.
5. **Cadence across restarts.** The job rows keep their due times, so the
   cadence survives a restart or a takeover: an overdue job runs on the
   next holder's first pass. A daemon that restarts often no longer runs
   each sweep a fixed time after every start, and a daemon that runs for
   weeks sweeps attachment bindings daily, not only at start. The token
   scan's per-workspace watermarks are in memory, so the first scan after
   any start tallies every active workspace again.
6. **Desktop sweeps.** The desktop daemon still runs its own event
   retention and idempotency reaper loops, which also run SQLite vacuum and
   optimize.
7. **Direct event triggers (`Services::agent_completion_triggers`).** Every
   publish of `agent:idle`, `agent:failed`, `agent:deleted`, and `agent:retired`
   flows through `Services::publish_agent_event` or
   `Services::publish_agent_mutation_event`, which directly calls
   `Services::agent_completion_triggers` after the publish returns (never via a
   broadcast-ring subscription, so a lagged bus cannot drop a trigger). That
   choke point writes `completion.child` / `completion.group` rows
   ([intentd#4261](https://github.com/intent-hq/intentd/pull/4261)) and, on
   `agent:idle`, calls `Services::refresh_prs_on_agent_idle`
   ([intentd#4274](https://github.com/intent-hq/intentd/pull/4274)) and
   `Services::trigger_auto_commit_on_agent_idle`
   ([intentd#4276](https://github.com/intent-hq/intentd/pull/4276)) to pull
   `pr.refresh` / `pr.monitor` rows due or union the agent id into the
   workspace's `git.auto-commit` row.
8. **Completion recovery, interrupted-agent resumes & startup ordering.**
   `prepare_startup_completion_recovery` restores the in-memory watch and group
   registries before listeners open, and `seed_startup_jobs`
   (`seed_startup_jobs_with_resume` on `intentd`) seeds `completion.child`
   (`{"origin":"recovery","watchIds":[...]}` — a live event arriving on a
   scheduled recovery row attaches `event` without downgrading
   `origin: "recovery"`, so restored watches keep the boot rule),
   `completion.group` recovery rows, lagging `event-subscription.catch-up`
   rows, and — when resume-on-start/claim is enabled — one `agent.resume` row
   per eligible pending `interrupted_agent` row (excluding `node_restart` rows,
   which wait for their execution node to reconnect; cleared via
   `Store::delete_keyed_jobs_by_kind` when disabled,
   [intentd#4283](https://github.com/intent-hq/intentd/pull/4283)) before the
   job runner starts. `agent.listInterrupted` hides any pending interrupted
   agent with a scheduled `agent.resume` row (`Store::job_rows_exist`),
   replacing the process-local `startup_resume_candidates` set across processes
   (including replicas). Each `agent.resume` run checks
   `Store::has_pending_completion_recovery_jobs` and defers with
   `JobNext::After(1 s)` while any `completion.child` or `completion.group`
   recovery row is still scheduled, keeping completion recovery ahead of agent
   resumes across restarts and takeovers. The claimed resume executes inside
   `settings_tasks.spawn_draining` (without inheriting the job-lease write
   guard so graceful shutdown can release `LeaseKeeper` without failing
   `reset_interrupted_resolution`; the tenant lease and atomic
   `set_interrupted_resolution` CAS protect the claim and rollback until
   `ServedTenant::drain` finishes): a normal failure or unattended hold deletes
   the `agent.resume` row (under the job lease write guard) before publishing
   `agent:updated` (`startupRecoveryFailed: true`) and finishes without retry,
   while lease/ownership loss (`LeaseLost` / `TenantClosed` / `NotOwner` /
   fired fence) or graceful shutdown (`is_settings_shutting_down()`) returns
   `Err` without deleting the row or publishing `startupRecoveryFailed`,
   leaving it for the next owner to resume exactly once. The legacy startup
   resume sweep (`run_startup_resume_sweep`, `resume_startup_candidates`,
   `prepare_startup_resume`, `StartupResumeCandidates`,
   `startup_resume_candidates`, `struct Recovery`,
   `TenantRuntime::resume_interrupted`, `TenantRuntime::recovered`,
   `TenantRuntime::drain_reconcile`) is deleted (guarded by
   `agent_resume_job::tests::gone_guards_for_slice_4e`). For completion
   delivery, the job lease (`job.completion.child` / `job.completion.group`)
   keeps each run single-flight, while the existing `completion-watch` and
   `delegation-group` delivery claims and deterministic wake ids remain the
   exactly-once fence across both job and direct non-job paths.
9. **What stays outside jobs on purpose & loop count after slice 4.**
   - **Push publisher (`push_publisher`):** stays a runtime-host loop in
     `BACKGROUND_LOOPS` under the `"push-publisher"` store lease
     ([intentd#4262](https://github.com/intent-hq/intentd/pull/4262)); it is a
     live projection of workspace/agent state with no durable job obligation,
     and the lease prevents double-sending signed facts and alerts during
     hand-off overlap.
   - **Machine redial (`resume_exposed_machines`):** stays a runtime-host
     startup step (no job). Each machine's `"machine-link"` lease
     (`LeaseLinkOwnership`) already enforces one holder per machine and the
     connector retries with backoff; on takeover, the old owner's self-fence
     closes its links (`on_machine_links`) and the new owner's start claims
     each link lease once ([intentd#4262](https://github.com/intent-hq/intentd/pull/4262)).
   - **Script registry restore (`hydrate_scripts`):** stays a runtime-host
     startup step in `restore_registries` (loads persisted script definitions
     into local process memory).
   - **Agent locks (`agent_locks`):** stays a runtime-host loop in
     `BACKGROUND_LOOPS` ([intentd#4276](https://github.com/intent-hq/intentd/pull/4276));
     computes and publishes `changes:agent-locks` snapshots from local
     event-bus activity.
   - **Live event subscription delivery (`heal_event_subscriptions_on_startup`):**
     per-subscription bus tasks stay on the runtime host for live events
     (advancing `delivered_seq` monotonically after contiguous delivery, held
     back while catch-up is pending or after a failed batch), while
     `event-subscription.catch-up` handles startup/takeover backlog
     ([intentd#4263](https://github.com/intent-hq/intentd/pull/4263)); with
     `INTENTD_NATS_URL` set, live delivery also covers replica writes
     ([NATS event fabric](#nats-event-fabric)).
   - **Auto-compact (`auto_compact`):** stays a runtime-host loop in
     `BACKGROUND_LOOPS` (polls every 30 s to compact large idle agents shortly
     before prompt-cache expiry).
   - **Loop count:** after slice 4 (`completion_delivery`, `idle_pr_refresh`,
     `auto_commit`, and `tracked_changes_sweep` deleted), `BACKGROUND_LOOPS`
     has **5** loops (`LOOPS = 5`: `push_publisher`, `agent_locks`,
     `script_output_sweep`, `auto_compact`, `execution_context`;
     `UPKEEP_LOOPS = 1`, `TENANT_LOOPS = 6` including `JOB_RUNNER_LOOPS = 1`).

Limits: only the process that started the tenant runtime runs jobs, so jobs
do not yet spread across processes; a pool of non-owner runners needs a job
write role (a fence that checks the tenant state and the lease guard, not the
owner). Worktree- and runtime-bound kinds (`git.root-maintenance`,
`git.tracked-changes-sweep`, `git.auto-commit`, `pr.monitor`,
`event-subscription.catch-up`, `completion.child`, `completion.group`,
`agent.resume`) are
gated to runtime hosts by `JobPlacement::RuntimeHost` registration; `workspace.auto-archive`
and `workspace.auto-retire` still touch local worktree paths
(`archive_script_gates`, folder removal) until shared checkout/object storage
lands. There is no process-wide cap across tenants and no priorities beyond
per-class caps (`JobCaps`) and the shared forge budget. Due rows of a kind with
no handler are skipped; remove a kind's rows when its handler goes.

### Tenant ownership as a lease

1. The tenant owner holds the lease `(tenant, "tenant", "")`. Its token is
   the tenant epoch. The `tenant_lease` table and the owner and epoch
   columns of `tenant_writer` are gone.
2. An owner-only write reads the tenant lease in the statement right after
   the writer lock (no extra round trip) and fails with `NotOwner` when this
   process does not hold it. A writer that is not at `READ COMMITTED` fails
   closed.
3. The generic lease API refuses the scope `"tenant"`; only `claim_tenant`
   and `TenantLeaseKeeper` (`postgres/lease.rs`) use it.
   `TenantLeaseKeeper` is a `LeaseKeeper` with a fence margin: it renews
   halfway to the fence deadline. `SelfFence` stops work in the same order
   as before.
4. A tenant takeover does not void or fence leases in other scopes.

Limit: `postgres/lease.rs` still holds the tenant claim, the owner check
(`ClaimSlot`) and the keeper bridge; it is not yet a thin adapter.

### Tenant state

1. `tenant_writer.state` is `open`, `closing` or `closed`
   (`intent-store/src/tenant_state.rs`, intentd#3836). Every writer reads
   it while it holds the writer lock it already takes, in the existing
   statement that follows the lock (the one that reads the tenant lease),
   so the check adds no query, whoever holds the tenant lease.
2. `open`: writes run. `closing`: a write in flight when the state moved
   commits (the move waits for its row lock); every later write fails with
   `Error::TenantClosed`. `closed`: the tenant's work has stopped too.
3. `Store::move_tenant_state` moves to `closing` from `open`, to `closed`
   from `closing`, and back to `open` from any state. A move from another
   state changes nothing and reports the state it found, so a tenant
   reopened during a stop stays open.
4. A graceful orchestrator stop runs in this order: drain the tenant's work
   while it is still `open` (agent checkpoints are written during the
   drain), try to move it to `closing`, self-fence and stop, try to move it
   to `closed`, then release the tenant lease. Starting a tenant moves it to
   `open`. The moves are best effort: the move to `closing` has a 3 s budget
   and the move to `closed` 1 s; a failure or timeout is logged, and a
   tenant that already lost its lease skips them, so an error, a timeout or
   a lost lease can leave the tenant in another state.
5. **Graceful hand-off** (intentd#4100, off by default): with
   `INTENTD_SERVER_HANDOFF` set to `1` or `true`, a Ctrl-C or SIGTERM
   hands each cleanly stopped tenant off instead of closing it. The
   orchestrator reads the switch once at start; `0`, `false` or unset
   closes, and another value is a startup error that claims nothing. The
   order: stop the replicas this process serves, drain each tenant (the job
   runner stops on its own before the loops are aborted), do not move to
   `closing`, fire the fence and wait for the work to stop, then release
   the tenant lease with the tenant still `open`. A replica's lease watcher
   reads the released lease as free on its next poll and claims it through
   the normal reclaim; the lease decides a race. With no replica, the
   stopping owner exits at once and the next start claims the lease at
   once. A tenant whose fence fired for another reason keeps its lease
   until the TTL. To close a tenant on a fleet that hands off, stop with
   the switch off.
6. SQLite: always open; a move is a no-op.

Limits:

1. The event bus logs `TenantClosed` refusals at error level during the
   window between `closing` and the fence; only `NotOwner` is treated as
   expected there.
2. Owner-disk state does not move with the lease: head's git hub
   repositories, receive-hook state and head checkouts are under the
   owner's tenant directory. A replica on another host that becomes the
   owner does not have them, after a hand-off as after a crash reclaim.
   Shared storage for the tenant directory prevents this.

### Delivery claims as leases

1. A completion watch or delegation group is delivered under a lease
   (scope `"completion-watch"` or `"delegation-group"`, key = row id, TTL
   30 s, `DELIVERY_CLAIM_TTL`) held by a `LeaseKeeper` while the delivery
   runs. A process that finds the lease held retries later.
2. A crashed holder's lease expires, and another process delivers. A
   tenant takeover does not reset a live delivery lease.
3. The `claim_epoch` and `claim_token` columns are gone. A settled row
   retires its lease (`retire_lease`, which refuses the `"tenant"` scope).

The durable wake write is guarded by the delivery lease (intentd#3810).
On Postgres a queued wake stays hidden from the queue drain until its
guarded sync commits, and a direct send guards its message append; if the
lease is lost before that commit, the wake is not written. Strict watch
registration guards its pair lease in the insert and retries.

Limits:

1. The guard covers the wake's durable write only. Once it commits, a later
   lease loss does not undo it: the claim is not carried into later
   workers, requeues or drains, event publication and worker start run
   after the commit, and the watch is retired in a separate guarded
   transaction. If that settlement fails, it retries under the stable wake
   id, which keeps the wake from being sent twice.
2. On SQLite the enqueue is a held check followed by the normal
   write-through, which is enough for one process.
3. Delivery keeps an in-memory armed check before it reads the stored
   watch, because watch persistence is best effort and a missing row is
   ambiguous.

### Machine link ownership on leases

1. `LeaseLinkOwnership` (`intent-node-connections/src/ownership/leased.rs`,
   scope `"machine-link"`) holds one lease per machine link. A claim first
   acquires or reuses the lease (its own committed write), then advances
   the link generation in a separate write transaction guarded by that
   lease. A failed generation update does not undo the acquisition: the
   lease stays held until it is released or expires. The link epoch is the
   lease token.
2. The welcome record and every journal ack guard the lease in their own
   transaction, so a process that lost the link cannot record either late.
3. A lost lease (keeper fence) closes the link. A stopping connector
   releases the lease only if it made the latest claim (same `LeaseOwner`
   and generation), so a replaced connector cannot release its
   replacement's link.
4. The orchestrator turns it on for each tenant before the first connector
   starts (`RemoteServicesExt::use_leased_link_ownership`). The desktop
   keeps `LocalOwnership`.

Limits:

1. Re-adding a machine with its current credential leaves a probe claim as
   the latest one, so an idle connector can keep the lease until its next
   dial or stop.
2. Link ownership no longer needs the tenant lease, but `serve_tenant`
   still starts connectors only in the tenant owner.

### Settings and the GitLab pair in the store

1. `SettingsDocumentStore` is the persistence seam for `SettingsRegistry`.
   `SettingsRegistry::load_from_store` builds a store-backed registry. The
   file backend (desktop) does not change.
2. Postgres table `tenant_config` holds the body and a revision.
   `TenantConfigStore::compare_and_set(expected, body)` returns `Written(rev)`
   or a conflict. A lost race is `Error::Conflict` (-32005).
3. `settings_store_follower` applies newer revisions through
   `Services::apply_stored_settings_reload`. This sends the same hooks and
   `settings:changed` as a file edit. It reads the revision as soon as a
   `settings:changed` (or a lag marker) reaches its bus: with the
   [NATS event fabric](#nats-event-fabric) on, another process's change lands
   at once, and with NATS down the fabric's log poll still brings the event.
   A poll every 2 s (`DEFAULT_POLL_INTERVAL`; `INTENTD_SETTINGS_POLL_MS`
   overrides it) is the fallback without the fabric or for a lost event
   ([intentd#4387](https://github.com/intent-hq/intentd/pull/4387)).
4. `FileSecretStore::with_backend` puts the GitLab pair in `TenantSecrets`
   rows, not in `secrets.json`.
5. `serve_tenant` (`intentd-server/src/serve.rs`) uses `TenantSettings`
   and `TenantSecrets`. The follower stops on fence.

Limits:

1. **A `settings.update` that loses the race returns `Conflict`.** The
   registry tries to adopt the winning revision before it returns, so an
   immediate retry usually lands. The catch-up is best effort: if its read
   fails or another write lands, the follower adopts the revision on the
   next `settings:changed` or poll instead. There is no automatic retry.
2. `ConfigWatcher` refuses a store-backed registry.

Boot migrations still run for a store-backed registry: `recover_tenant`
(`intentd-server/src/serve.rs`) calls `run_boot_settings_migrations`,
and `SettingsRegistry::strip_legacy` writes through the store backend
(`write_document`).

### Agent queues from the store

1. `Store::sync_agent_queue(agent, rows, claims)` writes the queue. On
   Postgres, if the stored version moved, it does a 3-way merge of this
   process's change onto the stored rows under the tenant writer lock.
   Claimed ids that another process removed first come back as `lost`.
2. `Store::refresh_agent_queue(agent, local)` merges stored rows into memory
   when the version moved. On SQLite both are a plain replace or a no-op.
3. `persist_queue_snapshot` syncs and adopts the merged result.
   `agent.getQueue` refreshes first.
4. The single-entry drain and the flush drain use `claim_queue_pop` and drop
   lost entries. If the claim write fails, `claim_queue_pop` puts the
   entries back and delivers nothing. Shutdown reconcile syncs.

Open items:

1. `send_queued_message(s)_now`, the recovery redrive and the agent manager
   pops in rehydrate do not claim yet. They can double-deliver across
   processes.
2. A crash between the drain and the user-row write loses the entry. A
   kept claimed row needs a schema change.
3. A cancel answers from memory. It can report success for an entry that
   another process is already delivering.
4. `has_ready_to_send`, diagnostics and event snapshots read memory. Nothing
   starts a drain on one process when another process enqueues.
5. `move_agent_queue` still uses compare-and-swap and fails on a stale
   version.
6. `queue_submission_order` can overlap across processes. Order uses row
   position, so only metadata is affected.
7. After a failed claim write, nothing reschedules that agent's drain. The
   entry waits for the next drain trigger.

## Owner work vs request writes (orchestrator mode)

**Status:** replica mode works behind two switches, for test deployments
only. The write role ([intentd#3859](https://github.com/intent-hq/intentd/pull/3859)),
the gate conversions in the table below, the
[request-write scope](#request-write-scope) and [replica mode](#replica-mode)
are merged. With `INTENTD_SERVER_REQUEST_WRITES=1`, the orchestrator
runs 46 allow-listed RPCs inside the request-write scope. With
`INTENTD_SERVER_REPLICA=1` as well, a process serves a tenant whose
lease another process holds, runs none of its owned work, and refuses what it
cannot serve. Both switches are off by default, and then every RPC runs in
the tenant owner. Phase 1 of the [tenant router](#tenant-router-phase-1) routes
every client to the tenant's lease holder (replicas act as warm standbys);
spreading clients across replicas waits for phase 2. It applies only to the Postgres store
(`intentd-server`). The desktop daemon (SQLite, one process per
database) does not change.

Today one process owns a tenant. It holds the tenant lease (scope
`"tenant"`; `intent-store/src/postgres/lease.rs`: `Store::claim_tenant`,
`TenantLeaseKeeper`), and every write checks the owner fence
(`PgStore::begin_write` → `begin_write_as(Fence::Check)` →
`ClaimSlot::check` in `postgres/mod.rs` and `lease.rs`). This section
describes how the fence narrows: owned work keeps the lease, and request
writes can come from any process.

Inputs:

1. The [process-local state snapshot](./orchestrator-state-snapshot.md)
   (one row per `Services` field and per tenant loop, taken 2026-11-25). It
   lists 35 `gate`, 31 `owner` and 45 `volatile` fields, and 25 `owner` loops.
2. Leases: `Store::acquire_lease`, `renew_lease`, `release_lease`,
   `guard_lease` and `LeaseKeeper` (`intent-store/src/lease_repo.rs`,
   `lease_keeper.rs`, `postgres/leases.rs`), used by
   `spawn_token_usage_scan_loop`, machine link ownership, tenant ownership
   and delivery claims.

For all seams and their limits, see
[Stateless orchestrator groundwork](#stateless-orchestrator-groundwork).

```mermaid
flowchart LR
  O[Owner process: holds lease] -->|owner role: fence check| W[(tenant_writer row lock)]
  R[Request replica: no lease] -->|request role: no owner check| W
  W --> G[Per-row guard: row lock, version CAS, claim, unique key]
  G --> T[(Tenant rows + event row_seq)]
  O --> L[Owned work: loops, machine links, receive hooks]
```

### What keeps the tenant lease

The lease stays for work that assumes one runner per tenant. Each item
moves off the lease only when it gets its own claim.

| Owned work | Where | Why it needs one owner |
|---|---|---|
| Tenant lease bookkeeping | `lease.rs`: `claim_tenant`, `TenantLeaseKeeper` | It is how the fence changes. |
| Tenant loops not on leases or jobs | `intent-app/src/tenant.rs` (`BACKGROUND_LOOPS`, 5 loops total): `agent_locks`, `script_output_sweep`, `auto_compact`, `execution_context` (`push_publisher` holds the `"push-publisher"` lease, [intentd#4262](https://github.com/intent-hq/intentd/pull/4262); `completion_delivery`, `idle_pr_refresh`, `auto_commit`, and `tracked_changes_sweep` moved to jobs/direct triggers) | Two runners would double local snapshots, disk sweeps, or compactions. |
| Job runner (`start_job_runner`) | `intent-app/src/tenant.rs` (`shared_jobs`, `seed_startup_jobs`); jobs in `intent-services/src/retention.rs`, `token_usage_scan.rs`, `auto_archive.rs`, `auto_retire.rs`, `git_root_maintenance.rs`, `tracked_changes_sweep.rs`, `auto_commit.rs`, `pr_refresh_job.rs`, `pr_monitor_job.rs`, `completion_jobs.rs`, `event_subscriptions.rs`, `agent_resume_job.rs`, `intent-svc-runtime/src/hook_jobs.rs` and others | Each job takes its own lease (and `RuntimeHost` kinds register only on runtime hosts), but only the process that started the tenant runtime runs the runner today; a replica refuses it. See [Background jobs](#background-jobs). |
| Startup rehydration | `restore_registries` (`heal_event_subscriptions_on_startup`, `hydrate_scripts`, `hydrate_context_usages`) and `seed_startup_jobs` | They start live delivery tasks, populate local registries in this process, or seed one-shot startup jobs. (`reconcile_startup_completions` moved to `seed_startup_completion_jobs` + `completion.child` / `completion.group` jobs, [intentd#4261](https://github.com/intent-hq/intentd/pull/4261).) |
| Machine links (start only) | `resume_exposed_machines` | Each link holds its own lease (`LeaseLinkOwnership`), but connectors still start only in the owner. |
| Git receive hooks | head's git hub, installed by `serve_tenant` (`intentd-server/src/serve.rs`; test `tests/node_git_hooks.rs`) | Hub repositories are on the owner's local disk. |
| In-memory timers and runtimes (`owner` fields) | `hold_release_timers`, debouncers, `pending_workspace_deletes`, `pty`, `mcp_hub`, `event_bus` | State is only in this process memory. (`completion_delivery_retries` moved to `completion.child` / `completion.group` job retries, [intentd#4261](https://github.com/intent-hq/intentd/pull/4261).) |

Rules:

1. An owned item leaves the tenant lease only after it holds its own
   lease (`acquire_lease(scope, key, ttl)` with a `LeaseKeeper`, or a job
   lease). Machine links, delivery claims and the
   [background jobs](#background-jobs) do this.
2. A request replica starts no owned work. It does not call
   `start_background` and does not dial machines.

### What a request write checks instead

A request write is a write made while serving a client RPC. It does not use
owner memory and does not need the lease.

1. **The writer lock stays.** Every write still takes `lock_tenant_writer`.
   The `row_seq` trigger refuses an insert unless `intent.writer_tenant` is
   set under the lock, so the lock keeps commit order equal to seq order.
   One tenant still has one writer at a time across all processes.
2. **No owner check.** The request role ignores `owner_instance` and
   `epoch` on the locked `WriterRow`. An owner takeover does not refuse
   request writes.
3. **A per-row guard.** Each write that today relies on an in-process gate
   uses the target mechanism in the table below.
4. **Claims name the lease, not the tenant.** A write for claimed work
   checks its own lease (`guard_lease`: lease id + token).
5. **Events commit with the row.** A write whose event order matters
   inserts its event in the same transaction (`insert_events_seq`, which
   delegates to `insert_events_linked`). Today the
   bus batching writer commits events in a separate transaction, so seq order
   can differ from row order.
6. **Owner-only tables refuse it.** Lease rows, link ownership rows and
   receive-hook state accept only owner writes.

### Write role per store handle

The role is a property of one store handle. It is not shared tenant state,
so one process can hold an owner handle for its loops and a request handle
for its RPCs. The `ClaimSlot` stays shared in `tenant_registry::TenantState`.

1. `pub enum WriteRole { Owner, Request, Unclaimed }`, held in a new
   `PgStore.role` field (not in `TenantState`).
2. Opens set it:
   1. `Store::open_postgres_owned` / `try_open_postgres_owned` → `Owner`.
   2. `Store::open_postgres` → `Unclaimed` (today's rule: writes only while
      no process ever claimed the tenant; admin and repair tools keep it).
   3. New `Store::open_postgres_request(pool, tenant, options, OrchestratorOnly)`
      → `Request`.
   4. New `Store::request_writer(&self) -> Store`: a clone with
      `WriteRole::Request`, for an owner process's RPC path.
3. `Fence` gains `Request`. `begin_write()` calls
   `begin_write_as(self.role.fence())`: `Owner` and `Unclaimed` map to
   `Fence::Check`, `Request` to `Fence::Request`.
4. `Fence::Request` takes the lock and skips the owner comparison only in a
   process that holds no claim. A request handle in a process that holds a
   claim (such as the owner's `request_writer()`) still compares the owner,
   so its writes stop at a takeover.
5. New `begin_owner_write()`: refuses a request handle with
   `Error::NotOwner`, then runs `Fence::Check`. `Unclaimed` passes, so admin
   and repair tools keep today's rule. Owner-only writes use it: lease rows,
   tenant claims and state moves, and machine link ownership (`nodes.rs`).

A process may use a request handle for an RPC only when every gate that RPC
touches is converted, and the `volatile` state it reads is in the database.

### Request-write scope

The scope lets the owner process serve allow-listed RPCs with the request
role, so each one is proven safe before a replica serves it.

1. **Scope.** `intent_core::request_scope` is a task-local scope. The router
   sets it in `prepare_message` around `dispatch`, only when the switch is on
   and the method is request-safe. `scope()` returns the request future
   directly, so the stack does not grow. Inside the scope an owner Postgres
   handle writes as `WriteRole::Request` (`PgStore::write_role`). In a process
   that holds a claim the request fence still compares the owner, so a scoped
   write stops at a takeover. Owner-only store work (`begin_owner_write`,
   lease and tenant writes, link ownership rows) refuses any handle with
   `NotOwner`. SQLite only logs.
2. **Labels.** `intent-transport/src/request_role.rs` gives every router
   method one label: `RequestSafe`, `OwnerOnly` (the default) or `ReadOnly`.
   A golden test fails on a method without a label. Counts: 46 RequestSafe,
   263 OwnerOnly, 176 ReadOnly (485 methods).
3. **Tripwire.** `request_scope::owner_local(gate)` records each
   process-local gate a scoped request reaches. Every process-local
   `Services` field is a `ProcessLocal<T>`, whose `Deref` records the hit, so
   no access path is missed. Golden inventories
   (`intent-services/src/request_role_inventory.rs`, `tenant_registry`)
   classify every `Services`, `EventBus`, `TenantState` and `PgStore` field.
   Spawns go through `spawn_detached` (records a hit) or
   `spawn_daemon_carrying_scope` (work that finishes the request's own write);
   a lint refuses a raw `tokio::spawn`.
4. **Proof per method.** A method becomes `RequestSafe` only with a fixture
   in `intentd-server/tests/request_write_scope.rs`
   (`request_safe_methods_touch_only_shared_gates`): no owner-only write, no
   tripwire hit, at least one write opened. A two-process probe checks that a
   held scoped write is refused with `NotOwner` after a takeover and the row
   is unchanged. `read_only_methods_open_no_write` runs every `ReadOnly`
   method in the scope and fails on any write.
5. **CI.** Every PR runs the fixtures, the binary end-to-end test
   (`request_writes_e2e`, switch on and off, fails on a tripwire warning)
   and, in the `store-postgres` job, the orchestrator suites that serve a
   tenant's clients again with the switch on. The two-process gate suites call
   `Services` directly, so the switch does not change them.

Request-safe methods, by family:

| Family | Methods | Why it is safe |
|---|---|---|
| Workspace row | `workspace.update` (not `archived`, `status` or `repositoryPath`, which run as the owner), `setAutoCommit`, `markSeen`, `dismissAttention` | One row write under the tenant writer lock |
| Notes, tasks, comments, primitives | 30 methods, including `note.list` (default notes are an insert-if-absent) and `task.assignAgent` | Note `rev` CAS; idempotency reservation rows; task projections in the baseline CAS |
| Workspace context, members, invites | `workspace.updateContext`, `updateUiContext`, `members.add`, `members.setRole`, `invite.revoke` | Guest cap, credential and role checks run inside the write |
| Discussions | `discussion.rename`, `react`, `delete` | Role, participant and reaction-version checks run inside the write |
| Other rows | `host.invite.revoke`, `agent.markSeen`, `app.storage.set`, `app.storage.delete` | The join re-checks `revoked_at`; the seen marker is a compare-and-set; a storage write checks that the app's stored record still approves the session's bundle |

Everything else stays owner work. The reasons: processes and disk (git,
files, scripts, terminals, search, MCP servers, asset files, app fs and
exec), the agent runtime (agent turns, queues and wakes, discussion
send/stop/retry, hooks, PR monitors), process-local state the write depends
on (settings, provider profiles, push links), lifecycle leases (archive,
delete, retire, repository captures), presence (desktop, browser tabs,
transport revocation on member removal) and external-only writes (forges,
Linear, Sentry). `app.fs.list`, `read`, `stat` and `app.secrets.list` are
owner work because each call writes an audit row.

Accepted process-local state. A scoped request may read these
(`ACCEPTED_OWNER_LOCAL`). On the owner each is correct, because every agent
runs and every home setup opens there. A [replica](#replica-mode) does what
the table says. Its rerun of every request-safe fixture
(`request_safe_methods_run_on_a_replica`) allows only `event_writer`,
`event_fanout` and `line_attribution_recompute`.

| Gate | On a replica |
|---|---|
| `event_writer` | Accepted with a limit. The writer task appends the event as a request write of that process, after the domain write commits, so events from two processes can reach the log out of row order. The event chain gives every reader the log's commit order; moving the append into the request's own write is not built |
| `event_fanout` | Accepted. With `INTENTD_NATS_URL` set, every process's clients see all of the tenant's events ([NATS event fabric](#nats-event-fabric)). Without it, a replica's clients see that replica's events; other clients read the durable rows, and transient events are not replayed |
| `agent_activity` | Not read. Replies derive `activity` from the stored session state that the owner's runtime writes at each turn's start and end (`Services::reply_activity`): no idle grace window, and it lags by that write |
| `display_status_cache` | Not kept. A replica records no baseline and emits no `displayStatus`, `waiting` or running-flag transition; the owner's next compute catches up. Its rows reply `scriptsRunning` and `backgroundTasksRunning` false |
| `agent_attention` | Not read. The display-status derivation leaves out deferred attention and secret-request waiters; stored attention rows and question markers still count |
| `line_attribution_recompute` | Replica-local. The replica recomputes after its own writes; the write is guarded by the note content the recompute read (`upsert_note_line_attribution_if_content`), so an older recompute never replaces a newer edit's attribution |
| `settings_snapshot` | Not reached. `workspace.members.add` reads the guest cap from the tenant settings document inside its write, under the writer lock a settings write also takes |
| `home_setup_status` | Not read. A replica opens no home, so its rows carry no setup in progress; the owner's events carry it |
| `app_session` | `app.storage.set` and `delete` are refused on a replica. Ending sessions in every process waits until replicas open sessions |

A context or UI-context write (`workspace.updateContext`,
`workspace.updateUiContext`) reads the workspace's existence inside its write,
so one that commits after another process deleted the workspace is
`NotFound`, not a foreign-key `Internal`.

**Cross-process note write serialization (`NoteWriteTx`) and retries.** Every
note write on a Postgres tenant compares the `rev` its writer read, and a
note's write lane (`NoteWriteLanes` / `NoteWriteLock`) orders the writers of
one process only. Across processes on Postgres, note writes serialize through
`Store::begin_note_write(&lock)` (`NoteWriteTx`,
`intent-store/src/note_write_lock.rs`,
[intentd#4229](https://github.com/intent-hq/intentd/pull/4229)): a single
transaction-scoped `WriteTx` (lock order: in-process `NoteWriteLock` →
`writer_slot` → `lock_tenant_writer` with `SET LOCAL` timeouts so it remains
safe behind Neki's transaction-mode pooler and holds at most one pooled
connection → `SELECT ... FOR UPDATE` on the target note row inside
`get_note()`). Events publish only after `commit()`, and no network or forge
I/O runs inside the transaction. `persist_merged_content` tries attempt 1
optimistically outside `tenant_writer` so uncontended large-note three-way
merges do not extend the tenant writer lock hold, and switches to
`NoteWriteTx` on a CAS loss so retries cannot exhaust under cross-process
contention. Metadata writers (`note.updateMetadata`, `note.update`,
`task.updateNoteStatus`, `note.restoreVersion`, task link materialization,
etc.) use `NoteWriteTx` and `retry_metadata_conflict` (at most 8 attempts;
intentd#4050, intentd#4056). A caller's `expectedVersion` stays a
compare-and-swap: its `Conflict` (`-32005`) is returned, never retried.
Adopting a stray spec note bumps each moved child's `rev`, so a stale writer
cannot write the old parent back. On SQLite, `NoteWriteTx` is a zero-cost
passthrough to `&SqliteStore` (desktop behavior unchanged).

### Replica mode

An orchestrator started with `INTENTD_SERVER_REPLICA=1` (off by
default; test deployments only; a startup error without
`INTENTD_SERVER_REQUEST_WRITES=1`) serves a tenant whose lease another
instance holds as a **replica**, instead of waiting for that lease. A free
lease is still claimed at startup, so the first instance to start owns the
tenant.

**What a replica builds.** `serve::serve_replica` builds only what serving
clients takes:

1. A request store handle (`Store::open_postgres_request`): no claim, and
   owner-only store work refuses it with `NotOwner`.
2. The tenant's `Services`, marked as a replica (`Services::with_replica`)
   before the feature crates are composed.
3. Its own event bus. With `INTENTD_NATS_URL` set, the bus joins the
   [NATS event fabric](#nats-event-fabric) and its clients see all of the
   tenant's events. Without it, its clients see only its events.
4. An adopt-only settings follower. It adopts newer documents but runs no
   `server.*` hooks and no identity re-key; the lease holder runs them.
5. Its own client connections and listeners. Each replica makes its own TLS
   certificate, so its fingerprint differs from the owner's.
6. A lease watcher that re-reads the tenant lease's live holder
   (`Store::tenant_lease_holder`) and the tenant state every second.

A replica starts none of the owner's work: no receive hooks, startup
recovery, agent manager, interrupted-agent resume, registries, loops, store
sweeps, machine links, MCP servers or tenant watchers. This is structural
(`ServedReplica` has no field for a lease, fence, tenant runtime or agent
manager), and each owner starter also checks `Services::refuse_owner_start`
first: on a replica it does nothing, logs at ERROR and counts
`ReplicaState::refused_starts`, which tests require to stay 0.

Every call a replica's router dispatches runs inside the request-write scope
(`ScopeLog::for_replica`), whatever the method's label. The replica keeps the
totals of its scopes (`ReplicaScopeTotals`: dispatches, writes opened,
owner-only writes, process-local gate hits); on a replica an owner-only write
or a process-local gate hit logs at ERROR every time. The TRACE target
`intentd_server::replica_totals` logs these totals and the live tokio
tasks on every watcher poll.

**Method routing.** A replica runs only the methods
`intent_transport::replica_gate` serves and refuses every other one, router
and fast path alike, before any handler runs: `-32003` with
`data = { code: "owner-required", method, leaseHolder, retryable: true }`
([protocol §9](./protocol/09-error-codes.md)). `leaseHolder` is the lease
watcher's last read, or `null` while no live lease exists. It serves:

1. The request-safe router methods, inside its request-write scope, except
   `app.storage.set` and `delete` (a replica opens no app session), and
   `workspace.update` only with request-safe fields.
2. The read-only methods in `REPLICA_READS` (25), each proven to read only
   the store (`replica_reads_touch_only_the_store`).
3. Outside the router: `client.hello`, `drafts.*` (request-safe fast-path
   writes, `REQUEST_SAFE_FAST_PATHS`) and `system.status`, `startupStatus` and
   `shutdown`, inside the scope; and `events.*`, presence, the `note`, `task`
   and `comment` channels and every channel unsubscribe, outside the scope
   (the event bus starts a task per subscription, which the tripwire would
   count).

Everything else is refused, unknown names included: owner-only methods,
read-only methods that read owner memory, disk or machine links (home routing
never runs on a replica), `host.*`, `browser.*`, `server.*`, `pairing.*`, the
`/invite` flow, `/tunnel`, invite link creation, `app.session.attach`, and the
`workspace`, `chat` and `agent` channels (their snapshots read the owner's
live state). The gate sits after the collaborator allowlist, so a guest still
gets its refusal without `data` first. The golden
`intent-transport/tests/goldens/replica_methods.txt` records every
client-callable method's decision, so a new method is refused on a replica
until someone serves it there with a proof.

**Revocation.** The owner closes a revoked principal's connections through
its in-process revocation feed, which a replica does not receive. A replica
therefore checks, before each frame of a connection admitted with a
per-principal credential, that the credential is still active (one indexed
read, no write), and re-checks every connection every 2 s in its own task, so
a connection that only listens also closes. When the credential is revoked,
the principal is removed from the host, the host role changes or the admin
token rotates, or the read fails, the frame runs nothing and the connection
closes. A replica caches the legacy owner token for 2 s, not the owner's
60 s, and never caches its absence longer, so it follows a rotation on the
owner within about 4 s ([intentd#4293](https://github.com/intent-hq/intentd/pull/4293)).
A replica only loads that token: it never creates or rotates it, so legacy
connections are refused until the owner has written it
([intentd#4299](https://github.com/intent-hq/intentd/pull/4299)).

**Process-local caches.** Every `Services` field is wrapped and classified
(`request_role_inventory.rs`), and inside a replica's request-write scope
any access to a `ProcessLocal` field (other than a declared quiet handoff)
is an ERROR that the replica tests require to stay 0, so those caches (agent lists, git and PR caches, provider catalogs and
quotas, settings, secrets, agent queues, auth flows and the accepted
owner-local gates) are reached only by owner-required methods. The review
of what that guard does not cover (the event bus, the store, the feature
crates, the transport and the orchestrator) classifies each remaining cache
as one of three kinds:

| Kind | Caches | Why a replica stays current |
|---|---|---|
| Follows the store | Local locks in front of store ordering (browser pin, question and attention gates, workspace mutations, idempotency, note write lanes, writer slot); task event baselines; the per-frame credential check | The store's CAS, writer lock or lease orders every process; a CAS miss reloads from the row |
| Per process by nature | Event writer and fan-out (live events are per process unless the [NATS event fabric](#nats-event-fabric) is on); the 2 s attribution-name label cache; the process's claim, token and fence; presence and per-connection stream state; host discovery, TLS and limiter caches; `system.capabilities`; the orchestrator's listener and lease view; feature-crate ports and `AgentManager` maps (owner only) | They describe this process, or no replica-served method reads them |
| Stale on a replica (fixed) | Guest workspace visibility on event streams ([intentd#4292](https://github.com/intent-hq/intentd/pull/4292)); the legacy owner token ([intentd#4293](https://github.com/intent-hq/intentd/pull/4293), [intentd#4299](https://github.com/intent-hq/intentd/pull/4299)); `system.status` reading the agent manager ([intentd#4300](https://github.com/intent-hq/intentd/pull/4300)) | A replica re-reads a guest's workspace through the store for each event, as it does for members (the owner keeps its 30 s cache and the unshare event); it caches the token 2 s; its `system.status` skips the agent manager and reports the owner's published agent counts (below) |

A replica's `system.status` reports the owner's `agents`, `maxAgents` and
`busyAgents` ([intentd#4346](https://github.com/intent-hq/intentd/pull/4346)):
the owner writes them to the tenant's `tenant_agent_counts` row through the
owner-only writer when they change (checked every second) and every 15 s
heartbeat, recording the tenant lease it wrote under and an expiry three
heartbeats out (database clock). A replica's listener reads the row in its
background sampler and uses the counts only while that lease is the live
tenant lease and the row has not expired; otherwise (no owner, an owner that
stopped publishing or lost its lease) it reports 0. The fields keep their
shape. A fenced or taken-over owner's write is refused, so it never
overwrites its successor's counts.

Guest connection caps (`sharing.maxConnectionsPerGuest` /
`maxGuestConnections`) hold across every process of an orchestrator tenant:
seats live in the tenant's `guest_connection` rows (database-clock expiry,
renewed per open connection), and a process that cannot keep a seat closes
that connection before another process may take it
([intentd#4304](https://github.com/intent-hq/intentd/pull/4304)). Each
process admits under the tenant's current `sharing.*` caps: at once on the
process that wrote them, elsewhere on the writer's `settings:changed` (at
once with the NATS fabric) or within one settings poll (2 s); a lowered
cap refuses new connections and keeps open ones
([intentd#4329](https://github.com/intent-hq/intentd/pull/4329)).

**When the lease frees up.** A replica claims the tenant once its lease
watcher reads no live lease while the tenant is still open: its owner crashed,
lost the lease or handed the tenant off. It claims through
`try_serve_tenant`, the same open a normal start uses
(`ServedReplica::try_claim`), so the owner's work starts only after the
claim. The reclaim claim (`Store::try_reclaim_postgres_owned`) checks that
the tenant is open under the writer lock in the claim transaction and never
moves the tenant state, so a closed or closing tenant is never reopened. The
lease decides a race between replicas: the losers write and start nothing,
and keep serving as replicas that name the new holder.

On a win, the replica keeps serving while the owner is built. Its request
handle shares the process's claim slot, so from the claim on its writes
compare the owner. Then the orchestrator stops the replica's listeners
(clients reconnect), stops the replica, starts the owner's listeners and
watches the owner's fence. A failure before any claim leaves the replica
serving and retries with backoff (up to 30 s). A failed open after a claim
gives the lease back, and the claim's fence stops the replica too.

By default, a clean owner stop moves the tenant to `Closed` before it
releases the lease.
The watcher reads the lease holder first and the tenant state second, then
publishes the state before the holder. A holder read that finds the lease
released therefore pairs with a state read taken after the release, which
already shows `Closed`, so a released lease on a closed tenant is never
reported free: a closed tenant stops its replicas,
and the process exits 1 for its supervisor to restart it. With the
[graceful hand-off](#tenant-state) on (`INTENTD_SERVER_HANDOFF`), the
owner releases the lease with the tenant still `Open`, and the watcher reads
it as free on its next poll, with no wait for the TTL. Replicas therefore
cover an owner crash or a lost lease, and a graceful owner restart only
while the hand-off is on. `intentd-server/tests/owner_handoff.rs`
proves the hand-off with real binaries: replica B holds the lease before
A's last lease would have lapsed, the tenant stays open, and A holds no
tenant or job lease; with the switch off the tenant closes and the replica
exits 1.

**Shutdown bounds (debouncers and cancel-safe per-step budgets).**
The three debouncers spawned on `store_tasks`
(`schedule_line_attribution_recompute_now`, `schedule_last_activity_event`,
`schedule_idle_debounce`) select on `settings_tasks.closed()` during their
debounce sleep so shutdown skips the remaining 3–5 s debounce delay and
flushes the pending attribution, `lastActivity`, and idle work immediately
rather than sleeping out the window
([intentd#4223](https://github.com/intent-hq/intentd/pull/4223)).
`DeliveryTasks::drain_finite`, `Services::shutdown_store_writers_with_budget`
(`StoreWritersShutdownReport`), `ListenersStop::stop`, and replica stop
(`serve.rs`) are cancel-safe and allocate per-step deadlines from the overall
stop budget via `ShutdownStepBudget` (`intent-services/src/delivery_tasks.rs`,
[intentd#4240](https://github.com/intent-hq/intentd/pull/4240)): if one step
times out on a stuck write or listener, its stuck tasks are aborted and
logged, remaining steps still run within their reserved slice, and no task
outlives the stopped replica.

**Two-process proof.** `intentd-server/tests/replica_two_process_e2e.rs`
runs replica mode with real orchestrator binaries on one Postgres tenant, in
the `store-postgres` CI job (about 25 s). `orch-a` claims the tenant and
`orch-b` serves it as a replica. The test checks, in order:

1. A client of B runs one call of every request-safe family, and each result
   is read back through A.
2. A and B write one note 20 times each at once (content and metadata). No
   client sees an error, every line is kept, and every write gets its own
   `rev`.
3. Without NATS, each process's clients see only that process's events,
   and every event reaches the shared log in the order its process emitted
   it. `replica_two_process_e2e/nats_events.rs`
   ([intentd#4379](https://github.com/intent-hq/intentd/pull/4379)) runs the
   same pair with NATS: every client sees every durable event once, in log
   order.
4. B refuses owner-only methods with `owner-required` naming `orch-a`. A
   refused call writes no row and opens no store write.
5. B holds no lease row, starts no owner work, reaches no owner-only store
   work or process-local gate, and its live tasks settle after a burst of
   calls.
6. A is killed. B claims the tenant and serves it as its owner on the same
   socket, and a third replica, `orch-c`, names B.
7. A process with the replica switch off still waits for the held lease.
8. A clean stop of the owner with the hand-off off closes the tenant, and
   the replica exits.

The test writes a JSON report (steps, timings, counts) to
`$INTENTD_REPLICA_E2E_REPORT`.

Two more tests in the same file prove the jobs and the fixed caches across
two daemons ([intentd#4312](https://github.com/intent-hq/intentd/pull/4312);
100 of 100 runs passed under `make test-stress LOAD=1`):

1. `the_owner_runs_the_jobs_and_its_successor_runs_every_pending_one`, with
   the real job kinds plus counter hooks. A, the owner, runs every job that
   falls due. B, a replica, runs none: it logs no run, starts no job runner,
   holds no lease and reaches no process-local gate, and serves a note
   write that A reads back. A then stops with the hand-off and must leave no
   live job lease. Every job row is made due on the database clock, and B
   must start each one after that moment (a start whose lease token is
   above the row's `last_token` at the move) and run each hook to
   completion again. No run starts twice (every run's lease token is
   unique, and for each job all of A's runs come before B's). Each hook's
   carried state equals its run count, so no run was lost or applied twice.
   B is stopped last and must leave no live job lease either.
2. `the_replica_follows_the_owners_access_changes`. A guest removed from a
   workspace on A stops getting that workspace's events on B at once. A
   legacy token rotated on A is followed by B within seconds: the old
   connection closes, the new token is accepted and the old one refused.

**What is left before production replicas:**

1. **Phase 2 routing** (spreading clients across replicas and forwarding
   `owner-required` calls to per-resource lease holders; phase 1's
   holder-sticky router is merged — see
   [Tenant router (phase 1)](#tenant-router-phase-1)).
2. **Event fabric follow-ups.** The [NATS event fabric](#nats-event-fabric)
   is merged and off by default. Left: the `Monitor` and `HistoryChanged`
   lanes across processes, and event appends inside the domain write.
3. **Replica-safe sources for owner-local reads:** 55 read-only methods read
   owner-local live state (`READ_ONLY_OWNER_LOCAL_READS`; for example
   `workspace.get`, `agent.list`, `settings.get`), and 14 hand work to the
   owner (`READ_ONLY_HANDOFFS`). Clients do not read
   `agent:queue:updated.data.queueVersion` yet.
4. **Owner-only families to move:** settings writes (mutation in a spawned
   task, per-process revision counter), member removal (in-process queue
   purge and connection close), app sessions, the archive-script lease
   (`archive_script_gates`) and `browser_tab_displayed`.
5. **The rest of the background work as jobs** with their own leases, so
   the tenant lease shrinks to a tenant state. The
   [graceful hand-off](#tenant-state) already lets replicas cover an owner
   restart, while it is switched on.

### Gate conversion table

Families group the 35 `gate` rows of the snapshot, plus the store's own gates
(marked "(store)"). "Lock" is the snapshot's writer-lock value. A row marked
**done** names the merged change; where a process-local gate stays, it only
orders this process's own work.

| Family | Gate | Lock | Target mechanism |
|---|---|---|---|
| Write, then publish in order | `browser_client_pin_gate` | partial | **done:** pin + `workspace:updated` delta in one writer transaction ([intentd#3863](https://github.com/intent-hq/intentd/pull/3863)); claimed tabs move only while the setter's pin is still the stored pin, read in the move's transaction, with their `browser:tab-updated` events (`Store::reassign_claimed_browser_tabs_to_pin`, [intentd#3897](https://github.com/intent-hq/intentd/pull/3897)) |
| | `browser_tab_gate` | partial | **done:** every tab write (upsert, remove, sync, force close, claim, migration, superseded re-home) appends its `browser:tab-*` events in its transaction (`TxEvents`); a claim's write checks the pin it chose its host by (intentd#3897) |
| | `pending_question_mutation_locks` | partial | **done:** marker set appends `agent:updated` in its CAS transaction and retries when another writer moved the marker; marker clear, proposals, question dismissal and secret resolutions read and write session metadata with their `agent:updated` in one transaction (`Store::edit_agent_session_metadata`, intentd#3897) |
| | `attention_mutation_gates` | partial | **done:** clears and `resolveBlocker` append `agent:updated` in their transaction; a surfacing appends its event only in a transaction that finds its request still current (`Store::surface_attention_request`, intentd#3897) |
| | `discussion_control_gates` | partial | **no change needed:** `discussion:activity` is transient and carries the activity `version`, bumped in the control's own transaction; clients merge by version |
| | `agent_queue_publish_gate` | no | **done:** `agent:queue:updated.data.queueVersion` (shared-store daemons only) is the stored queue version the snapshot shows; clients drop a lower version ([06-events.md](./protocol/06-events.md), intentd#3897) |
| | `task_event_baselines` (store) | no | **done:** a per-workspace baseline row with a version CAS; projection events are appended in the CAS transaction ([intentd#3906](https://github.com/intent-hq/intentd/pull/3906)). `task_events_enabled` stays per process |
| Read-modify-write of one record | `agent_queue_persist_gate` | partial | **done:** version CAS (queue version + three-way merge, [intentd#3782](https://github.com/intent-hq/intentd/pull/3782)); drains, sends, removals and the poisoned-queue move claim or merge under the writer lock; claimed rows survive a crash; finished and cancelled entries are recorded (`agent_queue_done`) so no write or claim stores them again ([intentd#3880](https://github.com/intent-hq/intentd/pull/3880)) |
| | `settings_revision_gate` | no | **done:** registry writes CAS on `tenant_config.revision`, and their rollbacks run under the revision gate the follower needs to adopt a newer document, so a restore is a CAS on the revision this process wrote (a newer write wins; the rollback reports incomplete). The hook-failure rollback restores a database-backed key only while it still holds the value the batch wrote (`Store::restore_setting_if_unchanged`, both backends; [intentd#3929](https://github.com/intent-hq/intentd/pull/3929)). Residual: a same-value write by another process in that window is undone (`settings` has no version) |
| | `settings_secret_gates` | no | **done:** a failed batch restores each secret group (token + forge siblings) only while the token row is still one of this handle's writes (the last committed nonce, or a later attempt with an unknown outcome) holding a value the batch wrote: `SecretStore::restore_if_unchanged`, one writer transaction on tenant rows, so a newer write stands, same value included (intentd#3929). The per-account gate stays for this process's own order |
| | `human_instruction_authority` | partial | **done:** `sync`/`replace`/`move_agent_queue` drop instructions whose author is revoked, read in the queue write's transaction, and a member removal bumps the swept agents' queue versions ([intentd#3867](https://github.com/intent-hq/intentd/pull/3867)). Workspace member removal, leave and the archive guest sweep take the same authority, and the drain re-checks workspace membership ([intentd#4008](https://github.com/intent-hq/intentd/pull/4008)). It reads the current revocation state, not a recorded authority version |
| | `identity_transition` | partial | **done:** `FOR UPDATE` on the principal row in the write transaction (`upsert_principal_checked`, `insert_workspace_invite_within_cap_as`, `insert_host_invite_as`); the loser gets `Error::Conflict` or `IdentityLocked` (intentd#3867) |
| | `group_persist_lane` | no | stays owner-only until an ordered design lands: a row lock alone does not keep enqueue order (a delayed upsert can recreate a settled group). Target: a versioned upsert plus a terminal settled state that refuses later upserts |
| | `note_write_lanes` (store) | covered | **done:** every note update is a CAS on `rev`; across processes on Postgres `Store::begin_note_write` (`NoteWriteTx`, [intentd#4229](https://github.com/intent-hq/intentd/pull/4229)) serializes writers under `lock_tenant_writer` + `FOR UPDATE` (`persist_merged_content` tries attempt 1 optimistically and switches to `NoteWriteTx` on CAS loss). Residual: comment orphan flags are set after the persist commits (cosmetic, flags are one-way) |
| Quota (count, then insert) | `pr_monitor_registration` | partial | **done:** row lock on a per-agent `quota_lock` row (scope `pr-monitor`); the count and the insert, adoption or owner change share one writer transaction ([intentd#3861](https://github.com/intent-hq/intentd/pull/3861)) |
| | `invite_nonce_permits` | no | **done:** nonces are `invite_nonce` rows (both backends); issue counts and inserts under the per-tenant `quota_lock` row (scope `invite-nonce`); a prove claims the row, which keeps counting until spent or released (intentd#3861) |
| Dedupe and idempotency | `dismissal_notices_sent` | no | **done:** an `agent_dismissal_notice` row per (agent, message id), `INSERT ... ON CONFLICT DO NOTHING`, released when the marker write fails; both backends ([intentd#3865](https://github.com/intent-hq/intentd/pull/3865)) |
| | `idempotency_inflight` | partial | **done:** a pending `idempotency_key` row with an expiry by the database clock, renewed while the op runs; taken over only once expired, never by a takeover; waiters replay the stored result (intentd#3865) |
| | `attachment_idempotency_inflight` | partial | **done:** the same reservation (key `attachment-placement:<key>`) before the binding lookup; waiters replay the binding (intentd#3865) |
| Single-flight work | `completion_deliveries_in_flight` | partial | lease per watch or group (intentd#3801) |
| | `completion_watch_registration_gate` | partial | pair lease guarded in the insert (intentd#3810); the in-memory armed check stays |
| | `automatic_pr_refresh` | no | **done:** keyed `pr.refresh` job lease per workspace ([intentd#4219](https://github.com/intent-hq/intentd/pull/4219)); in-memory admission gate deleted |
| | `review_monitor_poll_lane` | no | **done:** keyed `pr.monitor` job lease per PR ([intentd#4247](https://github.com/intent-hq/intentd/pull/4247), [#4251](https://github.com/intent-hq/intentd/pull/4251)); in-memory lane and `pr-monitor-poll` lease deleted |
| | `legacy_pr_monitor_poll_lane` | no | **done:** keyed `pr.monitor` job lease per PR ([intentd#4247](https://github.com/intent-hq/intentd/pull/4247), [#4251](https://github.com/intent-hq/intentd/pull/4251)); in-memory lane and `pr-monitor-poll` lease deleted |
| | `gitlab_credential_gate` | no | lease `gitlab-credential-refresh` per host + version check on persist (intentd#3809) |
| Multi-step lifecycle | `agent_retirement_gates` | no | lease `agent-retirement` per agent (intentd#3808) |
| | `archive_fence` | no | lease `archive-fence` per workspace (intentd#3808) |
| | `workspace_mutations` | no | lease `workspace-deletion`; other processes' agent inserts and user messages in that workspace are refused (intentd#3808) |
| | `desktop_writes` scope (store) | covered | already safe: the writer lock plus a target-live predicate in each desktop write |
| Local process and disk | `archive_script_gates` | no | stays owner-only: the run is on the owner's disk (head checkouts). Before unarchive, delete or retire run on a request handle, the run must hold a lease they wait on; `archive_fence_after_archive_script` checks only its own process's gate |
| | `worktree_locks` | no | stays per host: keyed by local path; git's lock files cover other processes |
| | `scripts_running_state` | no | stays owner-only: derived from the owner's scripts and workers |
| | `warm_in_flight` | no | stays per process (local repo cache) |
| | `repository_review_capacity` | no | stays per process (local capacity). Its per-branch-pair MR create lock is keyed by boot id; GitLab refuses a duplicate open MR |
| | `repository_resource_capacity` | no | stays per process |
| | `repository_child_git_capacity` | no | stays per process |
| | `repository_checkout_capacity` | no | stays per process |
| | `repository_selection_capacity` | no | stays per process |
| | `desktop_writes.maintenance` (store) | no | stays owner-only (startup rehydration) |
| | `browser_tab_displayed` (store) | no | stays per process: a cache of the host connection's `displayed` fact, not an ordering gate. It moves with presence; browser-tab reads stay with the host's process until then |
| | `queue_versions` and its `write_lock`, `writer_slot` (store) | covered | stay per process by design: CAS base, recovery lock and pool admission |

Notes:

1. "Stays per process" is correct when the bound protects this process's
   CPU, memory or disk. N replicas then allow N times the work in total.
2. Every Postgres write holds the tenant's `tenant_writer` row lock for its
   whole transaction, in every process and role. An in-process gate matters
   across processes only where its critical section spans more than one
   transaction or reads outside the transaction it writes in.
3. A version CAS that loses returns `Error::Conflict` (as the store-backed
   `SettingsRegistry` does). The caller re-reads and retries, or reports the
   conflict.

### Decisions

1. **Claims survive an owner takeover.** A lease depends only on its own
   id, token and expiry (by the database clock), not on the tenant epoch, so
   a takeover does not void it. This holds for delivery claims too
   (intentd#3801).
2. **One shared mechanism puts events in the domain transaction.**
   `WriteTx::append_event` appends the event in the caller's transaction
   (`SqliteEventTx` on SQLite), and `WriteTx::commit_handing_off` hands it to
   the bus through `intent_store::CommittedEvents` after COMMIT, before the
   writer slot is released, so one process's hand-offs follow seq order
   (intentd#3863). Callers prepare events with `EventBus::prepare_append`.
   The bus batching writer stays for events that have no domain row; across
   the two paths, order is by commit.
3. **A tenant state on the lock row closes request writes.** `tenant_writer`
   has a state (`open`, `closing`, `closed`; intentd#3836). Every writer
   reads it under the lock it already takes and refuses when the tenant is
   not `open`. No extra query. See [Tenant state](#tenant-state).
4. **A quota row holds no count.** The `quota_lock` row is only a lock
   anchor; the count is read from the quota's own rows under it, so nothing
   drifts (intentd#3861).

## Dependency-direction rules

```text
intent-core  ◄───────────────────────────────────────────────┐
   ▲ ▲ ▲ ▲ ▲ ▲ ▲ ▲                                            │
   │ │ │ │ │ │ │ └── intent-providers ◄── intent-acp          │
   │ │ │ │ │ │ │        (acp also ► pty, js)                  │
   │ │ │ │ │ │ └──── intent-context                           │
   │ │ │ │ │ └────── intent-git                               │
   │ │ │ │ └──────── intent-sourcecontrol                     │
   │ │ │ └────────── intent-pty                               │
   │ │ └──────────── intent-linear / intent-sentry            │
   │ └────────────── intent-store ◄── intent-search           │
   └── intent-services ──► (store, git, sourcecontrol, acp,   │
             ▲              context, providers, pty, search,  │
             │              linear, sentry)                   │
   intent-transport ──► services        intentd (bin) ──► all
```

(`intent-js` is a leaf with no workspace dependencies; it is consumed by
`intent-acp` and the binary.)

Rules:

1. **`intent-core` is a leaf** — no dependency on any other workspace crate.
   It defines the domain vocabulary (ids, timestamps, errors, event types) and
   *traits* (`ContextEngine`, `WorkspaceApi`) that higher layers
   implement/consume.
   (`intent-core` additionally carries a **dev-only**, version-less
   dev-dependency on `intentd-test-support` — itself free of workspace
   dependencies — for the shared source-lint scaffolding; the normal-build
   leaf property is unchanged.)
2. **`intent-transport` never touches `intent-store` directly.** It only
   depends on `intent-services`. This guarantees the RPC router and the agent
   MCP server share one code path.
3. **`intent-acp` calls back into business logic through a trait**
   (`WorkspaceApi`, defined in `intent-core`, implemented in
   `intent-services`) to avoid a dependency cycle `services → acp → services`.
   Concretely: `services` constructs the ACP client and hands it an
   `Arc<dyn WorkspaceApi>` so the agent→BE MCP server reuses the same logic.
   (`intent-acp` additionally carries a **dev-only**, version-less
   dev-dependency on `intent-services` so its binding tests can drive the
   real service implementations — a Cargo-permitted dev-dep cycle; the
   normal-build dependency direction is unchanged.)
4. **No cross-imports between sibling "feature" service modules.**
   `services::notes` and `services::git` communicate through the store/event
   bus, not by importing each other.
5. **The binary crate is the only place allowed to wire concrete
   implementations together** (composition root), keeping every library crate
   testable in isolation.

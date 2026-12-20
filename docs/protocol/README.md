# Intent Backend — JSON-RPC Protocol

**Documented Protocol Version:** `15.5` (Agent Plugins, on top of 15.4 bounded object reads; not a shipped-version claim; the protocol-12, protocol-13.0, protocol-14.0 and protocol-15.0 retirements remain in force — see [compatibility and installed-frontend limits](./versioning.md#protocol-version--compatibility)). [GitLab checkout](./methods/repository-checkout.md) requires exactly integer `gitlabCheckout: 1`; optional owner images additionally require `gitlabCheckoutOwnerAvatar: 1` and an opted-in capture; submission correlation retains its independent `submissionCorrelation: 1` gate. The single-node platform launch remains prepared and capability-gated; its earlier 11.2 reservation does not imply implementation (daemon 11.2 carries script lifecycle snapshots). Other extensions retain their own rollout status and capability gates, including the [shared-host capability contract](./methods/shared-host-membership.md#authority-and-discovery). The documented version does not imply implementation of the independently gated Home 13.2, GitLab 13.3 or submission-correlation 13.4 additions.

The [workspace discussion contract](./methods/multiplayer.md#555-workspace-discussions)
adds workspace-wide conversations, authenticated authors, and access-checked live
delivery. `discussionManagement: 1` gates first-send creation, Owner/Manager rename
and Owner-only deletion; legacy private histories stay restricted and read-only. The
desktop feature remains behind Multiplayer Labs; multiple conversations require
exactly integer `discussionConversations: 1`. Replies and reactions additionally
require `discussionMessageActions: 1`; expanded choices, bounded reactor snapshots,
and granted agent reactions additionally require exact `discussionReactions: 1`.
Explicitly addressed agents and their
replies require `discussionAgentMessaging: 1`; addressing one message grants
on-demand history access, never an automatic chat subscription. The initial
agent extension covers the default discussion; `discussionManagement: 1` extends
it to named workspace-wide conversations, with per-conversation grants. Older daemons may
reject its methods.

The [compact script list contract](./methods/scripts.md#active-only-compact-lists-protocol-14-breaking-contract)
requires `scriptActiveLists: 1` and `scriptMonitors: 2`; archived lists and terminal monitor history are removed. Known-ID output and full lifecycle events remain available.

The [onboarding adapter preparation request](./05-method-catalog.md#hostprepareprovideradapters-136-prepared) adds an owner-only, best-effort background optimization. Clients tolerate an unsupported method; it adds no capability flag and does not establish support for the independently gated extensions above.

This directory is the canonical wire contract between Intent clients (desktop, iOS, CLI, and agent developers building clients) and the Intent backend daemon (`intentd`): transport, JSON-RPC envelope, the full method catalog, events, agent streaming, the permission flow, error codes, and thin-client guidance. It is a **living specification**: changes land through the compatibility policy (see below), and the method surface is enforced by golden tests in the `intent-transport` crate.

The [model-directed platform extension](./model-platform-routing.md) defines optional
OS/architecture constraints, one named multi-agent node, durable capacity/launch identity
and safe model discovery. Its [static fixtures](./fixtures/nodes/platform-routing.test.mjs)
do not qualify runtime scheduling. Private lifecycle/capture formats are unchanged.

The [generic stream loss contract](./event-stream-recovery.md) is a prepared,
independently negotiated extension with bounded client recovery and canonical
wire fixtures. It is not a shipped-version claim.

## Section → file map

| Section | File |
|---------|------|
| Protocol Version & Compatibility (incl. Compatibility Policy) | [versioning.md](./versioning.md) |
| §1 Transport (1.1–1.4) | [01-transport.md](./01-transport.md) |
| §2 Authentication (2.1–2.3) | [02-authentication.md](./02-authentication.md) |
| §3 Message Envelope (JSON-RPC 2.0) (3.1–3.6) | [03-envelope.md](./03-envelope.md) |
| Startup readiness and indexing progress (prepared) | [startup-readiness.md](./startup-readiness.md) |
| §4 Heartbeat & Lifecycle | [04-heartbeat.md](./04-heartbeat.md) |
| §5 Method Catalog — intro, router/fast-path method tables, aliases, client-served reverse RPCs | [05-method-catalog.md](./05-method-catalog.md) |
| Workspace routing preparation — exact method/variant inventory, compatibility and resource lifetimes | [workspace-routing.md](./workspace-routing.md) |
| §6 Events & Subscriptions (6.1–6.9) | [06-events.md](./06-events.md) |
| §7 Agent Streaming (7.1–7.3) | [07-agent-streaming.md](./07-agent-streaming.md) |
| §8 Permission Flow | [08-permission-flow.md](./08-permission-flow.md) |
| §9 Error Codes (incl. 9.1) | [09-error-codes.md](./09-error-codes.md) |
| §10 Thin-Client Guidance (10.1–10.4) | [10-thin-client.md](./10-thin-client.md) |
| Cloud accounts: account API HTTP contract, desktop sign-in (loopback PKCE), refresh rotation, account error codes (prepared, separate from daemon RPC) | [cloud-accounts.md](./cloud-accounts.md) |
| Owner-backend Keychain v1 payload, shared fixtures and distribution (separate from daemon RPC) | [backend-keychain.md](./backend-keychain.md) |
| Suggested-prompts block cases shared by the desktop, daemon and iOS parsers (test contract, not wire) | [suggested-prompts.md](./suggested-prompts.md) |
| Condensed timeline classification and surfacing cases shared by daemon and clients (test contract, prepared) | [condensed-timeline.md](./condensed-timeline.md) |

The [phase 1 node contract](./methods/nodes.md) is a prepared, unimplemented
extension with capability-gated additions and a separately staged CoW removal.
Its [private link](./node-link.md) and [checkpoint format](./node-checkpoints.md)
are distinct from client WSS and do not change the currently advertised version.
The [private preparation lifecycle](./node-link.md#private-preparation-lifecycle)
prepares nodeProtocol 2 without changing checkpoint/journal formats or public
capabilities. Its [JSON lifecycle scenarios](./fixtures/nodes/lifecycle.json) are
prepared request/result/error and state assertions, not an executed adapter,
native test result or listener qualification. Runtime acceptance requires separate
component implementation and verification.
The [private capture agreement](./node-link.md#private-checkpoint-capture) adds
nodeProtocol 3 registration/Stage/commit semantics with bounded current Store
attachment reuse. Lifecycle/read supports exactly `{2,3,4}` and capture supports exactly `{3,4}`;
[assignment enrollment](./node-link.md#trusted-assignment-enrollment) requires
exactly `4`. Each requires its installed feature policy and actual authority.
Public protocol and checkpoint/journal formats stay unchanged. [Capture fixtures](./fixtures/nodes/checkpoint-capture.json)
and [their static tests](./fixtures/nodes/checkpoint-capture.test.mjs) establish
structural integrity only, not executed native capture or durable ACK acceptance. Run the standalone prepared-data checks with
`node --test docs/protocol/fixtures/nodes/checkpoint-capture.test.mjs`.
The [daemon-to-daemon executor link](./node-link.md#daemon-to-daemon-executor-link-nodeprotocol-7)
lets an owner expose a regular daemon to a backend daemon; it negotiates a
nodeProtocol range (daemons offer 7, which adds
[stop acknowledgement](./node-link.md#stop-acknowledgement-nodeprotocol-7),
through 8, which adds [saved scripts](./node-link.md#saved-scripts-nodeprotocol-8))
and is gated by `remoteMachines: 1`
([§5.50](./methods/nodes.md#daemon-to-daemon-remote-machines)).
The owner can record its frames with
[link traffic capture](./methods/nodes.md#link-traffic-capture)
(`remoteLinkTraffic: 1`).

### §5.x subsections (`methods/`)

| Subsection | File |
|------------|------|
| §5.1 `workspace.*` | [methods/workspace.md](./methods/workspace.md) |
| §5.2 `note.*` | [methods/notes-tasks.md](./methods/notes-tasks.md) |
| §5.2.1 `note.lineAttribution.*` | [methods/notes-tasks.md](./methods/notes-tasks.md) |
| §5.3 `comment.*` | [methods/notes-tasks.md](./methods/notes-tasks.md) |
| §5.4 `task.*` | [methods/notes-tasks.md](./methods/notes-tasks.md) |
| §5.5 `agent.*` | [methods/agents.md](./methods/agents.md) |
| §5.5b Worker observations | [methods/agent-workers.md](./methods/agent-workers.md) |
| §5.6 `git.*` | [methods/git.md](./methods/git.md) |
| §5.7 `pr.*` | [methods/pr.md](./methods/pr.md) |
| §5.8 `script.*` | [methods/scripts.md](./methods/scripts.md) |
| §5.8a Script run monitors | [methods/script-monitors.md](./methods/script-monitors.md) |
| §5.9 `browser.*`, `terminal.*`, `file.*` | [methods/files-terminal-browser.md](./methods/files-terminal-browser.md) |
| §5.10 `event.*` (query/aggregation) | [methods/events-query.md](./methods/events-query.md) |
| §5.11 `crossWorkspace.*`, `primitive.*`, `specialist.*`, `repo.*` | [methods/misc-namespaces.md](./methods/misc-namespaces.md) |
| §5.12 `settings.*` | [methods/settings.md](./methods/settings.md) |
| §5.13 Interactive `terminal.*` | [methods/files-terminal-browser.md](./methods/files-terminal-browser.md) |
| §5.14 Execution locus, locality & remote behavior | [methods/execution-locus.md](./methods/execution-locus.md) |
| §5.15 `search.*` | [methods/search-drafts.md](./methods/search-drafts.md) |
| §5.16 `drafts.*` | [methods/search-drafts.md](./methods/search-drafts.md) |
| §5.17 `client.hello` handshake, stable client identity & `client.list` | [methods/client-hello.md](./methods/client-hello.md) |
| §5.18 `accept-changes.*` | [methods/change-tracking.md](./methods/change-tracking.md) |
| §5.19 `file-tracking.*` (reads) | [methods/change-tracking.md](./methods/change-tracking.md) |
| §5.20 Change metrics (reads) | [methods/change-tracking.md](./methods/change-tracking.md) |
| §5.21 `rules.*` | [methods/misc-namespaces.md](./methods/misc-namespaces.md) |
| §5.22 `mcp.servers.*` (incl. §5.22.1 `mcp.oauth.*`, §5.22.2 `mcp.testConnection`) | [methods/mcp-servers.md](./methods/mcp-servers.md) |
| §5.23 Usage metrics — `workspace.getTokenUsage` | [methods/workspace.md](./methods/workspace.md) |
| §5.24 Session stats — `agent.getSessionStats` | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.25 Worktree setup scripts — `workspace.getSetupScript` etc. | [methods/workspace.md](./methods/workspace.md) |
| §5.26 Future integrations & observability | [methods/integrations.md](./methods/integrations.md) |
| §5.27 `github.*` namespace | [methods/integrations.md](./methods/integrations.md) |
| §5.28 `linear.*` namespace | [methods/integrations.md](./methods/integrations.md) |
| §5.29 `sentry.*` namespace | [methods/integrations.md](./methods/integrations.md) |
| §5.30 `models.list` — model catalog | [methods/models-providers.md](./methods/models-providers.md) |
| §5.31 `agent.enhancePrompt` — one-shot prompt enhancement | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.32 `agent.completeOnce` — one-shot prompt→completion | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.33 `repoConfig.*` — per-repository configuration | [methods/misc-namespaces.md](./methods/misc-namespaces.md) |
| §5.34 Skills — `skill.list`, `skill.read` | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.35 Interrupted-agent resumption — `agent.listInterrupted` / `agent.resolveInterrupted` | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.36 Agentic usage stats — `stats.getUsage` | [methods/agent-aux.md](./methods/agent-aux.md) |
| §5.37 Managed Unsloth server — `unsloth.status` / `unsloth.stop` | [methods/system-observability.md](./methods/system-observability.md) |
| §5.38 Provider catalog — `providers.catalog` | [methods/models-providers.md](./methods/models-providers.md) |
| §5.39 Token-rate history — `stats.getRateHistory` | [methods/system-observability.md](./methods/system-observability.md) |
| §5.40 Background hooks — `hook.*` | [methods/hooks.md](./methods/hooks.md) |
| §5.41 Voice transcription — `voice.transcribe` / `voice.getWorkspaceVocabulary` / `voice.whisperModels.*` | [methods/voice.md](./methods/voice.md) |
| §5.42 Centralized PR monitoring — `prMonitor.*` | [methods/pr.md](./methods/pr.md) |
| §5.43 Daemon stack sampling — `debug.sampleStacks` | [methods/system-observability.md](./methods/system-observability.md) |
| §5.44 Guided Antigravity setup — `providers.setup.*` (retired in 18.0) | [methods/models-providers.md](./methods/models-providers.md#544-guided-antigravity-setup) |
| §5.45 Browser tab registry — `browser.listTabs` / `upsertTab` / `removeTab` / `syncTabs` / `navigateTab` / `closeTab` | [methods/files-terminal-browser.md](./methods/files-terminal-browser.md) |
| §5.46 Connection principal — `principal.me` | [methods/client-hello.md](./methods/client-hello.md) |
| §5.47 Presence — `presence.*` / `note.presence.*` (ephemeral workspace roster + per-note viewer channel) | [methods/presence.md](./methods/presence.md) |
| §5.48 Multiplayer — `principal.*` / `workspace.invite.*` / `invite.*` / `workspace.members.*` (principals, invite links, the `/invite` proof join, membership, the collaborator allowlists) | [methods/multiplayer.md](./methods/multiplayer.md) |
| §5.49 Shared host membership, scoped invitations, collaboration identity and personal pairing | [methods/shared-host-membership.md](./methods/shared-host-membership.md) |
| §5.50 Static/local nodes, placement, hub merge/discard/publish and CoW retirement (prepared) | [methods/nodes.md](./methods/nodes.md) |
| §5.51 Desktop control (macOS and Windows) | [methods/desktop.md](./methods/desktop.md) |
| §5.52 Explicit GitLab resource reads | [methods/repository-resources.md](./methods/repository-resources.md) |
| §5.53 GitLab project checkout | [methods/repository-checkout.md](./methods/repository-checkout.md) |
| §5.54 Provider profiles (prepared) | [methods/provider-profiles.md](./methods/provider-profiles.md) |
| §5.55 Workspace discussions | [methods/multiplayer.md](./methods/multiplayer.md#555-workspace-discussions) |
| §5.56 Secret requests | [methods/secrets.md](./methods/secrets.md) |
| §5.57 Agent Plugins | [methods/plugins.md](./methods/plugins.md) |
| §5.58 Push relay linking — `push.createLink` / `push.revokeLink` / `push.status` (prepared) | [methods/push.md](./methods/push.md) |
| §5.59 Composer autocomplete — `input.autocomplete` | [methods/input.md](./methods/input.md) |
| §5.60 Intent apps — `app.*` (app library, approval per bundle hash, app principal and per-level allowlists; prepared) | [methods/apps.md](./methods/apps.md) |
| §5.61 Storage monitoring and cleanup — `storage.*` | [methods/storage.md](./methods/storage.md) |
| §5.62 Guided provider auth flow — `providers.authFlow.*` | [methods/provider-auth-flow.md](./methods/provider-auth-flow.md) |
| MCP `ws.*` binding signature index (generated; not wire-routable) | [methods/mcp-bindings.md](./methods/mcp-bindings.md) |

`make check-protocol-catalog` (run by CI's `docs-check` job) enforces that the [05-method-catalog.md](./05-method-catalog.md) tables, the method tables in `methods/*.md`, and intentd's `intent-transport` catalog stay in sync (read from the `packages/intentd` checkout; like `check-event-catalog` and `check-protocol-field-parity`, the run names the checkout and the recorded pin on stdout and warns on stderr when they differ): every method documented in a `methods/*.md` table must appear in the catalog, and every method the pinned intentd catalog dispatches must have a catalog entry. The docs lead the pin: document a new method here first — a `methods/*.md` table row plus its catalog entry in one monorepo change; the checker only warns while the pinned `catalog.rs` does not carry it yet — then merge the intentd PR, and the automatic submodule bump passes once both exist. The reverse order fails: a pinned method with no docs row is a CI error, and once the `CI Gate` check is required it holds the rolling bump PR at the merge queue until the docs row lands. The same checks also run upstream: every intentd and cloudlands-fe PR calls the monorepo's reusable `.github/workflows/consumer-checks.yml` (`monorepo-consumer-checks`) with its own head in place of the pin, so a missing docs row is red on that PR before it merges, not on the bump afterwards.

`make check-mcp-bindings` (a prerequisite of `make docs-check`) covers the MCP-only `ws.*` surface the catalog does not: it parses the `WORKSPACE_API_DESCRIPTION` / `WORKSPACE_API_DESCRIPTION_CHIEF` help-text constants in intentd's `crates/intent-acp/src/mcp_server/tools.rs` — from the `packages/intentd` checkout by default (the run names the checkout and the recorded pin on stdout and warns on stderr when they differ), or from the recorded gitlink through git objects with `PINNED=1 make check-mcp-bindings` (`node scripts/check-mcp-bindings.mjs --pinned`; CI runs at the pin) — and enforces that (1) the generated signature index [methods/mcp-bindings.md](./methods/mcp-bindings.md) matches the help text line for line, (2) every `ws.<namespace>.<method>` name mentioned in prose under `docs/protocol/` exists in the help text (docs-first additions not yet in the pinned help text go in the script's `PREPARED_BINDINGS` list; renamed bindings go in `RENAMED_BINDINGS`), and (3) every parameter or option name used in an inline-code signature mention such as `` `ws.pr.snapshot(prNumber, { repo? })` `` is a parameter/option of that binding. A change to a binding's help line (new option, new result field) therefore fails CI until `make mcp-bindings-doc` regenerates the index — and the regeneration diff names the binding whose prose paragraph needs updating. An uninitialized `packages/intentd` fails the check with an init hint rather than skipping it, so a local run cannot pass without comparing against intentd; `ALLOW_MISSING_INTENTD=1` (`--allow-missing-intentd`) is the deliberate opt-out for this check only (it never skips a checked-out intentd whose `tools.rs` has moved) and prints that the bindings were not checked.

## Fixture tests

`make check-protocol-fixture-tests` runs every `fixtures/**/*.test.mjs`, found by
[`scripts/protocol-fixture-tests.mjs`](../../scripts/protocol-fixture-tests.mjs) rather than a list.
`make docs-check` depends on it and the CI docs-check job calls it, so a new static test runs everywhere once it matches that name.
The target fails when a file under `docs/protocol/` imports `node:test` under any other name.

## Copied fixtures

A component that keeps its own copy of a fixture from `fixtures/` must use the
shared tool in [`scripts/lib/fixture-copy.mjs`](../../scripts/lib/fixture-copy.mjs). Do not
write a separate copy check. Describe the copy once with `defineFixtureCopy()` in the
fixture's contract script, add that spec to `REGISTERED` in
[`scripts/check-fixture-copies.mjs`](../../scripts/check-fixture-copies.mjs), and export
the copy with the contract script's `export` command. Docs lead the pin: land the
canonical change here first, then re-export each copy.

| Provenance | Copy | Used by |
|---|---|---|
| `commit` | Exact bytes plus a lock naming the full monorepo commit and the copy's SHA-256 hashes. Component CI runs `verify` against the monorepo at that commit. | [suggested-prompts](./suggested-prompts.md#distribution), [backend-keychain](./backend-keychain.md#distribution-and-verification), [condensed-timeline](./condensed-timeline.md#distribution) |
| `commit`, single file | One file of exact bytes, under any name, plus a lock with its `fileSha256`. The lock alone marks the copy as adopted. | intentd's scripts-compact, note-truncated-read, checkout-repo-config and event-stream-recovery copies; cloudlands-fe's turn-start copy; hello-capabilities copies in intentd and cloudlands-fe, adopted after the docs land (`scripts/<name>-contract.mjs`) |
| `revision` | One JSON file carrying the canonical file's integer `revision`. A case change bumps it. | browser-routing (`scripts/browser-routing-contract.mjs`) |

Each contract script's `check` (part of `make consumer-checks`) applies the same rules
to every adopted copy:

- A copy that is behind canonical only warns, so docs can land first. It must still equal a
  committed canonical version; with `revision` provenance it is matched against history.
- A copy that differs from the commit or revision it claims fails.
- A copy ahead of canonical fails.
- A copy locked to a commit outside this checkout's history fails.
- A component that references its copy but no longer has it fails.
- A single-file copy without its lock is a pre-adoption pin: it must equal a committed
  canonical version, and the component must not reference the lock.
- Today's validation rules apply only to the canonical file, never to an older copy.

`make check-fixture-copies` fails when a component file equals any past or present
version of a file under `fixtures/`, including merge resolutions, but no registered spec owns it.
It then runs every registered spec's check. The check compares
Git blob ids, so CI needs full history but no blob downloads (`fetch-depth: 0` with
`filter: blob:none`). There is no allowlist: register every copy.

Component CI that sparse-checks out a contract script at a lock's commit must also check
out `scripts/lib/fixture-copy.mjs`, which every contract script imports.

## Transfer selection fixture contract

[`fixtures/transfer-selection/contract.json`](./fixtures/transfer-selection/contract.json)
owns the deterministic import-to-renderer test inputs and independent expectations.
It covers `auggie` / `acp` / `augment` / `default` × `direct` / `history` / `prefix` /
`auto` × destination Codex enabled / disabled: exactly 32 cases, in that order, with
enabled before disabled. Stable IDs are `<sourceProvider>:<mode>:codex=<true|false>`.
This is a test artifact contract, not an addition to the daemon wire protocol.

### Input and consumer interface

`formatVersion: 1` and `normalizationVersion: 1` are required. The lightweight
[`check-transfer-selection-contract.mjs`](../../scripts/check-transfer-selection-contract.mjs)
validator owns the executable schema, rejects unknown contract/envelope/row keys,
and pins the matrix semantics. A deliberate contract change updates the JSON,
validator, tests and consumers together; silently weakening expectations fails.

| Field | Consumer behavior |
|---|---|
| `destinationDefaults` | Apply `provider`, `model`, `reasoningEffort` as `model.defaultProvider`, `model.default`, `model.defaultReasoningEffort`: `codex` / `gpt-6-astra` / `high`. |
| `enabledProviders` | Start with `{auggie: true}` and add `codex: case.codexEnabled`. Auggie is available in every case, even when the destination default is disabled. |
| `providersCatalog` | Seed the renderer's real provider-catalog reducer/selectors with these two protocol-shaped entries. Aliases are intentionally absent. |
| `models` | Per-provider cache rows (`id`, `provider`, `name`, `isDefault`, `effortLevels`). Seed a fresh affirmative daemon catalog using the current cache version key. Renderer transport maps each row to `{value: provider + ':' + id, label: name, description: '', effortLevels}`. |
| `cases[].input` | Merge these five **snake_case** columns into the archived `agent_session` row: `provider`, `model`, `reasoning_effort`, `last_turn_provider`, `last_turn_model`. JSON null is SQL NULL. |
| `cases[].expectation` | Select `expectations.explicit` or `expectations.auto`. Each contains independent `selection`, `firstTurn`, and `renderer` assertions. |
| `cases[].expectedPersistedSelection` | Compare raw active `provider`, `model`, `reasoning_effort` columns after import. The canonical `auggie:gpt6-astra` prefix retains its raw spelling; alias prefixes become `gpt6-astra`. |
| `cases[].expectedRawHistory` | Compare raw `last_turn_provider` / `last_turn_model` columns exactly, including alias spelling and nulls. Do not compare only a normalized store read. |

`history` has an unset active provider and matching last-turn history; `prefix`
has an unset provider plus `<sourceProvider>:gpt6-astra`. Direct selection and Auto
carry the source provider. Explicit public selection and first-turn resolution
must be `auggie` / `gpt6-astra` / `low`. Auto must resolve to `auggie` with unset
model and effort; the provider chooses its automatic model. Expectations encode
unset as JSON null, but the public session must **omit** `model` and
`reasoningEffort`, preserving real serialization rather than inserting nulls.

Each import uses an isolated temporary database, settings, workspace/assets roots,
fresh cache and local inert provider availability fixture. Set the archive header's
daemon version from the compiled generator, not a fixed release number. No provider
authentication, model request, live turn or user database is needed. Resolve the
first turn through the existing daemon resolver without launching it. Always clean
temporary state on success and failure.

Component harnesses must accept `TRANSFER_SELECTION_FIXTURE_ROOT`, an absolute path to this
directory containing `contract.json` and the generated `public-sessions.json`.
In a monorepo checkout, their default is this directory through the actual parent
monorepo; a standalone component checkout must set the variable to a matching
monorepo fixture directory. Fail with the missing filename and variable name when
required files are unavailable. Do not search another workspace, download implicit
fallbacks, or silently skip. The Node validator resolves `--fixture-root` first,
then the environment variable, then its own monorepo-relative directory, independent
of the caller's working directory.

### Generated output and freshness

The daemon test harness owns generation of `public-sessions.json`; public-session
goldens must never be hand-written. The emitter must exercise real
`workspace.import.begin`, `workspace.import.chunk`, `workspace.import.commit` and
`agent.getSession` service paths. Its final JSON envelope has exactly these fields:

```typescript
{
  formatVersion: 1,
  normalizationVersion: 1,
  provenance: {
    kind: 'intentd-public-import',
    generator: 'intent-svc-transfer/transfer-selection-contract',  // owning crate; see below
    intentdRevision: string,  // full lowercase 40-character checkout HEAD SHA
    intentdDirty: false,      // checked from the source worktree, never assumed
    generatorSha256: string,  // SHA-256 of the generator Rust source file bytes
    contractSha256: string,   // hashJson(parsed contract.json)
    payloadSha256: string,    // hashJson(normalized cases array)
  },
  cases: [{
    id: string,               // same IDs and order as contract.json
    session: object,          // FULL serialized public agent.getSession result
    persisted: { provider, model, reasoning_effort, last_turn_provider, last_turn_model },
    firstTurn: { provider, model, reasoningEffort },
  }],
}
```

`persisted` contains those five raw exported columns, including nulls; `firstTurn`
contains the actual resolver's provider/model/effort triple, with null for unset.
Neither is copied from expected values. The generator source is
`crates/intent-svc-transfer/src/transfer_selection_contract.rs`; its runner records
that file's byte hash and clean intentd HEAD. Every fresh or `--generated` envelope
must carry the `intent-svc-transfer/transfer-selection-contract` id. Only the
committed goldens (the `GOLDEN_FILES` in the fixture directory) may still carry the
historical `intent-services/transfer-selection-contract` id from before transfer
moved to its own crate, because goldens are never hand-edited. Remove that id from
`HISTORICAL_GOLDEN_GENERATORS` once both goldens are regenerated. `assertGenerated`
called with no options also admits the historical id; the cloudlands-fe fixture
loader relies on this for the committed golden and for any file it is given. Pass
`{ emitted: true }` to check a fresh emission strictly. Commit the harness before
producing a publishable envelope. Runtime version/cache timestamps stay in the isolated input
setup, not in provenance. No generated-at timestamp is needed.

Only four fields in each `cases[].session` may be normalized:

| Field | Replacement |
|---|---|
| `id` | `agent-transfer-contract` |
| `workspaceId` | `ws-transfer-contract` |
| `createdAt`, `updatedAt` | `2000-01-01T00:00:00Z` |

Use the validator's exported `normalizeCases` on real emitted rows; it validates
nonempty IDs and UTC timestamps, preserves all other fields and array order, and
does not mutate the input. No path is currently volatile in the public response,
so no path replacement is allowed. New fields, including paths, remain visible to
freshness comparisons. Provider/model/effort/history, null versus omission, status,
attention fields, and harness features must never be scrubbed. The public session
must be idle/inactive with empty messages and no imported effort capabilities or
configuration attention. Additive public fields are retained rather than filtered.

`hashJson` is SHA-256 of compact UTF-8 JSON with object keys sorted recursively,
array order retained and no trailing newline. It rejects non-JSON values. Use the
exported helper to avoid serializer differences. Source and generator hashes are
evidence, not authentication: a fabricated but rehashed envelope can only be
excluded by actual generation. The connected gate must generate twice into separate
temporary files, assert equal normalized payloads, bind each envelope to the actual
checkout SHA and generator byte hash, then compare the fresh payload with the
checked-in golden. Validate semantic assertions even when hashes match. Changes to
source revision alone do not invalidate an otherwise identical public payload.

From the monorepo root, compilation-free input/schema checks are:

```bash
node --test scripts/check-transfer-selection-contract.test.mjs
node scripts/check-transfer-selection-contract.mjs --inputs-only
```

With a real generated golden present, the default command requires and validates
it, explicitly reporting that freshness was not checked. `--generated <file>` can
select an emitted envelope instead. `--fresh <separate-emission.json>` compares a
fresh envelope with the golden; `--intentd-revision <sha>` and
`--generator-sha256 <sha256>` bind the fresh envelope (or `--generated` when used
alone) to independently measured source metadata. A missing file fails; passing
the golden itself, a symlink or hardlink to it as `--fresh` fails. `--inputs-only`
cannot combine with output/provenance options. It is the explicit mode for the
docs-first contract addition and is not a connected-test substitute.

The Node unit tests construct an internal **synthetic schema fixture** only. It
has no daemon provenance and must never become the golden. Negative controls
separately reject payload tampering, missing/duplicate cases, alias public identity,
changed history, Auto/first-turn drift and rehashed freshness drift. The maintained
daemon and ModelPicker tests must also demonstrate the historical alias regression
or an equivalent deliberate semantic mutation, with integrity checks satisfied.
Renderer assertions use the complete emitted session, real identity/catalog
selectors and isolated state/transport: explicit Auggie label or Auto (`Default
model` tooltip), with no warning, fallback action, model mutation or toast.

### Gate rollout

During the desktop-control rollout, retain the original `public-sessions.json`
byte-for-byte for daemon harnesses without a version declaration. A daemon
harness opts into the desktop artifact by committing intentd's
transfer-selection-expectation.json declaration (in intentd's `scripts/`
directory) containing exactly `{"version":"desktop-control-v1"}`; the
desktop-control harness,
[intent-hq/intentd#2245](https://github.com/intent-hq/intentd/pull/2245),
introduces it. The shared validator's
`resolveGoldenPath({ fixtureRoot, intentdRoot })` selects
`public-sessions.desktop-control-v1.json` when the checked-out intentd has the
declaration and the legacy `public-sessions.json` when it does not. The
declaration selects a fixed known filename; malformed or unknown versions fail.
There is no environment/path override, payload-based selection, or fallback when
a selected artifact is missing.
Both artifacts must be real clean-source generator output; neither may be edited
by hand. Regenerate the selected artifact using the daemon harness's
`scripts/test-transfer-selection-contract.sh --regenerate`, then export again
with `--output <absolute-separate-path>` to verify repeatability and provenance.

The connected runner independently resolves the expectation from the checked-out
daemon, compares every fresh case against that exact golden, and checks that
neither golden changed during the run. The default compilation-free CLI validates
both maintained artifacts. The four-field normalizer and complete-payload
freshness checks are unchanged. Old daemon heads/pins keep using the legacy
artifact with either renderer; new daemon heads/pins use the desktop artifact
with either renderer. Standalone renderer tests retain the legacy golden, while
connected tests always consume the actual freshly generated response. Land these
shared fixtures and selection helpers before the declaring daemon harness; let
the normal automated workflow advance pins afterward.

`make check-transfer-selection-contract` validates the complete matrix, golden and
provenance envelope without compiling Rust or installing the frontend. It is a
required row of `make consumer-checks`. Integrity alone does not prove freshness;
the connected Cargo-to-ModelPicker runner supplies that proof.

Publish this contract, its real generated golden and the lightweight checks first.
Standalone component CI then checks out monorepo `main` once per job, recording its
resolved full SHA; the validator and fixtures must come from that same checkout.
A missing validator or golden fails the job. Land the daemon harness, then the
renderer harness, with human merge permission, and let the automated submodule
bump advance both pins. Only after both recorded pins contain the harnesses may
the separate connected-runner/Makefile/reusable-workflow activation land. Never
advance gitlinks manually or treat a missing harness as a passing connected check.

The reusable workflow keeps its own monorepo workflow revision, replaces only the
calling component with its actual PR head (queue commit for `merge_group`), and
initializes the other component at the recorded monorepo pin. Once activated, it
runs the connected proof for both caller directions on every successful checkout,
without a changed-path filter. Local runs at two feature heads are useful evidence,
but do not establish that a not-yet-landed counterpart pin passes.

## Explicit resource reads

The [explicit GitLab resource-read contract](./methods/repository-resources.md)
covers a specified merge request or issue on an already configured instance,
independent of the workspace's default review project. These additions
use the daemon's shared detail caches and require the original connection's
`repositoryResourceRead: 1` capability. The catalog includes their three methods;
documentation and version numbers alone do not establish deployed availability.

## Compatibility policy (summary)

The protocol version is a `major.minor` pair: **additive** changes (new methods, new optional params, new presence-detected response fields) bump the minor version; **breaking** changes (removed methods, changed shapes) bump the major version. Additive response fields on an existing method do not change the golden-test-enforced catalog and ship within the current version — clients must detect them by **presence**, not by protocol version. The full policy and the complete version-by-version history live in [versioning.md](./versioning.md).

## How this doc set evolves

- **§ numbers are stable and citation-load-bearing.** intentd code comments, tests, and sibling docs cite "§5.5", "§6.5", etc. Never renumber existing sections; new content gets the next free number.
- **New §5.x subsections** go into the `methods/` file whose domain they belong to (see the map above), or a new `methods/*.md` file for a genuinely new domain — in either case, add the subsection to this README's map (the single canonical § → file map; [05-method-catalog.md](./05-method-catalog.md)'s index just points here).
- **Version-history entries** are appended to the narrative in [versioning.md](./versioning.md), and the current-version headers there and in this README are updated together.
- **New top-level sections** (§11, …) get their own `NN-*.md` file and a row in the map above.
- **Browser-tab action-result contract** (§5.9) is mirrored on three surfaces: the `errorCode` bullet list in [methods/files-terminal-browser.md](./methods/files-terminal-browser.md) (canonical), the cloudlands-fe executor's `errorCode` union (`browser-action-executor.ts` / `embedded-browser-cdp-service.ts`), and intentd's `ws.browser.docs("overview")` text (`bindings/browser_docs/overview.md`). `make docs-check` cross-checks the tokens and the `displayed` field across all three. The docs lead the pin for additions: add the canonical bullet first — the check only warns while a pinned component does not carry the token yet — then land the component PRs; an FE union/alias token absent from the canonical documentation is an error; the intentd overview is checked only for documented tokens it lacks. For a removal the order reverses: drop the token from the components first (the check warns about the now-extra bullet) and remove the bullet after the bump. A rename is an addition: document the new token first (keep the old bullet), rename in the components, then drop the old bullet after the bump.

The shared-host extension is [§5.49 Shared host membership](./methods/shared-host-membership.md): roles, scoped invitations, collaboration credential purpose, personal pairing, authenticated devices and client compatibility. Its behavioral conformance table is the implementation test contract for desktop, daemon and iOS consumers.

### Desktop control

[§5.51 Desktop control](./methods/desktop.md) defines capability-gated macOS and
Windows sessions, agent startControl/endControl, local Stop, consent and native
execution. Its [static fixtures](./fixtures/desktop-control/contract.test.mjs)
are contract checks, not proof of packaged native support.

### Secret requests

[§5.56 Secret requests](./methods/secrets.md) lets a top-level agent ask the
user for a secret through a masked card. The daemon holds values in memory only,
scoped to the requesting agent, and passes them only to that agent's
`ws.host.exec` calls. Intent itself never stores or sends a value, and redacts
exact matches from that output; a command that prints a transformed value, or
writes one to disk, is outside that protection.

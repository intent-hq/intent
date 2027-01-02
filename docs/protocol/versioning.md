> Part of the [Intent JSON-RPC protocol docs](./README.md) — Protocol Version & Compatibility.

The [script run monitor extension](./methods/script-monitors.md), added in protocol
12.1, provides three router methods and five events, plus additive runId and agent
waiting projections, optional regex/line-count OR triggers and required one-shot
TTL. `scriptMonitors: 1` gates the full contract. Protocol 13.0 retains this
capability; documentation alone does not identify a carrying desktop release.

## Protocol Version & Compatibility

**Documented version:** `18.2` — primary-client RPC rename and agent MCP bindings, on top of 18.1's composer autocomplete, 18.0's guided Antigravity setup retirement, 17.0's CoW isolation setting retirement, 16.0's per-agent CoW sandbox retirement and 15.5's Agent Plugins, 15.4's bounded object reads, 15.3's plain-folder workspaces, 15.2's retired workspaces and 15.1's discussions, guest roles, scoped repository pages and GitLab child Git policy (intentd advertises all four at protocol 15.2); 15.4 is not a shipped-version claim.
Every extension retains its independent support gate.

**Version 18.2 — primary-client RPC rename and agent MCP bindings (additive).**
Renames `workspace.getBrowserClient` / `workspace.setBrowserClient` to canonical
`workspace.getPrimaryClient` / `workspace.setPrimaryClient` ([§5.1](./methods/workspace.md#51-workspace)),
returning `{ primaryClient }` with the same state shape while retaining
`workspace.getBrowserClient` / `workspace.setBrowserClient` as wire aliases in `METHOD_ALIASES`
that keep returning `{ browserClient }` for older clients. `Workspace.browserClientId` and the
`workspace:updated { changes: { browserClientId } }` delta keep their wire names. Adds the agent
MCP bindings `ws.workspace.getPrimaryClient()` and `ws.workspace.setPrimaryClient(clientId)`
(`null` clears; rejects the virtual Chief workspace and unknown `clientId`), and enriches
`ws.browser.clients()` client entries with optional `hostname`, `prettyHostname`, `deviceKind`
and `canHostDesktop` (and `canHostDesktop` on each connection) so agents can identify the user's
active computer before switching. Older daemons (`< 18.2`) return `-32601` for
`workspace.getPrimaryClient` / `workspace.setPrimaryClient`; clients gate on `protocolVersion >= 18.2`
and fall back to the legacy names. No store migration; no `harnessVersion` bump.

Also within 18.2 (additive settings and MCP-only binding; no method-catalog change, so no
version bump): **compaction between turns** ([§5.5](./methods/agents.md#resume-cost-context-usage-compaction-and-hand-off) "Turn-boundary compaction",
`agents.turnCompact*`), the self-scoped `ws.agent.compact(instructions?)` binding and its
notice trigger `"agent"`, `context` in `ws.agent.snapshot()`, and
`agents.imageRetentionTurns`. Behavior only: `workspaceApi.maxOutputChars` defaults to
`25000`, and tool images are reduced before a model sees them (§5.22).

Also within 18.2 (additive paged read + bounded detail row; no store migration): **bounded
`workspace.get` and `workspace.listPullRequests`**
([§5.1](./methods/workspace.md#paged-pull-requests-workspacelistpullrequests),
[§5.23](./methods/workspace.md#523-usage-metrics--workspacegettokenusage)). To stop
`workspace.get` from growing linearly with agent count and PR history: `workspace.get` (and
workspace mutation responses) omit `tokenUsage` (served solely by `workspace.getTokenUsage` +
`workspace:tokenUsage-changed`); `agentSummary` keeps true `count` while capping `agents` and
`agentIds` at 50 highest-priority live/ancestor/top-level/recent entries (`WORKSPACE_AGENT_SUMMARY_CAP`);
and `workspace.get` caps `pullRequests` at 5 (`WORKSPACE_LIST_PR_CAP`, keeping per-PR
`headSha`/`author`) with `pullRequestsTotal` when truncated. Adds the paged read
`workspace.listPullRequests { workspaceId, limit?, nextToken? } -> { pullRequests, total, nextToken }`
for the full merged PR pool; older daemons answer `-32601` and clients fall back to
`workspace.get`.

Also within 18.2 (additive optional response field, presence-detected; no method-catalog
change, so no version bump): **runner waits** ([§5.7](./05-method-catalog.md#systemstatus--runner-waits-additive)).
On a machine that runs agents for backends, `system.status` gains administrator-only
`runnerWaits`: per backend, the launches not started yet with their stage and wait, the
home locks with the operation holding each and its waiters, and the checkout caches' lock.
[Diagnose a stuck runner](./methods/nodes.md#diagnose-a-stuck-runner) says how to read it.
Older daemons omit it.

Also within 18.2 (additive optional field, presence-detected; no method-catalog change, so no
version bump): **structured MCP tool identity** ([§7](./07-agent-streaming.md)). `agent:tool:call`
carries optional `mcp: { server, tool }` and the `tool_use` block carries the same value as
`metadata.mcp`, taken only from adapter metadata, never from the display title. Older daemons
omit both; clients fall back to title parsing.

Also within 18.2 (additive capability-gated streaming transport + router method; no store migration, no version bump): **binary HTTP `Range` media streaming** ([§1.5](./01-transport.md#15-mediaticket--binary-http-range-media-streaming-additive-mediastream-1), [§2.8](./02-authentication.md#28-media-streaming-tickets-additive-mediastream-1), [§5.9](./methods/files-terminal-browser.md#binary-media-streaming-additive-mediastream-1)). Adds `media.mintTicket` and `GET`/`HEAD /media/<ticket>` (on HTTPS/WSS, over local UDS/named pipe via first-byte dispatch, and proxied across `intentd-router` mTLS for cloud/multi-tenant hosts), plus the executor-credential-gated `GET`/`HEAD /node/media` endpoint for binary Head-to-Executor streaming of remote `workspace.home` files (falling back to `homeCall("file.readChunk")` on older executors). Gated by exact integer `server.capabilities.mediaStream: 1`; older daemons omit it and clients fall back to `file.readChunk` / `note.readAssetChunk`.

Also within 18.2 (additive create params, runtime fields and capability; capability-gated,
so no version bump): **service readiness** ([§5.8](./methods/scripts.md#service-readiness-prepared-additive-extension)).
`script.create` accepts mutually exclusive optional `healthUrl` and `readyPattern` on
`mode: "service"`, persisted and returned on the definition, plus the input-only
`clearReadiness: true` to remove an existing contract on upsert. For a configured service,
`script.status`, each list entry's `runtime` and the `script:state` runtime snapshot carry
`ready` and `readiness { state, checkedAt?, lastStatus?, lastError? }`; scripts without a
contract omit both, and absent `ready` means unknown, never ready. Support is detected by
exact integer `scriptReadiness: 1`, independent of `scriptLifecycle`. Older daemons may
silently ignore the new create params, so clients send them only with the capability. Adds
store columns for the contract (no backfill); no new methods or events.

Also within 18.2 (additive optional response field, presence-detected; no method-catalog
change, so no version bump): **whole-host CPU usage on `system.status`**
([§5.7](./05-method-catalog.md#systemstatus--host-cpu-usage-additive-optional)).
`system.status` adds optional, presence-detected, administrator-only `hostCpuPercent`
(whole-host CPU usage across all cores in `[0.0, 100.0]`, sampled on the background ~1 s
cadence; omitted until the second sample establishes a delta and on older daemons). Existing
`cpuPercent` remains daemon-process CPU. No store migration.

Also within 18.1 (additive optional fields, presence-detected; no method-catalog change, so no
version bump): **persisted quota-failure classification on agent sessions** (§5.5
`AgentLite`/`AgentSession`, §6.5 `agent:status-changed`). Terminal failures classified as
`"quota-exceeded"` persist `stopReasonErrorCode` and (when resolvable) `stopReasonProviderId`
alongside `stopReason` and `stopReasonTimestamp`, and clear them wherever `stopReason` clears
(turn begin, `agent.retry`). Omitted when absent on row projections and unclassified error
events; cleared to `null` alongside `stopReason: null` on status-clear events. Older daemons
omit both fields and fall back to live-only `agent:failed` classification.

**Within 18.1 — condensed timeline pagination (additive, prepared).**
Adds `agent.getCondensedTimeline` and `agent.getCondensedGroup`
([§5.5](./methods/agents.md#condensed-timeline-pagination-prepared)), the opt-in
`chat.subscribe` `timeline: "condensed"` mode with `kind: "timeline_delta"` settlement
patches ([§7.1](./07-agent-streaming.md)), and the shared classifier fixture contract
([condensed-timeline.md](./condensed-timeline.md)). Gated by exact integer
`server.capabilities.condensedTimeline: 1`. Older daemons omit the capability and answer
`-32601` for the new methods; clients fall back to `agent.getConversation` and raw
`chat.subscribe`. Planned store migration: one compact clustered side table
(`agent_message_timeline_meta`) with lazy per-agent backfill.

**Within 18.1 — resume cost (additive, intent-hq/intent#10787).**
Persists `contextUsage` and adds `contextUsage.cacheExpiresAt` / `cacheLifetimeMs`, the
`compactable` agent field, the router methods `agent.compact` and `agent.handOff`,
`context_compaction` notice rows, opt-in auto-compaction, four `agents.*` settings, and
read-only retired transcript reads for `ws.agent.readConversation` /
`ws.agent.getMessageBlock`. Gated by `agentCompact: 1` and `agentHandOff: 1`
([§5.5](./methods/agents.md#resume-cost-context-usage-compaction-and-hand-off)). One store
migration (an agent context-usage side table).

Also within 18.1 (additive setting; no version bump): **local Whisper on an
orchestrator** ([§5.41](./methods/voice.md), [§5.12](./methods/settings.md)). The
TOML-backed setting `voice.whisper.allowOnOrchestrator` (boolean, default `true`,
pinned `false` on hosted multi-tenant orchestrators; changeable only over the local
UDS seat, read live) controls whether an orchestrator built with the engine sends
`server.capabilities.localWhisper: 1` and serves `voice.whisperModels.*` and
`provider: "whisper"`. While it is off, the orchestrator refuses them with `-32003`;
node daemons always refuse. Older daemons answer the setting with `-32602` (or
default it `false` before the default flip). No store migration.

Also within 18.1 (additive optional response field; no version bump): **host load averages on
`system.status`** ([§5.7](./05-method-catalog.md#systemstatus--host-load-averages-additive-optional)).
`system.status` adds optional, presence-detected, administrator-only `loadAverage: { one, five,
fifteen }` (host 1-, 5-, and 15-minute load averages, sampled on the background ~1 s cadence;
omitted on Windows and older daemons). No store migration.

Also within 18.1 (additive optional param; no version bump): **`presence.update` `idle`**
([§5.46](./methods/presence.md#presenceupdate--focus--typing)). Desktop clients send
`idle: true` while nobody uses the computer; the daemon uses it, with a visible window, to
mark push-relay rows `desktopActive` so phones stay quiet while someone works at a desk.
Older daemons ignore it; older clients omit it. No store migration.

**Version 18.1 — composer autocomplete (additive).**
Adds the router method `input.autocomplete` ([§5.59](./methods/input.md)): given the
composer draft `text` (1–2,000 chars) and recent conversation `context` (0–4,000
chars), the daemon asks Kilo Gateway or OpenRouter for a short continuation and
answers `{ completion }`. Every configuration or upstream failure (off, OpenRouter
without a key, 404, 429, 4 s timeout, network or parse error) answers
`{ completion: "" }`; only malformed params are `-32602`. Daemon-global, owner and host
members only. Adds the settings-catalog entries `autocomplete.enabled` (default
`false`), `autocomplete.service` (`kilo` | `openrouter`), `autocomplete.model`
(`nvidia/nemotron-3.5-lightning` | `particle-ai/particle-1`), TOML-backed under
`[autocomplete]`, plus the sensitive `autocomplete.kilo.apiKey` and
`autocomplete.openrouter.apiKey` ([§5.12](./methods/settings.md)). Clients detect
support by `autocomplete.enabled` in `settings.list`; older daemons return `-32601`
for the method. No store migration; the router surface gains one method.

Also within 18.1 (additive methods, event and capability; capability-gated, so no version bump):
**guided provider auth flow** ([§5.62](./methods/provider-auth-flow.md)).
`server.capabilities.providerAuthFlow: 1` (present on `regular` daemons; omitted on
`orchestrator` and `node`) gates five administrator-only router methods (`providers.authFlow.start`,
`providers.authFlow.status`, `providers.authFlow.submitCode`, `providers.authFlow.deliverCallback`,
`providers.authFlow.cancel`) and the global `providers:auth-flow-changed` event. The daemon runs
the official Claude Code CLI (`claude auth login --claudeai` or `claude setup-token`) inside a
private PTY with a `$BROWSER` capture shim so clients can complete local or remote sign-in without
a terminal drawer and persist `CLAUDE_CODE_OAUTH_TOKEN` profiles without tokens crossing the wire.
Older daemons omit the capability and answer `-32601`, keeping the terminal-drawer and manual-paste
paths. No store migration; the router surface gains five methods.

Also within 18.1 (additive error discriminator and behavior change; no version bump):
**purge drains remote agents**. `workspace.retire` of a standalone `cow` / `direct`
checkout first gives the workspace's remote agents `workspace-retired` final stops and
waits a bounded time for their machines' acknowledgements, instead of refusing while
any remote agent exists. A refusal of such a checkout is now
`-32602 { code: "retire-refused", reason: "local-work" | "remote-agents", ... }`
([Retired workspaces](./methods/workspace.md#retired-workspaces)); older daemons
answer `{ code: "invalid-params" }` with an English message, so clients fall back to
their generic text. No store migration.

Also within 18.1 (additive send priority, queue mode, row field and capability;
capability-gated, so no version bump): **agent steer**
([§5.5](./methods/agents.md#steering-a-running-turn)).
`server.capabilities.agentSteer: 1` gates it. Adds `priority: "steer"` to
`agent.sendMessage` and `agent.sendToTask`, `mode?: "interrupt" | "steer"` to
`agent.sendQueuedMessageNow`, the `AgentLite.steerable` field,
`agent:updated { agentId, steerable }`, the `steer-unsupported` refusal and the
`messageMetadata.delivery: "steer"` row marker. The `ws.agent.send` /
`ws.agent.sendToTask` bindings steer a busy steerable target by default. Older daemons
omit the capability and field, and treat `"steer"` as queue-if-busy. No store
migration.

Also within 18.1 (additive refusal `data.code`; no version bump): **replica
refusal** ([§9](./09-error-codes.md)). An orchestrator replica refuses a method it
does not serve with `-32003` `{ code: "owner-required", method, leaseHolder,
retryable }`. Desktop daemons and lease-holding orchestrators never return it.
Clients treat an unknown `data.code` on `-32003` as a refusal, as before.

Also within 18.1 (placement behavior; no new field, so no version bump): **open
placements follow the strategy**. A create whose placement is open (none, or only
`os`, `arch`, `target: "remote"`) tries the creating agent's own place first when it
satisfies those constraints, then walks the ordered list in the strategy's order,
filtered by platform; an explicit `nodeId`, `cloudMachineId` or `target` other than
`"remote"` is honored as before. A remote agent's unplaced sub-agent therefore falls
back to the list when its parent's machine refuses, where it used to fail
([ordered machine list](./methods/nodes.md#ordered-machine-list),
[sub-agents of remote agents](./methods/nodes.md#sub-agents-of-remote-agents)).

Also within 18.1 (additive method, capability and row field; capability-gated,
so no version bump): **machine roles**. Owner-only `remoteMachines.setRole
{ row, role }` saves `"auto"`, `"overflow"`, or `"onRequest"` per row of the
ordered machine list; each `MachineOrderRow` adds `role` (defaulting to
`"auto"` for local/machines and `"overflow"` for cloud entries). Under
`leastBusy`, `overflow` rows burst after non-busy/unknown `auto` rows and
before busy rows; under both strategies, `onRequest` rows are skipped by
unconstrained automatic placement while still matching platform-constrained
(`os`/`arch`) and explicit placements
([machine roles](./methods/nodes.md#machine-roles)). Support is detected by
exact integer `machineRoles: 1` (advertised only with `machineStrategy: 1` and
`machineOrder: 1`); older daemons return `-32601` and clients hide role
controls. No store migration; the router surface gains one owner-only method.

Also within 18.1 (additive method, capability and report field; capability-gated,
so no version bump): **machine strategy**. Owner-only `remoteMachines.setStrategy
{ strategy }` saves `"order"` (default) or `"leastBusy"` beside the ordered machine
list; `remoteMachines.order` and the `remoteMachine:changed` `{ order }` event add
`strategy`. Under `leastBusy` the walk and `target: "remote"` without `nodeId` try
the rows ranked by load (agent slots, host memory and load average) instead of the
user's order; admission and refusals are unchanged
([machine strategy](./methods/nodes.md#machine-strategy)). The capabilities
report's `resources` and `MachineLoad` add optional `loadAveragePercent`
([node link](./node-link.md#capabilities-report)); no nodeProtocol version. Support
is detected by exact integer `machineStrategy: 1`; older daemons return `-32601`
and clients hide the picker. No store migration; the router surface gains one
method.

Also within 18.1 (additive option, capability and error reason; capability-gated,
so no version bump): **isolated sub-agents**. `agent.create`, `agent.delegate`
(single, batch top level and object entries) and `agent.wakeOrCreate`'s `create`
take `isolated: true`: the agent gets its own checkout and is never placed in a
shared one. A sub-agent on its parent's machine or sandbox gets a new checkout from
a copy of the parent's work instead of the parent's checkout; "This computer" counts
only through a local runner. The `placement-unavailable` reason `no-isolated-place`
and the `-32602` `isolated-conflict` code are new
([isolated sub-agents](./methods/nodes.md#isolated-sub-agents)). Support is detected
by exact integer `isolatedPlacement: 1`. A regular daemon also advertises
`localRunners: 1`: "This computer" gives isolated checkouts through a second
intentd under its data dir, paired as an ordinary machine
([local runners](./methods/nodes.md#local-runners)). No store migration and no
nodeProtocol version.

Also within 18.1 (behavior change, no new field, so no version bump): **effective
provider enablement** ([rule](./methods/settings.md#effective-provider-enablement)).
With a saved `providers.enabled` map, a disableable provider without an entry is
now off unless it is the base provider of the effective `model.defaultProvider`;
before, only an explicit `false` turned a provider off. No saved map still means
every provider is on, so headless machines and cloud sandboxes are unchanged.
Every launch gate, a machine's capabilities report and
`host.executionContext.enabledProviderIds` follow the rule, and a
`model.defaultProvider` change now also changes the projection and a machine's
report. Owner clients read `enabledProviderIds` too and stop re-deriving
enablement from settings. No method, event, field or error code changes.

Also within 18.1 (additive methods and capability; capability-gated, so no version
bump): **repository creation** ([§5.27](./methods/integrations.md#creating-repositories),
[§5.53](./methods/repository-checkout.md#creating-a-project)).
`server.capabilities.repoCreate: 1` gates the router methods `github.repos.owners`
→ `{ owners }` and `github.repos.create { owner, name, private?, description? }` →
`{ repo }` (initial README commit; a taken name is `-32602`
`repo-name-taken`), plus, with `gitlabCheckout: 1`, `sourceControl.checkout.namespaces`
and `sourceControl.checkout.createProject` (new unavailable reason `name-taken`). All
four are host Owner only (a Member gets `-32003` `repo-create-owner-only`); the two
`github.repos.*` methods are also never callable by agents (`ws.rpc` gets
`forbidden-to-agent`), while the GitLab pair keeps the checkout methods' agent
classification; guests are
refused by the allowlist (the frozen refusal baseline becomes 205).
Older daemons answer `-32601` and clients offer Clone only. Behavior change on
orchestrators only: `workspace.create` with `plainFolder: true`, `isNewRepo: true`,
`clonePath`, `worktreePath`, legacy `path` or a new local `repositoryPath` is refused
`-32003` `orchestrator-mode`
([local folders on an orchestrator](./methods/workspace.md#local-folders-on-an-orchestrator)).
No store migration; the router surface gains four methods.

Also within 18.1 (additive method, send param, row field and capability;
capability-gated, so no version bump): **conversation goal**
([§5.5](./methods/agents.md#conversation-goal), [intent-hq/intent#9646](https://github.com/intent-hq/intent/issues/9646)).
`server.capabilities.conversationGoal: 1` gates it. Adds the router method
`agent.setGoal { agentId, workspaceId?, goal: string | null }` →
`{ action, goal, noticeMessageId? }` (user callers only; refused through `ws.rpc`),
the top-level `interpretCommands?: boolean` param on `agent.sendMessage` and
`agent.queueMessage` (a `/goal` command then answers
`{ success: true, queued: false, command }` with no user row, queue entry or turn),
the presence-detected `goal` field on `AgentLite` and `agent.getSession` (omitted
when unset), `agent:updated { agentId, goal }` (`null` = removed), and transcript-only
`role: "system"` rows with `metadata.type: "goal_command"`. Store migration adds
`agent_session.goal`. Older daemons omit the capability, ignore
`interpretCommands`, deliver `/goal …` as text, and answer `agent.setGoal` with
`-32601`.

Also within 18.1 (additive method and capability; capability-gated, so no version
bump): **remote setup retry** ([§5.50](./methods/nodes.md#retrying-a-remote-agents-setup)).
`server.capabilities.remoteSetupRetry: 1` gates the router method
`agent.retrySetup { workspaceId, agentId }` → `{ agentId, setup }`, which runs a
remote agent's failed setup script again in its kept checkout; the remote agent's
`ws.workspace.retrySetup()` does the same for its own checkout. **nodeProtocol 22**
adds the `setupRetry` / `setupRetryReply` frames
([link contract](./node-link.md#setup-retry-nodeprotocol-22)); daemons offer
`{ min: 7, max: 22 }`. Older daemons answer `-32601`. No store migration; the
router surface gains one method. The documented surface is **511 / 456 / 55**.

Also within 18.1 (additive methods, setting and capability; capability-gated, so
no version bump): **local Whisper transcription**
([§5.41](./methods/voice.md), [§5.12](./methods/settings.md)).
`server.capabilities.localWhisper: 1`, sent only by a regular daemon built with the
in-process whisper.cpp engine (macOS, Linux and x86_64 Windows MSVC builds; earlier Windows builds lack it), gates the `whisper` value of `voice.provider` and of
the `voice.transcribe` `provider` param (WAV audio only; result
`provider: "whisper"`), the TOML-backed setting `voice.whisper.model` (`tiny` |
`base` | `base.en` | `small` | `small.en` | `large-v3-turbo-q5_0`, default `base`)
and the owner-only router methods `voice.whisperModels.list` →
`{ models, selected }`, `voice.whisperModels.download { model }` → `{ state }` and
`voice.whisperModels.delete { model }` → `{ deleted }`. A model that is not
downloaded fails `voice.transcribe` with `-32603`
`data.code: "voice-whisper-model-missing"`; node and orchestrator daemons refuse
with `-32003`. Older daemons answer the methods with `-32601` and reject
`provider: "whisper"` with `-32602`. No store migration; the router surface gains
three methods.

Also within 18.1 (node link only, no router change): **home agents push to
GitHub**. **nodeProtocol 23** lets a top-level agent in a workspace home's
checkout carry `launch.forge`: the home checkout goes to `intent/home/<homeId>`,
which tracks the workspace branch, and the agent gets the credential helper
([link contract](./node-link.md#forge-in-a-home-nodeprotocol-23)). The optional
`launch.forgeModules` gives a top-level agent's GitHub submodules their `origin`
([link contract](./node-link.md#submodule-origins-of-a-top-level-agent)); daemons
offer `{ min: 7, max: 23 }`. On an older link a home agent fetches through the
backend as before. No store migration and no router change.

Also within 18.1 (node link and one setting, no router change): **remote agents
on GitLab**. **nodeProtocol 24** lets the backend send its GitLab token in a
`forgeToken` frame whose `host` is the bound GitLab instance root, and adds
`launch.forge.gitlab`: remote agents get `GITLAB_TOKEN` (and `GITLAB_HOST` for a
self-managed instance), a top-level agent of a GitLab workspace gets `origin`,
the workspace branch and a credential helper for that instance, and the machine
seeds its checkout caches from GitLab
([link contract](./node-link.md#gitlab-on-the-machine-nodeprotocol-24)). The new
setting `sourceControl.gitlab.shareTokenWithRemoteMachines` (boolean, default
`true`) gates it ([§5.12](./methods/settings.md)). Daemons offer
`{ min: 7, max: 24 }`; on an older link GitLab workspaces start as before. No
store migration and no router change.

Also within 18.1 (additive row field, no capability change): **conversation goal
attribution** ([§5.5](./methods/agents.md#conversation-goal-attribution)). The
presence-detected `goalSetBy: { principalId, displayName, login }` rides `AgentLite`,
`agent.getSession`, the `/goal` command result, the `agent.setGoal` result and
`agent:updated` (`null` when removed or unattributed). Clients show it only when
`Workspace.memberCount > 1`. Store migration adds `agent_session.goal_set_by`. Daemons
without it omit the field, and clients show no attribution.

Also within 18.1 (additive row field and event field, no capability change):
**persisted secret-request resolutions** ([§5.56](./methods/secrets.md#agent-notices)).
Answering a secret card persists `requestId -> "provided" | "declined"` in session
metadata (capped at 100, oldest evicted), served as `AgentLite`
`metadata.secretRequestResolutions?` on `agent.get` only and pushed as
`agent:updated { agentId, secretRequestResolutions }`. Secret notices are no longer
merged with the same user's queued messages. No store migration. Daemons without it
omit the field, and clients fall back to the transcript notice.

Also within 18.1 (additive capability; no version bump): **lineage sender
verification** ([§5.17](./methods/client-hello.md#lineage-sender-capability)).
`server.capabilities.lineageSenderVerified: 1` announces that `messageMetadata.type`
`"lineage_message"` / `"chief_message"` and `fromWorkspaceId` are daemon-stamped only;
caller-supplied copies are dropped from agent and unattributed sends. Clients show a
cross-workspace sender only with it. A composed `"lineage_message"` also carries the
daemon-only `senderVerified: true` (additive), and clients require it per message. A
store migration removes every copy stored before the reservation, and workspace import
drops it, so older messages show as plain agent messages.

Also within 18.1 (additive row field, create option and capability; capability-gated,
so no version bump): **workspace lineage**
([§5.1](./methods/workspace.md#workspace-lineage)). `server.capabilities.workspaceLineage: 1`
gates the presence-detected `Workspace.parentWorkspaceId` row field and the
`workspace.create { parentWorkspaceId }` option (validated before any side effect;
`-32602 { code: "parent-workspace-not-found" }`; never written by `workspace.update`).
`ws.workspace.proposeSibling` cards carry the proposer as `parentWorkspaceId`.
`ws.crossWorkspace.*` admits a direct parent or child in any repository and adds the
binding-only `listAgents`, `readConversation` and `send` (lineage relatives only), and
`ws.workspace.details()` adds `parent` and `children`. Store migration adds
`workspace.parent_workspace_id`. Older daemons ignore the option and omit the field. No
method-catalog change.

**Version 18.0 — guided Antigravity setup retirement (breaking).**
Antigravity now runs the user's `agy` CLI as `agy acp` (agy 1.5.0 or later;
[intent-hq/intentd#3267](https://github.com/intent-hq/intentd/pull/3267)). The fast-path
methods `providers.setup.status`, `providers.setup.start`, `providers.setup.login` and
`providers.setup.cancel` now return `-32601 Method not found`, the daemon no longer sends the
`providers.setup.openLogin` reverse RPC, and `server.capabilities.antigravitySetup` is no
longer advertised ([§5.44](./methods/models-providers.md#544-guided-antigravity-setup)).
The `intentd provider login antigravity` command is removed; sign in with `agy acp --login`.
The `antigravity` catalog row reports `command: "agy"`, `loginCommandHint: "agy acp --login"`
and `supportsTestPrompt: true`. Clients gated the setup surface on the capability, so older
apps hide it against an 18.0 daemon. No store migration. The documented surface is
**497 / 443 / 54** (dispatchable / router / fast path), four fast-path methods fewer, and
the reverse-RPC list drops to five names.

Also within 18.0 (behavior only, no wire change): **idle Unsloth servers stop**. A server the
daemon started stops after about 15 minutes with no live agents on its model and leaves `servers`
([§5.37](./methods/system-observability.md)). The next spawn for the model starts it again.

Also within 18.0 (additive stop param and status field, no version bump): **stop one Unsloth
model**. `unsloth.stop` takes an optional `repoId` that stops only that model's server, and
`unsloth.status` reports `stopByModel: true` ([§5.37](./methods/system-observability.md)). Older
daemons ignore `repoId` and stop every server, so clients send it only when `stopByModel` is
`true`.

Also within 18.0 (additive status field and refusal field, no version bump):
**one managed Unsloth server per model**. The daemon runs one Unsloth server per model while a
memory budget allows, stopping idle servers first when it does not. `unsloth.status` adds
`servers` (every running server; the top-level fields describe the most recently used one),
`unsloth.stop` stops every server, and the switch refusal adds `unloadedModels`
([§5.37](./methods/system-observability.md), [§5.5](./methods/agents.md)). Older daemons omit
both fields; clients treat a missing `servers` as the single top-level server.

Also within 18.0 (additive refusal and reserved metadata key, no version bump):
**Unsloth model switch confirmation**. A user-origin `agent.sendMessage` that would make
the managed Unsloth server unload the model other local agents run on is refused with `-32602`
`unsloth-model-switch-confirmation-required`, naming those agents; a resend with
`messageMetadata.confirmUnslothModelSwitch: true` proceeds
([§5.5](./methods/agents.md)). Older daemons never refuse, so clients need no gate.

Also within 18.0 (additive event value, no version bump): **initial agent create step**.
A `workspace.create` with a `progressId` whose initial agent is placed on a machine emits a
`git:clone:progress` frame with the new phase `agent` at 97 ("Starting agent on <machine
name>...") between `finalizing` and `complete` ([§6.5](./06-events.md)). Older clients show
their generic label for an unknown phase; older daemons never send it.

Also within 18.0 (additive event field, no version bump): **clone download counters**.
`git:clone:progress` `receiving` frames carry an optional `transfer { receivedObjects,
totalObjects, receivedBytes?, bytesPerSecond? }` parsed from git's progress line, and a
frame re-emits when only these counters change ([§6.5](./06-events.md)). Older clients
ignore the key; older daemons never send it, so clients show it only when present.

Also within 18.0 (behavioral change, no method-catalog change, so no version bump):
**shared quick action defaults deprecated**. `quickActions.defaultModel` and
`quickActions.defaultReasoningEffort` are folded into each action's
`typeOverrides` / `typeReasoningEffortOverrides` once at boot and removed from
`config.toml`; they stay in the catalog read-only, `settings.update` ignores writes to them,
and `agent.completeOnce` no longer reads them
([§5.12](./methods/settings.md), [§5.32](./methods/agent-aux.md#532-agentcompleteonce--one-shot-promptcompletion);
[intent-hq/intentd#3349](https://github.com/intent-hq/intentd/pull/3349)).

Also within 18.0 (additive methods and capability; capability-gated, so no version
bump): **provider session import**. The owner-only router methods
`agent.importableSessions.list` and `agent.importSession` list the sessions that the
daemon host's enabled providers can list and load over ACP, and import one into a
workspace as a new agent with its history
([§5.5 Importing provider sessions](./methods/agents.md#importing-provider-sessions)).
Support is detected by exact integer `sessionImport: 1` on `client.hello`
`server.capabilities` and `system.capabilities`; older daemons omit it and return
`-32601` for both methods, and clients hide the import option. No store migration.
The documented surface is **499 / 445 / 54** (dispatchable / router / fast path).

Also within 18.0 (additive methods, capability, mode value and link version;
capability-gated, so no version bump): **ordered machine list and orchestrator
mode**. The owner-and-member router method `remoteMachines.order` and the
owner-only `remoteMachines.setOrder` keep one user-ordered list of the places a
backend can run agents ("This computer", exposed machines, cloud entries); a
placement without a machine walks it top-down, `target: "remote"` uses its order,
and agent-facing machine lists follow it, numbered
([ordered machine list](./methods/nodes.md#ordered-machine-list)). Support is
detected by exact integer `machineOrder: 1`; `remoteMachine:changed` adds an
`{ order }` variant and `remoteMachines.models` rows add `kind`, `rank` and cloud
rows. `daemon.mode` and the reported `daemonMode` add the value `"orchestrator"`
(`intentd serve --orchestrator`): a daemon that runs no provider process itself
and refuses local work with `-32003` `orchestrator-mode`
([orchestrator mode](./methods/nodes.md#orchestrator-mode)). The new mode value
is not behind a capability: clients treat an unknown `daemonMode` as unknown,
so an older app shows an orchestrator as a full daemon, still offers "This
machine", and gets the `orchestrator-mode` refusal when it is chosen. That is
the accepted fallback. The `placement-unavailable` reason
`no-agent-machine` and the `-32602` `order-stale` code are new. **nodeProtocol 18**
adds the `oneShot` / `oneShotReply` frames that run an orchestrator's quick
actions on a machine ([link contract](./node-link.md#quick-actions-on-the-machine-nodeprotocol-18));
daemons offer `{ min: 7, max: 18 }`. No store migration beyond the new order
table, whose first rows keep "This computer" first. The documented surface is
**501 / 447 / 54** (dispatchable / router / fast path).

Also within 18.0 (additive method, capability, row field and link version;
capability-gated, so no version bump): **workspace homes**. On an orchestrator
each workspace has a home machine that holds its home checkout; terminals, home
script runs, the setup script, file and git views and the app's `host.exec`
run there ([workspace homes](./methods/nodes.md#workspace-homes)). Support is
detected by exact integer `workspaceHomes: 1`. Workspace rows add `home`
(`workspace:updated { changes: { home } }`), the owner-and-manager router
method `workspace.setHome` moves it, and `home-unavailable`,
`home-reply-too-large` and `home-target-unavailable` are new error codes.
**nodeProtocol 19** adds the workspace checkout owner, the terminal channel,
home calls, home backups and the home final stop
([link contract](./node-link.md#workspace-homes-nodeprotocol-19)); daemons offer
`{ min: 7, max: 19 }`. The documented surface is **502 / 448 / 54**.

Also within 18.0 (additive enum value and error data member under the
existing `workspaceHomes: 1` capability, so no version bump): a cloud home
whose sandbox is starting, resuming or being rebuilt reports
`home.state: "starting"`, and calls made meanwhile fail with
`home-unavailable` `data.starting: true` after waiting up to 10 s
([cloud homes](./methods/nodes.md#cloud-homes)). A failed start detaches the
home at once. Apps released before this value ignore a home with an unknown
`state` (no home shown, update dropped); their calls still fail with
`home-unavailable`.

Also within 18.0 (link-only optional launch member; no method-catalog change and
no nodeProtocol change): **sub-agents fetch submodule repositories through the
backend**. A launch with `forgeFetch` may carry `forgeFetchModules` (`path`,
`moduleKey`, `remoteUrl`): one entry per pinned submodule of the sub-agent's
checkout whose own `origin` is on GitHub. The machine rewrites those URLs too,
gives each listed submodule of the sub-agent's checkout a worktree-scoped
`origin`, and fetches over the new module forge remote
`intent://ws/<ws>/agents/<agent>/modules/<moduleKey>/forge`; the backend
refreshes into that submodule repository's `intent-forge` namespace and refuses
pushes with `node-git-push-refused`
([link contract](./node-link.md#submodules-through-the-backend)). A machine from
before ignores the member, and its sub-agents' submodules work as before. The
surface counts are unchanged.

Also within 18.0 (behaviour change plus one link close code; no method-catalog
change and no nodeProtocol change): **an orchestrator leaves its backends**. A
machine switched to orchestrator mode refuses every executor bind with
`node-link-orchestrator-mode`, and a backend that gets it removes the machine
as `remoteMachines.remove` does (row, token, leases, stop records, order
entry) and sends `remoteMachine:changed { machineId, removed: true }`
([orchestrator mode](./methods/nodes.md#an-orchestrator-leaves-its-backends)).
The call that dialed fails with the new `-32602`
`data.code: "machine-orchestrator"`. An older
backend sees the unknown close code as a route failure and keeps retrying, as
before. An older orchestrator still binds; its report lists no providers.
The surface counts are unchanged. Additively, that removal event carries
`reason: "orchestrator"`, and the machine's workspace homes are detached at
once so they can be moved; an older client ignores the field.

Also within 18.0 (additive response, event and setting fields; no method-catalog
change): **workload memory containment** (intent-hq/intent#9809). On Linux,
workloads run in a memory-limited cgroup; `system.status.workloadContainment`
reports the mode, `agents.workloadMemoryMaxMb` sets the ceiling, and a script
run, `host.exec` or terminal killed by the limit carries
`exitReason: "memoryLimit"` (script runtime and `lastRun`, `host.exec`,
`host:exec:exit`, `terminal:exit`). Script runs also carry `startedBy`.
**nodeProtocol 20** carries that reason for runs on a remote machine
(`exitReason` on `scriptExited` / `ptyExited`, sent only on a link that
negotiated 20; [link contract](./node-link.md#version-range)); daemons offer
`{ min: 7, max: 20 }`. Clients detect every field by presence. The surface
counts are unchanged.

Also within 18.0 (private node link only; no client-visible change):
**nodeProtocol 21** carries the provider session `_meta` of a remote agent's
launch (`sessionMeta`, [link contract](./node-link.md#launch-and-agent-lifecycle)), so a remote
Claude Code agent gets its instructions as the system prompt and the native
sub-agent tool denied, as a local one does; daemons offer `{ min: 7, max: 21 }`.

Also within 18.0 (additive methods and setting; prepared, off by default, so no
version bump): **push relay linking**. The router methods `push.createLink`,
`push.revokeLink` and `push.status` link a phone to the push relay for iOS Live
Activities and alerts ([§5.58](./methods/push.md)). The `push.relayEnabled` setting
(default `false`) turns the publisher and `push.createLink` on. Older daemons answer
`-32601`. No store migration. The documented surface is **505 / 451 / 54**.

**Version 17.0 — CoW isolation setting retirement (breaking).**
Copy-on-write is now used only to hydrate checkouts from the repo cache.
`workspace.create` from a local repository always provisions a linked worktree
(`checkoutMode: "worktree"`). The `workspace.cowIsolation` setting is retired: it leaves
the settings catalog, `settings.get` / `settings.reset` reject it with `-32602`,
`settings.update` ignores it without failing, and the daemon strips it from `config.toml`
and deletes its stored row at boot. `workspace.duplicate` now returns `-32601 Method not
found`. `Workspace.cowSupported` and the `cowSupported` key of `system.capabilities` are
removed. Cache-hydrated `cow` / `direct` checkouts and existing `cow` workspaces are
unchanged. No store migration. The documented surface is **499 / 441 / 58**
(dispatchable / router / fast path), one router method fewer.

Also within 17.0 (additive optional launch and row fields; presence-detected; no
method-catalog or nodeProtocol change, so no version bump): **display labels for
hosted agents** ([display labels](./node-link.md#display-labels), [§5.5](./methods/agents.md)).
The executor link's `launch` gains the optional `agentName` and `workspaceTitle`. The
backend sends them on every launch and relaunch; the machine keeps the latest values
with the hosted agent and serves them on that agent's `agent.memoryUsage` row (tagged
`remoteOwner`). They are display-only, never identity or authorization, and a rename
shows after the next launch. Rows omit them, never `null`, when the launch did not send
them, as an older backend never does. Local rows are unchanged. The launch body ignores
unknown members within node-link protocol 6 and the fields change no authority or
meaning, so they need no nodeProtocol version.

Also within 17.0 (additive methods, path and capability; capability-gated, so no
version bump): **node invites** ([node invites and claim](./methods/nodes.md#node-invites-and-claim)).
`intentd pair --node` mints a single-use, expiring node invite on the machine
with the owner-only router method `executor.invite.create` and prints an
`intent://node?v=1&host=…&port=…&fp=…&invite=…&secret=…[&tc=…]` link that carries
no owner token. `executor.list` adds `invites` and a credential's `inviteId`;
`executor.revoke` also takes `inviteId`. The backend claims a link with the
owner-only router method `remoteMachines.claim`, gated by
`remoteMachineClaim: 1` (advertised only with `remoteMachines: 1`), over the
machine's new anonymous [`/node/claim`](./node-link.md#node-invite-claim) path;
the claim mints an ordinary executor credential and the backend saves the
machine as `remoteMachines.add` does. No `nodeProtocol` version is added. Node
setup now ends with `intentd pair --node --tunnel` and prints the node link. The
documented surface is **501 / 443 / 58** (dispatchable / router / fast path).

**Version 16.0 — per-agent CoW sandbox retirement (breaking).**
Removes per-agent copy-on-write sandboxes ([nodes.md landing step 2](./methods/nodes.md#errors-and-retirement-gates)).
`sandbox.cow.merge` and `sandbox.cow.discard` now return `-32601 Method not found`.
`agent.delegate` rejects `isolation: "cow"` with `-32602` and
`data: { code: "isolation-removed" }` before any side effect; `"direct"` and `"shared"`
are no-ops. The `sandbox:cow:created` and `sandbox:cow:merged`
events are no longer emitted, and `AgentSession` / `AgentLite` drop `sandbox_id`,
`sandbox_path` and `sandbox_branch`. `workspace.cowIsolation` keeps only its workspace
checkout role; `checkoutMode: "cow"`, repo-cache hydration and
`cowSupported` are unchanged (17.0 later retired the setting and `cowSupported`). `client.hello` advertises `agentIsolation: 2`. Transfer bundles keep an empty
`refs.sandboxes` for older importers, and imports of older bundles ignore sandbox data.
A store migration drops the sandbox rows; no files on disk are touched. The documented
surface is **499 / 441 / 58** (dispatchable / router / fast path), two router methods
fewer than the catalog before this removal.

Also within 16.0 (additive field, method and capability; presence-detected or
capability-gated, so no version bump): **prompt breakdown and machine model lookup**.
`agent.getSession` adds `promptBreakdown`
([prompt breakdown](./methods/agents.md#prompt-breakdown)): the sections of the
session's stored system prompt and tool description, with owner, size, estimated
tokens, control hints and hidden skills, or `{ available: false, reason }` for
sessions whose harness records none (before 3.10, and 3.11). It is a getSession-only field on the Rust
`AgentSession`, not on `AgentLite` rows. The experimental
[machine model lookup](./methods/nodes.md#machine-model-lookup) adds the owner-only
router method `remoteMachines.models`, gated by `remoteMachineModels: 1` (advertised
only with `remoteMachines: 1`), taking the documented surface to **500 / 442 / 58**
(dispatchable / router / fast path). Harness 3.10 prompts list exposed machines by
stable identity only ([exposed machines](./model-platform-routing.md#exposed-machines)).
The executor link's `launch` gains the optional `harnessVersion`
([launch and agent lifecycle](./node-link.md#launch-and-agent-lifecycle)), so a
remote machine builds the `workspace_api` tool description for the session's
stamp. When it is absent, the machine keeps its legacy description. No
nodeProtocol version is added.

**Version 15.5 — Agent Plugins (additive methods).** [§5.57](./methods/plugins.md)
adds five administrator-only router methods, `plugin.list`, `plugin.install`,
`plugin.update`, `plugin.uninstall` and `plugin.toggle`, for app-wide
[Agent Plugins v1](https://agent-plugins.org/specification) packages. Enabled
plugins add `<plugin>:<skill>` entries to `skill.list` and their MCP servers to
`mcp.servers.list` (with the new optional `plugin` field) and to new agent sessions. `agentPlugins: 1` gates support. The
documented surface is **496 / 438 / 58** (dispatchable / router / fast path).

Also within 15.5 (additive result fields and link param; no method-catalog change, so no
version bump): **reported daemon mode and node setup**
([reported daemon mode](./methods/nodes.md#reported-daemon-mode),
[node setup and pairing](./methods/nodes.md#node-setup-and-pairing)). `client.hello`
`server.daemonMode` and the `host.status` result add `daemonMode: "regular" | "node"`, the
running mode; older daemons omit it, and clients then probe for the `-32003` `node-mode`
refusal. `pairing.getInfo` adds `daemonMode`, and a node's `intent://pair` link adds the
non-authoritative hint `mode=node` (absent means a full daemon; older parsers ignore it).
When `intentd pair` turns the listener on with a loopback-only bind, it turns the tunnel on
too, for full daemons as well (pre-checked in the picker; `--yes` pairs over it).
`intentd pair --tunnel` turns it on whatever the saved value. The installers take
`--daemon-mode=full|node` / `INTENTD_DAEMON_MODE` (default `full`). Settings → Machines
splits full daemons (Machines) from nodes (Nodes). Adding a node asks whether to make it
available to the current backend, and is refused (nothing saved) when that backend cannot run
agents on other machines or remote agents are off in the client.

Also within 15.5 (additive optional response field; presence-detected; no method-catalog
change, so no version bump): **merge-queue CI failure on the queue entry**
(§5.27 `MergeQueueEntry`, §5.42 `MergeRequirements.mergeQueue`, §5.7 `ws.pr.snapshot`).
`MergeQueueEntry` gains `failedCheck?: { name, conclusion, url? }`, the first check that
failed on the entry's merge-group commit (GitHub GraphQL `MergeQueueEntry.headCommit`),
read in the same folded request (measured `rateLimit.cost` stays 1). GitHub marks an entry
`unmergeable` minutes after its merge-group CI fails, before it ejects the entry, so the
monitor's `unmergeable` change line and checklist row now name the failed job and say it is
not a conflict when `failedCheck` is set, and keep the conflict and `git merge-tree` advice
only when it is absent ([intent-hq/intent#8833](https://github.com/intent-hq/intent/issues/8833)).
Older daemons omit it; clients detect it by presence.

**Version 15.4 — bounded object reads (additive methods, capped replies).**
[Bounded object reads](./methods/files-terminal-browser.md#bounded-object-reads-154) let a
client keep `file.read`, `git.showFile` and `note.readAsset` replies under the 500 KiB read
budget (480,000 bytes for the object field) so they no longer block the main connection.
They add the optional `maxBytes` param (result markers `truncated` and `totalBytes`), and two
router methods that read the whole object in windows over a transfer connection:
`git.showFileChunk` and `note.readAssetChunk`. Requests without `maxBytes` are
byte-identical to before (the whole object), so older callers keep working. The shared
`boundedReads: 1` capability advertises the bounded read defaults. The
documented surface is **491 / 433 / 58** (dispatchable / router / fast path).

Also within 15.4 (behaviour change plus additive optional param and row fields;
capability-gated; no method-catalog change, so no version bump): **bounded git diff
reads** ([§5.6](./methods/git.md)). `git.diffs` and `git.branchDiff` results are packed
under 480,000 bytes of compact JSON by default, with at most 458,752 bytes for one file;
the new optional `maxBytes?: int` lowers the budget (clamped into [65,536, 480,000]).
When many files changed, the file list is paged: a cut result ends with a continuation
entry `{ nextToken }`, and the optional `nextToken?: string` param returns the next files.
Every changed file keeps its entry; an entry whose body does not fit carries
`truncated: true` and `truncatedReason: "fileTooLarge" | "pageBudget"` with an empty
body, and a truncated `git.branchDiff` entry adds `oldRef` / `newRef` commit SHAs for
`git.showFile`. Previously `git.diffs` was capped at 4 MiB / 512 KiB per file with
entries emptied silently, and `git.branchDiff` was unbounded. Support is signalled by
`boundedReads: 1` on `client.hello` `server.capabilities` (shared by every read whose
default became bounded); older daemons ignore `maxBytes` and never send the keys. Older
apps see truncated entries as empty diffs.

Also within 15.4 (additive optional param, error data code and progress phase; no
method-catalog change, so no version bump): **base refresh failure on `workspace.create`**
([§5.1](./methods/workspace.md), [§9.2](./09-error-codes.md)). A failed fetch of the base
branch before a worktree or CoW checkout, which used to surface as a generic
`-32603 "Internal error"` with git's output only in `data`, is now `-32603` with a readable `message` and
`error.data = { code: "base-refresh-failed", category, detail, baseRef, remote }`;
`category` is one of `auth-required`, `ssh-host-key`, `network`, `timeout`,
`repo-not-found`, `access-denied`, `other`, and `detail` / `message` are redacted. The
new optional `skipBaseRefresh: boolean` param skips the fetch and starts from the
last-fetched `refs/remotes/<remote>/<baseRef>`. Under a `progressId`, a create that
fetches first reports the new `base-refresh` phase ("Updating <baseRef> from
<remote>...") on `git:clone:progress` (§6.5). Older daemons ignore `skipBaseRefresh`
and never send the code, so clients offer Continue only for `base-refresh-failed`.
The docs also correct the worktree-provisioning paragraph, which still said no fetch
happens (the fetch arrived with
[intent-hq/intentd#2841](https://github.com/intent-hq/intentd/pull/2841)).

Also within 15.4 (behaviour only, no wire-shape change): `agent.create` treats a blank or
whitespace-only `model` or `provider` as absent ([§5.5](./methods/agents.md)), so creation-time
default-model resolution runs and a session never persists `model: ""`
([intent-hq/intent#8621](https://github.com/intent-hq/intent/issues/8621),
[intent-hq/intentd#3069](https://github.com/intent-hq/intentd/pull/3069)). Clients should
still omit an unchosen model; older daemons may reject or persist a blank value.

Also within 15.4 (behaviour only, no wire-shape change): the **slim page byte budget**
(`SLIM_PAGE_BUDGET_BYTES`, [§5.5](./methods/agents.md)) drops from 512 KiB to 480,000 bytes, so
an `agent.getConversation` page and the seq-0 `chat.subscribe` snapshot fit their whole frame
in the 500 KiB read budget. Pages may carry a few fewer messages; clients already follow
`nextToken` / `prevToken`, so no client change is needed. A message that alone is over the
budget is now cut to fit instead of being served whole (additive, presence-detected markers,
[§5.5](./methods/agents.md)): oversized `text` / `thinking` bodies become previews with
`textTruncated: true` + `textBytes`, and if the block count still overflows, the newest blocks
become `{ id, type, bodyOmitted: true }` stubs. The full content is read by id through
`agent.getMessageBlock`. Older apps show the preview without a way to load the rest. On
`chat.subscribe`, a terminal reconcile or row delta too large for one frame is split across
consecutive `delta` frames, and in full-text mode a live text block past the budget is sent as the
same preview.

Also within 15.4 (behaviour change plus additive row markers; capability-gated; no
method-catalog change, so no version bump): **paged `agent.listUserMessages` by
default** ([§5.5](./methods/agents.md)). A call without `limit` or `nextToken` now
returns the newest 100 user rows (max `limit` 500) cut to a 480,000-byte items budget,
and every result carries `nextToken` (`null` once no older rows remain); previously it
returned the whole index (803 KB on the large-state fixture). A single row over the
budget serves alone with `metadataOmitted: true` / `metadataBytes` in place of its
`metadata`. Support is signalled by `boundedReads: 1`; older daemons return the whole
index without `nextToken`, which clients read as complete. Older apps see the newest
page only.

Also within 15.4 (additive optional param, result fields and event field;
capability-gated; no method-catalog change, so no version bump; node-link protocol 12):
**skills of remote agents** ([§5.34 skills of a remote
agent](./methods/agent-aux.md#skills-of-a-remote-agent), [skills on the
machine](./node-link.md#skills-on-the-machine-nodeprotocol-12)). A remote agent's skills
are discovered on its machine (its home there, and its own checkout), and the machine adds their catalog to the agent's first prompt. `skill.list`
gains `agentId?`; with it the result is always the paged envelope, plus `stale: true`
(machine not connected, last reported list) or `unavailable: "machine-offline" |
"machine-update-required"`. `skills:changed` carries `agentId` when a remote agent's
catalog changed. A message to a remote agent that starts with an unknown `/name` still
sends, and gets a `skill_unavailable` system notice. Support is detected by exact integer
`remoteAgentSkills: 1` on `client.hello` `server.capabilities` and `system.capabilities`;
older daemons omit it, and clients keep the workspace-only call.

Also within 15.4 (behaviour change plus one machine-internal link frame; no
method-catalog or nodeProtocol change, so no version bump; fixes
[intent-hq/intent#8593](https://github.com/intent-hq/intent/issues/8593)): **remote
agents set the workspace title, their name and the status, and propose sibling
workspaces** ([executor link
routing](./workspace-routing.md#remote-agents-on-the-executor-link)). On the executor
link, `workspace.setTitle`, `workspace.setAgentName`, `workspace.setStatusMessage`,
`workspace.setStatusImage` and `workspace.proposeSibling` are now forwarded to the
backend over the existing `workspace.call` request, like `workspace.details`, and run as
the leased agent; `workspace.setAgentName` renames only the calling agent, and a
proposal is attributed to the remote agent. Previously the machine refused them with
`remote-agent-unsupported:`. `workspace.archive`, `workspace.unarchive`,
`workspace.applyProposal` and `workspace.timeline` stay refused. As for
`workspace.details`, both sides must be updated, because the machine forwards a frame
only when its own table does and the backend serves only the methods its own copy of the
table forwards: an older machine keeps refusing the setters on the machine, and a newer
machine on an older backend gets the backend's `remote-agent-unsupported:` refusal. The
machine registers a forwarded proposal card on the backend with the new machine-internal
`workspace.call` frame `turn.attachments` (refused from agent code, like
`git.commitPolicy`), sent once when the `workspace_api` call ends; an older backend
refuses it, the machine ignores the refusal, and the card is taken from the tool output
as before. Clients need no change.

Also within 15.4 (behaviour change plus one machine-internal link frame; no
method-catalog or nodeProtocol change, so no version bump): **remote agents use the
backend-data namespaces and see the machines they can place sub-agents on**
([executor link routing](./workspace-routing.md#remote-agents-on-the-executor-link)).
On the executor link, `primitive.*`, `discussion.*`, `crossWorkspace.*`,
`git.listRoots`, `terminal.list`, `terminal.readOutput`, `workspace.applyProposal`,
`workspace.archive`, `workspace.unarchive`, `workspace.context`,
`workspace.referenceDocs`, `workspace.timeline` and `workspace.emitNotification` are
now forwarded to the backend over the existing `workspace.call` request and run as the
leased agent. Previously the machine refused them with `remote-agent-unsupported:`.
`app.*` and secondary git roots (`git.registerRoot`, `git.unregisterRoot`, a
`gitRootId`) stay refused, with messages that say why. The machine asks the backend for
the machine-placement text with the new machine-internal `workspace.call` frame
`agent.placementHelp` (refused from agent code) and adds it to the remote agent's
`workspace_api` description and `ws.help("agent")`; an older backend refuses it and the
text is left out. As before, both sides must be updated: an older machine keeps
refusing these frames, and a newer machine on an older backend gets the backend's
`remote-agent-unsupported:` refusal. Clients need no change.


**Prepared Product Manager specialist (no method-catalog change).**
Harness 3.9 adds the bundled `product-manager` specialist (standard role, `icon: "coordinator"`,
no pinned model) to the current catalog. It writes a critiqued spec in the `spec` note
and hands it to a top-level `developer`. Older harness bundles are unchanged. Clients
that predate it show it from the daemon catalog; the frontend fallback copy must stay
byte-identical to the daemon file.

**Prepared specialist simplification (no method-catalog change).**
Harness 3.8 removes the built-in Coordinator/Lead (`spec-writer`), Implementor,
and Verifier from the current catalog. Delegation without a `specialist` creates
a general agent; callers may still explicitly select an available custom specialist.
Developer plans and delegates as needed. Prior session snapshots and harness
bundles remain unchanged. The `role` enum remains `"orchestrator"`, `"internal"`,
or explicit `""`. Deploy matching daemon and frontend support, daemon first. See
[specialist picker metadata](./methods/misc-namespaces.md).

**Version 15.3 — plain-folder workspaces (additive).**
[Plain-folder workspaces](./methods/workspace.md#plain-folder-workspaces) work directly in
an ordinary folder with no git repository. They add the presence-detected
`Workspace.plainFolder` row field (omitted = `false`; set only at create, never by
`workspace.update`, and kept if `.git` appears later) and the `workspace.create` option
`plainFolder: true` with `repositoryPath` naming an existing non-git folder or a new
folder. The option is refused before any side effect with git-only create options, a pr-kind
`contextLinks` entry, or a path inside a git repository or the daemon workspaces root
(`plain-folder-path-rejected`). Intent never deletes, moves or modifies the folder:
`workspace.retire` keeps its `retire-unsupported` refusal with `plainFolder: true`, and
`workspace.duplicate` plus the agent bindings `ws.git.*`, `ws.pr.*`, `ws.mr.*` and
`ws.workspace.proposeSibling` return the new `plain-folder-unsupported` error. No
`changes:*`, `git:*`, `gitRoot:*`, `pr:*` or `prMonitor:*` events are emitted for these
workspaces (§6.5). No method-catalog change: the documented surface stays
**486 / 428 / 58** (dispatchable / router / fast path). The minor bump is
the support signal: an older daemon ignores the unknown create option, so clients send
`plainFolder` only when `protocolVersion` is at least `15.3`.

Also within 15.3 (additive optional params and result field; presence-detected; no
method-catalog change, so no version bump; fixes
[intent-hq/intent#8278](https://github.com/intent-hq/intent/issues/8278)):
**slimmer `agent.listUserMessages`** ([§5.5](./methods/agents.md)). Item `metadata` is
now projected inside SQLite to the classification fields clients read — string `type`,
`source`, `fromAgentId`, `fromPrincipalId`, and `queueInfo.{queuedAt, waitedMs, batchId}`
— instead of the whole persisted `messageMetadata`, so heavy keys such as an event
notification's `events` no longer ride the wire. The optional `limit` / `nextToken`
params page the index newest-first, and paged results carry `nextToken` (`null` once
no older rows remain). Older daemons ignore the params and omit `nextToken`; clients
treat its absence as a complete index.

Also within 15.3 (additive row field and `agent.update` key; presence-detected; no
method-catalog change, so no version bump): **agent sidebar pins**
([§5.5](./methods/agents.md)). `AgentLite.pinned` is a daemon-owned per-session
boolean set through `agent.update { changes: { pinned } }`. It is always present on
`AgentLite` rows from a supporting daemon, so clients detect support by the field's
presence; older daemons omit it and reject the key with `-32602`. The
`agent.getSession` form carries it only when `true`. A pin-only update does not
advance `updatedAt`.

Also within 15.3 (additive optional row and result fields; presence-detected; no
method-catalog change, so no version bump): **remote agents in memory attribution and
connected-daemon counts** ([§5.5](./methods/agents.md), [§5.7](./05-method-catalog.md),
[remote machines](./methods/nodes.md#daemon-to-daemon-remote-machines)). On a machine
exposed to another daemon, `agent.memoryUsage` also lists the agents the executor runs
for that backend, each tagged `remoteOwner: { backendId, backendName }` and built from
the launch (fields the launch did not carry, today `agentName`, are omitted, never
`null`); their bytes count in `totalBytes` and `system.status.agentMemoryBytes`.
Local rows omit the tag. `system.status` gains `remoteLinks: { backends, machines }`,
the live inbound backend links and outbound machine links. Older daemons omit both
the remote rows and `remoteLinks`.

Also within 15.3 (behavior change and one accepted placement form; no method-catalog
change, so no version bump): **sub-agents of remote agents inherit the machine, and
remote agents read workspace details**
([sub-agents of remote agents](./methods/nodes.md#sub-agents-of-remote-agents),
[executor link routing](./workspace-routing.md#remote-agents-on-the-executor-link)).
A remote agent's `ws.agent.create`, `ws.agent.delegate` or `ws.agent.wakeOrCreate`
without a `placement` (including every child of a batch delegate) now creates the
sub-agent on the parent's machine, with the
normal checks and errors and no fallback; previously it ran on the backend. The
placement subset now accepts `placement: { target: "local" }` to mean "run on the
backend" instead of refusing it with `-32602` (on `agent.delegate` it may be combined
with `isolation`), and a remote agent's `agent.delegate` with `isolation` but no
`placement` is refused with `-32602`. On the executor link, `workspace.info`
answers on the machine with the agent's checkout path and `workspace.details` is
forwarded to the backend; the other `workspace.*` frames stay refused. Creates by the
user, other clients and local agents are unchanged. Older backends keep sub-agents on
the backend and refuse `target: "local"`. `workspace.info` depends only on the machine:
an older machine refuses it. `workspace.details` needs both sides, since the machine
forwards it and the backend serves only the methods its own copy of the table forwards:
an older machine refuses it, and a newer machine on an older backend gets the backend's
`remote-agent-unsupported` refusal.

Also within 15.3 (behavior change only; no wire-shape or method-catalog change, so no
version bump): **any merge-queued PR wins the `displayStatus` PR rung**
([§5.1](./methods/workspace.md) step 4). The rung now reads `pr_queued` when any of its
inputs — the linked `activePullRequest`, any open `pullRequests` / git-root pool entry,
or an ACTIVE PR monitor's snapshot — shows an open, non-draft PR in the merge queue.
Previously a linked open PR short-circuited the rung, so a workspace whose own PR was
mergeable while it watched another PR in the queue read `pr_ready` (clients group that
as needing the user) instead of `pr_queued` (waiting). Older daemons keep the old
precedence; clients need no change.

**Version 15.2 — retired workspaces (additive).**
[Retired workspaces](./methods/workspace.md#retired-workspaces) add the `"Retired"`
`WorkspaceStatus`, the presence-detected `Workspace.retiredAt`, the router method
`workspace.retire` (from `Active` or `Archived`; the git branch is kept), the
`includeRetired?` param on `workspace.list`, `workspace.findByPullRequest`,
`workspace.subscribe` and `crossWorkspace.listSiblings`, the `retiredAt` and `revived`
keys on `workspace:updated`, the `workspace-retired` and `retire-unsupported` error discriminators, and the
`workspace.autoRetireArchivedAfterDays` setting (absent = off). Retired workspaces are
absent from every workspace list surface unless the caller passes `includeRetired: true`,
so older clients never see the new status in a list. Revive via `workspace.unarchive` /
`workspace.restore` or a message to an agent provisions a fresh blank folder.
The documented surface is now **471 / 413 / 58** (dispatchable / router / fast path).
Support is detected by `workspace.retire` answering; older daemons return `-32601`.

Also within 15.2 (behavior and settings only; no method-catalog change, so no version
bump): **automatic archive and purge**. The new `workspace.autoArchiveIdleAfterDays`
setting (absent = 7, `0` = off) archives workspaces idle that many days
([Automatic archive](./methods/workspace.md#automatic-archive)).
`workspace.purgeArchivedAfterDays` replaces `workspace.autoRetireArchivedAfterDays`
(migrated on boot), and the automatic purge skips folders holding uncommitted changes or
unpushed secondary-root commits. A retire also sets the purge `statusMessage` (carried in
its `workspace:updated` delta, cleared on revive when unchanged), and a revive leaves a
one-time folder-purged notice pending for the workspace's agents. Clients may present
`Retired` workspaces as archived.

Also within 15.2 (additive optional row field, one new event type and a widened derived
flag; presence-detected; no method-catalog change, so no version bump): **command-script
and script-monitor workspace signals** (§5.1). `Workspace.scriptsRunning` is `true` while
the workspace has a command-mode script run in flight (service-mode scripts never count;
omitted when `false`) and transitions surface via the self-sufficient
`workspace:scriptsRunning-changed { workspaceId, scriptsRunning }` event (§6.5), tailed by
the global `workspace` channel. The orthogonal `Workspace.waiting` flag also turns `true`
for an `active` script run monitor (§5.8a), recomputed at monitor registration and every
terminal transition. Neither signal feeds `activity` or `displayStatus`. Older daemons omit
`scriptsRunning` and never emit the event; clients must detect both by presence.

Also within 15.2 (additive optional row field and one new event type; presence-detected;
no method-catalog change, so no version bump): **background-task workspace signal**
(§5.1). `Workspace.backgroundTasksRunning` is `true` while any agent of the workspace has
a §5.5b provider background task still running on a continuous, supported connection
(omitted when `false`); transitions surface via the self-sufficient
`workspace:backgroundTasksRunning-changed { workspaceId, backgroundTasksRunning }` event
(§6.5), tailed by the global `workspace` channel. It feeds neither `activity` nor
`displayStatus`. Older daemons omit the field and never emit the event; clients must
detect both by presence.

Also within 15.2 (additive event field; presence-detected; no method-catalog change, so no
version bump): **`agent:renamed` carries `nameExplicitlySet`** (§6.5). Both `agent:renamed` paths
(`agent.rename` and a name-only `agent.update`) report the session's persisted flag after
the write, so clients stop inferring it. Older daemons omit the field; clients treat an
absent field as `true`.
An `agent:updated` payload that carries `name` (a mixed `agent.update`, the
`rememberSpecialist` placeholder rename) likewise carries the persisted `nameExplicitlySet`,
overriding any request-echoed value. Older daemons omit it there; clients re-read the session.

Also within 15.2 (additive optional row field, update param and `workspace:updated` key;
capability-gated; no method-catalog change, so no version bump): **workspace labels**
([§5.1](./methods/workspace.md#workspace-labels)). `Workspace.label` is one optional
trimmed 1–64 character label per workspace (`"pinned"` = the built-in Pinned label),
omitted while unset; `workspace.update` sets or clears it with `label?: string | null`
(owner-only), and `workspace:updated` carries `changes.label: string | null`. Because
unlabeled workspaces omit the field, support is detected by the exact-integer capability
`workspaceLabels: 1` on `client.hello` `server.capabilities` and `system.capabilities`;
older daemons omit it.

Also within 15.2 (additive optional row field, update param and `workspace:updated` key;
capability-gated; no method-catalog change, so no version bump): **workspace auto-archive
opt-out** ([§5.1](./methods/workspace.md#auto-archive-opt-out)). `Workspace.autoArchiveDisabled`
is a per-workspace boolean, omitted while `false` (the default); while `true` the automatic
archive sweep skips the workspace. `workspace.update` sets it with
`autoArchiveDisabled?: boolean` (owner-only), and `workspace:updated` carries
`changes.autoArchiveDisabled: boolean`. Support is detected by the exact-integer capability
`workspaceAutoArchiveOptOut: 1` on `client.hello` `server.capabilities` and
`system.capabilities`; older daemons omit it.

Also within 15.2 (additive optional result field; presence-detected; no method-catalog
change, so no version bump): **`models.list` `warningKind`**
([§5.30](./methods/models-providers.md#530-modelslist--model-catalog)). A provider-scoped
`models.list` response may carry `warningKind: "cli-missing" | "prerequisite-missing"` next to
`warning` when the daemon knows why a catalog fetch failed (emitted for `codex` and
`claude-code`), so clients show an "install the CLI" notice only for a genuinely missing CLI
instead of matching the human-readable `warning` text. Absent for every other failure, for
informational warnings on a successful list and on the legacy no-`providerId` path; never
persisted. Older daemons omit it; clients treat an absent or unknown value as a generic load
failure, so later values are additive.

Also within 15.2 (additive optional response field; presence-detected; no method-catalog
change, so no version bump): **`browserClient.target`** on `workspace.getBrowserClient` /
`workspace.setBrowserClient` ([§5.1](./methods/workspace.md#51-workspace)) names the client
an unpinned workspace is routed to by the desktop-session or claimed-tab rule
(`{ clientId, via: "desktop" | "tabs" }`), so `resolved: null` with `target` reads "routed
to a client with no eligible live connection" rather than "no eligible client". Older
daemons omit it; clients then cannot tell the two apart.

Also within 15.3 (additive definition field; no method-catalog change, so no version
bump): **`SettingDefinition.proposable`**
([§5.12 chat settings proposals](./methods/settings.md#512-settings)). Supporting daemons
emit it on every `settings.list` / `settings.get` definition, `true` or `false`, to say
whether an Assistant chat settings-change card may change the setting. Older daemons omit
it. Clients then refuse card changes to daemon settings outside their own schema and keep
their previous behavior for settings they map.

**Prepared native-preview extension (additive; no new methods).**
`client.hello` can advertise `capabilities.browserNavigation: true` separately from
`browserExec`. Eligible navigation batches can fall back to the native iOS browser
when desktop is unavailable; automation still requires `browserExec`. The optional,
durable `BrowserTab.navigationOnly` marker prevents native tabs from being re-homed
or treated as automation targets after reconnects, pin changes, or daemon restarts.
See [§5.9 and §5.45](./methods/files-terminal-browser.md) for routing and ownership.
Companion daemon and iOS support is required; this is not a shipped-release claim.

**Version 15.1 — workspace discussions (additive).**
[Workspace discussions](./methods/multiplayer.md#555-workspace-discussions) add
`discussion.conversations`, `discussion.recipients`, `discussion.list`,
`discussion.send`, `discussion.react`, `discussion:message`, and `discussion:reaction` for a default workspace-wide discussion
and conversation-scoped history. The original router methods use
authenticated human membership, private participant grants, bounded pagination,
and principal-scoped retry keys that reject changed bodies or targets. The first
message atomically creates a conversation. Exactly integer
`discussionConversations: 1` gates multiple-conversation targeting, preventing
older daemons from ignoring private target fields. Message events include the conversation
descriptor, are broadcast-only, and exclude nonparticipants and agents.
Replies and per-viewer reaction aggregates require the separate exact
`discussionMessageActions: 1` capability. Reply targets bind retry identity;
reaction versions preserve updates without advancing message sequences. Exact
`discussionReactions: 1` adds five picker choices, bounded immutable reactor
snapshots, and reactions from explicitly granted agents in workspace discussions.
Older experimental clients must upgrade with this unreleased daemon extension.
Discussion typing extends the existing `presence.update` and human roster
shapes with transient, conversation-scoped `discussionTyping`, projected per
recipient; typing adds no method or event type.
Agent/daemon snapshots omit that field, and older rosters without it remain valid.
The `discussionAgentMessaging: 1` extension adds explicit per-message
agent recipients and bound agent replies to workspace-wide discussions
(named conversations additionally require `discussionManagement: 1`).
Addressed agents may read that conversation's history on demand; other messages
never dispatch a turn automatically. Legacy private histories remain human-only because
agent transcripts have workspace-wide visibility. This adds no router method or
event type; agent tools use the existing conversation/list/send operations.
Clients tolerate unsupported methods without sending to an agent instead. The
documented surface, including startup, generic stream recovery,
PR workspace lookup, provider profiles, discussion activity, and guest role additions,
is now **474 / 416 / 58**
(dispatchable / router / fast path). This reservation does not identify a carrying
release or change independent capability gates.

The `discussionManagement: 1` extension adds `discussion.rename` and
`discussion.delete`, first-send `discussion.send { createConversation: true }`,
optional conversation names, and `discussion:created`, `discussion:updated`,
`discussion:deleted`. New conversations are workspace-wide; legacy direct/group
histories retain their original privacy and become read-only. Owner and Manager
may rename; only Owner may delete, including the default. Deletion is durable:
reads, sends and first-message retries cannot resurrect the deleted identity.
Named workspace conversations support independently gated agent messaging,
reactions and Stop/Retry with per-conversation grants. This coordinated change to
unreleased Multiplayer Labs retains older capability gates, does not establish
readiness, and reserves **474 / 416 / 58** dispatchable / router / fast-path names.

The [workspace guest role extension](./methods/multiplayer.md#workspace-guest-roles)
adds `workspace.members.setRole` under exact `workspaceGuestRoles: 1` on both
discovery surfaces. `collaborator` remains the default wire role, displayed as
Participant; owner-assigned `manager` grants scoped agent and saved-script
operations without broadening `canManage` or granting raw terminal access.
Role changes invalidate membership projections on existing connections. This
extends the unreleased 15.1 contract and does not establish Multiplayer readiness.

The [secret request extension (§5.56)](./methods/secrets.md) adds
`secret.provide`, `secret.dismiss`, `secret.list` and `secret.forget`, the
`application/vnd.intent.secret-request+json` turn-end resource, the
`agentFeatures.secretRequests` setting and the agent-only `secretEnv` option on
`ws.host.exec`, under exact `server.capabilities.secretRequests: 1`. It adds no
event type. The documented surface is now **478 / 420 / 58** (dispatchable /
router / fast path). The pinned intentd implements it; this entry does not
identify a carrying release.

**Version 15.1 — scoped repository pages and GitLab child Git policy (additive).**
This extension builds on protocol 15.0 without restoring legacy workspace import
or replacing startup readiness and script or monitor list semantics. The [scoped resource-read contract](./methods/repository-resources.md#project-pages-and-discussions)
adds six operations: `sourceControl.read.captureScoped`,
`sourceControl.read.detailScoped`, `sourceControl.read.releaseScoped`,
`sourceControl.read.resolveKnownRepository`, `sourceControl.read.list` and
`sourceControl.read.discussions`. The [owner-only child Git policy](./methods/settings.md#gitlab-child-git-credential-policy)
adds `sourceControl.gitlab.childGit.get` and `sourceControl.gitlab.childGit.set`.

Require exactly `repositoryResourcePages: 1` or `gitlabChildGitPolicy: 1`, as
appropriate, on the original physical connection. The existing
`repositoryResourceRead: 1` and workspace-only capture/detail/release contract
remain unchanged. Neither protocol 15.0 nor the legacy read capability implies
support for the new operations; protocol 15.1 alone is not an authority grant.
Scoped reads retain their original caller, account, full instance and lifetime,
including the private invalidation/retirement feed. Child Git policy retains its
owner-only binding and defaults; native Git remains independent of that policy.

These eight router operations extend the documented surface to **464 / 406 / 58**
(dispatchable / router / fast path), including other independently gated
additions. The private `sourceControl.read.invalidated` notification shares the
original resource-read retirement feed; it is not a global event subscription.
Catalog inclusion does not identify a carrying release, advance component pins
or enable either capability on an older daemon. The existing 14.0 script and
monitor semantics, 14.1 startup readiness and their separate rollout obligations
remain unchanged.

**Version 15.0 — legacy workspace import removal (breaking).**
Removes the UDS-only `system.importLegacy` fast-path method. Calls on either UDS
or WSS now return `-32601 Method not found`. Also removes `intentd import`,
`intentd import-legacy`, first-boot discovery of legacy Electron workspaces, and
the frontend's Legacy Import settings. Already imported daemon workspaces remain
available; source directories and persisted import markers are not deleted.
The 9.0 removal and 9.1 restoration entries below remain historical records.
Protocol 14.1 added the startup readiness observations described below.
The documented surface, including prepared additions, has **456 / 398 / 58**
dispatchable / router / fast-path methods. Follow [issue #4082](https://github.com/intent-hq/intent/issues/4082)'s
removal order: frontend callers first, daemon removal second, then these docs
after the automatic pin advance. Clients gate on capabilities or a minimum
version, never a maximum (see the [compatibility policy](#compatibility-policy)).
Released frontends still cap registered-root reads at major 15 until
[cloudlands-fe#3478](https://github.com/intent-hq/cloudlands-fe/pull/3478) ships,
so the daemon must not advertise major 16 before a carrying frontend release.

Also within 15.0 (additive optional response field; presence-detected; no method-catalog
change, so no version bump): **CI-never-started flag** (§5.42 `MergeRequirements` and
`lastSnapshot`, §5.7 `ws.pr.snapshot`). The checklist gains `checksNotStarted?: { headSha,
headCommittedAt, thresholdMinutes }` when an open, non-draft, conflict-free PR's head has zero check
runs and statuses at least 15 minutes after its commit time while the base branch requires
status checks; the monitor wakes the owning agent once per head with a push-again / rebase
hint. Older daemons and hosts without a commit time omit it; clients detect it by presence.

Also within 15.0 (additive optional response fields; presence-detected; no method-catalog
change, so no version bump): **merge-queue position and estimated merge time**
(§5.27 `GithubPullRequest`, §5.42 `MergeRequirements` and `lastSnapshot`, §5.7
`ws.pr.snapshot`). A queued PR's `github.pulls.get` result and monitor checklist gain
`mergeQueue?: MergeQueueEntry` — `{ position, queueSize?, state?, enqueuedAt?,
estimatedTimeToMerge? }` read from GitHub GraphQL `PullRequest.mergeQueueEntry` in the same
folded read as `isInMergeQueue`; `estimatedTimeToMerge` is the host's duration estimate in
seconds, passed through as reported. It is informational only: the monitor never diffs it,
so queue movement wakes no agent. Workspace `PullRequestInfo` rows do not carry it.
Older daemons and hosts without merge queues omit it; clients detect it by presence.
The same change adds the UI-only event **`prMonitor:refreshed`** (§6.5 prMonitor details):
emitted when a poll changed only the `mergeQueue` entry, so clients re-read
`prMonitor.list`; it is never a wake and agent-owned subscriptions cannot request it.

Also within 15.0 (behavior only; no wire shape or method-catalog change, so no version bump):
**an unmergeable merge-queue entry wakes the owner** (§5.42 `mergeQueue`). The entry `state`
turning `unmergeable` — the PR conflicts with an entry ahead and its branch is locked while
queued — is now a monitor change line with dequeue / fix / re-enqueue steps, and a still-queued
recovery reports once. Position, size and estimate movement stay informational.

Also within 15.0 (additive optional event field; presence-detected; no method-catalog
change, so no version bump): **`workspace:created` carries `origin?`** (§6.5 workspace
row). `ws.workspace.applyProposal` stamps `{ kind: "proposal", proposalId, agentId,
sourceWorkspaceId }` on the event for the workspace it creates; every other create omits
it. The field is daemon-set only: `workspace.create` params do not accept it and the row
does not persist it.

Also within 15.0 (additive optional row fields; presence-detected; no method-catalog
change, so no version bump): **`agent.list` rows mark shortened previews** (§5.5
list-row preview cap). A list-shaped `AgentLite` row carries
`lastAgentResponseTruncated` / `lastUserMessageTruncated` / `digestTruncated` and
`metadata.completionReportTruncated` / `metadata.attentionRequestReasonTruncated`
(`true` only, omitted otherwise) when the list cap shortened that field, so clients
can mark the text as a prefix or read the uncapped value with `agent.get`. Older daemons
omit the flags; clients must not read their absence as proof a value is complete.

**Worker observation stop and Claude support (amendment).** The
[worker observation contract (§5.5b)](./methods/agent-workers.md) reserves the router
method `agent.workers.stop` and reclassifies `agent.workers.subscribe` from a router
method to a fast-path method (it holds per-connection subscription state, like
`events.subscribe`), bringing the documented surface to **456 / 398 / 58** (dispatchable /
router / fast path). It allowlists claude-agent-acp 0.81.1 and replaces
the Codex pin 1.13.1 with 2.2.2, so a 1.13.1 session now reports
`unsupported/adapter-version`. It adds `taskType` and `canStop` row fields and
**removes** the 60-second staleness rule: the `freshnessMs` snapshot field, the
`freshUntil` row field and the `stale` unknown reason. These removals and the
narrowed Codex pin break no client because no component implemented the
prepared contract. `agentWorkers: 1` still gates the complete contract. No shipped
numeric version is claimed here.

Also within 15.0 (additive always-present response fields; no method-catalog change,
so no version bump): **`system.status` `idleUpdateCheck` counts running command
scripts** (§5.7 "`busyAgents` + `idleUpdateCheck`"). `runningScripts` is the number of
command-mode `script.*` runs in flight, and `restartDeferredUntil` (RFC 3339 or `null`)
is when a pending staged restart held by those runs stops waiting. A running command
script now counts as busy for the idle update handshake: no idle check is requested while
one runs, and a staged restart waits for them for at most 90 minutes (agent turns are
still waited for without a cap). Service-mode scripts never count. Older daemons omit
both keys; clients must detect them by presence.

Also within 15.0 (additive response fields; presence-detected; no method-catalog
change, so no version bump): **skipped PR checks are reported separately** (§5.7
`ws.pr.snapshot`, §5.42 `MergeRequirements` and `lastSnapshot`). The snapshot `checks`
block gains `skipped` and `skippedNames`, `MergeRequirements.checks` and the monitor's
`lastSnapshot.checks` gain `skipped`, and `checks.items[].status` gains the value
`skipped`. `passed` now excludes skipped runs, and a skipped run never blocks merge
readiness. Previously skipped runs counted as passed (intentd#2581, run 39724275631).
Older daemons omit the new keys and count skipped runs as `passed`.

**PR workspace lookup (additive).** The
[PR workspace lookup](./methods/workspace.md#pull-request-workspace-lookup) adds
the read-only router method `workspace.findByPullRequest`, bringing the documented
surface, including the discussion and provider-profile reservations of the time, to
**460 / 403 / 57**
(dispatchable / router / fast path). The server hello
capability `prWorkspaceLookup: 1` gates support. No numeric version is assigned.

**Version 14.1 — startup readiness (additive).** The [startup contract](./startup-readiness.md)
adds `system.startupStatus` and numeric error `-32012`, with exact
`startupStatus: 1` support detection. It does not make ordinary hello usable before
Store or grant guest access to owner progress. The daemon implementation uses
14.1; this does not identify a carrying desktop release. At the original reservation,
counts including this addition were **450 / 393 / 57** (dispatchable / router /
fast path); the version-specific counts below describe their original deltas.

**Version 14.0 — active-only script and monitor lists (breaking).**
The [replacement contract](./methods/scripts.md#active-only-compact-lists-protocol-14-breaking-contract)
adds script.get and scriptMonitor.get, optional bounded summary pages, and removes
archived list selection and terminal monitor storage/history reads. Exact gates
are `scriptActiveLists: 1` and `scriptMonitors: 2`. Earlier unshipped 13.11 /
scriptListSummary reservations are withdrawn. Full list JSON shapes survive,
but default membership, accepted filters, completed registration retries and
monitor mutation results change; this is a major, not an additive minor.
The documented surface remains **449 / 393 / 56** (dispatchable / router / fast
path). No implementation/release is implied. An older client can reach the new
semantics; current clients do not universally reject future majors, though
installed builds with a protocol-major cap do. New clients must require the
relevant capability, never fall back to archived/history reads.

**Rollout ordering.** New get method catalog reservations may land docs-first.
Prepared v14 sections can coexist with explicitly historical v13 contracts;
they must not claim that current pins implement removals. Daemon semantic/storage
removals land first (with explicit human authorization), then the automatic
monorepo pin bump, then removal of obsolete baseline documentation if desired.
Never remove currently implemented method/catalog entries docs-first. No router
method is retired here: archive/restore remain known-ID operations. Withdrawn
unshipped summary/history reservations need no production removal. Daemon before
frontend merge and a coordinated carrying release are required. An older daemon remains unsupported for these new list features;
known-ID status/output may still be used. This draft grants no merge permission.

**Truncated note reads (independently gated additive extension).**
[Truncated note reads](./methods/notes-tasks.md#truncated-note-reads-additive-contract)
add the optional `maxContentBytes` param to `note.get` and `note.subscribe`, the
`contentTruncated` / `contentBytes` response markers and the `baseContentBytes`
whole-content write guard (`-32602` `content-base-mismatch`).
Exact integer `noteTruncatedRead: 1` gates the contract.
The method catalog, event catalog, surface counts and documented protocol version
are unchanged; requests without the new params are byte-identical.
Catalog inclusion does not identify a carrying release.

**Capped message block reads (independently gated additive extension).**
[Capped and paged block reads](./methods/agents.md#55-agent) cap every
`agent.getMessageBlock` response at a 480,000-byte served block (under the 500 KiB read
budget), add the optional `offset` / `maxBytes` params and the `truncated` / `field` /
`encoding` / `totalBytes` / `nextOffset` result fields, serve an over-cap image without `data`
(with `dataTruncated` / `dataBytes`), and let `agent.editAndRegenerate` take
`{ type: "image", messageId, blockId }` stored block references.
Exact integer `messageBlockPages: 1` gates the contract.
The method catalog, event catalog, surface counts and documented protocol version are
unchanged. A block that fits the cap is served byte-identical inside `block`; the cap applies
to callers that omit the new params too.

**Generic stream recovery (independently gated additive extension).**
[`eventStreamRecovery: 1`](./event-stream-recovery.md) adds an opt-in/ack to
`events.subscribe`, the socket-private `events.lost` notification and the
`events.fence` fast-path method. The documented surface is **451 / 393 / 58**
(dispatchable / router / fast path); domain event catalog and current advertised
protocol version are unchanged.
Exact capability and lease negotiation gate adoption, including bounded recovery
and fail-closed membership watcher loss; older peers retain their legacy shapes.

**Version 13.10 — cancellable note deletion (withdrawn).**
This prepared minor reserved `note.deleteSchedule`, `note.deleteCancel`,
`note.deleteStatus`, the `note:delete-operation` event and the `noteDeleteGrace`
capability. intentd removed them with the note paging system
([intent-hq/intentd#2588](https://github.com/intent-hq/intentd/pull/2588)), so the
reservation is withdrawn. Immediate `note.delete` is unchanged.

**Version 13.9 — read-only note paging (withdrawn).**
This prepared minor reserved paged `note.get`, `note.lineAttribution.load`,
`comment.list` and `comment.getThread` reads, the `pageState` subscription
projections (`notePageState` snapshots), and the `notePagingRead`,
`noteAnnotations` and `notePagingBackendId` capabilities with their `note-page-*`
and `note-index-*` error codes. intentd removed the paging system
([intent-hq/intentd#2588](https://github.com/intent-hq/intentd/pull/2588)) and the
reservation is withdrawn; clients that must bound large note loads use the
[truncated note read contract](./methods/notes-tasks.md#truncated-note-reads-additive-contract).

**Version 13.8 — selected checkout configuration (additive).**
Adds `sourceControl.checkout.repoConfig` and `gitlabCheckoutRepoConfig: 1` for a
fixed `.intent/config.json` read at an observed immutable SHA. The original
checkout capability and authority remain required. Missing config is distinct
from unavailable reads; old clients and old-daemon fallback remain compatible.
See the [configuration contract](./methods/repository-checkout.md#selected-repository-configuration-protocol-138).

**Version 13.7 — checkout owner avatars (additive).**
The [owner-avatar extension](./methods/repository-checkout.md#owner-avatar-extension-protocol-137)
adds optional `includeOwnerAvatar` to checkout capture and optional
`ownerAvatarUrl` to its project page/detail projection. Exactly integer
`gitlabCheckoutOwnerAvatar: 1` on the original connection permits the opt-in;
legacy captures retain the previous shape, and new clients omit the input on
older daemons. Metadata comes from the matching owning namespace in the existing
project response, with no additional provider read. No method, event, authority,
or catalog count changes. At its reservation, the documented surface was
**443 / 387 / 56**.

**Version 13.6 — onboarding adapter preparation (additive, prepared).**
[`host.prepareProviderAdapters`](./05-method-catalog.md#hostprepareprovideradapters-136-prepared)
adds one owner-only fast-path method accepting provider IDs and immediately
acknowledging best-effort preparation of registry-pinned npm adapters on Unix.
Windows and other non-Unix hosts silently skip background preparation; their
ordinary on-demand download/launch remains unchanged. `accepted: true` does not
establish platform support or readiness. It adds no
events, settings, arbitrary execution inputs or readiness guarantee. Clients may
attempt this optional optimization directly and tolerate `-32601` from older
daemons; no new capability flag is required. Existing prepared extensions retain
their independent gates, and discovery remains unchanged. The documented surface
is now **443 / 387 / 56** (dispatchable / router / fast path). This reservation
does not advertise runtime implementation or change the pinned daemon version.

**Version 13.5 — GitLab project checkout (additive).**
[Pre-workspace checkout](./methods/repository-checkout.md) adds six router methods:
`sourceControl.checkout.capture`, `projects`, `project`, `branches`, `warm` and
`release`. `workspace.create.repositoryCheckout` carries the original checkout
reference and exact selected branch/commit for direct or cached creation.
`gitlabCheckout: 1` advertises the complete contract independently of numeric
version, experiment state, host membership and project access. Original host,
socket, settings and credential continuity remain required; no placeholder
workspace, generic GitHub fallback or new global event is introduced.

The 13.5 documented surface was **442 / 387 / 55** (dispatchable / router / fast
path), including other prepared additions. The recorded daemon pin `51859b41` has
a 13.4 surface of **418 / 363 / 55**. The 13.4 composition baseline `c2988dc8` also
contains `github.pulls.reviews`, `github.pulls.files` and `github.pulls.checks`,
giving **421 / 366 / 55**. Adding these six checkout methods to that baseline
yields **427 / 372 / 55** at protocol 13.5; the remaining fifteen documented
methods are separately prepared. Neither count establishes support or a carrying
desktop release. Earlier version snapshots below remain historical rather than
live count assertions.

**Version 13.4 — submission correlation (additive).**
[Submission correlation and optimistic display](./methods/agents.md#submission-correlation-and-optimistic-display-additive-extension)
adds optional queue `messageId`, public `submissionIds` on queue/reply/delivery
surfaces, per-source `recoverySources` for combined retries and daemon-computed
`mergeEligible` on full queue snapshots (false on draining overlays). Advertise
`submissionCorrelation: 1` only for complete trusted, persisted end-to-end support;
clients accept exactly integer `1`, independently of protocol version. This
allocation follows the Home 13.2 and GitLab 13.3 reservations; advertising
13.4 does not imply either extension is implemented. Discover each surface under
its independent capability and permission rules. No method/event names or catalog
counts change: the documented surface remains **435 / 380 / 55**, while submission
correlation alone leaves the 13.1 implementation's **404 / 349 / 55** unchanged.
intentd advertises `submissionCorrelation: 1`.

**Invitation account search (additive).** `host.invite.searchAccounts`
(§5.49) adds bounded public suggestions for GitHub and the selected GitLab host.
`client.hello.server.capabilities.invitationAccountSearch: 1` advertises support;
older daemons retain manual invitation account entry. Search never replaces
create-time identity pinning or owner authorization. This is one additional router
method; the historical version counts below describe their respective snapshots.

**Version 13.3 — GitLab repository extension (additive).** The catalog adds
thirteen router methods: repository context capture/read/release, selection
capture/save/reset/reconcile/release, native review reconcile/release, and explicit
resource capture/detail/release. This brings the documented surface, including
other additions documented at the time, to **435 / 380 / 55** (dispatchable / router / fast path).
Four retirement controls are private to the original connection; they are not
global event subscriptions. `repositoryContext: 1`, `repositorySelection: 1`,
`nativeReview: 1`, `nativeReviewCompanion: 1` and `repositoryResourceRead: 1` gate
their respective complete contracts independently. The companion extends existing
qualified preparation/execution without adding another method or notification.
intentd implements all five contracts. Earlier
experimental 10.10–10.14 labels for this work are not public compatibility gates;
existing protocol history and retired methods remain unchanged.
The separately gated Home 13.2 additions below are not implied by a daemon
advertising 13.3: discover each surface as its own contract specifies. Relative
to the 13.1 implementation's 404 / 349 / 55, these thirteen additions alone yield
417 / 362 / 55; the documented 435 / 380 / 55 also includes eighteen independently
gated methods. Neither count substitutes for capability and permission checks.

**Version 13.2 — Home backend prerequisites (additive).**
Adds `github.pulls.checks`, `github.pulls.reviews`, and `github.pulls.files`
(§5.27): three read-only router methods, for **407 / 352 / 55** implemented
dispatchable / router / fast-path names. Including other additions documented at
the time, the documented surface was **422 / 367 / 55**. Owner-wide
`github.pulls.search({org, ...})` and optional `Workspace.lastContentActivity`
extend existing shapes; older daemons cannot serve those additions. Exact PR-head
checkout is a behavior fix to workspace creation, with no additional method.

**Version 13.1 — explicit queue batch sending (additive, implemented candidate).**
`agent.sendQueuedMessagesNow` (§5.5) accepts a snapshot of distinct ready message
IDs, validates the whole selection before preemption, and sends it in queue order
as one turn. It preserves each entry's author, attachments and transcript row.
Startup races, quarantine and partial persistence failures retain the batch;
clients reconcile queue events and do not remove entries for `queued: true`.
The candidate implements **404 / 349 / 55** (dispatchable / router / fast path);
the documented surface, including prepared additions, is **419 / 364 / 55**.
No new event names are added. Older daemons reject the method; clients must not
fall back to repeated single-entry interrupts. Ready queued messages now always
batch under the ordinary eligibility rules. The retired `agents.flushQueuedMessages`
setting is absent from the catalog; legacy config values and older client writes
are tolerated without changing delivery. Script-monitor wakes retain individual
admission and lifecycle fencing (§5.5).

**Version 13.0 — removal of deprecated `git.commit`.** This version follows the
protocol-12 retirements. It makes no carrying desktop release claim.

**Version 12.0 — unused RPC retirement.** This major version removes exactly ten
inbound names: `git.diff`, `git.log`, `pr.status`, `file-tracking.getLineStats`,
`metrics.getWorkspaceStats`, `metrics.getAllWorkspaceStats`,
`metrics.clearAgentStats`, `forward.create`, `forward.list`, and `forward.close`.
Owner/local callers receive `-32601` (Method not found); collaborator authorization
still runs first and returns `-32003` (Forbidden) for these unlisted names.
Generic CLI RPC invocation of these names is also retired. Built-in CLI commands
and all MCP operations remain available: canonical `git.diffs` / `git.commits`,
`pr.refresh`, `metrics.getAgentStats`, and shared internal services are retained.
The authenticated binary `/tunnel`, frontend local relay, browser reverse RPCs,
and local-daemon forwarding behavior are unchanged. `git.commit` is not part
of this retirement.

**Installed frontend compatibility.** Registered-root `file.read` and
`file.readChunk` retain their v11.1 contract in protocol 12 and later. Clients
must accept any well-formed version at or above 11.1 and reject missing,
malformed or older versions before sending a scoped read. Frontends have capped
the accepted major (exact-major 11, then up to 12, 13, 14 and 15, as in
[cloudlands-fe PR #3114](https://github.com/intent-hq/cloudlands-fe/pull/3114));
[cloudlands-fe#3478](https://github.com/intent-hq/cloudlands-fe/pull/3478)
removes the cap. Installed copies of capped builds still reject scoped reads on
later majors.
Unscoped reads keep their existing behavior. See the
[registered-root support gate](./methods/files-terminal-browser.md).

The daemon removal landed in [intentd PR #2240](https://github.com/intent-hq/intentd/pull/2240).
The automated monorepo pin update [intent PR #6582](https://github.com/intent-hq/intent/pull/6582)
carries that daemon change. The corrected desktop release must carry both component
changes; daemon support alone does not establish installed-frontend compatibility.

**Version 11.3 — manual specialist memory.** `agent.getCreationPreferences`
returns the last explicitly remembered specialist for one workspace, with absence
and explicit General distinguished. `agent.create.rememberSpecialist` and
`agent.update.changes.rememberSpecialist` opt successful manual changes into atomic
persistence. No provider/model/effort memory is added. Older clients omit the flag;
new clients tolerate older daemons lacking the read method. See [manual specialist
memory](./methods/agents.md#manual-specialist-memory). The platform launch
below remains prepared, independently capability-gated; advertising 11.3
does not claim platform scheduling or any other prepared feature is implemented.

**Version 11.2 — self-contained script changes.**
[`script:changed` (§5.8)](./methods/scripts.md#self-contained-script-changes-additive-extension)
adds optional `data.script` as a complete list-row snapshot on create/update,
including runtime, archive metadata and latest result. Removal keeps its existing
ID-only shape. Consumers presence-detect each valid snapshot and apply it without
refetching; older ID-only create/update events retain invalidation fallback.
Omitted fields inside a present row clear previous values, unlike absence of the
row itself. Daemon main implements this additive extension at public version 11.2;
no new methods, event names, or capability are allocated. `scriptLifecycle: 1` alone
does not identify this extension. Initial/reconnect reconciliation remains necessary.

**Prepared single-node platform launch — reallocate before implementation.** Its
earlier 11.2 reservation was superseded by implemented script lifecycle snapshots;
it does not claim platform support at that version. The
[platform contract](./model-platform-routing.md) widens placement with independent
optional OS/architecture, defines one named node with multi-agent capacity and
atomic launch identity, and adds safe model discovery/errors. Complete
old placement objects and no-policy omission remain valid. Advertise
`agentPlatformRouting: 1` only with `agentNodes: 1` and complete implementation;
clients cannot infer support from the numeric version. No new methods/events or
private node/checkpoint/journal versions are allocated. The prior prepared 11.1
registered-root file-read contract remains independent and unchanged. Additive
docs precede consumer merges; recheck allocations against main before implementation
merge, and land daemon protocol consumers before frontend consumers.

**Private nodeProtocol 4 — prepared assignment enrollment.** This is separate from
public protocol versioning. [Trusted enrollment](./node-link.md#trusted-assignment-enrollment)
adds a closed head-to-node install/close RPC before a fresh agent grant exists.
It retains the version-3 [capture contract](./node-link.md#private-checkpoint-capture),
checkpointFormat 1, journalFormat 1 and Git Stage framing. Explicit supported sets
are lifecycle/read `{2,3,4}`, capture `{3,4}`, and enrollment exactly `4`;
unsupported/future versions fail closed. Each family still requires its installed
feature policies and actual authority; version negotiation is not runtime support.
Enrollment is private, excluded from public method and workspace-routing catalogs.
These additive docs precede consumer merges/contract acceptance; authorized local
development and draft preparation may proceed in parallel. Static fixtures do not
qualify a listener, fresh-workspace source, provider or ready/ACK behavior.

**Daemon-to-daemon remote agents — capability `remoteMachines: 1`, nodeProtocol 7.**
[Remote machines (§5.50)](./methods/nodes.md#daemon-to-daemon-remote-machines)
let a machine's owner expose a regular daemon to a backend daemon through a
scoped [executor credential](./02-authentication.md#26-executor-credentials).
It adds eight owner-only router methods (`executor.*`, `remoteMachines.*`), the
`remoteMachine:changed` event, settings `remoteAgents.permission` and
`daemon.mode`, and the errors `model-unavailable`, `machine-update-required` and new
`placement-unavailable` reasons, taking the documented surface to
**486 / 428 / 58** (dispatchable / router / fast path). The backend advertises
`remoteMachines: 1` only when it implements the backend methods and is not in
node mode, and no setting switches it. The flag is separate from `agentNodes`,
whose complete-contract rule is unchanged, and it grants no authority. The private
[executor link](./node-link.md#daemon-to-daemon-executor-link-nodeprotocol-7)
negotiates a `{ min, max }` range that starts at 6; it is a new link family,
outside the prepared `{2,3,4}`, `{3,4}` and `4` sets. nodeProtocol 7 adds
[stop acknowledgement](./node-link.md#stop-acknowledgement-nodeprotocol-7)
(`stop.stopId` and the `stopAck` frame); daemons that implement it offer only 7,
because 6 was never released, so a version-6-only peer gets
`machine-update-required`. It shipped without a public protocol version bump:
clients detect it only through `remoteMachines: 1`.

**Remote initial agent — capability `remoteInitialAgent: 1` (additive).**
`workspace.create` accepts `initialAgent.placement` under the
[placement subset](./methods/nodes.md#placement-subset): the `agent.create`
placement object, validated before any workspace effect, with a launch failure
after the workspace commits returned as the `-32603` post-creation envelope.
The backend advertises `remoteInitialAgent: 1` only together with
`remoteMachines: 1`; `remoteMachines` is not bumped, because existing clients
test it for exactly `1`. Older backends that advertise `remoteMachines: 1`
ignore the field, so clients detect support only through this flag. No method
is added and the public protocol version is unchanged.

**Proposer placement on workspace proposals (additive, presence-detected).**
On a backend with `remoteInitialAgent: 1`, `ws.workspace.proposeSibling` stamps an
optional top-level `placement` on the `workspace-create` proposal: the proposing
agent's location at propose time, as the closed placement object
([proposer placement](./methods/workspace.md#51-workspace)). Card Apply may send it, or
the user's choice, as `initialAgent.placement` (or start on the backend when the client
lists no other place, telling the user when the stamped place is gone); `ws.workspace.applyProposal` sends it
unchanged. It sits outside `payload.params`, so older clients ignore it and still create
a local initial agent. No method, event, capability or error code is added, and the
public protocol version is unchanged; clients detect it by the field's presence.

**Cloud machines on E2B — capability `cloudMachines: 1` (additive).**
[Cloud machines (§5.50)](./methods/nodes.md#cloud-machines-e2b) let a backend
start its own remote machines in E2B sandboxes with the owner's E2B API key. They
add five router methods (`cloudMachines.configure`, `list`, `remove`, `pause`,
`kill`), the placement `target: "e2b"`, the `RemoteMachine.cloud` and
`AgentLite.cloudStart` fields, the `cloudMachine:changed` event and the errors
`cloud-machine-unavailable`, `cloud-profile-required` and `cloud-quota`, taking
the documented surface to **501 / 443 / 58** (dispatchable / router / fast
path). The backend advertises `cloudMachines: 1` only together with
`remoteMachines: 1`. Cloud machine rows are left out of `remoteMachines.list`
and `remoteMachine:changed`, so older clients see no change. The
[executor link](./node-link.md#cloud-machines) is unchanged: no new
nodeProtocol, frame or route type. The public protocol version is unchanged;
clients detect support only through the flag.

**Remote-compatible profiles and switching a remote agent's model (additive, one narrowing).**
[Provider profiles](./methods/provider-profiles.md#remote-compatibility) and
Default configurations gain `remoteCompatible` and `remoteIncompatibility`
(`{ reason: "account-folder", keys }`) on `providers.profiles.*` reads and on
catalog `profiles` rows, and `providers.catalog` gains
`defaultRemoteIncompatibility`. A configuration that sets an account folder is
never placed on a remote machine: placement and `agent.setModel` refuse it with
`-32602` `profile-not-remote-compatible`. `agent.setModel` on a remote agent is
now accepted when the target is remote-compatible and its machine offers the
provider and model, relaunching on the same machine
([switching a remote agent's model](./methods/nodes.md#switching-a-remote-agents-model));
otherwise it fails with `profile-not-remote-compatible` or `model-unavailable`.
The narrowing: `agent.setModel` no longer returns
`remote-model-change-unsupported`, which remains only a start-path safety net.
No methods, events, numeric codes or nodeProtocol change, and the surface
counts are unchanged. Clients detect it by the presence of `remoteCompatible`
on profile rows; there is no public protocol version bump.

**Remote-compatible as a saved choice, and machine sign-in (additive, presence-detected).**
[`remoteCompatible`](./methods/provider-profiles.md#remote-compatibility) becomes
the user's saved "Use on remote machines" choice instead of a computed value.
`providers.profiles.create`, `update` and `updateDefault` accept
`remoteCompatible?: boolean`, with the new field error `remote-account-folder`
(an account folder can never be marked). `RemoteIncompatibility.reason` gains
`not-marked`. `DefaultConfig` gains `remoteLaunch`
(`"send" | "machine-sign-in" | "refused"`), and `providers.catalog` gains
`defaultRemoteLaunch`; `defaultRemoteIncompatibility` now lists only Defaults
that cannot run. The new setting `providers.remoteMachineSignIn` (per base
provider, missing means on) lets an unmarked Default run with the machine's own
sign-in (since removed; see [which providers a machine offers](./methods/provider-profiles.md#which-providers-a-machine-offers)).
The [launch rules](./methods/nodes.md#placement-across-machines) apply to placement,
sub-agents, `agent.setModel` and failover. `profile-not-remote-compatible` data
gains `name` and `machineSignIn?`; the new `-32602` `machine-not-signed-in`
refuses a machine-sign-in launch on machines reported signed out, and the new
machine start-failure code `node-provider-signed-out` reports one that fails on
authentication. The choices live in a new daemon-owned file that older daemons never touch, and a one-time migration keeps every launch that worked before (see
[Remote compatibility](./methods/provider-profiles.md#remote-compatibility));
`create` without the field applies the same rule. No methods or events are added,
no numeric codes, and no nodeProtocol change (start-failure codes are journaled
strings), so the surface counts are unchanged and there is no public protocol
version bump. Clients detect it by the presence of `DefaultConfig.remoteLaunch`.

**A machine's own sign-in is always used, else a marked profile; no machine sign-in setting (behaviour change, no capability).**
The prepared `providers.remoteMachineSignIn` setting is removed before it shipped
in any component, with its refusal and `profile-not-remote-compatible`'s
`machineSignIn` data. A provider is offered on a remote machine when the machine's
own sign-in can run it, or when this backend has a remote-compatible configuration
for it and its CLI is installed there; a provider with neither is not offered for
that machine. A plain Default that a machine's own sign-in cannot run (signed out there, or
E2B) is created on the first profile marked for remote machines, in profile order,
and its transcript gets a `provider_auto_selected` row
([auto-pick](./methods/provider-profiles.md#remote-auto-pick)); with none it is
refused with `machine-not-signed-in`. A profile chosen explicitly is never replaced
([which providers a machine offers](./methods/provider-profiles.md#which-providers-a-machine-offers)).
An unmarked Default is refused only on E2B, and only when no marked profile can be
auto-picked. The new transcript metadata type `provider_auto_selected` is additive;
older clients show its text. `DefaultRemoteLaunch` is `send` or
`machine-sign-in` (`refused` only for an unreadable environment), and the catalog
no longer sends `defaultRemoteIncompatibility`. The agent-facing machine list
hides a provider a machine cannot run. No method, event or error code changes,
and there is no public protocol version bump.

**Default credential auto-mark (behaviour change, no capability).**
An `updateDefault` that adds an API key or token marks that Default for remote
machines in the same commit, unless the write sends `remoteCompatible` or the
Default sets an account folder
([credential auto-mark](./methods/provider-profiles.md#default-credential-auto-mark)).
No field, method, event or error code changes, and there is no public protocol
version bump; clients read the result on the `updateDefault` reply and the next
`providers.profiles.list`.

**Remote compatibility requires a `set` environment variable (behaviour change, no capability).**
[Remote compatibility](./methods/provider-profiles.md#remote-compatibility) now
requires at least one `kind: "set"` entry in `env` for both profiles and Default
configurations. `RemoteIncompatibility.reason` (already an open enum) gains
`no-env`, and `create`, `update` and `updateDefault` reject
`remoteCompatible: true` without a `set` entry with field error `remote-no-env`.
Removing the last `set` entry unmarks the configuration in the same commit, and
startup migration clears any stale `true` choice on a configuration with no
`set` entry. No methods, events or numeric codes change, and there is no public
protocol version bump.

**Daemon-link traffic capture — capability `remoteLinkTraffic: 1` (additive).**
[Link traffic capture](./methods/nodes.md#link-traffic-capture) lets the owner
record a daemon's executor-link frames in both directions. It adds three
owner-only router methods (`remoteLinkTraffic.start`, `stop`, `snapshot`) and
the owner-only `remoteLinkTraffic:records` event, taking the documented surface
to **489 / 431 / 58** (dispatchable / router / fast path). A daemon advertises
`remoteLinkTraffic: 1` only together with `remoteMachines: 1`, so never in node
mode. Capture is off by default, bounded, never persisted and cleared on stop;
secrets are masked before a record is kept. No frame, nodeProtocol or error
code changes, and there is no public protocol version bump: clients detect it
only through `remoteLinkTraffic: 1`.

**Terminal programs (additive).** `terminal.list` rows gain `foregroundProcess` and
`lastProcess` (the running program and the previous one, `null` while only the shell
runs), and the owner-only transient `terminal:process` event reports each change
([terminal methods](./methods/files-terminal-browser.md)). No method, error code or
surface count changes, and there is no public protocol version bump: clients detect it
by the presence of `foregroundProcess` on `terminal.list` rows.

**Remote scripts — capability `remoteScripts: 1` (additive), nodeProtocol 8.**
A remote agent's `script.*` calls are now [forwarded](./workspace-routing.md#remote-agents-on-the-executor-link)
to the backend instead of refused. When a remote agent starts a saved script,
the run happens on its machine over the new
[script frames](./node-link.md#saved-scripts-nodeprotocol-8)
(`scriptStart`, `scriptStop`, `scriptStarted`, `scriptOutput`, `scriptExited`)
as a separate machine run; the app and local agents still run scripts in the
workspace's home checkout, today the backend's workspace checkout ([scripts of remote agents](./methods/scripts.md#scripts-of-remote-agents-remotescripts-1)).
Script rows, summaries, `script.get` and `script:changed` snapshots gain the
optional `machineRuns` and `remoteAuthor`; `script.status`, `output`, `start`,
`stop`, `restart` and `run` gain the optional `remoteAgentId`; monitor rows on a
machine run carry `remoteAgentId` and `nodeId`. A machine run lost with its
machine reads `exited` / `exitCode: -1` with an `error` starting
`remote-script-lost:`, inside the existing total exit contract. Machine-run
transitions are published only as `script:changed`, never `script:state` or
`script:output`, so older clients never apply them to the home run. New
`-32602` reasons `remote-script-autostart-unsupported`, `remote-script-not-owned`,
`remote-script-start-remote-only` and `remote-script-author-readonly`. Link
traffic capture also masks script environments. nodeProtocol 8 is a new link
version because older peers reject unknown frame types; daemons offer
`{ min: 7, max: 8 }`, so protocol 7 machines keep running agents. A remote
agent's `ws.script.*` calls work only on a link that negotiated 8 or later; otherwise its
machine refuses them with `remote-agent-unsupported:` as before, and an existing
machine run that meets a protocol 7 link fails to restart with
`machine-update-required`. `RemoteMachine` rows gain `nodeProtocol`, the version
the last bind negotiated, so clients can show which machines need an update.
Script frames carry `agentId`, `scriptId` and `spawnId`, and deleting an agent or
removing a machine waits, within its existing bound, for the script stops'
`scriptExited` acknowledgements. The backend advertises
`remoteScripts: 1` only together with `remoteMachines: 1`. No methods or events
are added, the surface counts are unchanged, and there is no public protocol
version bump: clients detect it only through `remoteScripts: 1`.

**Final stop for remote agents — nodeProtocol 9 (behavior change, no capability).**
`agent.delete`, `agent.retire`, `workspace.retire`, `workspace.delete` and
`remoteMachines.remove` with `stopAgents: true` now end a remote agent with a
[final stop](./node-link.md#final-stop-nodeprotocol-9)
([ending a remote agent for good](./methods/nodes.md#ending-a-remote-agent-for-good)):
the backend persists the pending stop, the machine stops the agent's scripts
and provider, makes a final `head` / `wip` push (at most 60 s) that the backend
accepts while the record exists, removes the agent's checkout and then
acknowledges. The backend drops the record only after the acknowledgement or
after 7 days (checked hourly and before each redial, so a machine offline that
long stops being redialed), and keeps the agent's refs. It drops the agent's
lease row with the record only for a delete or a machine removal; after a
retire the lease row stays, so `agent.restore` or a workspace revive still
works; a relaunched agent with no checkout checks out its saved `head` ref
(else its base) and restores its `wip` changes on top, or, when they do not
apply cleanly, keeps `head`, pins that `wip` commit to the create-only ref
`refs/intent/ws/<workspaceId>/agents/<agentId>/unapplied/<full wip sha>` before
any other push (idempotent when the ref already holds that commit; a failed pin
fails the launch with `node-checkout-failed`), and
gets a first-turn notice naming that ref; `unapplied/` refs are kept like
`head` and `wip`. At bind, an agent whose session is retired or deleted is stopped for
good instead of re-attached, and the machine sweeps checkouts of agents not in
the new `hello.leaseAgents` (live sessions on the lease plus retired or deleted
agents with a pending final stop, so a retired agent's leftover checkout is
swept). The machine also removes the directories of
credentials no longer active on it (revoked or unknown) at `executor.revoke`,
at bind and at startup, never another active credential's.
nodeProtocol 9 adds `stop.final`, `stopAck.finalPush` and `hello.leaseAgents`;
it is a new link version because a final stop removes the checkout, which an
older machine would not do while still acknowledging. Protocol 9 keeps every
protocol 8 frame, so saved scripts work on a link that negotiated 8 or 9. Daemons offer
`{ min: 7, max: 9 }`; on a lower link the backend sends a plain stop, the final push is
best-effort (accepted for 120 s after the acknowledgement), and the checkout
stays until a later protocol 9 bind.
`remoteMachines.remove`'s stop wait grows from 30 s to 90 s on protocol 9 and
stays 30 s on a lower link.
`RemoteMachine.nodeProtocol` reads `9` from an updated machine. No methods,
events, fields of public results or error codes change, the surface counts are
unchanged, and there is no public protocol version bump.

**Machine-side enabled providers (behavior change, no capability).**
A machine's [capabilities report](./node-link.md#capabilities-report) lists only
the providers enabled in its own `providers.enabled`, and the machine refuses a
launch, model switch or quota failover on a disabled provider with the existing
`node-provider-unavailable` start failure, so a remote agent needs its provider
enabled on both the backend and the machine. Backend admission and
`agent.setModel` keep returning `model-unavailable` when the report lacks the
provider. When the enabled set changes, the machine now sends an unsolicited
`capabilitiesReply` on every live link (and again after a full refresh), which
the backend handles like a requested one. Older machines do not push; the
backend sees the change at its next refresh, within about an hour. No frame,
nodeProtocol, method, event, field or error code changes, the surface counts
are unchanged, and there is no public protocol version bump.

**Disabled providers in `model-unavailable` (additive, no capability).**
The [capabilities report](./node-link.md#capabilities-report) gains optional
`disabledProviders`, naming the providers the machine left out because its own
`providers.enabled` switches them off. The
[`model-unavailable`](./methods/nodes.md#remote-machine-errors) data's
`machines[].status` gains `disabled` for those, and its message says
"disabled on <machine>", so the user switches the provider on rather than
installing it. Older machines omit the field and their absent providers stay
`cli-missing`. No frame, nodeProtocol, method, event or error code changes, the
surface counts are unchanged, and there is no public protocol version bump.

**Prepared checkout for remote agents — nodeProtocol 10 (behavior change, no capability).**
A remote agent's checkout on its machine is now
[prepared](./node-link.md#prepared-checkout-nodeprotocol-10) like the backend
worktree ([prepared checkout](./methods/nodes.md#prepared-checkout)): every
submodule populated in the workspace worktree (whatever its `update` setting)
is checked out, recursively, at that submodule's `HEAD`, served from the
backend's submodule repository over a new module remote
`intent://ws/<workspaceId>/agents/<agentId>/modules/<moduleKey>`, and the
workspace's setup script runs on the machine before the agent starts.
`launch` gains the closed `checkout: { submodules: { path, name, commit,
moduleKey }[], setup?: { script, branchName, sourceBranch, timeoutSecs? } }`;
the journal gains `setupStarted` and `setupFinished`; the `script` lane gains
`setupOutput`. Pushes run per repository, deepest submodule first, and the
superproject `wip` names each submodule's `wip`; relaunch restore, `unapplied/`
pins and the final push (its `remote_final_stop` row gains `submodules`) work
per submodule repository. Setup-created untracked files are kept out of `wip`.
The `node-setup-failed`, `node-setup-timeout` and `node-setup-interrupted`
codes appear only in `setupFinished.error`. Placed agents gain
`submodules` (detail only) and `setup` (`RemoteSetupStatus`, output tail on detail
reads only); the machine overlays its checkout's status on the agent's forwarded
`workspace.details` `setupStatus`. Daemons offer `{ min: 7, max: 10 }`. On a
link below 10, placing or starting an agent of a workspace with a populated
submodule or a setup script fails `machine-update-required`, whose data gains
the optional `reason: "prepared-checkout"` (for `workspace.create`'s initial
agent, after the workspace is created, as `launch-failed` carrying that
message); other workspaces run as before. No
methods, events or numeric codes change, the surface counts are unchanged, and
there is no public protocol version bump.

**User MCP servers for remote agents — nodeProtocol 11 (behavior change, no capability).**
A remote agent's provider now gets the user's MCP servers as servers in its own
session, proxied to the backend's MCP hub: `launch` gains `mcpProxies:
{ name, serverId }[]`, and the machine forwards the internal `workspace.call`
frames `mcp.proxy.listTools` and `mcp.proxy.callTool`
([user MCP servers](./node-link.md#user-mcp-servers-nodeprotocol-11)). Tools
only; a proxied call may run 10 minutes. Server configs and OAuth tokens never
leave the backend. `ws.mcp.*` is forwarded for remote agents, with a local
agent's gates. `launch` also gains the optional `compactToolDescriptions`, so
the machine serves the compact `workspace_api` description only when the
backend's instructions carry the condensed reference. Daemons offer
`{ min: 7, max: 11 }`; on a lower link the agent starts without the user's
servers and its instructions say so. `RemoteMachine.nodeProtocol` reads `11`
from an updated machine. No methods, events, fields of public results or error
codes change, the surface counts are unchanged, and there is no public protocol
version bump.

**Sub-agent checkouts for remote agents — nodeProtocol 13 (behavior change, no capability).**
A remote agent's sub-agent now starts from the parent's work
([sub-agent checkouts](./node-link.md#sub-agent-checkouts-nodeprotocol-13)).
On the parent's machine it works in the parent's checkout: `launch` gains
`checkoutOf`, the machine starts the child there with its own temp folder,
pushes the shared checkout to the parent's refs, stops the sharing children
before the parent's final stop, and its sweep keeps a shared checkout. On
another machine the backend asks the parent's machine to push now (new
`pushWip` / `pushWipReply` control frames) and starts the child from the
parent's `head` with its `wip` restored on top. Daemons offer
`{ min: 7, max: 13 }`. On a link below 13 a child on the parent's machine
starts from the workspace's last commit, as before, and one on another
machine from the parent's last push. Only the create `notice` text changes on the public
surface: no methods, events, fields or error codes change, the surface counts
are unchanged, and there is no public protocol version bump.

**Sub-agent placement from remote agents (behavior change, no capability).**
A remote agent can place a sub-agent anywhere
([sub-agents of remote agents](./methods/nodes.md#sub-agents-of-remote-agents)).
Three things change. `placement: { target: "e2b" }` from an agent on a cloud
machine now starts a new sandbox owned by the sub-agent, instead of meaning the
parent's sandbox; an omitted placement still shares it. A
`target: "local"` sub-agent of a remote parent with its own copy-on-write
checkout now starts from the parent's latest work; in the shared worktree its
notice names the parent's refs
([backend sub-agents](./methods/nodes.md#backend-sub-agents-of-remote-agents)).
A sandbox that an agent starts records the person behind the agent chain in
`cloud.startedBy` instead of the backend owner, so that person can pause and
kill it. `CloudMachineState.agentId` may now name a sub-agent. No methods,
events, fields or error codes change, no node-link frame changes, the surface
counts are unchanged, and there is no public protocol version bump.

**Named E2B entries — capability `cloudMachineEntries: 1` (additive, with a
migration).** The single E2B provider becomes a list of
[named entries](./methods/nodes.md#named-e2b-entries), each with its own id,
name, key, template project, size, idle pause and paused delete. The method
names, the `cloudMachine:changed` event and the result keys stay the same:
each `CloudMachineProvider` row (in `providers`, `provider` and the event) is
now one entry, its `id` is the entry's `cloudMachineId` (no longer only
`"e2b"`) and it gains `provider: "e2b"`. New optional members:
`cloudMachines.configure` `cloudMachineId`, `name` and `apiKeyFrom`;
`cloudMachines.remove` `cloudMachineId` (`provider` becomes optional); the
placement `{ target: "e2b", cloudMachineId? }`; `CloudMachineState.cloudMachineId`;
and `cloudMachineId` on the three cloud error datas, with the new
`cloud-machine-unavailable` reason `entry-required` (data `entries`). A saved
single provider migrates at the backend's first start to the entry `"e2b"`
named `"E2B"`, keeping its secret store account `cloudMachines.e2b.apiKey`,
settings, sandboxes and agents. Older clients keep working against the entry
`"e2b"`: calls without `cloudMachineId` address it, a placement without one
falls back to it, and they skip rows whose `id` is not `"e2b"`. Cloud machine
rows are named `"<entry name> · <agent name>"`, and agents show the entry's
name as `nodeName`. Nothing is renamed or removed, so the method and event
catalogs, the protocol-to-app field parity rows and the surface counts are
unchanged and the consumer checks need no staged row. The public protocol
version is unchanged; clients detect entries only through the flag.

**Northflank cloud machines — capability `cloudMachineProviders: 1` (additive).**
Cloud machine entries become provider-neutral: `CloudProviderKind` is
`"e2b" | "northflank"`, and an entry's `provider` (and `cloud.provider`, and
`provider` on the three cloud error datas) can now be `"northflank"`. A
[Northflank entry](./methods/nodes.md#cloud-machines-on-northflank) starts one
Northflank deployment service with one volume per sandbox, in the entry's
project, from the size-independent image `<image>:<intentdVersion>`, with a
deployment plan per size (`2x4`, `4x8` and `8x16`). New optional members:
`cloudMachines.configure` `provider: "northflank"` and the Northflank-only
`projectId`, `plans`, `image` and `diskGiB` (`apiKey` and `apiKeyFrom` carry
the Northflank API token); `cloudMachines.list` `providerKinds`;
`CloudMachineProvider.northflank` (`projectId`, read-only `region`, `image`,
`plans`, `diskGiB`); `CloudMachineSizeInfo.deploymentPlan`;
`CloudMachineState.volumeId`; `entries[].provider` and `action` on
`cloud-machine-unavailable`, with the new reasons `project-missing` and
`permission-denied`; the provider-neutral placement
`{ target: "cloud", cloudMachineId? }` (a request value only: a resolved
placement keeps `target: "e2b"` for every provider, so older clients still
parse Northflank agents, and `target: "e2b"` with a `cloudMachineId` of any
provider is accepted); and the launch member `resumedFromDisk`,
which needs no nodeProtocol. `CloudMachineProvider.templateProject` and
`CloudMachineSizeInfo.plan` are now absent on Northflank rows. A Northflank
machine pauses by scaling its service to 0 and resumes from its volume only:
processes and live script runs end, and the agents relaunch on the same
machine with a [disk resume notice](./methods/nodes.md#northflank-pause-and-resume).
E2B entries, the entry `"e2b"` and `target: "e2b"` without `cloudMachineId`
behave as before. Older clients read only the entry `"e2b"`, so they show no
Northflank entry; they show a Northflank agent as a cloud agent named after
its entry, and may list its machine row as an E2B one. No
method or event is added or renamed, so the method and event catalogs and the
surface counts are unchanged, and no `AgentLite` or `Workspace` field is added.
The public protocol version is unchanged; clients detect Northflank only
through the flag.

**Agent37 cloud machines — `"agent37"` in `providerKinds` (additive).**
`CloudProviderKind` adds `"agent37"`, so an entry's `provider` (and
`cloud.provider`, and `provider` on the three cloud error datas) can be
`"agent37"`. An [Agent37 entry](./methods/nodes.md#cloud-machines-on-agent37)
starts one Agent37 instance per sandbox, of the entry's instance type
(`default` or `vm`) and region (`us`, or `eu` and `ap-south` for `vm`), from a
template the backend imports once per intentd version. New optional members:
`cloudMachines.configure` `provider: "agent37"` and the Agent37-only
`instanceType`, `region` and `diskGiB` (`apiKey` and `apiKeyFrom` carry the
Agent37 API key); `CloudMachineProvider.agent37` (`instanceType`, `region`,
`diskGiB`); the sizes `"4x16"` and `"4x32"` (Agent37 only); and the
`cloud-machine-unavailable` reason `no-capacity`. An Agent37 machine pauses
with an Agent37 sleep, which usually keeps memory; a wake that boots fresh
relaunches the agents with the disk resume notice, as on Northflank. The
backend advertises Agent37 only by listing it in `providerKinds`, which
needs `cloudMachineProviders: 1`; no flag is added. Clients that do not know
`"agent37"` skip its entries and show its machine rows without provider
details, as for any unknown kind. No method or event is added or renamed, so
the method and event catalogs and the surface counts are unchanged, and no
`AgentLite` or `Workspace` field is added. The public protocol version is
unchanged.

**NoMac cloud machines — `"nomac"` in `providerKinds` (additive).**
`CloudProviderKind` adds `"nomac"` and `CloudMachineSize` adds `"6x10"`, so an
entry's `provider` (and `cloud.provider`, and `provider` on the three cloud
error datas) can be `"nomac"`. A [NoMac entry](./methods/nodes.md#cloud-machines-on-nomac)
runs each sandbox as a named NoMac drive on a NoMac cloud Mac (macOS), with
intentd installed on the drive from the macOS release. New optional members:
`cloudMachines.configure` `provider: "nomac"` (`apiKey` and `apiKeyFrom` carry
the NoMac API key); a NoMac entry has no provider settings object. NoMac
entries offer only `"6x10"`; no error reason is added. A NoMac machine pauses
by stopping the Mac and keeping the drive, so every resume relaunches the
agents with the disk resume notice, as on Northflank. The backend advertises
NoMac only by listing it in `providerKinds`; no flag is added. Clients that do
not know `"nomac"` skip its entries and show its machine rows without
provider details, and show `"6x10"` by its id. No method or event is added or
renamed, so the method and event catalogs and the surface counts are
unchanged, and no `AgentLite` or `Workspace` field is added. The public
protocol version is unchanged.

**Vercel cloud machines — `"vercel"` in `providerKinds` (additive).**
`CloudProviderKind` adds `"vercel"`, so an entry's `provider` (and
`cloud.provider`, and `provider` on the three cloud error datas) can be
`"vercel"`. A [Vercel entry](./methods/nodes.md#cloud-machines-on-vercel)
starts one persistent Vercel Sandbox per sandbox, in the entry's team and
project, from the Intent node image that Intent publishes to a public Vercel
Container Registry repository (or the entry's `image`). New optional members:
`cloudMachines.configure` `provider: "vercel"` and the Vercel-only `teamId`,
`projectId` and `image` (`apiKey` and `apiKeyFrom` carry the Vercel access
token); `CloudMachineProvider.vercel` (`teamId`, `projectId`, `image`). Vercel
entries offer the existing sizes `"2x4"`, `"4x8"` and `"8x16"`; no size or
error reason is added. A Vercel machine pauses with a stop that keeps only the
disk, so every resume relaunches the agents with the disk resume notice, as on
Northflank; the backend also stops and resumes it at the plan's session cap.
The backend advertises Vercel only by listing it in `providerKinds`, which
needs `cloudMachineProviders: 1`; no flag is added. Clients that do not know
`"vercel"` skip its entries and show its machine rows without provider
details, as for any unknown kind. No method or event is added or renamed, so
the method and event catalogs and the surface counts are unchanged, and no
`AgentLite` or `Workspace` field is added. The public protocol version is
unchanged.

**Cloud machine disk setting — `cloudMachines.list` `diskSettings` (additive).**
`cloudMachines.list` gains the optional member `diskSettings`, only with
`cloudMachineProviders: 1`: for each kind whose entries take `diskGiB`
(`northflank`, `agent37`), a `CloudDiskSetting` with `minGiB`, `maxGiB`,
`defaultGiB` and, for Agent37, `sizeMaxGiB` by instance type and size
([disk setting](./methods/nodes.md#disk-setting)). The `diskGiB` rules of
`configure` do not change. Clients that do not read it show no disk setting,
as before. No method or event is added or renamed, so the method and event
catalogs and the surface counts are unchanged, and no `AgentLite` or
`Workspace` field is added. The public protocol version is unchanged.

**Secrets for remote agents — nodeProtocol 14 (additive result fields and error code; no method-catalog change, so no version bump).**
A remote top-level agent can now request and use secrets
([§5.56 remote agents](./methods/secrets.md#remote-agents)). Its
`ws.secret.request` / `list` / `forget` calls are forwarded to the backend; the
value is held only in its machine's intentd memory. `secret.provide` sends the
value to the machine in the new `secretPut` link frame and answers only after the
machine confirms; otherwise it fails with `-32602`
`data.code: "secret-delivery-failed"` and the request stays pending. New
`secretForget`, `secretList` and `secretReply` frames and `hello.headSession` (a
backend restart drops the machine's values) complete the
[link contract](./node-link.md#secrets-on-the-machine-nodeprotocol-14). `secret.list`
adds the optional `secretsUnavailable: "machine-offline"` and `secret.forget` the
optional `deferred: true`, only for a remote agent whose machine is not connected.
Daemons offer `{ min: 7, max: 14 }`; on a lower link a remote agent has no
`ws.secret` and no `secretEnv`. The surface counts are unchanged.

**Forge token for remote agents — nodeProtocol 15 (link-only; no method-catalog change, so no version bump).**
The backend passes its GitHub token to the machine in the new `forgeToken`
link frame (answered by `forgeTokenReply`, which may carry the link reply code
`forge-token-invalid`), and a top-level agent's `launch` gains `forge`
(`remoteUrl`, `branch`). Every remote agent gets `GH_TOKEN`; a top-level agent
also gets the workspace branch and `origin`
([link contract](./node-link.md#forge-token-on-the-machine-nodeprotocol-15),
[§5.50](./methods/nodes.md#forge-token-for-remote-agents)). Daemons offer
`{ min: 7, max: 15 }`; on a lower link remote agents get no token, as before.
No method, event, setting or result member changes, so the surface counts are
unchanged.

**Agent file pull — nodeProtocol 16 (link-only; no method-catalog change, so no version bump).**
The MCP-only [`ws.file.pull({ fromAgentId, path, to? })`](./methods/files-terminal-browser.md#agent-file-pull)
copies a file or folder (packed as one tar) from another agent's checkout of the
same workspace into the caller's, confined to both checkouts, in pieces of at most
4 MiB with the whole content's `sha256` in the first piece, and capped at
209715200 bytes (200 MiB). A remote caller's machine uses the internal
`file.pullData` `workspace.call` frame; a remote source's machine serves the new
`checkoutRead` and `checkoutReadReply` link frames
([link contract](./node-link.md#checkout-files-nodeprotocol-16)). Daemons offer
`{ min: 7, max: 16 }`; a pull from a machine on a lower link fails with
`file-pull-unsupported`. `ws.file.getAttachment` gains the same 200 MiB cap,
local and remote (`attachment-exceeds-cap`). The surface counts are unchanged.

**Sub-agent fetch through the backend — nodeProtocol 17 (link-only; no method-catalog change, so no version bump).**
A sub-agent's `launch` gains `forgeFetch` (`remoteUrl`). The machine rewrites two
forms of the workspace's GitHub URL, for that sub-agent only, to its new forge remote on
`/node/git`. The backend refreshes from GitHub into private
`refs/namespaces/intent-forge/*` refs before it serves that upload-pack (coalesced, 30 s timeout,
last fetched refs with a warning on failure). It serves them as `refs/heads/*`
and `refs/tags/*` and refuses receive-pack with
the new CLOSE code `node-git-push-refused`
([link contract](./node-link.md#sub-agent-fetch-through-the-backend-nodeprotocol-17)).
Sub-agents still get `GH_TOKEN`. Daemons offer `{ min: 7, max: 17 }`; on a lower
link sub-agents start as before. No method, event, setting or result member
changes, so the surface counts are unchanged.

**Script-run cards for remote agents' monitors (additive, no capability).**
With `remoteScripts: 1`, a machine-run monitor's wake now carries the
`script_monitor_wake` metadata of a home-run wake plus `remoteAgentId` and
`nodeId`, instead of a plain message, so clients can render the script-run card
([wakes of machine-run monitors](./methods/scripts.md#wakes-of-machine-run-monitors)).
It stays an ordinary, non-durable queued message: only metadata without
`remoteAgentId` is a durable monitor wake. The text still names the machine for
clients that ignore the metadata; a client that already renders
`script_monitor_wake` cards but ignores `remoteAgentId` shows it as a home-run
card, an accepted degradation. No method, event or surface count changes.

**Command-default change (breaking).**
[Script creation defaults (§5.8)](./methods/scripts.md#command-creation-defaults-breaking-change)
change omission on a new command from `saved` to `oneOff`; new services remain
saved. Upserts preserve stored purpose when omitted, and legacy hydration/import
still defaults to saved. Reusable and autostart command creators must send
explicit `saved`; omitted-purpose new autostart commands now fail validation.
This breaks an existing request's retention/acceptance behavior, so recommend the
next major under the compatibility policy, despite unchanged methods and fields.
intentd implements it. `scriptLifecycle: 1` alone cannot identify the default
generation; explicit purpose is portable across supporting daemons. There are no
catalog additions/removals requiring count changes. This change neither upgrades
clients nor reclassifies existing workspace definitions.

**Version 10.11 — script lifecycle (additive, implemented candidate).** The
[script lifecycle extension (§5.8)](./methods/scripts.md#saved-scripts-and-one-off-history-protocol-13-baseline)
adds two router methods (`script.archive`, `script.restore`) and additive
purpose/archive/latest-result fields, taking the combined documented surface to
**419 / 359 / 58** (dispatchable / router / fast path), with no new event names.
The independently verified intentd candidate
[`7a80f18905377545ec1e8a88a8331772557e772e`](https://github.com/intent-hq/intentd/commit/7a80f18905377545ec1e8a88a8331772557e772e)
([PR #2195](https://github.com/intent-hq/intentd/pull/2195)) allocates `10.11`
after main's `10.10` and advertises `scriptLifecycle: 1` for complete support:
manual archive/restore, atomic last-result/one-off retirement, durable admission
recovery, concurrency protection and MCP helpers. Omitted wire `archive` still
means `all`; lifecycle-aware frontend lists and candidate MCP defaults explicitly
select `active`. In that original 10.11 contract, legacy definitions and new
callers without purpose remain saved; omitting purpose on an upsert preserves
the existing purpose. Unknown fields on
an older daemon are not proof of support.

**Rollout baseline (2026-09-30).** Monorepo `76c6c4dd172dc71e845eb76072718e9f57d01a31`
pins intentd `5a199b47ae124e1aebb7ca0ebf789b13ce22dadf` (protocol `10.10`, no
`scriptLifecycle`) and cloudlands-fe `d260306576c79b65cd36b0575d49a9b55703e002`.
Those pins do not include the lifecycle candidates. The frontend candidate is
[`25c9335afd3032b6782b2f52155f95710e89ed76`](https://github.com/intent-hq/cloudlands-fe/commit/25c9335afd3032b6782b2f52155f95710e89ed76)
([PR #3041](https://github.com/intent-hq/cloudlands-fe/pull/3041)). Candidate
verification does not establish combined runtime acceptance, a carrying release,
installed bindings or upgraded clients. Detect support on the connected daemon
and use the installed helper signatures; the generated binding index follows the
monorepo pin and is updated by automatic pin advancement.

The additive contract landed first in
[PR #6391](https://github.com/intent-hq/intent/pull/6391)
(`4eab94deb813559496c97e8617addb89d597be2c`). Component merge order remains
intentd before cloudlands-fe, with human authorization for each merge. Automation
then advances pins and the generated binding index. Deployment and reversible
cleanup of existing workspaces remain separate from this documentation change.

**Version 10.10 — direct user retirement (additive, docs lead implementation).** `agent.retire` (§5.5)
adds a router method for user/FE retirement by `agentId`, with optional `workspaceId`
and `reason`. It returns `{ success: true, retiredAt, alreadyRetired?: true }`, preserves
the existing active-descendant refusal and restoration contract, and stops a running
target while cancelling its wake sources. It follows workspace lifecycle permissions,
independent of `agentFeatures.peerAgents`; MCP self-retirement remains self-only and
feature-gated. Together with the 10.9 extension and prepared node contract below,
this addition takes the documented totals to **417 / 357 / 58** (dispatchable / router /
fast path), with no new event names. Support is advertised by
`client.hello.server.capabilities.agentRetire: 1`; clients enable the action only when
that capability is present, independently of the numeric protocol version and model
feature gates. Older daemons omit the capability and lack this route; a stale client
request can return method-not-found (or Forbidden for a collaborator behind the
default-deny allowlist). Clients must surface failures without claiming retirement
succeeded or falling back to a model message.


The prepared [service readiness extension (§5.8)](./methods/scripts.md#service-readiness-prepared-additive-extension)
adds optional service configuration and runtime readiness fields without new
methods/events or a shipped version claim. It ships within 18.2 behind
`scriptReadiness: 1`, with no version bump (see "Also within 18.2" above);
advertise the capability only for complete support.
It is independent of `scriptLifecycle`; no-contract scripts retain their wire
shape, and absent readiness never means a service is ready.

The separately prepared [phase 1 node contract (§5.50)](./methods/nodes.md)
reserves additive methods/events without claiming a shipped version. Implementors
allocate the next minor against main and advertise `agentNodes: 1` only after the
complete contract is implemented. Per-agent CoW removal does not wait for the
node or local-node support. It requires a major version and `agentIsolation: 2`, and
removes canonical entries only after component deletion and automatic pin advance.
Workspace `checkoutMode: "cow"` is retained.

Version 10.9 reserves the [shared-host membership contract (§5.49)](./methods/shared-host-membership.md).
The reviewed pin baseline above reports **10.10**. Earlier pins reported **10.8**,
including the provider-neutral identity and pin metadata additions described below;
the previous 10.7 heading lagged that implementation. Allocate the component bump
against current main when implementing; a numeric version alone is never proof of support.

- `principal.me` adds `hostRole` and `hostMembershipRevision`; caller-relative Workspace
  projections add `canManage`. `myRole`, ownership and `isAdministrator` remain truthful.
  Rosters/presence add effective `hostRole` without duplicating people or guest seats.
- [Qualified human attribution (§5.3)](./methods/notes-tasks.md#qualified-human-comment-attribution-109-additive-docs-lead-implementation)
  adds optional output `authorPrincipalId` / `authorIdentity` to existing comments
  and `latestCommentAuthorPrincipalId` / `latestCommentAuthorIdentity` to summaries.
  Creation stamps/safe identity snapshots are durable; author labels/types and
  unlinked-primary compatibility stay intact. Unstamped comment history remains unknown.
  Existing transcript authors and presence people explicitly project optional
  `identity` from their resolved principal, retaining batched transcript lookup and
  legacy fallback, plus ephemeral presence caching/invalidation. Full comment
  results/subscriptions agree; ID-only raw events remain unchanged. Old clients
  ignore unknown fields; new clients tolerate absent metadata without inferring
  ownership. These fields are presence-detected attribution, with no new RPC,
  capability, authority, execution credential or additional version bump.
- [Historical human authorship in workspace transfers (§5.1)](./methods/workspace.md#human-authorship-in-workspace-transfers)
  uses **transfer formatVersion 2** and reserved `humanAuthor` message metadata
  to preserve recorded authors through import/restart/re-export. Tag untagged
  human history from trustworthy source provenance before export; the exporting
  member and receiving owner do not replace prior contributors. Version-1 readers
  reject v2 even at the same daemon package version. New readers can accept v1
  subject to the unchanged exact daemon-version gate, but irrecoverable authors
  stay explicitly unknown and future reserved keys in v1 are not trusted.
  Imported `MessageAuthor` has `principalId: null` plus the safe snapshot profile
  and optional identity; current-local authors keep a string principal ID.
  Clients must support historical rendering without roster/own-user lookup;
  ignoring an unknown metadata key alone is insufficient. Source IDs are inert
  provenance, and imported comments omit foreign `authorPrincipalId` while
  preserving labels and safe identity. This transfer-scoped rule leaves unknown
  legacy comments protected and local transcript resolution batched. Authorship
  carries no membership, credential or authority; no new RPC, capability or
  separate JSON-RPC protocol version is introduced.
  A data-only migration clears the previously unreserved `humanAuthor` key from
  message/queue metadata; the existing newer-ledger rejection prevents downgrade
  to a writer that would accept planted keys. Live/history/queue/v1 ingress
  sanitizes the reserved metadata. Imported unbound human queues stay durable
  and not auto-ready under UnknownHuman privacy; only an explicit send by the
  current host owner, authorized inside the atomic pop, can deliver unchanged content.
  Normal local/nonhuman queues and failed-send restoration keep their behavior.
  Supported legacy human non-object metadata normalizes to an object containing
  root `humanAuthor` and inert `humanAuthorOriginalMetadata` with the original
  JSON value, including JSON null. SQL NULL/absence needs no preservation member.
  Original object keys, including a same-named inert member, remain unchanged
  apart from existing reserved-key sanitation; never unwrap or trust nested keys.
  Re-export does not wrap again. The root type change is explicit, preserves the
  original value and adds no migration, SQL field/table, RPC or authority.
- Eleven new router methods: `host.members.list`, `host.members.remove`, `host.invite.list`,
  `host.invite.revoke`, `host.executionContext`, and `identity.authStatus`, `identity.connect`,
  `identity.cancelAuth`, `identity.revoke`, `identity.getUser`, `identity.select`.
  Two new fast paths: `host.invite.create` and `pairing.getSelfInfo`.
- The existing four `/invite` methods accept an optional scope, defaulting to workspace;
  host invites require explicit host scope and carry it in their link/preview/join result.
  Workspace response keys stay intact. A mismatched or legacy host-scope join fails closed.
  Invitation issuance uses Intent authority plus a connected owner forge (GitHub or
  GitLab); with none connected, issuance and redemption are `github-identity-required`.
- Collaboration sign-in has an isolated credential purpose. Existing forge-auth methods
  and GitHub aliases remain repository-purpose; proof methods gain a gated purpose and
  expected-identity check. Repository credential changes cannot silently re-key a person.
- Personal pairing reuses the admitted person's persistent credential and existing v1 URI;
  no expiry/ticket/per-device credential is introduced. Accepting another invitation reuses
  the valid returning credential rather than rotating it. Removal and rotation invalidate
  affected links and live sessions. iOS preserves owner/invited registry and sync boundaries.
- Desktop/iOS invited-session Keychain payload v2 derives opaque digest account keys
  from fingerprint-plus-principal identity in the existing guest-sessions service.
  Explicit v1 migration handles old cross-account alias overwrites; independent,
  create-only removal records survive stale v2 live writes and session compaction.
  Old-reader logs contain no raw/reversible identity tuple. Import applies all observed
  removals; iCloud delivery remains eventual. The owner service/schema stays v1; the
  personal pairing URI also stays v1. See §5.49's mixed-version/race fixtures.
- `host.executionContext.enabledProviderIds` always projects unique canonical registry
  IDs in deterministic order using the existing execution gate: only explicit false
  disabled a disableable provider (18.1 changes the rule for a saved map; see
  [effective provider enablement](./methods/settings.md#effective-provider-enablement)). It is independent of installation, feature gates,
  authentication and readiness. Missing/malformed data withholds unsupported member
  provider choices without changing current agent/model display (18.1 adds the owner
  rule in [effective provider enablement](./methods/settings.md#effective-provider-enablement)).
- `host.executionContext.gitCredentialPolicy` safely exposes the effective managed GitHub
  helper switch and owner setting name. Classified member Git/AI authorization failures
  carry owner-directed `ExecutionAuthorizationFailure`; configured is not proof of valid
  credentials, and disabling managed injection does not disable alternative helpers.
- Five new events: `host:members-changed`, `host:invites-changed`,
  `host:execution-context-changed`, `identity:auth-changed`, `client:updated`.
  Existing client events gain server-bound person/role fields with caller-filtered visibility.
  Complete execution-context snapshots include `enabledProviderIds`; committed
  `providers.enabled` changes invalidate member choices alongside helper policy,
  repository/AI readiness and defaults. Reconnect/host-switch fencing discards stale
  context; classified asynchronous AI failures add the diagnostic to `agent:failed`.
- Feature detection uses independent `client.hello.server.capabilities` flags
  `hostMembership: 1`, `collaborationIdentity: 1`, `personalPairing: 1`, and
  `authenticatedDevices: 1`. Unknown role/capability state is not authority. Existing
  owner/guest clients retain their legacy path; new collaboration UI also requires the
  existing default-off Multiplayer lab. The daemon never trusts that preference.

The current daemon catalog is 394 / 336 / 56 (dispatchable / router / fast path);
the shared-host extension adds thirteen methods for **407 / 347 / 58** before the
direct-retirement addition above. The catalog also drops
the stale transitional `invite.redeem` entry, already absent at the current pin.
The docs-ahead entries are warnings at the current pins, not implementations.
The new method/event goldens and behavioral assertions must land with component code.




Prepared additive extension of [provider profiles (§5.54)](./methods/provider-profiles.md#default-configuration-overrides):
**Default configuration overrides**. It adds the router method
`providers.profiles.updateDefault`, the `defaults` member on the
`providers.profiles.list` result, the catalog `defaultNames` map, and the
`default-updated` / `default-activation` changes on `providers:profiles-changed`.
The Default configuration keeps its bare reference, so no saved selection changes.
This entry reserves the method without claiming a shipped version. Implementors
allocate the next minor against main; clients detect support by the presence of
`defaults`, and an older daemon rejects the method with `-32601`.

Additive, presence-detected within the current protocol (no method-catalog change
or version bump; [intent#5830](https://github.com/intent-hq/intent/issues/5830)):
**Assistant prompt versions** (§5.5) — `AgentLite.metadata.chiefPromptVersion?`
exposes the caller-supplied, persisted positive `u32` marker for creation-time
Assistant instructions. Missing or invalid legacy markers are omitted, not inferred
from `createdAt`. Clients against older daemons decline empty-session reuse when
the field is absent; existing conversations and deep links remain accessible.

Version 10.8 is an **additive** minor bump over 10.7 — **a GitLab account is an identity** (§5.48, §5.27; the intentd identity PRs layered on the 10.5 forge-auth engine, [intent-hq/intentd#2024](https://github.com/intent-hq/intentd/pull/2024)).
Principals become **provider-neutral**: every wire projection of a principal (`principal.me`, `principal.list` rows, `workspace.members.list` Member rows) gains the optional **`identity: { provider: "github" | "gitlab", host, externalUserId }`** triple, omitted while unlinked; `githubUserId` is kept and still populated for GitHub identities, and existing rows are backfilled as `{ github, github.com, String(githubUserId) }` with zero principal loss.
The primary principal links the forge chosen by the new **`identity.provider`** setting (`"github"` | `"gitlab"` | `null`, §5.12); an explicit change re-keys it and publishes the new global event **`principal:identity-changed`** (§6.5).
`workspace.invite.create` gains **`pinProvider?` / `pinHost?`** (defaulting to the host's own identity forge) so `pinLogin` pins a triple — `WorkspaceInvite.pinIdentity?` beside the kept `pinGithubUserId` — and a GitHub user can no longer redeem an invite pinned to a same-named GitLab login; inviting requires *a* linked forge identity (the `github-identity-required` code is kept, raised only when none is linked).
The guest half of the invite identity proof is generalized as two new router methods **`sourceControl.identityProof.create { provider, host?, nonce, hostLabel }` → `{ proofId, login, provider, host, externalUserId, avatarUrl, gistId? }`** (`externalUserId` and `avatarUrl` always present, both `string | null`) and **`sourceControl.identityProof.delete { provider, host?, proofId }`** — GitHub keeps the secret gist, GitLab publishes a public personal snippet — with `github.identityProof.create` / `delete` kept as byte-identical aliases;
`invite.prove` gains **`provider?` / `host?` / `proofId?`** (`proofId` aliases `gistId`, exactly one required), the host verifying a GitLab snippet anonymously or, when the instance refuses anonymous reads, through its own connection to the same host, else the new typed refusal **`-32603 { code: "identity-unverifiable", host }`** (`cannot verify identity on <host>`);
the guest-side GitLab proof methods refuse with their own `gitlab-not-connected` / `gitlab-scope-missing` / `gitlab-unreachable` codes beside the kept `github-*` ones.
Owner-self-join and pins compare triples.
`invite.inspect` and `invite.challenge` additionally return **`pinIdentity: { provider, host, externalUserId } | null`** after validating the open invite and secret, without a forge call for the pin (`invite.challenge` then runs only the owner-forge check, which refuses with `github-identity-required` or `github-unreachable` while no owner forge is connected): legacy GitHub pins project to the triple, `null` means unpinned, and omission identifies an older host.
Guests select the matching connected account for a pin or, on a local daemon with the 10.8 identity seam, the chosen `principal.me` identity for an explicit null (older-host/sidecar fallbacks are documented in §5.48); malformed metadata is refused and the host retains its final pin enforcement ([intent-hq/intent#5817](https://github.com/intent-hq/intent/issues/5817)).
Router catalog 330 → 336 (`principal.list`, `workspace.members.add`, `github.identityProof.*` and `sourceControl.identityProof.*` are the additions the catalog gains on this line's pin; 10.7 below left the 10.5 counts standing, so these deltas are 10.8's), fast path 53 → 57 (`invite.inspect` / `accept` / `challenge` / `prove`) — **395** dispatchable names while `invite.redeem` is still listed: it is retired from intentd and leaves the docs catalog once the pin advances past its removal, making the counts **394 / 336 / 56**.
Every pre-10.8 shape is unchanged.

Version 10.7 is an **additive** minor bump over 10.5 (version 10.6 was never cut: the identity line first drafted under that number landed after this bump and ships as 10.8 above) — the **image dimension sidecar** (§5.5 `agent.getConversation`, §7.1 "Text-block `media` on live deltas"): two optional, presence-detected content-block fields let clients reserve a correctly sized box for an inline chat image before its bytes arrive, so the transcript's scroll position no longer jumps on load. A `text` block gains **`media?: { [src]: { width, height } }`** — one entry per Markdown image reference in the block whose source could be probed, keyed by the image `src` **exactly as written** in the Markdown and valued by the intrinsic pixel dimensions read from the image header (probed sources: `workspace-asset://…`, `intent://local/[<wsId>/]file/…`, bare workspace-relative paths; `http(s)://` and `data:` are never probed), **omitted** when nothing resolved. An `image` block gains **`width?` / `height?`** — the intrinsic dimensions of the original, stamped when the block is persisted and kept by the slim projection beside `dataIsThumbnail` (they always describe the original, never the thumbnail). Live `chat.subscribe` text chunk deltas carry a `media` map holding **only the entries that chunk resolved** — the client unions them into the in-flight block — and the persisted block's `media` is that union, so the §7.1 snapshot+delta invariant holds unchanged. Everything is computed on the **write** path and stored (no read-time probe, no backfill): rows persisted before 10.7 carry neither field and render exactly as before, message text is never rewritten, and older clients read the new keys as unknown fields. No method-catalog change — the 10.5 counts stand.

Also within 10.7 (additive optional param plus an additive always-present response field on existing methods; no method-catalog change, so no version bump — the `agent.list` `scope` / `scopeCounts` precedent within 10.3 below; motivated by the [cloudlands-fe#2794 review thread](https://github.com/intent-hq/cloudlands-fe/pull/2794#discussion_r4068682669)): **`github.cancelAuth` can be scoped to a flow** (§5.27 "Auth & identity"). `github.connect` additionally carries **`flowId`** — an opaque string identifying the *flow*, not the caller: unique per started flow within the daemon process, and since the daemon holds a single flow, a connect that adopts the resident live flow shares it and returns the SAME `flowId` (never a device code, never sensitive) — and `github.cancelAuth` accepts the optional **`flowId?`**: when present, the pending flow is aborted only if its id matches, else `{ ok: true, cancelled: false }` with nothing else touched (the pending flow keeps polling and `github.authStatus` still reports it), so a caller can no longer abort a *newer* flow it did not start; an omitted `flowId` is the legacy unscoped call, kept for compatibility byte-for-byte, and a non-string `flowId` is `-32602`. Clients SHOULD pass the `flowId` they received — the guarantee holds among clients that do, replacing the per-call-site client guard (the `signInGeneration` counter #2794 landed). Older clients never send `flowId` and read the new key as an unknown field; a client against an older daemon sees no `flowId` on connect and sends the unscoped cancel. `github.authStatus.deviceFlow`, `github.revoke` and the `sourceControl.*` rows are unchanged.

Also within 10.7 (additive always-present response field on an existing method; no method-catalog change, so no version bump — the `scopeCounts` precedent within 10.3 below): **`agent.list` `delegatedCounts`** (§5.5) — EVERY response variant additionally carries `delegatedCounts: { running, byParent: { [parentAgentId]: { total, running } } }`, the workspace's non-retired delegated sessions counted per direct parent (one grouped aggregate next to `scopeCounts`, O(delegated rows), no row hydrated; `Σ byParent[*].total === scopeCounts.delegated`; `running` = persisted status `pending` / `active` / legacy `Processing`; `{ running: 0, byParent: {} }` when none — a shape the next entry extends with the always-present `orphaned` sub-field, so the current 10.7 no-delegates response is `{ running: 0, byParent: {}, orphaned: { total: 0, running: 0 } }`), so clients render each top-level agent's collapsed delegated group from the counts alone and pull one parent's children only on expand; the collapsed delegated bin's running count renders from `delegatedCounts.running` only as the whole-bin fallback when `orphaned` is absent (next entry). Older clients read the new key as an unknown field; a client against an older daemon keeps deriving the groups from loaded rows.

Also within 10.7 (additive always-present sub-field on an existing response field plus an additive optional param on an existing method; no method-catalog change, so no version bump — the `delegatedCounts` entry above and the `scope` / `parentAgentId` precedent within 10.3 below): **`agent.list` `delegatedCounts.orphaned` and `orphanedOnly`** (§5.5) — `delegatedCounts` additionally carries `orphaned: { total, running }`, the workspace's **orphaned** delegated sessions (a non-retired parented row whose parent is not a non-retired session of the same workspace — deleted, retired, or absent; a child of a live background parent or of an orphan is not an orphan; same `running` rule; `{ total: 0, running: 0 }` when none; `orphaned.total ≤ scopeCounts.delegated`; same grouped statement, no row hydrated), and `orphanedOnly?: true` narrows a `scope: "delegated"` read to exactly those rows (`-32602` with any other scope or together with `parentAgentId`; omitted, the whole-bin read is byte-for-byte unchanged), so a client renders the workspace-level delegated bin from the orphan counts alone — hidden when none — and lists its rows on expand, while every delegated row with a live parent stays reachable through that parent's group. Presence-detected: older clients read `orphaned` as an unknown field and never send `orphanedOnly`; an older daemon omits `orphaned` and ignores `orphanedOnly`, so a client gates on `orphaned` presence and keeps the whole-bin behaviour otherwise.

Also within 10.7 (additive presence-detected field on an existing shape plus a behavior change; no method-catalog change, so no version bump — [intent-hq/intent#5654](https://github.com/intent-hq/intent/issues/5654)): **`isInMergeQueue` on `PullRequestInfo`, and the pool-path `pr_queued`** (§5.1 "PR-field ownership", step 4, "Git-root PR fold"). `PullRequestInfo` — the `activePullRequest` scalar, the `pullRequests[]` entries and the `workspace_git_root.pull_requests` records — gains **`isInMergeQueue?: boolean`**: present as `true` exactly when a signal-bearing read (the `github.pulls.get` fold of §5.27, riding the shared PR cache) reported the PR in the host's merge queue, **omitted** (never `null` / `false`) otherwise. Because GitHub's REST `mergeable_state` reads `"clean"` for a queued PR, the REST-only refreshes (branch sweep, git-root sweep, `pr.refresh`, stale-pool heal) preserve a persisted `true` while the PR stays open, non-draft and on the same known `headSha`, and drop it when it leaves open, the head moves or is unknown, or a signal-bearing read lands without it. The §5.1 step-4 **pool path** (linked / pooled / git-root open PR, no ACTIVE monitor) now yields `pr_queued` when the entry carries `isInMergeQueue: true` (still also on a host-reported `mergeable_state == "queued"`, never for drafts), so the sidebar reads Queued from the persisted pool as the monitor path already did; the same-url canonicalization key gains the field (merge-queued readiness rank 5 covers it; the raw `isInMergeQueue` value compares before `mergeableState`) and it moves with the coherent snapshot. `pr:*` event payloads and the read surfaces carry the field wherever the entry does. Older daemons omit it and never read `pr_queued` off the pool; clients detect the field by **presence**.

Also within 10.7 (behavior change plus an additive error code on an existing method; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#2057](https://github.com/intent-hq/intentd/pull/2057)): **invite links are tunnel-only** (§5.48 "Invite links — `workspace.invite.create`", §9). `workspace.invite.create` (and the `url` rebuilt on `workspace.invite.list` rows) now requires the Tailcat tunnel to be running and embeds only the tunnel address: the link is `intent://invite?v=1&port=<p>&fp=<sha256>&inviteId=<id>&secret=<s>&tc=<addr>` — `tc` mandatory, the `host` parameter **omitted entirely** (the payload version stays `1`; an absent `host` is an empty direct-candidate list to the existing parsers) — so an invite never discloses the daemon's interface / bind IPs. The result's `hosts` is always `[]` and `tcAddress` always set (keys unchanged). A listener without a running tunnel is the new typed refusal **`-32603 { code: "tunnel-down" }`**, raised before any invite row is stored; `listener-down` (no TCP listener) is unchanged. `intent://pair`, `pairing.getInfo` and `pairing_hosts` are byte-identical to before. Links minted earlier keep working until they expire; a client against an older daemon never sees `tunnel-down`.

Also within 10.7 (additive error discriminator on existing methods; no method-catalog or wire-shape change, so no version bump — [intent-hq/intent#5627](https://github.com/intent-hq/intent/issues/5627)): **forge rate limits are typed** (§9 `-32603`, §5.27, §5.48 "Errors"). The daemon's `RateLimited` source-control error — every cause the source-control classifier already maps there: a forge REST 403/429 with an exhausted primary quota, a secondary-limit (abuse / backoff) 403, or a GraphQL HTTP-200 `RATE_LIMIT` envelope — keeps its `-32603` code and human message (`source control rate limited: <detail>`) and now attaches `error.data = { code: "rate-limited" }`. It applies to every method that already surfaced the error untyped: `github.getUser` / `sourceControl.getUser`, the guest-side identity-proof methods `github.identityProof.create` / `.delete` and `sourceControl.identityProof.create` / `.delete`, and the PR reads. The code names a forge rate limit on a present, valid credential, so the remedy is to wait for the limit to lift and retry after a backoff — a client must not fold it into `github-not-connected` / `source-control-unauthorized` or prompt a reconnect (the invite join flow previously did, reporting "not signed in"). Older daemons send the same failure with no `data`; clients presence-check `data.code` per the convention below.

Also within 10.7 (additive presence-detected response field plus a new settings key; no method-catalog change, so no version bump — [intent-hq/intent#5610](https://github.com/intent-hq/intent/issues/5610)): **one shared daemon PR cache, and `isInMergeQueue` on `GithubPullRequest`** (§5.27 `github.pulls.get` / `GithubPullRequest`, §5.7 `ws.pr.snapshot`, §5.42 "Per-poll forge cost", §5.12 "PR cache"). The daemon keeps a single in-memory PR cache — keyed by `(owner, repo, number)`, an entry being the PR's last full read — that the §5.42 monitor loop, `github.pulls.get` and `ws.pr.snapshot` all read from and write to: the two on-demand reads are answered from the cache with no forge call while the entry is younger than the new **`prCache.maxAgeSeconds`** setting (number, default `60`, minimum `10`, maximum `600`, TOML-backed under `[prCache]`, read live and clamped like the `prMonitor.*` keys), otherwise refreshed with one folded read and cached; the monitor's poll refreshes the same entry. `GithubPullRequest` gains **`isInMergeQueue?: boolean`** — `true` / `false` exactly when the host reported the merge-queue state (GitHub GraphQL `isInMergeQueue`), the key **omitted** (never `null`) when unknown (REST-only fallback, older GHES) — because a merge-queued PR reads `mergeableState: "clean"` on both REST and GraphQL, so the hover card's Queued badge keys on this field (the same wire word the §5.42 `MergeRequirements.isInMergeQueue` checklist key already uses). Result shapes are otherwise unchanged. Older daemons omit the field and serve every read from the forge; clients detect the field by **presence**.

Version 10.5 is an **additive** minor bump over 10.4: it adds the **`sourceControl.*` provider-generic forge auth surface** (§5.27 "Provider-generic auth — `sourceControl.*`") — five router methods, `sourceControl.authStatus` / `connect` / `cancelAuth` / `revoke` / `getUser`, taking `{ provider: "github" | "gitlab", host?, method?: "device" | "pat", token? }` — and the `sourceControl:auth-changed { provider, host, status }` event (§6.5). The existing `github.authStatus` / `connect` / `cancelAuth` / `revoke` / `getUser` methods become **aliases** of the generic methods with `provider: "github"` pinned; their params, result shapes and `github:auth-changed` payload are unchanged byte-for-byte (golden-tested). `sourceControl.authStatus` is the `github.authStatus` shape plus the additive `provider`, `host`, `method`, `user?` and `deviceGrantSupported` fields; two stable typed errors (`error.data.code` = `device-grant-unsupported` / `source-control-unauthorized`) key the FE's PAT fallback. New settings keys: `sourceControl.gitlab.host`, `sourceControl.gitlab.oauthClientId`, `sourceControl.gitlab.apiBaseUrl`, and the sensitive `sourceControl.gitlab.token` secret account (§5.12). Older clients keep calling `github.*` unchanged; a client that needs GitLab capability-checks `protocolVersion >= 10.5`.

Version 10.4 is an **additive** minor bump over 10.3 carrying two independent additions ([intent-hq/intentd#2022](https://github.com/intent-hq/intentd/pull/2022) and [intent-hq/intentd#2026](https://github.com/intent-hq/intentd/pull/2026)).

The first is the **`/tunnel` `CREDIT` frame and per-stream credit window** (§1.4) — `/tunnel` binary mux only: a new client→daemon opcode plus daemon-side flow control on an endpoint outside the JSON-RPC method catalog; `OPEN_OK` is unchanged ([intent-hq/intent#5482](https://github.com/intent-hq/intent/issues/5482)).
Daemon→client `DATA` is now credit-bounded per stream: every stream starts with a fixed **1 MiB** window at `OPEN_OK` (no client action, `OPEN_OK` unchanged), each daemon→client `DATA` payload consumes its length, and the new **`CREDIT` opcode `0x07`** — `[0x07][streamId u32 BE][credit u32 BE]`, client → daemon only, payload exactly 4 bytes, `credit` non-zero (`1002` otherwise), grants saturating at `u32::MAX`, unknown stream ids ignored — replenishes it with the bytes the client has flushed to its local socket.
A stream at zero credit pauses only its own loopback read (its inbound direction, sibling streams and the heartbeat keep flowing; the peer's `EOF` is observed only once credit returns — a peer half-close seen while the window is empty is remembered, not treated as waiting output, and forwarded by the first credited read), and a stream starved of credit for the idle timeout **while loopback output is waiting** is closed with the final `CLOSE` (a zero-credit stream with nothing waiting is not).
The guarantee is scoped to a credit-aware client that keeps reading the WebSocket: the fixed, un-negotiated window means a peer that stops reading the WebSocket entirely can still block the connection write before its window is spent.
Compatibility: a client sends `CREDIT` **only when the daemon's `client.hello` `protocolVersion` is ≥ 10.4** (numeric major.minor comparison) and behaves exactly as a pre-credit client otherwise; pre-credit clients keep working unchanged for the first 1 MiB per stream and then stall only that stream, and a pre-10.4 daemon closes the connection with `1002` on receiving `CREDIT` (unknown opcode), which the version gate prevents.
The other six opcodes and the stream lifecycle are unchanged.

The second is **agent memory attribution** (§5.5, §5.7) — the daemon-global `agent.memoryUsage` router method (no `workspaceId`; `{ sampledAt, totalBytes, agents: [{ agentId, agentName, workspaceId, provider, model?, rootPid, processCount, memoryBytes, processes: [{ pid, parentPid, name, cmdline, memoryBytes }] }] }`, rows sorted by `memoryBytes` descending — one row per spawned agent the descendant-tree sampler bucketed, with the per-process rows behind the bucket, so a client can name WHICH agent holds the memory that `system.status`'s `childMemoryBytes` only totals; exactly `{ sampledAt: null, totalBytes: null, agents: [] }` before the first sample lands or when no tree probe is installed) and two **always-present** `system.status` result fields from the same sweep — `agentMemoryBytes` (the agent-attributed share of `childMemoryBytes`: the sum of the per-agent buckets; descendants under no registered agent root count only in the aggregate, so it never exceeds `childMemoryBytes`) and `agentProcessCount` (the number of buckets — spawned agents with a live root pid in the sweep) — both `null`, never `0`, until the first sample lands, following the v6.13 child-tree convention. Owner-only on the transport allowlist (daemon-wide read, no membership filter), like `system.status`. Method catalog grows by one router method — 325 router methods, 53 fast-path, 380 total.

Also within 10.4 (additive; no version bump — the multiplayer join surface of §5.48): the `/invite` join was reworked from the host-run GitHub device flow into the **gist identity proof** — `invite.inspect` / `invite.accept` ([intent-hq/intentd#1963](https://github.com/intent-hq/intentd/pull/1963)), `invite.challenge` / `invite.prove` ([#1967](https://github.com/intent-hq/intentd/pull/1967)) replace `invite.redeem` (removed by [#1969](https://github.com/intent-hq/intentd/pull/1969)) as the only methods served on `/invite`, with the guest-side `github.identityProof.create` / `github.identityProof.delete` router methods (§5.27, [#1965](https://github.com/intent-hq/intentd/pull/1965)); unpinned invites became reusable ([#1988](https://github.com/intent-hq/intentd/pull/1988)); and the owner gained `principal.list` ([#2023](https://github.com/intent-hq/intentd/pull/2023)) and `workspace.members.add` ([#2025](https://github.com/intent-hq/intentd/pull/2025)). The collaborator allowlist lost `agent.create` / `agent.delegate` / `agent.wakeOrCreate` ([#1998](https://github.com/intent-hq/intentd/pull/1998)) and gained the projected `system.status` (§5.48). Method catalog at the intentd tip these docs describe: 329 router methods, 56 fast-path, 387 total.

Version 10.3 adds the optional `system.requestUpdate.targetVersion` parameter and the `system.status.exactUpdateSupported` and `targetUpdate` fields. Clients must capability-check before sending a target; older daemons ignore unknown params. Fixed-release updates install asynchronously, report failures through status, and restart through the sitter without a channel check.

Also within 10.3 (additive optional params plus an additive always-present response field on an existing method; no method-catalog change, so no version bump — the `hook.list` `includeRetired` precedent within 10.2 above; [intent-hq/intent#5383](https://github.com/intent-hq/intent/issues/5383)): the **`agent.list` row scope** (§5.5) — `scope?: "all" | "topLevel" | "delegated" | "background"` selects ONE bin of the workspace's non-retired sessions (absent / `null` / `"all"` is the previous read byte-for-byte; the three bins are an SQL-side partition of the default read's rows, and retired sessions stay their own `retiredOnly` bin), `parentAgentId?` narrows a `delegated` read to one parent's direct sub-agents, and EVERY response variant additionally carries `scopeCounts: { topLevel, delegated, background }` (workspace-wide non-retired counts, one grouped aggregate next to `retiredCount`) so clients render collapsed bins from the counts alone and fetch a bin's rows only on expand. Unlike the lenient retired flags, `scope` is strict — an unknown or non-string value, a bin scope combined with either retired flag, a non-canonical `parentAgentId`, or `parentAgentId` without `scope: "delegated"` are each `-32602`. The §6.9 agent collection channel takes no list params and stays unscoped. Older clients never send `scope` and read the new key as an unknown field.



Version 2.1 was an **additive** minor bump over 2.0: it added the `pr.capabilities` router method and the provider capability gating described in §5.7.

Version 2.2 is an **additive** minor bump over 2.1: it adds the `system.importLegacy` fast-path method (UDS-only — see the §5 fast-path catalog).

Version 2.3 is an **additive** minor bump over 2.2: it adds the `system.capabilities` **router** method (available on both UDS and WSS — unlike the UDS-only `system.*` fast-path controls; see the §5 fast-path notes).

Version 2.4 is an **additive** minor bump over 2.3: it adds the `github.repoConfig.get` router method (§5.27) — a remote repository's `.intent/config.json` fetched via the GitHub contents API without a clone.

Version 2.5 is an **additive** minor bump over 2.4: it adds the `system.gitCredential` fast-path method (UDS-only — see the §5 fast-path catalog), the daemon-backed git-credential endpoint consumed by the `intentd git-credential` helper (monorepo#884), and the `unsloth.status` / `unsloth.stop` router methods (§5.37) — observability and control for the daemon-managed singleton Unsloth server (monorepo#878 follow-up).

Version 2.6 is an **additive** minor bump over 2.5: it adds the `providers.catalog` router method (§5.38) — the static provider registry served over the wire (monorepo#928), so clients no longer need a local copy of the provider config.

Version 2.7 is an **additive** minor bump over 2.6: it adds the `workspace.getAutoCommit` / `workspace.setAutoCommit` router methods (§5.1) — the persisted per-workspace auto-commit override resolved against the global `git.autoCommit` setting.

Version 2.8 is an **additive** minor bump over 2.7: it adds the `agent.dismissQuestions` router method and the derived **question hold** on automatic deliveries (§5.5, question hold; intentd#751) — held sends surface the additive `heldForQuestions: true` result field and queue entries surface the additive `interruptPriority?: true` wire field.

Version 2.9 is an **additive** minor bump over 2.8: it adds the `stats.getRateHistory` router method (§5.39) — the global per-minute token-rate history behind the HUD TOK/MIN chart — and the optional `parentAgentId` field on `agentSummary.agents[]` entries (§5.1 `WorkspaceAgentInfo`) — the delegation parent already surfaced as `metadata.createdByAgentId` on full agent loads — so clients can rebuild the delegation tree from the summary alone.

Version 2.10 is an **additive** minor bump over 2.9: it adds the background-hook management router methods `hook.list` / `hook.cancel` / `hook.runNow` (§5.40) and the `hook:*` event family (§6.5) — hook **scheduling** deliberately stays MCP-only (`ws.hook.schedule`, per the §6.8 principle: hooks are agent-authored background work; the FE reads, triggers, and cancels but never authors).
No existing method changed shape in any of the 2.x bumps.

Version 3.0 is a **breaking** major bump over 2.10: it **removes** the `pr.waitForChanges` router method (§5.7) — superseded by background hooks (§5.40), which watch PR conditions without holding a request open — and additively extends the Hook shape with `lastState?` plus the run-to-run `state` carry-over contract (§5.40).

Version 3.1 is an **additive** minor bump over 3.0: it adds the hook TTL (§5.40) — the optional `ttlMs` schedule param (clamped to the 60-minute cap), the `expiresAt` field on the Hook shape, the new terminal `expired` state, and the `hook:expired` event in the `hook:*` family (§6.5); on expiry the owner is woken (`reason: "expired"`) so it can consciously reschedule.

Within 3.1 (additive response fields, presence-detected per the convention below): idle-visibility for hook-owning agents — `waitingOnHooks?: [{ hookId, name, nextRunAt?, expiresAt? }]` (active = `scheduled`/`running` hooks; light metadata only, omitted when empty) on the `agent:idle` event payload (§6.5), the `AgentLite` projection served by `agent.list`/`agent.get` (§5.5), and `agent.diagnostics` agent rows (also §5.5) — so a parent or client can tell a hook-waiting idle agent from a stalled one; completion-watch and `after_all` **settlement additionally defers** on such an idle (the hook-waiting deferral, §Completion-watch persistence): an `agent:idle` while the child still owns active hooks is not its completion — watches stay armed and groups stay open until the child settles for real (bounded by the hook TTL), while `agent:failed` / `agent:deleted` and the attention/report immediate wakes are never deferred.

Version 4.0 is a **breaking** major bump over 3.1: it changes the `terminal.list` response shape (§5.9/§5.13; monorepo#1334) — the bare terminals array is retired in favor of the `{ terminals: [{ id, name, cwd, isExecutingCommand }], daemonBootId }` envelope, where `daemonBootId` is the daemon's per-boot identifier (UUID v4, minted once per daemon process; never persisted): stable within one daemon lifetime and fresh after a restart, so equal `daemonBootId` values across responses prove the same daemon lifetime — which makes an **empty `terminals` list authoritative** for that lifetime (the terminals are really gone, as opposed to a restarted daemon that lost its PTYs).
No method-catalog change.
The agent-facing MCP `ws.terminal.list` binding unwraps the envelope internally, so the agent-visible contract stays the bare terminals array (§6.8).

Version 4.1 is an **additive** minor bump over 4.0: it adds the `agent.listActive` router method (§5.5, monorepo#1395) — the daemon-global mid-turn agent list served from the runtime manager's in-memory busy set (no persisted-session scan).

Within 4.1 (no wire change): the `agent.list`/`agent.get` store reads behind the `AgentLite` projection skip the `system_prompt` column entirely, and concurrent disk-usage walks are globally serialized (max 1 at a time) — both internal perf changes (intentd#881).

Version 4.2 is an **additive** minor bump over 4.1: it adds the `workspace.diskUsage` router method (§5.1, monorepo#1396) — the on-demand poll for a workspace's cached disk footprint — and **stops populating** `Workspace.diskUsage` on `workspace.list` / `workspace.get` rows (and the workspace-subscription emit path).
The field was optional (`skip_serializing_if`), so existing row decoders remain valid — it is simply never present anymore; clients that need the footprint call `workspace.diskUsage` instead.

Within 4.2 (behavior only, no wire change): `workspace.archive` gracefully interrupts the workspace's in-flight agent turns and cancels its ACTIVE background hooks, queued messages and wakes park while the workspace stays archived (drained again after `workspace.unarchive`), and `workspace.delete` eagerly aborts live hook scheduler tasks before the store cascade — [intent-hq/intentd#896](https://github.com/intent-hq/intentd/pull/896); see the §5.1 archive active-work teardown / delete cascade blocks and §5.40.

Version 4.3 is an **additive** minor bump over 4.2: it adds the `voice.transcribe` router method (§5.41) — daemon-owned speech-to-text behind a pluggable provider seam (ElevenLabs Scribe / OpenAI), with the provider API keys resolved from the daemon's file-backed secret store via the `voice.*` settings paths (§5.12) so they never reach clients.

Within 4.3 (no method-catalog or wire-shape change — the notice rides the existing opaque `messageMetadata` per-message payload and the v2.8 `interruptPriority?` queue flag): `agent.dismissQuestions` now **notifies the model** of the dismissal (intentd#892; §5.5 "Question hold", §7) — after the marker persist and hold release, a system-origin notice ("User dismissed your N questions without answering. Do not re-ask; continue with your best judgment.", count-aware wording) is delivered to the agent, carrying `messageMetadata { type: "questions_dismissed", source: "system", dismissedQuestionsMessageId }`, visible on the queued entry while undelivered (`agent.getQueue`) and persisted on the delivered user row; idle agents get it as an immediate turn, busy/still-held agents get it promoted to the queue head with `interruptPriority: true`; idempotent (no duplicate notice on re-dismiss) and fail-soft (a notice delivery error never fails the RPC).
This supersedes the pre-#892 "the model is NOT notified" contract documented since v2.8.

Also within 4.3 (behavior only, no wire change; [monorepo#1468](https://github.com/intent-hq/monorepo/issues/1468)): the **agent-waiting deferral** — an `agent:idle` for a child that itself holds live outgoing completion watches on other, unsettled agents is not its completion; completion-watch delivery and `after_all` settlement records defer exactly like the hook-waiting case (§Completion-watch persistence), with a 2-cycle deadlock guard and without deferring the child's own `after_all` group seal.

Version 4.4 is an **additive**-style minor bump over 4.3: the `voice.transcribe` **no-API-key** failure (§5.41) now carries structured `error.data` — `{ "code": "voice-no-api-key", "detail": "<descriptive message>" }` — instead of the former plain string (monorepo#1448; intentd#902), following the `{ code, detail }` data-code precedent (`CloneFailed`, monorepo#826; `base-ref-unresolvable`, monorepo#761).
The envelope is otherwise unchanged (`-32603`, `"Internal error"`), and `data.detail` is **byte-identical** to the pre-4.4 plain-string `data`, so clients that sniffed the message keep working; every other `voice.transcribe` failure is untouched (provider HTTP failures keep plain-string `data`, the `-32602` caller errors are unchanged).

Version 4.5 is an **additive** minor bump over 4.4: it adds the `agent.markSeen` router method (§5.5) — the per-conversation **seen marker**: persists `lastSeenMessageId` (the id of the newest transcript message the user has seen) in the agent session metadata (survives daemon restarts), advances **monotonically** (naming a message older than the current marker is a no-op returning the current marker), emits `agent:updated` with `{ agentId, lastSeenMessageId }` (§6.5), and serves the marker as `metadata.lastSeenMessageId?` on the `AgentLite` projection (`agent.list` / `agent.get`) and `agent.getSession` (presence-detected additive response field, omitted when nothing was marked seen).

Within 4.5 (additive metadata/event-payload fields, presence-detected per the convention below; [intent-hq/intentd#919](https://github.com/intent-hq/intentd/pull/919)): the **interruption-reason contract** (§7.2) — every interrupted turn's persisted marker row and interrupt terminal `agent:stream:end` carry the machine-readable `interruptReason` (`user_stop` / `preempted_by_message` / `daemon_shutdown` / `agent_stopped`), `interruptedBy` (`{ kind: "user" }` or `{ kind: "agent", agentId, name? }`) rides along only on `preempted_by_message`, and every interruption that found a registered live-turn slot now **always persists** the interrupted assistant marker row (empty `contentBlocks` included) so the interrupt `agent:stream:end` reliably carries `messageId` — superseding the STAB-114 zero-output no-op flush; the monorepo#1014 zero-output combined delivery is preserved by excluding the still-empty marker row from the turn-progress check.

Version 5.0 is a **breaking** major bump over 4.5: it **removes** 11 caller-less `pr.*` router methods (§5.7) — `pr.capabilities`, `pr.createReview`, `pr.getReviews`, `pr.listCheckRuns`, `pr.listComments`, `pr.listReviewComments`, `pr.merge`, `pr.postComment`, `pr.replyToReviewComment`, `pr.resolveThread`, and `pr.updateBranch` — left dead after agent GitHub workflows moved to the `gh` CLI and the `ws.pr.*` MCP surface shrank to snapshot-only ([intent-hq/intentd#918](https://github.com/intent-hq/intentd/pull/918)).
`pr.status` and `pr.refresh` survive unchanged, and the explicit-addressing `github.*` surface (§5.27) and the MCP `ws.pr.snapshot` binding (§5.7) are untouched.
Calling a removed method now returns `-32601` (Method not found).
Follows the v3.0 `pr.waitForChanges` precedent — a caller-less method is deleted outright with a major bump rather than deprecated in place ([intent-hq/intentd#921](https://github.com/intent-hq/intentd/pull/921); monorepo#1506).

Version 5.1 is an **additive** minor bump over 5.0: it adds the optional `workspaceId?` param on `voice.transcribe` (§5.41) — when present, the daemon injects the workspace's auto-derived vocabulary into the transcription bias, merged as user `voice.vocabulary` → workspace auto-terms → request `context.keyterms` under the existing dedup/cap rules (case-insensitive dedup, first spelling wins, ≤ 100 terms total, ≤ 50 chars each); an absent or stale `workspaceId` is tolerated (never an error), a non-string value is `-32602` — plus the `voice.getWorkspaceVocabulary` router method (§5.41), serving the derived terms for client-side (OS-engine) transcription and Settings previews, and the `voice.workspaceVocabulary.maxTerms` settings-catalog entry (§5.12; number, default 50, min 0, max 100, TOML-backed under `[voice]`; `0` disables derivation and injection).

Within 5.1 (behavior only, no method-catalog or wire-shape change — `name` remains a required string; only the schedule-time validation cap changed): the `ws.hook.schedule` hook-name cap is raised from 19 to 50 characters, and the name is reframed as a short human-readable, user-facing description of what the hook is waiting for (§5.40; [intent-hq/intentd#929](https://github.com/intent-hq/intentd/pull/929)).

Within 5.1 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#932](https://github.com/intent-hq/intentd/pull/932)): the script **was-running marker** (§5.8) — `ScriptRuntimeState` gains the optional `previouslyRunning: true` field (omitted when false), served by `script.status`, the runtime part of `script.list` entries, and `script:state` events (§6.5), marking a **service-mode** script that was running when the daemon last stopped so clients can re-render its tab as idle after a restart.
The marker is persisted on the script row (workspace-scoped), set on a service script's successful start/restart, cleared on user stop / natural exit / `script.remove` (and reset by a `script.create` upsert), and survives repeated daemon restarts until the script is started or explicitly stopped; `script.stop` on a non-running marked script is the **dismiss** affordance — it clears the marker (best-effort row write, like every other marker transition), emits a `script:state` snapshot, and returns ok instead of erroring.

Version 5.2 is an **additive** minor bump over 5.1: it adds the first-class **`reasoningEffort` session field** (§5.5) — the reasoning-effort level requested for an agent session (e.g. `low` / `medium` / `high` / `xhigh`), stored **as-is** (providers own the vocabulary; the daemon never normalizes it) and applied on the next prompt send.
Accepted as an optional `reasoningEffort?` param on `agent.create` (empty/whitespace-only collapses to unset; a non-empty level is validated against the resolved model's cached `effortLevels` under the §5.11 "Delegation reasoning-effort resolution" contract — `-32602` naming the valid values, before any side effect, and pass-through when there is no cached evidence), patchable via the `agent.update` `changes` whitelist (`reasoningEffort` — JSON `null` or an empty string clears it; no validation at the patch seam), and served as `reasoningEffort?` on both the `AgentSession` (`agent.getSession`) and `AgentLite` (`agent.list` / `agent.get` / `agent.create` / `agent.update` results) projections — presence-detected additive response field, **omitted when unset** (absent, never `null`).
Legacy codex sessions whose stored model id embedded the effort as a compound `{base}/{effort}` suffix (the pre-5.2 codex effort-variant catalog rows) are normalized by a one-time store migration: the id splits into the base model plus `reasoningEffort`, guarded on a known codex effort suffix AND codex evidence (provider column, `codex:` compound prefix, or a known effort-variant base model) so slash-bearing non-codex ids (e.g. HuggingFace-style unsloth ids) are untouched.
The codex spawn path applies the session field as the `-c model_reasoning_effort=…` config override (an effort still embedded in a compound model id wins over the session field; the `CODEX_REASONING_EFFORT` env seam remains the last-resort fallback).
No method-catalog change.

Within 5.2 (behavior only, no method-catalog or wire-shape change — the wire `hook.cancel` params/result are untouched; [intent-hq/intentd#953](https://github.com/intent-hq/intentd/pull/953), monorepo#1563): **hook cancel is ownership-scoped on the MCP side** (§5.40) — hooks are agent-owned, so `ws.hook.cancel` now only cancels the calling agent's own hooks (a non-owner cancel fails with a tool error naming the owner, leaving the hook active and emitting no `hook:cancelled`; the binding requires an agent caller context, mirroring `ws.hook.schedule`), while the caller-less wire/FE path still cancels any hook in the workspace and wakes its owner with the cancellation notice; an owner's own cancel still delivers no self-wake.

Version 6.0 is a **breaking** major bump over 5.2: it **removes** the `event.recentFiles` and `event.directoryChanges` router methods (§5.10) — superseded end-to-end by the hybrid `file:*` event persistence introduced in the same change ([intent-hq/intentd#951](https://github.com/intent-hq/intentd/pull/951)).
Calling either removed method now returns `-32601` (Method not found).
Follows the v3.0 `pr.waitForChanges` and v5.0 `pr.*` removal precedents — a superseded method is deleted outright with a major bump rather than deprecated in place ([intent-hq/intentd#967](https://github.com/intent-hq/intentd/pull/967)).

Within 6.0 (additive content-block kind and response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#973](https://github.com/intent-hq/intentd/pull/973)): **streamed reasoning** — ACP `agent_thought_chunk` updates now materialize as `thinking` content blocks (`{ type: "thinking", id, text }`) interleaved in stream order on the persisted assistant message and streamed live with `blockType: "thinking"` on `chat:stream:delta` / the §7.1 block deltas under the same stable `{messageId}:{blockIndex}` ids (§7.1); the server-derived live previews (`lastAgentResponse` / `digest`) deliberately **exclude** reasoning text; and `TokenUsageTotals` (§5.23) gains the optional `thoughtTokens` counter — camelCase `u64`, **omitted when zero/absent** (never `0`, never `null`), aggregated with the same saturating sum as the other counters, so clients that predate the field see the previous shape byte-for-byte.

Also within 6.0 (additive settings-catalog entry, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#970](https://github.com/intent-hq/intentd/pull/970), [intent-hq/intentd#974](https://github.com/intent-hq/intentd/pull/974)): the `model.defaultReasoningEffort` setting (§5.12; string, default unset, TOML-backed under `[model]` as `defaultReasoningEffort`, stored as-is with a blank value reading as unset) — the last rung of the creation-time reasoning-effort chain (§5.5 "Creation-time reasoning-effort resolution"), applied only when no explicit param / specialist model-option / specialist frontmatter effort decided the level **and** the session's model itself resolved from the settings default chain; unlike the caller- and specialist-supplied rungs it is **lenient** — a level the resolved model's cached `effortLevels` provably does not list is dropped with a daemon warn log instead of raising `-32602`.

Also within 6.0 (additive settings-catalog entry plus an MCP-only tool binding and prompt decoration — no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#971](https://github.com/intent-hq/intentd/pull/971)): the **per-turn agent state snapshot** (§5.5 "Per-turn agent state snapshot") — the `ws.agent.snapshot()` MCP binding serving the calling agent's own compact state digest (`time` plus the non-zero `hooks` / `agentWatches` / `queuedMessages` / `eventSubscriptions` / `runningSubAgents` / `numQuestionsAsked` / `pendingAttention` fields) and the `current ws.agent.snapshot() => {…}` line prefixed to every outbound turn prompt (skipped when the snapshot is trivial, never persisted), gated by the new `agentFeatures.stateSnapshot` setting (§5.12;
boolean, default `true`, TOML-backed under `[agentFeatures]`) — the first `agentFeatures` toggle read **LIVE each turn** rather than captured at session creation, and one that gates the injection only: the MCP tool itself is never gated (the LIVE-read exception was later retired within 7.0 — [intent-hq/intentd#1273](https://github.com/intent-hq/intentd/pull/1273), below — so the toggle is now captured at session creation like the others).

Also within 6.0 (no method-catalog change, so no version bump — [intent-hq/intentd#977](https://github.com/intent-hq/intentd/pull/977)): **auggie folded onto the generic provider path** — `host.checkAuggie` is now resolution-only (§5 fast-path notes), serving `{ available, path? }` with the `version` field **retired** and no `--version` spawn (the field was best-effort/optional and its only consumer, the FE's auggie version gate, was removed in the same change, [intent-hq/cloudlands-fe#824](https://github.com/intent-hq/cloudlands-fe/pull/824)); and the auggie auth probe behind `host.providerAuthStatus` is now the registry `auth_check_args` command `auggie token print` on the generic exit-code arm (stdout/stderr discarded — the command's output is the auth session secret), replacing the bespoke `auggie model list` output-sniffing probe.

Also within 6.0 (additive Hook/event fields plus an MCP-only schedule param; no method-catalog change, so no version bump — [intent-hq/intentd#979](https://github.com/intent-hq/intentd/pull/979)): **perpetual background hooks** (§5.40) — the optional `perpetual` param on `ws.hook.schedule` (default `false`; omitting it — or passing `false` — reproduces the one-shot *behavioral* contract, where the first dispatch retires the hook) makes a dispatch **non-terminal**, re-arming the hook to `scheduled` with a fresh `nextRunAt` until TTL expiry, cancel, or eviction, so `hook:dispatched` may repeat for one hook (§6.5);
a dispatching schedule-time validation run on a perpetual hook wakes the owner AND persists the active schedule (`{ hook, dispatched: true }`);
the Hook shape and every `hook:*` payload gain the always-present `perpetual` (bool) and `dispatchCount` (fires so far for every hook created or updated from v6.0 on — only a perpetual hook ever exceeds 1) fields, backed by the additive defaulted migration `0084_hook_perpetual.sql`, which backfills pre-existing rows to `perpetual: false` / `dispatchCount: 0` unconditionally (so a retained pre-migration row that had already dispatched reads back `dispatchCount: 0` despite having fired);
and a perpetual hook's TTL-expiry notice reports `"N runs, M dispatches"` instead of the one-shot `"N runs completed without a dispatch"`.

Also within 6.0 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#987](https://github.com/intent-hq/intentd/pull/987)): the `models.list` catalog cache (§5.30) **drops its 5-minute TTL** — cached entries are served indefinitely, and a probe now runs only on a true cache miss (first use, or a registry version-key mismatch after e.g. an adapter pin bump) or `forceRefresh: true` (the picker's refresh button); the 60-second negative cache, single-flight, cross-restart persistence, empty-success-never-cached, and stale last-good fallback (+ `warning`) semantics are unchanged.
(The "served indefinitely" policy was later superseded within v8.4 by the 24-hour staleness threshold — see below.)

Version 6.1 is an **additive** minor bump over 6.0: it adds **centralized PR monitoring** ([intent-hq/intentd#989](https://github.com/intent-hq/intentd/pull/989)) — the `prMonitor.list` / `prMonitor.cancel` / `prMonitor.flush` router methods (§5.42; the FE read/cancel/flush surface over the agent-owned monitors), the `prMonitor:*` event category (§6.5: `registered` / `changed` / `emitted` / `completed` / `cancelled`), the additive `requirements` merge-requirements checklist on the MCP `ws.pr.snapshot` result (§5.7), the agent-side MCP bindings `ws.pr.monitor` / `ws.pr.unmonitor` / `ws.pr.monitors` (§5.42 — registration deliberately stays MCP-only per the §6.8 principle, like `ws.hook.schedule`), the `[prMonitor]` settings (`prMonitor.debounceSeconds` / `prMonitor.pollSeconds`, §5.12), and the `agentFeatures.prMonitor` toggle (§5.12) — 270 router methods, 307 total.

Within 6.1 (additive field on the opaque `hook_wake` `messageMetadata` payload, presence-detected per the convention below; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1027](https://github.com/intent-hq/intentd/pull/1027)): hook **dispatch wakes** carry `hookStillActive` (§5.40) — present only on `reason: "dispatched"` wakes (`true` for a re-armed perpetual dispatch that keeps running on its cadence, `false` for a retiring one: a one-shot fire, or a perpetual fire landing at/after `expiresAt`), absent on `evicted` / `expired` / `cancelled` wakes — so consumers can tell the two dispatch outcomes apart without parsing the note text;
the two dispatched-wake state notes are also shortened (retiring: `[This hook is now retired and will not run again — reschedule via ws.hook.schedule if still needed.]`; re-armed perpetual: `[This hook remains active until <expiresAt> — cancel via ws.hook.cancel when no longer needed.]`), with the evicted/expired/cancelled note wording unchanged.

Version 6.2 is an **additive** minor bump over 6.1: it unifies the external-wait classification, extending the v3.1 hook-waiting idle-visibility/deferral machinery to PR monitors ([intent-hq/intentd#1002](https://github.com/intent-hq/intentd/pull/1002), [intent-hq/intentd#1007](https://github.com/intent-hq/intentd/pull/1007)).

Within 6.2 (additive response fields, presence-detected per the convention below): `waitingOnPrMonitors?: [{ monitorId, repo, prNumber, title? }]` — light metadata for the agent's ACTIVE PR monitors (§5.42), **omitted when empty** — on the `agent:idle` event payload (§6.5), the `AgentLite` projection served by `agent.list`/`agent.get` (§5.5), and `agent.diagnostics` agent rows (also §5.5), mirroring `waitingOnHooks` exactly so a parent or client can tell a PR-monitor-waiting idle agent from a stalled one.
Completion-watch and `after_all` **settlement additionally defers** on such an idle (the pr-monitor-waiting deferral, §Completion-watch persistence): an `agent:idle` while the child still owns active PR monitors is not its completion — watches stay armed and groups stay open until the child settles for real.
Unlike hook-waiting, PR monitors carry **no TTL** (§5.42), so this deferral is unbounded in principle rather than time-bounded; it resolves instead via one of the monitor's own **terminal transitions** — the monitor completing (PR merged/closed), the owner's own `ws.pr.unmonitor`, an external (FE) `prMonitor.cancel`, or owner-gone daemon-restart rehydration reconciliation — each of which re-runs the deferred-completion redelivery as a backstop even when that transition delivers no wake of its own.
`agent:failed` / `agent:deleted` and the attention/report immediate wakes are never deferred, matching the hook-waiting precedent.

Also within 6.2 (additive optional request param, presence-detected per the convention below; no method-catalog change and no new capability to gate, so no version bump — [intent-hq/intentd#1012](https://github.com/intent-hq/intentd/pull/1012)): **daemon-side quick-action model resolution** for `agent.completeOnce` (§5.32) — the optional `type` hint (`commit` / `pr` / `review` / `fast`; free-form, never validated) keys `quickActions.typeOverrides` in a daemon-owned chain (explicit `model` → `quickActions.typeOverrides[type]` → `quickActions.defaultModel` → provider CLI default, provider-guarded with every drop falling through on a warn log).
Omitting `type` reproduces the pre-#1012 request byte-for-byte, and an older daemon that ignores it still serves the completion on its own default, so the param needs no client-side gate — clients that care whether the settings were honored read the model off the completion result path as before.

Also within 6.2 (additive error code and settings-catalog entry; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1013](https://github.com/intent-hq/intentd/pull/1013), [monorepo#1745](https://github.com/intent-hq/monorepo/issues/1745)): the **outstanding-RPC cap** — one daemon-wide limiter shared by the UDS and WSS listeners bounds the detached-spawn slow paths (`host.*`, `browser.*`, and the router dispatcher), sized by the new `server.maxOutstandingRpcs` setting (§5.12; number, default 256, `0` = unlimited, range 0..=100000, TOML-backed under `[server]`, read at boot so a change requires a daemon restart).
At the cap an id-bearing request is rejected immediately with the new `-32011` "Server overloaded" error (§9) echoing its id instead of being queued, and a notification-shaped frame is dropped without a response; envelope validation runs before a permit is claimed, so `-32700`/`-32600` frames are answered inline exactly as before under load, and the inline fast paths are never gated.

Also within 6.2 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1036](https://github.com/intent-hq/intentd/pull/1036), [monorepo#1814](https://github.com/intent-hq/monorepo/issues/1814)): **active PR monitors fold into the workspace `displayStatus` running promotion** (§5.1 step 3, mirroring the intentd#856 active-hook fold) — an idle agent still watching a PR via `ws.pr.monitor` reads as `in_progress` — and every monitor lifecycle transition that can move the derivation recomputes-and-compares `workspace:displayStatus-changed` (§6.5): register (including the idempotent re-arm), the owner (`ws.pr.unmonitor`) and FE (`prMonitor.cancel`) cancels, the poll loop's terminal completion (PR merged/closed), and the boot-rehydration owner-gone cancels.

Also within 6.2 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1041](https://github.com/intent-hq/intentd/pull/1041)): `UsageTotals` (§5.36) gains the optional `thoughtTokens` counter — camelCase `u64`, **omitted when zero/absent** (never `0`, never `null`), following the §5.23 `TokenUsageTotals.thoughtTokens` precedent — present on `totals` and every `byModel` / `byProvider` / `byHourOfDay` / `byMonth` cell, persisted in the hourly buckets via the additive defaulted migration `0087_usage_stats_thought_tokens.sql` (pre-migration buckets read back as zero and keep omitting the field), and counted by the `byModel` / `byProvider` "total tokens" ranking, which now sums all five counters ([monorepo#1635](https://github.com/intent-hq/monorepo/issues/1635)).

Also within 6.2 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1039](https://github.com/intent-hq/intentd/pull/1039), [monorepo#1597](https://github.com/intent-hq/monorepo/issues/1597)): the `AgentLite` `lastMessageId?` field (§5.5) — the id of the session's newest **user/assistant** transcript message (system rows transparent, omitted when absent), denormalized at message-write time alongside the v2.x-era `lastMessageRole` and served on `agent.list` / `agent.get`; deliberately **no live-turn overlay** (unlike `lastMessageRole`), it is the structured signal behind the client-side per-agent **unread** derivation against the v4.5 `metadata.lastSeenMessageId` seen marker — equality semantics, absent marker counts as unread; see the §5.5 `agent.list` entry for the full contract.

Also within 6.2 — and the change that carries the daemon's `6.2` protocol-constant bump ([intent-hq/intentd#1040](https://github.com/intent-hq/intentd/pull/1040)) — the method catalog gains the `github.branches.listCached` router method (§5.27): the **read-only, no-network** branch listing served from the daemon's local repo cache (`.repo-cache/<owner>/<repo>`) — `{ cached, branches, defaultBranch? }` (`defaultBranch` omitted when unresolvable), with a cold cache or foreign-origin repo folding gracefully to `{ cached: false, branches: [] }` (never an error; invalid `owner`/`repo` path segments → `-32602`) — consumed cached-first by the FE branch picker ([intent-hq/cloudlands-fe#860](https://github.com/intent-hq/cloudlands-fe/pull/860)) — 271 router methods, 308 total.

Also within 6.2 (additive response fields, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1044](https://github.com/intent-hq/intentd/pull/1044), [monorepo#1662](https://github.com/intent-hq/monorepo/issues/1662)): the **`pi` CLI verdict fields** on the `host.providerDiscovery` pi row (§5 fast-path notes) — the daemon probes the real `pi` CLI (the binary the pinned pi-acp adapter spawns) once per discovery call and folds the verdict into the pi row: always-present `cliCommand` / `cliResolved` / `cliVersionOk` / `cliRequirement` plus `cliResolvedPath?` / `cliVersion?` when known;
a **missing** or **confirmed-too-old** CLI (< 0.80.4) marks the row unavailable (never via `gatedOff`) — `installed` forced to `false` plus an actionable `unavailableReason` naming the found version, the requirement, and the adapter pin — while an **inconclusive** probe is permissive (WARN log, never gated), and the same gate fails Pi agent creation fast with a clear error instead of a silent hang.

Version 6.3 is an **additive** minor bump over 6.2: it adds the `debug.sampleStacks` router method (§5.43; [monorepo#1755](https://github.com/intent-hq/monorepo/issues/1755)) — a point-in-time sample of the daemon's own thread stacks, captured in-process over a short clamped window and returned as a rendered human-readable text report, backing the FE Help menu's "Sample intentd Process" flow — 272 router methods, 309 total.

Version 6.4 is an **additive** minor bump over 6.3: it adds the `host.checkNode` and `host.checkGh` fast-path methods (§5 fast-path catalog; [monorepo#1891](https://github.com/intent-hq/monorepo/issues/1891), [intent-hq/intentd#1064](https://github.com/intent-hq/intentd/pull/1064)) — **uncached** node/gh detection mirroring `host.checkGit`: resolver + `--version` probe on a blocking thread, `{ available, version?, path? }` result (`version`/`path` omitted when unresolved), with no cache anywhere on the path so a fresh install is seen immediately — consumed by the FE setup checks in place of its former process-lifetime binary caching ([intent-hq/cloudlands-fe#979](https://github.com/intent-hq/cloudlands-fe/pull/979)) — 272 router methods, 311 total.

Also within 6.4 (agent-facing MCP surface only — no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1063](https://github.com/intent-hq/intentd/pull/1063)): `ws.app.question.ask` is **top-level-only** (§7) — a sub-agent (session with `parent_agent_id` set OR `is_background` true, including background hooks owned by such a session) has the `ws.app.question.*` docs pruned from its tool description and the namespace omitted from its JS prelude, and a dispatch attempt is denied with a redirect error naming `ws.agent.requestDiscussion` / `ws.agent.reportToParent`; top-level agents with `agentFeatures.structuredQuestions` enabled are byte-identical to the pre-gate surface.

Also within 6.4 (additive `error.data` on an existing failure; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1065](https://github.com/intent-hq/intentd/pull/1065), [monorepo#1822](https://github.com/intent-hq/monorepo/issues/1822)): the `pairing.getInfo` **listener-down** failure (§5 fast-path catalog) carries the machine-readable discriminator `error.data = { "code": "listener-down" }` on the otherwise-unchanged `-32603` envelope (same human message), so clients (the `intentd pair` auto-enable flow) match `error.data.code` first and keep the message-prose match only as a fallback for older daemons.

Also within 6.4 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067), [monorepo#1828](https://github.com/intent-hq/monorepo/issues/1828)): the `workspace.archive` sweep now also **cancels the workspace's ACTIVE PR monitors** (§5.1 archive active-work teardown; §5.42) — the counterpart to the v4.2 hook sweep: state persisted to `cancelled`, `prMonitor:cancelled` emitted, owner woken with an archive-specific notice that parks behind the archived gate, terminal monitors untouched, unarchive never resurrects, fail-soft per monitor — and the sweep's per-cancel transition-only `displayStatus` recompute demotes the rollup so an archived workspace no longer reads `in_progress` off a stale active-monitor signal.

Also within 6.4 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1072](https://github.com/intent-hq/intentd/pull/1072)): the `github.branches.listCached` **ls-remote fallback** (§5.27) — a cold cache or foreign-origin repo now falls back to a single `git ls-remote --symref` against the GitHub remote (token offered via env like the clone pipeline, never argv) instead of returning the bare miss, and the response gains the optional `source?: "cache" | "ls-remote"` discriminator — `"cache"` on a warm-cache hit, `"ls-remote"` on a successful fallback, omitted on a failed fallback (offline, missing repo, no access), which keeps the graceful `{ cached: false, branches: [] }` shape (never an error).

Also within 6.4 (additive optional request param; no method-catalog or response-shape change, so no version bump — [intent-hq/intentd#1081](https://github.com/intent-hq/intentd/pull/1081)): the optional `prefix?` param on `github.branches.list` (§5.27) — a non-blank prefix switches the read to the git refs API (`GET /git/matching-refs/heads/{prefix}`) with the `(limit, nextToken)` window applied client-side (GitHub ignores pagination on that endpoint), while an absent or blank prefix reproduces the pre-#1081 unfiltered listing byte-for-byte; an older daemon that ignores the param still serves the unfiltered listing, so the param needs no client-side gate.

Version 6.5 is an **additive** minor bump over 6.4: it adds the `file.placeAttachment` router method (§5.9; [monorepo#1948](https://github.com/intent-hq/monorepo/issues/1948)) — daemon-mediated placement of a chat attachment into the workspace's git-ignored `.intent/attachments/` directory with collision-safe naming, accepting exactly one of a base64 `data` payload or a same-host absolute `sourcePath` to copy, and returning the workspace-relative `{ ok, path, fileName, size }` so clients hand agents a readable path instead of rejecting oversized uploads — 273 router methods, 312 total.

Also within 6.5 (additive response fields plus structured `error.data` on an existing failure, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1095](https://github.com/intent-hq/intentd/pull/1095), [monorepo#1739](https://github.com/intent-hq/monorepo/issues/1739)): the **gitlink-aware git surface** (§5.6) — submodule (gitlink) entries in `git.status` / `git.changes` `FileStatus` rows carry the additive gitlink metadata `mode: "160000"` / `oldSha?` / `newSha?` (all three omitted on regular file entries, so pre-#1739 clients see the previous shape byte-for-byte);
`git.diffs` renders a submodule pin change as the same one-line `Subproject commit <sha>` pseudo-hunk `git diff` prints (synthesized daemon-side from the pin SHAs, on both the staged and unstaged paths) and `git.branchDiff` yields the matching `Subproject commit <sha>\n` pseudo-content on a gitlink side instead of failing the call;
and a `git.showFile` path resolving to a non-blob tree entry (a `160000` gitlink or a `040000` tree) is now `-32602` with machine-readable `error.data = { code: "not-a-file", path, mode }` (§9) — superseding the pre-#1739 behavior of silently returning `{ content: "" }` for tree entries and an opaque internal error for gitlinks.

Version 6.6 is an **additive** minor bump over 6.5: it adds the `workspace.transfer.plan` router method (§5.1; [intent-hq/intentd#1092](https://github.com/intent-hq/intentd/pull/1092)) — the read-only transfer preview for the Transfer/Download feature: `{ plan: TransferPlan }` where the plan carries the versioned export manifest (`formatVersion` — `TRANSFER_FORMAT_VERSION`, currently 1 — plus `creatingIntentdVersion`, per-table row stats with the `event` table deliberately excluded, the asset list with sizes, and the git summary: branch, dirty files, live sandbox branches), the size estimate (`totalSizeBytes = dbRowBytes + assetBytes + estimatedGitBundleBytes`, the bundle estimated via `git rev-list --disk-usage`), and non-blocking pre-flight `warnings` (`{ code, message }` — e.g. agents running, uncommitted changes, unmerged sandboxes); read-only (no side effects), and the virtual Chief workspace is rejected — 274 router methods, 313 total.

Version 6.7 is an **additive** minor bump over 6.6: it adds the **delete grace window** for workspaces and agents (§5.1 / §5.5;
[intent-hq/intentd#1096](https://github.com/intent-hq/intentd/pull/1096)) — the optional `undoDelayMs` param on `workspace.delete` and `agent.delete` (a non-negative integer;
`> 0` schedules an **in-memory** pending deletion instead of committing, returning `{ success: true, scheduled: true, deleteAt }` with the ISO commit deadline;
absent, `null`, or `0` keeps the immediate-delete behavior byte-identical, and a non-integer is `-32602`), the `workspace.cancelDelete` / `agent.cancelDelete` router methods (`{ cancelled: boolean }` — `false` is the race-safe non-error for an already-committed or never-scheduled deletion, and a stale or cross-workspace-scoped `agent.cancelDelete` is rejected before touching the registry), the self-sufficient `workspace:delete-scheduled` / `workspace:delete-cancelled` (`{ workspaceId, deleteAt }` / `{ workspaceId }`) and `agent:delete-scheduled` / `agent:delete-cancelled` (`{ agentId, workspaceId, deleteAt }` / `{ agentId, workspaceId }`) events (§6.5), and the optional presence-detected `pendingDeleteAt?` field (ISO deadline;
omitted — never `null` — when no deletion is pending) on `Workspace` rows (`workspace.list` / `workspace.get`) and the `AgentLite` / `AgentSession` projections (§5.5).
Pending deletions are never persisted — a daemon restart drops them and the rows survive; re-scheduling the same key is idempotent under the registry lock (the existing deadline is returned, no second timer); scheduling an agent delete does NOT stop the agent (the deadline commit does); and a workspace delete — immediate or committed-from-pending — supersedes pending agent deletes inside it — 276 router methods, 315 total.

Version 6.8 is an **additive** minor bump over 6.7: it adds the `task.setRelations` router method (§5.4; [intent-hq/intentd#1100](https://github.com/intent-hq/intentd/pull/1100), monorepo#1974) — writes the first-class `dependsOn` (hard ordering edges, cycle-checked with the cycle path named in the rejection) / `conflictsWith` (advisory) task relations on `TaskMetadata` (replace semantics: omitted param → kept, `[]` → cleared; echoed normalized — deduped, first-seen order; emits `note:updated`), which `task.getMyTask` / `task.list` / `task.get` / `note.listTasks` project together with the computed `unmetDependsOn` (dependency ids whose task note is not `complete`; missing and cancelled deps count as unmet) — all presence-detected, omitted when empty; `task.markAsTask` accepts the same optional `dependsOn?` / `conflictsWith?` params under identical validation (omitted params leave an existing task's relations untouched) — 277 router methods, 316 total.

Within 6.8 (additive optional request params + a new batch result shape on an existing method, presence-detected per the convention below; no method-catalog change, so no version bump): the **batch `agent.delegate` form** (§5.5) — the optional `tasks: [taskNoteId]` + `greedy?: bool` (default false) params switch `agent.delegate` to an idempotent batch start: every listed task is classified (`started` / `held:blocked-on-deps` / `held:conflict` / `skipped` / `error`) as a pure, stateless function of current state, only the eligible subset is delegated (through the unchanged single-task path), and the result enumerates every task with its disposition + reason plus the `unlockPlan` projected from the dependency graph; single-task calls (`tasks` absent) are byte-identical to the pre-batch contract, and the single-task-only params `agentInstructions` / `force` are rejected when combined with `tasks`.

Also within 6.8 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [monorepo#1979](https://github.com/intent-hq/monorepo/issues/1979)): **`unmetDependsOn` on note-shaped payloads** (§5.2) — a task note with `dependsOn` edges carries the computed `metadata.task.unmetDependsOn` (same rule as the task.list projection: a dep is unmet unless its task note is `complete`; missing and cancelled deps count as unmet) on `note.get` / `note.list` reads, `note`/`task` subscription snapshots and deltas (§6), and cross-workspace note reads; the field is computed at read/push time (never persisted into `task_json`) and omitted when empty, so dep-less tasks and plain notes are byte-identical to the pre-#1979 shape.
A dependency's task-status transition additionally re-announces each dependent task note via `note:updated` (§6.5) after the `task:status-changed` + `task:ready-tasks-changed` pair, so note-channel subscribers refetch the moved projection.

Also within 6.8 (additive response field + admission-order behavior on the batch form, presence-detected per the convention below;
no method-catalog change, so no version bump — [intent-hq/intentd#1112](https://github.com/intent-hq/intentd/pull/1112)): **effort-weighted greedy-off admission** (§5.5) — under `greedy: false` (the default) startable tasks are admitted in effort-weighted critical-path priority order rather than list order (free-form task `estimatedEffort` strings are parsed best-effort — units min/h/d with a day = 8 work-hours, ranges → midpoint, unparseable/missing → a neutral 30-minute default, parsed values clamped to a 175,200-minute cap;
ties break by most distinct dependents unlocked, then shortest own effort, then task id — fully deterministic), and `unlockPlan` gains the optional `criticalPathMinutes` field — the longest effort-weighted `dependsOn` chain through the requested tasks and their downstream dependents, present only when the chain attaining the reported max carries at least one parsed estimate (a number that would be pure 30-minute defaults is suppressed, even when an unrelated requested subtree is estimated) and echoed into `unlockPlan.message` as "~N min of serial work remains on the critical path";
deliberately downstream-only — an incomplete upstream dependency outside the requested set is not counted, so partial batches can understate total remaining serial time.

Also within 6.8 (additive `triggeredBy` payload variant plus two new emission points on an existing event; no method-catalog or event-catalog change, so no version bump — [monorepo#1981](https://github.com/intent-hq/monorepo/issues/1981)): **ready-set recompute on relation writes and dep deletion** — `task:ready-tasks-changed` (§6.5) is now also emitted when a `task.setRelations` write actually **changes** the task's `dependsOn` list (right after the write's `note:updated`; a no-op or conflictsWith-only write emits no recompute) and when `note.delete` removes a task note that other tasks `dependsOn` (right after `note:deleted`; the dangling edge counts as unmet, so deleting a previously-`complete` dep drops its dependents out of `readyTaskIds` — deleting a task note nobody depends on emits no recompute).
These non-status triggers carry the additive `triggeredBy` variant `{ noteId, reason: "relations-changed" | "note-deleted" }` — no status fields — while status-change emissions keep the existing `{ noteId, previousStatus, newStatus }` shape byte-for-byte, so consumers discriminate on the presence of `reason`.

Also within 6.8 (behavior only — new emission points on the existing event and trigger shape, no method-catalog or event-catalog change, so no version bump — [intent-hq/intentd#1121](https://github.com/intent-hq/intentd/pull/1121), [monorepo#2006](https://github.com/intent-hq/monorepo/issues/2006)): **ready-set recompute on any set-moving task-note delete** — `note.delete` now emits `task:ready-tasks-changed` (reason: `note-deleted`) whenever deleting a task note actually **moves** the ready set, not just when other tasks `dependsOn` it: deleting a task that was itself ready drops its id from `readyTaskIds`, and deleting the last incomplete task child of a parent readies the parent under the tree rule.
The pre-delete and post-delete ready sets are compared, so a delete that provably cannot move the set (e.g. a terminal task nobody depends on) still emits no recompute — superseding the #1981 "deleting a task note nobody depends on emits no recompute" carve-out — while deleting a task note that other tasks `dependsOn` keeps the #1981 always-emit contract (the dangling edge counts as unmet).

Version 6.9 is an **additive** minor bump over 6.8: it adds the staged workspace-import surface `workspace.import.begin` / `.chunk` / `.commit` / `.abort` (§5.1; [intent-hq/intentd#1101](https://github.com/intent-hq/intentd/pull/1101)) — target-side chunked, idempotent upload of a workspace-transfer zip archive (the §5.1 `workspace.transfer.plan` counterpart) with an atomic checksum-verified commit: `begin` validates the manifest header (format version, exact creating-intentd-version match, id collision) and opens a staged session returning `{ importId, maxChunkBytes }`; `chunk` stages seq-numbered base64 slices (per-seq retry is idempotent, any-order arrival); `commit` reassembles, SHA-256-verifies, unzips, and imports atomically (rows in one transaction, then assets, git materialization, and boot-style rehydration); `abort` cleans up the staging directory — nothing is visible in `workspace.list` until commit succeeds — 281 router methods, 320 total.

Version 6.10 is an **additive** minor bump over 6.9: it adds the `repo.warmCache` router method (§5.11; [intent-hq/intentd#1105](https://github.com/intent-hq/intentd/pull/1105)) — opportunistic background refresh of the daemon-managed repo cache (`.repo-cache/<owner>/<repo>`) for one GitHub repo: `{ githubUrl }` (required; no `workspaceId`) returns `{ started: true, owner, repo }` immediately while the fetch runs detached with **no events** (no `git:clone:*` frames);
at most one opportunistic warm runs daemon-wide (global single-flight, never queued) — a second call while one is in flight is rejected with `-32603` (`"repo cache warm already in flight for <owner>/<repo>"`) carrying machine-readable `error.data = { code: "warm-in-flight", owner, repo }`, a `githubUrl` with no owner/repo pair (or an invalid path segment) is `-32602` and never claims the slot, and `workspace.create` is never blocked by a warm — its cache ensure simply serializes behind an in-flight warm for the same repo on the per-repo cache lock — 282 router methods, 321 total.

Version 6.11 is an **additive** minor bump over 6.10: it adds the source-side workspace-export surface `workspace.export.start` / `.read` / `.finalize` / `.abort` (§5.1; [intent-hq/intentd#1118](https://github.com/intent-hq/intentd/pull/1118)) — the source half of the FE-mediated workspace transfer (the counterpart of the v6.9 `workspace.import.*` surface; there is no daemon-to-daemon connection — the FE relays chunks) — and the `workspace:transfer:progress` / `workspace:transfer:ready` / `workspace:transfer:failed` events (§6.5).
`start` stops the workspace's agents (in-flight agents captured as pending `interrupted_agent` rows that ride the archive as the target's resumption offers), kicks off the background zip-archive build under `<workspaces_root>/.export-staging/<exportId>/`, and returns `{ exportId, maxChunkBytes }` immediately — progress and outcome travel on the transfer events (`:ready` carries the manifest plus `archiveSizeBytes` / `archiveSha256` / `maxChunkBytes` / `totalChunks`, everything the FE hands to `workspace.import.begin` on the target); `read` serves the sealed archive in seq-numbered base64 chunks, idempotently and in any order; `finalize` settles the source after a successful relay (optional final status message + `archiveSource` archive, then WIP-snapshot unwind and staging cleanup); `abort` cancels and cleans up, leaving the workspace usable (agents stay stopped).
Export sessions are in-memory only — a daemon restart drops them and the boot/lazy sweep clears orphaned staging dirs — 286 router methods, 325 total.

Within 6.11 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump): the single-task `agent.delegate` result carries `provider?` (§5.5) — the resolved ACP provider persisted on the created session (the same value `AgentLite.provider` serves), so clients can render the correct provider affordance immediately, before the agent session loads; omitted — never `null` — when the session has no persisted provider (the spawn path's own last resort applies).
The batch form's `started` rows are unchanged.

Also within 6.11 (additive response fields, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1128](https://github.com/intent-hq/intentd/pull/1128), [intent-hq/intentd#1130](https://github.com/intent-hq/intentd/pull/1130), [intent-hq/intentd#1133](https://github.com/intent-hq/intentd/pull/1133), [monorepo#2018](https://github.com/intent-hq/monorepo/issues/2018)): **inline `@@@task` relations** — the `@@@task` fence line accepts the optional header attributes `key=<token>` / `dependsOn=<a,b>` / `conflictsWith=<c>` / `effort=<token>` (bare tokens, comma-separated lists, whitespace-tolerant), with `dependsOn`/`conflictsWith` references resolved sibling `key=`s → exact sibling titles → existing task-note ids and written through the `task.setRelations` validator, under **convert-with-warnings** semantics (blocks always convert; bad attributes/references/edges are skipped, each adding one `warnings` entry);
the `task.convertBlocks` result (§5.4) and every auto-converting note-write result (§5.2) gain the always-present `createdTasks` (`[{ key?, title, noteId }]`, block order) and `warnings` (string[]) arrays — `#[serde(default)]`-backed, so decoders tolerate their absence from older daemons, while new responses always serialize them (empty when nothing applies).

Version 6.12 is an **additive** minor bump over 6.11: it adds the **attachment registry** (§5.9) — `file.placeAttachment` gains the optional `mimeType?` param and registers every placement in the daemon's `attachments` table under a daemon-minted UUID, additively returning `{ attachmentId, mimeType?, uploadedAt }` alongside the existing `{ ok, path, fileName, size }` (presence-detected; old clients unaffected);
the new `file.getAttachmentInfo` router method serves the registry row as `{ attachmentId, fileName, mimeType?, size, uploadedAt, path, exists }` (`exists` reflects the file on disk at read time; unknown id → -32602);
the message **file blocks** (`fileBlocks` on `agent.sendMessage` / `agent.queueMessage` / `agent.editAndRegenerate`, `agent.create`'s session field, and the `workspace.create` initial-agent flow) gain the **attachment-reference variant** `{ type: "file", attachmentId, fileName, mimeType?, size? }` — exactly one of `data` / `attachmentId` per entry, both-or-neither is `-32602` before any side effect (§5.5; superseded in v10.0, which removes the inline `data` arm for file blocks outright — see the 10.0 entry below);
prompt assembly renders a reference block as a text attachment notice directing the model to the new MCP `ws.file.getAttachment(attachmentId, destDir?)` binding (§6.8), which copies the registered file from the canonical store into the calling agent's own working directory (sandbox clone for CoW-sandboxed callers) and keeps the two failure modes distinct (unknown id vs. file deleted from disk — the latter names `fileName` + `uploadedAt` and instructs the model to continue without the file) — 287 router methods, 326 total.

Also within 6.12 (additive manifest/plan fields on existing methods, presence-detected per the convention below; no method-catalog change, so no version bump): **attachments ride the workspace transfer** (§5.1) — the `workspace.transfer.plan` manifest gains the `attachments: [{ id, fileName, sizeBytes, exists }]` list and the plan gains the `attachmentBytes` addend (`totalSizeBytes` now sums it), the export archive carries `attachments/<attachmentId>` file entries for the registry rows whose stored file still exists (the `.intent/attachments/` store is git-ignored and never rides the git bundle, so the archive carries the files explicitly; a file missing at plan or write time is skipped, never an export failure), and `workspace.import.commit` materializes them into the target checkout's canonical store (containment-guarded, all-or-nothing with rollback) before the row insert — a registry row without a file entry is the deleted-is-deleted state and imports as a row without a file.

Also within 6.12 (behavior plus an additive key on the opaque `event_notification` `messageMetadata` payload, presence-detected per the convention below;
no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1138](https://github.com/intent-hq/intentd/pull/1138), [intent-hq/intentd#1144](https://github.com/intent-hq/intentd/pull/1144), [monorepo#2044](https://github.com/intent-hq/monorepo/issues/2044)): **delivery-time "tasks now unblocked" hints** (§Delivery-time "tasks now unblocked" hints) — completion wakes to a delegator (ungrouped watch wakes, the `after_all` aggregated wake, the immediate `agent.reportToParent` wake) stamp the settled children's task-note ids on the wake metadata as `unblockedTriggerTasks` (`[{ workspaceId, taskNoteId }]`) at enqueue, and the delivering render appends ONE coalesced advisory section — `Tasks now unblocked by this completion: [Title](intent://local/task/{id}) (deps satisfied | conflict cleared)` — computed fresh against the CURRENT task snapshot at delivery time (never a stale enqueue-time enumeration), with attention-status tasks annotated inline rather than dropped;
strictly advisory (no auto-starts, no status writes) and fail-open (empty delta or snapshot failure appends nothing).

Version 6.13 is an **additive** minor bump over 6.12: it adds the `childProcesses` / `childMemoryBytes` / `childMemoryPeakBytes` result fields to `system.status` (§5.7) — `childProcesses` is the count of OS processes in the daemon's descendant tree (agent provider CLIs and everything they spawn — ACP adapters, MCP bridges, an agent's own tool children — the Unsloth server, and `host.exec` children);
`childMemoryBytes` is the aggregate resident memory of those processes, which is the daemon's real cost to the machine (the existing `memoryBytes` covers only the daemon binary and understates it by more than an order of magnitude once agents are live — measured on a dev seat, a 183 MB daemon owning a 21.5 GB tree);
and `childMemoryPeakBytes` is the high-water mark of `childMemoryBytes` since daemon start, carried separately because ephemeral quick-action and model-probe adapter chains live only seconds, so by the time a debug bundle is captured the instantaneous value has drained back to baseline.
All three are `null` until the first sample lands (~5s after daemon start), never `0`.
No method-catalog change — 287 router methods, 326 total.

Version 6.14 is an **additive** minor bump over 6.13: it adds the `adapter-busy` error shape to `agent.completeOnce` (§5.32) — [intent-hq/intentd#1146](https://github.com/intent-hq/intentd/pull/1146), [monorepo#2062](https://github.com/intent-hq/monorepo/issues/2062).
The daemon now bounds concurrently live **ephemeral ACP adapters** — the one-shot completions and model probes that spawn a provider-CLI chain without holding an agent slot — with a daemon-wide cap (`agents.maxConcurrentAdapters`, §5.12; default `6`, range 1–64, no unlimited value, read at boot so a change applies on daemon restart).
An over-limit call **queues** instead of spawning and waits at most its own `timeoutMs`; a call whose budget expires while queued is rejected with `-32603` carrying **object-shaped** `error.data = { code: "adapter-busy", provider, waitedMs, limit }` and the human message `no free adapter slot for <providerId> after <n>ms (agents.maxConcurrentAdapters = <limit>)`.
The object shape is the contract change worth reading twice: every other `-32603` on this method carries a bare **string** `data`, so a client that treats `data` as a string must presence-check `data.code` first.
Nothing is spawned and no model is asked when this error is returned, so a retry is always safe; the other visible effect under the cap is a `models.list` refresh whose probe cannot get a slot falling back to the static model list.
No method-catalog change — 287 router methods, 326 total.

Also within 6.14 (behavior only on an existing optional response field — no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1160](https://github.com/intent-hq/intentd/pull/1160), [monorepo#2128](https://github.com/intent-hq/monorepo/issues/2128)): the batch `agent.delegate` `unlockPlan.criticalPathMinutes` emission condition (§5.5) is relaxed for mixed-estimate graphs — the reported number is now the max over requested tasks whose max-attaining chain carries at least one parsed estimate, so a longer chain of pure 30-min defaults no longer suppresses an estimated chain's minutes (the number reflects only estimated chains and can understate when an unestimated chain is longer); pure-defaults-only graphs still omit the field.

Also within 6.14 (additive response fields, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1162](https://github.com/intent-hq/intentd/pull/1162), [monorepo#2129](https://github.com/intent-hq/monorepo/issues/2129)): the `note.create` result (§5.2) gains the `@@@task` auto-conversion outcome for the note's initial content — `convertedCount`, `createdTaskNoteIds`, `createdTasks`, `warnings`, same shapes and always-present semantics as the four content-write results — additive over the old `{ note }` shape (clients reading `.note` are unaffected), with `note` remaining the refetched post-conversion row; the MCP `ws.note.create` binding result appends the same four fields, and an idempotency replay of a key recorded before the fields existed decodes the stored bare note as a zeroed conversion outcome.

Also within 6.14 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1167](https://github.com/intent-hq/intentd/pull/1167), [monorepo#2107](https://github.com/intent-hq/monorepo/issues/2107)): the **child-tree burst sampling cadence** (§5.7) — while an ephemeral ACP adapter chain holds a slot in the daemon-wide adapter bound (`agents.maxConcurrentAdapters` above), the descendant-tree sampler sweeps every **500 ms** instead of the 5 s baseline, so `childMemoryPeakBytes` is now the high-water mark of the **sampled** tree memory and can legitimately exceed every value `childProcesses` / `childMemoryBytes` (still published at the 5 s cadence) ever report — superseding the v6.13 description of the peak as simply "the high-water mark of `childMemoryBytes` since daemon start".
The fast cadence covers only descendants spawned through the adapter bound — the one-shot ACP runner and the model probe; everything else in the tree stays baseline-sampled (see §5.7 for the full coverage list).

Also within 6.14 (additive key on the opaque `event_notification` `messageMetadata` payload, presence-detected per the convention below; no method-catalog or wire-shape change, so no version bump — [monorepo#2060](https://github.com/intent-hq/monorepo/issues/2060)): agent-watch wakes carry **`watchStillArmed`** (§Completion-watch persistence) — the machine-readable twin of the wake text's watch-state notes (monorepo#2051) and the counterpart of the hook wakes' `hookStillActive` (v6.1): `false` on the ungrouped deliver-once completion wake (the watch was just retired), `true` on the immediate grouped-failure wake and the attention fan-out wakes (the watch remains armed); absent on non-watch wakes (the direct parent attention wake, the `after_all` aggregated group wake, subscription batches).

Version 6.15 is an **additive** minor bump over 6.14: it adds **multi git root tracking** (§5.6; [monorepo#2053](https://github.com/intent-hq/monorepo/issues/2053)) — the `gitRoot.list` router method (the workspace's registered secondary git roots as `{ gitRoots: [...] }`, each row the persisted `WorkspaceGitRoot` plus a live-read `branch?`), the optional `gitRootId?` param on six git reads — `git.status`, `git.changes`, `git.diffs` (alias `git.diff`), `git.commits` (alias `git.log`), `git.showFile`, and `git.branchStatus` (where `workspaceId` + `gitRootId` may stand in for the required `repoPath`; `repoPath` wins when both are supplied, keeping existing callers byte-identical) — scoping the read to a registered root: an unknown id **and** a root belonging to another workspace are both `-32602` with the identical message (`Unknown git root: <id>`), so foreign roots are not probeable, and an empty/whitespace-only `gitRootId` reads as absent (primary-worktree behavior).
It also adds the `gitRoot:registered` / `gitRoot:updated` / `gitRoot:unregistered` event family (§6.5) and the MCP-only registration surface `ws.git.registerRoot` / `ws.git.unregisterRoot` / `ws.git.listRoots` (§5.6 — registration deliberately stays MCP-only per the §6.8 principle: secondary roots are agent-registered working state, so the FE reads via `gitRoot.list` and subscribes to `gitRoot:*` but never registers).
The daemon additionally auto-detects the worktree's initialized git submodules as `source: "auto"` roots, auto-prunes roots whose path no longer exists on disk, and runs the same background PR discovery on each root as on the primary workspace root (the `WorkspaceGitRoot` PR fields mirror the `Workspace` PR fields) — 288 router methods, 327 total.

Version 6.16 is an **additive** minor bump over 6.15: it adds the staged chunked attachment upload surface `file.attachmentUpload.begin` / `.chunk` / `.commit` / `.abort` (§5.9; [intent-hq/monorepo#2262](https://github.com/intent-hq/monorepo/issues/2262)) — the large-payload counterpart of the single-shot `file.placeAttachment`, following the v6.9 `workspace.import.*` staged-session precedent, so attachments larger than one RPC frame can be placed against a remote daemon: `begin` validates the header (existing workspace, a `fileName` that placement's basename sanitization accepts — non-empty, basename not reducing to `.`/`..`/nothing — so a doomed name fails at begin instead of after staging, positive `sizeBytes` within the 1 GiB per-attachment cap, 64-hex `sha256`) and opens an in-memory staging session returning `{ uploadId, maxChunkBytes }` (16 MiB decoded per chunk);
`chunk` stages seq-numbered base64 slices (per-seq retry is idempotent — the same seq overwrites the same chunk file and only the new bytes count against the declared total — and chunks may arrive in any order);
`commit` requires the staged bytes to equal `sizeBytes` with a gap-free seq range from 0, reassembles, SHA-256-verifies, and places the payload through the same collision-safe placement + attachment-registry path as `file.placeAttachment`, so the commit result is byte-shape-identical to a successful `placeAttachment` result (`{ ok, path, fileName, size, attachmentId, mimeType?, uploadedAt }`);
`abort` drops the session and staging directory (idempotent — an unknown id returns `{ uploadId, aborted: false }` instead of erroring).
Caller errors are `-32602` naming the specifics and an unknown `uploadId` is `-32602` ("no attachment upload in progress"); sessions are in-memory only — a daemon restart drops them (the client restarts the upload) and orphaned staging dirs under `<workspaces_root>/.attachment-upload-staging/` are swept lazily by the next `begin` — and nothing is visible (no file, no registry row) until commit succeeds — 292 router methods, 331 total.

Also within 6.16 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [monorepo#2063](https://github.com/intent-hq/monorepo/issues/2063), [intent-hq/intentd#1201](https://github.com/intent-hq/intentd/pull/1201)): `agent.diagnostics` agent rows (§5.5) gain the optional `subtreeMemoryBytes` field — the resident bytes of the agent's descendant process tree, attributed by nearest registered agent root from the same sampler sweep behind `system.status`'s `childMemoryBytes` (v6.13, §5.7) — **omitted** when the agent has no attributed bytes (not spawned, no sample yet, or no runtime manager attached; absent, never `0`/`null`).
Diagnostics-only by design: the field deliberately stays off the hot `agent.list`/`agent.get` list payloads.

Also within 6.16 (new WebSocket endpoint, not a JSON-RPC method — no method-catalog change, so no version bump — [intent-hq/intentd#1205](https://github.com/intent-hq/intentd/pull/1205), [monorepo#2323](https://github.com/intent-hq/monorepo/issues/2323)): the **`/tunnel` WebSocket endpoint** (§1.4) — the binary loopback port-forwarding surface on the same WSS listener as `/ws`, sharing the §2.1 bearer-token upgrade gate and the §4 heartbeat/shutdown lifecycle but speaking binary mux frames (`[opcode u8][streamId u32 BE][payload]`; `OPEN`/`OPEN_OK`/`OPEN_ERR`/`DATA`/`EOF`/`CLOSE`) instead of JSON-RPC; connects are restricted to the daemon's own loopback (`127.0.0.1:<port>`).
Intended consumer: the Electron FE's `browser.exec` tunnel fallback when a remote-rewritten loopback URL fails its reachability probe (§5.9).

Version 6.17 is an **additive** minor bump over 6.16: it adds the daemon-owned orthogonal `waiting` flag on `Workspace` projections (§5.1;
[intent-hq/intentd#1207](https://github.com/intent-hq/intentd/pull/1207)) — `true` when the workspace has any ACTIVE background hook (§5.40), ACTIVE PR monitor (§5.42), or waiting agent subscription (an undelivered child completion watch held by a top-level foreground agent, anchored in the parent's home workspace, §Completion-watch persistence) — presence-detected (**omitted when `false`**, never `false`/`null`;
clients treat an absent field as not waiting, so older daemons interoperate fail-open), derived on the same `workspace.list` / `workspace.get` / subscription emit path as `displayStatus` (never persisted), and **orthogonal** to `displayStatus` (a workspace can read `complete` or `pr_ready` and still be waiting) — plus the self-sufficient `workspace:waiting-changed` event (§6.5;
data `{ workspaceId, waiting }`), emitted **only on an actual transition** against a last-observed per-workspace baseline mirroring `workspace:displayStatus-changed`, and tailed by the global `workspace` subscription channel (§6.9).
The same bump carries a **deliberate behavior change**: the three wait signals **no longer fold into the `displayStatus` `in_progress` promotion** (§5.1 step 3) — the intentd#856 active-hook fold, the [intent-hq/intentd#1036](https://github.com/intent-hq/intentd/pull/1036) active-PR-monitor fold, and the child-completion-watch fold are unwound, so only a truly running agent promotes to `in_progress` and an idle-but-watching workspace reads its real rollup (`complete`, a PR stage, `idle`) with `waiting: true` alongside — restoring the pre-#856 promotion semantics; the `failed` > `blocked` > `needs_attention` > `in_progress` > PR/task-rollup precedence is otherwise unchanged.
No method-catalog change — 292 router methods, 331 total.

Also within 6.17 (additive always-serialized response field plus a deliberate membership widening on an existing method;
no method-catalog change, so no version bump — [intent-hq/intentd#1214](https://github.com/intent-hq/intentd/pull/1214)): **workspace-wide `task.list` membership + the `specLinked` flag** (§5.4) — `task.list` `tasks` now returns EVERY task note in the workspace (any note with task metadata except the spec itself: direct spec children, subtasks, and unlinked tasks alike;
stored note order, deduped by id), retiring both the spec-linked membership filter and the no-links direct-child fallback, and every `WorkspaceTask` row (`task.list` and `task.get`) carries the new always-present `specLinked` boolean — `true` iff the task id appears in the spec note body's `intent://local/task/{id}` links, `false` otherwise (including every row when the spec has no links;
not conditioned on `parent_id`) — plus the additive `parentId?` field (presence-detected, omitted when the backing note has no parent), so clients can rebuild the former spec-linked view with a client-side filter and distinguish subtasks from unlinked top-level tasks without a `note.list` read.
The `task.list` `stats` aggregate is deliberately UNCHANGED (still the spec-linked `computeTaskStats` rollup — **including its no-links fallback**, which still counts direct spec children while every row reports `specLinked: false`, so `stats` membership must not be correlated with the flag in that case), as are `note.listTasks` and the §6.9 task subscription channel (whose snapshot/deltas send task-filtered wire `Note`s, not `WorkspaceTask` rows; those rows have since gained the same `specLinked` stamp — [intent-hq/intentd#1218](https://github.com/intent-hq/intentd/pull/1218) — and spec-body edits now refresh flipped flags with `updated` rows instead of the former `removedIds: ["spec"]` mapping — [intent-hq/intentd#1224](https://github.com/intent-hq/intentd/pull/1224), fixes [monorepo#2407](https://github.com/intent-hq/monorepo/issues/2407); see §6.9).

Also within 6.17 (additive event-payload field on an existing event, presence-detected per the convention below; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1216](https://github.com/intent-hq/intentd/pull/1216)): **auto-unarchive on agent turn start** (§5.1) — when a real agent turn begins in an Archived workspace (the turn-start choke point where the in-flight slot is claimed: direct sends, queue drains, wake deliveries, send-now redrives — never mere enqueue), the daemon flips the workspace back to Active through the same machinery as `workspace.unarchive` (row flip, parked-queue drain re-kick, `lastActivity` derivation) and the emitted `workspace:updated` delta additionally carries `autoUnarchive: { reason: "agent_activity", agentId, agentName }` inside `changes` (§6.5; `agentName` is `null` when the session-name lookup fails — display-only, never blocks the unarchive).
The stamp is **absent** on manual `workspace.unarchive` / `workspace.restore` (absent ≠ present-false; older clients ignore the unknown field), the enqueue-side archived gates are untouched (queued wakes keep parking, so archiving remains sticky absent a real turn start), the virtual chief workspace is skipped, and the whole path is best-effort — a workspace-read or unarchive failure logs a warning and the turn proceeds.

Also within 6.17 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1217](https://github.com/intent-hq/intentd/pull/1217), [monorepo#2275](https://github.com/intent-hq/monorepo/issues/2275)): **attachment upload session bounds** (§5.9) — the `file.attachmentUpload.*` staged sessions gain a per-workspace cap of **4** live sessions (a `begin` at the cap is -32602 naming the live count and advising commit/abort) and a **15-minute idle TTL** expired lazily (the next `begin` drains expired sessions and reclaims their staging dirs so they never hold cap slots; a late `chunk`/`commit` on an expired id is -32602 "expired after Ns of inactivity — begin a new upload");
a session never expires while a commit is in flight, and a failed commit refreshes the idle clock so the retry-after-more-chunks window is fresh;
and the pipelined chunk+commit race gets clear caller-error treatment: a commit catching a reserved-but-unwritten chunk is reclassified from -32603 Internal to -32602, and the partially-written-chunk guise (already -32602) gains the same retry advice — wait for the chunk call to return, then retry the commit.

Also within 6.17 (behavior only on an existing optional response field, following the v4.2 `Workspace.diskUsage` precedent; no method-catalog or wire-shape change, so no version bump): the `AgentLite` projection (`agent.list` / `agent.get` / `agent.create` / `agent.update` results, and the `initialAgent` echoed by `workspace.create`) **stops serving** the session-level `imageBlocks` field (§5.5) — the spawn-time blocks are potentially large base64 blobs with no list-read consumer, so hydrating them made every `agent.list` scale with pasted-image bytes (the RPC cost contract; the store's summary reads now skip the column entirely, like `system_prompt` since v4.1).
The field was optional (`skip_serializing_if`), so existing row decoders remain valid — it is simply never present anymore; the blocks stay persisted and are still served on the full `agent.getSession` projection, `agent.update`'s `imageBlocks` patch still writes them, and queue-entry `imageBlocks` (`agent.getQueue` / `agent.queueMessage`) are untouched.

Version 6.18 is an **additive** minor bump over 6.17: it adds the `file.readChunk` router method (§5.9; [intent-hq/monorepo#2458](https://github.com/intent-hq/monorepo/issues/2458)) — one offset-windowed slice of a workspace file's raw bytes served FE-ward as `{ content (base64), bytesRead, size }`, the binary counterpart of the UTF-8-only `file.read` (whose `read_to_string` fails on binary content), so clients can download binary files (e.g. attachments resolved via `file.getAttachmentInfo`) from a remote daemon by iterating offset windows.
Same within-workspace containment guard as the other `file.*` ops (traversal → -32603 "Access denied"); `length` is required, positive, and capped at 16 MiB decoded per call (the base64-encoded ~21.4 MiB frame stays under the §1.3 outbound cap; zero or over-cap → -32602 naming the cap); a directory path is -32602 naming the cause; a missing file is -32603 per the existing file-op convention; a window at/past EOF returns `{ content: "", bytesRead: 0, size }` (never an error) and a window crossing EOF returns just the remaining bytes — `size` is always the file's total byte length, so the client can plan the next window — 293 router methods, 332 total.

Version 7.0 reworks the **batch `agent.delegate` form** (breaking; §5.5, part 2 of [monorepo#2457](https://github.com/intent-hq/monorepo/issues/2457)): each `tasks` entry now accepts a bare taskNoteId string OR an object `{ taskNoteId, specialist?, model?, reasoningEffort? }` whose per-task options override the call's top-level defaults (additive half), while the `greedy` batch param is REMOVED — a request passing it (any value) is rejected with `-32602` ("greedy was removed; delegate a held task individually to force it past the conflict hold"), the batch result no longer echoes `greedy`, `started` rows never carry conflict overlap, and the `held:conflict` reason now points at delegating the held task individually — no method-catalog change, 293 router methods, 332 total.

Also within 7.0 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1237](https://github.com/intent-hq/intentd/pull/1237), part 3 of [monorepo#2457](https://github.com/intent-hq/monorepo/issues/2457)): the batch `agent.delegate` **relation-less annotation** (§5.5) — a requested task's result row carries `relationsUnknown: true` when the relation graph does not cover the task: its own `dependsOn` and `conflictsWith` are both empty AND it is not referenced by any other requested task's relations (references count from REQUESTED tasks only, so an edge from an unrequested note does not cover a requested one).
Presence-detected — omitted when the graph covers the task (absent, never `false`) — and annotation only: the flag never changes a disposition.
When any flagged tasks actually start, the `unlockPlan.message` additionally appends `N of M started tasks carry no relations — the graph does not cover them.`, so a caller can tell "ready by the graph" apart from "the graph says nothing about this task".

Also within 7.0 (additive response fields — always served, see the harness-versioning notes in §5.5;
no method-catalog change, so no version bump — [intent-hq/intentd#1255](https://github.com/intent-hq/intentd/pull/1255), [monorepo#2459](https://github.com/intent-hq/monorepo/issues/2459)): **harness versioning** (§5.5 "Harness versioning") — every agent session is permanently stamped at creation with `harnessVersion` (string, currently `"1.0"`;
immutable for the session's life — a daemon upgrade never changes it and there is no upgrade/migration/pinning op;
pre-feature rows backfill to `"1.0"`, migration 0096) and `harnessFeatures` (a JSON snapshot of the effective `agentFeatures` on/off values at creation — camelCase keys per the §5.12 `agentFeatures.*` catalog;
immutable like the version: later settings changes affect only new sessions, and session respawns read the snapshot so a restarted session's runtime surface matches what the wire reports), both served on the `AgentSession` (`agent.getSession`) and `AgentLite` (`agent.list` / `agent.get` / `agent.create` / `agent.update` results) projections — `harnessVersion` always present (older persisted payloads deserialize as `"1.0"`), `harnessFeatures` always carrying a value on the wire (a legacy pre-snapshot row follows the live effective settings on read until its first post-launch activation freezes the snapshot once — see §5.5).
Delegation mints the CURRENT latest version — a child never inherits the delegating parent's pin, so mixed-version agent trees within one workspace are expected and supported.
The harness version pins **doctrine** (the instruction/prompt text and feature values the session was created under) as a permanent creation-time stamp; the **reference layer** — the wire protocol and method catalog, MCP tool schemas, runtime semantics — always tracks the live binary and is never versioned, which is why these fields ship within 7.0 rather than bumping it.

Also within 7.0 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1263](https://github.com/intent-hq/intentd/pull/1263)): **remote MCP server support** (§5.22) — `http`/`sse` MCP server configs are now started and health-checked by **probing the endpoint from the daemon host** instead of returning the former unconditional "unsupported transport" error status: `http` runs the full MCP handshake over streamable HTTP POST (`initialize` → `notifications/initialized` → `tools/list`, serving the advertised `toolCount`), `sse` is a reachability probe only (GET with `Accept: text/event-stream` must answer 2xx;
no `toolCount`), probes are bounded (10 s per request, 15 s overall) and never follow redirects, a failed probe keeps the entry tracked in `error` with an actionable `lastError` (unlike a failed stdio spawn, which drops back to `stopped`), and the 30 s health sweep **re-probes** remote servers concurrently and flips status on transition — never auto-restarts them (no process to manage) — emitting `mcp.servers:status-changed` (§6.5) only on an actual state transition with `startedAt` preserved across consecutive `running` probes;
`mcp.servers.update` restarts any tracked server (running, or a remote in `error`) so an updated URL/headers re-probes immediately.
The `McpServerConfig` / `McpServerStatus` wire shapes are unchanged (`pid` stays stdio-only, `toolCount`/`lastError`/`startedAt` were already optional).

Also within 7.0 (additive response field — always present in the result, older clients ignore it; no method-catalog change, so no version bump — [intent-hq/intentd#1268](https://github.com/intent-hq/intentd/pull/1268)): the `host.listDirectory` result gains the **`favorites`** array (§5.14) — `{ id, path }` rows for the standard user directories that exist on the daemon host, in the fixed order `home` / `desktop` / `documents` / `downloads`: `home` is always included and always leads, and the rest are **existence-checked** — a missing directory is omitted, so the FE directory picker can render favorites without probing.
On Linux, `desktop`/`documents`/`downloads` resolve via the XDG user-dirs config (`~/.config/user-dirs.dirs`), so relocated/localized folders resolve correctly, with the conventional home-joined names (`~/Desktop` etc.) as fallback when the config is absent, lacks an entry, or carries an invalid (unquoted/relative) or `$HOME`-disabled value; on macOS the config does not exist, so the conventional names apply — existence-checked either way.

Also within 7.0 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1273](https://github.com/intent-hq/intentd/pull/1273)): the per-turn state-snapshot injection (§5.5 "Per-turn agent state snapshot") is now gated on the session's **captured harness feature snapshot** (`harnessFeatures.stateSnapshot`, §5.5 "Harness versioning") like every other `agentFeatures` toggle — flipping `agentFeatures.stateSnapshot` applies to **new sessions only**, superseding the v6.0 "read LIVE each turn" exception; a legacy pre-snapshot row (NULL `harness_features`) keeps following the live setting until its first-activation freeze, and the `ws.agent.snapshot()` MCP tool remains never gated.
`agentFeatures.backgroundHooks`' live services-layer `hook.schedule` check is now the one documented live-read exception (§5.12).

Also within 7.0 (additive opt-in request param plus a presence-detected snapshot field on an existing subscription channel; no method-catalog change, so no version bump — [intent-hq/intentd#1289](https://github.com/intent-hq/intentd/pull/1289), [monorepo#2675](https://github.com/intent-hq/monorepo/issues/2675)): **incremental chat delta encoding** (§7.1/§6.9) — `chat.subscribe` gains the optional `deltaEncoding` param: absent / `null` / `"full"` keep the default full-text mode byte-identical to the pre-#2675 wire shape (each text/thinking growth re-carries the FULL accumulated `text` — quadratic wire cost over a turn), `"incremental"` switches the subscription's live text/thinking chunk deltas to append-only `textDelta` fragments (O(chunk) per delta, O(N) per turn), and any other value is `-32602`, never coerced.
Every snapshot an incremental subscription emits (seq-0 and lag recovery) carries the `deltaEncoding: "incremental"` echo — full mode stamps nothing and an older daemon ignores the unknown param and stamps no echo, so a client without the echo MUST reduce full-text (the echo, not the request, decides the reducer).
The terminal reconcile (and the degraded best-effort terminal frame) stays authoritative full-text in both modes, preserving the §7.1 convergence invariant with the reducer extended by one rule (a `textDelta` entity appends instead of replacing); backpressure conflation stays lossless via concat-merge (fragments compose in arrival order, 256 KiB cap with seal-and-restart; tool calls, terminal reconciles, and message-row deltas are barriers).

Also within 7.0 (behavior only, no method-catalog or wire-shape change — `ttlMs` remains an optional clamped param; only the clamp bound and default changed — so no version bump; [intent-hq/intentd#1290](https://github.com/intent-hq/intentd/pull/1290)): the background-hook **TTL cap is raised from 60 minutes to 24 hours** (§5.40) — `ttlMs` now defaults to and is capped at 86 400 000 ms (values clamped into `[10000, 86400000]`, never rejected), so `expiresAt` may sit up to 24 hours from creation; the 10 s cadence floor, per-agent active-hook cap, and 60 s per-run eval budget are unchanged, existing rows keep their persisted `expiresAt`, and the v3.1 entry above describes the original 60-minute cap as shipped.
Follows the v5.1 hook-name-cap precedent for clamp-bound-only changes.

Also within 7.0 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1293](https://github.com/intent-hq/intentd/pull/1293), [monorepo#2732](https://github.com/intent-hq/monorepo/issues/2732)): the **archived gate on automatic-origin sends** (§5.1 archive active-work teardown / auto-unarchive blocks) — the `send_message` arm now parks every automatic-origin delivery (completion-watch wakes, `reportToParent` relays, attention and event-subscription wakes, agent-to-agent sends) into an archived workspace in the target's queue instead of delivering, closing the archive/auto-unarchive loop where a watched child's completion wake would immediately flip the workspace back to Active;
the parked send's internal result carries the additive `archivedParked: true` marker alongside `queued: true` (MCP-surface only — no router response changed shape), user-origin sends still pass the gate and auto-unarchive at the turn-start choke point, the gate keys on the delivery workspace (cross-workspace watchers in active workspaces are unaffected), the virtual chief workspace is skipped, a row-read failure fails open, and a post-enqueue re-check re-kicks the drain when the workspace was concurrently unarchived so a racing park is never stranded.

Also within 7.0 (behavior only, MCP-binding-local, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1292](https://github.com/intent-hq/intentd/pull/1292)): the agent-facing `ws.agent.send` / `ws.agent.sendToTask` MCP bindings now deliver with **interrupt priority by default** — an omitted (or `null`) `priority` resolves to `"interrupt"` at the binding layer, the explicit `priority: "queue"` opt-out maps to `"normal"` (queue-if-busy), and every other explicit value passes through unchanged (§5.5 "Interrupt-by-default A2A sends").
The wire-level `agent.sendMessage` / `agent.sendToTask` RPC defaults for an omitted `priority` (FE front door, internal wakes, automated deliveries) are unchanged, as are all existing interrupt constraints: the single-pending-message guard, the question hold's front-of-queue park for automatic interrupt sends, and the turn-startup queue-keep-alive fallback.

Version 7.1 is an **additive** minor bump over 7.0: it adds the **ordinal seek** param `aroundIndex?: number` on `agent.getConversation` (§5.5) — the 0-based ordinal from the OLDEST message, resolving to the page **containing** that ordinal with the same centered split (half the clamped page budget older, the rest at/after the target) and the same dual seek cursors (`nextToken` older/backward, `prevToken` newer/forward toward the live tail; both append-stable) as the v6.x `aroundMessageId` seek ([intent-hq/intentd#1297](https://github.com/intent-hq/intentd/pull/1297)).
Out-of-range values **clamp** into `[0, totalMessages - 1]` (client estimates are approximate — an overshooting or stale estimate is never an error; integers beyond `i64::MAX` clamp the same way, and an **empty** conversation — `totalMessages: 0` — returns the ordinary empty page with both cursors `null`, never a rejection); a negative or non-integer value is `-32602` naming the param; supplying it together with `aroundMessageId` is `-32602` naming the conflict (`aroundMessageId and aroundIndex are mutually exclusive`); either seek param takes precedence over a simultaneously supplied `nextToken`.
Absent the param, responses stay byte-identical (the additive convention).
No method-catalog change — 293 router methods, 332 total.

Also within 7.1 (additive opt-in request param on two existing methods plus a persisted-column write-path change;
no method-catalog change, so no version bump — [intent-hq/intentd#1304](https://github.com/intent-hq/intentd/pull/1304)): the **slim conversation projection** (§5.5, §7.1) — `agent.getConversation` and `chat.subscribe` accept the optional `projection: "slim"` param, serving bounded `tool_use`/`tool_result`/`image` block bodies so large transcripts never produce multi-MB RPC frames: oversized tool bodies (over the ~2 KiB budget) are replaced by bounded previews with additive `inputTruncated`/`outputTruncated` + `inputBytes`/`outputBytes` flags (pairing ids and structural fields intact;
object inputs keep their keys, admitted smallest-value-first), and oversized `image.data` is swapped for a write-time thumbnail persisted in the new `agent_message.thumbnails` column (migration 0097;
max 256px edge, generation failure non-fatal) with `dataTruncated`/`dataIsThumbnail`/`dataBytes` flags — legacy pre-thumbnail rows serve the block with `data` omitted.
A `chat.subscribe` projection is fixed for the subscription's lifetime and applies to every frame it emits (seq-0 and recovery snapshots, live tool-block deltas), so slim snapshots and deltas agree.
Absent / `null` stays byte-identical to before; any other value is `-32602`, never coerced.

Version 7.2 is an **additive** minor bump over 7.1: it adds the `agent.getMessageBlock` router method (§5.5; [intent-hq/intentd#1306](https://github.com/intent-hq/intentd/pull/1306)) — one **FULL** content block of one persisted message by block id, `{ agentId, messageId, blockId, workspaceId? } → { block }`: the on-demand counterpart of the v7.1 slim projection, so a client holding a `*Truncated` slim block fetches the complete body without rehydrating the transcript.
Block ids are the served identity — persisted assistant ids and the serve-time synthetic `{messageId}:{index}` ids (monorepo#1114) both resolve, and the returned block is the full, unprojected body (no slim flags; images carry the original `data`, never the thumbnail).
Bounded cost: a metadata-only session scope check plus one primary-key message row read.
An unknown `messageId` or `blockId` is `-32602` naming the id; an unknown `agentId` or a `workspaceId` mismatch is the not-found error (fail closed, same scope guard as `agent.getConversation`) — 294 router methods, 333 total.

Also within 7.2 (same bump;
no further method-catalog change): it adds the **`agent:last-message` event** (§6.5) — the content-bearing companion emitted alongside EVERY `agent:message`: the id-only echo enriched with the persisted preview projections the write just computed (`lastMessageRole`/`lastMessageId` plus the role-specific `lastAgentResponse` / `lastUserMessage` and `lastToolUse` on user/assistant rows;
system rows keep the base echo shape;
every optional field omitted, never `null`) so clients update agent-card previews with zero follow-up RPCs — and the additive **`AgentLite.lastToolUse` field** (§5.5): the newest user/assistant message's LAST `tool_use` block preview (`{ name, input?, inputTruncated?, inputBytes? }`, `input` bounded by the §5.5 slim-projection budget with the same structure-preserving capping as the slim conversation projection), denormalized onto the session row at message-write time (migration `0098_agent_session_last_tool_use_preview.sql`, one-time backfill from the newest user/assistant row — the SQL backfill stores only the truncation flags for an over-budget input;
such rows converge on the next append) and served on `agent.list` / `agent.get` with **no live-turn overlay** (the live mid-turn tool signal remains `agent:stream:activity`'s lighter `lastToolUse` `{ name, status }`, §7).
`lastToolUse`'s ABSENCE on a user/assistant `agent:last-message` echo means the preview was just cleared (the newest message carries no tool call).

Also within 7.2 (behavior only, no method-catalog or wire-shape change — no new fields, only how many messages a slim page carries; so no version bump — [intent-hq/intentd#1314](https://github.com/intent-hq/intentd/pull/1314)): the **slim page byte budget** (§5.5, §7.1) — under `projection: "slim"`, `agent.getConversation` pages (and therefore the seq-0 `chat.subscribe` snapshot, which reuses the same read) are additionally bounded by `SLIM_PAGE_BUDGET_BYTES` (512 KiB) total serialized message bytes: `limit` becomes a **maximum**, the read stops early at the budget keeping the page's anchor end (newest for legacy backward pages, oldest for forward continuations, the target for seek pages) and always serving at least one message, and the continuation cursors (`nextToken`, and `prevToken` on the seek path) are re-minted at the first excluded row so token walks resume seamlessly and reconstruct the identical sequence as unbudgeted paging, just in more round-trips.
Full (absent-projection) reads are never budgeted, and `totalMessages`/`truncated` semantics are unchanged (transcript-wide, not page-length).

Also within 7.2 (behavior only, no method-catalog or wire-shape change — the `displayStatus` enum and every payload are untouched;
so no version bump — [intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329)): **agent-monitored PRs feed the `displayStatus` PR rungs** (§5.1 step 4) — an ACTIVE PR monitor (§5.42) whose persisted last snapshot shows the PR open/draft joins the step-4.1 open-PR rung (`pr_ready` when the snapshot says mergeable and not draft, else `pr_open`;
a linked open PR wins the shared rung first, with an identical mapping either way — the `pr_ready` gate was later tightened by [intent-hq/intentd#1402](https://github.com/intent-hq/intentd/pull/1402), behavior only, no wire change: GitHub's `mergeable` flag alone only rules out conflicts, so the linked-PR rung now also requires `mergeable_state == "clean"` (`blocked` / `behind` / `dirty` / `unstable` / `unknown` / absent all read `pr_open`) and the monitor rung requires the snapshot's full `requirements` merge-requirements checklist to be clear — see §5.1 step 4), and the **latest** COMPLETED monitor (by `updatedAt`) whose final snapshot shows the PR merged feeds the step-4.3 `pr_merged` rung — so a workspace watching an open PR via `ws.pr.monitor` (including a cross-repo PR outside the workspace's own PR linkage) no longer falls through to `complete`/`idle`.
The signals are derived purely from persisted monitor rows (no forge calls; unparseable/missing snapshots contribute nothing, store read failures fail open to no signal), the v6.17 `waiting`-flag semantics and the attention/agent-running precedence are unchanged, and the existing PR-monitor choke points (register, cancel, terminal completion — the intentd#1036 sites) are where the rung transitions emit `workspace:displayStatus-changed` (§6.5): those sites are now the exception to the v6.17 "normally a silent no-op" rule; a mid-watch snapshot change is not its own recompute site and surfaces at the next read-path enrichment or choke-point recompute.

Also within 7.2 (behavior only on an existing optional response field, following the v4.2 `Workspace.diskUsage` and v6.17 session-level `imageBlocks` precedents; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1337](https://github.com/intent-hq/intentd/pull/1337), [monorepo#2932](https://github.com/intent-hq/monorepo/issues/2932)): `agent.list` rows **stop serving** `metadata.initialMessage` (§5.5) — the full spawn-time first message is unbounded and was the single largest per-session field on real workspaces, so hydrating it pushed ~100-session list frames over the 1 MiB outbound warn threshold; it is detail-only (no list-context consumer), `agent.get` / `agent.getSession` keep serving it unchanged, the value stays persisted, and the field was optional/presence-detected so existing row decoders remain valid — on list rows it is simply never present anymore.
The §6.9 agent collection channel inherits the split: its seq-0 snapshot rows are `agent.list` rows (omit), while its deltas re-read `agent.get` (carry).
(The list/detail asymmetry was later removed within v8.4 by intentd#1542 — the strip now covers the whole `AgentLite` projection and the value is served by `agent.getSession` only; see below.)

Also within 7.2 (behavior + persisted-store change only, no method-catalog or wire-shape change — the `unblockedTriggerTasks` metadata shape is unchanged;
so no version bump — [intent-hq/intentd#1340](https://github.com/intent-hq/intentd/pull/1340)): **agent-flipped completions join the unblocked-hint trigger set** (§5.5, "Delivery-time tasks now unblocked hints") — when an agent (typically a verifier) transitions ANOTHER task note's status ACROSS the `complete` boundary (previous ≠ `complete`, new = `complete`) via `task.updateNoteStatus` or `task.markAsTask`, the `(workspaceId, taskNoteId)` pair is recorded on the calling agent's session in the new persisted `agent_flipped_completion` table (migration 0100;
cascades with the session so flipped triggers are restart-durable) — deduped per pair, capped at 50 per agent (oldest evicted), the agent's own linked task note excluded, caller-less (user-initiated) status writes recording nothing, a later transition OUT of `complete` removing the pair, and recording best-effort (a store failure never fails the status write) — and all three wake-composition stamp sites JOIN the recorded set into the wake's `unblockedTriggerTasks` trigger stamp and **consume it on stamp** (a single list-and-clear read), so a later cycle never re-attributes old flips;
the record-time stamp persisted on `after_all` group event data changes from a single `{ workspaceId, taskNoteId }` object to an **array of pairs**, with the reader accepting both shapes so pre-upgrade persisted group events still resolve their trigger.

Also within 7.2 (behavior only on existing optional response fields, following the v4.2 `Workspace.diskUsage` and intentd#1337 `metadata.initialMessage` precedents; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1359](https://github.com/intent-hq/intentd/pull/1359), [monorepo#3041](https://github.com/intent-hq/monorepo/issues/3041)): **`workspace.list` row slimming** (§5.1, §5.23) — list rows **stop serving** `tokenUsage` (all rows; the persisted tally stays detail-only: `workspace.get` keeps it, and usage readers use `workspace.getTokenUsage` + `workspace:tokenUsage-changed` as before) and **archived** list rows additionally **stop serving** `agentSummary` (active rows keep it; `workspace.get` serves it archived included), because a ~130-workspace list serialized past the 1 MiB outbound frame warning with `agentSummary` + `tokenUsage` carrying ~78% of the payload, most of it on archived rows.
The lite `workspace.subscribe` seq-0 snapshot rows (§6.9) inherit the `tokenUsage` omission (they already omitted `agentSummary`).
Both fields were optional (`skip_serializing_if`), so existing row decoders remain valid — on the slimmed rows they are simply never present anymore (absent, never `null`), and the slimming runs as a final pass over the merged list so enrichment-degraded rows are covered too.

Version 7.3 is an **additive** minor bump over 7.2: it adds the `mcp.testConnection` router method (§5.22.2) — a one-shot, stateless connection/auth probe of an HTTP/SSE MCP endpoint run **from the daemon host** (a single JSON-RPC `initialize` POST with optional caller `headers`, plus the stored `mcp.oauth.*` bag injected as the `Authorization` header when `serverName` names a server with a bag, no explicit `Authorization` header was supplied, and the probe `url` shares the saved server config's origin — scheme + host + port, so a saved server id cannot be paired with an arbitrary URL to exfiltrate its token; the bag never crosses the wire), returning `{ status: "connected"|"auth_required"|"error", statusCode?, errorMessage? }` — 401/403 → `auth_required`, any other status below 500 → `connected`, 5xx → `error`, and transport failures (unreachable / timeout) → `error` with no `statusCode` — so clients never contact MCP server URLs directly — 295 router methods, 334 total.

Version 7.4 is an **additive** minor bump over 7.3: it adds the `agent.listUserMessages` router method (§5.5; [intent-hq/intentd#1407](https://github.com/intent-hq/intentd/pull/1407)) — all **user-role** messages of one agent as lightweight index items, oldest→newest: `{ agentId, previewChars?, workspaceId? } → { agentId, items: [{ id, preview, createdAt, metadata? }], total }`, with `preview` the extracted plain text truncated to `previewChars` characters **inside SQLite** (default 300, server-clamped into [1, 2000]; lenient `opt_int` parsing — non-numeric values read as absent, floats truncate — unlike the strict v7.1 `aroundIndex` convention) and `metadata` the persisted `messageMetadata` passed through verbatim when present.
The index is deliberately unpaged; non-user rows are excluded in SQL and full `content` blobs never leave the database (the RPC cost contract).
An unknown `agentId` or a `workspaceId` mismatch is the not-found error (fail closed, same scope guard as `agent.getMessageBlock`) — 296 router methods, 335 total.

Also within 7.4 (additive event-payload field plus a new producer of existing attention surfaces, presence-detected per the convention below;
no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1418](https://github.com/intent-hq/intentd/pull/1418), [intent-hq/monorepo#3262](https://github.com/intent-hq/monorepo/issues/3262)): **empty-harness-wake recovery** (§6.6 empty-response recovery) — a harness-wake turn that opened but finalized with no meaningful content (every text/thinking block whitespace-only, no tool calls) is treated as a failed recovery, not a completion: redrive-eligible delegated agents get a system-origin recovery nudge enqueued (bounded by the shared consecutive-redrive streak), while root/user-facing or taskless agents — or a delegated one at the streak cap — get a **system-initiated** `"blocker"` attention request through the standard §5.5 attention surfaces (`agent:attention-requested`, paired `agent:updated`, persisted session `attentionRequest*` fields;
the first non-agent-called producer of those surfaces), and when recovery does not redrive, the wake `agent:idle` carries the additive `emptyWakeResponse: true` field (**omitted otherwise** — absent, never `false`;
prompt-turn idles never carry it).

Also within 7.4 (behavior only on existing optional response fields, following the v4.2 `Workspace.diskUsage`, intentd#1337 `metadata.initialMessage`, and intentd#1359 `workspace.list`-slimming precedents; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1422](https://github.com/intent-hq/intentd/pull/1422), [monorepo#3275](https://github.com/intent-hq/monorepo/issues/3275)): the **`agent.list` list-row preview cap** (§5.5) — every render-preview field on a list row (`lastAgentResponse`, `lastUserMessage`, `digest`, `lastToolUse`, `metadata.completionReport`) is bounded to `AGENT_LIST_PREVIEW_BUDGET_BYTES` (400 bytes per field, counted against the JSON-serialized size so escaping-heavy content cannot defeat the wire bound), extending the monorepo#2932 list-payload cost contract after real ~250-session workspaces served ~1.1 MB `agent.list` frames past the 1 MiB outbound warn.
String fields truncate char-boundary safe with no truncation flag (render previews, not data reads); an over-budget `lastToolUse.input` collapses to the same structure-preserving `cap_json_value` preview as the slim conversation projection, preserving the `{ name, input?, inputTruncated?, inputBytes? }` contract (`inputTruncated: true` stamped, `inputBytes` naming the ORIGINAL serialized size — a write-time value is kept — and `name` never touched; for this field the budget governs the input preview, whose serialized size lands within a small constant factor of 400 bytes with the envelope keys outside it — the string fields are strict).
Serve-time only, applied AFTER the intentd#786 live-turn preview overlay so live text is bounded like persisted text; `agent.get` / `agent.getSession` are untouched (the deliberate list/detail asymmetry) — string previews at full length, `lastToolUse` as the persisted preview still bounded by its write-time 2 KiB slim-projection budget, just never the list re-cap — and the §6.9 agent collection channel inherits the split (capped seq-0 snapshot rows, list-cap-free deltas).

Also within 7.4 (additive param arm on existing `imageBlocks` params, presence-detected per the convention below;
no method-catalog or response-shape change, so no version bump — [intent-hq/intentd#1446](https://github.com/intent-hq/intentd/pull/1446), [monorepo#3338](https://github.com/intent-hq/monorepo/issues/3338)): **image-reference blocks** (§5.5) — an `imageBlocks` entry may carry a v6.12 attachment-registry `attachmentId` reference in place of inline base64 `data` (`{ type: "image", attachmentId, mimeType? }`), accepted everywhere imageBlocks are accepted (`agent.sendMessage`, `agent.queueMessage`, `agent.editAndRegenerate`, `agent.create`, the `agent.update` patch, `workspace.create`'s `initialAgent`) under the same exactly-one-of-`data`/`attachmentId` rule as the v6.12 `fileBlocks` contract as it stood before 10.0 (`-32602` naming the block index, before any state change), with the reference additionally validated against the registry at the RPC seam (unknown id → `-32602` naming the id;
recorded size over 30 MiB → `-32602`, per reference and in aggregate across the array) and resolved to inline bytes daemon-side at prompt assembly, so the ACP receives the image exactly as an inline block while the persisted session/transcript rows keep the constant-size reference;
inline `data` entries are byte-for-byte unchanged.

Also within 7.4 (behavior only, no method-catalog or wire-shape change — the `attention` enum, every `workspace.*` result shape, and the `workspace:attention-changed` payload are untouched; so no version bump): **derived workspace `unread`** (§5.1 `attention`) — the served `unread` value on `workspace.list` / `workspace.get` / subscription rows is now DERIVED from the per-agent seen markers (any top-level non-background non-deleted session whose newest user/assistant message is an assistant message with `metadata.lastSeenMessageId` absent or ≠ `lastMessageId` — the v4.5/intentd#1039 client-side derivation, moved daemon-side) instead of served from the stored flag: a stored `review_required` still wins, archived rows keep the stored value, and a probe failure degrades to the stored value.
`agent.markSeen` (§5.5) now **settles** the workspace flag — advancing the LAST unread session's marker clears the stored legacy flag (guarded on `unread`) and emits ONE `workspace:attention-changed { none }`; partial reads and no-op calls stay workspace-silent — superseding its pre-existing "does NOT touch the workspace-level `unread` flag" contract, and `workspace.markSeen` becomes the mark-ALL composite: it advances every top-level session's seen marker through the same op (each emitting its own `agent:updated` marker event) before the legacy guarded clear, so workspace-seen and conversation-seen can no longer disagree.
The turn-end unread raise still writes the stored flag (the none→unread transition emit is unchanged).

Also within 7.4 (additive enum values plus an additive event-payload field, presence-detected per the convention below; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1462](https://github.com/intent-hq/intentd/pull/1462), [intent-hq/monorepo#3402](https://github.com/intent-hq/monorepo/issues/3402)): **mid-turn stream-stall advisories** (§6.5 `agent:stream:status`, §7) — the `agent:stream:status` `phase` vocabulary gains `stalled` and `resumed` alongside the five startup phases: while a `session/prompt` is in flight, silence of zero `session/update` traffic crossing the stall threshold (default 90s, `INTENTD_STREAM_STALL_MS` test seam) emits ONE `phase: "stalled"` / `level: "warn"` event carrying the additive `silentMs` field (u64, the measured silence in ms; present only on `stalled`), and the next `session/update` emits `phase: "resumed"` / `level: "info"` and re-arms the detector so a later stall in the same turn reports again.
Advisory only — the turn is never cancelled or failed (the 30-minute prompt idle timeout stays the sole terminal mechanism), a healthy turn emits neither phase, and older clients that only know the startup phases can ignore the new values (the payload shape is otherwise unchanged).

Also within 7.4 (behavior only, no method-catalog or wire-shape change — the `mcp.oauth.*` method shapes and presence-only redaction are untouched and the bag stays an opaque `tokenBag` param on the wire; so no version bump — [monorepo#3403](https://github.com/intent-hq/monorepo/issues/3403)): **daemon-side MCP OAuth token refresh** (§5.22.1) — the internal header-building consumer now best-effort recognizes optional bag fields (`access_token`, `token_type`, `expires_at` in epoch seconds or milliseconds, and the RFC 6749 §6 refresh metadata `refresh_token` / `token_endpoint` / `client_id` plus optional `client_secret` / `scope`) and, when the token is expired (60 s skew) with complete refresh metadata, refreshes it via a form-encoded `grant_type=refresh_token` POST before building the header, rewriting the stored bag on success (rotated `refresh_token` honored, `expires_at` recomputed from `expires_in` or removed when the response carries none);
refreshes are single-flighted per server id with a 60 s failure cooldown, and the whole path is fail-soft — any failure logs a warning (never token material) and falls back to the stored `access_token`, never an RPC error.
Bags without the recognized metadata behave byte-identically to before, and redaction semantics are unchanged (the bag still never crosses the wire).

Also within 7.4 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump): the `SettingDefinition` **`tokenImpact` annotation** (§5.12) — each `agentFeatures.*` catalog entry carries the optional `tokenImpact` string (an approximate, human-readable prompt-token cost of the gated surface, e.g. `"~620 tokens/session"`; `stateSnapshot` is per turn, `taskGraph` adds a variable per-completion-wake term), served on `settings.list` / `settings.get` definitions and **omitted** on unannotated entries (absent, never `null`), so clients render the dimmed cost hint next to the toggle when present and older daemons simply serve the previous shape.

Version 7.5 is an **additive** minor bump over 7.4: it adds **soft agent retirement** (§5.5) — the `agent.restore` router method (`{ agentId, workspaceId? } → { success, restored }`;
clears a session's `retiredAt` mark and returns it to service, with a non-retired target the documented no-op `restored: false`), the optional `includeRetired` boolean param on `agent.list` (default `false` — soft-retired sessions are excluded from the default read via an SQL-side filter;
`true` serves every row, retired ones carrying the additive presence-detected `retiredAt` field, which `agent.get` / `agent.getSession` always serve so clients can render a retired session's preserved conversation read-only), the `agent:retired` event joining the agent family alongside the now-actually-emitted `agent:restored` (both `{ agentId, agentName }`, retire additionally carrying `retiredAt` and the optional `reason`;
emitted only on actual transitions — idempotent re-retire and the no-op restore emit nothing), and the store migration `0102_agent_session_retired_at.sql`.
Retirement itself stays MCP-only per the §6.8 principle: the self-scoped `ws.agent.retire(reason?)` binding (gated by `agentFeatures.peerAgents`) SOFT-retires the CALLER's session — the row and its full conversation survive (still searchable), but the session is inert (rejecting sends, queueing, watches, retry, task assignment, and turn starts with a clear "agent is retired; restore it with agent.restore" `-32602`; queued entries park undrained; `agent.wakeOrCreate` treats a retired assignee as a stale assignment and spawns fresh; retired sessions are never resumed and never GC'd by the poisoned-session cleanup) until the user/FE restores it — there is no wire `agent.retire` and no MCP restore — 297 router methods, 336 total.

Also within 7.5 (additive request/response fields on the existing `specialist.*` methods, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1477](https://github.com/intent-hq/intentd/pull/1477)): **specialist picker metadata** (§5.11) — `SpecialistDef` gains the `role?` / `teamAgents?` / `icon?` fields, render-only metadata for client specialist pickers that is never consulted at delegation time.
`role` (the picker-orchestration enum: `"orchestrator"` powers the team-mode card, `"internal"` is excluded from the New Workspace modal's single-agent picker only, absent ⇒ standard) and `icon` (a free-form client-side avatar-design name) join the inherit-on-omit config-scalar fold (an omitted key inherits the lower tiers' effective value, an explicit `""` clears it); `create`/`edit` validate `role` to `"orchestrator"` | `"internal"` | `""` and `icon` to a string type (`-32602` otherwise), while reads stay lenient — an out-of-enum on-disk `role` is normalized to omitted (inherits), like an unparseable `teamAgents`, so `list`/`get` never serve a value the strict write validation would reject on echo-back.
`teamAgents` — the orchestrator's advisory team roster of specialist ids, backing the team-mode card — follows the `modelOptions` pattern: a single-line JSON-array frontmatter scalar of non-empty strings (`-32602` on any other wire shape) under the same 3-tier fold with `[]` as the explicit clear, a non-empty list overriding wholesale (entries never merge), and lenient reads (unparseable/non-array ⇒ omitted; unusable entries skipped; a non-empty all-unusable array ⇒ omitted, never a silent clear).
The v1.1 bundled specialists seed the metadata (`spec-writer` orchestrator + `teamAgents: ["implementor","verifier"]`, `implementor`/`verifier` internal, every file an `icon`) — the only frontmatter allowed to diverge between the v1 and v1.1 bundled copies.

Also within 7.5 (MCP bindings, settings-catalog entries, an additive metadata field, and a target-side behavior change only — no method-catalog or wire-shape change, so no version bump): **peer agents** (§5.5 "Peer agents") — the `ws.agent.spawnPeer(name, message, opts?)` MCP binding (removed within v8.1 — merged into `ws.agent.create` as the `topLevel: true` option; see below) spawns an INDEPENDENT co-equal top-level agent (depth 0, no parent linkage, no completion watch on the caller; sponsor preamble prepended to the delivered kickoff), stamping the additive presence-detected `metadata.sponsorAgentId` attribution field on the peer's `AgentLite`/`AgentSession` metadata (attribution only, never a parent linkage), guarded by the new `agents.maxTopLevelAgents` setting (§5.12; number, default 20, min 1, no unlimited value — the runaway-spawn cap on live top-level agents, enforced on the peer-spawn path only);
both `ws.agent.spawnPeer` and the co-shipped `ws.agent.retire` are feature-gated behind the new `agentFeatures.peerAgents` toggle (§5.12; boolean, default `false` — off unless opted in via settings), with `spawnPeer` additionally top-level-only at the sub-agent bridge;
and the SUB-1 sender auto-watch on `ws.agent.send` / `ws.agent.sendToTask` gains the target-side gate (§5.5 `agent.sendMessage`): the watch arms ONLY when the target is a child (parent linkage or delegation depth ≥ 1) or background agent — sends to top-level foreground targets (user-created coordinators, spawned peers) register no watch and omit the notified blurb.

Version 8.0 is a **breaking** major bump over 7.5: the **slim conversation projection becomes the wire default** (§5.5, §7.1; [intent-hq/monorepo#3410](https://github.com/intent-hq/monorepo/issues/3410)) — an absent / `null` `projection` on `agent.getConversation` and `chat.subscribe` now serves the slim projection (bounded `tool_use`/`tool_result`/`image` block bodies plus the intentd#1314 slim page byte budget) instead of full fidelity, so no unbudgeted read remains on the conversation surfaces and no consumer can pull multi-MB frames from them by omitting a param (`agent.getSession`, §5.5, still serves the session's full `messages` log and is the remaining known unbudgeted transcript read).
`projection: "slim"` remains accepted as an explicit no-op, any other value stays `-32602`, and full block bodies are read on demand via the v7.2 `agent.getMessageBlock`.
The agent-facing MCP conversation reads (`ws.agent.readConversation` and the app-mode variant) switch to the slim projection in the same change.
Supersedes the v7.1 "absent / `null` stays byte-identical" opt-in contract; follows the major-bump precedents (v3.0, v4.0, v5.0, v6.0) — a client that depended on absent-param full fidelity must move to `agent.getMessageBlock` for full bodies.
No method-catalog change — 297 router methods, 336 total.

Version 8.1 is an **additive** minor bump over 8.0: it adds the optional `projection` param on `note.list` (§5.2; [intent-hq/intentd#1508](https://github.com/intent-hq/intentd/pull/1508), [intent-hq/monorepo#3573](https://github.com/intent-hq/monorepo/issues/3573)) — full `note.list` responses scale with total workspace note content, so note-heavy workspaces tripped the 1 MiB outbound frame warning (observed 1,048,797 bytes).
Absent / `null` / `"full"` keep the full rows byte-identical to before — **full stays the default**, unlike the v8.0 conversation surfaces, because existing consumers (the iOS client) still read `content` off list rows; `"slim"` serves bounded listing rows with `content` omitted, replaced by `contentPreview` (the first 500 chars, char-boundary safe by construction) plus `contentLength` (total chars — Unicode scalar values, the same unit as the `note.listVersions` summaries' `contentLength` for the NUL-free content the daemon writes — `note.listVersions` uses SQL `LENGTH`, which stops at the first U+0000), every other Note field serializing exactly as the full row does; any other value is `-32602` (`projection must be "slim" or "full"`), never coerced.
Serve-time only — stored rows are untouched.
Older-daemon interop: pre-8.1 daemons read only `workspaceId` off `note.list` params and ignore unknown members, so sending `projection: "slim"` to a pre-8.1 daemon is silently ignored and serves full rows (never an error) — clients that need slim rows must gate on `protocolVersion` ≥ 8.1 (or detect `contentPreview` presence on the rows they get back).
No method-catalog change — 297 router methods, 336 total.

Also within 8.1 (MCP-surface-only reshaping — no method-catalog or wire-shape change, so no version bump;
[intent-hq/intentd#1520](https://github.com/intent-hq/intentd/pull/1520)): the v7.5 `ws.agent.spawnPeer` MCP binding is **removed** (no compatibility alias) and its behavior folded into `ws.agent.create` behind the new `topLevel: true` option (§5.5 "Peer agents") — same independent depth-0 creation (no parent linkage, no completion watch on the caller, sponsor preamble prepended to the delivered kickoff, `metadata.sponsorAgentId` attribution stamp) and the same `agents.maxTopLevelAgents` runaway-spawn cap, still feature-gated behind `agentFeatures.peerAgents` but now **arg-conditionally** (only `topLevel: true` calls are denied when the toggle is off;
plain `create` is never feature-gated) and restricted to **FOREGROUND top-level callers** — background callers are now denied in addition to sub-agents, stricter than the v7.5 binding — with `taskNoteId` rejected on the top-level path (task assignment stays a delegation concept).

Version 8.2 is an **additive** minor bump over 8.1: it extends the v8.1 projection to the note subscription channel — the optional `projection` param on `note.subscribe` (§6.9; [intent-hq/intentd#1526](https://github.com/intent-hq/intentd/pull/1526), [intent-hq/monorepo#3586](https://github.com/intent-hq/monorepo/issues/3586)) — the seq-0 snapshot and the `added`/`updated` delta re-reads serve full `Note` rows, so one giant note (or a note-heavy workspace) pushed note-channel frames past the 1 MiB outbound warning through a surface `note.list`'s v8.1 projection could not reach.
Absent / `null` / `"full"` keep the rows byte-identical to before — **full stays the default**, matching `note.list` (the v8.1 rationale: existing consumers still read `content` off the rows); `"slim"` fixes the slim projection for the subscription's lifetime, applying the same `note.list` slim row shape (`content` omitted, replaced by `contentPreview` — the first 500 chars, char-boundary safe by construction — plus `contentLength`; every other Note field serializing exactly as the full row does) to the seq-0 snapshot AND every `added`/`updated` delta, so snapshot and deltas agree and no note-channel frame class escapes the bound (`removedIds` carry only ids and need no projection); any other value is `-32602` (`projection must be "slim" or "full"`), never coerced — rejected at subscribe time, before any ack or snapshot.
Serve-time only — stored rows are untouched.
Older-daemon interop: pre-8.2 daemons read only `workspaceId` / `replaceGroup` off `note.subscribe` params and ignore unknown members, so sending `projection: "slim"` to a pre-8.2 daemon is silently ignored and serves full rows (never an error) — clients that need slim subscription rows must gate on `protocolVersion` ≥ 8.2 (or detect `contentPreview` presence on the snapshot rows they get back).
No method-catalog change — 297 router methods, 336 total.

Version 8.3 is an **additive** minor bump over 8.2: it adds the `agent.list` retired-bin read (§5.5;
[intent-hq/intentd#1523](https://github.com/intent-hq/intentd/pull/1523)) — the optional `retiredOnly?: boolean` param (default `false`) serves ONLY the workspace's soft-retired sessions (each row carrying `retiredAt`), via an SQL-side `retired_at IS NOT NULL` filter over the same summary projection as the active-only read, so handler cost stays O(rows returned) per the RPC cost contract (the `waitingOnHooks` / `waitingOnPrMonitors` idle-visibility overlays are skipped on this scope — retire cancels the owner's hooks and PR monitors, so retired rows always read empty), and EVERY `agent.list` response variant (default / `includeRetired` / `retiredOnly`) now carries the always-present `retiredCount` field — the number of soft-retired sessions in the workspace, one SQL `COUNT(*)` over the new partial covering index (migration `0104_agent_session_retired_index.sql`: an index-only scan over exactly the retired rows — O(retired rows), O(1) for the common empty-bin workspace) — so clients can render a collapsed retired bin from the count alone and fetch the rows only on expand.
`includeRetired: true` + `retiredOnly: true` together is contradictory → `-32602` (`includeRetired and retiredOnly are mutually exclusive`); both flags stay deliberately lenient on type — a non-bool value coerces to `false` (the documented `includeRetired` precedent), never `-32602`, unlike the v8.1 `note.list` `projection` convention.
The count is a second statement after the rows read with no snapshot isolation across the two, so a retire/restore landing between them can skew `retiredCount` off the returned rows by one — tolerated by design, since the paired `agent:retired` / `agent:restored` events (§6.5) let clients reconcile.
`includeRetired` (v7.5) is otherwise retained unchanged.
No method-catalog change — 297 router methods, 336 total.

Version 8.4 is an **additive** minor bump over 8.3: it caps the `git.status` wire response (§5.6; [intent-hq/monorepo#3635](https://github.com/intent-hq/monorepo/issues/3635)) — `files` is truncated to at most **5000 entries** per response, tracked changes (staged/modified/deleted/renamed…) preferred over untracked entries so real work is never pushed out of the list by untracked noise (relative order within each group preserved), and a truncated result carries the additive `filesTruncated: true` + `totalFiles` (the full pre-cap entry count) markers — both **omitted** on an untruncated result, so pre-8.4 clients and under-cap worktrees see the previous shape byte-for-byte.
The aggregate flags (`hasUncommittedChanges`, `hasUntrackedFiles`) are always computed over the **full** scan, never the truncated list, and the cap applies to the `git.status` wire projection only — the daemon-internal cached scan stays full-fidelity (auto-commit selection, accept-changes) and `git.changes` is deliberately uncapped.
Motivation: a worktree with ~100k untracked files (mid-build generated trees, nested worktrees) produced multi-megabyte `git.status` frames, far past the transport's 1 MiB outbound warn threshold.
No method-catalog change — 297 router methods, 336 total.

Also within 8.4 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1538](https://github.com/intent-hq/intentd/pull/1538), [intent-hq/intent#3682](https://github.com/intent-hq/intent/issues/3682)): the `models.list` catalog cache (§5.30) gains a **24-hour staleness threshold** (`MODELS_STALE_AFTER`) — superseding the v6.0 "cached entries are served indefinitely" policy (intentd#987, above): non-forced reads serve a cached entry while it is fresh (younger than 24 hours), and a probe now also runs on an **aged** entry (at or past the threshold), not just on a true cache miss or `forceRefresh: true`, so newly released provider models surface within a day;
a failed re-probe of an aged entry keeps serving the last-good list labeled `stale: true` + `warning` (an aged entry never degrades below its last-good state), an aged entry within the 60-second negative window keeps being served as the stale-labeled last-good list without re-probing, and entry age uses saturating subtraction so a future-stamped entry (clock skew) reads as age zero — fresh.
The negative cache, single-flight, cross-restart persistence, empty-success-never-cached, version-key invalidation, and `forceRefresh` semantics are unchanged.

Also within 8.4 (behavior only on an existing optional response field, following the v4.2 `Workspace.diskUsage`, v6.17 session-level `imageBlocks`, and intentd#1337 `metadata.initialMessage` list-row precedents; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1542](https://github.com/intent-hq/intentd/pull/1542)): the `metadata.initialMessage` strip is **extended from `agent.list` rows to the whole `AgentLite` projection** (§5.5) — `agent.get` rows stop serving it too, removing the intentd#1337 list/detail asymmetry: the full spawn-time first message was the last unbounded field in the `AgentLite` wire form, and no client reads it off agent rows (the FE is write-only at creation; iOS never references it).
The persisted `AgentSession.initialMessage` is untouched — `agent.getSession` keeps serving the full value (the one read-side surface), the write seams (`agent.create` / `agent.delegate` / `agent.update` / `workspace.create`) still accept and persist it, and `agent.wakeOrCreate` resumes from it unchanged.
The field was optional/presence-detected, so existing row decoders remain valid — on `AgentLite` rows it is simply never present anymore.
The §6.9 agent collection channel loses its snapshot/delta asymmetry for this field: seq-0 snapshot rows (`agent.list`) and `agent.get`-fed deltas now both omit it, so the snapshot+delta invariant holds without the former detail-field exception (§6.9).

Version 8.5 is an **additive** minor bump over 8.4: it adds agent liveness observability (§5.5, monorepo#3647) — the optional `includeInProgress` boolean param on `agent.getConversation` (absent / `null` / `false` byte-identical; non-boolean → `-32602`), which when `true` appends the in-flight turn's partial assistant message as a trailing `inProgress: true` row on the live-tail page; `AgentLite.lastActivity` overlaid mid-turn with the live-turn stream stamp; and `agent.diagnostics` rows keying `staleResponding` on that liveness-aware max plus the presence-detected `lastStreamActivityAt?`.
No method-catalog change — 297 router methods, 336 total.

Version 8.6 is an **additive** minor bump over 8.5: it adds the `system.requestUpdate` fast-path method (see the §5 fast-path catalog; [intent-hq/intentd#1546](https://github.com/intent-hq/intentd/pull/1546)) — no params, available on **both** UDS and WSS (unlike `system.shutdown` — a remote client is exactly who needs to trigger an update); the daemon signals its supervising `intentd-sitter` to run an immediate update check, returning `{ ok: true }`, or answers `-32603` with the reason when it is not sitter-supervised.
Method catalog grows by one fast-path method — 297 router methods, 38 fast-path, 337 total.

Also within 8.6 (behavior plus additive keys on the opaque `event_notification` `messageMetadata` payload, presence-detected per the convention below; no method-catalog or wire-shape change, so no version bump): the **monitoring-idle advisory wake** (§Completion-watch persistence, agent-aux) — a live `agent:idle` whose completion-watch delivery is deferred SOLELY because the child owns active background hooks (§5.40) and/or active PR monitors (§5.42) now delivers a one-time **advisory wake** per (parent, child) continuous waiting period to each of the child's watchers instead of deferring in silence (motivating case: PR monitors carry no TTL, so an ungrouped parent could otherwise wait forever with no signal).
Ungrouped watches are CONSUMED by the advisory — durably queued under the stable `advisory-wake:<watchId>` message identity, the watch then retired WITHOUT a completion/failure record, so a watcher must re-arm `ws.agent.watch` for the child's genuine completion; grouped `after_all` memberships receive an informational advisory and stay armed (the child still does not count as settled; group settlement semantics unchanged).
Dedup rides a persisted per-pair marker (the `advisory_wake_delivery` table; shared by both watch shapes), so subsequent monitoring idles in the same continuous waiting period defer silently as before; the period ends — and the marker clears — when the child starts a real turn (best-effort by-child clear at turn start, so a child that resumes work and later stalls monitoring-idle again opens a new period and a re-armed watch hears a fresh advisory) and, as a backstop, at the child's genuine completion/failure/deletion settlement (by-child clear, watch or no watch; the per-watch clears remain as idempotent covers — wake delivery for ungrouped, settlement record for grouped).
The ungrouped marker write and watch retirement commit in one transaction after the wake is durably queued, and a failed ungrouped advisory delivery schedules the per-child delivery retry (idempotent under the stable `advisory-wake:<watchId>` identity).
Advisory wakes carry `watchStillArmed` (`false` on the ungrouped shape — the watch was just consumed; `true` on the grouped shape), `childExternallyWaiting: true`, and the `waitingOnHooks` (`{ hookId, name, nextRunAt?, expiresAt? }`) / `waitingOnPrMonitors` (`{ monitorId, repo, prNumber, title? }`) arrays enumerating what the child is waiting on.
Live idles only: registration-time reconciliation, daemon-restart rehydration, and the hook/monitor terminal-transition redelivery backstops never fire the advisory — with one exception: a live monitoring idle whose advisory was suppressed solely by the busy-slot interim probe ([monorepo#1297](https://github.com/intent-hq/monorepo/issues/1297)) records advisory-pending provenance on the interim-skip marker, and the worker-exit redelivery heals it — the owed advisory still delivers exactly once per waiting period.
(The ungrouped consume-and-re-arm contract was later superseded within 9.3 — advisories never consume watches; see below.)

Also within 8.6 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intent#3796](https://github.com/intent-hq/intent/issues/3796)): `thoughtTokens` becomes a **disjoint counter by storage convention** — providers whose wire report is a subset of `outputTokens` (codex; grok already normalized at its `_meta.usage` parse, intentd#1567) have the subset carved out of `outputTokens` at ingestion (`output − thought`, saturating) at both accounting seams (the §5.23 session tally and the §5.36/§5.39 stats buckets), so all five stored counters are disjoint, the `stats.getUsage` `byModel` / `byProvider` "total tokens" ranking (§5.36) keeps summing all five counters (monorepo#1635) and is now correct for every provider, and clients may sum all five counters freely (§5.23, §5.36, §5.39).
Codex rows recorded before the carve-out shipped retain the subset shape (no backfill), so historical codex totals may over-count reasoning slightly.
The §5.23 source-surface misattribution is corrected in the same change — `thoughtTokens` rides the end-of-turn ACP `PromptResponse.usage` report, not the `usage_update` notification (which carries only `used`/`size`/`cost`).
Every wire shape is unchanged (the counter is still served, omitted-when-zero semantics untouched); only the ingestion normalization and the documented sum convention moved.

Also within 8.6 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intent#3797](https://github.com/intent-hq/intent/issues/3797)): the `AgentLite` **`contextUsage?` field** (§5.5) — `{ used, size, updatedAt }`, the latest ACP `usage_update` notification's context-window occupancy for the agent's live session (`used` tokens currently in the window vs. the model's `size`, stamped `updatedAt` RFC-3339), served on `agent.list` / `agent.get` rows.
Latest-wins per live session, held in-memory only (a daemon restart, session recreate, or the session's deletion drops it), **omitted** until a live report exists (absent, never `null`), and deliberately disjoint from the §5.23 token tallies — occupancy is a UI signal, not a billing counter.

Version 8.7 is an **additive** minor bump over 8.6: it adds the always-present `updateSupported` boolean to the `system.status` result (§5.7; [intent-hq/intent#3875](https://github.com/intent-hq/intent/issues/3875), [intent-hq/intentd#1582](https://github.com/intent-hq/intentd/pull/1582)) — `true` exactly when the daemon is sitter-supervised (the same pidfile + parent-verification check `system.requestUpdate` performs before signaling, evaluated signal-free at read time; always `false` on platforms without Unix signals), so clients can proactively gate Update affordances instead of probing `system.requestUpdate` for its `-32603`.
A read-time hint, not a delivery guarantee — supervision can change between the status read and a later `system.requestUpdate`.
Always present on 8.7+ daemons, absent on older ones — clients detect it by **presence**, not by protocol version.
No method-catalog change — 297 router methods, 38 fast-path, 337 total.

Also within 8.7 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1587](https://github.com/intent-hq/intentd/pull/1587), fixes [intent-hq/intent#3883](https://github.com/intent-hq/intent/issues/3883)): **combined flush of parked archive notices** (§5.1 archive active-work teardown / auto-unarchive, §5.5 Queued-message flush) — under the `"all"` flush mode, a user `agent.sendMessage` into an archived workspace whose queue holds parked ready-to-send entries (hook / PR-monitor archive-cancellation wakes) converts to a user-origin enqueue + drain kick instead of a direct turn, so ONE combined provider turn carries the parked entries FIFO ahead of the user message with the trailing one-shot unarchive prompt notice (the auto-unarchive happens at the same turn-start choke point as before);
the drain's archived gate gains the matching **time-tightened user-origin exemption** — only a ready user-origin entry queued at or after the archive (`queuedAt >= archivedAt`) releases the park, so a pre-archive parked user entry stays parked (no re-kick can immediately unarchive a freshly archived workspace) until manual unarchive or a new post-archive user message flushes it along.
The empty-queue direct send, `"systemOnly"`/`"off"` modes, and the Error-session direct fresh-send recovery are byte-for-byte unchanged.

Also within 8.7 (additive Hook wire fields plus MCP-only schedule params, presence-detected per the convention below; no method-catalog or existing-wire-shape change, so no version bump — [intent-hq/intentd#1586](https://github.com/intent-hq/intentd/pull/1586)): **hook schedule kinds** (§5.40) — `ws.hook.schedule` accepts exactly ONE of `delayMs` | `cron` | `runAt`: `cron` is a recurring standard 5-field cron expression evaluated in UTC (next fire recomputed from the expression after every run — natural ticks, `hook.runNow`, and the perpetual dispatch re-arm alike; an expression exhausted after a run expires the hook, owner woken), with `ttlMs` defaulting to and capped at 7 days instead of the 24-hour `delayMs` cap;
`runAt` is a one-shot fire at a future RFC3339 timestamp (normalized to UTC) whose expiry is implied — `expiresAt` = fire time + a fixed 1-hour grace window, with an explicit `ttlMs` and `perpetual: true` both rejected — and after the fire the hook retires regardless of outcome (a dispatching run via the normal `dispatched` path, a non-dispatching fire as `expired` with a distinct timer-fired wake; `hook.runNow` fires the one shot early and retires it the same way).
The Hook shape gains the presence-detected `cron?` / `runAt?` fields (each present only on a hook of that kind; `delayMs` serializes as `0` for the new kinds, and the additive nullable migration `0107_hook_schedule_kinds.sql` leaves pre-existing rows reading back with both absent), restart rehydration is kind-aware (`cron`/`runAt` rows resume to their absolute persisted deadline, overdue ⇒ immediate run), and `delayMs` hooks are byte-for-byte unchanged on the wire.

Also within 8.7 — and a **method-catalog change** — **pending-proposal tracking + resolution** (§5.5 "Pending proposals", §7.1;
[intent-hq/intentd#1580](https://github.com/intent-hq/intentd/pull/1580), [intent-hq/intentd#1581](https://github.com/intent-hq/intentd/pull/1581)): when a turn persists lifted proposal resource blocks (§7.1), the daemon records `{ proposalId, messageId }` entries (identity `applyToolCallId ?? preview.title` — the same identity `proposal_resource_uri` encodes) in the ordered `pendingProposals` session-metadata list — a set with newest-wins dedupe by `proposalId` (unlike the single-slot question marker, multiple proposals across turns pend together), covered on the interruption flush and reconciled after `agent.replaceMessages` / `agent.editAndRegenerate` transcript swaps (surviving entries remapped to the newest post-swap carrying row;
entries whose block no longer exists dropped;
resolved entries never re-added) — lifted into the `AgentLite` `metadata` projection (`agent.list` / `agent.get`) as the presence-detected `pendingProposals?` field (omitted when empty) with `agent:updated` emitted on change;
and the new `agent.resolveProposal` router method (§5.5) records the user's Apply/Dismiss resolution (`{ workspaceId, agentId, proposalId, outcome: "applied" | "dismissed", detail? }` → `{ success, proposalId, outcome }`): it persists `proposalId → outcome` in the `proposalResolutions` metadata map (also lifted, presence-detected, capped at 100 entries with oldest-evicted retention), removes the pending entry (resolution recorded FIRST, so a failure between the two writes converges on retry), emits `agent:updated` carrying both fields, and delivers a system-origin notice to the model on BOTH outcomes — carrying `messageMetadata { type: "proposal_resolved", source: "system", proposalId, outcome }` and naming the proposal by its `preview.title` recovered from the carrying message (fallback: the id) — mirroring the `agent.dismissQuestions` notice mechanics (idle → immediate turn, busy → promoted to the queue front with `interruptPriority: true`;
fail-soft) and idempotent on re-resolution (echoes the persisted outcome, no duplicate notice or event).
The Apply itself stays client-driven — the daemon executes nothing on `outcome: "applied"`; and unlike pending questions there is NO delivery hold — pending proposals never park automatic deliveries.
Method catalog grows by one router method — 298 router methods, 38 fast-path, 338 total.

Version 8.8 is an **additive** minor bump over 8.7: it moves the **agent-lock computation into the daemon** (§5.19; previously a client-side derivation) — the new `file-tracking.getAgentLocks` router method (`{ workspaceId } → { autoCommitEnabled, lockedAgentIds: string[], lockedFilePaths: string[] }`; the hydration read) and the new `changes:agent-locks` event in the `changes` family (§6.5; same payload plus `workspaceId`, self-sufficient per §6.7).
An agent is **locked** — its files must not be manually staged/reverted because a manual git operation would race the daemon's auto-commit — when the workspace's effective auto-commit is enabled (§5.1 `workspace.getAutoCommit` resolution), the agent owns at least one `unstaged`/`staged` tracked change (§5.19), and it is actively working (running a turn, or its linked task note is not `complete`/`cancelled`; retired/deleted sessions never lock); `lockedFilePaths` is the union of the locked agents' working-stage paths, both arrays sorted and deduplicated, and store failures degrade to the empty (unlocked) snapshot.
The event is published by a daemon recompute worker subscribed to the agent-lifecycle, task-status, auto-commit-policy, and tracked-change event families (debounced ~500 ms per workspace) and only when the snapshot actually changed — an unchanged recompute is never re-emitted.
No frozen method-catalog count change — like the rest of the hyphenated `file-tracking.*` namespace, the method was then outside the golden catalog counts, which stayed 298 router methods, 38 fast-path, 338 total (the namespace is inside the counts as of 10.1 — see below).

Version 9.0 is a **breaking** major bump over 8.8: it **removes** the `system.importLegacy` fast-path method (UDS-only; added in v2.2 — see the §5 fast-path notes) — the legacy per-directory workspace importer is retired outright with no replacement ([intent-hq/intentd#1616](https://github.com/intent-hq/intentd/pull/1616)): the same change deletes the importer engine behind the method along with the `intentd import-legacy` CLI subcommand, the first-boot auto-import hook, and the `intentd import --from` userData-migration CLI.
Calling the removed method now returns `-32601` (Method not found).
Follows the v3.0 / v5.0 / v6.0 removal precedents — a retired method is deleted outright with a major bump rather than deprecated in place.
Method catalog shrinks by one fast-path method — 298 router methods, 37 fast-path, 337 total.

Also within 9.0 (additive response fields, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1622](https://github.com/intent-hq/intentd/pull/1622), [intent-hq/monorepo#4058](https://github.com/intent-hq/monorepo/issues/4058)): the **`git.status` upstream-tracking fields** (§5.6) — `hasUpstream` (boolean, always present: whether `refs/remotes/origin/<branch>` exists) and `unpushedCount?` (the `upstream..HEAD` commit count, always equal to `ahead`; present even at `0` when the upstream exists, **omitted entirely** when there is none — absence distinguishable from zero), so clients can tell a never-pushed branch from one that is even with its upstream (both previously read `ahead: 0, behind: 0`);
a detached or unborn HEAD reports `hasUpstream: false` with `unpushedCount` omitted, both fields are computed from the same repository read the method already performs (no new cost class), and pre-#4058 clients see the previous shape byte-for-byte.

Version 9.1 is an **additive** minor bump over 9.0: it **restores** the `system.importLegacy` fast-path method (UDS-only — see the §5 fast-path catalog), reverting the v9.0 removal ([intent-hq/intentd#1626](https://github.com/intent-hq/intentd/pull/1626)) — the same change restores the importer engine behind the method along with the `intentd import-legacy` CLI subcommand, the first-boot auto-import hook, and the `intentd import --from` userData-migration CLI.
Because the v9.0 removal had already shipped in a release, re-adding the method is **additive** over 9.0 — a minor bump rather than a rollback of the version constant; the v9.0 entry above stands as history.
The method's contract is byte-identical to its pre-9.0 shape (v2.2 semantics; §5 fast-path catalog, §9 `-32001` UDS-only guard).
Method catalog grows back by one fast-path method — 298 router methods, 38 fast-path, 338 total.

Version 9.2 is an **additive** minor bump over 9.1: it adds the optional `gitRootId` param on `git.agentCommit` (§5.6; monorepo#2053 follow-up) — the first **write** to join the v6.15 registered-git-root scoping convention: when set, the commit targets the registered secondary root instead of the workspace worktree, resolved under the same rules as the six root-scoped reads (an unknown id and a foreign-workspace id both fail `-32602` with the identical `Unknown git root: <id>` message; an empty or whitespace-only value is treated as absent, and omitting it reproduces the primary-worktree behavior byte-for-byte).
The commit-set selection applies with one root-specific restriction — the file-tracking attribution pipeline (§5.19) only observes the primary worktree, so an agent-initiated root commit without explicit `files` is refused (`-32603`) rather than sweeping the root — and the emitted `git:commit` / `changes:git-status` events carry the additive `gitRootId` field on root-targeted commits only (primary-worktree payloads are byte-identical).
A primary-target commit whose explicit `files` match nothing but exist under a registered root fails with a remediation hint naming that root and suggesting `gitRootId`.
No method-catalog change — 298 router methods, 38 fast-path, 338 total.

Version 9.3 is an **additive** minor bump over 9.2: it adds the `host.providerTestPrompt` fast-path method (§5.14; [intent-hq/intentd#1657](https://github.com/intent-hq/intentd/pull/1657)) — one live end-to-end ACP prompt (`"say hello"`) against a provider's adapter, the only conclusive auth check for providers that serve local probes uncredentialed and fail only at `session/prompt` (claude-code).
Success is a bare `{ ok: true }` (any successfully completed turn passes; the answer is never surfaced) and **promotes** the cached `host.providerAuthStatus` verdict to a hard `true`; failures are structured `{ ok: false, reason, message }` with `reason` ∈ `unsupported | not-installed | spawn-failed | auth-required | busy | timeout | error` — never a wire error once the provider id is known (only an unknown `providerId` is `-32602`) — and an `auth-required` failure **demotes** the verdict to a hard `false`, the same seam as the runtime spawn/prompt auth mapping (intentd#1650).
`providers.catalog` rows (§5.38) gain the always-present `supportsTestPrompt` boolean — `false` only for `unsloth`, whose first prompt can trigger a very long model download/load cycle; calling the RPC for such a provider answers the structured `unsupported` result without resolving or spawning anything.
Method catalog grows by one fast-path method — 298 router methods, 39 fast-path, 339 total.

Version 9.4 is an **additive** minor bump over 9.3: it adds the optional `identity` object on `host.providerAuthStatus` response entries (§5.14; [intent-hq/intentd#1685](https://github.com/intent-hq/intentd/pull/1685)) — `{ "email"?, "orgName"?, "subscriptionType"? }`, each field an optional string, captured from the `claude auth status` JSON verdict and **omitted entirely** when the provider supplies no identity (every provider except `claude-code` today), so identity-less entries keep the previous shape byte-for-byte.
Identity rides the cached verdict entry under the existing TTL/epoch semantics: a `host.providerTestPrompt` promotion to a hard `true` preserves the identity captured by the CLI probe, while a demotion to a hard `false` clears it.
No method-catalog change — 298 router methods, 39 fast-path, 339 total.

Also within 9.4 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1695](https://github.com/intent-hq/intentd/pull/1695)): the **unconditional loopback bind** (§1.1, §4 `server.bindAddress`) — the WSS listener always binds `127.0.0.1` in addition to the configured `server.bindAddress` set (appended at boot and on every runtime listener start unless the set already carries `127.0.0.1` or an unspecified `0.0.0.0` / `::` bind; the persisted setting is left untouched), so a LAN-only bind still serves local clients and the tunnel sidecar's loopback forward, and `system.status` `localIps` reports `127.0.0.1` alongside a specific bind; the pairing host sets are unaffected (they already filter loopback out).

Also within 9.4 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1700](https://github.com/intent-hq/intentd/pull/1700), [intent-hq/intent#3789](https://github.com/intent-hq/intent/issues/3789)): the **`isBackground?` flag on `agentSummary.agents[]`** entries (§5.1 `WorkspaceAgentInfo`) — the session's persisted background flag, the same value surfaced as `metadata.isBackground` on `agent.list` / `agent.get` loads (§5.5), **omitted** when `false` (never `false` on the wire), so clients can gate background agents from the workspace summary alone (the HUD's needs-attention / failed rows) instead of waiting for the full session hydration; foreground rows and pre-#3789 payloads keep the previous shape byte-for-byte.

Within 9.3 (behavioral tightening, no method-catalog change — [intent-hq/monorepo#3044](https://github.com/intent-hq/monorepo/issues/3044)): every `model`-bearing param is now a **bare** model id — a compound `provider:model` value is rejected with `-32602` naming the offending param, before any side effect, at every seam that accepts a model (`workspace.create` `initialAgent.model`, `agent.create` / `agent.delegate` (top-level and per-`tasks` entries) / `agent.wakeOrCreate` / `agent.editAndRegenerate` / `agent.setModel` / `agent.enhancePrompt` / `agent.completeOnce`, specialist `modelOptions` writes (`modelOptions[<i>].model`), and the model-valued settings keys — [intent-hq/intentd#1647](https://github.com/intent-hq/intentd/pull/1647)). The default provider is the dedicated `model.defaultProvider` settings key ([intent-hq/intentd#1648](https://github.com/intent-hq/intentd/pull/1648)); the deprecated `providers.active` is never consulted and a one-time boot migration carries it into `model.defaultProvider` and strips it from `config.toml` ([intent-hq/intentd#1658](https://github.com/intent-hq/intentd/pull/1658)). Legacy compound values already persisted split on read (settings [intent-hq/intentd#1651](https://github.com/intent-hq/intentd/pull/1651); specialist frontmatter [intent-hq/intentd#1654](https://github.com/intent-hq/intentd/pull/1654)) and a one-time store migration splits stored session ids ([intent-hq/intentd#1653](https://github.com/intent-hq/intentd/pull/1653)). The positional last resort (falling back to the first registered provider) is removed: resolution that falls through entirely now fails loudly with `-32602` (`no default provider/model is configured …`).

Also within 9.3 (behavior only, no method-catalog or wire-shape change — [intent-hq/intentd#1656](https://github.com/intent-hq/intentd/pull/1656), [intent-hq/intentd#1672](https://github.com/intent-hq/intentd/pull/1672)): **bind-aware advertised routes and loopback-free pairing hosts** (§5 `system.status` routing fields, `pairing.getInfo`, `server.pairingInfo`) — `system.status` `localIps` names only addresses the running WSS listener actually answers on (a specific bind advertises exactly its addresses, loopback included; an unspecified bind falls back to the enumerated local addresses; **empty** with no live TCP listener, superseding the historical full enumeration), the pairing host sets (`pairing.getInfo` `hosts`, `server.pairingInfo` `localIps`) **never contain loopback** even when explicitly bound, and `pairing.getInfo` gains the **no-dialable-route** error path: a loopback-only bind with no active tunnel now errors (`-32603`, no `error.data`) with remediation guidance instead of returning a success payload advertising loopback, while with the tunnel up it pairs **hostless** (empty `host=` URI param; the `tc=` route carries the connection). The wire shapes are unchanged (`localIps`/`hosts` were already arrays and the error rides the existing `-32603` envelope) — only the served values and the new error path changed, so clients that dialed previously-advertised loopback entries must handle the error/empty forms.

Also within 9.3 (behavioral change on additive wake metadata, no method-catalog or wire-shape change — [intent-hq/intent#4254](https://github.com/intent-hq/intent/issues/4254)): **monitoring-idle advisories no longer consume watches** (§Completion-watch persistence, agent-aux) — the ungrouped advisory wake now leaves the watch armed (same id) for the child's genuine completion/failure/deletion, matching the grouped shape, so `watchStillArmed` is `true` on BOTH advisory shapes (superseding the v8.6 `false`-on-ungrouped contract) and the wake text names `ws.agent.unwatch` as the opt-out instead of instructing a re-arm. The stable message identity gains the triggering idle event's id as a per-period discriminator (`advisory-wake:<watchId>:<eventId>`) because the armed watch keeps its id across waiting periods; the retirement transaction is gone — the shared once-per-period marker is recorded best-effort after the wake is durable, with one duplicate advisory as the accepted worst case for a failure between the two. Ask-registered completion-only watches (the chief `ws.app.agents.ask` shape) skip advisories entirely — they wait strictly for terminal settlement and neither consult nor write the period marker. A failed ungrouped advisory delivery still leaves the watch armed and schedules the per-child delivery retry.

Also within 9.4 (behavior only, no method-catalog or wire-shape change — [intent-hq/intent#4255](https://github.com/intent-hq/intent/issues/4255)): **linked checkboxes are projections of the task note** (§5.4 "Linked checkboxes are projections of the task note", §6.5 `note` / `task` rows) — a checkbox line linking a task note (`[label](intent://local/task/{id})`) now derives its marker from the task's metadata status: every task-note status write (`task.updateNoteStatus`, `task.markAsTask`, `task.assignAgent` — a closed set: the MCP attention bindings `ws.agent.reportToParent` / `ws.agent.requestDiscussion` / `ws.agent.reportBlocker` move the caller's linked task through the `task.updateNoteStatus` writer, and `agent.delegate` / `agent.wakeOrCreate` assign through `task.assignAgent`) **materializes** the status onto every linked line in the workspace — the task note itself included when it contains a line linking itself — (`complete` → `[x]`, `in_progress` → `[/]`, any other status → `[ ]`; one `note:updated` per rewritten parent note, nothing for a parent whose markers already matched), and `task.updateStatus` / `task.update` on a linked line are **redirected** to the task note (`done` → `complete`, `in-progress` → `in_progress`, `todo` reopens `complete`/`in_progress` to `not_started` and leaves the detailed `[ ]` statuses untouched), emitting the ordinary `task:status-changed` + `task:ready-tasks-changed` pair on an actual transition with the marker following via materialization. Dangling links and links to non-task notes keep the raw checkbox write. Request/response shapes of all five methods are byte-for-byte unchanged; only the persisted markers and the event stream differ.

Also within 9.4 (additive response field, presence-detected per the convention below; no method-catalog change, so no version bump — [intent-hq/intentd#1708](https://github.com/intent-hq/intentd/pull/1708)): `server.pairingInfo` (and `server.rotateToken`, which returns the same shape) gains the `availableIps` **bind-candidate set** (§5 fast-path catalog) — every non-loopback IPv4 address the machine could listen on, enumerated with the same interface filters as the unspecified-bind `localIps` fallback (virtual/container interfaces skipped, deduplicated) and **not narrowed by the current bind set**, so a daemon locked to loopback still reports its LAN/tailnet addresses and clients can offer a `server.bindAddress` picker without a second enumeration surface; loopback is never listed (clients render it themselves), IPv6 is not enumerated, and `localIps` semantics are unchanged.

Also within 9.4 (additive enum value on an existing field, per the `displayStatus` precedent — clients degrade unrecognized values neutrally; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1697](https://github.com/intent-hq/intentd/pull/1697)): the `Workspace.displayStatus` rollup (§5.1) gains **`pr_queued`** — the active/latest PR sits in the forge's merge queue — derived from a linked open PR's REST `mergeable_state == "queued"` or an ACTIVE PR monitor's snapshot `requirements.isInMergeQueue == true` (never for drafts); it sits on the same step-4 rung as `pr_ready`/`pr_open` and outranks `pr_ready`, while the attention axes and a running agent keep their precedence.

Version 9.5 is a **minor** bump over 9.4 that **retires the question-hold delivery gate** (§5.5 "Pending questions"; [intent-hq/intentd#1710](https://github.com/intent-hq/intentd/pull/1710)) — the only wire change is the disappearance of a presence-detected additive result flag, so it rides a minor bump rather than the major-bump method-removal precedents.
From v2.8 through v9.4, a pending structured-question set (the persisted `pendingQuestionsMessageId` marker, minus the dismissal marker) parked every **automatic** delivery to the asking agent — MCP `ws.agent.send` / `ws.agent.sendToTask`, A2A and parent/subscription wakes, `agent.wakeOrCreate` context messages, drained automatic queue entries, `priority: "interrupt"` sends included — in its queue with the additive `heldForQuestions: true` result flag until the user answered or dismissed.
Those deliveries now proceed while the marker is set (an idle asking agent starts the turn immediately; a busy one queues under the ordinary busy rule; interrupts preempt as usual), and the queue drain no longer skips automatic entries, so `heldForQuestions` is never produced and is **removed from the wire** — the `agent.sendMessage` / `agent.sendToTask` result unions lose that member — and the MCP `ws.agent.send` / `ws.agent.sendToTask` `delivery` classification shrinks to `"delivered" | "queued"` (the `"held"` outcome is gone).
The monorepo#1791 FIFO conversion of a user send past a hold-parked backlog is gone with the hold; its archived-workspace sibling (intentd#1587, §5.1) stands, and the archived-workspace park is now the only origin-aware delivery gate.
The pending-question **marker lifecycle is unchanged**: the turn-end set / empty-string clear, the `question_answers` answer intake, `agent.dismissQuestions` (+ its system-origin notice and `agent:updated` echo), the newest-set-supersedes rule, the transcript-swap re-derivation, the `needs_attention` displayStatus derivation (§5.1 step 2), the lifted `metadata.pendingQuestionsMessageId?` projection, and the `numQuestionsAsked` snapshot field all behave exactly as before — the marker simply survives automatic deliveries and the agent's replies to them.
`agent.diagnostics` loses the corresponding exemption: a stale automatic queue entry is flagged `stale-queue-entry` even while questions are pending.
No method-catalog change — 298 router methods, 39 fast-path, 339 total.
Clients that branched on `heldForQuestions` or `delivery: "held"` should drop those branches.
Also within 9.5 (behavior only, no method-catalog or wire-shape change — responses stay redacted; so no version bump — [intent-hq/intentd#1730](https://github.com/intent-hq/intentd/pull/1730), fixes [intent-hq/intent#1181](https://github.com/intent-hq/intent/issues/1181)): the **`mcp.servers.update` placeholder-preserve rule** (§5.22) — the incoming `env`/`headers` are merged over the stored config per key: the `********` redaction placeholder **keeps the stored value** (dropped when the stored config has no such key), any other literal sets/replaces it, and an absent key deletes it — so the natural `list` → edit → `update` round trip no longer clobbers stored secrets with the placeholder (the merged config is what is persisted and what the restart probes with); `mcp.servers.create` rejects a placeholder value with `-32602`, since there is no stored secret to resolve it against.

Also within 9.5 (additive MCP tool-result field, presence-detected per the convention below; no method-catalog or router wire-shape change, so no version bump): the `ws.agent.snapshot()` digest gains **`tasks`** (§5.5 "Per-turn agent state snapshot"; [intent-hq/intentd#1712](https://github.com/intent-hq/intentd/pull/1712)) — an object keyed by the wire `snake_case` task status (`not_started`, `waiting`, `discussion_needed`, `blocked`, `in_progress`, `review_required`) mapping to the count of task notes in that status across the **whole workspace** (any parent, archived included — the same population as `task.list`'s `tasks` membership, not the spec-linked `taskStats` rollup). Terminal `complete` / `cancelled` and zero counts are never listed and the whole field is omitted when nothing qualifies, so a non-empty `tasks` alone makes an otherwise-trivial snapshot non-trivial and forces the per-turn `current ws.agent.snapshot() => {json}` injection line; the count is one GROUP BY aggregate over the task-status column (no note bodies read) and best-effort (a store failure reads as empty rather than failing the snapshot build). The trivial-snapshot rule and every other snapshot field are unchanged.

Version 9.6 is an **additive** minor bump over 9.5: it adds the `github.issues.get` router method (§5.27) — the single-issue read `{ owner, repo, number }` → `{ issue: GithubIssue }` over `GET /repos/{owner}/{repo}/issues/{number}`, the issue counterpart of `github.pulls.get`, backing the FE's GitHub link hover card. Within 9.6 (populated existing fields, presence-unchanged): the `GithubIssue` DTO served by `github.issues.get` / `github.issues.list` / `github.issues.search` now carries the real `user.login`, `createdAt`, and `updatedAt` from the GitHub payload instead of the empty-string placeholders emitted before (the keys were always present, so the wire shape is unchanged); `user.avatarUrl` / `user.htmlUrl` remain `""` and `labels` / `comments` remain the shape-preserving `[]` / `0` defaults. Method catalog grows by one router method — 299 router methods, 39 fast-path, 340 total.

Version 9.7 is an **additive** minor bump over 9.6: it adds the `workspace.localChanges` router method (§5.1) — the local git work that archiving or deleting a workspace would lose or orphan, aggregated in one round-trip over the primary worktree and every registered secondary git root so the single-workspace archive/delete warning can list it (bulk flows never call it). The result is `{ roots: [...], hasUnpushedCommits, hasUncommittedChanges }` with one row per evaluated root — the primary worktree first, **skipped** when the workspace has no daemon-owned checkout (`isRemote` or `skipWorktree` — the skip-worktree "primary" is the user's own main checkout, which archive/delete never removes) or its worktree is not a git repository; then every registered secondary root in `gitRoot.list` order, **always** evaluated since registered roots are host-local by construction — each carrying `kind` (`"primary"` \| `"secondary"`), `gitRootId` (secondary only), `path`, `branch?` (omitted on a detached/unborn `HEAD`), `hasRemoteRefs`, `unpushedCount` (**remote-ref-relative**: commits reachable from `HEAD` but from **no** `refs/remotes/*` ref, saturating at 1000 — exact for never-pushed branches, unlike the upstream-relative `git.status` `ahead` / `unpushedCount`; commits behind a squash-merged branch whose remote ref was pruned still count, and a repo with no remote refs at all reports its whole history with `hasRemoteRefs: false`), `uncommittedCount` (distinct paths in the `git.status.files` entry set), and `error` only when the root could not be read (counts then `0`; a per-root failure never fails the call, and a primary whose `.git` exists but cannot be read is an `error` row rather than being skipped). The two booleans are ORs over the rows; a workspace with nothing evaluable answers empty `roots` with both `false`. Unknown workspace → `-32602`. Method catalog grows by one router method — 300 router methods, 39 fast-path, 341 total.

Also within 9.7 (additive manifest / archive fields, presence-detected per the convention below;
no method-catalog or router wire-shape change, so no version bump — [intent-hq/intentd#1727](https://github.com/intent-hq/intentd/pull/1727), fixing [intent-hq/intent#4219](https://github.com/intent-hq/intent/issues/4219)): **workspace transfer carries unpublished submodule commits** (§5.1 `workspace.transfer.plan` / `workspace.export.start` / `workspace.import.commit`) — the transfer manifest's `git` block gains `submodules: [{ name, path, commitSha, branch?, carried, published }]` (one entry per initialized submodule, nested ones included, whose checked-out commit is on no `refs/remotes/*` ref **and** whose gitlink is recorded at the containing tip — the superproject index for a top-level submodule, the parent checkout's HEAD tree for a nested one — so staged removals and stale nested gitlinks are skipped, never bundled;
plus the published ancestors bundled so a nested finding can be checked out;
`#[serde(default)]`, so older manifests read as empty), `estimatedGitBundleBytes` includes the `carried` submodule bundles, and the plan emits exactly one `submodule-unpublished-commits` warning naming each finding as `<path> @ <sha7> (<branch>)` and, when anything is carried, stating that transfer will not push them.
The archive gains one self-contained `git/submodules/<n>.bundle` per carried entry and `git/refs.json` gains the matching `submodules: [{ name, path, commitSha, branch?, originUrl?, bundleEntry, bundleRef, published }]` list; import hydrates each entry offline (parents first, right after the superproject clone, before the base ref / sandboxes / WIP unwind), recreates `branch?`, restores `originUrl?` (recorded with credentials stripped — `http(s)://` URLs lose their userinfo, other `scheme://` URLs lose only the password, scp-like and local URLs pass through) so no staging path persists, and rolls back the whole import on any hydration failure.
Archives without the field, and published submodules with no unpublished descendant, behave exactly as before.

Also within 9.7 (behavior only, no method-catalog or wire-shape change — responses stay redacted; so no version bump — [intent-hq/intentd#1738](https://github.com/intent-hq/intentd/pull/1738), fixes [intent-hq/intent#4383](https://github.com/intent-hq/intent/issues/4383)): the **`settings.update` placeholder-preserve rule** (§5.12) — the generic settings write path adopts the `mcp.servers.update` contract (intentd#1730, §5.22) for `sensitive` paths: the `********` redaction placeholder with a **stored secret** is a no-op for that path (the secret is left untouched; the entry is still echoed redacted in `applied` and in the `settings:changed` notification, so a placeholder-only batch still advances the revision), the placeholder with **no stored secret** is `-32602` naming the path and the whole batch is rejected atomically in the validation pass (a sibling non-sensitive change is not applied; the placeholder is never stored), and any other literal sets/replaces the secret as before — so a client that echoes a redacted `settings.list` snapshot back through `settings.update` no longer overwrites stored secrets (`linear.token`, `sourceControl.github.token`, `accounts.sentry.token`, `voice.elevenlabs.apiKey`, `voice.openai.apiKey`, …) with the literal placeholder. Non-sensitive paths are unaffected; secrets already clobbered by an earlier echo are not recovered and must be re-entered once.

Also within 9.7 (additive entity field, presence-detected per the convention below; no method-catalog or existing-wire-shape change, so no version bump — [intent-hq/intentd#1746](https://github.com/intent-hq/intentd/pull/1746), fixes [intent-hq/intent#4409](https://github.com/intent-hq/intent/issues/4409)): **`chat.subscribe` terminal deltas carry the persisted assistant row's `metadata`** (§7.1 "Terminal entities carry the row's `metadata`") — every entity in the `agent:stream:end` terminal reconcile frame lifts the re-read row's `metadata` map verbatim (e.g. the §7.2 interrupt tag set `interrupted` / `stopReason` / `interruptReason` / `interruptedBy`, or the §7.3 `finishReason`), under the same rule the non-assistant row deltas have followed since intentd#773: present only when the persisted row has a non-null metadata map, omitted entirely otherwise, never `null`. Rows without metadata keep the lean entity shape byte-for-byte, live chunk deltas are unchanged, zero-block rows (the pre-first-token marker / zero-output abnormal row) produce no entities and so no carrier — clients read the `agent:stream:end` payload or refetch for those; a block-less carrier is tracked in [intent-hq/intent#4417](https://github.com/intent-hq/intent/issues/4417) — and the degraded best-effort terminal frame (no persisted row to lift from) carries no `metadata`; for every row with content blocks, a `chat.subscribe`-only client renders the interrupted / abnormal-finish state at the terminal frame identically to an `agent.getConversation` reader, with no refetch.

Also within 9.7 (additive settings-catalog entries + one additive, presence-detected block field; no method-catalog or existing-wire-shape change, so no version bump — [intent-hq/intentd#1757](https://github.com/intent-hq/intentd/pull/1757), FE counterpart [intent-hq/cloudlands-fe#2221](https://github.com/intent-hq/cloudlands-fe/pull/2221)): **tool payload replay cap and age-based retention** (§5.12, §5.5). Two new `agents.*` settings keys — `agents.historyReplayToolContentChars` (number, default `4000`, `500..=100000`; the per-block `tool_use` input / `tool_result` output character cap in the recovery replay that rebuilds a lost ACP session, previously a hard-coded constant; read live at replay time) and `agents.toolPayloadRetentionDays` (number, default `0` = disabled, max `3650`; when set, the daemon's periodic retention sweep compacts externalized tool bodies older than the window into a replay-shaped preview and deletes the full body irreversibly; read live at each sweep tick) — appear in `settings.list` / `settings.get` like every other catalog entry. `agent.getMessageBlock` gains the additive `inputPruned: true` (on a `tool_use` block) / `outputPruned: true` (on a `tool_result` block) — present only when the sweep has compacted that block's full body, in which case the block is served as its stored slim preview with `inputTruncated` / `outputTruncated` (+ `*Bytes`) intact; retained bodies carry neither key (absent, never `false`), so the "full body, no flags" contract now reads "for a retained body" and a client seeing the flag must not re-request in a loop. `agent.getConversation` output is unchanged for pruned and unpruned blocks. Both defaults reproduce the pre-#1757 behavior byte-for-byte (the same replay cap; no sweep), and a session rebuild renders a pruned block identically to an unpruned one at the same cap.

Version 9.8 is an **additive** minor bump over 9.7: it adds the guided managed-provider (Antigravity) setup surface — four fast-path methods `providers.setup.start`, `providers.setup.status`, `providers.setup.login`, `providers.setup.cancel` ([§5.44](./methods/models-providers.md#544-guided-antigravity-setup); [intent-hq/intentd#1742](https://github.com/intent-hq/intentd/pull/1742)) and the fifth client-served reverse RPC `providers.setup.openLogin` `{ operationId, url }` → `{ opened: boolean }`, which asks the **calling connection's** app to open the provider sign-in URL after explicit user consent (§5 reverse-RPC list; always dispatched on the connection that owns the setup operation). Catalog: 300 router + 43 fast-path + 2 aliases = 345 dispatchable names; 5 reverse-RPC names counted separately. Clients must detect `server.capabilities.antigravitySetup === 1`; older daemons require an Intent update.

Version 9.9 is an **additive** minor bump over 9.8 that lands the **REV-2 browser-client target selection** foundation ([intent-hq/intentd#1756](https://github.com/intent-hq/intentd/pull/1756), [intent-hq/intentd#1760](https://github.com/intent-hq/intentd/pull/1760)). Three new router methods: `client.list` (§5.17; global, no `workspaceId`) — the live hello'd connections grouped by logical `clientId` (`{ clients: [{ clientId, name?, hostname?, prettyHostname?, deviceKind?, capabilities, connections, transports, connectedAt }] }`, a client counting as `capabilities.browserExec: true` when **any** of its live connections advertised it); `workspace.getBrowserClient` / `workspace.setBrowserClient` (§5.1) — read and persist the per-workspace **browser-client pin** (`Workspace.browserClientId`, presence-detected: omitted while unpinned; `clientId: null` clears; `-32602` for the virtual Chief workspace, an unknown workspace, or a `clientId` that never completed `client.hello`; emits `workspace:updated { changes: { browserClientId: string | null } }`). `client.hello` gains the optional device-identification params `hostname` / `prettyHostname` / `deviceKind` (persisted, re-hello replaces) and `capabilities.browserExec` becomes the **eligibility gate** for daemon-initiated `browser.exec` reverse RPCs (§5.9): un-hello'd and flag-less connections are never targets. Agent-initiated `browser.exec` dispatches to the pinned client when a pin is set — pinned but offline is `-32603` (`browser client "<name>" (<clientId>) for this workspace is not connected`), **never** a silent fallback — else to the first-connected **eligible** client; this supersedes the REV-1 "first-client-sticky" interim. Two additive **global** events `client:connected` / `client:disconnected` (§6.5; `data { clientId, name?, capabilities }`) mark a `clientId` gaining its first / losing its last live hello'd connection. Catalog: 303 router + 43 fast-path + 2 aliases = 348 dispatchable names.

Version 9.10 is an **additive** minor bump over 9.9: the daemon-owned **browser tab registry** (§5.45; [intent-hq/intentd#1763](https://github.com/intent-hq/intentd/pull/1763)). Four fast-path methods: `browser.listTabs { workspaceId }` (any client; entries decorated with `hostConnected` / `hostName?` from the live reverse registry) and the **host-only** reports `browser.upsertTab { workspaceId, tab }`, `browser.removeTab { tabId }`, `browser.syncTabs { tabs }` → `{ drop }`, keyed by the connection's `client.hello` identity (never a wire parameter) and answering `-32602` on an un-hello'd connection or when a report would move a known `tabId` to another workspace. Three additive **workspace-scoped** events `browser:tab-opened` / `browser:tab-updated { changes }` / `browser:tab-closed` (§6.5), payload `{ tab: BrowserTab, changes? }`. Catalog: 303 router + 47 fast-path + 2 aliases = 352 dispatchable names.

Version 9.11 is an **additive** minor bump over 9.10 that routes agent browser traffic through the registry (§5.9 REV-2 rules, §5.45; [intent-hq/intentd#1770](https://github.com/intent-hq/intentd/pull/1770)).
Agent-initiated `browser.exec` now resolves the workspace's **driving client** — the pin, else the host of the workspace's claimed tabs, else the first-connected eligible client — pre-checks every named `tabId` against the registry (`-32602 browser.exec: tab not found`), answers `listTabs` **itself** from the registry (all hosts aggregated; each entry carries `hostClientId` / `hostName?` / `hostConnected`; a `listTabs` batch cannot be mixed with other actions), and re-homes a tab after a successful `claimTab` (`browser:tab-updated { changes: { hostClientId, ownerAgentId } }`); `workspace.setBrowserClient` moves every claimed tab of the workspace to the new pin (one `browser:tab-updated { changes: { hostClientId } }` per tab).
Two additive fast-path methods (any client): `browser.navigateTab { tabId, url }` routes a navigation to the tab's driving client / host and echoes the action envelope; `browser.closeTab { tabId, force? }` routes the close to the tab's driving client / host (which deletes the row through its own `browser.removeTab`), or with `force: true` tombstones the row daemon-side and publishes `browser:tab-closed` **regardless of connectivity** (a best-effort routed close is attempted first when the target is online; a stale host report is reconciled through the `browser.syncTabs` `drop` list).
Unknown `tabId` is `-32602`; without `force`, an offline target is `-32603` (`… for this workspace is not connected`) with no mutation and no event.
Catalog: 303 router + 49 fast-path + 2 aliases = 354 dispatchable names; 5 reverse-RPC names counted separately.
Version 9.12 is an **additive** minor bump over 9.11: `McpServerStatus.state` adds `auth_required` for a remote MCP endpoint that rejects the daemon's configured header or saved OAuth credential with HTTP 401/403 (§5.22; [intent-hq/intentd#1778](https://github.com/intent-hq/intentd/pull/1778)).
The client runs the initial OAuth flow and saves the token bag through `mcp.oauth.*`; the daemon owns later persistence, refresh, injection, and lifecycle status.
`mcp.servers.update` immediately restarts every tracked server, including a remote in `error` or `auth_required`, and `mcp.servers.restart` authoritatively resets the connection before a fresh launch or probe.
No method-catalog change.
Also within 9.12 (additive settings-catalog entry plus daemon-internal behavior; no method-catalog or wire-shape change, so no version bump — same precedent as the other additive catalog keys): the **adaptive PR-monitor cadence** (§5.42, §5.12) — the `prMonitor.hourlyRequestBudget` setting (number, default `1500`, minimum `60`, maximum `5000`, TOML-backed under `[prMonitor]`, read live like `pollSeconds`; out-of-range values in a hand-edited config clamp into the range at read time) plans the centralized monitor loop's forge request rate instead of letting it grow with the monitored-PR count: the loop still ticks every `pollSeconds`, but each distinct PR becomes due again only after the effective interval `max(pollSeconds, ceil(distinctPRs × 3 × 3600 / hourlyRequestBudget))` — the minimum time between two polls of one PR;
the actual revisit lands on the first `pollSeconds` tick at or after it (72s → the 90s tick at a 30s cadence) — (sibling monitors on one PR count once) and each due-sweep fetches at most `ceil(distinctPRs × pollSeconds / effectiveInterval)` oldest-`lastPolledAt`-first PRs, so a stretched set is spread across ticks;
at the defaults up to 4 PRs keep the configured cadence.
The budget is a cadence cost model (each PR poll costed at 3 REST calls, a single-page estimate; paginated review lists and REST fallbacks cost more), not a hard ceiling — no request is counted or blocked against it.
The debounce window is evaluated at the effective cadence, so a wake may arrive roughly `effectiveInterval + pollSeconds` late, plus any deferral by the per-tick fetch cap.
The same change makes the monitor loop honour the global forge rate-limit pause shared with the PR-refresh and git-root sweeps (monorepo#2961): a quota-exhausted forge read — the PR read or any secondary checklist / comment read — pauses all PR-monitor polling until the window resets (recorded as `lastError` `rate limited; PR monitor polling paused for ~Ns` on the affected monitors with the baseline untouched, cleared by the first successful post-pause poll), the gate is re-consulted before every fetch within a sweep so a pause opened by a sibling sweep stops the in-flight sweep too, and paused sweeps skip the forge silently.

Also within 9.11 (additive optional request param on an existing method, presence-detected per the convention below; no method-catalog or existing-wire-shape change, so no version bump): **`agent.queueMessage` accepts `messageMetadata`** (§5.5).
The caller's opaque per-message JSON object is captured on the queued entry — echoed on the result's `queuedMessage` and by `agent.getQueue` under the existing `messageMetadata?` key, previously populated only by daemon-internal enqueues — and written onto the user message row by the drain-time persist, so an entry queued with the `question_answers` answer tag resolves the pending question set on drain exactly as a direct tagged `agent.sendMessage` does.
Same front-door rules as the `agent.sendMessage` param: the reserved `fromAgentId` / `fromAgentName` attribution fields are stripped, `null` / omitted reads as absent, and any other non-object value is `-32602` before any state change.
Requests without the param are byte-for-byte unchanged.
Same PR, **drain ordering contract** (§6.5; event ordering only, no shape change): the shrunk `agent:queue:updated` for a drained entry is now published AFTER the entry's user-row `agent:message` (and, for a tagged answer, the marker-clearing `agent:updated`) instead of before it, in every drain arm and in `agent.sendQueuedMessageNow`, and an unrelated concurrent queue mutation's snapshot still lists the in-flight entry until its row is persisted (the rule binds every publisher); the durable queue write-through still happens at dequeue time.
Same PR, **drain identity link** (additive): every queue-drained user row is stamped `metadata.queueInfo.queuedMessageId` = the `QueuedMessage.id` it drained from (threshold-independent — sub-threshold drains now carry a `queueInfo` holding only this key), and the user-row `agent:message` echo gains the optional `queuedMessageId?` field lifted from that stamp (§5.5 dequeue-wait annotation / §6.5); the row id stays freshly minted on the drain arms.
Rows persisted by older daemons lack both.

Also within 9.12 (additive optional field on an existing input and response shape, presence-detected; no method-catalog change, so no version bump): **`BrowserTab` / `BrowserTabInput` carry `displayed?: boolean`** (§5.45; [intent-hq/intent#4835](https://github.com/intent-hq/intent/issues/4835)) — the §5.9 hidden-by-default layout fact (not hidden AND the active tab of its panel in the workspace's saved layout) as the host last reported it via `browser.upsertTab` / `browser.syncTabs`. It rides the canonical row everywhere the row appears (the `browser.listTabs` entry, the daemon-answered `listTabs` action entry, the `browser:tab-*` event `tab`) and is diffed into `browser:tab-updated { changes: { displayed } }` like every other host field. Unlike the other host fields it is **process-local, not persisted**: absent (never a default `false`) whenever the daemon holds no current report for it — before the host first reports it, after a later upsert / sync that omits it clears it, and after a daemon restart until the host's connect-time `browser.syncTabs` re-reports it. Hosts that do not send it are byte-for-byte unchanged.

Also within 9.12 (additive enum value on an existing field, per the `restarting` / `displayStatus` precedents — clients that treat any status outside `idle | exited` as live degrade correctly; no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#1839](https://github.com/intent-hq/intentd/pull/1839), fixes [intent-hq/intent#4858](https://github.com/intent-hq/intent/issues/4858)): the script **`starting` launch-window status** (§5.8, §6.5) — `ScriptRuntimeState.status` gains `starting`, set synchronously by `script.start` **before it replies** (under the same registry lock as its already-running guard, atomically with spawning and registering the owned supervisor task, and with the previous run's `pid` / `startedAt` / `exitCode` / `stoppedAt` / `error` / `detectedUrl` cleared) and published by that task as a `script:state` transition strictly ahead of the spawn's `running` (or `exited` + `error` on a launch failure), which is what the status holds until. A `script.status` read issued after the `script.start` reply therefore never observes the pre-launch `idle` or a stale terminal field — previously the status only left `idle` at the supervisor's `mark_running`, so a status poll scheduled in the same eval as `start` (the start-then-hook pattern) read `idle` with no `exitCode` and dispatched a false "finished" wake. `starting` is as exclusive as `running`: a second `script.start` inside the window is the existing no-op, `script.run` inside it returns the existing already-running `warning`, and `script.stop` inside it settles the status back to `idle` with a `script:state`. The `script.restart` stop→start gap keeps reporting `restarting` (no `starting` is emitted there).

Version 9.13 is an **additive** minor bump over 9.12: **idempotent attachment placement** (§5.9 "Idempotent placement"; [intent-hq/intent#4691](https://github.com/intent-hq/intent/issues/4691)). `file.placeAttachment` and `file.attachmentUpload.begin` accept the optional client-minted `idempotencyKey` (1–128 characters, no surrounding whitespace; a non-string value is `-32602` rather than silently absent; omitted ⇒ byte-identical to 9.12). A successful keyed placement binds `(workspaceId, key) → attachmentId` plus a payload fingerprint — `(fileName, size, sha256)` for the base64 and chunked arms, `(fileName, size)` for `sourcePath` — in the same store transaction as the registry row (`attachment_idempotency_keys`, migration `0120`). A same-key `file.placeAttachment` with a matching fingerprint answers the ORIGINAL result plus the presence-detected `replayed: true` marker and places nothing; a same-key `begin` replays a still-live session's `{ uploadId, maxChunkBytes, replayed: true }` and, once the key is committed, is `-32602` ("already committed; look it up via `file.getAttachmentInfo { workspaceId, idempotencyKey }`"); a bound key with a different fingerprint is `-32602` ("idempotencyKey already used with a different payload") everywhere. `file.getAttachmentInfo` gains the `{ workspaceId, idempotencyKey }` selector arm — exactly one of it or `attachmentId` (both / neither / a key without a workspace → `-32602`), an unbound, foreign-workspace, or expired key → `-32602` ("unknown idempotency key"). Bindings are per-workspace, survive a daemon restart, and are retained 7 days (lazy sweep at boot and on every keyed placement / begin; the attachment row and file are never swept). Same-key concurrent callers are serialized per `(workspaceId, key)` so exactly one row and file result. No method-catalog change.

Also within 9.13 (additive optional event fields plus one behavioral tightening on an existing method;
presence-detected per the convention below;
no method-catalog change, so no version bump — [intent-hq/intentd#1823](https://github.com/intent-hq/intentd/pull/1823), [intent-hq/intent#4455](https://github.com/intent-hq/intent/issues/4455)): **`agent:failed` carries `errorCode?` + `providerId?`** (§6 agent lifecycle details, §7 terminal event) — when the failing error classifies as a provider usage/quota rejection (HTTP 429, an upstream `rate_limit_error`, a spent plan quota), the payload additionally carries `errorCode: "quota-exceeded"` (the only value today) and `providerId` (the provider whose allowance ran out — the provider of the step that actually failed: for a turn that ran, the failing turn's committed `last_turn_provider` with the session row as fallback;
for a quota-rejected spawn / ACP `session/new`, the provider the spawn attempt itself resolved, never the stale `last_turn_provider`, which after an `agent.setModel` switch still names the previous provider until the new child is up).
Both fields are **absent** on every other failure — never `null`/`false` — and `providerId` is omitted (never `null`) when unresolvable — including a spawn failure with no recorded attempt, which does NOT fall back to the turn identity — so clients branch on key presence alone; a local **disk** quota failure is never stamped.
Purely an observation on an already-terminal verdict: `error`, the persisted `stopReason`, the terminal-failure requeue, and every retry/resume decision are unchanged, and pre-#1823 payloads keep the previous shape byte-for-byte.
Same PR, **`agent.setModel` cross-provider availability gate** (§5.5; behavior only): an explicit `providerId` naming a provider different from the session's current one now runs the same `ensure_provider_available` check as `agent.create` / `agent.delegate` (disabled → not authenticated → not installed, one `-32602` each) before any mutation, AFTER the unchanged model-ownership check; same-provider model changes and the no-`providerId` form are not gated.
"Same provider" compares against the session's **effective** provider (legacy aliases such as `acp` normalized through the provider config, a NULL column resolved to the settings-derived default), not the raw session column, so an explicit `providerId` naming the provider the session already runs on is never gated.

Also within 9.11 (additive response field plus a behavioral change on an existing param; no method-catalog change, so no version bump): **`note.setContent` merges on a stale `expectedVersion`** (§5.2 "Three-way merge on stale `expectedVersion`", §9 `-32005`).
The result gains the always-present `rev` — the note's post-write `rev` (after any `@@@task` auto-conversion refetch), the base a follow-up conditional write sends as `expectedVersion`.
A stale `expectedVersion` (below the current `rev`) no longer yields `-32005`: the daemon recovers the writer's base from the retained version snapshot at that rev and three-way-merges `diff(base → content)` onto the current text (overlapping edits keep the current variant followed by the incoming one — except a conflicting span inside a checkbox marker, which collapses to the current side's marker, [intent-hq/intentd#1863](https://github.com/intent-hq/intentd/pull/1863), [intent-hq/intent#4930](https://github.com/intent-hq/intent/issues/4930); no base snapshot → honest last-writer-wins), persisting through a bounded read-merge-persist loop (5 attempts) gated on the rev it read.
`-32005` (without a write) remains in exactly two cases: an `expectedVersion` **above** the current `rev` — a rev the note never served — is rejected immediately, and a loop whose every attempt misses its gate returns the last `Conflict`.
The reduction guard is measured against the writer's base when one is recoverable.
The surgical writes (`note.add`, `note.edit`, `note.editLines`, `task.updateStatus`, `task.update` on an **unlinked** line) persist through the same gated loop with the `rev` of their own read as the base instead of writing straight to storage, and `task.convertBlocks` / `comment.add` / `task.update` on a **linked** line (the §5.4 redirect path) persist gated on their read's `rev`, re-deriving from the fresh content on a miss — the link, the guarded target status and the projected marker for the redirect — within the same 5-attempt bound, never textually merging the stale projection (§5.2).
`note.update`, `note.updateMetadata`, `note.delete` and `task.updateNoteStatus` keep the plain `-32005` contract on a stale `expectedVersion`.

Also within 9.13 (additive response field plus one caller-scoped behavioral tightening on an existing method; presence-detected per the convention below; no method-catalog change, so no version bump): **`task.updateNoteStatus` caller-aware terminal guard** (§5.4 task.updateNoteStatus row). When the task is already `complete` / `cancelled` and the write is attributed to the task's OWN linked agent (the MCP `ws.task.updateNoteStatus` binding and the linked-checkbox redirects pass the calling agent; linkage = the session's `taskNoteId` names the task, or the agent is in the task's `assignedAgentIds`), a move to any other status is refused as a no-op — nothing is written, no `task:status-changed` / `task:ready-tasks-changed` fires (only the checkbox materialization still runs) — and the response carries the unchanged `status` / `note` plus the new `advisory` string. `advisory` is **absent** (never `null`) on every write that went through, so unguarded responses stay byte-identical to pre-guard ones. The caller-less router path (`task.updateNoteStatus` over UDS/WSS — coordinators, verifiers, the FE, users) and every agent not linked to the task are unaffected. Parity with the pre-existing terminal guard on `ws.agent.reportToParent`'s linked-task transition.

Version 10.0 is a **breaking** major bump over 9.13: it **drops the inline `data` arm of `fileBlocks`** (§5.5; [intent-hq/intentd#1878](https://github.com/intent-hq/intentd/pull/1878)).
The v6.12 "exactly one of `data` / `attachmentId`" rule for file blocks is replaced by "every entry carries a non-empty `attachmentId`": the attachment-reference variant `{ type: "file", attachmentId, fileName, mimeType?, size? }` is the only accepted shape, and an entry carrying `data` (with or without a reference) or missing `attachmentId` is `-32602` naming the block index — `` {method}: fileBlocks[{i}] carries inline `data`; inline file data is no longer accepted — upload the file and reference it by `attachmentId` `` and `` {method}: fileBlocks[{i}] must carry a non-empty `attachmentId`; inline file data is no longer accepted `` respectively — BEFORE any state change, on every seam that accepts `fileBlocks`: `agent.sendMessage`, `agent.queueMessage`, `agent.editAndRegenerate`, `agent.create`, `agent.update`, and `workspace.create`'s `initialAgent`.
Prompt assembly no longer emits ACP `resource` blobs from file blocks — a reference block renders as the v6.12 text attachment notice, so file bytes never ride the prompt.
Persisted legacy inline file blocks are **not rewritten** (no migration); on the way out, every conversation read surface — `agent.getConversation` (slim and full projections), the `chat.subscribe` seq-0 snapshot and delta re-reads (§7.1), and `agent.getMessageBlock` — serves a persisted `{ type: "file", data, … }` block with no non-empty `attachmentId` as `{ type: "text", text: "Attached file: <fileName>" }` (`"Attached file"` when `fileName` is missing or blank), with the bytes dropped and the block's `id` carried over when it has one; attachment-reference file blocks pass through untouched.
Follows the v8.0 / v9.0 precedents — the retired arm is removed outright with a major bump rather than deprecated in place.
`imageBlocks` keep their inline `data` arm unchanged.
No method-catalog change.

Version 10.1 is an **additive** minor bump over 10.0: it adds the `github.relatedRepos.list` router method (§5.27) — the GitHub repositories a remote repository's `.gitmodules` references, fetched via the contents API (`GET /repos/{owner}/{repo}/contents/.gitmodules`, no clone; `ref` defaults to the default branch) → `{ repos: [{ owner, repo, path }] }`. One entry per `[submodule]` section carrying both a `path` and a GitHub `url` (`https://github.com/o/r(.git)`, `git@github.com:o/r(.git)`, `ssh://git@github.com/o/r(.git)`, bare `github.com/o/r`; non-GitHub hosts and relative `./` / `../` URLs are skipped), in file order, deduplicated by case-insensitive repo identity, the parent `{ owner, repo }` itself excluded (case-insensitive), **capped at 5**. A missing `.gitmodules` (or missing repo/ref) or unparsable content is `{ repos: [] }` — never an error, the same explicit exception to the namespace's 404 convention as `github.repoConfig.get`; transport/auth failures surface as `-32603` like the other `github.*` methods. Backs the FE's context-search widening without any client-side git/GitHub parsing. Method catalog grows by one router method — 315 router methods, 49 fast-path, 2 aliases: 366 dispatchable names. Also within 10.1 (accounting only, no wire change — [intent-hq/intentd#1883](https://github.com/intent-hq/intentd/pull/1883)): the hyphenated `accept-changes.*` (5) and `file-tracking.*` (6) namespaces, previously invisible to the golden extractor, are now frozen in `ROUTER_METHODS` and inside these counts.

Also within 10.1 (additive optional param on two existing methods; no method-catalog change, so no version bump): **multi-repo `github.pulls.search` / `github.issues.search`** (§5.27).
Both accept `repos?: [{ owner, repo }]` — extra repositories to search alongside the addressed one.
Each entry must be an object whose `owner` and `repo` are GitHub slugs (owner `[A-Za-z0-9-]`, ≤ 39 chars; repo `[A-Za-z0-9._-]`, ≤ 100 chars, not `.` / `..`) — the same rule applied to the addressed `owner` / `repo` — so no value can smuggle extra qualifiers into the search query (any other shape is `-32602` naming the offending index); entries naming the addressed repo and repeats are dropped (case-insensitive repo identity, order kept), and the whole search may span **at most 6** repositories — addressed plus extras — else `-32602` before the engine is called.
A non-empty `repos` always routes through the search API as ONE request whose `q` carries one `repo:` qualifier per repository with `sort=updated` (no per-repo fan-out; for `github.issues.search` this means a blank `query` with extras still searches instead of delegating to the repo-issue listing), so the page is a single updated-desc blend and every item's `owner` / `repo` names ITS OWN hit's repository (derived from the hit's `html_url`, echoed with the caller's casing for a scoped repo) rather than the request params — `GithubPullRequest` items on the pulls search surface now always carry the additive `owner` / `repo` keys like `GithubIssue` items already did (echoing the addressed repo on the single-repo path).
A scope naming a repo the token cannot read (GitHub's 422 whole-search rejection, recognized by its "cannot be searched" message; other 422s surface unchanged) is probed per repo, the unreadable ones dropped, and the search retried once.
Because a non-empty `repos` always routes through `/search/issues`, multi-repo calls — including blank-query listings that single-repo would serve from `/pulls` or `/issues` — consume GitHub's **search-API quota (30 requests/min per token)**, so clients should debounce and cache them.
Absent/empty `repos` keeps the single-repo routing and per-item values unchanged; only the two additive pulls keys are new.

Also within 10.1 (behavior only, no method-catalog or wire-shape change, so no version bump): **git-root PRs feed the `displayStatus` derivation** (§5.1 "Git-root PR fold", §6.5 `workspace:displayStatus-changed` details).
The PRs persisted on a workspace's registered secondary git roots (`workspace_git_root.pull_requests`, §5.6) become a same-rung input to the §5.1 step-4 PR rungs alongside the workspace's own `pullRequests` — deduped by PR `url` with the lifecycle-ladder canonicalization the emitted-`pullRequests` merge already applies (`Open`/`Draft` < `Closed` < `Merged`, highest lifecycle wins across every copy of a URL; `Closed` never downgrades `Merged`) — so a merged submodule PR reads `pr_merged` once the tasks are done, an open one holds `pr_open`/`pr_ready`/`pr_queued`, and a closed-unmerged one never promotes on its own.
Applied identically on `workspace.list`, the `workspace.subscribe` seq-0 snapshot, `workspace.get`, and the transition recompute; the background git-root PR sweep and the root register/unregister paths become `workspace:displayStatus-changed` recompute sites (transition-only, an unchanged sweep is silent).
No forge calls on any read path; a git-root read failure degrades to the previous derivation.
**The served PR fields follow the same rule**: on `workspace.list`, the `workspace.subscribe` seq-0 snapshot and `workspace.get`, the emitted `activePullRequest` and the workspace-owned `pullRequests` entries of any URL a git-root PR carries are canonicalized in place to the copy the derivation selected — the copy maximizing the same-url tie key (lifecycle rank;
`updatedAt`;
readiness rank, the step-4 precedence, with draft meaning `status: draft` or `isDraft: true` — non-draft `mergeableState: queued` 5 > non-draft `mergeable: true` and `mergeableState: clean` 4 > any remaining `mergeable: true` 3 > `mergeable` unknown 2 > `mergeable: false` 1;
non-draft over draft;
then the raw `mergeableState`, `mergeable`, `isDraft`, `status` fields ordered unknown < set, `false` < `true`, strings lexicographic, `open` over `draft` — compared lexicographically in that order, total over every lifecycle field), with `status`, `updatedAt`, `isDraft`, `mergeable` and `mergeableState` moving together as one coherent snapshot and identity fields untouched (nothing persisted) — and the list merge appends git-root entries under the identical rule, so the PR fields on the wire never disagree with `displayStatus` (no `activePullRequest: open` beside `pr_merged`, no `draft` pooled copy beside `pr_ready`;
the result is independent of git-root order).
Monitor-derived duplicates keep the strict-rank status upgrade.
The `displayStatus` value set and every wire shape are unchanged — clients that ignored git-root PRs simply see the rollup they were already rendering move at the right time, and the PR fields they render alongside it agree with it.

Version 10.2 is an **additive** minor bump over 10.1: it adds two **always-present** `system.status` result fields (§5.7 "`busyAgents` + `idleUpdateCheck`") — `busyAgents`, the number of agents with a turn in flight right now (the count the idle-update handshake gates on, distinct from `agents`, which counts every live agent process), and the `idleUpdateCheck` object `{ enabled, supported, lastRequestedAt, nextEligibleAt, restartPending }` describing the **daemon→sitter idle update handshake**: the daemon itself asks its supervising `intentd-sitter` for an idle-mode update check (SIGUSR2 — check and only **stage** what is found), rate-limited by `updates.idleCheckIntervalMinutes` and sent only after the daemon has been continuously idle (no turn in flight) for `updates.idleGraceSeconds`, and once the sitter answers that a newer version is staged the daemon exits for the restart only at the next moment no turn is in flight (`restartPending: true` meanwhile); `system.requestUpdate` (SIGUSR1) still restarts **immediately** when a newer version installs, and the sitter's 12–24 h periodic check remains the forced fallback. `supported` is `true` only when the sitter advertised the handshake at boot (`INTENTD_SITTER_IDLE_RESTART`) **and** the daemon is sitter-supervised at read time (the `updateSupported` probe) — never on the boot marker alone; the timestamps are RFC 3339 UTC strings or `null`. Older daemons omit both fields; clients must detect them by **presence**. No method-catalog change.

Also within 10.2 (additive presence-detected response field plus a new settings key; no method-catalog change, so no version bump): **PR-monitor rate-limit pause visibility and adaptive cadence** (§5.42, §5.7 `ws.pr.snapshot`, §5.12 "PR monitor"; [intent-hq/intentd#1945](https://github.com/intent-hq/intentd/pull/1945), [#1948](https://github.com/intent-hq/intentd/pull/1948), [#1949](https://github.com/intent-hq/intentd/pull/1949), [#1954](https://github.com/intent-hq/intentd/pull/1954)). The `PrMonitor` wire shape (`prMonitor.list`, the `ws.pr.monitor` / `ws.pr.unmonitor` results, `ws.pr.monitors` rows), the `ws.pr.snapshot` result, and the `pr_monitor_wake` message metadata carry `pausedUntil?` — the RFC 3339 deadline of the daemon's global forge rate-limit pause, present only while that pause is closed (on `PrMonitor` rows only when `state` is `active`) and omitted (never `null`) otherwise; the pause now lifts early on a quota-free `rate_limit` probe once the quota has recovered, and the persisted `pr_monitor` row is authoritative for the `lastError` pause annotation. `prMonitor.quotaSharePercent` (number, default `50`, minimum `1`, maximum `100`, TOML-backed under `[prMonitor]`, read live and clamped like the other `prMonitor.*` keys) joins the settings catalog: the loop stretches its per-PR interval so the projected spend to the quota window's reset stays within that share of the forge's remaining quota, and defers polling once the share cannot cover one fetch. On GitHub one poll folds into a single GraphQL observation plus a branch-rules read. Older daemons omit `pausedUntil`; clients detect the field by **presence**.

Also within 10.2 (additive optional param plus a narrowed default on an existing method; no method-catalog change, so no version bump — [intent-hq/intent#5307](https://github.com/intent-hq/intent/issues/5307)): **`hook.list` is active-only by default and lightens retired rows** (§5.40 "Active-only default and the light retired projection").
Retired hook rows are never pruned, so a long-lived workspace listed hundreds of terminal rows — each with its full `code` and `lastState` — on every FE poll, tripping the large-frame warning.
`hook.list` (wire) and `ws.hook.list` (MCP) now return only the `scheduled` / `running` hooks by default, as full Hook rows; the new `includeRetired?: boolean` param (default `false`; `ws.hook.list({ includeRetired: true })` on the MCP side, a bare `ws.hook.list()` staying valid) appends the `dispatched` / `evicted` / `cancelled` / `expired` rows in the same oldest-first order as **`HookSummary`** rows — the light projection that omits `code`, `lastState` and `lastLogs` (absent, never `null`) and keeps every other Hook field — so the result is `{ hooks: (Hook | HookSummary)[] }` (a default read is still `Hook[]`).
`ws.hook.get(hookId)` is unchanged and remains the full-row recovery path for a retired hook's script.
The narrowed default is a **behavior change on an existing call**: a `hook.list { workspaceId }` that previously returned retired rows returns only the active ones, and a caller that relied on the retired history in the default listing must pass `includeRetired: true`.
It ships within 10.2 rather than as a major bump because the method identity and the outer `{ hooks: [...] }` envelope are retained (no removed method or renamed field; the new param is optional and every existing field keeps its name and type) and, decisively, the confirmed supported consumer — the FE background-hooks slice — already drops retired rows on their terminal `hook:*` events and renders active hooks only, so it observes no change — the same treatment as the v4.2 `workspace.list` / `workspace.get` `diskUsage` de-population.
Older daemons ignore the param and list every row in full; clients that need retired history pass the flag and detect the omitted heavy fields by **presence**.

Also within 10.3 (behavior only, no method-catalog or wire-shape change, so no version bump — [intent-hq/intentd#2000](https://github.com/intent-hq/intentd/pull/2000); follow-up to [intent-hq/intentd#1995](https://github.com/intent-hq/intentd/pull/1995)): **same-key concurrent first-use is exactly-once on every `idempotencyKey`-bearing create** — `workspace.create`, `note.create`, `comment.add`, `git.commit`, and `agent.create`. Previously only sequential replay was guaranteed: two callers racing on one key before either result was stored could both run the operation (observed as the proposal card's Apply and the proposing agent's `ws.workspace.applyProposal` creating two workspaces off one key — §5.1 "Agent apply"). Same-key concurrent callers are now serialized inside the daemon across lookup → operation → persist — per `(workspaceId, idempotencyKey)` for the workspace-scoped methods, and per `idempotencyKey` in the global create scope for `workspace.create`, which carries no `workspaceId` and records its key under the empty-workspace sentinel (§5.1) — the same treatment the v9.13 attachment placement already had, so exactly one operation runs and every caller receives the identical stored result. Errors stay uncached (a failed first attempt releases the key and the next caller re-runs the operation), the key-absent path is unchanged, and the request/response shapes are byte-identical.

Also within 10.3 (additive; [intent-hq/intentd#1869](https://github.com/intent-hq/intentd/pull/1869)): the **`principal.me` router method** — every connection is bound to a principal at admission (UDS and the legacy bearer token → the primary user; a hashed per-principal credential → its principal), and `principal.me` (no params, daemon-global — no `workspaceId`) returns that binding as `{ id, login: string | null, displayName: string | null, avatarUrl: string | null, isAdministrator }` — the three profile fields are always present and `null` until a GitHub identity is cached (never omitted) — failing closed (`-32603`) when no caller is bound; contract in §5.46. Method catalog grows by one router method — 316 router methods, 49 fast-path, 2 aliases: 367 dispatchable names.

Also within 10.3 (additive; [intent-hq/intentd#1887](https://github.com/intent-hq/intentd/pull/1887); §5.47 / §6.5 / §6.9): **presence** — the ephemeral who-is-here layer of shared workspaces. It adds the `presence.snapshot` router method, the `presence.update` and `note.presence.update` fast-path methods, the `note.presence.subscribe` / `note.presence.unsubscribe` subscription channel, and the transient `presence:changed` (firehose) and `note:presence` (channel-only) events — all ephemeral and in-memory (nothing persisted, `event.query` never returns a presence row, a restart forgets it all). `presence.update`, `note.presence.subscribe` and `note.presence.update` are client-connection-only (agent / daemon / unbound callers → `-32003`); `presence.snapshot` is an ordinary Member+ read and `note.presence.unsubscribe` is connection-local cleanup (§5.47 "Caller & gating"). Method catalog delta: **+1 router, +2 fast-path** (the channel pair is counted with the other subscription channels, not here). Capability probe: a **successful, well-shaped `presence.snapshot` reply** proves support; a refusal does not prove absence — a daemon without presence answers `-32601` to an administrator but `-32003` to a non-administrator collaborator (an unknown method name is rejected at the collaborator allowlist before router dispatch), and a presence-capable daemon answers `-32602 { code: "not-found" }` to a non-member.

Also within 10.3 (additive;
the intentd multiplayer stack — principals and caller binding [intent-hq/intentd#1868](https://github.com/intent-hq/intentd/pull/1868), message attribution [#1869](https://github.com/intent-hq/intentd/pull/1869), membership and the default-deny collaborator allowlists [#1870](https://github.com/intent-hq/intentd/pull/1870) / [#1877](https://github.com/intent-hq/intentd/pull/1877) / [#1871](https://github.com/intent-hq/intentd/pull/1871), invite links and the `/invite` join flow [#1872](https://github.com/intent-hq/intentd/pull/1872);
§2.4 / §5.48 / §6.5 / §9): **multiplayer** — `principal.revokeSelf` (daemon-global, beside `principal.me` above), `workspace.invite.list` / `workspace.invite.revoke`, `workspace.members.list` / `workspace.members.remove` / `workspace.members.leave` as router methods, plus two fast paths: `workspace.invite.create` (builds the `intent://invite` link from the listener's pairing snapshot) and `invite.redeem`, the only method served on the new unauthenticated `/invite` WebSocket endpoint — a two-phase join in which the invitee proves a GitHub identity through an identity-only device flow run by the host and receives a per-principal bearer token exactly once.
Every connection is now **bound to a principal at admission** (the legacy token → the primary principal; a per-principal token minted by redemption → its owner); `Workspace` rows gain `myRole`, `memberCount`, `openInviteCount` and `workspace.list` narrows to the caller's memberships; every `user` transcript row served on the wire gains `author: { principalId, login, displayName, avatarUrl }`; a non-administrator connection is subject to the frozen method allowlist (190 names, `-32003 Forbidden` otherwise) and event allowlist (94 types), and `client.hello` namespaces its `clientId` as `{principalId}:{presented}`; membership and invite changes ride `workspace:updated` (`changes.members` / `changes.invites` / `addedPrincipalId` / `removedPrincipalId` / `memberCount`); `-32003` joins the custom numeric codes.
Backed by intent-store migrations `0125`–`0127`.
Method catalog delta: **+6 router, +2 fast-path**; with presence and `principal.me` the catalog stands at 323 router / 53 fast-path / 2 aliases: **378 dispatchable names** (§5).
This additive multiplayer surface is what bumps 10.2 to 10.3; a client nevertheless detects the surface by a well-shaped `principal.me` reply (§5.48 capability probe), not by version.

The protocol version is advertised in two places (10.11 candidate examples):

- `client.hello` response: `{ protocolVersion: "10.11", server: { protocolVersion: "10.11", ... }, ... }` — the top-level `protocolVersion` is an explicit copy of `server.protocolVersion` so clients can version-check without digging into the `server` block (§5.17).
- `system.status` response: `{ protocolVersion: "10.11", ... }`

Version 11.1 is an **additive** minor bump over daemon 11.0: `file.read` and
`file.readChunk` (§5.9) accept optional `gitRootId` to read working-tree content,
including untracked files, from a root registered to `workspaceId`. Both methods
reuse Git read-root ownership and blank-selector rules and existing lexical and
canonical path confinement; unknown and foreign-workspace roots return the same
`-32602` error. Unscoped workspace/agent reads and both response shapes are
unchanged, including chunk offsets, lengths, EOF behavior and the 16 MiB decoded
chunk limit. No write API gains root support, and no method or event is added.
This contract is prepared against daemon main
`2983c9afd`, which advertises 11.0; its documentation does not establish runtime
support or a carrying release. Unrelated prepared extensions retain their own
implementation status and capability gates.

Version 13.0 is a **breaking** major bump: the deprecated `git.commit` RPC is
removed from dispatch, the method catalog, and the guest collaborator allowlist.
The supported `git.agentCommit` method keeps its existing staged-index/explicit-file
selection, human-request bypass, and host-member/administrator permissions.
It does not replace the removed method's keyed retries or guest collaborator access.
See the [commit migration notes](./methods/git.md#56-git) before updating a legacy
client. MCP `ws.git.commit`, desktop commits, native auto-commit, and `git:commit`
events are unchanged. Unknown external callers are a compatibility cutoff, not
proof that the old API had no users.

The removal follows the additive 11.2 daemon change in
[intentd PR2233](https://github.com/intent-hq/intentd/pull/2233) and preserves its
event fields. The backend removal must land before this canonical catalog deletion;
the automatic submodule bump must then carry that backend before these docs land.
No manual pin advance is part of the migration. Historical 10.3 replay semantics
above describe the former method, not a durability guarantee for current commits.

Also within 13.0 (behavior only, no method-catalog or wire-shape change, so no version
bump — [intent-hq/intentd#2649](https://github.com/intent-hq/intentd/pull/2649), fixes
[intent-hq/intent#7184](https://github.com/intent-hq/intent/issues/7184)): **per-note
write serialization** (§5.2). The client content writers to one note (`note.add`,
`note.edit`, `note.editLines`, `note.setContent`, `task.updateStatus`, `task.update`,
`task.convertBlocks`, `comment.add`, `primitive.*` appends) and linked-checkbox
materialization take turns per note from their read to their gated persist, so
parallel writers — including parallel status changes of tasks linked from one note —
no longer exhaust their bounded retries against each other and an exact-match `note.edit` always applies to the latest
text ("Text not found" when an earlier writer replaced its `old` text, instead of a
three-way merge). The `-32005` shape and the 5-attempt bound are unchanged.

Also within 13.0 (behavior only, no method-catalog or wire-shape change, so no version
bump — [intent-hq/intentd#2710](https://github.com/intent-hq/intentd/pull/2710)): **`noteIds` attach notes
by reference** (§5.5 "Per-turn prompt-assembly hints"). `agent.sendMessage` no longer loads a context
note's `workspace-asset://` images and appends them as ACP `image` blocks; each resolving note instead adds
one text notice with its title, id, and up to 50 image URLs the agent opens with `ws.note.readAsset`.
A note with many screenshots can therefore no longer push a turn past the provider image budget and fail
every send while it is in context. Agents that relied on seeing note images automatically must now open
them on demand. The `noteIds` param shape is unchanged.

Also within 13.0 (additive response fields, presence-detected; no method-catalog change, so no
version bump): **usage-stats activity counters** (§5.36). `stats.getUsage` gains `toolCalls`,
`toolCallsFailed`, `totalRunMs`, `subAgentSessions`, `byDay` and `activityTrackedSince`. A daemon
that records them always sends them; an older daemon omits them all, and clients treat that as
unknown rather than zero. Recording starts at the upgraded daemon's first start (no backfill), and
`activityTrackedSince` reports that local date so clients can mark earlier periods as partial.
Existing fields and their values are unchanged.

Also within 13.0 (behavior only, no method-catalog or wire-shape change, so no version
bump — [intent-hq/intentd#3657](https://github.com/intent-hq/intentd/pull/3657)): **persisted
delete grace deadlines in orchestrator mode** (§5.1 / §5.5). The v6.7 rule that pending
deletions are never persisted now holds on desktop (SQLite) daemons only: a restart there
still drops them and the workspace or agent survives. In orchestrator mode (Postgres) the
`deleteAt` deadline is stored with the pending deletion, so it survives a daemon restart or a
takeover of the tenant by another process; the process that serves the tenant next re-arms it
(without a second `*:delete-scheduled` event) and the delete commits at most once at its
deadline (a crash in the instant between claiming the deadline and starting the delete drops it).
`*.cancelDelete` removes the stored deadline. Payloads, events and `pendingDeleteAt` are
unchanged.

Also within 13.0 (additive, no capability or nodeProtocol): **remote launches take back
idle local agents** ([capacity and permission](./node-link.md#capacity-and-permission)).
A machine at its process cap or memory budget now takes back its idle local agents'
processes before it refuses a remote launch, as a local spawn already did. The
[capabilities report](./node-link.md#capabilities-report)'s `capacity` gains optional
`reclaimableAgents` and `hostMemoryShort`, and the backend no longer pre-refuses a machine
that has idle local agents, or whose budget is over while its host still has headroom. The
machine also pushes its report when that answer changes. Older machines omit both fields
and are read as before. No frame, method, event or error code changes.

Also within 13.0 (additive MCP tool-result content, presence-detected; no method-catalog or
wire-shape change, so no version bump): **PR state hints for agents**. The
`ws.agent.snapshot()` `prs` labels (§5.5 "Per-turn agent state snapshot") may end in a
parenthesized hint list — a blocked PR's reasons (`conflicts`, `checks failing`,
`review required`, …) and `"<n> unpushed"` / `"diverged"` when a workspace checkout (worktree, registered git
root, or a submodule of either) holds PR branch commits the PR head lacks — and `prs` also lists PRs only an active PR monitor tracks,
grouped from the monitor's checklist. `ws.pr.snapshot` (§5.7) gains presence-detected
`localAhead` and `localDiverged` with the same local-branch meaning. Local refs only, no
fetch. Older daemons emit bare labels and omit both keys.

Also within 13.0 (additive optional param, presence-detected; no method-catalog change, so no
version bump): **host-wide browser tab listing** (§5.45). `browser.listTabs { hosted: true }`
(no `workspaceId`) lists every open tab hosted by the caller's `client.hello` identity across
the workspaces the caller is a member of, so a host reads its rows with one call before its
connect-time `browser.syncTabs` instead of one call per workspace. An older daemon answers
-32602 because `workspaceId` is missing; hosts then list each workspace as before. The
per-workspace form is unchanged.

### Compatibility Policy

- **Additive changes** (new methods, new optional fields, new event types) bump the **minor** version (e.g., 2.0 → 2.1).
- **Breaking changes** (removed methods, changed signatures, renamed fields) bump the **major** version (e.g., 2.0 → 3.0).
- **Clients never cap the protocol version.** A client gates a feature on an advertised capability or on a minimum version (`>= major.minor`), never on a maximum, an exact major or an allowlist of known majors: the major moves for unrelated changes, and a cap silently disables working features on every newer daemon (script monitors and script lists on protocol 15, [intent-hq/intent#7206](https://github.com/intent-hq/intent/issues/7206), [#7248](https://github.com/intent-hq/intent/issues/7248)). Capability values are different: each value names one contract, so clients compare them exactly (`scriptMonitors === 2`). A breaking change to a method's semantics must therefore change something an old client checks: a new capability value (e.g. `scriptMonitors: 1` → `2`) or a new method name. A feature gated only by version (no capability) gains a capability before its first breaking change. Removing a method answers `-32601 Method not found`, which clients treat as "unsupported", not as a crash.

The method surface is enforced by golden tests in `crates/intent-transport/src/catalog.rs`. Any drift (added, removed, or renamed methods) causes CI failure with the instruction: "Update ROUTER_METHODS in catalog.rs, update docs/protocol/05-method-catalog.md, and bump the protocol version." Additive response fields on an existing method (e.g., the optional `system.status` resource fields, §5 fast-path notes) do not change the golden-test-enforced catalog and ship within the current version; clients must detect them by **presence**, not by protocol version.

The `discussionAgentActivity: 1` extension adds per-message/recipient
activity and selected mention snapshots, transient `discussion:activity`, and
human-only `discussion.stopAgent` / `discussion.retryAgent`. The attempt fences
controls; the version orders event, response, and history races. Legacy messages
without receipts have empty activity. This remains unreleased Multiplayer Labs.

### Staged row fields (app adoption pending)

A new optional field on a row the frontend types (`AgentLite` → `AgentSession`,
`Workspace` → `Workspace`) ships daemon-first, so the daemon emits it before the
pinned cloudlands-fe declares it. List such a field here in the docs PR that documents
it, which lands before the intentd PR (docs lead the pin). **Row** is the Rust struct
(`AgentLite`, `Workspace`), **Field** the wire name, **Contract** a Markdown link to the
field's contract, and **App adoption** the cloudlands-fe PR or issue that declares it.
`make check-protocol-field-parity` reads this table; a local run off the component
pins also reads it from `origin/main`, the copy `monorepo-consumer-checks` uses. A
listed field the frontend type lacks is a warning instead of an error. An unlisted
emitted field still fails, an unlisted row field documented in `docs/protocol/` that the
pinned frontend type lacks fails the docs PR too, and so does a staged row missing from
the contract fields extracted from `docs/protocol/` or a malformed table. Once the
frontend pin declares the field, the check warns that the row is stale, and the
`auto-bump-submodules` workflow removes the stale row automatically in the bump commit
(`node scripts/check-protocol-field-parity.mjs --prune-staged`). Fields the frontend
never reads stay in the `ignore` map of `scripts/check-protocol-field-parity.mjs`, not
here.

| Row | Field | Contract | App adoption |
|---|---|---|---|
| `Workspace` | `attentionReminder` | [Workspace reminder projection (§5.1)](methods/workspace.md) | [cloudlands-fe#3308](https://github.com/intent-hq/cloudlands-fe/pull/3308) |
| `AgentLite` | `submodules` | [Prepared checkout](./methods/nodes.md#prepared-checkout) | Pending cloudlands-fe prepared-checkout PR ([intent-hq/intent#8594](https://github.com/intent-hq/intent/issues/8594)) |

### Staged enum values (app adoption pending)

A new value of a wire enum the frontend types as a string union (the `ENUM_PAIRS` of
`scripts/check-protocol-field-parity.mjs`, such as `CloudProviderKind`) also ships
daemon-first. List it here in the docs PR that documents it, before the intentd PR.
**Enum** is the `ENUM_PAIRS` name, **Value** the wire value, **Contract** a Markdown
link to its contract, and **App adoption** the cloudlands-fe PR or issue that adds it
to the union. An unlisted daemon value the union lacks fails the check, a listed one is
a warning, and the `auto-bump-submodules` workflow removes the row once the frontend pin
declares the value. Values the frontend never handles stay in the pair's `ignore` map.

| Enum | Value | Contract | App adoption |
|---|---|---|---|

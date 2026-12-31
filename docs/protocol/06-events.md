> Part of the [Intent JSON-RPC protocol docs](./README.md) — §6 Events & Subscriptions.

## 6. Events & Subscriptions

Live event streaming is the **canonical** way a thin client stays in sync. It uses two server-handled methods (the plural `events.` prefix) plus a server-pushed notification. The prepared negotiated loss extension adds `events.fence` and `events.lost`.

### 6.1 `events.subscribe`

```json
// → request
{ "jsonrpc":"2.0","id":60,"method":"events.subscribe",
  "params":{ "eventTypes":["agent:*","note:*"], "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":60,"result":{ "subscriptionId":"ws-sub-1" } }
```

Params:

- `eventTypes` (req) — **non-empty array** of event-type strings. Empty/missing → error(`-32602` over the wire). Supports exact types (`note:updated`) and `:*`** wildcards**(`agent:*`, `file:*`) — see §6.4.
- `workspaceId?` — scopes delivery to one workspace. Omit to receive matching events across allworkspaces the connection can see.
- `lossRecovery?` — opt-in integer `1`, only with `eventStreamRecovery: 1`; the ack echoes `lossRecovery: 1`. See the [loss contract](event-stream-recovery.md) for validation, ordering and legacy fallback.
- `replaceGroup?` — if set, any existing subscription from the **same connection** with the same`replaceGroup` is removed first (useful for "switch the active workspace" without leaking subs).

A connection may hold **multiple** subscriptions. Each is identified by a server-assigned`subscriptionId` (`ws-sub-<n>`). Subscriptions are **per-connection** and are dropped on disconnect.

The [monorepo#1229](https://github.com/intent-hq/monorepo/issues/1229) agent-subscriber restriction (§5.5 `agent.subscribe`) does **not** apply here: `events.subscribe` is the FE/client bridge with no subscriber agent, so `agent:*` (and every other family) remains fully subscribable on this surface.

### 6.2 `events.unsubscribe`

```json
{ "jsonrpc":"2.0","id":61,"method":"events.unsubscribe","params":{ "subscriptionId":"ws-sub-1" } }
// ← { "jsonrpc":"2.0","id":61,"result":{ "success": true } }
```

`success` is `false` if the subscription id is unknown for this connection.

The [routing preparation](./workspace-routing.md#resource-lifetimes-and-subscription-cleanup)
adds optional `workspaceId` for workspace-owned teardown. Capture it with the
subscription ID, including subscriptions for source-workspace export progress.
It is required by a future forwarded workspace call, while existing direct
`{ subscriptionId }` callers remain compatible. This field does not change the
connection-local registry or the `{ success }` result.

Use this canonical method to remove an **agent collection-channel** subscription:
`events.unsubscribe { subscriptionId, workspaceId }`. The current connection
dispatcher removes both firehose and snapshot registrations from the same
registry. Adding `workspaceId` to the bare collection alias `agent.unsubscribe`
would instead select its distinct legacy service handler (§5.5); that handler
and its existing required workspace field remain unchanged.

### 6.3 `events.event` notification (server → client)

Matching events are pushed as JSON-RPC **notifications** (no `id`):

```json
{ "jsonrpc":"2.0","method":"events.event","params":{
  "subscriptionId":"ws-sub-1",
  "event":{
    "type":"note:updated",
    "workspaceId":"ws-abc",
    "id":"evt-789",
    "timestamp":"2026-06-17T04:35:04.055Z",
    "actor":{ "type":"agent","id":"agent-123","name":"Coordinator" },
    "data":{ "noteId":"spec","title":"Spec","action":"update" }
  } } }
```

The `event` object carries exactly: `type`, `workspaceId`, `id`, `timestamp`, `actor`, `data`.If one event matches several of a client's subscriptions, the client receives **one notificationper matching subscription** (each tagged with its `subscriptionId`). Clients should de-dupe on`event.id` when they hold overlapping subscriptions.

**Submission correlation.** With `submissionCorrelation: 1`,
`agent:queue:updated.data.queue` rows carry complete `submissionIds` plus explicit
`mergeEligible`; consumed `agent:queue:processing.data.queuedMessages` carry the
same aliases and `mergeEligible: false`. Human `agent:message.data.submissionIds`
echoes the persisted row's `metadata.submissionIds`, including all absorbed
submissions even if delivery precedes the enqueue reply. Batch aliases remain
per row and per trusted author. Legacy rows may omit the fields. Processing is
attempt evidence, not confirmed transcript persistence; late replies cannot seed
duplicate optimistic rows. Full queue snapshots include
draining overlays with `mergeEligible: false`; only eligible live entries may be
true. Confirmed retry/restored queue rows coexist with history, even with the same
ID and no failure marker. Combined recovery snapshots/echoes use per-source
`recoverySources` instead of a head-attributed alias union. Ambiguous overlay versus
restoration evidence requires a fresh, locally fenced queue read; see the
[complete contract and precedence table](./methods/agents.md#submission-correlation-and-optimistic-display-additive-extension).
No new event types or event-envelope revision fields are introduced.

**Prepared queued delivery groups.** Combined retry rows may additionally carry
`deliveryGroups` in `agent:queue:updated.data.queue` and
`agent:queue:processing.data.queuedMessages`. Each ordered group keeps one source
message's text with its own images/files. The row retains its head authority and
existing controls; groups do not grant separate edit/remove/send rights. The
aggregate fields remain available for older clients. Field presence enables
grouped display independently of submission correlation. See the
[delivery, persistence and edit contract](./methods/agents.md#queued-delivery-groups-prepared-additive-extension).

#### Generic stream loss

The negotiated `events.lost` notification conservatively invalidates an admitted
generic subscription after bus overflow, even without another matching event.
It carries `{ subscriptionId, generation, scope: { workspaceId } }`; generation is
an exact decimal u64 string, and unscoped `workspaceId` is `null`. See the
[complete loss, membership and recovery contract](event-stream-recovery.md).
This is socket-private control, not a domain event or replay guarantee.
The same capability requires `events.fence { subscriptionIds }`, whose bulk-lane
reply brackets unversioned recovery reads after the named receivers drain their
captured bus boundaries. See the [causal boundary](event-stream-recovery.md#causal-recovery-boundary-eventsfence).

#### Private repository context retirement

**Additive contract:** the
[repository context contract](methods/workspace.md#repository-context)
adds `workspace.repositoryContext.retired` on the original physical connection.
It is a socket-private JSON-RPC control notification, not an `events.event`
publication or an `event-types.json` entry. No `events.subscribe` call is involved.
It has no request `id`, `subscriptionId`, event envelope, root or account payload:

```json
{"jsonrpc":"2.0","method":"workspace.repositoryContext.retired","params":{"lifetimeIds":["lease-example"],"sequence":"1","allRetired":false,"terminal":false}}
```

The four parameters shown are the complete shape. The feed begins at original
connection binding, before acquisition, with cursor `"0"`. Ordinary retirement
names one original lifetime and advances the checked canonical decimal u64 string
`sequence`; both flags are false. Terminal feed loss, gap or overflow invalidates
all its references, with `lifetimeIds: []`, `allRetired: true` and `terminal: true`.
If the cursor is exhausted, the terminal value remains `"18446744073709551615"`:
honor `terminal` even without a larger cursor; never wrap or compare through a
JavaScript `Number`.

The client must invalidate all local references on feed loss even if the terminal
frame cannot be delivered. A closed original feed never becomes usable again;
a new physical connection starts a new lifecycle and cannot inherit queued work.
The [client ordering](10-thin-client.md#repository-context-lifecycle)
reconciles notices received while capture awaits. Delayed or missing notices do
not replace the server's entry and consuming-reply checks.

#### Private repository selection retirement

**Additive contract:** the
[repository selection contract](methods/workspace.md#repository-selection)
adds `workspace.repositorySelection.retired` on its original physical connection.
This is a separate private feed from repository context retirement. It is not a
global `events.event`, an `event-types.json` entry or an MCP surface, and needs no
`events.subscribe` call. The four parameters below are complete; there is no
request `id`, subscription ID, root, account or receipt payload:

```json
{"jsonrpc":"2.0","method":"workspace.repositorySelection.retired","params":{"selectionIds":["selection-example"],"sequence":"1","allRetired":false,"terminal":false}}
```

The original feed begins at cursor `"0"`. A normal notice names one original
selection ID and advances its checked canonical decimal u64 string `sequence`.
It retires **effect admission**, including when an operation completes. It does
not assert effect failure or erase a known historical receipt. Pending/settled
reconciliation still uses the original connection's valid disclosure authority.

A terminal/all-retired notice, missing/gapped cursor or receiver loss closes the
feed and invalidates all its references. On exhaustion, the terminal cursor can
remain at MAX; process the terminal flag even without a larger cursor:

```json
{"jsonrpc":"2.0","method":"workspace.repositorySelection.retired","params":{"selectionIds":[],"sequence":"18446744073709551615","allRetired":true,"terminal":true}}
```

Never wrap or round cursors through a JavaScript `Number`. Feed loss must be handled
even if its terminal frame cannot arrive; the original feed never silently renews.
Invalidating references does not change a receipt already known to the client.
An effect lost before a known receipt remains uncertain, not rolled back. Install
the handler before capture and reconcile notices across the acquisition gap as
specified by the [client lifecycle](10-thin-client.md#repository-selection-lifecycle).
Delayed or missing notices never override server entry/final checks. The queue is
bounded to 64 notices and each forward has a 5-second timeout.

#### Private native review retirement

**Additive contract:** the [native review contract](methods/change-tracking.md#native-review-preparation-and-receipts)
adds `accept-changes.retired` on the original physical socket. This is its own
control feed, separate from context/selection feeds and global `events.event`.
There is no `events.subscribe` call, `event-types.json` entry, MCP registration,
request `id`, subscription envelope, root, account or receipt payload. The four
parameters are complete:

```json
{"jsonrpc":"2.0","method":"accept-changes.retired","params":{"operationIds":["operation-example"],"sequence":"1","allRetired":false,"terminal":false}}
```

The original feed starts at cursor `"0"`. Ordinary retirement advances the checked
canonical decimal u64 string sequence and names one operation, including when it
settles. It retires stage admission; it does not erase a retained historical
receipt or establish effect failure. Original-socket reconciliation remains
subject to its separate disclosure authority and retention limit.

Feed loss, overflow or terminal closure invalidates all original references; a
client-detected unexplained cursor gap must do the same. A terminal frame has
empty operation IDs and both flags true. At exhaustion it remains at MAX:

```json
{"jsonrpc":"2.0","method":"accept-changes.retired","params":{"operationIds":[],"sequence":"18446744073709551615","allRetired":true,"terminal":true}}
```

Honor terminal even without a larger cursor; never round or wrap it through a
JavaScript `Number`. Handle feed loss even if its terminal frame cannot arrive.
Retain known receipts independently; an unknown old effect cannot be reconciled
by replacing the connection. The feed holds at most 64 notices, with a 5-second
send budget. Install the handler before preparation and reconcile the await gap
as specified by the [client lifecycle](10-thin-client.md#native-review-lifecycle).
Missing or delayed notices never replace server entry/stage/final checks.

#### Commit companion retirement

The [commit companion contract](methods/change-tracking.md#commit-companion-preparation)
reuses the original socket's `accept-changes.retired` feed and its exact four
parameters above. It adds no notification, global event, root/account/receipt
payload, subscription or MCP binding.

Normal parent write retirement closes the parent's write admission and preserves
its history. It does not itself establish closure of the separate private
companion intent; that intent still needs actual eligible completion and the
original guarded reply transfer. Never revive the retired parent write handle or
use a retained receipt as a child grant. A published child has a distinct operation
ID and its own lease/notices. Parent expiry alone does not retire that child;
explicit release or lost context/authority/socket retires linked future admission.

Preserve the existing decimal cursor, terminal MAX, overflow and feed-loss rules.
A terminal or unexplained gap closes original references, even if a known receipt
remains in local history. Reconciliation and late cleanup use only the original
connection and cannot recreate eligibility. The [client lifecycle](10-thin-client.md#commit-companion-lifecycle)
must distinguish normal write retirement from companion closure without treating
either as evidence that a committed effect was rolled back.

#### Private resource-read retirement

**Additive contract:** the [explicit resource-read contract](methods/repository-resources.md)
uses `sourceControl.read.retired` on the physical connection that captured the
read lifetime. It is a private control feed, separate from repository inventory,
selection and native review feeds. It has no global subscription, event envelope,
root/account payload or `event-types.json` entry. Clients do not call
`events.subscribe` for it. The contract has exactly four parameters,
with no request `id` or subscription ID:

```json
{"jsonrpc":"2.0","method":"sourceControl.read.retired","params":{"readLifetimeIds":["original-read-example"],"sequence":"1","allRetired":false,"terminal":false}}
```

The feed begins at cursor `"0"`. `sequence` is a checked canonical decimal u64
string; normal retirement names one lifetime and advances the cursor. Capture's
`retirementSequence` reflects this same original feed. There is one receiver per
connection and at most 64 queued notices. Overflow, sequence exhaustion or feed
closure retires all original scopes. The terminal shape uses an empty ID array
and both flags true; at exhaustion its sequence remains MAX:

```json
{"jsonrpc":"2.0","method":"sourceControl.read.retired","params":{"readLifetimeIds":[],"sequence":"18446744073709551615","allRetired":true,"terminal":true}}
```

Honor terminal even without a larger cursor; never round through JavaScript
`Number` or wrap. Each forward has a 5-second send budget. Timeout, dropped output
or lost receiver closes the original feed; a client must invalidate references
even if the terminal frame cannot arrive. These shapes and limits correspond to
the resource-read contract; an installed daemon must advertise its capability.

Install the original feed handler before capture and reconcile retirement received
while acquisition awaits using its returned `retirementSequence`. Expiry, release,
cancellation, authority loss and socket loss make the original reference unusable.
Overflow, feed loss, an unexplained cursor gap or malformed scope/revision
information must fail closed. A delayed notice cannot override the
server's final reply-admission checks. Dispose pending UI consumers on retirement
and reject late success or error from an old scope; reconnect cannot adopt it.
See the [client lifecycle](methods/repository-resources.md#client-lifecycle).

#### Private resource-read invalidation (15.1)

The scoped page contract adds `sourceControl.read.invalidated` on the same
original physical connection. Its four parameters are `readLifetimeIds`,
`sequence`, `repository` and `coverage`; the [complete coverage forms](methods/repository-resources.md#current-authority-and-retained-data)
are project, resource and list-kind. For example:

```json
{"jsonrpc":"2.0","method":"sourceControl.read.invalidated","params":{"readLifetimeIds":["original-read-example"],"sequence":"2","repository":{"provider":"gitlab","instanceBaseUrl":"https://gitlab.example:8443/gitlab","projectPath":"group/subgroup/project"},"coverage":{"kind":"list","resourceKind":"merge-request"}}}
```

This is a socket-private control notice, not a global event or permission grant.
It has no subscription ID, provider payload, account identifier or
`event-types.json` entry. Require `repositoryResourcePages: 1`; the legacy
detail-only capability does not imply this extension.

Invalidation and retirement advance one shared canonical decimal sequence.
Install handling for both before scoped capture and reconcile either across the
capture await. The original queue, gap, terminal, send-budget and feed-loss
rules above apply to both. Coverage invalidation makes matching observations
unusable without itself releasing their lifetimes; connection-level credential
rejection retires affected lifetimes. List-only denial does not erase
independently readable details. Never move an observation or lifetime to a new
connection, or treat a later unrelated success as recovery.

### 6.4 Filter semantics

`eventTypes` is compiled to a type filter (and an optional `workspaceId` equality filter):

- **Single exact type** → equality match.
- **Multiple exact types** → membership (`in`) match.
- **Single **`prefix:*` → `starts_with "prefix:"`.
- **Multiple wildcards / mixed wildcard+exact** → a regex anchored match combining the prefixesand exact types.

All filters on a subscription are combined with **AND**. Delivery is gated *only* by this filtermatch — the bridge does not maintain any additional allow/deny list.

### 6.5 Event taxonomy

`actor.type` is one of `user | agent | system | external | tool`. Common event types(`namespace:name`) a client will encounter:

> **Machine-readable catalog.** The complete type list, plus the discriminated payload values
> (`task:ready-tasks-changed` reasons, `workspace:updated` change keys), is published as the
> sidecar [`event-types.json`](./event-types.json) — a copy of the intentd golden
> `crates/intent-core/tests/goldens/event_types.json` (generated from
> `intent_core::events::ALL_EVENT_TYPES`; regenerate with `INTENTD_UPDATE_GOLDENS=1 cargo test -p
> intent-core --test events`) that is also vendored as the iOS fixture
> `IntentTests/Fixtures/event_types.json`. **The sidecar may lead the pinned copies.** To add a
> type: land the monorepo PR first (add it to this sidecar in the golden's byte layout and mention
> it in this file), then merge the intentd PR (catalog + golden) and the iOS fixture; the submodule
> bump lands green. `make event-catalog-check` (part of `make docs-check`;
> `scripts/check-event-catalog.mjs`) **warns** while a vendored copy lacks a type, discriminator,
> or discriminator value the sidecar carries ("docs lead the pin"), and **fails** when a copy
> carries something the sidecar lacks or differs in `version` / `path` / `kind` / `absent` (update
> `event-types.json` from the golden and mention the type here), when a copy that agrees with the
> sidecar is not byte-identical to it (ordering / formatting drift), or when a sidecar type is not
> mentioned in this file.

| Namespace | Types (selected) | Notes |
| --- | --- | --- |
| discussion | discussion:activity | Versioned activity of one explicitly addressed invocation. `data = { workspaceId, conversationId, messageId, activity }`; see [the activity contract](./methods/multiplayer.md#correlated-agent-activity-and-controls). Transient, human-only delivery with current conversation access checks. Restore from `discussion.list`; merge by message/agent and increasing activity version. Requires `discussionAgentActivity: 1`. |
| discussion | discussion:created, discussion:updated | Committed workspace-wide creation or rename. `data = { workspaceId, conversationId, conversation }`; requires `discussionManagement: 1`. Transient, human-member-only delivery; no agent subscriptions or event history. Reconcile through conversation discovery. |
| discussion | discussion:deleted | Committed workspace-wide deletion, including default. `data = { workspaceId, conversationId }`; requires `discussionManagement: 1`. Transient, human-member-only delivery; no agent subscriptions or event history. Remove panes/state and reject stale responses/events for that ID. |
| discussion | discussion:message | One committed human or explicitly participating agent message (§5.55). `data = { workspaceId, conversationId, conversation, message }`, with the complete `DiscussionConversation` and `DiscussionMessage` from [the discussion contract](./methods/multiplayer.md#555-workspace-discussions). Transient / broadcast-only: `discussion.list` supplies conversation-scoped history and forward catch-up. Clients route by workspace and conversation, merge by server message `id`, and sort by `sequence`. Delivery rechecks workspace membership and private conversation participation, including for owners. Agents cannot subscribe to or receive discussion events. All event history queries exclude discussion rows, including those from development builds. The broadcast itself never dispatches an agent turn; explicit `recipientAgentIds` use the separate agent delivery queue under `discussionAgentMessaging: 1`. |
| discussion | discussion:reaction | A changed human or explicitly granted agent reaction (§5.55), gated by `discussionMessageActions: 1`; expanded choices and bounded reactor snapshots require `discussionReactions: 1`. `data = { workspaceId, conversationId, messageId, reactions, reactionVersion }`. Each recipient receives its own `reacted` flags after membership/participant checks. Transient and excluded from event history and agent subscriptions. No message sequence or unread-count change; clients merge aggregates by nondecreasing version and refresh displayed-message reactions after reconnect. |
| file | file:changed, file:created, file:deleted, file:renamed | `file:changed` is the canonical type — discriminate on `data.action = create\|modify\|delete\|rename`. `file:created` and `file:deleted` are emitted by the watcher alongside `file:changed` (new in intentd); `file:renamed` is registered in the taxonomy but **reserved-but-unused** (no emitter today — `rename` is surfaced through `file:changed` with `data.action = rename`). |
| note | note:created, note:updated, note:deleted | data.noteId, data.title, data.action — `{ noteId, title, action }` payload built by `note_change_event` (`intent-services/src/lib.rs`). No `path` field (never emitted). **Linked-checkbox materialization** ([intent-hq/intent#4255](https://github.com/intent-hq/intent/issues/4255); §5.4 "Linked checkboxes are projections of the task note"): a task-note status write (`task.updateNoteStatus`, `task.markAsTask`, `task.assignAgent`, or a `task.updateStatus` / `task.update` redirected from a linked line) also emits ONE `note:updated` (`action: "update"`) per **parent** note whose linked checkbox markers it rewrote — `noteId` is the parent, not the task — and none for a parent whose markers already matched, so a subscriber keyed on a note sees its checkbox state converge without a task-event join. |
| line-attribution (new in intentd) | line-attribution:updated | Emitted after the daemon recomputes per-line attributions for a note (§5.2.1). data = { workspaceId, noteId, attributions } where `attributions` is the FE-parity `Record<lineNumber, { timestamp, author? }>`. Self-sufficient payload (§6.7) so the FE gutter re-renders without a follow-up `note.lineAttribution.load`. **Transient / broadcast-only** (same publish path as `chat:stream:delta`): never persisted to the event table, so it is invisible to `event.query` / §5.10 historical reads — the durable snapshot lives in `note_line_attribution` and is served by `note.lineAttribution.load` (§5.2.1). |
| task | task:created, task:updated, task:status-changed, task:ready-tasks-changed, task:agent-linked, task:agent-unlinked | status + ready-task-id list. Details below the table. |
| workspace task statistics | workspace:task-stats-changed | `{ workspaceId, taskStats: { total, completed, inProgress } }`; authoritative counts, published only when the task-statistics projection changes. See payload-bearing task updates below. |
| agent (workers) | agent:workers-changed | Transient complete `WorkerSnapshot` (§5.5b); provider observations only, no turn/activity/completion effect. See [worker contract](./methods/agent-workers.md). |
| agent (lifecycle) | agent:started *(declared, not emitted by intentd)*, agent:completed, agent:failed, agent:idle, agent:created, agent:deleted, agent:delete-scheduled *(v6.7)*, agent:delete-cancelled *(v6.7)*, agent:retired *(v7.5)*, agent:restored, agent:renamed, agent:updated, agent:status-changed | Details below the table. |
| agent (messaging) | agent:message, agent:last-message, agent:message:sent, agent:message:received, agent:user-message:sent, agent:tool:call | `agent:message` is the emitted per-persist transcript signal — fired whenever a message row is appended (user send, `agent.appendMessage`, system markers) with `data { agentId, messageId, role, appMessageId?, turnId?, queuedMessageId? }`; discriminate the user-row echo on `role == "user"`. Details below the table. |
| agent (subscriptions) | agent:subscribed, agent:unsubscribed, agent:woken-by-subscription, agent:delivery-confirmed, agent:event-delivery-failed, agent:event-delivery-timeout, agent:subscriptions-restored, agent:subscriptions-changed, agent:message:delivery-failed | `agent:subscriptions-changed` (emitted by intentd) fires when a parent's completion-watch set changes — a watch is added (`agent.delegate` auto-watch, MCP `create_agent` auto-watch) or removed by wake delivery (deliver-once retirement of an ungrouped watch, `after_all` group clear after its aggregated wake). data = { agentId, isWaitingForOtherAgents, waitingForAgentIds } — the refreshed waiting-flag snapshot for that parent (same waiting state exposed by `agent.getSubscriptions`, §5.5; `report_delivered` watches are excluded, the same exclusion as the §5.5 `AgentLite` flags and the settlement predicate — [monorepo#1649](https://github.com/intent-hq/monorepo/issues/1649)); self-sufficient (§6.7) so clients converge without polling `agent.getSubscriptions` |
| agent (attention, new in intentd) | agent:attention-requested | Details below the table. |
| agent (streaming) | agent:stream:start, agent:stream:activity, agent:stream:end | see §7 — `agent:stream:activity` is the rename of `agent:stream:chunk` ([intent-hq/intentd#775](https://github.com/intent-hq/intentd/pull/775)) that dropped the per-chunk transcript delta (the incremental `content` firehose, which moved to the internal `chat:stream:delta`); it (and the terminal `agent:stream:end`) carries the server-derived live-preview fields `lastAgentResponse?` / `digest?` ([intent-hq/intentd#792](https://github.com/intent-hq/intentd/pull/792)) — a capped derived preview, not the raw delta stream; it is emitted from both the text-chunk arm and the tool-call arm sharing one throttle window, the tool arm additionally carrying `lastToolUse?` ([monorepo#1414](https://github.com/intent-hq/monorepo/issues/1414), §7); `agent:stream:start` is emitted **only** for agent-initiated (harness-wake) turns (§6.6) |
| chat (internal content feed, new in intentd) | chat:stream:delta | The content-bearing per-chunk stream payload ([intent-hq/intentd#775](https://github.com/intent-hq/intentd/pull/775) — where the former `agent:stream:chunk` content moved). data = { agentId, content, messageId, blockIndex, blockId, blockType, streamId? } (the §7.1 block-identity enrichment). `blockType` is `"text"` for assistant text, `"thinking"` for streamed reasoning (ACP `agent_thought_chunk`, additive within v6.0 — [intent-hq/intentd#973](https://github.com/intent-hq/intentd/pull/973); it rides the same chunk shape and the same stable `{messageId}:{blockIndex}` id), or the passthrough block's own type otherwise. Deliberately **outside** the `agent:*` family so `agent:*` / `agent:stream:*` `events.subscribe` filters never receive the high-volume transcript firehose — external subscribers get the throttled `agent:stream:activity` signal (liveness plus the capped server-derived preview fields, §7) instead; the §7.1 `chat.subscribe` forwarder is its one consumer. **Transient / broadcast-only** (§7): never persisted, invisible to `event.query` (§5.10) |
| agent (stream status, new in intentd) | agent:stream:status | Turn-startup hints plus mid-turn liveness advisories. data = { agentId, workspaceId, phase, message, level, timestamp, silentMs? } where `phase ∈ { launch, init, session-create, session-load, prompt, stalled, resumed }`, `timestamp` is epoch-ms, and `silentMs?` is present only for `phase: "stalled"` (see the stall advisories below). Details below the table. |
| agent (queue) | agent:queue:updated, agent:queue:processing, agent:queue:processing-cancelled, agent:queue:stale-message | Details below the table. |
| agent (process registry, new in intentd) | agent:process:queued, agent:process:resumed, agent:process:evicted | Process-cap lifecycle of the daemon-global agent process registry (the `agents.maxConcurrent` cap, §5.12; monorepo#2063). Emitted when a spawn queues for admission, when a queued spawn resumes, and when the registry evicts the LRU idle process to admit a new one. All three carry the self-sufficient payload (§6.7) `data { agentId, used, cap, reason }` — `used` is the registered process count at emit time, `cap` the global slot cap, and `reason` (additive, monorepo#2063) is `"slots"` (the concurrency slot cap: all slots active / a slot freed), `"memory-budget"` (the aggregate memory budget over the daemon's descendant tree, active only when a budget is installed and sampling), or `"idle-ttl"` (additive, monorepo#3040; `agent:process:evicted` only — the TTL idle sweep, `agents.idleReapMinutes` §5.12, reaped the process; the sweep never queues or resumes, so the other two types never carry it). A queued waiter remembers the reason it parked under, so its matching `agent:process:resumed` echoes the same value; an eviction is labeled by the constraint that forced it, and when both constraints bind at once the budget wins the label (a freed slot alone cannot clear it). An eviction — TTL sweep included — only kills the child process; the agent session row survives and the next `agent.sendMessage` restores it transparently (lazy respawn, §5.5), so clients should treat `agent:process:evicted` as "process parked", not "agent gone". Best-effort publish: the payload needs a workspace lookup from the agent's session row, so an event for an agent whose session is missing (mid-create or already deleted) is skipped rather than blocking the registry path. Actor: agent (the affected agent's id). |
| workspace | workspace:created, workspace:updated, workspace:deleted, workspace:delete-scheduled *(v6.7)*, workspace:delete-cancelled *(v6.7)*, workspace:opened, workspace:closed, workspace:activity, workspace:activity-changed, workspace:attention-changed, workspace:context-changed | Details below the table. |
| workspace setup (new in intentd) | workspace:setup:started, workspace:setup:completed | Setup-stage lifecycle of `workspace.create` (§5.1 setup script execution; additive). `workspace:setup:started` → data `{ workspaceId }` — fires iff an effective setup script was resolved and a spawn will be attempted. `workspace:setup:completed` → data `{ workspaceId, ranScript, exitCode? }` — exactly one per logical create, on every terminal path of the setup stage: `ranScript` is `true` only when the script's terminal actually spawned, and `exitCode` (u32) is present only when the script ran to exit and its status was observable — **omitted (never `null`) otherwise**, so `{ ranScript: false }` covers the no-script, `skipIsolation`/no-worktree, and pre-spawn-failure paths. Idempotent `workspace.create` replays publish neither event. Actor: system; self-sufficient payloads (§6.7). Consumed internally by the watcher registry: per-workspace watcher registration after `workspace:created` is deferred until this completion (60s backstop; a `workspace.open` during the setup window supersedes the deferral and starts the watchers immediately), so setup-window file churn never surfaces as `file:*` unless the backstop fires or the workspace is opened mid-setup. |
| spec/goal | spec:updated, goal:updated |  |
| comment | comment:added, comment:deleted, comment:resolved | `comment:added` keeps `{ noteId, commentId }`; full comment reads and subscription re-reads carry the stored optional `authorPrincipalId` / `authorIdentity` (§5.3). These are durable ID-based events, not a second source of authorship. `comment:deleted` is emitted after a successful `comment.delete`, with `{ noteId, commentId, threadId }` retained from the deleted row; failed or out-of-scope deletions emit nothing. `comment:resolved` is emitted by `comment.resolveThread` (§5.3); self-sufficient payload `{ noteId, threadId, resolved }` lets a client flip the thread's resolved state without a follow-up read. |
| pr (new in intentd) | pr:linked, pr:updated, pr:unlinked | Emitted **only on change** by the background / on-demand PR refresh — and, since [intent-hq/intentd#1923](https://github.com/intent-hq/intentd/pull/1923), `pr:updated` is also emitted by the `github.pulls.get` fold (§5.27): a successful hover-card fetch is upserted into every non-archived, non-remote workspace referencing the PR by URL, and a persisted delta emits the same `pr:updated` payload (never `pr:linked` / `pr:unlinked` — the fold is passive and re-shapes no linkage). Self-sufficient payloads: `pr:linked` → `{ workspaceId, prNumber, prUrl, prStatus, activePullRequest, pullRequests }`, `pr:updated` → `{ workspaceId, prNumber, prStatus, activePullRequest, pullRequests }`, `pr:unlinked` → `{ workspaceId }`. `pullRequests` is the daemon-owned `PullRequestInfo[]` list (every refreshed/discovered/created PR upserted by number, merged/closed PRs retained) so clients can render the full per-branch PR list without a refetch; it is always an array on the wire (`[]` when empty, never `null`). Payloads carry the **stored workspace-level** list: the list-emit merge of git-root + monitor PRs (§5.1 PR-field ownership) applies only to the `workspace.list` / lite `workspace.subscribe` seq-0 rows, never to `pr:*` payloads. |
| agent (permission, new in intentd) | agent:permission:request, agent:permission:resolved | The interactive permission flow (§8). `agent:permission:request` carries the normalized `PermissionRequestData`; `agent:permission:resolved` carries the chosen outcome (`selected`/`cancelled`). Both are scoped to the agent (`sessionId == agentId`) and visible only to current managers of its workspace, including retained guest owners; see §8. |
| settings (new in intentd) | settings:changed | Emitted after any committed settings mutation (§5.12), including update, reset, and live reload. data = { changes: [{ path, value, origin? }], revision: number }; sensitive values are redacted. TOML-backed changes carry their post-commit `origin` (`default`, `file`, or `flag`), including same-value origin transitions, so cached definitions converge without a follow-up read. The revision matches the triggering RPC result when one exists. |
| storage (new in intentd) | storage:updated, storage:cleanup-completed | Global (no `workspaceId`, owner-only) disk space monitoring and cleanup lifecycle (§5.61). `storage:updated` → data `{ scannedAt?, totalReclaimableBytes, availableBytes?, consumptionBytesPerSec? }` fires when a background storage scan completes or a disk sample changes pressure state; clients re-read `storage.status`. `storage:cleanup-completed` → data `{ trigger: "manual" \| "auto_low_space" \| "auto_predicted", itemsDeleted, totalBytesFreed, availableBytes? }` fires after manual or proactive cleanup removes one or more directories. Actor: system. |
| provider auth flow | providers:auth-flow-changed | Emitted on each phase transition or auth-URL/code-prompt update of a daemon-owned guided provider sign-in flow ([§5.62](./methods/provider-auth-flow.md)). `data` is the `ProviderAuthFlowSnapshot` (`{ flowId, providerId, mode, phase, browserAuthUrl?, manualAuthUrl?, callbackPort?, acceptsCode, profileId?, providerRef?, identity?, error? }`). Global (no `workspaceId`), administrator-only; never carries secret tokens or OAuth callback codes. |
| provider profiles (prepared) | providers:profiles-changed | Emitted once per committed `providers.profiles.*` mutation (create, update and delete change exactly one profile; a reorder has `change: "reordered"` with `baseProviderId` and no `profileId`; re-list to read the order) and once per change in a profile's `activation.runningProcesses` (`change: "activation"`, no `profile`; re-list to read the count), and for the Default configuration's overrides (`change: "default-updated"` with `envChanged` on `providers.profiles.updateDefault`, `"default-activation"` on a Default activation-count change; both carry `baseProviderId` and no `profileId` or `profile`); `revision` increases by one per event ([§5.54](./methods/provider-profiles.md#events)). data = { revision, change: "created" \| "updated" \| "deleted" \| "activation" \| "reordered" \| "default-updated" \| "default-activation", profileId?, baseProviderId?, profile?: { id, providerRef, baseProviderId, name, backup }, envChanged?: boolean }. Global (no `workspaceId`); never carries environment keys or values; `profile` is omitted on delete, activation, reorder and Default events. |
| github (new in intentd) | github:auth-changed | Terminal transitions of the GitHub auth surface (§5.27). data = { status: "authorized"\|"expired"\|"denied"\|"error"\|"revoked" } — device-flow outcomes from the daemon's background poll, plus `revoked` from `github.revoke`. Global (no `workspaceId`, like `settings:changed`); never carries a token or code. Since v10.5 the github auth surface is served through the provider-generic `sourceControl.*` methods: every github transition still emits this event with the **unchanged** payload, alongside the `sourceControl:auth-changed` twin below. |
| sourceControl (new in intentd, v10.5) | sourceControl:auth-changed | Terminal transitions of the provider-generic forge auth surface (§5.27 "Provider-generic auth — `sourceControl.*`"). data = { provider: "github"\|"gitlab", host: string, status: "authorized"\|"expired"\|"denied"\|"error"\|"revoked" } — device-grant outcomes from the daemon's background poll, `authorized` also from a successful PAT connect (`sourceControl.connect { method: "pat" }`), and `revoked` from `sourceControl.revoke`. `host` is the resolved host the transition applies to (`"github.com"` for github; the GitLab instance otherwise), so clients keyed on `(provider, host)` can ignore other instances. Emitted for **every** provider — github transitions emit both this event and `github:auth-changed`; gitlab transitions emit only this one. Global (no `workspaceId`); never carries a token, device code or PAT. Listed in the `event-types.json` sidecar ahead of the intentd pin that adds it to the golden ("docs lead the pin"; [intent-hq/intentd#2024](https://github.com/intent-hq/intentd/pull/2024)). |
| skills (new in intentd) | skills:changed | Emitted when discovered skill metadata changes for a workspace. The daemon watches the eight scan roots (user p1-4 + project p5-8) and linked targets via shared `notify` watchers; a SKILL.md or linked target change invalidates cached reads and triggers discovery (500ms debounce). It compares against a private event baseline, so a concurrent read does not consume the change. User-tier changes affect all workspaces; project-tier changes are workspace-scoped. data = { workspaceId, agentId? }. `agentId` is present only when the catalog a remote agent's machine reported changed ([skills of a remote agent](./methods/agent-aux.md#skills-of-a-remote-agent)); re-read `skill.list` with that `agentId`. A client showing a remote agent's skills ignores events without `agentId` for it. Clients should re-fetch `skill.list` (§5.34) and imported specialist dependency information to refresh skill availability. |
| specialists (new in intentd) | specialists:changed | Emitted when the resolved specialist set or import diagnostics change for a workspace. The daemon watches user and project `.intent/specialists` and `.claude/agents` tiers, including linked Claude targets; `CLAUDE_CONFIG_DIR` can replace the user `.claude` root (§5.11). File changes and link replacements trigger discovery for affected workspaces (500ms debounce), and an event is emitted only when the catalog fingerprint changes. User-tier changes affect all open workspaces; project-tier changes are workspace-scoped. The bundled tier (including its compile-time embedded floor) is static and unwatched. Actor: system. data = { workspaceId }. Clients should re-fetch the applicable specialist catalog (§5.11) to refresh the roster and import diagnostics. |
| mcp | mcp:notification | data.topic, payload. The agent→BE MCP callback — distinct from the `mcp.servers.*` lifecycle surface. |
| mcp.servers (new in intentd) | mcp.servers:status-changed | Health/lifecycle of **external** MCP servers (§5.22). data = { serverId, status: McpServerStatus }. Emitted on every state transition; self-sufficient payload (§6.7). |
| mcp.events (docs-first) | mcp.events:subscription-changed | Lifecycle of durable MCP Events extension subscriptions (§5.22.3). data = { workspaceId, subscription: McpEventSubscription }. Emitted on create, state transition, cursor/error change, cancel, expiry, or revocation; self-sufficient payload (§6.7), owner-only. |
| mcp.elicitation (docs-first) | mcp.elicitation:requested, mcp.elicitation:resolved | Interactive MRTR `input_required` elicitation lifecycle (§5.22.4). `mcp.elicitation:requested` carries `{ workspaceId, elicitation: McpElicitationRequest }`; `mcp.elicitation:resolved` carries `{ workspaceId, requestId, action: "accept"\|"decline"\|"cancel"\|"timeout" }`. Transient, workspace-scoped, owner-only; never carries submitted form values on resolved events. |
| git / terminal / test / build | git:commit, git:push, git:pull, git:branch, git:merge, terminal:command, test:started, test:completed, build:started, build:completed | Mostly reserved-but-unused (`git:push`, `git:branch`, `git:merge`, `test:*`, `build:*` are catalogued but not emitted today). `git:commit` is emitted by `git.agentCommit` (§5.6) with `data { workspaceId, operation: "commit", commit, message, files }` (the reserved FE `GitOperationEvent` shape) — a root-targeted `git.agentCommit` (`gitRootId`, v9.2) additionally carries `gitRootId` on the payload, primary-worktree commits are byte-identical to before; `git:pull` is emitted by `git.pull` (§5.6) on a successful pull with `data { workspaceId, operation: "pull", branch }` (same reserved shape, `commit`/`message`/`files` omitted) and requires a persisted workspace row whose `worktreePath` matches `repoPath` — the workspace-create auto-pull runs before the row exists and stays silent by design. Both successful paths also emit a follow-up `changes:git-status` so subscribers can refresh without a follow-up `git.status`. |
| git.clone (new in intentd) | git:clone:progress, git:clone:done | Streaming `git.clone` (§5.6), correlated by `data.requestId`; the same frames also carry `workspace.create` provisioning progress (§5.1). `git:clone:progress` → `data { requestId, phase, percent, message, progressId?, transfer? }` where `phase ∈ { starting, counting, compressing, receiving, resolving, checkout, complete }` — plus, on `workspace.create` streams, `submodules` (aggregated `--recurse-submodules` progress, "Cloning submodules (N/M)"; appears on the create-orchestrated clone with or without a `progressId`) and, under a `progressId` only, `cache` (repo-cache ensure/refresh), `base-refresh` (base fetch), `cow-copy` (CoW checkout copy), `worktree` (worktree add), `finalizing` (post-provisioning bookkeeping), and `agent` (starting a placed initial agent on its machine) — and `percent` is `0..=100`. `git:clone:done` → `data { requestId, ok, error?, errorCode?, progressId? }`; `error` is present iff `ok == false` and never carries the source URL or credentials; `errorCode` is present only when the failure was classified per the clone failure taxonomy (§9.1) — `path-invalid`, `askpass-missing`, `auth-required`, `repo-not-found`, `access-denied`, `network`, `destination-exists-non-empty` (the `clone-failed` catch-all is never emitted as `errorCode`; unclassified failures omit the key). `progressId` and `transfer`: see **Clone progress ids** and **Clone download counters** below. |
| host.execStream (new in intentd) | host:exec:stdout, host:exec:stderr, host:exec:exit | Streaming `host.execStream` (§5.14), correlated by `data.requestId`. `host:exec:stdout` / `host:exec:stderr` → `data { requestId, chunk }` (base64) and are **transient / broadcast-only** (never persisted, invisible to `event.query` §5.10); `host:exec:exit` → `data { requestId, ok, exitCode?, timedOut?, cancelled?, exitReason? }` is emitted exactly once and stays durable (`exitReason: "memoryLimit"` when the workload memory limit killed one of its processes and it failed, intent-hq/intent#9809). Payloads never carry the command's argv or env. |
| app (new in intentd) | app:ui-navigate, app:ui-highlight, app:workspace-open | Daemon-owned UI-driving surface for the chief workspace; the FE events bridge subscribes and performs the action. `app:ui-navigate` → `{ route, workspaceId, agentId?, highlightId?, durationMs? }`, `app:ui-highlight` → `{ id, workspaceId, durationMs? }`, `app:workspace-open` → `{ workspaceId, agentId?, openInNewWindow? }`. |
| app library (prepared, §5.60) | app:installed, app:removed, app:approval-changed, app:secret-requested, app:secrets-changed, app:permission-request, app:permission-resolved | Intent apps ([§5.60](./methods/apps.md#events)); unrelated to the `app:ui-*` UI events above. `app:installed` → `{ appId, version, bundleHash, replaced }` (`app.install`, not `dryRun`); `app:removed` → `{ appId }` (`app.uninstall` that removed an app); `app:approval-changed` → `{ appId, bundleHash, status, level, features }` (`app.approve` / `app.revoke` / an `app.install` that reset approval). M3 (`intentAppsPrivileged: 1`): `app:secret-requested` → `{ appId, requestId, name, reason }`, `app:secrets-changed` → `{ appId, names }`, `app:permission-request` → `AppPermissionRequest`, `app:permission-resolved` → `{ appId, requestId, outcome }`; these four are not persisted. **Global** (no `workspaceId`), persisted, administrator connections only: not on the collaborator or host member event allowlists, and never delivered to app connections. |
| terminal (new in intentd) | terminal:data, terminal:exit, terminal:process, terminal:title, terminal:cwd | Live PTY streaming (§5.13). data.chunk (terminal:data) is base64. Additive cursor fields `data.daemonBootId`, `data.startOffset`, and `data.endOffset` identify the boot/session and half-open raw output byte range; offsets are decimal strings, assigned atomically with scrollback append. Reconcile with `terminal.getBuffer` by position, including delayed events and truncation (interactive terminal cursor contract, §5.13). `terminal:data` is **transient / broadcast-only** (same publish path as `chat:stream:delta`, §7): never persisted, invisible to `event.query` (§5.10); scrollback replay uses `terminal.getBuffer`. `terminal:exit` stays durable and is emitted after the stream task has broadcast every data chunk, so exit never overtakes data; its data is `{ terminalId, exitCode, signal, exitReason? }`, with `exitReason: "memoryLimit"` (additive, intent-hq/intent#9809) when the process failed after the workload memory limit killed one of its processes. `terminal:process` → data { terminalId, foregroundProcess, lastProcess } fires when the terminal's foreground program changes; both fields have the `terminal.list` meaning (§5.13). It is **transient** like `terminal:data`; clients that reconnect read the same fields from `terminal.list`. |
| script (new in intentd) | script:output, script:state, script:changed | Live script streaming (§5.8); shared PTY host. Details below the table. |
| search (new in intentd) | search:result, search:done | Streaming search results (§5.15), correlated by data.requestId. search:result → data { requestId, matches }; search:done → data { requestId, total, truncated }. |
| drafts (new in intentd) | draft:changed | Emitted after drafts.set / drafts.clear (§5.16). data = { workspaceId, agentId, clientId, hasDraft }; **no draft text** (no leakage). |
| changes (new in intentd) | changes:tracked, changes:git-status, changes:metrics-changed, changes:agent-locks *(v8.8)* | Code Changes Review (§5.18–§5.20). `changes:tracked` → data { workspaceId, changes: TrackedChange[] } (emitted as the BE records attribution internally — there is no `file-tracking.trackChange` RPC). `changes:git-status` → data { workspaceId, status: WorkspaceGitStatus } (optional `status.gitStatus` reuses the working-tree scan; optional `status.historyIdentity` permits bounded-history equality checks under §5.18, with conservative recovery when absent) — the follow-up emitted by a root-targeted `git.agentCommit` (`gitRootId`, v9.2) additionally carries `gitRootId`, with `status` read from the target root; primary-worktree payloads are byte-identical to before. `changes:metrics-changed` → data { workspaceId, agentId?, metrics: Metrics }. `changes:agent-locks` (v8.8, §5.19) → data { workspaceId, autoCommitEnabled, lockedAgentIds: string[], lockedFilePaths: string[] } — the daemon-computed agent-lock snapshot (which agents' files must not be manually staged/reverted; lock semantics in §5.19), published by the daemon's debounced recompute worker only when the snapshot actually changed; hydrate via `file-tracking.getAgentLocks`. Self-sufficient payloads (§6.7). |
| workspace usage (new in intentd) | workspace:tokenUsage-changed | The materialized token/message usage snapshot changed. Published transient (broadcast-only, never persisted to the durable event log — clients hydrate current state via `workspace.getTokenUsage`). The daemon publishes this event only after detached end-of-turn usage accounting commits a changed snapshot, or after the internal reconciliation pass commits one (§5.23). Transcript writes do not publish an immediate usage snapshot; their effects appear when one of those materialization paths next commits a changed snapshot. End-of-turn bookkeeping is detached, so this event has no ordering guarantee relative to `agent:stream:end`. data = { workspaceId, tokenUsage: TokenUsage }. `tokenUsage` is the exact bounded shape served by `workspace.getTokenUsage`, including the presence-detected `byAgentModel?` rows and the optional `agentNames?` map (an absent map is ambiguous: empty, older daemon, or a pre-field snapshot). Self-sufficient payload (§6.7); a client replaces its prior snapshot and does not issue a follow-up usage read. |
| workspace display status (new in intentd) | workspace:displayStatus-changed | Derived `Workspace.displayStatus` rollup transitioned (§5.1). Details below the table. |
| workspace waiting (new in intentd, v6.17) | workspace:waiting-changed | The orthogonal `Workspace.waiting` flag transitioned (§5.1) — the workspace gained its first, or settled its last, live wait signal (ACTIVE background hook §5.40, ACTIVE PR monitor §5.42, `active` script run monitor §5.8a — within 15.2 — or waiting agent subscription §Completion-watch persistence). Details below the table. |
| workspace scripts running (within 15.2) | workspace:scriptsRunning-changed | The orthogonal `Workspace.scriptsRunning` flag transitioned (§5.1) — the workspace started its first, or settled its last, in-flight command-mode script run. Details below the table. |
| workspace background tasks running (within 15.2) | workspace:backgroundTasksRunning-changed | The orthogonal `Workspace.backgroundTasksRunning` flag transitioned (§5.1) — an agent of the workspace reported its first, or the workspace lost its last, still-running provider background task (§5.5b). Details below the table. |
| agent stats (new in intentd) | agent:session-stats-changed | Per-session usage changed (§5.24). data = { sessionId, agentId?, stats: SessionStats }. Self-sufficient payload (§6.7). |
| hook (new in intentd, v2.10) | hook:scheduled, hook:run-started, hook:run-completed, hook:dispatched, hook:evicted, hook:cancelled, hook:expired | Background-hook lifecycle (§5.40). Details below the table. |
| scriptMonitor (§5.8a, `scriptMonitors: 2`) | scriptMonitor:registered, scriptMonitor:completed, scriptMonitor:expired, scriptMonitor:triggered, scriptMonitor:cancelled | Full committed `data: { monitor: ScriptMonitor }` snapshot, actor system, workspace-scoped; see [script run monitors](./methods/script-monitors.md). Registered is emitted once; completed/expired/triggered each queue one compact wake; only an opt-in regex trigger includes its single matching line, while line-count triggers include the observed count. Cancelled observation is silent. Agent idle and completion-watch advisory payloads gain optional `waitingOnScriptMonitors` (omitted when empty). No automatic broad agent subscription. |
| prMonitor (new in intentd, v6.1) | prMonitor:registered, prMonitor:changed, prMonitor:emitted, prMonitor:completed, prMonitor:cancelled, prMonitor:refreshed *(docs-first)* | Centralized PR-monitor lifecycle (§5.42). Details below the table. |
| gitRoot (new in intentd, v6.15) | gitRoot:registered, gitRoot:updated, gitRoot:unregistered | Workspace-git-root lifecycle (multi git root tracking, §5.6; [monorepo#2053](https://github.com/intent-hq/monorepo/issues/2053)). Self-sufficient payloads (§6.7): `gitRoot:registered` fires when a secondary root is first registered (agent `ws.git.registerRoot` or the sweep's submodule auto-detect) and `gitRoot:updated` when an existing row changes (re-registration attribution merge / auto→agent source upgrade, the sweep's PR-field refresh, the `github.pulls.get` fold's PR-field update on a root of a non-archived, non-remote workspace that references the fetched PR by URL (an existing pool entry and/or the linked `prStatus` / `prUrl`; no entry is created when absent) — [intent-hq/intentd#1923](https://github.com/intent-hq/intentd/pull/1923), §5.27 — the sweep's `registeredCommitSha` backfill stamp) — both carry data { workspaceId, gitRoot } where `gitRoot` is the full persisted `WorkspaceGitRoot` row (§5.6; **no** live-read `branch` — that field is read per call on the serving surfaces only). `gitRoot:unregistered` fires on an explicit `ws.git.unregisterRoot` and on the sweep's auto-prune of a missing path — data { workspaceId, gitRootId, path }, so clients drop the row without a re-list. Actor: system. |
| workspace transfer (new in intentd, v6.11) | workspace:transfer:progress, workspace:transfer:ready, workspace:transfer:failed | Source-side workspace-export lifecycle (§5.1 `workspace.export.*`; [intent-hq/intentd#1118](https://github.com/intent-hq/intentd/pull/1118)). Self-sufficient payloads (§6.7) so the FE transfer wizard renders progress with no follow-up read. `workspace:transfer:progress` → data { workspaceId, exportId, stage, bytesWritten? } where `stage ∈ { stopping-agents, exporting-rows, bundling-git, writing-archive }` — emitted before each build stage runs, and `bytesWritten` rides only the final post-seal `writing-archive` emission. `workspace:transfer:ready` → data { workspaceId, exportId, manifest, archiveSizeBytes, archiveSha256, maxChunkBytes, totalChunks } — the sealed archive's manifest (byte-identical to the copy embedded in the zip) plus everything the FE hands to `workspace.import.begin` on the target. `workspace:transfer:failed` → data { workspaceId, exportId, reason } — staging cleaned, WIP snapshots unwound, workspace intact; the session is removed, so a retry is a fresh `workspace.export.start`. An aborted build emits **neither** `:ready` nor `:failed` (quiet cleanup). Actor: system. |
| client (new in intentd, v9.9) | client:connected, client:disconnected | Logical-client presence transitions (§5.17; [intent-hq/intentd#1756](https://github.com/intent-hq/intentd/pull/1756)). `client:connected` fires when a `clientId` gains its **first** live hello'd connection; `client:disconnected` when it loses its **last** — explicit close, re-hello under a different `clientId`, or connection abort alike. Additional connections of an already-connected client, and a re-hello that changes only `name` / `capabilities`, emit nothing. data = { clientId, name?, capabilities } — `capabilities` is the hello's bag verbatim (`{}` when omitted); self-sufficient payload (§6.7) so a client picker (`workspace.setBrowserClient` candidates, §5.1) and `browser.listTabs` `hostConnected` renderers update without a `client.list` re-read. **Global** (no `workspaceId`, like `settings:changed` / `github:auth-changed`). Published one at a time in registry-mutation order, so a stale `client:disconnected` can never overtake the `client:connected` of a same-client reconnect. Actor: system. |
| presence (new in intentd, shipped in b518d31) | presence:changed, note:presence | Multiplayer presence, both **transient / broadcast-only** (never persisted; invisible to `event.query`) and **workspace-scoped**, so the collaborator gate narrows them by membership; both are excluded from agent-owned event subscriptions like `chat:stream:delta`. `presence:changed` → data { workspaceId, members: [{ principalId, login?, displayName?, avatarUrl?, identity?, focus: [{ workspaceId, agentId?, noteId? }], typing: [{ source, agentId, since, pulse }], discussionTyping?: [{ source, conversationId, since, pulse }] }] } — the workspace's currently-online members (a row's presence IS its online state; no `online` flag) with their focus items in this workspace and one typing entry per typing connection, emitted on every connect / disconnect / `presence.update` that changes the aggregate. `note:presence` → data { workspaceId, noteId, principalId, login?, displayName?, avatarUrl?, identity?, kind: "joined" \| "updated" \| "left", cursor?: { rev, anchor, head } } — a per-note viewer delta delivered only through the lease-gated `note.presence` channel (filtered by `data.noteId`), never on the `events.subscribe` firehose (not via `note:*` nor the exact type); the daemon stamps `principalId` and coalesces `updated` to ≤10/s per (principal, note). Full contract: the presence method rows (§5) once documented. |
| browser tab registry (new in intentd, v9.10) | browser:tab-opened, browser:tab-updated, browser:tab-closed | Daemon-owned browser tab registry (§5.45; [intent-hq/intentd#1763](https://github.com/intent-hq/intentd/pull/1763); v9.11 routing/tombstone semantics [intent-hq/intentd#1770](https://github.com/intent-hq/intentd/pull/1770)). Details below the table. |
| presence (new in intentd) | presence:changed, note:presence | Ephemeral presence (§5.47; optional safe `identity` on both `PresenceMember` and `NoteViewer` follows that section's 10.9 omission/cache rules in every snapshot/delta; [intent-hq/intentd#1887](https://github.com/intent-hq/intentd/pull/1887)). Details below the table. |
| principal (new in intentd, v10.8) | principal:identity-changed | The primary principal's forge identity was **re-keyed** by an explicit `identity.provider` change (§5.48 "Identity model"; the GitLab-identity generalization). data = `{ principalId, identity: { provider, host, externalUserId } \| null }` — the new provider-neutral identity triple (`null` when the selected forge is not connected, leaving the primary unlinked). **Global** (no `workspaceId`, like `client:connected`) and persisted like other lifecycle rows. Not published by the ordinary same-account profile refresh (`login` / `displayName` / `avatarUrl` updates ride the next `principal.me` read), nor for guests, whose identity is fixed at join. Clients holding a cached `principal.me` re-read it; the identity lock (`primary-identity-locked`) still blocks *implicit* re-keys, which emit nothing. |
| host membership (10.9, docs ahead) | host:members-changed | `{ revision, principalId, hostRole: "member" \| "guest", action: "added" \| "removed" }`; committed global membership invalidation, owner/active-member visible plus final notification to the removed person (§5.49) |
| host invitations (10.9, docs ahead) | host:invites-changed | `{ inviteId, action: "created" \| "revoked" \| "redeemed" }`; owner-only, no secret/link/pin (§5.49) |
| host execution (10.9, docs ahead) | host:execution-context-changed | Complete safe `host.executionContext` snapshot including `enabledProviderIds` and `gitCredentialPolicy`; committed `providers.enabled` changes, defaults/helper-policy/repository or AI setup and observed authorization/readiness changes invalidate member reads, even when configured flags are unchanged; owner/member-only (§5.49) |
| agent authorization (10.9, docs ahead; existing type) | agent:failed | Adds optional `executionAuthorization: ExecutionAuthorizationFailure` for a classified asynchronous AI authorization failure (§5.49, §9); retains workspace delivery filtering and directs recovery to the connected host's owner |
| collaboration identity (10.9, docs ahead) | identity:auth-changed | `{ provider, host, purpose: "collaboration", status, flowId? }`; existing forge terminal status enum, signing-in daemon's owner only; never a repository auth event (§5.49) |
| authenticated clients (10.9, docs ahead) | client:updated | Complete `client.list` row after hello metadata or effective profile/role changes; transient, owner/member host-wide, guests self-only (§5.49) |

**Clone progress ids:** `data.progressId` (additive, [intent-hq/intentd#1062](https://github.com/intent-hq/intentd/pull/1062)) is present on both frame types iff the frames belong to a `workspace.create` that supplied a `progressId` (§5.1 unified provisioning progress):
the client-minted id is echoed verbatim on **every** frame of that create's stream, percent is normalized to one non-decreasing 0–100 scale (superproject clone phases 0–70, submodules 70–85, `cache` milestones anywhere in 0–85, provisioning tail 85–100);
exactly one terminal `git:clone:done` closes the stream per create — including error paths — while idempotent replays emit nothing.
Standalone `git.clone` frames never carry the key.

**Initial agent step:** a `workspace.create` with a `progressId` whose initial agent is placed on a machine (every initial agent on an orchestrator, or an explicit remote placement) emits one `agent` frame at a nominal 97, after `finalizing 95` and before `complete 100`, while the daemon pins the agent's start commit and starts it on its machine.
Its `message` is `Starting agent on <machine name>...`; clients may show the machine name from it and fall back to a generic label for any other text.
Creates without a placed initial agent never emit the phase. Older clients treat it as an unknown phase.

**Clone download counters:** `git:clone:progress` `receiving` frames parsed from a superproject clone's stderr may carry an additive, optional `data.transfer { receivedObjects, totalObjects, receivedBytes?, bytesPerSecond? }` of non-negative integers.
The byte fields appear once git prints its throughput suffix (about one second in) and are converted from git's binary units (KiB/MiB/GiB), so they are approximate.
The key is absent on every other phase (submodules, cache-refresh fetch, local provisioning).
A frame re-emits at an unchanged percent when only these counters move (git redraws about once a second).
Clients may derive a download rate and a time-left estimate; git never reports the total download size.

**Discussion typing (15.1):** human `presence:changed` rosters add
`discussionTyping: [{ source, conversationId, since, pulse }]` on each member, empty when idle or no target is visible to this recipient.
The source is the connection's existing opaque typing handle; entries describe
only this workspace and conversations the recipient may access, and carry no draft text. Snapshots and events project private targets per receiving human. Existing agent typing entries are
unchanged. The field is omitted from agent/daemon `presence.snapshot` replies,
and agent subscriptions already exclude presence events. Clients expire each
source after three seconds without a new pulse; unchanged snapshots do not
renew it. See [§5.47](./methods/presence.md#discussion-typing-151) for
activity reporting, cleanup, and older-daemon omission behavior.

**task details.**

**`task:ready-tasks-changed`** data = `{ readyTaskIds, triggeredBy, computedAt }`.
`triggeredBy` has two shapes, discriminated on the presence of `reason`: status-change emissions (the `task.updateNoteStatus` / `task.markAsTask` re-mark paths, §5.4 — and, since [intent-hq/intent#4255](https://github.com/intent-hq/intent/issues/4255), a `task.updateStatus` / `task.update` on a checkbox line that links a task note, which is redirected to the task note and publishes the same `task:status-changed` + `task:ready-tasks-changed` pair with `noteId` = the **task** note and the same attribution as a direct `task.updateNoteStatus` — the **agent** actor plus `agentId` when the caller is an agent (MCP binding), the **system** actor with `agentId` omitted otherwise (RPC front door);
see §5.4 "Linked checkboxes are projections of the task note") carry `{ noteId, previousStatus, newStatus }`, and non-status triggers (monorepo#1981) carry the additive `{ noteId, reason: "relations-changed" | "note-deleted" | "note-moved" }` — `relations-changed` when a `task.setRelations` write (or a same-status `task.markAsTask` re-mark, where no status-shaped emission runs) actually changed the task's `dependsOn` list (`noteId` = the rewritten task), `note-deleted` when a `note.delete` of a task note moved the ready set (`noteId` = the deleted note;
monorepo#1981, generalized by intentd#1121 — the deleted task was itself ready, its removal readied its parent, or other tasks `dependsOn` it, where the dangling edge counts as unmet), and `note-moved` when a `note.move` of a task note moved the ready set (`noteId` = the moved note — e.g. moving an incomplete task child into or out of a parent task).
Status shapes are byte-identical to the pre-#1981 contract.
**`task:created`** ([intent-hq/intentd#978](https://github.com/intent-hq/intentd/pull/978)) fires when a note **becomes** a task, so subscribers (e.g. the FE HUD feed) see new tasks without inferring task-ness from a `note:created`/`note:updated` payload. data = `{ noteId, noteTitle, status, createdAt, agentId? }` — a self-sufficient payload (§6.7); `status` is the task-note status word (§5.4 vocabulary) and `createdAt` is the timestamp the note **became a task** — the note's own `createdAt` on the born-a-task paths (`task.convertBlocks`, `task.createPrerequisite`, where the two coincide) and the mark timestamp (the note's freshly written `updatedAt`) on `task.markAsTask`, where an ordinary note created earlier becomes a task now.
It is a task-creation timestamp, never a note-creation timestamp, so ordering a feed by it is always ordering by when task-ness appeared.
Like `task:status-changed`, the event carries the **agent** actor plus `agentId` when the creation is agent-attributed and the **system** actor otherwise (`agentId` omitted, never `null`).
Emitted **exactly once per note becoming a task**, on every creation path: `@@@task` block conversion (`task.convertBlocks`, including the auto-convert hook after a note mutation — one event per converted block, carrying the outer write's caller), `task.createPrerequisite`, and `task.markAsTask` on a note that was not already a task.
Re-marking an existing task publishes no `task:created` — it is a status move (§5.4).
`task:agent-linked` / `task:agent-unlinked` (new in intentd) are emitted by `task.linkAgent` / `task.unlinkAgent` (§5.4); self-sufficient payloads `{ workspaceId, noteId, taskKey, link }` and `{ workspaceId, noteId, taskKey }` so subscribers rebuild the `byNoteId → byTaskKey` map without a follow-up `listAgentLinks`.

**agent (lifecycle) details.**

`agent:retired` / `agent:restored` (v7.5, §5.5 soft retire — see the `agent.restore` method row) carry self-sufficient payloads: retire → `{ agentId, agentName, retiredAt, reason? }` (`retiredAt` the ISO mark, `reason` the optional direct `agent.retire` or MCP `ws.agent.retire` argument), restore → `{ agentId, agentName }` — emitted only on actual transitions (the idempotent re-retire and the no-op restore emit nothing).
A retire that cascades over descendants (§5.5 "Retire cascade & cleanup") emits one `agent:retired` per cascaded child with `reason: "parent <name> retired"`, and the retiring agent's hook/PR-monitor sweep emits the ordinary `hook:cancelled` / `prMonitor:cancelled` events (no owner wake notice); `agent:retired` is additionally a terminal completion signal for completion watches and `after_all` groups — watchers get one retired-notice wake, groups record the child in the deleted (non-completing) bucket.
`agent:delete-scheduled` / `agent:delete-cancelled` (v6.7, §5.5 delete grace window) carry self-sufficient payloads — `{ agentId, workspaceId, deleteAt }` (ISO commit deadline) / `{ agentId, workspaceId }` — so clients flip the pending-delete state without a follow-up read; the committed deletion still emits the ordinary `agent:deleted`.
`agent:renamed` (§5.5 `agent.rename` and a name-only `agent.update`) carries data = `{ agentId, name, nameExplicitlySet }`. `nameExplicitlySet` (boolean, additive) is the session's persisted `nameExplicitlySet` flag after the write, so clients mirror it instead of inferring it (Assistant thread titles show the session name only once it is explicit). Today both paths always persist `true`; the field exists so a future implicit rename stays distinguishable without a client change. Older daemons omit the field; clients treat an absent field as `true`, which every `agent:renamed` path set before the field existed.
Other name changes arrive on `agent:updated` instead: an `agent.update` that also lists `nameExplicitlySet` (or any other field) echoes the request keys, and the `rememberSpecialist` placeholder rename (§5.5) carries the new `name` while the flag stays `false`. Whenever an `agent:updated` payload carries `name`, it also carries `nameExplicitlySet` (boolean, additive): the session's persisted flag after the write, overriding any value echoed from the request (so `{ name, nameExplicitlySet }` in either key order reports what was stored, and the placeholder rename reports `false`). Older daemons omit it on `agent:updated`; clients re-read the session (`agent.get`) rather than infer it.
`agent:updated` (new in intentd, P3-1.2b) is the generic session-mutation invalidation — emitted on `agent.setModel`, the `agent.reportToParent` completion-report persist, the `agent.dismissQuestions` marker persist (also written by the agent's own `ws.app.question.dismiss()`; v2.8; data `{ agentId, dismissedQuestionsMessageId, pendingQuestionsMessageId? }` — the pending marker rides along since [monorepo#3180](https://github.com/intent-hq/monorepo/issues/3180) so the event is self-contained (present when ever written, empty string = cleared, omitted for legacy marker-less sessions), §5.5 "Pending questions"), the `agent.markSeen` marker persist (v4.5; data `{ agentId, lastSeenMessageId }`, §5.5 — not emitted on the monotonic older-message no-op or the idempotent re-mark), and the agent-attention-request raise/clear (§5.5: raise → `data { agentId, attentionRequestKind, attentionRequestTimestamp }`; turn-begin clear → `data { agentId, attentionRequestCleared: true }`); the `agent` collection channel maps it to an `updated` delta.
`agent:updated` also carries a **conversation goal** write (§5.5 [Conversation goal](./methods/agents.md#conversation-goal), `conversationGoal: 1`): data `{ agentId, goal, goalSetBy }`, with `goal` the stored text, or `null` when the goal was removed, and `goalSetBy` the [attribution](./methods/agents.md#conversation-goal-attribution) object, or `null` when removed or unattributed (older daemons omit `goalSetBy`). A `/goal` command or `agent.setGoal` that changes nothing (`unchanged`, `shown`) emits no `agent:updated`. On reads `goal` is omitted when unset; on this event `null` means removed. The paired `goal_command` notice row arrives on the ordinary `agent:message`.

`agent:updated` also carries an **agent steer** support change (§5.5 [Steering a running turn](./methods/agents.md#steering-a-running-turn), `agentSteer: 1`): data `{ agentId, steerable }`, emitted when a provider handshake, a remote machine's `steering` record ([node-link.md](./node-link.md#steering-a-remote-agent-nodeprotocol-27)) or a process stop changes the value. A steered message arrives on the ordinary user-row `agent:message` with `metadata.delivery: "steer"`; the running turn emits no new `agent:stream:start` or `agent:stream:end` for it.

`agent:updated` also carries a **resume-cost context change** (§5.5 [Resume cost](./methods/agents.md#resume-cost-context-usage-compaction-and-hand-off), `agentCompact: 1`): data `{ agentId, contextUsage, compactable }`, emitted when the agent's persisted context usage or advertised compact command changes. Both keys are always present: `contextUsage` is the current value (with `cacheExpiresAt` / `cacheLifetimeMs`) or `null` when cleared, and `compactable` is a boolean. Rate: while a turn runs, at most one per agent every 10 seconds (provider usage reports arrive on almost every model call); the value current at turn end is always emitted when the turn ends; out-of-turn changes emit at once. Startup hydration emits nothing. A compaction turn (`agent.compact` or auto-compaction) emits `agent:status-changed` (active, then idle) and the `agent:stream:*` events (`agent:stream:status`, `agent:stream:activity`, `agent:stream:end`), plus `agent:tool:call` and the notice row's `agent:message` like any turn, but no `agent:idle` and no `agent:completed`; its `agent:stream:end` does not mean a user turn finished.
`agent:idle` data is enriched with `agentName` (so subscribers don't fall back to a generic "Agent" label), `isBackground` (boolean, sourced from the session's persisted `is_background` flag — the same flag served as `metadata.isBackground` on `agent.list`/`agent.get`, §5.5 — so subscribers such as iOS notification routing can branch on it without a follow-up `agent.get`), and — when the child persisted one via `agent.reportToParent` — the completion report, emitted under both `completionReport` (canonical; readers should prefer it) and `report` (legacy alias, kept for back-compat) with identical values; the enrichment is emitted from both the turn-end idle and the STAB-28 interrupt-path synthetic idle, and a session-read failure is swallowed (the event still fires with the base payload, enrichment fields absent).
`agent:idle` data also carries `isWaitingForOtherAgents` (boolean) — computed **at emit time** from the idle agent's pending completion watches (the same derivation as the §5.5 `AgentLite` flag; watches already marked `report_delivered` — the `agent.reportToParent` parent wake already fired, §5.5 — are excluded, matching the settlement predicate, [monorepo#1649](https://github.com/intent-hq/monorepo/issues/1649)) so notification clients can suppress "agent finished" alerts snapshot-consistently: a follow-up `agent.list`/`agent.get` read can race the awaited child's completion consuming the watch, but the flag frozen into the idle payload cannot.
Emitted on both the prompt-turn idle and the harness-wake idle (§6.6); independent of the session read, so it is present even when the other enrichment fields are absent.
The rehydration-reconciliation and group-rehydration synthetic idles stamp the same flag (raw pending-watch derivation), so subscribers see it consistently across live and synthesized emits.
**An idle stamped `isWaitingForOtherAgents: true` is generally not a completion for watches or `after_all` settlement** (the agent-waiting deferral, §Completion-watch persistence; behavior-only within v4.3, [monorepo#1468](https://github.com/intent-hq/monorepo/issues/1468)) — the agent will run again when a watched target completes, so watch delivery and group settlement records defer until it settles for real; note the deferral decision itself is a live delivery-time classification with a 2-cycle deadlock guard, NOT the raw emit-time stamp (a mutual-idle watch pair delivers despite carrying the stamp), so the flag is a rendering/suppression hint, not the settlement predicate.
**`agent:idle` carries `waitingOnHooks?`** (idle-visibility, within v3.1): `[{ hookId, name, nextRunAt?, expiresAt? }]` — light metadata for the idle agent's ACTIVE (`scheduled`/`running`) background hooks (§5.40), stamped **at emit time** on every idle emit site (prompt-turn idle, harness-wake idle, STAB-28 interrupt-path idle, the queue-retraction synthesized idle, and rehydration-reconciliation synthetic idles) so subscribers can tell a hook-waiting idle agent (it will wake again when a hook dispatches, fails, or expires) from a stalled one; **omitted when the agent owns no active hook** (absent, never `[]`), payload deliberately excludes code/lastState/logs, and a hook-store read failure is swallowed (the event fires without the field).
For completion watches and `after_all` groups such an idle is **not** a completion at all — delivery/settlement defers until the child goes idle with no active hooks (the hook-waiting deferral, §Completion-watch persistence), so no parent wake carries the stamp mid-wait.
The same `waitingOnHooks` list is served on the §5.5 `AgentLite` projection (`agent.list`/`agent.get`, one workspace-batched hook query for list) and on `agent.diagnostics` agent rows, omitted when empty in all three surfaces.
The immediate `agent.reportToParent` wake's `event_notification` metadata (§5.5) carries the same dual keys on its `events[0].data`.
**`agent:idle` carries `waitingOnPrMonitors?`** (idle-visibility, unified external-wait, within v6.2; [intent-hq/intentd#1007](https://github.com/intent-hq/intentd/pull/1007)): `[{ monitorId, repo, prNumber, title? }]` — the same light-metadata treatment as `waitingOnHooks`, mirroring it field-for-field, for the idle agent's ACTIVE PR monitors (§5.42): stamped **at emit time** on every idle emit site, **omitted when the agent owns no active monitor** (absent, never `[]`; no `lastSnapshot`/`pendingChanges`), and a monitor-store read failure is swallowed (the event fires without the field).
For completion watches and `after_all` groups such an idle is likewise **not** a completion — delivery/settlement defers until the child goes idle with no active PR monitors (the pr-monitor-waiting deferral, §Completion-watch persistence).
The same list is served on the §5.5 `AgentLite` projection and `agent.diagnostics` agent rows, omitted when empty in all three surfaces.
**`agent:idle` carries `unwatchedBackgroundJobs?`** (additive optional field, presence-detected per the §5 convention): `[{ asyncTaskId, name? }]` — the §5.5b provider background jobs a delegated agent left running at turn end with nothing set to wake it (no hook, script monitor, PR monitor, event subscription, outgoing watch, queued message or pending user request), stamped on the prompt-turn idle and the queue-retraction synthesized idle, **omitted when there are none** (absent, never `[]`).
The first turn that ends this way for a job publishes no `agent:idle`: the daemon injects a reminder turn instead, a user-role row tagged `metadata.type: "background_job_reminder"` (each job is reminded once, and a reminder turn never triggers another). The field appears when the agent ends a turn with unwatched jobs and no reminder is due: every job was already reminded, the turn was itself a reminder turn, or the idle is synthesized; the parent's completion wake then says the child may be stalled. The idle is still a completion for watches and `after_all` groups.
**`agent:idle` carries `workspaceArchived?`** (additive optional field, presence-detected per the §5 convention): `true` iff the emitting workspace's lifecycle status (§5.1 `workspace.archive`) is `Archived` at emit time, **omitted otherwise** (absent, never `false` — older daemons never send it, so clients treat an absent field as not archived), stamped on every published idle emit site (prompt-turn idle, harness-wake idle, the STAB-28 interrupt-path synthetic idle — the idle that fires in a just-archived workspace, since `workspace.archive` persists `Archived` before gracefully interrupting in-flight turns — and the queue-retraction synthesized idle) so notification clients can suppress "agent finished" alerts for parked workspaces without a follow-up `workspace.get` read; a workspace read failure is swallowed (the event fires without the field).
The `agent:idle` event itself is NEVER suppressed for archived workspaces — completion watches, activity reconciliation, and chat UI still depend on it; the daemon-side companion is the turn-end unread gate (the `raise_attention` write described in the `workspace:displayStatus-changed` details below): a turn finishing in an archived workspace also skips the `WorkspaceAttention::Unread` raise (fail-open: a store error on the workspace read raises anyway), so no blue dot appears until unarchive.
**`agent:idle` carries `notificationsMuted?`** (additive optional field, presence-detected per the §5 convention): `true` iff the idle agent's persisted per-session mute flag (`AgentSession.notificationsMuted`, set via `agent.update { changes: { notificationsMuted } }`, §5.5) is set at emit time, **omitted otherwise** (absent, never `false` — older daemons never send it, so clients treat an absent field as not muted), stamped on every idle emit site alongside `isBackground` (same session read; a session-read failure leaves it absent with the other enrichment fields) so notification clients can suppress "agent finished" alerts for a muted agent without a follow-up `agent.get`.
The event itself is never suppressed, and the flag is a client-notification preference only — it is stripped from every `ws.agent.*` MCP binding result so the agent never learns it.
**`agent:idle` carries `emptyWakeResponse?`** ([intent-hq/monorepo#3262](https://github.com/intent-hq/monorepo/issues/3262)): `true` iff the idle closes a harness-wake turn (§6.6) that opened but finalized with no meaningful content — every text/thinking block whitespace-only, no tool calls — and the empty-response recovery did not redrive (a redrive suppresses the wake idle entirely via its ready-to-send entry); **omitted otherwise** (absent, never `false` — older daemons never send it, and prompt-turn idles never carry it), so subscribers can distinguish a failed-recovery wake idle from a healthy one without transcript reads.
The terminal-failure `agent:status-changed` (emitted when a spawn/turn failure parks the session in `error`) carries `data { agentId, status: "error", isActive: false, stopReason, stopReasonTimestamp }` — `stopReasonTimestamp` is the ISO timestamp the failure was persisted (the same value written to `agent_session.stop_reason_timestamp` alongside `stop_reason`, and served as `stopReasonTimestamp` on the §5.5 `AgentSession`/`AgentLite` projections, omitted when absent), so clients can render how long ago a parked-in-error session failed;
wherever a status change sets or clears `stopReason` on the wire, `stopReasonTimestamp` rides along with the same set/`null` semantics (cleared on turn begin and `agent.retry`) — plus, when the failure classifies as corrupted/poisoned per monorepo#940 (session-fatal provider block, deterministic `session/prompt` 400 rejection, or the identical-failure streak at threshold), `sessionCorrupted: true` (**omitted otherwise**, matching the derived flag on the §5.5 `AgentLite`/`AgentSession` projections), so subscribers get the structured "retry will recreate / spawn fresh" signal without parsing `stopReason`.
When the terminal failure also classifies as a structured provider failure (currently `"quota-exceeded"` only, matching `agent:failed`'s `errorCode` / `providerId` below), the terminal-failure `agent:status-changed` carries additive `stopReasonErrorCode` and (when resolvable) `stopReasonProviderId` — omitted on unclassified failures (never `null`), and cleared to `null` alongside `stopReason: null` and `stopReasonTimestamp: null` whenever a status change clears `stopReason` (turn begin, `agent.retry`).
Each **distinct** terminal failure also appends a durable system-role transcript notice — a single text block carrying the error text with `meta.kind = "turn-failure"` (the `InterruptionNotice` shape, §5.35), emitting the standard `agent:message` (`role: "system"`) with agent-list cache invalidation, best-effort (an append failure is logged and swallowed; the persisted status/stopReason is the durable contract) — so the failure survives rehydration as a transcript card; a repeat of the **identical** failure text with **no intervening `agent.retry` or successful turn** (e.g. repeated fresh `agent.sendMessage` redrives of an ordinary error session) does NOT append a duplicate notice — but `agent.retry` resets the dedup streak (the deliberate quarantine escape hatch), so an identical failure immediately after a retry DOES get its own fresh notice (the user acted and it failed again, which is new information).
**`agent:failed` carries `turnId?`** ([monorepo#1022](https://github.com/intent-hq/monorepo/issues/1022)): both emit sites — the turn-worker failure arm (`run_prompt_turn`) and the not-surfaced-by-streaming terminal path (`publish_terminal_failure_events`, e.g. spawn-retry exhaustion; its paired terminal `agent:stream:end` carries the same id) — stamp the failed turn's correlation id onto `data { agentId, error, turnId?, parentAgentId? }`, the SAME `turnId` the send/enqueue RPC returned (preserved across terminal-failure requeues), so clients attribute the failure to the exact turn instead of approximating; omitted when the turn has none (bare test wiring), never `null`.
**`agent:failed` carries `parentAgentId?`** ([intentd#788](https://github.com/intent-hq/intentd/pull/788)): enriched centrally at publish time from the failing session's `parent_agent_id`, so EVERY emit site (turn-worker failure arm, spawn-retry terminal path, idle-timeout cap) carries it; present only when the failing agent is a delegated/parented agent and omitted entirely otherwise — never `null`, and when present always the parent's non-empty agent id, never `""` (a best-effort session-read failure also leaves the base payload untouched).
The FE skips its failure-toast bookkeeping (`recordAgentFailure`) when the field is present (its non-empty-string check is defensive hardening, not a contract carve-out) — delegated-child failures surface through the parent wake instead of a user-facing toast.
**`agent:failed` carries `errorCode?` + `providerId?`** (additive within v9.13, presence-detected per the §5 convention — [intent-hq/intentd#1823](https://github.com/intent-hq/intentd/pull/1823), [intent-hq/intent#4455](https://github.com/intent-hq/intent/issues/4455)): when the failing error classifies as a **provider usage/quota rejection** — the turn was refused because the account's allowance is spent (HTTP 429 / `Too Many Requests`, an upstream `rate_limit_error` / `insufficient_quota`, a spent plan "usage limit" / "quota"), matched case-insensitively against the FULL rendered error including the bounded JSON-RPC `data` slice where provider bridges nest the upstream body — the payload additionally carries `errorCode: "quota-exceeded"` (the only value today) and `providerId` (the provider whose allowance ran out, so a client knows which provider to steer a retry AWAY from).
**Both fields are absent on every other failure** — never `null`/`false` — so clients branch on key presence alone, and `providerId` is **omitted** (never `null`) when it cannot be resolved.
**`providerId` names the provider of the step that actually failed**, and its source follows that step: for a turn that RAN (the prompt was rejected — the turn-worker failure arm and the terminal turn / drain-persist failure paths) it is the identity the failing turn committed, the session's persisted `last_turn_provider` (§5.5 model-change notice), with the session row's `provider` → settings-derived default as the fallback, so a concurrent `agent.setModel` landing between the rejection and the emit cannot mislabel the newly selected provider as the exhausted one;
for a failure during **spawn / ACP session setup** (a quota-rejected `session/new`) it is the provider the spawn attempt itself resolved (`spawn_attempt_provider`, recorded by `ensure_started` before the child spawn can fail and consumed by the spawn-failure publisher on EVERY failed attempt, quota or not, or dropped when a teardown cancels the attempt — no record outlives its attempt) and **never** `last_turn_provider`: an `agent.setModel` switch from A onto B commits the new identity only once B's child is up, so during a failed startup on B the committed-turn source still names A — the provider the client should be steered TOWARD.
When the spawn-attempt record is absent the field is **omitted** rather than falling back to the stale turn identity.
`providerId` is the provider selection, not just the base provider: for a named profile it is the qualified profile reference `<baseProviderId>@<profileId>` (§5.54), and for the Default configuration it is the bare provider id.
Both `agent:failed` publishers stamp the pair through one shared helper — the turn-worker failure arm classifies the structured ACP error before it is flattened into the `session/prompt failed: …` wrapper, and the not-surfaced-by-streaming terminal path classifies the flattened text and is told which source applies — so the two emit sites cannot drift.
Classification is restricted to provider-rejection errors (the ACP RPC / auth variants) and carries a local-resource denylist (`disk quota`, `EDQUOT`, `quota exceeded while writing`): a **filesystem** quota failure (`EDQUOT` renders as `Disk quota exceeded`) is never stamped as a provider allowance problem, since a provider switch cannot fix a full disk.
Purely an observation on a verdict the daemon already reached: quota rejections were terminal before this signal existed and remain terminal — the rendered `error`, the persisted `stopReason`, the terminal-failure requeue, and every retry/resume verdict are unchanged, and a client that ignores the fields is unaffected.
The one exception is [backup failover](./methods/provider-profiles.md#backup-failover) (§5.54): when the failover rotation (the agent's backup profiles plus its home reference) has an untried candidate, the quota-rejected attempt is swallowed (no `agent:failed`) and the turn is retried on that candidate; `agent:failed` with `errorCode: "quota-exceeded"` is emitted only when no eligible untried candidate remains for the turn, home included. Home is a candidate whenever the conversation is away from home, even with no backups flagged, so only a conversation at home with no backup flagged fails exactly as before.
Its consumer is the "retry on another provider" affordance, which pairs with the `agent.setModel` cross-provider availability gate (§5.5).
The same classification and resolved provider are persisted on the session as `stopReasonErrorCode?` and `stopReasonProviderId?` (§5.5 `AgentLite`/`AgentSession` and `agent:status-changed` above), so rehydrating clients retain the usage-limit recovery card across restarts.
**Prompt idle timeouts suppress `agent:failed`** ([intentd#741](https://github.com/intent-hq/intentd/pull/741), §6.6 warn-and-continue): while the consecutive-timeout cap holds, a timed-out turn emits no `agent:failed` (and no `agent:idle`) at all — its `agent:stream:end` is the normal one and a warning turn is redriven; once the cap is spent, the turn worker's drain loop emits the `agent:failed` half itself (same `{ agentId, error, turnId?, parentAgentId? }` payload) before the terminal-failure requeue

**agent (messaging) details.**

`turnId` ([monorepo#1022](https://github.com/intent-hq/monorepo/issues/1022)) is the turn correlation id — present on user-row echoes emitted by a turn that carries one (direct sends, queue drains, `agent.sendQueuedMessageNow` deliveries), omitted otherwise (wake deliveries, `agent.appendMessage`, system markers; never `null`).
`queuedMessageId` (drain identity link, within v9.11 — [intent-hq/intentd#1783](https://github.com/intent-hq/intentd/pull/1783)) is the `QueuedMessage.id` the row was drained from, lifted from the row's `metadata.queueInfo.queuedMessageId` stamp (§5.5 dequeue-wait annotation) — present on every queue-drained user-row echo (all three drain arms and `agent.sendQueuedMessageNow`, whose row id already equals the entry id), omitted on every other row (never `null`).
On the three drain arms `messageId` is never the entry id (the row id is freshly minted), so there this field is the only way a client matches the persisted row to the entry still listed in `agent:queue:updated` during the drain-ordering window (queue details below); on `agent.sendQueuedMessageNow` (runtime and store-only fallback) the row is persisted under the entry id, so `messageId == queuedMessageId` and clients can key on `queuedMessageId` uniformly.
**`agent:last-message`** (additive) is the content-bearing companion, emitted alongside EVERY `agent:message` so clients update agent-card previews with zero follow-up RPCs — `agent:message` stays the lean id-only echo for back-compat.
Its `data` is the `agent:message` payload enriched with the persisted preview projections the write just computed (the same values the §5.5 `AgentLite` projection serves), derived from the appended row itself: a `user`/`assistant` row (by construction the session's newest such message) carries `lastMessageRole` + `lastMessageId` plus its role-specific preview — `lastAgentResponse` (assistant) or `lastUserMessage` (user) — and `lastToolUse` (`{ name, input?, inputTruncated?, inputBytes? }`, the row's LAST `tool_use` block with `input` bounded by the §5.5 slim-projection budget; served on `AgentLite.lastToolUse` from the write-maintained `agent_session.last_tool_use_preview` column).
`lastToolUse` **absent on a user/assistant echo means the session's `lastToolUse` is now cleared** (the newest message carries no tool call).
System (and other) rows keep the base echo shape — the preview columns were not touched.
Every optional field is omitted, never `null`.
`agent:message:sent`, `agent:message:received`, and `agent:user-message:sent` are registered in the taxonomy but **reserved-but-unused** (no emit sites today).
`agent:tool:call` — see §7.

**agent (attention, new in intentd) details.**

Emitted by the agent-attention-request op behind the MCP `ws.agent.requestDiscussion` / `ws.agent.reportBlocker` bindings (§5.5) — and, **system-initiated** through the same op ([intent-hq/monorepo#3262](https://github.com/intent-hq/monorepo/issues/3262)), by the daemon's empty-harness-wake recovery (§6.6 empty-response recovery): a wake turn that finalized with no meaningful content raises a `"blocker"` on the agent's behalf when it is not redrive-eligible (root/user-facing or taskless) or the redrive streak cap is spent, with a harness-versioned turn-ended-unexpectedly reason; the payload, `agent:updated` pairing, persistence, and turn-begin clear below are identical to the agent-called path. data = { workspaceId, agentId, agentName, kind, reason, parentAgentId? } where `kind ∈ { discussion, blocker }` — self-sufficient payload (§6.7) driving the FE sticky toast without a follow-up `agent.get`.
`parentAgentId` ([intentd#788](https://github.com/intent-hq/intentd/pull/788)) is present only when the caller is a delegated/parented agent (the session's `parent_agent_id`) and omitted entirely otherwise — never `null`, and when present always the parent's non-empty agent id, never `""`; the FE suppresses the sticky toast when the field is present (its non-empty-string check is defensive hardening, not a contract carve-out; the parent wake below is the delegated child's attention surface).
**Carries `notificationsMuted?`** (additive, presence-detected): `true` iff the raising agent's persisted per-session mute flag (§5.5 `agent.update` `notificationsMuted`) is set at emit time, **omitted otherwise** (absent, never `false`) — the same stamp `agent:idle` carries, so notification clients suppress the attention alert for a muted agent without a follow-up read.
Paired with an `agent:updated` raise on the same turn (session `attentionRequest*` fields persisted) and retired by explicit `ws.agent.resolveBlocker(reason)` recovery (blockers only, §5.5) or the turn-begin clear (`agent:updated` with `attentionRequestCleared: true`) when the agent next receives a **user-origin** delivery (`agent.sendMessage`, `agent.sendQueuedMessageNow`, `agent.editAndRegenerate`, or a drained user-origin queue entry — same origin taxonomy as the §5.5 pending-questions answer intake) — or, for **child** (`parent_agent_id` set) / **background** (`is_background`) sessions, an **automatic** delivery too (A2A sends, parent/subscription wakes, `agent.sendToTask`, `agent.wakeOrCreate` context messages, drained automatic entries; the parent/coordinator is those agents' attention surface, §5.5).
For top-level foreground agents automatic deliveries do NOT retire it.
A delegated caller's immediate parent wake embeds this event's payload in its `event_notification` metadata (`events[0]`).
**Idle-deferred for mid-turn raises** ([intent-hq/intentd#1639](https://github.com/intent-hq/intentd/pull/1639), §5.5 idle-deferred surfacing): a raise from inside a live turn does NOT emit this event (or its paired `agent:updated` raise, the transcript notice, or the `displayStatus` promotion) at tool-call time — the surfacing bundle is parked and flushed when the raising agent goes idle (clean prompt-turn settlement, harness-wake idle, user interrupt, or terminal turn failure), ordered BEFORE the paired `agent:idle` / `agent:failed` (one exception: the §6.6 idle-timeout-cap failure, where the drain loop's own `agent:failed` precedes the terminal-failure handler's flush).
A raise with no in-flight turn emits immediately, and a request cleared before its flush (mid-turn user-origin delivery) never emits at all — only the plain `attentionRequestCleared` turn-begin clear.
The session persist, linked-task transition, parent wake, and watcher fan-out stay immediate.

**agent (stream status, new in intentd) details.**

- The five **startup phases** (`launch` / `init` / `session-create` / `session-load` / `prompt` — child process about to spawn / ACP initialize handshake / session/new / session/load / session/prompt dispatched) form the pre-first-token status line: emitted **before the first `agent:stream:activity`** of every turn on each startup transition the runtime actually has.
  Self-sufficient payload (§6.7); the FE renders the hint next to the chat spinner and clears it on the first `agent:stream:activity` or terminal `agent:stream:end` / `agent:failed` — note that since [monorepo#1414](https://github.com/intent-hq/monorepo/issues/1414) that first activity may come from the tool-call arm, so a tool-first turn clears the hint before any assistant text has streamed (by design: the tool call is real progress).
  The `init` phase's ACP `initialize` request has a **dedicated timeout, default 30s** (overridable via `INTENTD_ACP_INITIALIZE_TIMEOUT_MS`, positive integer ms) so slow provider cold starts under host load don't fail the spawn; all other ACP requests keep the generic 5s default.
- **`unsloth`-provider spawns emit repeated `launch`-phase events:** before the child spawns, the daemon starts/reuses its managed Unsloth server, and each progress transition (server starting, model preparing, plus a still-loading update every ~15s while a first-use multi-GB download runs) surfaces as an additional `phase: "launch"` / `level: "info"` event — same payload shape, higher cardinality; clients keep only the latest message per agent.
  A model-switch restart with live `unsloth` agents attached additionally emits one `phase: "launch"` / `level: "warning"` event **before** the restart (intentd#647), warning that those sessions will lose the loaded model.
  **Mid-turn stall advisories** (`stalled` / `resumed`, additive within v7.4 — [intent-hq/intentd#1462](https://github.com/intent-hq/intentd/pull/1462), [intent-hq/monorepo#3402](https://github.com/intent-hq/monorepo/issues/3402)): while a `session/prompt` is still in flight, a silence of zero `session/update` traffic crossing the **stall threshold** — default 5 minutes (300000 ms; raised from the original 90s by [intent-hq/intentd#1505](https://github.com/intent-hq/intentd/pull/1505), since silent thinking phases on some models routinely exceed 90s), overridable via `INTENTD_STREAM_STALL_MS` (positive integer ms; test seam) — emits ONE `phase: "stalled"` / `level: "warn"` event carrying the additive **`silentMs`** field (u64, the measured silence in ms at emission; present only on `stalled` — the silence is sampled on a fraction of the threshold, so `silentMs` can read somewhat above it).
  The next received `session/update` after a stall emits `phase: "resumed"` / `level: "info"` (no `silentMs`) and **re-arms the detector**, so a later second stall in the same turn reports again; a healthy turn emits neither, and `stalled` is emitted at most once per silence episode (never repeated while the silence continues).
  **Tool-call-aware** ([intent-hq/monorepo#3466](https://github.com/intent-hq/monorepo/issues/3466)): while ≥1 recorded tool call is still open, the stalled advisory is fully suppressed regardless of silence duration — long tool runs (builds, test suites) are expected silence between `tool_call` and the terminal `tool_call_update` — with the 30-minute prompt idle timeout (§6.6) as the backstop for hung tools; once the last open call resolves, the standard threshold applies to subsequent silence.
  **Advisory only** — the event never cancels or fails the turn (the 30-minute prompt idle timeout, §6.6, remains the only terminal mechanism); clients clear the stalled presentation on `resumed`, any new `agent:stream:activity`, or the terminal `agent:stream:end` / `agent:failed`.
  Older clients that only know the five startup phases can ignore the new values — the payload shape is otherwise unchanged.

**agent (queue) details.**

- `agent:queue:updated` → data { agentId, queue: QueuedMessage[] } — the post-mutation queue snapshot (§5.5 wire shape, including each entry's `turnId?`, the v2.8 `interruptPriority?` flag, the multiplayer `author` projection and optional `editingMessageId?` identifying a held editor across handback coalescing), emitted on every enqueue/edit/remove/drain mutation — including archived-workspace parks (§5.1).
  **`queueVersion?`** (additive, non-negative integer): sent only by daemons whose store several processes share (the Postgres orchestrator); the SQLite desktop daemon omits it. It is the stored queue version this snapshot shows; the daemon reads it before taking the snapshot, so a snapshot is never older than its version, and `0` means the publishing process had not read the stored queue yet. Two processes publish snapshots from their own memory, so publish order can differ from the queue's write order. Per agent, keep the highest `queueVersion` applied and drop a snapshot with a lower one; apply an equal version (latest arrival wins). A snapshot without the field is applied in arrival order, as before.
  **Shared workspace queue** (§5.5 [Shared pending human queue](./methods/agents.md#shared-pending-human-queue)): every authorized subscribing participant receives the full post-mutation snapshot, including foreign and unknown human entries.
  An atomic same-author append updates the existing entry in place, preserving its id, turn and position; clients replace the snapshot rather than inserting another row.
  Workspace membership/channel admission remains enforced, and read access does not grant edit/delete/send-now authority.
  A mixed-author queue of eligible ready entries drains in one combined turn with ONE `agent:queue:processing`, every row persisting.
  Batching is always on; script-monitor wakes keep their separate admission and lifecycle fence (§5.5 "Queued-message flush").
  A pending structured-question set no longer parks anything (the v2.8 question-hold park was retired in v9.5, §5.5 "Pending questions").
  `agent:queue:processing` *(newly emitted — [intentd#699](https://github.com/intent-hq/intentd/pull/699); the constant predates it but previously had no production emit site)* is the **drain-start signal** ([monorepo#1022](https://github.com/intent-hq/monorepo/issues/1022)): emitted by the queue-drain loop (all three drain arms) AFTER the #576 stale-redrive annotation (so `content` matches the persisted user row / provider prompt), with data { agentId, messageId, content, turnId?, queuedMessages?: QueuedMessage[] } (`turnId` omitted only for legacy entries without one; every enqueue path mints one today).
- **Processing entry snapshots (additive; docs first):** optional `queuedMessages` is a nonempty array of resolved canonical snapshots from the exact consumed local entries, never a later queue lookup: one ordinary/send-now row or every consumed batch row in delivery order, preserving each queue id/turnId/content, ordered image/file blocks, contribution metadata and author.
  Omitted by older daemons, never `null` or empty; no parallel singular field.
  Existing top-level fields and event cardinality remain unchanged: a batch still emits ONE event with head messageId/content and the actual provider turnId, while array rows retain individual queue identities/turnIds.
  Clients associate every consumed row and its retry payload with the provider turn using explicit message/turn/attempt identities, never content equality or another row's metadata/author.
  Later stale snapshots or delayed enqueue ACKs cannot overwrite the authoritative processed payloads, including non-head contributions.
  An absent array does not make an unversioned legacy snapshot known newer.
  These are attempted-processing snapshots, not confirmation of successful provider delivery or the whole provider prompt.
  A later same-turn recovered processing event may replace prior processing authority when it represents a newer attempt; payload-free send-now success cannot erase the array.
  See §5.5 [Processing entry snapshots](./methods/agents.md#shared-pending-human-queue) for recovery scope and required fixtures.
  It covers redrives whose user row is already persisted and therefore skip the duplicate `agent:message` echo — the FE keys prompt-turn start off `turnId` here.
  `agent.sendQueuedMessageNow` also emits this event with one canonical row after slot admission and successful transcript persistence/reuse (§5.5; its runtime RPC response still carries `turnId`).
  Lost claims or store-error restorations emit no send-now processing event.
  Store-only success publishes the canonical snapshot after successful persistence without dispatching a provider turn.
  Ordinary drain still emits before persistence; recovery must not make a still-queued entry appear successfully delivered.
- **Shared content, like `agent:queue:updated`:** every authorized workspace subscriber receives the full drain-start frame, including `content`, regardless of the entry's human author.
  There is no foreign-author or unknown-human content redaction after workspace admission.
  A batch flush still emits a single frame with head-entry top-level fields and all consumed entries in `queuedMessages`.
  `agent:queue:processing-cancelled` carries ids only and is unchanged.
- **Drain ordering contract (within v9.11; [intent-hq/intentd#1783](https://github.com/intent-hq/intentd/pull/1783)).**
  When a drained entry is delivered, the shrunk `agent:queue:updated` (the entry no longer listed) is published only AFTER the entry's user row is persisted — i.e. after its user-row `agent:message` echo and, for an entry tagged `question_answers` (§5.5 "Pending questions"), after the marker-clearing `agent:updated` (`pendingQuestionsMessageId: ""`).
  Wire order per entry drained by the queue-drain loop: `agent:queue:processing` → user-row `agent:message` (omitted for a `persisted: true` terminal-failure requeue whose row already reached the transcript — the existing row is reused, and `agent:queue:processing` is then the only per-entry signal ahead of the shrink) → (`agent:updated` marker clear, tagged answers only) → shrunk `agent:queue:updated` → the turn's stream events.
  A client that mirrors the queue from `agent:queue:updated` therefore never observes "marker set + no queued answer + no answer row" mid-drain; in the window where BOTH the persisted row and the still-listed entry are visible, the row's `queuedMessageId` (on the `agent:message` echo and in `metadata.queueInfo`) names the entry, so the client can drop its queued rendering as soon as the row arrives instead of waiting for the shrink.
  The durable `agent_queue` write-through still happens at dequeue time (crash semantics unchanged); only the event is deferred.
- **The rule binds every publisher, not just the drain arm:** an unrelated queue mutation (enqueue / edit / remove of another entry) that publishes its own `agent:queue:updated` while a drained entry is between dequeue and row persist still lists the in-flight entry (at its pre-drain position, ahead of the live queue), so no snapshot from any source omits the entry before its user-row `agent:message` echo; a hand-back / park / failure requeue that restores the entry to the live queue lists it once (never duplicated).
  Snapshots are read at publish time, not at mutation time: a publisher that suspended between its mutation and its publish (on the write-through persist, on a store read) emits the queue as it stands when the event is written, so the `agent:queue:updated` stream is monotone in mutation order — a later-published snapshot is never older than an earlier-published one, no pre-enqueue snapshot can omit an entry that has since started draining, and no stale overlay snapshot can re-list an entry after its settled shrink.
  A persist failure never publishes the shrunk snapshot at all — the fail-closed path (#547) requeues the entry at the front and publishes the restored queue as before.
  `agent.sendQueuedMessageNow` retains the same persist-before-shrink rule: user-row `agent:message` (or reuse of an already-persisted row) → shrunk `agent:queue:updated` after the row append + answer intake, before the turn starts.
  Its runtime path emits the processing snapshot only after slot admission and successful persistence/reuse; store-only success also publishes the snapshot after persistence, without starting a provider turn.
  Previously (≤ intentd 0.9.38) the shrunk snapshot preceded the row persist; clients must not depend on that order.
- **Batch flush ([intentd#876](https://github.com/intent-hq/intentd/pull/876)):** a combined-turn flush (§5.5 "Queued-message flush") emits ONE `agent:queue:processing` with HEAD top-level identity — whose `turnId` is the combined turn's id — and every consumed row in the additive `queuedMessages` array, then per-row `agent:message` echoes all stamped with that same combined `turnId`, then ONE `agent:queue:updated` (the fully-shrunk queue) once every row is persisted.
  Audit history (never swept by the retention sweep, unlike the high-churn `agent:queue:updated`).
  `agent:queue:processing-cancelled` / `agent:queue:stale-message` are **reserved-but-unused** (no emit sites today).

**workspace details.**

- :delete-scheduled / :delete-cancelled (v6.7, §5.1 delete grace window) → data { workspaceId, deleteAt } / { workspaceId } — self-sufficient payloads so clients flip the pending-delete state without a follow-up read;
  the committed deletion still emits the ordinary `workspace:deleted`. :created → data { workspaceId, workspace, origin? } — optional `origin` is provenance for a create made from a proposal, never persisted on the row: `ws.workspace.applyProposal` sets it in-process, and a client card Apply supplies it through the validated `workspace.create` `origin` param (`sourceWorkspaceId` is always daemon-derived from the agent, never taken from params), as `{ kind: "proposal", proposalId, agentId, sourceWorkspaceId }` (the applied `workspace-create` proposal, the agent that proposed it, and the workspace whose conversation holds it), so clients can surface the new workspace beside its source (cloudlands-fe opens it as an unfocused tab in windows showing `sourceWorkspaceId`);
  absent on every other create, and clients ignore unknown `kind` values;
  :updated → data { workspaceId, changes } where `changes` is the applied `WorkspaceUpdate` delta — untouched (Option::is_none) fields are omitted, but a field may also carry an explicit JSON `null` to signal a clear (the same omitted = untouched / `null` = clear / present = set tri-state as the §5.1 explicit-null-clear contract).
  A **debounced `lastActivity`-only delta** also rides this type ([intent-hq/intentd#1489](https://github.com/intent-hq/intentd/pull/1489); §5.1 `lastActivity` push cadence): `changes: { lastActivity }` emitted at most once per 3-second window per workspace, scheduled **only at turn boundaries** — an agent turn end (status persist transitioning out of active), a user-origin message send (direct send, user-origin queue drain, user-role append, user-origin `agent.sendQueuedMessageNow` force-send), or an attention raise — never on mid-turn mutations (agent-origin appends, wake deliveries, agent-op mutations, token-usage recomputes), and only when the recomputed value actually changed; the read-path derivation stays fresh regardless (§5.1).
  `workspace.archive` / `workspace.unarchive` (§5.1) emit the full applied delta on this same type (no dedicated event): archive → `changes: { archived: true, status: "Archived", archivedAt: <ts> }` (`<ts>` = the persisted ISO timestamp; the [automatic archive](./methods/workspace.md#automatic-archive) sweep emits the same delta); unarchive → `changes: { archived: false, status: "Active", archivedAt: null }` (explicit JSON `null` so clients clear the field), additionally stamped `autoUnarchive: { reason: "agent_activity", agentId, agentName }` when the unarchive was the turn-start **auto-unarchive** (§5.1 auto-unarchive block; `agentName` is `null` on a failed session-name lookup) — the stamp is absent on manual `workspace.unarchive` / `workspace.restore` (absent ≠ present-false, so pre-stamp clients see the previous delta shape byte-for-byte).
  `workspace.retire` and the automatic retire sweep (§5.1 [Retired workspaces](./methods/workspace.md#retired-workspaces), protocol 15.2) emit `changes: { archived: true, status: "Retired", archivedAt, retiredAt: <ts>, statusMessage }` — `archivedAt` is the row's value, newly set when the workspace was `Active`; `statusMessage` is the purge status text the retire writes (§5.1 [Retired workspaces](./methods/workspace.md#retired-workspaces)).
  A **revive** of a retired workspace emits `changes: { archived: false, status: "Active", archivedAt: null, retiredAt: null, branch, revived: { reason } }` (plus `statusMessage: null` when the revive cleared the unchanged purge status text) — `reason` is `"agent_activity"` (with `agentId`, `agentName`) or `"manual"`; `revived` is absent on every other unarchive and `autoUnarchive` is absent on a revive.
  A **confirmed** auto-unarchive flip additionally persists an `auto_unarchived` system row in the triggering agent's transcript (`role: "system"`, metadata `{ "type": "auto_unarchived", "reason": "agent_activity" }`, emitting the standard `agent:message` event) and injects a one-turn `[SYSTEM NOTICE]` block into that same turn's outbound prompt — both best-effort; see the §5.1 auto-unarchive transcript-notice block.
  A `workspace.update` that sets or clears the [workspace label](./methods/workspace.md#workspace-labels) carries `changes: { label: string | null }` — the stored trimmed value, or an explicit `null` for a clear.
  A `workspace.update` carrying the [auto-archive opt-out](./methods/workspace.md#auto-archive-opt-out) carries `changes: { autoArchiveDisabled: boolean }` — the applied value, also when it matches the stored one.
  A workspace-scoped `mcp.servers.toggle` (§5.22 per-workspace disable) also rides this type with a **non-column delta**: `changes: { mcpServerToggled: { serverId, workspaceDisabled } }` — `serverId` the toggled server, `workspaceDisabled` the resulting per-workspace state (`true` = disabled in that workspace).
  `mcpServerToggled` is not a `WorkspaceUpdate` column — no workspace-row field changes, so it never appears in `workspace.get`/`workspace.list` payloads; it is a self-sufficient notification carried on the `changes` object so clients mirroring the workspace-scoped MCP layer update without a follow-up `mcp.servers.list` read (clients that only project known workspace columns can ignore the key).
  Emitted on every scoped toggle, including idempotent no-ops (marker already in the requested state); the global (unscoped) toggle emits no `workspace:updated`.
  `workspace.setPrimaryClient` (§5.1, v18.2; legacy alias `workspace.setBrowserClient`, v9.9) also rides this type with `changes: { browserClientId: string | null }` — the committed pin, or an explicit `null` for a clear (the §5.1 explicit-null-clear tri-state; `Workspace` payloads omit the field while unpinned).
  `updatedAt` is intentionally omitted from the delta by convention.
  A **collaborator membership removal** (`workspace.members.remove`, `workspace.members.leave`, `principal.revokeSelf`; shipped in intentd b518d31) also rides this type with the non-column delta `changes: { members: true, removedPrincipalId, memberCount }` — `members` flags that the member set changed, `removedPrincipalId` names the detached principal (whose queued user messages on the workspace's agents are dropped), so the removed member's workspace-channel forwarder maps it to a `removedIds` delta while other subscribers refresh `workspace.members.list`;
  :deleted → data { workspaceId };
  :activity-changed → data { workspaceId, activity };
  :attention-changed → data { workspaceId, attention } — emitted by the turn-end unread raise, `workspace.dismissAttention`, and, since the derived-unread rework (§5.1 `attention`), by the seen-marker settlement: `agent.markSeen` (§5.5) advancing the LAST unread top-level session's marker (and `workspace.markSeen`'s mark-all composite) emits ONE `{ attention: "none" }` on the unread→none transition — partial reads stay silent;
  and by the soft-retire settle (§5.5 "Retire cascade & cleanup"): `ws.agent.retire` on the LAST unread top-level session (a retired session drops out of the derivation) emits the same ONE `{ attention: "none" }` — a still-unread workspace or a `review_required` flag stays silent, and `agent.restore` emits nothing (reads re-derive);
  :context-changed → data { workspaceId, items } (new in intentd — emitted by `workspace.updateContext` §5.1 with the persisted `ContextItem[]`).
  New in intentd; self-sufficient payloads (§6.7).
- **`workspace:deleted` ordering:** `workspace.delete` (§5.1) emits **one `agent:deleted` per live session first**, then the terminal `workspace:deleted` **before returning to the caller** (fast-ack) — the event and RPC response both complete before the background filesystem cleanup task finishes.
  Subscribers see per-session teardown and the workspace-row deletion event synchronously, while the heavy `remove_dir_all` work runs in a background task — the per-repository lock is held only for the git-metadata phase (registration prune + rename to a trash path + guarded branch delete), and the recursive removal runs after the lock is released.
  **Workspace homes** ([nodes.md](./methods/nodes.md#workspace-homes), orchestrator only) ride `workspace:updated` as `changes: { home }`, the whole `WorkspaceHome` object: the home was chosen, moved, became detached, starting or attached again, or its backup time or warning changed. There is no separate home event.
  **Membership and invites (multiplayer, §5.48)** ride `workspace:updated` too, as non-column keys on `changes`: a join by invite (the `invite.prove` / `invite.accept` commit) → `{ members: true, invites: true, addedPrincipalId, memberCount }`; the removal delta above (`workspace.members.remove` / `workspace.members.leave` / `principal.revokeSelf`, one event per workspace left); `workspace.invite.create` / `workspace.invite.revoke` (when a row actually changed) → `{ invites: true }`.
  None of these is a `Workspace` column — clients re-read `workspace.members.list` / `workspace.invite.list` (the read-side `memberCount` / `openInviteCount` / `myRole` are re-derived on every `workspace.get` / `workspace.list`).
  Delivery is membership-scoped: a non-administrator subscriber receives a workspace's events only while it is a member, and the `workspace:updated` carrying its own `removedPrincipalId` is the **last** frame it sees for that workspace.

**script (new in intentd) details.**

`script:changed` is emitted on script definition mutations (create/update/remove); the [10.11 lifecycle candidate](./methods/scripts.md#saved-scripts-and-one-off-history-protocol-13-baseline) reuses `action: "updated"` for archive/restore/latest-result changes; the [self-contained change extension](./methods/scripts.md#self-contained-script-changes-additive-extension) adds `data.script` (complete list row with runtime) on create/update so consumers replace directly without a list call, retaining legacy invalidation fallback, preserving status/output access and completion hooks (archive is never `removed`); all payloads carry `scriptId`. data.chunk (script:output) is base64.
`script:output` is **transient / broadcast-only** (never persisted, invisible to `event.query` §5.10); replay uses `script.output`.
data = `{ scriptId, chunk, runId?, daemonBootId?, startOffset?, endOffset? }`. With `scriptOutputCursor: 1`, an event for run-log output carries all four optional fields: the run, the daemon boot, and the half-open raw-byte range of `chunk` in the run's output stream (unsigned decimal strings). Daemon notices that are not in the log (`--- Restarting … ---`) carry none of them. Join with `script.output` `cursor: true` as described in [Script output cursors](./methods/scripts.md#script-output-cursors-additive-extension); older daemons omit all four.
`script:state` lifecycle transitions stay durable; the status value is one of `idle | starting | running | restarting | exited` (§5.8) — `starting` (new in intentd, within v9.12 — intent-hq/intent#4858) marks the `script.start` launch window: the status is set **before the `script.start` reply** (so a `script.status` read after the reply never observes the pre-launch `idle`), and the transition is published by the owned launch task strictly ahead of the spawn's `running` (or `exited` + `error` on a launch failure) — the reply does not wait for the publish.
Its payload carries the previous run's terminal fields already cleared — `pid` / `startedAt` / `exitCode` / `stoppedAt` / `error` / `detectedUrl` are **omitted** from the serialized `ScriptRuntimeState` (`skip_serializing_if = "Option::is_none"`, never `null`); a `script.stop` inside the window settles it back to `idle` with a `script:state`.
`restarting` (new in intentd, monorepo#1318) marks the transient restart-in-flight window (auto-restart backoff between an exit and the next spawn attempt, and the `script.restart` stop→start gap; no `starting` is emitted there).
The carried `ScriptRuntimeState` also surfaces the optional `previouslyRunning: true` was-running marker (§5.8; omitted when false), including the dismiss path — `script.stop` on a non-running marked script emits a `script:state` snapshot with the marker cleared, so other subscribers never retain a stale `previouslyRunning: true`.

**workspace display status (new in intentd) details.**

Mutation-driven, never polled: recomputed-and-compared after the mutations that can move the derivation (task status/metadata updates, task-note creation/deletion, PR link/status changes) — and, since intentd#793, on agent start/stop transitions: the 0→1 agent-running flip recomputes-and-emits immediately (normally the promotion to `in_progress`;
a pending higher-precedence attention axis — `failed`/`blocked`/`needs_attention`, §5.1 — still outranks it and the transition-only emission suppresses the no-op), and the running→not-running recompute runs after the same debounce grace window as `workspace:activity-changed` (emitting whatever the not-running derivation yields — `idle`, a PR stage, or `complete`) — and on the watch/monitor/hook lifecycle transitions listed in the `workspace:waiting-changed` details below (since v6.17 the wait signals feed the orthogonal `waiting` flag, not this derivation — §5.1 step 3 — so this event's recompute-and-compare still runs at every one of those choke points but is normally a silent no-op at the hook and completion-watch sites;
the PR-monitor sites are the exception since [intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329): the monitored PR's persisted state feeds the §5.1 step-4 PR rungs, so a register on an open PR can emit `pr_open`/`pr_ready`, the poll loop's terminal completion on a merge can emit `pr_merged`, and a cancel can lapse the rung back to the base rollup — the idempotent re-arm still recomputes and stays a silent no-op, and a mid-watch snapshot change is not its own recompute site: the flip surfaces at the next read-path enrichment or later choke-point recompute) — and on the **git-root PR refresh** (§5.1 git-root PR fold;
behavior only, no version bump): the PRs persisted on the workspace's secondary git roots (`workspace_git_root.pull_requests`, §5.6) are a same-rung input to the §5.1 step-4 PR rungs, so the background sweep's per-root refresh recomputes-and-compares after it persists a changed root linkage/pool (the same write that emits `gitRoot:updated`) — a secondary-root PR opening can emit `pr_open`/`pr_ready`/`pr_queued`, one merging can emit `pr_merged`, an unchanged sweep stays silent — and a `ws.git.registerRoot` of a root already carrying PR data or the removal of a PR-bearing root (`ws.git.unregisterRoot`, the sweep's auto-prune) recomputes too, lapsing the rung back to the base rollup — and on the **`github.pulls.get` fold** ([intent-hq/intentd#1923](https://github.com/intent-hq/intentd/pull/1923), §5.27): a successful on-demand fetch is upserted into every non-archived, non-remote workspace — and every secondary git root of such a workspace — referencing the PR by URL (a root only updates an existing pool entry and its linked `prStatus` / `prUrl`, §5.27), and each persisted delta (the same write that emits `pr:updated` / `gitRoot:updated`) recomputes-and-compares, so a hover-card read of a just-merged PR can emit `pr_merged` without waiting for the next sweep;
an unchanged or unreferenced PR stays silent — and, for the `needs_attention`/`blocked` axes (§5.1), on attention raises (`ws.agent.requestDiscussion` / `ws.agent.reportBlocker` — for a mid-turn raise the recompute runs at the raising agent's turn-end surfacing flush, not at tool-call time: a pending request whose surfacing is still parked is skipped by the derivation until the flush folds it in under the ordinary §5.1 precedence and eligibility rules — [intent-hq/intentd#1639](https://github.com/intent-hq/intentd/pull/1639), §5.5 idle-deferred surfacing) and retires (explicit blocker recovery or the turn-begin clear), question-asking turn ends (the turn-end `pendingQuestionsMessageId` marker write), and pending-questions resolutions — within v6.0 only a `question_answers`-tagged user row naming the marked message, `agent.dismissQuestions`, the agent's own `ws.app.question.dismiss()`, or a NEWER question-bearing assistant turn resolves the pending set (§5.5);
the recompute-and-compare still runs after every user-row persist by the send/drain paths (`agent.sendMessage` direct send, `agent.sendQueuedMessageNow`, `agent.editAndRegenerate`'s regenerated message, a drained user-origin queue entry) and every transcript mutation via the RPCs `agent.appendMessage` / `agent.replaceMessages` (§5.5) after persisting (intentd#833;
intentd#965), so the trigger taxonomy holds unconditionally — an untagged row simply leaves the marker armed and the recompute a no-op — and, for the `failed` axis (§5.1, intentd#945), on the mid-turn Error park (recomputed as the park persists) and its retires: `agent.retry` (recomputed before the redriven worker starts, so the `failed → in_progress` transition emits immediately) and the fresh-`agent.sendMessage` recovery (recomputed after the user-row persist) — and, for the `failed` / `blocked` / `needs_attention` axes together, on the §5.5 soft retire (`ws.agent.retire`, including each child retired by the cascade over descendants: a retired session leaves those axes, so the recompute-and-compare runs once per retired session after its `retiredAt` mark persists — `retire_one_session`) and its undo `agent.restore` (a restored session parked in `error` or holding a pending blocker / discussion / question can reintroduce a rung — recomputed after the mark clears;
the `restored: false` no-op recomputes nothing) — and, for the `review_required`-driven `needs_attention` (§5.1, intentd#945;
the `unread` flag never feeds the derivation), on the workspace attention-flag writes that can move that axis: `workspace.dismissAttention` and `workspace.update { attention }` — the turn-end `raise_attention` writes only `unread` (fired only when a **top-level foreground** agent's queue drains, never for child (`parent_agent_id`) or background agents (intentd#1021), skipped when the draining session is soft-retired (`retiredAt` set, §5.5 — a hidden agent cannot be landed on to read it;
`should_raise_turn_end_unread`), and skipped when the workspace is `Archived` at drain time (fail-open on a workspace-read error;
[intent-hq/intentd#1075](https://github.com/intent-hq/intentd/pull/1075));
guarded no-op when the stored flag is not `none`) and `workspace.markSeen` only clears `unread`, so neither feeds the derivation and both skip the recompute — and emitted **only on an actual transition** — no-op recomputes stay silent.
The in-memory baseline is seeded by the `workspace.list` / `workspace.get` emit-path enrichment (or lazily by the first post-mutation recompute); a first observation records without emitting, and a daemon restart re-seeds on first touch. data = { workspaceId, displayStatus }.
Self-sufficient payload (§6.7).

**workspace waiting (new in intentd, v6.17) details.**

Mutation-driven, never polled, and emitted **only on an actual transition** against a per-workspace last-observed baseline (the same transition-only + best-effort contract as `workspace:displayStatus-changed` above; no-op recomputes stay silent).
Recomputed-and-compared at every choke point that can move a wait signal — **hooks** (intentd#856 established the sites): schedule (all validation-run outcomes) and every settlement — dispatch-retire, eviction, cancel (owner/FE/`workspace.archive` sweep), expiry, on both the synchronous ops and the spawned-task run paths, plus the boot-rehydration owner-gone cancel;
**PR monitors** ([intent-hq/intentd#1036](https://github.com/intent-hq/intentd/pull/1036) established the sites): register (`ws.pr.monitor`, including the idempotent re-arm), the owner (`ws.pr.unmonitor`) and FE (`prMonitor.cancel`) cancels, the `workspace.archive` sweep cancels ([intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067)), the poll loop's terminal completion (PR merged/closed), and the boot-rehydration owner-gone cancels;
**completion watches**, recomputed in the parent's home workspace: watch register/adopt (the `agent.delegate` auto-watch, `after_all` group enrollment, explicit `ws.agent.watch`), the deliver-once watch retirement at the child's completion, `after_all` group settlement, `agent.cancelSubscriptions` / `ws.agent.unwatch` cancels, and the workspace-delete subscription sweeps — the same choke points that publish `agent:subscriptions-changed`;
**script run monitors** (within 15.2): register, and every terminal transition — `completed`, `expired`, `triggered`, `cancelled` (owner, FE, workspace sweeps) — plus the boot-recovery settlements (§5.8a "Lifecycle, recovery and bounded retention").
Each site runs this recompute alongside the `workspace:displayStatus-changed` one; since v6.17 the waiting half is the one that normally emits at the hook and completion-watch sites, while at the PR-monitor sites the displayStatus half can emit too ([intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329): the monitored PR's persisted state feeds the §5.1 step-4 PR rungs).
The in-memory baseline is seeded by the `workspace.list` / `workspace.get` emit-path enrichment (a seed never emits; `workspace.delete` evicts it, and a daemon restart re-seeds on first touch). data = { workspaceId, waiting } — `waiting` is a plain boolean here (both values on the wire, unlike the presence-detected `Workspace` field).
Self-sufficient payload (§6.7): clients flip the wait indicator directly, no follow-up fetch.
Tailed by the global `workspace` subscription channel (§6.9).

**workspace scripts running (within 15.2) details.**

Mutation-driven, never polled, and emitted **only on an actual transition** against a per-workspace last-observed baseline (the same transition-only + best-effort contract as `workspace:waiting-changed` above; no-op recomputes stay silent).
Recomputed-and-compared after every `script:state` and `script:changed` publication (run start, restart, exit, failure, stop and durable run settlement — so `script.start`, `script.restart`, `script.run` and `script.stop` are all covered) and after a definition is removed or replaced, including the workspace-delete stop sweep. The derivation reads only the in-memory script registry; an unchanged value returns before any store read, and service-mode scripts never move it.
The in-memory baseline is seeded by the `workspace.list` / `workspace.get` emit-path enrichment (a seed never emits; `workspace.delete` evicts it). data = { workspaceId, scriptsRunning } — `scriptsRunning` is a plain boolean here (both values on the wire, unlike the presence-detected `Workspace` field).
Self-sufficient payload (§6.7): clients flip the indicator directly, no follow-up fetch.
Tailed by the global `workspace` subscription channel (§6.9).

**workspace background tasks running (within 15.2) details.**

Mutation-driven, never polled, and emitted **only on an actual transition** against a per-workspace last-observed baseline (the same transition-only + best-effort contract as `workspace:scriptsRunning-changed` above; no-op recomputes stay silent).
Recomputed-and-compared at the single choke point that publishes every changed `WorkerSnapshot` as `agent:workers-changed` (§5.5b): a new generation, negotiation, session bind, an accepted worker frame, a provider disconnect and a session release. The derivation reads only the in-memory worker projections; an unchanged value returns before any store read.
The in-memory baseline is seeded by the `workspace.list` / `workspace.get` emit-path enrichment (a seed never emits; `workspace.delete` evicts it). data = { workspaceId, backgroundTasksRunning } — `backgroundTasksRunning` is a plain boolean here (both values on the wire, unlike the presence-detected `Workspace` field).
Self-sufficient payload (§6.7): clients flip the indicator directly, no follow-up fetch.
Tailed by the global `workspace` subscription channel (§6.9).

**hook (new in intentd, v2.10) details.**

All carry data { workspaceId, agentId, hookId, name, state, perpetual, dispatchCount } plus per-type extras: `hook:run-completed` adds `nextRunAt` when the hook stays scheduled; `hook:evicted` adds `lastError`; `hook:dispatched` fires when a run returns `{ dispatch: true }` (including the schedule-time validation run: a **retiring** (one-shot, or perpetual landing at/after `expiresAt`) validation dispatch emits `hook:run-completed` + `hook:dispatched` with **no** preceding `hook:scheduled`; a **persisting** validation dispatch — one-shot-shaped non-dispatch, or any perpetual dispatch that stays active — emits `hook:run-completed` then `hook:scheduled`, with a perpetual dispatch additionally emitting `hook:dispatched` between the two, per the §5.40 event-ordering note).
`hook:expired` (v3.1) fires when the hook's TTL deadline passes (§5.40) — payload shape parity with `hook:cancelled` (the base data object, no extras); the owner is woken with `reason: "expired"`.
**`perpetual` / `dispatchCount` ride on EVERY emission of the family** ([intent-hq/intentd#979](https://github.com/intent-hq/intentd/pull/979); `dispatchCount` counts fires so far for every hook, so only a perpetual hook ever exceeds 1) so a subscriber can tell a non-terminal perpetual `hook:dispatched` from a terminal one-shot dispatch without a follow-up `hook.list`: **for a perpetual hook `hook:dispatched` is non-terminal and may repeat** — the hook re-arms (a `hook:scheduled` with a fresh `nextRunAt` follows each fire) and keeps running until TTL expiry, cancel, or eviction, so the sequence `hook:run-completed` → `hook:dispatched` → `hook:scheduled` recurs once per dispatching cadence tick.
The post-dispatch state is resolved and persisted before those events are emitted, so their `state` is the real outcome (`scheduled`, or `expired` for a dispatch landing at/after `expiresAt`), never the transient `running`.
Actor: system; the owner's agent id rides in `data.agentId` (the event row's internal session id is not part of the §6.3 wire object).
Subscribe with a `hook:*` prefix filter — the family is **not** part of the bare-`*` category expansion applied by the internal `agent.subscribe`/`event.subscribe` aliases (§5.5/§5.10).

**prMonitor (new in intentd, v6.1) details.**

All carry the canonical data { workspaceId, agentId, monitorId, repo, prNumber, state } (`repo` is the combined `"owner/name"` string; the owning agent's id rides in `data.agentId`); `prMonitor:changed` additionally carries `changes` (the coalesced net pending change lines); `prMonitor:registered` additionally carries `adoptedFrom?` *(additive, presence-detected)* — the previous owner's agent id when the registration **adopted** another agent's monitor under the §5.42 adoption rules (orphaned owner, within v10.1; parent takeover of a settled direct sub-agent, within v10.2), omitted (never `null`) on a fresh registration or the caller's own re-arm, while `data.agentId` is already the **new** owner.
`registered` fires on registration, on an idempotent re-arm, **and** on an adoption (same row re-parented — no `cancelled` fires for the previous owner);
`changed` on each poll where the net set changes — the set is the recomputed diff against the emit baseline (§5.42), so it can shrink or empty (`changes: []`) when changes revert;
`emitted` when the consolidated wake is delivered (debounce elapsed, max-latency bound, restart catch-up, or a `prMonitor.flush` — never when the net set is empty: a fully reverted PR wakes nobody);
`completed` when the PR merges/closes (monitoring stops with the immediate final wake);
`cancelled` on an agent (`ws.pr.unmonitor`) or FE (`prMonitor.cancel`) cancel, and on each monitor swept by `workspace.archive` (§5.1 archive active-work teardown; [intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067));
`refreshed` *(additive, docs-first)* when a poll changed only the **informational** part of `lastSnapshot` — today the `MergeRequirements.mergeQueue` entry (queue position, size, entry state, time-to-merge estimate) — while the net pending set stayed the same, so UI clients re-read `prMonitor.list` and show the current queue position (a poll whose pending set also changed fires `changed` instead, which already asks for that re-read).
It carries only the canonical data, is **never** a wake, pending change or `changes` line, and is **off-limits to agent-owned event subscriptions** like `chat:stream:delta` (rejected with `-32602` at subscribe time, excluded at match time), so queue movement never reaches an agent; agents read the entry on request (`ws.pr.snapshot` / `ws.pr.monitors`).
Older daemons never emit it.
Actor: system.

**browser tab registry (new in intentd, v9.10) details.**

`browser:tab-opened` / `browser:tab-closed` → data { tab }; `browser:tab-updated` → data { tab, changes } — `tab` is the full canonical `BrowserTab` row (`tabId`, `workspaceId`, `hostClientId`, `url`, `requestedUrl?`, `title?`, `ownerAgentId?`, `ownerAgentName?`, `visibility`, `emulatedSize?`, `displayed?` — within v9.12, [intent-hq/intent#4835](https://github.com/intent-hq/intent/issues/4835); process-local, omitted whenever the daemon holds no current host report for it —, `createdAt`, `updatedAt`) and `changes` the **field-wise diff** — the host-reported fields that differed (`url`, `requestedUrl`, `title`, `ownerAgentId`, `ownerAgentName`, `visibility`, `emulatedSize`, `displayed`; a cleared optional field rides as an explicit `null`) or, on a daemon-side re-home, `hostClientId` (+ `ownerAgentId` for an agent `claimTab`, §5.9).
Emitted from the host reports `browser.upsertTab` / `browser.removeTab` / `browser.syncTabs` (one event per created / changed / closed row; a report that changes nothing emits nothing), from the `claimTab` re-home, the `workspace.setBrowserClient` claimed-tab migration and the `client.hello` superseded-id rehome (§5.17, [intent-hq/intent#8045](https://github.com/intent-hq/intent/issues/8045); `browser:tab-updated`, actor = the new host), and from a daemon-side tombstone (`browser.closeTab { force: true }` **only** — regardless of host connectivity; `browser:tab-closed`).
A `browser.closeTab` without `force` never tombstones: its close is routed to the host, whose own `browser.removeTab` emits the `browser:tab-closed`, and an offline target is the -32603 not-connected error with **no** mutation and **no** event.
**Workspace-scoped** (the tab's `workspaceId` — a `tabId` never moves between workspaces, so no workspace is left with a ghost tab); self-sufficient payloads (§6.7).
Actor: `{ type: "user", id: <hostClientId> }` — the reporting host client.

**presence (new in intentd) details.**

- Both are **transient / broadcast-only** (never persisted — `event.query` returns no presence rows) and **workspace-scoped**, so the collaborator membership gate narrows them like any other row.
  **`presence:changed`** → data `{ workspaceId, members: PresenceMember[] }` — the workspace's currently **online** members, each `{ principalId, login, displayName, avatarUrl, identity?, focus: [{ workspaceId, agentId?, noteId? }], typing: [{ source, agentId, since, pulse }], discussionTyping?: [{ source, conversationId, since, pulse }] }` (profile keys always present, `null` when unset; `focus` is the member's focus items in this workspace aggregated over its connections; `typing` has one entry per typing connection, keyed by its opaque `source`, `pulse` advancing on every keystroke pulse).
  Emitted on a principal's **first** connection online / **last** connection gone (to every workspace it is a member of) and on every `presence.update` (to every workspace in the union of the connection's previous and new focus / typing sets); a full-roster replacement, never a diff — `presence.snapshot` serves the same payload on demand.
  **`note:presence`** → data `{ workspaceId, noteId, kind: "joined" | "updated" | "left", principalId, login, displayName, avatarUrl, identity?, cursor }` — a per-note viewer delta (`cursor` is `null` until the viewer's first caret and on `left`; otherwise `{ rev, anchor, head }`).
- **Channel-only**: it is never delivered on the `events.subscribe` firehose — owner and collaborator alike, whatever the pattern — and reaches only the note's `note.presence.subscribe` lease holders (§6.9), as a payload-only `{ kind, viewer }` delta; `updated` is coalesced daemon-side to ≤1 per 100 ms per (principal, note), last writer wins with a trailing flush.
  Actor: `{ type: "user" }` with no `id` on both.
  `note:presence` identifies the acting viewer via the payload's `principalId`; `presence:changed` does **not** identify the principal whose transition caused it — `members[]` is the set of principals currently online (a principal whose last connection just closed is absent from the roster it triggered).

#### Plain-folder workspaces *(15.3)*

The daemon never emits `changes:*`, `git:*`, `gitRoot:*`, `pr:*` or `prMonitor:*` events
for a plain-folder workspace (`Workspace.plainFolder: true`, §5.1
[Plain-folder workspaces](./methods/workspace.md#plain-folder-workspaces)): it runs no git
status refresh, git metadata watcher, auto-commit, PR monitoring or automatic PR refresh
for it. `file:*`, `task:*`, `note:*`, `agent:*` and `workspace:*` events are emitted as for
any other workspace. Subscriptions to the suppressed patterns are still accepted; they
simply receive nothing for that workspace.

#### Payload-bearing task updates

`task:updated` carries `{ workspaceId, tasks, removedIds }`. `tasks` contains complete
§5.4 `WorkspaceTask` rows to upsert, including `specLinked`, `parentId`, relations,
and computed `unmetDependsOn`; `removedIds` contains deleted notes or notes that no
longer have task metadata. Omitted optional fields in an upsert clear their former
values. A mutation can update several rows, including dependents and tasks whose
spec linkage changed. Existing task creation/status, ready-task, and agent-link
events retain their original fields and meanings.

`workspace:task-stats-changed` publishes the authoritative §5.1 `taskStats` counts
only when they change. Clients apply the payload directly; neither event requires
`task.list`, `note.get`, or `workspace.get` to refresh task rows or statistics.
Ordinary note-body edits do not publish unchanged statistics.

Durable `note:created` / `note:updated` events, and task creation/status events
(`task:created` / `task:status-changed`), additionally carry `data.note`, a
metadata projection of the committed `Note`: all normal entity fields except
`content` (including title, tags, parentId, revision and task metadata). This is a
metadata patch, not a full-body replacement; it does not include a content preview.
An empty `metadata` object clears previous task metadata. `note:deleted` retains
the `noteId` tombstone.
Metadata may be absent if the note was deleted before event enrichment or
its read failed. Clients merge pushed metadata without fetching hidden note bodies.
Only visible mounted note consumers refresh the body; hidden consumers mark it stale.

The daemon primes a process-local baseline before the first note write, then
serializes projection reads and publication after committed note mutations. Generic
note APIs, task conversion, status/metadata/relation writes, spec edits/deletion,
and agent mutations share this path. Concurrent mutations can coalesce to current
state; no older projection is published after a newer one. Duplicate projections
are suppressed; read/publication failures retain the prior baseline for a later
mutation to repair. Reconnects and initial loads still hydrate from the existing
read APIs. Clients treat event delivery order as authoritative, guard note metadata
with `rev`, and discard an in-flight hydration response if a push changed that
state while the read was pending. Event delivery is not an atomic snapshot/read
barrier and does not replace reconnect recovery. Legacy `task.subscribe` retains
its existing Note-shaped snapshot/delta contract.

#### Prepared service readiness snapshots (not implemented)

The [service readiness contract](./methods/scripts.md#service-readiness-prepared-additive-extension)
reuses `script:state`, adding `ready` and `readiness` only to configured services'
runtime snapshots. Readiness transitions carry a complete snapshot; cleared
check metadata is omitted, not null. Reset publication precedes successor
success, and stale process-attempt results must never publish. Repeated failed
HTTP polls update status/list metadata without emitting durable polling events.
Existing process-state events still fire. Services without contracts keep their
existing runtime payload shape. Readiness does not itself require `script:changed`;
its separate snapshot extension is described below.

#### Self-contained script changes

[`script:changed` snapshots (§5.8)](./methods/scripts.md#self-contained-script-changes-additive-extension)
add `data.script` to `created` / `updated`: the full list row including runtime,
committed archive state and latest result. Optional fields omitted inside that
row clear old values; absent `script` retains legacy invalidation/refetch.
`removed` retains `{ scriptId, action: "removed" }` and is directly applicable.
The guest-role extension adds optional `purpose: "saved" | "oneOff"`
from the deleted definition, allowing saved-script removal delivery to Managers
after the row no longer exists. Older consumers can ignore this additive field.
When a saved command becomes one-off, a preceding
`{ scriptId, action: "guest-access-revoked" }` invalidates Managers' cached row,
output and pending reads without exposing the one-off definition. Full-authority
clients ignore this scoped action and apply the ordinary `updated` snapshot.
New snapshot consumers make no event-triggered list call, preserve archived output
views, and fence pending list responses against newer changes/runtime/removals.
Stopping a finished script publishes its `exited` to `idle` transition as a
complete `script:state`, preserving result/archive/output; existing marker
dismissals also publish cleared runtime. An already idle, unmarked no-op emits
no state event. See §5.8 for the distinct reset and dismissal clearing rules.
Initial/reconnect reconciliation remains required. Per-ID publication must prevent
stale predecessor events; timestamps/UUIDs are not row revisions. The script
contract defines validation, persistence-failure and connection-generation rules.

#### Desktop control events

[§5.51](./methods/desktop.md#events-and-agent-wakes) defines
`desktop:permission-requested`, `desktop:permission-resolved`,
`desktop:permission-changed` and `desktop:session-changed`. That section defines
the complete payloads, transition deduplication and restricted principal/primary
or recipient-bound unassigned-candidate audiences, including durable query/search filtering. These events cannot grant
execution authority; an active transition follows local readiness only.
Agent wakes are separately queued and revalidated so an early grant is retained
and a revoked grant cannot later report active control.

#### Prepared node events (not implemented)

The [phase 1 node contract (§5.50)](./methods/nodes.md#lifecycle-and-events)
reserves `node:changed`, `lease:changed`, `hub:checkpoint`, `hub:merged` and
`hub:discarded`. That section defines exact payloads and caller-relative delivery.
Existing `agent:status-changed` / `agent:updated` carry node/placement/checkpoint
fields; `halted` and `resuming` are new agent statuses, and `node_link_lost` is a
new stream-end/interruption reason. `workspace:updated.data.changes` adds
`defaultAgentPlacement` when that optional workspace default changes. These are
future additions, not emitted by the pinned daemon. The `sandbox:cow:*` events were
removed with per-agent CoW sandboxes in protocol 16.

#### Remote machine events

The [daemon-to-daemon remote machines contract (§5.50)](./methods/nodes.md#daemon-to-daemon-remote-machines)
defines `remoteMachine:changed` on the backend: `{ machine: RemoteMachine }`
on add, state changes and new capability reports, or `{ machineId, removed: true }`
after removal (with `reason: "orchestrator"` when the backend removed a machine
that [became an orchestrator](./methods/nodes.md#an-orchestrator-leaves-its-backends)).
It is delivered to owner connections only, never to members or guests, and
never carries the executor token. With `machineOrder: 1` it also
carries `{ order: MachineOrderRow[] }` after each change of the
[ordered machine list](./methods/nodes.md#ordered-machine-list), and with
`machineStrategy: 1` that variant adds `strategy` (`"order"` or `"leastBusy"`,
the [machine strategy](./methods/nodes.md#machine-strategy)); with
`machineRoles: 1` each row in `order` carries `role` (`"auto"`, `"overflow"`, or
`"onRequest"`, [machine roles](./methods/nodes.md#machine-roles)) and
`remoteMachines.setRole` emits the same variant. Like the other variants, it is
delivered to owner connections only (a member reads `remoteMachines.order`
again when it needs the list), never to members or guests.

[Cloud machines](./methods/nodes.md#cloud-machines-e2b) define
`cloudMachine:changed` on the backend: `{ provider: CloudMachineProvider }` or
`{ providerId, removed: true }` when a named E2B entry is configured or removed
(`providerId` is the entry's `cloudMachineId`),
and `{ machine: RemoteMachine }` or `{ machineId, removed: true }` when a cloud
machine row or its sandbox state changes. It is delivered to owner connections,
and to shared-host member connections with the same visibility as
`cloudMachines.list`, never to guests, and never carries a provider key or
token. Entries and rows of every cloud provider use the same event.
Cloud machine rows never appear in `remoteMachine:changed`.

[Link traffic capture](./methods/nodes.md#link-traffic-capture) defines
`remoteLinkTraffic:records`: `{ records: LinkTrafficRecord[], capture }`,
batched (at most every 250 ms, at most 100 records) while capture is on, and
also emitted with `records: []` on every start and stop; it is delivered to owner
connections only. Records are redacted
before they are kept.

[Machine transfer](./methods/nodes.md#machine-transfer) defines
`savedHosts:changed`: `{ action: "updated" | "imported" | "removed", count: number, hosts: SavedHost[] }`.
It is delivered to owner connections only, never carries bearer tokens, and lets
a connected desktop app import newly transferred hosts into its local connection
list.

#### Shared-host delivery and invalidation *(10.9)*

[§5.49](./methods/shared-host-membership.md#live-events-and-resynchronization) defines
the new events above and their exact audience. Existing `client:connected` and
`client:disconnected` payloads add `principalId`, `hostRole`, nullable profile keys
and optional `identity`, all from the credential binding; they share `client.list`'s
visibility. A hello name or device ID never supplies a principal. Device metadata
updates use `client:updated`; ordinary extra connections still use the existing
first-connected/last-disconnected transition semantics.

Workspace/presence events use effective membership and truthful caller-relative
workspace fields. Members also receive management events (permissions, terminal,
script, browser and preview); workspace guests retain the baseline allowlist and
workspace narrowing. Apply the same restrictions to durable/aggregate event reads.
Membership commits invalidate caches and reconcile workspace subscription snapshots
before later reads/egress, including an empty host and concurrent workspace creation.
The global membership event triggers a coalesced principal/workspace/roster refresh;
its durable revision prevents an older refresh from restoring stale authority.
Effective membership changes also publish durable, workspace-scoped
`workspace:updated` with `data: { workspaceId, changes: { members: true } }`
for each affected workspace, after the membership commit. This includes host
additions/promotions across inherited workspaces, even when the promoted person
is offline and both the online roster and member count stay unchanged. Remaining
authorized workspace guests receive this invalidation through the existing
membership gate; they never need the global host event. Clients refresh only the
affected membership list, coalescing concurrent invalidations. `members: true`
is sufficient: `addedPrincipalId`, `removedPrincipalId` and `memberCount` are not
required on a promotion. When supplied, `memberCount` retains its existing
count semantics. No-op joins emit no membership invalidation. Presence/focus/typing
pushes alone do not imply a membership change. Initial hydration, reconnect and
event-gap recovery still reconcile membership. This delivery guarantee is additive
(docs first), advertised by `client.hello` server capability
`workspaceMembershipEvents: 1`. Only exact integer `1` enables dropping
presence-driven membership refreshes; missing/malformed/unknown capability values
retain the legacy fallback per connection/backend, including older remote hosts.
See [§5.17](./methods/client-hello.md) for capability lifecycle and recovery.
No general access to global settings, account-auth events or unrelated principals
is implied. See §8 for the permission snapshot/answer/event gate.

The [workspace guest role extension](./methods/multiplayer.md#workspace-guest-roles)
reuses this workspace-scoped invalidation. A committed `workspace.members.setRole`
publishes `changes: { members: true, rolePrincipalId, role }`; unchanged roles emit
nothing. Refresh both the roster and caller-relative workspace projection so an
already connected guest gains or loses scoped controls. The payload is not an
authority snapshot for every subscriber. Manager script events require the same
current workspace and saved-script authorization as their read/run APIs; the role
does not admit terminal events or host-wide management streams.

#### Startup-recovery failure `agent:updated` payloads

Automatic startup recovery emits the existing `agent:updated` event with optional
`data.startupRecoveryFailed: true` only after a resume attempt returns an error
and its in-memory visibility reservation has been released:

```json
{ "type":"agent:updated", "workspaceId":"ws-abc", "data":{
  "agentId":"agent-123", "startupRecoveryFailed":true } }
```

This payload uses the standard §6.3 event envelope, including the agent's
`workspaceId`. The field is absent on successful automatic recovery and ordinary
updates (absent, never `false`); older daemons may omit it entirely.

This is an interrupted-list refresh hint, not terminal agent failure. Clients
receiving it re-query [`agent.listInterrupted`](./methods/agent-aux.md#agentlistinterrupted),
whose response is authoritative: a concurrent manual resolution may already have
removed the candidate. The event carries no error text and does not change the
agent's lifecycle status or emit `agent:failed` (which would trigger completion
watches). Successful automatic recovery stays hidden from manual recovery UI;
failed candidates are queryable and retryable unless already resolved.

#### Workspace token-usage replacement payload

`workspace:tokenUsage-changed` carries the complete replacement snapshot. This example is a
message-only `"unknown"` cell: zero token counters remain explicit in `TokenUsageTotals`, while
the exact message counts make the sparse cell non-empty.

```json
{ "jsonrpc":"2.0","method":"events.event","params":{
  "subscriptionId":"ws-sub-1",
  "event":{
    "type":"workspace:tokenUsage-changed",
    "workspaceId":"ws-abc",
    "id":"evt-usage-1",
    "timestamp":"2026-08-24T16:00:00Z",
    "actor":{ "type":"system" },
    "data":{
      "workspaceId":"ws-abc",
      "tokenUsage":{
        "byAgentId":{ "agent-789":{ "inputTokens":0,"outputTokens":0,"cacheReadTokens":0,"cacheCreationTokens":0 } },
        "byModel":{ "unknown":{ "inputTokens":0,"outputTokens":0,"cacheReadTokens":0,"cacheCreationTokens":0 } },
        "byAgentModel":[
          { "agentId":"agent-789","model":"unknown","totals":{ "inputTokens":0,"outputTokens":0,"cacheReadTokens":0,"cacheCreationTokens":0 },"humanMessages":1,"agentMessages":2 }
        ],
        "agentNames":{ "agent-789":"Coordinator" },
        "totals":{ "inputTokens":0,"outputTokens":0,"cacheReadTokens":0,"cacheCreationTokens":0 },
        "lastScanAt":"2026-08-24T16:00:00Z"
      }
    }
  }
} }
```

#### Pending-question `agent:updated` payloads

A committed pending-question marker mutation emits `agent:updated` with the mutated value in
`event.data`. A set carries the question-bearing assistant message id:

```json
{ "type":"agent:updated", "data":{
  "agentId":"agent-123", "pendingQuestionsMessageId":"msg-question-1" } }
```

A clear is a **written empty string**, not an omitted field or `null`:

```json
{ "type":"agent:updated", "data":{
  "agentId":"agent-123", "pendingQuestionsMessageId":"" } }
```

Clients must preserve this presence distinction. A non-empty value selects one authoritative
question-bearing row unless its id matches `dismissedQuestionsMessageId`; `""` authoritatively
clears the slot. `agent.dismissQuestions` emits `agent:updated` with the dismissal marker and
the session's current pending marker alongside it whenever that marker has ever been written
(including `""`; [monorepo#3180](https://github.com/intent-hq/monorepo/issues/3180)), matching the
`AgentLite` projection (§5.5). Dismissal does not rewrite the pending marker: clients compare
the two ids to determine whether that question set is still pending.

```json
{ "type":"agent:updated", "data":{
  "agentId":"agent-123", "dismissedQuestionsMessageId":"msg-question-1",
  "pendingQuestionsMessageId":"msg-question-1" } }
```

Dismissing an older set instead carries the newer pending id unchanged, so it does not suppress
the newer wizard. A legacy session whose pending marker was never written omits the field; it
does not fabricate an empty-string clear. Older daemons may also omit it from dismissal events,
so clients supporting those daemons must reconcile the `AgentLite` projection on such events
rather than interpreting omission as a clear. Other `agent:updated` events without either
question marker are unrelated to pending-question state.

For `app:ui-navigate` and `app:workspace-open`, optional `data.agentId` is the
tool caller's agent ID, supplied by the daemon rather than a tool argument. It is
omitted when no agent context exists. Assistant content opens use that agent's
thread layout and preserve the selected page, thread, content tab and keyboard
focus. An empty content stack can display its first tab without taking focus.
An event without `agentId` can target content only when a single Assistant thread
exists; with multiple threads the renderer leaves their content unchanged.
Explicit user link clicks still activate content. Settings navigation and
`openInNewWindow: true` retain their explicit navigation behavior.

**Workspace reminder acknowledgements.** `workspace:updated.data.changes` adds
`attentionReminder: true` as an invalidation key for the caller-relative
`Workspace.attentionReminder` projection (§5.1). It is not a Workspace field value.
A new or revised review/discussion/question reason publishes this signal even
when the raw `displayStatus` remains `needs_attention`. A changed acknowledgement
publishes the same signal. Unchanged reads, repeated PR polls and unrelated row
updates do not publish it.

The signal data carries neither receipts nor principal IDs. Each authorized recipient
re-reads its own reminder projection; one person's dismissal cannot change
another person's projection. This follows the existing membership/invite
invalidation pattern: a caller-relative value cannot be supplied by one shared
broadcast. The event envelope retains standard caller attribution. The
reason-aware dismiss response returns the acting person's fresh workspace
directly. Raw attention/display-status events keep their existing
shared-state semantics, and pending agent question/request controls stay intact.

### 6.6 Turn/event lifecycle & batching window

**Turn-start signals.** A client treats each event below as the start of an agent turn: an idle
agent reads as running as soon as it sees one, without waiting for a later event. The paragraphs
that follow give the detail. The user-row `agent:message` echo is not listed. For a direct send
or wake delivery the daemon persists it after claiming the turn slot, so the running status edge
comes first. Two held-slot continuations are the exception: the prompt idle-timeout warning turn
(below) and the truncation auto-redrive (the nudge a delegated agent gets after a turn that looks
cut off, [monorepo#2863](https://github.com/intent-hq/monorepo/issues/2863)). Each persists a new
user row with a fresh `turnId` after the previous turn's `agent:stream:end`, without a new running
edge or an `agent:queue:processing`.
For those turns this table guarantees nothing before the first `agent:stream:activity`. The
machine-readable list, with one replayable example per row, is
[`fixtures/turn-start/turn-start-events.json`](./fixtures/turn-start/turn-start-events.json).
`make check-turn-start-contract` (part of `make consumer-checks`) keeps this table, that file and
[`event-types.json`](./event-types.json) in step; a `path: value` code span in the Condition cell
is the entry's payload condition. Components keep a copy through the shared fixture-copy tool
(see [Copied fixtures](./README.md#copied-fixtures)) and replay every entry. A new turn-start
signal goes into this table, the fixture and `REQUIRED_TYPES` in `scripts/turn-start-contract.mjs`,
docs first.

| Turn-start event | Condition | Turn | Fixture id |
|---|---|---|---|
| `agent:stream:start` | `data.reason: "harness-wake"`; opens the assistant message `data.messageId` | `agent-initiated` | `harness-wake-start` |
| `agent:status-changed` | Only the running edge: `data.status: "active"`, `data.isActive: true`; sent when a turn claims the slot | `any` | `running-status-edge` |
| `agent:stream:activity` | Any ping of a live turn (§7); the first one opens the turn when nothing earlier did | `any` | `first-activity-ping` |
| `agent:queue:processing` | Always; the queue-drain start, which can arrive with no running status edge before it | `prompt` | `queue-drain-start` |

**Prompt (user-initiated) turns.** A turn opened by a daemon-dispatched `session/prompt`
(`agent.sendMessage`, queue drain, wake delivery) emits **no** `agent:stream:start` — that event
is reserved for agent-initiated (harness-wake) turns below. For a direct send or wake delivery
the client infers turn start from the user-row `agent:message` echo (`role: "user"` — the
per-persist transcript event, §6.5; the `agent:message:sent` / `agent:user-message:sent`
constants are reserved-but-unused) and the first `agent:stream:activity` — wake deliveries share
only this start-signal inference; they carry no `turnId` (see the turn-correlation paragraph
below). **Queue-drained turns are
the one exception**: the drain loop additionally emits `agent:queue:processing` (§6.5) as an
explicit drain-start signal — see the turn-correlation paragraph below for why the echo alone is
not sufficient there. The turn streams `chat:stream:delta` (content, internal — §7) + the
throttled `agent:stream:activity` signal / `agent:tool:call` under the
assistant `messageId` minted at turn start, persists the assistant transcript row, emits exactly
one terminal `agent:stream:end`, then `agent:idle` (subject to the existing ready-to-send
suppression).

**Prompt idle timeout — warn-and-continue** *(new in intentd —
[intent-hq/intentd#741](https://github.com/intent-hq/intentd/pull/741))*. A prompt turn that
goes the **whole idle window silent** — no ACP `session/update` traffic for **30 minutes** by
default, overridable via `INTENTD_PROMPT_IDLE_TIMEOUT_MS` (integer ms; actively-streaming turns
reset the timer on every update and never time out) — is **not** treated as a turn failure. The
daemon cancel-and-settles the hung `session/prompt` (`session/cancel`; the child process is kept
alive, interrupt keep-alive semantics — only when the transport is already dead is the child
alone torn down, and the follow-up turn respawns it), flushes the partial assistant transcript
(if any) as an ordinary assistant row, and closes the turn with the **normal** terminal
`agent:stream:end` — `messageId` present iff a partial row was persisted (a fully silent turn
persists nothing, so its `stream:end` carries no `messageId`), `turnId` naming the timed-out
turn, no `stopReason`. **No `agent:failed`, no `agent:idle`, no terminal-failure requeue, and no
completion-watch / delegation / parent wake fires** — the busy slot stays held. The worker then
persists a **user-visible user-role warning row** — `[SYSTEM WARNING] Your turn exceeded the
inactivity timeout (<window>s of silence) and was interrupted. Assess where you left off and
continue the work.`, rendering the **actual configured window** — with the standard user-row
`agent:message` echo and a **fresh `turnId`**, and immediately dispatches it as a new
`session/prompt` turn on the same held slot; the redrive bypasses the queue drain, so **queued
messages cannot jump ahead of the warning turn**. **Consecutive-timeout cap:** at most **3**
back-to-back silent-timeout warning redrives; the 4th consecutive silent timeout takes the
terminal path — the worker emits `agent:failed` (`{ agentId, error, turnId? }`; the timed-out
turn's normal `agent:stream:end` already fired) and the standard terminal-failure handling parks
the session in `error` and requeues the message for `agent.retry`. The streak resets to zero on
any completed turn, and a timed-out turn that streamed output before going silent counts as
intervening activity — the streak **restarts at 1** rather than accumulating (so a turn
producing some output before every timeout is never capped; tracked in
[monorepo#1107](https://github.com/intent-hq/monorepo/issues/1107)).

**Turn correlation (`turnId`)** *(new in intentd —
[monorepo#1022](https://github.com/intent-hq/monorepo/issues/1022) /
[intentd#699](https://github.com/intent-hq/intentd/pull/699))*. Every user-initiated turn carries
a daemon-minted stable correlation id, returned by the originating RPC (`agent.sendMessage` /
`agent.queueMessage` / `agent.sendQueuedMessageNow` — and `agent.retry` when `redriven: true`,
§5.5) and stamped onto the turn's wire surfaces: the user-row `agent:message` echo, the
`agent:queue:processing` drain-start signal, `agent:failed`, and the terminal `agent:stream:end`
(§6.5/§7). The `agent:stream:end` stamping covers the turn-worker terminal (complete and error
arms alike) and the not-surfaced-by-streaming terminal-failure path — but NOT the user-interrupt
flush (§7.2), which is a manager-side emit outside the turn worker and deliberately carries no
`turnId` (nor the harness-wake finalize, per the no-retry-record rule at the end of this
paragraph); see the §7 `agent:stream:end` entry for the per-emit-site payloads. The id is
**stable across terminal-failure requeues** — the requeued queue entry gets
a new entry `id` but keeps the failed turn's original `turnId` — and **survives daemon restarts**
(persisted on the `agent_queue` row; legacy pre-#1022 rows rehydrate with `turnId = id`), so a
failure and its `agent.retry` redrive correlate with the id the client keyed at send time. For a
queue-drained turn, `agent:queue:processing` is the explicit turn-start signal keyed by `turnId`
— it covers `persisted: true` redrives that skip the duplicate user-row `agent:message` echo,
which is why the echo alone is not a sufficient start signal. For a **batch-flushed** turn
(§5.5 "Queued-message flush") the combined turn's id is the HEAD entry's `turnId`: the single
`agent:queue:processing` and every flushed row's `agent:message` echo carry that same id, so
all N rows correlate with the one turn lifecycle. All `turnId` fields are additive
and omitted when absent (never `null`); agent-initiated (harness-wake) turns and wake deliveries
carry none (no user retry record exists for them).

**Agent-initiated (harness-wake) turns** *(new in intentd —
[intent-hq/monorepo#855](https://github.com/intent-hq/monorepo/issues/855))*. A provider harness
can self-wake the agent — e.g. a harness background worker finishing (the wake trigger observed
in [intent-hq/monorepo#851](https://github.com/intent-hq/monorepo/issues/851)) — and stream a
full turn of ACP `session/update`s with **no** daemon `session/prompt` in flight. The daemon
recognizes the out-of-turn burst as an **implicit agent-initiated turn** instead of letting it
buffer and flush into the next user turn:

- **Trigger.** A per-agent idle-notification listener consumes the notification channel whenever
  no prompt turn holds it (it stays disengaged during prompt turns and during the `session/load`
  resume-replay drain — replay bursts are still discarded, no change there). On the first
  out-of-turn `session/update` that **materializes transcript content** — a text chunk, or a
  tool call with a derivable non-empty `toolName` — it claims the per-agent single-flight turn
  slot and mints an assistant `messageId`. Status-only / unmappable notifications and name-less
  tool-call first-sights are consumed and dropped **without** opening a turn, so a status-only
  wake burst never produces an `agent:stream:start` (avoiding a phantom
  `stream:start`/`stream:end` pair that would pin the busy slot for the settle window).
- **Start signal.** The turn opens with `agent:stream:start`
  `{ agentId, messageId, reason: "harness-wake" }` — emitted **only** for agent-initiated turns
  (§7); prompt turns are unchanged.
- **Streaming.** The same event family as a prompt turn follows: `chat:stream:delta` +
  throttled `agent:stream:activity` / `agent:tool:call` under that `messageId`, with the
  live-turn slot open so a mid-turn `chat.subscribe` (§7.1) synthesizes structured blocks
  normally.
- **Finalization (quiescence).** A wake turn has no `session/prompt` future to resolve, so it
  finalizes on quiescence — a fixed settle window (~2 s) with no further notifications — or
  immediately when a prompt turn needs the receiver (finalize-then-handoff, never interleave).
  Finalization persists the assistant transcript row (skipped when the burst produced no
  transcript blocks — status-only updates), emits exactly one terminal `agent:stream:end`
  (carrying `messageId` **iff** the row was persisted; a no-content wake turn's `stream:end` is
  `{ agentId }` only, and the `messageId` announced by `agent:stream:start` then never appears
  in `agent.getConversation` — clients discard the empty in-flight turn on such a
  `stream:end`), then `agent:idle` with the existing
  suppression rules.
- **Empty-response recovery** *(new in intentd —
  [intent-hq/monorepo#3262](https://github.com/intent-hq/monorepo/issues/3262))*. A wake turn
  that **opened** (materializing content claimed the slot) but finalized with **no meaningful
  content** — every text/thinking block whitespace-only, no tool calls (the post-interrupt
  incident signature: a bare `"\n"`) — is classified as an **empty wake response**, a failed
  recovery rather than a successful completion. Before the wake `agent:idle` the daemon
  recovers: a **delegated agent in an active task** gets a system-origin recovery nudge
  enqueued (queue metadata `{ "type": "empty_wake_redrive" }`; it drains as a normal prompt
  turn, whose ready-to-send entry suppresses the wake idle per the existing rule), bounded by
  the shared consecutive-redrive streak; a **root/user-facing or taskless agent** — or a
  delegated one whose streak cap is spent — instead gets a **system-initiated** `"blocker"`
  attention request through the standard §5.5 attention surfaces (`agent:attention-requested`,
  paired `agent:updated`, persisted session `attentionRequest*` fields), so the workspace
  surfaces the stall instead of idling silently (per the §5.1 `displayStatus` derivation, a
  top-level pending blocker maps to `blocked`). When recovery does not redrive, the wake
  `agent:idle` carries `emptyWakeResponse: true` (additive optional field, presence-detected
  per the §5 convention: **omitted otherwise**, absent ≠ present-false — older daemons never
  send it) so subscribers can tell a no-op recovery wake from a healthy one. Recovery is
  skipped when a ready-to-send queue entry already exists (the imminent drain is the recovery)
  or an attention request is already pending (never stacked). Status-only bursts are
  unaffected — they never open a turn, so they cannot classify as empty.
- **Racing user sends.** A user send arriving while a wake turn is active takes the existing
  busy-agent queue path (`agent.sendMessage` → `queued: true`, §5.5) and streams only after the
  wake turn's `agent:stream:end` — never interleaved. `priority: "interrupt"` / `agent.stop`
  tears the implicit turn down like any in-flight turn, flushing the partial row per §7.2.

**Batching window.** `events.subscribe` accepts a `batchWindow` hint on the deprecated `agent.*`/`event.*` aliases; the canonical bridge delivers each accepted event **individually** as it is accepted (no server-side coalescing on the WS bridge). Clients that need coalescing should debounce on their side, keyed by `event.type` + the relevant id in `data`.

### 6.7 Event-design rule: self-sufficient payloads *(new in intentd)*

New event types SHOULD carry a **self-sufficient payload** — the changed entity or field — so a
thin client can update its local state **directly from the event, with no follow-up fetch**. The
intentd status events follow this rule:

- `workspace:activity-changed` → `{ workspaceId, activity }` (derived green-dot state)
- `workspace:attention-changed` → `{ workspaceId, attention }` (dismissible blue-dot state)
- `workspace:waiting-changed` → `{ workspaceId, waiting }` (orthogonal wait flag, v6.17 — §5.1)
- `workspace:scriptsRunning-changed` → `{ workspaceId, scriptsRunning }` (orthogonal command-script flag, within 15.2 — §5.1)
- `workspace:backgroundTasksRunning-changed` → `{ workspaceId, backgroundTasksRunning }` (orthogonal background-task flag, within 15.2 — §5.1)

Each is emitted **only on change** and carries the new value, so the FE re-renders the
green/blue dot immediately without a `workspace.get` round-trip. The existing WS event stream
(`agent:*`, `task:*`, `pr:*`, `note:*`, …) is **unchanged** and remains the UI's primary feed;
this rule is guidance for new event types, not a change to existing ones. (Incremental token
streams like `chat:stream:delta` stay UI sugar — §10.1 — the rule applies to state-change
events, not partial deltas.)

### 6.8 Cross-cutting principle: autonomous backend work surfaces via events, not RPC *(new in intentd)*

Work the backend performs **on its own** — as agents and pipelines run — is **not** exposed as a
client RPC. It runs internally and reaches the thin client through **events** (and as fields on
read responses), following the self-sufficient-payload rule (§6.7). Concretely, these have **no
wire method**:

- **Agent-attribution tracking** (`file-tracking.trackChange`) — recorded as agents edit files;
  surfaced via `changes:tracked` and the `file-tracking.*` reads (§5.19).
- **Diff computation/versioning** (`diffs.*`) — computed/stored internally; diff bodies reach the
  client only through `file-tracking.*` reads and change events (§5.18 schemas note).
- **Metrics aggregation** (`metrics.calculate`, the `update*` writers, agent-active tracking) —
  computed as work happens; surfaced via `changes:metrics-changed` and the metrics **reads**
  (§5.20).
- **Secondary git root registration** (v6.15) — agent-registered working state, authored via the
  MCP-only `ws.git.registerRoot` / `ws.git.unregisterRoot` bindings (with `ws.git.listRoots` as
  the agent-side read; §5.6) plus the daemon's own submodule auto-detect/auto-prune sweep;
  surfaced to clients via `gitRoot:*` events (§6.5) and the `gitRoot.list` read.

Clients **read** current state and **subscribe** to changes; they never invoke the internal
writers. This keeps the FE thin: it reflects backend-owned state rather than driving it.

#### Planned review-monitor identity extension

The [planned qualified monitoring contract](methods/pr.md#planned-qualified-review-monitoring-not-yet-advertised)
adds optional `resource` and `monitorAvailability` to the existing `prMonitor:*`
payloads and `pr_monitor_wake` metadata. It is not yet advertised or emitted by
this declaration wave. Keep the same event names, `prNumber`, ownership and
terminal semantics. Availability transitions refetch the existing list through
`prMonitor:changed`, with the current net `changes` (possibly empty); unchanged
polls emit nothing. Snapshots and private host/account binding receipts do not ride
these events. Every private delivery, including queued/persisted replay, requires
fresh admission under the original host/caller/account. See the linked contract
for unknown values, old-client compatibility and the construction/retirement owners.

### 6.9 Snapshot+delta subscription channels *(new in intentd)*

The `events.subscribe` firehose (§6.1) carries every bus event; a thin client that needs **structured live state for a specific entity family** subscribes to a typed channel instead. Each channel is intercepted on the transport fast-path **before** the JSON-RPC dispatcher (alongside `events.subscribe` and `system.*`), returns a `{ subscriptionId }` ack, then pushes a seq-0 **snapshot** followed by ordered **deltas** as `subscription.push` notifications (§3.3). The firehose stays unchanged and **coexists** with these channels.

| Method | Channel | Scope | Snapshot shape (seq 0) | Notes |
| --- | --- | --- | --- | --- |
| `note.subscribe` / `note.unsubscribe` | note | per-workspace (`workspaceId` req — `-32602` if missing/empty) | array of `Note` entities (oldest-first, `(createdAt, id)`) | `note:created`/`updated`/`deleted` → `added`/`updated`/`removedIds` via a re-read of the entity. **Projection (`projection?: "slim" \| "full"`, v8.2 — [intent-hq/intentd#1526](https://github.com/intent-hq/intentd/pull/1526), monorepo#3586):** the note-channel counterpart of `note.list`'s v8.1 param (§5.2), fixed at subscribe time for the subscription's lifetime. Absent / `null` / `"full"` keep the rows byte-identical to before (**full stays the default**, matching `note.list`); `"slim"` serves the same bounded slim rows as `note.list` (`content` omitted, replaced by `contentPreview` + `contentLength` — see the §5.2 row for the exact shape) on the seq-0 snapshot AND every `added`/`updated` delta, so snapshot and deltas agree and no note-channel frame class escapes the bound (`removedIds` carry only ids); any other value is `-32602` (`projection must be "slim" or "full"`), rejected at subscribe time before any ack or snapshot. Pre-8.2 daemons ignore the unknown param and serve full rows — gate on `protocolVersion` ≥ 8.2 (or detect `contentPreview` on snapshot rows). **Truncated content (`maxContentBytes?: int`, gated by `noteTruncatedRead: 1`):** fixed at subscribe time; snapshot and `added`/`updated` rows follow the `note.get` cut rule and markers (§5.2 "Truncated note reads"). **Paged snapshot (`limit?: int`, `boundedReads: 1`):** the seq-0 snapshot is always the first `note.list` page in the subscription's `projection` (default 200, maximum 500 notes) — see "Paged snapshots" below. |
| `task.subscribe` / `task.unsubscribe` | task | per-workspace (`workspaceId` req) | array of task-note entities — wire `Note` shape stamped with the additive `specLinked` flag, NOT the §5.4 `WorkspaceTask` projection. **Paged snapshot (`boundedReads: 1`):** the first page (200 task notes) — see "Paged snapshots" below | tails `task:status-changed`/`task:ready-tasks-changed`. Details below the table. |
| `workspace.subscribe` / `workspace.unsubscribe` | workspace | global (no `workspaceId`) — the only global channel | array of **lite** `Workspace` projections visible to the connection (see notes), **including archived workspaces** (clients filter by `status` if needed; archived workspaces remain listed) but **excluding retired workspaces** unless the subscribe params carry `includeRetired: true` (protocol 15.2) | tails `workspace:created`/`updated`/`deleted`/`activity-changed`/`attention-changed`/`displayStatus-changed`/`waiting-changed` *(v6.17)*/`scriptsRunning-changed`/`backgroundTasksRunning-changed` *(within 15.2)*. Details below the table. |
| `comment.subscribe` / `comment.unsubscribe` | comment | per-note (`workspaceId` + `noteId` req — `-32602` if either is missing/empty) | thread summaries with full `comments: CommentWire[]` for the selected note (§5.3) | Existing comment-event re-reads retain each comment's optional `authorPrincipalId` / `authorIdentity` and the summary's corresponding `latestCommentAuthorPrincipalId` / `latestCommentAuthorIdentity`, in both snapshots and full-row deltas. `comment:added` re-reads the affected thread into `updated`. `comment:deleted` re-reads by the retained `threadId`: a surviving thread is a complete `updated` row; an empty thread emits `removedIds: [threadId]`. Events are isolated by workspace and note, and re-reads use the subscriber's visibility. Reducing these deltas must equal a fresh `comment.list` with `includeComments: true`; absence of attribution stays unknown. **Paged snapshot (`limit?: int`, `boundedReads: 1`):** the seq-0 snapshot is always the first `comment.list` page with comments (default 100, maximum 500 threads) — see "Paged snapshots" below. |
| `agent.subscribe` / `events.unsubscribe` (collection) | agent | per-workspace (`workspaceId` req) | array of `AgentLite` entities | **Disambiguated by params** from the deprecated service-alias `agent.subscribe` of §5.5: an `eventTypes`-bearing frame falls through to the router (alias); a bare `{ workspaceId }` frame routes to this collection channel. Details below the table. |
| `chat.subscribe` / `chat.unsubscribe` | chat | per-agent (`agentId` req — `-32602` if missing/empty), optional routing-only `workspaceId`; `limit` optional (prepared additive contract, §7.1; integer 1–200 in raw mode or 1–100 in condensed mode, absent/`null` = 20, invalid type or range = `-32602`); `sinceMessageId` optional (resume, §7.1); `timeline` (`"raw"` \| `"condensed"`, prepared, `condensedTimeline: 1`) and `sinceSeq` optional (§7.1); `historyDelivery` optional (prepared progressive history, §7.1; absent/`null`/`"snapshot"` = atomic, `"progressive"` = newest-first message pushes with explicit completion); `deltaEncoding` optional (opt-in incremental fragments, within v7.0 — §7.1; absent/`null`/`"full"` = the default full-text mode, `"incremental"` = live text/thinking chunk deltas carry only the new `textDelta` fragment, anything else `-32602`) | atomic mode: newest `agent.getConversation` page bounded by the subscription's `limit` (default 20; includes any synthetic live row; existing 480,000-byte slim page budget and continuation cursors preserved), retained for initial, resume, invalidation and lag-recovery snapshots — or, on a successful resume, only the messages after `sinceMessageId` (`resumed: true`) — plus a synthetic in-flight assistant message when one is streaming; an incremental subscription's snapshots (seq-0 and lag recovery) additionally carry the `deltaEncoding: "incremental"` echo (full mode stamps nothing) | The structured alternative to the `agent:stream:*` firehose (§7.1). Details below the table. |
| `note.presence.subscribe` / `note.presence.unsubscribe` | note presence | per-note (`workspaceId` + `noteId` req; `replaceGroup?`); Member+ on `workspaceId` — a non-member gets `-32602 { code: "not-found" }` and **no** subscription | `{ viewers: NoteViewer[] }` — the note's current viewers (§5.47), sorted by `principalId`, the subscriber included | The subscription **is** the "I am viewing" signal: subscribing holds a viewer lease for the connection (join before ack, so the caller's own `joined` may over-deliver as a delta after the snapshot); the lease is released — and `left` published when it was the principal's last — on unsubscribe, `replaceGroup` replacement, connection close / heartbeat reap, or membership removal. Tails `note:presence` (§6.5), which is **channel-only** (never on the firehose). Deltas are **payload-only** `{ kind: "joined" \| "updated" \| "left", viewer: NoteViewer }`, **not** the `added` / `updated` / `removedIds` shape below — presence is never persisted, so there is nothing to re-read; `updated` is coalesced to ≤1 per 100 ms per (principal, note) with a trailing flush ([intent-hq/intentd#1887](https://github.com/intent-hq/intentd/pull/1887)). |
| `presence.focus.subscribe` / `presence.focus.unsubscribe` | person focus | source `workspaceId` + stable `principalId` (req), `replaceGroup?`; both caller and person must be effective source members | `{ workspaceId, principalId, target }` (§5.47), only authorized destinations | Every push is a replacement `kind: "snapshot"`; seq 0 then increasing. Null clears offline/hidden focus; terminal `closed: true` clears and ends on source/person revocation, read failure or unexpected forwarder exit. Connection-owned; no raw cross-workspace event payloads. |

**`task.subscribe` / `task.unsubscribe` details.**

Snapshot rows and delta `added`/`updated` rows carry the additive `specLinked` flag with the same semantics as `task.list` (§5.4) — `true` iff the task id appears in the spec note body's `intent://local/task/{id}` links — so a live task update no longer drops the flag until the next `task.list` refetch; degrades to `false` when the spec note is unreadable (matching `task.list`; a transient spec-read failure on the per-task stamping path likewise degrades rather than dropping the delta, while a read failure on the spec-event path below drops that delta and keeps the tracked set, reconverging on the next spec read).
Spec-body edits refresh flipped flags *(within 6.17; [intent-hq/intentd#1224](https://github.com/intent-hq/intentd/pull/1224), fixes [monorepo#2407](https://github.com/intent-hq/monorepo/issues/2407))*: the forwarder tracks the spec's `intent://local/task/{id}` link set for the life of the subscription, and a spec `note:updated` / `note:deleted` diffs the current link set against the tracked one and emits `updated` rows (fresh row + current `specLinked`) for exactly the tasks whose linkage flipped — the spec's own `note:updated` no longer maps to the junk `removedIds: ["spec"]`, a spec edit that leaves the link set unchanged emits no delta (unrelated tasks are never re-emitted on spec keystrokes), a flipped link to a nonexistent task note flips silently (no row to refresh, but the tracked set still advances), and spec **deletion** re-emits every previously linked task with `specLinked: false`.
Per-task events stamp only their own note id into the tracked set, so a task event whose fresh spec read races ahead of the spec's own `note:updated` cannot swallow another task's flip.
Cost contract: the flag is derived from ONE spec-note read per snapshot / per delta batch (O(rows) overall), and a spec event costs one `list_notes` read that yields both the new link set and the rows to re-emit (O(rows), same as the snapshot — no per-task scans).

#### Paged snapshots

**Behaviour change ([bounded reads](./methods/client-hello.md)).** The `workspace`, `agent`,
`note`, `comment` and `task` collection snapshots serve the **first page** of the channel's list read
rather than every row, for every subscriber, and the snapshot push carries `params.nextToken`
beside `params.snapshot`: `null` when the snapshot is the whole collection, else the token for
the remaining rows. The client fetches them with the list read, in that read's order
(`(createdAt, id)` unless noted):

- `workspace`: `workspace.list { includeArchived: true, includeRetired?, nextToken }` (same
  `includeRetired` as the subscribe; [Paged workspace lists](./methods/workspace.md#paged-workspace-lists)).
  Continuation rows are the enriched `workspace.list` rows, a superset of the lite snapshot rows.
  A non-administrator subscriber's snapshot is paged the same way. Its pages hold only the
  workspaces it belongs to (a page can hold fewer rows than the limit, or none, while
  `nextToken` is still a string), and its `workspace:deleted` tombstones still cover
  workspaces it loads from later pages.
- `agent`: `agent.list { workspaceId, nextToken }` ([Paged agent lists and queues](./methods/agents.md#paged-agent-lists-and-queues)).
- `note`: `note.list { workspaceId, projection, limit?, nextToken }`, with the subscription's
  `projection`.
- `comment`: `comment.list { workspaceId, noteId, includeComments: true, limit?, nextToken }`,
  latest activity first and walked in rounds, so a thread can appear again after a reply.
- `task`: `task.list { workspaceId, nextToken }` (the paged form; see
  [Bounded note and comment reads](./methods/notes-tasks.md#bounded-note-and-comment-reads)).
  The snapshot holds full task-note rows stamped with `specLinked`; continuation rows
  are the `task.list` `WorkspaceTask` projection (§5.4) of the remaining tasks plus
  `workspaceId`, not notes. Both are in `(createdAt, id)` order. Read a task's note with `note.get` when
  the full row is needed.
- `note` and `comment` accept `limit?: int` on the subscribe to size the first page (default
  and maximum as the list read; see
  [Bounded note and comment reads](./methods/notes-tasks.md#bounded-note-and-comment-reads)).
  A `limit` that is not a positive integer is `-32602` (`limit must be a positive integer`)
  before the ack.

Page sizes and the byte budget are those of the list reads (100 rows for `workspace` /
`agent`, 200 notes, 100 threads, 200 tasks; 480,000 bytes). Deltas
are not paged and keep arriving for every row, including rows on pages the client has not
fetched yet; clients apply them as upserts. Older clients that ignore `nextToken` see only the
first page until a delta adds a row.

**`workspace.subscribe` / `workspace.unsubscribe` details.**

- Snapshot and deltas are consistent on archived inclusion: deltas upsert archived workspaces as `updated`, and the seq-0 snapshot carries them too (matching the legacy `workspace.list { includeArchived: true }` fetch).
- **Retired opt-in (protocol 15.2; §5.1 [Retired workspaces](./methods/workspace.md#retired-workspaces)):** `includeRetired?: boolean` (default `false`) is fixed at subscribe time.
  Without it, the seq-0 snapshot omits `status: "Retired"` rows, a retire transition is pushed as `removedIds: [workspaceId]`, every later event for that workspace is dropped, and a revive is pushed as `added`.
  With it, retired rows appear in the snapshot and their deltas arrive as `updated` like archived rows.
- **Lite seq-0 snapshot (intentd#743):** snapshot rows are store rows + live `activity` + the cheap status aggregates — with `pullRequests` as the merged pool (workspace + git-root + monitor PRs, deduped by URL — §5.1 PR-field ownership, same merge as `workspace.list`) — each row carries `taskStats` (store-level counting query, no note-body hydration), `displayStatus` (same derivation as the enriched path; authoritative when present — clients must not re-derive, §5.1), `waiting` when `true` (v6.17; same presence-detected derivation as the enriched path, §5.1), `scriptsRunning` and `backgroundTasksRunning` when `true` (within 15.2; same in-memory derivations, §5.1), while the heavy `agentSummary` and `diffSummary` are **always omitted** (a stats-read failure degrades that row to absent `taskStats` + `displayStatus`, same as the enriched path) — and `tokenUsage` is likewise always omitted (served exclusively via `workspace.getTokenUsage` + `workspace:tokenUsage-changed`, §5.23).
  The omitted aggregates arrive via the enriched follow-ups: each delta upserts the `workspace.get` re-read **slimmed to the `workspace.list` row shape** (`Workspace::slim_for_list`, the same final pass as `workspace.list` and this channel's seq-0 rows — `agentSummary` present on active rows, capped at 50 entries with true `count`, and dropped on archived ones;
  `diffSummary` stays omitted everywhere, §5.1;
  the detail-only `setupScript` / `contextLinks` / `diskUsage` and per-PR `headSha` / `author` absent, along with `tokenUsage`;
  `pullRequests` capped at `WORKSPACE_LIST_PR_CAP` entries with `pullRequestsTotal` when truncated — so a delta row satisfies the `WORKSPACE_LIST_ROW_KEYS` / `WORKSPACE_LIST_PR_KEYS` allowlist like a list row), and clients can call `workspace.get` directly for detail fields (`setupScript`, `contextLinks`, per-PR `headSha` / `author`) or `workspace.listPullRequests` for the full merged PR pool — a delta row's `pullRequests` is the same **merged** pool as the seq-0 row (workspace + git-root + monitor PRs, deduped by URL — §5.1 PR-field ownership;
  `workspace.get` serves the same merged pool capped at `WORKSPACE_LIST_PR_CAP` (5) entries with `pullRequestsTotal` when truncated), so a delta upsert replaces a seq-0 row like-for-like and `workspace.listPullRequests` is the paged recovery surface for the full pool.
  This keeps seq-0 at tens of KB instead of multi-MB (an enriched ~80-workspace snapshot was ~4.5 MiB and HOL'd the connection writer).
- **Membership scoping (multiplayer, §5.48):** for a non-administrator connection the seq-0 array holds only the workspaces the bound principal is a member of (each lite row still carries `myRole`, `memberCount`, `openInviteCount`), later `added` rows appear on join, and a membership loss (`workspace:updated` with the subscriber's own `removedPrincipalId`) is mapped to `removedIds` — the same shape as a deletion, since the workspace is `not-found` to that caller from then on.
  Administrators see every workspace as before.

**`agent.subscribe` / `events.unsubscribe` (collection) details.**

- The legacy bare `agent.unsubscribe` without `workspaceId` also removes a collection subscription; prepared workspace cleanup uses `events.unsubscribe { subscriptionId, workspaceId }` (§6.2).
- **Projection carve-outs on the §5.5 rows ([monorepo#2932](https://github.com/intent-hq/monorepo/issues/2932)):** both the seq-0 snapshot rows (`agent.list` reads) and the deltas (`agent.get` re-reads; `agent:created` → `added`, `agent:deleted` → `removedIds`, every other lifecycle/status event → `updated`) omit `metadata.initialMessage` and session-level `imageBlocks` — both carve-outs are symmetric across the whole `AgentLite` projection (`imageBlocks` since v6.17; `initialMessage` since [intent-hq/intentd#1542](https://github.com/intent-hq/intentd/pull/1542), which removed the former snapshot/delta asymmetry where `agent.get`-fed deltas still carried it), so the snapshot+delta invariant below holds without a detail-field exception; both values live on `agent.getSession` only.
- **Deltas carry the list projection ([intent-hq/intent#5383](https://github.com/intent-hq/intent/issues/5383)):** although `added` / `updated` deltas re-read the entity through `agent.get`, the row is projected onto the `agent.list` shape before push — the intentd#1422 **list-row preview cap** (§5.5;
  `lastAgentResponse` / `lastUserMessage` / `digest` / `lastToolUse` / `metadata.completionReport` / `metadata.attentionRequestReason` bounded to the 400-byte list budget, `name` / `model` at their caps) AND the intent#5383 **detail-only strip** (`harnessFeatures`, `effortLevels`, `contextReferences`, `fileBlocks`, `stats`, `leaseId`, `metadata.pendingProposals`, `metadata.proposalResolutions` absent; a remote agent's `nodeId` / `nodeName` / `placement` / `effectiveIsolation` / `placementError` are kept, so its `pending` → `isolated` change arrives as an `updated` delta — §5.5) — so snapshot rows and delta rows are the same shape: every pushed row satisfies the `AGENT_LIST_ROW_KEYS` / `AGENT_LIST_ROW_METADATA_KEYS` allowlist and the `AGENT_LIST_ROW_BUDGET_BYTES` row budget, a reduced state never carries longer previews or detail fields than a fresh `agent.list` read would, and the detail-only fields reach a client only via a direct `agent.get` / `agent.getSession`.

**`chat.subscribe` / `chat.unsubscribe` details.**

Opt-in progressive delivery starts with the newest row and `initialHistory` progress, then ordered `kind: "history"` pushes until completion; atomic resume/recovery remains supported.
Clients suppress extra history reads until initial completion.
Under writer backpressure, buffered same-block chunk deltas conflate losslessly: latest-entity-wins in full mode, **concat-merge** in incremental mode (fragments append in arrival order onto one pending entity's `textDelta`, capped at 256 KiB — an over-cap merge seals the pending entity and the newer fragment starts a fresh one; tool calls, terminal reconciles, and message-row deltas are barriers) — §7.1.

**Worker observations.** `agent.workers.subscribe` takes required
`workspaceId` and `agentId`, then sends seq-0 and increasing-seq complete
`WorkerSnapshot` replacements using `kind: "snapshot"`. It does not use entity
deltas; teardown is `events.unsubscribe`. Observation times survive every snapshot;
see [§5.5b](./methods/agent-workers.md) for bounds, fallback and ordering.

**Frame shapes.** Every push is a JSON-RPC notification with method `subscription.push`:

```json
// seq-0 snapshot
{ "jsonrpc":"2.0","method":"subscription.push","params":{
  "subscriptionId":"sub-1","kind":"snapshot","seq":0,
  "snapshot":[ /* entities */ ] } }

// delta (seq 1, 2, …)
{ "jsonrpc":"2.0","method":"subscription.push","params":{
  "subscriptionId":"sub-1","kind":"delta","seq":1,
  "delta":{ "added":[…], "updated":[…], "removedIds":[…] } } }
```

The prepared opt-in chat history mode (§7.1) additionally emits `kind: "history"`
with a `history` payload, sharing this same per-subscription sequence. These are
complete historical message rows and a terminal completion frame, not live block
deltas. They are emitted only to clients that requested progressive history and
received its snapshot echo. Other channels and atomic chat delivery are unchanged.

The prepared opt-in condensed timeline mode (§7.1, gated by `condensedTimeline: 1`)
additionally emits `kind: "timeline_delta"` with a `timelineDelta` payload
(`{ replaceFromSeq, items, totalMessages, turnInFlight }`), sharing this same
per-subscription sequence. It is emitted only to clients that requested
`timeline: "condensed"` and received its snapshot echo; raw subscriptions are unchanged.

`added`/`updated`/`removedIds` are each present only when non-empty; the **invariant** is that the seq-0 snapshot reduced with every delta (honoring `removedIds`) equals a fresh full read of the channel. Connection-channel teardown returns `{ success }` (`false` if the id is unknown for this connection). Subscriptions are **per-connection** and are dropped on disconnect.

The prepared workspace teardown params for `note.unsubscribe`, `task.unsubscribe`,
`comment.unsubscribe`, `chat.unsubscribe` and `note.presence.unsubscribe` are
`{ subscriptionId, workspaceId? }`. `chat.subscribe` adds optional `workspaceId`
alongside its required `agentId`. Direct calls may omit these new fields; future
forwarded calls retain the workspace from subscription creation. Agent collection
cleanup uses `events.unsubscribe`, as in §6.2. Global `workspace.unsubscribe` and
the bare direct-only collection `agent.unsubscribe` alias keep `{ subscriptionId }`.
These additions prepare metadata, not connection relaying or reconnect ownership.

`note` and `task` entities carry an explicit `rev` (the optimistic-concurrency version, §4); `workspace`, `comment`, `agent`, and `chat` entities deliberately do **not** carry `rev`.

### Permission event audience

`agent:permission:request` and `agent:permission:resolved` are visible to callers
who can manage the prompting workspace, including guests with retained explicit
workspace ownership. Ordinary collaborators and unrelated guests receive neither
prompt contents nor resolution outcomes. Live delivery rechecks current authority
for each permission event; durable event queries (including pagination), activity
summaries and aggregate search apply the same workspace boundary. Guest access to
other management events is unchanged. See [§8](./08-permission-flow.md) for snapshot
recovery after establishing a subscription and for demotion/revocation behavior.

### Planned qualified monitor recipient boundary

The planned `resource` / `monitorAvailability` additions are eligible only when both
host and destination support qualified monitoring. A host capability does not opt an
old desktop or old agent into the extension. The [recipient/output policy](methods/pr.md#planned-qualified-review-monitoring-not-yet-advertised)
applies to the whole lifecycle event, idle/AgentLite/diagnostics waiting entry, queued
wake/transfer notice and persisted/history replay envelope. Preserve ordinary legacy
GitHub events unchanged; omit qualified events/wait entries for unsupported recipients,
and retain internal waiting/ownership and undelivered wake state. Never strip target
identity or convert null facts for legacy delivery. Recheck destination support and
original authority on replay; no snapshot/private receipt travels in event DTOs.

Unsubscribe, subscription replacement, and document/connection retirement must
retire the original subscription and join any admitted output write before reporting
completion. Already queued private envelopes must fail their next final-write check;
requesting asynchronous forwarder cancellation alone is insufficient. Retirement
must not revoke an independent sibling subscription or document. Ordinary event
subscriptions retain their existing behavior.

This declaration does not activate producers, subscription filters or capabilities.

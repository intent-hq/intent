> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.50 Nodes and hub checkpoints.

### 5.50 Phase 1 node execution contract (prepared, not implemented)

This is the target contract for static remote execution **and per-agent CoW
retirement in phase 1**. It does not describe behavior available in the pinned
daemon. The method/event catalogs reserve additions now; existing CoW entries
remain until component removal and automatic pin advancement. Runtime assertions
below are requirements for future component tests, not results of documentation
checks. [Node link](../node-link.md) specifies the private transport;
[checkpoints](../node-checkpoints.md) specifies durable source/session state.

#### Discovery and compatibility

`client.hello.server.capabilities` adds `agentNodes: 1` when the complete static
node, hub, placement and recovery contract is implemented. `localNodeIsolation: 1`
additionally requires the in-process local node and isolated-checkout parity.
Missing, malformed or unknown values do not enable these features. The flags
grant no authority. Additive implementation allocates the next available minor
protocol version against main; this document does not reserve the abandoned
microVM proposal's 10.10 number. CoW API removal requires a separate major bump
and advertises `agentIsolation: 2` only when retirement is complete. That value
does not depend on the node flags: retirement does not wait for the local node.
No version/flag is advertised by this docs change.

Clients gate existing complete placement and hub controls on those flags.
The [widened platform contract](../model-platform-routing.md) additionally requires
`agentPlatformRouting: 1`; its public 11.2 reservation changes no private formats.
The existing client→head
WSS transport, subscription recovery, principal identity and workspace membership
rules remain intact. The FE never connects to the node-link endpoint.

#### Public methods and authority

Identifiers are opaque server-issued strings; timestamps are UTC RFC 3339.
Optional fields are omitted, not null, unless explicitly stated. Unknown fields,
invalid enum values and malformed IDs fail with `-32602` before side effects.

| Method | Params | Result |
| --- | --- | --- |
| node.register | endpoint (req, `wss://host:port/node`), certificateSha256 (req, lowercase 64-hex DER leaf certificate fingerprint), bootstrapToken (req, secret), requestId (req, UUID), name? | `{ node: Node, lease: Lease }`; owner-only; enroll and verify a static node, consume its one-time token and establish its first lease; no agent starts |
| node.list | workspaceId? | `{ nodes: Node[] }`; owner sees inventory; an ordinary workspace manager supplies `workspaceId` and sees safe placement capacity only; guests and agents cannot enumerate nodes |
| node.drain | nodeId (req), draining (req, boolean) | `{ node: Node }`; owner-only, idempotent; prevents new placements without stopping existing agents; `false` restores eligibility if connected |
| node.remove | nodeId (req) | `{ ok: true }`; owner-only; requires a released lease with confirmed stopped processes, or a lost lease fenced as specified below; removes registration/credential, never the user's static-host files; nonexistent ID is a no-op |
| lease.list | nodeId? | `{ leases: Lease[] }`; owner-only, includes terminal leases; never exposes tokens |
| lease.release | leaseId (req), requestId (req, UUID) | `{ lease: Lease }`; owner-only; durably requests stop of all placed agents, revokes dispatch authority and releases reservation; terminal leases return their existing state |
| hub.merge | workspaceId (req), agentId (req), checkpointId (req), requestId (req, UUID) | `{ ok: true, status, commitRange?, canonicalHead?, conflictingPaths?, reason?, overlappingPaths? }`; status is `merged`, `conflict`, or `blocked`; details below |
| hub.discard | workspaceId (req), agentId (req), requestId (req, UUID) | `{ ok: true }`; stops isolated execution before discarding its checkout/ref ownership; already discarded is a no-op |
| hub.publish | workspaceId (req), agentId (req), repoKey (req), checkpointId (req), branch (req), expectedRemoteHead (req, full OID or null for a new branch), requestId (req, UUID) | `{ repoKey, branch, headSha, checkpointId, publishedAt }`; explicitly publishes committed work from the named successful checkpoint using head's forge credentials; never publishes WIP |

`hub.*` requires an ordinary workspace manager, or an agent authorized by the
existing agent/parent rules for this exact workspace and target agent. Merge and
discard permit self or the persisted parent; publish permits self or that parent
only with the workspace's existing forge-write authority. Workspace guests gain
no new mutation authority. Resolve the agent's stored workspace and repo grant,
then compare input; a forged `workspaceId` never changes the resource owner.
Inaccessible workspaces/agents/repos return `-32602` with `data.code: "not-found"`;
an authenticated but disallowed operation returns `-32003` with
`data: { code: "forbidden", detail }`. Node enrollment is never an agent permission.

Durable `requestId` records key mutations by caller, method and UUID, bind the
canonical parameter hash, and retain their terminal results through agent/lease
lifetime (including reconnects). Same ID and same params returns the same result;
same ID with different params returns `-32602`, `request-id-reused`. Concurrent
duplicates join one operation. Retain tombstones after deletion so retries cannot
recreate a released lease or discarded checkout. Publication uncertainty is
reconciled as described in the checkpoint contract, not blindly repeated.

#### Node and lease records

`Node` fields: `id`, `name`, `kind: "local" | "static"`, `os: "linux" | "macos"`,
`arch: "x86_64" | "aarch64"`, `state: "ready" | "offline" | "incompatible" | "removed"`,
`draining: boolean`, `capacity: { maxAgents, reservedAgents, memoryBudgetBytes,
usedMemoryBytes, exclusiveReserved }`, `version`, `lastSeenAt?`. Counts and bytes
are non-negative safe JSON integers. Capacity is sampled, not an admission grant.
Only owner projections include `endpoint`, `certificateSha256`, `nodeIdentity`
and `leaseId`; placement projections omit those fields and removed nodes.
`nodeId` on an agent is safe for its workspace members to see.

`Lease` fields: `id`, `nodeId`, `incarnation` (UUID), `state`, `agentIds`,
`createdAt`, `lastSeenAt?`, `ackSeq` (decimal u64 string, initially `"0"`),
`linkGeneration` (decimal u64 string), `releaseRequested: boolean`.
`state` is `acquiring | ready | busy | idle | released | lost`. `ready` means no
placed agents, `busy` means any running/provisioning agent, `idle` means placed
agents with no running turns. Disconnect alone does not release capacity: node
becomes offline and the last lease state remains until reconciliation. No pause,
snapshot, expiry or cloud-provider state is accepted in phase 1.

One static registration has at most one nonterminal lease, owned by a durable
head-installation identity. Head restart preserves it; reinstall/restoring an
unrelated disk never silently claims it. Lost means the old runtime cannot be
reconciled, not merely a missed heartbeat. Before assigning its agents elsewhere,
head must fence it: obtain confirmed process termination from the node/operator,
or wait until its lease-bound offline execution budget has elapsed. Record the chosen
fence and loss time durably. A disconnected release stays `releaseRequested: true`
until stop confirmation/fencing; it cannot immediately free the host for reuse.
Static files are retained on loss/release; operators may remove them explicitly.
Release also drains the registration. Phase 1 does not automatically reacquire a
released static lease: remove the registration and explicitly re-enroll with a
new operator-issued bootstrap token before reusing that host.

The built-in `local` node cannot be registered, drained, removed or released by
these admin calls. It has the same placement/lease model and durable journal
identity, but no network credential, listener or second daemon process.

#### Placement and creation

The current wire entry point is `agent.create`, **not** `agent.spawn`.
[Single-node platform launch](../model-platform-routing.md) defines the
prepared 11.2 additive extension: optional independent placement.os/arch, whole-
object defaults, one named configured node and atomic multi-agent capacity/launch
ownership. Architecture-only requests such as `{"placement":{"arch":"x86_64"}}`
require `agentPlatformRouting: 1` in addition to `agentNodes: 1`; old complete
`{target,checkout,os?,nodeId?,exclusive?}` objects remain valid. Older supporting
daemons accept only the complete shape. Unknown-field tolerance is not support.

The extension applies to create, single/batch delegate, wakeOrCreate's creation
branch and workspace initial-agent creation. Specialist runsOn and manager-owned
Workspace.defaultAgentPlacement use the same whole-object validation. The linked
contract specifies exact precedence, legacy isolation conflict rules and head
single-node admission. Omission preserves local shared/worktree/CoW behavior
unless an existing specialist/workspace default applies, without a prompt. Existing
assigned agents retain placement when woken. Workspace checkoutMode cow remains.

An isolated checkout is filesystem separation, not an OS security boundary.
Exclusive reserves Intent capacity on a remote node, not ownership of the user's
physical host. Multiple-node ordering and pools are deferred.
Admission reserves configured-node capacity durably before dispatch; uncertain
issuance retains identity and charge. Hydration failure does not itself prove
cleanup or free reservations. Existing first-message preparation and live admission
gates remain mandatory. No queue or local/shared fallback is added. A later
hydration failure leaves the created agent in error with placementError, emits
agent:failed and resolves the first-message gate to failure. Its reservation stays
charged until actual native/private/capture cleanup settles. The
[private preparation gate](../node-link.md#private-preparation-lifecycle) waits for
verified recursive hydration/attachments and actual provider setup, then rechecks
live authority; a ready receipt is not admission. Retained same-node resources
cannot be reused, while separately fenced last-checkpoint recovery on another
node retains the existing loss contract without waiting for unreachable old-node
cleanup. Errors/discovery preserve correlated OS+arch alternatives
and existing availableOs, without exposing administrator node inventory.

Placed agent projections carry nodeId, leaseId, resolved placement,
effectiveIsolation, nodeState and genuine nodeName. Provisioning reports
`effectiveIsolation: "pending"`; settled isolated placement reports `"isolated"`
on local and remote nodes; shared/worktree retain their existing values.
Optional `checkpoint: { id, assignmentEpoch, captureRevision, capturedAt,
committedAt }` is the last successful current hub checkpoint; stale numeric
epoch/revision observations cannot replace newer state. Failure adds
`placementError: { code, detail }`. nodePath is diagnostic opaque text, never a
frontend/head-local filesystem path. Models request constraints; clients show real
node names when available and retain neutral identity otherwise. No manual
placement picker or required-choice dialog is specified. Existing management and
hub merge/discard remain available.

#### Lifecycle and events

Add `halted` and `resuming` to persisted/wire AgentStatus, alongside existing
values. `halted` has no live provider process and is not a running turn;
`resuming` holds admission and counts as in progress until prompt delivery or
failure. Update core status inventory, store queries and FE enum together before
enabling placement. `pending → active → idle` remains the ordinary flow;
`active → halted → resuming → active` is outage recovery. Stop/delete supersedes
resume at every boundary; a stop recorded while offline is applied before replay
can schedule a continuation. No `halted → active` shortcut spawns a second process.

Use existing `agent:status-changed` and `agent:updated` envelopes for status/field
changes, with `agentId`, `workspaceId` and the changed placement/checkpoint fields
included. Interrupted transcript metadata and `agent:stream:end.interruptReason`
gain `node_link_lost`; its interruption record contains `interruptedAt`,
`lastAckSeq`, `leaseId`, `incarnation`, `cause: "head-required" | "budget" |
"journal-full" | "node-lost"`, and `inFlightRequestId?`. It auto-resumes only after
the replay/fence and user-stop checks in [the link contract](../node-link.md).
No credential-expiry or node-upgrade interruption is promised in phase 1.

| Event | Data and delivery |
| --- | --- |
| node:changed | `{ node: Node }`; owner inventory or workspace-manager safe projection, including a removed tombstone for prior viewers; emitted on connectivity, drain and capacity changes |
| lease:changed | `{ lease: Lease }`; owner-only, never broadcast a host's agent inventory to workspace guests |
| hub:checkpoint | `{ workspaceId, agentId, checkpoint: { id, assignmentEpoch, captureRevision, capturedAt, committedAt } }`; emitted only after a durable successful-pointer advance; ignore older epoch/revision pairs on reordered delivery |
| hub:merged | `{ workspaceId, agentId, checkpointId, commitRange, canonicalHead }`; once per successful merge operation |
| hub:discarded | `{ workspaceId, agentId }`; once on discard, not on no-op retry |

Hub and agent events retain ordinary workspace delivery filters. No raw link frame,
secret, private endpoint or absolute head/node storage path enters public events.
Hub completion delivery waits for the merge result: clean `merged`, conflict bounce
with resolution paths, or `merge-pending` on blocked/unreachable parent or retry
exhaustion. Reuse existing finite bounce limits and deliver-once completion watches.

#### Merge, discard and publication

Merge target is persisted at isolated checkout creation: the parent agent's
checkout when delegated, otherwise the workspace's canonical checkout (resolved
by existing checkoutMode rules). Callers cannot substitute a target path/agent.
That target may be on another node. Head authorizes and probes immutable hub refs;
the target node locks/revalidates its actual HEAD/index/worktree before applying.
Apply child committed delta after its recorded inherited execution base (or fork
base if no inheritance), preserve commit authors, and never merge synthetic WIP
commits. The [inherited-baseline contract](../node-checkpoints.md#inherited-baseline-and-child-owned-changes)
preserves dirty-parent initialization while excluding those inherited edits and
synthetic submodule gitlink substitutions from the child's merge delta.
WIP remains recoverable until explicitly
discarded; uncommitted child changes block completion merge with
`reason: "uncommitted-child-work"`. A conflict leaves target pristine and returns
`conflictingPaths`; overlapping dirty target paths return `blocked` with
`overlappingPaths`; unrelated target dirt is retained. A changed target during
probe is re-probed under the lock, never overwritten. Offline target returns
`blocked`, `reason: "target-offline"`. Submodule commits must exist in their hubs
before superproject gitlinks are applied; dirty/conflicting submodules block the
whole apply before any target repository is changed. Persist operation progress
for crash recovery; do not claim a successful cross-repo apply until all steps
and the target checkpoint commit. Recovery reconciles partial applies before new
target work is admitted. Successful merge retains recovery refs until explicit
discard/retention cleanup, and may release the stopped child's checkout.

Discard durably tombstones ownership, cancels queued/resume work, then stops the
provider tree before deleting its new node-owned checkout and refs. If the node
is offline, cleanup waits for its stop/fence; tombstone prevents stale pushes.
No legacy sandbox directory is reused or deleted. Checkpoint objects still
referenced by another agent/merge operation survive garbage collection.

Publication is an explicit head action, independent of checkpointing and merging.
The current MCP surface remains `ws.git.commit` plus root registration, and
`ws.pr.snapshot`/monitoring. The obsolete source-draft binding names are **not APIs**:

```text
ws.git.push       (not exposed)
ws.pr.create      (removed; use gh)
```

The new node CLI bridge `intentd hub publish --workspace <id> --agent <id>
--repo <key> --checkpoint <id> --branch <name> --expected-remote-head <oid|absent>
--request-id <uuid>` invokes `hub.publish` with its bound agent capability; it
cannot choose another caller. Then the ordinary `gh pr create --repo owner/repo
--head branch --base main --body-file path` workflow remains usable: on nodes a
`gh` launcher forwards the supported argv and body bytes through the scoped
internal `forge.gh` RPC to head, where the real `gh` binary runs without a shell.
For phase 1 that bridge supports `pr create/view/list/checks/diff`, with explicit
`--repo` restricted to granted repos and published heads; mutation `pr create`
requires the same publish authority. `--body-file` is read on the node and
materialized in a head temp file; paths, arbitrary `api`, aliases/extensions,
`--web`, shell hooks and other commands are rejected, not passed through. Other
GitHub operations use the real `gh` on the authenticated head host. This bridge
does not grant merge permission. Uncertain PR creation is reported with the
request ID and branch for reconciliation via `gh pr list`; it is not replayed.

#### Errors and retirement gates

Besides membership errors above, `-32602` carries `data: { code, detail? }` for
`placement-unavailable`, `node-in-use`, `version-mismatch`, `checkpoint-not-found`,
`checkpoint-invalid`, `inherited-baseline-required`, `request-id-reused`, `unsupported-node-operation` and, after
retirement only, `isolation-removed`. `-32005` with `data.code: "conflict"` rejects
a stale expected ref/head. `-32603` with `data.code` `node-offline`,
`checkpoint-failed` or `rpc-outcome-unknown` reports runtime failure, with
`requestId?` for reconciliation. Errors redact credentials. Merge `conflict` and
`blocked` are successful domain results, not RPC errors. Link authentication
failure closes the private connection before dispatch.

Landing sequence within phase 1:

1. Land additive documentation. *(Done.)*
2. *(Done in protocol 16.)* Remove per-agent CoW runtime, prompts, defaults, schemas, settings controls and
   routes. This step does not wait for the in-process local node or its
   isolated-checkout parity; until that node ships, agents that are not placed
   on a remote machine share the workspace checkout. Reject explicit
   `isolation: "cow"` before side effects; removed
   `sandbox.cow.merge`/`sandbox.cow.discard` return normal `-32601`. Old persisted
   CoW preferences are never converted into a new placement, and an omitted
   `isolation` never resolves to `"cow"`. Protocol 17 later retired the
   `workspace.cowIsolation` setting itself (§5.12). A backend sub-agent of a
   remote agent always takes the shared worktree path of
   [backend sub-agents](#backend-sub-agents-of-remote-agents). No live per-agent
   sandboxes exist to carry over, so there is no resume, migration or recovery
   notice: the removal drops the sandbox store rows and session sandbox fields,
   and never touches files on disk.
3. *(Done.)* After component removal and automated pin advancement, remove obsolete
   canonical method/event entries.
4. Implement backend nodes/hubs and the local node, prove local/remote merge and
   recovery parity, and ship replacement FE callers.

Keep workspace `checkoutMode: "cow"`, repo-cache hydration and clonefile/FICLONE
tests. An isolated local node checkout uses reflink when available, otherwise a
standalone repo-cache Git clone with local alternates; never the shared fallback
of the old per-agent sandbox path. No alias, live migration or automatic legacy
directory cleanup is introduced. Disabling remote placement after retirement
leaves the new local node available; it does not restore per-agent CoW.

#### Daemon-to-daemon remote machines

Any regular daemon can run
agents for another daemon (the *backend*), but only after the machine's
**owner** exposes it to that backend. The machine mints a scoped, revocable
executor credential for one backend; the backend stores the machine's routes,
certificate pin and credential, and connects on demand over the
[executor link](../node-link.md#daemon-to-daemon-executor-link-nodeprotocol-7).
This contract does not advertise or require `agentNodes`; it uses the
documented `placement` object through the [placement subset](#placement-subset).
No daemon setting switches it on: the frontend offers remote agents behind its
Labs flag, and the executor credential is the machine owner's consent.

##### Capability

`client.hello.server.capabilities.remoteMachines: 1` means the daemon
implements the backend methods below and is not in [node mode](#node-mode).
It is separate from `agentNodes`, whose complete-contract rule is unchanged.
The frontend offers **Make available to <current backend>** only while the
current backend advertises it. The machine-side `executor.*` methods are not
gated by the capability: an older machine answers `-32601`, which the frontend
shows as "update Intent on <machine>".

`client.hello.server.capabilities.remoteInitialAgent: 1` means
`workspace.create` accepts `initialAgent.placement` under the
[placement subset](#placement-subset). The backend advertises it only together
with `remoteMachines: 1` and omits it otherwise. A backend with
`remoteMachines: 1` but without this flag predates the contract and may ignore
the field and start the initial agent locally, so a client offers a remote
initial agent only for exact integer `1`. `remoteMachines` stays at `1`.

`client.hello.server.capabilities.remoteScripts: 1` means a remote agent's
`ws.script.*` calls are forwarded to the backend and the scripts it starts run
on its machine as machine runs
([scripts of remote agents](./scripts.md#scripts-of-remote-agents-remotescripts-1)).
The backend advertises it only together with `remoteMachines: 1`. Without it,
a remote agent's `script.*` calls are refused and no script row carries
`machineRuns`. The machine side also needs nodeProtocol 8 or later: a protocol 7
machine refuses its agents' `ws.script.*` calls itself, with
`remote-agent-unsupported:`
([mixed versions](../node-link.md#saved-scripts-nodeprotocol-8)). A backend
with `remoteScripts: 1` reports each machine's negotiated `nodeProtocol` on
`RemoteMachine`; while it is below 8, clients show that the machine needs an
update for its agents to use scripts (for example in Settings → Machines).

`client.hello.server.capabilities.remoteMachineClaim: 1` means the backend
implements `remoteMachines.claim`, which adds a machine from an
[`intent://node` link](#node-invites-and-claim) without the app ever holding the
machine's owner token. The backend advertises it only together with
`remoteMachines: 1`. A client accepts an `intent://node` link only while the
current backend advertises exactly `1`; it grants no caller authority. The
machine side (`executor.invite.create` and `/node/claim`) is not gated by the
capability: an older machine answers `404` on `/node/claim`, which the backend
reports as `machine-update-required`.

`client.hello.server.capabilities.cloudMachines: 1` means the backend can start
its own machines on E2B ([cloud machines](#cloud-machines-e2b)). The backend
advertises it only together with `remoteMachines: 1`.
`client.hello.server.capabilities.cloudMachineEntries: 1` means it keeps
several [named E2B entries](#named-e2b-entries); it is advertised only together
with `cloudMachines: 1`.
`client.hello.server.capabilities.cloudMachineProviders: 1` means entries can
also use [Northflank](#cloud-machines-on-northflank), placement accepts the
provider-neutral `target: "cloud"`, and `cloudMachines.list` returns
`providerKinds`; it is advertised only together with `cloudMachineEntries: 1`.
A backend that can also use [Agent37](#cloud-machines-on-agent37) lists
`"agent37"` in `providerKinds`, and one that can use
[Vercel Sandbox](#cloud-machines-on-vercel) lists `"vercel"`, and one that
can use [NoMac](#cloud-machines-on-nomac) lists `"nomac"`; there is no
separate flag.

##### Machine methods: executor credentials

Owner-only: the local UDS seat or a WSS connection admitted with the owner
token. They are on neither the collaborator nor the member allowlist, so guests
and members get `-32003`, and the service rechecks the owner role.

| Method | Params | Result |
| --- | --- | --- |
| executor.mint | backendId (req), backendName (req, 1-128 UTF-8 bytes), backendFingerprint? | `{ credentialId, token, machine: { daemonId, name, platform: { os, arch }, port, hosts, tcAddress?, fingerprint } }`; creates one credential for that backend; `token` (32 random bytes, hex) is returned once and never logged |
| executor.list | — | `{ backends: [{ credentialId, backendId, backendName, backendFingerprint?, createdAt, lastUsedAt?, connected, runningAgents, inviteId? }], invites: NodeInvite[] }`; unrevoked credentials only; `inviteId` names the invite a credential was claimed from; `invites` lists open invites only (unused, unexpired, unrevoked; additive, older machines omit it); never returns tokens or invite secrets |
| executor.invite.create | label? (1-128 UTF-8 bytes), expiresInSecs? (integer, 300-604800, default 86400), host? (an IP or host name) | `{ invite: NodeInvite, secret, uri, hosts, port, fingerprint, tcAddress? }`; mints one [node invite](#node-invites-and-claim); `secret` (32 random bytes, hex) is returned once and never logged; `uri` is the `intent://node` link; `host` replaces the advertised hosts in `hosts` and `uri`, as `intentd pair --host` does; with the listener off `-32603` `listener-down`, and with no route (no `hosts` and no `tcAddress`) `-32603` `no-route`, both before anything is stored |
| executor.revoke | credentialId? \| inviteId? (exactly one) | `{ ok: true }`; with `credentialId` sets the credential revoked, closes its live executor connections with `1008`, stops its agents, removes its journal and agent checkouts (as for any [inactive credential](../node-link.md#final-stop-nodeprotocol-9)) and refuses replays with `401`; an already revoked id is a no-op; an unknown id is `-32602` `not-found` |

`executor.revoke` also takes `inviteId` instead of `credentialId` (exactly one
of the two, else `-32602`): it revokes an open invite, so a later claim fails
with `node-invite-revoked`. An already revoked or used invite is a no-op; an
unknown id is `-32602` `not-found`. To withdraw a claimed invite, revoke the
credential it minted (its `inviteId` row in `backends`).

```ts
interface NodeInvite {
  inviteId: string;
  label?: string;
  createdAt: string;
  expiresAt: string;
}
```

Minting again for the same `backendId` creates another credential; the earlier
one stays valid until revoked. The machine's `agent.memoryUsage` (§5.5) lists the
agents it runs for each backend, tagged `remoteOwner: { backendId, backendName }`
and labelled with the launch's optional `agentName` and `workspaceTitle`
([display labels](../node-link.md#display-labels)),
and `system.status` (§5.7) counts the live links in `remoteLinks`: `backends` on the
machine, `machines` on the backend. `machine.hosts`, `port` and `tcAddress` are the
routes the machine currently advertises for pairing, and `fingerprint` is its
WSS certificate fingerprint (§1.2).

##### Backend methods: exposed machines

Owner-only on the backend, with the same classification as the executor
methods.

| Method | Params | Result |
| --- | --- | --- |
| remoteMachines.backendInfo | — | `{ backendId, backendName, fingerprint? }`; the backend's persisted head id and display name, for `executor.mint` |
| remoteMachines.add | machineId (req), name (req), hosts (req, string[]), port (req), tcAddress?, fingerprint (req), credentialId (req), token (req, secret) | `{ machine: RemoteMachine, replacedCredentialId? }`; probes before saving (route race, pin, token, bind, capabilities); on failure saves nothing and fails with `machine-unreachable` or `machine-update-required`; an existing `machineId` is replaced only after a successful probe, and `replacedCredentialId` names the old credential for the caller to revoke |
| remoteMachines.claim | uri (req, secret, an `intent://node` link) | `{ machine: RemoteMachine, replacedCredentialId? }`; gated by `remoteMachineClaim: 1`; claims the [node invite](#node-invites-and-claim) on the machine over `/node/claim`, then probes and saves exactly as `remoteMachines.add`; errors in [claim errors](#claim-errors) |
| remoteMachines.list | — | `{ machines: RemoteMachine[] }`; never returns tokens |
| remoteMachines.remove | machineId (req), stopAgents? (boolean, default false) | `{ ok: true, credentialId }`; with live agents on the machine and no `stopAgents: true` fails `-32602` `machine-in-use` with `runningAgents`; with `stopAgents: true` it deletes nothing until the machine [acknowledges every stop](../node-link.md#stop-acknowledgement-nodeprotocol-7) (at most 30 s; from nodeProtocol 9 these are [final stops](../node-link.md#final-stop-nodeprotocol-9) and the wait is at most 90 s), else fails `-32603` `machine-unreachable` with `unconfirmedStops`; the caller revokes `credentialId` on the machine; unknown id is a no-op |
| remoteMachines.refresh | machineId (req) | `{ machine: RemoteMachine }`; connects on demand and reads fresh capabilities; failures update `state` and fail with `machine-unreachable`, `machine-revoked` or `machine-update-required` |

```ts
interface RemoteMachine {
  id: string;                       // the machine's daemon id
  name: string;
  platform?: { os: "linux" | "macos"; arch: "x86_64" | "aarch64" };
  hosts: string[];
  port: number;
  tcAddress?: string;
  fingerprint: string;
  state: "connected" | "standby" | "disconnected" | "unreachable" | "revoked" | "update-required";
  runningAgents: number;            // this backend's live agents on the machine
  capabilities?: MachineCapabilities; // last report, kept while on standby
  nodeProtocol?: number;            // link version negotiated at the last bind, kept while on standby; absent before the first bind and from backends without remoteScripts
  observedAt?: string;              // when `capabilities` was reported
  addedAt: string;
  lastConnectedAt?: string;
  localRunner?: true;               // only on the backend's own local runner (see "Local runners"); absent from older daemons
}
```

`MachineCapabilities` is defined in the
[executor link](../node-link.md#capabilities-report). The backend keeps the
machine row with its last report, and the token in its secret store under
`remoteMachines.<id>.token`. `standby` means the on-demand link is closed
between jobs (not a fault; placement connects again on demand). Legacy
`"disconnected"` is deprecated: `MachineModels.state` emits `"standby"`,
while `RemoteMachine.state` retains `"disconnected"` during the transition
so older clients do not drop standby rows; clients treat `"disconnected"`
as `"standby"`. A `401` from the machine marks it `revoked`; the row stays
until removed.

`remoteMachine:changed` carries `{ machine: RemoteMachine }`, or
`{ machineId, removed: true }` after removal. A removal the backend made on
its own because the machine is now an orchestrator adds
`reason: "orchestrator"` ([leaving its backends](#an-orchestrator-leaves-its-backends));
clients ignore a `reason` they do not know. It is delivered to owner
connections only and emitted on add, remove, state changes and new capability
reports.

`capabilities.capacity.runningAgents` is the machine-wide load (its local
agents and every backend's remote agents), while `runningAgents` counts only
this backend's agents there. A machine whose report has `resources` pushes a
new report when that count changes
([load pushed on change](../node-link.md#capabilities-report)), so while it is
connected the backend emits `remoteMachine:changed` within about 2 seconds of
an agent starting or stopping on it. An older machine (no `resources`) does
not push: clients should treat its `capacity` as possibly stale and show
`runningAgents` instead.

##### Machine model lookup

*(Experimental, additive, docs lead implementation.)*
`client.hello.server.capabilities.remoteMachineModels: 1` means the backend
implements `remoteMachines.models`. The backend advertises it only together
with `remoteMachines: 1`. On the wire it is owner-only, with the same
classification as the other backend methods. Agents reach it through the MCP
binding `ws.agent.machineModels(nodeId?, { provider?, model? })`, which maps its
arguments one to one onto the params:

- **Authority.** The binding calls the backend's service in process, not over a
  wire connection, so it does not apply the owner check. Every agent the backend
  runs may call it, whoever drives the workspace. This is the same audience that
  already sees the exposed machines in the tool descriptions, and the result
  carries no more than that list plus full model lists.
- **Availability.** A backend that does not advertise `remoteMachineModels: 1`
  has no binding: `ws.agent.machineModels` is absent from the help text and the
  capability map, and a call fails as any unknown `ws.*` method does.
- **Param name.** `nodeId` matches `placement.nodeId`, the name agents already
  pass when they place a remote agent. It is the same value as `RemoteMachine.id`
  and the `machineId` param of `remoteMachines.refresh` and `remove`.

| Method | Params | Result |
| --- | --- | --- |
| remoteMachines.models | nodeId?, provider?, model? (each a non-empty string, exact match) | `{ machines: MachineModelsRow[], local?: MachineLoad }` (only `MachineModels` without `machineOrder: 1`); reads the cached reports only (no connect, no refresh); an unknown `nodeId` fails `-32602` `machine-unknown` |

```ts
type MachineModelsRow = MachineModels | CloudEntryModels;

interface MachineLoad {
  runningAgents: number;            // every agent counted against the cap: local agents and every backend's remote agents
  agentCap: number;                 // the effective agents.maxConcurrent
  cpuPercent?: number;              // whole host, 0-100, smoothed; absent when not reported
  memoryUsedBytes?: number;         // whole host; with memoryTotalBytes, absent when not reported
  memoryTotalBytes?: number;
  loadAveragePercent?: number;      // whole host, 1-minute load average per logical CPU x 100; absent when not reported
}

interface CloudEntryModels {        // machineOrder: 1 only
  kind: "cloud";
  cloudMachineId: string;
  rank: number;
  name: string;
  state: "connected" | "unreachable";
  runningAgents: number;
  providers: { id: string; status: "unknown"; models: []; modelsStale: true }[];
}

interface MachineModels {
  nodeId: string;                   // RemoteMachine.id
  kind?: "machine";                 // machineOrder: 1 only
  rank?: number;                    // machineOrder: 1 only
  name: string;
  platform?: { os: "linux" | "macos"; arch: "x86_64" | "aarch64" };
  state: "connected" | "standby" | "disconnected" | "unreachable" | "revoked" | "update-required";
  lastConnectedAt?: string;
  observedAt?: string;              // when the report below was taken; absent before the first report
  runningAgents: number;            // this backend's live agents on the machine
  load?: MachineLoad;               // machine-wide, from the report; only while connected
  providers: {
    id: string;
    status: "signed-in" | "signed-out" | "unknown" | "auth-failed" | "cli-missing" | "prerequisite-missing";
    models: string[];               // the full list from the report, never capped
    modelLabels?: Record<string, string>;  // display names by model id, when the machine named them
    modelEffortLevels?: Record<string, string[]>;  // supported reasoning effort levels by model id, when the machine reported them
    modelsStale: boolean;
  }[];
  disabledProviders?: string[];
}
```

1. **Rows.** One row per machine in `remoteMachines.list`, in name order.
   [Cloud machines](#cloud-machines-e2b) are left out, as they are from
   `remoteMachines.list`. A machine with no report yet has `providers: []`.
   With [`machineOrder: 1`](#ordered-machine-list) the rows follow the
   ordered list instead, and each row adds `rank`: its number in the
   agent-facing list, from 1, counting machine and cloud rows only ("This
   computer" is neither listed nor counted), so `rank` matches the numbers in
   the prompt. Each cloud entry is then a row too (`CloudEntryModels`), with
   `state: "connected"` when the entry is `ready` (else `"unreachable"`),
   `runningAgents` (its live sandboxes' agents), and one provider per
   `agentProviders` id with `status: "unknown"`, `models: []` and
   `modelsStale: true`, because a sandbox reports its models only after it
   starts. Machine rows add `kind: "machine"`. The `nodeId` filter drops cloud
   rows, and so does `model`, on purpose: no cloud entry can promise a model
   before its sandbox starts, although the walk may still start one there.
   `provider` keeps a cloud row whose `agentProviders` include it.
2. **Filters.** `nodeId` keeps that machine only. `provider` keeps that
   provider's entry only and drops machines that do not report it. `model` keeps
   the providers whose `models` contain it and drops machines with none; a kept
   entry still carries its full `models` list. Filters combine with AND.
3. **Provider fields** are the report's `providers` entries
   ([capabilities report](../node-link.md#capabilities-report)) without
   `visible`. Like that report, they list only providers enabled on the machine;
   `disabledProviders` names the others.
4. **Load.** `load` is the machine-wide count from the report's `capacity`
   (`runningAgents`, `agentCap`; never its memory budget figures), plus the
   host's `cpuPercent`, `memoryUsedBytes`, `memoryTotalBytes` and
   `loadAveragePercent` from the report's `resources`: every agent counted against the machine's cap, its
   own local agents and other backends' included, while the row's
   `runningAgents` counts only this backend's agents there. A machine that
   sends `resources` also pushes its report when the count changes
   ([load pushed on change](../node-link.md#capabilities-report)), so it is
   current within about 2 seconds while the machine is connected. `load` is
   therefore present only while the machine is connected **and** its report
   has `resources`: it is absent while the machine is not connected (the last
   count says nothing about now), before its first report, and for an older
   machine, which never pushes and whose count can be up to an hour old.
   Cloud rows have no `load`: each agent there gets a new sandbox. The
   top-level `local` is this backend's host in the same shape: its process
   registry (every agent it runs, including any it runs for other backends)
   and its own host sample. It is absent in
   [orchestrator mode](#orchestrator-mode). Agents use these to pick the
   least-loaded machine; placement applies the
   [capacity check](../node-link.md#capabilities-report) at launch, and ranks
   by these same figures only under the
   [`leastBusy` strategy](#machine-strategy).
5. **Never exposed:** routes (`hosts`, `port`, `tcAddress`), fingerprints,
   credentials, `nodeProtocol`, the memory budget figures of `capacity` and other
   backends' identities.
6. **Staleness.** A report can be up to 1 hour old before placement refreshes it.
   Callers that need the live state call `remoteMachines.refresh` first; admission
   rechecks everything at launch whatever this method returned.

##### Expose flow

1. On an owner machine that is connected and is not the current backend, the
   frontend offers **Make available to <current backend>** with the warning
   that remote agents run code as the machine owner's OS user. It never offers
   it for guest sessions, or when `principal.me` on that connection is not the
   owner. It never offers it for a machine that runs as an
   [orchestrator](#orchestrator-mode) (its reported `daemonMode`): an
   orchestrator refuses `executor.mint` with `-32003` `orchestrator-mode`, and
   the frontend reports that refusal as "<machine> is an orchestrator", not as
   a missing owner.
2. The frontend main process relays, keeping the token out of the renderer and
   never persisting it: `remoteMachines.backendInfo` on the backend,
   `executor.mint` on the machine, then `remoteMachines.add` on the backend.
3. If `add` fails, the frontend calls `executor.revoke` so no orphaned
   credential remains.
4. Exposing the local machine needs its WSS listener or tailcat to be on; the
   frontend offers to turn it on first and reads the routes from
   `server.pairingInfo`.
5. **Stop making available** calls `remoteMachines.remove` on the backend and
   `executor.revoke` on the machine. The owner can also revoke from the
   machine's own settings with `executor.list` / `executor.revoke`, even when
   the backend is gone.

##### Node invites and claim

A node invite lets another backend run agents on this machine, and nothing
else, without handing out the owner token. The machine mints it; the backend
claims it. It works whether the machine runs in [node mode](#node-mode) or as a
regular daemon.

**On the machine.** `intentd pair --node` calls `executor.invite.create` over
the local UDS seat and prints the QR code and the `uri`, then the note
"This link works once and expires in 24 hours. Run `intentd pair --node` to
make another." (with the real expiry). It takes the same `--tunnel`, `--host`,
`--png`, `--svg` and `--yes` flags as `intentd pair`, plus `--expires <d>`
(for example `30m`, `24h`, `7d`; maps to `expiresInSecs`) and `--label <text>`.
It turns external connections and the tunnel on with the same rules as
`intentd pair` ([node setup and pairing](#node-setup-and-pairing)). Plain
`intentd pair` is unchanged and still prints the owner `intent://pair` link.

An invite is:

1. **Single use.** The first successful claim marks it used and mints one
   executor credential, in one store transaction.
2. **Expiring.** `expiresAt` is `createdAt + expiresInSecs` (default 24 h,
   at most 7 days).
3. **Revocable.** `executor.list` shows open invites in `invites`;
   `executor.revoke { inviteId }` revokes one.
4. **Stored as a hash.** The machine keeps the SHA-256 of `secret` only, as for
   executor tokens; `uri` and `secret` are returned once by
   `executor.invite.create`.

The credential a claim mints is an ordinary
[executor credential](../02-authentication.md#26-executor-credentials), the same
as `executor.mint` returns, for the claiming backend's `backendId`. Its
`executor.list` row carries the `inviteId` it came from. Everything after the
claim (binding, placement, capacity, revocation with `1008`) is unchanged.

**Link format.**

```text
intent://node?v=1&host=<ip[,ip...]>&port=<p>&fp=<sha256>&invite=<inviteId>&secret=<s>[&tc=<addr>]
```

- Same query encoding as `intent://pair`. `host`, `port`, `fp` and `tc` are the
  routes and certificate pin, with the same host set and empty-`host=` rule as
  [`pairing.getInfo`](../05-method-catalog.md#pairinggetinfo-local-only);
  `intentd pair --node --tunnel` on a loopback-only bind gives an empty `host=`
  and `tc=`.
- `invite` and `secret` are the invite. There is **no** `token`: the link
  carries no owner token and grants nothing but one claim.
- `v` is `1`. A client rejects other values, and rejects a link without `port`,
  `fp`, `invite` or `secret`, or with neither a host nor `tc`.
- The scheme is new, so an older client does not recognise the link and cannot
  mistake it for an owner pairing link.

**Claim flow.**

1. The app (owner of the current backend) hands the link to the current backend
   with `remoteMachines.claim { uri }`. The app never connects to the machine
   and never holds a token for it. `uri` is a secret, like the `token` of
   `remoteMachines.add`: the frontend keeps it out of the renderer's storage
   and logs, and the backend never logs it, stores it or echoes it in a result
   or an error.
2. The backend parses the link and dials the machine's
   [`/node/claim`](../node-link.md#node-invite-claim) with the routes and the
   route race of the executor link, pinned to `fp`. The pin is checked before
   the secret is written.
3. It sends one `claim` frame with the invite, its own `backendId`,
   `backendName` and `fingerprint` (as from `remoteMachines.backendInfo`) and
   its protocol range. The machine checks the invite and the range, mints the
   credential and replies with the same fields as `executor.mint`.
4. The backend then probes and saves exactly as `remoteMachines.add`, with the
   `machine` fields and credential from the reply. An existing `machineId` is
   replaced after the probe, and `replacedCredentialId` names the old
   credential.
5. The machine is now in `remoteMachines.list`, Nodes and `ws.agent.create`
   placement, and `remoteMachine:changed` fires as for `add`.

**Stop making available** after a claim is `remoteMachines.remove` on the
backend. The backend deletes the token from its secret store, so nothing can
use the credential again. The machine's row stays in its `executor.list` until
the machine's owner revokes it there; the app calls `executor.revoke` on the
machine only when it holds an owner connection to that machine.

###### Claim errors

All are `-32602` unless noted; the code is `data.code`. None of them
carries the invite secret or a token.

| Code | When | Invite spent |
| --- | --- | --- |
| `invalid-node-link` | `uri` is not a valid `intent://node` v1 link (see the link format) | no |
| `node-invite-invalid` | the machine knows no open or closed invite with that id and secret (the two are not told apart) | no |
| `node-invite-expired` | the invite is past `expiresAt`; data adds `expiresAt` | no |
| `node-invite-used` | the invite was already claimed, by any backend | already |
| `node-invite-revoked` | the owner revoked the invite | no |
| `node-invite-self` | the invite belongs to this backend's own daemon | no |
| `machine-unreachable` (`-32603`) | no route reached `/node/claim`, or the probe after the claim failed; `attempts: [{ route, error }]` as for `add`; a pin mismatch is `error: "node-link-certificate-mismatch"` | data `inviteSpent` |
| `machine-update-required` | the machine has no `/node/claim` (`404`, `update: "machine"`), the two protocol ranges do not meet, or the probe found it out of date; data as for `add` | data `inviteSpent` |

`inviteSpent` says whether the link can be tried again:

- `inviteSpent: false` means the backend never wrote the `claim` frame, or the
  machine refused it before spending (the refusal codes above). The invite is
  still open and the same link can be retried.
- `inviteSpent: true` means the `claim` frame was written and no refusal came
  back: the claim succeeded but the probe failed, or the reply was lost. The
  backend saved nothing and holds no token. The invite is used, or may be, so
  the user makes a new link (`intentd pair --node`); a retry of the same link
  most likely fails with `node-invite-used`.

`machine-unreachable` and `machine-update-required` from `remoteMachines.claim`
always carry `inviteSpent`. A client shows a certificate message when every attempt
is `node-link-certificate-mismatch`: the link does not match the machine at
that address. A backend without `remoteMachineClaim: 1` answers `-32601`, and a
non-owner caller gets `-32003`.

##### Placement subset

Remote placement implements part of [placement and creation](#placement-and-creation)
without advertising `agentNodes`. On a backend that advertises
`remoteMachines: 1`, `agent.create`, `agent.delegate` (single and
[batch](#batch-placement)) and `agent.wakeOrCreate`'s creation branch (public
RPC and MCP) accept the closed `placement` object with the same validation. A
remote placement needs `target` omitted or `"remote"` and `checkout` omitted or
`"isolated"`, with optional `os`, `arch` and `nodeId`; `exclusive: true`, and on
`agent.delegate` a remote `placement` combined with `isolation` fail with
`-32602`. With `cloudMachines: 1`, `target: "e2b"` starts the agent on a new
[cloud machine](#placement-on-e2b), from the entry that the optional
`cloudMachineId` names; with `cloudMachineProviders: 1`, `target: "cloud"`
does the same and, without `cloudMachineId`, picks among the entries of every
provider. `placement: { "target": "local" }` (no other
members), from any caller, means "run on the backend": it creates an ordinary
local agent, as if no placement were sent, and on `agent.delegate` it may be
combined with `isolation`. `target: "local"` with `os`, `arch`, `nodeId`,
`checkout` or `exclusive` fails with `-32602`. An omitted placement stays local, except for
[sub-agents of remote agents](#sub-agents-of-remote-agents); `null` is
rejected. Admission picks a machine as in
[placement across machines](#placement-across-machines) and fails with the
documented `placement-unavailable` data (`no-capacity` or
`unsupported-platform`, `availablePlatforms`, `supportedPlatforms`,
`availableOs`, `retryable`, `observedAt`, plus the
[remote machine reasons](#remote-machine-errors)).

Placed agents carry `nodeId`, `leaseId`, `nodeName`, the resolved `placement`,
`effectiveIsolation` (`pending` until the machine reports its checkout ready,
then `isolated`) and `placementError` on detail reads. `agent.list` rows (every
scope) and the [agent collection channel](../06-events.md#69-snapshotdelta-subscription-channels-new-in-intentd)
snapshot rows and `added` / `updated` deltas carry the same `nodeId`,
`nodeName`, `placement`, `effectiveIsolation` and `placementError`, so a list
can show where an agent runs, and its move from `pending` to `isolated`,
without opening it: when the machine reports the checkout ready or a start
failure, the backend publishes `agent:updated`, which reaches the channel as an
`updated` delta. `leaseId` stays detail-only. Local agents omit all of them
(absent, never `null`). An agent placed on E2B also carries `cloudStart`
on both reads while its [sandbox starts](#placement-on-e2b), and no `nodeId`
until the link binds. On nodeProtocol 10 placed agents also carry
[`submodules` and `setup`](#prepared-checkout). The create result adds a `notice` saying the agent starts from the
workspace's last commit and that uncommitted changes are not carried; delegate
and wakeOrCreate results copy `notice`, `nodeId`, `nodeName` and
`effectiveIsolation`. `nodeState`, `checkpoint`, `nodePath`, the `halted` /
`resuming` statuses, the node and hub events, `node.*`, `lease.*`, `hub.*`,
`Workspace.defaultAgentPlacement` and specialist `runsOn` are not part of the
subset. Agent work is exchanged as the hub ref names in the workspace's own
repository instead of a separate hub.

On a backend that also advertises `remoteInitialAgent: 1`, `workspace.create`
accepts `initialAgent.placement` with the same closed object and validation as `agent.create`. The placement checks,
the [launch rules](#placement-across-machines) check
and the model check of [placement across machines](#placement-across-machines),
and admission all run under `workspace.create`'s
[pre-side-effect validation](./workspace.md#51-workspace) ("Pre-side-effect
validation" in its notes): a `-32602` (a malformed or `null` placement, `placement-unavailable`,
`profile-not-remote-compatible`, `machine-not-signed-in`, `model-unavailable` or
`attachments-too-large-for-machine:`, below) creates no workspace, worktree,
event or agent. A placement on a create without a git repository (a
[plain-folder workspace](./workspace.md#plain-folder-workspaces)) is also
refused there with `-32602`, since there is no commit to start from.
`initialAgent.imageBlocks` and `fileBlocks` (including the `metadata` fallback)
reach the remote agent's first turn as for
[any message with attachments to a remote agent](../workspace-routing.md#remote-agents-on-the-executor-link),
including its up-front size check.
After the workspace commits, the initial agent is
created on the chosen machine as by `agent.create`, starting from the new
worktree's `HEAD`: the result's
`initialAgent` carries `nodeId`, `nodeName`, `placement` and
`effectiveIsolation`, and the result adds the same `notice`. If the launch
fails before the reply, the workspace and the initial agent are kept (the
agent keeps its placement with `placementError` and never falls back to
local), and the reply is the subset form of the
[post-creation error envelope](../model-platform-routing.md#per-method-launch-responses):
`-32603` with `data: { code: "launch-failed", retryable: false, workspaceId,
launch: { agentId, state: "failed" }, cause: { code, message } }`, where
`workspaceId` is the created workspace, `agentId` the kept initial agent and
`cause.code` the `placementError.code` (for example `remote-launch-failed`).
No first turn starts; a supplied prompt stays on the agent as
`metadata.initialMessage`. No result accompanies the error and it is never `-32602`;
under `workspaceCreateAtomic: 1`, `error.data` additively includes `workspace` (the
created `Workspace` projection with membership attached) and `initialAgent?` so callers
open the kept workspace without a follow-up `workspace.get` (older daemons omit them,
and callers fetch the workspace by `workspaceId`). A retry with the same `idempotencyKey`
replays that error; it creates no second workspace and does not relaunch. A failure the machine reports after the reply
surfaces on the initial agent like any remote start failure (`placementError`
and `agent:updated`). An omitted `initialAgent.placement` keeps the initial
agent local, as before. A `workspace-create` proposal can carry the proposing agent's
location as a default for this field
([proposer placement](./workspace.md#51-workspace)).

##### Batch placement

A batch `agent.delegate` (`tasks: [...]`) takes a `placement` for the whole
batch, and an object entry `{ taskNoteId, ..., placement? }` takes one for that
task alone. An entry's placement replaces the batch's as a whole object (members
are never merged); a bare task id, or an entry without one, uses the batch's.
A task with no placement from either follows the single-delegation rule: the
parent's machine for a [sub-agent of a remote agent](#sub-agents-of-remote-agents),
local for a sub-agent of a local agent, else the
[ordered machine list](#ordered-machine-list). A call with `isolation` keeps its
unplaced tasks on "This computer" (no walk); on an
[orchestrator](#orchestrator-mode) such a call is refused with `-32003`
`orchestrator-mode`.

Every placement in the call is checked before any task starts, so a malformed
placement (in the batch or in any entry), or a task that would run remotely
(by an explicit or an inherited placement) in a call with `isolation`, fails
the whole batch with `-32602` and starts nothing. Each task the batch starts
is then admitted as its own delegation, in the batch's admission order: a task
that fails admission (`profile-not-remote-compatible`, `machine-not-signed-in`, `model-unavailable`,
`placement-unavailable` or `machine-update-required`) has nothing written for
it and gets the usual error row `{ taskNoteId, title, disposition: "error",
reason }`, where `reason` is the full error text (the message, then the
error's `data` as JSON); the other tasks still start. Started rows are
unchanged: the placed child's `nodeId`, `nodeName` and `notice` are on the
agent, not on the row. The batch admits nothing on the node link itself, so
this needs no node-link change.

##### Sub-agents of remote agents

When a remote agent creates a sub-agent through its `workspace_api`
(`ws.agent.create`, `ws.agent.delegate`, or `ws.agent.wakeOrCreate`'s creation
branch, all [forwarded](../workspace-routing.md#remote-agents-on-the-executor-link)
to the backend) with an [open placement](#ordered-machine-list) (none, or only
`os`, `arch`, `target: "remote"`), the parent's machine comes first: the
backend admits the child as if it had sent `placement: { "target": "remote",
"nodeId": <the parent's nodeId>, os?, arch? }`. Every normal check runs, in order: the
[launch rules](#placement-across-machines) check, the
machine's state, provider and model checks of
[placement across machines](#placement-across-machines), and its capacity. A
failure returns the normal error (`profile-not-remote-compatible`,
`machine-not-signed-in`, `model-unavailable`, `placement-unavailable` or `machine-update-required`, with
the same `code` and `data`) is a refusal of that first row: the backend then
walks the [ordered list](#ordered-machine-list) in the strategy's order with
the same constraints, and a child placed there starts as a child on another
machine (or a [backend sub-agent](#backend-sub-agents-of-remote-agents) on
"This computer"). When no row passes, the create fails with the parent's
machine's error before any write; its message adds that the sub-agent defaults
to the parent's machine (by name) and that `placement: { target: "local" }`
runs it on the backend instead (on an [orchestrator](#orchestrator-mode),
which runs nothing itself, the second part is left out). Older backends do not
fall back and return that error at once.

This covers every child of a remote agent's batch `agent.delegate`
(`tasks: [...]`) that gets no placement from the batch or from its entry. To
send a batch elsewhere, give it a [batch placement](#batch-placement):
`{ "target": "local" }` runs every task on the backend, and another `nodeId`
(or `os` / `arch`) sends them to another machine; an entry's own placement
moves only that task. An inherited-placement failure fails only that child,
as for any batch task, and its `reason` carries the same message suffix.

A remote agent's single `agent.delegate` with `isolation` but no `placement`,
or its batch with `isolation` where any task would inherit the parent's
machine, fails with `-32602` before any write: its sub-agents run in a checkout
on the machine (the parent's one on nodeProtocol 13), so `isolation` does not
apply. Per-agent isolation on the backend was removed in protocol 16, so
`placement: { target: "local" }` gives the child the shared workspace checkout.

The child is a placed agent like any other: it carries `nodeId`, `nodeName`,
`placement` and `effectiveIsolation`, and the results carry the `notice`. What
it starts from depends on its machine's link
([sub-agent checkouts](../node-link.md#sub-agent-checkouts-nodeprotocol-13)):

| Child runs on | Parent's machine link at nodeProtocol 13 or later | Older link |
| --- | --- | --- |
| The parent's machine | Works in the parent's checkout: both see each other's uncommitted changes at once, as local sub-agents do. The child's work reaches the backend in the parent's `head` and `wip` refs. | The workspace's last commit |
| Another machine | The parent's commits, pushed when the child's checkout is set up; uncommitted changes are not copied, later work is not shared, and the child's `head` is merged as usual | The parent's last pushed commits (its turn end) |

The `notice` says which. A child on the parent's machine gets its own private
temp folder. "The parent's checkout" is the checkout's owner when the parent
itself shares one. Deleting or retiring the parent removes its checkout: the
machine first stops the children that share it, and their next start fails
`node-checkout-failed`.

An explicit `placement` wins. A remote parent, on a machine or on a
[cloud machine](#cloud-machines-e2b), can send its sub-agent anywhere:

| `placement` | The sub-agent runs on |
| --- | --- |
| Omitted | The parent's machine or sandbox |
| `{ "target": "remote", "nodeId": <a machine> }`, or `os` / `arch` | That machine, admitted as usual; it may be the parent's own |
| `{ "target": "remote", "nodeId": <a sandbox of the chain> }` | That sandbox ([cloud machine rows](#cloud-machine-rows), item 4) |
| `{ "target": "e2b", "cloudMachineId"? }` | A **new** sandbox that the sub-agent owns ([placement on E2B](#placement-on-e2b)), also when the parent itself runs on a sandbox; without `cloudMachineId`, from the entry of the nearest agent in the chain that has one ([entry rules](#placement-on-e2b)) |
| `{ "target": "cloud", "cloudMachineId"? }` | The same, from an entry of any provider, for example a new Northflank service |
| `{ "target": "local" }` | The backend ([backend sub-agents](#backend-sub-agents-of-remote-agents)) |

What the child starts from depends only on where it runs, as in the table
above: on the machine or sandbox the parent runs on (whoever owns that
sandbox), it works in the parent's checkout; anywhere else, including a new
sandbox, it starts from a copy of the parent's work. Every row runs the
normal checks for its target, and a failure never falls back to another
target. A child of an agent that is not remote, and every create made by the
user or another client, keeps the rules above: no placement means local.

###### Backend sub-agents of remote agents

When a remote parent creates a sub-agent with
`placement: { "target": "local" }` (the create's caller is the parent), the
backend first gets the parent's latest work, as for a child on another
machine (steps 1 to 4 of
[parent's work on another machine](../node-link.md#parents-work-on-another-machine)).
The child works in the shared workspace worktree, which the backend never
changes for it (per-agent copy-on-write checkouts were removed in protocol 16).
The create result's `notice` (copied to delegate and wakeOrCreate results)
and the child's instructions name the parent's `head` and `wip` refs, where
that work is saved or will appear once the parent pushes. Getting the parent's
work never fails the create.

###### Who pays for a sandbox an agent starts

A sandbox started for an agent that another agent creates (a sub-agent with
`target: "e2b"` or `"cloud"`, or a top-level agent that an agent creates with
one of them) runs in the E2B, Northflank or Vercel project, or the Agent37 workspace, of its [entry](#named-e2b-entries),
like every sandbox. Its
`cloud.startedBy` is the person behind the creating agent's chain: the
backend walks up from the creating agent (that agent first) and takes the
`startedBy` of the first one that runs on a sandbox; with none, the person
who created that chain's top-level agent; else the backend owner (for
example for an agent created before the backend recorded its creator). That
person is the sandbox's *starter*, so they can `cloudMachines.pause` and
`cloudMachines.kill` it. A sandbox placed by a user or client names that
caller, as before. There is no cap on the number of sandboxes that agents
start; the provider's plan limits and quotas are the only limit, and a refused
create fails that agent with `cloud-quota`.

###### When a parent stops

A sub-agent on another machine or sandbox follows the same rules as a local
sub-agent:

1. **Turn stop or pause.** Stopping the parent's turn, or pausing the parent's
   sandbox, does not stop or pause its sub-agents elsewhere. Each sandbox
   pauses on its own idle timer.
2. **Retire.** Retiring the parent cascade-retires its descendants
   ([retire cascade](./agents.md)); each one that is remote gets a
   [final stop](#ending-a-remote-agent-for-good), and a sandbox that one of
   them owns is deleted after its final stop, as in
   [sandbox lifecycle](#sandbox-lifecycle).
3. **Delete.** Deleting the parent does not end sub-agents on other machines
   or on their own sandboxes: they stay, as orphans, like local children, and
   keep their sandboxes until they end for good. Sub-agents that share the
   parent's checkout are stopped with it.
4. **Sandbox owner.** Whoever their parent is, the agents on a sandbox get a
   final stop when the sandbox's `cloud.agentId` ends for good, and the
   sandbox is deleted ([sandbox lifecycle](#sandbox-lifecycle)).

##### Isolated sub-agents

*(Additive, docs first.)* `client.hello.server.capabilities.isolatedPlacement: 1`
means the backend implements this section. It is advertised only together with
`machineOrder: 1`. The flag grants no authority.

**Request.** `isolated: true` asks for an agent with **its own checkout**: it
never shares a checkout or a workspace worktree with another agent, so parallel
agents do not see or change each other's files or build outputs. The guarantee
is the checkout's contents only: an isolated agent can share a computer with
other agents, as the same user, so fixed ports, dev servers and other shared
services still need coordination.
It is a boolean create option on `agent.create`, single `agent.delegate`, batch
`agent.delegate` (top level, the default for every task, and on an object
entry, which overrides it for that task) and `agent.wakeOrCreate`'s
`create.isolated` (creation branch only; a wake keeps the agent's place).
`false` and an omitted value keep the rules above. Before any write, the
create fails with `-32602` and `data: { code: "isolated-conflict" }` when
`isolated: true` comes with `isolation` (any value), `placement.target:
"local"`, or `placement.checkout` `"shared"` or `"worktree"`; a non-boolean
value fails with `-32602`.

**Resolution.** An isolated create with an [open placement](#ordered-machine-list)
follows the same precedence, with one rule added: **no shared place**.

1. **The parent's place first**, when an agent creates the sub-agent:
   1. a remote parent's machine, or a cloud parent's sandbox: the child runs
      there in a **new checkout** that starts from the parent's commits,
      as a child on another machine does (no `sharedCheckoutOf`);
   2. a parent in a workspace home's checkout: the child gets a new checkout,
      on the home's machine too. It starts from the home's `home/head`, which
      the home is asked to push when the child starts; when that push fails,
      from the home's last push, and the child's start notice says so;
   3. a local parent's place, "This computer": only through a
      [local runner](#local-runners) when the backend advertises
      `localRunners: 1`; otherwise it is skipped.
2. **The ordered list**, in the strategy's order: "This computer" as in 1.3, an
   exposed machine in a new checkout (as today), a cloud entry as a new sandbox
   (as today).

**Commits only.** A sub-agent in its own checkout starts from its parent's
**commits**, never from its uncommitted changes, wherever either runs. A
remote or cloud parent's machine (or the home, for a parent in the home
checkout) is asked to push first, and the child's checkout and its submodules
are set up from what it pushed; the backend waits as long as that push takes,
up to a 10-minute safety cap ([parent's work](../node-link.md#parents-work-on-another-machine)).
When the push fails or reaches the cap, the child starts from the parent's last pushed commits,
or the workspace's last commit when it has none, and its notice says so.
Wherever an isolated child of a local parent runs (the local runner, an
exposed machine or a sandbox), it starts from the workspace checkout's
commit, and each checked-out submodule's, read when it is created. A
workspace with no commit yet cannot be copied: the create fails.
3. When no row passes, the refusal of the first row tried that refused; when
   nothing refused, `-32602` `placement-unavailable` reason
   `no-isolated-place` with the message "No place can give this agent its own
   checkout. Add a machine or a cloud machine entry under Settings → Machines,
   or create it without isolated." It is never placed in a shared checkout.

An explicit placement keeps its rules and never falls back. With
`isolated: true`, a placement that names the parent's own machine or sandbox
gives the child a new checkout there instead of the parent's. A new sandbox
(`target: "e2b"` or `"cloud"`) is already isolated.

**Result.** The child is a placed agent like any other (`runsOn`, `nodeId`,
`placement`, `effectiveIsolation`). The result's `notice` (also on a batch
`started` row) says that it has its own checkout, starting from the parent's commits (uncommitted
changes are not copied, so a parent commits what the child needs first), and that its commits
reach the parent through its `head` ref, which is merged as usual. The child's instructions
say the same about where it starts. A batch
`held:conflict` row's `reason` adds that delegating the task with
`isolated: true` runs it in parallel in its own checkout.

##### Local runners

*(Additive, docs first.)* `client.hello.server.capabilities.localRunners: 1`
means a regular daemon gives "This computer" isolated checkouts through a
**local runner**. Only a regular daemon advertises it, together with
`isolatedPlacement: 1`. The flag grants no authority.

1. **What it is.** A second `intentd serve --node` on the backend's computer,
   as the same user, with its own data dir `<data dir>/local-runner` (its own store,
   socket, settings and workspaces). Its listener binds `127.0.0.1` on a port
   that is free when it starts. It shares the user's home, so sign-ins kept
   there work; a provider profile's environment is sent with each launch, as
   on any machine.
2. **Pairing.** On first use the backend starts it, mints an executor
   credential over the runner's local socket, and adds it as an exposed
   machine named "This computer (isolated)" with host `127.0.0.1`. It is a
   row of `remoteMachines.list`, so its agents name their machine as any
   remote agent does, but it is part of "This computer" and never a row of
   the [ordered list](#ordered-machine-list): `remoteMachines.order`,
   `setOrder`, the walk, `remoteMachines.models` and the machine text in an
   agent's prompt do not name it. (Older daemons listed it as an
   ordinary row; removing it only means the next isolated create pairs it
   again.) Its `RemoteMachine` carries `localRunner: true` *(additive)*, in
   `remoteMachines.list`, the `add` and `refresh` results and
   `remoteMachine:changed`: a client does not offer a marked machine as a
   place to start an agent on, since "This computer" stands for it, and
   still uses the row for the agents that run there. An explicit placement
   on its machine id is honored. Each agent on it gets its own checkout, as
   on any machine.
3. **Use.** Where an isolated create would run on "This computer" (a local
   parent's place, or the "This computer" row of the walk), the backend
   starts and pairs the runner if needed and admits the agent on it as
   `{ target: "remote", nodeId: <runner> }`. A local parent's child starts
   from a [copy of its work](#isolated-sub-agents). Its commits come back on
   its `head` ref.
4. **Lifetime.** The backend starts the paired runner when it starts, and
   reuses a runner that still answers or is still starting; it never starts a
   second one in the same data dir. When the backend stops or closes its links,
   it asks the runner to shut down (`system.shutdown`), and kills a runner it
   started that is still running 20 s later; no runner starts after that. A
   paired row whose credential is gone is removed and the runner is paired
   again. A runner that does not start or pair within 60 s is a
   refusal of that row (`placement-unavailable` `machine-unreachable`, naming
   "This computer (isolated)" and, once paired, its machine id; an empty
   `nodeId` before that), so the walk tries the next row. For 30 s after a
   failed start, isolated creates get the same refusal at once instead of
   another start.

##### Placement across machines

The agent's provider reference must first pass the **launch rules**, before any
write, lease or launch, whatever machine was named. "Marked" is the saved
[remote-compatible](./provider-profiles.md#remote-compatibility) choice. Which
providers each machine offers follows
[the machine's own sign-in, else a remote-compatible profile](./provider-profiles.md#which-providers-a-machine-offers).

| Selected | Marked | Result on a remote machine |
| --- | --- | --- |
| A profile | Yes | Its environment is sent as `profileEnv`. The provider's CLI must be installed there. |
| A profile | No | Refused: `profile-not-remote-compatible`, reason `not-marked` (or `account-folder` when it sets one, or `no-env` when it sets no environment variables). |
| The Default | Yes | Its overrides are sent (a marked Default always has at least one `set` entry). |
| The Default | No | Nothing is sent. The machine's own sign-in runs it, if the provider is detected and not disabled there. A machine whose sign-in is `unknown` is still tried. On a `signed-out` or `auth-failed` one, admission [auto-picks](./provider-profiles.md#remote-auto-pick) the first marked profile of that provider; with none it is refused with `machine-not-signed-in`. |
| A provider without profiles (for example Unsloth) | — | Allowed. Nothing is sent. The model must be on that machine's own list (`model-unavailable` otherwise). |
| Anything, on a [cloud machine](#placement-on-e2b) (E2B, Northflank, Agent37 or Vercel) | — | Must send a `profileEnv` (`cloud-profile-required` otherwise, as today), and a profile or Default must also be marked (which requires at least one `set` entry). The machine's own sign-in never applies, because a cloud machine has no sign-in. A plain Default that cannot run there [auto-picks](./provider-profiles.md#remote-auto-pick) the first marked profile. |

A **machine sign-in launch** is a launch of a bare provider Default reference that
sends nothing (any Default that is not marked `remoteCompatible: true`). Only
these launches get `machine-not-signed-in`.

The same rules apply to every route that starts or switches a remote agent's
provider: `agent.create`, `agent.delegate` (single and [batch](#batch-placement)),
`agent.wakeOrCreate`'s creation branch, `workspace.create`'s `initialAgent`,
[sub-agents of remote agents](#sub-agents-of-remote-agents),
[`agent.setModel`](#switching-a-remote-agents-model) and
[quota failover](./provider-profiles.md#backup-failover), which skips a candidate
the rules refuse. A delegating agent gets the refusal and its message, never a
silent fallback to another account. Pickers for a remote agent mark or hide what
the rules refuse, from the catalog's `remoteCompatible` rows and
`defaultRemoteLaunch`.

`placement.nodeId` names an exposed machine; `os` / `arch` filter. With
`target: "remote"` and no `nodeId`, the backend:

1. keeps machines whose platform matches, whose report lists the provider (a
   machine leaves out providers disabled in its own settings, see
   [enabled providers](../node-link.md#capabilities-report)) as installed (not
   `cli-missing` or `prerequisite-missing`), and that list the requested model
   (or no model was requested);
2. for a launch without a profile, also skips machines whose provider status is
   `signed-out` or `auth-failed`, **except** for a plain Default that has a
   profile marked for remote machines to [auto-pick](./provider-profiles.md#remote-auto-pick):
   it keeps those machines as candidates (step 1 still requires the CLI). A
   launch with a selected profile (any launch that sends `profileEnv`) ignores
   the default account's sign-in status. When a machine sign-in launch with
   nothing to auto-pick has no candidate only because of this step (or the named
   machine is signed out), it fails with `machine-not-signed-in` instead of
   `model-unavailable`;
3. orders those with free capacity by their rank in the
   [ordered machine list](#ordered-machine-list) (a backend without
   `machineOrder: 1`: by fewest running agents, then most recently used);
4. connects on demand, refreshing a stale report first;
5. **after** the machine is chosen, a plain Default whose chosen machine reports
   the provider `signed-out` or `auth-failed` runs the auto-picked profile
   instead, and the agent is created on it. A machine signed in or `unknown`
   runs the Default on its own sign-in. The order among candidates (step 3) does
   not depend on sign-in.

So a machine with no default login but a valid selected profile stays a
candidate, and a profile whose credentials fail does so at launch without
marking the machine's healthy default account `auth-failed`. The tool descriptions and
`ws.help("agent")` discovery are in
[model-platform routing](../model-platform-routing.md#exposed-machines).

##### Ordered machine list

*(Additive, docs first.)* `client.hello.server.capabilities.machineOrder: 1`
means the backend keeps **one user-ordered list of every place it can run
agents** and implements the methods, placement rules and event in this
section. The backend advertises it only together with `remoteMachines: 1`, so
never in [node mode](#node-mode). The flag grants no authority.

**Rows.** The list has one row per:

- exposed machine (`remoteMachines.list`, full daemons and nodes), by `nodeId`,
  except the backend's own [local runner](#local-runners);
- [cloud machine entry](#named-e2b-entries), by `cloudMachineId`;
- the backend itself, the **"This computer"** row (`kind: "local"`), on a
  daemon in regular mode only. An [orchestrator](#orchestrator-mode) has no
  such row, and it cannot be added.

Live [cloud machine rows](#cloud-machine-rows) (one per sandbox) are never rows
of the list: a sandbox takes its entry's rank. Starting, pausing or deleting a
sandbox never changes the list.

```ts
type MachineRole = "auto" | "overflow" | "onRequest";

type MachineOrderRow =
  | { kind: "local"; name: string; role?: MachineRole }                             // "This computer": the backend's host name
  | { kind: "machine"; nodeId: string; name: string; role?: MachineRole }           // RemoteMachine.id / .name
  | { kind: "cloud"; cloudMachineId: string; name: string; role?: MachineRole };    // CloudMachineProvider.id / .name

type MachineOrderKey =
  | { kind: "local" }
  | { kind: "machine"; nodeId: string }
  | { kind: "cloud"; cloudMachineId: string };
```

| Method | Who | Params | Result |
| --- | --- | --- | --- |
| remoteMachines.order | Owner, members | — | `{ order: MachineOrderRow[], strategy?: "order" \| "leastBusy" }` (`strategy` with `machineStrategy: 1`, `role` on each row with `machineRoles: 1`), first row = most preferred; never routes, fingerprints, credentials or state |
| remoteMachines.setStrategy | Owner | strategy (req, `"order" \| "leastBusy"`) | `{ order: MachineOrderRow[], strategy }`; any other value is `-32602`. `machineStrategy: 1` only ([machine strategy](#machine-strategy)) |
| remoteMachines.setRole | Owner | row (req, `MachineOrderKey`), role (req, `MachineRole`) | `{ order: MachineOrderRow[], strategy }`; an unknown `role` or malformed `row` is `-32602`; a `row` not in the current list is `-32602` `order-stale` (data: `{ code: "order-stale", order: MachineOrderRow[] }`). `machineRoles: 1` only ([machine roles](#machine-roles)) |
| remoteMachines.setOrder | Owner | order (req, `MachineOrderKey[]`) | `{ order: MachineOrderRow[], strategy? }` (`strategy` with `machineStrategy: 1`); `order` must name exactly the current rows, each once, else `-32602` `order-stale` (data: `{ code: "order-stale", order: MachineOrderRow[] }`, the current list, so the client can merge and retry); `{ kind: "local" }` on an orchestrator is `order-stale` too |

- **Who.** *Owner* and *members* as for [`cloudMachines.list`](#cloud-machine-methods).
  Others get `-32003`. Agents read the list through their prompt, tool
  descriptions and `ws.agent.machineModels` (below), never through these methods.
- **Default and upkeep.** The backend saves only the user's order; the list is
  derived from it and the live rows, so it survives restarts and every client
  and agent sees the same order. A row the saved order does not name yet is
  appended at the end ("This computer" first, then machines in `addedAt`
  order, then entries in creation order); a removed machine or entry leaves the
  list, and the others keep their relative order. A backend that never saved
  an order lists "This computer", the machines, then the entries, so nothing
  changes until the user reorders. A saved order without "This computer" (one
  saved while the daemon ran as an orchestrator) gets it back first. A revoked
  or unreachable machine keeps its row until it is removed.
- **Event.** `remoteMachine:changed` carries `{ order: MachineOrderRow[] }`
  (plus `strategy` with [`machineStrategy: 1`](#machine-strategy))
  after each change of the list: `setOrder`, `setStrategy`, an exposed machine added or
  removed, a cloud entry created, renamed or removed. For an add or remove the
  `{ machine }` / `{ machineId, removed: true }` (or `cloudMachine:changed`)
  event comes first, then the `{ order }` one. Like the other variants it goes
  to owner connections only; a member reads `remoteMachines.order` again when
  it needs the list. Clients ignore a `remoteMachine:changed` payload with
  neither `machine` nor `machineId`, as older clients already do.
- **Routing.** Both methods are daemon-global, take no `workspaceId` and are
  [excluded from workspace routing](../workspace-routing.md#excluded-methods-and-variants).
  `remoteMachines.list` and `cloudMachines.list` rows are unchanged; clients
  read the order from `remoteMachines.order`.

**Placement walks the list.** Where a placement is resolved, the precedence on
every create route (`agent.create`, single and [batch](#batch-placement)
`agent.delegate`, `agent.wakeOrCreate`'s creation branch, `workspace.create`'s
`initialAgent`, specialists) is:

1. an **explicit** `placement`: one with `nodeId` or `cloudMachineId`, or
   `target` `"local"`, `"e2b"` or `"cloud"`. It is honored and never falls back;
2. otherwise the placement is **open**: none at all, or only `os`, `arch` and
   `target: "remote"`. Its constraints are the platform, `target: "remote"`
   (exposed machines only) and the provider and model of the create. Then:
   1. **the parent's place first**, when an agent creates the sub-agent and its
      own place satisfies the constraints: a **local** parent's sub-agent runs
      on the backend when "This computer" matches the platform, has the
      provider enabled and `target` is not `"remote"`; a
      [remote agent](#sub-agents-of-remote-agents)'s sub-agent runs on its
      machine when placement there passes (as `{ target: "remote", nodeId:
      <the parent's>, os?, arch? }`); a cloud parent's sub-agent with no
      constraints shares its sandbox;
   2. else **the ordered list**: the backend walks it in the
      [strategy](#machine-strategy)'s order and uses the first row that can run
      the agent now and matches the constraints.

The walk is **synchronous**: it decides only on what admission can know at
create time, and the first row that passes admission ends it. Each machine or
cloud row is admitted exactly as an explicit placement on it would be
(`{ target: "remote", nodeId }` or `{ target: "cloud", cloudMachineId }`),
with the full [launch rules](#placement-across-machines), including
remote compatibility and the profile [auto-pick](./provider-profiles.md#remote-auto-pick).

| Row | Passes admission when |
| --- | --- |
| "This computer" | The provider is enabled on this backend. It is never skipped for capacity (there is no local create-time capacity refusal). |
| Exposed machine | Placement on that `nodeId` passes: platform, provider installed, sign-in or a profile, model listed, free capacity, reachable. |
| Cloud entry | Placement on that `cloudMachineId` passes: the entry is configured with a key, the provider is in its `agentProviders`, and the launch rules for a cloud machine pass (a marked profile or Default that sends a set variable, or one the auto-pick finds). The model is not checked: the sandbox reports it only after it starts. |

A cloud row means "start a new sandbox for this agent" exactly as
`placement: { target: "cloud", cloudMachineId }`; the entry's position is the
user's cost control. A later asynchronous start failure (a sandbox quota, a
missing template, `node-checkout-failed` …) is reported on the agent as today
(`placementError`) and is **not** retried on another row.

**When no row passes.** Admission fails before any write with the refusal of
the **most preferred row that refused**, unchanged (`model-unavailable`,
`machine-not-signed-in`, `cloud-profile-required`, `profile-not-remote-compatible`,
`placement-unavailable` …, with that error's own `machines[]` when it has
one). When "This computer" is eligible in the walk (not excluded by
`onRequest`) and its provider is disabled, it is passed over and adds no
refusal; if nothing else passes or refuses in that case, the create goes on
locally and fails as a local create with a disabled provider does today. When
the walk has no eligible row at all — an [orchestrator](#orchestrator-mode)
with nothing added, or any host whose rows are all excluded by `onRequest`
([machine roles](#machine-roles)) on an unconstrained open placement —
admission fails with `-32602` `placement-unavailable` reason
`no-agent-machine` (or `no-isolated-place` when `isolated: true`) and never
falls back locally to a role-excluded "This computer" row. On an empty
orchestrator list, the message is "Add a machine under Settings → Machines;
agents on this backend only run on other machines."

**Open placement constraints.** In the walk, a row whose platform does not
match `os` / `arch` is passed over: "This computer" by its own platform, a
machine by its report (admitted as `{ target: "remote", nodeId, os?, arch? }`).
A cloud entry is passed over when `os` or `arch` is given, because a sandbox
reports its platform only after it starts. `target: "remote"` keeps exposed
machines only, in the list order ("This computer" and cloud entries are
skipped, as before); the backend's [local runner](#local-runners), which the
list does not name, stays a candidate after them. When no row passes, the refusal is the first one met, and
the parent's place counts as the first row tried. These rules apply on a
regular backend too.

##### Machine strategy

*(Additive, docs first.)* `client.hello.server.capabilities.machineStrategy: 1`
means the backend keeps a **strategy** beside the ordered list and implements
`remoteMachines.setStrategy`. It is advertised only together with
`machineOrder: 1`, on a regular daemon and on an orchestrator alike.

| Strategy | The walk (precedence step 3) and `target: "remote"` without `nodeId` use |
| --- | --- |
| `order` (default) | The user's order, as above. |
| `leastBusy` | The same rows, ranked by load at create time; ties keep the user's order. |

The strategy changes only the **order** the rows are tried in. Admission of
each row, the `nodeId`, `cloudMachineId`, `target: "local"` and parent rules,
and the agent-facing lists (always in the user's order) do not change. When no
row passes, the refusal reported is that of the **first row tried** that
refused: the most preferred one under `order`, the least busy one under
`leastBusy`. A backend that never saved a strategy uses `order`.
`remoteMachines.order` and `setOrder` return it, and the
`remoteMachine:changed` `{ order }` event carries it as `strategy` after each
`setStrategy` and with every later list change.

**Load of a row.** Each figure is a percentage; a missing one is left out:

1. **Slots:** `(runningAgents − reclaimableAgents) × 100 / agentCap` (0 or less
   counts as 0; an `agentCap` of 0 is 100).
2. **Memory:** `memoryUsedBytes × 100 / memoryTotalBytes`.
3. **CPU:** `loadAveragePercent`, else `cpuPercent`.

The row's **pressure** is the largest of these, its bottleneck. A row is
**busy** when its pressure is 90 or more, or its free memory
(`memoryTotalBytes − memoryUsedBytes`) is below the smaller of 10 % of the total
and 2 GiB.

"This computer" uses its own registry and host sample (the `local` shape of
[`remoteMachines.models`](#machine-model-lookup)). An exposed machine uses its
cached report while it is connected and the report has `resources`
(`MachineModels.load`), with `runningAgents` raised to this backend's attached
agents. Otherwise its load is **unknown**.

**Rank.** Rows go in four groups, each kept in the user's order on ties:

1. known load, not busy, by pressure in steps of 10 points (0-9, 10-19, …),
   so small swings do not reorder close rows, then by slots in use (so rows
   with the same host figures spread agents);
2. unknown load;
3. cloud entries: each agent there gets a new, idle sandbox, so a cloud
   entry goes before a machine that is already busy;
4. busy, by pressure, then by slots in use.

A user who wants cloud machines used only as a last resort keeps the
`order` strategy with the entries at the bottom, or sets their role to
`onRequest` ([machine roles](#machine-roles)). A full "This computer" is
busy, not skipped: it is still never refused for
capacity, so it ends the walk when every row before it refuses.

##### Machine roles

*(Additive, docs first.)* `client.hello.server.capabilities.machineRoles: 1`
means the backend keeps a per-row **role** beside the ordered machine list and
implements `remoteMachines.setRole`. It is advertised only together with
`machineStrategy: 1` and `machineOrder: 1`, on a regular daemon and on an
orchestrator alike.

| Role | Default for | Automatic placement behavior |
| --- | --- | --- |
| `auto` | `"local"` ("This computer"), `"machine"` (exposed machines) | Eligible for general automatic placement. |
| `overflow` | `"cloud"` (cloud machine entries) | Under `leastBusy`, tried after non-busy and unknown-load `auto` rows and before busy rows (burst). Under `order`, follows the user's list order alongside `auto`. |
| `onRequest` | None (opt-in) | Skipped by unconstrained automatic placement under both `order` and `leastBusy`. Included when placement constrains the platform (`os` or `arch`), and always honored by explicit placement (`nodeId`, `cloudMachineId`, `target: "local"`, `"cloud"`, `"e2b"`). |

- **Defaults and upkeep.** A row with no saved role uses the default for its
  kind, so an existing host's `leastBusy` and `order` behavior is unchanged
  until the owner sets a role. Removing a machine or cloud entry drops its
  saved role, so adding it again starts at its default.
- **Ranking under `order`.** Unconstrained open placements walk `auto` and
  `overflow` rows in their stored list order and skip `onRequest` rows. When
  placement constrains `os` or `arch`, `onRequest` rows are appended after all
  `auto` and `overflow` rows in their relative list order (cloud entries remain
  passed over whenever `os` or `arch` is given).
- **Ranking under `leastBusy`.** Each role keeps the user's list order on ties.
  Unconstrained open placements exclude `onRequest` rows and rank the rest in
  seven groups:
  1. `auto` non-busy (known load, by pressure in 10-point steps then slots in
     use; an `auto` cloud entry ranks at pressure 0, slots 0);
  2. `auto` unknown load;
  3. `overflow` non-busy machines and local (by pressure in 10-point steps then
     slots in use);
  4. `overflow` unknown load machines;
  5. `overflow` cloud entries (a fresh, idle sandbox each — bursts before busy
     machines);
  6. `auto` busy (by pressure then slots in use);
  7. `overflow` busy (by pressure then slots in use).
  When placement constrains `os` or `arch`, `onRequest` rows are appended in
  the same load order (non-busy, unknown load, busy; cloud entries remain
  passed over whenever `os` or `arch` is given), so dedicated runners (for
  example local Macs reserved for macOS work) match platform requests and
  load-balance among themselves.
- **When all rows are `onRequest`.** `remoteMachines.setRole` allows setting
  every row — including `"local"` on a regular daemon — to `onRequest`. On an
  unconstrained open placement, role filtering leaves zero eligible rows;
  admission fails before any write with `-32602` `placement-unavailable` reason
  `no-agent-machine` (or `no-isolated-place` when `isolated: true`), and the
  disabled-provider local fallback in **When no row passes** never reintroduces
  a role-excluded `"local"` row. Platform-constrained placement (`os` /
  `arch`), explicit placement (`nodeId`, `cloudMachineId`, `target: "local"` /
  `"cloud"` / `"e2b"`), and parent inheritance are unaffected.
- **Unconstrained `target: "remote"` without `nodeId`.** Skips `onRequest`
  exposed machines (and skips the backend's local runner when `"local"` has
  role `onRequest`). When `os` or `arch` is given, `onRequest` machines are
  included.
- **Parent inheritance and explicit placement.** Unchanged: a sub-agent whose
  parent already runs on an `onRequest` runner inherits that runner when it
  satisfies the sub-agent's constraints, and an explicit `nodeId`,
  `cloudMachineId`, or `target: "local"` always targets that runner regardless
  of role.
- **Workspace homes.** On an orchestrator, automatic home fallback prefers
  non-`onRequest` rows before falling back to `onRequest`.
- **Event.** `remoteMachines.setRole` announces `remoteMachine:changed`
  `{ order, strategy }` with each row's current `role`.

**Shown to models in order.** The agent-facing machine lists (system prompt,
tool descriptions, `ws.help("agent")` and `remoteMachines.models` /
`ws.agent.machineModels`) follow the list order, numbered from 1, and include
cloud entries; "This computer" is not listed and not counted
([model-platform routing](../model-platform-routing.md#exposed-machines)).

##### Switching a remote agent's model

`agent.setModel` on a remote agent may change the model, the provider, or both,
including to a profile reference or another base provider. It is accepted when
all of these hold, judged on the agent's machine's cached
[capabilities report](../node-link.md#capabilities-report) without connecting:

1. the target reference passes the
   [launch rules](#placement-across-machines): a marked profile, a Default
   (marked, or unmarked on the machine's own sign-in), or a provider without
   profiles;
2. the machine's report lists the target base provider (it omits providers
   disabled in the machine's own settings) as usable under the placement
   rules: installed (not `cli-missing` or `prerequisite-missing`), and for a
   target without profile environment also not `signed-out` or `auth-failed`;
3. the machine lists the model, under the same alias rule as placement; the
   `"default"` sentinel skips this check.

The provider must still be selectable (registered, enabled, a resolvable
profile) and own the model (§5.5). The cross-provider availability gate does
not apply: the backend's own install and sign-in do not matter, because step 2
judges the machine instead. On success the result and the
`agent:updated` event are unchanged. The current turn finishes on the old
configuration. The next turn stops the agent's provider process on the machine
and starts it again **on the same machine**, in the same checkout, with the new
provider, model and profile environment, replaying the Intent history like a
local [switch](./provider-profiles.md#agent-state-switches-and-replacement). A
remote agent never moves to another machine. If that start fails, the failure
surfaces as any remote start failure does.

Refusals are `-32602` and change nothing:

- `profile-not-remote-compatible` when the launch rules refuse the target;
- `machine-not-signed-in` when the target is a
  [machine sign-in launch](#placement-across-machines) and the machine's report says the provider is `signed-out` or `auth-failed`;
- `model-unavailable` when the provider is not usable on the agent's machine or
  the model is not listed; `machines` holds only the agent's machine;
- `placement-unavailable` with reason `machine-unknown` or `machine-revoked`
  when the agent's machine is no longer exposed.

`remote-model-change-unsupported` is no longer returned by `agent.setModel`. It
remains a start-path safety net: a remote start whose provider or model changed
by any route other than a validated `agent.setModel` or
[quota failover](./provider-profiles.md#backup-failover) fails with a message
starting `remote-model-change-unsupported:`. Quota failover is the other
accepted switch, and it too picks only candidates the launch rules allow. A switch or
failover that still reaches the machine on a provider disabled there (its
settings changed after the cached report) is refused by the machine with
`node-provider-unavailable` before any process starts, and surfaces as a remote
start failure.

##### Ending a remote agent for good

`agent.delete`, `agent.retire`, `workspace.retire`, `workspace.delete` and
`remoteMachines.remove` with `stopAgents: true` end a remote agent for good.
Each sends the agent a [final stop](../node-link.md#final-stop-nodeprotocol-9)
instead of a plain stop:

1. The backend durably records the pending final stop, in the same
   transaction that retires or deletes the session.
2. The machine stops the agent's script runs and provider, and makes a final
   push of `head` and `wip` (at most 60 s). The backend accepts that push while
   the record exists, into the workspace's repository, even though the session
   or workspace worktree is already gone.
3. The machine removes the agent's checkout, then acknowledges.
4. The backend drops the record only after the acknowledgement, or after 7
   days without one. It drops the agent's lease row with it for a delete or a
   machine removal; after a retire the lease row stays, so a restored agent
   can launch again: with no checkout on the machine, its launch checks out
   its saved `head` ref (else its base) and restores the `wip` changes on top
   ([relaunch without a checkout](../node-link.md#relaunch-without-a-checkout)). The agent's
   `refs/intent/ws/<workspaceId>/agents/<agentId>/{base,head,wip}` refs stay,
   and so do its `unapplied/<sha>` refs: when a relaunch cannot apply the saved
   `wip`, the machine first pins it there (create-only) and only then starts the
   agent's first turn, whose notice names that ref.

The methods' results and errors are unchanged. Apart from
`remoteMachines.remove`, which waits for the acknowledgements as above, they
return without waiting for the machine. A machine that is offline is redialed
with the usual backoff and gets the final stop after it binds, also after a
backend restart; at that bind an agent whose session is retired or deleted is
stopped for good, never resumed. At each nodeProtocol 9 bind the machine also
removes checkouts of agents the backend no longer records, including a retired
agent with no pending final stop. On a machine below
nodeProtocol 9 the agent is stopped, its work is pushed on a best-effort
basis (the backend accepts the push for 120 s after the acknowledgement), and
its checkout stays until that machine is updated and binds again. The machine
removes the checkouts of a credential that is no longer active on it (revoked
or unknown) at revoke, at bind and at startup, never another active
credential's.

##### Prepared checkout

On a link that negotiated nodeProtocol 10, a remote agent's checkout is
[prepared](../node-link.md#prepared-checkout-nodeprotocol-10) like the
backend's worktree: every submodule populated in the workspace worktree is
checked out at the commit checked out there (its `HEAD`, which may be ahead of
the gitlink or exist only on the backend), and the workspace's setup script
runs on the machine before the agent starts. The agent's own submodule commits
and edits come back as per-submodule `head` and `wip` refs in each submodule's
repository; nothing is merged automatically.

Placed agents gain two members:

```ts
interface RemoteSubmodulePin { path: string; commit: string } // path from the superproject root

interface RemoteSetupStatus {
  state: "pending" | "running" | "completed" | "failed" | "skipped";
  exitCode?: number;
  error?: string;              // "<code>: <detail>", e.g. "node-setup-timeout: …"
  startedAt?: string;          // UTC RFC 3339
  finishedAt?: string;
  output?: string;             // detail reads only: the last 256 KiB of checkout and setup output
  outputTruncated?: boolean;   // detail reads only: earlier output was dropped
}
```

- `AgentLite.submodules: RemoteSubmodulePin[]` is on detail reads only. It lists the
  pins captured at creation, parents first, and is empty when the worktree had
  no populated submodule.
- `AgentLite.setup?: RemoteSetupStatus` is on detail reads, `agent.list` rows and the
  agent channel rows and deltas (rows omit `output` and `outputTruncated`). It is
  absent until the first protocol 10 launch. `pending` means the machine is
  preparing the checkout, `running` that the script runs; while
  `effectiveIsolation` is `pending` a client can show "Preparing checkout" or
  "Running setup". `skipped` means the workspace has no setup script.
- The backend publishes `agent:updated` on every `state` change and, while
  output arrives, at most once every 2 s. A failed setup does not set
  `placementError`: the agent still starts, and its first turn carries the
  setup-failure notice. A failed checkout sets `placementError`
  `node-checkout-failed` as before.
- A submodule populated in the agent's checkout that is not one of the
  checkout's pins (the setup script initialized it on the machine, for example
  from the submodule's own remote, or an earlier session did) is not carried:
  its commits and edits are not sent back. On a prepared-checkout launch
  (nodeProtocol 10), after setup, the machine checks the checkout at every
  launch, also for a sub-agent that shares it. When it finds such a submodule,
  the agent's first turn of that launch carries a notice naming it ("packages/ios
  was populated on this machine (by the setup script or an earlier session), not
  carried from the backend; changes there won't be sent back to the backend"),
  and the agent's own `ws.workspace.details().setupStatus` lists it as
  `unsentSubmodules: string[]` (paths from the superproject root, top-most
  only). Neither is set when every populated submodule is a pin.
  `unsentSubmodules` is agent-facing only: it is not a `RemoteSetupStatus`
  member and is not on the backend's agent rows.
- A failed setup can [run again](#retrying-a-remote-agents-setup) in the
  kept checkout (nodeProtocol 22).
- `setup` describes the agent's checkout on its machine, never the backend
  worktree. The workspace's own `setupStatus` and `workspace:setup:*` events
  are unchanged.

When the worktree has populated submodules, the create `notice` (copied by
delegate and wakeOrCreate) adds that uncommitted changes inside submodules are
not carried either, and when the workspace has a setup script, that it runs on
the machine before the agent starts.

**Older machines.** A workspace whose worktree has a populated submodule or
that has an effective setup script needs nodeProtocol 10. Placing an agent of
such a workspace on a machine whose link negotiates below 10 fails `-32602`
`machine-update-required` with `update: "machine"` and
`reason: "prepared-checkout"`, before any write; this covers `agent.create`,
`agent.delegate`, `agent.wakeOrCreate`'s creation branch and
[inherited sub-agent placement](#sub-agents-of-remote-agents). For
`workspace.create`'s initial agent the check runs once the worktree exists:
the workspace is created and the create reports the `launch-failed` error
above, with `cause.code` `remote-launch-failed` and the
`machine-update-required` message as `cause.message` (also the agent's
`placementError.detail`). The message reads "Update Intent on <machine> to run agents for this
workspace: it has submodules or a setup script." An agent created this way
whose machine later links below 10 does not start: it gets
`placementError.code` `machine-update-required`. Agents created before the
backend supported nodeProtocol 10 have no pins, omit `submodules` and `setup`,
and keep running as before on every link. Workspaces that need neither run on
every supported link.

##### Retrying a remote agent's setup

A failed setup can run again in the agent's kept checkout, on a machine whose
link negotiates nodeProtocol 22 ([setup retry](../node-link.md#setup-retry-nodeprotocol-22)).
The agent keeps its checkout, session and work; it is not recreated.

```ts
// agent.retrySetup
interface AgentRetrySetupParams { workspaceId: string; agentId: string }
interface AgentRetrySetupResult {
  agentId: string;
  setup: RemoteSetupStatus;      // row form: state "running", startedAt
}
```

`server.capabilities.remoteSetupRetry: 1` gates it; older daemons answer
`-32601`. `agent.retrySetup` runs a script on the machine, so it is on neither
the collaborator nor the member allowlist: only the owner (a host
administrator) may call it; members and guests are refused `-32003`. It is allowed when the
agent's `setup.state` is `failed` (any `exitCode` or `error` code), or
`running`: the backend keeps no record of which run is a retry, so for
`running` the machine decides (it joins a retry under way, and refuses a
first run that has not settled as `agent-not-running`). The backend
resolves the setup script again with the launch rule, so a script fixed since
the launch runs. The reply comes once the machine has started the script;
progress and the result then follow as for the first run: `agent:updated` with
`setup.state` `running`, the new output (the stored output starts over), then
`completed` or `failed`. A call while a retry of that agent runs starts
nothing and answers with that run's status.

Refusals are `-32602` with `data.code`. The backend checks in this order, and
answers the first that applies before anything reaches the machine: not
remote, shared checkout or home, state, the turn rule, the machine's link,
the setup script; then the machine's own checks run.

| Code | When |
| --- | --- |
| `setup-retry-not-remote` | The agent is not a remote agent with a prepared checkout (no `setup`) |
| `setup-retry-shared-checkout` | The agent works in another agent's checkout (retry that agent's setup), or in a workspace home (a home's setup is not retried this way) |
| `setup-retry-not-failed` | `setup.state` is `pending`, `completed` or `skipped`, or the machine runs no retry for a `running` one |
| `agent-busy` | A user's call while the agent runs a turn (outside a turn, a call while a retry runs joins it); retry when the turn ends |
| `machine-update-required` | The link negotiates below 22; data `{ update: "machine", reason: "setup-retry" }` |
| `setup-retry-no-script` | The workspace has no setup script now, so there is nothing to run |
| `agent-not-running` | The agent does not run on its machine now, or is still starting; send it a message, then retry once that turn ends |

The machine's own refusals map to the same codes, with the machine's detail in
the message: `node-setup-retry-not-running` is `agent-not-running`,
`node-setup-retry-shared` is `setup-retry-shared-checkout` and
`node-setup-retry-not-failed` is `setup-retry-not-failed`. No link, or no
reply within 10 s, is `-32603` `machine-unreachable`, for the user's call and
the agent's alike; a run that started anyway still reports through
`agent:updated`.

**The agent's own retry.** A remote agent calls `ws.workspace.retrySetup()` for
its own checkout, during its turn (the turn rule above does not apply). The
call is forwarded to the backend, which runs the same checks with the agent
as the caller and answers the forwarded call with the started run (the
result's `setup`, `{ state: "running", startedAt }`). The machine then waits
for the run to finish within the `workspace_api` call's timeout (30 s by
default) less 5 s, and replaces that answer with:

```ts
// ws.workspace.retrySetup() → SetupRetryOutcome
interface SetupRetryOutcome {
  state: "running" | "completed" | "failed";
  exitCode?: number;
  error?: string;                // "<code>: <detail>"
  startedAt?: string;
  finishedAt?: string;
  output?: string;               // the last 4 KiB of this run's output
}
```

`state: "running"` means the wait ended first (at once when the timeout is
5 s or less); calling it again waits for the same run. `ws.workspace.details().setupStatus` follows the run. A refusal
is the error message with the codes above. A local agent's call fails
`setup-retry-not-remote`. The call is not in the `workspace_api` tool
description (only a remote agent can use it): a remote agent on a protocol 22
link finds it in `ws.help("workspace")`, and the first-turn setup-failure
notice names it.

##### Forge token for remote agents

On a link that negotiated nodeProtocol 15, the backend passes the GitHub token
it already resolves to the machine, in memory
([forge token on the machine](../node-link.md#forge-token-on-the-machine-nodeprotocol-15)).
No method, setting or result member is added; the existing
`sourceControl.github.exposeGitCredentialToChildren` setting (default on) also
gates it.

- **Every remote agent** gets the token as `GH_TOKEN`, so `gh` works on the
  machine.
- **A top-level agent** (`isSubAgent: false`) of a GitHub workspace also gets
  `origin` set to the workspace's GitHub repository, the workspace branch as
  its upstream (on an agent-local branch) and a credential helper, so
  `git push` and `gh pr create --head <branch>` work. This includes the initial
  agent of a workspace started on a cloud machine. All top-level remote agents
  of a workspace push to the same branch; a second writer pulls or rebases
  after a non-fast-forward reject, and the backend's worktree is not updated.
- **A sub-agent** has no credential helper, and hands its work back through
  its refs as before. On a link below 17 its own checkout has no `origin`; one that shares a
  top-level agent's checkout sees that checkout's `origin` and upstream. On a
  nodeProtocol 17 link its `git fetch origin` goes through the backend, which
  refreshes from GitHub first, so `origin/<branch>` matches GitHub at the last
  successful refresh; its
  `git push` to the workspace repository is refused
  ([sub-agent fetch](../node-link.md#sub-agent-fetch-through-the-backend-nodeprotocol-17)).
  It is told to use `gh` for reads only. This
  is a convention only: the token is not read-only, and nothing stops a
  sub-agent that pushes or writes with it.
- The token is the backend's full token. The model can read it from the
  provider's environment for the agent's lifetime.
- On a link below 15, or with no token, remote agents get no `GH_TOKEN`, as
  before. In a workspace whose `origin` is not on GitHub, they get `GH_TOKEN`
  but no `origin`.

The machine answers a `forgeToken` frame it cannot accept with the fixed code
`forge-token-invalid`. It is a link reply code, not a public error: no method
returns it.

##### GitLab token for remote agents

On a link that negotiated nodeProtocol 24, the backend also passes its GitLab
token for the bound instance to the machine
([GitLab on the machine](../node-link.md#gitlab-on-the-machine-nodeprotocol-24)),
gated by `sourceControl.gitlab.shareTokenWithRemoteMachines` (default on).

- **Every remote agent** gets `GITLAB_TOKEN` and `GITLAB_HOST` (the
  instance, gitlab.com included), so `glab` works on the machine.
- **A top-level agent** of a workspace whose `origin` is on the bound GitLab
  instance gets `origin`, the workspace branch as its upstream and a credential
  helper for that instance only, so `git push` and
  `glab mr create --source-branch <branch>` work.
- **A new checkout** is seeded from the GitLab default branch with that token,
  so private GitLab repositories seed too.

##### Commit identity for remote agents

Every remote agent, sub-agents included, commits with the `user.name` and
`user.email` the backend's git config resolves for the workspace's checkout at
each launch
([commit identity](../node-link.md#commit-identity)). The machine sets them as
`GIT_AUTHOR_*` and `GIT_COMMITTER_*` in the agent's environment only. When the
backend resolves no identity, nothing is set, and a commit fails or falls back
to the machine's own git identity. No method, setting or result member is added, and a machine
from before starts its agents as before.

<a id="cloud-machines-e2b"></a>

##### Cloud machines

A *cloud machine* is a remote machine that the backend starts itself, with a
key that the backend owner saved in a [named entry](#named-e2b-entries). Each
entry has a *cloud provider* (`provider`): an [E2B](https://e2b.dev) entry
starts sandboxes, a [Northflank](#cloud-machines-on-northflank) entry
starts Northflank services, an [Agent37](#cloud-machines-on-agent37) entry
starts Agent37 instances, and a [Vercel](#cloud-machines-on-vercel) entry
starts Vercel sandboxes. This section calls each one a *sandbox* unless a
rule names the provider. Each
sandbox runs a normal intentd daemon with a fresh identity and is used as an
exposed machine over the unchanged
[executor link](../node-link.md#cloud-machines). The backend creates one
sandbox for each agent placed with `target: "e2b"` or `"cloud"`, top-level or sub-agent;
that agent's sub-agents share it unless they are given another
[placement](#sub-agents-of-remote-agents). The sandbox pauses when it is idle and is deleted when its agent
ends for good.

`client.hello.server.capabilities.cloudMachines: 1` means the backend
implements the methods, placement, fields, event and errors in this section.
The backend advertises it only together with `remoteMachines: 1`, so never in
[node mode](#node-mode). Without it, `target: "e2b"` is `-32602`
`invalid-params`, and a client shows no cloud machine. The flag grants no
authority.

###### Cloud machine methods

| Method | Who | Params | Result |
| --- | --- | --- | --- |
| cloudMachines.configure | Owner | cloudMachineId? (the entry to update; omit to create one), name? (1-64 UTF-8 bytes; required to create a new entry), provider? (`CloudProviderKind`; default `"e2b"` on create; on update it must equal the entry's provider), apiKey? (secret: an E2B API key, a Northflank API token, an Agent37 API key, or a Vercel access token; required to create an entry unless `apiKeyFrom` is given), apiKeyFrom? (the `cloudMachineId` of another entry of the same provider whose saved key this entry copies), size? (one of the entry's `sizes`; default `"4x8"`), idlePauseMinutes? (1-1440, default 10), pausedDeleteDays? (1-30, default 7), validateOnly? (boolean, default false); E2B only: templateProject? (E2B project slug that publishes the templates; default Intent's E2B project); Northflank only ([settings](#northflank-entries)): projectId? (required to create), plans?, image?, diskGiB?; Agent37 only ([settings](#agent37-entries)): instanceType?, region?, diskGiB?; Vercel only ([settings](#vercel-entries)): teamId? (required to create), projectId? (required to create), image? | `{ provider: CloudMachineProvider }`; creates or updates one entry ([which entry](#named-e2b-entries)); with `apiKey` or `apiKeyFrom`, tests the key with one provider read before it saves anything; an omitted member keeps its saved value. A member of the other provider is `-32602` `invalid-params`. With `validateOnly: true` it saves nothing and emits no event ([validation](#cloud-machine-methods)) |
| cloudMachines.list | Owner, members | — | `{ providers: CloudMachineProvider[], machines: RemoteMachine[], providerKinds?: CloudProviderKind[], diskSettings?: Partial<Record<CloudProviderKind, CloudDiskSetting>> }`; `providers` are the entries, in creation order; `machines` are the live cloud machines of every entry, each with `cloud`; `providerKinds` (only with `cloudMachineProviders: 1`) are the providers this backend can configure, in the order a client offers them, for example `["e2b", "northflank", "agent37", "vercel"]`; `diskSettings` (only with `cloudMachineProviders: 1`) holds the [disk setting](#disk-setting) of each kind whose entries take `diskGiB`; a member sees only the machines of workspaces they can manage; never returns a key |
| cloudMachines.remove | Owner | cloudMachineId? (the entry; default `"e2b"`), provider? (`CloudProviderKind`; when given, it must equal the entry's provider), stopAgents? (boolean, default false) | `{ ok: true, unconfirmedStops: string[] }`; removes one entry; with any sandbox of that entry (running or paused) and no `stopAgents: true` fails `-32602` `machine-in-use` with `runningAgents`; with `stopAgents: true` sends each agent on that entry's sandboxes a final stop, waits at most 90 s, then deletes those sandboxes (on Northflank, each service with its volume; on Agent37, each instance with its disk; on Vercel, each sandbox with its snapshots), their machine rows, the entry and its key ([removing an entry](#named-e2b-entries)); an id that names no entry is a no-op, and a `provider` that is not the entry's is `-32602` `invalid-params` |
| cloudMachines.pause | Owner, starter | machineId (req) | `{ machine: RemoteMachine }`; pauses the sandbox now; while an agent on it has a running turn fails `-32602` `machine-in-use` with `runningAgents`; an already paused sandbox is returned unchanged |
| cloudMachines.kill | Owner, starter | machineId (req) | `{ ok: true, unconfirmedStops: string[] }`; sends each agent on the sandbox a final stop (resuming a paused sandbox first), waits at most 90 s, then deletes the sandbox and its machine row even when stops are unconfirmed |

- **Who.** *Owner* is the local UDS seat or a WSS connection with the owner
  token. *Members* are [shared-host members](./shared-host-membership.md#member-execution-and-safe-host-reads),
  who can also place agents on cloud machines: their agents spend the owner's
  E2B, Northflank, Agent37 or Vercel account, with no per-person cap. *Starter* is the principal in
  `cloud.startedBy`: the caller of the placing method, or for a placement made
  by an agent the person behind its chain
  ([who pays](#who-pays-for-a-sandbox-an-agent-starts)). Others get `-32003`.
  Guests get none of these methods.
- **Validation.** `configure` with `validateOnly: true` tests the given key
  (or else the entry's saved one; with neither it fails
  `cloud-machine-unavailable` reason `not-configured`) and checks that what the
  entry starts exists (E2B: the template
  `<templateProject>/intent-node-<size>:<intentdVersion>`; Northflank: the
  project, the plans and the image; Agent37: the
  [template import](#agent37-entries); Vercel: the team, the project and the
  [image](#vercel-entries)), then returns the entry as it would be
  saved, with `state: "ready"`. Any failed test is an error, never a result: a
  rejected key is `key-rejected`, a missing template or image
  `template-missing`, a provider failure `api-error`, on Northflank and Vercel also
  `project-missing`, and on Northflank, Agent37 and Vercel also `permission-denied`
  (all `cloud-machine-unavailable`). A normal save runs the same tests first.
- **Unknown machine.** A `machineId` that names no cloud machine is `-32602`
  `not-found` for `pause` and `kill`.
- **Unconfirmed stops.** `unconfirmedStops` lists the agent ids whose final
  stop was not acknowledged in time. Their pushed `head` and `wip` refs stay;
  work they did not push is lost with the sandbox. Unlike
  `remoteMachines.remove`, which keeps the machine and fails `-32603` when stops
  go unconfirmed, `kill` and `remove` delete the sandbox anyway: a sandbox costs
  money while it runs, and a broken one must still be removable.
- **Key.** An E2B API key belongs to exactly one E2B project; an entry's
  sandboxes run in that project, under its plan and limits. A Northflank
  entry's key is an API token, and its services run in the entry's
  `projectId`. An Agent37 entry's key is an Agent37 API key (`sk_live_…`),
  and its instances run in the Agent37 workspace that owns the key. A Vercel
  entry's key is a Vercel access token with access to the entry's `teamId`,
  and its sandboxes run in the entry's `projectId`. A NoMac entry's key is a
  NoMac API key (`nmk_…`), and its Macs and drives belong to the key's
  account. All are
  kept the same way, as `apiKey`. The backend keeps
  each entry's key in its secret store under `cloudMachines.<cloudMachineId>.apiKey`
  (`cloudMachines.e2b.apiKey` for the entry `"e2b"`). An entry holds only this
  reference; `apiKeyFrom` copies the other entry's key into the new account, so
  removing either entry never removes the other's key. A key never appears in a
  result, event, log, `Debug` output, error or the sandbox.
- **Routing.** The methods are daemon-global, take no `workspaceId` and are
  [excluded from workspace routing](../workspace-routing.md#excluded-methods-and-variants).

```ts
type CloudProviderKind = "e2b" | "northflank" | "agent37" | "vercel" | "nomac"; // open: clients skip an entry whose kind they do not know

interface CloudMachineProvider {               // one named entry
  id: string;                              // the cloudMachineId: "e2b", "e2b-<12 lowercase hex>", "northflank-<12 lowercase hex>", "agent37-<12 lowercase hex>", "vercel-<12 lowercase hex>" or "nomac-<12 lowercase hex>"
  provider: CloudProviderKind;             // the cloud provider kind
  name: string;                            // the entry's name, for example "E2B" or "Team project"
  state: "ready" | "key-rejected" | "unreachable"; // result of the last provider call
  template: string;                        // what the backend starts: the E2B template "<templateProject>/intent-node-<size>:<intentdVersion>", the Northflank image "<image>:<intentdVersion>", the Agent37 template "intent-node-<intentdVersion, dots as hyphens>", the Vercel image "<image>:<intentdVersion>", or on NoMac the intentd version "<intentdVersion>" every Mac installs
  templateProject?: string;                // E2B only: project slug that publishes the templates
  agentProviders: string[];                // base provider ids whose CLIs the templates or image install, for example "claude-code"
  sizes: CloudMachineSizeInfo[];           // sizes this entry can start, smallest first
  size: CloudMachineSize;                  // the size new sandboxes use
  idlePauseMinutes: number;
  pausedDeleteDays: number;
  configuredAt: string;
  checkedAt?: string;                      // last successful provider call
  northflank?: NorthflankEntrySettings;    // Northflank only
  agent37?: Agent37EntrySettings;          // Agent37 only
  vercel?: VercelEntrySettings;            // Vercel only
}

type CloudMachineSize = "2x4" | "4x8" | "8x16" | "16x32" | "4x16" | "4x32" | "6x10"; // <vCPU>x<GiB>; open: clients show an unknown size by its id

interface CloudMachineSizeInfo {
  id: CloudMachineSize;
  vcpu: number;                            // for example 2, 4, 8, 16
  memoryMiB: number;                       // for example 4096, 8192, 16384, 32768
  plan?: "hobby" | "pro-raised-limits";    // E2B only: the lowest E2B plan that allows it
  deploymentPlan?: string;                 // Northflank only: the deployment plan id, for example "nf-compute-400"
}

interface CloudDiskSetting {                // the `diskGiB` that entries of one kind take
  minGiB: number;                          // the smallest `diskGiB` that `configure` accepts
  maxGiB: number;                          // the largest `diskGiB` that `configure` accepts
  defaultGiB: number;                      // the disk of an entry saved without `diskGiB`
  sizeMaxGiB?: Record<string, Partial<Record<CloudMachineSize, number>>>; // by `instanceType`, then size: the largest disk a new machine gets
}
```

On E2B, each size is its own template. With every intentd release Intent publishes, under
`<templateProject>/`, each tagged `<intentdVersion>` and `latest`:

| Size | Template | vCPU | Memory | E2B plan |
| --- | --- | --- | --- | --- |
| `2x4` | `intent-node-2x4` | 2 | 4 GiB | Hobby |
| `4x8` (default) | `intent-node-4x8` | 4 | 8 GiB | Hobby |
| `8x16` | `intent-node-8x16` | 8 | 16 GiB | Pro with raised limits |
| `16x32` | `intent-node-16x32` | 16 | 32 GiB | Pro with raised limits |

E2B's Hobby plan caps a sandbox at 8 vCPU and 8 GiB. Pro allows more only after
E2B support raises the project's limits. The same limits apply to the publisher
E2B project that builds the templates, so a release skips (with a warning) a size whose
build E2B refuses for resource limits, and does not fail. A skipped size gets no
`<intentdVersion>` tag, and its `latest` tag stays on the last release that
built it. The `plan` column of `sizes` describes E2B's plans; it does not depend
on `templateProject`.

The rules below are for E2B entries; Northflank sizes are in
[Northflank entries](#northflank-entries), Agent37 sizes in
[Agent37 entries](#agent37-entries), and Vercel sizes in
[Vercel entries](#vercel-entries).

- **Published sizes only.** `sizes` lists only the sizes whose
  `<templateProject>/intent-node-<size>:<intentdVersion>` tag exists. The backend
  checks the tags on `configure` (also with `validateOnly`) and on
  `cloudMachines.list` when its last check is older than 1 hour. A failed check
  keeps the last known list (empty before the first success). A change of
  `sizes` emits `cloudMachine:changed` with the provider.
- **Saved size not published.** The saved `size` (or the default `4x8`) stays
  saved and reported even when it is not in `sizes`, for example after a backend
  update. Starts then fail with `cloud-machine-unavailable` reason
  `template-missing`. `configure` checks the template only when the call
  creates an entry or gives `size`, `templateProject`, `apiKey` or
  `apiKeyFrom`, so other edits still save.
- **Choosing a size.** A `size` that is not a `CloudMachineSize` is `-32602`
  `invalid-params`. A known size whose tag is not published is
  `cloud-machine-unavailable` reason `template-missing`.
- **Plan refusal.** `configure` saves a published size on any plan. When E2B
  refuses the create because the project's plan or limits do not allow the size,
  the agent gets `cloud-quota` with `limit: "plan"`. The backend never starts a
  smaller size in its place.

###### Disk setting

`cloudMachines.list` `diskSettings` tells a client which kinds take
`diskGiB`, and its limits, so the client does not keep its own copy. A kind
that is not a key takes no `diskGiB`: on E2B and Vercel entries it is
`-32602` `invalid-params`. A client that gets no `diskSettings` (an older
backend) shows no disk setting. The saved value is in the entry's own
settings (`northflank.diskGiB`, `agent37.diskGiB`).

| Kind | `minGiB` | `maxGiB` | `defaultGiB` | `sizeMaxGiB` |
| --- | --- | --- | --- | --- |
| `northflank` | 6 | 500 | 20 | absent |
| `agent37` | 4 | 100 | 20 | `default`: `2x4` 12, `4x8` 20, `4x16` 40, `4x32` 80; `vm`: 100 at each size |

- **Limits.** `configure` accepts `minGiB`-`maxGiB`; a value outside is
  `-32602` `invalid-params`. The backend stays the only check; a client
  uses these values only to show and limit its field.
- **Size cap.** With `sizeMaxGiB`, a new machine gets the smaller of
  `diskGiB` and `sizeMaxGiB[instanceType][size]`. A saved `diskGiB` above the
  cap is valid: `configure` accepts the whole `minGiB`-`maxGiB` range on any
  type and size. A client therefore leaves a saved value as it is when it
  opens an entry. It lowers the value only after the user changes the size or
  type, and then tells the user.
- **New machines only.** A changed `diskGiB` applies to machines started
  after the save. Running and paused machines keep their disk.

###### Named E2B entries

The owner can save several *entries*, of E2B or (with
`cloudMachineProviders: 1`) Northflank, Agent37 or Vercel. Each entry has its own id, name,
provider, key (so entries can use different projects), size,
`idlePauseMinutes` and `pausedDeleteDays`, plus its provider's own settings.
An entry's provider never changes. Every `CloudMachineProvider` row is
one entry, and every sandbox belongs to the entry it started from. A backend
that keeps entries advertises `cloudMachineEntries: 1`. Clients send
`cloudMachineId`, `name` and `apiKeyFrom` only when it is exactly `1`.

- **Ids.** The backend picks the id when it creates the entry and never
  changes it: for E2B, `"e2b"` while no entry has that id, else
  `"e2b-<12 lowercase hex>"`; for Northflank, always
  `"northflank-<12 lowercase hex>"`; for Agent37, always
  `"agent37-<12 lowercase hex>"`; for Vercel, always
  `"vercel-<12 lowercase hex>"`, so the id `"e2b"` always names an E2B
  entry. Clients never parse the provider from an id; they read `provider`.
  A `cloudMachineId` that is not a string of at
  most 64 bytes is `-32602` `invalid-params`. A string that names no entry
  gets a different answer on each method, on purpose:

  | Method | Unknown `cloudMachineId` |
  | --- | --- |
  | `configure` (and its `apiKeyFrom`) | `-32602` `not-found` |
  | `remove` | No-op `{ ok: true, unconfirmedStops: [] }`, so a repeated remove succeeds |
  | Placement | `-32602` `cloud-machine-unavailable` reason `not-configured` |

- **Names.** 1-64 UTF-8 bytes after trimming, with no control characters,
  unique among the entries without regard to case. An empty, too long or taken
  name is `-32602` `invalid-params`. Renaming an entry renames its machine rows
  (each emits `cloudMachine:changed` with the machine) and sets its agents'
  `nodeName` (each publishes `agent:updated`).
- **Limit.** At most 16 entries. Creating a 17th is `-32602` `invalid-params`.
- **Which entry `configure` writes.** With `cloudMachineId`, that entry.
  Without it, and with `name`, a new entry of `provider` (default `"e2b"`).
  Without both (the call an older
  client sends), the entry `"e2b"`; when it does not exist, the call creates it
  with the first free name of `"E2B"`, `"E2B 2"`, `"E2B 3"` and so on, so it
  never fails on the name. `provider: "northflank"`, `"agent37"`, `"vercel"` or `"nomac"` without
  `cloudMachineId` needs `name`, else `-32602` `invalid-params`. Creating needs `apiKey` or
  `apiKeyFrom`, else `cloud-machine-unavailable` reason `not-configured`, and a
  Northflank entry also needs `projectId`, and a Vercel entry `teamId` and
  `projectId`, else `-32602` `invalid-params`. A
  `provider` that differs from the entry's on an update is `-32602`
  `invalid-params`. With `validateOnly`, a
  call that would create an entry runs every create check (name, limit,
  `apiKeyFrom`, key, template or image, on Northflank project and plans, and
  on Agent37 type, region and the template import, and on Vercel team,
  project and image)
  and returns the row with `id: ""`.
- **Copying a key.** `apiKeyFrom` names another entry of the same provider, on
  create or update; an entry of the other provider is `-32602` `invalid-params`. The
  backend copies that entry's saved key into this entry's own secret account
  once: a later key change on either entry does not reach the other. An entry
  with no saved key is `-32602` `not-found`; this entry's own id, or
  `apiKeyFrom` together with `apiKey`, is `-32602` `invalid-params`.
- **Removing an entry.** `cloudMachines.remove` deletes the entry's sandboxes
  (see the method). Agents left on the entry, with no sandbox, lose
  `placement.cloudMachineId`; their next start picks an entry again as for an
  omitted `cloudMachineId` ([placement on E2B](#placement-on-e2b)), so a later
  entry that reuses the id `"e2b"` never inherits them by accident. When the
  provider would not delete a sandbox (for example a rejected key), the backend keeps
  the removed entry's key, hidden from every read, only for the reaper. It
  deletes that key once the reaper finds no sandbox with this backend's
  metadata left in the entry's project.
- **Migration.** A backend that saved one provider before it kept entries
  turns it, at its first start, into the entry `"e2b"` named `"E2B"`, with the
  same settings and the same secret store account. Its sandboxes and agents
  get `cloudMachineId: "e2b"`. Nothing is asked of the owner, and no sandbox
  restarts.
- **Older clients.** An older client reads only the row whose `id` is
  `"e2b"`, and it keys provider upserts and `{ providerId, removed: true }`
  events by id, so events about other entries do not change what it shows. It
  keeps working with the entry `"e2b"`: it configures and removes it, and its
  placements fall back to it ([placement on E2B](#placement-on-e2b)). It does
  not show the other entries, and it still lists and can kill the sandboxes of
  other E2B entries, because their machine rows keep `cloud.provider: "e2b"`.
  It may list a Northflank, Agent37 or Vercel machine as an E2B one; `cloudMachines.kill` still
  works on it. When no entry `"e2b"` exists, it shows E2B as not configured.
  A client that knows `provider` skips an entry, and shows a machine row
  without provider details, when the provider is one it does not know.

###### Cloud machine rows

Each live sandbox has a machine row with the sandbox daemon's id, like an
exposed machine, plus `cloud`. The row exists from the time the sandbox is
linked until it is deleted. `hosts` is empty and `tcAddress` names the sandbox's
tailcat route. `name` is `"<entry name> · <agent name>"` (cut to 128 bytes),
so two sandboxes can be told apart; agents on it show the entry's name as
`nodeName`, for example `"E2B"`.

```ts
interface RemoteMachine {
  // ...the members above
  cloud?: CloudMachineState;               // only on cloud machine rows
}

interface CloudMachineState {
  provider: CloudProviderKind;
  cloudMachineId: string;                  // the entry the sandbox started from
  sandboxId: string;                       // E2B's sandbox id, the Northflank service id, the Agent37 instance id, or the Vercel sandbox name
  volumeId?: string;                       // Northflank only: the service's volume id
  state: "running" | "pausing" | "paused" | "resuming" | "stopping";
  template: string;                        // the template or image this sandbox started from
  size: CloudMachineSize;
  startedBy: { principalId: string; displayName: string | null };
  agentId: string;                         // the agent the sandbox was started for: top-level, or a sub-agent placed with target "e2b" or "cloud"
  workspaceId: string;
  startedAt: string;
  runningSeconds: number;                  // seconds not paused since start, for cost estimates
  relayUrl?: string;                       // the self-hosted relay map URL the sandbox's tunnel uses; absent: tailcat's default relay
}
```

Cloud machine rows are not ordinary exposed machines:

1. `remoteMachines.list` and `remoteMachine:changed` leave them out, so an older
   client does not show a sandbox as a machine.
2. `remoteMachines.refresh` and `remoteMachines.remove` treat their ids as
   unknown. Use `cloudMachines.kill`.
3. Placement with `target: "remote"` and no `nodeId` never picks one.
4. `target: "remote"` with a cloud machine's `nodeId` is accepted only for a
   sub-agent whose chain of parents reaches that machine's `cloud.agentId`, in
   the same workspace, from any creation path (`agent.create`,
   `agent.delegate`, `agent.wakeOrCreate`). It places on that sandbox, resuming
   it when paused. This is how sub-agents share the sandbox. Every other caller
   gets `placement-unavailable` with reason `machine-unknown`, as if the machine
   did not exist.

`cloudMachine:changed` carries `{ provider: CloudMachineProvider }` (one
entry), `{ providerId, removed: true }` (`providerId` is the removed entry's
`cloudMachineId`), `{ machine: RemoteMachine }` or
`{ machineId, removed: true }`. It is emitted on configure, remove, each
sandbox state change and each machine row change. It goes to owner connections,
and to member connections for the providers and for the machines of workspaces
they can manage, as `cloudMachines.list` shows them. It never goes to guests and
never carries the key.

<a id="placement-on-e2b"></a>

###### Placement on a cloud machine

`placement: { "target": "e2b", "cloudMachineId"?: string }` is accepted
wherever the [placement subset](#placement-subset) accepts a remote placement,
including batch entries and `workspace.create`'s `initialAgent.placement`.
With `cloudMachineProviders: 1`, so is the provider-neutral
`placement: { "target": "cloud", "cloudMachineId"?: string }`; without it,
`target: "cloud"` is `-32602` `invalid-params`. Both start a cloud machine
from the entry that `cloudMachineId` names, of any provider. They differ only
when `cloudMachineId` is omitted: `"e2b"` then picks among the E2B entries
only, with the fallback to the entry `"e2b"`, and `"cloud"` among the entries
of every provider, with no fallback ([steps](#placement-on-e2b) below).
`checkout` may be omitted or `"isolated"`. `os`, `arch`, `nodeId` and
`exclusive` fail with `-32602`, and so does `cloudMachineId` with any other
`target`. A placement with either target always starts a new sandbox for the
placed agent, also from an agent that already runs on a cloud machine. A
sub-agent shares its parent's sandbox only with an omitted placement or the
sandbox's `nodeId` ([sub-agents of remote agents](#sub-agents-of-remote-agents)).
One sandbox serves the agent it was started for (`cloud.agentId`) and the
sub-agents that share it.

The [entry](#named-e2b-entries) is, in this order:

1. With no entry at all: `cloud-machine-unavailable` reason `not-configured`.
2. The entry that `cloudMachineId` names, of any provider.
3. Without it, for an agent that another agent creates: the entry of the
   nearest agent in the creating agent's chain (that agent first) whose
   `placement.cloudMachineId` is set. Agents on the backend, on other machines,
   or whose entry was removed are skipped, and with `target: "e2b"` also
   agents whose entry is not an E2B entry.
4. Else the only candidate entry: the only E2B entry for `"e2b"`, the only
   entry for `"cloud"`.
5. Else, for `target: "e2b"` only, the entry `"e2b"`, so that an older
   client's placement still starts.
6. Else `cloud-machine-unavailable` reason `entry-required`, whose `entries`
   name every candidate entry so that the caller can choose one. With no
   candidate at all (`target: "e2b"` and only Northflank entries), it is
   `not-configured`.

The resolved placement always carries the entry's `cloudMachineId`, on the
reply and on later reads, and a new sandbox for the same agent (an
[agent without a sandbox](#sandbox-lifecycle)) uses the same entry while it
exists. Its `target` is always `"e2b"`, whatever the request and the entry's
provider: in a resolved placement `"e2b"` means "a cloud machine", for history
reasons. So older clients, whose agent schema accepts only `local`, `remote`
and `e2b`, keep `nodeId`, `cloudStart` and `placementError` on a Northflank
agent and route it as a remote one. Clients read the provider from the entry
(or `cloud.provider` on its machine row), never from `target`. `"cloud"` is a
request value only. Sending a resolved placement back (for example a
[proposal stamp](./workspace.md)) names the entry, so it starts on the same
provider.

Admission runs these checks in order, before any write, sandbox or charge. Checks
2 and 3 also run for every agent placed onto an existing sandbox (a sub-agent
with an omitted placement or the cloud machine's `nodeId`) and
for every relaunch on a new sandbox, because every launch on a cloud machine
carries a `profileEnv`:

1. The entry exists and its key is not known to be rejected, else
   `cloud-machine-unavailable` with `reason` `not-configured` (also for a
   `cloudMachineId` that names no entry) or `key-rejected`.
2. The provider reference is marked
   [remote-compatible](./provider-profiles.md#remote-compatibility), else
   `profile-not-remote-compatible`. A plain Default that fails this step or the
   next first [auto-picks](./provider-profiles.md#remote-auto-pick) the first
   marked profile that sends a set variable; only with none is it refused,
   because a sandbox has no sign-in of its own.
3. The launch sends a `profileEnv`, else `cloud-profile-required`. A sandbox
   has no login of its own. A configuration sends one when its `env` has at
   least one `kind: "set"` entry: an API-key profile, an env-only subscription
   token such as `CLAUDE_CODE_OAUTH_TOKEN`, or a Default configuration that sets
   such variables. The Default configuration with no overrides sends none, even
   when it is marked `remoteCompatible`. Clients use the same rule on the
   [profile reads](./provider-profiles.md#remote-compatibility) to show which
   configurations can run on a cloud machine. For an agent on a cloud machine,
   `agent.setModel` to such a configuration fails with `cloud-profile-required`,
   and [backup failover](./provider-profiles.md#backup-failover) skips it.
4. The base provider is in the entry's `agentProviders`, else `model-unavailable`
   with an empty `machines` and `retryable: false`. The model is checked only
   when the sandbox reports its capabilities.

The reply then returns the agent with `placement.target: "e2b"`,
`placement.cloudMachineId`, the entry's name as `nodeName`,
`effectiveIsolation: "pending"`, no `nodeId`, and `cloudStart: { step }`. The backend starts the sandbox after the reply:

| Step | Work |
| --- | --- |
| `creating-sandbox` | Create the sandbox from the entry's template with the entry's key, with the backend's metadata (on Northflank: the volume, then the service, [below](#northflank-services)) |
| `starting-daemon` | Start intentd and tailcat in the sandbox, then mint its executor credential |
| `connecting` | Add the hidden machine row and bind the executor link |

The step names are the same for every provider.

When the link binds, the agent gets `nodeId` and loses `cloudStart`; the
checkout and setup continue as for any
[remote agent](#prepared-checkout). Each step change publishes
`agent:updated`. A message sent while the sandbox starts waits for the start.
A start failure sets `placementError` (`cloud-quota`,
`cloud-machine-unavailable`, or `model-unavailable` when the sandbox reports no
such model), clears `cloudStart`, deletes the sandbox if one was made, and leaves
no machine row. The agent never falls back to local. When an
[agent without a sandbox](#sandbox-lifecycle) starts a new one, `cloudStart`
comes back for that start and a new start clears the old `placementError`.

###### Sandbox lifecycle

A sandbox is *busy* while any agent on it has a running turn, a queued
message, a pending permission request, or a live script run on the machine
(`machineRuns`). Otherwise it is *idle*. The table is for E2B; a Northflank
machine follows it except where
[Northflank pause and resume](#northflank-pause-and-resume) says otherwise, and
an Agent37 machine except where
[Agent37 sleep and wake](#agent37-sleep-and-wake) says otherwise, and a
Vercel machine except where [Vercel stop and resume](#vercel-stop-and-resume)
says otherwise.

| Event | Backend action |
| --- | --- |
| Sandbox busy | Keeps the sandbox's E2B timeout ahead of now. E2B pauses the sandbox, never kills it, if the timeout runs out. |
| Sandbox idle for its entry's `idlePauseMinutes` | Pauses the sandbox. The link drops; memory and the checkout stay. |
| New message for an agent on a paused sandbox | Resumes the sandbox, redials the link with a new generation and replays the journal. |
| Agent ends for good ([ending a remote agent](#ending-a-remote-agent-for-good)) | Final stop, then deletes the sandbox and its machine row. A paused sandbox is resumed first. |
| `cloudMachines.kill` or `remove`, or paused for its entry's `pausedDeleteDays` | Resumes a paused sandbox (billed for that short time), sends the final stop, then deletes the sandbox. If the resume fails, deletes it without a final stop. The agent becomes an agent without a sandbox (below). |
| E2B removes the sandbox itself | Fails the agent's turn with `cloud-machine-unavailable` reason `sandbox-lost`. |
| A paused sandbox cannot bind after the backend was updated (`machine-update-required`) | Deletes the sandbox without a final stop. The agent keeps the work it pushed. |
| A sandbox with this backend's metadata and no machine row | Deleted by the backend's reaper, which lists each entry's E2B project with that entry's key. |

**Agent without a sandbox.** When its sandbox is deleted for any reason other
than the agent's own delete, the backend drops the agent's lease and machine
row but keeps the agent, with `placement.target: "e2b"` and no `nodeId`. Its next
message, also after a restore, starts a new sandbox as at placement, and the
launch [relaunches without a checkout](../node-link.md#relaunch-without-a-checkout)
from its saved `head` and `wip`. Work it did not push is lost; its first turn
there gets the [new machine notice](../node-link.md#relaunch-without-a-checkout),
which says so. When its entry was removed, that start picks an entry again
([removing an entry](#named-e2b-entries)).

**Template.** On E2B, the backend starts only the template tagged with its own exact
intentd version in the entry's size, `<templateProject>/intent-node-<size>:<intentdVersion>`,
where `templateProject` is the entry's setting (default: Intent's publisher E2B project). It
never falls back to another tag: a missing tag fails the start with
`cloud-machine-unavailable` reason `template-missing`. A paused sandbox keeps the
version it started with; it resumes and binds while the nodeProtocol ranges
overlap.

**Relay.** A sandbox's tunnel uses this backend's own
[`server.tunnel.derpUrl`](./settings.md) (a self-hosted relay); empty uses
tailcat's default relay, as before. The backend applies the setting at each
sandbox start and resume, so a change reaches a running or paused sandbox at
its next resume; the sandbox's `tcAddress` then changes. `cloud.relayUrl`
reports the relay in use. When the setting is set, the sandbox never falls
back to the default relay: if it cannot fetch the relay map or reach the
relay, the start fails with `cloud-machine-unavailable` reason
`relay-unreachable` and the sandbox is deleted, and a resume fails with the same
reason and the sandbox stays paused.

A sub-agent on the sandbox keeps it live like the agent it was started for. The sandbox is
deleted when the agent it was started for (`cloud.agentId`) ends for good;
sub-agents still on it get a final stop first. A sub-agent's own sandbox is
deleted when that sub-agent ends for good, not when its parent does
([when a parent stops](#when-a-parent-stops)).

###### Cloud machines on Northflank

With `cloudMachineProviders: 1`, an entry with `provider: "northflank"` starts
each sandbox as one [Northflank](https://northflank.com) deployment service in
the entry's project, from the published Intent node image, with one volume for
the machine's disk. Everything above applies, with these differences:

1. **Disk only.** Northflank keeps no memory snapshot. A pause stops the
   container and keeps the volume, and a resume starts the container again from
   that volume ([pause and resume](#northflank-pause-and-resume)).
2. **One image for every size.** The size picks a Northflank deployment plan,
   not an image ([entries](#northflank-entries)).
3. **Region.** Northflank fixes the region per project. The entry reports it
   and does not set it.
4. **Commands** in the container go through Northflank's
   [command execution WebSocket](#northflank-command-execution). The route to
   the machine is the same tailcat route as on E2B; the service opens no port.

All Northflank REST calls go to `https://api.northflank.com/v1` with the
entry's token as a bearer token. The token is never logged, returned, sent to
the container or put in an error.

###### Northflank entries

```ts
interface NorthflankEntrySettings {
  projectId: string;                       // the Northflank project the services run in
  region: string;                          // the project's region, read from Northflank, for example "europe-west"
  image: string;                           // image repository, without a tag; default "ghcr.io/intent-hq/intent-node"
  plans: Partial<Record<CloudMachineSize, string>>; // deployment plan id per size in `sizes`
  diskGiB: number;                         // volume size of each new service
}
```

`cloudMachines.configure` takes these Northflank-only members:

| Member | Rule |
| --- | --- |
| `projectId` | Required to create. A Northflank id: 3-100 bytes of letters, digits and single hyphens. Changing it while the entry has any sandbox is `-32602` `machine-in-use` with `runningAgents`. |
| `plans` | A partial map from size to plan id. A given size replaces its plan; the other sizes keep theirs. A size that Northflank entries do not offer is `-32602` `invalid-params`. |
| `image` | An image repository without tag or digest, pulled without credentials (a public image). The backend appends `:<intentdVersion>`. |
| `diskGiB` | 6-500, default 20; Northflank makes no volume under 6 GiB, so a smaller value is `-32602` `invalid-params`, and an entry saved with less reports and gets 6. It applies to new services only, because Northflank cannot make a volume smaller. |

`region` is not a parameter: the backend reads it from the project. To run in
another region, the owner makes another Northflank project and entry.

Northflank entries offer three sizes. Each one has a default plan:

| Size | Default plan | vCPU | Memory |
| --- | --- | --- | --- |
| `2x4` | `nf-compute-200` | 2 | 4 GiB |
| `4x8` (default) | `nf-compute-400` | 4 | 8 GiB |
| `8x16` | `nf-compute-800-16` | 8 | 16 GiB |

`16x32` is not offered, because Northflank's default quota allows at most
8 vCPU and 16 GiB per instance; `size: "16x32"` on a Northflank entry is
`-32602` `invalid-params`. `sizes` always lists the three sizes, each with its
`deploymentPlan`, and no `plan`.

`configure` with `apiKey`, `apiKeyFrom`, `projectId`, `plans` or `image`, a
create, and every `validateOnly` call test, in this order, before anything is saved:

1. `GET /projects/{projectId}`: `401` is `key-rejected`, `403`
   `permission-denied`, `404` `project-missing`. It also reads `region`.
2. `GET /plans`: each plan of the entry exists, with the vCPU and memory of its
   size, else `-32602` `invalid-params` naming the size.
3. The image tag `<image>:<intentdVersion>` exists in its registry, else
   `template-missing`.
4. `GET /projects/{projectId}/services`, which the reaper needs (`403` is
   `permission-denied`).

All four failures are `cloud-machine-unavailable`, except step 2. The token
needs these Northflank permissions in the project: read the project; create,
read, update and delete services and volumes; pause and resume services; and
run commands in a service. A token without one gets `permission-denied` when
that call is refused, also later, at a start.

###### Northflank services

At `creating-sandbox`, the backend makes two resources, with the same name
`intent-<12 lowercase hex>` (random per sandbox) and the tags `intent-node` and
`intent-backend-<12 lowercase hex>` (from the backend's `backendId`):

1. A volume: `POST /projects/{projectId}/volumes`, with
   `spec: { accessMode: "ReadWriteOnce", storageSize: <diskGiB × 1024> }`
   (megabytes) and one mount, `containerMountPath: "/home/user"`, the
   machine's home folder. It holds intentd's data folder (`~/.intent`), the
   agents' work folders and the provider CLIs' own state (for example
   `~/.claude`). A new volume is empty and Northflank does not copy the
   image's files into it, so it hides whatever the image has under
   `/home/user`. The image therefore installs intentd, tailcat, the provider
   CLIs and every tool outside `/home/user` (for example under `/usr/local`
   or `/opt`), and puts nothing it needs at run time in the home folder;
   the backend's start script creates the folders it needs there. The
   image's default user is the unprivileged `user` (uid 1000, home
   `/home/user`). Only one setup step runs as root: when the service is
   ready, at create and again before each dial, it makes the volume owned
   by `user` (a no-op once it is). intentd, tailcat, the provider CLIs and
   every agent command run as `user`, with `HOME=/home/user`; nothing runs
   as root after the setup step.
2. A deployment service: `POST /projects/{projectId}/services/deployment`,
   with `billing.deploymentPlan` set to the size's plan,
   `deployment.instances: 1`,
   `deployment.external.imagePath: "<image>:<intentdVersion>"`, no ports, and
   `createOptions.volumesToAttach` naming the volume. A service with a
   `ReadWriteOnce` volume runs at most one instance.

`sandboxId` is the service id and `volumeId` the volume id. Northflank applies
only tags that exist in the team, so the backend adds the two tags to the team
when they are missing; a token that cannot is `permission-denied`. When the
volume is made but the service is not, the backend deletes the volume.

At `starting-daemon`, the backend waits until the service is ready: the
deployment status `COMPLETED` and a running container. The image only idles,
so the backend then starts `intentd serve` with the tunnel on, with `HOME` on
the volume, and runs `executor.mint` over the container's local socket, both
through [command execution](#northflank-command-execution), as on E2B. Northflank
failing to pull the image, or the container exiting before intentd answers, is
`bootstrap-failed`.

<a id="northflank-command-execution"></a>**Command execution.** Northflank has
no REST endpoint for it. Its CLI and JavaScript client use a WebSocket, and the
backend speaks the same protocol, as Northflank's published JavaScript client
(`@northflank/js-client` 0.12) implements it:

1. Open `wss://api.northflank.com/v1/command-exec/projects/{projectId}/services/{serviceId}`.
2. Send the first frame, a JSON text message:
   `{ "type": "init", "data": { "auth": { "type": "apiToken", "apiToken": <token> }, "context": { "command": [<argv>], "shell": "none", "user": "user" | "root" } } }`
   (`"root"` only for the setup step).
   The token goes in this frame, never in the URL. `shell: "none"` runs the
   argv directly; without it Northflank tries several shells in turn.
3. Northflank answers `{ "type": "init", "data": { "auth": "successful" } }`;
   any other `auth` value is a failure (`key-rejected` or
   `permission-denied` by its message).
4. Then `stdOut` and `stdErr` frames carry `data` text, and one `completion`
   frame carries `data: { exitCode, status: "Success" | "Failure" | "Unknown", message? }`.
   An `error` frame (`data.message`) ends the command.
5. The backend may send `payload` frames (`data`: stdin text) and one
   `{ "type": "stdInEnd" }`. It runs one command per connection, with no shell
   and no TTY.
6. Output can still arrive after `completion`. The backend keeps reading
   `stdOut` and `stdErr` until Northflank closes the stream, and gives up
   30 s after the last frame that followed `completion`, as the JavaScript
   client does. Only then is the command's output complete, so the credential
   that `executor.mint` prints is read from the whole stream. A stream that
   closes before `completion` is a failed command.

The backend never logs these frames. Because the protocol is not part of
Northflank's REST reference, the adapter's live test runs a command this way,
so a change at Northflank fails the test and not a user's start.

To delete a sandbox, the backend calls
`DELETE /projects/{projectId}/services/{serviceId}?delete_child_objects=true`,
which deletes the attached volume too, and then deletes the volume by id if it
still exists. The reaper lists the project's services and volumes, keeps those
that carry this backend's tag, and deletes each one without a machine row.

###### Northflank pause and resume

A Northflank machine pauses and resumes from its disk only:

| Event | Backend action |
| --- | --- |
| Sandbox busy | Nothing: a Northflank service has no timeout. |
| Sandbox idle for `idlePauseMinutes`, or `cloudMachines.pause` | `POST /projects/{projectId}/services/{serviceId}/pause`, which scales the service to 0. The link drops and the container stops. The volume stays; compute billing stops, and the volume is still billed. |
| New message for an agent on a paused machine | `POST .../resume`, which scales it back to 1. The container starts from the image; once it is ready, the backend starts intentd again from the volume, with the same daemon id, certificate, tailcat key and executor credential, so the machine row and `nodeId` stay. The backend redials with a new generation. |
| Northflank restarts the container itself (for example a crash or a node move) | The same as a resume, without the pause: before each dial the backend starts intentd when it does not answer. |
| Agent ends for good, `cloudMachines.kill` or `remove`, or paused for `pausedDeleteDays` | As on E2B: resume when paused, final stop, then delete the service and volume. |
| The service or volume is removed outside Intent | `cloud-machine-unavailable` reason `sandbox-lost`, as on E2B. |

**What a resume keeps.** Everything on the volume: intentd's data, each
agent's checkout with its uncommitted changes, provider session files, and other
files in the home folder.

**What a resume loses.** Memory and every process: the agents' running
provider processes, terminals, background processes and live script runs. Each
live script run ends as when a machine disconnects
(`remote-script-lost: the machine disconnected`,
[lost runs](./scripts.md#scripts-of-remote-agents-remotescripts-1)). Files
outside the home folder, such as packages installed into the system, are lost
too, because the container starts again from the image.

**What the agent is told.** After a resume or a container restart, no agent
runs on the machine (`welcome.runningAgents` is empty). Each agent that was on
it relaunches at its next message, or at once when a message is queued, on the
same machine, in its kept checkout, with its conversation kept, as after a
machine restart. That launch carries
[`resumedFromDisk`](../node-link.md#cloud-machines), and the agent's first turn
starts with one notice: the machine was stopped and started again from its disk;
its checkout, uncommitted changes and home folder were kept; running processes,
terminals and scripts stopped, so it must start again the ones it still needs;
and software installed outside the home folder may be gone. When the checkout
is missing, the launch
[relaunches without a checkout](../node-link.md#relaunch-without-a-checkout)
instead, as usual.

**Version.** A paused service keeps the image tag it started with. It resumes
and binds while the nodeProtocol ranges overlap; otherwise it is deleted
without a final stop, as on E2B.

<a id="cloud-machines-on-agent37"></a>

###### Cloud machines on Agent37

A backend that lists `"agent37"` in `providerKinds` accepts entries with
`provider: "agent37"`. Each sandbox is one [Agent37](https://www.agent37.com)
instance in the Agent37 workspace that owns the entry's key, started from an
Agent37 template that holds the published Intent node image. Everything above
applies, with these differences:

1. **Two instance types.** The entry picks `default` (a gVisor sandbox, region
   `us` only) or `vm` (a full virtual machine with its own kernel and Docker,
   in `us`, `eu` or `ap-south`, at 2.5 times the `default` rate)
   ([entries](#agent37-entries)).
2. **One template for every size.** The size picks the instance's CPU and
   memory, not a template.
3. **Sleep keeps memory, usually.** A pause is an Agent37 sleep, which saves
   memory and processes; a wake normally restores them, but can boot fresh
   from the disk ([sleep and wake](#agent37-sleep-and-wake)).
4. **Commands** in the instance go through Agent37's exec API. The route to
   the machine is the same tailcat route as on E2B; the backend opens no port
   URL and no public port, and the instance never gets the key.

REST calls go to `https://api.agent37.com/v1` with the entry's key as a
bearer token. Exec calls go to
`https://sandbox.agent37.app/v1/instances/{id}/exec` with the key in the
`X-Agent37-Key` header. The key is never logged, returned, sent to the
instance or put in an error.

<a id="agent37-entries"></a>

###### Agent37 entries

```ts
interface Agent37EntrySettings {
  instanceType: "default" | "vm";          // the Agent37 instance type of new instances
  region: "us" | "eu" | "ap-south";        // where new instances run
  diskGiB: number;                         // disk of each new instance, capped at its shape's largest disk
}
```

`cloudMachines.configure` takes these Agent37-only members:

| Member | Rule |
| --- | --- |
| `instanceType` | `"default"` (the default) or `"vm"`. Any other value is `-32602` `invalid-params`. |
| `region` | `"us"` (the default), `"eu"` (France or the UK) or `"ap-south"` (Mumbai). `"eu"` and `"ap-south"` need `instanceType: "vm"`: with `"default"` (given or saved) the call is `-32602` `invalid-params` and its message says so. |
| `diskGiB` | 4-100, default 20. A new instance gets the smaller of `diskGiB` and the largest disk of its shape (below). It applies to new instances only. |

A change of `instanceType`, `region` or `size` applies to new instances only;
running and paused instances keep theirs.

Agent37 entries offer four sizes, on both types. `sizes` always lists the
four, with no `plan` and no `deploymentPlan`:

| Size | vCPU | Memory | Largest disk, `default` | Largest disk, `vm` |
| --- | --- | --- | --- | --- |
| `2x4` | 2 | 4 GiB | 12 GiB | 100 GiB |
| `4x8` (default) | 4 | 8 GiB | 20 GiB | 100 GiB |
| `4x16` | 4 | 16 GiB | 40 GiB | 100 GiB |
| `4x32` | 4 | 32 GiB | 80 GiB | 100 GiB |

`8x16` and `16x32` are not offered, because Agent37 has no such shape;
`size: "8x16"` or `"16x32"` on an Agent37 entry is `-32602` `invalid-params`.
`4x16` and `4x32` are Agent37-only sizes: on an E2B or Northflank entry they are
`-32602` `invalid-params`.

**Template.** Agent37 starts instances only from templates. The entry's
`template` is `intent-node-<intentdVersion>` with each character other than a
lowercase letter, digit or hyphen written as `-` (for example
`intent-node-0-11-236`), in the key's Agent37 workspace, holding the image
`ghcr.io/intent-hq/intent-node:<intentdVersion>`. The backend imports it once
per intentd version and reuses it for every instance and entry of that
workspace:

1. `GET /templates/{template}`: `401` is `key-rejected`, `403`
   `permission-denied` (action `read-template`). A template of that name with
   the right `image_ref` is reused as it is.
2. When it is missing (`404`), `POST /templates` with that name and
   `image_ref`; when it holds another image, `PATCH /templates/{template}`
   with the right `image_ref`. Agent37 copies the image before it answers
   (about 30 s). A `400` (Agent37 cannot pull the image, for example a version
   that Intent did not publish) is `template-missing`; a `409` (another call
   imported it meanwhile) reads the template again; a `5xx` is `api-error`,
   retryable.

`configure` with `apiKey` or `apiKeyFrom`, a create, and every
`validateOnly` call run these tests, in this order, before anything is saved:
the `instanceType` and `region` rules above, the template steps, then
`GET /instances`, which the reaper needs. A `validateOnly` call saves nothing
in the backend, but a template it imported stays in the Agent37 workspace for
later starts. Each start runs the template steps again when the backend has
not seen the template ready for its version and that key. Templates of
earlier versions stay in the workspace; Agent37 does not bill them, and the
owner can delete them there.

The key needs no scope: Agent37 keys reach the whole workspace. A key with an
IP allowlist that does not include the backend's address gets `403`, which is
`permission-denied` with the refused call as `action` (`read-template`,
`create-template`, `list-instances`, `create-instance`, `exec`, `sleep`,
`start` or `delete`), also later, at a start.

###### Agent37 instances

At `creating-sandbox`, the backend makes sure the template is ready, then
calls `POST /instances` with:

- `template`: the entry's template;
- `type` and `region`: the entry's `instanceType` and `region`;
- `resources`: the size's `cpu` and `memory` (GiB) and the disk above;
- `name`: `intent-<12 lowercase hex>`, random per sandbox;
- `metadata`: the backend's tags, among them its `backendId`;
- `auto_sleep: true` with `idle_timeout_seconds: 1800`, as a backstop only
  ([sleep and wake](#agent37-sleep-and-wake)).

It sends no `env`, no `public_ports` and no `network` limit, so the instance
can reach the public internet (GitHub, the model providers and tailcat's
relay). The disk is mounted at the image user's home folder, `/home/user`.
Agent37 answers once the instance is running (about 10 s for `default`;
longer for `vm`, which boots a kernel). `sandboxId` is the instance id, and
there is no `volumeId`. Agent37 refusals map to:

| Agent37 answer | Error |
| --- | --- |
| `401` `invalid_api_key` | `cloud-machine-unavailable` `key-rejected` |
| `402` `insufficient_balance` (the wallet holds less than a day of the instance's rate) | `cloud-quota` `limit: "plan"`, not retryable; the message says to top up the Agent37 wallet |
| `409` `instance_limit_reached` (the workspace's awake memory limit) | `cloud-quota` `limit: "concurrency"`, retryable |
| `503` `no_capacity` | `cloud-machine-unavailable` `no-capacity`, retryable; the message names the type, size and region |
| `429` | `cloud-quota` `limit: "rate"` |
| Any other `4xx` or `5xx` | `cloud-machine-unavailable` `api-error` with `status` |

The backend never starts the instance in another region, type or size in
place of the one the entry names.

At `starting-daemon`, the backend starts `intentd serve` with the tunnel on
and runs `executor.mint` over the instance's local socket, both through exec,
as on E2B. Each exec runs one command through `sh -c` as the image's default
user `user` (uid 1000, home `/home/user`), never as root; the backend quotes
the arguments and sets the environment and working folder in that command.
intentd, tailcat, the provider CLIs and every agent command run as `user`.
Exec waits at most 15 minutes and keeps 512 KB of each output stream. A
`409` or `503` `try_again`, `503` `wake_failed` or `wake_timeout`, and `502`
`container_unreachable` or `upstream_unreachable` are retried with backoff for
up to 2 minutes; a flat `404` `not_found` means the instance is gone.

To delete a sandbox, the backend calls `DELETE /instances/{id}`, which deletes
its disk too; a `404` means it was already gone. The reaper lists
`GET /instances`, keeps those whose `metadata` carries this backend's
`backendId`, and deletes each one without a machine row.

<a id="agent37-sleep-and-wake"></a>

###### Agent37 sleep and wake

The backend's idle rule decides when an Agent37 machine pauses, as on E2B and
Northflank. Agent37's own auto-sleep is only a backstop for a backend that
went away:

| Event | Backend action |
| --- | --- |
| Sandbox running (busy or idle) | Every 10 minutes, one exec of `true`. Agent37 counts an exec as activity, so its auto-sleep never fires while the backend runs; tailcat traffic does not count. When the instance is already asleep, the backend marks the machine paused. |
| Sandbox idle for `idlePauseMinutes`, or `cloudMachines.pause` | `POST /instances/{id}/sleep`, which saves memory and processes and answers once the instance sleeps. The link drops; compute billing stops, and the disk is still billed. A `409` `try_again` is retried with backoff for up to 2 minutes. |
| The backend is away for 30 minutes | Agent37 puts the instance to sleep itself. The backend sees it asleep when it comes back, and marks it paused. |
| New message for an agent on a paused machine | `POST /instances/{id}/start`, which wakes a sleeping instance (and starts a stopped one). Before the dial, the backend starts intentd when it does not answer, then redials with a new generation. |
| Agent ends for good, `cloudMachines.kill` or `remove`, or paused for `pausedDeleteDays` | As on E2B: wake when paused, final stop, then delete the instance. |
| The instance is deleted outside Intent | `cloud-machine-unavailable` reason `sandbox-lost`, as on E2B. |

**A wake that restores memory** (the usual case) keeps the agents' processes,
terminals and live script runs, as on E2B: tailcat joins again and the
journal replays.

**A wake that boots fresh** (Agent37 could not restore the checkpoint, or moved
the instance to another host or to cold storage) keeps only the disk. The
backend starts intentd again from the disk, with the same daemon id,
certificate, tailcat key and executor credential, and the agents relaunch with
the [disk resume notice](#northflank-pause-and-resume), exactly as on
Northflank. Files outside `/home/user` may be gone too.

Both types sleep the same way. A `vm` instance takes longer to sleep and wake
the more memory it has.

**Version.** An instance keeps the template it started with. It wakes and
binds while the nodeProtocol ranges overlap; otherwise it is deleted without a
final stop, as on E2B.

<a id="cloud-machines-on-vercel"></a>

###### Cloud machines on Vercel

A backend that lists `"vercel"` in `providerKinds` accepts entries with
`provider: "vercel"`. Each sandbox is one persistent
[Vercel Sandbox](https://vercel.com/docs/sandbox) in the entry's Vercel
project, started from the published Intent node image. Everything above
applies, with these differences:

1. **Disk only.** A pause stops the sandbox, and Vercel saves its disk as a
   snapshot. A resume starts a new session from that snapshot, without memory
   or processes, as on Northflank ([stop and resume](#vercel-stop-and-resume)).
2. **One image for every size.** The size picks the sandbox's vCPUs; Vercel
   gives 2 GiB of memory for each vCPU.
3. **Session cap.** One Vercel session runs at most the plan's maximum
   (24 hours on Pro and Enterprise, 45 minutes on Hobby). The backend stops
   and resumes the sandbox before the cap ([stop and resume](#vercel-stop-and-resume)).
4. **Region.** The sandbox runs in the project's default sandbox region. The
   entry does not set it.
5. **Commands** in the sandbox go through Vercel's command API. The route to
   the machine is the same tailcat route as on E2B; the sandbox opens no port,
   and it never gets the token.

REST calls go to `https://api.vercel.com` with the entry's token as a bearer
token and `teamId` as a query parameter. The token is never logged, returned,
sent to the sandbox or put in an error.

<a id="vercel-entries"></a>

###### Vercel entries

```ts
interface VercelEntrySettings {
  teamId: string;                          // the Vercel team that owns the project, "team_…"
  projectId: string;                       // the Vercel project the sandboxes run in, "prj_…"
  image: string;                           // image reference without a tag; default "sutterhill/intent-images/intent-node"
}
```

`cloudMachines.configure` takes these Vercel-only members:

| Member | Rule |
| --- | --- |
| `teamId` | Required to create. `team_` and then 1-64 letters or digits. |
| `projectId` | Required to create. `prj_` and then 1-64 letters or digits. Changing `teamId` or `projectId` while the entry has any sandbox is `-32602` `machine-in-use` with `runningAgents`. |
| `image` | A Vercel Container Registry reference without tag or digest: `<team slug>/<project>/<repository>` for a public repository of any team, or `<repository>` for one in the entry's own project. Empty means the default. The backend appends `:<intentdVersion>`. |

Intent publishes each release's node image (linux/amd64) to the public
repository `sutterhill/intent-images/intent-node`, tagged with the intentd
version, so the default needs no setup. Vercel needs a sign-in even for a
public repository, so the image is not a plain public `docker pull`; Vercel
sandboxes of every team can start it. A change of `image` or `size` applies to
new sandboxes only.

Vercel entries offer three sizes. `sizes` always lists the three, with no
`plan` and no `deploymentPlan`:

| Size | vCPU | Memory |
| --- | --- | --- |
| `2x4` | 2 | 4 GiB |
| `4x8` (default) | 4 | 8 GiB |
| `8x16` | 8 | 16 GiB |

`16x32`, `4x16` and `4x32` are not offered, because Vercel's Pro plan allows
at most 8 vCPUs and fixes 2 GiB per vCPU; they are `-32602` `invalid-params`
on a Vercel entry. A plan that allows fewer vCPUs than the size refuses the
create: `cloud-quota` `limit: "plan"`.

`configure` with `apiKey`, `apiKeyFrom`, `teamId`, `projectId` or `image`, a
create, and every `validateOnly` call test, in this order, before anything is
saved:

1. `GET /v2/sandboxes?project=<projectId>&limit=1`, which the reaper needs:
   `403` with `invalidToken: true` is `key-rejected`; another `403` (the token
   cannot reach the team) is `permission-denied` (action `list-sandboxes`);
   `404` is `project-missing`.
2. The image tag: `HEAD https://vcr.vercel.com/v2/<image>/manifests/<intentdVersion>`
   with the team id and the token as basic credentials. `404` is
   `template-missing`. A `401` or `403` (the registry does not answer this
   team for another team's repository) passes the test, and so does a
   `<repository>`-only image (its registry path needs the team slug and
   project, which the entry does not hold); a missing image then fails the
   first start with `template-missing`.

All failures are `cloud-machine-unavailable`. The token needs to create,
read, update, stop and delete sandboxes in the project and run commands in
them; a token scoped to the team is enough. A token without one gets
`permission-denied` when that call is refused, also later, at a start, with
the refused call as `action` (`list-sandboxes`, `read-sandbox`,
`create-sandbox`, `run-command`, `extend-timeout`, `stop`, `resume` or
`delete`).

###### Vercel sandboxes

At `creating-sandbox`, the backend calls `POST /v3/sandboxes` with:

- `projectId`: the entry's project;
- `name`: `intent-<12 lowercase hex>`, random per sandbox; Vercel addresses a
  sandbox by name in its project, so `sandboxId` is this name;
- `image`: `<image>:<intentdVersion>`;
- `persistent: true`, `keepLastSnapshots: { count: 1, deleteEvicted: true }`
  and `snapshotExpiration` of 31 days, so a paused sandbox keeps exactly one
  snapshot, and a sandbox whose backend went away is not kept for ever;
- `resources: { vcpus }`: the size's vCPUs;
- `timeout`: 30 minutes ([stop and resume](#vercel-stop-and-resume));
- `tags`: the backend's metadata, five tags (Vercel keeps at most five):
  `intentBackendId` (the backend's `backendId`), `workspaceId`, `agentId`,
  `intentEntryId` and `intentdVersion`.

It sends no `ports`, no `env` and no network policy, so the sandbox can reach
the public internet (GitHub, the model providers and tailcat's relay) with
Vercel's default `allow-all` policy. There is no `volumeId`. Vercel refusals
map to:

| Vercel answer | Error |
| --- | --- |
| `403` with `invalidToken: true` | `cloud-machine-unavailable` `key-rejected` |
| Another `403` | `cloud-machine-unavailable` `permission-denied` |
| `404` `not_found` for the image (`Image not found.`) | `cloud-machine-unavailable` `template-missing` |
| `404` `not_found` for the project | `cloud-machine-unavailable` `project-missing` |
| `400` naming `resources.vcpus` (more vCPUs than the plan allows) | `cloud-quota` `limit: "plan"`, not retryable |
| `429` | `cloud-quota` `limit: "rate"` |
| Any other `4xx` or `5xx` | `cloud-machine-unavailable` `api-error` with `status` |

At `starting-daemon`, the backend starts `intentd serve` with the tunnel on
and runs `executor.mint` over the sandbox's local socket, both as commands,
as on E2B. Vercel does not run the image's entrypoint. Each command is
`POST /v2/sandboxes/sessions/{sessionId}/cmd` with `command`, `args`, `cwd`,
`env`, `wait: true` and `logs: true`; Vercel answers with newline-delimited
JSON: the command, its `stdout` and `stderr` lines as the command writes
them, then the finished command with its `exitCode`. An `error` line ends
the command as failed. Every `POST` carries `Content-Type: application/json`,
also with no body (Vercel answers `415` otherwise). A stopped session's
commands are `410` `sandbox_stopped`. Commands run as the
image's default user `user` (uid 1000, home `/home/user`), never with `sudo`:
the image has no `sudo`, and nothing runs as root. intentd, tailcat, the
provider CLIs and every agent command run as `user`.

To delete a sandbox, the backend calls
`DELETE /v2/sandboxes/{name}?projectId=<projectId>&deleteOrphanSnapshots=true`,
which deletes its snapshots too; a `404` means it was already gone. The reaper
lists `GET /v2/sandboxes?project=<projectId>&tags=intentBackendId:<backendId>`,
page by page, and deletes each one without a machine row.

<a id="vercel-stop-and-resume"></a>

###### Vercel stop and resume

A Vercel machine pauses and resumes from its disk only. Each session has a
timeout; when it runs out, Vercel stops the sandbox with a snapshot, as a
pause. The backend keeps the timeout ahead of now while it runs the sandbox,
so the timeout only acts as a backstop for a backend that went away:

| Event | Backend action |
| --- | --- |
| Sandbox running (busy or idle) | Every 10 minutes, and at each dial, when the session ends in less than 30 minutes, `POST /v2/sandboxes/sessions/{sessionId}/extend-timeout` with what is missing, in whole minutes, so the plan's cap is reached as late as possible. An extension is never sent twice. When the sandbox is already stopped, the backend marks the machine paused. |
| `extend-timeout` refused with `400` `sandbox_timeout_invalid` (the session reached the plan's cap) | A clean stop and resume (the two rows below, back to back) at the first moment the sandbox is idle; the session still has at least 20 minutes then. A sandbox that stays busy until the session ends is stopped by Vercel with a snapshot, which cuts its running turn, as on a Northflank container restart; the next message resumes it. |
| Sandbox idle for `idlePauseMinutes`, or `cloudMachines.pause` | `POST /v2/sandboxes/sessions/{sessionId}/stop`. Vercel saves the disk as a snapshot and stops the session, and answers once both are done (a few seconds); a stopped session answers the same again. The link drops; compute billing stops, and the snapshot is still billed. |
| The backend is away for 30 minutes | The session times out and Vercel stops it with a snapshot. The backend sees it stopped when it comes back, and marks it paused. |
| New message for an agent on a paused machine | `GET /v2/sandboxes/{name}?projectId=<projectId>&resume=true`, which starts a new session from the snapshot (about 2 s). The backend then starts intentd from the disk, with the same daemon id, certificate, tailcat key and executor credential, so the machine row and `nodeId` stay, and redials with a new generation. |
| Agent ends for good, `cloudMachines.kill` or `remove`, or paused for `pausedDeleteDays` | As on E2B: resume when paused, final stop, then delete the sandbox and its snapshots. |
| The sandbox, or its snapshot, is removed outside Intent | `cloud-machine-unavailable` reason `sandbox-lost`, as on E2B. |

**What a resume keeps and loses** is the same as on
[Northflank](#northflank-pause-and-resume), with the whole disk kept: files
outside `/home/user` survive a resume too. The agents relaunch with
[`resumedFromDisk`](../node-link.md#cloud-machines) and the same disk resume
notice.

**Version.** A sandbox keeps the image it started with (Vercel pins it by
digest). It resumes and binds while the nodeProtocol ranges overlap; otherwise
it is deleted without a final stop, as on E2B.

<a id="cloud-machines-on-nomac"></a>

###### Cloud machines on NoMac

A backend that lists `"nomac"` in `providerKinds` accepts entries with
`provider: "nomac"`. Each sandbox is one named NoMac drive, used by a
[NoMac](https://nomac.app) cloud Mac: a macOS virtual machine (Apple
silicon, user `agent`, home `/Users/agent`) with the drive mounted at
`~/drive`. Everything above applies, with these differences:

1. **Drive only.** Only `~/drive` (20 GiB) outlives a Mac. A pause stops the
   Mac and NoMac saves the drive; a resume starts a new Mac with the same
   drive, without memory or processes, as on Northflank. intentd, tailcat
   and intentd's data dir (`~/drive/bin`, `~/drive/.intent`) live on the
   drive, so the daemon id, certificate, tailcat key and executor credential
   survive a resume. Files outside `~/drive` do not.
2. **No image.** Every Mac starts from NoMac's macOS image. At create the
   backend installs intentd and tailcat in `~/drive/bin` from this
   version's macOS release (`intentd-aarch64-apple-darwin.tar.xz` on the
   intentd GitHub release), unless the `intentd` first on `PATH` is already
   this version. `template` is the intentd version.
3. **No tags.** The `sandboxId` is the drive name
   `intent.<backendId as base64url, 22 characters>.<entry's 12 hex>.<8 random hex>`;
   the reaper reads the backend and entry from it. The other create metadata
   is not kept.
4. **One size.** NoMac entries offer `6x10` (6 vCPU, 10 GiB), NoMac's
   standard Mac; `sizes` lists it with no `plan` and no `deploymentPlan`.
   Every other size is `-32602` `invalid-params` on a NoMac entry.
5. **No entry settings.** A NoMac entry has no `templateProject` and no
   provider object; `teamId`, `projectId`, `image`, `plans`, `instanceType`,
   `region` and `diskGiB` are `-32602` `invalid-params` on it.

REST calls go to `https://nomac.app/api/v1` with the entry's key as a bearer
token; it is never logged, returned, sent to the Mac or put in an error.

`configure` with `apiKey` or `apiKeyFrom`, a create, and every
`validateOnly` call test, in this order, before anything is saved:
`GET /me` (`401` is `key-rejected`), `GET /mac/drives` (which the reaper
needs), and `HEAD` of this version's macOS release (`404` is
`template-missing`).

| Event | Backend action |
| --- | --- |
| Create | `POST /mac/sessions` with `access.drive` (a new drive name), `limits` (`max_duration_seconds`: 30 minutes; `idle_timeout_seconds`: 3600; a spend cap), `queue_seconds` and an `Idempotency-Key`; wait until the Mac is `ready`, then the install. A failed install stops the Mac and deletes the drive. |
| Commands | `POST /mac/sessions/{id}/jobs` with `argv` `/bin/zsh -lc <wrapper> <command> <args…>`, which puts `~/drive/bin` first on `PATH` and sets `INTENTD_DATA_DIR`, as user `agent`, never with `sudo`. |
| Mac running | Every 10 minutes, and at each dial, a no-op job (NoMac stops a Mac it sees idle for an hour), and when the time limit is less than 30 minutes away, `POST /mac/sessions/{id}/extend` with the missing minutes. |
| Idle for `idlePauseMinutes`, or `cloudMachines.pause` | `DELETE /mac/sessions/{id}?confirm=true`; the drive saves. Billing stops. |
| New message on a paused machine | `GET /mac/drives/{name}` (a missing drive is `sandbox-lost`; a start would make a new, empty one), then `POST /mac/sessions` on the drive with `reuse: true`, and start intentd from the drive. The agents relaunch with [`resumedFromDisk`](../node-link.md#cloud-machines). |
| Final delete | Stop the Mac, then `DELETE /mac/drives/{name}`. |

NoMac refusals map to:

| NoMac answer | Error |
| --- | --- |
| `401` | `cloud-machine-unavailable` `key-rejected` |
| `403` | `cloud-machine-unavailable` `permission-denied` |
| `402`, `insufficient_credit` or `drive_limit_reached` | `cloud-quota` `limit: "plan"` |
| `session_limit_reached` | `cloud-quota` `limit: "concurrency"` |
| `429` | `cloud-quota` `limit: "rate"` |
| `capacity_unavailable` | `cloud-machine-unavailable` `no-capacity`, retryable |
| A failed install at create, with no macOS release for this version | `cloud-machine-unavailable` `template-missing` |
| A failed install at create for another reason (a download or disk failure) | `cloud-machine-unavailable` `api-error`, retryable |
| Any other `4xx` or `5xx` | `cloud-machine-unavailable` `api-error` with `status` |

At a resume, only a drive that `GET /mac/drives/{name}` no longer finds is
`sandbox-lost`. A Mac that stops or vanishes while it resumes (its spend cap,
time limit or a NoMac failure) is a retryable `api-error`, and the machine
stays paused with its drive. A failed create stops its Mac and deletes the
drive; when that delete fails, the reaper deletes the drive later.

##### Node mode

`intentd serve --node`, or the persisted setting `daemon.mode: "node"`, starts
the regular daemon with its own orchestration off: no workspaces, local agents,
hooks, scripts, schedulers, PR or review monitors. Local front doors that would
start such work refuse with `-32003` `data.code: "node-mode"`. Node mode serves
a deny-by-default method list, golden-tested like the collaborator allowlist so
every cataloged method is either listed or refused:

- `client.hello`, `system.status`, `host.status`, `principal.me`;
- `agent.memoryUsage` ([§5.5](./agents.md)), owner-only as everywhere, so
  `intentd agents` and the Agent memory dialog list the agents the machine
  runs for its backends;
- `server.pairingInfo` and the `pairing.*` methods, local-only as today;
- `settings.get` / `settings.update` for the `remoteAgents.*`
  (`remoteAgents.permission`, `remoteAgents.allowHomes`,
  `remoteAgents.workDir`, `remoteAgents.purgeIdleAfterDays`), `daemon.*` and
  `server.*` keys;
- `providers.catalog`, `models.list` and the provider-profile reads;
- `executor.mint`, `executor.list`, `executor.revoke`,
  `executor.invite.create`;
- the update methods the sitter uses.

`remoteLinkTraffic.*` ([link traffic capture](#link-traffic-capture)) is not on
the list.

Any other method is `-32003` with `data.code: "node-mode"`. Adding a method is a
deliberate one-line opt-in plus a test update. The executor link's request list
is a second, separate opt-in.

##### Orchestrator mode

*(Additive, docs first.)* `intentd serve --orchestrator`, or the persisted
setting `daemon.mode: "orchestrator"`, starts a daemon that serves the app and
orchestrates workspaces, but **never starts a provider process itself**: every
agent runs on an exposed machine or a cloud machine, chosen from the
[ordered machine list](#ordered-machine-list). It is the inverse of
[node mode](#node-mode). The setting follows the same rules as node mode: owner
only, changeable only over the local UDS seat, applied at the next start;
`--node` and `--orchestrator` together are a startup error. Mode transitions
follow the one-way upgrade ladder (`node` → `orchestrator` → `regular`):
switching from `node` to `orchestrator` or `regular`, and from `orchestrator`
to `regular`, is allowed with no data migration (transitions to `regular`
restore local agent execution); downgrades (`regular → node`,
`orchestrator → node`, and `regular → orchestrator`) are rejected with `-32602`
to protect workspaces and in-flight local agents (run `intentd uninstall`,
which keeps workspaces on disk, to start fresh in a lower mode). A flag wins over
the setting for that process, as `--node` does today.

An orchestrator advertises `remoteMachines: 1` and `machineOrder: 1`. Its
ordered list has no "This computer" row.

**Refusals.** Refusals use `-32003` with
`data.code: "orchestrator-mode"` and a message that says agents run on other
machines here. They are raised before any write.

| Request | Orchestrator behaviour |
| --- | --- |
| `placement: { target: "local" }`, or any placement that runs on the backend (including a sub-agent of a remote agent that asks for the backend), on every create route | Refused |
| A create route with no placement | Walks the ordered list; an empty list fails `placement-unavailable` reason `no-agent-machine` |
| Starting, resuming or prompting an agent that was created locally before the switch (`agent.sendMessage`, `agent.retry`, `agent.editAndRegenerate`, `agent.setModel`, `agent.resolveInterrupted`, `agent.wakeOrCreate`'s wake branch, queued delivery, failover, `serve --resume-all`) | Refused; the agent stays listed and nothing is deleted. A [transferred agent](#imported-workspaces) still waiting for a runner is placed first instead |
| A batch `agent.delegate` with `isolation` and an unplaced task | Refused (isolation keeps a task on this daemon) |
| `executor.mint`, `executor.invite.create` (being exposed to another backend as a machine) | Refused. A credential minted before the switch is refused at bind with `node-link-orchestrator-mode` ([leaving its backends](#an-orchestrator-leaves-its-backends)) |
| `host.providerTestPrompt` | Refused ([provider profiles](./provider-profiles.md#profiles-on-an-orchestrator)) |
| `agent.importableSessions.list`, `agent.importSession`, and starting a local model server (Unsloth) | Refused |
| `workspace.create` with `plainFolder: true`, `isNewRepo: true`, `clonePath`, `worktreePath`, legacy `path`, or a new local `repositoryPath` | Refused ([local folders on an orchestrator](./workspace.md#local-folders-on-an-orchestrator)); GitHub and GitLab sources work |
| `agent.completeOnce`, `agent.enhancePrompt` | Run on a machine ([quick actions on a machine](./agent-aux.md#quick-actions-on-an-orchestrator)) |
| `models.list` | No local catalog: returns no models; pickers use the machines' reports |
| `voice.whisperModels.*`, `voice.transcribe` with `provider: "whisper"` | Served by default unless `voice.whisper.allowOnOrchestrator` is turned off over the local socket or pinned off on a hosted multi-tenant orchestrator ([local Whisper](./voice.md)) |
| `providers.catalog`, `host.providerAuthStatus` | Enabled/disabled and profiles only; no install, sign-in or quota probe ([provider profiles](./provider-profiles.md#profiles-on-an-orchestrator)) |

**One gate.** Every site that starts a provider process (agent spawn, scratch
adapter, one-shot ACP, `auggie --print`, test prompt, model and catalog
probes, sign-in, quota, version and CLI detection, session import, local model
servers) first asks one gate, "may this daemon spawn a provider locally?".
On an orchestrator the gate says no, and the site refuses or answers from
machine reports as in the table. A golden list of provider spawn sites fails
when a new site is added without the gate. Stdio MCP servers are not provider
runs: agents' MCP servers already run on their machine
([user MCP servers](../node-link.md#user-mcp-servers-nodeprotocol-11)).

**Profiles.** On an orchestrator every profile and Default with at least one
`set` entry and no [account folder](./provider-profiles.md#account-folders)
counts as [remote-compatible](./provider-profiles.md#remote-compatibility)
without the mark; reason `not-marked` never fires. Account-folder configurations
stay refused with reason `account-folder`, and configurations with no `set`
entry read `no-env`. The stored `remoteCompatible` values are not changed, so
switching back to `regular` restores them.

**Not changed.** Hooks, scripts started by the app, PR and review monitors,
the workspace worktree and git (used to prepare remote checkouts) stay on the
orchestrator: none of them starts a provider process.

###### An orchestrator leaves its backends

An orchestrator never runs agents for another backend. On the executor link
it refuses every bind with the close reason `node-link-orchestrator-mode`
([executor link errors](../node-link.md#errors)). It checks this after the
token (a bad token is still `401`) and before the version and the binding.
A backend that gets this refusal for an exposed machine removes it as
`remoteMachines.remove` does, without asking for stops (an orchestrator runs
none):

1. At once, it ends the machine's agents with
   `machine-orchestrator: <name> is now an orchestrator and no longer runs agents for other backends`,
   and the call that dialed (`remoteMachines.refresh`, a placement, a prompt)
   fails with `-32602` and `data: { code: "machine-orchestrator" }`.
2. Then, in the background, it first [detaches](#detached-workspaces) each
   [workspace home](#workspace-homes) on the machine, without the 60 s grace,
   in one store write, and announces each with
   `workspace:updated { changes: { home } }`. The same write makes a home
   [moving](#moving-the-home) away from the machine return to detached if its
   move fails. Only then does it delete the machine's stored token
   (`remoteMachines.<id>.token`), its leases and pending stop records, then
   the machine row and its [ordered list](#ordered-machine-list) entry; the
   row's deletion detaches its homes again. A restart or a store error at any
   step leaves no home attached to the removed machine. No checkout is
   deleted: the orchestrator runs no [home final stop](../node-link.md#home-final-stop),
   so the home checkout stays on its disk, and the workspace keeps its
   backup refs. [Moving the home](#moving-the-home) restores the workspace on
   another machine from its last backup.
3. It sends `remoteMachine:changed { machineId, removed: true, reason: "orchestrator" }`,
   then `{ order }`. The `removed` event is the signal that the removal is
   done; `reason` tells the app to say why the runner left ("<name> is now an
   orchestrator and was removed from your runners"). A removal that fails (a
   store error) runs again at the next dial.

`remoteMachines.add` of an orchestrator fails with the same error. A new
machine is not saved; a machine already saved is removed as above.
`remoteMachines.remove` of such a machine succeeds. To use the machine as a
backend, pair with it as one. Switched back to `regular`, it mints a new
credential and is added again as usual. `machine-orchestrator` is not the
`-32003` `orchestrator-mode` refusal: that one means the daemon answering
is an orchestrator, this one that a machine it dialed is.

##### Workspace homes

*(Additive, docs first.)* `client.hello.server.capabilities.workspaceHomes: 1`
means the backend implements this section. Only an
[orchestrator](#orchestrator-mode) advertises it; a regular daemon keeps every
workspace's files, terminals and scripts on itself, unchanged.

On an orchestrator each workspace has a **home**: one machine (an exposed
machine or a [cloud machine entry](#named-e2b-entries)) that holds the
workspace's **home checkout**. Everything the app or a hook does to the
workspace's files runs there, not on the orchestrator:

| Surface | On an orchestrator |
| --- | --- |
| Terminals (`terminal.create` / `write` / `resize` / `kill` / `getBuffer` / `list` / `readOutput`) | A PTY on the home, in the home checkout, over the [terminal channel](../node-link.md#terminals-on-the-home). Buffers and multi-client attach are kept on the orchestrator. |
| Saved scripts started by the app or a hook (home runs), `autoStart` | Runs on the home, in the home checkout ([home runs](../node-link.md#home-runs-and-setup)). `script.*` results, output logs and monitors stay on the orchestrator. |
| The workspace setup script | Runs on the home when its home checkout is made; progress is the home's `setup` ([opening the home](#opening-the-home)). |
| File, git, change-tracking and search reads and writes | [Home calls](../node-link.md#files-and-git-on-the-home) to the home checkout, for the methods listed there. |
| `host.exec` / `host.execStream` from the app or a hook | `host.exec` is a home call; `host.execStream` is an exec stream on the terminal channel. A remote agent's own `host.exec` already runs on its machine. |

Every one of these fails with `-32603` `data.code: "home-unavailable"` while
the home is [detached](#detached-workspaces) or [moving](#moving-the-home). A
cloud home that is not running is [started](#cloud-homes) instead: the call
waits up to 10 s for it, then fails with `home-unavailable`
(`data.starting: true`) if it is still starting.

**Who.** Terminals give an interactive shell on the home machine, under its
owner's account. On an orchestrator `terminal.create`, `terminal.write`,
`terminal.resize` and `terminal.kill` are open to the workspace owner and its
managers only; collaborators get `-32003`. A machine serves homes only while
its own setting `remoteAgents.allowHomes` (default `true`, machine side,
owner only) is on; with it off, its capabilities report `homes: false` and no
backend chooses it as a home. Exposing a machine to a backend is otherwise the
consent to host homes.

**Choosing the home.** At `workspace.create`:

1. The initial agent's machine or sandbox, when it is placed on one that can
   be a home (nodeProtocol 19 or later, `homes` not `false`).
2. Otherwise the first row of the [ordered machine list](#ordered-machine-list)
   that can be a home now: an exposed machine online on nodeProtocol 19 with
   `homes` not `false`, or a cloud entry.
3. No such row fails the create before any write: `-32602`
   `machine-update-required` when the only candidates are below nodeProtocol
   19, else `placement-unavailable` reason `no-agent-machine`.

A cloud entry as home is recorded at create time, but its sandbox starts
**lazily**: on the first terminal, file, script or setup use, or when the
first agent lands there. While it starts, `home.state` is `"starting"`
([cloud homes](#cloud-homes)). The home checkout is opened, and its setup has
finished, before an agent that shares it starts.

```ts
interface Workspace {
  // ...the members in §5.1
  home?: WorkspaceHome;            // orchestrator only
}

interface WorkspaceHome {
  homeId: string;                  // this home's generation: a new id at create and at every move
  nodeId?: string;                 // an exposed machine, or a running cloud home's machine row
  cloudMachineId?: string;         // a cloud home's entry
  name: string;                    // the machine's or entry's name
  state: "attached" | "detached" | "moving" | "starting";
  since: string;                   // when `state` last changed
  lastBackupAt?: string;           // the last push of home/head or home/wip the orchestrator holds
  backupWarning?: boolean;         // true once backups have failed for 15 minutes
  setup?: RemoteSetupStatus;       // opening the home checkout on its machine (below)
}
```

`home` is on `workspace.get` and list rows. Changes arrive as the existing
`workspace:updated` event with `changes: { home }`; there is no new event.

###### Opening the home

*(Additive, docs first.)* `workspace.create` returns once the home is
recorded; its machine then opens the home checkout in the background
(fetch, checkout, then the workspace setup script). `home.setup` reports
that open with the [`RemoteSetupStatus`](#prepared-checkout) shape a remote
agent uses:

| `state` | Meaning |
| --- | --- |
| `"pending"` | The machine is fetching and making the home checkout. |
| `"running"` | The workspace setup script runs in the home checkout (`startedAt`). |
| `"completed"` / `"skipped"` | The home is ready (`skipped`: the workspace has no setup script). |
| `"failed"` | The open failed (`error`, for example `node-checkout-failed: …`, or the machine could not be reached), or the setup script failed (`exitCode`, or `error` such as `node-setup-timeout: …`). |

1. **When.** An exposed machine's home gets `setup: { state: "pending" }`
   when `workspace.create` records it. A cloud home has no `setup`: its start
   is `state: "starting"` (see [cloud homes](#cloud-homes)).
2. **Failed opens.** An open that fails, or whose answer the backend does not
   get (no link, a timeout), is `failed` with its `error`. The machine may
   still have made the checkout, so its `setupStarted` and `setupFinished`
   records still move `setup` on. The open is tried again at the machine's
   next bind, which makes `setup` `"pending"` again; when the machine answers
   `ready` without sending checkout output (it already held the checkout), the
   home is `"completed"`.
3. **Not persisted.** The backend keeps `setup` in memory for the home's
   `homeId`: it is absent after a backend restart, for a new home after a
   move, and is dropped when the workspace is archived or deleted.
4. **Output.** `workspace.get` adds `output` (the last 256 KiB of checkout
   and setup output) and `outputTruncated`; list rows and `workspace:updated`
   omit both. A `completed` or `skipped` home keeps no output. The backend
   publishes `workspace:updated { changes: { home } }` on every `setup.state`
   change and, while output arrives, at most once every 2 s (and once more
   after the last output); a client showing the output reads `workspace.get`
   again.
5. **Not a home state.** `setup` does not change `state`: files, terminals
   and scripts follow `state` as before. A failed setup script leaves the
   home `"attached"` and starts no `autoStart` scripts.

###### The home checkout

The home checkout is one workspace-level checkout on the home, with no
provider process of its own: the
[workspace checkout owner](../node-link.md#the-workspace-checkout). Its refs
are `refs/intent/ws/<workspaceId>/home/head` (commits) and `.../home/wip`
(uncommitted work).

1. **Sharing.** An agent placed on the home **without** an explicit
   `checkout` works in the home checkout, so it and the user's terminal see
   the same files at once. `checkout: "isolated"` keeps today's per-agent
   checkout, and an [isolated](#isolated-sub-agents) agent always gets its
   own. Agents on other machines start from the home refs, as from a
   [parent's work on another machine](../node-link.md#parents-work-on-another-machine).
2. **Lifetime.** The home checkout is removed only when the workspace is
   archived or deleted, or by a [home move](#moving-the-home), never by an
   agent's final stop.
3. **Refs.** The home's `/node/git` binding reads every agent's `head` and
   `wip` of its own workspace (so the user can merge an agent's work in the
   home checkout) and writes only `home/head` and `home/wip`, and only while
   its `homeId` is the workspace's current home. It cannot see other
   workspaces' refs. The backend alone writes `home/rewritten/*`; the old home
   of a move writes `home/orphaned/*` only through its
   [home final stop](../node-link.md#home-final-stop).
4. **Hub operations.** Before any hub operation on the orchestrator (PR
   create, merge, publish) the orchestrator asks the home for a synchronous
   push and fails with `home-unavailable` when it cannot get one, so no
   operation runs on stale work. On a cloud tenant (prepared), the hub is the
   central repository service rather than a local repository on the server:
   the synchronous home push still runs first, and the server delegates the
   forge push to the repository service (PR create and merge use the forge
   API).
5. **Read-only mirror.** The orchestrator's worktree follows `home/head`: after
   each `home/head` update the orchestrator moves its worktree to that commit
   (a fast-forward, or after a rewrite a reset to the new tip; the old tip
   stays pinned at `home/rewritten/<sha>`). Nothing else writes it; any other
   write path there is refused with `orchestrator-mode`. On a cloud tenant
   (prepared), there is no read-only mirror on the server: refs live in the
   tenant database and packs in object storage, and the home push pins
   `home/rewritten/<sha>` in the same ref transaction.

###### Continuous backup

1. The home watches the home checkout's `HEAD` and refs and pushes
   `home/head` about **2 s** after any commit (terminal, app or agent). A
   commit made through the app is pushed before its RPC returns.
2. It pushes `home/wip` after each sharing agent's turn, after app edits
   (debounced), before every idle pause of a cloud home, and at least every
   **5 minutes** while it changes.
3. **Rewrites keep old commits.** `home/head` accepts non-fast-forward pushes
   (amend, rebase and reset in a terminal are normal). In the same ref update,
   the orchestrator creates `home/rewritten/<old sha>` pointing at the old
   tip; when it cannot, the push is refused. Rewritten refs older than **30
   days** whose commit is reachable from `home/head` are deleted; others are
   kept until the workspace is deleted.
4. `lastBackupAt` advances with each `home/head` or `home/wip` push the
   orchestrator holds. When pushes keep failing for **15 minutes**,
   `backupWarning` becomes `true` until the next success. A lost home costs at
   most the edits made after `lastBackupAt`.

###### Detached workspaces

When the orchestrator is reachable but the home is not (offline, revoked,
sandbox deleted or failed to resume), the workspace becomes **detached** once
the home's executor link has been down for **60 s**: the same link-loss grace
after which a running turn fails `node-link-unavailable`. `home.state` is then
`"detached"`. Chats, notes, tasks, hooks and agents on other machines keep
working; files, diffs, git status, terminals, app scripts and agents sharing
the home checkout fail with `home-unavailable`. When the home's link comes
back, `state` returns to `"attached"`. A paused cloud home is resumed on
demand (`state: "starting"` meanwhile) and is not detached while it starts;
a cloud home whose start, resume or rebuild fails is detached at once,
without the 60 s grace.

```json
{"code":-32603,"message":"Home Mac Studio is unavailable. Chats and notes still work; files, terminals and scripts don't.","data":{"code":"home-unavailable","nodeId":"d-mac-studio","name":"Mac Studio","lastBackupAt":"2026-11-12T09:41:00Z","retryable":true}}
```

The app shows a banner in the workspace and a marker on its card: "Home
<name> is unavailable. Chats and notes still work; files, terminals and
scripts don't. Last backup <time>.", with **Wait** (retry the connection) and
**Move home…**. File, diff and terminal panels show the same reason instead of
an empty view.

###### Imported workspaces

*(Additive.)* `workspace.import.commit` brings agents whose source runners
this daemon does not have. The import drops each agent's carried
`remotePlacement` (it names the source's machines) and marks the agents
that need a runner here: on an orchestrator every agent that is not
retired, on any other daemon only the agents that had a placement. After
the commit returns, in the background:

1. **Home.** On an orchestrator, a workspace with a repository and no home
   gets one by the create rules ([choosing the home](#workspace-homes),
   step 2: the first row of the ordered machine list that can be a home
   now). When no row can, the workspace stays without a home and the import
   does not try again; move it with `workspace.setHome`. Its agents are
   still placed.
2. **Runners.** Each marked agent walks the
   [ordered machine list](#ordered-machine-list) with its provider and
   model, as an unplaced `agent.create` does, so the first row that offers
   the provider and model, and has capacity, takes it. On the home's
   machine it shares the home checkout. A machine records the agent at
   once; a cloud entry starts its sandbox at the agent's first message.
   The "This computer" row leaves the agent on this daemon. Each placement
   sends `agent:updated`.
3. **No runner.** On an orchestrator, an agent that is not placed (no row
   admits it, or its machine fails to record it) keeps its mark and gets a
   `blocker` attention request naming the refusal. Its next start
   (`agent.sendMessage` and the other starts in the
   [orchestrator table](#orchestrator-mode)) walks the list again; when
   that fails too, the start fails with the placement refusal instead of
   `orchestrator-mode`. A start that arrives while a placement runs waits
   for it. On any other daemon the agent loses its mark and runs on this
   daemon, with no blocker.

The home and runners are chosen once, after the commit. If the daemon stops
first, an orchestrator places the agents at their next start and the workspace has no
home until `workspace.setHome`.

On an orchestrator the import also skips the local provider-install check
of each agent's model selection: the machines run the providers, and
placement checks the selection against their reports.

###### Moving the home

| Method | Who | Params | Result |
| --- | --- | --- | --- |
| workspace.setHome | Owner, managers | workspaceId (req), to (req): `{ agentId }` \| `{ kind: "machine", nodeId }` \| `{ kind: "cloud", cloudMachineId }` | `{ home: WorkspaceHome }` with `state: "moving"`; the move runs in the background and ends with `workspace:updated { changes: { home } }` |

Errors: collaborators get `-32003` `forbidden`, as for `workspace.update`'s
restricted keys. A backend without `workspaceHomes: 1` answers `-32602`
`homes-unsupported`. A second `setHome` while one runs is `-32602`
`home-moving`. A target that cannot be a home is `-32602`
`home-target-unavailable` (an agent with no live machine, an unknown,
revoked, offline or `homes: false` machine, an unknown cloud entry), or
`-32602` `machine-update-required` for a machine below nodeProtocol 19.
`{ agentId }` moves the home to that agent's machine or sandbox. The target
may be the current home's machine: the new home is a new checkout there
(a new `homeId`).

The move is persisted with the workspace and continues after an orchestrator
restart. Its steps:

1. **Last backup.** When the old home is attached, the orchestrator first asks
   it for a synchronous push, so a voluntary move loses nothing. When it is
   not, the app warns before it calls the method: "Changes on <old home> after
   <last backup time> are not on the new home."
2. **Open the new home.** The new home checkout is made from `home/head`, plus
   `home/wip` when present, with the
   [relaunch-without-a-checkout](../node-link.md#relaunch-without-a-checkout)
   rules (the unapplied pin is `home/unapplied/<sha>`), then its setup runs.
   When this fails, the move ends: `home` returns to the old home with its old
   `state`. Because the target may have made the new checkout (for example,
   its `homeOpen` reply was lost), the orchestrator also records a final stop
   for that checkout and sends it as in [Home final stop](../node-link.md#home-final-stop);
   that stop's last push is discarded, so `home/head` and `home/wip` keep the
   old home's work. An archive or delete during a move does the same.
3. **Switch.** In one store transaction the workspace's home becomes the new
   `homeId` and a [home final stop](../node-link.md#home-final-stop) is
   recorded for the old one. From then on only the new home may write
   `home/head` and `home/wip`.
4. **Sharing agents stay put.** Agents that shared the old home stay on their
   machine. A running one is stopped when the old home gets its stop. At its
   next start each runs in an `isolated` checkout made from the last home refs
   (the backend writes its `base` and `wip` from `home/head` and `home/wip`),
   with a notice saying so. No agent moves between machines.
5. **Nothing lost when the old home returns.** When the old machine binds, its
   pending stop authorizes one push of its leftover home checkout to
   `refs/intent/ws/<workspaceId>/home/orphaned/<timestamp>/{head,wip}`; only
   after that push is the old checkout removed. The workspace gets a notice
   naming the refs; nothing is merged automatically.

While `state` is `"moving"`, terminals, home runs and file and git calls fail
with `home-unavailable` (`data.moving: true`); open terminals of the old home
end.

A move to a cloud entry, or to an agent's sandbox, shows the new home early:
once the old home's last backup has landed (at once when the old home was not
attached), `home` names the new home with
`state: "starting"` (sent as `workspace:updated { changes: { home } }`) until
the switch, then `"attached"`. Calls made meanwhile behave as for any
[starting cloud home](#cloud-homes): they wait up to 10 s, then fail with
`home-unavailable` (`data.starting: true`). If the move rolls back, `home`
names the old home again with its old `state`.

###### Cloud homes

A sandbox that hosts a workspace's home is **co-owned by the workspace**:

1. It is not deleted when its agent ends for good, only when the workspace is
   archived or deleted, or the home moves away, **and** no agent uses it.
2. Its `cloud.startedBy` (pause and kill authority) is the workspace owner,
   also for a home-only sandbox and one whose original agent was deleted.
3. An open terminal or app file or git activity counts as busy for the idle
   pause.
4. Before every idle pause the machine pushes `home/head` and `home/wip`.
5. **Deleted while paused.** When the sandbox was deleted while paused
   (`pausedDeleteDays`), the next use starts a new sandbox from the same
   entry, opens a new home there (a new `homeId`) from the backup, and posts a
   notice. This is not a detached state.
6. **Starting.** While the orchestrator starts, resumes or rebuilds a cloud
   home's sandbox, `home.state` is `"starting"` (sent as
   `workspace:updated { changes: { home } }`), until the home checkout is open
   and, for a new checkout, its setup has finished; then it is `"attached"`.
   A call that needs the home waits up to **10 s** for it; if the home is
   still starting, the call fails with `home-unavailable`
   (`data.starting: true`, `retryable: true`) and the app shows
   "Starting home…" and retries once `state` is `"attached"`. A start, resume
   or rebuild that fails makes the home `"detached"` at once. Apps released
   before this state existed ignore a home whose `state` they do not know: its
   row shows no home and its `workspace:updated` change is dropped, so they
   keep the previous state; their calls still fail with `home-unavailable`,
   which they show as an error.

###### Terminal targets

*(Additive, docs first.)* `client.hello.server.capabilities.terminalTargets: 1`
means the orchestrator opens a terminal on a machine or sandbox other than the
home. It is advertised only together with `workspaceHomes: 1`. Clients offer
the target picker only when it is exactly `1`; it grants no caller authority.

`terminal.create` takes an optional `target`. Omitted, or `{ kind: "home" }`,
opens the terminal on the home as above.

```ts
type TerminalTargetRequest =
  | { kind: "home" }
  | { kind: "agent"; remoteAgentId: string }   // an existing sandbox: the agent's checkout
  | { kind: "machine"; nodeId: string };       // a machine; the home checkout when it is the home

interface TerminalTarget {
  kind: "home" | "agent" | "machine";
  nodeId?: string;               // absent for a cloud home that is not running
  remoteAgentId?: string;        // kind "agent"
  label: string;                 // the machine's name; for "agent" the agent's name
  machineName?: string;          // kind "agent": the machine or sandbox it runs on
  available: boolean;
  reason?: "offline" | "update-required" | "home-unavailable" | "agent-stopped";
}
```

| Method | Params | Result |
| --- | --- | --- |
| terminal.targets | workspaceId (req) | `{ targets: TerminalTarget[] }`; owner and managers; gated by `terminalTargets: 1`. Rows in order: the home; then this workspace's remote agents with a live checkout (`kind: "agent"`), newest first; then every other machine in the [ordered machine list](#ordered-machine-list) with a `nodeId` (exposed machines and running cloud machines). A machine that is the home is listed once, as the home. Rows that cannot open a terminal now are listed with `available: false` and a `reason`. |

1. **Home.** `{ kind: "home" }` and `{ kind: "machine", nodeId }` of the home's
   machine both open in the home checkout, with the usual `home-unavailable`
   rules.
2. **Sandbox.** `{ kind: "agent", remoteAgentId }` opens the user's shell in
   that agent's checkout on its machine or cloud sandbox. `cwd` is relative to
   that checkout. The agent must belong to `workspaceId`. A stopped cloud
   sandbox is not started: the call fails. The terminal ends when the
   checkout is removed, and while it is open the checkout counts as in use.
3. **Machine.** `{ kind: "machine", nodeId }` of a machine that is not the home
   opens the user's shell in the machine user's home directory. No workspace
   checkout is made there. `cwd` is relative to that directory.
4. **Who.** As for home terminals: owner and managers; collaborators get
   `-32003`. A machine that is not the home also needs host execution (host
   owner or host member); other callers get `-32003`, and `terminal.targets`
   omits machine rows for them. Off the home, an absolute `cwd` is refused
   with `-32602`.
5. **Rows.** Each `terminal.list` row of a terminal opened on a target carries
   `target: TerminalTarget` (as it was at create); a home terminal's row omits
   it. The terminal's buffer, replay offsets and multi-client attach stay on
   the orchestrator, as for home terminals.
6. **Errors.** `-32602` with `data.code`: `terminal-target-unknown` (no such
   machine, or the agent is not in the workspace), `terminal-target-unavailable`
   (`data.reason` as in `TerminalTarget.reason`), and `machine-update-required`
   (the machine's link is below nodeProtocol 29).
7. **Link.** The orchestrator sends `ptyOpen` with `agentId` or `machine: true`
   instead of `homeId` ([terminals on other targets](../node-link.md#terminals-on-other-targets-nodeprotocol-29)).

##### Reported daemon mode

A daemon reports its running mode as
`daemonMode: "regular" | "node" | "orchestrator"` in three places (additive,
docs first):

- `client.hello` `server.daemonMode` ([§5.17](./client-hello.md));
- the `host.status` result root ([§5.14](./execution-locus.md));
- the `pairing.getInfo` result
  ([§5.12](../05-method-catalog.md#pairinggetinfo-local-only)).

The value is the mode of the running process, so `intentd serve --node` reports
`"node"` even while the setting `daemon.mode` is `regular`. A pending setting
change is not reported until the next start. Older daemons omit the field:
absence means **unknown**, not regular. For those daemons a client probes once,
after `client.hello`, with a method outside the node-mode list (for example
`workspace.list`). A `-32003` refusal with `data.code: "node-mode"` means node.
A result, or an error without that code, means regular. A transport failure or
timeout leaves the mode unknown, and the client probes again on the next
connection. The field grants no caller authority, and a client reads it again
on every connection because the mode can change across restarts. Every daemon
that knows orchestrator mode reports the field, so the probe never needs to
detect it. A client that reads an unknown value treats the mode as unknown
and the daemon as one that can be the current backend.

##### Node setup and pairing

Setup asks which kind of daemon to run and steers new users to the full daemon.
The installers (`install.sh`, `install.ps1`) ask when they run interactively
(`install.sh` reads `/dev/tty`, so the prompt works under `curl | sh`):

```text
How will you use this computer?
1) Run Intent here (recommended if you're just getting started): workspaces, agents and the app connect to it.
2) Node only: lets another Intent run agents on this computer; nothing else runs here.
```

1. Enter selects option 1 (Run Intent here). Scripted installs use the flag
   `--daemon-mode=full|node|orchestrator` or the environment variable
   `INTENTD_DAEMON_MODE=full|node|orchestrator` (flag, then variable, then
   prompt). When setup is not interactive and neither is set, it uses `full`.
   `full` is the installer name for `daemon.mode: "regular"`. The flag is not
   `--mode`: `intentd serve --mode` already selects connection locality.
2. Fresh `node` and `orchestrator` installs pre-seed `config.toml` before the
   first start so the daemon boots directly in that mode. A fresh `node`
   install turns the Tailcat tunnel on and runs `intentd pair --node --tunnel`:
   the consent prompt, then the network interface picker with the Tailcat
   tunnel row pre-checked. Setup ends by printing the QR code and the
   `intent://node` link ([node invites](#node-invites-and-claim)), with the
   one-line note that the link works once, when it expires, and that
   `intentd pair --node` makes a new one. A node install never prints the owner
   `intent://pair` link. Re-installs enforce the one-way upgrade ladder
   (`node → orchestrator → regular`) and reject downgrades with an explanation
   pointing to `intentd uninstall` (which preserves workspaces on disk).
3. An unattended node install runs `intentd pair --node --yes --tunnel` and
   prints a tunnel-only node link (empty `host=`, `tc=` present) and the same
   note.
4. Without the login service, and in the `.deb` `postinst` (which cannot
   prompt), setup only prints the commands for a node: set `daemon.mode`, start
   the daemon, then `intentd pair --node --tunnel`.

Full installs are unchanged: they do not pair.

**Tunnel on by default when pairing (both modes).** The rule depends on
`server.bindAddress`, not on whether the tunnel setting was ever saved: a full
daemon writes every setting to `config.toml` at startup. When `intentd pair`
turns external connections on and every bound address is loopback
(`127.0.0.1` / `::1`; the fresh-install default is `127.0.0.1`), the interface
picker pre-checks the Tailcat tunnel row, and `intentd pair --yes` turns the
tunnel on with the listener. With a loopback-only bind this overrides a saved
`false`, because without the tunnel pairing cannot succeed. The user can still
clear the row in the picker. A bind with any LAN address, or an unspecified
bind (`0.0.0.0` / `::`, which counts as all interfaces), keeps its saved tunnel
choice. This is a deliberate change for full daemons too:
before, `pair --yes` on a fresh install stayed loopback-only and failed with
"listener is bound to loopback only and no tunnel is active"; now it prints a
tunnel link. A full daemon that was never paired does not start the tunnel:
the tunnel starts only when pairing turns external connections on, and a daemon
whose listener is already on is not changed by this default.

`intentd pair --tunnel` sets `server.tunnel.enabled: true` before pairing,
whatever the saved value, so the tunnel row is pre-checked and `--yes` pairs
through the tunnel. The setting is in the `server.*` group, so it is allowed in
node mode.

When `intentd pair` turns the tunnel on (by default or with `--tunnel`):

1. It sends the tunnel change in its own `settings.update`, after the listener
   is on. If the sidecar fails to start, pairing continues with the listener
   alone and prints a warning; the link then has only the direct hosts, or the
   loopback-only error when there are none.
2. It waits for `tcAddress` in `system.status`, with a bounded timeout, before
   it reads `pairing.getInfo`, so the link carries `tc=`.

The pair link of a node carries the hint `mode=node`
([`pairing.getInfo`](../05-method-catalog.md#pairinggetinfo-local-only)). For
`intentd pair --host <h>`, which builds the link from `server.pairingInfo`, the
CLI reads the mode from `host.status` first and adds the same hint. The link of
a regular daemon has no `mode` param, and a link without one means a full
daemon. The hint lets a client choose a section before it connects, but it is
not authoritative: after the credential test the client uses the reported
`daemonMode` (or the probe above) and moves the row if the two disagree.

##### Machines and Nodes in the app

Settings → Machines shows two lists:

- **Machines**: full daemons, which can be the current backend.
- **Nodes**, shown only when there is at least one node, with the description
  "Nodes only run agents." A node never becomes the current backend and never
  opens a backend window.

The client stores the detected kind on the saved connection and checks it again
on each connection. Adding a node by any route (the Add machine dialog, the
**Paste intent:// link** item of the Add machine menu, or opening an
`intent://pair` link) saves it, then asks whether to make it available to the
current backend: **Make available** runs the [expose flow](#expose-flow),
**Not now** keeps the node saved and offers the expose action on its row. The
client accepts a node only when the client offers remote agents and the
current backend can run agents on other machines. It refuses the node when:

- remote agents are off in the client (its Labs flag): the error points to
  Settings → Labs;
- the current backend does not advertise `remoteMachines: 1`: the error names
  the backend, and the user updates it and adds the node again.

A refused node is not saved, on every route, including a node detected only
after its credential test (for example a link without the `mode=node` hint).
The check applies to new and already-saved nodes alike: a refused link changes
nothing. An accepted link for a node that is already saved updates its
credential, and the prompt appears only if the node is not yet available to
the current backend.

The paste item parses the link, tests the credential with `principal.me` and
detects the mode. A full daemon is added to Machines with no dialog; a node is
added to Nodes and gets the prompt above, or is refused as above. Errors show
inline. The pairing token
stays in the main process and the secret store, as for every other saved
connection.

An `intent://node` link (opened, or pasted with the same **Paste intent://
link** item) is not a saved connection: the client parses it, applies the same
two refusals (Labs flag off; current backend without `remoteMachines: 1` or
without `remoteMachineClaim: 1`), then asks to make the machine available to
the current backend and calls `remoteMachines.claim`. On success the machine
appears in the backend's machine list under Nodes (`remoteMachine:changed`); the client never connects to
it directly, so it has no owner actions for it. Errors show inline with the
[claim errors](#claim-errors) messages.

With `cloudMachineEntries: 1`, the Nodes list also shows each
[E2B entry](#named-e2b-entries) by name, with its live sandboxes under it,
because cloud machines only run agents too; Nodes then shows when there is a
node or an entry. Start On lists each entry as "E2B · <name>". Without the
flag, the single E2B provider stays where older clients show it.

**One ordered list (`machineOrder: 1`).** Against a backend with
[`machineOrder: 1`](#ordered-machine-list), the Nodes section and the
"Machines <backend> can run agents on" section become **one list** of every
row of `remoteMachines.order`: "This computer" (regular mode only), exposed
full daemons, nodes and cloud entries with their live sandboxes under them,
in the stored order. The first row is marked as preferred. The owner reorders
it by drag and by the row menu's **Move up** / **Move down** items (keyboard
accessible); each reorder sends `remoteMachines.setOrder` with the whole
list, and an `order-stale` answer reloads the list. Members see the list read
only. Saved connections to full daemons that are not exposed to this backend
stay in the Machines list above it. Start On pickers list machines in the
same order.

On an [orchestrator](#orchestrator-mode) the app shows the backend as
"Orchestrator — agents run on your machines", the list has no "This
computer" row, and Start On has no "This machine" choice.

##### Remote machine errors

Placement keeps `-32602` `placement-unavailable` and its `no-capacity` and
`unsupported-platform` reasons, and adds `machine-unreachable`,
`machine-unknown` (no exposed machine has that `nodeId`) and `machine-revoked`.
For `no-capacity` the machine's limits decide and the launch is **refused, never
queued**. The data adds `limit: "count" | "memory"`, then `runningAgents` and
`agentCap` for `count`, or `chargedMemoryBytes` and `memoryBudgetBytes` for
`memory`, and `retryable: true`, so the delegating model decides what to do.
With several candidates, `machines[]` carries those fields per machine.

```json
{"code":-32602,"message":"No capacity on Build box: 4 of 4 agents running","data":{"code":"placement-unavailable","reason":"no-capacity","nodeId":"d-build-box","limit":"count","runningAgents":4,"agentCap":4,"retryable":true,"observedAt":"2026-10-30T00:00:00Z"}}
```

`profile-not-remote-compatible` is `-32602`, raised before any write by
placement (`agent.create`, `agent.delegate`, `agent.wakeOrCreate`'s creation
branch, `workspace.create`'s `initialAgent`) and by `agent.setModel` on a remote
agent when the [launch rules](#placement-across-machines) refuse the provider
reference:

```ts
interface ProfileNotRemoteCompatibleData {
  code: "profile-not-remote-compatible";
  providerRef: string;               // the reference as given (a profile ref or a bare base id)
  name: string;                      // the configuration's display name, for example "Work" or "Default"
  reason: "account-folder" | "no-env" | "not-marked" | string; // open enum, as on RemoteIncompatibility
  keys: string[];                    // account-folder: variable names only, never values; no-env / not-marked: []
}
```

The message is written for the user and for a delegating model. It names the
configuration, says why, and says how to fix it. It is not retryable: a setting
must change first. The messages are:

| Case | Message |
| --- | --- |
| Profile, `not-marked` | "Work isn't marked for remote machines. Turn on Use on remote machines for it in Settings → Providers → Claude Code, or pick a configuration that is marked." |
| Profile, `no-env` | "Work has no environment variables to send to a remote machine; add an API key or token in Settings → Providers → Claude Code, or pick a remote-ready configuration." |
| Profile, `account-folder` | "Work uses an account folder (CLAUDE_CONFIG_DIR) that only exists on this backend, so it can't run on another machine; pick a configuration that uses an API key or token and is marked for remote machines." |
| Default, `not-marked`, on a cloud machine | "Default isn't marked for remote machines, and a cloud machine has no sign-in of its own; pick a profile with an API key or token that is marked for remote machines." |
| Default, `no-env`, on a cloud machine | "Default has no environment variables to send, and a cloud machine has no sign-in of its own; pick a profile with an API key or token that is marked for remote machines." |
| Default, `account-folder`, on a cloud machine | "Default uses an account folder (CLAUDE_CONFIG_DIR) that only exists on this backend, and a cloud machine has no sign-in of its own; pick a profile with an API key or token that is marked for remote machines." |

`machine-not-signed-in` is `-32602`, raised before any write by placement and by
`agent.setModel` on a remote agent, when a
[machine sign-in launch](#placement-across-machines) would run on machines whose cached report
says the provider is `signed-out` or `auth-failed`. It is raised when the named
machine is signed out, or when sign-in status is the only reason no candidate
remains:

```ts
interface MachineNotSignedInData {
  code: "machine-not-signed-in";
  providerRef: string;  // the bare base id
  machines: { nodeId: string; name: string; status: "signed-out" | "auth-failed"; observedAt: string }[];
  retryable: boolean;   // true when a listed report is older than 1 hour
}
```

This is how a provider that a machine does not offer is refused: it is signed
out there, and this backend has no marked profile of that provider to
[auto-pick](./provider-profiles.md#remote-auto-pick). With one, admission sends it
instead and no error is raised. `agent.setModel` to the Default on a signed-out
machine is still refused, since it does not auto-pick. The
agent-facing machine list leaves such a provider out for that machine
([which providers a machine offers](./provider-profiles.md#which-providers-a-machine-offers)).
Its message reads, for example, "Claude Code isn't signed in on Build box, and
Default sends no sign-in of its own. Sign in to Claude Code on Build box, or pick
a profile with an API key or token that is marked for remote machines." A machine whose status is `unknown` is still tried. If that launch fails
on authentication, the agent gets `placementError.code`
`node-provider-signed-out` ([machine codes](../node-link.md#machine-start-failure-codes)),
with a detail of the same form, and the machine's report then reads `auth-failed`.

`model-unavailable` is `-32602`, raised before any launch when no candidate
lists the requested model, and by `agent.setModel` on a remote agent whose
machine does not offer the target provider or model (then `machines` lists
only that machine):

```ts
interface ModelUnavailableData {
  code: "model-unavailable";
  provider: string;
  model: string;
  machines: { nodeId: string; name: string; platform: { os: string; arch: string };
              status: MachineProviderStatus; models: string[]; observedAt: string }[]; // models: at most 50
  retryable: boolean; // true when a listed report is stale or its machine was unreachable
}

type MachineProviderStatus =
  | "signed-in" | "signed-out" | "unknown" | "auth-failed"
  | "cli-missing" | "prerequisite-missing" // the report's own provider status
  | "disabled";                            // provider switched off on that machine
```

`status` is the provider's status in that machine's
[capabilities report](../node-link.md#capabilities-report). When there is no
report or it does not list the provider, the first matching rule applies
(`models` is empty):

1. `disabled` when the report's `disabledProviders` names it: the provider is
   switched off in the machine's own `providers.enabled`, whether or not it is
   installed;
2. `unknown` when the machine has no report yet, or its report lists no
   providers and no `disabledProviders` (the machine has not looked at its
   providers yet);
3. `cli-missing` otherwise, including every absent provider of a machine that
   does not send `disabledProviders` and still lists other providers.

Placement refreshes a machine without a report before deciding; one it cannot
reach is left out of `machines` and makes the error `retryable`. So a
report-less entry comes from `agent.setModel` on a remote agent whose machine
has not reported. `status` is an open set: values may be added without a version
bump, and a client treats an unrecognized value as a generic unavailability.

Its message is written for the model: "Model X isn't available on <machine>;
it has: …", naming each machine's provider status. A `disabled` machine reads
"disabled on <machine>", so the user knows to switch the provider on there
rather than install it.

`machine-update-required` (`-32602` from placement, add and refresh) carries
`{ machineVersion, backendVersion, update: "machine" | "backend", reason? }`.
`reason` is present only from placement, as `"prepared-checkout"` when the
machine links below nodeProtocol 10 and the workspace needs a
[prepared checkout](#prepared-checkout); clients treat an unknown `reason` as
a plain update request.
`machine-unreachable` from `remoteMachines.add` / `refresh` is `-32603` with
`attempts: [{ route, error }]`, where `error` is the executor link's code (for
example `node-link-certificate-mismatch` or `node-link-unauthorized`).
From `remoteMachines.remove` with `stopAgents: true` it also carries
`unconfirmedStops: string[]` (agent ids whose stop the machine has not
acknowledged), and `attempts` is empty when the link was up but the
acknowledgements did not arrive in time.
`machine-revoked` from `refresh` is `-32603`. `machine-in-use` and `not-found`
are `-32602`. Errors never include the
token.

The [cloud machines](#cloud-machines-e2b) add three codes. None of them
carries the key. In all three, `provider` is the entry's cloud provider
(`CloudProviderKind`); a client shows the provider's name in the message it
writes, and treats an unknown provider as a cloud provider without a name.

`cloud-machine-unavailable` means the provider cannot start or keep a sandbox:

```ts
interface CloudMachineUnavailableData {
  code: "cloud-machine-unavailable";
  provider: CloudProviderKind;
  cloudMachineId?: string;           // the entry, when one was named or resolved
  reason: "not-configured" | "key-rejected" | "entry-required" | "api-error"
        | "template-missing" | "bootstrap-failed" | "sandbox-lost"
        | "project-missing" | "permission-denied" | "no-capacity"
        | "relay-unreachable" | string;   // open enum
  retryable: boolean;
  status?: number;                   // the provider's HTTP status, when it answered
  entries?: { cloudMachineId: string; name: string; provider: CloudProviderKind }[]; // only with "entry-required"
  action?: string;                   // only with "permission-denied": the refused call, for example "create-service"
  relayUrl?: string;                 // only with "relay-unreachable": the relay map URL the sandbox could not use
}
```

`not-configured` and `key-rejected` are `-32602` from placement and
`cloudMachines.configure` (not retryable: the owner must save a working key).
`project-missing` (the Northflank or Vercel project does not exist or the
token cannot see it) and `permission-denied` (the token lacks a Northflank permission;
`action` names the call: `read-project`, `list-services`, `create-tag`,
`create-volume`, `create-service`, `exec`, `pause`, `resume` or `delete`; on
Agent37 the calls of [Agent37 entries](#agent37-entries), and on Vercel the
calls of [Vercel entries](#vercel-entries)) are
`-32602` from `configure` and placement, and an agent's `placementError` when
a start or resume is refused; they are not retryable.
`entry-required` is `-32602` from placement only, and not retryable: the
placement named no entry and several candidates exist: for `target: "e2b"`,
several E2B entries and none is `"e2b"`; for `target: "cloud"`, which never
falls back to `"e2b"`, more than one entry of any provider
([placement on a cloud machine](#placement-on-e2b)); its message lists the
candidate names.
The others are `-32603` from `cloudMachines.configure`, `pause` and `kill`, or
an agent's `placementError` after the reply: `api-error` (the provider failed or was
unreachable, retryable), `template-missing` (no template or image tagged with this backend's
exact version), `bootstrap-failed` (intentd, tailcat or the credential mint failed in
the sandbox, or Northflank could not pull the image), `sandbox-lost` (the
provider removed a sandbox, or its Northflank volume, that had an agent) and
`no-capacity` (Agent37 had no room for the entry's instance type and size in
its region, at a start or a wake; retryable; the message names the type, size
and region and says to try again later or pick another size or region; the
backend never falls back to another region) and `relay-unreachable`
(`server.tunnel.derpUrl` is set and the sandbox could not fetch that relay map
or reach its relay, at a start or a resume; retryable; `relayUrl` names it; the
backend never falls back to the default relay, see [the relay](#sandbox-lifecycle)). The
message says no sandbox was left behind, or that the agent's pushed work is
kept.

When the provider rejects the saved key (for example the owner revoked it there), the
entry's `state` becomes `key-rejected` and `cloudMachines.pause` of its sandboxes fails with
`-32602` `cloud-machine-unavailable` reason `key-rejected`. `cloudMachines.kill`
and `remove` still succeed: they send the final stops they can, then remove the
backend's machine rows and leases. A sandbox the provider would not delete stays in the
owner's account; the reaper deletes it once a working key is saved for
that entry.

`cloud-profile-required` is `-32602`, from placement and from `agent.setModel`
on an agent on a cloud machine, before any write, when the launch would send no
`profileEnv`:

```ts
interface CloudProfileRequiredData {
  code: "cloud-profile-required";
  provider: CloudProviderKind;
  cloudMachineId?: string;
  providerRef: string;               // the reference as given
}
```

Its message reads, for example, "Work uses this backend's Claude sign-in, which
E2B can't use; pick a profile with an API key or token." It is not retryable.

`cloud-quota` means the provider refused for a plan limit: too many running sandboxes, too
many requests, or a size the project's plan or limits do not allow (for example
`8x16` on E2B Hobby, or a Northflank project quota). Intent sets
no limit of its own.

```ts
interface CloudQuotaData {
  code: "cloud-quota";
  provider: CloudProviderKind;
  cloudMachineId?: string;           // the entry whose project refused
  limit: "concurrency" | "rate" | "plan";
  retryAfterSeconds?: number;        // from the provider's Retry-After
  retryable: boolean;                // false for "plan"
}
```

It is `-32602` from `cloudMachines.pause` and `kill`, an agent's
`placementError` when a create is refused, and the turn's error when a resume
is refused. The backend retries a `rate` refusal itself before it reports one.
A `plan` refusal is `retryable: false`: the owner must pick a smaller size, or
use E2B Pro and ask E2B support to raise the project's limits; the message names
both. On Northflank, a refusal for the project's or account's quota (resource
count, vCPU, memory or volume size) is `limit: "plan"`, and its message says to
pick a smaller size or raise the quota at Northflank; a `429` is `rate`. On
Agent37, an empty wallet (`402`) is `limit: "plan"`, not retryable, and its
message says to top up the Agent37 wallet; the workspace's awake memory limit
(`409` `instance_limit_reached`) is `limit: "concurrency"`, retryable, and its
message says to pause another Agent37 machine or raise the limit at Agent37; a
`429` is `rate`. On Vercel, a size above the plan's vCPU limit (`400` naming
`resources.vcpus`) is `limit: "plan"`, not retryable, and its message says to
pick a smaller size or change the Vercel plan; a refusal for the team's
`429` (the request rate, or the team's concurrent sandboxes or vCPU
allocation rate) is `rate`. The [session cap](#vercel-stop-and-resume) is
not an error.

##### Diagnose a stuck runner

When agents on a machine do not start, ask the live machine what it waits
on. No restart is needed, and no log reading:

```sh
intentd status            # on the machine: the runnerWaits block
intentd call system.status | jq .runnerWaits
```

`system.status.runnerWaits` ([§5.7](../05-method-catalog.md#systemstatus--runner-waits-additive))
has one entry per backend the machine runs agents for. Read it in this
order:

1. **`launches`**: each launch whose agent has not started, longest waiting
   first. `waitedMs` counts from the launch frame, `stageMs` from the start
   of `stage`. The stage says what the launch waits for:
   - `checkoutRemoval`: the removal of the agent's previous checkout (a bind
     sweep or a final stop).
   - `reclaim`: idle local agents being stopped to free a slot.
   - `homeLock`: another operation on the agent's home. Find the home in
     `homeLocks` to see which one.
   - `homeSetup`: the home's setup script.
   - `checkout`: the agent's own checkout (fetches, the caches' lock, its
     setup script). See `cacheLock`.
   - `provider`: the provider process and its ACP session.
2. **`homeLocks`**: each home lock held or waited for. `holder.op` is the
   operation that holds it (`open`, `reopen`, `push`, `stop`, `purge`, or
   `removePartialCheckout` after an open that did not finish) and
   `holder.heldMs` how long. `waiters` are the operations waiting behind it.
   `lock: "stop"` is the separate one-stop-at-a-time lock of a home.
3. **`cacheLock`**: the machine's checkout caches' lock, when held or waited
   for, with the git operation that holds it (`checkout`, `seed`,
   `checkout_modules`, `prune`, `remove`, ...).

A holder with a large `heldMs` is the cause; the waiters and the launches
behind it are the effect. For example, an `open` that holds a home for
14 minutes with a `reopen` waiting and a launch in `homeLock` means the
home's fresh checkout stalled, and the launch waits for it. The machine log
has the detail of that operation (search for the home id). An empty entry
means nothing is in flight for that backend.

##### Link traffic capture

The owner can record the frames of this daemon's
[executor links](../node-link.md#daemon-to-daemon-executor-link-nodeprotocol-7)
to see what crosses them, for example in the frontend's developer console.
Capture is off until the owner starts it, holds a bounded in-memory buffer,
masks secrets before a record enters the buffer, and is cleared when it stops.
It is never persisted and does not survive a daemon restart. While it is off,
the links do no capture work.

`client.hello.server.capabilities.remoteLinkTraffic: 1` means the daemon
implements the methods and event below. A daemon advertises it only together
with `remoteMachines: 1`, so never in [node mode](#node-mode). One daemon
records both roles: as a backend, the links it dials to exposed machines
(`peer.kind: "machine"`); as a machine, the links backends hold to it
(`peer.kind: "backend"`). Only `/node/link` frames are recorded, including the
`hello` / `welcome` handshake; `/node/git` sessions are not.

The methods are owner-only and daemon-global, with the same classification
as `remoteMachines.*`: members and guests get `-32003`. In node mode they fail with `-32003`
`data.code: "node-mode"`.

| Method | Params | Result |
| --- | --- | --- |
| remoteLinkTraffic.start | payloads? (boolean, default `true`) | `{ capture: LinkTrafficCapture }`; turns capture on. While it is already on, it keeps the buffer and only updates `payloads` |
| remoteLinkTraffic.stop | — | `{ capture: LinkTrafficCapture }`; turns capture off and clears the buffer and counters, returning `active: false`, `retained: 0`; a no-op when off |
| remoteLinkTraffic.snapshot | afterSeq? (exclusive), limit? (default 500, max 2000) | `{ capture: LinkTrafficCapture, records: LinkTrafficRecord[] }`; retained records with `seq > afterSeq`, oldest first; empty while off |

A snapshot also stops before its records pass 448 KiB of JSON, so it can return
fewer than `limit` records (always at least one when any match). Page with
`afterSeq` until the last `seq` is `capture.nextSeq - 1`.

```ts
interface LinkTrafficCapture {
  active: boolean;
  startedAt?: string;       // RFC 3339 UTC, while active
  payloads: boolean;        // whether records carry `payload`
  maxRecords: number;       // buffer size, 2000
  maxPayloadBytes: number;  // 65536, measured on the redacted JSON
  retained: number;         // records in the buffer now
  evicted: number;          // records pushed out of the full buffer by newer ones
  dropped: number;          // records lost because the capture queue was full
  oversized: number;        // records kept without their payload because it was too large
  nextSeq: number;          // the seq the next record gets
}

interface LinkTrafficRecord {
  seq: number;              // starts at 1 when capture turns on; a start while on keeps counting
  at: string;               // RFC 3339 UTC, millisecond precision
  direction: "in" | "out";  // relative to this daemon
  peer: { kind: "machine" | "backend"; id: string; name?: string };
  frameType: string;        // the frame's `type`, for example "launch" or "journal"
  agentId?: string;         // when the frame names an agent
  requestId?: string;       // on request, response and cancelRequest frames
  bytes: number;            // the frame's encoded size on the wire
  summary: string;          // one short line, already redacted; on a request frame, names the forwarded workspace method
  payload?: unknown;        // the redacted frame, when `payloads` is on and it fits
  truncated?: boolean;      // true when `payload` was omitted for size
}
```

`peer.id` is the machine's id on a backend and the backend's daemon id on a
machine. `peer.name` is the exposed machine's name on a backend and the
executor credential's backend name on a machine, when it has one.
`seq` restarts at 1 only when a `start` turns capture on from off; a `start`
while capture is on (for example to change `payloads`) keeps the buffer and
continues the sequence, so `snapshot({ afterSeq })` never skips a record.
`frameType` is open: clients show an unknown type as text.
Every `request` frame's method is `workspace.call`, so its `summary` names the
forwarded method from its params instead, for example `note.read`.

The links hand records to capture without waiting: a full capture queue drops
the record and counts it in `dropped`, so capture never delays a frame. A
payload larger than `maxPayloadBytes` is omitted, the record is kept with
`truncated: true`, and `oversized` counts it.

`remoteLinkTraffic:records` carries `{ records: LinkTrafficRecord[], capture:
LinkTrafficCapture }`. It is batched (at most every 250 ms, at most 100
records per event) while capture is on, and delivered like any other event
through [`events.subscribe`](../06-events.md#61-eventssubscribe), to owner
connections only. Every `start` (including one that only changes `payloads`)
and every `stop` that turns capture off also emits it with `records: []` and
the new `capture` state, so every owner client sees capture start and stop; there is
no separate start or stop event. A client calls `snapshot` with the last `seq`
it holds to fill a gap.

**Redaction.** Secrets are masked as `"***"` before a record enters the buffer,
in `payload` and `summary` alike, and this cannot be turned off:

- `launch.profileEnv.env[].value` (a `null` value stays `null`; keys,
  `providerRef` and `fingerprint` stay visible);
- `scriptStart.env[].value` (keys stay visible);
- `secretPut.value` (protocol 14; `agentId` and `name` stay visible);
- `forgeToken.token` (protocol 15; `host` stays visible);
- `nodeInviteReply.uri` (protocol 25; `requestId` and `outcome` stay visible);
- at any depth of a `request` or `response` frame's params or result, every
  value inside a member named `env`: in the `{ key, value }[]` form each
  `value`, and in the object form each member's value (keys stay visible). This
  covers saved-script environments in forwarded `script.create` params and in
  script rows returned to a remote agent;
- at any depth of any frame, including request params and response results,
  the value of every key whose name contains a match for
  `token|secret|password|credential|authorization|cookie|private.?key|cert`
  (case-insensitive, unanchored), except the identifiers `fingerprint`,
  `credentialId`, `stopId` and `requestId`. A string value becomes `"***"`
  and an object or array value is replaced whole; number, boolean and `null`
  values stay, so usage counts such as `inputTokens` remain readable;
- every string value that starts with `-----BEGIN` (certificates and keys).

The executor token travels in the upgrade request, not in a frame, so it is
never recorded. These rules cover the
[profile environment](../node-link.md#provider-credentials-profile-environment),
[script environments](../node-link.md#saved-scripts-nodeprotocol-8),
[agent secrets](../node-link.md#secrets-on-the-machine-nodeprotocol-14)
and any secret a frame carries.

##### Machine transfer

*(Additive, docs first.)* `client.hello.server.capabilities.machineTransfer: 1`
means the daemon implements copy-only transfer of a host's runners (exposed
machines, invite-only nodes, cloud entries, runner order and strategy) and saved
hosts to another connected host. It is advertised only together with
`remoteMachines: 1` (regular and orchestrator modes; never in
[node mode](#node-mode)).

All methods below are strictly owner-only: they are on neither the collaborator
nor the member allowlist, are refused in node mode (`-32003` `node-mode`), and
recheck the durable owner role in depth. Secrets (`inviteUri`, cloud `apiKey`,
saved-host `token`) are never stored in SQLite rows, never logged, never placed
in events, and never returned to renderer processes.

| Method | Params | Result |
| --- | --- | --- |
| remoteMachines.transferExport | targetBackendId?, targetBackendName?, includeInvites? (boolean, default `true`) | `{ sourceBackendId, sourceBackendName, runners, cloudEntries, order, strategy, roles? }` (`roles` with `machineRoles: 1`: `{ row: MachineOrderKey, role: MachineRole }[]`); when `includeInvites: false` returns a secret-free preview; when `true`, asks each exposed runner over `nodeProtocol 25` (`nodeInvite`) for a single-use 5-minute `intent://node` URI and includes cloud entry `apiKey`s from the secret store; `runners` never lists the backend's own [local runner](#local-runners) (older daemons list it as a `failed` or `unreachable` entry: its invite has no route) |
| remoteMachines.transferImport | runners?, cloudEntries?, order?, strategy?, roles?, savedHosts? | `{ runners, cloudEntries, orderApplied, strategyApplied, rolesApplied?, savedHosts? }`; claims each runner invite (skipping self and already-present non-revoked runners), imports each cloud entry (skipping matching `id` or `(provider, name)`), merges `order`, applies `strategy` and `roles`, and optionally imports `savedHosts` (`SavedHostInput[]`, producing `SavedHostTransferItem[]`) |
| savedHosts.list | — | `{ hosts: SavedHost[] }`; metadata only, never returns bearer tokens |
| savedHosts.upsert | hosts (req, `SavedHostInput[]`, max 256), mode? (`"import"` \| `"sync"`, default `"sync"`), replaceAll? (boolean, default `false`) | `{ items: SavedHostTransferItem[], hosts: SavedHost[] }`; skips entries matching this daemon's own WSS fingerprint; deduplicates by `fp:<FINGERPRINT>`, `addr:<host>:<port>` or `tc:<tcAddress>`; in `"import"` mode keeps existing entries untouched; stores tokens in the secret store under `savedHosts.<id>.token` and emits owner-only `savedHosts:changed` |
| savedHosts.remove | id (req) | `{ ok: true }`; deletes the saved host row and its token from the secret store; unknown id is a no-op; emits `savedHosts:changed` |
| savedHosts.exportSecrets | — | `{ hosts: SavedHostWithToken[] }`; owner-only read including bearer tokens from the secret store for local desktop import and `intentd machines transfer` |

```ts
interface SavedHost {
  id: string;
  label: string;
  host: string;
  hosts: string[];
  port: number;
  fingerprint: string;
  tcAddress?: string;
  hostname?: string;
  detectHosts: boolean;
  accent?: string;
  deviceIcon?: string;
  detectedDeviceKind?: string;
  daemonMode?: "regular" | "node" | "orchestrator";
  updatedAt: number;
}

interface SavedHostInput {
  id?: string;              // optional; reused when valid or generated on create
  label: string;            // required, non-empty
  host?: string;            // required unless `tcAddress` provides a route
  hosts?: string[];         // optional list of additional hostnames/IPs
  port: number;             // required, 1..65535
  fingerprint?: string;     // optional TLS SHA-256 fingerprint (normalized)
  tcAddress?: string;       // optional Tailcat address
  hostname?: string;
  detectHosts?: boolean;    // default true
  accent?: string;
  deviceIcon?: string;
  detectedDeviceKind?: string;
  daemonMode?: "regular" | "node" | "orchestrator";
  /**
   * Bearer token for the host. Required when creating a new entry (in both
   * `"import"` and `"sync"` modes): omitting it fails that item with
   * `status: "failed"` (`code: "missing-token"`). In `"sync"` mode, omitting
   * `token` on an update to an already-stored host preserves its existing
   * token in the secret store.
   */
  token?: string;
}

interface SavedHostWithToken extends SavedHost {
  token: string;            // bearer token loaded from the secret store
}

interface SavedHostTransferItem {
  identity: string;         // canonical dedup key (`fp:...`, `addr:...`, `tc:...`) or ""
  label: string;            // host label (empty on malformed input)
  id?: string;              // present when created, updated, or already-present
  status:
    | "copied"              // newly stored entry
    | "updated"             // updated an existing host in `"sync"` mode
    | "already-present"     // `"import"` mode matched an existing host (kept as-is)
    | "skipped-self"        // matched the target daemon's own fingerprint
    | "failed";             // item-level validation, missing-token, or limit failure
  code?: string;            // machine-readable reason on failure (e.g. "invalid-host", "missing-token", "limit-reached")
  error?: string;           // human-readable explanation on failure
}
```

**Partial failures and `replaceAll`.** `savedHosts.upsert` and
`remoteMachines.transferImport` process items independently and return an RPC
result even when individual items fail validation (`status: "failed"` with `code`
and `error`). Persistence errors (reading or writing the secret store or the
settings table) fail the RPC itself rather than returning an item-level failure.
When `mode: "sync"` and `replaceAll: true` are passed, existing records not
present in the sync payload are removed **only** when every item in the batch
validates cleanly; if any item fails validation, existing records and their
tokens are preserved rather than pruned.

**Transfer semantics.** Transfer is **copy-only**: the source host keeps all of
its exposed machines, cloud entries, runner order/strategy, and saved hosts. On
the target host, existing non-revoked runners, matching cloud entries, and
matching saved hosts are preserved and reported as `already-present`. For a
runner below `nodeProtocol 25`, `transferExport` reports `update-required`; a
desktop client that holds an owner connection to that runner may fall back to
`executor.mint` + `remoteMachines.add`.

**Desktop sync and CLI.** The desktop app mirrors its saved owner hosts (never
guest sessions or display-only rows) to its local daemon via `savedHosts.upsert`
(`mode: "sync"`, `replaceAll: true`) and imports incoming hosts whenever it
connects or receives `savedHosts:changed { action: "imported" }`. The CLI
provides `intentd machines list` and `intentd machines transfer <target>` (where
`<target>` is a saved host name/id or an `intent://pair` URI).

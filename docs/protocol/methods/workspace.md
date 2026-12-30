> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.1 `workspace.*` · §5.23 Usage metrics · §5.25 Worktree setup scripts.

Routing-only `workspaceId?` additions below are [prepared contract fields](../workspace-routing.md), optional on direct daemons and required for future forwarded workspace calls; existing scope and results are unchanged.

### 5.1 `workspace.*`

**Shared-host extension (10.9).** [§5.49](./shared-host-membership.md#effective-workspace-membership)
adds `canManage: boolean` to every caller-relative Workspace projection, including
mutation results and subscription snapshots/deltas. The primary and active host
members manage ordinary workspaces; a retained explicit workspace owner also has
scoped management, subject to each method's transport and service checks. Ordinary
workspace collaborators retain the restricted baseline below. `canManage` grants
neither host creation/administration nor access to guest-denied methods or events.
Members see all current/future ordinary workspaces and can create even on an empty
host; creation/import still assigns ownership to the primary. `myRole` preserves
the direct role when present, with `collaborator` supplied by inherited membership
otherwise; `ownerPrincipalId` names the real owner. Roster `Member.role` separately
remains primary-only `owner`, as specified in §5.49. Effective roster/count fields
deduplicate inherited and direct membership and exclude host members from guest-seat usage. Archive
removes workspace guests but preserves inherited host membership. The incremental
delete response, partial-progress/retry behavior and terminal events below remain
unchanged. Host-administration virtual workspaces retain their existing boundary.

| Method | Params | Result |
| --- | --- | --- |
| workspace.list | includeArchived?: boolean (default false), includeRetired?: boolean (default false) — `includeArchived: true` alone never returns `status: "Retired"` rows; see [Retired workspaces](#retired-workspaces); limit?: integer, nextToken?: string *(see [Paged workspace lists](#paged-workspace-lists))* | { workspaces: Workspace[], nextToken } — triggers background backfill: existing workspaces with a repositoryPath but missing repositoryOwner/Name are enriched from the origin remote URL (same GitHub derivation as workspace.create, non-blocking spawn, deduped per workspace per daemon lifecycle, skips non-GitHub remotes, persists updates, emits workspace:updated with changed fields). **Membership-narrowed** for a non-administrator caller: only workspaces the bound principal is a member of are returned, and every `Workspace` row carries `myRole` (`"owner"` \| `"collaborator"` \| `"manager"` under `workspaceGuestRoles: 1`), `memberCount` and `openInviteCount` (§5.48) |
| workspace.findByPullRequest *(`prWorkspaceLookup: 1`)* | url (req): string — a GitHub-form pull-request URL, `https://<host>/<owner>/<repo>/pull/<number>` (trailing path, query or fragment ignored). No `workspaceId`: daemon-global | { workspaces: PullRequestWorkspace[] } — every workspace the daemon has linked to that PR, most recently linked first; `[]` when none. Archived workspaces are included; deleted and remote workspaces never are, and retired workspaces only with the additive `includeRetired: true` param ([Retired workspaces](#retired-workspaces)). Membership-narrowed like `workspace.list`. `-32602 { code: "invalid-params" }` when `url` is missing or not a pull-request URL. See [PR workspace lookup](#pull-request-workspace-lookup) |
| workspace.get | workspaceId (req) | { workspace: Workspace } — -32602 if not found, **or** if the caller is not a member of it (same `{ code: "not-found" }`, indistinguishable by design; §5.48). Bounded payload: omits `tokenUsage` (read via `workspace.getTokenUsage`), caps `agentSummary.agents`/`agentIds` at 50 with true `count`, and caps `pullRequests` at 5 (`WORKSPACE_LIST_PR_CAP`, preserving per-PR `headSha`/`author`) with `pullRequestsTotal` when truncated |
| workspace.listPullRequests | workspaceId (req), limit?: integer (default 50, max 200), nextToken?: string *(see [Paged pull requests](#paged-pull-requests-workspacelistpullrequests))* | { pullRequests: PullRequestInfo[], total: number, nextToken: string \| null } — full merged PR pool (workspace + secondary git roots + non-cancelled PR monitors, unslimmed detail entries) in deterministic lifecycle-priority order; membership-gated like `workspace.get` (`-32602` if not found or non-member) |
| workspace.create | workspace fields (incl. repositoryPath?, baseRef?, branch?, remote?, skipIsolation? (canonical; deprecated alias skipWorktree?), skipBaseRefresh?, pullSourceBranch? *(`workspaceCreateAtomic: 1`)*, prNumber? *(`workspaceCreateAtomic: 1`)*, githubUrl?, repositoryCheckout? (GitLab selection; see [GitLab project checkout](#gitlab-project-checkout)), clonePath?, isNewRepo?, progressId?, contextLinks? (PR-aware when carrying a pr-kind link), origin? ({ kind: "proposal", agentId, proposalId })); optional initialAgent: { prompt?, name?, model?, reasoningEffort?, specialist?, provider?, behaviorPrompt?, agentType?, attachments? *(`workspaceCreateAtomic: 1`)*, imageBlocks?, fileBlocks?, metadata?, placement? } (no `agentId` — server-assigned, `-32602` if supplied); OR optional importSession *(`workspaceCreateAtomic: 1`; mutually exclusive with `initialAgent`)*: { provider, sessionId, name?, prompt?, contextReferences?, imageBlocks?, fileBlocks?, attachments? }. Every `-32602` rejection is validated pre-side-effect; see details below | { workspace: Workspace, initialAgent?: AgentLite, importedSession?: { sessionId, forked, messageCount }, proposalOrigin? } — details below. |
| workspace.update | workspaceId (req) + fields to change — the skip toggle uses the same wire names as create: skipIsolation? (canonical; deprecated alias skipWorktree?, either set ⇒ same behavior); the `workspace:updated { changes }` delta serializes it under the canonical skipIsolation name; `statusImageAssetId?: string \| null` is clearable (missing = untouched, `null` = clear, string = set — see the `statusImageAssetId` notes below); `label?: string \| null` is clearable the same way ([notes](#workspace-labels)); `autoArchiveDisabled?: boolean` ([notes](#auto-archive-opt-out)); `workDone?`. A **collaborator** member may change only `title`, `tags`, `statusMessage`, `statusImageAssetId`, `workDone` — any other key is `-32003 { code: "forbidden", detail }` (§5.48). **Archive lifecycle delegation** ([intent-hq/intentd#2066](https://github.com/intent-hq/intentd/pull/2066)): the generic row write never touches `archived` / `archivedAt` and holds `status` while the row is archived — lifecycle state moves only through `workspace.archive` / `workspace.unarchive`. An update carrying `archived` and/or `status: "Archived"` / `"Active"` applies the other fields first, then delegates the flip to those paths: `archived: true` or `status: "Archived"` runs the full `workspace.archive` teardown (guests detached, open invites revoked, hooks / monitors / turns torn down); `archived: false`, or a non-archived `status` on an archived row, runs `workspace.unarchive`. The delegated path publishes the `{ archived, status, archivedAt }` delta itself (`archivedAt` is set by the archive/unarchive path, never by a generic update field), so the update's own `workspace:updated` delta has `archived` and `status` removed from it — both arrive only in the delegated lifecycle delta — and is skipped entirely when nothing else changed. A contradictory pair (e.g. `archived: true` + `status: "Active"`) is `-32602 { code: "invalid-params" }` and nothing is written | { workspace: Workspace } |
| workspace.delete | workspaceId (req), undoDelayMs? *(v6.7)* | { success: true } — details below the table. |
| workspace.cancelDelete *(v6.7)* | workspaceId (req) | { cancelled: boolean } — cancels a pending (grace-window) deletion scheduled by `workspace.delete` with `undoDelayMs`. `true` clears the pending deletion, emits `workspace:delete-cancelled { workspaceId }` (§6.5), and drops `pendingDeleteAt` from the row; `false` is the race-safe non-error when no deletion is pending (never scheduled, already cancelled, or already committed) |
| workspace.archive | workspaceId (req) | { workspace: Workspace } — returns the refreshed record with `archived: true` / `status: "Archived"` / `archivedAt` set, so callers do not need to follow up with `workspace.get`. Emits `workspace:updated` with the full applied delta `changes: { archived: true, status: "Archived", archivedAt: <ts> }` where `<ts>` is the same ISO timestamp persisted on the row (§6.5). **Archive stops active work** ([intent-hq/intentd#896](https://github.com/intent-hq/intentd/pull/896); PR monitors: [intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067)): in-flight agent turns are gracefully interrupted, ACTIVE background hooks and ACTIVE PR monitors (§5.42) are cancelled, running scripts are stopped, and queued messages/wakes park while the workspace stays archived — see the archive active-work teardown block below. **Archive removes guests** ([intent-hq/intentd#2066](https://github.com/intent-hq/intentd/pull/2066)): the archived flip, the detach of every `collaborator` membership and the revocation of every open invite commit in **one** store transaction — atomic, so a store failure fails the call with the workspace still active — and are announced before the `archived` delta: one `workspace:updated { changes: { members: true, removedPrincipalId, memberCount } }` per detached collaborator (its queued messages dropped, as for `workspace.members.remove`), then one `{ invites: true }` when at least one invite was revoked (§5.48). The returned record's `memberCount` / `openInviteCount` are the post-sweep values. -32602 if not found. |
| workspace.unarchive | workspaceId (req) | { workspace: Workspace } — mirror of `workspace.archive`; returns the refreshed record with `archived: false` / `status: "Active"` and `archivedAt` cleared. Emits `workspace:updated` with `changes: { archived: false, status: "Active", archivedAt: null }` — an explicit JSON `null` so clients clear the field (§6.5). Re-kicks the queue drains parked by the archived gates so parked messages deliver without a manual kick; cancelled hooks and PR monitors are NOT resurrected, and neither are the collaborators and open invites the archive removed — the owner is the sole member afterwards and brings a guest back explicitly, via `workspace.members.add` or a fresh invite (see the archive active-work teardown block below). The same delta shape is also emitted by the turn-start **auto-unarchive** (see the auto-unarchive block below), which additionally stamps the additive `autoUnarchive` field into `changes` — the stamp is never present on this manual path (or `workspace.restore`). -32602 if not found. **On a `Retired` workspace** this call (and `workspace.restore`) is the manual **revive** — see [Retired workspaces](#retired-workspaces). |
| workspace.retire | workspaceId (req) | { workspace: Workspace } — moves an `Active` or `Archived` workspace to `status: "Retired"`: the workspace folder on disk is deleted while every database row (agents, conversations, notes, tasks, assets) is kept and stays readable. An `Active` workspace first runs the full `workspace.archive` teardown and gains `archivedAt`. The git branch is kept (a `worktree` checkout's in the source repository; a standalone `cow` / `direct` checkout retires only when every commit is on a remote); `skipIsolation`, plain-folder, remote and checkout-less workspaces, and folders the daemon does not own, get `-32602 { code: "retire-unsupported" }`. A standalone checkout refused for now (work no remote has, or remote agents whose machines have not confirmed their final stop) gets `-32602 { code: "retire-refused", reason, ... }` ([Retired workspaces](#retired-workspaces)). Returns the refreshed record with `status: "Retired"`, `archived: true` and `retiredAt` set; emits one `workspace:updated` delta (§6.5). Idempotent on an already-retired workspace (returns the row, emits nothing). Owner/manager only (`-32003` for a collaborator, §5.48); `-32602 { code: "not-found" }` if absent. Details: [Retired workspaces](#retired-workspaces). |
| workspace.dismissAttention | workspaceId (req), reasons?: AttentionReminderReason[] | { workspace: Workspace } — with `reasons`, acknowledges only matching current reason identity/revision pairs for the bound person and returns their fresh reminder projection; preserves pending questions, requests and raw workspace state. Omitted `reasons` retains the legacy shared `attention` clear. -32602 if not found; supplied reasons require a bound wire principal and membership. See `attentionReminder` below |
| workspace.markSeen | workspaceId (req) | { workspace: Workspace } — marks the workspace seen: advances **every top-level (no parent, non-background, non-deleted) session's per-conversation seen marker** to its `lastMessageId` through the `agent.markSeen` op (§5.5; same monotonic CAS, each advanced session emits its own `agent:updated` marker event; background/child sessions are untouched), which settles the **derived workspace `unread`** (see the `attention` bullet below) to `none` and emits ONE `workspace:attention-changed { none }` on the transition; also clears the stored legacy flag (guarded on `unread` — a persistent `review_required` survives; the clear re-checks the derivation atomically inside the guarded write, so an assistant message landing mid-call is never retired). **Marker advances are the call's contract, so failures propagate**: a failed pending-list read or per-session marker write is the call's error — the caller never sees success while a session stays unread; the one tolerated per-session failure is a racing `agent.delete` (a deleted session no longer feeds the derivation, so it is skipped). Idempotent: a re-call with nothing unseen writes and emits nothing. `updated_at` stays untouched (looking is not "activity", monorepo#1466) |
| workspace.getContext | workspaceId (req) | { items: ContextItem[] } — persisted chat-context attachments for the workspace; empty array before the first save. -32602 if the workspace is absent. |
| workspace.updateContext | workspaceId (req), items (req): ContextItem[] | { items: ContextItem[] } — atomic full-list replacement (matches the FE's `hydrate/add/remove/update` collapsed to a single authoritative-list write). Order is preserved. Emits `workspace:context-changed` with the persisted list. -32602 on missing workspace, malformed `items`, or an item with an empty `id`. |
| workspace.getAutoCommit *(v2.7)* | workspaceId (req) | { autoCommit: { enabled: boolean, source: "workspace" \| "global" } } — the effective per-workspace auto-commit state: the persisted workspace override when set (`source: "workspace"`), else the current global `git.autoCommit` setting (`source: "global"` — pre-migration rows and the virtual Chief workspace). -32602 if the workspace is absent. |
| workspace.setAutoCommit *(v2.7)* | workspaceId (req), enabled (req): boolean | { autoCommit: { enabled: boolean, source: "workspace" } } — echoes the persisted override (`enabled` is the boolean just written; `source` is always `"workspace"`), persists it across daemon restarts, and emits `workspace:updated` with `changes: { autoCommitEnabled: boolean }` (§6.5). -32602 on missing workspace, missing/non-boolean `enabled`, or the virtual Chief workspace. |
| workspace.getPrimaryClient *(v18.2)* | workspaceId (req) | { primaryClient: { clientId?, name?, hostname?, prettyHostname?, deviceKind?, source: "workspace" \| "default", resolved: { clientId, name?, hostname?, prettyHostname?, deviceKind? } \| null, target?: { clientId, via: "desktop" \| "tabs" \| "focus", name?, hostname?, prettyHostname?, deviceKind? } } } — the workspace's **primary-client pin** and the **driving client** an agent `browser.exec` (§5.9) or desktop control (§5.51) would reach right now. `source: "workspace"` + `clientId` when a pin is persisted; `source: "default"` (no `clientId`) when unpinned. `resolved` is the live client the REV-2 resolution (§5.9: pin → client of an active desktop session → host of the workspace's claimed tabs → connected client that most recently focused it → first-connected eligible client) lands on, or **`null`** when that client is offline or no eligible client is connected — so `source: "workspace"` with `resolved: null` reads "pinned but not connected". `target` (additive) names the routed client of an unpinned workspace — see **Routed client (`target`)** below. Optional `name`, `hostname`, `prettyHostname`, and `deviceKind` (additive, presence-detected, omitted when absent) mirror the client's `client.hello` identity on `resolved`, on top-level `primaryClient` when `source: "workspace"`, and on `target` — populated from the live connection when online and from the persisted `client` row when offline. The virtual Chief workspace has no row and always answers `source: "default"`. -32602 if the workspace is absent; owner and host members only (`-32003` for workspace guests). Also exposed to workspace agents as `ws.workspace.getPrimaryClient()`. See the primary-client-pin block below. |
| workspace.setPrimaryClient *(v18.2)* | workspaceId (req), clientId (req): string \| null | same `{ primaryClient }` shape as `workspace.getPrimaryClient`, built from the committed state — pins agent browser and desktop actions for this workspace to the logical `clientId` (§5.17), or **clears** the pin when `clientId` is JSON `null` (the field is required: omitted → -32602 `Missing required parameter: clientId (string \| null)`; a non-string non-null or an empty/whitespace string → -32602 `Invalid parameter: clientId must be a non-empty string or null`). Persists across daemon restarts, emits `workspace:updated` with `changes: { browserClientId: string \| null }` (§6.5; `null` spells the clear), bumps desktop assignment state so subsequent desktop control targets the new primary (requiring user consent on that device if not previously granted), and, when setting, re-homes every **claimed** tab of the workspace to the new pin (§5.45 driving-client switch — one `browser:tab-updated { changes: { hostClientId } }` per moved tab; clearing moves nothing). -32602 on a missing workspace, the virtual Chief workspace, a retired workspace, or a `clientId` the daemon has never seen complete `client.hello` (a client row minted only by anonymous `drafts.*` traffic is not pinnable); an **offline but known** client is accepted. Owner and host members only (`-32003` for workspace guests). Also exposed to workspace agents as `ws.workspace.setPrimaryClient(clientId)`. |
| workspace.getBrowserClient *(v9.9; alias of `workspace.getPrimaryClient`)* | workspaceId (req) | `{ browserClient: ... }` — backward-compatible wire alias of `workspace.getPrimaryClient` returning the identical state under the legacy `browserClient` key for pre-18.2 clients. |
| workspace.setBrowserClient *(v9.9; alias of `workspace.setPrimaryClient`)* | workspaceId (req), clientId (req): string \| null | `{ browserClient: ... }` — backward-compatible wire alias of `workspace.setPrimaryClient` returning the identical committed state under the legacy `browserClient` key for pre-18.2 clients. |
| workspace.diskUsage *(v4.2)* | workspaceId (req) | { diskUsage?: { bytes, fileCount, computedAt, breakdown }, refreshing: boolean } — on-demand poll of the workspace's cached whole-directory disk footprint (see the workspace-disk-usage block below for the payload shape and cache semantics). `diskUsage` is **omitted** (absent, never `null`) until the first walk completes and for non-qualifying rows; `refreshing: true` means a background walk is in flight (stale or first-ever poll — poll again shortly). Non-qualifying workspaces — remote, skip-isolation, the virtual Chief workspace, or a never-provisioned directory — answer `{ refreshing: false }` with the field omitted, without arming a walk. -32602 if the workspace is absent. |
| workspace.localChanges *(v9.7)* | workspaceId (req) | { roots: LocalChangesRoot[], hasUnpushedCommits: boolean, hasUncommittedChanges: boolean } — the local git work that archiving or deleting the workspace would lose or orphan, aggregated over the primary worktree and every registered secondary git root in one round-trip (see the workspace-local-changes block below for the row shape and evaluation rules). Each `roots[]` row is `{ kind: "primary" \| "secondary", gitRootId?, path, branch?, hasRemoteRefs, unpushedCount, uncommittedCount, error? }`; the two booleans are ORs over the rows' counts. `unpushedCount` is **remote-ref-relative** — commits reachable from `HEAD` but from no `refs/remotes/*` ref, saturating at 1000 (exact for never-pushed branches; commits behind a pruned squash-merged branch still count; a repo with no remote refs reports its whole history with `hasRemoteRefs: false`). Root 0 is the primary worktree when evaluated (skipped when there is no daemon-owned checkout — `isRemote` or `skipWorktree` — or the worktree is not a git repository), followed by every `gitRoot.list` root in list order — secondary roots are **always** evaluated. Per-root failures are fail-soft (`error` on that row, counts `0`; a primary whose `.git` exists but cannot be read is an `error` row, not skipped); a workspace with nothing evaluable answers `{ roots: [], hasUnpushedCommits: false, hasUncommittedChanges: false }`. -32602 if the workspace is absent. |
| workspace.transfer.plan *(v6.6)* | workspaceId (req) | { plan: TransferPlan } — details below the table. |
| workspace.import.begin *(v6.9)* | manifest (req, object), archiveSizeBytes (req, u64), archiveSha256 (req) — no workspaceId (the target id lives inside the manifest) | { importId, maxChunkBytes } — opens a staged workspace import of a transfer zip archive ([intent-hq/intentd#1101](https://github.com/intent-hq/intentd/pull/1101); the target-side counterpart of `workspace.transfer.plan`). Validates the manifest header BEFORE any bytes are staged: `formatVersion` must be understood, `creatingIntentdVersion` must match this daemon's `CARGO_PKG_VERSION` **exactly** (the error names both versions), the virtual Chief workspace is rejected, and the manifest's workspace id must not collide with an existing row OR another pending import. Staging lives under `<workspaces_root>/.import-staging/<importId>/`; `maxChunkBytes` is the per-chunk decoded cap (16 MiB, under the 40 MiB frame cap) |
| workspace.import.chunk *(v6.9)* | importId (req), seq (req, u64), data (req, base64) | { importId, seq, receivedBytes } — stages one seq-numbered slice of the archive as a per-seq file. Chunks may arrive in any order; retrying a seq is **idempotent** (per-seq overwrite, no double-count); the declared `archiveSizeBytes` guards against over-staging |
| workspace.import.commit *(v6.9)* | importId (req) | { workspace, importedRows, interruptedAgents, rehydrated } — details below the table. |
| workspace.import.abort *(v6.9)* | importId (req) | { importId, aborted } — deletes the staged session and its staging directory; idempotent (`aborted: false` when the session no longer exists, not an error) |
| workspace.export.start *(v6.11)* | workspaceId (req) | { exportId, maxChunkBytes } — details below the table. |
| workspace.export.read *(v6.11)* | exportId (req), seq (req, u64), workspaceId? | { exportId, seq, totalChunks, data } — serves one seq-numbered chunk of the sealed archive as base64. **Idempotent**: any seq may be re-requested in any order (same seq, same bytes). -32602 while the session is still building (wait for `workspace:transfer:ready`), on an out-of-range seq (the error names the chunk count), or on an unknown exportId |
| workspace.export.finalize *(v6.11)* | exportId (req), archiveSource? (bool, default false), finalStatusMessage? (string), workspaceId? | { exportId, finalized: true, workspace } — settles the source after a successful relay: applies the optional final status message, archives the workspace when `archiveSource: true` (otherwise it stays active), then unwinds the WIP snapshot commits and deletes staging. The workspace mutations run BEFORE the session is retired, so a failed mutation leaves the export intact and finalize can be retried. Only valid on a ready session — -32602 while still building or on an unknown exportId |
| workspace.export.abort *(v6.11)* | exportId (req), workspaceId? | { exportId, aborted } — cancels an export: a still-building session is flagged and the build task cleans up when it next checks between stages (quiet — no `workspace:transfer:failed`); a ready session is cleaned up inline (WIP snapshots unwound, staging deleted). **Idempotent** — an unknown exportId returns `{ aborted: false }`, not an error. The workspace stays usable; agents stay stopped (the user restarts them) |

**`workspace.create` details.**

the created agent's server-minted id is `initialAgent.id`; daemon-owned orchestration inside one idempotent op (see notes: clone → checkout (worktree or CoW) → spec seed → initial agent).

**`workspace.delete` details.**

- waits for incremental database cleanup and the final workspace-row/tombstone commit, then emits `workspace:deleted` and returns while filesystem cleanup runs in a background task (see “Incremental deletion” below for partial-progress and retry semantics) — only the git-metadata phase (worktree-registration prune + rename of the checkout to a trash path + guarded branch delete; a CoW or `direct` checkout — a standalone clone with no registration in the source repo and a branch living only inside the clone — gets just the rename, no prune and no source-repo branch delete, and **only when it sits in the daemon-owned `<root>/<workspaceId>/<repo-slug>` layout**: a standalone checkout outside that layout — the `isNewRepo` direct shape, where the checkout IS the user's chosen repository folder (§5.1) — is left untouched, deletion removes only the workspace row) holds the per-repository lock; the recursive `remove_dir_all` of the renamed trash directory runs afterwards outside the lock.
- **Delete grace window (v6.7, [intent-hq/intentd#1096](https://github.com/intent-hq/intentd/pull/1096)):** `undoDelayMs > 0` (non-negative integer; a non-integer value is `-32602`; values above the 60 000 ms cap are silently clamped, never rejected — `deleteAt` reflects the clamped value) schedules a pending deletion instead of committing — returns `{ success: true, scheduled: true, deleteAt }` (ISO commit deadline), emits `workspace:delete-scheduled { workspaceId, deleteAt }` (§6.5), and serves `pendingDeleteAt` on the row until the deadline commits the real delete (which then runs the full teardown above) or `workspace.cancelDelete` cancels it.
  Absent, `null`, or `0` keeps the immediate-delete behavior byte-identical.
  On a desktop (SQLite) daemon pending deletions are never persisted (a daemon restart drops them; the workspace survives); in orchestrator mode (Postgres) the deadline is persisted, so a pending deletion survives a restart or a takeover by another process and commits at most once at its deadline (a crash in the instant between claiming the deadline and starting the delete drops it, and the entity survives) (`workspace.cancelDelete` removes it); re-scheduling is idempotent under the registry lock (returns the existing deadline, no second timer); a committed workspace delete supersedes pending agent deletes inside the workspace

**`workspace.transfer.plan` details.**

read-only transfer preview for the Transfer/Download feature ([intent-hq/intentd#1092](https://github.com/intent-hq/intentd/pull/1092)): `plan.manifest` is the versioned export manifest — `{ formatVersion, creatingIntentdVersion, workspaceId, createdAt, tables: [{ name, rowCount, approxBytes }], assets: [{ id, sizeBytes }], git: { hasRepository, branch?, dirtyFiles, sandboxBranches, submodules } }` (`sandboxBranches` is always `[]` since protocol 16), where `formatVersion` is `TRANSFER_FORMAT_VERSION` (2 for author-preserving exports under the [transfer authorship contract](#human-authorship-in-workspace-transfers), previously 1; the import side refuses unsupported versions), `creatingIntentdVersion` is the exact daemon version (`CARGO_PKG_VERSION`; import gates on exact match), `tables` covers every workspace-scoped table with the `event` table deliberately excluded (event history stays on the source; `approxBytes` sums column byte lengths cast to BLOB — a serialized-payload estimate, not on-disk size), and `git.branch?` is omitted when unresolvable — plus the additive `git.submodules: [{ name, path, commitSha, branch?, carried, published }]` list (unpublished-submodule support, [intent-hq/intentd#1727](https://github.com/intent-hq/intentd/pull/1727); absent/empty in older manifests): one entry per initialized submodule (nested ones recursed) whose checked-out commit is reachable from **no** `refs/remotes/*` ref of that submodule (no remote refs at all counts as unpublished), scanned on the worktree and on every live sandbox path and deduped by `(path, commitSha)`;
a submodule is listed only when its gitlink is recorded at the **containing tip** — for a top-level submodule the superproject **index** (what the WIP snapshot commits, so a staged removal — `git rm --cached sub` with the checkout left on disk — is skipped), for a nested one its parent checkout's **HEAD tree** with a gitlink equal to the nested checkout's `HEAD` (the parent is bundled as-is, never snapshotted, so a nested checkout whose commit the parent's HEAD does not record is skipped together with its own subtree);
skipped checkouts are never bundled — `name` is the raw `submodule.<name>` key in its own superproject, `path` is worktree-relative with forward slashes (nested paths composed, `sub/inner`, parents listed before children), `commitSha` the checkout's full `HEAD` sha, `branch?` the attached branch (omitted when detached), `carried: true` for worktree findings (the export bundles them — see `workspace.export.start`) and `false` for sandbox-only findings (reported, never bundled), and `published: true` (default `false`) marks a published ancestor of a nested unpublished submodule that is carried anyway so the nested checkout can be hydrated offline — plus the additive `attachments: [{ id, fileName, sizeBytes, exists }]` manifest list (attachment-transfer support): one entry per `attachments`-registry row (§5.9), probing the stored file in the workspace's canonical `.intent/attachments/` store at plan time — `exists: false` (with `sizeBytes: 0`) marks a row whose file was already deleted (deleted-is-deleted is a first-class state: the row transfers, no file rides, and a missing file never fails a plan or an export) — plus the size estimate `totalSizeBytes = dbRowBytes + assetBytes + attachmentBytes + estimatedGitBundleBytes` (bundle estimated via `git rev-list --disk-usage`;
`estimatedGitBundleBytes` covers the superproject bundle **plus** every `carried` submodule bundle, each estimated the same way in the submodule's repository;
each addend also served — `attachmentBytes` sums only the attachment files the archive will actually carry) and the non-blocking pre-flight `warnings: [{ code, message }]` (`code` machine-readable and stable — e.g. agents running, uncommitted changes, and `submodule-unpublished-commits`: **exactly one** per plan whenever `git.submodules` is non-empty, listing entries as `<path> @ <sha7> (<branch>)` (`(<branch>)` omitted when detached) — `N submodule(s) point at commits not on any remote and will ride in the archive (~<size>): <carried unpublished list>. Transfer will not push them; publish the branches yourself when ready.` when at least one unpublished entry is carried (`~<size>` is the human-readable sum of the carried submodule bundle estimates), or only `N submodule(s) point at commits not on any remote.` when every finding is sandbox-only;
`N` counts only the entries in the list that follows it — the carried unpublished entries in the first form, the sandbox-only entries in the second;
either form is followed by the optional clauses ` Also bundled so the nested submodule(s) can be checked out: <list>.` (the `published: true` ancestors, never counted in `N`) and ` Not carried (sandbox only): <list>.` (the `carried: false` entries)).
No side effects; the virtual Chief workspace is rejected. -32602 if the workspace is absent

**`workspace.import.commit` details.**

- reassembles the staged chunks → verifies the SHA-256 against `begin`'s `archiveSha256` → unzips (zip-slip-safe extract) → checks the embedded manifest equals the `begin` manifest → applies row transforms (path rewrite against the target `workspaces_root`, agent sessions forced to stopped with `interrupted_agent` rows for in-flight agents, `event` rows skipped) → git materialization (clone `git/repo.bundle` at the workspace branch, then — **before** the base ref, sandbox provisioning and WIP unwind, while the checkout is still at the bundled tip — hydrate each `git/refs.json` `submodules[]` entry in list order (parents first) from its `bundleEntry`, **offline** (no network;
  `GIT_LFS_SKIP_SMUDGE=1`): the untrusted entry is validated (full-hex `commitSha`, plain forward-slash `path` components, `bundleEntry` under `git/`, `submodule.<name>.path` in the containing tip's `.gitmodules` must equal the entry's path relative to that containing repository (the last component of a nested path), and the containing tip's gitlink must equal `commitSha`;
  the containing repository of a nested entry is the already-hydrated parent entry, so a nested entry whose parent was not bundled — legacy or hand-crafted archives — fails with an explicit error), the submodule is `submodule update --init`-ed from the bundle, `HEAD` is checked against `commitSha`, `branch?` is recreated at that commit (detached otherwise), and `submodule.<name>.url` plus the module's `remote.origin.url` are restored to `originUrl?` (unset / origin removed when absent) so no staging path persists;
  sandbox checkouts provisioned afterwards inherit the hydrated modules through the CoW copy (the plain-clone fallback on a non-CoW filesystem does not — its gitlinks stay uninitialized);
  **any** hydration failure fails the commit with the submodule path in the error and rolls back the whole import;
  archives without `submodules` behave exactly as before, and published submodules with no unpublished descendant are never bundled and are untouched by materialization) → attachment materialization (each `attachments/<attachmentId>` archive entry lands at the `stored_path` its registry row records, resolved against the materialized checkout with the within-workspace containment guard — an escaping `stored_path` fails the commit — dropping the ignore-all `.gitignore` marker in the store dir;
  a registry row with no archive entry is the deleted-is-deleted state and imports as a row without a file;
  a later failure unwinds every placed file) → single-transaction row insert + asset placement → boot-style rehydration (hooks, event subscriptions, PR monitors).
- **Atomic:** nothing is visible in `workspace.list` until commit succeeds

**`workspace.export.start` details.**

opens the source-side export of the FE-mediated workspace transfer ([intent-hq/intentd#1118](https://github.com/intent-hq/intentd/pull/1118); the source counterpart of the v6.9 `workspace.import.*` surface) and kicks off the background archive build — the result returns immediately, and progress/outcome travel on the `workspace:transfer:*` events (§6.5).
Build stages (each emits `workspace:transfer:progress` before it runs): `stopping-agents` — in-flight agents are captured as pending `interrupted_agent` rows BEFORE the stop (they ride the archive as the target's resumption offers, and equally cover the source if the export is aborted; durable queues untouched) — then `exporting-rows` — the manifest (built by the `workspace.transfer.plan` op; the copy embedded in the zip byte-matches the one the `:ready` event carries) plus the row export — then `bundling-git` (skipped when the workspace has no repository; a dirty worktree and live sandboxes are snapshotted as WIP commits that stay in place while the archive is served and are unwound when the export settles) — then `writing-archive` (zip sealed + SHA-256 hashed).
Archive layout (shared with the import side): `manifest.json`, `rows/<table>.jsonl` (only tables with rows), `assets/<assetId>`, `attachments/<attachmentId>` (the registered attachment files that still exist in the git-ignored `.intent/attachments/` store — they never ride the git bundle, so the archive carries them explicitly; a registry row whose file was deleted rides the rows payload with no file entry, and a file that vanishes between plan and write is skipped with a warning, never an export failure), and — when the workspace has a repository — `git/repo.bundle` + `git/refs.json`, plus one **self-contained** `git/submodules/<n>.bundle` per `carried` entry of `manifest.git.submodules` (`n` = the entry's index in `refs.json`'s `submodules` list, parents before nested children; sandbox-only findings never produce a bundle).
Each submodule bundle is created from the submodule's own repository after the WIP snapshot (so it anchors the gitlink that actually travels), carries `HEAD` at the recorded commit plus a temporary `refs/intent/transfer/<wsId>/submodule/<n>` ref, is `git bundle verify`-checked, and the temporary ref is deleted from the source submodule afterwards, success or failure.
`git/refs.json` accordingly gains the additive `submodules: [{ name, path, commitSha, branch?, originUrl?, bundleEntry, bundleRef, published }]` list (absent/empty in archives from older daemons and whenever nothing is unpublished — the archive layout is then unchanged): `bundleEntry` is the archive entry (`git/submodules/<n>.bundle`), `bundleRef` the ref inside it (outside `refs/heads/*` — importers rely on `HEAD` == `commitSha`), `originUrl?` the checkout's `remote.origin.url` with credentials stripped so the source's secrets never travel (an `http(s)://` URL loses its entire userinfo — tokens ride there as the username; any other `scheme://` URL loses only the `:password`, keeping the user part ssh needs, e.g. `ssh://git@host/o/r.git`; scheme-less scp-like `git@host:path` URLs and local paths pass through unchanged) — restored on import in that stripped form — and the remaining fields carry the `manifest.git.submodules` values.
Staging lives under `<workspaces_root>/.export-staging/<exportId>/`; sessions are **in-memory only** (a daemon restart drops them; the boot/lazy sweep clears orphaned staging dirs).
`maxChunkBytes` is the per-chunk pre-base64 cap (16 MiB, matching the import side so the FE can pipe `read` chunks straight into `workspace.import.chunk`; the encoded frame stays under the 40 MiB cap, §1.3). -32602 on the virtual Chief workspace, an unknown workspaceId, or a second concurrent export of the same workspace (the error names the in-flight exportId)

For the [prepared source export lifecycle](../workspace-routing.md#source-workspace-export-lifecycle), capture `workspaceId` at start and retain it with `exportId` through read retries, finalize, abort and late cleanup. Subscribe to `workspace:transfer:*` using that same source workspace and retain it for `events.unsubscribe`. The new follow-up fields stay optional on direct calls; this does not prepare import destination routing or transfer orchestration.

Human message history follows the [transfer authorship contract](#human-authorship-in-workspace-transfers) below.

**Private review-monitor history in workspace transfers.** Workspace-manager
permission does not authorize exporting a monitor's original forge account data.
Until transfer has that independent admission, `workspace.export.start` refuses
workspaces containing qualified private monitor envelopes, including retained
messages and completed or cancelled monitor records. The refusal uses the existing
error flow without disclosing the target, account, or message body. It preserves
the original history and pending monitor state; cancelling a monitor does not make
retained private history transferable. No rows are silently omitted. Known refusals
occur before stopping agents or creating export artifacts. The builder also checks
the exact archive row snapshot, so a concurrent insertion cannot produce a sealed
archive or readable chunk; failures after preflight use normal export cleanup.
Ordinary history and proven legacy GitHub monitor transfers retain their existing
behavior.

**Root Git remote state in workspace transfers** (`workspace.export.start` /
`workspace.import.commit`; [intent-hq/intent#4438](https://github.com/intent-hq/intent/issues/4438),
[intent-hq/intentd#1749](https://github.com/intent-hq/intentd/pull/1749)). The root
repository's portable remote configuration and locally known publication state ride
in `git/refs.json` and `git/repo.bundle`. This is additive archive metadata, not new
RPC parameters or a copy of `.git/config`; the submodule `originUrl?` handling above
is separate and unchanged. The added top-level `git/refs.json` fields are:

| Field | Shape and meaning |
|---|---|
| `remotes` | `RemoteBundleRef[]`, default `[]` when absent. Only the root repository's transferable remotes are listed; no `origin` is invented. |
| `workspaceUpstream?` | `{ remote, mergeRef, additionalMergeRefs? }`: the workspace branch's effective last `branch.<branch>.remote` and ordered `branch.<branch>.merge` values. `mergeRef` is the first full `refs/heads/<branch>` ref; `additionalMergeRefs` holds the rest, default `[]`. `remote` must name a carried remote. |
| `workspacePushRemote?` | String: the effective last configured `branch.<workspaceBranch>.pushRemote` value; must name a carried remote. |
| `remotePushDefault?` | String: the effective last configured `remote.pushDefault` value; must name a carried remote. |
| `pushDefault?` | String: the effective last configured `push.default` value, one of `nothing`, `current`, `upstream`, `tracking`, `simple`, `matching`. |

Each `RemoteBundleRef` has the following fields (JSON uses camelCase):

| Field | Shape and meaning |
|---|---|
| `name` | Required string: the remote name, restricted to ASCII letters/digits and `.`, `_`, `-`, with no leading `.`/`-`, no `..`, and no case-insensitive `.lock` suffix. |
| `url` | Required string: the first sanitized `remote.<name>.url` value. |
| `additionalUrls` | String array, default `[]`: remaining sanitized URL values, in source order. |
| `pushUrl?` | String: the first sanitized explicit `remote.<name>.pushurl`, if configured. |
| `additionalPushUrls` | String array, default `[]`: remaining sanitized push URL values, in source order; invalid without `pushUrl`. |
| `fetchRefspecs?` | String array: all configured `remote.<name>.fetch` values in source order. Current exports always include it, including `[]` for deliberately no fetch mapping. Absent/null means legacy metadata: retain the default `+refs/heads/*:refs/remotes/<name>/*` installed by `git remote add`. |
| `pushRefspecs` | String array, default `[]`: all configured `remote.<name>.push` values in source order. |
| `trackingRefs` | Array, default `[]`, of `{ refName, sha, bundleRef? }`: direct commit refs under `refs/remotes/<name>/`, their full hexadecimal commit IDs (`sha`, 40 or 64 characters), and the bundle anchors carrying those exact tips. Symbolic refs such as `refs/remotes/origin/HEAD` are not carried. |

Optional scalar/object fields are omitted when unset; empty `additionalUrls`,
`additionalPushUrls`, `pushRefspecs`, and `additionalMergeRefs` arrays are omitted
when serialized. Import restores the ordered multi-value lists rather than keeping
only one value. In particular, a present `fetchRefspecs: []` removes the default
fetch mapping; an absent `pushUrl` leaves Git's implicit use of the URL list for
push intact. Workspace-branch upstream and push selectors are restored as recorded,
including non-`origin` remotes and a push remote different from the upstream.
Other branches' upstream/push settings are not part of this metadata.

**Portable forms and explicit failures.** Root remote URLs support validated
`https://`, `http://`, `ssh://`, `git://`, and scp-like `[user@]host:path` forms.
HTTP(S) URLs lose their entire userinfo; SSH/Git URLs retain the username but lose
the password. The target must authenticate using its own setup: credential helpers,
credentials, hooks, and arbitrary Git configuration are not copied by this metadata.
Unsafe names/authorities, option-like values, encoded authorities, control characters,
whitespace, and backslashes are not accepted as portable remote forms.

A remote whose fetch URLs are all unportable (for example local paths, `file://`,
unknown schemes, or remote-helper `<helper>::...` addresses) is omitted, with a
warning that identifies the remote by name, not URL. Its tracking refs and upstream
are not restored. This omission is not allowed to discard explicit push URLs or a
remote selected by `workspacePushRemote` / `remotePushDefault`: those cases fail
export. A mixed portable/unportable URL list also fails rather than dropping one
destination. URLs containing a query or fragment fail export rather than guessing
whether that portion contains a credential or changing the URL's meaning.

The supported refspec/config subset is deliberately narrow:

- Fetch mappings use full sources under `refs/heads/` or `refs/tags/` and destinations
  under that remote's own `refs/remotes/<name>/` namespace. Optional leading `+`,
  matched single-wildcard patterns, and negative `^refs/heads/...` /
  `^refs/tags/...` exclusions are supported; negative refspecs have no destination.
- Push mappings use full branch/tag sources and destinations, also allowing `HEAD`
  as a source, an empty source for deletion, and matching `:`. Optional leading `+`
  and matched single-wildcard patterns are supported. Revision expressions and
  arbitrary local namespaces are not supported.
- Unsupported explicit push URLs (including disabled/local/helper destinations),
  unsupported refspecs, invalid upstream/push selectors, and applicable
  `url.*.insteadOf` / `url.*.pushInsteadOf` rewrites fail export. A local upstream
  (`branch.<branch>.remote = .`) also fails; it is not rewritten as a remote upstream.
- A carried remote with any configured `mirror`, `receivepack`, `uploadpack`, `vcs`,
  `proxy`, `tagopt`, `prune`, `prunetags`, `promisor`, `partialclonefilter`,
  `skipdefaultupdate`, or `skipfetchall` key fails export, even if the value is false.
  These settings are not silently dropped or copied as executable/configurable behavior.

These unsupported-configuration errors omit the configuration values and ask for
source-side review; the transfer does not silently substitute a different fetch or
push policy. This is an allowlist, not a promise to preserve every Git config key.

**Export snapshot and offline restoration.** Export captures the existing direct
remote-tracking commit IDs, not the remote server's current state, and creates
dedicated anchors at `refs/intent/transfer/<workspaceId>/remotes/<snapshotUuid>/<index>`.
The snapshot UUID and nonnegative decimal index use canonical spelling. Each
`trackingRefs[].bundleRef` names such an anchor, and the self-contained root bundle
carries its reachable objects, including history not reachable from the workspace
branch. Moving or deleting the original remote-tracking ref after capture does not
change the bundled snapshot. Temporary source anchors are cleaned up after the
bundle build on success or failure; a failed build also unwinds its WIP snapshots.

Import first removes the clone's temporary bundle `origin`. After submodule/base
materialization, sandbox provisioning, and WIP unwind, it restores root remotes,
tracking refs, and workspace upstream/push settings. Tracking refs are fetched from
the **local archive bundle**, never from the configured network URLs; no online
fetch or credentials are required for this restoration. The root remote settings
are not copied into the already-provisioned sandboxes, and no staging URL persists.
Every restored remote field is validated again (including URL sanitization).
Tracking destinations must stay within their remote namespace, their restored OIDs
must match `sha`, and a present `bundleRef` must use the importing workspace's
dedicated remote-snapshot layout above. Base, sandbox, other internal, and
cross-workspace anchors are not valid publication sources. Tracking refs targeting
recorded workspace/sandbox WIP commits are rejected. Invalid metadata or a missing
or mismatched bundle ref fails the import and rolls back the newly materialized
workspace instead of exposing a partially restored checkout.

This preserves the meaning of `workspace.localChanges`: history reachable from a
carried remote-tracking ref remains published immediately after offline import.
A clean workspace whose history is all reachable from those refs reports zero
unpushed commits; local-only commits still count, and unwound WIP snapshots restore
dirty changes without treating them as published. The transfer never pushes work
or synthesizes publication from the workspace/base/sandbox tip. The snapshot may
already be stale relative to the server, just as the source's local refs were.

**Missing metadata and compatibility.** Legacy archives without remote metadata,
and remote-less exports with `remotes: []`, retain the previous remote-less behavior:
import does not guess URLs or publication refs. Selectors naming a missing remote
are invalid rather than silently ignored. With no restored remote refs,
`workspace.localChanges` still reports the
whole reachable history as unpushed, capped at 1000. Missing upstream/push fields
do not invent settings. For legacy remote metadata without `trackingRefs[].bundleRef`,
the bundle source is `refName` itself, still namespace-validated and checked against
`sha`; missing `fetchRefspecs` has the legacy default described above. These field
defaults do **not** relax the import header gate: the reader must support the
archive's `formatVersion`, and `creatingIntentdVersion` must still match the
importing daemon's exact version. Remote metadata itself required no format bump;
the [human-authorship contract](#human-authorship-in-workspace-transfers) below
requires version 2 for new author-preserving exports.
Already-imported workspaces that lost their remotes are not repaired automatically;
reconnecting/fetching such a workspace is a separate, explicitly authorized action.

**Agent-authored sibling workspace proposals (MCP-only).** A foreground top-level
agent can call `ws.workspace.proposeSibling({ title, initialPrompt, specialist?,
baseRef? })`. `title` and `initialPrompt` are required non-empty strings. Unknown fields,
including repository-selection fields, are rejected; repository identity and path come
from the caller workspace. An omitted `baseRef` uses the repository default. A named ref
must exist; an unresolved ref is warned before Apply and fails through the existing
`workspace.create` structured error without fallback.

The checkout kind follows the caller repository's `origin`. When `origin` names the
caller row's own `github.com` repository (HTTPS or SSH; `repositoryOwner` /
`repositoryName` compared case-insensitively), `payload.params` carries the canonical
`githubUrl: "https://github.com/<owner>/<repo>"` and **no** `repositoryPath` /
`clonePath`, so Apply provisions a standalone checkout hydrated from the repo cache
(`checkoutMode` `cow` or `direct`) — the same request shape as picking a GitHub
repository — and `preview.workspaceCreate.repoType` is `"github"`. The row identity is
required because the clone no longer shares `repositoryPath`, leaving owner/name as the
`crossWorkspace.*` sibling link. Otherwise (no `origin`, a non-GitHub or different
`origin`, a row without GitHub identity, or a base ref — named or the default branch —
that resolves locally but has no `refs/remotes/origin/<ref>`, which a clone would lack)
the params carry `repositoryPath` and Apply provisions a linked worktree; the
local-only base ref case adds a preview warning
naming the ref. Unpushed local work is never carried into a cache-hydrated clone.

The result is the existing `workspace-create` proposal resource with
`preview.workspaceCreate.mode: "sibling"`, plus a top-level `proposalId` (additive,
[intentd#1995](https://github.com/intent-hq/intentd/pull/1995)): the proposal's
pending-tracking identity — its `applyToolCallId`, falling back to `preview.title` — which
is the key of the `pendingProposals` entry and of the `proposalResolutions` map (§5.5
"Pending proposals" in [agents.md](./agents.md)). Follow-up proposals carry a unique
`applyToolCallId` (`workspace-create-<uuid>`, additive), so two same-titled cards never
share a pending entry, resolution or created-workspace link. The caller should retain it: it is the
stable handle `ws.workspace.applyProposal` accepts before AND after the proposal is
resolved, whereas the idempotency key addresses the proposal only while it is pending.
While pending, `ws.workspace.applyProposal` also accepts the card's `preview.title` when
exactly one pending proposal carries it. The
title, prompt, specialist, and base ref
remain editable; repository metadata is locked. The proposal stores one idempotency key,
which its Apply and Retry actions reuse, so one proposal creates at most one workspace.
Dismiss has no create side effect. Delegated and background agents do not receive this
binding, and raw dispatch rejects it. Agents with a parent report the opportunity upward;
parentless background agents remain blocked and have no parent-report path. This is an MCP
binding over the existing `workspace.create` flow, not a JSON-RPC method, and does not
change Chief of Staff `ws.app.workspaces.create` behavior.

**Agent apply ([intent-hq/intent#5413](https://github.com/intent-hq/intent/issues/5413),
[intentd#1995](https://github.com/intent-hq/intentd/pull/1995)).** When the user tells the
proposing agent in chat to approve one of its proposals, that agent can apply it itself
with `ws.workspace.applyProposal(proposalIdOrIdempotencyKey, { userRequested: true,
title?, initialPrompt? })`. The first argument is a non-empty string; the options object
is required and `userRequested: true` (Boolean `true` only) is a mandatory attestation
that the user explicitly asked in chat — absent or any other value is an error and nothing
is created. `title` and `initialPrompt` are the ONLY overridable fields (each a non-empty
trimmed string when present; `title` replaces `params.title`, `initialPrompt` replaces
`params.initialAgent.prompt` and errors when the proposal carries no `initialAgent`);
repository identity and path, `baseRef`, specialist and metadata are never overridable —
any other option key is rejected naming the allowed set. **Proposing-agent-only lookup:**
the argument is matched against the CALLER's own session — first a `pendingProposals`
entry's `proposalId` verbatim, then the `payload.params.idempotencyKey` of a pending
entry's proposal block (loaded by a bounded single-message seek of the carrying message,
never a transcript hydration) — so another agent's proposal is never applicable, and the
matched proposal must be `kind: "workspace-create"` with
`payload.operation: "workspace.create"` (anything else is refused naming the kind). The
proposal's stored idempotency key is reused verbatim, with or without overrides, so agent
Apply, card Apply and card Retry converge on one workspace: the first successful create
binds the key, and later retries reuse it and return the same workspace even if the
resolution write previously failed and the card is still pending. Same-key **concurrent**
first-use callers (e.g. card Apply and agent Apply racing on one key) are serialized per
`idempotencyKey` in the daemon's global create scope — `workspace.create` carries no
`workspaceId`, so its idempotency record lives under the empty-workspace sentinel, not
under the workspace it creates — so exactly one create runs and every caller receives the
identical stored result
([intent-hq/intentd#2000](https://github.com/intent-hq/intentd/pull/2000)). The create runs through
the same `workspace.create` deserialization as the
router (a non-null `initialAgent.agentId` is rejected; a wire `origin` carried in the
proposal params is discarded in favour of the binding's own provenance), and on success the
binding calls the same `agent.resolveProposal` path a card Apply's `origin` triggers
(see "Proposal origin"), requesting
`outcome: "applied"` with `detail` `"Created workspace <id> (<title>) via
ws.workspace.applyProposal"` (suffixed ` with overridden title` / ` with overridden
prompt` / ` with overridden title and prompt` when overrides were used) — so the
`agent:updated` emit carrying `pendingProposals` + `proposalResolutions` and the
`proposal_resolved` system notice fire identically to a card Apply (§5.5 "Pending
proposals" in [agents.md](./agents.md); the caller is mid-turn, so the notice is
promoted to the front of its queue), and on an ordinary successful resolution the card
renders applied. Result:
`{ ok: true, proposalId, outcome, workspace: { id, title, branch?, path?, link,
markdownLink }, initialAgent?, overrides?, resolveWarning? }` — `link` is the app link
`intent://local/workspace/<id>` and `markdownLink` is a Markdown link to it labelled with
the title (brackets and backslashes escaped, a blank title labelled `Untitled`) for the agent to
share instead of the bare ID
([intentd#2754](https://github.com/intent-hq/intentd/pull/2754)); `initialAgent` is the `workspace.create`
result's initial agent when present (agent-hidden fields stripped), `overrides` is
`{ title?: true, initialPrompt?: true }` naming the overridden fields (omitted when none).
**`outcome` is NOT unconditionally `"applied"`.** `agent.resolveProposal` never
overwrites a persisted resolution — it echoes the existing one — so when the card was
resolved from the UI while the create was in flight, that persisted outcome is kept and
the result reports it as `outcome`. The warning is added only when the persisted outcome
is not `applied`: a concurrent non-applied resolution (`dismissed`) yields
`outcome: "dismissed"` with the created `workspace` retained in the result and a
`resolveWarning` stating plainly that the workspace exists even though the card does not
show applied (the agent should tell the user); a concurrent UI Apply yields
`outcome: "applied"` with no warning, exactly like the ordinary case. `resolveWarning`
also covers a failed resolution write: `outcome` is then `"applied"` (the requested
value), the workspace exists, and the card may still show pending until the user
dismisses it; nothing is retried. In the ordinary case (`outcome: "applied"`, write
succeeded) `resolveWarning` is absent.
**Idempotent / refused paths:** an id that is no longer pending but recorded `applied` in
`proposalResolutions` returns `{ ok: true, proposalId, outcome: "applied",
alreadyResolved: true }` without creating again; one recorded `dismissed` is an error
(propose again with `proposeSibling` if still wanted); an id that is neither pending nor
resolved is an error. **The idempotency key matches a proposal ONLY while it is pending**
(`proposalResolutions` is keyed by `proposalId` alone, and a resolved proposal's carrying
message is no longer tracked), so the caller should retain the `proposalId` returned by
`proposeSibling` as the stable handle to address the proposal after it has been applied
or dismissed — the miss error says so and points at it. A `workspace.create` failure
surfaces the structured error and records NO resolution, so the card stays pending for
Retry. The one exception is a `launch-failed` after the workspace commits, which keeps
the workspace and resolves the proposal `applied`
([proposer placement](#51-workspace), below). **Turn-end caveat:** a proposal emitted in the CURRENT turn is recorded as pending
only when the turn persists, so the agent can apply proposals from an earlier turn only —
matching the intended flow (the user replies "approve" in a later message); the not-found
error says so. Same availability as `proposeSibling`: foreground top-level agents only —
delegated and background agents do not receive the binding and raw dispatch rejects it.
Like `proposeSibling` this is an MCP binding over existing daemon paths, not a JSON-RPC
method: `agent.resolveProposal` and the client-driven Apply flow are unchanged.

**Proposer placement (`proposal.placement`, additive).** On a backend that advertises
`remoteInitialAgent: 1`, `ws.workspace.proposeSibling` stamps an optional top-level
`placement` on the `workspace-create` proposal (next to `kind`, `preview` and `payload`):
where the proposing agent runs when it proposes. The value is the closed `agent.create`
placement object of the [placement subset](./nodes.md#placement-subset), so a client can
send it unchanged as `initialAgent.placement`:

| Proposing agent runs on | `placement` |
|---|---|
| The backend | `{ "target": "local" }` |
| A remote machine | `{ "target": "remote", "nodeId": "<the agent's nodeId>" }` |
| A cloud machine (E2B or [Northflank](./nodes.md#cloud-machines-on-northflank)) | `{ "target": "e2b", "cloudMachineId": "<the agent's entry>" }` — a **new** sandbox from the same [named entry](./nodes.md#named-e2b-entries), of the same provider, never the proposer's own; `cloudMachineId` is omitted when the agent has no recorded entry |

An E2B stamp without `cloudMachineId` follows the rule for an omitted `cloudMachineId` on
an agent no other agent created: the only entry, else the legacy `"e2b"` entry, else
`cloud-machine-unavailable` reason `entry-required`. An entry removed after the proposal
fails admission with `cloud-machine-unavailable` reason `not-configured`.

The stamp is taken once, at propose time; it is not updated when the agent or the
machine changes later. It is outside `payload.params`, so the create params stay as
before and a client that does not know the field ignores it and creates a local
initial agent, as before. Clients detect the field by its presence: a proposal without
`placement` (an older backend, or one without `remoteInitialAgent: 1`) has no stamp,
and a client may fall back to the proposing agent's current location from its agent
state. It is never `null`.

- **Card Apply** sends `workspace.create { initialAgent.placement }` with the stamp, or
  with the user's choice in its place. The stamp is a default, not a lock. An offline
  or removed machine fails admission with the documented `-32602` data
  (`placement-unavailable` and the [remote machine reasons](./nodes.md#remote-machine-errors)),
  nothing is created and the card stays pending, so the user can pick another place and
  Apply again with the same idempotency key. `workspace.create` stores only successful
  results under the key (a refusal stores nothing), and a replay returns the stored
  result without comparing params: a re-Apply after a refusal may send another
  placement, while one after a success or a `launch-failed` replays the first outcome
  whatever placement it sends. A `launch-failed` resolves the card as described in
  "Proposal origin" below.
  **Backend fallback:** when the client lists no other place to start (no remote
  machine and no E2B entry), it may skip the choice and start the initial agent on the
  backend: it sends no `initialAgent.placement` and drops any placement in
  `payload.params.initialAgent`, so the stamp cannot win. When it falls back from a stamp
  that names a machine or entry the client no longer lists, the card must tell the user
  before Apply that the proposed place is gone and the agent starts on the backend.
- **`ws.workspace.applyProposal`** passes the stamp as `initialAgent.placement`, and
  sends none when the proposal has no stamp. The agent cannot override it: `placement`
  is not an allowed option. A pre-side-effect refusal (`placement-unavailable`,
  `profile-not-remote-compatible`, `machine-not-signed-in`, `model-unavailable`, …)
  reaches the agent as that structured error with its `data.code` and reason; nothing
  is created, no resolution is recorded and the card stays pending, with no fallback
  to local. A launch failure after the workspace commits (`-32603` `launch-failed`,
  [placement subset](./nodes.md#placement-subset)) keeps the workspace: the binding
  resolves the proposal `applied` with `detail` `"Created workspace <id>; its first
  agent failed to start: <cause.code>"` (not the success detail above; the workspace is
  recorded in `proposalCreatedWorkspaces` as for any applied create) and returns the error to the agent with
  `workspaceId` and `cause`, so neither the agent nor the card retries into a replay
  of the same error.

**Attach semantics.** Proposals emitted by a `workspace_api` call attach to that call's
`tool_result` regardless of the script's return value. When the binding runs, the MCP
dispatch layer mints a `tar-` nonce, stamps it into the proposal's resource item, and
collects the item for the §7.1 `AtToolResult` turn-attachment registry
([07-agent-streaming.md](../07-agent-streaming.md)); the collected batch is registered when
the script finishes — before the result returns to the provider — whether the script
returned the proposal envelope, returned something else (e.g. `{ ok: true }`), or threw.
When the provider reports the call completed, the daemon claims the batch either by finding
a member's nonce in the echoed tool output or, when no nonce matches, by claiming the agent's
oldest pending `AtToolResult` batch — the FIFO fallback, gated on the completed call's
recorded tool name containing `workspace_api`. Scripts therefore need not return the
proposal envelope and may emit several proposals in one call: all resource items of one
call register as one batch and attach together. The completed `agent:tool:call` event
carries the claimed batch as `registeredAttachments` and the ids of the standalone blocks
as `proposalBlockIds`; the transcript gets one standalone
`application/vnd.intent.proposal+json` resource block per proposal right after the
`tool_result` (§7.1). The recorded tool name is derived provider-independently: when the
ACP title carries no tool identifier — auggie titles the call with the model-authored
`summary`, sends no `name`, and reports `kind: other` — an input holding exactly a
non-empty string `code` plus a string `summary` (a daemon-stamped `_acpTitle` echo is
tolerated) identifies `workspace_api` before the `<name>: <description>` title split runs
(`intent-acp::session::is_workspace_api_input`;
[intent-hq/intent#4491](https://github.com/intent-hq/intent/issues/4491),
[intent-hq/intentd#1762](https://github.com/intent-hq/intentd/pull/1762)). Explicitly
namespaced MCP titles (`mcp.<server>.<tool>`, `mcp__<server>__<tool>`) stay authoritative,
so a foreign tool whose arguments happen to be `{ code, summary }` keeps its own name.

```json
// → request
{ "jsonrpc": "2.0", "id": 1, "method": "workspace.list", "params": { "includeArchived": false } }
// ← response
{ "jsonrpc": "2.0", "id": 1, "result": { "workspaces": [ { "id": "ws-abc", "title": "My Workspace" } ] } }
```

**Branch naming (`workspace.create`).** An explicit `branch` is used untouched. On a
PR-aware create (a pr-kind `contextLinks` entry — see the PR-aware create notes below),
an omitted `branch` defaults to the PR's **head branch**, which then behaves exactly like
an explicit branch: no slug generation, no prefix, no uniquification — the point is to
check out the EXISTING branch. Otherwise
the daemon auto-names the branch with a friendly `word-word` slug (TS parity): extracted
from `initialAgent.prompt` via local keyword heuristics when possible (`generateLocalSlug`
— e.g. "fix the auth flow" → `auth-fix`), else a random adjective-animal pair
(`generateWorkspaceSlug` — e.g. `amber-forest`). The `workspace.branchPrefix` setting
(§5.12), when set, is prepended (e.g. `aw/auth-fix`). When `repositoryPath` is a local git
repository the name is uniquified against existing local and remote-tracking branches by
appending `-2`, `-3`, … until free. The branch is never the raw workspace UUID.

**Workspace id (`workspace.create`).** The daemon derives the workspace id as a friendly
`word-word` slug (extracted from `initialAgent.prompt` when possible, else a random
adjective-animal pair), uniquified with a `-2`, `-3`, … suffix whenever the candidate id was
**ever** used — a live workspace, a previously deleted workspace (persisted delete
tombstone), or a leftover `<root>/<id>` directory on disk. Ids are therefore never recycled
across delete/recreate (reuse would collide the old workspace's agent streams and file
paths with the new one's); callers must use the id returned in the `workspace.create`
result rather than predicting it.

**Worktree provisioning (`workspace.create`).** When `repositoryPath` points at a local git
repository, the daemon provisions a linked worktree before persisting the row (TS
`createGitWorktree` parity): the worktree lives at
`<root>/<workspaceId>/<repo-slug>` — `root` is `$INTENTD_WORKSPACES_DIR`, else
`~/intent/workspaces` (the FE's `WorkspaceConfig.WORKSPACES_BASE`); the slug is the
slugified `repositoryName` (basename fallback) — checked out on the workspace `branch`
(auto-named as above when not supplied), created from `baseRef` resolved as
`refs/remotes/<remote>/<baseRef>` (remote defaults to `origin`) → `refs/heads/<baseRef>` →
any rev-parsable spec, else `HEAD`. **Base refresh** (since
[intent-hq/intentd#2841](https://github.com/intent-hq/intentd/pull/2841)): when `baseRef`
is a bare branch name (or `refs/remotes/<remote>/<name>`) whose remote-tracking ref `refs/remotes/<remote>/<baseRef>` already exists
locally, the daemon first runs `git fetch <remote>
+refs/heads/<baseRef>:refs/remotes/<remote>/<baseRef>` under the per-repository
provisioning lock (bounded at 100 s; the daemon's GitHub token is offered only to HTTPS
github.com remotes), so the checkout starts from the remote's current tip. A tag, commit,
local-only branch, omitted `baseRef`, `HEAD` (or a symbolic tracking ref such as `refs/remotes/origin/HEAD`), or a branch with no tracking ref keeps its local
meaning and fetches nothing, and so does the `origin/main` shorthand (it is not stripped
to a branch name, so it starts from the tracking ref as last fetched); a PR-aware create fetches the PR head instead (see the PR-aware create
notes). The refresh applies to the worktree and CoW modes of a local-repo create. **A
failed refresh stops the create** before any branch or folder is made, with `-32603` and
`error.data.code: "base-refresh-failed"` (`category`, `detail`, `baseRef`, `remote`; §9.2)
— unlike the cached-clone refresh below, which never fails the flow. The optional
`skipBaseRefresh: boolean` parameter (default `false`; additive, protocol 15.4) skips the
fetch: the base resolves from local state as before, and a `baseRef` naming a branch
starts at the existing `refs/remotes/<remote>/<baseRef>` as last fetched (not the local
`refs/heads/<baseRef>`, so unpushed local commits are not included). It is meant for
**Continue from last-fetched** after a `base-refresh-failed` error; clients offer it only
when the error carries that code, because an older daemon ignores the unknown parameter
and would fail the same way. `skipBaseRefresh` only skips the fetch: resolution is
unchanged, so an existing tracking ref still wins over the local branch, and a create
without a worktree or CoW checkout ignores it. A `branch` that already exists locally is reused rather than recreated; a
branch that exists **only as a remote-tracking ref** (`refs/remotes/<remote>/<branch>` —
e.g. a PR head branch never checked out locally) is **materialized** as a local branch at
the remote tip with best-effort upstream tracking (a failure to record tracking never
fails provisioning), instead of a fresh branch at the base commit, so the checkout
carries the branch's existing commits. Materialization applies to **every**
explicit-branch create naming a remote-only ref — not just PR-aware ones — and across
all three checkout modes (worktree / CoW / direct). The returned `Workspace` carries
`worktreePath`, `baseCommitSha` (the
checked-out tip; for a PR-derived branch, the merge-base boundary — see the PR-aware
create notes below), and `checkoutMode` (`"worktree"` here; see the CoW and cache-hydration
notes below). An
unresolvable `baseRef` on a valid repo fails with `-32602` carrying the
`base-ref-unresolvable` `error.data` payload (§9).
Provisioning is skipped — prior row-only behavior — for `skipIsolation: true`
(canonical name; `skipWorktree` is accepted as a deprecated alias, either set ⇒ direct
mode), `isRemote: true`, a caller-supplied `worktreePath`, a missing `repositoryPath`, or
a `repositoryPath` that is not a local git repository (unless `isNewRepo: true`
initializes it first — see new-repository initialization below). A `plainFolder: true`
create never provisions a checkout ([Plain-folder workspaces](#plain-folder-workspaces)). `workspace.update` follows the
same rename: `skipIsolation` is the canonical param (deprecated alias `skipWorktree`),
and the persisted column keeps its historical `skip_worktree` name
(`Workspace.skipWorktree`) — the rename is wire-level only, no migration.

**Checkout modes (`workspace.create`).** The returned `Workspace` persists the
checkout mode as `checkoutMode` (`"worktree" | "cow" | "direct"`; omitted whenever
provisioning was skipped per the conditions above). A create from a local repository
(`repositoryPath`) always provisions the linked worktree above
(`checkoutMode: "worktree"`). Within `workspace.create`, only the cache-hydration and
new-repository paths below produce `"cow"` or `"direct"`. Because a cache-hydrated `cow`
or `direct` checkout is a standalone clone, `workspace.delete`'s git-metadata phase skips
the worktree-registration prune and the source-repo branch-delete guard (the workspace
branch lives only inside the clone); the checkout is still renamed to a trash path and
removed in the background as usual. An `isNewRepo` `direct` checkout is the user's own
repository folder and is never removed (see `workspace.delete`).

Protocol 17.0 retired the `workspace.cowIsolation` setting, which made a local-repository
create a copy-on-write copy of the repository directory, and removed
`workspace.duplicate` (now `-32601 Method not found`). The daemon strips
`workspace.cowIsolation` from `config.toml` at boot, deletes its stored setting row and
ignores it in `settings.update`, so an older app that still writes it gets no error.
Workspaces created earlier with `checkoutMode: "cow"` keep working unchanged.

**`checkoutMode` is immutable.** It is set at provisioning time and never changes for
the life of the workspace.

**Cache-hydrated creation (`workspace.create`, new in intentd —
[intent-hq/intentd#944](https://github.com/intent-hq/intentd/pull/944)).** When
`githubUrl` is set, `repositoryPath` is not already a local git repository, and the
caller supplies **no** `clonePath`, the daemon provisions the workspace from a hidden,
daemon-managed **repo cache** instead of cloning into `<workspaces_root>/clones/`. The
cache lives at `<workspaces_root>/.repo-cache/<owner>/<repo>` (dot-prefixed so it stays
invisible to users and to recent-repo derivation) and holds a read-only clone with the
remote's default branch checked out. Flow:

1. **Ensure the cache** — the only network-bound phase. Cache miss ⇒ full clone; cache
   hit ⇒ `git fetch --prune origin`, `git remote set-head origin --auto` (a fetch alone
   never re-resolves `origin/HEAD`, so an upstream default-branch change is picked up
   here), a hard reset to that remote default branch, and `git clean -fdx` (a hard reset
   alone leaves untracked pollution — e.g. from a process killed mid-checkout — that
   would be byte-copied into every hydrated checkout).
   **Refresh never fails the flow:** any anomaly (diverged history, corrupt object store,
   an interrupted prior clone, a vanished `origin/HEAD`, or an `origin` that no longer
   matches the requested URL) deletes the cache directory and re-clones from scratch.
   Only a failed *clone* surfaces as an error. Concurrent creates for the same repo
   serialize on a per-repo lock; different repos never contend.
2. **Provision a standalone checkout** at `<root>/<workspaceId>/<repo-slug>` — the same
   location a linked worktree would use, but **never a linked worktree against the
   cache** (a cache refresh hard-resets/re-clones the cache directory, which would
   corrupt linked worktrees). A CoW probe from the cache into `<root>/<workspaceId>`
   decides the mode: supported ⇒ a copy-on-write clone of the cache
   (`checkoutMode: "cow"`, same reflink primitives as the CoW note above); unsupported,
   probe error, or a CoW clone that still reports Unsupported ⇒ a plain local
   `git clone <cache-path>` (`checkoutMode: "direct"`). Provisioning runs under the
   per-repo cache lock so a concurrent create's refresh cannot mutate the cache
   mid-copy.
3. **Detach from the cache.** `origin` is retargeted at the real GitHub URL (the checkout
   never references the cache, so deleting the cache is always safe), the cache's
   remote-tracking refs are copied in so any `baseRef` resolves, and the workspace
   `branch` is created + checked out with the same `baseRef` resolution order as the
   worktree path above.

The workspace's `repositoryPath` **is** the checkout (`worktreePath` carries the same
path), `baseCommitSha` is the checked-out tip (for a PR-derived branch, the merge-base
boundary — see the PR-aware create notes below), and `repositoryOwner`/`repositoryName`
derive from the URL when the caller left them blank. Progress streams through the same
`git:clone:progress` / `git:clone:done` frame shapes as a network clone (scoped to the
newly minted `workspaceId`). Without a `progressId` the legacy framing applies: **synthetic
milestones** rather than parsed git percentages — `starting` at 0% before the cache
ensure, `checkout` at 90% once the cache is ready, then the terminal `git:clone:done` —
the local checkout provisioning that follows emits nothing, matching the legacy flow
where worktree provisioning runs after `git:clone:done`. With a `progressId` the frames
route through the unified provisioning progress reporter instead (see the block below):
the cache ensure **streams real progress** — a cache miss's full clone parses git's
stderr phases (submodule-aware), a cache hit's refresh emits per-step `cache` /
`submodules` milestones (fetch, branch reset, submodule sync/update, clean) — followed
by the provisioning-tail milestones (`cow-copy` / `checkout`, streamed `submodules`
population on the `direct` arm, `finalizing`), with the terminal `git:clone:done` owned
by the create wrapper. A cache failure fails the whole create pre-insert with the
same clone-failure taxonomy as below (no row persisted, no `workspace:created`).
Hydration is skipped — the legacy network clone below applies unchanged — for an
explicit non-empty `clonePath`, a URL carrying no `owner/repo` pair, and creates that
provision no checkout (`isRemote: true`, `skipIsolation`/`skipWorktree`, or a
caller-supplied `worktreePath`).

**Clone orchestration (`workspace.create`).** When `githubUrl` is set,
`repositoryPath` is not already a local git repository, and cache hydration above does
not apply, the daemon clones the URL
before branch naming and worktree provisioning, reusing the streaming `git.clone`
pipeline (§5.6) — with `--recurse-submodules` (new in intentd,
[intent-hq/intentd#1069](https://github.com/intent-hq/intentd/pull/1069)), so the
checkout lands with populated submodule work trees like the repo-cache path, and the
progress stream can carry an aggregated `submodules` phase ("Cloning submodules (N/M)")
after the superproject phases — the create-orchestrated clone is the only caller that
recurses; the standalone `git.clone` RPC (§5.6) is unchanged. The clone target is the
caller-supplied `clonePath` when non-empty,
else `<workspaces_root>/clones/<derived-repo-name>` (basename of the URL with a trailing
`.git` stripped, matching `git clone` defaults); a pre-existing target fails the create
with `-32602` and `error.data = { code: "destination-exists-non-empty", detail }`
(clone failure taxonomy, §9). A leading `~` / `~/` in the caller-supplied `clonePath` or
`repositoryPath` expands to the daemon user's home directory before the existing-repo
check, clone targeting, and persistence (`~user` forms pass through unchanged) — git
would otherwise treat the tilde as a literal `./~` directory, which fails on the
packaged sidecar's read-only cwd. The persisted `repositoryPath` is always the
post-expansion value (identical to the input whenever expansion does not apply).
Expansion is best-effort: it is `/`-separated only, and when the daemon cannot resolve
a home directory from its environment it is a no-op — the verbatim tilde path is then
used as-is, so the clone fails as before (and per the clone-failure rule below, no row
is persisted). Progress streams as `git:clone:progress` frames and terminates in exactly
one `git:clone:done` — both scoped to the newly minted `workspaceId`; with a
`progressId` the frames route through the unified provisioning progress reporter below
(normalized percent, `data.progressId` echo, terminal done owned by the create wrapper) —
and a `git clone`
failure fails the whole `workspace.create` (no row persisted, no `workspace:created`)
with a classified error from the clone failure taxonomy (§9): the numeric code is
`-32602` for user-fixable inputs (`path-invalid`, `destination-exists-non-empty`) or
`-32603` otherwise (`auth-required`, `network`, `clone-failed`), `error.message` is
`workspace.create clone failed (<category>): <detail>`, and
`error.data = { code: "<category>", detail }` where `detail` is the tail of git's
stderr with any `user[:pass]@` credential fragments redacted — clients render the
detail instead of a bare "Internal error" and key behavior off `error.data.code`.
On success the checkout becomes the workspace's `repositoryPath` and, when the URL
carries an `owner/name` pair (`github.com/OWNER/REPO(.git)?` on https or ssh), the
daemon best-effort derives `repositoryOwner`/`repositoryName` from it when the caller
left them blank. Independently of cloning, any create that ends up with a local
`repositoryPath` but no caller-supplied `repositoryOwner`/`repositoryName` best-effort
derives them from the local repository's `origin` remote URL (local git config read only,
no network) when the remote is a GitHub URL (https or ssh forms, strict `github.com` host
check); non-GitHub or missing remotes leave `repositoryOwner` unset. Caller-supplied
values always win; `repositoryName` persists the path basename as a last resort when blank.

**Unified provisioning progress (`workspace.create { progressId }`, new in intentd —
[intent-hq/intentd#1062](https://github.com/intent-hq/intentd/pull/1062),
[#1069](https://github.com/intent-hq/intentd/pull/1069)).** The optional `progressId`
parameter (string; trimmed, empty-after-trim treated as absent) is a **client-minted
correlation id** that arms a per-create progress reporter. Every `git:clone:progress` /
`git:clone:done` frame the create emits then echoes the id verbatim as
`data.progressId` (§6.5), letting the client correlate the asynchronous frames to its
own request without knowing the server-minted `requestId` or the not-yet-known
`workspaceId`. Absent a `progressId` the reporter is never constructed and every event
path behaves exactly as before (the field is additive; rollback-safe). With a reporter
armed:

- **One normalized 0–100 scale.** Percent is normalized across the whole provisioning
  pipeline into a single **non-decreasing** series: the network/cache segment maps into
  0–85 (superproject clone stderr phases into 0–70, aggregated submodule progress into
  70–85; the warm-refresh `cache` milestones span the whole 0–85 segment — its late
  steps, e.g. clean at 84 and "Repository cache ready" at 85, sit inside the 70–85
  band), and the local provisioning tail (checkout / CoW copy / worktree / finalizing)
  fills 85–100. Clone stderr phases are weighted inside their segment (receiving
  dominates; counting/compressing are cheap), the percent is clamped monotonically
  non-decreasing within the create, identical consecutive frames are deduped, and the
  clone's own terminal `complete` frame is re-labeled `checkout` at 85 ("Repository
  cloned") — only the create's own terminal frame carries `complete 100`
  ("Workspace ready").
- **Every mode emits.** Provisioning paths that historically streamed nothing emit
  coarse milestones through the same reporter: `starting 0` once armed, then per mode —
  a network clone streams the parsed git phases (plus the aggregated `submodules`
  phase); cache hydration streams the cache ensure for real (`cache` phase — a miss's
  full clone parses stderr, a hit's refresh emits per-step milestones for fetch/branch
  reset/submodule sync + update/clean) and then the provisioning tail (`cow-copy` or
  `checkout` at 88, streamed `submodules` population inside 89–94 on the `direct` arm);
  a local-repo create whose base refresh will run (above; not with `skipBaseRefresh`)
  first emits `base-refresh` ("Updating <baseRef> from <remote>...") at a nominal 20,
  inside the per-repository lock right before the fetch (a create still waiting on another
  create's lock keeps showing its previous milestone), so a slow fetch is not shown as
  "Creating linked worktree..."; then
  a local-repo create emits `worktree` ("Creating linked worktree...") or `cow-copy`
  ("Copying repository (CoW)...") at a nominal 30 (no clone segment ran before it; after
  a network clone the monotonic clamp lifts a later milestone into the 85+ tail
  automatically); an `isNewRepo` `direct` create emits `checkout` (branch checkout) at a
  nominal 50; every mode ends with `finalizing 95` before the row insert.
- **Placed initial agent.** When the create's initial agent is placed on a machine (every
  initial agent on an orchestrator, or an explicit remote placement), the daemon emits
  `agent` ("Starting agent on <machine name>...") at a nominal 97 after the row insert,
  before it pins the agent's start commit and starts it on its machine, so a slow start
  is not shown as "Finalizing workspace...". Creates without a placed initial agent never
  emit it.
- **Exactly one terminal done.** The create wrapper owns the terminal frame: exactly one
  `git:clone:done` per create — `{ ok: true }` after the final `complete 100` on any
  successful create, `{ ok: false, error, errorCode? }` on any failure (sanitized detail,
  credential fragments redacted; `errorCode` present only for classified clone failures,
  §9.1) — in **every** checkout mode, including failures that occur before any
  clone/cache work started (an early config or idempotency-store error synthesizes a
  reporter so the stream still closes; no `workspaceId` exists yet on those paths, so
  that frame publishes under the empty sentinel id). **Idempotent replays emit
  nothing** — the cached success result is the answer; no progress or done frames are
  re-emitted.

**New-repository initialization (`workspace.create`, new in intentd).** When
`isNewRepo: true` (optional boolean, default absent/`false`), `repositoryPath` is not
already a local git repository, and no non-empty `githubUrl` is supplied — clone
orchestration above takes precedence — the daemon initializes the directory as a git
repository **before** branch naming and worktree provisioning, reusing the
`workspace.initializeRepository` body: `mkdir -p`, `git init -b main`, seeded
`.gitignore` + `README.md`, and an initial commit (git identity falls back to
`Intent <intent@local>` when no global identity is configured), so downstream
provisioning sees a real checkout. This is the FE's new-project flow (monorepo#962) —
it eliminates the silent row-only workspace the legacy skip produced for non-git
folders. `isNewRepo: true` with a missing/empty `repositoryPath` is rejected with
`-32602` (`repositoryPath is required when isNewRepo is true`) rather than falling
through to the row-only skip. An initialization failure fails the whole create
pre-insert — no row persisted, no `workspace:created` — with `-32603`,
`error.message = "Internal error"`, and the cause in
`error.data` (`workspace.create: repository initialization failed: <detail>`, §9).
`isNewRepo: true` on a path already carrying a git repository with a resolvable HEAD is
a no-op; when `.git` exists but HEAD does not resolve (a previously failed init left the
directory half-initialized), the init re-runs and completes it. Absent/`false` preserves
the legacy behavior: a non-git `repositoryPath` skips provisioning and persists a
row-only workspace (worktree-provisioning skip conditions above).
An `isNewRepo` create that would otherwise be provisioned persists
**`checkoutMode: "direct"`** (intentd#944): no worktree and no CoW clone is provisioned —
the workspace works directly in the initialized repository folder, where the workspace
`branch` is created (at `baseRef` when supplied, else from `HEAD`) and checked out so
agents land on `branch` as in every other checkout mode. `repositoryPath` **is** the
checkout and `worktreePath` carries the same path (standalone-row parity with cache
hydration, monorepo#2611 — previously `worktreePath` stayed unset, which left agent
spawn cwd resolution and the workspace file watcher without a checkout path). Because
the folder is user-chosen — never daemon-provisioned — `workspace.delete` removes only
the row: the standalone-checkout cleanup is gated on the daemon-owned
`<root>/<workspaceId>/<repo-slug>` layout, which the repository folder never matches.
The `"direct"` arm is gated on the same
provisioning-skip conditions as the worktree path above — an `isNewRepo` create with
`isRemote: true`, `skipIsolation`/`skipWorktree`, or a caller-supplied `worktreePath`
still initializes the repository but persists **no** `checkoutMode` and creates no
workspace branch.

**Spec note seeding (`workspace.create`).** Every successful create seeds the well-known
`spec` note in the new workspace (reference `notes.service.ts ensureSpecExists` parity):
id `"spec"`, title `"Spec"`, empty markdown body, tags `["spec"]`, pinned, default,
workspace visibility. The seed captures an initial `v1` version snapshot and publishes
`note:created` so subscribers see the standard note lifecycle. Seeding runs inside the
idempotency scope (§6.5) between `workspace:created` and initial-agent orchestration —
a replayed create returns the stored result and does not re-seed. The seeded title is
only a default: `note.updateMetadata` can rename the spec, and it keeps the id `"spec"`
(older daemons never rename it: a title-only call returns `skipped: true`, and a call
that also sends tags writes the tags and drops the title silently).

**Setup script execution (`workspace.create`).** The `setupScript` parameter is
**execute-only**: when supplied, the daemon executes the script as provided for that
creation (taking precedence over the committed repo config; an empty supplied script is
treated as omitted) but **never persists** it —
nothing is written to `<worktree-root>/.intent/config.json`, and the create path
performs no workspace DB `setup_script` write (the field is retired from all write
paths, kept for wire compat and legacy read-only fallback only). The worktree
`.intent/config.json` remains the sole persisted source of truth, mutated only by the
explicit write paths `workspace.saveSetupScript` (§5.25) and `repoConfig.save` (§5.33).
When the parameter is omitted, the effective script resolves via the unchanged
worktree-first `.intent/config.json` read with legacy DB fallback. FE contract:
cloudlands-fe always sends the script shown in the create form, except when it is the
unedited repo-config script (so the committed config stays authoritative); the
"last used for this repo" default is kept client-side. If an effective setup script
exists (non-empty), the daemon executes it non-blocking (fire-and-forget spawn) after
worktree provisioning in the worktree directory via
`/bin/sh` (POSIX; on Windows, via a discovered Git-for-Windows `sh.exe` running the same
POSIX wrapper, falling back to a `cmd.exe` `.cmd` wrapper that receives the script path
through the `INTENT_SETUP_SCRIPT` env var) with env vars `MAIN_CHECKOUT` (repository root path), `WORKTREE_PATH`
(the new worktree path), `BRANCH_NAME` (workspace branch), and `SOURCE_BRANCH`
(baseRef when provided, empty string otherwise). Execution never fails workspace creation — errors are logged and
surfaced. Script output is streamed to a workspace terminal named **"Setup Script"**
(the PTY's daemon-tracked display name, surfaced by `terminal.list` — §5.9),
consistent with other workspace terminals. The script runs through a POSIX-sh timing
wrapper (the Windows `cmd.exe` fallback uses an equivalent `.cmd` wrapper) that appends
a newline-prefixed completion summary to the scrollback —
`Setup script completed in <N>s (exit code <C>)` on success,
`Setup script failed in <N>s (exit code <C>)` on failure — preserving the script's
exit code.
The setup stage additionally publishes the **setup lifecycle events** (§6.5, additive):
`workspace:setup:started` fires iff an effective script was resolved and a spawn will
be attempted, and exactly one `workspace:setup:completed` fires per logical create on
every terminal path of the setup stage — script ran to exit (`ranScript: true` +
`exitCode`), spawn/pre-spawn failure (`ranScript: false`), no effective script,
and `skipIsolation`/no worktree. Idempotent replays publish nothing (same as
`workspace:created`). The daemon's own file watcher keys off the completion: a created
workspace's watcher registration (file watcher, git-metadata watcher,
skills/specialists) is **deferred** until `workspace:setup:completed` is observed for
it, so setup-script churn is dropped — never published, never buffered (no `file:*`
events exist for the setup window) — with a 60s backstop that starts the watchers
anyway (WARN) if no completion is observed; a script outliving the backstop emits its
remaining churn. A `workspace.open` during the setup window likewise supersedes the
deferral and starts the watchers immediately (the user is in the workspace), so a
still-running script's remaining churn surfaces from that point on.

**Pre-side-effect validation (`workspace.create`,
[intent-hq/intentd#1882](https://github.com/intent-hq/intentd/pull/1882)).** Every
`-32602` rejection of a `workspace.create` request — parse-time errors (including a
client-supplied `initialAgent.agentId`), a compound `initialAgent.model`, `initialAgent`
attachment blocks (`fileBlocks` / `imageBlocks` shape and attachment-reference checks),
`initialAgent.specialist` canonicalization, the provider/model checks (unknown, disabled,
or not-authenticated provider; no resolvable default provider; a bare model owned by
another provider), the explicit or specialist-derived reasoning-effort check, and
`contextLinks` — is validated before any workspace row, worktree, spec seed,
`workspace:created` event, or agent session is persisted, so a rejected create never
leaves a partially created workspace behind. The per-field notes below inherit this
invariant rather than restating it.

**Proposal origin (`workspace.create { origin }`,
[intent-hq/intent#8086](https://github.com/intent-hq/intent/issues/8086)).** A client applying a
`workspace-create` proposal card passes `origin: { kind: "proposal", agentId, proposalId }`:
`agentId` is the agent whose message carries the proposal and `proposalId` its
`pendingProposals` key (`applyToolCallId`, else `preview.title`). The shape is validated
before any side effect: `kind` other than `"proposal"`, a missing or blank `agentId` /
`proposalId`, or a `proposalId` over the `agent.resolveProposal` length cap rejects `-32602`
and nothing is created. A client-sent `sourceWorkspaceId` is ignored: the daemon derives the
source workspace from the agent's session. The origin is accepted only when the named
proposal is still pending on that agent, is a `workspace-create` proposal
(`payload.operation: "workspace.create"`), and — when its `payload.params` carry an
`idempotencyKey` — the create uses that same key, so neither another kind of card nor a
replay naming a different card can be marked applied. An idempotent replay (the stored
workspace returned without re-running the create) honours the origin only when the card
carries its own `idempotencyKey`; a replay naming a key-less pending card reports
`"notResolved"`, since it cannot prove the replayed workspace was created for that card.
After a successful create — or an accepted replay — the daemon runs the
`agent.resolveProposal` path (§5.5 "Pending proposals" in [agents.md](./agents.md)) with `outcome: "applied"` and
`detail` `"Created workspace <id>."`, so the proposing agent receives the `proposal_resolved`
notice and `agent:updated` carries the shrunken `pendingProposals` without the proposing
conversation being open in any client. The resolution is **fail-soft**: an unknown agent, a
caller who is not a member of the source workspace, or a proposal failing the checks above
logs a warning and the create still succeeds with nothing resolved (an already-resolved
proposal keeps its persisted outcome and gets no second notice); any other store error
during these lookups fails the create with `-32603` before any side effect, so the client
can retry. A failed create resolves nothing, so the card
stays pending for Retry. A `launch-failed` (see "Remote initial agent" below) is not a failed
create: the workspace commits and its result is stored under the key, so the daemon resolves
the origin `applied` (`detail` `"Created workspace <id>."`, recorded in
`proposalCreatedWorkspaces`) before it returns the `-32603` error, on the first request and on
a keyed replay alike. The card turns applied through `agent:updated`. The `workspace:created` event carries the resolved provenance as
`data.origin` (§6.5). Whenever the request carried a well-formed `origin`, the result adds
`proposalOrigin: { proposalId, outcome }` — computed per request (an idempotent replay
reports its own `origin`), never persisted — where `outcome` is the proposal's state after
this create: `"applied"`, `"dismissed"` (an earlier resolution kept), or `"notResolved"`
when the daemon declined the origin (any of the fail-soft cases above). The one exception:
when the daemon accepted the origin but the resolution write itself failed, `proposalOrigin`
is omitted, so the client fallback below retries the resolution — safe, because the card
already passed the checks above. **Client fallback:** daemons without this field ignore `origin` (unknown
keys are ignored) and return no `proposalOrigin`, so a client may call `agent.resolveProposal`
itself after a successful apply **only when the result has no `proposalOrigin`**, and never
after an error (`launch-failed` included, which carries no result); when it is
present the daemon has handled the card, and a client-side resolve after `"notResolved"`
would mark applied a card the daemon deliberately refused (e.g. a replay naming another
card, or a non-`workspace-create` card).

**Remote initial agent (`workspace.create { initialAgent.placement }`).** On a backend
advertising `remoteInitialAgent: 1` (with `remoteMachines: 1`), `initialAgent.placement` takes the closed `agent.create`
placement object and starts the initial agent on another machine. Its placement,
remote-compatibility, model and admission checks join the pre-side-effect validation above.
A launch failure after the workspace commits keeps the workspace and the initial agent and
returns the `-32603` post-creation error envelope, never `-32602`. The full contract is the
[placement subset](./nodes.md#placement-subset).

**Initial-agent orchestration (`workspace.create`).** When `initialAgent` is supplied the
daemon **always** creates and persists the agent session (honoring `name`/`model`/
`reasoningEffort`/`specialist`/`provider`/`behaviorPrompt`/`agentType`/`imageBlocks`/`fileBlocks`/
`metadata`), emits `agent:created` (after `workspace:created`), and returns it as the
result's `initialAgent` — regardless of whether a prompt was supplied. Session creation
is distinct from starting the first provider turn:

- `prompt` is optional and is **trimmed**: an omitted, empty, or whitespace-only value
  reads as absent (nothing is stamped on `metadata.initialMessage`, and any
  caller-supplied `metadata.initialMessage` is dropped so a stale prompt cannot persist
  for a no-prompt workspace).
- The first turn starts when there is **content**: a non-empty trimmed `prompt`, OR
  attachment blocks (`imageBlocks` / `fileBlocks`, top-level params winning over the
  `metadata` copies — same harvest as `agent.create`). Attachment-only content —
  blocks with no text — starts a turn whose message text is empty, consistent with
  `agent.sendMessage` (§5.5).
  `contextReferences` alone are not content: they are persisted on the session and
  threaded into a **create-triggered** first turn (one started by prompt/attachment
  content on this call), but do not start one by themselves — and a later
  `agent.sendMessage` uses only its own params (it does not reload the persisted
  references), so a client that creates an idle initial agent with context must
  re-supply `contextReferences` on that first send.
- With no content the agent is an **idle session**: the row exists and is returned,
  no message is persisted (`agent.getConversation` is empty), and no `agent:stream:*`
  frame is emitted. The client's first `agent.sendMessage` starts the turn — this is
  the staged-attachment flow, where the FE creates the workspace prompt-less and sends
  the held first message once uploads resolve.

Regression coverage: `workspace_create_no_prompt_creates_agent_over_wss`
(`crates/intentd/tests/e2e_wss_agent_lifecycle.rs`).
An omitted `initialAgent.model` resolves through the same daemon-side creation-time
default-model chain as `agent.create` (§5.5 "Creation-time default-model resolution");
a supplied one must be a **bare** model id — a compound `provider:model` value is rejected
with `-32602` naming `initialAgent.model`
([intent-hq/intentd#1647](https://github.com/intent-hq/intentd/pull/1647)). The
specialist canonicalization and the provider/model/reasoning-effort checks that
`agent.create` applies at session creation (§5.5) run here pre-side-effect, as part of
the validation invariant above.
`initialAgent.reasoningEffort` is an optional string with the same creation-time
semantics as `agent.create`: a non-blank explicit value wins; an empty or
whitespace-only string explicitly clears effort and suppresses inherited defaults.
Omitted or JSON `null` follows the existing specialist model-option effort → specialist
frontmatter effort → Settings `model.defaultReasoningEffort` → unset chain. The Settings
rung applies only when the model itself resolved from Settings; an explicitly supplied
model does not inherit that effort automatically. An explicit level is rejected with
`-32602` when the resolved model's cached `effortLevels` prove it unsupported (no catalog
evidence means pass-through, as for `agent.create`). Resolution and validation precede
workspace provisioning; the resolved effort is persisted before any prompt or attachment
starts the first turn and echoed in the response's `initialAgent.reasoningEffort`.
An unset effort is omitted from that `AgentLite` response. No post-create `agent.update`
is needed to apply the initial effort.
Manual workspace initial agents accept optional `initialAgent.rememberSpecialist`
and `initialAgent.nameExplicitlySet` booleans. Omitted/null values preserve the
existing defaults: no specialist memory opt-in, and a supplied name is explicit.
The manual UI sends `rememberSpecialist: true` and `nameExplicitlySet: false` for
its generated specialist name. A successful initial-agent insertion atomically
remembers the canonical specialist (null for General) for the new workspace;
failed preflight validation creates neither a workspace nor preference. Existing
background/agent-created exclusions apply. An explicit custom name stays protected
when `nameExplicitlySet` is omitted or true. Non-boolean non-null values are
rejected before provisioning. See [manual specialist memory](./agents.md#manual-specialist-memory).

When `initialAgent.name` is omitted but a `specialist` is supplied, the agent's name
defaults to the specialist's resolved display name (frontmatter `name`, 3-tier
project > user > bundled — e.g. "Developer" for `developer`) and remains a
generated name eligible for the opening-turn self-rename (same rename-guard
semantics as `agent.create` §5.5); an UNKNOWN `specialist` — one that
resolves to no known id or alias — is rejected with `-32602` naming the id and the
known catalog ids (monorepo#3497; same strict validation as `agent.create` §5.5),
while a known specialist whose display-name resolution fails still never fails the
create — the name falls back to the generated `Agent {6-hex}` placeholder (not
explicitly set).
The agent's id is **server-assigned**: whenever a session is created the daemon mints a
fresh `agent-{uuid}`, and a request carrying `initialAgent.agentId` is rejected with `-32602`
("agent IDs are server-assigned and the field must be omitted").
The result's `initialAgent` is the created session's full `AgentLite` projection (its
server-minted id is `initialAgent.id`); when content is present the agent's turn starts
asynchronously (fire-and-forget) but the create call is not idempotent unless a
`idempotencyKey` is supplied — a replay with the same key returns the stored result
(carrying the originally minted `initialAgent.id`) without re-creating the
session or re-delivering the prompt. Same-key **concurrent** first-use callers are
serialized per `idempotencyKey` in the daemon's global create scope (the call has no
`workspaceId`; the record lives under the empty-workspace sentinel), so exactly one create
runs and every caller receives the identical stored result
([intent-hq/intentd#2000](https://github.com/intent-hq/intentd/pull/2000)).
The daemon stamps the reference-parity `isInitialAgent`/`isFirstWorkspaceAgent` flags on
the created session's raw metadata JSON, and the strict `AgentLite.metadata` projection
surfaces `isInitialAgent?: true` (presence-detected, `true`-only — §5.5) on the
`initialAgent` result and every later `agent.list`/`agent.get` read of that agent;
agents created any other way omit the key.

**Single-RPC creation attachments, session import, PR number, and source pull
(`workspaceCreateAtomic: 1`).** To avoid follow-up RPCs that depend on the
created workspace across local, remote-runner, and orchestrator deployments:

- **`initialAgent.attachments` / `importSession.attachments`**: each entry
  carries `kind?: "file" | "image"` (default `"file"`), `fileName` (non-empty,
  sanitized), optional `mimeType`, and **exactly one** of `data` (base64
  bytes), `sourcePath` (absolute host path — requires host execution and is
  refused on an orchestrator), or `uploadId` (a completed
  `file.attachmentUpload.begin { purpose: "workspace-create" }` session owned
  by the calling principal, for remote payloads that exceed the single-frame
  cap). Every entry is validated pre-side-effect (including the 30 MiB image
  cap and remote-prompt link fit for placed/orchestrator initial agents). After
  the workspace row is inserted, the daemon places each attachment into the new
  workspace's attachment registry (`.intent/attachments/` + `attachments` row),
  converts `"file"` entries into canonical `fileBlocks` (`{ type: "file",
  attachmentId, fileName, mimeType?, size }`) and `"image"` entries into
  canonical `imageBlocks` (`{ type: "image", attachmentId, mimeType? }`),
  persists them on the agent before `agent:created`, and delivers them on the
  initial turn. In orchestrator mode (machine homes and starting cloud homes),
  attachments are stored on the orchestrator without blocking on cloud sandbox
  boot; `file.attachmentData` and daemon-side prompt-assembly image resolution
  read them directly and `file.getAttachmentInfo` / `.intent/attachments/*`
  reads fall back to the orchestrator copy when the home does not hold them or
  is still starting.
- **`importSession`**: `{ provider, sessionId, name?, prompt?,
  contextReferences?, imageBlocks?, fileBlocks?, attachments? }`. Mutually
  exclusive with `initialAgent` (`-32602`), refused in orchestrator mode, and
  administrator-only (matching `agent.importSession`). The provider adapter
  import runs against the provisioned checkout before the workspace row is
  inserted so a missing/failed session leaves no orphan workspace row; on
  success the daemon inserts the workspace, places any `attachments`, persists
  the imported agent and transcript, delivers any initial content, and returns
  `initialAgent` alongside `importedSession: { sessionId, forked, messageCount }`.
- **`prNumber`**: optional positive integer persisted on `Workspace.prNumber`
  when no PR-kind `contextLinks` entry already supplies it; `0` or pairing with
  `plainFolder: true` rejects `-32602` pre-side-effect.
- **`pullSourceBranch`**: optional boolean; pairing `pullSourceBranch: true`
  with `plainFolder: true` rejects `-32602` pre-side-effect. When `true` on a
  local `skipIsolation: true` create (`!isNewRepo`), pulls the source
  repository's branch before insert. A pull failure aborts pre-insert with
  `-32603` and `error.data = { code: "pull-failed", detail }`.
- **`launch-failed` payload**: when a placed initial agent fails to start after
  the workspace commits, `error.data` additively includes `workspace` (the full
  `Workspace` projection with membership attached) and `initialAgent?` so
  callers open the kept workspace without a follow-up `workspace.get`.

**Archive active-work teardown (`workspace.archive` / `workspace.unarchive`)**
*([intent-hq/intentd#896](https://github.com/intent-hq/intentd/pull/896); behavior only,
no wire-shape change).* Archiving stops the workspace's active work without destroying
any of it — unlike the delete cascade below, nothing is deleted, with one exception: the
workspace's guests and open invites, which archive removes:

- **Guests are detached and open invites revoked — atomically with the flip**
  ([intent-hq/intentd#2066](https://github.com/intent-hq/intentd/pull/2066)). The
  `status: "Archived"` / `archived` / `archivedAt` write, the delete of every non-owner
  (`collaborator`) membership and the revocation of every open invite run in **one**
  `BEGIN IMMEDIATE` store transaction: they commit together or not at all, and a store
  failure fails the RPC with the workspace still active (access revocation is never
  best-effort). A join (`invite.prove` / `invite.accept`) or `workspace.members.add`
  racing the archive serializes entirely before it (and is swept) or entirely after it
  — never seated afterwards. Which code the loser sees depends on where it was when
  the archive committed: a `workspace.members.add`, or a join whose service-side
  validation already passed, reaches its own write transaction, observes the archived
  flag and is refused `-32602 { code: "workspace-archived" }`; a join that re-reads the
  invite after the sweep fails earlier, in service validation, with the invite's closed
  state `invite-revoked` (the sweep revoked it) before the archived check is reached
  (§5.48). After the commit,
  before anything else in the archive tail, the daemon drops each detached
  collaborator's queued messages on the workspace's agents and publishes one
  `workspace:updated { changes: { members: true, removedPrincipalId, memberCount } }`
  per detached collaborator (in membership order, `memberCount` counting down to the
  surviving owner), then one `{ invites: true }` when at least one invite was revoked —
  the same deltas `workspace.members.remove` and `workspace.invite.revoke` emit (§5.48).
  While archived, `workspace.members.add`, `workspace.invite.create` and the join
  commit are refused with `workspace-archived`. **Unarchive does not restore
  membership or invites**: the owner is the sole member of an unarchived workspace and
  must explicitly bring a guest back — `workspace.members.add` for an existing
  credentialed principal, or a fresh `workspace.invite.create`. The archive holds a per-workspace
  fence until the removal deltas are out, and every unarchive path (manual, turn-start
  auto-unarchive, `workspace.update` lifecycle delegation) flips under the same fence,
  so an unarchive + re-add of a detached principal can never interleave with the tail's
  drop.
- **In-flight agents are gracefully interrupted.** After the archived row is persisted
  (so a concurrent queue-drain kick observes the flag and parks instead of respawning a
  turn), the daemon sweeps every agent with an in-flight turn in the workspace through
  the `agent.stop` keep-alive semantics (§5.5): the turn is cancelled over the wire, the
  draining worker is aborted, and the terminal `agent:stream:end` is emitted with
  `stopReason: "interrupted"` (§7). The provider child process, ACP session, session
  rows, transcripts, completion watches, and pending message queues all **survive for
  unarchive to resume**; no `agent:deleted` fires. Read-only wiring (no agent manager
  attached) still archives without error.
- **Queued messages and wakes park while archived.** All gated delivery arms check the
  archived flag: the automatic queue drain and wake delivery (hook wakes,
  `agent.wakeOrCreate` context messages) refuse to start a turn in an archived
  workspace — entries stay parked in the pending queue (still visible via
  `agent.getQueue`, §5.5). Since [intent-hq/intentd#1293](https://github.com/intent-hq/intentd/pull/1293)
  (behavior only, no wire-shape change; monorepo#2732) the `send_message` arm carries
  the same gate at its choke point: **every automatic-origin delivery** into an
  archived workspace — completion-watch wakes, `ws.agent.reportToParent` relays,
  attention (blocker/discussion) wakes, event-subscription wakes, and agent-to-agent
  `ws.agent.send` / `ws.agent.sendToTask` — parks in the target's queue instead of
  delivering (interrupt-priority automatic sends park too, without interrupting), so a
  watched child completing elsewhere can no longer wake a parent in an archived
  workspace into a turn that auto-unarchives it (the archive/auto-unarchive loop).
  The gate keys on the **delivery (target) workspace**, so a watcher in an active
  workspace is still woken normally when a child in an archived workspace settles.
  **User-origin sends are exempt**: a direct user message (FE `agent.sendMessage`)
  passes the gate untouched and reaches the turn-start choke point, where the
  auto-unarchive block below flips the workspace back to Active — the user talking to
  an agent is an explicit resurrection signal; automatic machinery is not. Since
  [intent-hq/intentd#1587](https://github.com/intent-hq/intentd/pull/1587) (behavior
  only, no wire-shape change; fixes intent-hq/intent#3883) the exemption has two
  refinements. **Combined flush of parked archive notices**: with automatic batching
  (§5.5 Queued-message flush), a user `agent.sendMessage` into an archived
  workspace whose queue holds parked ready-to-send entries (the consolidated
  `workspace_archive_wake` notice for cancelled hooks / PR monitors — see the two
  teardown bullets below — parked automatic sends) no longer runs a DIRECT turn
  past them — the send converts to a user-origin enqueue + immediate drain kick
  (modeled on the former monorepo#1791 question-hold conversion, which v9.5 retired along with the hold — §5.5 "Pending questions"), returning the
  ordinary queued result `{ success: true, queued: true, queuedMessage, turnId }`,
  and the batch flush delivers every parked ready entry FIFO in the SAME combined
  turn as the user message, with the one-shot unarchive prompt notice trailing —
  so the model learns its hooks were cancelled in the same turn it is resumed,
  not in confusing later turns. The conversion is skipped when nothing is parked
  (the common empty-queue direct send is untouched) and for a session parked
  in `Error` (whose documented recovery is the direct fresh send). **The drain-gate
  exemption is time-tightened**: only a ready user-origin entry carrying a trusted
  human submission at or after the archive releases the archived gate. The daemon
  compares the entry's durable **latest human-submission time** against `archivedAt`;
  it uses original `queuedAt` when the optional separate timestamp is absent,
  including on fresh unmerged and legacy entries. A present malformed timestamp
  never falls back. The signal is server-assigned on fresh human enqueue, advances
  on human append, and
  survives coalescing, failure/interrupt handback and restart without being refreshed
  by automatic recovery. Edits and duplicate pending-message retries preserve it;
  automatic input cannot supply or advance it. See
  [§5.5 shared pending human queue](./agents.md#shared-pending-human-queue).
  A1 queued before archival and same-author A2 appended afterward remain one entry
  with A1's original identity and `queuedAt`; A2's durable human-submission time lets
  that entry release the archive gate once ready. An entry with only pre-archive
  human input stays parked even after automatic activity or recovery (without that
  cut, the interrupted worker's end-of-turn re-kick could immediately unarchive a
  freshly archived workspace). Such entries flush on manual `workspace.unarchive`
  or ride the combined turn of fresh post-archive human input. An unparseable
  effective human-submission timestamp never matches; a row missing or with an
  unparseable `archivedAt` (legacy data) fails open to the untimed user-origin check.
  The parked send's internal result carries the additive `archivedParked: true` marker alongside
  `queued: true` (surfaced through the MCP send bindings, so an agent can tell an
  archived park from an ordinary busy-queue fallback). The virtual chief workspace
  skips the row read (never archived), and a row-lookup error fails open so a transient
  store error cannot strand a queue. `workspace.unarchive` re-kicks the drain for every
  workspace agent with ready-to-send work (the drain re-checks its own gates), so
  parked queues deliver after unarchive without a manual kick; the gate re-checks the
  row after enqueue and re-kicks the drain itself if the workspace was concurrently
  unarchived, so a park racing a manual unarchive is never stranded.
- **Active background hooks are cancelled.** Every ACTIVE (`scheduled`/`running`) hook
  in the workspace (§5.40) goes through the `hook.cancel` machinery: scheduler task
  aborted, state persisted to `cancelled`, `hook:cancelled` emitted (§6.5) — **silently
  per hook** (no per-hook owner wake; since
  [intent-hq/intentd#2074](https://github.com/intent-hq/intentd/pull/2074), harness
  v2.7 — previously each hook queued its own per-item archive-cancellation wake). The
  cancelled hooks are collected per owning agent for the
  **consolidated post-unarchive notice** described after the next bullet. Terminal
  hooks are untouched, and **unarchive does not resurrect cancelled hooks** — the
  notice names each cancelled hook and how to re-arm it; the owner is expected to
  reschedule if the condition still matters. Best-effort per hook: a store failure is
  logged and the sweep moves on (archiving never fails because one hook row would not
  update).
- **Running scripts are stopped.** After the hook and monitor sweeps, and before the
  repository archive script runs, every running script of the workspace is stopped with
  `script.stop` semantics while the row stays archived, including remote agents'
  machine runs on their machines; unarchive starts the saved
  `autoStart` scripts again (see [scripts.md "autoStart"](./scripts.md#autostart-runs-while-the-workspace-is-active)).
- **Active PR monitors are cancelled** *([intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067); monorepo#1828)*.
  Every ACTIVE PR monitor in the workspace (§5.42) goes through the same core cancel
  transition as `prMonitor.cancel`, mirroring the hook sweep: state persisted to
  `cancelled` (guarded CAS — a concurrent cancel/complete winning the race is fine),
  `prMonitor:cancelled` emitted (§6.5) — again **silently per monitor** (no per-monitor
  owner wake since [intent-hq/intentd#2074](https://github.com/intent-hq/intentd/pull/2074);
  previously each monitor queued its own per-item archive-cancellation wake); the
  cancelled monitors join the same per-agent consolidated notice. Terminal
  (`completed`/`cancelled`) monitors are untouched, and **unarchive does not resurrect
  cancelled monitors** — the owner re-registers via `ws.pr.monitor` if the PR still
  matters. Each cancel transition ends with the transition-only
  `workspace:displayStatus-changed` and `workspace:waiting-changed` recomputes (§6.5) —
  the drop lands with the sweep's last cancel — so an archived workspace no longer
  reads `waiting` indefinitely off a stale active-monitor signal (since v6.17 the
  monitor's wait signal feeds the orthogonal `waiting` flag rather than the
  `displayStatus` promotion, §5.1 step 3; the cancel also lapses the monitor's
  open-PR signal on the `displayStatus` PR rungs —
  [intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329), §5.1
  step 4).
  Fail-soft per monitor: one row's cancel failure is logged and never aborts
  the sweep or the archive.
- **One consolidated post-unarchive notice per affected agent** *(behavior only, no
  wire-shape change; [intent-hq/intentd#2074](https://github.com/intent-hq/intentd/pull/2074),
  harness v2.7 — see [HARNESS.md](../../HARNESS.md))*. After both sweeps, the archive
  tail queues **exactly one** wake per agent that owned at least one cancelled hook
  and/or PR monitor; agents with nothing cancelled receive nothing. The wake's
  `messageMetadata` is `{ "type": "workspace_archive_wake", "hookIds": [...],
  "prMonitorIds": [...] }` — both arrays always present, possibly empty (a
  hook-only or monitor-only owner). It rides the ordinary automatic-wake delivery, so
  it **parks behind the archived gate above** (queued at most, never a turn while
  archived) and is delivered either by the `workspace.unarchive` drain kick or FIFO in
  the combined flush turn of a post-archive user message (the "Combined flush of parked
  archive notices" refinement above). Because the gate guarantees the notice is only
  ever read after the workspace is Active again, its text is written for that moment —
  it states the workspace has since been unarchived, lists every cancelled hook
  (`name` + `hookId`) and monitor (PR label), says they were **NOT** resumed, and names
  the re-arm calls. Sections for an empty kind are omitted, singular/plural handled;
  one hook plus one monitor reads:

  `[SYSTEM NOTICE] This workspace was archived and has since been unarchived. While it was archived, these background watches were cancelled and were NOT resumed: hook "Wait for shipped alpha" (<hookId>), PR monitor intent-hq/intentd#123. If a condition still matters, re-arm it: ws.hook.get(hookId) recovers a hook's script for ws.hook.schedule; ws.pr.monitor re-registers a PR.`

  The `hook:cancelled` / `prMonitor:cancelled` events are unchanged, and hooks /
  monitors are still NOT resumed on unarchive. **Ordering with completion watches**
  (§Completion-watch persistence in agent-aux.md): the per-item cancels skip the
  deferred-completion redelivery backstop; the tail runs it **once per owner, after
  queueing that owner's notice** (on a queue failure too). When the notice was queued,
  a parent's watch deferred on a monitoring-idle child therefore finds the parked notice
  (ready-to-send → still deferred) and stays armed for the child's real post-unarchive
  turn instead of being consumed at archive time by a synthesized completion against an
  empty queue. On the (logged) queue-failure branch there is no parked notice, so that
  backstop settles the deferred watch at archive time — the same fallback as a failed
  external-cancel wake, so a lost notice never leaves a watch armed forever. The
  notice carries no `hook_wake` / `pr_monitor_wake` metadata and none of the
  `[Background hook "…"]` / `[PR monitor …]` prefixes, so the FE renders it as an
  ordinary automated message. Best-effort per agent: a delivery failure is logged and
  the tail moves on — the cancels themselves already persisted.

One residual race is a deliberate trade-off: a drain that read the workspace row before
the archive persisted can claim the in-flight slot after the sweep's busy-list snapshot,
spawning one stray turn the sweep misses — the window is a few statements wide, the
stray turn runs to completion once, and every subsequent drain/wake parks behind the
archived gates, so the sweep accepts it rather than adding a post-claim re-check to the
hot drain path.

**Auto-unarchive on agent turn start**
*([intent-hq/intentd#1216](https://github.com/intent-hq/intentd/pull/1216); additive
event-payload field within v6.17).* Archiving is sticky against queued/background
activity but not against a **real turn start**: when an agent turn actually begins in an
Archived workspace — at the turn-start choke point where the in-flight slot is claimed,
covering direct sends, queue drains, wake deliveries, and send-now redrives, but never
mere enqueue (the archived gates above keep parking queued wakes) — the daemon
automatically flips the workspace back to Active. Since
[intent-hq/intentd#1293](https://github.com/intent-hq/intentd/pull/1293) the archived
gates park **every automatic-origin delivery** before it can start a turn (see "Queued
messages and wakes park while archived" above), so in practice only a **user-origin**
send — the user deliberately messaging an agent in the archived workspace — reaches
this choke point while archived and triggers the flip; automatic wakes
(completion-watch, reportToParent, attention, event-subscription, agent-to-agent sends)
queue instead and do not auto-unarchive (since
[intent-hq/intentd#1587](https://github.com/intent-hq/intentd/pull/1587) the
user-origin trigger may arrive via the queue DRAIN rather than a direct send: the
combined-flush conversion above enqueues the user message, the drain's archived gate
is released by that post-archive user-origin entry, and its claim reaches this same
choke point — so the flip, the flushed parked entries, and the user message share
ONE combined turn) — with one bounded exception: the residual-race
stray turn above (a drain whose row read raced ahead of the archive persist) still
reaches the choke point and flips the workspace once. The flip goes through the same machinery as
`workspace.unarchive` (row flip, parked-queue drain re-kick, `lastActivity` derivation)
and publishes ONE `workspace:updated` delta (§6.5) whose `changes` additionally carry
the **additive** stamp:

```json
{
  "archived": false,
  "status": "Active",
  "archivedAt": null,
  "autoUnarchive": { "reason": "agent_activity", "agentId": "agent-…", "agentName": "…" }
}
```

`autoUnarchive` is **absent** on manual `workspace.unarchive` / `workspace.restore`
(absent ≠ present-false), so clients that predate the field see the previous delta shape
byte-for-byte; `agentName` is `null` when the agent's session-name lookup fails
(display-only — a lookup failure never blocks the unarchive). The virtual chief
workspace is skipped without a read, and the whole path is **best-effort**: a
workspace-read or unarchive failure logs a warning and the turn proceeds anyway — a
workspace stuck Archived is strictly better than a lost turn. Non-archived workspaces
pay one point read per turn start and nothing else. The row flip is **conditional**
([intent-hq/intentd#1521](https://github.com/intent-hq/intentd/pull/1521); behavior
only, no wire-shape change): the write runs `WHERE archived = 1`, so concurrent
unarchivers — two turn starts racing in the same archived workspace, or a turn start
racing a manual `workspace.unarchive` — serialize at the statement and exactly ONE
caller performs the flip. On the auto path a losing racer emits NO delta at all (the
winner's stamped delta already went out; this supersedes the earlier both-emit /
dedup-per-workspace guidance from #1216), while the manual RPC stays idempotent — a
no-flip manual unarchive still re-derives and re-emits its unstamped delta. The
residual-race stray turn above passes through the same choke point:
when its claim observes the already-persisted archived row it auto-unarchives like any
other turn start (only a claim that raced ahead of the archive persist still runs
archived once).

**Auto-unarchive transcript notice + one-turn prompt injection**
*([intent-hq/intentd#1521](https://github.com/intent-hq/intentd/pull/1521); additive
`agent_message.metadata` type, no method-catalog or wire-shape change).* A
**confirmed** flip — this claim's conditional write actually flipped the row; never a
lost flip race, the suppressed re-claim path, or an unarchive failure — additionally
does two things for the **triggering agent**, both **best-effort** (a persist/publish
failure is logged and the turn proceeds):

- **Persists ONE system transcript row** in the triggering agent's conversation:
  `role: "system"`, one text block
  `"Workspace was automatically unarchived because a message was sent to this agent."`,
  row `metadata = { "type": "auto_unarchived", "reason": "agent_activity" }` —
  following the `model_changed` system-notice precedent (§5.5 `agent.setModel`).
  Emits the standard `agent:message` event (`role: "system"`, §6.5) with agent-list
  cache invalidation so clients update live. Like every system row it is excluded
  from supervisor-XML history replay.
- **Injects a one-turn prompt notice**: the SAME turn that triggered the unarchive
  gets one additional trailing text block appended to its outbound provider prompt —
  `[SYSTEM NOTICE] This workspace was archived; it has been automatically unarchived because this message was sent.`
  The notice rides a one-shot in-memory flag armed only while the claim still holds
  its in-flight slot and consumed at prompt build, so ONLY the triggering turn
  carries it: never replayed on later turns (a separate mechanism from history
  replay, which still excludes system rows — see the §5.5 qualification on the
  `model_changed` row), never persisted, and a stale flag is dropped with the slot
  release, so a claim whose turn never builds a prompt (e.g. a pre-spawn persist
  failure) cannot leak the notice into a later, non-triggering turn.

**Incremental deletion (`workspace.delete`).** Owner authorization and the virtual
Chief workspace's no-op success are unchanged. For an ordinary workspace, deletion
closes admission to new agents, messages and related data-producing operations in
that workspace. Already admitted operations finish before teardown; duplicate
deletes serialize for the same workspace. Other workspaces have independent
admission. Before removing session data, the daemon tears down live runtime state:

- stop the workspace's running scripts with `script.stop` semantics (no supervisor
  respawns or reopens a log afterwards), then delete its on-disk script output
  folder (`<data_dir>/script-output/<workspaceId>/`, best-effort; the startup orphan
  sweep retries a failed delete — see [Script output persistence](scripts.md#script-output-persistence-new-in-intentd-unreleased));

- list session summaries (IDs and names, without loading transcripts); a store
  error propagates instead of skipping teardown;
- `AgentManager::stop_many` stops the turn workers, drops session handles, clears
  busy flags and workspace mappings, and deregisters processes. ACP process trees
  share one shutdown grace period, and a fence blocks respawns through deletion;
- drop the session's live-turn slot and pending message-queue entry in
  `Services` (both are `HashMap::remove` calls, not a drain);
- sweep the daemon-global subscription registry: completion watches whose
  **parent** session lives in the deleted workspace and delegation groups
  anchored there are dropped. Persisted parent-watch rows are removed before
  their in-memory entries, outside the registry lock; a failed removal propagates
  and leaves the entries available for retry. Cross-workspace watches (a `__chief__`
  parent elsewhere watching a child here) are instead **consumed
  deterministically**: per swept session the daemon delivers the synthetic
  `agent:deleted` completion directly and synchronously (not via the bus, and
  before store cleanup removes the `agent_session` rows) — waking the chief
  parent exactly once and recording grouped children as deleted — then
  backstop-sweeps any surviving watch whose `child_workspace_id` is the deleted
  workspace (in-memory entries, with best-effort removal of persisted
  `completion_watch` rows). Each parent
  affected by the backstop sweep gets a refreshed `agent:subscriptions-changed`
  (§6.5) so clients converge on the shrunken watch set without polling;
- eagerly abort the workspace's live background-hook scheduler tasks
  ([intent-hq/intentd#896](https://github.com/intent-hq/intentd/pull/896)): the store
  cascade drops the hook rows themselves, but without this sweep a live task would only
  exit lazily at its next tick (the pre-run re-read finds the row gone). Task-abort
  only — no `hook:cancelled` is emitted and no owner wake fires (unlike the archive
  cancel sweep above); best-effort: a hook-list failure is logged and skipped, leaving
  the lazy next-tick exit.

Best-effort teardown recovers from poisoned mutexes via `into_inner()` — this is
the last chance to unlink the workspace-scoped state, so recovery beats a panic.

Database cleanup removes sessions one at a time, deleting each session's payloads,
messages and dependent data in bounded batches (currently up to 500 rows per
batch). Notes and their histories, comments attached to notes, browser tabs, drafts
and other growing workspace children are also swept in batches before the final
workspace-row deletion. The writer connection is released between batches and
sessions so unrelated writes and event persistence can progress. These steps still
acquire SQLite write locks; the operation is not one transaction covering all
workspace data.

Completed batches remain committed. A failure or interruption can leave the
workspace row present with some sessions, histories or other data already removed,
and runtime teardown may already have emitted `agent:deleted` and settled watches.
Retrying `workspace.delete` cleans up what remains and tolerates already removed
rows; it does not restore removed data. A database cleanup error propagates
without falling back to a workspace-wide history cascade, returning terminal
success, or emitting `workspace:deleted`. Cancellation is not an atomic stop:
already-started database work can finish, including a browser batch and its overlay
eviction or the final transaction. A caller interrupted before receiving a response
must recheck the workspace or retry rather than assume the row survived.

The **final workspace-row deletion and deleted-ID tombstone commit together**;
the tombstone prevents that workspace ID from being recycled. On the normal
immediate-delete path, `{ success: true }` follows that commit and publication of
`workspace:deleted`; it does not wait for asynchronous filesystem cleanup. The
daemon emits **one `agent:deleted` per swept session before** the terminal workspace
event (§6.5). Those earlier agent events alone do not mean the workspace deletion
finished. An authorized retry when the row is already gone is idempotent success
without a new terminal workspace event.

The existing grace window still delays the start of deletion: a response with
`scheduled: true` confirms scheduling, not database cleanup. `workspace.cancelDelete`
only cancels a still-pending timer; it cannot undo committed cleanup. Filesystem
ownership protections, guarded branch deletion and background directory removal
remain as described in the method table. The existing sequential bulk-delete UI is
best-effort: it can continue with another workspace after one request fails. A
failure neither rolls back prior successful deletions nor restores partial cleanup
of the failed workspace; that workspace can be retried independently. No bulk API
or request/response fields are added.

**Workspace status fields (new in intentd).** Three BE-owned fields appear on `Workspace`
objects returned by `workspace.*` — lightweight status metadata, **not** a notification store —
each with a dedicated change event (§6.5) that carries the new value:

- `activity` — **derived, read-only (green dot).** In-flight agent state, e.g.
  `"idle" | "agent_running"`. The BE computes it from agent state; clients never set or
  recompute it. It has no setter; it surfaces in `workspace.*` results and via
  `workspace:activity-changed` (§6.5).
- `attention` — **dismissible (blue dot).** A small flag raised by BE transitions, e.g.
  `"none" | "unread" | "review_required"`. Server-owned, so dismissing it from any client
  clears it for all clients. **The served `unread` value is DERIVED from per-agent seen
  markers** on the `workspace.list` / `workspace.get` / subscription emit path:
  `unread` = any **top-level (no parent, non-background, non-deleted, non-retired, not
  muted)** session whose newest user/assistant message is an assistant message the v4.5
  seen marker has not caught up with (`lastMessageId` set, `lastMessageRole ==
  "assistant"`, `metadata.lastSeenMessageId` absent or ≠ `lastMessageId` — the same
  equality-only comparison as the client-side per-agent derivation, §5.5
  `agent.markSeen`). A soft-retired session (`retiredAt` set, §5.5 `agent.restore`) never
  participates: the FE cannot land on a hidden agent to read it, so retiring the LAST
  unread session settles the stored flag exactly like the last seen-marker advance (one
  `workspace:attention-changed { none }`, `review_required` untouched) and
  `agent.restore` is silent (no stored-flag write, no event) — a restored session with
  an unseen assistant last message simply re-derives `unread` on the next read. A muted
  session (`notificationsMuted`, §5.5 `agent.update`) follows the same shape: muting the
  LAST unread session settles the stored flag with one `workspace:attention-changed
  { none }`, and unmuting is silent — the unseen tail re-derives `unread` on the next
  read. A stored
  `review_required` always wins over the derivation; the stored `unread` flag is no
  longer the read-path source of truth — the turn-end raise still writes it (back-compat
  + the transition emit), but a stale stored value can neither show nor hide the blue
  dot. Archived rows skip the derivation and keep the stored value (the turn-end raise
  skips archived workspaces, so no blue dot until unarchive — intentd#1075). Bounded
  cost over persisted session columns: list-shaped reads (`workspace.list`, the seq-0
  subscription snapshot) derive the whole list's unread set in ONE batched statement,
  single-row reads run one bounded EXISTS probe; a derivation failure keeps the stored
  value (degrade, never fail the read). Reading a conversation clears its share:
  `agent.markSeen` re-derives after each marker advance and, when the LAST unread
  session is read, clears the stored legacy flag and emits ONE
  `workspace:attention-changed { none }` (partial reads stay silent). The two
  workspace-level clears are **not** interchangeable (intentd#945):
  `workspace.dismissAttention` without `reasons` retires the stored flag whatever its value (a derived
  `unread` resurfaces on the next read while unseen messages remain), while
  `workspace.markSeen` marks every top-level conversation seen (see its row above) and
  leaves a persistent `review_required` in place (see the attention-flag write guard
  under the derived `displayStatus` block below). Both surface via
  `workspace:attention-changed` (§6.5). This is shared BE state rather than
  per-client local state. The reason-aware acknowledgement below is separate from
  these shared flags and conversation seen markers.
- `attentionReminder?` — **caller-relative, read-only reminder projection.** Available
  for bound wire callers on list/get, mutation responses and workspace subscription
  snapshots. Omitted when the complete current reason set is empty or the projection
  is unavailable; older daemons may omit it. Nonempty fully acknowledged sets remain
  present. Shape:
  `{ reasons: AttentionReminderReason[], dismissed: boolean, displayStatus: WorkspaceDisplayStatus | "waiting" }`.
  Each reason is `{ id: string, revision: string }`. Clients treat both strings as
  opaque and replay the snapshot observed when opening the workspace actions menu.
  The set contains current foreground, top-level review, discussion and structured
  question reminders; child, background, retired, muted and deferred requests do not
  contribute. Blockers and failures retain their operational status and are not
  dismissed by this acknowledgement.

  `workspace.dismissAttention { workspaceId, reasons }` acknowledges the intersection
  of the supplied pairs and the current pairs for the bound person. An empty array
  is a no-op. Malformed pairs, empty strings, strings over 512 bytes or more than
  1024 supplied pairs return -32602. Unknown pairs and stale revisions do not acknowledge a new reason,
  including one that arrives during the call. Receipts persist across reconnects
  and daemon restarts and are shared by that person's devices, independently of
  other people. Resolving one old reason does not resurface another acknowledged
  reason. A new question, discussion/review generation or another agent's reason
  does resurface it. Repeated reads, unchanged messages, PR polls and unrelated row
  updates do not change a reason revision. An explicit repeated review or discussion
  raise has a fresh durable generation. Legacy reasons have stable fallback revisions.

  `dismissed` is true only when the nonempty current reminder set is fully
  acknowledged. Its `displayStatus` preserves failed/blocked precedence. Fully
  acknowledged human reminders read `in_progress` while an agent actually runs,
  otherwise `waiting`. PR-only states retain their ordinary status. This projection
  does not change raw `Workspace.attention`, raw `Workspace.displayStatus`, question
  dismissal/answer markers, agent pauses, PRs, completion or activity timestamps.
  The `waiting` word here is a reminder presentation, independent of the existing
  external-condition `Workspace.waiting` flag below. Missing projection means the
  reason-aware UI action is unavailable, not that the reminder is acknowledged.

  New or revised reasons and changed receipts publish a receipt-free
  `workspace:updated { changes: { attentionReminder: true } }` invalidation (§6.5),
  including when raw `displayStatus` stays the same. Clients fetch their own fresh
  projection; they must not merge the boolean invalidation as a Workspace field.
  No principal receipt or reason identity is broadcast in this event's data;
  its envelope retains standard caller attribution.
- `workDone?` <a id="work-done"></a> — **stored, declared "work is done" flag.** The
  agent (or user) declares that the workspace's work is done, for workspaces that do not
  track it with spec tasks. It feeds only the `complete` rung of `displayStatus` (step 4.4
  below), and only while the workspace has no counted tasks (`taskStats.total == 0`):
  tasks, when used, drive that rung and the flag is ignored. It never outranks a PR stage,
  `pr_merged`, the attention rungs or a running agent, and it never hides `pr_merged`.
  Written by `workspace.update` `workDone?: boolean` (missing = untouched) and by the
  agent's status-message binding (`setStatusMessage` with the `done` option), which
  **always** writes it: `true` only when `done: true` is passed, else `false`, so each agent status
  update that does not say done clears it. A `workspace.update` that clears
  `statusMessage` (empty or whitespace) also clears `workDone`, unless the same call sets
  `workDone: true`. **Presence-detected**: emitted only as `workDone: true` and **omitted
  when `false`**, so clients treat an absent field as not declared done and older daemons
  interoperate. A change rides the `workspace:updated { changes }` delta and recomputes
  `displayStatus` (`workspace:displayStatus-changed`, §6.5).
- `waiting?` — **derived, read-only, orthogonal wait flag (v6.17).** `true` when the
  workspace has any of: an ACTIVE (`scheduled`/`running`) background hook (§5.40), an
  ACTIVE PR monitor (§5.42), an `active` script run monitor (§5.8a; within 15.2), or a
  **waiting agent subscription** — an undelivered child
  completion watch (`report_delivered` excluded, matching the settlement predicate) held
  by a **top-level foreground** agent, anchored in the parent's home workspace
  (§Completion-watch persistence) — i.e. the workspace is watching an external condition
  without needing a running agent turn. **Presence-detected**: emitted only as `waiting:
  true` and **omitted when `false`** (`skip_serializing_if`; never `false`/`null`), so
  clients treat an absent field as not waiting and older daemons interoperate fail-open.
  **Orthogonal to `displayStatus`** — a workspace can read `complete` or `pr_ready` and
  still be waiting; since v6.17 the three wait signals no longer feed the `displayStatus`
  derivation at all (see step 3 below). (Distinct from the wait signal, an ACTIVE PR
  monitor's persisted PR **state** does feed the derivation's PR rungs since
  [intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329) — see step 4
  below — so a monitor-watching workspace typically reads `pr_open`/`pr_ready` with
  `waiting: true` alongside.) Derived on the same `workspace.list` /
  `workspace.get` / subscription emit path as `displayStatus` (never persisted; the
  enrichment also seeds the transition baseline for `workspace:waiting-changed`, §6.5),
  short-circuiting on the first live signal, and each probe is best-effort — a store read
  failure fails open to `false`, so emission is never wedged and waiting is never
  fabricated. Transitions surface via `workspace:waiting-changed` (§6.5).
- `scriptsRunning?` — **derived, read-only, orthogonal script flag (within 15.2).** `true`
  when the workspace has at least one **command-mode** saved script (§5.8) with a run in
  flight — a run identity is open or the runtime status is `starting`, `running` or
  `restarting`; the same per-script predicate as `system.status`
  `idleUpdateCheck.runningScripts` (§5.7), scoped to this workspace. Service-mode scripts
  (dev servers and other long-running processes) never count. Read from the in-memory
  script registry (never persisted, no store read), so it is `false` after a daemon
  restart until a run starts. **Presence-detected**: emitted only as `scriptsRunning:
  true` and **omitted when `false`**, so clients treat an absent field as no running
  scripts and older daemons interoperate fail-open. **Orthogonal to `activity`,
  `displayStatus` and `waiting`** — it never promotes `displayStatus` to `in_progress` and
  never counts as agent activity; clients may combine it with `activity` for their own
  "running" grouping. Served on the same `workspace.list` / `workspace.get` /
  subscription emit path as `waiting` (the lite seq-0 snapshot included; the enrichment
  seeds the transition baseline). Transitions surface via
  `workspace:scriptsRunning-changed` (§6.5).
- `backgroundTasksRunning?` — **derived, read-only, orthogonal background-task flag (within
  15.2).** `true` when any agent of the workspace has a provider background task (§5.5b
  worker observation — e.g. a backgrounded shell command) still running: the agent's
  current generation is `supported`, its connection is `continuous`, and at least one row's
  `providerState` is `running` — the same predicate that keeps such an agent's provider
  alive past idle reaping. Read from the in-memory worker projections (never persisted, no
  store read), so it is `false` after a daemon restart, when the provider connection drops
  or the session is released, and for providers without §5.5b support. **Presence-detected**:
  emitted only as `backgroundTasksRunning: true` and **omitted when `false`**, so clients
  treat an absent field as no running background tasks and older daemons interoperate
  fail-open. **Orthogonal to `activity`, `displayStatus`, `waiting` and `scriptsRunning`**
  — a workspace roll-up only; it never changes agent, task or script status and never
  counts as agent activity; clients may combine it with `activity` for their own "running"
  grouping. Served on the same `workspace.list` / `workspace.get` / subscription emit path
  as `scriptsRunning` (the lite seq-0 snapshot included; the enrichment seeds the
  transition baseline). Transitions surface via
  `workspace:backgroundTasksRunning-changed` (§6.5).

**`status` wire form.** `Workspace.status` serializes as the PascalCase TS `WorkspaceStatus`
string enum — `"Active" | "Inactive" | "Archived" | "Retired" | "Deleted"` (src/shared/types.ts; `"Retired"` is additive, see [Retired workspaces](#retired-workspaces)) — both on
the wire and as the stored DB word (matching the `PullRequestStatus` precedent). Optional
`Workspace` fields (`statusMessage`, `statusImageAssetId`, `label`, `autoArchiveDisabled`, `plainFolder`, `parentWorkspaceId`, `baseRef`, `prUrl`, `prNumber`,
`prStatus`, `activePullRequest`, `pullRequests`, `pullRequestsTotal` (when `pullRequests`
was capped on `workspace.list` or `workspace.get`, see **List-row slimming** below), `contextLinks`, `archivedAt`, `retiredAt`,
`checkoutMode`, repository/worktree fields, …) are
**omitted when absent**
(`skip_serializing_if`) rather than emitted as `null`, so clients see only populated keys.

**`contextLinks` (new in intentd, migration `0110`).** Issue/PR context links supplied
at `workspace.create` — the initializer's context mentions — persisted on the workspace
row and returned on the **detail** `Workspace` payloads (the `workspace.create` result and
`workspace.get`) so a client opening the workspace can seed its layout from the linked
pages; `workspace.list` / lite `workspace.subscribe` seq-0 rows omit it (see **List-row
slimming** below). The param is `contextLinks?: ContextLink[]` where
`ContextLink = { kind: "issue" | "pr", url: string, owner: string, repo: string,
number: number }` (`kind` lowercase on the wire; an unknown `kind` — or a negative or
fractional `number`, which fails the unsigned-integer field type — rejects `-32602` at
parse time with a generic deserialization message). Post-parse validation (covered by
the pre-side-effect invariant above) rejects `-32602` on: more than
**20** entries, `url`/`owner`/`repo` empty (whitespace-only counts as empty), or
`number` zero — each of these post-parse errors names the offending entry
(`contextLinks[i].field`). Write-once at create: `workspace.update` does not accept the
field, and the daemon never mutates it after insert. An empty list (and every workspace
created without the param) persists as absent, so the wire shape **omits** the field
(never `null` / `[]`).

**PR-aware create (pr-kind `contextLinks`, new in intentd,
[intent-hq/intentd#1606](https://github.com/intent-hq/intentd/pull/1606)).** When the
`contextLinks` list carries a `kind: "pr"` entry, the workspace is PR-linked from birth
and the checkout lands on the PR's branches. With multiple pr-kind links the **first
wins** (deliberate tie-break: the FE puts the primary link first). Semantics, in order:

- **Cross-repo guard.** A pr-kind link whose `owner`/`repo` mismatch the workspace's
  known repository identity (caller-supplied or URL-derived; compared case-insensitively,
  blank fields never mismatch) is **ignored with a warn log** — deriving another
  repository's branch names onto this checkout would check out unrelated content or fail
  the create on an unresolvable `baseRef`. The link still persists in `contextLinks`;
  it just drives no PR-aware setup.
- **Linkage from the link itself.** `prNumber`/`prUrl` seed from the link's `number`/
  `url` — not from the forge lookup — so the linkage survives a degraded forge. Blank
  `repositoryOwner`/`repositoryName` are seeded from the link's `owner`/`repo` (also on
  the degraded path) so the persisted linkage stays functional for the background
  PR-refresh sweep (§5.7 `pr.refresh`).
- **Bounded forge lookup.** The create path fetches the PR via the configured
  source-control provider, wrapped in a timeout (`pr_refresh_fetch_timeout`, 60 s in
  production — the same bound as the PR-refresh sweep's per-entry fetch), so a hung forge
  connection degrades instead of stalling the interactive create. On success: an omitted
  (or empty) `branch` defaults to the PR's **head branch** and an omitted (or empty)
  `baseRef` to
  the PR's **base branch** — so ahead/behind and diffs reflect the merge target — and
  `prStatus` + the `activePullRequest` snapshot (+ `pullRequests`) fill from the lookup.
  **Explicit `branch`/`baseRef` params always win** over the PR-derived values.
- **Lookup failure.** Registry-only rows retain best-effort linkage. A real checkout
  requires a resolved head branch (from the lookup or an explicit caller prefill);
  otherwise creation fails instead of generating a branch at the base commit.
- **Canonical PR checkout.** For a derived head or an explicit branch matching the PR
  head, the daemon fetches `refs/pull/<number>/head` from the selected base-repository
  remote (default `origin`). This supports fork heads without fetching a fork remote.
  Fetch failure is fatal; there is no fallback to base commits. When the forge supplies
  a head SHA, a moved head is rejected with a refresh-and-retry error.
- **Local work is preserved.** The requested head branch name is retained. An existing
  local branch at a different commit causes an explicit error, including a fork head
  named `main` that conflicts with local `main`; local branches are never overwritten.
  Preparation and provisioning share the repository lock. Skipped isolation or supplied
  checkout paths are refused for PR starts. An explicit branch differing from a
  successfully resolved PR head retains the existing caller-override semantics.
- **`baseCommitSha` = merge-base boundary.** The checkout uses the PR head while
  `baseRef` remains the diff target. `baseCommitSha` records the merge-base boundary,
  falling back to the checked-out tip only when that boundary cannot be resolved.
  Non-PR and issue-only creates are unchanged.

**`statusImageAssetId` (new in intentd, migration `0062`).** An agent-authored workspace
status screenshot reference (intent-hq/monorepo#997). The value is a content-addressed
asset id minted by the `note.saveAsset` machinery (§5.2); clients render it with
`note.readAsset` / the `workspace-asset://` URL scheme. Agents set or clear it via the
MCP `workspace_api` binding `ws.workspace.setStatusImage({ data, mimeType, originalName? }
| null)` — the daemon stores the image bytes as an asset first, then points the workspace
row at the resulting id (`null` clears; the binding errors when called against the
virtual chief-of-staff **workspace** — the `WorkspaceId::is_chief()` guard, same as
`archive`/`unarchive` — regardless of which agent or specialist calls it). On the wire,
`workspace.update` accepts `statusImageAssetId: string | null` with the same three
clearable forms as the PR fields below: **missing** leaves the stored value untouched,
explicit **JSON `null`** clears it, and a **present string** sets it (a whitespace-only
or empty string folds to a clear, and the delta carries the `null` clear signal). The
`workspace:updated { changes }` delta (§6.5) preserves the distinction, and the field is
omitted from `Workspace` payloads until an agent sets one.

**`checkoutMode` (new in intentd).** `checkoutMode` (`"worktree" | "cow" | "direct"`,
lowercase on the wire) records how `workspace.create` provisioned this workspace's checkout
(§5.1): `"worktree"` a linked worktree, `"cow"` a standalone copy-on-write clone of the
repo cache (or, for a workspace created before protocol 17.0, of a local repository),
`"direct"` a standalone plain local
clone (the cache-hydration fallback when CoW is unsupported) or an `isNewRepo`
initialization working in the repository folder itself. It is omitted for rows
without a daemon-provisioned checkout (skip-isolation, remote, caller-supplied
`worktreePath`, non-git repository paths, plain-folder workspaces, pre-existing rows). `"cow"` and `"direct"` are
both **standalone** repositories: `workspace.delete` skips the worktree-registration
prune and the source-repo branch-delete guard for both, and both are sandbox-eligible
(§5.5).

**`browserClientId` — the per-workspace primary-client pin (REV-2, v9.9; renamed RPC surface in v18.2;
[intent-hq/intentd#1760](https://github.com/intent-hq/intentd/pull/1760)).** The logical
`clientId` (§5.17) that agent-initiated `browser.exec` and desktop-control requests for this workspace are routed
to, written by `workspace.setPrimaryClient` (legacy alias `workspace.setBrowserClient`) or the agent MCP binding
`ws.workspace.setPrimaryClient(clientId)` and cleared by passing `clientId: null`.
**Omitted** (never `null`) from `Workspace` payloads (`workspace.list` / `workspace.get` / the
`workspace` subscription snapshot, §6.9) while the workspace is unpinned — the driving client
is then resolved live (§5.9: the client of an active desktop-control session, else the host
of the workspace's oldest claimed tab, else the connected client that most recently focused it,
else the first-connected eligible client). The pin is a persisted row column written by
`workspace.setPrimaryClient` / `workspace.setBrowserClient`: a general `workspace.update` never touches it, and the
`workspace:updated { changes }` delta the setter emits carries `browserClientId` as the
committed string or an explicit `null` for a clear (§6.5). The pin is **daemon-local**: although the
transfer export carries the column, `workspace.import.commit` nulls it — a `clientId` names a client of the source
daemon (the `client` table never transfers), so an imported workspace starts unpinned too.
Reading the pin **together with** the live resolution is `workspace.getPrimaryClient` (legacy alias
`workspace.getBrowserClient`) or the agent MCP binding `ws.workspace.getPrimaryClient()`; the
candidates a picker offers are `client.list` (§5.17), and agents discover connected devices with
host identity and desktop capability via `ws.browser.clients()`. The virtual Chief workspace cannot be
pinned (-32602) and never carries the field.

**Prepared native-preview exception (§5.9).** The pin remains binding for new
navigation requests, but addressing an existing native iOS tab always uses its physical
host. Native claimed tabs are excluded from desktop driving-client inference and from
pin-triggered re-homing. Setting a pin to a navigation-only native client does not move
desktop tabs there. `workspace.getBrowserClient` describes the automation route; it does
not by itself establish native navigation availability or page-control support.

**Routed client (`target`) — additive, presence-detected.** `workspace.getBrowserClient` /
`workspace.setBrowserClient` add `browserClient.target: { clientId, via }` when an **unpinned**
workspace is routed to a specific client: `via: "desktop"` for the client of an active
desktop-control session, `via: "tabs"` for the host of the oldest claimed tab, `via: "focus"`
for the connected client that most recently focused the workspace (§5.9 rule 5; only while that
client is connected). The focus route follows `presence.update` and has no change event, so a
stored `target` can lag behind it; re-read for the current value. These are the `"desktop"` / `"tabs"` / `"focus"` rule labels
`ws.browser.clients()` reports as `workspace.source` (§6.8).
`target` is omitted when pinned (`clientId` already names the target), when the
first-connected-eligible fallback applies, and always for the virtual Chief workspace.
`source: "default"` with `target` and `resolved: null` reads "routed to a client that has no
eligible live connection" (offline, or connected without `capabilities.browserExec` or
browser-hosting authority), distinct from "no eligible client".
`via` is an open string: `target.clientId` is authoritative whatever `via` says, so a client that
does not recognise a `via` value still treats `target` as the routed client.
A set never carries `target`; a clear reports the recomputed unpinned route, `target` included.
`target` changes without a `workspace:updated`: re-read on `desktop:session-changed`,
`browser:tab-opened` / `browser:tab-updated` / `browser:tab-closed`, and `client:connected` /
`client:disconnected`. Older daemons omit the field.

**Client host identity on `browserClient` — additive, presence-detected.** `resolved`, top-level
`browserClient` (when `source: "workspace"`), and `target` each carry optional `name`, `hostname`,
`prettyHostname`, and `deviceKind` fields mirroring `client.hello` (§5.17), omitted when absent
(never `null`). Live clients take their metadata from the connected registry (backfilling missing
host fields from the persisted `client` row on cluster replicas); offline pinned or routed clients
read their last persisted `client` row so callers can display the friendly machine name
(`prettyHostname ?? hostname ?? name`) even when the client is disconnected. Older daemons omit
these fields.

**Desktop-consent addition:** [desktop control](./desktop.md#unassigned-workspace-consent-claims-the-primary)
uses the same `browserClientId` column, setter authorization boundaries and committed
workspace delta. First authenticated same-owner Allow atomically claims it only
when there is no saved pin, active desktop or agent-owned browser host; the
first-connected browser fallback alone does not count as assigned. Explicit setter
and agent-tab ownership changes serialize against the claim and invalidate stale
candidate requests. A saved/offline pin is never replaced by candidate consent.
The sidebar always offers Set primary client; its machine label appears only for
active desktop control or agent-owned tabs (including hidden tabs), not an idle pin
or user-only tabs. See the desktop contract for exact targeting, consent races and
activity-label rules. This is a prepared addition, not shipped behavior at the pins.

**`lastContentActivity` (optional, read-only).** `Workspace.lastContentActivity` is
the latest **recorded content activity**: the maximum valid timestamp from
user/assistant message `timestamp` (stored `created_at`) and note `updatedAt` values, compared as instants
(including timezone offsets and fractional seconds). System/tool messages,
workspace/session metadata edits, PR refreshes, and token-usage scans do not advance
it. Notes include agent-authored and automatically created notes; this is not a
claim that a human edited the workspace. It is absent, never `null`, when no valid
content timestamp is known, on older daemons, and on the virtual Assistant workspace.

The daemon materializes this field transactionally when content is written and
reads the stored column on list/get and the lite subscription snapshot: no transcript
hydration or history scan on these hot reads. It is a high-water mark; deleting or
replacing content does not move it backwards. Schema upgrade seeds it from retained
messages/notes only, excluding the possibly polluted workspace `updatedAt`, stored
`lastActivity`, and session `updatedAt`. It does **not** reconstruct historical
metadata edits or deleted pre-upgrade content, and does not repair those older
columns. Archive transfers preserve the recorded mark; imported retained content
can advance it. Ordinary `workspace.update` cannot set it.

Clients may use it for a **conversation/note activity** label or sort. They must not
present it as the exact last workspace edit. If absent, use `createdAt` with a
**Created** label or show content activity as unavailable. An explicitly separate
**Workspace metadata activity** fallback may use legacy `lastActivity`, but must
explain that it includes automated maintenance and is not evidence of recent work;
it must not stand in for content activity in filters or recency claims. Absence
alone does not distinguish older daemons from an upgraded workspace without content.
Existing content events can prompt a fresh list/get; no new push cadence is added.

**`lastActivity` (BE-derived, always populated).** `Workspace.lastActivity` is the
authoritative "most recent thing that happened in this workspace" timestamp. The daemon
derives it on every path that returns a `Workspace` on the wire (`workspace.list` /
`workspace.get` / `workspace.create` / `workspace.update` / `workspace.archive` /
`workspace.unarchive`) as the **max** of the persisted `lastActivity`, `updatedAt`,
`createdAt`, every note's `updatedAt`, and every agent session's `updatedAt` (FE
`deriveWorkspaceLastActivity` parity). It is always present on the wire —
clients never need to recompute it from notes/agents.

**Push cadence — turn boundaries only
([intent-hq/intentd#1489](https://github.com/intent-hq/intentd/pull/1489)).** Between
reads, the daemon pushes changes via a **debounced** `workspace:updated` event whose
`changes` delta carries only `lastActivity` (§6.5): rapid triggers for the same
workspace coalesce into at most one event per 3-second window (the timer resets on each
trigger, carrying the latest derived value), the recomputed value is compared against
the stored one and an unchanged value emits nothing, and the derived value is also
persisted through a **scoped, monotonic** column write (only the `lastActivity` column
moves, and a late out-of-order timer can never walk it back) so the cheap non-deriving
read paths — `list_workspaces_lite` and the `workspace.subscribe` seq-0 snapshot —
serve a fresh value after a daemon restart. The debounce is scheduled **only at turn
boundaries**, so workspace ordering does not churn on every mid-turn mutation: (a) an
agent **turn end** — a status persist transitioning the session OUT of an active state
(to idle, error, or a terminal state); turn-start and mid-turn status flips do not
schedule; (b) a **user-origin message send** — the FE `agent.sendMessage` direct send,
a user-origin queue-drain delivery, a user-role `agent.appendMessage`, and the
user-origin `agent.sendQueuedMessageNow` store-only force-send (the manager-backed
send-now routes through the direct-send gate); and (c) an
**attention raise** (`ws.agent.reportBlocker` / `ws.agent.requestDiscussion`, §5.5).
Agent-origin appends, agent-to-agent sends, queued-wake deliveries, system-injected
turns, `agent.setModel` / `agent.update` / `agent.reportToParent` mutations, and
token-usage recomputes deliberately do NOT schedule — mid-turn activity surfaces at the
turn's end. The event is a **change signal**, not the authority: the inline derivation
above still runs fresh on every `Workspace`-returning read, so a `workspace.get`
mid-turn serves an up-to-date `lastActivity` even though no event has fired yet.
Behavior only — the derivation formula, the delta shape, and the debounce window are
unchanged; no version bump.

**PR-field ownership (`prUrl`, `prNumber`, `prStatus`, `activePullRequest`, `pullRequests`).**
These five fields are BE-owned: the daemon writes them from PR discovery / refresh
(§5.9, §6.5 `pr:*` events) and clients read them off the returned `Workspace`. All five
are `Option`s that serialize with `skip_serializing_if` (absent, not `null`). The
persisted `pullRequests: PullRequestInfo[]` (new in intentd, migration `0035`) sits
alongside `activePullRequest` and carries the reconciliation candidates the FE matches
`activePullRequest` against.

**`PullRequestInfo.isInMergeQueue?: boolean`** (additive, presence-detected — within 10.7;
[intent-hq/intent#5654](https://github.com/intent-hq/intent/issues/5654)): the PR sits in the
host's merge queue (GitHub GraphQL `isInMergeQueue`). The key is present as `true` exactly
when a **signal-bearing** read — the on-demand fold (§5.27), which rides every read served
through the shared PR cache by `github.pulls.get` or `ws.pr.snapshot`, cache hit or miss (a
hit projects only this field, onto a same-head copy, §5.27), not only a read that reached the
forge — reported the PR queued, and **omitted** (never `null` / `false`)
otherwise; a reported `false` and an unreported state both land as absent, matching the
presence-only `MergeRequirements.isInMergeQueue` (§5.42). The field exists because a
merge-queued PR reads `mergeableState: "clean"` on GitHub's REST API (REST never reports
`"queued"`), so the REST-only refresh paths — the branch sweep, the git-root sweep,
`pr.refresh`, the stale-pool heal — cannot observe the queue. **Preservation rule:** such a
REST-only refresh inherits a persisted `isInMergeQueue: true` onto its snapshot while the PR
stays **open, non-draft and on the same known `headSha`**; it lapses when the PR leaves open
(merged / closed / draft), when `headSha` changes (a new push after a queue ejection) or is
unknown on either side, and whenever a signal-bearing read lands (the fold writes what it
observed — a fold that sees the PR no longer queued clears the key). The persisted
`activePullRequest` and the same-numbered `pullRequests` entry always carry one coherent copy,
and the field stays on list rows (like `mergeable` / `mergeableState`) since the step-4
`pr_queued` derivation below keys on it. Rows persisted before the field existed read absent.

**Merged `pullRequests` on the list emit paths (new in intentd;
[intent-hq/intentd#1330](https://github.com/intent-hq/intentd/pull/1330)).** On
`workspace.list` and the lite `workspace.subscribe` seq-0 snapshot (§6.9) — the two list
surfaces — the emitted `pullRequests` is a **merged pool**, not a bare read of the stored
column: the daemon folds in the PRs persisted on the workspace's registered git roots
(`workspace_git_root.pull_requests`, the sweep's per-root discovery — §5.6) and the PRs
known to the workspace's PR monitors (entries synthesized as `PullRequestInfo` from
`pr_monitor` snapshots, §5.42; `active` and `completed` monitors count, `cancelled` are
excluded — the same visibility rule as `prMonitor.list`; a snapshotless monitor synthesizes
URL/title from its repo identity, and a completed monitor without a snapshot verdict maps
to `closed`, never `merged`). **Dedup is by PR `url`, first-wins by source precedence**
(workspace stored list > git-root > monitor-derived) — one entry per URL: identity and all
other fields come from the higher-priority source (a URL already carried by the workspace's
stored list keeps that entry's identity even when a git-root or monitor entry for the same
PR is fresher). The **lifecycle** of a duplicate follows its source:

- A **git-root** duplicate takes the same **same-url canonicalization** the `displayStatus`
  derivation folds git-root PRs with (§5.1 "Git-root PR fold"; behavior only, within 10.1):
  among every copy of the URL — the linked `activePullRequest`, the stored `pullRequests`
  entry and each git-root record — the copy with the highest (lifecycle rank, `updatedAt`)
  is selected — the maximum of the **same-url tie key** (lifecycle rank: `Open`/`Draft` <
  `Closed` < `Merged`; `updatedAt`; readiness rank, with *draft* meaning `status: draft` or
  `isDraft: true`: non-draft merge-queued (`isInMergeQueue: true`, or a host-reported
  `mergeableState: queued`) 5 > non-draft `mergeable: true` and
  `mergeableState: clean` 4 > any remaining `mergeable: true` 3 > `mergeable` unknown 2 >
  `mergeable: false` 1, mirroring step 4; non-draft over draft; `isInMergeQueue`;
  `mergeableState`; `mergeable`;
  `isDraft`; `status` — the trailing raw fields ordered unknown < set, `false` < `true`,
  strings lexicographic, and `open` over `draft`, the only equal-rank statuses), compared
  lexicographically in that order, which is total over every lifecycle field; `Merged` is
  irreversible — and its `status`, `updatedAt`,
  `isDraft`, `mergeable`, `mergeableState`
  and `isInMergeQueue` are written together, as one coherent snapshot, onto **both** the
  emitted `pullRequests` entry **and** the emitted `activePullRequest` when it carries the
  URL. The served PR fields therefore never disagree with `displayStatus` on a PR's
  lifecycle: a merged root copy lifts a stale `open` linked copy beside `pr_merged` (never
  `activePullRequest: open` next to `displayStatus: pr_merged`), a newer clean `open` root
  copy lifts an older `draft` pooled copy beside `pr_ready` (never `draft` next to
  `pr_ready`), and the result is independent of git-root order.
- A **monitor-derived** duplicate upgrades only when its `status` sits **strictly higher**
  on the lifecycle ladder, moving `status` + `updatedAt` + `isDraft` in place, so a stale
  stored/git-root entry never shadows a monitor that already saw the PR merge
  (monorepo#3127). Status only ever moves up the ladder: `Merged` wins over everything
  (including a stale `Closed`), while `Closed` — the snapshotless completed-monitor fallback
  among others — never downgrades a `Merged` verdict, and reopened-after-close is left to the
  sweep re-fetch. `isDraft` moves with `status` so an upgraded entry never reads
  merged/closed while still claiming draft; a monitor entry carries no `mergeableState`, so
  it never takes the equal-rank tie-break. A monitor entry's `updatedAt` is the PR's own
  forge `updatedAt` as of the monitor's last successful poll (persisted in the snapshot;
  behavior only, no wire change), so same-state recency ordering compares PR activity on
  every source; a snapshot persisted before the daemon recorded it, or a snapshotless
  monitor, falls back to the monitor row's `updatedAt`. `createdAt` is always the monitor
  row's.

Entries can therefore be
**cross-repo** (a submodule root's or a monitored PR's repository rather than the workspace
repository): the entry's `url` is authoritative for which repo it belongs to. The merge is
computed on emit from already-persisted rows — plain column reads plus an in-memory merge,
**no forge calls on the read path** — and exists so list/sidebar clients see submodule and
monitored PRs without opening the workspace. A row with nothing to merge keeps its stored
serialization untouched (an absent stored `pullRequests` stays omitted); a row that merges
always serializes a plain array. The merge runs **after** the `displayStatus`
enrichment, but the derivation below sees the same external inputs on its own terms: the
git-root PRs feed its PR rungs directly (as a same-rung input to the stored list — §5.1
step 4, the git-root fold, which also canonicalizes the row's own `activePullRequest` /
`pullRequests` copies in place on every surface that derives `displayStatus`, `workspace.get`
included) and the monitored PRs feed them through the monitor signals
(intentd#1329), so the emitted `pullRequests` array and `displayStatus` agree on what the
workspace's PRs are. Both `workspace.get` and the list emit paths (`workspace.list`, the
workspace channel's seq-0 rows and deltas) carry that **same merged pool** (workspace +
git-root + monitor entries, same source priority / URL dedup / lifecycle rules) capped at
**5** entries, prioritizing draft/open PRs before merged/closed PRs (`WORKSPACE_LIST_PR_CAP`),
with `pullRequestsTotal` present when truncated. `workspace.get` retains the per-PR detail
fields (`headSha`, `author`) on `activePullRequest` and on the surviving `pullRequests[]`
entries; `workspace.listPullRequests` is the paged recovery surface for the full merged pool
(see **List-row slimming** and [Paged pull requests](#paged-pull-requests-workspacelistpullrequests)
below). Everything else is
unchanged: the stored `workspace.pull_requests` column keeps its workspace-repo semantics
(PR discovery/refresh writes it as before, and the explicit-null clear below still targets
only the stored value), the write-path responses carry the unmerged workspace-level list
(no git-root or monitor entries are appended there — only the same-url canonicalization of
the workspace's own copies applies), and the `pr:*` event payloads (§6.5) are untouched.

**Explicit-null clear on `workspace.update` PR fields.** On `workspace.update`, the same
five clearable PR fields (`prUrl`, `prNumber`, `prStatus`, `activePullRequest`,
`pullRequests`) accept three wire forms: **missing** the key leaves the stored value
untouched, an explicit **JSON `null`** clears the stored value, and a **present value**
sets it. The applied `WorkspaceUpdate` delta emitted as
`workspace:updated { changes }` (§6.5) preserves this distinction — omitted keys were
untouched, `null` keys were explicit clears, present keys were sets.

**`baseRef` canonicalisation.** On `workspace.create` and `workspace.update`, an incoming
`baseRef` has any known remote prefix (`origin/`, `upstream/`, `fork/`) stripped before
persistence, so `origin/main` and `main` collapse to the same canonical `main`. The
returned `Workspace.baseRef` and the persisted DB value are always the canonical form;
values without a known prefix are stored verbatim. `git.*` methods that need the
fully-qualified remote-tracking name reconstruct it as `origin/<baseRef>` locally.

**Card aggregates (`taskStats` / `agentSummary` / `diffSummary`).** `workspace.list` and
`workspace.get` enrich each `Workspace` with the nested rollup objects the iOS coverflow cards
read, computed fresh from live state on the emit path (never persisted). They are decoded as
optional by iOS and each is **omitted when not computable** (`skip_serializing_if`) rather than
emitted as `null`, so absent simply yields a sparser card. Since intentd#743 only `taskStats`
and `agentSummary` are actually attached on these read paths — `diffSummary` is **always
omitted** (see its bullet below):

- `taskStats: { total, completed, inProgress }` — ports the canonical `computeTaskStats`
  (`task-stats.ts`) over the spec-linked direct-child task notes: `cancelled` is excluded from
  `total`, `complete` counts as `completed`, and `in_progress` + `review_required` count as
  `inProgress`. The renderer-only per-task `tasks` array is omitted.
- `agentSummary: { count, agents: WorkspaceAgentInfo[], agentIds: string[] }` where
  `WorkspaceAgentInfo = { id, name, status, specialist?, lastActivity?, isStreaming, isResponding, parentAgentId?, isBackground? }`.
  Soft-deleted sessions (`status: "deleted"`) and soft-retired sessions (`retiredAt` set,
  §5.5 `agent.restore`) are **excluded** from `count` / `agents` / `agentIds`. The retired
  exclusion matches the default `agent.list` read (its SQL filter is `retired_at IS NULL`
  only), which itself still serves `deleted` rows — so the summary is a strict subset of
  that read, not the same row set; `agent.restore` brings a retired row back.
  **Bounded summary (`WORKSPACE_AGENT_SUMMARY_CAP = 50`):** `count` always carries the true
  total of live (non-deleted, non-retired) sessions, while `agents` and `agentIds` carry at
  most **50** entries. Workspaces with 50 or fewer live sessions are returned in full and
  untouched. When more than 50 live sessions exist, entries are selected by priority: (1)
  active/in-flight/error/attention-bearing sessions (`pending`, `active`, `Processing`,
  `Waiting`, `error`, or with a pending attention request), top-level non-background first,
  then `updatedAt` descending; (2) the `parentAgentId` ancestor chain up to the root for any
  tier-1 session so delegation trees remain intact; (3) remaining top-level non-background
  sessions, coordinator (`specialist: "spec-writer"`) first, then `updatedAt` descending; (4)
  remaining live sessions by `updatedAt` descending (tie-broken by `id` ascending). Callers
  that need the full session list read `agent.list` (paged, §5.5).
  This matches the **live iOS `WorkspaceStore.parseWorkspace` consumer** (the richer
  `{ count, agents }` form); `agentIds` is additionally emitted alongside it for forward-compat with
  the slim TS `WorkspaceAgentIdSummary { agentIds }` (a future desktop-on-intentd reads
  `agentSummary?.agentIds ?? []`) and lists the same agents (same order) used to build `agents`.
  `status` carries the same wire strings as `agent.list`; `isStreaming`/`isResponding` are always
  `false` (the headless backend has no live stream state — `status` carries liveness, matching the
  `AgentLite` decision); `lastActivity` is the session `updatedAt`; `parentAgentId` (v2.9, additive)
  is the delegating/spawning agent's id — the same session value surfaced as
  `metadata.createdByAgentId` on `agent.get`/`agent.list` loads (§5.5) — **omitted** for root
  agents, so clients can rebuild the delegation tree from the summary alone; `isBackground`
  (additive, presence-detected — [intent-hq/intentd#1700](https://github.com/intent-hq/intentd/pull/1700),
  [intent-hq/intent#3789](https://github.com/intent-hq/intent/issues/3789)) is the session's
  persisted background flag — the same value surfaced as `metadata.isBackground` on
  `agent.get`/`agent.list` loads (§5.5) — **omitted** when `false` (never `false` on the wire), so
  clients can gate background agents from the summary alone without waiting for the full
  session hydration. Since
  [intent-hq/intentd#1359](https://github.com/intent-hq/intentd/pull/1359)
  ([monorepo#3041](https://github.com/intent-hq/monorepo/issues/3041)), **archived**
  `workspace.list` rows omit `agentSummary` entirely — the archived tail dominated the
  serialized list payload while no list consumer reads agent info off archived rows (the HUD
  filters archived before reading it; iOS decodes it optionally). Active list rows and
  `workspace.get` — archived included — keep serving it. The slimming runs as a final pass
  over the merged list after enrichment, so a row degraded by an enrichment failure is
  slimmed the same way (see **List-row slimming** below for the full set of list-only
  omissions).
- `diffSummary: { schemaVersion, updatedAt, totalFiles, totalAdditions, totalDeletions, files }` —
  **never emitted since intentd#743**: the per-workspace head-diff rollup is omitted on the
  `workspace.list` / `workspace.get` / workspace-subscription emit paths (recomputing it for every
  workspace on every enrichment pass pinned the blocking pool on large workspace sets). The field
  stays on the wire shape as optional for decoder compatibility; clients that need diff data fetch
  it on demand (path-scoped `git.diffs` / `git.numstat`, §5.6) instead of reading it off a hydrated
  workspace payload.

**List-row slimming (`workspace.list` / lite `workspace.subscribe` seq-0; extends
[monorepo#3041](https://github.com/intent-hq/monorepo/issues/3041)).** Both list surfaces
serve each `Workspace` through one final `Workspace::slim_for_list` pass — after the
aggregate enrichment and the merged-`pullRequests` fold above, so degraded rows and
externally merged PR entries are slimmed alike — that drops the **detail-only** fields.
Every stripped optional field is simply **absent** on list rows (never `null`; the v4.2
`diskUsage` precedent), so this is not a wire-shape change; the one non-optional case is
`diffSummary.files`, which is always serialized and is emptied to `[]` whenever a list row
carries a `diffSummary` at all (the aggregate enrichment leaves `diffSummary` absent on the
normal list paths, so today the whole object is absent). `workspace.get` keeps the detail-only
fields (`setupScript`, `contextLinks`, per-PR `headSha`/`author`, and `agentSummary` on
archived rows), but applies the same payload bounds on unbounded per-agent/per-PR collections:
it omits `tokenUsage` (served solely by `workspace.getTokenUsage` + `workspace:tokenUsage-changed`),
caps `agentSummary.agents` / `agentIds` at **50** (`WORKSPACE_AGENT_SUMMARY_CAP`, keeping true
`count`), and caps `pullRequests` at **5** (`WORKSPACE_LIST_PR_CAP`, setting `pullRequestsTotal`
when truncated; full pool on `workspace.listPullRequests`). The list-only and shared omissions are:

| Omitted or capped | Full read | Rationale |
| --- | --- | --- |
| `tokenUsage` (omitted on `workspace.list`, `workspace.get`, and workspace mutation responses) | `workspace.getTokenUsage` + `workspace:tokenUsage-changed` (§5.23) | Per-agent usage maps grow linearly with agent count and dominated large `workspace.get` frames; all usage readers already use `workspace.getTokenUsage` |
| `agentSummary` on **archived** list rows only (active list rows and `workspace.get` serve it capped at 50 entries with true `count`) | `agent.list` (§5.5) | No HUD/coverflow agent card renders for an archived workspace; capping `agents`/`agentIds` at 50 keeps active rows and `workspace.get` bounded while preserving live agents, their ancestors, and recent top-level agents |
| `setupScript` (list rows only) | `workspace.get`, `workspace.getSetupScript` (§5.25) | Unbounded script body read only by the open workspace's chat/setup surfaces |
| `contextLinks` (list rows only) | `workspace.get` | Consumed once, when a client opens the workspace and seeds its layout from the linked pages |
| `diskUsage` (absent), `diffSummary.files` (`[]` when a `diffSummary` is present) | `workspace.diskUsage`, path-scoped `git.diffs` / `git.numstat` (§5.6) | Never populated on the list or get paths anyway; cleared so the guarantee holds by construction (`diffSummary` totals stay) |
| `activePullRequest` / `pullRequests[]` entry fields `headSha`, `author` (list rows only; kept on `workspace.get` and `workspace.listPullRequests`) | `workspace.get`, `workspace.listPullRequests` | Hover-tooltip data; list contexts (sidebar PR dropdown, card status, delete warning) need `number` / `url` / `title` / `status` / `isDraft` and the timestamps used for ordering, which stay. `mergeable` / `mergeableState` also stay on list entries: the client derives the PR lifecycle display status from them off list rows |
| `pullRequests[]` entries beyond the **5** highest-priority candidates (`WORKSPACE_LIST_PR_CAP`, capped on both `workspace.list` and `workspace.get`) | `workspace.listPullRequests` (paged full **merged** pool — the workspace's own entries plus the git-root and PR-monitor entries, same source priority / URL dedup / lifecycle rules, unslimmed detail entries) | The pool's length is unbounded in production, and both list and get payloads must stay bounded. Survivors are ordered by lifecycle: draft, open (including queued/conflicted), merged, then closed. Within each lifecycle state, the entry matching `activePullRequest` (by exact repository-qualified `url` — `id` / `number` collide across the repositories the merged pool spans; an entry without a URL never stands in for an active PR that has one, and `number` decides only between an active PR and an entry that both lack a URL) leads, followed by `updatedAt` descending and `number` descending on ties. A terminal active PR cannot displace unfinished PRs in the capped pool; it remains available separately as `activePullRequest`. A pool of 5 or fewer is left as stored (no reorder). `activePullRequest` itself is never removed (list rows slim it; `workspace.get` keeps `headSha`/`author`) |

**`pullRequestsTotal?: number`** is present on a `workspace.list`, lite `workspace.subscribe`
seq-0, or `workspace.get` row only when the cap above truncated `pullRequests`, carrying the
pre-cap (post-merge) pool length (so a client can render "+N more" and fetch the full pool via
`workspace.listPullRequests`, which serves the same merged pool paged and unslimmed — every
entry the cap dropped is recoverable there, whichever source it came from); absent (never
`null`) when the pool fit. Derived-field ladder: computed on the emit path from the row already
in hand (the length of the pool being truncated — no extra read), never persisted; the
`workspace.get` / `workspace.listPullRequests` merge is two scoped store reads (git roots,
non-cancelled monitors — the same narrow projection as the list's bulk read), no forge calls.

Fixed-size scalars stay on list rows even when only detail surfaces read them
(`baseCommitSha`, `path` / `repositoryPath` / `worktreePath`): a 40-hex SHA buys nothing per
row, and FE stores hydrate the open workspace from list rows. Clients that hydrate a
workspace from `workspace.get` and later receive a `workspace.list` refresh must preserve the
detail-only fields across the merge rather than overwrite them with the (absent) list values.

The contract is enforced in intentd by two goldens on a worst-case-realistic active row
(ten-agent `agentSummary`, an eight-entry stored PR pool capped to five on the row, every
small optional scalar present):
a per-row byte budget (`WORKSPACE_LIST_ROW_BUDGET_BYTES` in `intent-core`, with the
fleet arithmetic in its doc comment) whose failure message attributes bytes per field, and
a top-level / per-PR key allowlist (`WORKSPACE_LIST_ROW_KEYS` / `WORKSPACE_LIST_PR_KEYS`).
Adding a field to list rows means adding it to the allowlist, stating which rung of the
derived-field ladder it sits on, and updating this table.

**Workspace disk usage (`workspace.diskUsage`, on-demand since v4.2).** The **cached**
whole-workspace disk footprint —
`diskUsage: { bytes, fileCount, computedAt, breakdown: [{ name, bytes, fileCount }] }` —
is served exclusively by the dedicated `workspace.diskUsage` method (the §5.1 table above);
since v4.2 the `workspace.list` / `workspace.get` read paths (and the workspace-subscription
emit path) **never populate** `Workspace.diskUsage` (monorepo#1396 — recomputing/serving it
on every hot list pass was needless enrichment weight; the field stays on the row shape as
optional for decoder compatibility, it is simply never present). The method returns
`{ diskUsage?, refreshing }`: `diskUsage` is **omitted when no computed value exists yet**
(absent, never `null`; the value is never persisted — in-memory cache only), and
`refreshing: true` reports an in-flight background walk (first-ever poll, or a stale entry
being revalidated) so clients know to poll again shortly. Only rows with a daemon-managed
directory qualify: remote / skip-isolation rows and the virtual Chief workspace — plus any
row whose directory was never provisioned on disk — answer `{ refreshing: false }` with the
field omitted, without touching the cache (a walk against a missing directory would fail
and report `refreshing` forever-true). An unknown `workspaceId` is `-32602` (NotFound).
Payload and cache semantics:

- **Scope — the whole per-workspace folder.** The walk covers
  `<workspaces_root>/<workspaceId>` in its entirety: the repo checkout **plus** tool
  outputs, agent sandboxes, and any other content of the workspace directory — not just
  the checkout.
- **Physical (allocated) usage, not apparent size.** `bytes` sums allocated blocks
  (`st_blocks * 512`), so sparse regions don't count. Hard-linked files are deduped by
  `(st_dev, st_ino)` within a walk — a multi-linked inode counts once, toward whichever
  breakdown bucket encounters it first. Symlinks are never followed (only the link's own
  allocation counts) and directory-inode allocation is excluded. **CoW caveat
  (best-effort):** clone-shared extents (APFS `clonefile`, btrfs/XFS reflink) are counted
  at **full** allocated size in every workspace that references them — excluding them
  would need a per-file extent enumeration that blows the walk budget — so for
  CoW-provisioned workspaces the value is a documented **upper bound**, not exact
  exclusive usage.
- `fileCount` counts the regular files that contributed bytes (hard-link duplicates
  once); `computedAt` is the RFC-3339 wall-clock time the walk completed — clients can
  render staleness from it.
- `breakdown` carries one `{ name, bytes, fileCount }` entry per **top-level directory**
  of the workspace folder, sorted by `bytes` descending (name ascending on ties), plus a
  synthetic `"other"` bucket aggregating loose top-level files when non-empty.
- **~60s cache / stale-while-revalidate / single-flight / serialized walks.** The walk
  never runs on the request path. Each workspace's value has a ~60-second TTL: a fresh
  entry is served as-is with `refreshing: false`; an expired entry is served
  **immediately** with `refreshing: true` while a single background walk refreshes it for
  the next poll (stale-while-revalidate); refreshes are single-flight per workspace, so
  concurrent `workspace.diskUsage` polls coalesce into one walk — and walks across
  **different** workspaces are additionally globally serialized (max 1 concurrent walk,
  intentd#881: usage is stale-while-revalidate and first paint omits it, so concurrent
  full-tree walks only create disk contention). The first-ever poll finds no entry — the
  field is **omitted**, `refreshing: true` is reported, and the computed value backfills
  for the next poll. A failed walk keeps the last-good value (retried on the next poll).

**Workspace local changes (`workspace.localChanges`, on-demand since v9.7).** The local git
work that archiving or deleting a workspace would lose or orphan — unpushed commits and
uncommitted changes — across the primary worktree and every registered secondary git root,
computed on demand in one round-trip so the single-workspace archive/delete warning can list
it (the FE only renders; bulk flows never call it). The result is
`{ roots: [...], hasUnpushedCommits, hasUncommittedChanges }`: the two booleans are ORs over
the rows (`unpushedCount > 0` / `uncommittedCount > 0` on any row). Nothing is cached or
persisted — every call reads the repositories fresh on the blocking pool. An unknown
`workspaceId` is `-32602` (NotFound, as `workspace.diskUsage`); a per-root failure never
fails the call. Row shape and evaluation rules:

- **Row shape.** Each `roots[]` entry is
  `{ kind, gitRootId?, path, branch?, hasRemoteRefs, unpushedCount, uncommittedCount, error? }`
  — `kind` is `"primary"` or `"secondary"`; `gitRootId` is present on secondary rows only
  (the `gitRoot.list` id); `path` is the absolute repository path; `branch` is the
  checked-out branch, **omitted** (absent, never `null`) on a detached or unborn `HEAD`;
  `hasRemoteRefs` reports whether the repository has at least one `refs/remotes/*` ref.
- **Unpushed is remote-ref-relative: HEAD minus every remote-tracking ref.** `unpushedCount`
  counts the commits reachable from `HEAD` but from **no** `refs/remotes/*` ref (a libgit2
  revwalk from `HEAD` hiding every remote-tracking ref), saturating at **1000**. Unlike the
  upstream-relative `git.status` fields (§5.6 — `ahead` is `0` and `unpushedCount` is
  omitted without a configured upstream), this is exact for a never-pushed branch and counts
  commits that no remote-tracking ref of any remote reaches. Two consequences of the
  definition: after a **squash-merge whose remote branch was pruned**, the local commits are
  no longer reachable from any remote-tracking ref and still count as unpushed even though
  their content landed — clients may cross-check merged PR status before wording the
  warning; and a repository with **no remote refs at all** reports its whole history (capped
  at 1000) with `hasRemoteRefs: false`, so clients can word that case differently
  ("never pushed" rather than "N unpushed commits").
- **Uncommitted = distinct changed paths.** `uncommittedCount` counts the distinct paths
  with staged, unstaged, or untracked status — the same entry set `git.status.files` (§5.6)
  reports, counted once per path.
- **Root order and which roots are evaluated.** Root 0 is the primary worktree, followed by
  every registered secondary root in `gitRoot.list` order. The primary row is **skipped (not
  emitted)** when the workspace has no daemon-owned checkout — a remote workspace
  (`isRemote: true`, no daemon-provisioned checkout) or a skip-worktree workspace
  (`skipWorktree: true`, where the "primary" would be the user's own main checkout, which
  archive/delete never removes) — and when its worktree is not a git repository (no `.git`
  entry). Registered secondary roots are **always** evaluated regardless of `isRemote` /
  `skipWorktree`: `ws.git.registerRoot` only accepts paths that exist on the daemon host with
  a `.git` entry, so they are host-local by construction (the same premise as
  `gitRoot.list`'s live branch read). A workspace with nothing evaluable answers
  `{ roots: [], hasUnpushedCommits: false, hasUncommittedChanges: false }`.
- **Per-root fail-soft `error`.** A root that cannot be read (path deleted, corrupt
  repository, libgit2 failure) still yields its row, with `error` carrying the message,
  `branch` omitted, `hasRemoteRefs: false`, and both counts `0` — so one unreadable root
  never hides the others. This applies to the primary row too: a primary worktree whose
  `.git` entry exists but cannot be read yields an `error` row rather than being skipped
  (only the no-checkout / no-`.git` cases above skip it). `error` is **omitted** on healthy
  rows (absent, never `null`).

**Derived display status (`displayStatus`, new in intentd).** Alongside the card aggregates, the
same `workspace.list` / `workspace.get` emit path — and the lite `workspace.subscribe` seq-0
snapshot (§6.9, intentd#743) — enriches each `Workspace` with a BE-owned
"current cycle" status rollup over the active/latest PR, `taskStats` and the declared `workDone` flag — derived fresh on emit,
**never persisted**. Wire values are the snake_case strings
`"failed" | "blocked" | "needs_attention" | "in_progress" | "not_started" | "idle" | "complete" | "pr_queued" | "pr_ready" | "pr_open" | "pr_merged"`
(`"idle"` new in intentd#793, `"needs_attention"` new in intentd; `"failed"` / `"blocked"`
new in intentd#945 — added without a protocol bump per the same precedent, since
clients degrade unrecognized values neutrally, see below; `"pr_queued"` — the PR sits
in the forge's merge queue — added the same way; the intentd#945 `"unread"`
value is **removed** — the `unread` attention flag is no longer a displayStatus axis, so
the value simply never reaches the wire, which is client-compatible per the same
precedent — the flag itself, its turn-end raise, and `workspace.markSeen` are the unread
contract, §5.1 `attention`). The field is
**authoritative**: clients render it as-is and
perform **no local derivation** (ios#59, cloudlands-fe#560; the former FE sidebar
running/idle grouping overlay is deleted, cloudlands-fe#578). It is decoded as optional and
**omitted when `taskStats` is not computable** (`skip_serializing_if`, e.g. a transient
notes-read failure) rather than emitted as `null`. The two degenerate cases are **distinct**
(ios#81): an **absent** field defaults the display to `not_started`, while a **present but
unrecognized** wire value — a newer daemon emitting a variant this client build predates —
degrades to a **neutral unknown** treatment (a placeholder rendering, sorted last), never to
`not_started` or any other real status. Clients must not conflate the two: a value the build
does not know is not evidence that work has not started. The derivation is the
**canonical precedence** (intentd#945) — `failed` > `blocked` > `needs_attention` >
`in_progress` (running agent) > the PR/task rollup — folding the attention axes
and live agent activity around the "current cycle" rollup:

The attention axes (steps 0–2) are probed per workspace
over its **top-level foreground** sessions — no `parentAgentId`, not background
(`isBackground`), not deleted, not soft-retired (`retiredAt` unset), and not muted
(`notificationsMuted`, §5.5 `agent.update`) — plus the dismissible workspace `attention`
flag
(`review_required` only — the `unread` flag never feeds the derivation). Child
and background sessions never count: their attention surface is the parent/subscriber (the
§5.5 attention-retire taxonomy). A soft-retired session (§5.5 `agent.restore`) is inert
and never counts either — a retired session parked in `error`, or holding a pending
blocker / discussion request or pending questions, moves none of these axes (the
retire op recomputes-and-compares `displayStatus`, so the rung lapses on the retire), and
`agent.restore` brings its signal back. A muted session is silenced the same way: none of
its signals count while `notificationsMuted` is set (the mute toggle
recomputes-and-compares `displayStatus`, so the rung lapses on the mute), and unmuting
brings them back. A pending attention request raised MID-TURN whose
user-facing surfacing is still parked on the deferred-attention registry does not count
either ([intent-hq/intentd#1639](https://github.com/intent-hq/intentd/pull/1639), §5.5
idle-deferred surfacing): the request feeds these axes only from the turn-end flush
onward — while the raising turn runs the derivation proceeds without it (typically
reading `in_progress` via step 3, absent other signals), and the flush's recompute folds
it in under the ordinary precedence (a terminal-failure flush's `error` park still reads
`failed`, step 0). Best-effort: a store read failure fails open to `false`
(the pending-questions derivation fails open itself), so list/get emission is never wedged and
attention is never fabricated.

0. **Failed** *(new in intentd#945)* — a top-level foreground agent is parked in `error`
   (the mid-turn failure park, awaiting `agent.retry` — §5.5) → `failed`,
   **unconditionally** (outranks everything, including `blocked` and the running
   promotion): the workspace cannot make progress until the user redrives.
1. **Blocked** *(new in intentd#945)* — a top-level pending **blocker** attention request
   (`attentionRequestKind = "blocker"`, raised via `ws.agent.reportBlocker`, §5.5 — an
   infrastructure/environment problem) → `blocked`. Previously folded into
   `needs_attention`; now its own rung above it.
2. **Needs attention** *(new in intentd)* — a top-level foreground agent is waiting on
   the user → `needs_attention`. A session counts when it either (a) carries a pending
   non-blocker **attention request** (`attentionRequestKind = "discussion"`, raised via
   `ws.agent.requestDiscussion`, §5.5) or (b) has **pending structured questions** — the
   same pending-questions derivation as §5.5 (the persisted `pendingQuestionsMessageId` marker
   is set and differs from the `dismissedQuestionsMessageId` marker; within v6.0 this is a
   metadata read, not a transcript tail walk — modulo the one-time pre-upgrade fallback,
   §5.5 — and pendingness survives later user messages
   and agent turns) — or (c, new in intentd#945) the workspace
   `attention` flag reads `review_required` — or (d, §5.56) a session has a
   pending secret request in the daemon's memory whose card was persisted at turn end
   (a request whose card was never persisted does not count). The cheap session-metadata check (attention
   requests) runs over every candidate first; pending-questions probes only
   happen when no session already flagged.
3. **Agent running** —
   any agent running in
   the workspace (the same signal behind `activity == "agent_running"`)
   → `in_progress`, **unconditionally over everything below** (overrides the
   PR stages and `complete`). **Since v6.17 only a truly running agent promotes.** The
   external-wait signals that previously folded into this step — the active-hook fold
   (intentd#856), the active-PR-monitor fold
   ([intent-hq/intentd#1036](https://github.com/intent-hq/intentd/pull/1036);
   [monorepo#1814](https://github.com/intent-hq/monorepo/issues/1814)), and the
   child-completion-watch fold — are **unwound**: an idle agent still watching via a
   background hook (§5.40), a PR monitor (§5.42), or delegated-child completion
   watches (§Completion-watch persistence) no longer reads as `in_progress`. Those
   three **wait** signals surface exclusively as the orthogonal `Workspace.waiting` flag
   (see the workspace status fields above) — the same probes, anchored the same way
   (watches in the **parent's home workspace**, the watch's `parent_workspace_id`,
   never the child's; watches held by child or background agents never count), all
   best-effort with a store read failure failing open to `false` — so an
   idle-but-watching workspace reads its real rollup (`complete`, a PR stage, `idle`)
   with `waiting: true` alongside. This restores the pre-#856 promotion semantics;
   the `activity` field's semantics are unchanged. The monitored PR's own **state**
   is a separate signal: since
   [intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329) it feeds
   the step-4 PR rungs below — an active monitor never promotes to `in_progress`
   here, but it can read as `pr_open`/`pr_ready` there.
4. **Not running** — the "current cycle" precedence:
   1. **Open/draft PR** — the linked `activePullRequest` when open/draft, else the most
      recently updated open/draft entry in the PR pool — the stored `pullRequests` plus
      the PRs persisted on the workspace's registered secondary git roots
      (`workspace_git_root.pull_requests`, the sweep's per-root discovery — §5.6), a
      **same-rung input** folded in by URL (see the git-root fold below) — yields `pr_queued`
      when the PR sits in the forge's merge queue and is not draft: the entry's
      `isInMergeQueue` is `true` (the signal the `github.pulls.get` fold persists on the
      pooled copies, with the preservation rule of "PR-field ownership" above —
      [intent-hq/intent#5654](https://github.com/intent-hq/intent/issues/5654); GitHub's
      REST `mergeable_state` never reports `"queued"`, a queued PR reads `"clean"` there),
      or a host that does report `mergeable_state == "queued"`; else `pr_ready` only
      when the PR is **truly mergeable** — not draft,
      `mergeable == true` AND `mergeable_state == "clean"`
      ([intent-hq/intentd#1402](https://github.com/intent-hq/intentd/pull/1402);
      GitHub's `mergeable` flag alone only rules out conflicts, so a `blocked` /
      `behind` / `dirty` / `unstable` / `unknown` / absent `mergeable_state` never
      promotes); otherwise `pr_open`.
      An **ACTIVE PR monitor**
      (§5.42) whose persisted last snapshot shows the PR open/draft is the same rung
      ([intent-hq/intentd#1329](https://github.com/intent-hq/intentd/pull/1329)):
      `pr_queued` when the snapshot's `requirements.isInMergeQueue` is `true` and the
      PR is not draft, `pr_ready` when the snapshot's full `requirements`
      merge-requirements checklist is clear (intentd#1402 — not draft, `mergeable`,
      no conflicts, not behind, no `mergeBlockedReason`, no failing/pending required
      checks, no `changes_requested` / `review_required` approvals decision nor a
      `none` decision while the branch rules still demand approvals the PR lacks, no
      unresolved threads when resolution is required, no `BLOCKED` / `BEHIND` /
      `DIRTY` / `UNKNOWN` `mergeStateStatus`, and not in the merge queue), else
      `pr_open` — so
      a workspace watching an open PR via `ws.pr.monitor` (including a cross-repo PR
      that never enters the workspace's own PR linkage) never falls through to
      `complete`/`idle`. A linked open PR wins the shared rung first (richer data);
      the mapping is identical either way. **Queue membership is the exception:** the
      rung reads `pr_queued` whenever *any* of its inputs shows an open, non-draft PR in
      the merge queue — the linked PR, any open pool entry (not only the most recently
      updated one), or an ACTIVE monitor's snapshot — even when the PR the rung would
      otherwise pick reads `pr_ready`/`pr_open`. A workspace sequencing a cross-repo merge
      (one PR queued, its follow-up mergeable once the first lands) is waiting on the
      queue, not on the user. The monitor signals are derived purely
      from the persisted rows — no forge calls; an unparseable or missing snapshot
      (and an active row whose snapshot already shows a terminal state) contributes
      nothing, and a store read failure fails open to no signal.
   2. **Open tasks remain** (`completed < total`) → `in_progress` when any task has started
      (`inProgress > 0` or `completed > 0`), else `not_started`.
   3. **Latest PR merged** (the linked PR, else the most recently updated entry of the
      same pool — `pullRequests` plus the folded git-root PRs) → `pr_merged`. A
      **COMPLETED monitor** whose final snapshot shows the PR
      merged feeds this rung too (intentd#1329) — only the **latest** completed
      monitor (by `updatedAt`) counts, mirroring the linked-PR "most recently
      updated" semantics, so an older merged watch never masks a newer
      closed-unmerged one.
   4. **All tasks complete** (`total > 0`, `completed == total`) → `complete`. With no
      counted tasks (`total == 0`), the declared [`workDone`](#work-done) flag stands in:
      `workDone == true` → `complete`. Else `not_started`.
5. **Idle demotion** — when not running and step 4 yields `in_progress` or `not_started`,
   the result is demoted to `idle`; the PR stages and `complete` pass through.

**Git-root PR fold (steps 4.1 and 4.3; behavior only, no version bump).** The PRs
persisted on the workspace's registered secondary git roots
(`workspace_git_root.pull_requests` — submodule and sibling-clone roots, §5.6 `gitRoot.*`)
are a **same-rung input** to the PR stages, not a separate rung: they join the workspace's
own `pullRequests` in one pool before steps 4.1 and 4.3 run, so a merged git-root PR reads
`pr_merged` only once step 4.2 is clear (open tasks still precede the merged check), an
open one holds `pr_open` / `pr_ready` / `pr_queued` even with every task complete, and a
closed-unmerged one never promotes on its own. The fold **dedupes by PR `url`** with the
same lifecycle-ladder upgrade the emitted-`pullRequests` merge above applies: a URL the
workspace already carries (linked `activePullRequest` or a `pullRequests` entry) keeps its
identity fields, and every copy of that URL — linked, pooled, git-root — is canonicalized to
the **highest** lifecycle among them — the copy maximizing the **same-url tie key**, compared
lexicographically in this order:

1. lifecycle rank — `Open`/`Draft` < `Closed` < `Merged`;
2. `updatedAt` — the latest among equal ranks;
3. readiness rank, the step-4 precedence, where *draft* means `status: draft` or
   `isDraft: true` — non-draft merge-queued (`isInMergeQueue: true`, or a host-reported
   `mergeableState: queued`) 5 > non-draft `mergeable: true` and
   `mergeableState: clean` 4 > any remaining `mergeable: true` 3 > `mergeable` unknown 2 >
   `mergeable: false` 1;
4. non-draft over draft;
5. `isInMergeQueue`, 6. `mergeableState`, 7. `mergeable`, 8. `isDraft`, 9. `status` — raw
   field values compared as unknown < set, `false` < `true`, strings lexicographic, and
   `open` over `draft` (the only statuses sharing a lifecycle rank), so the order is total
   over every lifecycle field and equal keys are identical snapshots.

Two same-instant reads of one open PR therefore converge on the readier copy rather than the
first root visited; `isDraft`, `mergeable`, `mergeableState` and `isInMergeQueue` move with
`status`, so the selected copy is one coherent snapshot. Consequently a stale open
duplicate on a root never resurrects a merged PR as `pr_open`, a merged pooled copy lifts a
stale open linked copy, `Closed` never downgrades `Merged`, and the result does not depend
on git-root order; a `prStatus` scalar ranking below the lifecycle its own URL (`prUrl`) was
canonicalized to is read as that lifecycle — whether that URL's copy is linked, pooled, or
root-only — while every other URL says nothing about the scalar (neither a root-only PR
nor a pooled `pullRequests` entry whose root copy merged while `prUrl` names another PR;
without a `prUrl` the scalar is never normalized). A URL the workspace does not carry is appended as a distinct
pool entry and follows the ordinary "most recently updated" selection. The fold is derived
purely from already-persisted rows — **no forge calls** — and a git-root read failure
degrades to the previous derivation (no signal, never an error). It is applied identically
on **every** surface that derives `displayStatus`: `workspace.list` and the lite
`workspace.subscribe` seq-0 snapshot (which reuse the list's single bulk git-root read),
`workspace.get` (one scoped read), and the `workspace:displayStatus-changed` recompute
(§6.5), so the three read surfaces and the transition event always agree. **The served PR
fields carry the same canonical lifecycle**: on each of those read surfaces the emitted
`activePullRequest` and the workspace-owned `pullRequests` entries are canonicalized in
place with the very same same-url rule (the copy maximizing the same-url tie key above — one
coherent `status` / `updatedAt` / `isDraft` / `mergeable` / `mergeableState` /
`isInMergeQueue` snapshot,
identity fields untouched, nothing persisted), so no response pairs
`activePullRequest: open` with `displayStatus: pr_merged`, or a `draft` pooled copy with
`pr_ready`; the list emit merge above applies the identical rule when it appends the
git-root entries themselves. The `workspace:displayStatus-changed` payload carries no PR
fields.

The dismissible `unread` workspace attention flag (the server-owned turn-end blue dot,
§5.1 `attention`) **never feeds the derivation** — the intentd#945 step-6 unread
promotion is removed, so the rollup always reflects the workspace's real state and the
flag surfaces exclusively through `Workspace.attention` and
`workspace:attention-changed` (§6.5).

`not_started` and a non-running `in_progress` are therefore **no longer emitted**; those enum
variants are retained for wire back-compat (older daemons / client decode paths — they still
decode, and clients keep their `not_started` default for an **absent** field; an unrecognized
value takes the neutral unknown treatment instead).

**Attention-flag write guard (intentd#945).** The turn-end automatic `unread` raise fires
only when a **top-level foreground** agent's queue drains (intentd#1021): child agents
(`parent_agent_id` set) and background agents never raise it — their completions surface
to their parent/coordinator, not the user. A `NotFound` session load (deleted agent)
skips the raise too, as does a session soft-retired mid-turn (`ws.agent.retire` from
inside the turn — `retired_at` set by the time its drain ends) or muted
(`notificationsMuted`, §5.5 `agent.update`) by the time its drain ends, while a genuine
store error fails open (raise + warn). The raise is
further guarded on the stored flag being `none`: it never downgrades a persistent
`review_required` (no `workspace:attention-changed`), and `workspace.markSeen` — guarded
on `unread` — leaves `review_required` in place; the legacy
`workspace.dismissAttention` call without `reasons` retires that flag. The
reason-aware call preserves it and records a separate person-relative receipt.

A merged PR in history never masks an open PR (step 4.1 scans `pullRequests` — plus the
folded git-root PRs and the monitor signals — for open/draft entries) or open tasks
(step 4.2 precedes the merged check). Transitions are pushed as
`workspace:displayStatus-changed` (§6.5), which since intentd#793 also fires on agent
start/stop: the 0→1 running transition recomputes-and-emits immediately, and the
running→not-running recompute runs after the same debounce grace window as
`workspace:activity-changed` (emitting whatever the not-running derivation yields — `idle`,
a PR stage, or `complete`), so the two stay in lockstep. The hook / PR-monitor /
completion-watch lifecycle transitions still recompute-and-compare at every choke point,
but since v6.17 the wait signals move the orthogonal `waiting` flag, not the rollup — each
site runs **both** transition-only recomputes (`workspace:displayStatus-changed` and
`workspace:waiting-changed`, §6.5). With the fold unwound the displayStatus half is
normally a silent no-op at the hook and completion-watch sites while the waiting half
emits; the PR-monitor sites are the exception since intentd#1329 — the monitored PR's
state feeds the step-4 PR rungs, so those same choke points are where the rung
transitions actually emit: a register on an open PR can emit `pr_open`/`pr_ready`/`pr_queued`, the
poll loop's terminal completion on a merge emits `pr_merged`, and a cancel lapses the
monitor's signal back to the base rollup (the idempotent re-arm still recomputes and
stays a silent no-op). A mid-watch snapshot change (e.g. checks turning the PR
mergeable, `pr_open` → `pr_ready`) does not push its own transition — the poll loop's
non-terminal refreshes are not recompute sites; the flip surfaces on the next read-path
enrichment or any later choke-point recompute. The **git-root PR sweep** is a recompute
site too (the git-root fold above): the background PR-refresh loop's per-root refresh
(§5.6 — the same sweep that emits `gitRoot:updated`) recomputes-and-compares after it
persists a changed linkage or pool, so a secondary-root PR opening emits
`pr_open`/`pr_ready`/`pr_queued` and one merging emits `pr_merged` (once the tasks are
done) without waiting for the next `workspace.list`; registering a root that already
carries PR data and unregistering a PR-bearing root (`ws.git.registerRoot` /
`ws.git.unregisterRoot`, and the sweep's auto-prune of a missing path) recompute the
same way, so removing the root lapses its rung back to the base rollup. An unchanged
sweep emits nothing. The **on-demand fold** (§5.27,
[intent-hq/intentd#1923](https://github.com/intent-hq/intentd/pull/1923)) is a recompute
site too: a PR snapshot served to `github.pulls.get` or `ws.pr.snapshot` — a fetch; a cache
hit only projects `isInMergeQueue` onto same-head copies whose signal differs (§5.27) — is upserted into
every non-archived, non-remote
workspace — and every secondary git root of such a workspace — referencing the PR by URL
(a root only updates an existing pool entry and its linked `prStatus` / `prUrl`, §5.27),
and each persisted delta (the write that emits `pr:updated` / `gitRoot:updated`)
recomputes-and-compares, so a hover-card read of a just-merged PR emits
`pr_merged` without waiting for the next sweep; an unchanged or unreferenced PR emits
nothing. Hook lifecycle transitions
(intentd#856 established the sites): a hook **schedule** (a newly persisted active
hook can raise `waiting`) and every hook **settlement** — dispatch, eviction, cancel, expiry, on
both the synchronous ops and the spawned-task run paths — so `waiting` drops when the
workspace's last active hook settles. PR-monitor lifecycle transitions
([intent-hq/intentd#1036](https://github.com/intent-hq/intentd/pull/1036) established the sites):
a monitor **register** (`ws.pr.monitor` — a newly persisted active monitor can raise;
the idempotent re-arm recomputes too, staying a silent no-op) and every monitor
**settlement** — an owner cancel (`ws.pr.unmonitor`), an external FE cancel
(`prMonitor.cancel`), the `workspace.archive` sweep cancels (§5.1 archive active-work
teardown; [intent-hq/intentd#1067](https://github.com/intent-hq/intentd/pull/1067)),
the poll loop's terminal completion (PR merged/closed), and the
boot-rehydration owner-gone cancels — so `waiting` drops when the workspace's last
active monitor settles. Completion-watch lifecycle transitions
recompute too, always in the parent's home workspace: a
watch **register/adopt** (the `agent.delegate` auto-watch, `after_all` group enrollment,
explicit `ws.agent.watch` — a newly armed watch can raise) and every watch
**settlement** — the deliver-once retirement at the child's completion, `after_all`
group settlement (the aggregated wake clearing the grouped watches), a scoped or
unscoped `agent.cancelSubscriptions` / `ws.agent.unwatch` cancel, and the
workspace-delete subscription sweeps (a deleted child's watches settling on surviving
parents) — the same choke points that publish `agent:subscriptions-changed` (§6.5) — so
`waiting` drops when the parent's last active watch settles. The attention axes add
their own recompute-and-compare points: an attention **raise** (`ws.agent.requestDiscussion`
/ `ws.agent.reportBlocker` — a child/background raise stays silent, since the derivation
ignores those sessions and the transition-only emission suppresses the no-op) and its
**retire** (the turn-begin clear on a qualifying delivery, §5.5); a **question-asking turn
end** (the turn-end `pendingQuestionsMessageId` marker write arms the pending-questions
derivation) and each pending-questions **resolution** — within v6.0 only a `question_answers`-tagged
user row naming the marked message, `agent.dismissQuestions`, the agent's own
`ws.app.question.dismiss()`, or a NEWER question-bearing assistant turn releases it (§5.5). The recompute-and-compare still runs after every
user-row persist (`agent.sendMessage` direct send, `agent.sendQueuedMessageNow`,
`agent.editAndRegenerate`'s regenerated message, a drained user-origin queue entry) and
every transcript mutation via `agent.appendMessage` / `agent.replaceMessages` (§5.5), but
an untagged row leaves the marker armed, so those paths now emit only when the derivation
actually flipped (intentd#833; intentd#965). The intentd#945 axes add theirs: the mid-turn **Error park** (the
`failed` promotion — the recompute runs as the park persists, so the turn-end debounce
never hides it) and its retires — `agent.retry` (the redrive clears the park and the
recompute runs before the worker starts, emitting `failed → in_progress` immediately)
and the fresh-`agent.sendMessage` recovery path (recomputed after the user-row persist —
the earlier turn-begin recompute still reads `error` and would stay silent); every
workspace **attention-flag write that can move the `review_required` axis** —
`workspace.dismissAttention` and a `workspace.update` carrying `attention` (the turn-end
`raise_attention` writes only `unread` — a guarded no-op when the flag is not `none`, and
skipped entirely when the workspace is `Archived` at drain time — fail-open on a
workspace-read error;
[intent-hq/intentd#1075](https://github.com/intent-hq/intentd/pull/1075) — and
`workspace.markSeen` only clears `unread`; neither feeds the derivation, so both skip the
recompute). The emit-path
enrichment (both the enriched list/get path and the lite
snapshot path) also seeds the in-memory baselines both events' recompute-and-compare runs
against — the displayStatus baseline and the v6.17 `waiting` baseline alike (a seed never
emits); `workspace.delete` evicts both.


```json
// → request — dismiss the blue-dot attention flag
{ "jsonrpc":"2.0","id":2,"method":"workspace.dismissAttention","params":{ "workspaceId":"ws-abc" } }
// ← response (attention reset; emits workspace:attention-changed)
{ "jsonrpc":"2.0","id":2,"result":{ "workspace":{ "id":"ws-abc","activity":"idle","attention":"none" } } }
```

**Workspace chat-context items (`workspace.getContext` / `updateContext`, new in intentd).**
Migrates the renderer-only `localStorage["workspace:context:{workspaceId}"]` store (attached
files/notes/URLs, Linear/GitHub/Sentry issues surfaced in the chat context panel) into
daemon-owned rows so the surface is queryable by MCP tools and other clients. The daemon
treats each item as an **opaque JSON blob** authored by the FE — the `ContextItem` union in
`packages/cloudlands-fe/src/features/context/types.ts` — and only pulls `id` out for keying
and ordering. `updateContext` is a full-list replacement (matches the FE's collapsed
`hydrate/add/remove/update` write pattern) and preserves the caller-supplied order. Every
successful `updateContext` emits `workspace:context-changed` with the persisted list
(§6.5), so subscribers refresh without a follow-up `getContext`.

- **ContextItem** — `{ id: string (required, non-empty), ...extras }`. `id` is the row key
  and the only field the daemon inspects; every other field (`type`, `provider`, `title`,
  `url?`, `parentNoteId?`, `createdAt`, `updatedAt`, plus provider-specific extras such as
  `identifier`, `number`, `favicon`, `noteId`, `isSpec?`, `taskStatus?`) round-trips
  verbatim. The FE's union types are the source of truth.

```json
// → request — write the authoritative list
{ "jsonrpc":"2.0","id":10,"method":"workspace.updateContext","params":{
  "workspaceId":"ws-abc",
  "items":[
    { "id":"ctx-1","type":"linear-issue","provider":"linear","title":"ENG-42",
      "identifier":"ENG-42","createdAt":"2026-07-13T00:00:00Z","updatedAt":"2026-07-13T00:00:00Z" }
  ]
} }
// ← response (emits workspace:context-changed)
{ "jsonrpc":"2.0","id":10,"result":{ "items":[ /* same list */ ] } }
```

#### Automatic archive

*(Additive, protocol 15.2; behavior only, no wire-shape change.)* The daemon archives
workspaces that have been idle for `workspace.autoArchiveIdleAfterDays` days (§5.12
[settings](./settings.md); absent or `0` means off, the default). The setting is read
live at every sweep, which runs about once an hour (the first run shortly after startup).

- **Opt-out.** A workspace with `autoArchiveDisabled: true` ([below](#auto-archive-opt-out)) is
  never due, so it is filtered out before the skip checks and is not counted as skipped.
- **Idle clock.** A workspace is due when the newest of `lastContentActivity`,
  `lastActivity` and `createdAt` is older than the cutoff. Unparseable timestamps are
  ignored; a workspace with no parseable timestamp is never due.
- **Skipped.** The virtual Chief workspace; remote workspaces; workspaces already
  archived, retired or deleted; a workspace with a pending grace-window delete; a
  workspace with collaborators or open invites (archiving would remove them); and a
  workspace with work in flight — a running agent turn, a running script
  (`scriptsRunning`), an active background hook or an active PR monitor; and a workspace
  with local git work in its folder, read from one `workspace.localChanges` evaluation
  over the primary worktree and the secondary roots inside the folder (roots outside it
  never block): any such root with `uncommittedCount > 0`, with `unpushedCount > 0` and
  `hasRemoteRefs: true` (a repository with no remote refs has nothing to push), or with
  an `error`. A failed evaluation also skips the workspace until the next sweep.
- **Merged PRs.** Unpushed commits in a root stop blocking when a merged PR the daemon
  already knows covers that root's `HEAD`: the PR's head SHA equals `HEAD` or descends
  from it. This lets a workspace archive after its squash-merged branch was deleted and
  pruned on the remote, which leaves every original commit on no remote ref. Merged PRs
  come only from stored data, with no forge call per sweep: the workspace's and its
  secondary roots' `pullRequests` entries with `status: "Merged"`, and PR monitors whose
  last snapshot shows the PR merged. Commits made after the merge, a missing head SHA or
  commit, and uncommitted changes still block. The automatic purge applies the same rule
  to secondary roots.
- **Path.** A due workspace is archived through `workspace.archive`, with the same
  active-work teardown and the same `workspace:updated` delta. The sweep re-reads the row
  and re-checks that it is still idle with no agent turn running right before archiving.
  The archive transaction then checks `autoArchiveDisabled` once more, in the same
  transaction as the Archived write: an opt-out committed before that final check (including
  one committed after the sweep's re-read) prevents the automatic archive, and nothing is
  written. An opt-out committed after the archive transaction has committed does not undo it;
  the workspace stays archived, keeps the flag, and is not archived automatically again once
  unarchived.
- Each workspace is archived independently; a failure is logged and retried on the next
  sweep.

Clients may surface auto-archived workspaces like any other archived workspace; the
existing auto-unarchive (a message to an agent) and `workspace.unarchive` bring them back.

##### Auto-archive opt-out

**`autoArchiveDisabled` (new in intentd).** A per-workspace boolean that exempts the
workspace from the automatic archive sweep. It is **off by default**: `Workspace` payloads
**omit** the field while it is `false` and carry `autoArchiveDisabled: true` while it is on.
An opted-out workspace is never due, so the sweep neither archives it nor counts it as
skipped. The flag has no other effect: manual `workspace.archive`, auto-unarchive and the
automatic purge of already-archived workspaces are unchanged.

`workspace.update` accepts `autoArchiveDisabled?: boolean`: **missing** leaves the stored
value untouched, `true` turns the opt-out on and `false` turns it off. Any other JSON type,
including `null`, is `-32602 { code: "invalid-params" }`, and so is carrying the key at all (either
value) on the virtual Chief workspace, which is never persisted or auto-archived; in both cases
the whole update is refused and nothing is written. A write that matches the stored value still
succeeds and carries the value on the delta. Writes are **owner-only**: `autoArchiveDisabled` is not in
the collaborator allowlist, so a collaborator update carrying it is
`-32003 { code: "forbidden" }` (§5.48). The applied value travels on `workspace:updated` as
`changes.autoArchiveDisabled: boolean` (§6.5). The flag is part of the workspace row: it
survives `workspace.archive` / `workspace.unarchive` and daemon restarts, and rides
workspace transfer/export with the row. Support is advertised by the exact-integer
capability `workspaceAutoArchiveOptOut: 1` ([client.hello](./client-hello.md)); older daemons
omit both the capability and the field.

#### Workspace labels

**`label` (new in intentd).** One optional, user-chosen label per workspace, used by
clients to group workspaces (cloudlands-fe Home → Workspaces). `Workspace.label` is a
trimmed string of **1–64 characters** (counted as Unicode scalar values), **omitted** from
`Workspace` payloads while unset (never `null`). The reserved value `"pinned"` (exact,
lowercase) means the built-in **Pinned** label; clients render it with a localized name,
and any other value is a custom label shown verbatim. There is no label registry: the
labels that exist are exactly the distinct `label` values held by workspaces (archived
workspaces included), so a label disappears once no workspace holds it.

`workspace.update` accepts `label?: string | null` with the clearable tri-state:
**missing** leaves the stored value untouched, explicit **JSON `null`** clears it, and a
**present string** sets it after trimming surrounding whitespace. A string that is empty
after trimming or longer than 64 characters is `-32602 { code: "invalid-params" }` and
nothing is written. Setting a label replaces any previous one, including `"pinned"`.
Label writes are **owner-only**: `label` is not in the collaborator allowlist, so a
collaborator update carrying it is `-32003 { code: "forbidden" }` (§5.48). The applied
value travels on `workspace:updated` as `changes.label: string | null` (§6.5; `null` on a
clear). The label is part of the workspace row: it survives `workspace.archive` /
`workspace.unarchive` and daemon restarts, and rides workspace transfer/export with the
row. Support is advertised by the exact-integer capability `workspaceLabels: 1`
([client.hello](./client-hello.md)); older daemons omit both the capability and the field.

The Assistant can enumerate labels and counts with `ws.app.workspaces.listLabels({ backend })`
including archived workspaces. It can also discover labels in `ws.app.workspaces.list()` and filter with
`{ filter: { label } }` (case-insensitive). For another machine, read that backend's
paged `workspace.list`. The Assistant helper `ws.app.workspaces.setLabel(id, label, { backend })`
proposes a `workspace.update` through `ws.rpc.call`. The backend defaults to local.
Use `null` to clear. A pending approval does not mean the label has changed.

#### Paged workspace lists

**Behaviour change ([bounded reads](./client-hello.md)).** `workspace.list` answers one page
for **every caller**. Before, it returned every row in one reply (2 MB on a 1,300-workspace
host); now a reply without params is the first page and carries `nextToken`. Older apps that
ignore `nextToken` see only the first page.

- **Order:** rows ascend by `(createdAt, id)`. Pass the same `includeArchived` /
  `includeRetired` with each `nextToken`.
- **`limit`:** integer, default **100**, maximum **200** (larger values clamp down, values
  below 1 clamp to 1); a non-integer is `-32602` `limit must be an integer`.
- **Byte budget:** a page also stops once its rows would exceed **480,000 bytes** of serialized
  JSON, so the frame stays under 512,000 bytes; it always serves at least one row while rows
  remain.
- **`nextToken`:** an opaque string, always present in the reply — `null` after the last page.
  A malformed token, or one minted for other filter flags, is `-32602`
  `invalid or mismatched nextToken`. Tokens are keyset cursors: rows created or deleted
  between pages never shift the remaining pages.
- **Membership narrowing:** for a non-administrator caller a page can carry fewer than
  `limit` rows (rows it may not see are skipped after the page is read) and still carry a
  `nextToken`; clients keep following the token until it is `null`.
- Row shape is unchanged: paged rows are the same enriched, list-slimmed `Workspace` rows.

#### Paged pull requests (`workspace.listPullRequests`)

Dedicated paged read for a workspace's full merged pull-request pool (the workspace's stored
`pullRequests` plus secondary git-root PRs and non-cancelled PR-monitor entries, canonicalized
and URL-deduped with the same source priority and lifecycle upgrade rules as `workspace.get` /
`workspace.list`, and **unslimmed** — keeping per-PR `headSha` and `author`). Clients call it
when a `workspace.list` or `workspace.get` row carries `pullRequestsTotal` above
`pullRequests.length` (falling back to `workspace.get` on `-32601` against older daemons).

- **Access:** membership-gated like `workspace.get` (`-32602` if the workspace is missing or
  the caller is not a member); readable on archived and retired workspaces. The virtual Chief
  workspace returns `{ pullRequests: [], total: 0, nextToken: null }`.
- **Order:** deterministic lifecycle priority — draft, open (including queued/conflicted),
  merged, then closed; within each state the entry matching `activePullRequest` leads, then
  `updatedAt` descending, `number` descending, and `url` ascending on ties.
- **`limit`:** integer, default **50**, maximum **200** (larger values clamp down, values
  below 1 clamp to 1); a non-integer is `-32602` `limit must be an integer`.
- **Byte budget:** a page stops once its entries would exceed **480,000 bytes** of serialized
  JSON, always admitting at least one entry while entries remain.
- **Result:** `{ pullRequests: PullRequestInfo[], total: number, nextToken: string | null }`.
  `total` is the full merged pool length; `nextToken` is an opaque scoped cursor (`null` after
  the last page). A malformed token or one minted for another workspace is `-32602`
  `invalid or mismatched nextToken`.

#### Retired workspaces

*(Additive, protocol 15.2.)* `Retired` is a lifecycle state between `Archived` and
`Deleted`. The workspace folder on disk is deleted to free space, while conversations,
notes, tasks, assets and every other database row are kept and remain readable.

**Client presentation.** Retiring is a "purge workspace folder" operation on an archived
workspace. Clients may present a `Retired` workspace as archived (cloudlands-fe shows it
under Archived, and offers retire only as **Purge workspace folder** on an archived
workspace); the purge status message below tells the user what happened.

```mermaid
stateDiagram-v2
  Active --> Archived: workspace.archive or automatic archive
  Archived --> Active: workspace.unarchive or auto-unarchive
  Active --> Retired: workspace.retire (archive teardown first)
  Archived --> Retired: workspace.retire or automatic purge
  Retired --> Active: revive (fresh blank folder)
  Archived --> Deleted: workspace.delete
  Retired --> Deleted: workspace.delete
```

**Row shape.** A retired `Workspace` carries `status: "Retired"`, `archived: true`, the
`archivedAt` of the archive it went through, and the additive `retiredAt` (ISO 8601,
**omitted when absent**, presence-detected). `retiredAt` is cleared on revive.

**Retire (`workspace.retire`).**

- Allowed from `Active` or `Archived`. From `Active`, the daemon first runs the complete
  `workspace.archive` teardown (agent turns interrupted, hooks and PR monitors cancelled,
  guests detached, invites revoked — see the archive active-work teardown block) and sets
  `archivedAt`; guest-removal deltas are published as for archive.
- The daemon then deletes the whole `<root>/<workspaceId>` folder, reusing the
  `workspace.delete` filesystem removal: for a `worktree` checkout it first removes the
  git worktree registration; a standalone checkout has none, so no source repository is
  touched. Read-only directories in the folder are made writable and removed. Database
  rows are never deleted.
- The **git branch is kept**. A `checkoutMode: "worktree"` workspace's branch, refs and
  objects live in the source repository at `repositoryPath`, outside the deleted folder;
  removing the worktree registration never deletes that branch. Secondary git roots inside
  the folder go with it.
- A standalone `cow` / `direct` checkout *is* its repository, so its branches exist only in
  the folder. It retires only when the daemon owns it — the `<root>/<workspaceId>/<slug>`
  layout under the workspaces root or `workspace.worktreesLocation`, `repositoryPath`
  equal to `worktreePath`, and a real `.git` directory — and nothing in the folder is
  missing from a remote. The daemon scans **every** git repository in the
  `<root>/<workspaceId>` folder (the checkout, its submodules, nested clones and linked
  worktrees such as `.dev/*`, bare repositories; symlinks are not followed, and
  `node_modules` and `CACHEDIR.TAG` cache directories are skipped) and refuses on:
  uncommitted or untracked changes (ignored files do not count and are deleted); a commit
  reachable from `HEAD` or any local ref — branches, tags, a remote agent's
  `refs/intent/...` work refs — that no remote-tracking ref reaches, including in a
  deinitialized submodule's repository under `.git/modules`; a stash; a linked worktree
  outside the folder; or a repository it cannot evaluate. Remote agents push their work
  refs into this folder, so before the re-check under the archive fence (below) the
  daemon gives each remote agent of the workspace a `workspace-retired` [final stop](../node-link.md#final-stop-nodeprotocol-9)
  (agents of a removed machine or placed under an ended lease are skipped, and so are
  final stops recorded there: nothing can push for them any more)
  and waits, per machine, within the `remoteMachines.remove` budget (90 s on
  nodeProtocol 9) for the acknowledgements, which come after each machine's last push.
  The scan then sees the refs that push saved. A final stop still pending afterwards
  (the machine is offline or slow, or an earlier `agent.delete`'s stop has not landed)
  refuses the retire with `reason: "remote-agents"` (below); the stops stay recorded and keep being resent. A later
  retire stops the agents again; a machine that already removed their checkouts
  acknowledges that at once. The automatic purge skips such a workspace until its
  next sweep (its summary log counts it as `remote agents`). The first check, before
  the archive teardown, refuses without side effects: no final stop is sent and the
  terminals stay open. A retire refused under the fence (the drain, or the re-check
  after it) leaves the workspace's terminals closed and its remote agents' final stops
  sent. A remote agent of the workspace cannot retire it (`-32602 { code: "invalid-params" }`,
  before anything changes): its own machine pushes into the folder. A changed submodule entry is not itself a change: the
  submodule's own checkout is scanned, and a staged gitlink must name a commit the
  submodule's remotes reach. A merged PR the daemon already knows covering a repository's
  `HEAD` (the automatic archive's **Merged PRs** evidence) lifts the commits `HEAD`
  reaches, never commits only another ref reaches. The check runs again under the
  archive fence once the workspace's scripts are stopped and its terminals are killed,
  right before the folder goes. A refused manual retire keeps the folder; a workspace
  that was `Active` stays `Archived` when work appeared after the archive teardown. It
  is `-32602` with a message for logs and `error.data`:

  ```ts
  type RetireRefused =
    | { code: "retire-refused"; reason: "local-work";
        work: "uncommitted" | "unpushed" | "stash" | "external-worktree" | "unknown" }
    | { code: "retire-refused"; reason: "remote-agents";
        machines: { machineId: string; name: string; online: boolean; agents: number }[] };
  ```

  `work` names the first blocking work the scan found (`unknown`: the folder could not
  be evaluated). `machines` lists each machine with final stops still pending, its
  display name, whether a link to it was up, and how many of the workspace's agents
  wait on it. Clients render their own text from these fields; daemons before this
  code refused with `{ code: "invalid-params" }` and an English message.
- Retire is refused with `-32602 { code: "retire-unsupported", checkoutMode? }`, and
  nothing changes, when the folder is not one the daemon owns: `skipIsolation` workspaces
  (the folder is the user's repository), plain-folder workspaces (the folder is the
  user's; `error.data` adds `plainFolder: true`, see
  [Plain-folder workspaces](#plain-folder-workspaces)), workspaces without a daemon-owned
  checkout (including a standalone row whose folder is not its own repository), and
  remote workspaces. The automatic purge sweep skips these workspaces.
- **Purge status message.** The retire write also sets the workspace `statusMessage` to
  `"Workspace folder purged to free disk space."`, replacing the previous message, so the
  workspace card shows that the folder is gone.
- One `workspace:updated` delta announces the transition:
  `changes: { archived: true, status: "Retired", archivedAt, retiredAt: <ts>, statusMessage }`,
  where `archivedAt` is the row's value — newly set when the workspace was `Active` (§6.5).
- `-32602 { code: "invalid-params" }` from any other status (for example a workspace with
  a pending grace-window delete).

**Automatic purge.** When the setting `workspace.purgeArchivedAfterDays` (§5.12; formerly
`workspace.autoRetireArchivedAfterDays`) is set, the daemon periodically retires workspaces
whose `archivedAt` is older than that many days, through the same path and delta as
`workspace.retire`. Absent means off. Remote, guest-shared and retire-unsupported
workspaces are skipped, and so is any workspace whose folder holds work the purge would
destroy. For a `worktree` checkout that is when the `workspace.localChanges` evaluation
reports uncommitted changes in any root, unpushed commits in a **secondary** root (it
lives inside the folder; the primary branch is kept), or fails. A secondary root's
unpushed commits stop blocking when a merged PR the daemon already knows covers that
root's `HEAD`, with the same evidence and coverage test as the automatic archive's
**Merged PRs** rule: those commits survive on the forge. A standalone `cow` / `direct`
checkout gets the stricter folder scan described under **Retire** above, re-run right
before the folder is removed. Skipped workspaces are retried on the next sweep, and the
daemon's sweep summary log counts skips per reason (unsupported, local work, shared,
pending delete, undated, no longer due, remote agents). Manual `workspace.retire` of a `worktree`
checkout does not apply this check; clients confirm with the user first. Manual retire of
a standalone checkout applies the folder scan.

**Strict list opt-in (normative).** Retired workspaces are absent from **every** surface
that returns a collection of workspaces unless the caller explicitly passes
`includeRetired: true`. `includeArchived: true` alone never includes them. A surface
without an `includeRetired` param never returns them. This covers:

- `workspace.list` and `workspace.findByPullRequest` (`includeRetired?: boolean`, default
  `false`; a non-boolean value is `-32602 { code: "invalid-params" }` on every surface).
- The lite `workspace.subscribe` channel (§6.9; `includeRetired?: boolean` fixed at
  subscribe time): the seq-0 snapshot **and** every delta. For a subscriber that did not
  opt in, a retire transition is delivered as `removedIds: [workspaceId]`, later events
  for the retired workspace are dropped, and a revive is delivered as `added`.
- `crossWorkspace.listSiblings` and the MCP `ws.*` bindings that list workspaces
  (`ws.crossWorkspace.listSiblings` and app workspace listings).
- Internal daemon sweeps that iterate workspaces (status, PR, branch and capability
  refreshes); retired workspaces have no folder to sweep.

Single-workspace reads keep working on a retired workspace: `workspace.get`, note, task,
comment and agent conversation reads return the kept rows, with the usual membership
rules.

**Read-only while retired.** **Every** mutating call scoped to a retired workspace fails
with `-32602 { code: "workspace-retired", workspaceId }` (§9) and writes nothing. This
includes database-only writes (notes, tasks, comments, primitives, context, settings and
`workspace.update` fields) as well as calls that need the folder (files, terminals,
scripts, git operations and commits, sandboxes, hooks, members and invites).
The only exceptions are:

- `workspace.delete` / `workspace.cancelDelete` — delete still works and removes the kept
  rows as for any workspace.
- The revive triggers below — `workspace.unarchive`, `workspace.restore`, and a user
  message to an agent, which revives the workspace before the turn starts.
- Per-viewer bookkeeping that changes no workspace content: `workspace.markSeen`,
  `workspace.dismissAttention` and `agent.markSeen`.
- A repeated `workspace.retire` (idempotent, see above).

Client-state writes are **not** exempt: `workspace.updateUiContext` and
`workspace.setBrowserClient` are refused too, so clients skip them for a retired workspace
or tolerate `workspace-retired`. Per-connection fast-path state (`drafts.*`, presence)
is not workspace content and is not gated.

**Revive.** A retired workspace comes back as a **fresh blank workspace**; nothing from the
old folder is restored.

- Triggers: manual `workspace.unarchive` / `workspace.restore`, or the turn-start
  auto-unarchive path when a message is sent to an agent in the retired workspace.
- The daemon provisions a new folder at the same path from the repository default branch
  on a **new branch** name (the old branch is left untouched), flips the row to
  `Active`, and clears `archived`, `archivedAt` and `retiredAt`. It also clears
  `statusMessage` when it still equals the purge status text; a message changed since the
  purge is kept.
- A standalone `cow` / `direct` workspace's repository went with its folder, so the new
  folder is a plain clone of the daemon's repository cache for `repositoryOwner` /
  `repositoryName` (`<root>/.repo-cache/<owner>/<name>`), with `origin` set to the cache's
  upstream. The new branch is never the old name, which the remote still holds: it is
  `<previous>-2` (or the next free suffix in the cache). Without that cache
  the revive is refused with `-32602 { code: "invalid-params" }` and the workspace stays
  `Retired`.
- Delta: `changes: { archived: false, status: "Active", archivedAt: null, retiredAt: null,
  branch, revived: { reason } }` where `reason` is `"agent_activity"` (turn-start revive,
  which also carries `agentId` and `agentName`) or `"manual"`. `revived` is never present
  on an ordinary unarchive, and `autoUnarchive` is never present on a revive.
- On an agent-triggered revive the agent's transcript gets a system row and the same turn
  gets a one-turn notice that the workspace folder was purged while archived: all
  previous on-disk state (files, uncommitted changes, local git state) is gone, the agent
  is on the new branch, commits on the previous branch are kept, and conversations and
  notes were kept.
- Every other agent session in the workspace learns on its own next turn: on any revive
  (and on a manual revive, which starts no turn, for every session) the daemon records
  the same notice as pending. The session's next turn carries it once
  as a trailing `[SYSTEM NOTICE]`, after which it is cleared; the pending notice survives
  a daemon restart. The agent whose turn triggered an agent-triggered revive gets only
  that turn's notice, never a second copy.

Clients must treat `"Retired"` as an unknown-but-valid status on older builds; an older
daemon never emits it. Support is detected by the `workspace.retire` method answering
(older daemons return `-32601`).

#### Pull request workspace lookup

*(additive)* The daemon records which workspaces a pull request belongs
to, so a client can offer to open the workspace behind a PR link. Support is gated
by the server hello capability `prWorkspaceLookup: 1`; clients must not call the
method, or offer the action, without it.

**Recording.** Whenever the daemon persists a changed PR snapshot for a local
workspace (its `prUrl`, `activePullRequest` or `pullRequests` pool) or for one of its
registered git roots (§5.6), it links every PR in that snapshot to the workspace. A
PR is identified by its canonical URL without the scheme (so `http` and `https` links
match): host lowercased with a leading `www.` removed and any port kept, owner and
repository lowercased, and the number without leading zeros. Only
GitHub-form `/<owner>/<repo>/pull/<number>` URLs are recorded or recognized in this
revision; GitLab merge requests are out of scope. Each workspace gets its own link,
so several workspaces can be linked to one PR. A link keeps the time it was first
recorded (`linkedAt`); later sightings by the same workspace do not change it.
Links survive the PR leaving the pool, the workspace being archived and the git
root being unregistered, and they ride workspace transfers with their original
`linkedAt`. Deleting the workspace removes its links. Remote
workspace rows are not recorded. Recording starts with the implementing daemon
release; snapshots persisted earlier are linked only once they next change.

**`workspace.findByPullRequest`**

```jsonc
// request
{ "url": "https://github.com/intent-hq/intentd/pull/2100/files" }
// result
{
  "workspaces": [
    {
      "id": "detect-prs",
      "title": "Link PRs to workspaces",
      "archived": false,
      "linkedAt": "2026-10-18T04:40:00.000Z" // RFC 3339
    }
  ]
}
```

`PullRequestWorkspace` is `{ id: string, title: string, archived: boolean,
linkedAt: string }`. Results are ordered by `linkedAt` descending (the most recently
linked workspace first), ties broken by `id` ascending. The method is daemon-global
(no `workspaceId`) and read-only; it emits no events. A non-administrator caller
only sees workspaces it is a member of (§5.48). A missing `url`, or one that is not
a pull-request URL, is rejected with `-32602 { code: "invalid-params" }`.

#### Human authorship in workspace transfers

*10.9 contract; docs lead implementation.*

The existing export/import flow preserves historical human message authorship
through import, restart and re-export. Before export, tag previously untagged
historical human messages from trustworthy **source** provenance. Transfer the
history and its attribution; do not transfer workspace sharing configuration,
memberships, invitations, credentials or authority. This extends
[§5.48's human-message attribution](./multiplayer.md#attribution--who-wrote-a-human-message)
without changing who may export, import, send messages or access a workspace.

**Archive compatibility.** New author-preserving exports use **`formatVersion: 2`**.
Keep the existing manifest fields, archive layout, RPCs, table exclusions and
exact `creatingIntentdVersion` gate. A version-1 reader rejects version 2 at
`workspace.import.begin`, even when both daemons report the same package version;
it must not accept the archive and silently discard the authorship contract.
New readers support version-1 imports subject to the existing exact daemon-version
gate, but cannot treat a future reserved key in a version-1 archive as trusted
server attribution. Where source provenance is irrecoverable, import explicitly
unknown human history as described below. This archive format bump does not add
an RPC, capability, grant or separate JSON-RPC protocol version.

**Stored historical author.** The reserved message metadata key `humanAuthor`
contains only this safe snapshot:

```typescript
{
  login: string | null;
  displayName: string | null;
  avatarUrl: string | null;
  identity?: Identity;          // { provider, host, externalUserId }
  sourcePrincipalId?: string;   // inert source provenance, never a local binding
}
```

A valid trusted record's presence suppresses local principal lookup and workspace
fallback, including `{ login: null, displayName: null, avatarUrl: null }` for
unknown attribution. Omit `identity` when unavailable; never fabricate a forge
identity. Only the complete canonical `Identity` triple is portable person
identity. `sourcePrincipalId` is optional source-local provenance, not a lookup
key, synthetic principal, account-linking hint or source of permissions. Presence
of an arbitrary pre-upgrade client-supplied `humanAuthor` is not proof that the
record is trusted.

**Preserving supported legacy metadata.** Genuine historical human messages and
queued payloads can already contain non-object JSON metadata. Preserve that
supported history by normalizing it to an object with root `humanAuthor` and an
inert `humanAuthorOriginalMetadata` member holding the original JSON value.
Strings, numbers, booleans, arrays and JSON `null`, including nested values, remain
recoverable exactly as JSON values; do not stringify or discard them. SQL NULL
or absent metadata has no original JSON payload and need not acquire the
preservation member. This explicitly changes the root metadata type to an object;
lossless preservation means the original JSON value remains recoverable.

For example, an old import with unknown authorship and array metadata becomes:

```json
{
  "humanAuthor": { "login": null, "displayName": null, "avatarUrl": null },
  "humanAuthorOriginalMetadata": ["legacy", null, { "humanAuthor": "inert data" }]
}
```

Original object metadata keeps its unrelated keys and values; only already-reserved
attribution keys follow the existing sanitation rules. A preexisting object member
named `humanAuthorOriginalMetadata` remains inert data, unchanged. Its name or
contents are never evidence that the object was wrapped or has trusted authorship.
Never unpack it, merge it into root metadata, or use nested reserved keys as
attribution. Only root validated/server-produced `humanAuthor` controls historical
author status. The preservation member grants no identity, local binding, sender
status, queue readiness/ownership or authority. Raw live, legacy or v1 preservation
data cannot acquire trust through this name. Existing live input validation stays
in force.

Re-export preserves the normalized object and original value without another
wrapper. New readers importing valid non-object human metadata from v1 use the
same preservation member plus explicit unknown attribution when source provenance
is unavailable; such supported legacy values are not malformed author envelopes.
Malformed v2 author envelopes still fail import atomically. Queued explicit send,
failed-send restoration and re-export retain the original value alongside the
unchanged trusted snapshot. Nonhuman behavior is unchanged. This uses the existing
metadata column and format version 2; no additional migration, SQL field/table,
RPC, adoption workflow or imported permission is introduced.

**Trust boundary and upgrade.** Before activating this guarantee, one data-only
migration removes the previously unreserved `humanAuthor` key from stored message
and queued-payload metadata. Preserve text, IDs, timestamps and every unrelated
metadata key; retain existing migrations and add no table or column. The migration
does not recover an identity that was already lost. The supported `Store::open`
newer-ledger rejection is the downgrade fence: an older binary must refuse a
database with migrations it does not know, rather than reopen it and accept
unreserved author keys again.

Live sends/mutations, queue ingress, history replacement (including
`agent.replaceMessages`), legacy history import and version-1 archive ingress
sanitize or authoritatively overwrite reserved attribution metadata. Client
copies cannot establish or override trusted `humanAuthor`. Only server-produced
or validated version-2 historical snapshots enter the trusted path; a snapshot
accepted as imported history is still not proof of a current authenticated caller.
The source's trusted prior snapshot, including explicit unknown, survives future
export unchanged. The new archive version prevents an old reader from silently
accepting such snapshots; the ledger fence protects the upgraded local store.

**Source attribution.** Preserve an already recorded portable historical author
first when it is trusted, including an explicit unknown author. Otherwise preserve
the message's actual source author from its reliable creation stamp and trusted
source identity. Only an untagged historical human message may use the source
workspace's
durable `legacy_author_principal_id`, then `owner_principal_id`, resolved from
trusted source state in the **same WAL snapshot** as the exported messages.
Batch distinct principal resolutions; do not replace this with one query per
message. A stamped but unresolvable contributor stays unknown and is never
reassigned to the owner. The member who initiates export is not thereby the
author of prior messages. Neither the source's shared execution account nor the
receiving account replaces a known contributor. An ordinary source-owned legacy
workspace must tag its human history before it leaves; this requirement cannot
be skipped merely because those messages predate per-message author stamps.

Portable identity uses the canonical safe `Identity` triple
`{ provider, host, externalUserId }`. Labels are presentation; a source-local
principal ID is scoped to its source. Equal handles, equal external IDs on
different providers or canonical instances, or equal local principal strings on
different hosts do not establish the same person. An unlinked source author keeps
the known source attribution without acquiring a fabricated forge identity or a
destination principal binding.

**Unknown imported history.** An older archive may lack enough source provenance
to recover its historical human authors. Keep that history explicitly unknown
using a trusted all-null `humanAuthor` through reads, restart and later transfers.
Do not resolve an imported source principal ID against a coincidentally matching
destination principal, guess from a display handle, or use the receiving workspace
owner as the missing author. This differs from preparing a new export of an
ordinary source-owned legacy workspace: source provenance must be captured while it is still available.

**Durable round trips.** Imported attribution is durable with the message before
the workspace becomes visible. Subsequent profile changes, identity unlinking,
membership removal, restart and re-export must not rewrite an already preserved
historical author or replace explicit unknown attribution. A's original messages
remain A's after A → B → A; messages B and other contributors add later retain
their own authors. Every existing full/slim transcript read, session projection,
subscription and message echo agrees on the same historical attribution, while
ordinary local messages retain the existing batched serve-time resolution.

The imported `MessageAuthor` projection has **`principalId: null`**, with the safe
snapshot's `login`, `displayName`, `avatarUrl` and optional `identity`; do not
project `sourcePrincipalId` as a current principal. Current-local authors keep
`principalId: string`. Clients render historical human authors independently of
current membership, presence and local principal lookup. An all-null snapshot
renders an unknown human author, never the receiving owner. Historical authors
must not match an own-user/preamble/queue-author comparison against a local
principal ID. Consumers that currently require a string principal ID need to
accept this explicit historical variant; storing the metadata alone is not
sufficient for correct rendering.

Transferred comments retain their original labels and recorded safe
`authorIdentity`. Omit a foreign `authorPrincipalId` on imported comment and
latest-author projections; source provenance may be retained internally but is
not a destination binding. Do not infer it again from the safe identity, a label
or a matching destination principal. Unknown legacy comments still omit the
metadata, following §5.3.

Transferred [workspace discussions](./multiplayer.md#workspace-transfer) retain
their separate immutable `DiscussionAuthor` snapshots. Their `principalId`
remains inert source attribution and must never resolve against the destination
principal registry. Import preserves message identity and order while isolating
historical retry keys from new destination sends. Discussion history transfers
without memberships or credentials and needs no additional archive format bump.

**History is not admission.** Imported attribution does not create or link a
principal/account, add a member, authenticate a caller, grant queue ownership or
select execution credentials. Current access and live sends remain derived from
the destination's admitted caller. Copied historical fields on an ordinary send
cannot impersonate a person. Keep the existing single-snapshot export and atomic
import guarantees.

**Imported human queues.** Actual-human queued records with a trusted snapshot
and no current-local binding remain durable but are **not automatically ready**.
Drain, idle, startup, restart and recovery paths cannot deliver them automatically.
Their authorship/authorization classification is `UnknownHuman`, independently of
the preserved safe author profile. Strip or quarantine foreign `fromPrincipalId`
stamps; never resolve them locally or fall back to the receiving owner. The
[shared queue read policy](./agents.md#shared-pending-human-queue) makes these
entries visible to authorized workspace participants. Missing local authorship
grants no edit or merge authority and does not release their delivery hold.

The current destination host owner may explicitly send the unchanged captured
content with `agent.sendQueuedMessageNow`. Removal with
`agent.removeQueuedMessage` follows the shared queue's workspace-owner or
host-owner moderation rule. Existing author-only editing restrictions remain.
An explicit send requires affirmative current destination-owner authorization
**inside the existing atomic queue pop**, alongside normal admission and current
role/credential revalidation. Absence of a per-entry gate is not authorization:
agent, daemon, unbound and automatic paths cannot bypass the imported-human rule
merely because that gate is `None`. Runtime-manager and store-only paths enforce
the same rule. Failed-send restoration and retry preserve the complete entry and
its original `humanAuthor`, without losing content or restamping it as the owner.
Current-local and nonhuman queues retain their normal behavior. No new RPC,
expiring hold, timer or queue-adoption workflow is introduced.

Only historical human messages receive source-human attribution. Do not relabel
assistant, tool or system rows, or agent/automatic-origin messages, as human.
Message content and other recorded authors remain unchanged. This transfer-scoped
source tagging does not authorize guessing or mass-backfilling unknown legacy
[comment authors (§5.3)](./notes-tasks.md#qualified-human-comment-attribution-109-additive-docs-lead-implementation).

#### Plain-folder workspaces

*(Additive, protocol 15.3.)* A **plain-folder** workspace works directly in an ordinary
folder with no git repository, no checkout and no forge. Clients request it explicitly at
create time. The daemon accepts the option regardless of any client Labs setting.

**Row field.** `Workspace.plainFolder?: boolean` is `true` on a plain-folder workspace and
**omitted** otherwise (omitted = `false`, presence-detected). It is the single source of
truth for the mode: clients and the daemon read this field and never infer the mode from
the folder's contents, `checkoutMode`, `worktreePath` or `skipWorktree`.

- It is set only by `workspace.create` and never changes afterwards. It stays `true` if a
  `.git` directory later appears in the folder; there is no conversion to a git workspace.
- `workspace.update` never writes it: an update carrying a `plainFolder` key is rejected
  with `-32602 { code: "invalid-params" }` and nothing is written. Because the value never
  changes, `workspace:updated` has no `plainFolder` change key.
- It is carried on every `Workspace` payload, including `workspace:created`, list rows and
  the lite `workspace.subscribe` projection (it is not a detail-only field).
- The folder path is `repositoryPath`. A plain-folder row omits `worktreePath`,
  `checkoutMode`, `baseRef`, `baseCommitSha`, `remote` and every pull-request field; the
  daemon never stores the user's folder as `worktreePath`.
- `branch` is always serialized as the empty string `""` on a plain-folder row (as on the
  virtual Chief workspace), so `branch` stays a required string. Clients must key
  plain-folder behavior on `plainFolder`, never on an empty or missing `branch`.
- Agents run with the folder as their working directory. The MCP
  `ws.workspace.details()` result omits `branch`.

**Create option.** `workspace.create` accepts `plainFolder?: boolean`. Only `true`
selects the mode; `false` or omitted keeps today's behavior. `repositoryPath` is required
and names either:

- an **existing folder** that is not a git repository: the daemon creates only the row
  and leaves the folder's contents untouched; or
- a **new folder** that does not exist yet: the daemon creates that one directory with no
  `.git` (its parent must already exist), then creates the row.

The request is rejected with `-32602`, before any side effect (see "Pre-side-effect
validation"), when:

- it also sets a git-only option — `githubUrl`, `repositoryCheckout`, `clonePath`,
  `isNewRepo: true`, `baseRef`, `branch`, `worktreePath` or `isRemote: true` —
  `{ code: "invalid-params" }` with a message naming the option;
- it carries a pr-kind `contextLinks` entry, which would make the create PR-aware and
  derive `branch` / `baseRef` and PR fields from the forge — `{ code: "invalid-params" }`;
  issue-kind links are accepted and persisted as for any create;
- `repositoryPath` is missing — `{ code: "invalid-params" }`;
- the path cannot hold a plain folder —
  `{ code: "plain-folder-path-rejected", reason, path }`, where `reason` is one of:
  - `"inside-git-repo"`: the folder (or, for a new folder, its parent) is a git
    repository or inside one; `repositoryRoot` names that repository's top level;
  - `"inside-workspaces-root"`: the path is the daemon workspaces root
    (`$INTENTD_WORKSPACES_DIR`, else `~/intent/workspaces`) or inside it;
  - `"contains-workspaces-root"`: the folder contains a daemon workspaces root — the
    daemon workspaces root above or the configured `workspace.worktreesLocation` (§5.12) —
    for example the user's home folder;
  - `"not-a-directory"`: the path exists and is not a directory;
  - `"parent-missing"`: the path does not exist and neither does its parent.

`reason` is open: clients show `message` for an unknown value. The rest of the create
contract is unchanged: the spec note is seeded, `initialAgent` and `progressId` work as
for any create, and `workspace:created` carries the row. A request **without**
`plainFolder` on a non-git `repositoryPath` keeps its existing behavior; this option does
not relax the client guard against accidental non-git creates.

**The folder is never deleted, moved or modified by Intent.**

- `workspace.delete`, `workspace.archive` and the automatic archive remove or update only
  database rows; the folder and its files are left as they are.
- `workspace.retire` (manual **Purge workspace folder**) is refused with
  `-32602 { code: "retire-unsupported", plainFolder: true }` and the message
  `workspace.retire is not available in plain-folder workspaces`; nothing changes. The
  automatic purge skips plain-folder workspaces.

**Plain-folder error.** An operation that needs git or a forge, called for a plain-folder
workspace, fails with `-32602 { code: "plain-folder-unsupported", operation }` and the
message `<operation> is not available in plain-folder workspaces`; nothing changes.
`operation` names the refused method or binding. It applies to the agent MCP bindings `ws.git.*`, `ws.pr.*`, `ws.mr.*` and
`ws.workspace.proposeSibling`, which are also left out of the `workspace_api` tool
description and `ws.help` output in these workspaces.

The same refusal, with `operation` set to the method name, applies to these JSON-RPC
methods when their target workspace is a plain folder:

- `accept-changes.addRemote`, `accept-changes.execute`, `accept-changes.mergePR`,
  `accept-changes.prepare`, `accept-changes.reconcile`, `accept-changes.release`;
- `git.agentCommit`, `git.checkoutBranch`, `git.createBranch`, `git.discard`,
  `git.fetch`, `git.push`, `git.removeLockFile`, `git.renameBranch`, `git.stage`,
  `git.stageHunk`, `git.unstage`, `git.unstageHunk`;
- `file-tracking.stage`, `file-tracking.unstage`;
- `pr.refresh`.

Read-only git methods are not refused; they answer as they do for any folder without a
repository.

**Events.** The daemon runs no git status refresh, git metadata watcher, auto-commit, PR
monitoring or automatic PR refresh for a plain-folder workspace, so it never emits
`changes:*`, `git:*`, `gitRoot:*`, `pr:*` or `prMonitor:*` events for it. `file:*`,
`task:*`, `note:*`, `agent:*` and `workspace:*` events are unchanged (§6.5).

**Support detection.** Clients send `plainFolder` only to a daemon whose
`protocolVersion` is at least `15.3`; an older daemon ignores the unknown option and would
fall back to its legacy non-git create path.

#### Workspace lineage

*(Additive; `server.capabilities.workspaceLineage: 1`.)* A workspace can record the
workspace it started from, its **parent**. Lineage lets agents in a parent and its
children read and message each other, and lets **siblings** (other children of the same
visible parent) read each other ([`ws.crossWorkspace.*`](./misc-namespaces.md#lineage-access));
it also lets clients show related workspaces together. Agents see the parent, children
and siblings in `ws.workspace.details()` as `parent`, `children` and `siblings`.

**Row field.** `Workspace.parentWorkspaceId?: string` names the parent. It is omitted
when the workspace has no parent (presence-detected) and is carried on every `Workspace`
payload, including `workspace:created`, list rows and the lite `workspace.subscribe`
projection. A workspace has at most one parent and any number of **children** (the
workspaces whose `parentWorkspaceId` names it). Clients find children by scanning the
rows they already hold; there is no children field.

- It is set only by `workspace.create` and never changes afterwards. `workspace.update`
  never writes it: an update carrying a `parentWorkspaceId` key is rejected with
  `-32602 { code: "invalid-params" }` and nothing is written, and `workspace:updated`
  has no `parentWorkspaceId` change key.
- Deleting a parent does not change its children. Their `parentWorkspaceId` keeps the
  deleted id, and clients and agents treat an id that names no visible workspace as no
  parent. An archived or retired parent stays a parent.
- Lineage does not change checkout, branch, notes or agents: a child is an ordinary
  workspace. Workspace transfer does not carry lineage.

**Create option.** `workspace.create` accepts `parentWorkspaceId?: string`. An omitted or
`null` value creates a workspace without a parent. Validated before any side effect:

- a value that is not a non-blank string is `-32602 { code: "invalid-params" }`;
- an id that names no workspace, a deleted workspace, a hidden home record, or a
  workspace the caller is not a member of is
  `-32602 { code: "parent-workspace-not-found", parentWorkspaceId }` (one code for all
  cases, so membership stays private, as for `workspace.get`);
- the virtual Assistant workspace id is ignored: the user never sees that workspace, so
  the workspace is created without a parent and no error is returned.

The parent may be in any status and any repository, and may be a plain-folder workspace.
An idempotent replay returns the stored workspace with its stored parent, even when that
parent has since been deleted or is no longer visible to the caller.

**Proposals.** `ws.workspace.proposeSibling` puts the proposing workspace's id in the
card's `payload.params.parentWorkspaceId`; its base ref rules are unchanged. Applying the
card (client Apply or `ws.workspace.applyProposal`) therefore records the proposer as the
parent.

**Support detection.** Clients send `parentWorkspaceId` only when
`server.capabilities.workspaceLineage` is exactly `1`. An older daemon ignores the unknown
option and creates a workspace without a parent.

#### Local folders on an orchestrator

*(Behavior change on orchestrators only; no wire-shape change.)* An
[orchestrator](./nodes.md#orchestrator-mode) is a server: users do not pick or make
folders on its disk. On an orchestrator, `workspace.create` is refused with `-32003`,
`data: { code: "orchestrator-mode" }` and the message `New workspaces on an
orchestrator use a GitHub or GitLab repository`, before any side effect, when the
request, with or without `githubUrl` or `repositoryCheckout`:

- sets `plainFolder: true` or `isNewRepo: true`;
- sets a non-blank `clonePath`, `worktreePath` or legacy `path` (a caller-chosen
  location on the orchestrator's disk); or
- sets `repositoryPath` to a path that is neither exactly the `repositoryPath` of an
  existing git workspace row nor inside the daemon's repository cache. Archived rows
  count; deleted rows, rows pending deletion and plain-folder rows do not.

Path rules: the check runs after the `~` expansion `workspace.create` applies. A path
that exists is compared after canonicalization (symlinks resolved). A path that does
not exist is resolved like the kernel would: its nearest existing ancestor is
canonicalized and the remaining segments are applied, so a symlink inside the cache
cannot lead outside it. Such a path can only match the cache. When the resolution is
uncertain, or the path matches nothing, the request is refused with
`orchestrator-mode` (not a filesystem error). A folder inside an existing workspace's `repositoryPath` does not
match. The check runs no git command.

A `githubUrl` create without a path (the daemon clones into its cache), a
`repositoryCheckout` create, and a create from the `repositoryPath` of an existing
workspace (a sibling or an applied proposal) work as before. Regular and
node daemons do not change. Clients hide the folder sources on an orchestrator
(`client.hello` `server.daemonMode: "orchestrator"`) and offer GitHub or GitLab only.

#### GitLab project checkout

**Additive contract, protocol 13.5.** `workspace.create` accepts optional
`repositoryCheckout` under the
[`gitlabCheckout: 1` contract](repository-checkout.md#warming-and-exact-checkout).
It contains the original `checkoutId` and `revision`, full `projectPath`, exact
selected `branch` and `commitSha`, and `mode: "direct" | "cached"`. It is mutually
exclusive with `clonePath`, `githubUrl`, `repositoryPath`, `repositoryOwner`,
`repositoryName`, `worktreePath`, `baseRef`, `baseCommitSha`, `remote` and `path`.
Setting `isRemote`, `isNewRepo` or `skipIsolation` to `true` is also refused;
`skipWorktree` remains the alias for `skipIsolation`. The selection is not a
caller-provided clone URL or a workspace authorization placeholder.

`scope` remains permitted workspace metadata. Optional top-level `branch` names
the new **local workspace branch** and must be a valid Git branch name. It does
not override `repositoryCheckout.branch` or `repositoryCheckout.commitSha`:
the local branch starts at that exact selected commit. Omit it to use the
existing workspace branch-naming behavior. `environmentConfig` is not a field
of this create contract.

Both modes must check out the commit selected from the source branch or refuse.
An unavailable default never becomes an assumed `main`/`master`; a merge-request
URL selects its target project and chosen or actual default branch, not the
source fork/head.
The daemon revalidates original host/caller/socket and repository-connection
authority before native creation. A warmed cache is not an authorization grant;
known denial or retired credentials prevent using private cached branches and
contents, including late work from a previous account.

Existing workspace metadata, initial-agent and progress behavior remains part of
creation. Show failures without declaring an incomplete checkout ready. Existing
GitHub PR-aware creation and local/SSH paths retain their own semantics; the
GitHub cache behavior above does not authorize the new GitLab selection path.

#### Repository context

| Method | Params | Result |
| --- | --- | --- |
| workspace.repositoryContext.capture | workspaceId, gitRootId? | Original connection's read lifetime, scope, coverage and retirement cursor |
| workspace.repositoryContext | workspaceId, gitRootId?, repositoryLifetimeId | RepositoryContext |
| workspace.repositoryContext.release | workspaceId, gitRootId?, repositoryLifetimeId | {released: true} |

**Additive contract.** Detect
[`server.capabilities.repositoryContext: 1`](client-hello.md#repository-context-capability)
on the original physical connection before using it.

These three operations read authorized local repository facts without an Agent,
MCP session, selected forge or provider login. They do not create a workspace,
persist a selection, authorize provider calls, or prepare/execute writes.

- **Capture:** `workspace.repositoryContext.capture` takes
  `{workspaceId, gitRootId?}` and returns
  `{lifetimeId, scope, coverage, retirementSequence, expiresAfterMs}`.
- **Read:** `workspace.repositoryContext` takes
  `{workspaceId, gitRootId?, repositoryLifetimeId}` and returns the existing
  `RepositoryContext` shape below, with no response wrapper.
- **Release:** `workspace.repositoryContext.release` takes the same bound
  parameters as read and returns `{released: true}`.

`workspaceId`, `gitRootId` and `repositoryLifetimeId` are strings; the first and
last are required for read/release. All three parameter objects reject unknown
fields. Omitted or `null` `gitRootId` means workspace inventory; a present string
selects one stored registered root belonging to that workspace. Read/release must
keep the captured workspace and root filter. IDs identify lookups and invalidation;
they are not caller-supplied authority, filesystem paths, or transferable grants.

The lifetime belongs only to the physical connection on which capture ran.
Matching bearer, principal, logical `clientId`, workspace/root IDs or daemon name
on another connection cannot reuse it. Release of a missing/expired reference is
idempotent on a usable original feed and never releases another connection's
reference. An unavailable original feed still refuses the call.

For example, a capture and its response on one connection:

```json
{"jsonrpc":"2.0","id":101,"method":"workspace.repositoryContext.capture","params":{"workspaceId":"ws-example"}}
```

```json
{"jsonrpc":"2.0","id":101,"result":{"lifetimeId":"lease-example","scope":{"daemonId":"daemon-example","authorityScopeId":"scope-example","authorityGeneration":"1"},"coverage":{"kind":"workspaceInventory","workspaceId":"ws-example"},"retirementSequence":"0","expiresAfterMs":300000}}
```

Coverage is exactly one of `{kind: "workspaceInventory", workspaceId}` (the
primary root plus the actual registered-root inventory) or
`{kind: "registeredRoot", workspaceId, gitRootId}` (one exact stored root).
Submitted and returned IDs must agree. Coverage permits only this local context
read; it grants neither provider access nor writes. It is distinct from a response
root's identity, whose `kind` is `"primary"` or `"registered"`.

**Unchanged response types.** The notation below describes JSON objects; `?`
means an optional field is omitted when unavailable, never replaced with `null`.
Arrays remain arrays, including when empty. `decimal` means a canonical unsigned
64-bit decimal **string** (`"0"` through `"18446744073709551615"`), not a JSON
number, signed value or zero-padded spelling.

```text
RepositoryContext = {revision: Revision, scope: ExecutionScope, roots: RootContext[]}
Revision = {epoch: string, sequence: decimal}
ExecutionScope = {daemonId: string, authorityScopeId: string, authorityGeneration: decimal}
RootContext = {root: RootId, branch?: string, headSha?: string,
               remotes: Remote[], targets: TargetContext[], reviewSelection: Selection}
RootId = {workspaceId: string, kind: "primary"}
       | {workspaceId: string, kind: "registered", gitRootId: string}
Remote = {name: string, fetch: Endpoint[], push: Endpoint[]}
Endpoint = {url: string, resolution: EndpointResolution}
EndpointResolution = {state: "resolved", target: Target}
                   | {state: "unresolved", reason: "unknown-instance" | "unsupported-transport"
                                                | "ambiguous-mapping" | "invalid-remote"}
Target = {provider: "github" | "gitlab", instanceBaseUrl: string, projectPath: string}
TargetContext = {target: Target, providerProjectId?: string, connection?: ConnectionScope,
                 availability: "connected" | "disconnected" | "disabled" | "unsupported" | "unknown",
                 capabilities: Capability[]}
ConnectionScope = {connectionId: string, accountId: string, connectionGeneration: decimal}
Capability = {operation: "read-review" | "read-issue" | "create-review" | "clone" | "fetch" | "push",
              state: "available" | "unavailable" | "unknown"}
Selection = {saved: SavedSelection, noRemotes: boolean, outcome: SelectionOutcome}
SavedSelection = {mode: "automatic"}
               | {mode: "explicit-remote", remoteName: string}
               | {mode: "migrated-canonical", target: Target, provenance: HistoricalProvenance}
               | {mode: "unresolved-historical", source?: HistoricalSource, recordId?: string}
HistoricalSource = "workspace-metadata" | "registered-root-metadata"
HistoricalProvenance = {source: HistoricalSource, recordId: string,
                       resolverVersion: string, evidenceId: string}
SelectionOutcome = {state: "resolved", target: Target,
                    source: "automatic" | "explicit-call" | "explicit-remote" | "migrated-canonical"}
                 | {state: "selection-required", reason: "ambiguous-targets" | "unresolved-candidates"
                                                       | "missing-selected-remote" | "unresolved-historical-choice"}
                 | {state: "repository-unavailable", reason: "no-remote", selectionRequired: boolean}
```

Target identity includes provider, logical instance base URL (including effective
port and installation prefix), and the provider's canonical project path, without
client case folding or namespace truncation. `providerProjectId` is optional
corroboration, not a replacement identity. Remote URLs are sanitized. Unresolved
endpoints remain visible; only fetch destinations participate in implicit target
selection. Neither push destinations nor a remote named `origin` establish intent.
`unresolved-historical` retains only the source/record facts actually known; missing
facts remain omitted. A new, renamed or uniquely matching remote does not repair
that history. `unknown` availability/capability is not evidence of absence or denial.
The full DTO permits the variants above; an individual context need not populate
every optional field or establish any operation as available.

The epoch in a native context revision is its captured `lifetimeId`. The first
observation has sequence `"1"`; identical observations retain it. Changed original
observations retire that lease rather than refreshing its authority. Compare
revision sequences only within equal execution scopes and epochs. Scope generations,
connection generations, revisions and retirement cursors preserve all integer bits;
IDs, counters and the numeric `expiresAfterMs: 300000` are not permission.

A read of a local repository with no remotes can return:

```json
{"jsonrpc":"2.0","id":102,"method":"workspace.repositoryContext","params":{"workspaceId":"ws-example","repositoryLifetimeId":"lease-example"}}
```

```json
{"jsonrpc":"2.0","id":102,"result":{"revision":{"epoch":"lease-example","sequence":"1"},"scope":{"daemonId":"daemon-example","authorityScopeId":"scope-example","authorityGeneration":"1"},"roots":[{"root":{"workspaceId":"ws-example","kind":"primary"},"branch":"main","remotes":[],"targets":[],"reviewSelection":{"saved":{"mode":"automatic"},"noRemotes":true,"outcome":{"state":"repository-unavailable","reason":"no-remote","selectionRequired":false}}}]}}
```

**Permissions and final validation.** Local facts use the durable workspace member
check: a host Owner is admitted; a host Member can read an existing ordinary
workspace but not the Chief workspace; a Guest needs an existing workspace grant.
Host account/connection metadata additionally requires the original native
administrator role. Non-administrators receive authorized local facts with that
identity omitted and availability/capabilities `"unknown"` where no separately
authorized fact exists. This path does not call `sourceControl.authStatus` or make
provider requests. Capturing no account metadata cannot acquire it later.

The server validates the original caller/credential, durable membership, stored
root/selection, local Git, settings and captured connection facts at entry and at
the consuming reply. Stale or busy captured facts refuse delivery; a delayed
notification does not bypass those checks. Unavailable, retired, foreign or final
refusals use the sanitized error below. Strict malformed parameters use `-32602`;
other transport/error handling remains as described in [Errors](../09-error-codes.md).

```json
{"jsonrpc":"2.0","id":102,"error":{"code":-32003,"message":"Forbidden","data":{"code":"forbidden","detail":"Repository context unavailable"}}}
```

**Finite limits.** Per original connection: 64 outstanding leases, 128 inventory
roots including primary, 64 queued retirement notices, and two owned local blocking
jobs. Each lease permits 64 sequential reads; concurrent reads are refused. Lease
expiry is 300 seconds; acquisition has a 5-second deadline; read and final validation
have 10-second deadlines each; a queued frame expires after 15 seconds before
service execution; control-notice send has a 5-second deadline. These are resource
and rejection bounds. Canceled acquisition does not publish a late lease, and
cancellation does not mean a running blocking Git worker has stopped or released
its locks.

Follow the [original-connection client ordering](../10-thin-client.md#repository-context-lifecycle)
and [private retirement notice](../06-events.md#private-repository-context-retirement),
including reconciliation while capture awaits. Release uses that same connection:

```json
{"jsonrpc":"2.0","id":103,"method":"workspace.repositoryContext.release","params":{"workspaceId":"ws-example","repositoryLifetimeId":"lease-example"}}
```

```json
{"jsonrpc":"2.0","id":103,"result":{"released":true}}
```

#### Repository selection

| Method | Params | Result |
| --- | --- | --- |
| workspace.repositorySelection.capture | workspaceId, gitRootId? | SelectionCapture |
| workspace.repositorySelection.save | workspaceId, gitRootId?, selectionId, choice | SelectionAttempt |
| workspace.repositorySelection.reset | workspaceId, gitRootId?, selectionId | SelectionAttempt |
| workspace.repositorySelection.reconcile | workspaceId, gitRootId?, selectionId | Original SelectionAttempt, without another write |
| workspace.repositorySelection.release | workspaceId, gitRootId?, selectionId | {released: true} |

**Additive contract.** Detect
[`server.capabilities.repositorySelection: 1`](client-hello.md#repository-selection-capability)
on the original confirmed physical connection before use. Availability and permission must be checked on that connection.

These operations persist local Intent selection intent. They do not edit Git,
authorize provider calls or repository reads, or prepare/create a review. A
repository context read lease or inventory result is not selection write authority.
The native Wire connection owns the editing operation; Agent, MCP and Daemon
callers cannot enter it.

- **Capture:** `workspace.repositorySelection.capture` takes
  `{workspaceId, gitRootId?}` and returns `SelectionCapture` below.
- **Save:** `workspace.repositorySelection.save` takes
  `{workspaceId, gitRootId?, selectionId, choice}` and returns `SelectionAttempt`.
- **Reset:** `workspace.repositorySelection.reset` takes
  `{workspaceId, gitRootId?, selectionId}` and returns `SelectionAttempt`.
- **Reconcile:** `workspace.repositorySelection.reconcile` takes the same bound
  parameters as reset and returns the original `SelectionAttempt` without writing.
- **Release:** `workspace.repositorySelection.release` takes the same bound
  parameters and returns `{released: true}`.

All parameter objects reject unknown fields. `workspaceId`, `gitRootId` and
`selectionId` are strings; workspace and selection IDs are required except that
capture has no selection ID. Omitted or `null` `gitRootId` means **exactly Primary**,
not the workspace inventory used by context capture. A present string selects the
registered root in that workspace. Later calls must keep the captured workspace,
root and selection ID. Paths, caller/scope fields, revisions and client-created
snapshots are not accepted as authority parameters. A matching bearer, logical
`clientId` or root on another socket cannot adopt the operation.

Save accepts only `{mode: "automatic"}` or
`{mode: "explicit-remote", remoteName: string}`. The remote name must be nonempty,
at most 1024 UTF-8 bytes, already trimmed and contain no control characters. It need
not currently exist in Git; this operation neither executes Git nor infers a target
from a remote name. Reset has its own method. Historical/migrated saved forms are
read observations, not new write choices.

**Response shapes.** The following notation describes JSON. `decimal` is a
canonical unsigned 64-bit decimal **string**, preserving values through
`"18446744073709551615"`; compare without JavaScript `Number` rounding. The expiry
is instead the JSON number `300000`. `ExecutionScope`, `RootId` and `SavedSelection`
are the unchanged types defined in the repository context section above.

```text
SelectionCapture = {selectionId: string, scope: ExecutionScope, root: RootId,
                    snapshot: SelectionSnapshot, retirementSequence: decimal,
                    expiresAfterMs: 300000}
SelectionSnapshot = {root: RootId, rootIncarnation: decimal,
                     selectionRevision: decimal, selection: StoredSelection}
StoredSelection = {kind: "neverSaved"}
                | {kind: "reset"}
                | {kind: "saved", value: SavedSelection}
SelectionAttempt = {selectionId: string, root: RootId, attempt: AttemptState}
AttemptState = {status: "notStarted"}
             | {status: "pending"}
             | {status: "settled", receipt: SelectionReceipt}
SelectionReceipt = {result: SelectionResult, persistence: SelectionPersistence}
SelectionResult = {kind: "applied" | "unchanged" | "conflict", snapshot: SelectionSnapshot}
                | {kind: "missingRoot"}
                | {kind: "failed", code: SelectionFailure}
SelectionFailure = "admission-retired" | "authority-unavailable"
                 | "storage-failed" | "completion-unobserved"
SelectionPersistence = {kind: "notAttempted"}
                     | {kind: "noEffect"}
                     | {kind: "committed", selectionRevision: decimal}
                     | {kind: "unknown"}
```

Never saved, explicit reset and saved Automatic are distinct states. This Store
projects saved Automatic, explicit remote or unresolved historical intent; it does
not manufacture the existing DTO's `migrated-canonical` variant. Unresolved history
retains only known `source` and `recordId`; unknown fields are omitted, not `null`.
The source tags remain `workspace-metadata` and `registered-root-metadata`. No
remote discovery, rename or unique match repairs historical intent automatically.

Core's public `RepositorySelectionSnapshot` is a serializable observation. Store's
same-named type is a separate private, nonclone, nonserializable owner of the
original compare-and-set snapshot. Clients cannot reconstruct it from the public
fields. The public Rust connection carrier `capture_selection` returns
`Option<Arc<dyn RepositoryReadRequestScope>>`, defaulting to `None`; unsupported
owners cannot supply admission. Boxing a settled receipt adds no JSON wrapper.

A capture of Primary on one original connection:

```json
{"jsonrpc":"2.0","id":201,"method":"workspace.repositorySelection.capture","params":{"workspaceId":"ws-example"}}
```

```json
{"jsonrpc":"2.0","id":201,"result":{"selectionId":"selection-example","scope":{"daemonId":"daemon-example","authorityScopeId":"scope-example","authorityGeneration":"1"},"root":{"workspaceId":"ws-example","kind":"primary"},"snapshot":{"root":{"workspaceId":"ws-example","kind":"primary"},"rootIncarnation":"1","selectionRevision":"1","selection":{"kind":"neverSaved"}},"retirementSequence":"0","expiresAfterMs":300000}}
```

For a registered root, capture includes `gitRootId: "root-example"`; both returned
root objects then have this shape, and later calls retain that same `gitRootId`:

```json
{"workspaceId":"ws-example","kind":"registered","gitRootId":"root-example"}
```

**One original command and its receipt.** Capture the server editing snapshot
**before user confirmation**, on the connection/root used for later calls. Never
silently replace an older edit with a fresh capture. Save or reset claims one
immutable command synchronously before queueing. Identical repeats only observe
its original pending/settled attempt and consume the observation budget; a changed
command is invalid. A conflict consumes that operation and requires a fresh
explicit user action, not automatic recapture or replay.

`result` and `persistence` describe independent facts. Applied, unchanged and
conflict carry the snapshot from that historical attempt, not a promise about the
current saved selection. `noEffect` requires an observed no-write/rollback
completion. Failed projection or settlement may coexist with committed persistence,
and unknown persistence is never proof of rollback. For example, a retained receipt
can truthfully report:

```json
{"jsonrpc":"2.0","id":202,"result":{"selectionId":"selection-example","root":{"workspaceId":"ws-example","kind":"primary"},"attempt":{"status":"settled","receipt":{"result":{"kind":"failed","code":"completion-unobserved"},"persistence":{"kind":"committed","selectionRevision":"9007199254740993"}}}}}
```

Reconcile observes only the original socket's retained operation under its current
disclosure checks. It never writes, revives admission or discovers a receipt on a
replacement connection. Preserve known receipts independently of whether current
UI state may apply them. Loss of the original socket/process before a known receipt
remains uncertain: reading current selection after reconnect is not reconciliation.
No durable cross-connection receipt lookup is promised.

Release is idempotent original-reference retirement on a usable original feed.
It does not cancel an admitted Store worker or erase its pending/retained receipt.
An unavailable original feed still refuses. A canceled or timed-out waiter cannot
replace the admitted worker; its capacity stays charged until actual completion,
including after socket loss. Release late capture results only through their
original connection, never through the client's newly selected host.

**Permissions and final disclosure.** The unchanged workspace-manager policy
admits a host Owner; a host Member on ordinary non-chief workspaces; or a Guest
with the actual workspace Owner role, not Collaborator. Durable original Wire,
caller/credential and root authority checks also apply. Read/inventory permission
does not authorize this write. Authority is compared before acquisition/mutation
and inside both Store comparison transactions. Selection invalidation does not
retire the operation's own write authority; unrelated root, permission, database
or credential retirement does.

Final reply disclosure separately rechecks original authority and root incarnation
at the consuming output slot. A committed effect does not guarantee that the
receipt may still be disclosed. An RPC error, timeout or later retirement cannot
rewrite a known commit as rollback. Follow the
[client ordering and uncertainty rules](../10-thin-client.md#repository-selection-lifecycle)
and the [private retirement feed](../06-events.md#private-repository-selection-retirement).

Malformed strict parameters or a changed command use `-32602` with
`data.code: "invalid-params"`. Existing workspace non-disclosure uses `-32602`
with `data.code: "not-found"`. Unavailable, retired, foreign-ownership or capacity
refusals use the sanitized envelope below; sanitized receipt failure codes remain
result data and contain no raw Store/SQL/provider diagnostics.

```json
{"jsonrpc":"2.0","id":203,"error":{"code":-32003,"message":"Forbidden","data":{"code":"forbidden","detail":"Repository selection unavailable"}}}
```

**Finite limits.** There are 64 retained records per original connection, 256 per
Services instance and two actual Store workers per Services instance. Each handle
permits one client operation in flight and at most 64 reconcile/identical-repeat
observations. Capture has a 5-second deadline, queued frames a 15-second lifetime,
and admission/final checks 10-second deadlines. An unclaimed handle lasts 300
seconds; a settled receipt is retained for 300 seconds from original settlement,
without renewal. The private notice queue holds 64 notices and forwarding has a
5-second timeout. Incomplete workers retain charged capacity beyond ordinary
expiry; the server refuses new work instead of forgetting an unfinished effect.

### 5.23 Usage metrics — `workspace.getTokenUsage`

The backend owns token/credit **usage accounting**. Usage is sourced **live from ACP**: at the end
of each prompt turn, the `PromptResponse.usage` report (via the agent-client-protocol
`unstable_end_turn_token_usage` feature flag) carries the session's **cumulative** counters; the
daemon persists that snapshot per session with **REPLACE semantics** (each report replaces the
session's previous snapshot — reports are never summed), mapping ACP `cachedReadTokens` →
`cacheReadTokens` and `cachedWriteTokens` → `cacheCreationTokens`, then immediately re-aggregates
per agent and per model and writes the durable `tokenUsage` field on the `Workspace`. The
turn-end bookkeeping is **detached** from the turn itself — it never delays the terminal
`agent:stream:end`, and bookkeeping for the same agent is ordered across turns — so a client
reading `workspace.getTokenUsage` immediately after `agent:stream:end` may briefly see the
previous tally; rely on `workspace:tokenUsage-changed` (§6.5) to observe the update.
**Usage survives ACP session recreation:** when a `session/load` → `session/new` ACP session
recreate swaps in a fresh ACP session id — whether via the resume-impossible fallback (a failed
`session/load`), `agent.editAndRegenerate`'s forced recreate, or the `agent.retry`
poisoned-session recreate ([monorepo#940](https://github.com/intent-hq/monorepo/issues/940)) —
the outgoing session's
cumulative snapshot is folded into a daemon-internal per-agent **baseline** (saturating sum) and
the snapshot is cleared, atomically with the id swap — the recreated session's cumulative reports
restart from zero, so per-agent effective totals are **baseline + snapshot**. The baseline is
internal accounting only (never on the wire; `TokenUsage` shapes are unchanged), and the legacy
per-message **message-sum fallback** applies only when both baseline and snapshot are absent. A
daemon-internal periodic **scan** (300 s cadence) is demoted to a **reconciliation fallback** for
sessions the live path cannot see (providers without end-of-turn usage reports / legacy
per-message metadata); a reconciliation recount that comes back all-zero **never regresses** a
stored non-zero live tally to zero **while agent-session rows still exist** (the racing-sweep
guard). When the workspace has no sessions left (all deleted), an all-zero recount is legitimate
and writes through — clients must not assume `tokenUsage` can never drop back to zero. Only the
**read** and its change event cross the wire —
neither the live update nor the scan has an RPC (§6.8). `workspace.getTokenUsage` requires
`workspaceId`.

**`tokenUsage` is served exclusively via `workspace.getTokenUsage` + `workspace:tokenUsage-changed`**
(list paths since [intent-hq/intentd#1359](https://github.com/intent-hq/intentd/pull/1359),
[monorepo#3041](https://github.com/intent-hq/monorepo/issues/3041); extended to `workspace.get`
and workspace mutation responses to keep `workspace.get` bounded): although the tally is
persisted on the `Workspace` row, `workspace.list`, lite `workspace.subscribe` seq-0 snapshot
rows (§6.9), `workspace.get`, and workspace mutation responses **never serve** `tokenUsage` —
the field is optional (`skip_serializing_if`), so it is simply absent (never `null`), following
the v4.2 `diskUsage` precedent. Clients that need usage read `workspace.getTokenUsage` +
`workspace:tokenUsage-changed` (the FE already did exclusively this — no row consumer read
`Workspace.tokenUsage`). The full set of omissions and caps is tabulated under **List-row
slimming** in the `Workspace` payload notes above.

| Method | Params | Result |
| --- | --- | --- |
| workspace.getTokenUsage | workspaceId (req) | { tokenUsage: TokenUsage } — -32602 if the workspace is not found |

**TokenUsage** — `{ byAgentId: { [agentId]: TokenUsageTotals }, totals: TokenUsageTotals,
byModel: { [modelName]: TokenUsageTotals }, byAgentModel?: TokenUsageCrossFilterRow[],
agentNames?: { [agentId]: string }, lastScanAt: string | null }`, where
**TokenUsageTotals** is the consumption counters plus an optional cost —
`{ inputTokens, outputTokens, cacheReadTokens, cacheCreationTokens, thoughtTokens?,
cost?: { amount: number, currency: string } }`. `byAgentId` keys are `agent-{uuid}` (plus the
synthetic `"other"` rollup key when capped); `byModel` keys are the effective model name
(`"unknown"` fallback); `lastScanAt` is the RFC-3339 timestamp of the last committed
materialization by end-of-turn usage accounting or the reconciliation pass (`null` before the
first). Updated values are pushed via transient `workspace:tokenUsage-changed` (§6.5).

**Per-agent bounding.** To keep both `workspace.getTokenUsage` and `workspace:tokenUsage-changed`
bounded regardless of how many sessions a workspace accumulates, per-agent maps (`byAgentId`,
`byAgentModel`, `agentNames`) retain at most **50** individual agents (`TOKEN_USAGE_MAX_AGENTS`).
When a workspace exceeds 50 sessions, all-zero, cost-less, message-less sessions are dropped
first; if more than 50 active agents remain, the top 50 by processed tokens are kept and all
remaining active agents are rolled into the single synthetic `"other"` key in `byAgentId`,
per-model `"other"` rows in `byAgentModel`, and `"Other (N agents)"` in `agentNames`. `totals`,
`byModel`, and cross-filter reductions remain exact. Pre-upgrade oversized rows are bounded on
read as well.

**Additive agent names** *(additive, [intent-hq/intent#7334](https://github.com/intent-hq/intent/pull/7334))*.
`agentNames` maps an `agentId` to that agent session's display name, so a client can label
every usage row, including retired agents, delegated agents it has not loaded, and agents in
their delete grace window. Its keys are a subset of the `byAgentId` keys: only agents whose
`byAgentId` bucket reports usage (a non-zero counter or a cost) are named. A session whose name
is empty after trimming whitespace is omitted, and an empty map is omitted from the wire. An
absent field can therefore mean an empty map, an older daemon, or a persisted snapshot that
predates the field. Clients handle all three the same way: prefer the name of an agent they
have loaded, then `agentNames`, then their own generic label. They never show a raw `agentId`.

Names are materialized with the rest of the snapshot: they are the session names at the last
committed materialization. A name change is a snapshot change, so a recompute that finds one
commits and publishes `workspace:tokenUsage-changed` even if no counter moved. An applied
`agent.rename`, or an `agent.update` that sets `name`, recomputes the snapshot when the stored
snapshot already has a `byAgentId` bucket for that agent, so a rename of an agent with usage
publishes the new name right away; renaming a usage-less agent writes nothing. A persisted
snapshot without the field is not backfilled on the read path. The first reconciliation
pass after a daemon upgrade recomputes every workspace it sweeps, so each swept workspace
that has a named agent commits and publishes once. A workspace the pass does not sweep, or
one whose recompute is declined, keeps serving its stored names (or none) until its next
committed materialization. Ship order: this contract, then the intentd implementation, then
the cloudlands-fe consumer; the auto-bump advances the pins.

**Additive cross-filter rows.** `byAgentModel` is the sparse, materialized agent × model
projection. One **TokenUsageCrossFilterRow** has the exact shape
`{ agentId: string, model: string, totals: TokenUsageTotals, humanMessages: number,
agentMessages: number }`. The two counts are non-negative integers. The four base counters in
`totals` are always present; `thoughtTokens` and `cost` keep the optional rules below. Rows are
unique by `(agentId, model)` and are ordered by `agentId`, then `model`, in ascending byte order.
A row is present when that cell has a non-zero token counter, a reported cost, or at least one
counted message. An all-zero, cost-less, message-less cell is omitted.

The field is presence-detected and additive. A new daemon writes `byAgentModel` on every new or
recomputed snapshot. It writes `[]` when the workspace has no contributing cell. An **absent**
field means that the persisted snapshot predates this projection; it does not mean an
authoritative empty projection. Old clients ignore the field. A new client that receives an
absent field must keep its legacy, non-cross-filter view and must not invent cells or message
counts from `byAgentId` and `byModel`. Loading an old persisted snapshot does not backfill it on
the read path. The next end-of-turn usage accounting update that commits a changed snapshot, or
the next reconciliation pass that commits one, materializes the field. A transcript write alone
does not materialize the field or publish `workspace:tokenUsage-changed`.

**Safe rollout order.** Land this additive canonical contract first in
[intent-hq/intent#4376](https://github.com/intent-hq/intent/pull/4376), then the daemon
implementation in [intent-hq/intentd#1719](https://github.com/intent-hq/intentd/pull/1719), then
the frontend consumer in [intent-hq/cloudlands-fe#2154](https://github.com/intent-hq/cloudlands-fe/pull/2154).
Publishing the contract does not make the projection available at runtime: clients must still
presence-detect `byAgentModel` and preserve the absent-versus-empty behavior above. Canonical
docs may lead the pinned implementation; repository-owned `auto-bump-submodules` automation
advances the gitlinks after the component merges. Do not advance the gitlinks manually or gate
this additive documentation on a pin advance.

**Projection invariants and scopes.** The existing `totals`, `byAgentId`, and `byModel` fields
stay required and unchanged. For a snapshot that has `byAgentModel`, the daemon derives all four
projections from the same cells:

- workspace scope = all rows;
- agent scope = rows whose `agentId` matches;
- model scope = rows whose `model` matches;
- agent × model scope = the one row whose pair matches;
- token-category scope = the selected counter in the rows of the current scope.

Counter reduction uses saturating sums. Reducing row totals by `agentId`, by `model`, or across
the workspace must reproduce the corresponding existing counters exactly. Cost reduction uses
the existing currency rule below, not a currency conversion. Message counts reduce with ordinary
integer sums. They do not affect cost or token totals. `inputTokens` stays the provider-reported,
aggregate **In** counter at every scope. It is never split or estimated by human or agent origin.
`humanMessages` and `agentMessages` are message counts, not token counts, and a client must label
them separately from token units.

**Exact message-origin rules.** Counts describe the current persisted transcript, not a history
of events. One qualifying message row contributes at most one count, regardless of its number of
content blocks:

- A persisted `user` row with user-origin provenance contributes one `humanMessages` count.
- A persisted `assistant` row contributes one `agentMessages` count.
- A persisted `user` row with agent-origin delivery provenance contributes one
  `agentMessages` count. Agent-origin delivery includes an agent-attributed queued or direct
  delivery, such as a row whose trusted metadata carries a non-empty `fromAgentId`.
- A `system` or `tool` row contributes to neither count. An automatic system delivery that has no
  agent-origin provenance also contributes to neither count.

The provenance written by the daemon is authoritative; caller-supplied metadata cannot change
the classification. For a legacy `user` row that has no persisted origin marker, the stable
fallback is: a non-empty trusted `messageMetadata.fromAgentId` means agent origin; otherwise the
row means human origin. Legacy `assistant`, `system`, and `tool` rows follow the role rules above.
This fallback is applied only during daemon-owned materialization. It is never applied by a
client and never requires message-body hydration on `workspace.getTokenUsage`.

Each token, cost, and message contribution is assigned to its agent and to the effective model
that the daemon persists with that contribution. For a legacy contribution that has no persisted
model provenance, the stable fallback is the owning agent session's effective model at
materialization time. A missing or empty model is normalized to the literal `"unknown"`, the same
sentinel used by `byModel`; an empty-string model is never sent. A model change can therefore
produce more than one row for one agent. ACP session recreation preserves existing cells and
counts; it does not count a message again. Transcript append, queue drain, agent-to-agent
delivery, replace, delete, and agent/session delete operations change the source rows. The next
end-of-turn usage accounting materialization or reconciliation pass makes the snapshot describe
only the rows that still exist.

**Performance contract.** `byAgentModel` and both message counts use the derived-field write
rung: the daemon materializes them during end-of-turn usage accounting and the existing
off-read-path reconciliation pass. Transcript writes only change the source rows; they do not
publish an immediate usage snapshot. `workspace.getTokenUsage` reads the durable workspace
snapshot only, and `workspace:tokenUsage-changed` carries that same snapshot. Neither path may
hydrate a transcript, read message bodies, scan a full transcript, or issue one query per agent
or row. A reconciliation implementation may use one bounded indexed projection, but it runs
outside the RPC read path.

**Cost** is sourced from the ACP `usage_update` session notification's `cost` object
(`{ amount, currency }`, `currency` an ISO 4217 code) and is therefore present **only for
providers that report it** — the field is **omitted** (never `null`, never a fabricated `0`)
on any bucket no contributing session reported a cost for, so clients written against the
pre-cost shape are unaffected. Like the token counters, `usage_update` cost is **cumulative
per ACP session**, so each report REPLACES the session's previous cost and an ACP session
recreate folds it into the same internal baseline as the counters (no reset-to-zero loss, no
double count). The two reports are independent: a turn carrying only a cost never zeroes the
counters, and a turn carrying only counters never drops a cost already reported. Aggregation
sums amounts per currency within each bucket (`totals`, each `byAgentId` entry, each `byModel`
entry, and each `byAgentModel` cell); in the pathological case of a bucket mixing currencies, the
currency with the largest sum wins — the daemon never converts between currencies.

**`thoughtTokens`** *(additive within v6.0, [intent-hq/intentd#973](https://github.com/intent-hq/intentd/pull/973))*
is the cumulative reasoning ("thought") token count, sourced from the end-of-turn ACP
`PromptResponse.usage` report's `thoughtTokens` field (not the `usage_update` notification,
which carries only `used`/`size`/`cost`). It is **disjoint** from `outputTokens`: providers
whose wire report is a subset of `outputTokens` (codex, grok) have it carved out at ingestion
(`output − thought`, saturating), so clients may sum all five counters freely
(intent-hq/intent#3796). Codex tallies recorded before the carve-out shipped retain the
subset shape (no backfill).
It is a `u64` in camelCase, **omitted when zero or unreported** (never a fabricated `0`, never
`null`), so clients written against the pre-`thoughtTokens` shape are unaffected. It aggregates
exactly like the other counters — saturating sum into `totals` / each `byAgentId` entry / each
`byModel` entry / each `byAgentModel` cell, saturating subtraction for the per-turn delta against
the previous cumulative snapshot (clamped ≥ 0), and folded into the ACP-session-recreate baseline
the same way. A tally
whose ONLY non-zero counter is `thoughtTokens` still counts as a real token report, so it does
not fall through to the legacy per-message usage fallback.

```json
// → request
{ "jsonrpc":"2.0","id":62,"method":"workspace.getTokenUsage","params":{ "workspaceId":"ws-abc" } }
// ← response (pushed again as workspace:tokenUsage-changed whenever the tally changes — at turn end or after a reconciliation pass)
{ "jsonrpc":"2.0","id":62,"result":{ "tokenUsage":{
  "byAgentId":{
    "agent-123":{ "inputTokens":8000,"outputTokens":2400,"cacheReadTokens":4500,"cacheCreationTokens":700,"cost":{ "amount":0.85,"currency":"USD" } },
    "agent-456":{ "inputTokens":4000,"outputTokens":1000,"cacheReadTokens":3500,"cacheCreationTokens":500,"cost":{ "amount":0.40,"currency":"USD" } }
  },
  "byModel":{
    "opus-4.8":{ "inputTokens":11000,"outputTokens":3000,"cacheReadTokens":7500,"cacheCreationTokens":1100,"cost":{ "amount":1.10,"currency":"USD" } },
    "sonnet-4.6":{ "inputTokens":1000,"outputTokens":400,"cacheReadTokens":500,"cacheCreationTokens":100,"cost":{ "amount":0.15,"currency":"USD" } }
  },
  "byAgentModel":[
    { "agentId":"agent-123","model":"opus-4.8","totals":{ "inputTokens":7000,"outputTokens":2000,"cacheReadTokens":4000,"cacheCreationTokens":600,"cost":{ "amount":0.70,"currency":"USD" } },"humanMessages":3,"agentMessages":4 },
    { "agentId":"agent-123","model":"sonnet-4.6","totals":{ "inputTokens":1000,"outputTokens":400,"cacheReadTokens":500,"cacheCreationTokens":100,"cost":{ "amount":0.15,"currency":"USD" } },"humanMessages":1,"agentMessages":1 },
    { "agentId":"agent-456","model":"opus-4.8","totals":{ "inputTokens":4000,"outputTokens":1000,"cacheReadTokens":3500,"cacheCreationTokens":500,"cost":{ "amount":0.40,"currency":"USD" } },"humanMessages":2,"agentMessages":3 }
  ],
  "agentNames":{ "agent-123":"Coordinator","agent-456":"PR reviewer" },
  "totals":{ "inputTokens":12000,"outputTokens":3400,"cacheReadTokens":8000,"cacheCreationTokens":1200,"cost":{ "amount":1.25,"currency":"USD" } },
  "lastScanAt":"2026-06-17T12:00:00Z" } } }
```

For this example, workspace message scope is `humanMessages = 6` and
`agentMessages = 8`; `agent-123` scope is `4` and `5`; `opus-4.8` scope is `5` and `7`;
and the `agent-123` × `sonnet-4.6` scope is `1` and `1`. Selecting the aggregate In
category for that last scope reads `totals.inputTokens = 1000`; it does not divide those tokens
between the two message origins.

### 5.25 Worktree setup scripts — `workspace.getSetupScript` / `workspace.saveSetupScript` / `workspace.detectProjectType` / `workspace.generateSetupScript`

A per-workspace **setup script** that provisions a fresh worktree (install deps, build prereqs, …),
**persisted in `.intent/config.json`** in the worktree (committable, repo-scoped). The workspace
DB `setup_script` field is retired from all write paths (kept for wire compat and legacy
read-only fallback only). `detectProjectType` inspects manifest files to classify the project;
`generateSetupScript` is the **AI-assisted** generator. Every method requires `workspaceId`.

**Setup script execution:** When a workspace is created (`workspace.create`) and an effective
setup script exists (non-empty, resolved from an explicit `setupScript` param — execute-only,
never persisted, §5.1 — else from worktree `.intent/config.json` or legacy DB
fallback), the daemon executes it non-blocking (fire-and-forget spawn) after worktree
provisioning in the worktree directory via `/bin/sh` (POSIX; on Windows, via a discovered
Git-for-Windows `sh.exe` running the same POSIX wrapper, falling back to a `cmd.exe` `.cmd`
wrapper that receives the script path through the `INTENT_SETUP_SCRIPT` env var) with env vars `MAIN_CHECKOUT`
(repository root path), `WORKTREE_PATH` (the new worktree path), `BRANCH_NAME` (workspace
branch), and `SOURCE_BRANCH` (baseRef when provided, empty string otherwise). Execution never fails workspace creation —
errors are logged and surfaced. Script output is streamed to a workspace terminal named
**"Setup Script"** (its daemon-tracked PTY display name in `terminal.list`, §5.9); a POSIX-sh
timing wrapper (the Windows `cmd.exe` fallback uses an equivalent `.cmd` wrapper) appends a
newline-prefixed `Setup script completed in <N>s (exit code <C>)` /
`Setup script failed in <N>s (exit code <C>)` summary to the scrollback, preserving the
script's exit code (§5.1).

| Method | Params | Result |
| --- | --- | --- |
| workspace.getSetupScript | workspaceId (req) | { setupScript: SetupScript } — reads from worktree `.intent/config.json` (when present), falls back to legacy DB row `setup_script` (read-only) |
| workspace.saveSetupScript | workspaceId (req), script (req): string | { setupScript: SetupScript } — writes to worktree `.intent/config.json` (merge semantics, best-effort) and returns synthesized record; DB field is not written. Returns -32602 (invalid params) when the workspace has no `worktreePath` or `repositoryPath` |
| workspace.detectProjectType | workspaceId (req) | { projectType: ProjectType \| null } — null when no known manifest is found |
| workspace.generateSetupScript | workspaceId (req) | { setupScript: SetupScript } — AI-assisted draft (returned, not auto-saved; persist with saveSetupScript) |

- **SetupScript** — `{ script: string, projectType?: ProjectType, updatedAt: number,
  generatedBy?: "user"\|"agent" }`. `generatedBy` records whether the body was hand-written
  (`saveSetupScript`) or AI-drafted (`generateSetupScript`); `updatedAt` is the last-write epoch-ms.
  When read from `.intent/config.json`, `generatedBy` is synthesized as `"user"`.
- **ProjectType** — `"node" | "python" | "go" | "rust" | "ruby"` (detected from `package.json`,
  `pyproject.toml`/`requirements.txt`, `go.mod`, `Cargo.toml`, and `Gemfile` respectively).

```json
// → request — detect the project type, then generate a draft script
{ "jsonrpc":"2.0","id":64,"method":"workspace.detectProjectType","params":{ "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":64,"result":{ "projectType":"rust" } }
// → request
{ "jsonrpc":"2.0","id":65,"method":"workspace.generateSetupScript","params":{ "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":65,"result":{ "setupScript":{
  "script":"#!/usr/bin/env bash\nset -euo pipefail\ncargo fetch\n",
  "projectType":"rust","updatedAt":1750000000000,"generatedBy":"agent" } } }
```

### Prepared agent placement default

[§5.50](./nodes.md#placement-and-creation) specifies the future optional
`Workspace.defaultAgentPlacement` field, manager-only `workspace.update` writes
(null clears), and `workspace.create.initialAgent.placement`. It does not change
workspace `checkoutMode`, its CoW/reflink implementation, or current creation
behavior before the node capabilities are advertised.

The [11.2 platform extension](../model-platform-routing.md) widens that whole
object with optional os/arch under agentPlatformRouting 1. An initial agent uses
the outer workspace idempotency key and a derived initial-agent identity; no
second independent workspace retry is created. Omission retains legacy behavior unless
an existing specialist/workspace default applies; no manual dialog is required.

For an effective placed initial agent under agentPlatformRouting 1, the
[per-method launch response contract](../model-platform-routing.md#per-method-launch-responses)
is the precise extension to initial-agent orchestration above: successful replies
still require the real initialAgent and add a sibling initialAgentLaunch.
If initial-agent admission is pending, uncertain or fails after workspace commit,
return -32603 with the real workspaceId, outer idempotencyKey and derived child
launch in error.data; never a post-effect -32602 or a fabricated AgentLite.
The existing global workspace-create idempotency scope remains: parent retries
reconcile the same workspace/initial-agent owner and never re-provision or resend.
Terminal responses replay unchanged. All -32602 workspace rejections remain
pre-side-effect; later capacity failure is diagnostic data inside the -32603.

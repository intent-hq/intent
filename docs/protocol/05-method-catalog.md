> Part of the [Intent JSON-RPC protocol docs](./README.md) — §5 Method Catalog.

## 5. Method Catalog

The [workspace routing inventory](./workspace-routing.md) documents additive
optional context fields ahead of component implementation, with exact supported
and excluded variants for every catalog name and snapshot channel. It preserves
direct-daemon compatibility and does not advertise aggregator support.

The 10.9 [shared-host extension (§5.49)](./methods/shared-host-membership.md) is documented ahead of the pinned daemon. Capability discovery and authority in that section govern its new methods and additions to existing methods; the catalog alone is not a support probe.

The prepared [node execution contract (§5.50)](./methods/nodes.md) reserves nine
additional router methods ahead of implementation. Its capability flags, not
catalog presence, establish support; per-agent CoW entries remain during rollout.

The 10.11 [script lifecycle candidate (§5.8)](./methods/scripts.md#saved-scripts-and-one-off-history-protocol-13-baseline)
implements archive/restore ahead of the monorepo pin; `scriptLifecycle: 1`
advertises complete support, not catalog presence or a numeric version alone.

The [command creation default change (§5.8)](./methods/scripts.md#command-creation-defaults-breaking-change)
changes omitted purpose for new commands to `oneOff`, retaining stored upsert and
legacy hydration defaults. It changes no catalog names or counts;
`scriptLifecycle: 1` alone does not distinguish defaults.

The [worker observation contract (§5.5b)](./methods/agent-workers.md)
adds a list, a subscription and a provider-mediated stop; `agentWorkers: 1` gates support.

The [compact script list contract](./methods/scripts.md#active-only-compact-lists-protocol-14-breaking-contract)
adds `script.get` and `scriptMonitor.get`, plus optional bounded summary views on
the existing lists under `scriptActiveLists: 1` / `scriptMonitors: 2`. Protocol 14 removes archived list selection and terminal monitor history; full event payloads remain unchanged.

The [desktop control contract (§5.51)](./methods/desktop.md) adds five
user/executor router methods and one daemon-only reverse RPC. Agent lifecycle
and actions are MCP-only; `desktopControl: 1` gates support independently at both ends.

The [GitLab checkout contract (§5.53)](./methods/repository-checkout.md)
adds six original pre-workspace router methods, plus the independently gated
`sourceControl.checkout.repoConfig` read (`gitlabCheckoutRepoConfig: 1`). `gitlabCheckout: 1` gates the complete
contract on the selected destination; it does not confer host or project access.

The [repository creation contract](./methods/integrations.md#creating-repositories)
adds four router methods, `github.repos.owners`, `github.repos.create`,
`sourceControl.checkout.namespaces` and `sourceControl.checkout.createProject`;
`repoCreate: 1` gates support (the GitLab pair also needs `gitlabCheckout: 1`).

The [session import contract (§5.5)](./methods/agents.md#importing-provider-sessions)
adds two owner-only router methods, `agent.importableSessions.list` and
`agent.importSession`, which bring an existing provider session on the daemon host
into a workspace as a new agent with its history.

The prepared [Assistant remote backends](./methods/agents.md#assistant-remote-backends-prepared)
add one router method (`agent.rpcMethods`, read), one owner-only fast-path method (`backends.report`,
keyed by the connection's hello identity) and one daemon→client reverse RPC (`backends.relayCall`),
gated by the hello capability `capabilities.backendRelay: 1`.

The prepared [Assistant RPC approvals](./methods/agents.md#assistant-rpc-proposals-rpc-call-prepared)
add one owner-only router method, `agent.resolveRpcProposal`, which runs or rejects the calls the
Assistant's MCP-only `ws.rpc` tool holds for approval.

The [PR workspace lookup](./methods/workspace.md#pull-request-workspace-lookup)
adds one read-only router method, `workspace.findByPullRequest`.
`prWorkspaceLookup: 1` gates support.

The [retired workspace state](./methods/workspace.md#retired-workspaces) (protocol 15.2)
adds one router method, `workspace.retire`, and the additive `includeRetired` list
param. Retired workspaces are absent from every workspace list surface without it.

The prepared onboarding request `host.prepareProviderAdapters` (§5.14 below)
adds one owner-only fast-path method. Its acknowledgement is not a readiness claim;
older daemons may reject it without blocking onboarding.

The prepared [startup readiness contract](./startup-readiness.md) adds owner-only
`system.startupStatus` and a restricted pre-Store bootstrap dispatcher. Ordinary
hello does not succeed until ready; `startupStatus: 1` gates the full contract.

The [generic stream recovery contract](./event-stream-recovery.md) adds
one fast-path method, `events.fence`, under `eventStreamRecovery: 1`. Its bulk-lane
response brackets recovery reads with actual event-delivery boundaries.

The [workspace discussion contract (§5.55)](./methods/multiplayer.md#555-workspace-discussions)
adds workspace-scoped router methods for conversation discovery, history and
message actions, gated by exactly integer
`discussionConversations: 1`. Replies and reactions additionally require
`discussionMessageActions: 1`; expanded choices, bounded reactor snapshots, and
granted agent reactions additionally require exact `discussionReactions: 1`.
`discussion.react` changes a reaction without
creating a message or advancing its sequence.
Explicit agent recipients and bound agent replies additionally require
`discussionAgentMessaging: 1`. The initial extension applies to the default
workspace-wide conversation; `discussionManagement: 1` extends it to named
workspace-wide conversations. Agent history access starts only after an explicit
addressed message, and no automatic discussion subscription is created.
`discussionManagement: 1` also gates first-send workspace-wide creation,
Owner/Manager `discussion.rename`, Owner-only `discussion.delete` (including
default), and lifecycle events. Legacy private histories remain read-only and
participant-restricted; no new direct/group creation is permitted.
Its transient typing indicators extend existing presence parameters and human
roster rows without adding another method or event type (§5.47).
Older daemons reject these methods with `-32601`; no agent chat fallback is allowed.

The [workspace guest role contract](./methods/multiplayer.md#workspace-guest-roles)
adds one owner-authorized router method, `workspace.members.setRole`, under exact
`workspaceGuestRoles: 1`. The `manager` role grants scoped agent and saved-script
controls while preserving the existing Participant default and full-management boundary.

The [protocol 15.1 scoped resource reads](./methods/repository-resources.md#project-pages-and-discussions)
add six router methods and one socket-private invalidation notification. The
[owner-only child Git policy](./methods/settings.md#gitlab-child-git-credential-policy)
adds two router methods. Require `repositoryResourcePages: 1` and
`gitlabChildGitPolicy: 1` for their respective contracts; legacy detail reads
retain `repositoryResourceRead: 1`. Neither capability grants authority or
implies a carrying release.

The [daemon-to-daemon remote machines contract (§5.50)](./methods/nodes.md#daemon-to-daemon-remote-machines)
adds eight owner-only router methods: `executor.*` on the machine that runs
remote agents, `remoteMachines.*` on the backend. `remoteMachines: 1` gates the
backend side. The experimental [machine model lookup](./methods/nodes.md#machine-model-lookup)
adds a ninth, `remoteMachines.models`, gated by `remoteMachineModels: 1`; catalog presence does not imply `agentNodes`.
[Node invites](./methods/nodes.md#node-invites-and-claim) add two more:
`executor.invite.create` on the machine and `remoteMachines.claim` on the
backend, gated by `remoteMachineClaim: 1`.
The [ordered machine list](./methods/nodes.md#ordered-machine-list) adds two more,
`remoteMachines.order` and `remoteMachines.setOrder`, gated by `machineOrder: 1`.
The [machine strategy](./methods/nodes.md#machine-strategy) adds one more,
owner-only `remoteMachines.setStrategy`, gated by `machineStrategy: 1`.
[Machine roles](./methods/nodes.md#machine-roles) add one more, owner-only
`remoteMachines.setRole`, gated by `machineRoles: 1`.
[Workspace homes](./methods/nodes.md#workspace-homes) add `workspace.setHome`
(owner and managers), gated by `workspaceHomes: 1`.
[Terminal targets](./methods/nodes.md#terminal-targets) add `terminal.targets`
(owner and managers), gated by `terminalTargets: 1`.
[Link traffic capture](./methods/nodes.md#link-traffic-capture) adds three
owner-only router methods, `remoteLinkTraffic.*`, gated by
`remoteLinkTraffic: 1`.
[Cloud machines](./methods/nodes.md#cloud-machines-e2b) add five router
methods, `cloudMachines.*`, gated by `cloudMachines: 1`: `configure` and
`remove` are owner-only; `list` is also open to shared-host members, and
`pause` and `kill` to the member who started the sandbox.
[Machine transfer](./methods/nodes.md#machine-transfer) adds six owner-only
router methods — `remoteMachines.transferExport`, `remoteMachines.transferImport`,
`savedHosts.list`, `savedHosts.upsert`, `savedHosts.remove`, and
`savedHosts.exportSecrets` — gated by `machineTransfer: 1`.

The [secret request contract (§5.56)](./methods/secrets.md) adds four
workspace router methods for answering, dismissing, listing and forgetting
agent-requested secrets. Requests are MCP-only; `secretRequests: 1` gates support.

The [Agent Plugins contract (§5.57)](./methods/plugins.md) adds five
administrator-only router methods that install, update, remove, enable and list
app-wide plugins; `agentPlugins: 1` gates support.

The prepared [Intent apps contract (§5.60)](./methods/apps.md) adds sixteen router
methods and one fast-path method, `app.session.attach`, which narrows a fresh
administrator connection to an app principal with a default-deny allowlist per
permission level. `intentApps: 1` gates support. Installing from an uploaded app
package adds no method: `file.attachmentUpload.begin` gains `purpose: "app-package"`
and `app.install` gains an `uploadId` arm; `intentAppPackages: 1` gates support.
Workspace read (M2) adds two level 2 app-principal router methods (`workspaces.list`,
`workspaces.get`); `intentAppsWorkspaceRead: 1` gates support.
Privileged capabilities (M3) add seventeen router methods: ten level 3 app-principal
methods (`network.fetch`, `exec.run`, six `fs.*`, `secrets.list`, `secrets.request`)
and seven library methods (`audit.list`, `pendingPermissions`, `respondPermission`,
`secrets.dismiss`, `secrets.forget`, `secrets.provide`, `session.grantPath`); `intentAppsPrivileged: 1`
gates support.

The [guided provider auth flow contract (§5.62)](./methods/provider-auth-flow.md) adds five
administrator-only router methods (`providers.authFlow.start`, `status`, `submitCode`,
`deliverCallback`, `cancel`) and the global `providers:auth-flow-changed` event for driving the
official Claude Code CLI inside a private daemon PTY. `providerAuthFlow: 1` gates support (omitted
by orchestrator and node daemons).

The prepared [condensed timeline pagination contract (§5.5)](./methods/agents.md#condensed-timeline-pagination-prepared)
adds two workspace-scoped read router methods (`agent.getCondensedTimeline`, `agent.getCondensedGroup`)
and the opt-in `chat.subscribe` `timeline: "condensed"` mode (`kind: "timeline_delta"` settlement
patches), gated by `condensedTimeline: 1`.

The [bounded `workspace.get` and paged pull requests contract (§5.1)](./methods/workspace.md#paged-pull-requests-workspacelistpullrequests)
adds one workspace-scoped read router method (`workspace.listPullRequests`) and bounds
`workspace.get` responses by omitting `tokenUsage` (served via `workspace.getTokenUsage`),
capping `agentSummary.agents` / `agentIds` at 50 with true `count`, and capping `pullRequests`
at 5 with `pullRequestsTotal` when truncated.

The [binary media streaming contract (§1.5, §5.9)](./methods/files-terminal-browser.md#binary-media-streaming-additive-mediastream-1)
adds one workspace-scoped read router method (`media.mintTicket`) gated by `mediaStream: 1`,
minting short-lived single-resource HMAC tickets for raw HTTP `Range` streaming on `GET`/`HEAD /media/<ticket>`.

The [MCP Events & MRTR elicitation additions (§5.22.3–§5.22.4)](./methods/mcp-servers.md#5223-mcpevents--mcp-events-extension-subscriptions)
add four owner-only workspace-scoped router methods (`mcp.events.list`, `mcp.events.cancel`,
`mcp.elicitation.list`, `mcp.elicitation.respond`) for inspecting/cancelling durable MCP event
subscriptions and answering interactive MRTR elicitation prompts.

The documented surface reserves **589 dispatchable method names** across the following categories (including prepared additions, not all implemented at the pin):

- **Router methods:** 531 methods dispatched via the main router (`router::dispatch`)
- **Fast-path methods:** 56 methods intercepted before the router for performance or per-connection state
- **Method aliases:** 2 (`workspace.getBrowserClient` → `workspace.getPrimaryClient`, `workspace.setBrowserClient` → `workspace.setPrimaryClient`; temporarily also listed in the router table during the docs-lead-the-pin rename window, so 580 unique names until post-bump cleanup)

Additionally, the protocol includes:

- **Server→client notifications:** 7 notifications: `events.lost` ([loss contract](./event-stream-recovery.md)), `events.event` (§6.3) and the socket-private `workspace.repositoryContext.retired`, `workspace.repositorySelection.retired`, `accept-changes.retired`, `sourceControl.read.retired`, `sourceControl.read.invalidated` controls (§6.3), plus the `subscription.push` frames of the snapshot+delta channels (§6.9)
- **Client-served reverse RPCs:** 6 methods total — 2 are **dual-role** and counted within the dispatchable names (`browser.exec`, `host.openInEditor`), and 4 are **daemon→client-only** reverse RPCs not in the dispatchable catalog (`host.openExternal`, `host.pickApplication`, `desktop.control`, `backends.relayCall`) — see §5.9, §5.14 and the reverse-RPC list below

**Total:** 510 dispatchable names + 7 notifications. Of the 5 reverse-RPC names, 2 (`browser.exec`, `host.openInEditor`) are dual-role — dispatchable client→server methods that are also issued daemon→client as reverse RPCs on remote connections — and 3 (`host.openExternal`, `host.pickApplication`, `desktop.control`) are daemon→client-only reverse RPCs, never dispatched client→server.

The method surface is enforced by the golden tests in `crates/intent-transport/src/catalog.rs`; the per-namespace subsections below (§5.1–§5.60) carry each method's parameter and result contract. The hyphenated `accept-changes` / `file-tracking` namespaces were previously omitted from this catalog because intentd's golden extractor ignored hyphenated method names; [intent-hq/intentd#1883](https://github.com/intent-hq/intentd/pull/1883) fixes the extractor and freezes them in `ROUTER_METHODS`.

**GitLab repository additions:** the [repository context and selection
contracts](methods/workspace.md#repository-context), [native review and commit
companion](methods/change-tracking.md#native-review-preparation-and-receipts),
and [explicit resource reads](methods/repository-resources.md) add thirteen router
methods and four socket-private control notifications. Their individual hello
capabilities gate support; catalog entries do not grant permission or establish
which desktop release contains the feature. All existing methods remain present.

### Router methods by namespace (531 total)

| Namespace | Count | Methods |
| --- | --- | --- |
| accept-changes | 7 | addRemote, execute, getStatus, mergePR, prepare, reconcile, release — the "accept the agent's work" pipeline (§5.18; `workspaceId` req) |
| agent | 62 | appendMessage, cancelDelete, cancelSubscriptions, compact, completeOnce, create, delegate, delete, diagnostics, dismissQuestions, editAndRegenerate, editQueuedMessage, enhancePrompt, get, getCondensedGroup, getCondensedTimeline, getCreationPreferences, getConversation, getMessageBlock, getModels, getQueue, getSession, getSessionStats, getSubscriptions, handOff, importSession, importableSessions.list, list, listActive, listInterrupted, listUserMessages, markSeen, memoryUsage, pendingPermissions, queueMessage, removeQueuedMessage, rename, replaceMessages, reportToParent, resolveInterrupted, resolveProposal, resolveRpcProposal, respondPermission, restore, retire, retry, retrySetup, rpcMethods, sendMessage, sendQueuedMessageNow, sendQueuedMessagesNow, sendToTask, setGoal, setModel, stop, subscribe, summary, unsubscribe, update, wakeOrCreate, workers.list, workers.stop |
| app | 35 | approve, audit.list, complete, exec.run, fs.delete, fs.list, fs.mkdir, fs.read, fs.stat, fs.write, get, install, list, models.list, network.fetch, notify, pendingPermissions, readBundle, respondPermission, revoke, secrets.dismiss, secrets.forget, secrets.list, secrets.provide, secrets.request, session.close, session.grantPath, session.open, storage.delete, storage.get, storage.list, storage.set, uninstall, workspaces.get, workspaces.list — Intent apps (§5.60, prepared; `intentApps: 1`, M2 `intentAppsWorkspaceRead: 1`, M3 `intentAppsPrivileged: 1`): the daemon-global app library, approval per bundle hash, app sessions, and the app-principal methods (`storage.*`, `notify`, `models.list`, `complete`, `workspaces.list`, `workspaces.get`, and at level 3 `network.fetch`, `exec.run`, `fs.*`, `secrets.list`, `secrets.request`) allowed per permission level. `approve`, `session.open`, `session.grantPath`, `secrets.provide` and `respondPermission` are user-only; `session.attach` is fast-path, below |
| client | 1 | list — live hello'd connections grouped by logical `clientId` (§5.17; v9.9, daemon-global result; optional routing-only `workspaceId`). The handshake itself (`client.hello`) is a fast-path method, below |
| cloudMachines | 5 | configure, kill, list, pause, remove — E2B, Northflank, Agent37, Vercel and NoMac cloud machines (§5.50) from named entries, daemon-global; configure/remove owner-only, list owner and members, pause/kill owner or starter |
| comment | 6 | add, delete, getThread, list, resolveThread, respond |
| crossWorkspace | 3 | listNotes, listSiblings, readNote |
| debug | 1 | sampleStacks — point-in-time sample of the daemon's own thread stacks rendered as a text report (§5.43; v6.3, daemon-global — no `workspaceId`) |
| desktop | 5 | getState, pushFrame, respondPermission, revoke, setPermission — desktop control (§5.51); user/executor only |
| discussion | 9 | conversations, delete, list, react, recipients, rename, retryAgent, send, stopAgent — workspace-wide discussions and participant-restricted legacy histories (§5.55); authenticated humans, plus explicitly addressed agents in the default discussion under `discussionAgentMessaging: 1` |
| event | 3 | agentActivity, query, workspaceSummary |
| executor | 4 | invite.create, list, mint, revoke — daemon-to-daemon executor credentials and node invites (§5.50), owner-only, daemon-global |
| file | 16 | attachmentUpload.abort, attachmentUpload.begin, attachmentUpload.chunk, attachmentUpload.commit, delete, exists, getAttachmentInfo, list, mkdir, placeAttachment, read, readChunk, rename, stat, tree, write |
| file-tracking | 5 | getAgentLocks, getChanges, loadCommits, stage, unstage — the per-file audit-trail reads with agent attribution (§5.19; `workspaceId` req). The attribution writer `trackChange` is internal (no wire method), per the §6.8 principle |
| git | 28 | agentCommit, branchDiff, branchStatus, changes, checkMergeConflicts, checkoutBranch, clone, commitDetails, commits, createBranch, diffs, discard, fetch, getBranches, getConfig, getRemoteUrl, numstat, pull, push, removeLockFile, renameBranch, showFile, showFileChunk, stage, stageHunk, status, unstage, unstageHunk |
| gitRoot | 1 | list — the workspace's registered secondary git roots (§5.6; v6.15, `workspaceId` req). No wire register/unregister method: registration is MCP-only (`ws.git.registerRoot` / `ws.git.unregisterRoot`), per the §6.8 principle |
| github | 34 | authStatus, branches.list, branches.listCached, cancelAuth, connect, getReviewThreads, getUser, identityProof.create, identityProof.delete, issues.get, issues.list, issues.search, listReviewComments, pulls.checks, pulls.create, pulls.files, pulls.get, pulls.list, pulls.merge, pulls.reviews, pulls.search, pulls.updateBranch, relatedRepos.list, replyReviewComment, repoConfig.get, repos.create, repos.get, repos.list, repos.owners, repos.search, resolveThread, revoke, unresolveThread, users.search — `identityProof.create` / `identityProof.delete` (§5.27; [intent-hq/intentd#1965](https://github.com/intent-hq/intentd/pull/1965), daemon-global — no `workspaceId`) are the **guest half** of the gist identity-proof join (§5.48): the guest's own daemon publishes a host-issued nonce in a secret gist made with its stored GitHub token (`gist` scope) and deletes it after the join; owner-client only, the token never crosses the wire |
| hook | 3 | cancel, list, runNow — background-hook management (§5.40; v2.10). No `hook.schedule` on the wire: scheduling is MCP-only (`ws.hook.schedule`), per the §6.8 principle |
| host (router) | 6 | executionContext, invite.list, invite.revoke, invite.searchAccounts, members.list, members.remove — additive shared-host contract (§5.49); host administration stays owner-only; executionContext is a safe owner/member read |
| hub | 3 | discard, merge, publish — prepared node execution contract (§5.50) |
| identity | 6 | authStatus, cancelAuth, connect, getUser, revoke, select — collaboration-purpose sign-in on the person’s own daemon (§5.49), isolated from repository credentials |
| input | 1 | autocomplete — composer ghost text: a short continuation of the draft from the configured `autocomplete.*` service (§5.59; v18.1, daemon-global; every upstream failure answers `{ completion: "" }`) |
| lease | 2 | list, release — prepared node execution contract (§5.50) |
| linear | 11 | authStatus, createIssue, getIssue, listIssues, listLabels, listProjects, listTeams, listWorkflowStates, searchIssues, updateIssue, viewer |
| mcp | 16 | elicitation.list, elicitation.respond, events.cancel, events.list, oauth.delete, oauth.get, oauth.list, oauth.set, servers.create, servers.delete, servers.getStatus, servers.list, servers.restart, servers.toggle, servers.update, testConnection |
| media | 1 | mintTicket — mints a short-lived signed HTTP media streaming ticket for a workspace file or note asset (§1.5, §5.9; `mediaStream: 1`) |
| metrics | 1 | getAgentStats |
| models | 1 | list |
| node | 4 | drain, list, register, remove — prepared node execution contract (§5.50) |
| note | 20 | add, create, delete, edit, editLines, get, getVersion, lineAttribution.computeNow, lineAttribution.load, list, listTasks, listVersions, move, readAsset, readAssetChunk, restoreVersion, saveAsset, setContent, update, updateMetadata |
| plugin | 5 | install, list, toggle, uninstall, update — app-wide Agent Plugins (§5.57; administrator-only, daemon-global; gated by `agentPlugins: 1`) |
| pr | 1 | refresh — status was removed in v12.0; 11 other `pr.*` methods were removed in v5.0 (§5.7) |
| prMonitor | 3 | list, cancel, flush — the FE surface over centralized PR monitors (§5.42; v6.1). No wire registration method: monitors are agent-owned via the MCP `ws.pr.monitor` binding only, per the §6.8 principle (like `hook.*` vs `ws.hook.schedule`) |
| presence | 1 | snapshot — the current online roster of a member workspace, i.e. the `presence:changed` payload (§6.5) on demand (`{ workspaceId }` req; §5.47; shipped in intentd b518d31). Ephemeral read, no host reach; the presence writes are fast-path (`presence.update`, `note.presence.update`, below) and the per-note viewer channel is `note.presence.subscribe` / `note.presence.unsubscribe` (§6.9) |
| primitive | 4 | addAgentAction, addCli, addPatch, addReference |
| principal | 3 | list, me, revokeSelf — `me` is the principal this connection was bound to at admission (`{ id, login: string \| null, displayName: string \| null, avatarUrl: string \| null, isAdministrator, identity? }` — the profile fields are always present, `null` until a forge identity is cached; `identity?` is the v10.8 provider-neutral triple `{ provider, host, externalUserId }`, omitted while unlinked; §5.46; v10.3, [intent-hq/intentd#1869](https://github.com/intent-hq/intentd/pull/1869), no params, daemon-global — no `workspaceId`). Fails closed (`-32603`) when no caller is bound. `list` ([intent-hq/intentd#2023](https://github.com/intent-hq/intentd/pull/2023); §5.48) is the administrator-only roster of credentialed guests `{ principals: [{ principalId, login: string \| null, displayName: string \| null, avatarUrl: string \| null, githubUserId: integer \| null, identity? }] }` the direct member add draws from (the four profile keys always present, `null` when uncached — the `me` convention; `identity?` omitted while unlinked). `revokeSelf` (shipped in intentd b518d31; §5.48) revokes the caller's **own** credentials and drops its collaborator memberships (each publishing the `removedPrincipalId` `workspace:updated`, §6.5); self-directed only (no target parameter), the administrator is refused in the service layer |
| providers | 12 | authFlow.cancel, authFlow.deliverCallback, authFlow.start, authFlow.status, authFlow.submitCode, catalog, profiles.create, profiles.delete, profiles.list, profiles.reorder, profiles.update, profiles.updateDefault — `authFlow.*` drive daemon-owned guided CLI sign-in (`claude auth login` / `claude setup-token`) inside a private PTY without exposing tokens on the wire (§5.62; administrator-only, gated by `providerAuthFlow: 1`); `catalog` is the static provider registry served over the wire (§5.38; v2.6, daemon-global result; optional routing-only `workspaceId`); `profiles.*` manage named Codex/Claude Code profiles and the Default configuration's name and environment overrides (§5.54; prepared, administrator-only) |
| push | 3 | createLink, revokeLink, status — push relay linking for iOS Live Activities and alerts (§5.58, prepared; no params, the caller's own link; owner and host members). `createLink` is `-32602` while `push.relayEnabled` is off |
| remoteLinkTraffic | 3 | snapshot, start, stop — executor-link traffic capture (§5.50), owner-only, daemon-global |
| remoteMachines | 13 | add, backendInfo, claim, list, models, order, refresh, remove, setOrder, setRole, setStrategy, transferExport, transferImport — daemon-to-daemon exposed machines (§5.50), owner-only, daemon-global; `models` is experimental and gated by `remoteMachineModels: 1`; `claim` is gated by `remoteMachineClaim: 1`; `order` (owner and members) and `setOrder` (owner) are the [ordered machine list](./methods/nodes.md#ordered-machine-list), gated by `machineOrder: 1`; `setStrategy` (owner) is the [machine strategy](./methods/nodes.md#machine-strategy), gated by `machineStrategy: 1`; `setRole` (owner) is [machine roles](./methods/nodes.md#machine-roles), gated by `machineRoles: 1`; `transferExport` and `transferImport` (owner) are [machine transfer](./methods/nodes.md#machine-transfer), gated by `machineTransfer: 1` |
| repo | 3 | list, remove, warmCache — opportunistic background repo-cache refresh for one GitHub repo (§5.11; v6.10, daemon-global — no `workspaceId`) |
| repoConfig | 4 | ensureDir, get, has, save |
| rules | 3 | get, list, update |
| savedHosts | 4 | exportSecrets, list, remove, upsert — owner-only saved hosts registry for [machine transfer](./methods/nodes.md#machine-transfer) (§5.50), daemon-global, gated by `machineTransfer: 1` |
| script | 12 | archive, create, get, list, output, remove, restart, restore, run, start, status, stop |
| scriptMonitor | 4 | cancel, cancelRun, get, list — script run monitors (§5.8a); registration is MCP-only |
| search | 7 | cancel, codebase, events, fileNames, inFiles, messages, notes |
| secret | 4 | dismiss, forget, list, provide — secret requests (§5.56); values held in daemon memory only, request creation is MCP-only |
| sentry | 8 | assignIssue, authStatus, getIssue, ignoreIssue, listIssues, listProjects, resolveIssue, searchIssues |
| settings | 4 | get, list, reset, update |
| skill | 2 | list, read |
| sourceControl | 27 | authStatus, cancelAuth, checkout.branches, checkout.capture, checkout.createProject, checkout.namespaces, checkout.project, checkout.projects, checkout.release, checkout.repoConfig, checkout.warm, connect, getUser, gitlab.childGit.get, gitlab.childGit.set, identityProof.create, identityProof.delete, read.capture, read.captureScoped, read.detail, read.detailScoped, read.discussions, read.list, read.release, read.releaseScoped, read.resolveKnownRepository, revoke — the provider-generic forge auth surface (§5.27 "Provider-generic auth — `sourceControl.*`"; v10.5, daemon-global; optional routing-only `workspaceId` on `authStatus` / `getUser` only) plus, in v10.8, the provider-generic guest half of the invite identity proof (`identityProof.create` / `identityProof.delete`, §5.27 "Identity proof"; `github.identityProof.*` are their `provider: "github"` aliases, separate dispatchable names like the auth rows). The `github.authStatus` / `connect` / `cancelAuth` / `revoke` / `getUser` rows of the `github` namespace are aliases of these with `provider: "github"` pinned; they remain separate dispatchable names (not `METHOD_ALIASES` entries) because their result shapes are the byte-identical pre-v10.5 projections. The nine `checkout.*` methods (§5.53) require an explicit destination and original connection, without workspace routing |
| specialist | 5 | create, delete, edit, get, list |
| stats | 2 | getRateHistory, getUsage — `getRateHistory` is daemon-global (§5.39; v2.9, no `workspaceId`) |
| storage | 4 | delete, runCleanup, scan, status — daemon-global disk space monitoring, consumption-rate prediction, and prioritized cleanup of Intent-managed temporary directories (§5.61; owner-only, no `workspaceId`) |
| system (router) | 1 | capabilities — machine-level capabilities, optional routing-only workspaceId; distinct from the `system.*` fast-path controls below (v2.3, see the note after the fast-path catalog) |
| task | 15 | assignAgent, convertBlocks, createPrerequisite, get, getMyTask, linkAgent, list, listAgentLinks, markAsTask, removeAgentFromAllTasks, setRelations, unlinkAgent, update, updateNoteStatus, updateStatus |
| terminal | 8 | create, getBuffer, kill, list, readOutput, resize, targets, write |
| unsloth | 2 | status, stop — observe / gracefully stop the daemon-managed singleton Unsloth server (§5.37; v2.5, daemon-global — no `workspaceId`) |
| voice | 5 | getWorkspaceVocabulary, transcribe, whisperModels.delete, whisperModels.download, whisperModels.list — `getWorkspaceVocabulary` is the auto-derived per-workspace vocabulary served for client-side transcription engines (§5.41; v5.1, `workspaceId` req); `transcribe` is daemon-owned speech-to-text via the configured provider (§5.41; v4.3, daemon-global — no required `workspaceId`; optional `workspaceId?` workspace-vocabulary injection since v5.1); `whisperModels.*` manage the local Whisper models on the daemon host (§5.41; owner-only, gated by `localWhisper: 1`) |
| workspace | 59 | archive, cancelDelete, cleanup, create, delete, detectProjectType, diskUsage, dismissAttention, export.abort, export.finalize, export.read, export.start, findByPullRequest, findRepositories, generateSetupScript, get, getAutoCommit, getBrowserClient, getContext, getPrimaryClient, getSetupScript, getTokenUsage, getUiContext, import.abort, import.begin, import.chunk, import.commit, initializeRepository, invite.list, invite.revoke, list, listPullRequests, localChanges, markSeen, members.add, members.leave, members.list, members.remove, members.setRole, repositoryContext, repositoryContext.capture, repositoryContext.release, repositorySelection.capture, repositorySelection.reconcile, repositorySelection.release, repositorySelection.reset, repositorySelection.save, restore, retire, saveSetupScript, setAutoCommit, setBrowserClient, setHome, setPrimaryClient, transfer.plan, unarchive, update, updateContext, updateUiContext — workspace lifecycle, primary client pinning (§5.1), and multiplayer membership (§5.48): `members.list` (any member); owner-only `members.add` / `members.remove` and collaborator `members.leave` publish `workspace:updated` membership deltas (§6.5); `invite.list` and `invite.revoke` are owner-only (`invite.create` is fast-path, below) |

Namespaces without their own numbered subsection below (`accept-changes.*`, `file-tracking.*`, `drafts.*`, `host.*`) are covered in §5.14–§5.20; `browser.exec` is in §5.9 and the `browser.*` tab-registry methods are in §5.45.

### Fast-path methods (56 total)

The following 56 methods are intercepted **before** the main router for performance or to access per-connection state. They share the same JSON-RPC envelope validation but are dispatched earlier in the connection task. The retired `invite.redeem` is not dispatchable at the current pin; `/invite` serves only inspect, accept, challenge and prove.

agent.workers.subscribe, app.session.attach, backends.report, browser.closeTab, browser.exec, browser.listTabs, browser.navigateTab, browser.removeTab, browser.syncTabs, browser.upsertTab, client.hello, drafts.clear, drafts.get, drafts.set, events.fence, events.subscribe, events.unsubscribe, host.checkAuggie, host.checkGh, host.checkGit, host.checkNode, host.createDirectory, host.directoryStatus, host.env, host.exec, host.execStream, host.execStream.cancel, host.execStream.write, host.findApp, host.findBinary, host.invite.create, host.listDirectory, host.listInstalledEditors, host.openInEditor, host.prepareProviderAdapters, host.providerAuthStatus, host.providerDiscovery, host.providerTestPrompt, host.status, host.toolAvailability, invite.accept, invite.challenge, invite.inspect, invite.prove, note.presence.update, pairing.getInfo, pairing.getSelfInfo, presence.update, server.pairingInfo, server.rotateToken, system.gitCredential, system.requestUpdate, system.shutdown, system.startupStatus, system.status, workspace.invite.create

The multiplayer methods (presence §5.47, invites §5.48) are fast-path because they act on per-connection state: `presence.update` sets the connection's **own** focus set and typing target (member workspaces only; transient, never persisted; returns the connection's opaque typing source handle) and `note.presence.update` the caller's own caret on a note it holds a `note.presence.subscribe` lease for (coalesced daemon-side, never persisted) — both feed the `presence:changed` / `note:presence` events (§6.5);
`workspace.invite.create` (owner/member under §5.49; requires a connected owner forge — GitHub or GitLab — else `-32603 { code: "github-identity-required" }`, or `github-unreachable` when neither is connected and one cannot be reached; the legacy owner-only policy without `hostMembership: 1`; optional `pinLogin` with its v10.8 `pinProvider` / `pinHost`, `expiresInSecs` default 7 days) mints an invite the transport wraps into the `intent://invite?…` link, and the four `invite.*` methods are the unauthenticated join served on the `/invite` endpoint only: `invite.inspect` previews an open `(inviteId, secret)` → `{ workspaceId, workspaceTitle, hostname, prettyHostname, pinIdentity }`, with the required `pinIdentity` triple or explicit `null` (10.8; see [Selecting the guest identity](./methods/multiplayer.md#selecting-the-guest-identity) for the triple shape, legacy pins, and older-daemon omission rules);
`invite.challenge` returns the same preview plus the single-use `nonce` and `nonceExpiresAt`, and the guest publishes the nonce under its forge account (`sourceControl.identityProof.create`);
`invite.prove { …, nonce, login, proofId, provider?, host? }` verifies that proof and commits the join → `{ status: "authorized", token, principalId, login, workspaceId }` exactly once, and `invite.accept { …, credential }` is the returning guest's proof-less join with a credential this host minted earlier ([intent-hq/intentd#1963](https://github.com/intent-hq/intentd/pull/1963), [#1965](https://github.com/intent-hq/intentd/pull/1965)).
`invite.redeem` — the earlier two-phase, host-run GitHub device-flow join — was removed from intentd by [#1969](https://github.com/intent-hq/intentd/pull/1969); its name stays listed above only until the pinned intentd advances past that removal, then this entry is dropped.

The six `browser.*` tab-registry methods (`listTabs`, `upsertTab`, `removeTab`, `syncTabs`, `navigateTab`, `closeTab`; v9.10–v9.11) are fast-path because the host-only reports are keyed by the connection's `client.hello` identity — see §5.45.

The snapshot+delta subscription channels (`note.subscribe`, `chat.subscribe`, `note.presence.subscribe`, …, §6.9) are likewise intercepted on the subscription fast-path. `agent.workers.subscribe` (§5.5b) is counted above instead, like `events.subscribe`: it pushes complete snapshots and tears down with `events.unsubscribe`, so it has no paired unsubscribe.

**UDS-only methods:** `system.shutdown` and `system.gitCredential` (v2.5) are only available on the Unix-domain socket transport (a remote WSS/TCP caller is rejected with `-32001`). `system.status` and `system.requestUpdate` (v8.6, see below) are available on both UDS and WSS transports. `system.status` reports daemon liveness + transport/port/client/agent/cert-fingerprint/host-capability state, and `system.shutdown` requests a graceful daemon shutdown; both are consumed by `intentd status` / `intentd stop`. `system.gitCredential` resolves the daemon-managed GitHub credential for the `intentd git-credential` helper (see below). `pairing.getInfo`, `server.pairingInfo`, and `server.rotateToken` are likewise local-only: they are gated on the real connection origin (UDS vs TCP), so a remote (TCP/WSS) caller is rejected with `-32001` regardless of locality flags.

**`system.capabilities` is a router method, not a fast-path control (v2.3).** Unlike the `system.*` fast-path methods above (which are answered by the composition root's control surface), `system.capabilities` dispatches through the main router to the service layer and is available on **both** UDS and WSS. It accepts optional routing-only `workspaceId` under the prepared contract and returns the machine-level capability flags; `{}` remains compatible on direct daemons:

```json
// → request
{ "jsonrpc": "2.0", "id": 1, "method": "system.capabilities", "params": {} }
// ← response
{ "jsonrpc": "2.0", "id": 1, "result": { "workspaceLabels": 1 } }
```

- Each key is a feature flag (`1` when supported); clients detect support by presence. Protocol 17.0 removed `cowSupported` with the `workspace.cowIsolation` setting.

#### `drafts.*` — draft attachments (additive, optional)

`drafts.set` accepts an **optional** `attachments` param and `drafts.get` returns it when present:

| Method | Params | Result |
| --- | --- | --- |
| drafts.get | workspaceId (req), agentId (req) | `{ text, attachments?, updatedAt } \| null` — `attachments` present only when non-empty |
| drafts.set | workspaceId (req), agentId (req), text (req), attachments (opt) | `{ ok: true, updatedAt }` — emits `draft:changed` |
| drafts.clear | workspaceId (req), agentId (req) | `{ ok: true }` — emits `draft:changed` |

- **`attachments`** is an opaque **JSON array** of FE-authored objects (e.g. image context items with base64 `imageData`), stored verbatim like workspace context items. Omitted, `null`, or an **empty array** ⇒ no attachments stored.
- A `drafts.set` with empty `text` **and** no attachments is still a **clear** (row deleted); empty `text` **with** attachments persists the row.
- The serialized `attachments` payload is capped at **25 MB**; larger payloads (and non-array `attachments`) are rejected with `-32602`.
- **Additive:** draft rows written before this field existed read back with no attachments; the `draft:changed` event payload is unchanged (`hasDraft` is `true` when text **or** attachments exist — never any content).

#### `system.status` — process resource fields (additive, optional)

During the prepared [startup contract](./startup-readiness.md), this wire method
still returns `-32012` before readiness. Only `intentd call system.status` has a
[CLI-only liveness projection](./startup-readiness.md#installed-sitter-compatibility-cli-only)
for an already-installed sitter; its exit 0 and `ready: false` JSON are not a full
status reply or application readiness. The resource fields below describe the
ordinary ready daemon, never fabricated bootstrap metrics.

The `system.status` result includes two **optional** self-process resource fields alongside the existing status payload (`running`, `listenMode`, `transports`, `port`, `clients`, `agents`, `maxAgents`, `version`, `uptimeSeconds`, `fingerprint`, `protocolVersion`, `updateSupported` (v8.7, below), `busyAgents` / `idleUpdateCheck` (v10.2, below), `host`):

```jsonc
{
  "cpuPercent": 12.5,        // optional — daemon process CPU usage
  "memoryBytes": 104857600   // optional — daemon process resident set size (RSS), in bytes
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `cpuPercent` uses the raw `sysinfo` convention: `100` = one full core, so values **may exceed 100** on multicore systems (not normalized to total capacity). The first sample after daemon startup **may read **`0` before a usage baseline is established.
- `memoryBytes` is the daemon process RSS in bytes.
- Both fields are **additive and optional**; clients must tolerate their absence and degrade gracefully. They shipped within protocol **v2.0** without a version bump (additive optional response fields; the method surface is unchanged) — clients must detect them by **presence**, not by protocol version.

#### `system.status` — host CPU usage (additive, optional)

The `system.status` result additionally reports whole-host CPU usage across all cores, distinct from `cpuPercent` (which measures only the `intentd` process):

```jsonc
{
  "hostCpuPercent": 74.2
  // ...existing status fields (cpuPercent, memoryBytes, running, listenMode, ...)
}
```

- Uses `sysinfo::System::global_cpu_usage()` in the range `[0.0, 100.0]` (`100` = all cores saturated, matching `btop` / Activity Monitor total CPU).
- Sampled in the background resource sampler (~1 s cadence) off the `system.status` read path.
- Follows the **presence-detection convention**: **omitted** — never `null` — until two samples establish a CPU delta (~1 s after daemon start), or when the OS returns a non-finite, negative, or unavailable reading.
- Administrator-only (excluded from the collaborator projection). Additive response field shipped without a protocol version bump; clients detect it by **presence**, not by protocol version.

#### `system.status` — host load averages (additive, optional)

The `system.status` result additionally reports the host's 1-, 5-, and 15-minute load averages:

```jsonc
{
  "loadAverage": {
    "one": 1.42,      // 1-minute host load average (>= 0, finite)
    "five": 1.18,     // 5-minute host load average (>= 0, finite)
    "fifteen": 0.95   // 15-minute host load average (>= 0, finite)
  }
  // ...existing status fields (cpuPercent, memoryBytes, running, listenMode, ...)
}
```

- Sampled in the background resource sampler (~1 s cadence; synchronous initial sample on the regular daemon, asynchronous on the orchestrator) via `sysinfo::System::load_average()`, so reading `loadAverage` never touches the OS on the `system.status` read path.
- Follows the **presence-detection convention**: **omitted** — never `null` — on platforms without load averages (Windows), when the OS read fails, or if any component is non-finite or negative.
- Administrator-only (excluded from the collaborator projection). Additive response field shipped without a protocol version bump; clients detect it by **presence**, not by protocol version.

#### `system.status` — child-process tree fields (additive, v6.13)

The `system.status` result additionally reports the daemon's **whole descendant process tree** — the cost `memoryBytes` above does not capture:

```jsonc
{
  "childProcesses": 24,                // process count in the daemon's descendant tree; null until first sample
  "childMemoryBytes": 5090787328,      // aggregate RSS of those processes, in bytes; null until first sample
  "childMemoryPeakBytes": 23085449216  // high-water mark of the daemon's sampled tree memory since daemon start; null until first sample
  // ...existing status fields (cpuPercent, memoryBytes, running, listenMode, ...)
}
```

- `childProcesses` counts the OS processes in the daemon's descendant tree: agent provider CLIs and everything they spawn (ACP adapters, MCP bridges, an agent's own tool children), the Unsloth server, and `host.exec` children.
- `childMemoryBytes` is the aggregate resident memory of those processes. This is the daemon's real cost to the machine; the existing `memoryBytes` covers only the daemon binary and understates it by more than an order of magnitude once agents are live (measured on a dev seat: a 183 MB daemon owning a 21.5 GB tree). A client cannot attribute system memory pressure to agents without it.
- `childMemoryPeakBytes` is the high-water mark of the daemon's **sampled** descendant-tree memory since daemon start. It is **not** simply the maximum of the `childMemoryBytes` values a client has seen: the tree is swept every **500 ms** while an ephemeral ACP adapter chain holds a slot in the daemon-wide adapter bound (`agents.maxConcurrentAdapters`, §5.12) — one-shot `agent.completeOnce` on ACP providers, and model probes — against the 5 s cadence `childProcesses` / `childMemoryBytes` are published at, so **the peak can legitimately exceed every instantaneous value ever published**. That is deliberate: those chains live only seconds, so by the time a debug bundle is captured the instantaneous value has drained back to baseline (intentd#1139, monorepo#2107; fast cadence introduced by [intent-hq/intentd#1167](https://github.com/intent-hq/intentd/pull/1167) — measured, a 16-chain burst peaked at 6.97 GB while `childMemoryBytes` read 0 at every published sample).
- The fast cadence applies **only** to descendants spawned through the ephemeral-adapter bound — the one-shot ACP runner and the model probe. Everything else in the tree — the **auggie** route of the same quick actions (it spawns its CLI directly and takes no slot), `host.exec` children, PTY sessions, MCP bridge servers, the Unsloth server, and the tool children a long-lived agent runs — is sampled at the 5 s baseline only, so a burst from one of those that spikes and drains inside one baseline interval may not appear in the peak.
- The tree's baseline sampling cadence is **5s**. All three keys are always present on the wire and are `null` — never `0` — until the first sample lands (~5s after daemon start); `0` is a real measurement meaning an empty tree. Clients must detect them by **presence**, not by protocol version.

#### `system.status` — agent-attributed share of the tree (additive, v10.4)

The `system.status` result additionally reports how much of the descendant tree above belongs to **spawned agents**, from the same sweep:

```jsonc
{
  "agentMemoryBytes": 4831838208, // sum of the per-agent subtree buckets, in bytes; null until first sample
  "agentProcessCount": 3          // spawned agents with a live root pid in the sweep; null until first sample
  // ...existing status fields (childProcesses, childMemoryBytes, childMemoryPeakBytes, ...)
}
```

- `agentMemoryBytes` is the share of `childMemoryBytes` attributable to agents: each descendant's RSS is credited to its nearest registered agent root (the same buckets behind `agent.diagnostics`' `subtreeMemoryBytes`, §5.5, and the per-agent rows of `agent.memoryUsage`, §5.5). Descendants under no registered root — one-shot adapter chains, `host.exec` children, PTY sessions, the Unsloth server — count only in the aggregate, so `agentMemoryBytes ≤ childMemoryBytes` always; the difference is the daemon's non-agent tree cost.
- `agentProcessCount` is the number of buckets — spawned agents whose root pid was alive in the sweep — **not** a process count (the per-agent process rows live on `agent.memoryUsage`).
- Both keys follow the child-tree convention: always present on the wire, `null` — never `0` — until the first sample lands, `0` a real measurement (no live agent). Clients must detect them by **presence**, not by protocol version.

#### `system.status` — aggregate memory budget fields (additive)

When the aggregate agent memory budget is on (`agents.memoryBudgetMb` > 0, §5.12; [intent-hq/monorepo#2063](https://github.com/intent-hq/monorepo/issues/2063)), the `system.status` result additionally reports the budget's live admission state:

```jsonc
{
  "agentMemoryBudgetBytes": 21474836480, // installed budget (agents.memoryBudgetMb, in bytes)
  "agentMemoryChargedBytes": 3221225472, // what admission actually compares: last tree sample + pending correction
  "queuedSpawns": 1                      // spawns currently queued behind the admission gate
  // ...existing status fields (childMemoryBytes, running, listenMode, ...)
}
```

- `agentMemoryBudgetBytes` is the installed budget in bytes.
- `agentMemoryChargedBytes` is the byte count admission actually compares against the budget: the last descendant-tree memory sample **plus the provisional correction** for spawns admitted / processes released since that sample was taken — not the raw `childMemoryBytes` value, which lags the truth by up to one sampling period. It is additionally **absent while the budget is on but no tree sample has landed yet** (~5s after daemon start): the budget is inert until the first sample, and the field says so by omission.
- `queuedSpawns` counts the agent spawns currently parked in the admission wait queue — whether they queued on the concurrency slot cap or on the memory budget. `0` means nothing is waiting.
- Unlike the child-tree fields above (always present, `null` until sampled), all three follow the **presence-detection convention**: when the budget is off (`agents.memoryBudgetMb = 0`, the default) they are **absent** — never `null`. Reading them never perturbs admission state. Additive response fields shipped without a version bump (the method surface is unchanged); clients must detect them by **presence**, not by protocol version.

#### `system.status` — workload memory containment (additive)

On Linux the daemon runs every *workload* — agent provider CLIs and their adapter chains, MCP servers, the Unsloth model server, `ws.script` runs, setup and archive scripts, terminals and `host.exec` calls — in one shared cgroup v2 box with a memory limit, so a runaway workload is OOM-killed inside it while the daemon keeps running ([intent-hq/intent#9809](https://github.com/intent-hq/intent/issues/9809)). Each workload has its own leaf cgroup under the box. `system.status` reports it as one object:

```jsonc
{
  "workloadContainment": {
    "mode": "cgroup",                 // "cgroup" | "oomScoreAdj" | "none"
    "reason": "…",                    // why the cgroup box is not active (absent in cgroup mode)
    "memoryMaxBytes": 3271557120,     // the box's memory.max (cgroup mode only)
    "memoryCurrentBytes": 734003200,  // the box's memory.current (cgroup mode only)
    "oomKills": 1                     // OOM kills inside the box since it was created (cgroup mode only)
  }
  // ...existing status fields
}
```

- `mode: "cgroup"` — the box is active. Its ceiling is `agents.workloadMemoryMaxMb` (§5.12), or by default the host's memory (or a lower cgroup limit above the daemon, e.g. a container's) less a daemon reserve (15 % of it, the reserve clamped to 768 MiB–2 GiB). The box also gets `memory.swap.max = 0` where swap accounting exists, so workloads are killed at the ceiling instead of thrashing swap. The daemon needs a writable, delegated cgroup v2: it runs as root, or in its own systemd unit with `Delegate=memory pids`.
- `mode: "oomScoreAdj"` — Linux without a usable cgroup (not delegated, shared with other processes, read-only), or `agents.workloadMemoryMaxMb = 0`. Workloads run unboxed, but their root processes start with a raised `oom_score_adj` (scripts, terminals and `host.exec` 800; agents, adapters, MCP and model servers 500) so the kernel kills them before the daemon. `reason` says why.
- `mode: "none"` — macOS and Windows; `reason` says so.
- Administrator-only (not in the collaborator subset). Presence-detected: absent from older daemons; inside the object, unset fields are omitted, never `null`. Reading it costs two small cgroup file reads.

#### `system.status` — workspaces-root disk fields (additive)

The `system.status` result additionally reports the disk space of the **volume containing the daemon's resolved workspaces root** — in regular and orchestrator modes, the parent directory `workspace.create` provisions new checkouts under (resolved with the create path's precedence: startup-pinned `workspaces.root` (`INTENTD_WORKSPACES_DIR`) wins, then a non-empty absolute `workspace.worktreesLocation` setting, then the `~/intent/workspaces` default); in `daemon.mode = "node"`, where local workspaces are off, the resolved runner work directory (`INTENTD_EXECUTOR_WORK_DIR`, then `remoteAgents.workDir`, then `<workspace.worktreesLocation>/w` when configured, then `~/.intentd/w`). In all modes the sampled volume is resolved once at boot (a `worktreesLocation` or `remoteAgents.workDir` change applies to disk reporting on restart) — so a client can warn when provisioning is about to run out of space:

```jsonc
{
  "workspacesDiskAvailableBytes": 250790436864, // available bytes on the workspaces-root volume
  "workspacesDiskTotalBytes": 994662584320      // total bytes of that volume
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- The values describe the **mounted volume** containing the workspaces root (longest-mount-point match against the canonicalized root), not the directory's own usage — the same numbers `df` reports for that path.
- Served from a background sampler (~30s cadence, first sample taken synchronously at startup), so the status read path never touches the OS; a large delete or download may take one refresh interval to appear.
- Both fields follow the **presence-detection convention**: **absent** — never `null` or `0` — until the sampler's first sample lands, or when no mounted volume matches the root (e.g. an empty disks list in a locked-down container, or an unmounted drive letter on Windows; a merely not-yet-created root still matches its would-be volume, so absence does **not** imply the directory is missing). Additive response fields shipped without a version bump (the method surface is unchanged); clients must detect them by **presence**, not by protocol version.

#### `system.status` — daemon routing fields (additive)

The `system.status` result also includes **additive** routing fields so an authenticated client — including a **remote WSS** caller — can discover every route to the daemon and the host's name without the local-only `server.pairingInfo` / `pairing.getInfo` methods:

```jsonc
{
  "localIps": ["192.168.1.10", "10.0.0.5"], // addresses the WSS listener actually answers on (bind-aware; empty when the listener is down)
  "hostname": "studio.local",               // local OS hostname
  "prettyHostname": "Clement's Mac Studio", // OS "pretty" device name (falls back to hostname)
  "collaborationName": null, // owner-chosen sharing.machineName, null when unset/reset
  "tcAddress": "tcoWFwWCAAAQIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAHw", // tailcat address — present only while the sidecar is running
  "host": {
    "deviceKind": "macStudio",
    "hardwareModel": "Mac Studio",
    // ...existing host fields (os, arch, hasDisplay, locality, ...)
  },
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `localIps` is **bind-aware** ([intent-hq/intentd#1656](https://github.com/intent-hq/intentd/pull/1656)): it names only addresses the running WSS listener actually answers on, not a blanket interface enumeration. A listener bound to specific addresses advertises exactly those — **loopback included** when bound (this is the diagnostic surface; the pairing surfaces below filter loopback out), and since `127.0.0.1` is always bound alongside a specific `server.bindAddress` set ([intent-hq/intentd#1695](https://github.com/intent-hq/intentd/pull/1695); §1.1) it always appears here next to the configured addresses — while an unspecified bind falls back to enumerating the machine's local addresses (virtual/container interfaces skipped): non-loopback IPv4 for `0.0.0.0`, plus non-link-local IPv6 for `::` — link-local (`fe80::/10`) is skipped as unusable without a zone index, while ULA (`fd00::/8`) addresses are advertised (the `::` listener is bound explicitly dual-stack, so the advertised IPv4 routes are reachable on every OS). With **no live TCP listener** (UDS-only daemon, stopped/failed WSS) it is **empty** — every entry would be a dead route — instead of the historical full enumeration. Always an array, never `null`. The interface enumerations come from a background-refreshed cache (~15s TTL) but the bind-set filter runs on the read path, so a runtime `server.bindAddress` change is reflected immediately while a changed interface list may take one refresh interval to appear.
- `hostname` is the local OS hostname (falls back to `intent` when unresolvable), matching `server.pairingInfo` / `host.status`.
- `collaborationName` (additive, presence-detected) is the owner-chosen
  `sharing.machineName` override or explicit `null` when unset/reset. It appears in
  both administrator and collaborator status projections. Use it only for
  collaboration labels, preserving OS identity and personal device aliases; refresh
  on normal status polling/reconnect and clear cached overrides on `null`. Older
  daemons omit the field. See [the setting contract](./methods/settings.md#collaborator-facing-machine-name).
- `prettyHostname` ([intent-hq/intentd#1466](https://github.com/intent-hq/intentd/pull/1466)) is the OS "pretty" device name (macOS Computer Name, e.g. "Clement's Mac Studio"), falling back to `hostname` when no pretty name is available — matching `server.pairingInfo` / `host.status`. Served from the same background-refreshed cache as `localIps`/`hostname`.
- `host.deviceKind` / `host.hardwareModel` are optional, additive host-identity fields shared with `host.status` and `server.pairingInfo`. `deviceKind`, when known, is `"macMini" | "macStudio" | "laptop" | "desktop" | "server" | "cloudVm"`; `hardwareModel` is the raw OS product/model name. Both fields are omitted (never `null`) when unknown and must be detected by presence. Detection runs in the background-refreshed host cache, never on the RPC path.
- **Tailcat address format:** literal `tc` followed by case-sensitive, unpadded base64url-encoded CBOR. This is an opaque endpoint, not a DNS hostname. Preserve its case through parsing, storage, and dialing. Only trim surrounding whitespace. The examples use a dummy public key; they do not identify a live server.
- `tcAddress` (additive, [intent-hq/intentd#1623](https://github.com/intent-hq/intentd/pull/1623)) is the tailcat tunnel's stable `tc…` address (`server.tunnel.*`, §5.12), served alongside `localIps` to local and remote callers alike so a connected client can refresh its stored tunnel route from `system.status` alone. Present only while the tunnel sidecar is actually running; **omitted** — never `null` — when the tunnel is disabled or the sidecar is down (including the restart-backoff window after an unexpected sidecar exit, so the field never advertises a route nothing is serving). Same address as `server.pairingInfo` / `pairing.getInfo`; detect by presence.
- These fields are **additive** response fields shipped without a version bump (the method surface is unchanged); clients must detect them by **presence**, not by protocol version. Rationale: the caller already holds the bearer token, so serving the listen addresses on `system.status` lets a remote client (e.g. the iOS app) refresh its stored alternative routes for reconnect racing on every successful connect, while `server.pairingInfo` / `pairing.getInfo` (which also carry the token and cert fingerprint) stay local-only.

#### `system.status` — file-watch coverage fields (additive)

The `system.status` result additionally reports the daemon's live **file-watch coverage** — whether the roots the daemon *wants* watched (workspace checkouts and other watch roots) are actually registered with the OS ([intent-hq/intent#3708](https://github.com/intent-hq/intent/issues/3708), [intent-hq/intentd#1550](https://github.com/intent-hq/intentd/pull/1550)):

```jsonc
{
  "fileWatch": {
    "activeStreams": 1, // shared OS watch streams whose watcher is actually live
    "totalRoots": 12,   // watch roots currently requested, whatever their registration state
    "failedRoots": 0    // roots whose OS registration failed; 0 when coverage is healthy
  }
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `fileWatch` follows the **presence-detection convention** at object granularity: the whole object is **absent** — never `null` — until the watcher registry attaches shortly after daemon start (registry init is backgrounded so it cannot delay the UDS bind), and again once the registry is dropped at shutdown. Once attached it is **always present**, healthy or degraded — a degraded reading is a real value, never an absence — so clients must presence-detect the object, then read the counts.
- `activeStreams` counts the shared OS watch streams (groups; one `notify` watcher each) whose watcher is **actually created**. A stream stuck in the watcher-creation retry loop is NOT counted, so it reads `0` while `totalRoots > 0` under creation failure — the degradation this object exists to surface. On Linux all roots share a single global stream, so a healthy Linux daemon reads `activeStreams: 1`; on macOS streams group per parent directory, so the healthy count scales with distinct parent directories.
- `totalRoots` counts the watch roots currently requested across every stream, whatever their registration state.
- `failedRoots` counts roots whose OS registration settled as **failed** (watcher creation failure, `ENOSPC` watch-slot exhaustion, a vanished directory); a still-pending registration is not a failure. `failedRoots > 0` — or `activeStreams` below the expected count — means **degraded watch coverage**: file events under the affected roots are silently missed until a retry recovers them (the daemon retries watcher creation with capped exponential backoff and re-registers roots on recovery). On Linux the usual cause is inotify limit exhaustion — see the host-tuning guidance in [docs/ARCHITECTURE.md](../ARCHITECTURE.md#file-watching-shared-os-watchers--linux-host-limits).
- All of this is **additive** optional response content shipped without a version bump (the method surface is unchanged); clients must detect it by **presence**, not by protocol version.

#### `system.status` — file-descriptor fields (additive)

The `system.status` result additionally reports the daemon's own **open file descriptor count** next to the **soft `RLIMIT_NOFILE`** it runs under, so descriptor exhaustion (`EMFILE` on `accept`, SQLite `code: 14` "unable to open database file") is attributable from a debug bundle rather than inferred from its symptoms ([intent-hq/intent#4390](https://github.com/intent-hq/intent/issues/4390)):

```jsonc
{
  "fdCount": 312,   // open file descriptors held by the daemon process
  "fdLimit": 10240  // soft RLIMIT_NOFILE in effect (after the startup raise)
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `fdCount` is the size of the daemon's own descriptor table (`/proc/self/fd` on Linux, `/dev/fd` on macOS), sampled by the same ~1s own-process background sampler that serves `cpuPercent` / `memoryBytes` — the status read path never touches the OS. The first sample is taken synchronously before the listeners bind, so a running daemon reports it from the first `system.status` call. It excludes the transient handle the sampler itself holds while reading the table.
- `fdLimit` is the soft `RLIMIT_NOFILE` the daemon actually runs under: `intentd serve` raises its soft limit to the hard limit at startup (capped at `OPEN_MAX` = 10240 on macOS) and records the value the kernel applied, so this is the ceiling `fdCount` is measured against. It is sampled once at startup and does not change over the daemon's lifetime.
- The daemon also logs one WARN (`fd_count`, `fd_limit`) when `fdCount` reaches **80 %** of `fdLimit` — repeated at most once a minute while it stays there — and one INFO when it recovers below **60 %**; the band in between is hysteresis. The wire fields carry no threshold state; clients that want a warning compute `fdCount / fdLimit` themselves.
- Both fields follow the **presence-detection convention** and are **independent**: `fdCount` is **absent** — never `null` or `0` — on platforms without a readable per-process descriptor table (anything other than Linux/macOS), and `fdLimit` is absent where `getrlimit` is unavailable (non-Unix) or failed at startup. Additive response fields shipped without a version bump (the method surface is unchanged); clients must detect them by **presence**, not by protocol version.

#### `system.status` — `updateSupported` (additive, v8.7)

The `system.status` result additionally reports whether the daemon can act on `system.requestUpdate` (v8.6, below) — i.e. whether it is **sitter-supervised** — so a client can proactively hide an Update affordance for daemons that cannot self-update instead of failing reactively ([intent-hq/intent#3875](https://github.com/intent-hq/intent/issues/3875), [intent-hq/intentd#1582](https://github.com/intent-hq/intentd/pull/1582)):

```jsonc
{
  "updateSupported": true
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `updateSupported` is `true` **exactly** when the daemon is sitter-supervised: `<data_dir>/sitter/sitter.pid` names the daemon's **direct parent** AND that process carries a sitter binary name — the same check `system.requestUpdate` performs before signaling. It is `false` otherwise, **including on platforms without Unix signals** (where sitter supervision cannot exist).
- Evaluated at **read time** on every `system.status` call, so a supervision change mid-session (sitter started or stopped) is reflected on the next read; clients that only read on (re)connect pick it up at the next reconnect.
- `updateSupported: true` reports that the supervision check **passed at read time** — not a delivery guarantee: the sitter can exit (or signaling can fail) between the status read and a later `system.requestUpdate`, so callers must still handle that call's documented `-32603`. It also says nothing about whether an update exists — the check outcome is observed out-of-band (see `system.requestUpdate` below).
- **Additive** response field carrying the **v8.7** minor bump (the method surface is unchanged). **Always present** on 8.7+ daemons (a plain boolean, never `null`); **absent on older daemons** that predate it — clients must detect it by **presence**, not by protocol version. FE consumption is **strict**: the Update affordance (behind-pin toast action, Devices-page Update item) requires `updateSupported === true` — absence (older daemon) hides it too, while the behind-pin version state itself is still shown.

#### `system.status` — `busyAgents` + `idleUpdateCheck` (additive, v10.2)

The `system.status` result additionally reports the daemon's **in-flight turn count** and the state of the **idle-triggered update check** — the daemon→sitter handshake that keeps a busy daemon from being restarted under an agent (see `system.requestUpdate` below for the immediate variant):

```jsonc
{
  "busyAgents": 0,
  "idleUpdateCheck": {
    "enabled": true,            // updates.checkOnIdle
    "supported": true,          // handshake advertised AND sitter-supervised right now
    "lastRequestedAt": "2026-09-15T14:00:00Z",   // RFC 3339 or null
    "nextEligibleAt": "2026-09-15T15:00:00Z",    // RFC 3339 or null
    "restartPending": false,
    "runningScripts": 0,        // command-mode script runs in flight (v15.0 addition)
    "restartDeferredUntil": null // RFC 3339 while a pending restart waits on scripts
  }
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `busyAgents` is the number of agents with a **turn in flight** right now (`AgentManager::list_busy`) — the count the idle-update handshake gates on. Distinct from `agents`, which counts every live agent process (idle ones included). A plain integer, never `null`.
- `idleUpdateCheck` is **always present** (an object, never `null`):
  - `enabled` — the `updates.checkOnIdle` setting (§5.12), read live.
  - `supported` — idle checks **will actually be sent**: the supervising sitter advertised the handshake at boot (`INTENTD_SITTER_IDLE_RESTART`) **and** the daemon is sitter-supervised at read time (the same probe as `updateSupported`). `false` under an older sitter without the SIGUSR2 handler even when supervised, `false` when unsupervised even if the marker was set, and constantly `false` on platforms without Unix signals.
  - `lastRequestedAt` — when the daemon last sent (or last failed to send) the sitter an idle-mode check; `null` before the first request.
  - `nextEligibleAt` — the earliest time the interval rule (`updates.idleCheckIntervalMinutes`, counted from the later of daemon start and the last request) allows another request; `null` while the requester is disabled (handshake not advertised or `checkOnIdle` off). A time in the past means the interval has elapsed and only the idle-grace condition is outstanding.
  - `restartPending` — the sitter announced a **staged** newer version and the daemon will exit for the restart at the next moment `busyAgents` is `0` and no command script or provider background worker (§5.5b) is running (see `runningScripts` and `restartDeferredUntil`). Further idle checks are suppressed meanwhile.
  - `runningScripts` — the number of **command-mode** `script.*` runs in flight right now (status `starting`, `running` or `restarting`), including local runs, workspace home runs, remote agents' machine runs, and other backends' runs on this machine. Service-mode scripts never count. A plain integer, never `null`; added within 15.0, so older daemons omit it.
  - `restartDeferredUntil` — while `restartPending` is `true` and running command scripts or provider background workers (§5.5b) are holding the restart, the time the daemon stops waiting for them (90 minutes after they first held the restart alone) and restarts anyway; `null` otherwise. Added within 15.0, so older daemons omit it.
- **Mechanism.** While `enabled` and `supported`, the daemon itself asks the sitter for an update check (SIGUSR2 — check for updates and only **stage** what is found, never restart), rate-limited to once per `updates.idleCheckIntervalMinutes` and only after the daemon has been **continuously idle** (no turn in flight, no command-mode script running, and no provider background worker running; hooks, PR monitors, subscriptions, queued messages and service-mode scripts do not count as busy) for `updates.idleGraceSeconds`. When a newer version is staged the sitter signals the daemon back (SIGUSR2), which sets `restartPending` and exits for the restart only once no turn is in flight and no command script or provider background worker is running. The wait for turns is uncapped; the wait for command scripts and background workers is capped at 90 minutes from when they alone hold the restart, after which the restart proceeds and any still-running script or provider is stopped (`restartDeferredUntil` shows that deadline). `system.requestUpdate` (SIGUSR1, below) is unchanged and still restarts **immediately** when a newer version installs; the sitter's forced fallback for daemons that never go idle is its 12–24 h periodic check on alpha and beta, and on stable a forced restart once a staged version has waited 24 h (stable also checks at most once per UTC day, so an idle request then may make no network check).
- Timestamps are RFC 3339 UTC strings projected from the daemon's monotonic clock at read time (whole-second precision).
- **Additive** response fields carrying the **v10.2** minor bump (the method surface is unchanged). **Absent on older daemons** — clients must detect them by **presence**, not by protocol version, and tolerate their absence.

#### `system.status` — connected-daemon counts (additive)

The `system.status` result additionally counts the live daemon-to-daemon links of [remote machines](./methods/nodes.md#daemon-to-daemon-remote-machines), in both directions:

```jsonc
{
  "remoteLinks": {
    "backends": 1, // other daemons (backends) this machine runs agents for, linked now
    "machines": 2  // exposed machines this daemon, as backend, is linked to now
  }
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `backends` counts the executor credentials with at least one open inbound link to this machine — the `executor.list` rows with `connected: true`. Each credential is minted for one backend, so this is one per linked backend; a backend holding two connected credentials counts twice.
- `machines` counts exposed machines this daemon holds a live outbound link to — the `remoteMachines.list` rows in state `connected`.
- Both are live counts: `0` when nothing is linked, and they drop as soon as a link closes.
- Follows the **presence-detection convention**: a daemon that implements it always serves the object; older daemons **omit** `remoteLinks` (never `null`). Clients must detect it by **presence**, not by protocol version.
- The per-agent memory of agents run for a backend is on `agent.memoryUsage` (§5.5), tagged `remoteOwner`.

#### `system.status` — runner waits (additive)

On a machine that runs agents for backends ([remote machines](./methods/nodes.md#daemon-to-daemon-remote-machines)), the `system.status` result additionally says what each backend's runner waits on now. [Diagnose a stuck runner](./methods/nodes.md#diagnose-a-stuck-runner) says how to read it.

```jsonc
{
  "runnerWaits": [
    {
      "backend": "Studio",                 // the backend's name
      "launches": [                        // launches not started yet, longest waiting first
        {
          "agentId": "agent-1",
          "workspaceId": "ws-1",
          "stage": "homeLock",             // checkoutRemoval | reclaim | homeLock | homeSetup | checkout | provider
          "homeId": "home-1",              // only for an agent in a workspace home
          "waitedMs": 840000,              // since the launch arrived
          "stageMs": 840000                // since it entered `stage`
        }
      ],
      "homeLocks": [                       // home locks held or waited for
        {
          "homeId": "home-1",
          "lock": "home",                  // home (open, reopen, push, stop, purge) | stop (one stop at a time)
          "holder": { "op": "open", "heldMs": 842000 },
          "waiters": [{ "op": "reopen", "waitedMs": 840000 }]
        }
      ],
      "cacheLock": {                       // the checkout caches' lock, only while held or waited for
        "holder": { "op": "seed", "heldMs": 1200 },
        "waiters": []
      }
    }
  ]
  // ...existing status fields (running, listenMode, transports, port, ...)
}
```

- `runnerWaits` has one entry per backend this machine runs agents for, sorted by `backend`, also while that backend's link is down (its launches and locks can still be stuck); `[]` when there is none. Omitted on a daemon without the executor (Windows, or before startup installs it) and on the multi-tenant server (`intentd-server`).
- For a launch waiting before its agent exists (`checkoutRemoval`, `reclaim`), `stageMs` counts from the start of the current wait, so it can be less than `waitedMs`.
- `holder` is omitted while a lock is free and only waited for (a moment between holders). `waiters` are longest waiting first.
- `op` and `stage` values are diagnostic names, not a closed set: clients show them as text.
- Administrator-only: a collaborator's `system.status` omits it.
- Follows the **presence-detection convention**: older daemons **omit** `runnerWaits` (never `null`).

#### `system.gitCredential` (UDS-only, v2.5)

Resolves the daemon-managed GitHub credential for the `intentd git-credential` helper (monorepo#884): the daemon-spawned children (PTY terminals, agent provider shells) run the helper as a github.com-scoped git credential helper, and the helper fetches the credential from the daemon over UDS on demand — no token bytes in child environments.

**Request:** `{ pid?: number, protocol?: string, host?: string }` — `pid` is the calling helper's self-reported process id, used only for audit logging; missing or non-numeric values are tolerated (treated as absent), never rejected. `protocol`/`host` are the git-credential attributes the helper forwards so the daemon re-checks the scope gate server-side: the credential is granted only for `protocol=https` + `host=github.com` (case-insensitive, exact host), so an arbitrary local UDS caller cannot obtain the credential for another scope (defense in depth — the helper already applies the same gate before calling).

**Response:**

```json
// ← credential available
{ "credential": { "username": "x-access-token", "password": "gho_…" } }
// ← no credential available (still a success response, not an error)
{ "credential": null }
```

- `credential` is `null` when no credential is available — the scope gate missed (`protocol`/`host` absent or not `https`/`github.com`), the `sourceControl.github.exposeGitCredentialToChildren` setting is off, or no token resolves via the `sourceControl.github.tokenSource` chain. The cases are deliberately indistinguishable on the wire.
- **UDS-only:** a remote (TCP/WSS) caller is rejected with `-32001 "system.gitCredential is available over UDS only"` — the credential must never cross the network.
- Each grant is audit-logged by the daemon (requesting pid only; the token value is never logged).

#### `system.requestUpdate` (v8.6)

Asks the daemon's supervising [`intentd-sitter`](https://github.com/intent-hq/intentd) to run an update check **now** ([intent-hq/intentd#1546](https://github.com/intent-hq/intentd/pull/1546)): the daemon locates the sitter via `<data_dir>/sitter/sitter.pid`, verifies the recorded pid is a live `intentd-sitter` process, and sends it `SIGUSR1` — the sitter's on-demand check signal. The sitter runs the check immediately (re-arming its periodic schedule) and gracefully restarts the daemon only when a newer version installs; an already-current channel or a failed check leaves the daemon running.

**Request:** `{}` (no parameters)

**Response:**

```json
{ "ok": true }
```

- Available on **both** UDS and WSS — unlike `system.shutdown`, a remote client is exactly who needs to trigger an update.
- `-32603` with a human-readable reason when the daemon is not sitter-supervised (missing/unparsable/stale pidfile, or a pidfile whose pid the OS recycled to a non-sitter process), when signaling fails, or on a platform without Unix signals.
- `{ "ok": true }` means the signal was **delivered**, not that an update exists: the check outcome (restart or no-op) is observed out-of-band (e.g. the daemon restarting, `system.status` `version`/`uptimeSeconds`).
- Clients can read `updateSupported` on `system.status` (above) to gate the update affordance instead of probing for the `-32603` failure. It is a read-time hint, not a guarantee: supervision can change between the status read and this call, so callers must still handle `-32603` here.
- This is the **immediate** variant: a newer version installs and the daemon restarts right away, in-flight turns included. The daemon separately runs **idle-triggered** checks on its own (SIGUSR2 to the sitter, rate-limited, only while no turn is in flight) and exits for a staged update only when idle — observable via `system.status` `idleUpdateCheck` / `busyAgents` (v10.2, above). The sitter's forced fallback is its 12–24 h periodic check on alpha and beta, and a forced restart 24 h after staging on stable.

#### Exact-version `system.requestUpdate` (additive, v10.3)

An authenticated UDS or WSS caller may request `{ "targetVersion": "0.9.99" }`.
It MUST first read `system.status` and require `exactUpdateSupported === true`.
Older daemons ignore unknown parameters; **never** send a target without the
capability and never retry it as a parameterless channel update.

`exactUpdateSupported` is always a boolean on supporting daemons. It requires Unix
sitter supervision (verified direct parent, process name, and pid range) and the
sitter's `INTENTD_SITTER_EXACT_UPDATE=1` handshake, which guarantees serialized
installer/state mutations. An older sitter must be updated manually before this
capability becomes available. `updateSupported` retains its channel-update meaning.

- The target is a bare SemVer release identifier, at most 128 bytes, with no `v`
  prefix, whitespace, path/URL components, or build metadata. Prereleases are allowed.
  Malformed targets, null, non-string targets, and unknown parameters return `-32602`.
- The target must be strictly newer than the running daemon; current/older targets,
  unsupported supervision, and overlapping requests return `-32603` immediately.
  When `state.json` already records a newer version than the target (for example,
  staged by an idle update check while the older daemon is still running), a
  complete installation on disk is preserved without downgrading and activated by
  the restart-only `SIGHUP`; an incomplete or missing newer installation is
  rejected asynchronously with `targetUpdate.state: "failed"` after acceptance.
  Parameterless channel requests are rejected while an exact update is active.
- Acceptance returns `{ "ok": true, "targetVersion": "0.9.99" }`; it does not mean
  installation succeeded. Installation runs off the connection read loop, using
  platform-derived assets and checksum sidecars from fixed release hosts. Channel
  configuration is preserved. Archive verification or installation failure leaves
  the daemon running and does not trigger a channel fallback.
- `system.status.targetUpdate` is absent before the first request and after restart.
  During the operation it is `{ "targetVersion": "0.9.99", "state": "installing" }`,
  then `state: "restarting"`. Failure is `{ "targetVersion": "0.9.99", "state": "failed", "message": "…" }`;
  a failed operation may be retried. There is no progress event.
- After installation (or when a complete version at or above the target is already
  staged on disk) the daemon re-verifies the sitter and sends restart-only
  `SIGHUP`, without a channel check. Clients poll status, tolerate the restart
  disconnect, reconnect using existing credentials/fingerprint, and confirm
  `system.status.version` is at least the requested target by SemVer precedence
  (`>= targetVersion`) before reporting success: a reported `v` prefix and build
  metadata may be ignored, while a reconnected version still older than the target
  is a failure. The request and acceptance `targetVersion` remain the exact bare
  release identifier. Polling must be bounded.

#### `pairing.getSelfInfo` (current authenticated person)

The 10.9 personal pairing fast path is specified in [§5.49](./methods/shared-host-membership.md#persistent-personal-pairing-and-authenticated-devices).
It is callable over UDS/WSS by the current owner/member/guest and returns that connection's
persistent admitted credential with the existing pairing fields plus `principal`.
No target-principal parameter, expiry or ticket is added. Existing local-only pairing and
server-token administration below retain their separate transport guards.

#### `pairing.getInfo` (local-only)

Returns the structured QR pairing payload so local clients (the `intentd pair` CLI, desktop GUI) can render a QR code for LAN pairing.

**Request:** `{}` (no parameters)

**Response:**

```json
{
  "uri": "intent://pair?v=1&host=192.168.1.10,10.0.0.5&port=5181&fp=AA:BB:...&token=abab...&tc=tcoWFwWCAAAQIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAHw",
  "hosts": ["192.168.1.10", "10.0.0.5"],
  "port": 5181,
  "fingerprint": "AA:BB:...",
  "token": "abab...",
  "version": 1,
  "tcAddress": "tcoWFwWCAAAQIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAHw",
  "daemonMode": "regular"
}
```

- `uri` is the plaintext payload encoded in the QR code: `intent://pair?v=1&host=<ip[,ip...]>&port=<p>&fp=<sha256>&token=<t>[&mode=node][&tc=<addr>]` (query values percent-encoded where needed; `host=` may be **empty** — the hostless form, see the `hosts` bullet). The component fields (`hosts`, `port`, `fingerprint`, `token`, `version`, `daemonMode`, and — when the tunnel is up — `tcAddress`) are provided so clients can render their own payloads.
- `hosts` is the **dialable pairing host set** — bind-aware and **never containing loopback** ([intent-hq/intentd#1656](https://github.com/intent-hq/intentd/pull/1656), [intent-hq/intentd#1672](https://github.com/intent-hq/intentd/pull/1672)): a listener bound to specific addresses advertises exactly those, an unspecified bind (`0.0.0.0` / `::`) enumerates the machine's local addresses (virtual/container interfaces skipped; `::` adds non-link-local IPv6 — link-local needs a zone index, ULA included; its listener is dual-stack), and loopback (`127.0.0.1` / `::1`) is filtered out even when explicitly bound: pairing hosts feed remote devices, and loopback is not dialable from another device. With a loopback-only bind and the tunnel **up**, `hosts` is **empty** and the payload pairs **hostless** — the `host=` URI param is empty and the `tc=` route alone carries the connection. TLS fingerprint and bearer token come from the same sources as `intentd pair` and `server.pairingInfo`, so all pairing surfaces stay consistent.
- `tcAddress` (additive, [intent-hq/intentd#1623](https://github.com/intent-hq/intentd/pull/1623)) is the tailcat tunnel's stable `tc…` address (`server.tunnel.*`, §5.12). Present only while the tunnel sidecar is running; **omitted** — never `null` — when the tunnel is disabled or down; detect by presence. When present it is also appended to `uri` as the **final** `tc=` query param (percent-encoded); when absent the URI carries no `tc=` param. The param is additive: clients that predate it tolerate the unknown query param, so the URI stays parseable everywhere.
- `daemonMode` (additive, docs first) is `"regular"`, `"node"` or `"orchestrator"`, the running mode ([reported daemon mode](./methods/nodes.md#reported-daemon-mode)); older daemons omit it. In node mode `uri` also carries the hint `mode=node` before any `tc=` param; a regular or orchestrator daemon's `uri` has no `mode` param, and a link without one means a daemon that can be the current backend. The hint is not authoritative: a client trusts the mode the daemon reports after connecting. Parsers ignore unknown query params, so older clients read the link unchanged.
- **Local-only:** the payload embeds the long-lived bearer token, so remote (TCP/WSS) callers are rejected with `-32001` regardless of locality flags. Call it over UDS.
- Errors (`-32603`) when pairing is impossible, instead of minting a payload no other device can connect through:
  - **Listener down** — the TCP (WSS) listener is not running, so there is no port to embed. Carries the machine-readable discriminator `error.data = { "code": "listener-down" }` on the otherwise-unchanged `-32603` envelope ([intent-hq/intentd#1065](https://github.com/intent-hq/intentd/pull/1065); monorepo#1822) — clients (e.g. the `intentd pair` auto-enable flow) match `error.data.code` first and keep the message-prose match only as a fallback for older daemons that predate the discriminator.
  - **No dialable route** ([intent-hq/intentd#1672](https://github.com/intent-hq/intentd/pull/1672)) — the listener is up but the advertised host set is empty and no tunnel is active. A loopback-only `server.bindAddress` gets actionable guidance naming both remediations: `"listener is bound to loopback only and no tunnel is active — set server.bindAddress to a LAN address or enable the tunnel (server.tunnel.enabled) before pairing"`. An unspecified/unknown bind whose enumeration found no dialable address keeps the plain `"no non-loopback IPv4 address found — connect this machine to a network before pairing"`. Neither no-route variant carries `error.data`. When `intentd pair` turns the listener on with a loopback-only bind (the fresh-install default), it turns the tunnel on too and waits for its address, so it hits the loopback-only error only when the tunnel fails to start ([node setup and pairing](./methods/nodes.md#node-setup-and-pairing)). (Before intentd#1672 a loopback-only bind returned a success payload advertising loopback; clients must now handle the error.)

#### `server.pairingInfo` (local-only)

Returns the raw pairing/connection material — bearer token, TLS cert fingerprint, WSS port, and local addresses — so local clients can construct a remote connection or display pairing details. Unlike `pairing.getInfo`, it returns the component fields without the `intent://pair` URI envelope.

**Request:** `{}` (no parameters)

**Response:**

```json
{
  "token": "abab...",
  "certFingerprint": "AA:BB:...",
  "port": 5181,
  "path": "/ws",
  "localIps": ["192.168.1.10", "10.0.0.5"],
  "availableIps": ["192.168.1.10", "10.0.0.5", "100.64.0.3"],
  "hostname": "my-mac.local",
  "prettyHostname": "Clement's Mac Studio",
  "deviceKind": "macStudio",
  "hardwareModel": "Mac Studio",
  "tcAddress": "tcoWFwWCAAAQIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAHw"
}
```

- `token` is the long-lived bearer token (64 hex chars, §2.1); `certFingerprint` is the SHA-256 fingerprint of the daemon's TLS certificate (§1.2).
- `port` is the bound WSS port, or `null` when the TCP (WSS) listener is not running; `path` is always `"/ws"`.
- `localIps` is the **loopback-free pairing host set** — while the listener is up, the same set `pairing.getInfo` reports as `hosts` ([intent-hq/intentd#1656](https://github.com/intent-hq/intentd/pull/1656), [intent-hq/intentd#1672](https://github.com/intent-hq/intentd/pull/1672)): bind-aware (a specific bind advertises exactly its addresses; an unspecified bind enumerates local addresses, with virtual/container interfaces such as `docker*`/`veth*` skipped and non-link-local IPv6 added for `::`) and **never containing loopback**, even when loopback is explicitly bound. **May be empty** (e.g. a loopback-only bind) — with the tunnel up, `tcAddress` then carries the only dialable route. Unlike `pairing.getInfo`, this method still answers with the listener **down**: `port` is `null` and the stopped listener's bind set is no longer known, so `localIps` falls back to the non-loopback IPv4 enumeration — address material nothing is currently serving on; treat `port: null` as the listener-down signal rather than reading `localIps` as proof of a live route. Note the contrast with `system.status` `localIps`, which is the diagnostic surface, keeps bound loopback entries, and empties when the listener is down.
- `availableIps` (additive, [intent-hq/intentd#1708](https://github.com/intent-hq/intentd/pull/1708)) is the **bind-candidate set** — every non-loopback IPv4 address the machine could listen on, enumerated with the same interface filters as the unspecified-bind `localIps` fallback (virtual/container interfaces such as `docker*`/`veth*`/`br-*`/`bridge*`/`vboxnet*`/`vmnet*` skipped, deduplicated) and **not narrowed by the current bind set**: a daemon locked to loopback still reports its LAN/tailnet addresses here, so clients can offer a bind-address picker (`server.bindAddress`, §5.12) without a second enumeration surface. Loopback is never listed (clients render it themselves); IPv6 is not enumerated. Always present on daemons that serve it (may be empty on a machine with no non-loopback IPv4); absent on older daemons — detect by presence. `localIps` semantics are unchanged.
- `prettyHostname` (additive, [intent-hq/intentd#1466](https://github.com/intent-hq/intentd/pull/1466)) is the OS "pretty" device name (macOS Computer Name), falling back to `hostname` when no pretty name is available — matching `host.status` / `system.status`; detect by presence.
- `deviceKind` is an optional detected category: `"macMini" | "macStudio" | "laptop" | "desktop" | "server" | "cloudVm"`. `hardwareModel` is the optional raw OS product/model name. Both fields are additive and **omitted (never null)** when unknown; clients detect them by presence. The same values appear in the `system.status.host` block and at the `host.status` result root.
- Detection runs in the daemon's background-refreshed host cache, never on the RPC path. macOS classifies product names (with Intel model-identifier prefixes as fallback). Linux checks VM, cloud, and container signals first, then DMI chassis type, then display presence (`headless` → `server`, otherwise `desktop`). Windows and other unsupported platforms omit the fields when no model/category is known.
- `tcAddress` (additive, [intent-hq/intentd#1623](https://github.com/intent-hq/intentd/pull/1623)) is the tailcat tunnel's stable `tc…` address (`server.tunnel.*`, §5.12) — the same field `pairing.getInfo` and `system.status` carry, with the same availability semantics: present only while the tunnel sidecar is running, **omitted** — never `null` — when the tunnel is disabled or down; detect by presence.
- **Local-only:** gated on the real connection origin (UDS vs TCP), not locality flags — a remote (TCP/WSS) caller is rejected with `-32001 "server.* methods are local-only"`. Call it over UDS.

#### `server.rotateToken` (local-only)

Regenerates the bearer token and returns the updated pairing info. Legacy behavior invalidates the previous token for new connections; with `personalPairing: 1`, it also closes affected token-authenticated sessions as specified in §5.49. Trusted local UDS administration is unaffected.

**Request:** `{}` (no parameters)

**Response:** same shape as `server.pairingInfo`, with `token` set to the newly generated value.

- Rotation is rejected with `-32602 "cannot rotate token: INTENTD_AUTH_TOKEN is set (token is fixed by env)"` when the token is pinned via the `INTENTD_AUTH_TOKEN` environment variable.
- **Local-only:** same `-32001` gating as `server.pairingInfo`.

#### `host.checkAuggie`

Resolves the auggie CLI on the daemon host. **Resolution-only** ([intent-hq/intentd#977](https://github.com/intent-hq/intentd/pull/977)): no `--version` spawn and no `version` field.

**Prepared request:** `{ workspaceId?: string }`; `{}` remains compatible on direct daemons.

**Response:**

```json
{ "available": true, "path": "/Users/me/.local/bin/auggie" }
```

- `available` is `true` **iff** a path resolved; `path` accompanies it and is **omitted** when `available` is `false`.
- Resolution precedence is unchanged: the `context.auggiePath` setting (accepted when it is an existing file or symlink) → `providers.paths.auggie` → auggie auto-detection. Because nothing is executed, `available: true` means "the binary is where we would launch it from", not "the binary runs" — readiness and auth are separate concerns served by `host.providerDiscovery` and `host.providerAuthStatus` below.

#### `host.checkGit` / `host.checkNode` / `host.checkGh` *(checkNode/checkGh: v6.4)*

Detects the `git` / `node` / `gh` binary on the daemon host: PATH resolution (plus OS-common install dirs) followed by a `<path> --version` probe on a blocking thread.

**Prepared request:** `{ workspaceId?: string }`; `{}` remains compatible on direct daemons.

**Response:**

```json
{ "available": true, "version": "2.43.0", "path": "/usr/bin/git" }
```

- `available` is `true` **iff** a path resolved **and** the `--version` probe answered — a resolved binary that fails the probe reads as `{ "available": false }` (never an RPC error). `version` (trimmed probe output) and `path` accompany `available: true` and are **omitted** otherwise — unlike `host.findBinary`, whose probe is best-effort on top of resolution.
- All three probes are **uncached** — no cache anywhere on the path ([intent-hq/intentd#1064](https://github.com/intent-hq/intentd/pull/1064), unlike the 60-second positive cache on `host.findBinary` / `host.toolAvailability`) — so a fresh install is seen immediately on the next call; the FE setup checks rely on this ([intent-hq/cloudlands-fe#979](https://github.com/intent-hq/cloudlands-fe/pull/979)).

#### `host.providerAuthStatus`

Daemon-owned provider auth probes: reports whether each CLI-backed agent provider is authenticated, so clients consume verdicts instead of orchestrating auth-check commands themselves.

**Request:** `{ "providerId": "grok", "force": true }` — both probe parameters optional; the prepared contract also accepts optional routing-only `workspaceId`. `providerId` scopes the sweep to a single provider; it must be a non-empty string when present, and an unknown, empty, or non-string `providerId` yields `-32602`. `force` must be a boolean when present (`-32602` otherwise).

**Response:**

```json
{
  "providers": [
    { "id": "auggie", "authenticated": true },
    {
      "id": "claude-code",
      "authenticated": true,
      "identity": { "email": "dev@example.com", "orgName": "Example Org", "subscriptionType": "max" }
    },
    { "id": "grok", "authenticated": null }
  ]
}
```

- Without `providerId`, the sweep covers all probe-able providers: `auggie`, `claude-code`, `codex`, `opencode`, `droid`, `grok`, `pi`, `antigravity`, `cursor`. With `providerId`, the `providers` array contains only that provider.
- `authenticated` is tri-state: `true` (probe confirmed logged in), `false` (probe confirmed logged out), `null` (unknown — probe failed or timed out, or the provider is not installed). Not-installed providers are never probed, except those that run through npx (next bullet).
- **No installed CLI.** A provider that runs through npx (a `hasNpxFallback: true` row, when npx resolves) is probed through it, without ever downloading: the daemon first checks that the pinned package (`claude-code` / `codex`: Intent's bundled CLI package) is already cached (`npx --no --package <pkg> -- node --version`). A package not yet cached by a launch or a Log in, or a provider without `auth_check_args` (`droid`), reports `null`. Otherwise its `auth_check_args` run from the cached package (`npx --no <pkg> …`) and the CLI's own tri-state verdict stands, so only an explicit logout is `false`; `opencode` keeps its readiness probe. An npx verdict is cached apart from the installed CLI's, so installing the CLI is picked up at once, and it never feeds the create/delegate auth gate.
- **Probe mechanics.** CLI-probed providers run their registry `auth_check_args`; `auggie` and `codex` ride a **generic exit-code arm** — exit 0 ⇒ `true`, non-zero ⇒ `false`, except exit 127 (command-resolution failure), spawn errors, and timeouts yield `null` — with the child's stdout and stderr **discarded**, never captured, logged, or surfaced. `grok`, `opencode`, and `cursor` keep bespoke output-sniffing arms (their stdout is piped: `grok models` exits 0 in both auth states so its output is parsed for explicit auth markers, `opencode models` requires at least one `provider/model` line beyond exit 0, and for `cursor` both stdout and stderr are piped and `cursor-agent models` is parsed as described in the Cursor note below), while `droid` and `pi` probe via their adapters instead of `auth_check_args`. `auggie` probes with `auggie token print` ([intent-hq/intentd#977](https://github.com/intent-hq/intentd/pull/977)): it has no bespoke probe any more, and the discarded output matters here because the command prints the auth session secret. The former `auggie model list` output-sniffing probe is retired.
- **Claude authentication.** `claude-code` runs the real `claude auth status` CLI and privately parses stdout as JSON; stderr is discarded, and neither the payload nor parsing errors are logged or surfaced. A top-level boolean `loggedIn` determines `authenticated: true` or `false` regardless of ordinary exit code, and both verdicts skip ACP. Missing/non-boolean `loggedIn`, malformed JSON, spawn/output errors, exit 127, signal termination, and the 8-second CLI timeout are inconclusive. Only inconclusive CLI outcomes fall back to the pinned Claude ACP adapter: an explicit auth-required error yields `false`; everything else, including a served model catalog or a failed/timed-out adapter probe, yields `null`. The catalog never proves authentication, and the fallback never confirms `true`.
- **Provider identity** *(v9.4; [intent-hq/intentd#1685](https://github.com/intent-hq/intentd/pull/1685))*: entries carry the optional `identity` object — `{ "email"?, "orgName"?, "subscriptionType"? }`, each field an optional string — captured from the same `claude auth status` JSON that decides the verdict, and **omitted entirely** when the provider supplies no identity (every provider except `claude-code` today), so pre-9.4 clients and identity-less entries see the previous shape byte-for-byte. Identity rides the cached verdict entry under the same TTL/epoch semantics as the verdict itself: a test-prompt **promotion** to a hard `true` (`host.providerTestPrompt` below) preserves the identity captured by the CLI probe, while a **demotion** to a hard `false` clears it — a logged-out provider never serves stale identity.
- **Antigravity:** the probe runs the user's `agy` (`providers.paths.antigravity` honored) as `agy acp --app-data-dir antigravity-intent-probe` and opens one session without a prompt or `authenticate`. A valid session returns `true`, even with an empty catalog; an explicit authentication-required error returns `false`; other errors return `null`. To sign in, run `agy acp --login` on the daemon host. No credential or OAuth URL enters the auth-status response.
- **Cursor** *([intent-hq/intentd#3073](https://github.com/intent-hq/intentd/pull/3073))*: discovery resolves the Cursor CLI `cursor-agent`, never a bare `agent` (a generic name that Cursor's Grok agent host channel repoints).
  Precedence: a valid `providers.paths.cursor` override; then `cursor-agent` on the enhanced `PATH`, skipped when it resolves to the Grok agent host or while Cursor's `grok-switch.json` records an active switch (the file is read from Cursor's config dir — `$CURSOR_CONFIG_DIR`, or `~/.cursor` when that is unset or empty — and only `state: "active"` counts; `"pending"` or a missing or unreadable file does not); then the newest versioned install under `~/.local/share/cursor-agent/versions/<version>/cursor-agent`.
  An override or `PATH` hit that is the Grok agent host (its real path is named `agent-host*` or lies under a non-empty `$GROK_HOME`, default `~/.grok`; an empty `$GROK_HOME` is ignored) is ignored, and a binary whose `--version` reports the Grok agent host is marked unavailable (see `host.providerDiscovery` below).
  Auth, model discovery, and sessions honor `providers.paths.cursor`.
  The auth probe runs `cursor-agent models` and parses both its stdout and its stderr (`Authentication required` is matched on either stream), never trusting the exit code alone: model rows ⇒ `true`; the explicit `Authentication required` error ⇒ `false`; a run that lists no models, or a failed or timed-out run, ⇒ `null`.
  The probe starts no chat in the user's Cursor history, and neither stream is ever logged or surfaced.
  It covers a stored `cursor-agent login` and a `CURSOR_API_KEY` in the daemon's environment alike; when both exist, the stored login wins over the key.
  The daemon never sends ACP `authenticate` to Cursor.
  To sign in, run `cursor-agent login` on the daemon host (the catalog's `loginCommandHint`).
  Model listing is session-free (`cursor/list_available_models`, with Cursor's Auto model as the default row; §5.30), and `supportsTestPrompt` is `true`, so `host.providerTestPrompt` runs a live prompt for Cursor.
- Results are cached with a **60-second TTL** and probes are single-flighted (concurrent callers join the in-flight probe). `force: true` bypasses the cache read but still joins any in-flight probe.

#### `host.providerTestPrompt` *(v9.3; [intent-hq/intentd#1657](https://github.com/intent-hq/intentd/pull/1657))*

Live end-to-end provider test: spawns the provider's ACP adapter through the same launch resolution as `agent.completeOnce` (§5.32) — `providers.paths` overrides honored, npx fallback, isolated throwaway `CODEX_HOME` for codex — runs `initialize` → `session/new` → one `session/prompt` with the literal text `"say hello"`, and tears the process down. A passed test confirms that the provider can complete a live prompt. Claude's adapter can serve its model catalog without credentials, which does not establish authentication; even a confirmed CLI login from `host.providerAuthStatus` does not guarantee that the provider can actually answer.

**Request:** `{ "providerId": "claude-code", "model": "claude-sonnet-4-5" }` — `providerId` required (a missing/empty/non-string value or an unknown provider yields `-32602`); `model` optional (must be a non-empty string when present, applied exactly as `agent.completeOnce` applies it: launch args or post-`session/new` config option, provider-dependent).

**Response** — always a **result**, never a wire error, once the provider id is known:

```jsonc
{ "ok": true }                                                    // the adapter answered the live prompt
{ "ok": false, "reason": "auth-required", "message": "..." }      // failure: structured reason + human-readable detail
```

- `reason` ∈ `"unsupported" | "not-installed" | "spawn-failed" | "auth-required" | "busy" | "timeout" | "error"`. `unsupported` = the provider opts out of the test prompt (see `supportsTestPrompt` below), answered without resolving or spawning anything; `not-installed` = no adapter could be resolved (binary not found and npx unavailable); `spawn-failed` = the adapter process could not be spawned; `auth-required` = the adapter rejected a call with an auth-required error (the same `-32000`/auth-pattern/`401` classification as the runtime spawn seam); `busy` = pre-spawn queueing pressure — the daemon-wide adapter bound never freed a slot, no provider was ever launched, and the client can back off and retry (the structured-result analogue of `agent.completeOnce`'s `adapter-busy` split, §5.32); `timeout` = the setup phase or prompt phase hit its budget with the provider actually running; `error` = any other adapter failure (JSON-RPC error, transport failure, early exit).
- Like `agent.completeOnce`, the test prompt covers the whole catalog: every provider is driven through the same ACP adapter and launch args real agent sessions spawn, and only turn completion matters. An adapter that cannot complete a bare one-shot turn surfaces a structured failure, never a wire error.
- **Any successfully completed turn is a pass** — the answer is never surfaced or streamed, and a turn that completes with no assistant text still passes. The prompt phase budget is **90 seconds** (absorbs a first-run npx package download); setup keeps the launch's npx-aware staged budgets, and the run claims a slot in the same daemon-wide adapter bound as `agent.completeOnce` (§5.32).
- **Auth-verdict cache coupling:** a passed test **promotes** the provider's cached `host.providerAuthStatus` verdict to a hard `true`; an `auth-required` failure **demotes** it to a hard `false` (the same demotion seam as the runtime spawn/prompt auth mapping) — in both directions the live result supersedes any probe already in flight. Other failure reasons leave the cache untouched.
- `providers.catalog` rows (§5.38) always include `supportsTestPrompt`, which tells clients whether a provider supports this probe. It is `false` for `unsloth` because its first prompt can trigger a long model download or load. It is `true` for the other providers, including `antigravity` and `cursor`.

#### `host.prepareProviderAdapters` (13.6, prepared)

Best-effort background preparation of detected providers' pinned npm ACP adapters
during first-time onboarding. This additive contract leads implementation; it
does not establish a shipped release or change `host.providerDiscovery`.

**Request and immediate response:**

```json
{"jsonrpc":"2.0","id":1,"method":"host.prepareProviderAdapters","params":{"providerIds":["claude-code","codex","pi"]}}
```

```json
{"jsonrpc":"2.0","id":1,"result":{"accepted":true}}
```

- `providerIds` is required: an array of at most 32 non-empty strings, each at most
  64 UTF-8 bytes. Validate the entire array before scheduling any work; malformed
  params yield `-32602` (Invalid params). An empty array is a successful no-op;
  duplicates are collapsed. Unknown IDs and known but ineligible providers are
  silently skipped, including when mixed with eligible IDs.
- The only accepted parameter is `providerIds`; reject extra keys with `-32602`.
  Clients cannot supply packages, versions, commands, arguments, environment,
  paths, a working directory, or a workspace destination.
- Authorize before scheduling: owner/administrator only, using the existing
  host-mutation policy on authenticated UDS/WSS connections. Host members and
  workspace guests receive `-32003` (Forbidden) with no work scheduled. Their
  permission to read provider discovery does not grant preparation authority.
- This is a direct daemon-host operation before workspace creation. Use the
  captured onboarding connection to the host that will launch agents; no routing
  through a focused workspace, remote node, or implicit default host.
- `accepted: true` means the daemon accepted the bounded request for best-effort
  consideration, including deduplicated/no-op requests. It does **not** mean any
  adapter is installed, ready, authenticated or even eligible, nor that background
  preparation is supported on this host's platform. Return before
  eligibility probes or package downloads finish. There is no job ID, progress
  subscription, completion event or status polling contract.

**Eligibility and effects (daemon-owned):**

Background preparation is currently supported on **Unix hosts only**. On Windows
and other non-Unix hosts, an authorized, valid request returns `accepted: true`
as a silent no-op; no preparation subprocess is started. Ordinary on-demand
adapter download and agent launch on those hosts are unchanged.

1. Re-evaluate on the daemon using its provider registry, current settings and
   discovery/launch gates; client detection is only a hint. On Unix this supports
   `claude-code`, `codex` and `pi` when their real provider CLI is detected, the
   provider is not gated off, and the effective launch route uses its pinned npm
   adapter. For Pi, retain the launch gate: missing/confirmed-too-old CLI is
   ineligible; an inconclusive version probe alone does not disqualify a detected
   CLI. Do not require or initiate authentication to prepare packages.
2. Honor the current launch resolver: Claude, Codex and Pi all retain their
   registry-pinned npm route. Legacy adapter path overrides are ignored and must
   neither suppress preparation nor count as proof of a real provider CLI.
   Require the same usable npm/npx toolchain as launch; never install or upgrade
   provider CLIs or the toolchain.
3. Select the exact package/version from the daemon registry and populate the
   same npm/npx cache and execution environment used by real launches. Isolate
   preparation from repository-local packages/configuration using launch's
   existing isolation rules. Do not run the adapter entrypoint, create an ACP
   session, prompt for login, or make a model request.
4. Run eligible providers concurrently under a bounded daemon-owned limit;
   coalesce repeated requests by effective adapter package/version and cache
   context. Bound pending work and suppress repeated successful preparation while
   the prepared cache remains usable; cache deletion or invalidation must allow
   a later request to prepare again, even in the same daemon lifetime. Failed
   attempts may retry after bounded backoff;
   repeated discovery must not create a download storm. The acknowledgement
   does not promise durable work across a daemon restart.
5. Bound attempt duration and clean up preparation subprocesses on timeout or
   shutdown. Offline, download or probe failure never blocks onboarding or marks
   a provider unusable. A concurrent first agent launch retains its normal cache
   resolution/install fallback and must not depend on preparation completing;
   concurrent cache access must remain safe.

**Client compatibility:** trigger after first-time onboarding detection, for all
detected candidate IDs, without awaiting preparation to advance onboarding or
refresh discovery. Consume rejections so there is no unhandled promise or error
dialog. An older daemon may return `-32601` (Method not found); skip preparation
for that connection, with no shell-execution fallback. Forbidden, transport and
other failures are also non-blocking, without tight retries. No capability flag
is added: this optional optimization is attempted directly and gracefully
skipped when unsupported; a numeric protocol version is not a support probe.

#### `host.providerDiscovery`

Daemon-owned provider discovery: reports which CLI-backed agent providers are installed on the daemon host (binary resolution + npx fallback status, honoring valid `providers.paths` overrides), so clients render install state without probing `PATH` themselves.

**Prepared request:** `{ workspaceId?: string }`; `{}` remains compatible on direct daemons.

**Response:**

```jsonc
{
  "providers": [
    {
      "id": "unsloth",
      "displayName": "Unsloth",
      "command": "opencode",
      "installed": true,
      "resolvedPath": "/usr/local/bin/opencode",  // optional — present when the primary binary auto-detected (never an override path)
      "hasNpxFallback": false,
      "npxOnly": false,
      "secondaryCommand": "unsloth",               // optional — dual-binary providers only
      "secondaryResolved": true,                   // optional — dual-binary providers only
      "secondaryResolvedPath": "/Users/me/.unsloth/bin/unsloth"  // optional — present only when the secondary auto-detected
    },
    {
      "id": "claude-code",
      "displayName": "Claude Code",
      "command": "npx",
      "installed": true,
      "resolvedPath": "/usr/local/bin/npx",
      "hasNpxFallback": false,
      "npxOnly": true,
      "npxPackage": "@agentclientprotocol/claude-agent-acp@1.2.3"  // optional — npx-only providers only (pinned spec)
    },
    {
      "id": "pi",
      "displayName": "Pi",
      "command": "npx",
      "installed": false,
      "resolvedPath": "/usr/local/bin/npx",
      "hasNpxFallback": false,
      "npxOnly": true,
      "npxPackage": "pi-acp@0.0.34",
      "cliCommand": "pi",                          // pi row only — the probed `pi` CLI command
      "cliResolved": true,
      "cliResolvedPath": "/usr/local/bin/pi",      // optional — present only when the CLI resolved
      "cliVersion": "0.79.0",                      // optional — present only when the version probe succeeded
      "cliVersionOk": false,
      "cliRequirement": "Pi CLI 0.81.0+",
      "unavailableReason": "pi CLI 0.79.0 is too old — Pi CLI 0.81.0+ is required by pi-acp@0.0.34"  // optional — present iff the CLI gate fires
    },
    {
      "id": "cursor",
      "displayName": "Cursor",
      "command": "cursor-agent",
      "installed": true,
      "resolvedPath": "/home/me/.local/bin/cursor-agent",
      "hasNpxFallback": false,
      "npxOnly": false,
      "cliCommand": "cursor-agent",             // cursor row — the probed Cursor CLI
      "cliResolved": true,
      "cliResolvedPath": "/home/me/.local/bin/cursor-agent",
      "cliVersion": "2026.11.05-86047df"          // optional — present when `--version` answered
      // unavailableReason (optional) — present only when the binary is the Grok agent host; installed is then false
    }
  ],
  "npx": { "resolvedPath": "/usr/local/bin/npx", "version": "10.2.4", "versionOk": true }
}
```

- `providers` carries one entry per registered provider, in registry order. `installed` reflects the daemon's binary resolution, which checks Intent-managed / native installer locations (e.g. `~/.opencode/bin/opencode`, `~/.grok/bin/grok`) ahead of the `PATH` scan (see §5.30). Since intentd#717, `installed` (and `secondaryResolved`) also honor **valid `providers.paths` overrides** — an override value that is an absolute path to an executable file (the same validation as spawn resolution) counts as installed even when auto-detection finds nothing, matching what the daemon would actually launch; invalid overrides (missing, relative, non-executable) contribute nothing. Override keys follow spawn resolution: for `unsloth` the `opencode` key covers the primary binary and the `unsloth` key covers the secondary CLI.
- `resolvedPath` is **strictly auto-detected** — an override never surfaces there — so `installed: true` can coexist with `resolvedPath` absent (valid override, nothing auto-detected).
- **`secondaryCommand` / `secondaryResolved`** *(additive, monorepo#991)* — secondary-binary attribution for **dual-binary providers** (today only `unsloth`, which requires both `opencode` and `unsloth` on the daemon host). `secondaryCommand` names the required secondary CLI and `secondaryResolved` reports whether it resolved via the same discovery precedence as the primary (including valid `providers.paths` overrides, intentd#717) — so when a dual-binary provider shows `installed: false`, clients can attribute the failure to the actually-missing binary instead of the primary `command`. The two fields are always emitted **together**, and are **omitted (never null)** for providers without a secondary requirement and for gated-off providers (gated providers are never probed, so no attribution exists). Clients detect by presence.
- **`secondaryResolvedPath`** *(additive, intentd#701)* — the secondary binary's resolved **absolute path** string, sitting alongside `secondaryCommand` / `secondaryResolved` on dual-binary provider entries. Like `resolvedPath`, it is **strictly auto-detected**: present only when the secondary **auto-detected**; omitted (never null) when nothing auto-detected or the provider has no secondary requirement. Consequently `secondaryResolved: true` can coexist with `secondaryResolvedPath` absent (valid override satisfied the requirement, nothing auto-detected) — clients must not treat `secondaryResolved: true` as implying the path field.
- `gatedOff` (optional string, not shown above) is present — with a human-readable reason — only when the provider is gated off (e.g. a required env var or feature code is missing). Gated providers skip binary probing entirely, so a gated entry never carries `resolvedPath`, `secondaryCommand`, `secondaryResolved`, or `secondaryResolvedPath` and always reports `installed: false`.
- `npxOnly` is `true` for providers with no local-binary path at all (claude-code): they are launched via `npx <package>`, `installed` reflects npx resolution, and `resolvedPath` (when present) is the npx binary. `npxPackage` (the pinned package spec) is present **iff** `npxOnly` is `true`.
- `hasNpxFallback` is `true` for providers that prefer a local binary but can fall back to an npx-launched adapter when the binary is absent — so a `hasNpxFallback: true` provider with `installed: false` may still be usable if the `npx` probe below reports `versionOk: true`. `opencode`, `auggie`, `grok`, and `droid` set it: without an installed CLI, launches, `models.list`, and `host.providerAuthStatus` run their pinned npm package through npx (`opencode-ai`, `@augmentcode/auggie`, `@xai-official/grok`, `@factory/cli`); OpenCode's free Zen models need no account. An `auggie` whose every installed binary is below its launch minimum also launches from the pinned package. Providers without an official npm package (`cursor`, `cortex`, `antigravity`, `unsloth`) and `pi` (whose adapter runs a separately installed `pi`) never set it. `claude-code` and `codex` rows set it alongside `cliResolved: false` when their CLI is missing: launches then install and run Intent's bundled CLI (see §5.30 "Codex and Claude runtime selection").
- **Adapter-declared CLI minimum** *(additive, intent-hq/intent#6982)* — a non-gated provider whose exact pinned adapter declares a dependency on its mapped underlying CLI package may carry `cliMinimumVersion` (string, derived npm range lower bound), `cliVersionRange` (string, original declaration; multiple requirements joined with ` and `), and `cliRequirement` (human-readable command plus declaration).
  The accompanying `cliCommand`, `cliResolved`, optional `cliResolvedPath`, and optional `cliVersion` describe the actual installed CLI selected for launches, never the ACP adapter or an SDK.
  `cliVersionOk` is `false` only when the parsed installed version is below the derived minimum and `true` at or above it; a newer version outside the dependency range's upper bound does **not** trigger this warning.
  Missing, failed, or unparseable probes omit `cliVersionOk` (never null); unsupported declarations or no declared lower bound omit the new minimum/range fields entirely.
  Snapshot metadata is generated from exact pinned npm packages and synchronized with pin updates; discovery does no registry/network lookup.
  Node engine, SDK dependency, and adapter version numbers are not CLI requirements.
  Discovery is descriptive: these fields do not change `installed` or add `unavailableReason`.
  `claude-code` derives its requirement from the exact Claude Agent SDK its pinned adapter depends on: that SDK's snapshotted `claudeCodeVersion` (the CLI it was built against) sets `cliMinimumVersion` to the same major.minor with patch `0`, and `cliVersionRange` is `>=` that minimum.
  Before persistent agent launches, one-shot completions, and model probes, a Codex or Claude CLI confirmed below this minimum is replaced by Intent's bundled copy of that CLI (see `cliBundledVersion` below).
  A Codex launch is rejected — reporting the detected and required versions, an upgrade action, and the bundled-install failure — only when the bundled copy cannot be installed or is itself below the minimum.
  When the bundled Claude copy cannot be installed, Claude launches keep using the installed CLI (Claude had no launch minimum before this fallback).
  A newer version outside the declaration’s upper bound is allowed; unknown/unparseable versions, a missing CLI, or absent/unsupported declarations neither select the bundled copy nor create an old-version rejection.
  This gate does not introduce a launch gate for other providers.
  Startup warning eligibility requires `cliMinimumVersion`, `cliResolved: true`, a detected `cliVersion`, and `cliVersionOk: false`.
  The legacy Pi gate below has no `cliMinimumVersion` unless its adapter independently declares a CLI requirement, so its legacy fields alone never trigger the new warning.
- **Display `cliVersion`** *(additive, optional string)* — an installed, non-gated, non-npx-only row without its own CLI probe (every provider except `cursor`, which reports its version above, and the npx-only `claude-code`, `codex` and `pi`, which report it through their CLI requirement; the test-only `mock` is skipped) carries the first non-empty stdout line of its CLI's `--version`, omitted (never null) when the probe fails or times out, or the line is longer than 80 characters or contains control characters. A failed probe is remembered for a few minutes, a successful one until the binary changes.
  The probed CLI is resolved like `installed` (`providers.paths` override first, then auto-detection); `auggie` reports the first candidate that is not below its CLI minimum, as launches select it, and `unsloth` reports its own `unsloth` CLI, not the shared `opencode` primary.
  The field is descriptive only: it never changes `installed`, adds no `cliVersionOk`/`cliCommand`, and clients display just the version number.
- **`cliBundledVersion`** *(additive, optional string)* — present on a `codex` or `claude-code` row only when `cliVersionOk` is `false`: the exact version of Intent's bundled CLI that launches use instead of the installed CLI (`@openai/codex` at the adapter-declared minimum; `@anthropic-ai/claude-code` at the SDK's `claudeCodeVersion`).
  The other CLI fields keep describing the installed CLI.
  The daemon installs that exact package with the host's npm on first use (under `~/.local/share/intent/providers/bundled-cli`) and reuses it afterwards; discovery never installs, so the field does not mean the download has happened or will succeed.
  Absent for missing, unknown, current, or newer CLIs, for other providers, and from older daemons — consumers must not infer a bundled launch from `cliVersionOk: false` alone.
  Clients use it to say Intent is running its bundled CLI rather than that the provider is broken.
- **`pi` CLI verdict fields** *(additive, intentd#1044 / monorepo#1662)* — the `pi` row additionally folds in a probe of the real `pi` CLI (the binary the pinned `pi-acp` adapter spawns — distinct from npx, which only launches the adapter). These legacy fields appear on the pi row when it is not `gatedOff`; other providers may reuse them for the adapter-declared check above or, like `cursor` below, to describe their own CLI (gated rows are never probed). The probed pi row **always** carries `cliCommand` (the command probed: a non-empty `PI_ACP_PI_COMMAND` daemon-env override, else bare `pi`), `cliResolved` (whether the command resolved to an executable), `cliVersionOk` (`true` **iff** the probe confirmed the minimum version or newer), and `cliRequirement` (the pinned adapter's human-readable requirement, e.g. `"Pi CLI 0.81.0+"` for `pi-acp@0.0.34`; this value can change with the adapter pin). `cliResolvedPath` (absolute path) is present only when the CLI resolved, and `cliVersion` (the trimmed first line of `pi --version` output) only when the version probe succeeded — both **omitted (never null)** otherwise. A bare command name is resolved against the **spawn-time enhanced PATH** (npx's parent dir and `~/.augment/bin` ahead of the enriched/inherited dirs), so the probe reports the same binary the spawned pi-acp child would actually exec.
- **`pi` CLI gating** — a **missing** or **confirmed-too-old** CLI marks the pi row unavailable (it never sets `gatedOff`, which stays reserved for the env-var/feature-code mechanism above): `installed` is forced to `false` and `unavailableReason` (optional string, pi row only) carries an actionable message naming the found version (when too old), the requirement, and the adapter pin (e.g. `"pi CLI not found — Pi CLI 0.81.0+ is required by pi-acp@0.0.34"`). `unavailableReason` is also emitted on the `cursor` row (below); it is not limited to pi. An **inconclusive** probe — spawn failure, timeout, unparseable `--version` output, or a relative separator-carrying `PI_ACP_PI_COMMAND` override that did not resolve from the daemon's CWD — is **permissive**: the daemon logs a WARN and does not gate, so `cliVersionOk` is `false` but `installed` is untouched and `unavailableReason` is omitted (a changed `--version` format never false-negatives the provider). Invariant for pi: `unavailableReason` present ⇒ `installed: false` and `cliVersionOk: false`. The same gate fails agent creation fast with a clear error (instead of a silent hang) when a Pi agent is spawned against a missing/too-old CLI.
- **`cursor` CLI fields and gating** *(additive, [intent-hq/intentd#3073](https://github.com/intent-hq/intentd/pull/3073))* — when the `cursor` row is not `gatedOff` and a binary resolved (see the Cursor note under `host.providerAuthStatus` for the precedence), the daemon runs `<resolved> --version` on the binary a launch would exec (`providers.paths.cursor` honored) and folds in `cliCommand` (`"cursor-agent"`), `cliResolved` (`true`), `cliResolvedPath` (the resolved absolute path; unlike `resolvedPath` it is reported for an override too), and `cliVersion` (the trimmed first line of the `--version` output — the Cursor date-hash version such as `2026.11.05-86047df`, or the raw line otherwise) when the probe answered. The cursor row never carries `cliVersionOk`, `cliRequirement`, or the adapter-declared minimum fields. When `--version` reports the Grok agent host (`grok <x.y.z> …`) instead of a Cursor version, `installed` is forced to `false` and `unavailableReason` says so, naming `cursor-agent update --channel cursor` and `providers.paths.cursor` as fixes; spawning a Cursor agent against that binary fails fast with the same reason. A failed or unrecognized `--version` probe is **permissive** (a WARN is logged; `installed` is untouched and `unavailableReason` omitted), so a changed version format never takes the provider away. Invariant for cursor: `unavailableReason` present ⇒ `installed: false`. When nothing resolved, the row has `installed: false` and no `cli*` fields.
- **`antigravity` CLI fields** *(additive)* — a non-gated `antigravity` row carries `cliCommand` (`"agy"`), `cliResolved` (`true` iff `installed`), `cliRequirement` (`"agy >=1.5.0"`), `cliVersionRange` (`">=1.5.0"`) and `cliMinimumVersion` (`"1.5.0"`, the first agy release with `agy acp`). When the display `cliVersion` parses, `cliVersionOk` says whether it meets the minimum; it is omitted for an unknown version. A confirmed-old agy is not gated: before the next Antigravity agent launch or model refresh, the daemon runs the CLI's own `agy update` once and checks the version again. Discovery never updates. **`cliUpdateError`** *(additive, optional string)* is present only while `cliVersionOk` is `false` and the last automatic update failed within its ten-minute retry pause; it carries the actionable launch error. Clients show it as the row's warning and suggest `agy update`.
- `npx` reports the daemon's npx probe: `resolvedPath` is `null` when npx is not found; `version` is `null` when npx is missing **or** the version probe fails (a failed probe leaves `resolvedPath` set); `versionOk` is whether the resolved version meets the minimum requirement (`false` whenever `version` is `null`).

### Method aliases (2 total)

- `workspace.getBrowserClient` → `workspace.getPrimaryClient` (v18.2 compatibility alias; returns `{ browserClient }` instead of `{ primaryClient }` for older clients)
- `workspace.setBrowserClient` → `workspace.setPrimaryClient` (v18.2 compatibility alias; returns `{ browserClient }` instead of `{ primaryClient }` for older clients)

### Client-served reverse RPCs (6 total)

Of these 5 method names, `browser.exec` and `host.openInEditor` are **client-callable triggers**: the daemon validates the envelope, then serves the request. `browser.exec`'s real work always happens on the connected frontend via a reverse RPC (synthetic `rev-<n>` request id) whose result is echoed back to the original caller. `host.openInEditor`'s real work happens on the daemon host on a local connection (no reverse RPC is dispatched, §5.14) and on the connected frontend via that same reverse RPC mechanism on a remote connection. These 2 method names are **dual-role**: they appear in the dispatchable method catalog AND are also issued daemon→client as reverse RPCs on remote connections. `host.openExternal`, `host.pickApplication` and `desktop.control` are **daemon→client-only**: they are never dispatched client→server and do not appear in the dispatchable method catalog. On a remote connection the daemon is always the requester (synthetic `rev-<n>` id) and the connected client returns the result; on a local connection the daemon serves the `host.*` intents directly on the daemon host without a reverse dispatch (§5.14).

- `backends.relayCall` — make one JSON-RPC call on another backend with the app's stored credential, for the Assistant ([Assistant remote backends](./methods/agents.md#assistant-remote-backends-prepared); daemon→client only)
- `browser.exec` — browser automation (Chrome DevTools) — §5.9 (dual-role). When the caller is a client connection the reverse RPC goes back on that same connection; when the caller is an **agent** (MCP `ws.browser.exec`) or a tab-addressed `browser.navigateTab` / `browser.closeTab` (§5.45), the daemon selects the target connection under the REV-2 rules in §5.9 (capability gate `capabilities.browserExec`, §5.17; workspace pin `workspace.setPrimaryClient` / legacy alias `workspace.setBrowserClient`, §5.1)
- `desktop.control` — typed desktop preparation, startControl/endControl, lease renewal and action execution (§5.51; daemon→client only)
- `host.openExternal` — open a URL in the default browser — §5.14 (daemon→client only)
- `host.openInEditor` — open a file or directory in the user's editor — §5.14 (dual-role)
- `host.pickApplication` — prompt the user to select an application — §5.14 (daemon→client only)

> **Internal, not wire (Code Changes Review).** Diff computation/versioning (`diffs.*`), agent-attribution `trackChange`, and metrics aggregation (`metrics.calculate` and the `update*` writers) run **entirely inside the backend** with no client RPC. Diff bodies are computed/stored internally and surfaced through the `file-tracking.*` reads (§5.19) plus the change events in §6.5 — clients never call a `diffs.*` method. See the cross-cutting principle in §6.8.

> **Internal, not wire (Agent Ecosystem).** Rule **injection** — assembling the system prompt from workspace files (`AGENTS.md` / `CLAUDE.md` / `.augment/guidelines.md` / `.augment/rules/*.md`), specialization rules, and user overrides — runs **inside the backend** as agents start; only the `rules.*` read/edit methods (§5.21) cross the wire. Per-agent-type tool **denylisting** is likewise internal enforcement — there is **no** `agent.getAvailableTools` RPC. Long-term agent **memories** are an internal context source consumed by the agent runtime; no `memories.*` wire surface is exposed (see §5.22). See §6.8.

> **Internal, not wire (Integrations & Ops).** Token/credit **usage accounting** runs **inside the daemon**: usage is tallied **live** at ACP turn end from `PromptResponse.usage`, with a periodic **reconciliation scan** as fallback (§5.23); clients never trigger either — they read the result via `workspace.getTokenUsage` (§5.23) and are pushed `workspace:tokenUsage-changed`. **Observability** (tracing, structured logs, log files) is likewise daemon-internal: there is **no** `logging.*` / `telemetry.*` wire surface. See §6.8.

> Deprecated aliases. agent.subscribe/agent.unsubscribe exist in the method map but are not the canonical WebSocket subscription surface. For live event streaming use the bridge methods events.subscribe / events.unsubscribe (note the plural events.), handled directly by the server before the dispatcher — see §6. The agent.* variants create internal/agent-style subscriptions and do not wire a WebSocket client up to events.event notifications. The singular event.subscribe / event.unsubscribe spellings are no longer routable (`-32601`); the equivalent functionality is MCP-only (`ws.event.subscribe` / `ws.event.unsubscribe`, §5.10). (A bare `{ workspaceId }` `agent.subscribe` frame instead routes to the agent collection channel — see §6.9.)

Conventions used below: parameters marked **(req)** are required (a missing/`null` value yields`-32602 "Missing required parameter: <name>"`). Unless stated otherwise, every method also requires`workspaceId` (see §3.6) and may return `-32603 Internal error` if the underlying service throws.

### §5.x subsection index

The per-namespace subsections (§5.1–§5.62) live in the [methods/](./methods/) directory; the canonical § → file map is the [§5.x subsections table in the README](./README.md#5x-subsections-methods).

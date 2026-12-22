> Part of the [Intent JSON-RPC protocol docs](./README.md) — §9 Error Codes.

## 9. Error Codes

Errors use the standard JSON-RPC 2.0 `error` object `{ code, message, data? }`.

| Code | Name | When |
| --- | --- | --- |
| -32700 | Parse error | Body is not valid JSON. Always answered (id null), even for would-be notifications. |
| -32600 | Invalid Request | Not an object, jsonrpc !== "2.0", missing/empty method, or bad id type. |
| -32601 | Method not found | Unknown method (only for requests; unknown notifications are dropped). |
| -32602 | Invalid params | Details below the table. |
| -32603 | Internal error | Underlying service threw. message is "Internal error" with the original message in data for unexpected throws; many shims pass the underlying message through as message directly. Some carry a readable message and an `error.data.code`, for example clone failures (§9.1) and `base-refresh-failed` (§9.2); see the sections below. Details below the table. |
| -32005 | Conflict | Optimistic-concurrency failure: a conditional write's `expectedVersion` did not match the entity's current `rev`. `error.data = { code: "conflict", current }` carries the current entity so the client can reconcile (note conditional writes; §4, §5.6). Still returned by `note.update` (metadata and content arms), `note.updateMetadata`, `note.move`, `note.delete` and `task.updateNoteStatus` on a stale `expectedVersion`. **Not** returned by `note.setContent` for a stale `expectedVersion` **below** the current `rev`: that write three-way-merges the writer's intent onto the current text instead, or replaces last-writer-wins when no base snapshot survives (§5.2 "Three-way merge on stale `expectedVersion`"). `note.setContent` surfaces this code in exactly two cases, both without a write: an `expectedVersion` **above** the current `rev` (a rev the note never served) is rejected immediately, and a bounded read-merge-persist loop (5 attempts) whose every attempt misses its rev gate returns the last `Conflict`. The surgical writes take no `expectedVersion` on the wire but persist through the same gated loop with the `rev` of their own read as the base (`note.add`, `note.edit`, `note.editLines`, `task.updateStatus`, `task.update` merge on a miss; `task.convertBlocks` and `comment.add` re-derive from the fresh content on a miss), so they too return this code only when all 5 attempts miss. Those client writers also take turns per note within the daemon (§5.2 "Per-note write serialization"), so parallel calls on one note no longer exhaust the bound against each other; the code now surfaces only when writers outside that serialization (`note.update`, `note.restoreVersion`) keep moving the `rev`. `note.restoreVersion` takes no `expectedVersion` and never returns it. |
| -32001 | Unauthorized | Local-only guard: a remote (TCP/WSS) caller invoked a local-only fast-path method (e.g. `pairing.getInfo`, `server.pairingInfo`, `server.rotateToken`, `system.shutdown`, or `system.gitCredential`, §5). Also any method other than the four `invite.*` fast paths — `invite.inspect`, `invite.accept`, `invite.challenge`, `invite.prove` — on the unauthenticated `/invite` endpoint (§2.4, §5.48; `message`: `the /invite endpoint serves invite.inspect, invite.accept, invite.challenge and invite.prove only`; `invite.redeem`, the pre-#1965 two-phase join, keeps its §5 catalog entry only until the intentd pin advances past its removal). |
| -32003 | Forbidden | Multiplayer capability refusal (§5.48). **Without `data`:** the connection-level collaborator allowlist — a connection bound to a non-administrator principal called a method outside `COLLABORATOR_METHODS` (unknown names included, since the gate runs before `-32601`); notifications are dropped silently. **With `data: { code: "forbidden", detail }`:** the service-level gate — a collaborator **member** attempted an owner-only operation (`workspace.members.remove`, `workspace.invite.*`) or an owner-only field of `workspace.update` / `agent.update`; `detail` names the gate. Non-membership is never `-32003`: a workspace the caller is not a member of is `-32602 { code: "not-found" }`, indistinguishable from a nonexistent one. |
| -32010 | Oversized response | The serialized response to a successful request exceeded the outbound message cap (`MAX_OUTBOUND_MESSAGE_BYTES`, 40 MiB on the serialized JSON-RPC message — §1.3; intentd#743). The response is replaced at router serialization — where the request id is known — with this error echoing the id, so the client fails fast instead of hitting its RPC timeout on a silently dropped message. `message` names the method and serialized size (verbatim daemon string: `"response for <method> exceeds maximum outbound frame size: <n> bytes > <limit> bytes"`); `error.data = { code: "oversized-response", method, responseBytes, limit }`. Clients should re-request with narrower scope (e.g. path-scoped `git.diffs`, §5.6). The connection-writer cap remains a last-resort backstop for non-response messages (subscription pushes/events), which are dropped, never errored (§1.3). |
| -32011 | Server overloaded | The daemon-wide cap on outstanding slow-path RPCs (`server.maxOutstandingRpcs`, §5.12; default 256, `0` = unlimited, range 0..=100000) is reached, so the request is rejected immediately rather than queued. The cap is shared across every connection and both transports, and covers only the detached-spawn slow paths (`host.*`, `browser.*`, and router-dispatched methods); every inline fast-path method (subscriptions, `system.*`, `server.*`, `pairing.getInfo`, `drafts.*`, `client.hello`, reverse-response routing) is never rejected. `message` is the fixed string `"Server overloaded"` with no `error.data`. Notification-shaped frames (no `id`) are dropped without a response. Parse/envelope validation runs **before** a permit is claimed, so a malformed or invalid frame is still answered inline with `-32700`/`-32600` at the cap — the error matrix does not change under load. Clients should back off and retry. Changing the cap takes effect on daemon restart. |
| -32012 | Daemon not ready / startup failed (prepared) | [Startup contract](./startup-readiness.md): `data.code` is `daemon-not-ready` with `retryable: true`, `retryAfterMs` and `startup`, or `daemon-startup-failed` with `retryable: false` and `startup`. Returned before any ordinary operation is admitted, including hello. |

**-32602 Invalid params details.**

- Missing required param ("Missing required parameter: <name>"), bad workspaceId ("workspaceId is required"), non-array where an array is required, "not found" lookups, unauthorized repoPath, etc. **All** `-32602` errors carry an `error.data.code` discriminator: `"not-found"` when the addressed entity does not exist, or `"invalid-params"` for bad/missing parameters; fast-path connection-scope methods handled before the dispatcher (subscriptions, `drafts.*`, `host.*`, `browser.exec`, the `browser.*` tab-registry methods §5.45, `providers.setup.*`, `client.hello`) always emit `"invalid-params"` — so an unknown `tabId` on `browser.navigateTab` / `browser.closeTab` (`"<method>: tab not found: <tabId>"`) is `"invalid-params"`, not `"not-found"`.
- **Client rule:** the deleted-entity flow requires `error.data.code === "not-found"`; only that code means the entity is absent (deleted); any other code must not be treated as deletion.
  Errors that already attach a more specific `error.data.code` keep theirs: a `workspace.create` failure from an unresolvable base ref keeps this numeric code and its human message but adds `error.data = { code: "base-ref-unresolvable", baseRef }` so clients detect the condition from `error.data.code` instead of parsing the message; `baseRef` is the canonical (remote-prefix-stripped) ref — the same value interpolated into the human message (§5.1 worktree provisioning + `baseRef` canonicalisation).
  Every mutating call scoped to a retired workspace — database-only writes (notes, tasks, comments) included — uses this numeric code with `error.data = { code: "workspace-retired", workspaceId }` (protocol 15.2; §5.1 [Retired workspaces](./methods/workspace.md#retired-workspaces)); reads, `workspace.delete` / `workspace.cancelDelete`, the revive triggers (`workspace.unarchive`, `workspace.restore`, a user message to an agent) and per-viewer seen/attention bookkeeping are never refused with it.
  `workspace.retire` on a workspace whose folder holds the only copy of its repository or is not daemon-owned (`cow` / `direct` checkouts, `skipIsolation`, remote) uses this numeric code with `error.data = { code: "retire-unsupported", checkoutMode? }` and changes nothing.
  `workspace.retire` of a standalone `cow` / `direct` checkout refused for now — its folder holds work no remote has, or a remote agent's machine has not confirmed its final stop — uses this numeric code with `error.data = { code: "retire-refused", reason: "local-work", work }` or `{ code: "retire-refused", reason: "remote-agents", machines }` and keeps the folder (§5.1 [Retired workspaces](./methods/workspace.md#retired-workspaces)).
  On a plain-folder workspace that refusal adds `plainFolder: true` to `error.data`, with the message `workspace.retire is not available in plain-folder workspaces` (protocol 15.3).
  An operation that needs git or a forge, called for a plain-folder workspace (the mutating `accept-changes.*`, `git.*`, `file-tracking.stage` / `unstage` and `pr.refresh` methods listed in §5.1, and the agent MCP bindings `ws.git.*`, `ws.pr.*`, `ws.mr.*` and `ws.workspace.proposeSibling`), uses this numeric code with `error.data = { code: "plain-folder-unsupported", operation }` and the message `<operation> is not available in plain-folder workspaces`, and changes nothing (protocol 15.3; §5.1 [Plain-folder workspaces](./methods/workspace.md#plain-folder-workspaces)).
  A `workspace.create { plainFolder: true }` whose `repositoryPath` cannot hold a plain folder uses this numeric code with `error.data = { code: "plain-folder-path-rejected", reason, path, repositoryRoot? }` before any side effect; `reason` is `inside-git-repo` (with `repositoryRoot`), `inside-workspaces-root`, `contains-workspaces-root`, `not-a-directory` or `parent-missing`, and clients show `message` for an unknown value.
  A `workspace.create` whose `parentWorkspaceId` names no visible workspace (unknown, deleted, a hidden home record, or one the caller is not a member of) uses this numeric code with `error.data = { code: "parent-workspace-not-found", parentWorkspaceId }` before any side effect; the Assistant workspace id is ignored instead (§5.1 [Workspace lineage](./methods/workspace.md#workspace-lineage)).
  User-fixable clone failures (`path-invalid`, `destination-exists-non-empty`) also use this numeric code — see the clone failure taxonomy below.
  A `git.showFile` path resolving to a non-blob tree entry (a `160000` gitlink / submodule pin, or a `040000` tree) also uses this numeric code with `error.data = { code: "not-a-file", path, mode }` — `mode` is the octal tree-entry mode string (monorepo#1739; §5.6).
  The invite / join flow (§5.48) keeps its own user-actionable discriminators on this numeric code — `invite-not-found`, `invite-expired`, `invite-revoked`, `invite-redeemed`, `invite-pin-mismatch`, `invite-pin-unknown`, `guest-limit` / `workspace-full`, `workspace-archived` (`workspace.members.add` / `workspace.invite.create` / the `invite.prove` / `invite.accept` join commit on an archived workspace — archiving detached every guest and closed every open invite; [intent-hq/intentd#2066](https://github.com/intent-hq/intentd/pull/2066)), and the `invite.prove` / `invite.accept` outcomes `proof-invalid` / `proof-expired` / `credential-invalid` / `owner-self-join` — with the kind's fixed prose as `message`; its infrastructure-side refusals (`github-identity-required`, `primary-identity-locked`, `invite-flow-busy`, `github-unreachable`, `identity-unverifiable`, `listener-down`, `tunnel-down`) are `-32603` with the same `error.data.code` convention.

**-32603 Internal error details.**

Classified clone failures never surface as a bare "Internal error" — see the clone failure taxonomy below.
An `isNewRepo` repository-initialization failure in `workspace.create` (§5.1 new-repository initialization) keeps the bare "Internal error" message but carries the cause in `error.data` (`workspace.create: repository initialization failed: <detail>`).
The `voice.transcribe` no-API-key failure (§5.41; v4.4) keeps the bare "Internal error" message but attaches structured `error.data = { code: "voice-no-api-key", detail }` with the descriptive cause in `detail`. A local Whisper model that is not downloaded uses the same envelope with `error.data = { code: "voice-whisper-model-missing", detail }` (§5.41 "Local Whisper").
The `pairing.getInfo` listener-down failure (§5 fast-path catalog; intentd#1065, monorepo#1822) keeps its human message but attaches `error.data = { code: "listener-down" }` so `intentd pair` detects the condition without prose-matching.
The `repo.warmCache` busy rejection (§5.11; v6.10, intentd#1105) keeps its human message (`"repo cache warm already in flight for <owner>/<repo>"`) and attaches `error.data = { code: "warm-in-flight", owner, repo }` naming the repo currently being warmed, so clients stay silent without matching on prose.
The `agent.completeOnce` adapter-busy rejection (§5.32; v6.14, intentd#1146) keeps its human message (`"no free adapter slot for <providerId> after <n>ms (agents.maxConcurrentAdapters = <limit>)"`) and attaches `error.data = { code: "adapter-busy", provider, waitedMs, limit }` — `provider` is the effective provider id, `waitedMs` the **measured** time spent queued before giving up (the caller's own `timeoutMs` bounds it, so it lands at ~that value) and `limit` the effective `agents.maxConcurrentAdapters`.
Note the shape: this `data` is an **object** while every other `-32603` from `agent.completeOnce` carries a bare string, so a client reading `data` as a string must presence-check `data.code` first.
Nothing was spawned when it is returned, so the call is always safe to retry.
A **forge rate limit** ([intent-hq/intent#5627](https://github.com/intent-hq/intent/issues/5627)) — the daemon's `RateLimited` source-control error, for **every** cause the source-control classifier already maps there: a REST 403/429 with an exhausted primary quota, a secondary-limit (abuse / backoff) 403, or a GraphQL HTTP-200 `RATE_LIMIT` envelope — keeps its human message (`source control rate limited: <detail>`) and attaches `error.data = { code: "rate-limited" }` so clients tell a rate limit from any other internal error without matching on prose.
Raised by every method that reads the forge with the daemon's stored credential and already surfaced this error untyped: `github.getUser` (the alias of `sourceControl.getUser { provider: "github" }`, §5.27), the guest-side identity-proof methods `github.identityProof.create` / `.delete` and `sourceControl.identityProof.create` / `.delete` (§5.27, §5.48), and the PR reads (§5.7, §5.42 — `github.getReviewThreads` included).
The remedy is to wait for the limit to lift and retry after a backoff (a primary quota resets at its window; a secondary limit lifts sooner) — the credential is present and valid, so re-running `github.connect` does not help and a client must not render it as `github-not-connected` / "not signed in".
Additive: these errors carried no `data` before, so a client against an older daemon sees the bare `-32603`.
**Linear integration errors** (§5.28) attach structured `error.data = { code }` on the existing numeric codes so clients branch on typed categories instead of matching English error text: `not-configured` (`-32603`, no Linear API key resolved from `linear.token` or `LINEAR_API_KEY`), `rate-limited` (`-32603`, Linear HTTP 429 or GraphQL `RATELIMITED`), `unauthorized` (`-32603`, Linear rejected the configured API key via HTTP 401/403 or GraphQL `AUTHENTICATION_ERROR`), and `not-found` (`-32602`, the requested Linear entity does not exist). Each keeps a descriptive human `error.message`; other Linear API, configuration, or decode failures remain untyped `-32603` internal errors. Additive: older daemons flattened all of these into untyped `-32603` internal errors.
The multiplayer invite surface (§5.48 "Errors") keys its daemon-side refusals the same way — `error.data = { code }` with `github-identity-required` / `primary-identity-locked` / `invite-flow-busy` / `github-unreachable`, and, within v10.8, `identity-unverifiable` (`invite.prove` named a GitLab host the daemon can read neither anonymously nor through a connection of its own; message `cannot verify identity on <host>`, `error.data = { code: "identity-unverifiable", host }`);
`workspace.invite.create` also raises the pairing `listener-down` (no TCP listener) and, within v10.7, `tunnel-down` (listener up, Tailcat tunnel not running — the invite envelope is tunnel-only, §5.48 "Invite links") — as do the guest-side identity-proof methods (§5.27: `github-not-connected` / `github-scope-missing` / `github-unreachable` for `provider: "github"`, and within v10.8 `gitlab-not-connected` / `gitlab-scope-missing` / `gitlab-unreachable` for `provider: "gitlab"`);
the user-actionable invite refusals (`invite-*`, `proof-*`, `credential-invalid`, `owner-self-join`, `guest-limit`, `workspace-full`) are `-32602` with the same `data` shape.

The only custom numeric codes outside the standard `-327xx` range are `-32005` (Conflict), `-32001` (Unauthorized, local-only guard / `/invite` endpoint), `-32003` (Forbidden, multiplayer capability refusal), `-32010` (Oversized response), `-32011` (Server overloaded), and prepared `-32012` (Daemon not ready / startup failed); other server-specific conditions (e.g. "not a delegated agent", "path outside workspace", "staging `.` is blocked") are reported as `-32602`/`-32603` with a descriptive `message`. Notification-shaped requests (no `id`) never receive an error response except for parse/invalid-request failures detected before the notification status is known.

### 9.1 Clone failure taxonomy (`workspace.create`)

A failed clone/provisioning step in `workspace.create` (§5.1 clone orchestration) is classified into a typed error instead of a generic internal error (monorepo#826). The envelope is always:

- `error.message` — `workspace.create clone failed (<category>): <detail>`
- `error.data` — `{ "code": "<category>", "detail": "<detail>" }`

where `detail` is a human-readable cause: the tail of `git clone`'s stderr (bounded, ~4 KiB) with any `user[:pass]@` credential fragments in URL-like substrings redacted to `***@`. Tokens never reach the wire. The categories (`error.data.code`) and their numeric codes:

| data.code | Numeric | When |
| --- | --- | --- |
| path-invalid | -32602 | The clone destination path is missing/malformed (e.g. `clonePath` resolves to no file name) or not creatable (permission denied, read-only filesystem, could-not-create-work-tree). User-fixable: correct the path and retry. |
| destination-exists-non-empty | -32602 | The clone target already exists and is not an empty directory (detected pre-clone or reported by git). User-fixable: choose a different destination. |
| askpass-missing | -32603 | The askpass helper script could not be executed ("ssh-askpass-intent", "cannot exec … askpass", "app.asar … not a directory") — e.g. macOS quarantine relocated the app bundle so the packaged helper path is unreachable. Git's stderr drags the auth prose along with the exec failure, but this classification outranks `auth-required`: the remedy is local (move the app out of quarantine), not credentials (monorepo#837). |
| auth-required | -32603 | The remote rejected the clone for lack of credentials ("Authentication failed", "could not read Username … terminal prompts disabled", "Permission denied (publickey)", "Invalid username or password"). Shared with the credential-injection auth classification (monorepo#825). |
| repo-not-found | -32603 | The remote reports the repository does not exist ("Repository not found", HTTP 404). With credential injection in play (monorepo#825), GitHub also answers 404/not-found for private repos the presented token cannot see. |
| access-denied | -32603 | The remote refused access to an existing repository (HTTP 403, "access denied"). |
| network | -32603 | The remote could not be reached: DNS ("Could not resolve host"), connect ("Connection refused", "Network is unreachable"), timeout (including the daemon's own clone timeout), or truncated transfer ("early EOF", "remote end hung up unexpectedly"). |
| clone-failed | -32603 | Any other clone failure; `detail` still carries the sanitized stderr tail. |

Only these `data.code` values are a stable contract; clients must exact-match them and treat unknown codes as `clone-failed`. Classification is best-effort prose matching over git's stderr — the `detail` is authoritative for display, the `code` for behavior. The classified categories are shared with the streaming `git.clone` surface: a failed `git:clone:done` frame carries the same category string as `data.errorCode` when classification succeeded (§5.6, §6.5).

### 9.2 Base refresh failure (`workspace.create`) *(15.4)*

A local-repo `workspace.create` whose base branch is refreshed before the checkout
(§5.1 worktree provisioning — worktree and CoW modes) stops when that `git fetch` fails.
The failure is its own error, not a clone failure (§9.1), and nothing is left behind:
no branch, folder or row is created and no `workspace:created` is emitted. The envelope:

- numeric code `-32603`;
- `error.message` — one line, readable on its own: `Couldn't update <baseRef> from <remote>: <cause>`,
  where `<cause>` is the first meaningful line of `detail` (blank, `hint:` and `warning:` lines
  are skipped), for example
  `Couldn't update main from origin: git@github.com: Permission denied (publickey).`;
- `error.data` — `{ "code": "base-refresh-failed", "category", "detail", "baseRef", "remote" }`.

`detail` is git's full (possibly multi-line) fetch error output and, like `message`, passes through
the daemon's credential redaction (`user[:pass]@` fragments in URL-like text become
`***@`), so tokens never reach the wire. `baseRef` is the canonical branch name (remote
prefix stripped) and `remote` the remote name (default `origin`).

`category` is classified from the fetch's own outcome and stderr, checked in this order
(first match wins):

| category | When |
| --- | --- |
| timeout | The daemon itself killed the fetch at its 100 s bound (git's own "Connection timed out" is `network`) (for example an SSH prompt nobody can answer, or a slow network). |
| ssh-host-key | "Host key verification failed": the daemon's machine has never trusted this SSH host. |
| auth-required | No usable credential: "Permission denied (publickey)", "could not read Username", "terminal prompts disabled", "Authentication failed". |
| network | The remote could not be reached: "Could not resolve host", connection refused or timed out, "Network is unreachable". |
| repo-not-found | "Repository not found", "does not appear to be a git repository", or a missing remote path. |
| access-denied | The remote refused an existing repository: HTTP 403, "denied to". |
| other | Anything else, including "couldn't find remote ref <baseRef>" (the branch was deleted on the remote); `detail` still carries git's message. |

A bare "permission denied" is never read as a bad path; this classifier is
fetch-specific and does not share §9.1's clone rules. Only these `category` values are a
stable contract: clients exact-match them and treat an unknown value as `other`. The
`detail` is authoritative for display, `category` for guidance, and `code` for behavior.

**Recovery.** Clients may offer **Continue from last-fetched** only when
`error.data.code === "base-refresh-failed"`: it re-sends the same create with
`skipBaseRefresh: true` (§5.1), which starts the checkout at the existing
`refs/remotes/<remote>/<baseRef>` without fetching. Gating on the code keeps the offer
away from older daemons, which ignore the parameter. Retrying unchanged is always safe.

### Shared-host typed refusals *(10.9)*

The additive [§5.49 contract](./methods/shared-host-membership.md) keeps the numeric
error envelope. Connection allowlists still default-deny with `-32003` and no data;
service authority failures still use `{ code: "forbidden", detail }`. Host members
have their own vetted allowlist; a non-administrator is not necessarily a guest.

| Numeric code | `error.data` | Meaning/recovery |
| --- | --- | --- |
| -32602 | `{ code: "host-membership-required" }` | Workspace remove/leave cannot remove inherited host membership; an owner uses host membership administration |
| -32602 | `{ code: "invite-scope-mismatch" }` | Requested/defaulted scope differs from the valid invitation's stored scope; do not grant access or return preview metadata |
| -32602 | `{ code: "access-revoked" }` | In-flight proof's authorization generation was revoked before commit; use a fresh valid invitation flow, never replay the stale proof |
| -32003 | `{ code: "access-revoked" }` | Current credential/access revoked during personal pairing; return no pairing material and close the affected connection |
| -32602 | `{ code: "identity-mismatch" }` | Collaboration credential/selected stable ID differs or was superseded during verification; reselect/reverify the intended account |
| -32602 | `{ code: "identity-in-use" }` | Explicit profile selection would merge two existing principals; leave both intact |

Reuse `invalid-params` for invalid host-invite fields or owner removal, `not-found`
for hidden workspaces/wrong invitation namespace, the existing closed/pin/proof
invite errors for failed joins, and `identity-unverifiable` with `host` for restricted
pin or proof reads. Invitation issuance and redemption (`invite.challenge`,
`invite.prove`, `invite.accept`) with no connected owner forge (GitHub or GitLab)
raise `github-identity-required`, including when `hostMembership: 1` is supported. Existing
listener/tunnel failures, auth/scope/rate-limit errors and HTTP 401/403 semantics
remain as described in §5.49; wrong-secret responses reveal no pin or scope preview.

For member execution on a shared host, §5.49 defines
`ExecutionAuthorizationFailure { resource, reason, providerId, host, recovery }`.
An existing object-shaped typed Git/AI auth error retains its numeric code and
`data.code`, adding `data.executionAuthorization`. A previously untyped auth
failure on a new member path uses `-32603` and
`data: { code: "host-execution-authorization", executionAuthorization }`.
The existing `agent:failed` event adds the same optional diagnostic for a
classified asynchronous AI failure. Existing owner/legacy errors remain intact.

`reason` is `missing`, `rejected` (including expired/revoked) or
`insufficient-scope`; recovery names `actor: "host-owner"` with
`action: "check-git-authorization"` or `"check-ai-authorization"`. A disabled
managed GitHub helper also includes, for its HTTPS `github.com` scope,
`recovery.setting: "sourceControl.github.exposeGitCredentialToChildren"`.
Members ask the **connected host's owner** to configure/renew authorization or
review that policy/other helpers, then retry. No member credential fallback,
settings access or automatic toggle change is allowed. The safe policy comes
from `host.executionContext.gitCredentialPolicy`, never UDS credential export.
Neither configured accounts nor enabled injection proves credentials valid;
disabled injection alone does not mean Git must fail. Do not classify network,
rate-limit, repository-not-found or arbitrary terminal failures as authorization
errors. Raw credentials/provider error bodies never appear in this diagnostic.

### Cloud tenant refusals *(prepared)*

A [cloud tenant](./cloud-accounts.md#7-tenant-connections-prepared) refuses
some methods on every transport and for every caller, before any handler
runs, with `-32003` and `data: { code: "cloud-managed", detail }`. No new
numeric code. Clients match `data.code`, never the message. The refused
methods are membership and invites (the account API owns who is in a
tenant), pairing and server tokens (a cloud tenant has no owner token or
per-principal credentials), work that would run on or read the server
host, and plugin changes (`plugin.install`, `plugin.update`,
`plugin.uninstall`, `plugin.toggle`: the plugin folder is the server
process's own, shared by its tenants; `plugin.list` answers an empty list,
[§5.57](./methods/plugins.md#cloud-tenants-prepared)). `terminal.create`, `script.start`, `script.run`, `script.restart`,
`host.exec` and `host.execStream` are served in a workspace with a machine
home and refused with `cloud-managed` only where they would run on the server
host. On a cloud tenant, `file.*` writes in the Assistant workspace other
than attachments are refused (they would write the server's disk), and so is
`app.install` from a workspace path (the server has no checkout to read it
from); see [Tenant object storage errors](#tenant-object-storage-errors-prepared). A
repository workspace needs a machine or sandbox home too: a
`workspace.create` that names a repository, folder or path without one, and
the revive of a retired checkout without one, and a `workspace.import.commit`
whose archive carries a repository, are refused with `cloud-managed` before
anything is written. On the server, a create with an
empty machine list fails first with `placement-unavailable` reason
`no-agent-machine`. A chat-only create names no repository and is not
refused for this reason. Clients must not offer these actions on a cloud tenant; a
`cloud-managed` refusal is not a permission problem the user can fix in the
tenant. Self-hosted, paired and desktop connections never see this code.

### Repository service errors *(prepared)*

Cloud tenants whose repositories are served by the central repository service
(`intentd-repos`; see
[Repository service (cloud tenants)](../ARCHITECTURE.md#repository-service-cloud-tenants))
report repository limits, timeouts and storage outages using structured
`error.data.code` values on existing numeric codes. No new numeric error is
introduced. Clients match on `error.data.code`, never the message.

| Numeric code | `data.code` | `data` fields | Retryable | When |
| --- | --- | --- | --- | --- |
| -32602 | `repository-too-large` | `{ code, sizeBytes, limitBytes }` | No | Repository registration (`workspace.create`) exceeds the per-repository size limit reported by the forge (default 5 GiB). |
| -32602 | `repository-quota` | `{ code, limit, current, max }` | No | Adding a repository or uploading a pack would exceed the tenant's repository quota: `limit` is `"bytes"` (stored bytes across all packs, default 20 GiB) or `"count"` (repositories per tenant, default 100). |
| -32603 | `repository-clone-timeout` | `{ code, timeoutSeconds }` | No | Initial repository registration (`git clone --mirror`) exceeded the clone time limit (default 10 min). |
| -32603 | `repository-timeout` | `{ code, operation, timeoutSeconds }` | No | A forge fetch or push (`operation`: `"fetch"` or `"push"`) exceeded the operation time limit (default 5 min). |
| -32603 | `repository-busy` | `{ code, limit, waitedMs, retryable: true }` | Yes | The tenant reached the per-replica concurrent git operation limit (default 4) and no slot opened within the wait bound (default 30 s). Safe to retry with backoff. |
| -32603 | `repository-unavailable` | `{ code, retryable: true }` | Yes | The repository service or its backing object storage (S3) is unreachable or returned a transient storage failure. Chats, notes and homes keep working; safe to retry with backoff. |

Clone URL policy refusals (non-`https`, private/loopback/link-local host, or a
non-GitHub host for cloud v1) and a cloud tenant on a server without the
repository service configured use `-32003` with `data.code: "cloud-managed"`
(above). A node push whose pack exceeds 1 GiB remains a git receive-pack
refusal. Self-hosted tenants and desktop connections never see these codes.

### Tenant object storage errors *(prepared)*

A cloud tenant stores attachments, note assets, published files, app bundles
and script output snapshots in object storage (see
[Tenant object storage](../ARCHITECTURE.md#tenant-object-storage-cloud-tenants)).
These failures use structured `error.data.code` values on existing numeric
codes. No new numeric error is introduced. Clients match on `error.data.code`,
never the message.

| Numeric code | `data.code` | `data` fields | Retryable | When |
| --- | --- | --- | --- | --- |
| -32602 | `storage-quota` | `{ code, limit, current, max }` | No | The write would take the tenant's stored bytes for these kinds over its quota (`limit: "bytes"`, default 20 GiB). Separate from `repository-quota`. |
| -32603 | `storage-busy` | `{ code, retryable: true }` | Yes | The server's upload staging budget is full (default 8 GiB per server process). Safe to retry with backoff. |
| -32603 | `storage-unavailable` | `{ code, retryable: true }` | Yes | Object storage is unreachable or returned a transient failure, for a write or a read of these kinds. Chats, notes and homes keep working; safe to retry with backoff. |

A cloud tenant on a server without object storage configured refuses
attachment, asset, publish, app install and import writes with `-32003`
`data.code: "cloud-managed"` (above); it never falls back to the server's disk.
Self-hosted tenants and desktop connections never see these codes.

### Prepared node execution errors

The [phase 1 contract](./methods/nodes.md#errors-and-retirement-gates) reserves
structured `data.code` values for node placement, checkpoints and uncertain RPC
outcomes using existing numeric codes. No new numeric error is introduced.
These errors are future contracts; current CoW errors remain until retirement.

### Remote machine errors

The [daemon-to-daemon remote machines contract](./methods/nodes.md#remote-machine-errors)
adds structured `data.code` values on existing numeric codes. `-32602`:
`model-unavailable` (also from `agent.setModel` on a remote agent),
`profile-not-remote-compatible` (the launch rules refuse a profile or Default
configuration: not marked for remote machines, or it sets an account folder, at
placement or `agent.setModel`; data `{ providerRef, name, reason, keys }`),
`machine-not-signed-in` (a Default that relies on the machine's own sign-in, on
machines reported signed out; data `{ providerRef, machines, retryable }`),
`machine-update-required`, `machine-in-use`, and the
`placement-unavailable` reasons
`machine-unreachable`, `machine-unknown` and `machine-revoked`; `no-capacity`
gains `limit: "count" | "memory"` with its counts or bytes. `-32603`:
`machine-unreachable` (with the routes tried) and `machine-revoked` from
`remoteMachines.add` / `refresh`, and `machine-unreachable` with
`unconfirmedStops` from `remoteMachines.remove` when stops go unacknowledged.
`-32602` `machine-orchestrator`: a machine the backend dialed now runs as an
[orchestrator](./methods/nodes.md#an-orchestrator-leaves-its-backends), and the
backend removes it. `-32003` with `data.code: "node-mode"` refuses
a method outside the node-mode list. The message-prefixed
`remote-model-change-unsupported` (`-32602`, no `data.code`) is no longer
returned by `agent.setModel`; it remains only as a remote start failure when
the identity changed outside `agent.setModel` or quota failover. No new numeric error is introduced.

The [ordered machine list](./methods/nodes.md#ordered-machine-list),
[machine roles](./methods/nodes.md#machine-roles), and
[orchestrator mode](./methods/nodes.md#orchestrator-mode) add `data.code` values on
existing numeric codes: `-32602` `order-stale` from `remoteMachines.setOrder`
and `remoteMachines.setRole` (data `{ order }`, the current list), the
`placement-unavailable` reason `no-agent-machine` (an orchestrator whose list
is empty, or any host whose rows are all excluded by `onRequest` on an
unconstrained open placement), and `-32003`
`orchestrator-mode` (a local placement, a local agent start, a test prompt, a
session import, a local model server, or a `workspace.create` that would make or
adopt a folder on an orchestrator — see
[local folders on an orchestrator](./methods/workspace.md#local-folders-on-an-orchestrator)).
No new numeric error is introduced.

[Isolated sub-agents](./methods/nodes.md#isolated-sub-agents) add the
`placement-unavailable` reason `no-isolated-place` (no place can give the agent
its own checkout) and the `-32602` `data.code` `isolated-conflict` (`isolated: true`
with `isolation`, `placement.target: "local"` or a shared `placement.checkout`).
No new numeric error is introduced.

An orchestrator started as a **replica** (`INTENTD_SERVER_REPLICA=1`; off by
default, test deployments only) serves a tenant whose lease another instance holds.
It runs only the methods proven safe there and refuses every other method, router and
fast path alike, before any handler runs, with `-32003` and
`error.data = { code: "owner-required", method, leaseHolder, retryable: true }`.
`method` is the canonical method name. `leaseHolder` is the instance id of the process
that holds the tenant lease, or `null` when no live lease exists (the holder stopped
and no instance has claimed the tenant yet). Nothing was run or written, so the same
request is safe to send again to the lease holder. A non-administrator connection
still gets the collaborator allowlist's `-32003` without `data` first. No new numeric
error is introduced.

[Repository creation](./methods/integrations.md#creating-repositories) adds `-32602`
`repo-name-taken` (`github.repos.create`), `-32003`
`{ code: "forbidden", detail: "repo-create-owner-only" }` (a host Member calling
`github.repos.owners` / `create` or `sourceControl.checkout.namespaces` /
`createProject`), and the checkout unavailable reason `name-taken`. No new numeric
error is introduced.

The [setup retry](./methods/nodes.md#retrying-a-remote-agents-setup) adds
`data.code` values on `-32602` from `agent.retrySetup` and the remote agent's
`ws.workspace.retrySetup()`: `setup-retry-not-remote`, `setup-retry-not-failed`,
`setup-retry-shared-checkout`, `setup-retry-no-script`, `agent-busy` and
`agent-not-running`, plus
`machine-update-required` with `reason: "setup-retry"`; `-32603`
`machine-unreachable` when the machine does not answer. On the executor link,
`setupRetryReply.error` starts with `node-setup-retry-not-running`,
`node-setup-retry-shared` or `node-setup-retry-not-failed`. No new numeric
error is introduced.

[Workspace homes](./methods/nodes.md#workspace-homes) add `-32603`
`home-unavailable` (data `{ nodeId?, cloudMachineId?, name, lastBackupAt?,
moving?, starting?, retryable: true }`: the workspace's home is detached,
moving or a cloud home still starting, or its link dropped mid-call), `-32603` `home-reply-too-large`, and `-32602` `home-target-unavailable` (a
`workspace.setHome` target that cannot be a home), `home-moving` (a move is
already running) and `homes-unsupported` (a backend without `workspaceHomes`).
On the executor link, `node-home-unknown` refuses a home frame for a `homeId`
the machine does not hold or that is not in `leaseHomes`, and
`node-home-unsupported` a `homeOpen` on a machine with
`remoteAgents.allowHomes` off. A home terminal's `ptyExited.error` starts
with `node-pty-start-failed` (the process could not start),
`node-pty-invalid-cwd` (`cwd` leaves the home checkout) or
`node-pty-unknown` (the machine runs no such terminal).

[Node invites](./methods/nodes.md#claim-errors) add `data.code` values on existing
numeric codes. `-32602` from `remoteMachines.claim`: `invalid-node-link`,
`node-invite-invalid`, `node-invite-expired` (data `expiresAt`),
`node-invite-used`, `node-invite-revoked` and `node-invite-self`; its
`machine-unreachable` (`-32603`) and `machine-update-required` add
`inviteSpent`. `-32603` from `executor.invite.create`: `listener-down` and
`no-route`.

The [cloud machines](./methods/nodes.md#remote-machine-errors) add three
`data.code` values, also on existing numeric codes. `-32602`:
`cloud-profile-required` (placement or `agent.setModel` would send no
`profileEnv`; data `{ provider, providerRef }`), `cloud-quota` (an E2B plan
limit; data `{ provider, limit: "concurrency" | "rate" | "plan", retryAfterSeconds?,
retryable }`) and `cloud-machine-unavailable` with `reason`
`not-configured`, `key-rejected` or `entry-required` (a placement named no
E2B entry, several exist and none is `"e2b"`; with `target: "cloud"`, which
never falls back to `"e2b"`, several entries of any provider exist; data adds `entries`). All three carry the
optional `cloudMachineId` of the named E2B entry. `-32603`: `cloud-machine-unavailable` with
the other reasons (`api-error`, `template-missing`, `bootstrap-failed`,
`sandbox-lost`). With [Northflank entries](./methods/nodes.md#cloud-machines-on-northflank)
(`cloudMachineProviders: 1`), `provider` in all three datas can be
`"northflank"`, and `cloud-machine-unavailable` adds the `-32602` reasons
`project-missing` and `permission-denied` (data adds `action`). After a placement reply the same codes arrive as the agent's
`placementError.code`. With [Agent37 entries](./methods/nodes.md#cloud-machines-on-agent37)
(`"agent37"` in `providerKinds`), `provider` can be `"agent37"`, and
`cloud-machine-unavailable` adds the `-32603` reason `no-capacity` (Agent37 had
no room in the entry's region; retryable). On every provider,
`cloud-machine-unavailable` adds the `-32603` reason `relay-unreachable` (the
self-hosted relay in `server.tunnel.derpUrl` could not be used from the
sandbox; retryable; data adds `relayUrl`). With [Vercel entries](./methods/nodes.md#cloud-machines-on-vercel)
(`"vercel"` in `providerKinds`), `provider` can be `"vercel"`, with no new
reason: a missing Vercel project is `project-missing` and a token that cannot
reach the team is `permission-denied`. With [NoMac entries](./methods/nodes.md#cloud-machines-on-nomac)
(`"nomac"` in `providerKinds`), `provider` can be `"nomac"`, with no new
reason: no NoMac credit is `cloud-quota` `limit: "plan"`, and no free Mac is
`no-capacity`. No error carries a provider key or token.

### Terminal target errors

[Terminal targets](./methods/nodes.md#terminal-targets) add `-32602` with
`data.code` `terminal-target-unknown` and `terminal-target-unavailable`
(`data.reason`: `offline`, `update-required`, `home-unavailable` or
`agent-stopped`) to `terminal.create`; a machine below nodeProtocol 29 fails
with the existing `machine-update-required`. No new numeric error is
introduced.

### Truncated note read errors

The opt-in [truncated note read contract](./methods/notes-tasks.md#truncated-note-reads-additive-contract)
keys its write refusal on the existing `-32602` code.

| Numeric code | data.code | Meaning / client action |
| --- | --- | --- |
| -32602 | content-base-mismatch | A whole-content write's `baseContentBytes` does not match the resolved base, or the base is unknown. `data` adds `baseContentBytes` and `resolvedBaseBytes` (base size or `null`; never copy it into `baseContentBytes`). Nothing was written; re-read the full note before writing. |

### Message block page errors

The [capped `agent.getMessageBlock` contract](./methods/agents.md#55-agent) (`messageBlockPages: 1`)
uses the existing `-32602` code with `data.code: "invalid-params"`; nothing is changed on any of them.
The two param-shape errors are checked before any read and carry the bare message. The others
are raised after the block is read and carry the standard `invalid params: ` message prefix.

| Numeric code | Exact `error.message` | Meaning / client action |
| --- | --- | --- |
| -32602 | `maxBytes must be a positive integer` | Send a positive integer or omit it; values are clamped into [4,096, 480,000]. |
| -32602 | `offset must be a non-negative integer` | Send `0` or a `nextOffset` from the previous page. |
| -32602 | `invalid params: offset <n> is past the end of the block body (<totalBytes> bytes)` | The offset is beyond the body; restart from `0`. |
| -32602 | `invalid params: offset <n> is not on a UTF-8 character boundary` | Only use offsets returned as `nextOffset`. |
| -32602 | `invalid params: offset is not supported for this block` | The block has no pageable body (an image or another type); call without `offset`. |
| -32602 | `` invalid params: agent.editAndRegenerate: imageBlocks[<i>] … `` | A malformed block reference, or one that names a block that is not an image with stored bytes (see [§5.5](./methods/agents.md#55-agent)). |

### Desktop control errors

[§5.51](./methods/desktop.md#errors-and-verification) defines typed `desktop-*`
errors under existing numeric codes: `-32602` for inactive/stale operations and
`desktop-display-selection-required` / `desktop-display-unavailable` (ambiguous
selection or missing display, with no capture/input),
`desktop-target-mismatch` (a `windowId`-targeted action whose window is gone, not
in the frontmost app, not under the point, or covered; `data.reason` says which.
With `execution: "not_started"` the check failed before any input and nothing is injected.
With `execution: "partial"` focus changed between steps of a multistep action
(such as `type`) or `focusWindow` did not take effect: earlier input may already
have been delivered, so replaying the whole input is unsafe),
`-32603` for offline, busy, unsupported and native/transport failures, and
`-32003` for authority refusal. Action failures distinguish not-started, partial
and unknown execution; an uncertain input outcome must never be replayed.

### Secret request errors

[§5.56](./methods/secrets.md#client-facing-router-methods) uses `-32602` with
`data.code: "secret-request-unknown"` when `secret.provide` or `secret.dismiss`
names a request that is unknown, already answered, or lost on restart, and with
`data.code: "invalid-params"` for an empty or oversized value or an invalid name.
For a [remote agent](./methods/secrets.md#remote-agents), `secret.provide` uses
`-32602` with `data.code: "secret-delivery-failed"` when the value could not reach
the agent's machine (not connected, below nodeProtocol 14, or no confirmation within
10 s); the request stays pending, so the client can let the user try again.
`-32003` means the caller lacks send authority for the target agent. No error
message or `data` ever contains the submitted value. The agent-facing
`secret-unavailable` tool error is described in §5.56.

### Unsloth model switch confirmation

A user-origin `agent.sendMessage` whose turn would stop a managed Unsloth server
other agents use, to free memory for its model, is refused with `-32602` and
`error.data = { code: "unsloth-model-switch-confirmation-required", currentModel,
requestedModel, unloadedModels, agents }` before any state change. Resend with
`messageMetadata.confirmUnslothModelSwitch: true` after the user confirms
([§5.5](./methods/agents.md)).

### Prepared provider profile errors

[§5.54](./methods/provider-profiles.md) uses `-32602` with these `error.data.code`
values: `invalid-params` with `data.fieldErrors: [{ field, code, message }]` for
profile and reorder validation; `not-found` for an unknown profile id; `provider-profile-not-found` when
`settings.update` names a missing profile;
`provider-profile-in-use` with `data.inUse` when saved defaults or specialists still
select the profile; and `provider-profile-replacement-required` with
`data: { providerRef, reason }` when a qualified reference names a missing profile
or a disabled base provider. The last one never falls back to another account.
An unreadable profile file returns `-32603` with `data.code: "provider-profiles-unreadable"`.

### Intent apps *(prepared)*

An app connection ([§5.60](./methods/apps.md)) that calls a method outside the
allowlist for its permission level gets the connection-level `-32003` without `data`,
like a collaborator. The `app.*` refusals use `-32602` / `-32603` with these
`data.code` values: `app-not-found`, `app-exists`, `path-not-found`,
`invalid-manifest`, `invalid-bundle`, `level-unavailable`, `hash-mismatch`,
`not-approved`, `file-not-found`, `session-invalid`, `attach-not-first`,
`invalid-key`, `value-too-large`, `quota-exceeded`, `provider-unknown`,
`model-unknown`, `invalid-params`, `rate-limited` and `timeout`. The
[errors table](./methods/apps.md#errors) gives each one's numeric code and `data`.

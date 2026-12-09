> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5 Method Catalog.

### 5.47 Presence — `presence.*` / `note.presence.*`

Ephemeral who-is-here state for shared (multi-principal) workspaces ([intent-hq/intentd#1887](https://github.com/intent-hq/intentd/pull/1887)). Everything lives in **one in-memory table keyed by `(principal, connection)`**: nothing is persisted, both events are published **transient** (broadcast only — `event.query`, §5.10, never returns a presence row), and a daemon restart forgets it all. Two surfaces:

- **Workspace presence** — which members of a workspace are online, what they are looking at (`focus`) and which agent they are typing to (`typing`). Fed by the connection lifecycle (`client.hello` → online, close / heartbeat reap → offline) and by `presence.update`; read live on `presence:changed` (§6.5) or on demand with `presence.snapshot`.
- **Note presence** — who is viewing one note, with an optional caret. `note.presence.subscribe` is a §6.9 snapshot+delta channel whose subscription **is the "I am viewing" signal**: it holds a viewer **lease** for the connection, and `note.presence.update` moves the caller's caret.

| Method | Params | Result |
| --- | --- | --- |
| presence.update *(fast path)* | focus (req, array of `{ workspaceId (req), agentId?, noteId? }`), typing?: `{ agentId (req) }` \| `null`, discussionTyping?: `{ workspaceId (req), conversationId? }` \| `null` *(15.1)*, idle?: boolean *(18.1)* | `{ ok: true, typingSource }` — replaces the **connection's own** focus set and typing targets; `typingSource` is the connection's opaque typing handle (`ts-…`), the `source` its own entries carry in every roster |
| presence.snapshot | workspaceId (req) | `{ workspaceId, members: PresenceMember[] }` — the current `presence:changed` roster of a member workspace, on demand |
| note.presence.update *(fast path)* | workspaceId (req), noteId (req), rev (req), anchor (req), head (req) — each of the three a non-negative integer | `{ ok: true }` — the caller's own caret on a note this connection is subscribed to |

The note-presence channel pair is a §6.9 subscription channel (intercepted on the subscription fast-path like `note.subscribe` / `chat.subscribe`, so it is outside the dispatchable-name count of §5):

- `note.presence.subscribe` — params `workspaceId` (req), `noteId` (req), `replaceGroup?` → `{ subscriptionId }`, then a seq-0 `{ viewers: NoteViewer[] }` snapshot (the subscriber included) and `{ kind, viewer }` deltas.
- `note.presence.unsubscribe` — params `subscriptionId` (req), `workspaceId?` ([prepared routing context](../workspace-routing.md), optional for direct callers) → `{ success }`; releases the lease, and the viewer's `left` is published when it was the principal's last lease on the note. Workspace clients retain the source workspace through cleanup; the field does not change connection or lease ownership.

#### Shapes

```jsonc
// PresenceMember — one online member (presence:changed / presence.snapshot); optional identity since 10.9
{ "principalId": "p-…", "login": "octocat", "displayName": "Octo Cat", "avatarUrl": "https://…",
  "identity": { "provider": "github", "host": "github.com", "externalUserId": "583231" },
  "focus":  [ { "workspaceId": "ws-1", "agentId": "agent-…" }, { "workspaceId": "ws-1", "noteId": "spec" } ],
  "typing": [ { "source": "ts-…", "agentId": "agent-…", "since": "2026-09-14T12:00:00Z", "pulse": 7 } ] }

// NoteViewer — one viewer (note.presence.subscribe snapshot rows and delta `viewer`); optional identity since 10.9
{ "principalId": "p-…", "login": "octocat", "displayName": "Octo Cat", "avatarUrl": "https://…",
  "identity": { "provider": "github", "host": "github.com", "externalUserId": "583231" },
  "cursor": { "rev": 12, "anchor": 40, "head": 52 } }
```

- `principalId` is stamped by the daemon from the connection's bound principal — never a wire parameter. `login` / `displayName` / `avatarUrl` are the principal's stored profile fields; each key is **always present** and `null` when the profile has no value. The profile is read from the store once per principal and cached while the principal is present.
- **Qualified identity (10.9, additive; docs lead implementation).** Both `PresenceMember` and `NoteViewer` also carry optional `identity: Identity`, the safe `{ provider, host, externalUserId }` triple defined in [§5.48](./multiplayer.md#identity-model), from that same principal's trusted profile. It is omitted, never `null`, while unlinked or unresolved. Apply the same shape to `presence.snapshot`, `presence:changed`, and `note.presence.subscribe` snapshot/delta viewers. Client-supplied profile/identity fields cannot choose a person. Use the existing profile cache and profile-change invalidation/reprojection; this is current ephemeral presence, not a persisted author snapshot. Equal handles across providers/instances remain distinct by qualified identity and host-scoped principal ID. Missing identity does not imply owner status; the metadata grants no authority and exposes no credentials.
- `focus` is the member's focus items **in this workspace only**, deduplicated across all of the principal's connections; `agentId` / `noteId` are present only when the client set them (never `null`).
- `typing` holds **one entry per typing connection** — two clients of one person stay two entries, keyed by `source` (that connection's `typingSource`); entries are sorted by `source`. `since` is the episode start (RFC-3339), kept while the same connection keeps naming the same agent; `pulse` is a per-connection counter that advances on **every** `presence.update` naming a typing agent. Freshness is `(source, pulse)`: a receiver restarts its expiry timer when it sees a pair it has not seen before, and never compares wall clocks — a roster re-emitted for an unrelated reason (a hello, another connection's focus change) re-projects the entry unchanged, pulse included.
- `cursor` is **always present** on a viewer row: `null` until the principal's first `note.presence.update` on the note, then `{ rev, anchor, head }` (the note `rev` the offsets are relative to, §4; `anchor` / `head` are the selection ends). The `left` delta carries `cursor: null`.

#### `presence.update` — focus & typing

- Sets the whole state for **this connection** (last write wins; an omitted `typing` or `typing: null` clears the typing target). `focus` may be empty. Items are deduplicated; the same principal on several connections is aggregated in the roster.
- Requires a **completed `client.hello` on this connection** — before it, `-32602 "presence.update requires a completed client.hello on this connection"`.
- **Member+ on every target**: every `focus[].workspaceId` and the workspace of `typing.agentId` (resolved daemon-side from the agent; an unknown agent is not-found) must be a member workspace of the caller — a non-member target is `-32602 { code: "not-found" }` and nothing is applied. The administrator passes the gate for every workspace.
- `-32602 "presence.update: …"` on a malformed body: `focus` not an array, an item not an object, a missing / empty `focus[].workspaceId`, a `focus[].agentId` / `focus[].noteId` that is neither omitted / `null` (read as absent) nor a non-empty string (`"… must be a non-empty string"`), `typing` neither an object nor `null`, or a missing `typing.agentId`.
- `idle` *(18.1, optional)*: `true` while nobody is using the client's computer (no keyboard or mouse input for two minutes, or a locked or sleeping screen); omitted or `null` means `false`, and a non-boolean is `-32602 "presence.update: idle must be a boolean"`. It is never shown on the roster. The push relay publisher reads it: a linked person counts as at a computer only while a connection has a non-empty `focus` and is not `idle`. Older daemons ignore the field.
- Publishes `presence:changed` to every workspace the connection **left or entered** (the union of its previous and new workspace sets), so a client focusing a new workspace sees its roster at once.

#### Online / offline

- A connection is **online for its principal** once its `client.hello` completes. A principal's **first** live connection publishes `presence:changed` to **every workspace it is a member of**; further connections of an already-online principal publish nothing — that client reads `presence.snapshot` for its initial roster (likewise a client that attached its `events.subscribe` after its hello).
- A connection's close — clean close, heartbeat reap (§4) and daemon shutdown alike — drops its presence row and **every note lease it held**: `left` deltas first, then `presence:changed` to every member workspace when it was the principal's **last** connection, or only to the workspaces its own focus / typing touched otherwise.
- `presence.snapshot` is Member+ (`-32602 { code: "not-found" }` for a non-member or an unknown workspace); `members` lists only the workspace's currently **online** members, each with the `PresenceMember` row above.

#### Discussion typing *(15.1)*

The [workspace discussion](./multiplayer.md#555-workspace-discussions) composer
uses the existing presence channel.
`discussionTyping: { workspaceId, conversationId }` names the one discussion this
connection is typing in. Omitted `conversationId` means `"default"`; an omitted or
`null` `discussionTyping` clears it. The whole-state replacement also retains the existing agent `typing` rules. The
workspace ID must be a non-empty string naming a current member workspace.
Private conversation targets also require the caller to be a participant; owners
do not bypass this check. A new unsent composer has no target to report.
Malformed values return `-32602` Invalid params; an inaccessible or unknown
workspace returns `-32602` with `data.code: "not-found"`. Validation is atomic
with the other focus and typing targets, before replacing any connection state.

Human `presence.snapshot` replies and `presence:changed` member rows add:

```json
{ "discussionTyping": [
  { "source": "ts-opaque-connection", "conversationId": "default", "since": "2026-10-16T18:00:00Z", "pulse": 3 }
] }
```

The array is always present on a supporting daemon's human roster, empty when
idle, and contains only entries for the roster's workspace and conversations the
receiving human may access. Both snapshots and live rosters are projected for
each receiver; a private conversation ID or typing activity is never disclosed
to another workspace member who is not a participant. Each connection has one
entry, sorted by `source`. It uses the connection's existing `typingSource`;
`since` stays fixed while typing in the same workspace and conversation, and a
per-connection discussion pulse advances on each update naming that target. Another
connection's update or a repeated snapshot does not advance this pulse. Agent
`typing` entries retain their existing shape and counters.

This state is transient and contains no draft text. Disconnect removes the
connection's entry; membership changes remove unauthorized people from the
roster. Agent-owned event subscriptions cannot receive presence events, and
agent/daemon `presence.snapshot` replies omit `discussionTyping` while retaining
the rest of the authorized roster. There is no new method, event type, database
row, or history cursor.

Clients send throttled activity pulses while the visible, focused composer is
being edited. They clear the target on send, empty draft, blur, navigation,
window hiding, or loss of connection/access; merely restoring a draft is not
typing. Receivers expire each source three seconds after its last unseen
`(source, pulse)`, using local elapsed time rather than comparing wall clocks.
Re-emitting an unchanged pulse must not revive an expired entry. Clear received
state on disconnect or workspace/backend/account changes. Hide the current
person's entries, filter to the displayed conversation, and combine other
connections of the same person into one localized typing label. Older rosters
omit the field; treat omission as no discussion typing without affecting discussion history or sending.

#### Note presence channel

- `note.presence.subscribe` runs the **join first**: it is Member+ on `workspaceId` (a non-member gets the `-32602 { code: "not-found" }` error reply and **no subscription**), registers the lease, and only then acks `{ subscriptionId }` and pushes the seq-0 snapshot. The bus subscription is opened **before** the join, so the caller's own `joined` (and any racing viewer) arrives as a delta after the snapshot — idempotent over-delivery, as with the other §6.9 channels.
- A principal is a viewer while **any** of its leases on the note is live (several tabs / connections = one viewer). `joined` is published only when the principal was not yet viewing; `left` only when its last lease goes. Snapshot rows are sorted by `principalId`.
- The lease is released — and `left` published if applicable — on `note.presence.unsubscribe`, on a `replaceGroup` replacement, on connection close (including heartbeat reap), and when the subscriber's own membership of the workspace ends (the channel's membership gate ends the forwarder).
- Deltas are **payload-only** `{ kind: "joined" | "updated" | "left", viewer: NoteViewer }` — not the `added` / `updated` / `removedIds` shape of the collection channels (§6.9); there is nothing to re-read because presence is never persisted. Events for other notes of the workspace are filtered out by `noteId`.
- `note:presence` is **channel-only**: it never travels on the `events.subscribe` firehose (owner and collaborator alike — a `note:*`, exact-type or unfiltered raw subscriber of the same workspace receives none of it); it reaches only the note's lease holders.

#### `note.presence.update` — caret

- Requires a live lease **on this connection** for `(workspaceId, noteId)`: otherwise `-32602 "note.presence.update: not subscribed to this note (note.presence.subscribe first)"`. A missing / empty `workspaceId` or `noteId` is `-32602 "note.presence.update: <name> is required"`; a missing or negative `rev` / `anchor` / `head` is `-32602 "note.presence.update: <name> must be a non-negative integer"`.
- **Member+ on every call** (`-32602 { code: "not-found" }`): a lease outlives a membership removal, so the gate re-runs per update rather than once at subscribe time.
- The daemon stamps the principal and **coalesces** the resulting `note:presence { kind: "updated" }` deltas per `(principal, note)`: at most **one per 100 ms** (≤10/s), last writer wins, with a **trailing flush** so the final position always lands. A deferred caret is **re-gated** when its flush fires — a membership removal that lands inside the window drops the pending caret instead of letting it out — and is generation-fenced, so a caret deferred by a viewer that has since left is never published. The reply is `{ ok: true }` whether the caret was published, deferred or absorbed.

#### Caller & gating

- The **writes and the join** are client-connection concerns: `presence.update`, `note.presence.subscribe` and `note.presence.update` resolve the principal from the connection's bound wire caller; an agent / daemon caller or an unbound request is refused with `-32003 Forbidden` (`data { code: "forbidden", detail }`, e.g. `"presence.update is only available to client connections"` / `"…: no caller is bound"`). **`presence.snapshot`** carries no such restriction — it is an ordinary Member+ read (`require_member`), so a bound agent or daemon caller passing the membership gate reads the roster like any other workspace read, and an unbound request fails that gate. **`note.presence.unsubscribe`** is connection-local subscription cleanup (the generic registry remove, `{ success: boolean }` — `false` for an unknown or foreign `subscriptionId`) and resolves no principal.
- All five names are callable by collaborator (non-administrator) connections; `presence:changed` and `note:presence` are workspace-scoped events deliverable to collaborators, so the membership gate narrows them like any other row. No profile field is exposed here that a member cannot already read from the workspace's member list.

### Effective host membership *(10.9)*

With the [§5.49](./shared-host-membership.md#effective-workspace-membership)
contract, presence and note-viewer membership use the owner + active host members
+ direct workspace guests, deduplicated by principal ID. `PresenceMember` and
`NoteViewer` add `hostRole: "owner" | "member" | "guest"`. Device connections still
aggregate into a single person. Removing a direct guest grant keeps the existing
lease/focus teardown; removing host membership removes its effective leases across
workspaces and invalidates delivery before later frames. Workspace guests cannot
see hidden workspaces or unrelated people through presence or subscriptions.

### Authorized person focus channel

`presence.focus.subscribe` / `presence.focus.unsubscribe` add a targeted §6.9
channel for following a known member to a workspace whose tab is closed locally.
They do not change the workspace-scoped `PresenceMember.focus` roster.

- `presence.focus.subscribe` — params `workspaceId` (req, source workspace),
  `principalId` (req, stable source member), `replaceGroup?` → `{ subscriptionId }`,
  followed by replacement snapshots below.
- `presence.focus.unsubscribe` — params `subscriptionId` (req), `workspaceId?`
  (source routing hint) → `{ success: boolean }`, connection-local cleanup.

Like `note.presence`, this pair is outside the dispatchable-name count of §5.

Each `subscription.push` has `kind: "snapshot"`, `seq` (0 initially, then strictly
increasing within that subscription), and this full replacement `snapshot`:

```jsonc
{ "workspaceId": "source", "principalId": "person", "target": null }
// or, only when both viewer and person can access the destination:
{ "workspaceId": "source", "principalId": "person",
  "target": { "workspaceId": "destination", "agentId": "agent-id" } }
```

A target is a bare workspace, an agent (`agentId`), or a note (`noteId`); agent
and note selectors are mutually exclusive. It contains no title or profile.
A consumer may fetch display information with ordinary authorized scoped reads
only after receiving a target, and must fence their results against its current
subscription and sequence. No destination identifier, title or route is included
when `target` is null, including in refusal errors.

Authorization uses the admitted wire principal and current effective membership,
including inherited host membership and direct guests. The viewer and person must
both be source members; unknown source, forbidden source, unknown person and
unrelated person all return the same `-32602`, `data.code: "not-found"`, message
`"not found: presence focus"`, with no subscription. Agent/daemon/unbound callers get
`-32003` Forbidden. Missing or empty required strings are `-32602` invalid params.
A successful well-shaped subscription and initial snapshot prove support. Older
daemons can return `-32601` to administrators or `-32003` from a collaborator
allowlist; either refusal leaves navigation inert, but Forbidden does not prove
lack of support.

The daemon collects current hello-connection focus for this person, then checks
source membership, viewer and person destination membership, workspace existence,
and agent/note ownership in one database snapshot. Invalid, deleted, inaccessible
or mismatched resource candidates are omitted. Empty/offline/hidden focus yields
`target: null`. A valid accessible source-workspace focus is preferred. Otherwise selection is
deterministic lexicographic order of workspace ID,
then kind (agent, note, bare workspace), then resource ID, deduplicating equivalent
views across connections. This does **not** claim which view was focused latest.

The channel attaches invalidation before its first read and recomputes on focus
moves, disconnects, membership changes and resource deletion, including changes
outside the source workspace. Raw internal invalidation payloads never travel on
this channel. A changed target replaces the previous snapshot; loss of source or
person authorization sends a final snapshot `{ workspaceId, principalId, target: null,
closed: true }` and ends forwarding. Normal snapshots omit `closed`. Read failure,
invalidation-bus closure and guarded forwarder panic also emit this terminal snapshot
before ending while the transport remains writable. Explicit unsubscribe, replacement
and disconnect abort the channel and are already known locally. Writer capacity is
reserved before reading current authorization; invalidations overtaking a pending read discard it.
Bus lag causes a fresh read rather than replaying potentially stale focus.

Unsubscribe, `replaceGroup` replacement and connection close dispose the channel.
Reconnect starts a fresh subscription; no snapshot survives a backend/principal
change. A terminal `closed: true` snapshot, connection loss, failed/malformed response,
initial-snapshot timeout or replacement clears the target and disables navigation.
A quiet valid channel needs no idle timeout or polling. Consumers reject old
subscription generations and older sequences, clear pending navigation on replacement/null/disconnect, and never merge snapshots.
For a click, use a fresh subscription with the same replacement group to recheck
the target. If asynchronous workspace/view loading is needed, perform the final
replacement after loading and compare the target before changing tabs; any newer
sequence or generation cancels the pending click. This is event-driven plus a
bounded action-time recheck, not polling or a per-workspace scan. The normal
scoped navigation methods retain their own authorization boundaries.

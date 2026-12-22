> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.2 `note.*` · §5.2.1 `note.lineAttribution.*` · §5.3 `comment.*` · §5.4 `task.*`.

### 5.2 `note.*`

All `note.*` methods require `workspaceId`. All except `list` and `create` additionally require `noteId` (`list` returns every note; `create` mints a new id). The spec note is addressed with the well-known id `"spec"`.

| Method | Params | Result |
| --- | --- | --- |
| note.list | workspaceId (req), projection?: "slim" \| "full" *(v8.1)*, limit?: int, nextToken?: string *(`boundedReads: 1`)* | { notes: NoteSummary[], nextToken } — one page (see [Bounded note and comment reads](#bounded-note-and-comment-reads)); details below the table. |
| note.get | noteId (req), maxContentBytes?: int *(`noteTruncatedRead: 1`)*, contentOffset?: int *(`boundedReads: 1`)* | { note: Note } — -32602 with `error.data.code: "not-found"` if not found. `maxContentBytes` opts in to a truncated read that adds `contentTruncated` / `contentBytes` (see "Truncated note reads" below); a cut row also carries `contentOffset` / `nextContentOffset`, and `contentOffset` reads on (see [Bounded note and comment reads](#bounded-note-and-comment-reads)). A task note with `dependsOn` edges carries the computed `metadata.task.unmetDependsOn` (within v6.8, monorepo#1979; presence-detected, omitted when empty; read/push shapes only — see the note.list row) |
| note.create | title (req), content?, tags?: string[], parentId?, idempotencyKey? | { note, convertedCount, createdTaskNoteIds, createdTasks, warnings } — within v6.14 ([intent-hq/intentd#1162](https://github.com/intent-hq/intentd/pull/1162), monorepo#2129) the result carries the `@@@task` auto-conversion outcome for the initial content, **additive** over the old `{ note }` shape (clients reading `.note` are unaffected): same shapes and warning contract as the four content-write ops (see "`@@@task` auto-conversion on note writes" below and the `task.convertBlocks` row, §5.4), with all four fields always present (`convertedCount: 0` plus empty arrays when the content converts nothing). `note` is the refetched post-conversion row, so its `rev`/`updatedAt` reflect the conversion write. An `idempotencyKey` replay returns the stored result without re-executing; a replayed key recorded before the conversion fields existed decodes the stored bare note as a zeroed conversion outcome. `-32602` when `content` is the line-numbered `note.read` display (see below) |
| note.update | noteId (req); content? or title?/tags?; expectedVersion?: int; baseContentBytes?: int *(`noteTruncatedRead: 1`)* | { note } — content present → full content replace; else metadata update. A content-arm `baseContentBytes` that does not match the base → `-32602` `content-base-mismatch`, no write (see "Truncated note reads" below). `expectedVersion` is a strict compare-and-set on **both** arms: a stale value → `-32005` Conflict with `error.data = { code: "conflict", current }` and no write (§9) — unlike `note.setContent`, the content arm never merges. `-32602` when `content` is the line-numbered `note.read` display (see "Numbered `note.read` display rejected on content writes" below) |
| note.add | noteId (req), content (req), heading?, position?: "end" \| "start" | { ok, ... } — `-32602` when `content` is the line-numbered `note.read` display (see below) |
| note.edit | noteId (req), old (req), new (req) | { ok, ... } — first exact-match replacement. `-32602` when `new` is the line-numbered `note.read` display (see below) |
| note.editLines | noteId (req), start (req,int), end (req,int), content (req) | { ok, ... } (1-based inclusive). `-32602` when `content` is the line-numbered `note.read` display (see below) |
| note.setContent | noteId (req), content (req), confirmReplacement?: boolean, expectedVersion?: int, baseContentBytes?: int *(`noteTruncatedRead: 1`)* | { ok, noteId, title, previousTitle?, updatedAt, oldContent?, newContent, convertedCount, createdTaskNoteIds, createdTasks, warnings, rev } (full replace). `rev` (additive) is the note's post-write `rev` — after any `@@@task` auto-conversion refetch — i.e. the value a follow-up conditional write sends as `expectedVersion`; `newContent` is the persisted (possibly merged) text. `expectedVersion` is the base the writer read: absent or equal to the current `rev` → `content` replaces the note as-is; **stale** → the write is **merged, not rejected** (see "Three-way merge on stale `expectedVersion`" below) — the writer's intent (`diff(base → content)`, base = the retained snapshot at that rev) is applied onto the current text, or degrades to last-writer-wins when no snapshot survives for that rev. The reduction guard (`> 50 %` shorter without `confirmReplacement`, `-32603`) is measured `base → content` when a base is recoverable and `current → content` otherwise. `-32005` (no write) in exactly two cases: an `expectedVersion` **above** the current `rev` — a rev this note never served — is rejected immediately, and a bounded read-merge-persist loop (5 attempts) whose every attempt misses its rev gate surfaces the last `Conflict`. `-32602` when `content` is the line-numbered `note.read` display (see below). A `baseContentBytes` that does not match the resolved base → `-32602` `content-base-mismatch`, no write (see "Truncated note reads" below) |
| note.updateMetadata | noteId (req), title?, tags?: string \| string[], expectedVersion?: int | { ok, noteId, title?, tags?, updatedAt?, skipped?, reason? } — metadata-only write (no version snapshot); emits `note:updated`. A title applies to the spec too (its id stays `"spec"`); older daemons never rename the spec: a title-only call returns `skipped`/`reason` with no write, and a call that also sends tags writes the tags and drops the title without `skipped`. A stale `expectedVersion` → `-32005` Conflict with `error.data = { code: "conflict", current }` and no write (§9) |
| note.move | noteId (req), parentId (req: string \| null), expectedVersion?: int | { ok, noteId, parentId, previousParentId, updatedAt, rev } — nests a non-spec note under `parentId` or moves it to top level (`parentId: null`). Metadata-only write under the note's write lane (no version snapshot, content untouched). Rejects (`-32602`) moving `"spec"`, missing/empty/non-string `parentId`, nonexistent target parent in the workspace, self-parenting, cycles (target is a descendant of `noteId`), and task `dependsOn` conflicts between the moved subtree and the new ancestor chain. A stale `expectedVersion` → `-32005` Conflict with `error.data = { code: "conflict", current }` and no write (§9). A no-op (`note.parentId === parentId` with matching rev) writes nothing and emits no event. On change, emits `note:updated`; if the moved note is a task note and the ready set changes, emits `task:ready-tasks-changed` with `triggeredBy: { noteId, reason: "note-moved" }` (§6.5) |
| note.delete | noteId (req), expectedVersion?: int | { ok, noteId, deleted } — a stale `expectedVersion` → `-32005` Conflict with `error.data = { code: "conflict", current }` and no delete (§9). Emits `note:deleted`. Deleting a **task note** additionally recomputes + emits `task:ready-tasks-changed` (§6.5) after the `note:deleted`, with the additive trigger `triggeredBy: { noteId, reason: "note-deleted" }` (monorepo#1981; generalized by intentd#1121, monorepo#2006), whenever the delete actually **moves** the ready set: deleting a task that was itself ready drops its id from `readyTaskIds`, deleting the last incomplete task child of a parent readies the parent (tree rule), and deleting a task note that other tasks `dependsOn` keeps the #1981 always-emit contract — the dangling edge counts as unmet, so deleting a previously-`complete` dep drops its dependents out of `readyTaskIds`. The pre-delete and post-delete ready sets are compared, so a delete that provably cannot move the set (e.g. a terminal task nobody depends on) emits no recompute. Deleting a **`complete`** dep also re-announces each dependent task note via `note:updated` (the computed `unmetDependsOn` projection moved, monorepo#1979) after the ready-set event — same ordering as the status-transition path (`task:*` first, dependent `note:updated` last) |
| note.listTasks | noteId (req), limit?: int, nextToken?: string *(`boundedReads: 1`)* | `{ tasks: [...], nextToken }` — one page of the checkbox/task rows + taskNoteId (see [Bounded note and comment reads](#bounded-note-and-comment-reads)). Rows with a linked task note also carry the linked task's `dependsOn?` / `conflictsWith?` / computed `unmetDependsOn?` (v6.8; presence-detected, omitted when empty — see §5.4 task.setRelations). A row's `status` word (`done` / `in-progress` / `todo`) is read from the line's checkbox marker; on a row with a `taskNoteId` that marker is the daemon-materialized projection of the task note's status (§5.4 "Linked checkboxes are projections of the task note") |
| note.readAsset | asset (req) — asset id or workspace-asset:// URL, maxBytes? *(15.4)* | { assetId, mimeType, data, sizeKb, originalName? } (persisted `mimeType` and optional `originalName` are read from `<assetId>.meta.json` when present, falling back to extension lookup; supports both media and general binary/document assets published via `ws.file.publish`). Without `maxBytes` the whole asset, as before; with `maxBytes` the result adds `truncated` and `totalBytes`, and an asset that does not fit is sent with `data: ""` ([Bounded object reads](./files-terminal-browser.md#bounded-object-reads-154)) |
| note.readAssetChunk *(15.4)* | asset (req), offset (req), length (req; positive, ≤ 16 MiB decoded) | { assetId, mimeType, originalName?, content (base64), bytesRead, size } — one offset window of the asset's raw bytes with the `note.readAsset` resolution and the `file.readChunk` window rules; sent over a transfer connection |
| note.saveAsset | data (req, base64 — a `data:<mime>;base64,` URL prefix is accepted and stripped), mimeType (req), originalName? | { assetId, path, url } — **additive asset write** (no `noteId`; ports the legacy `assets:save` IPC behind note image paste/upload). Writes the decoded bytes under the workspace assets root plus an `<assetId>.meta.json` sidecar (`{ id, originalName, mimeType, size, createdAt }`); `assetId` is `<timestamp36>-<hash8><ext>` with `<ext>` derived from `mimeType` (default `.png`), `url` is `workspace-asset://<workspaceId>/<assetId>` and round-trips through `note.readAsset`. `-32602` on missing params; `-32603` on invalid base64 or when asset storage is not configured |
| note.listVersions | noteId (req) | bare array of `{ type:"snapshot", v, date, author:{id,name,type}, title, contentLength }` ascending by `v` |
| note.getVersion | noteId (req), v (req,int) | `{ type:"snapshot", v, date, author, title, content }` — -32602 if the version does not exist |
| note.restoreVersion | noteId (req), v (req,int) | { ok, noteId, restoredFrom, v, note } — resets title+content to version `v`, bumps `rev`, appends a new version capturing the restored state. The restored text runs through the same comment-anchor pass as every content write: a comment whose anchor the restored text lacks (e.g. one anchored after `v`) is flagged `isOrphaned`, partial anchors are recovered where possible, and markers of a deleted or already-orphaned comment are scrubbed — orphaning is one-way, so a later restore does not revive the comment |

**`note.list` details.**

**Projection (`projection`, additive within v8.1 — [intent-hq/intentd#1508](https://github.com/intent-hq/intentd/pull/1508), monorepo#3573):** absent / `null` / `"full"` keep the full rows byte-identical to before — **full stays the default**, unlike the v8.0 conversation surfaces, because existing consumers (the iOS client) still read `content` off list rows; `"slim"` serves bounded listing rows with `content` omitted, replaced by `contentPreview` (the first 500 chars, char-boundary safe by construction) plus `contentLength` (total chars — Unicode scalar values, the same unit as the note.listVersions summaries' `contentLength` for the NUL-free content the daemon writes — note.listVersions uses SQL `LENGTH`, which stops at the first U+0000), every other Note field serializing exactly as the full row does — full responses scale with total workspace note content, so note-heavy workspaces tripped the transport's 1 MiB outbound frame warning; any other value is `-32602` (`projection must be "slim" or "full"`), never coerced.
Serve-time only — stored rows are untouched.
Older-daemon interop: pre-8.1 daemons read only `workspaceId` off `note.list` params and ignore unknown members, so sending `projection: "slim"` to a pre-8.1 daemon is silently ignored and serves full rows (never an error) — clients that need slim rows must gate on `protocolVersion` ≥ 8.1 (or detect `contentPreview` presence on the rows they get back).
The note subscription channel gained the same projection in v8.2 — see the `note.subscribe` row in §6.9. -32602 with `error.data.code: "not-found"` when the workspace does not exist (deleted, or never created; monorepo#3404 — previously a best-effort empty list).
Task-note rows with `dependsOn` edges carry the computed `metadata.task.unmetDependsOn` (within v6.8, monorepo#1979; presence-detected, omitted when empty — see §5.4 task.setRelations).
The field is guaranteed only on read/push shapes (`note.get`/`note.list` and the subscription snapshots/deltas they serve); notes embedded in mutation *responses* (e.g. `task.updateNoteStatus`'s `note`, `note.update`'s `note`) may omit it — clients should not patch caches from mutation responses expecting the projection

```json
// → request
{ "jsonrpc":"2.0","id":7,"method":"note.add",
  "params":{ "workspaceId":"ws-abc","noteId":"spec","content":"## Phase 2\nDraft","position":"end" } }
// ← response
{ "jsonrpc":"2.0","id":7,"result":{ "ok": true, "noteId":"spec" } }
```

**Version history (deliberate divergence from the FE).** The FE's file-based store
appended mixed snapshot/diff entries to a `.versions/<noteId>.jsonl` sidecar
(`SNAPSHOT_INTERVAL = 10` diffs between full snapshots). The daemon stores **every
version as a full snapshot** in the `note_version` table instead — content sizes are
note-scale, SQLite holds blobs natively, and full snapshots make `getVersion`/
`restoreVersion` O(1) with no diff-chain replay. The FE cap is kept: on append the
store prunes to the newest **50** versions per note (`MAX_NOTE_VERSIONS`). Versions are
captured on every content mutation (`note.create`, `note.update` with `content`,
`note.add`, `note.edit`, `note.editLines`, `note.setContent`, `note.restoreVersion`);
metadata-only updates do not create versions. Wire `note.*` writes carry no
agent caller context and stamp the user author
(`{ id:"user", name:"User", type:"user" }`); agent-originated MCP note writes
stamp the acting agent (`{ id:<agentId>, name:<agentName>, type:"agent" }`);
daemon-internal writes (workspace-seed spec note, linked-checkbox
materialization) stamp the system author
(`{ id:"system", name:"intentd", type:"system" }`).

**Three-way merge on stale `expectedVersion` (§5.2 / A5).** `note.setContent`
is **not** last-write-wins and does **not** reject a stale base: the writer
sends the `rev` it read as `expectedVersion`, and when that is **below** the
stored `rev` the daemon recovers the writer's **base** — the retained
`note_version` snapshot for that rev (newest snapshot with `rev <= expectedVersion`,
see "Version history" above) — and applies the writer's intent
`diff(base → content)` onto the **current** stored text with a pure three-way
character merge (Myers hunks per Unicode scalar value, so a merge never splits a
code point). Non-overlapping hunks from either side apply; identical edits apply
once; hunks from both sides that overlap the same base span form one conflicting
cluster rendered as the *current* variant immediately followed by the *incoming*
variant (`WaWb`) — nothing is dropped and no markers are inserted. The one
exception is a conflicting span inside a checkbox marker: it collapses to the
*current* stored side's marker (never a doubled marker such as `[/x]`), so the
line stays parseable. The merge write itself does not re-materialize a
task-linked line — the current marker is materialization's last projection of
the linked task's status, and the next task write (`task.updateStatus`,
`task.update`, `task.updateNoteStatus`, `task.markAsTask`, `task.assignAgent`)
re-projects it. When no
snapshot survives for the stale rev (pruned past the 50-version cap or predating
the note's version history) the write degrades to honest last-writer-wins:
`content` lands verbatim. An absent `expectedVersion`, or one equal to the current
`rev`, skips the merge and replaces the note as-is. An `expectedVersion` **above**
the current `rev` is a rev this note never served, so it is the plain
optimistic-concurrency mismatch: `-32005` carrying the current entity,
immediately and without a write (it is never treated as a stale base that
resolves to the newest snapshot). The merged text is what the
daemon cleans and persists through the normal mutation flow (comment re-anchor,
version snapshot, line-attribution recompute, `@@@task` auto-conversion, one
`note:updated`). Read → merge → persist is atomic per attempt: the persist is
gated on the `rev` that was read, and a concurrent versioned write that lands in
between makes the daemon re-fetch, re-merge against the new current and retry
(bounded, 5 attempts) — `-32005` surfaces only when every attempt misses its gate,
again without a write. In summary: future revision rejects, stale recoverable
revision merges, missing base falls back to last-writer-wins, five gate misses
return `-32005`. The reduction guard is
measured against the writer's base when one is recoverable (so a small edit on a
note that another writer has since grown is not misread as a wipe) and against
the current text otherwise. The content arm of `note.update` does not merge: it is a
plain versioned write that keeps the `-32005` guard on a stale `expectedVersion`.
The surgical mutations run through the same gated loop rather than writing straight
to storage: `note.add`, `note.edit`, `note.editLines`, `task.updateStatus` and
`task.update` on an **unlinked** line apply their transform to the row they read and
persist it via the read-merge-persist loop above with that read's `rev` as the base
(a write that lands in between is merged into on the next attempt, never
overwritten); `task.convertBlocks`, `comment.add` and `task.update` on a **linked**
line (the redirect path, §5.4) persist gated on the `rev` they read and, on a miss,
re-derive from the fresh content (re-convert only blocks still present / re-anchor
the comment / re-resolve the link, the guarded target status and the projected
marker from the fresh parent) instead of merging generated ids or markers — a stale
marker projection is never textually merged onto the current line. All share the
5-attempt bound. `note.restoreVersion` is a deliberate unconditional replacement and
takes no `expectedVersion`.

**Per-note write serialization** (behavior only, no shape change —
[intent-hq/intentd#2649](https://github.com/intent-hq/intentd/pull/2649),
[intent-hq/intentd#2673](https://github.com/intent-hq/intentd/pull/2673),
[intent-hq/intentd#2683](https://github.com/intent-hq/intentd/pull/2683),
[intent-hq/intent#7184](https://github.com/intent-hq/intent/issues/7184)). Within one
daemon, every writer that moves a note's `rev` takes turns per note: the content
writers — `note.add`, `note.edit`, `note.editLines`, `note.setContent`, both arms of
`note.update`, `note.restoreVersion`, `task.updateStatus` and `task.update` (the
direct parent write), `task.convertBlocks`, `comment.add` and the `primitive.*`
appends — linked-checkbox materialization (§5.4), and the metadata writers —
`note.updateMetadata`, `note.move`, `task.updateNoteStatus` (including linked-line redirects),
`task.markAsTask`, `task.setRelations`, `task.assignAgent` and
`task.removeAgentFromAllTasks`, plus the daemon-internal task-status and
agent-cleanup paths that share their implementation: each holds
the note's write lane from the read its transform derives from until its gated persist
lands, then releases it before any follow-up write (auto-conversion, a linked-line
redirect, whose materialization takes the lane itself). Parallel calls on one note —
including parallel status changes of tasks linked from it — therefore apply one after
another against the latest text instead of competing for their bounded attempts, and a
surgical transform always runs on the current content: a `note.edit` whose `old` text
an earlier queued writer replaced fails with "Text not found" rather than being merged.
A task status write that lands while a `task.update` holds the parent's lane has its
line rewrite queued behind that write, so the parent is never rewritten under it.
Writes to different notes never wait on each other. Within one daemon, no laned writer
moves the `rev` inside another's read→persist window, so a whole-row replacement
(`note.restoreVersion`, or `note.update` content without `expectedVersion`) does not
revert a status, title, tag or assignment written concurrently, and a burst of metadata
writes does not use up a laned writer's bounded attempts. The gated loop and its
`-32005` cases described above are unchanged; they remain the bound for any write that
reaches the store from outside this daemon's lane. On an orchestrator whose tenant is
served by more than one process, a write that sends no `expectedVersion` and loses to
another process's write re-reads the note and re-derives its change (at most 8
attempts) instead of returning `-32005`: the metadata writers above,
`note.restoreVersion` and `note.update` content without `expectedVersion`
([intentd#4050](https://github.com/intent-hq/intentd/pull/4050),
[intentd#4056](https://github.com/intent-hq/intentd/pull/4056)). A write that sends
`expectedVersion` still returns `-32005` on a stale version.

**Numbered `note.read` display rejected on content writes** (behavior only, no
shape change — [intent-hq/intentd#1688](https://github.com/intent-hq/intentd/pull/1688),
monorepo#4208). The agent-facing `ws.note.read` binding returns two content fields:
`content`, a **display rendering** with every line prefixed by a 4-wide right-aligned
line number (`   1 | text`) so agents can cite lines for `editLines`, and `rawContent`,
the actual Markdown. Writing `content` back verbatim used to persist the prefixes as
literal text (headings, checkboxes and `@@@task` fences all stop parsing), so every
content-accepting write now rejects that shape with **`-32602` InvalidParams** and the
message:

```
Content looks like the line-numbered display returned by note.read (lines prefixed
with `   N | `). Writing it back would corrupt the note's Markdown, so it was rejected
and the note is unchanged. Use the `rawContent` field from note.read (or remove the
`   N | ` prefixes) and retry; wrap intentionally numbered text in a code fence.
```

Guarded params: `note.create` `content`, the content arm of `note.update`,
`note.add` `content`, `note.edit` `new`, `note.editLines` `content`,
`note.setContent` `content`, and — the one non-`note.*` method that materializes
caller-supplied note content — `task.createPrerequisite` `content`
([intent-hq/intentd#1698](https://github.com/intent-hq/intentd/pull/1698),
monorepo#4299; a rejected call creates no child task note). The other `task.*`
methods take no note content: `task.convertBlocks` reads `@@@task` blocks already
persisted through a guarded write, and `task.markAsTask` / `task.update` params are
task metadata or a single checkbox line. The check runs in the service layer before the note is
fetched and before any merge, so a rejected write touches neither the store nor
the merge state (the note is unchanged, no version is appended, no event is
emitted) and applies on every transport, including the FE editor's `note.setContent`
save path. The detector anchors on the **leading run**: the content must open with at
least two consecutive lines of the exact binding shape — a number column that is
exactly 4 wide (leading spaces + digits, unpadded once the number outgrows 4 digits)
followed by `" | "` (or a bare `" |"` for a blank line), with consecutive numbers. Whatever
follows is irrelevant, so `read.content + "\n- [ ] new item"` is still caught; a task
note's read that is only the `--- Task Metadata ---` trailer (empty body) also
counts. A single `N | text` line, ordered lists (`1. first`), GFM table rows
(`1 | Alice`, `| 1 | a |`), 4-space-indented code blocks (`    1 | listing`), `N|x`
without spaces, prose before a numbered run, and numbered listings inside a code fence
do not match. Rejecting (rather than silently stripping prefixes) is deliberate: a
false positive can never destroy legitimate content, and the message names the fix.
Clients that do read-modify-write must use `rawContent` (or `note.get`'s `note.content`,
which is never numbered); intentionally numbered text belongs in a code fence.

**`@@@task` auto-conversion on note writes.** Every content-mutating note write
(`note.add`, `note.edit`, `note.editLines`, `note.setContent`, the content arm of
`note.update`, and `note.create` on its initial content) auto-converts `@@@task` blocks
in the resulting content into linked task notes, and the write's result carries the
conversion outcome: `convertedCount`, `createdTaskNoteIds`, plus (v6.11, intentd#1133)
`createdTasks` — `[{ key?, title, noteId }]` in block order, parallel to
`createdTaskNoteIds` — and `warnings`, both always present (empty arrays when nothing
applies). `note.create` has always converted, but its result carries the outcome only
since v6.14 (intentd#1162, monorepo#2129) — earlier daemons converted and returned only
`{ note }`, silently discarding the warnings. The fence line accepts the optional
`key=` / `dependsOn=` / `conflictsWith=` / `effort=` header attributes with
convert-with-warnings semantics — grammar, resolution order, and warning contract are
documented on the `task.convertBlocks` row (§5.4).

### Cloud tenants *(prepared)*

A [cloud tenant](../cloud-accounts.md#7-tenant-connections-prepared) stores
note assets, workspace status images and published files in object storage
(see [Tenant object storage](../../ARCHITECTURE.md#tenant-object-storage-cloud-tenants)),
not under a server assets folder:

- `note.saveAsset` returns the same `assetId` and `url`; `path` is the
  `workspace-asset://<workspaceId>/<assetId>` URL, not a server file path.
- The `mimeType`, `originalName`, size and creation time are kept in the tenant
  database instead of an `<assetId>.meta.json` sidecar. `note.readAsset` and
  `note.readAssetChunk` answer as before, from the stored bytes, on any server
  that holds the tenant.
- Errors: `storage-unavailable` (retryable), `storage-quota`, `storage-busy`
  (retryable) ([§9](../09-error-codes.md#tenant-object-storage-errors-prepared));
  a server without object storage configured refuses asset writes with
  `cloud-managed`.

Self-hosted tenants and the desktop are unchanged.

### Truncated note reads (additive contract)

Motivated by [intent-hq/intent#7515](https://github.com/intent-hq/intent/issues/7515).
A client that cannot afford to load very large notes may ask for a bounded prefix
of the content and show it read-only.
Agents, MCP bindings and every client that omits the new params keep full read and
write access, unchanged.

**Capability.** `server.capabilities.noteTruncatedRead` equal to the exact integer
`1` on the `client.hello` result gates the whole contract: the `maxContentBytes`
read param, its response markers and the `baseContentBytes` write guard.
A daemon without it may ignore both params, serving full content and accepting
whole-content writes unguarded, so a client must not rely on either without the gate.
No method, event or error number is added; the method catalog is unchanged.

**Request.** `note.get` and `note.subscribe` accept an optional
`maxContentBytes`: a positive integer counted in UTF-8 bytes of `content`.
Absent or `null` keeps responses byte-identical to a daemon without this contract.
`0`, a negative or fractional number, or a non-number is `-32602`
(`maxContentBytes must be a positive integer`), with no read or subscription.
`note.list` does not take it; use its `projection: "slim"` instead.

**Cut rule.** Let `S` be the stored `content` as UTF-8 bytes and `L` the limit.

- If `S` is at most `L` bytes, `content` is `S` and the note carries no new fields,
  so the row is byte-identical to the unbounded read.
- Otherwise `content` is the longest prefix of `S` that is at most `L` bytes and
  ends immediately after a line feed (`\n`, byte `0x0A`).
  The line feed is kept, so a `\r\n` pair is never split.
- If no line feed falls within the first `L` bytes, `content` is the longest prefix
  of `S` that is at most `L` bytes and ends on a UTF-8 character boundary.
  It may be empty when the first character is longer than `L` (this base cut rule
  applies to `note.subscribe`; see `note.get` under `boundedReads: 1` below for its
  at-least-one-character progress rule).
  If that boundary falls between a `\r` and the `\n` that follows it, the cut steps
  back one byte, so a `\r\n` pair is never split here either.
- A truncated note adds `contentTruncated: true` and `contentBytes`, the full UTF-8
  size of the stored content.
  Both are omitted when the content is not truncated; `contentTruncated: false`
  is never sent.

Every other `Note` field, including `rev`, is served as in the unbounded read.
`title` and metadata are never truncated.
The vectors in
[`fixtures/notes/truncated-read.json`](../fixtures/notes/truncated-read.json)
freeze this rule, including multibyte, CRLF and no-line-feed cases.

**Not covered.** The bound applies only to `note.get` and `note.subscribe`.
These paths still carry the full `content` of a large note:

- `task.subscribe` rows, which are full `Note` entities.
- `note.list` with the default `full` projection.
- The `oldContent` / `newContent` echo in the `note.setContent` result.

A client that needs bounded loads must list notes with `note.list`
`projection: "slim"` and must not rely on these paths for large notes.

**Subscriptions.** `note.subscribe` validates `maxContentBytes` before the ack and
fixes it for the subscription's lifetime.
It applies the cut rule to every row of the seq-0 snapshot and to every
`added` and `updated` delta row, so a live update to a large note arrives truncated
with the same markers.
A row whose content shrinks under the limit arrives full, without the markers.
With `projection: "slim"` rows carry no `content`, so the param has no effect
beyond validation.

**Write guard (`baseContentBytes`).** A truncated read is never a valid base for a
whole-content write.
`note.setContent` and the content arm of `note.update` accept an optional
`baseContentBytes`: a non-negative integer, the UTF-8 size of the content the
writer started from.
It is computed from the writer's own base text; a writer must never copy a
response's `contentBytes` into it.
A client that reads with `maxContentBytes` must send it on every whole-content write.
For a full read it equals the size of the base the daemon resolves (below) as long as
that base is the text the writer read, so the write proceeds as before.
For a truncated read it is the size of the prefix, which is always smaller than the
stored size, so the write is refused and the content after the cut survives.
`baseContentBytes` is ignored on the metadata arm of `note.update` (no `content`).

The daemon compares `baseContentBytes` with the UTF-8 size of the base it resolves:

- `note.update` content arm: the current stored content, after the strict
  `expectedVersion` check (a stale value is still `-32005` first).
- `note.setContent` with `expectedVersion` absent or equal to the current `rev`:
  the current stored content.
  Without `expectedVersion`, a guarded write is therefore refused when a concurrent
  writer changed the note after the read; this is intended, because the
  daemon cannot tell that text from the writer's base.
  Guarded writers should send `expectedVersion`, so a concurrent change goes through
  the merge-base path below instead of being refused.
- `note.setContent` with a stale `expectedVersion`: the retained snapshot the
  three-way merge would use as its base.
  When no snapshot survives for that rev the base is unknown, and a write that
  carries `baseContentBytes` is refused instead of degrading to last-writer-wins.

A mismatch, or an unknown base, is `-32602` with
`error.data = { code: "content-base-mismatch", baseContentBytes, resolvedBaseBytes }`,
where `resolvedBaseBytes` is the size of the resolved base, or `null` when unknown.
It can be a merge snapshot's size rather than the stored note's, so a client must
never copy it into `baseContentBytes`; re-read the note instead.
The message is `Content base does not match the stored note; re-read the full note
and retry.`
The check runs on every persist attempt, against the base that attempt resolves,
and before any merge.
A refused write changes nothing: no row update, no version, no event, no
`@@@task` conversion.
Invalid values (negative, fractional or non-number) are `-32602`
(`baseContentBytes must be a non-negative integer`).

Precedence on a whole-content write, first failure wins:

1. Parameter validation, `-32602` invalid params: missing or malformed params,
   an invalid `baseContentBytes`, and the line-numbered `note.read` display rejection.
2. The `expectedVersion` check, `-32005` Conflict: a stale value on `note.update`,
   or a value above the current `rev` on `note.setContent`.
3. The base check, `-32602` `content-base-mismatch`.
Writes without `baseContentBytes` are unguarded, exactly as today.
Surgical writes (`note.add`, `note.edit`, `note.editLines`) and `task.*` writes
transform the stored content and take no base size.

#### Bounded note and comment reads

*(Behaviour change; `server.capabilities.boundedReads: 1`.)* Every read below fits the
500 KiB read payload budget **by default**, for every caller: its rows serialize to at
most 480,000 bytes, and a page stops early (keeping at least one row) rather than exceed
it. A daemon with this behaviour advertises the exact integer `server.capabilities.boundedReads: 1`
on `client.hello` and in `system.capabilities`; a client that sees it must drain
`nextToken` (and page the rest of a paged subscription snapshot) to read a whole list.
Against a daemon without it, the same requests answer whole lists, because older
daemons ignore `limit` / `nextToken`. A client built before this change sees only the
first page of each list.

**Paged lists.** Every list read below is paged and answers `nextToken`: an opaque
string to pass back for the next page, or `null` on the last page.

| Method | Order | `limit` default / maximum | Result |
| --- | --- | --- | --- |
| note.list | `createdAt`, then `id` | 200 / 500 notes | `{ notes, nextToken }` |
| comment.list | latest activity first, then `threadId` | 100 / 500 threads | `{ threads, totalThreads, totalComments, nextToken }` |
| note.listTasks | line order | 1,000 / 2,000 rows | `{ tasks, nextToken }` (was a bare array) |
| task.list *(paged only with `limit` or `nextToken`)* | `createdAt`, then `id` | 200 / 1,000 tasks | `{ tasks, stats, nextToken }` |

- `limit` above the maximum is clamped to it. `limit` that is not a positive integer
  is `-32602` (`limit must be a positive integer`); `nextToken` that is not a non-empty
  string is `-32602` (`nextToken must be a non-empty string`).
- A token is bound to its method and resource: a malformed token, or one from another
  workspace, note or method, is `-32602` (`invalid nextToken`). Pass the same filters
  and `projection` on every page.
- Paging is a keyset walk over the current rows, not a snapshot: a row created or
  moved behind the cursor between pages is not served on a later page. Use the
  subscription deltas (or a fresh first page) to stay complete.
- `task.list` keeps its whole-list reply `{ tasks, stats }` when neither `limit` nor
  `nextToken` is sent. With either, it answers one page plus `nextToken`; each paged row
  also carries `workspaceId`, `stats` is the same workspace-wide rollup on every page,
  and `status` filters each page. The
  `task.subscribe` seq-0 snapshot's `nextToken` continues through it.
- `comment.list` sorts by `lastActivity`, which a reply changes, so its walk runs in
  rounds and never skips a thread replied to mid-walk. A round serves the threads whose
  activity is no newer than the newest activity when the round began; threads that gain
  activity during it are served by a follow-up round before the walk ends. A thread can
  therefore appear more than once in one walk: keep the row from the later page.
- `totalThreads` / `totalComments` count every thread the `comment.list` filters keep,
  not just the page.
- **Oversized rows.** A `note.list` full row that alone overflows the budget is served
  with its `content` cut under the [Truncated note reads](#truncated-note-reads-additive-contract) rule
  (`contentTruncated`, `contentBytes`). A `comment.list` thread whose `comments` alone
  overflow keeps the oldest comments that fit and adds `commentsTruncated: true`; read
  the rest with `comment.getThread`. A `note.listTasks` row whose `text` alone overflows
  is served with a prefix of its `text` (cut on a character boundary) and
  `textTruncated: true`, and its `nextToken` resumes inside that text: the next page
  starts with the same row (same `lineNumber`) carrying the rest of `text` from UTF-8
  byte `textOffset`. Concatenate the `text` of consecutive rows that share a
  `lineNumber` to rebuild the full text; nothing is skipped.
  A paged `task.list` row whose `title` alone overflows is served with a prefix of
  its `title` (cut on a character boundary); `note.get` has the full title. A
  `task.subscribe` snapshot row that alone overflows is cut like a `note.list` full
  row.
- **Full `content` of a cut list row.** A cut `note.list` / `note.subscribe` row is
  completed through `note.get`: request `contentOffset` = the UTF-8 byte length of the
  served `content` and follow `nextContentOffset` (below).

**`note.get`.** A note whose row would overflow the budget (with or without
`maxContentBytes`) is served cut to fit, with the same `contentTruncated` /
`contentBytes` markers. A note that fits answers as before. Nothing is lost: a cut row
also carries `contentOffset` (the UTF-8 byte offset in the note content where `content`
starts, `0` for the first read) and `nextContentOffset` (where the next read starts,
always on a character boundary, or `null` once `content` reaches the end). Pass
`nextContentOffset` back as `contentOffset` to read on; every row read with a
`contentOffset` is marked `contentTruncated` and carries `contentBytes`. Concatenating
the `content` of the reads, in order, rebuilds the note byte for byte; compare `rev`
across the reads and restart if the note changed. `maxContentBytes` still caps each
read, except that `note.get` always serves at least one character from non-empty
remaining content so `nextContentOffset` strictly advances (when the first character
at offset `0` exceeds `maxContentBytes` and is the entire note, it is returned whole
without `contentTruncated`/`contentBytes`). `contentOffset` that is not a positive integer is `-32602`
(`contentOffset must be a positive integer`); one that is not a character boundary
strictly inside the content is `-32602`
(`contentOffset (<n>) is not a character boundary inside the note content (<len> bytes)`).

**Write guard for cut notes.** Because a default read of a large note now serves a
prefix, a whole-content write to such a note — `note.setContent`, or `note.update` with
`content` — must send `baseContentBytes` (see "Write guard" in Truncated note reads).
Without it the write is refused with no change: `-32602`, `error.data = { code:
"content-base-required", contentBytes }` (the stored UTF-8 size). The guard applies
when the note's default read would be cut (its serialized row is within 16 bytes of the
480,000-byte budget or over it). Writes to smaller notes, metadata-only `note.update`
calls, and the partial writes (`note.add`, `note.edit`, `note.editLines`) are unchanged.
This keeps a client that only ever saw the cut prefix from replacing the full text.

**Subscriptions.** `note.subscribe` and `comment.subscribe` page their seq-0 snapshot by
default and accept `limit` (same defaults and maximums as `note.list` /
`comment.list`); `task.subscribe` pages its snapshot by default (200 task notes) and
continues through the paged `task.list`; see
[§6.9 paged snapshots](../06-events.md#69-snapshotdelta-subscription-channels-new-in-intentd).

### 5.2.1 `note.lineAttribution.*`

Per-line attribution over the daemon's full-snapshot version history (§5.2). Ports the FE
`LineAttributionService` that backed the tiptap `LineAttributionGutter`, so a client can
render "who last touched each line" without re-implementing the diff.

| Method | Params | Result |
| --- | --- | --- |
| note.lineAttribution.load | noteId (req), startLine?: int, maxLines?: int *(`boundedReads: 1`)* | `LineAttributionData \| null` — see payload below; `null` when the daemon has not computed attributions yet. Bounded: see "Bounded loads" below |
| note.lineAttribution.computeNow | noteId (req) | `{ ok: true }` — force an immediate recompute + persist + `line-attribution:updated` emit (bypasses the debounce) |

**Payload shape (`LineAttributionData`).** Identical to the FE JSON the
`line-attribution:load` IPC handler served, so `LineAttributionGutter.svelte` decodes it
unchanged:

```json
{
  "noteId": "…",
  "workspaceId": "…",
  "computedAt": "2026-07-05T12:34:56.000Z",
  "attributions": {
    "1": { "timestamp": 1720193696000,
            "author": { "id": "system", "name": "intentd", "type": "system" } },
    "2": { "timestamp": 1720193710000,
            "author": { "id": "agent-…", "name": "Assistant", "type": "agent" } }
  }
}
```

Keys of `attributions` are stringified 1-based line numbers (only lines the algorithm
attributed to a stored version are present). `timestamp` is milliseconds since the Unix
epoch. `author.type` is `user` / `agent` / `system`; `turnNumber` is emitted when
available (currently omitted because note versions do not record per-turn numbers).

**Bounded loads** *(behaviour change; `boundedReads: 1`)*. Every load fits the 500 KiB
read payload budget. It carries the attributed lines from `startLine` (default 1), in line
order, at most `maxLines` of them (default: as many as fit), with the serialized
`attributions` map at most 480,000 bytes. When every attributed line fits, the reply is
unchanged. Otherwise it adds `truncated: true` and `nextStartLine` (the next attributed
line to pass as `startLine`, or `null` when the page reached the end). `startLine` /
`maxLines` that are not positive integers are `-32602` (`<name> must be a positive
integer`).

**Recompute lifecycle.** Every content-changing `note.*` mutation schedules a debounced
recompute (5 s, mirroring `LineAttributionService.DEBOUNCE_MS`). A fresh mutation cancels
any pending timer so a burst of writes coalesces into one persist + one
`line-attribution:updated` emit (§6.5). The emit is **transient / broadcast-only**
(published through the same transient path as `chat:stream:delta`, §7): it is never
written to the event table, so it does not appear in `event.query` or the other §5.10
historical reads (migration `0052_delete_line_attribution_events.sql` deletes legacy rows
on existing installs). The durable state remains the `note_line_attribution` row —
one row per note (SQLite migration `0028_note_line_attribution.sql`), upserted on
each recompute so the read path is O(1) and survives restart. `note.delete` cascades.

### 5.3 `comment.*`

| Method | Params | Result |
| --- | --- | --- |
| comment.add | noteId (req), searchContext (req), commentTarget (req), comment (req), type?, author?, authorType? ("user" \| "agent", default "agent"), idempotencyKey?, commentId? (UUID) | { success, message, commentId, anchored, noteRev, location: { line, anchoredText } } (anchors by text search). A replay with the same `(workspaceId, idempotencyKey)` returns the stored result without re-executing (no duplicate comment, no second `comment:added` / `note:updated`); empty/whitespace-only keys are treated as absent. When `commentId` is supplied, the daemon uses it as the canonical id — comment row, `threadId`, anchor `startId`/`endId`, and the embedded `<!--anchor:{id}:start/end-->` markers — instead of minting a fresh UUID, so a client that already inserted optimistic editor anchors under that id converges with the daemon's note rewrite. A non-canonical-UUID value (only the hyphenated 8-4-4-4-12 form is accepted; e.g. the 32-hex simple form is rejected) or a collision with an existing comment id is rejected with `-32602` InvalidParams (after the idempotency replay check, which still returns the cached result first). Omitting it keeps the mint-a-UUID behavior. |
| comment.list | noteId (req), since?, authorType?, status?, includeComments?, limit?: int, nextToken?: string *(`boundedReads: 1`)* | `{ threads: CommentThreadSummary[], totalThreads, totalComments, nextToken }` — one page (see [Bounded note and comment reads](#bounded-note-and-comment-reads)); `comments: CommentWire[]` on each summary only when `includeComments: true`; `totalThreads` / `totalComments` count every thread the filters keep |
| comment.getThread | noteId (req), threadId? or commentId? | `{ threadId, noteId, rootComment: CommentWire, replies: CommentWire[], totalComments, status }` |
| comment.respond | noteId (req), comment (req), threadId? or commentId?, type?, author?, authorType? ("user" \| "agent", default "agent"), suggestionOriginal?, suggestionProposed? | `{ success, message, comment: CommentWire, thread: { threadId, totalComments } }` — the reply carries **no** `anchor`/`anchorText` (see "Reply anchoring" below) |
| comment.delete | noteId (req), commentId (req) | { ok, ... } |

#### Qualified human comment attribution *(10.9, additive; docs lead implementation)*

The existing `author: string` is a presentation label, with the unchanged
[§5.48 caller attribution rules](./multiplayer.md#attribution--who-wrote-a-human-message):
bound humans use login, else display name, else principal ID, with
`authorType: "user"`; the unlinked primary's compatibility pass-through and
agent/daemon supplied labels and types remain intact. Do not encode a provider
or instance into that label or use it as an identity key.

Existing `Comment` entities and `CommentWire` projections add these **output-only**
fields, omitted rather than `null` when unavailable:

```ts
// Attribution fields only; all existing comment fields retain their shapes.
// Identity is the canonical safe triple from §5.48 / §5.49.
type CommentAttribution = {
  author: string;
  authorType: "user" | "agent";
  authorPrincipalId?: string;
  authorIdentity?: Identity; // { provider: "github" | "gitlab", host, externalUserId }
};
// On the existing CommentThreadSummary, alongside its other fields:
type LatestCommentAttribution = {
  latestCommentAuthor: string;
  latestCommentAuthorType: "user" | "agent";
  latestCommentAuthorPrincipalId?: string;
  latestCommentAuthorIdentity?: Identity;
};
```

`authorPrincipalId` is the admitted human's stable ID **on this daemon host**.
`authorIdentity` is the creation-time snapshot of that principal's linked
`Identity`: provider, canonical bare instance `host[:port]`, and stable
`externalUserId` as a string. It contains no token, credential reference, login
or display name. Equal handles or numeric IDs on GitHub and GitLab, or on two
GitLab instances, do not identify the same person. Compare the complete triple
and retain the host-scoped principal ID; neither is authority, an account-linking
rule, nor a source of execution credentials.

**Creation and spoofing.** On both `comment.add` and `comment.respond`, first apply
the existing caller-based label/type rules. If the admitted caller is a bound
human and the resulting `authorType` is `"user"`, persist its actual principal ID
and, only when linked, its canonical identity snapshot with the new comment.
An unlinked human (including the owner without a forge) gets the principal ID
without a fabricated identity. The legacy unlinked-primary pass-through that
produces a non-user comment retains its label/type and omits both new fields.
Agent/daemon-origin comments likewise omit them, even if their supplied
`authorType` is `"user"`; do not turn the shared execution principal into a human
author.

Client-supplied copies of either new field are **ignored**, whatever their value
or type, before deriving attribution from the admitted caller and trusted
principal state. This applies consistently to add/respond through every existing
entry point, including RPC and MCP; it extends authoritative override/ignore
semantics without adding a request requirement or a new rejection solely for
these output keys. An agent cannot stamp a human by copying the fields. Existing
validation of the other request fields and all authorization gates still apply.

**Durability and history.** Commit attribution with the comment, before publishing
its creation event. Preserve the original author label, stamp and snapshot through
comment updates, resolution/reopening, note edits, anchor repair and daemon restart;
neither the current editor nor the host execution account replaces the author.
Later profile changes, identity selection/unlinking, membership removal or an
unresolvable principal do not rewrite an already recorded safe snapshot. It
describes the author at creation, not present access. A principal-only comment
does not acquire a snapshot when that principal later links a forge.

Legacy comment records without a reliable creation stamp retain their original
labels and omit the new fields. Do not guess from a handle, provider, current owner
or later same-handle principal, mass-backfill comment history, or treat untrusted
imported extra fields as proof of attribution. Unlike transcript legacy-author
resolution, missing comment metadata never defaults to the owner.

This protection for unknown comment authors does not prohibit the separately
required [source tagging of historical human messages before workspace transfer](./workspace.md#human-authorship-in-workspace-transfers).
That rule uses trustworthy source provenance while it is available, preserves
recorded authors, and keeps irrecoverable imported history unknown. It does not
guess legacy comment authors or turn assistant/tool/system history into human
messages.

On [workspace import](./workspace.md#human-authorship-in-workspace-transfers), keep
the recorded safe identity snapshot and original label, but omit foreign
`authorPrincipalId` from comment and latest-author output. Any retained source
principal provenance is internal history, not a local principal binding. Do not
look up or recreate a destination principal by source ID, identity or handle.
This exception to copying the creation principal ID across projections prevents
foreign IDs from acquiring local meaning; it does not authorize backfilling
unknown legacy comments.

**Projection parity.** Apply the same attribution and omission rules wherever an
existing full comment is served: `comment.respond.comment`,
`comment.getThread.rootComment` and `replies`, `comment.list`'s included `comments`, and the full comments in
`comment.subscribe` snapshots and re-read deltas (§6.9). Any full comment in an
existing result/event uses the same fields and omission rules. A thread summary's
`latestCommentAuthorPrincipalId` / `latestCommentAuthorIdentity` copy the projected
fields of the **same comment** selected for `latestCommentAuthor` and
`latestCommentAuthorType`, including when `includeComments` is false; no separate
principal lookup or identity-selection rule. Omit each summary field when that
selected comment omits the corresponding field, even when another comment in
the thread has one.
Keep the existing ordering, `since` / `authorType` / `status` filters and visibility.

`comment.add` remains an acknowledgement without a full comment. Raw
`comment:added { noteId, commentId }` and
`comment:resolved { noteId, threadId, resolved }` remain ID-based durable events:
the subsequent read/subscription projection carries the attribution; no new event
or event-history backfill is implied. Old clients ignore unknown output fields;
new clients accept their absence from old hosts and legacy rows, keep the label,
and show qualified identity as unknown. This adds no RPC, capability or authority
flag. Component conformance cases are in [§5.49](./shared-host-membership.md#required-behavioral-conformance).

**Deletion notifications.** A successful `comment.delete` removes only a comment
belonging to the supplied workspace and note, then emits durable
`comment:deleted { noteId, commentId, threadId }` (§6.5). Failed deletion emits
nothing. The comment channel re-reads a surviving thread, including its count,
latest-author summary and remaining comments, or emits `removedIds: [threadId]`
when the final comment is gone (§6.9). Deleting a root while replies remain keeps
the original thread ID. Authorship on surviving comments is preserved.

#### Anchoring and updates

**Anchor resilience on note edits (Audit D H1+M1).** `comment.add` embeds
`<!--anchor:{commentId}:start-->` / `<!--anchor:{commentId}:end-->` markers into the
note markdown around the anchored span, and captures up to 50 characters of
surrounding text as `anchorBefore` / `anchorAfter` on the persisted comment
(reference `extractAnchoredText` in `markdown-anchor-recovery.ts`). Every
content-changing `note.*` mutation (`note.update`, `note.add`, `note.edit`,
`note.editLines`, `note.setContent`) then runs the rewritten markdown through a
recovery pass before persist: healthy anchors are left alone; partial anchors
(only one marker surviving) are relocated using the stored `anchorBefore` /
`anchorAfter` context; unrecoverable and degenerate anchors have their stray
markers scrubbed from the persisted content and the comment is flipped to
`isOrphaned: true`. Comments in the wire `Comment` shape carry an optional
`isOrphaned: bool` field (omitted when unset, `true` for orphaned comments,
`false` explicitly when a previously-orphaned comment heals).

**Overlapping ranges + phantom-marker scrub (intentd#541).** Overlapping
comment ranges are allowed: a `comment.add` target span may contain other
comments' `<!--anchor:…-->` markers, producing interleaved pairs
(`a:start … b:start … a:end … b:end`) that are valid note content — each
comment's own id still pins its markers, and interleaved anchors stay
healthy. The add embeds the raw span (contained markers intact, in place)
back between the new pair, while the STORED `anchorText` / `anchorBefore` /
`anchorAfter` fields are stripped of all `<!--anchor:…-->` substrings —
markers are stripped from the full prefix/suffix before the 50-character
context window is taken, so a marker adjacent to the span cannot leak a
clipped fragment — and raw marker text never appears in comment rows. The
recovery pass additionally scrubs **phantom markers**: after the per-comment
classification above, any UUID-format marker whose id has no live
(non-orphaned) comment row — an id with no comment row at all, or markers
left behind by a row already flagged `isOrphaned` — is removed from the
persisted content, so a polluted note self-heals on its next content-changing
`note.*` mutation. `comment.add` runs the same scrub on the fetched note
content before matching, so phantom debris can never block a new comment; the
cleaned content persists only as part of the add's atomic note rewrite (a
failed add changes nothing — no separate rev bump). Non-UUID
marker-lookalikes (documentation literals such as
`<!--anchor:{id}:start-->`) are ordinary user content: commentable, and never
scrubbed. This is also why a client-supplied `commentId` must be a
**canonical hyphenated** UUID — the phantom scrub only recognizes canonical
ids inside markers, so a looser spelling would mint markers the scrub could
never recognize or clean up once the comment row is gone.

**Note rewrite visibility (monorepo#638).** Because `comment.add` rewrites the
note markdown (anchor-marker insertion is an `update_note` that bumps the
note's `rev`), the result echoes the authoritative post-rewrite revision as
`noteRev`, and the daemon publishes a `note:updated` change event (§6.5, with
the usual `{ noteId, title, action: "update" }` payload) in addition to
`comment:added` — so subscribed clients refresh their cached note/rev instead
of hitting a spurious conflict on their next versioned write. The note rewrite
and the comment insertion commit atomically in one store transaction: a
failure can never leave anchor markers embedded in the note with no comment
row. An idempotent replay returns the cached `noteRev` and emits neither
event.

**Tolerant anchoring + actionable errors.** `comment.add` first attempts an
exact substring match of `searchContext` against the note markdown. When no
exact occurrence exists, it retries against a *plaintext projection* of the
markdown (heading/list/blockquote markers, emphasis/code delimiters, link
syntax — keeping link text — HTML comments including existing anchor markers,
and all whitespace stripped, with a byte map back to the source), so anchors
derived from an editor's rendered plain text (e.g. tiptap `textBetween`, which
joins blocks with no separator) anchor correctly onto the formatted source.
Uniqueness rules are identical on both paths: an ambiguous `searchContext` or
`commentTarget` is rejected. All anchoring failures (context not found /
ambiguous, target not in context / ambiguous) and the empty-field validations
(`comment`, `searchContext`, `commentTarget`, invalid `authorType`) return
`-32602` with a descriptive message, **not** `-32603 "Internal error"`.
`comment.respond`'s caller-input checks follow the same rule: missing
`threadId`/`commentId` (at least one is required), an empty/whitespace-only
`comment`, and `type: "suggestion"` without both `suggestionOriginal` and
`suggestionProposed` are all rejected with `-32602`. The
optional `authorType` param on `comment.add` **and** `comment.respond` sets
the persisted comment's `authorType` (defaulting `author` to `"User"` /
`"Agent"` accordingly when absent); omitting it keeps the backward-compatible
`agent` default, and an invalid value is rejected with `-32602`.
`comment.getThread` and `comment.resolveThread` apply the same missing-id
validation: providing neither `threadId` nor `commentId` is rejected with
`-32602` ("Either threadId or commentId must be provided"), and
`comment.list`'s filter validations — a non-ISO-8601 `since`, an `authorType`
other than `user`/`agent`, and a `status` other than `open`/`resolved`/
`pending` — are likewise `-32602` (monorepo#649). Lookup failures are **not**
caller-input errors and stay `-32603`: an unknown `commentId` ("Comment not
found: …") or unknown `threadId` ("Thread not found: …") on
`comment.getThread`/`comment.resolveThread` returns `-32603 Internal error`.

**Reply anchoring (monorepo#729).** Only **root** comments carry an
authoritative `anchor` / `anchorText`: `comment.add` embeds the anchor markers
and persists the anchor on the root it creates. Replies created via
`comment.respond` anchor through their thread — `threadId` / `parentId` — and
never independently, so the persisted reply has no anchor and the wire
`Comment` shape **omits** the `anchor` and `anchorText` keys (both fields are
optional on the wire). Clients resolving a thread's position in the document
must read the thread root's anchor (the FE's anchor reconciliation already
does exactly this). Replies stored before this contract change may still carry
a legacy clone of the parent's anchor; clients must treat any reply anchor as
non-authoritative.

**Thread resolution.** One additional method addresses an entire thread by `threadId` **or** `commentId`. Emits the `comment:resolved` event (§6.5).

| Method | Params | Result |
| --- | --- | --- |
| comment.resolveThread | noteId (req), threadId? or commentId?, resolved?: bool (default true) | { ok, ... } — marks every comment in the thread (un)resolved |

### 5.4 `task.*`

| Method | Params | Result |
| --- | --- | --- |
| task.updateStatus | noteId (req), taskText (req), status (req: `done` \| `todo` \| `in-progress`) | { ok, noteId, taskText, status } — rewrites the checkbox marker of the first checkbox line in `noteId` whose text matches `taskText` (exact match preferred, else the first line containing it) and emits `note:updated` for `noteId`. Any other `status` word → `-32603` (`Status must be 'done', 'todo', or 'in-progress'`); empty `taskText` → `-32603`. **Linked line ([intent-hq/intent#4255](https://github.com/intent-hq/intent/issues/4255)):** when the matched line links a task note (`[label](intent://local/task/{id})`), the write is **redirected to the task note** instead of the checkbox — see "Linked checkboxes are projections of the task note" below. The result echoes the requested `status` word either way |
| task.updateNoteStatus | noteId (req), status (req: `not_started` \| `waiting` \| `discussion_needed` \| `blocked` \| `in_progress` \| `review_required` \| `complete` \| `cancelled`), expectedVersion? | { ok, noteId, status, note, advisory? } — details below the table. |
| task.update | noteId (req), line (req,int), text?, status? (`todo` \| `in-progress` \| `done`), expected? | { ok, noteId, lineNumber, previousText, newText, status } (atomic single-line edit; at least one of `text` / `status` required; `expected` mismatch → `-32603 Conflict detected …` before anything is written). **Linked line (intent-hq/intent#4255):** when line `line` links a task note, a `status` write is redirected to the task note and the line's marker follows via materialization; a `text` edit on the same call lands in ONE parent write together with the materialized marker. The linked task is resolved from the **post-edit** line (the line after `text` is applied): a `text` that retargets the link from task A to task B sends the `status` write to **B** (A is untouched — it is no longer linked here) and renders B's marker, a `text`-only edit that changes the link renders the new target's **current** status marker in the same parent write, and a post-edit line with no link keeps the raw checkbox write — see "Linked checkboxes are projections of the task note" below |
| task.getMyTask | taskNoteId (req) | task note w/ metadata, dependencies, acceptance criteria. `taskMetadata` carries the stored `dependsOn?` / `conflictsWith?` relation lists and the result carries the computed `unmetDependsOn?` (v6.8; all presence-detected, omitted when empty) — see task.setRelations |
| task.markAsTask | noteId (req), status (req), acceptanceCriteria?, effort?, dependsOn?, conflictsWith? | { ok, ... } — always emits `note:updated` (the task-ness/metadata flip; without it a mark was invisible to note-driven refetches until the next unrelated note write). On a note that was **not** already a task it additionally emits `task:created` (§6.5). Re-marking an **existing** task is a status move instead: a real status change emits `task:status-changed` + `task:ready-tasks-changed` (the same pair `task.updateNoteStatus` publishes) and **no** `task:created`; re-marking at the same status emits neither — unless the re-mark's `dependsOn?` param actually changes the list, which recomputes + emits `task:ready-tasks-changed` with the `relations-changed` trigger (monorepo#1981), same as `task.setRelations`. `dependsOn?` / `conflictsWith?` (v6.8) seed/replace the task's relation lists under the same validation and cycle check as `task.setRelations`; omitted params leave an existing task's relations untouched. Every mark also **materializes** `status` onto the checkbox lines linking the note (one `note:updated` per rewritten parent, emitted after the task's own `note:updated` and before `task:created` / `task:status-changed`) — see "Linked checkboxes are projections of the task note" below |
| task.setRelations | noteId (req), dependsOn?, conflictsWith? | { ok, noteId, dependsOn, conflictsWith } *(v6.8)* — details below the table. |
| task.convertBlocks | noteId (req) | { ok, convertedCount, createdNoteIds, createdTasks, warnings } — each converted `@@@task` block becomes a child task note emitting `note:created` + `task:created` (§6.5). The fence line takes optional **header attributes** (v6.11, intentd#1128/#1130/#1133): `@@@task key=<token> dependsOn=<a,b> conflictsWith=<c> effort=<token>` — whitespace-separated `name=value` pairs after the keyword, bare tokens (no quoting), `dependsOn`/`conflictsWith` comma-separated and whitespace-tolerant around commas. Each `dependsOn`/`conflictsWith` reference resolves in order: sibling block `key=`s in the same conversion → exact sibling block titles → existing task-note ids in the workspace; resolved edges are written through the same validator as `task.setRelations` (cycle + tree ancestor/descendant checks), and `effort` seeds the task's `estimatedEffort`. **Convert-with-warnings:** conversion never fails on bad attributes — every block still converts, and each header parse issue, unknown/duplicate/empty attribute, unresolvable or ambiguous reference, or validator-rejected edge is skipped with one entry in `warnings` naming the block and the problem. `createdTasks` is `[{ key?, title, noteId }]` in block order, parallel to `createdNoteIds` (`key` present only when authored; idempotently reused existing children are not listed — a reused block's `effort` is dropped with a warning). `createdTasks` / `warnings` are always present (empty arrays when nothing applies) |
| task.createPrerequisite | dependentNoteId (req), title (req), content?, status? | { ok, ... } — the prerequisite note is born a task, emitting `note:created` + `task:created` (§6.5). `-32602` when `content` is the line-numbered `note.read` display (see "Numbered `note.read` display rejected on content writes", §5.2); nothing is created |
| task.assignAgent | noteId (req), agentId (req), force?: bool | { ok, noteId, agentId } — **Occupancy guard (intentd#774):** assigning a NEW agent to a task that already has a live assigned agent — loadable, not Deleted, not poisoned (the same live/resumable predicate as `agent.delegate`'s pre-gate, §5.5) — while the task status is not `complete`/`cancelled` is rejected with `-32602` (InvalidParams); the error message names the existing agent's id and name and suggests `agent.sendToTask` / `agent.wakeOrCreate` to reach it, or `force: true` to intentionally assign a second agent. Re-assigning an already-assigned agent stays idempotent-ok (no `force` needed); `force: true` bypasses the guard. Emits `note:updated` for the task note, then **materializes** the task's resulting status onto the checkbox lines linking it (one `note:updated` per rewritten parent — a `not_started → in_progress` move flips `[ ]` → `[/]`), then the `task:status-changed` + `task:ready-tasks-changed` pair when the assignment moved the status — see "Linked checkboxes are projections of the task note" below |

**`task.updateNoteStatus` details.**

writes the task note's metadata status (see the vocabulary below; non-task note → `-32603 "Note is not a task. Use markAsTask() first."`).
On an actual transition it emits `task:status-changed` + `task:ready-tasks-changed` (§6.5), re-announces dependents with `note:updated` when the move crosses the `complete` boundary (monorepo#1979), and may emit `workspace:displayStatus-changed`; a same-status write emits none of these.
Either way it then **materializes** the status onto every checkbox line in the workspace that links the task (`[x]` / `[/]` / `[ ]`, one `note:updated` per rewritten note) — see "Linked checkboxes are projections of the task note" below.
`expectedVersion?` enables optimistic concurrency against the note `rev`.
**Caller-aware terminal guard** (within 9.13; additive, presence-detected): when the task is already `complete` / `cancelled` and the write is attributed to the task's OWN linked agent — the MCP `ws.task.updateNoteStatus` binding and the linked-checkbox redirects of `ws.task.updateStatus` / `ws.task.update` pass the calling agent; the session's `taskNoteId` names the task, or the agent is in the task's `assignedAgentIds` — a move to any other status is refused as a no-op: the task is not written and no `task:status-changed` / `task:ready-tasks-changed` / dependent `note:updated` fires (the checkbox materialization still runs, so a linked marker that had drifted from the terminal status is healed with one parent write + `note:updated`; an already-correct marker stays untouched), and the response answers `ok: true`, the **unchanged** `status` / `note`, plus `advisory` (`"Task is <complete|cancelled>; a task's own linked agent cannot reopen it. Ask the coordinator or user to reopen the task if more work is needed."`).
`advisory` is **absent** (never `null`) on every write that went through, so pre-guard responses are byte-identical.
The router path carries no caller and is never guarded — coordinators, verifiers, and users reopen tasks exactly as before, as does any agent not linked to the task; a same-status write by the linked agent stays the ordinary no-op with no `advisory`

**`task.setRelations` details.**

replaces the task's relation lists on `TaskMetadata` and echoes them normalized (deduped, first-seen order).
An omitted param keeps the existing list; `[]` clears it.
Validation (`-32603`, detail in `error.data`): every id must name a **task note in the same workspace** (missing notes and non-task notes rejected), self-edges rejected; a `dependsOn` write that would close a dependency cycle is rejected with the cycle path named (`"dependsOn would create a cycle: a -> b -> a"`); a `dependsOn` id that is a **tree ancestor or descendant** of the task (via `parent_id` chains, which may cross non-task notes) is rejected with the offending relationship named (`"dependsOn cannot reference a tree ancestor: a is an ancestor of b"` / `"… tree descendant: c is a descendant of b"`) — such an edge would permanently block readiness for both tasks (the parent waits on the child via the tree rule, the child on the parent via the edge; behavior applies to both `task.setRelations` and `task.markAsTask`, monorepo#1982).
`conflictsWith` is advisory (symmetric by convention, stored one-sided) — no cycle check.
Emits `note:updated` (metadata refetch, §6.5).
Non-task note → `-32603 "Note is not a task"`.
Readers project the relations plus the computed `unmetDependsOn` — the `dependsOn` ids whose task note is not `complete` (missing and cancelled deps count as unmet) — on `task.getMyTask`, `task.list` / `task.get` rows, and `note.listTasks` rows with a linked task note (all additive, omitted when empty).
`dependsOn` also **gates readiness** (behavior only within v6.8, no event-shape change; monorepo#1974): the ready-task recomputation behind `task:ready-tasks-changed` (§6.5) generalizes the tree rule — a task is ready iff all its task children are `complete` AND its `dependsOn` list is fully satisfied (same rule as `unmetDependsOn`: missing and cancelled deps do NOT satisfy an edge), so cross-subtree ordering edges keep a task out of `readyTaskIds` until every dep completes.
A write that actually **changes** `dependsOn` additionally recomputes + emits `task:ready-tasks-changed` after the `note:updated`, with the additive trigger `triggeredBy: { noteId, reason: "relations-changed" }` (monorepo#1981; §6.5) — a no-op write or a conflictsWith-only change emits no recompute

```json
// → request
{ "jsonrpc":"2.0","id":11,"method":"task.update",
  "params":{ "workspaceId":"ws-abc","noteId":"task-1","line":3,"status":"done" } }
// ← response
{ "jsonrpc":"2.0","id":11,"result":{ "ok": true, "lineNumber": 3, "status": "done" } }
```

**Linked checkboxes are projections of the task note** *(behavior only within 9.4, no
method-catalog or wire-shape change; [intent-hq/intent#4255](https://github.com/intent-hq/intent/issues/4255))*.
A checkbox line whose text carries a task link — `- [ ] [label](intent://local/task/{id})`,
the shape `task.convertBlocks` writes for every `@@@task` block — is a **projection of that
task note's metadata status**: the task note is the source of truth and the checkbox
marker is derived from it. Only the line's **first** task link counts; the marker
mapping is `complete` → `[x]`, `in_progress` → `[/]`, every other status
(`not_started`, `waiting`, `discussion_needed`, `blocked`, `review_required`,
`cancelled`) → `[ ]`. The contract has two halves:

- **Materialization (task → checkbox).** Every daemon-side task-note status write —
  `task.updateNoteStatus`, `task.markAsTask` (fresh mark and re-mark alike), and
  `task.assignAgent` (with the task's resulting status, whether or not the assignment
  moved it `not_started → in_progress`) — rewrites the marker of
  every checkbox line **in the workspace** whose first task link names the task, across
  every note that links it (a task linked from two notes, or twice in one note, is
  rewritten everywhere). The set of writers is closed: every other path that moves a
  task's status is a caller of one of these three — the MCP attention bindings
  `ws.agent.reportToParent` (→ `review_required`), `ws.agent.requestDiscussion`
  (→ `discussion_needed`) and `ws.agent.reportBlocker` (→ `blocked`) drive the caller's
  linked task through the `task.updateNoteStatus` writer (§5.5; skipped when the task is
  already `complete`/`cancelled` or already at the target), and `agent.delegate` /
  `agent.wakeOrCreate` assign the spawned agent through `task.assignAgent` — so, for
  example, `reportToParent` on an `in_progress` task flips its `[/]` lines to `[ ]`.
  Since the task note is **itself** a candidate parent, a task note containing a
  checkbox whose first task link names that same task has that line rewritten too, on
  the same terms as any other parent. The marker written is derived from the task note's status
  **re-read at materialization time**, not the status the caller observed, so the last
  writer always projects the task's latest status. Each rewritten note is persisted through the normal update path
  (its `rev` bumps) and takes its own `note:updated`; a note whose linked lines already
  carry the marker is **left untouched** — no write, no event, no `rev` bump (so
  `not_started → blocked`, both `[ ]`, rewrites nothing). Unlinked checkbox lines and
  lines linking other tasks are byte-for-byte unchanged. Materialization is best-effort:
  a store failure on a linked note is logged and never fails the status write that
  already succeeded.
- **Redirection (checkbox → task).** `task.updateStatus` and `task.update` on a linked
  line do **not** write the marker directly: the status word maps onto the task note —
  `done` → `complete`, `in-progress` → `in_progress`, and `todo` **reopens** a task whose
  status is `complete` or `in_progress` to `not_started` while leaving every detailed
  status that already renders as `[ ]` (`blocked`, `waiting`, `discussion_needed`,
  `review_required`, `cancelled`) **untouched** — the write goes through the same path
  as `task.updateNoteStatus` (`task:status-changed` + `task:ready-tasks-changed`,
  dependent re-announce, `displayStatus` probe), and the marker follows via
  materialization. A word the task already projects (`done` on a `complete` task,
  `todo` on a `blocked` task) writes nothing to the task and emits no `task:*` event; if
  the line's marker had **drifted** from the task's status, materialization still heals
  it in one parent write (`note:updated`), and when the marker already matches, no
  parent write happens at all. `task.update` with both `text` and `status` on a linked
  line lands the text edit and the projected marker in ONE parent write (`rev + 1`,
  one `note:updated`), then performs the task write; its `expected` check still
  conflicts before anything is written. `task.update` resolves the linked task from the
  **post-edit** line — the line after `text` is applied. If the edit retargets the link
  from task A to task B, the `status` write goes to **B** (A is untouched — it is no
  longer linked here) and the line renders B's marker; a `text`-only edit that changes
  the link likewise renders the new target's **current** status marker in the same
  parent write (no `status` word needed); a post-edit line with no link keeps the raw
  checkbox write. The RPC results are unchanged in shape and both carry the `noteId` of
  the **parent**, never the task note; their `status` words differ: `task.updateStatus`
  echoes the **requested** word, `task.update` returns the marker the line **projects**
  after the write (the two agree whenever the redirected write is accepted). **The
  caller-aware terminal guard** of `task.updateNoteStatus` applies to both redirects: a
  word that would move a `complete` / `cancelled` task, written by the task's OWN linked
  agent, is refused — the task stays where it is and no `task:*` event fires. The parent
  is left untouched (no write, no `rev` bump, no `note:updated`) only when the text is
  unchanged and the linked line already carries the terminal marker; a marker that had
  drifted is healed by the ordinary materialization (one parent write + `note:updated`),
  and a genuine `text` edit persists as usual. `task.update` resolves the guard
  **before** its parent write, so the line projects the status the task actually keeps:
  a real `text` edit lands in ONE parent write carrying the terminal marker, and the
  result's `status` is that marker (`done` for a refused `todo` against a `complete`
  task), whereas `task.updateStatus` still echoes the refused word (`todo`) with the
  task and line unchanged. **Dangling links keep the raw checkbox write:** a
  link whose id names no note in the workspace, or a note that is not a task, is not a
  projection — the marker is rewritten in place exactly as on an unlinked line
  (`note:updated` only, no `task:*` event, no task metadata created).

Read-side consequence: a `note.listTasks` row with a `taskNoteId` reports the
materialized line's `status` word (`done` / `in-progress` / `todo`), so it agrees with
the linked task's `task.get` status modulo the many-to-one `[ ]` mapping.

Event ordering per path (all after the persisted writes, before the RPC response):

- `task.updateNoteStatus` and the redirected `task.updateStatus` / `task.update`
  (transition case): `task:status-changed` → `task:ready-tasks-changed` → dependents'
  `note:updated` (complete-boundary crossing only) → `workspace:displayStatus-changed`
  (only when the rollup moved) → one `note:updated` per rewritten parent note. The
  metadata write to the task note itself emits no `note:updated` on this path — the task
  note takes one only when it is also a rewritten parent (it contains a line whose first
  task link names itself and that line's marker changed), in which case it is the
  ordinary per-parent `note:updated` at the end of the sequence; the no-transition case
  emits only the parent `note:updated` (when a marker changed).
- `task.markAsTask` and `task.assignAgent`: the task note's own `note:updated` →
  one `note:updated` per rewritten parent note → `task:created` /
  `task:status-changed` + `task:ready-tasks-changed` as documented on their rows.

**Task-note status vocabulary.** `task.updateNoteStatus` (and the task-note `status` served
by every task projection) accepts `not_started | waiting | discussion_needed | blocked |
in_progress | review_required | complete | cancelled`. `blocked` *(new in intentd)* is
raised by the MCP `ws.agent.reportBlocker` binding (§5.5 agent attention requests) when an
agent reports an infrastructure/environment blocker it cannot resolve; like
`discussion_needed`, it is non-terminal and excluded from `inProgress` in the
`computeTaskStats` rollups (§5.1 card aggregates / `task.list` stats).

**Task projections & bulk cleanup.** Two read methods project a workspace's task notes into the canonical `WorkspaceTask` shape, and one bulk write clears an agent from every task in a workspace.

| Method | Params | Result |
| --- | --- | --- |
| task.list | workspaceId (req), status?, limit?, nextToken? | { tasks: WorkspaceTask[], stats: WorkspaceTaskStats, nextToken? } — `nextToken` when paged ([bounded reads](#bounded-note-and-comment-reads)); `tasks` membership is **workspace-wide** *(widened within 6.17; [intent-hq/intentd#1214](https://github.com/intent-hq/intentd/pull/1214))*: EVERY task note in the workspace (any note with task metadata except the spec itself) — direct spec children, subtasks (children of tasks), and unlinked tasks alike; stored note order, deduped by id. Each row carries the always-serialized `specLinked` flag (additive, always present): `true` iff the task id appears in the spec note body's `intent://local/task/{id}` links, `false` otherwise (including every row when the spec has no links; not conditioned on `parent_id`) — plus the additive `parentId?` field (presence-detected, omitted when the backing note has no parent): the note's parent pointer, so clients can distinguish subtasks (parent is another task) from unlinked top-level tasks and reconstruct the hierarchy from `task.list` alone. The optional `status` filter narrows `tasks` only. `stats` is UNCHANGED — still the `{ total, completed, inProgress }` aggregate over the **spec-linked** set (§5.1 card aggregates — same `computeTaskStats` projection: `cancelled` is excluded from `total`, `complete` counts as `completed`, `in_progress` + `review_required` count as `inProgress`) served alongside the filtered task list — **including its no-links fallback**: a spec with no `intent://local/task/{id}` links still counts all direct child task notes in `stats`, while every `tasks` row in that same response reports `specLinked: false` — so clients must NOT correlate `stats` membership with the `specLinked` flag in the no-links case. Each `WorkspaceTask` row also carries the relation fields `dependsOn?` / `conflictsWith?` / computed `unmetDependsOn?` (v6.8; presence-detected, omitted when empty — see task.setRelations) |
| task.get | workspaceId (req), taskNoteId (req) | { task: WorkspaceTask } — unknown id → `-32602 Task not found`. Same `specLinked` flag (computed from the spec note body), `parentId?`, and relation fields as the task.list rows (v6.8) |
| task.removeAgentFromAllTasks | workspaceId (req), agentId (req) | { ok, updatedCount } — strips `agentId` from every task-note's `assignedAgentIds` in the workspace; called from agent teardown (delete-agent, wake-or-create stale-assignment cleanup). Idempotent: absent `agentId` → `updatedCount: 0`. |
| task.linkAgent | workspaceId (req), noteId (req), taskText (req), agentId (req), taskKey? | { link: TaskAgentLink } — upsert on `(workspace_id, note_id, task_key)`. `taskKey` defaults to `taskText` when omitted, matching the FE derivation `association.taskKey ?? association.taskText`. `createdAt` is set to the current epoch-ms. Emits `task:agent-linked`. |
| task.unlinkAgent | workspaceId (req), noteId (req), taskKey (req) | { removed: boolean } — deleting an unknown row is not an error (`removed: false`); an actual delete emits `task:agent-unlinked`. |
| task.listAgentLinks | workspaceId (req) | { links: TaskAgentLink[], linksByNoteId: Record<noteId, Record<taskKey, TaskAgentLink>> } — flat oldest-first list plus the FE-parity `byNoteId → byTaskKey` map so hydration is a mechanical cut-over from `localStorage["task-agent-associations:{wsId}"]`. |

**`task.*` linkage types.** `task.linkAgent` / `unlinkAgent` / `listAgentLinks` migrate the
renderer-only `taskAgentAssociations` slice into daemon-owned rows so MCP tools and other
clients can ask "who is working on this task?".

- **TaskAgentLink** — `{ workspaceId, noteId, taskKey, taskText, agentId, createdAt }`.
  `taskKey` mirrors the FE key (`association.taskKey ?? association.taskText`);
  `taskText` records the human-readable checkbox text at link time; `createdAt` is
  epoch-ms (FE parity with `TaskAgentAssociation.createdAt: number`).

```json
// → request — link an agent to a task
{ "jsonrpc":"2.0","id":12,"method":"task.linkAgent","params":{
  "workspaceId":"ws-abc","noteId":"spec","taskText":"Ship it","agentId":"agent-alpha"
} }
// ← response (emits task:agent-linked)
{ "jsonrpc":"2.0","id":12,"result":{ "link":{
  "workspaceId":"ws-abc","noteId":"spec","taskKey":"Ship it","taskText":"Ship it",
  "agentId":"agent-alpha","createdAt":1750000000000
} } }
```

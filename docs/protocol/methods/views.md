> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.62 Views (prepared).

## 5.62 View registry and records (prepared)

**Storage isolation:** definitions, revisions, instances, records, history and
retry receipts live in a new database file under the daemon data directory. No
existing store migration, layout import or modification of legacy workspace data
is part of this extension. Older daemons still start against their existing data.
This is an experimental, additive contract, not readiness of an installed client.

### Capability and scope

Require exactly integer `server.capabilities.viewRegistry: 1` on the admitted
connection, also returned by `system.capabilities`. Unknown or absent values mean
unsupported. Catalog presence, protocol version and successful unrelated calls are
not support discovery. The capability grants no authority. Personal documents
separately require [personalState: 1](./personal-state.md).

All calls bind the current authenticated principal and actor. A client cannot
supply another person, an agent identity, a system actor or an initiating person
as parameters. Agent calls bind the actual running workspace agent and the person
who initiated it. A device scope is private to the authenticated person on this
daemon; agents cannot access it. Workspace scope requires membership, and an agent
may access only its own workspace. Missing and foreign resources are indistinguishable.
Retired workspaces reject mutations. Validate authority again at commit, receipt
replay, page continuation and subscription delivery, including concurrent revocation.

### Shared types

`Id` and `Revision` have the bounded meanings in §5.61; revisions are decimal u64
strings, never JSON numbers. `"0"` is the unaccepted/initial sentinel. `Page` means
`{ limit?: number, nextToken?: string }`, with limit 1..200 and a bounded server
default. List results have `nextToken: string | null`. Tokens bind the person,
actor, scope, resource and filters and retain the initial read snapshot; invalid,
expired or differently scoped tokens require restarting the read. SQL applies
scope, paging and projection before hydration. Replies obey the shared read budget.

```ts
type Scope = { kind: "device" } | { kind: "workspace"; workspaceId: Id };
type Actor = { type: "person" | "agent" | "system"; id: Id; initiatingPersonId?: Id };
type Access = { queries: { name: Id }[]; commands: { id: Id }[] };
interface Definition {
  id: Id; scope: Scope; ownerPrincipalId: Id;
  origin: "builtin" | "person" | "workspace-agent" | "plugin";
  headRevision: Revision; createdBy: Actor; createdAt: string;
}
interface PendingAccess {
  revision: Revision; addedQueries: Id[]; addedCommands: Id[]; scopeChanged: boolean;
}
interface Instance {
  id: Id; scope: Scope; ownerPrincipalId: Id; definitionId: Id;
  follow: "latest" | "pinned";
  effectiveRevision: Revision; latestRevision: Revision;
  pendingAccess: PendingAccess | null; access: Access;
  params: Record<string, unknown>; revision: Revision; recordsRevision: Revision;
}
interface RecordRow { id: Id; recordType: Id; value: Record<string, unknown>; revision: Revision }
interface Operation {
  id: Id; revision: Revision; actor: Actor; createdAt: string;
  changedIds: Id[]; summary: string; undoOf?: Id;
}
```

Access has at most 32 distinct queries and 32 distinct commands. Authority and
origin are server-derived. A manifest is finite JSON within 256 KiB, with format
`"intent.view/1"`, `kind`, `scope`, `title`, `icon`, optional `params`, `requires`
and `forkedFrom`. Its variants are `builtin` with `rendererId`, `saved` with `base`
and a bounded collection recipe, `composed` with a data-only `body`, or `code` with
`entry`, `files` and `bridge`. Persistence is not permission to execute code views.
Composed bodies reference the named catalog, records and personal schemas, queries,
root and stable element map; reject imports, callbacks, raw HTML, private services
and styling escapes. Validate the document and declared record schemas before commit.

A stored revision contains `definitionId`, `revision`, `manifest`, `access`, `actor`,
`createdAt`, and optional `undoOf`. Definition and instance revisions are independent
of the records revision. History for records, access and params has separate cursor
domains. Never compare an instance revision with a records revision.

### Definition methods

Every mutation has a required `requestId: Id`. Write replies repeat it. `D` means
`{ definition: Definition, revision: StoredRevision, requestId: Id }`.

| Method | Parameters, besides required requestId on writes | Result |
| --- | --- | --- |
| `view.definition.list` | `{ scope, ...Page }` | `{ definitions: Definition[], nextToken }` |
| `view.definition.get` | `{ definitionId, revision?: Revision }` | `{ definition, revision: StoredRevision }` |
| `view.definition.create` | `{ scope, manifest, access }` | `D` |
| `view.definition.apply` | `{ definitionId, baseRevision, operations?: DefinitionEdit[], manifest?, access? }` | `D` |
| `view.definition.undo` | `{ definitionId, expectedRevision }` | `D` |
| `view.definition.fork` | `{ definitionId, revision, targetScope }` | `D` |
| `view.definition.delete` | `{ definitionId, expectedRevision }` | `{ deleted, revision, requestId }` |
| `view.definition.revisions` | `{ definitionId, ...Page }` | `{ revisions: RevisionSummary[], nextToken }` |

Apply accepts exactly one of 1..100 operations or a replacement manifest. A
definition edit is `set { path, value }`, `remove { path }`, `insert { parentId,
elementId, element, beforeId? }` or `move { parentId, elementId, beforeId? }`, each
with the indicated `op`. Paths are JSON Pointers of at most 2048 characters, never
executable expressions. Validate the resulting complete revision atomically;
conflicts return the current revision and conflicting paths without partial edits.
Revision summaries omit manifest bodies. Undo creates a new authored revision;
it does not rewind the revision counter or delete history.

### Instance methods and access acceptance

`I` means `{ instance: Instance, requestId: Id }`. All mutations require requestId.

| Method | Parameters, besides required requestId on writes | Result |
| --- | --- | --- |
| `view.instance.list` | `{ scope, ...Page }` | `{ instances: Instance[], nextToken }` |
| `view.instance.get` | `{ instanceId }` | `{ instance: Instance }` |
| `view.instance.create` | `{ scope, definitionId, definitionRevision?, follow?, params? }` | `I` |
| `view.instance.updateParams` | `{ instanceId, expectedRevision, params }` | `I & { operationId }` |
| `view.instance.upgrade` | `{ instanceId, expectedRevision, definitionRevision }` | `I` |
| `view.instance.acceptAccess` | `{ instanceId, expectedRevision, pendingRevision }` | `I` |
| `view.instance.delete` | `{ instanceId, expectedRevision }` | `{ deleted, revision, requestId }` |

`follow` defaults to latest. Parameters must validate against the effective
definition schema; JSON-schema defaults are hints, not implicit persisted values.
An instance with no accepted revision uses effectiveRevision `"0"`. A wider access
revision stays pending while the previously accepted revision continues running.
Only the authenticated person may accept the exact pending revision with a current
instance revision. An agent cannot accept it. Scope changes and newly added query or
command names require fresh acceptance; no shared write consent is implied.

Accepted access grants only the declared footprint under the caller's current
workspace rights. Mount-time, first-write and external-effect approvals remain
separate. Personal values and private fields never enter shared view projections.
Deleted definitions/instances cannot remain available through leases or stale pages.

### Record and operation methods

| Method | Parameters | Result |
| --- | --- | --- |
| `view.records.list` | `{ instanceId, recordType?, ...Page }` | `{ records: RecordRow[], revision, nextToken }` |
| `view.records.get` | `{ instanceId, recordId }` | `{ record: RecordRow, revision }` |
| `view.records.apply` | `{ instanceId, baseRevision, operations: RecordEdit[], undoGroupId?, requestId }` | `{ instanceId, revision, operationId, changedIds: Id[], requestId }` |
| `view.operations.list` | `{ instanceId, sinceRevision, resource?: "records" \| "access" \| "params", ...Page }` | `{ operations, undoableOperationId?: Id \| null, revision, nextToken }` |
| `view.operations.undo` | `{ instanceId, operationId, requestId, expectedRevision? }` | `{ operationId, revision, instance?, appliedPaths: string[], skippedPaths: string[], requestId }` |

A record batch has 1..100 edits. `put` supplies `record: { id, recordType, value }`;
`set` supplies `recordId`, `path` and `value`; `delete` supplies `recordId`. All
values validate against the effective declared record type. One transaction
orders, validates, stores and audits the batch. Different independent paths can
merge when safe; a stale agent cannot overwrite a newer person's same-property
edit. Conflicts are explicit. A retry never applies another copy of the edit.

Record Undo changes only paths still attributable to the targeted operation and
returns applied/skipped paths. Access and params Undo additionally require the
current `expectedRevision`; record Undo rejects that selector. Params/access
rollback returns the confirmed `instance`. Undo creates its own audited operation
with `undoOf`; clients cannot claim success from an inverse local patch. Access
history entries carry `id`, `instanceId`, `instanceRevision`, `kind: "accept" |
"undo"`, the person actor, from/to revision, added access, timestamp and optional
undoOf. Server history never records a client's ephemeral first-write consent.

All mutations commit an immutable receipt with the actual connection-bound actor,
including initiating person for agent writes. Receipt identity binds principal,
actor, target, method and requestId. Exact retries replay the result; different
input under that identity fails. Persist receipts with edits and history before
replying. Reauthorize replay, and never replay a receipt across a deleted resource
or incompatible accepted revision. A returned failure cannot hide a committed edit.

### Subscriptions and invalidations

`view.subscribe` takes `{ scope, resource }`, where resource is `{ kind:
"definitions" }`, `{ kind: "instances" }` or `{ kind: "records", instanceId }`.
It returns `{ subscriptionId }`. `view.unsubscribe { subscriptionId }` returns
`{ success }`. Registrations require request IDs and belong to their connection.

The new `subscription.push` notification sends an initial bounded `snapshot` array
and `nextToken`, then `delta: { added?, updated?, removedIds? }`. Each payload has
`subscriptionId`, ordered nonnegative `seq`, `kind: "snapshot" | "delta"`, and
`resourceKind`. Records also require the exact admitted instanceId. Optional
`revision`, `requestId` and `operationId` preserve confirmed correlation. A client
rejects mismatched resources, discards gaps, and resubscribes after reconnect or
authority changes. A bounded snapshot's nextToken continues only that snapshot;
receiving one page never proves the collection is complete.

Workspace mutations additionally produce scoped invalidations: definition
created/updated/deleted, instance created/updated/deleted, records changed and
operation committed. Emit only after durable commit; an exact replay emits none.
Device-private resources produce no workspace event. Values remain in authorized
bounded reads and their admitted streams, not broadly broadcast event bodies.

### Agent tool surface and acceptance proof

The prepared agent view helpers are a facade over the same daemon operations, with
the authenticated workspace/actor bound by the host. They cannot select arbitrary
identity, bypass acceptance or client grants, or depend on an open renderer to
mutate stored records. Catalog inspection and validation use the same bounded
definition schema. Pixel capture, code compilation and live presence are later
extensions, not promised by viewRegistry: 1.

The prepared MCP namespace is shown as a fenced candidate below, deliberately not
added to the generated binding index until the daemon provides its help and
implementation. Each nested method retains the corresponding router parameters
and result, with workspace context supplied by the bound agent host where needed:

```text
ws.view.definition.{list,get,create,apply,undo,fork,delete,revisions}
ws.view.instance.{list,get,create,updateParams,upgrade,acceptAccess,delete}
ws.view.records.{list,get,apply}
ws.view.operations.{list,undo}
```

Person-only methods such as access acceptance remain forbidden through an agent
binding; namespace availability does not change caller authority. Subscription
ownership follows the invoking agent session's lifetime, not an arbitrary client ID.

Use the existing structured error codes: `-32602` for invalid/not-found parameters,
`-32003` for forbidden authority, `-32005` with `{ code: "conflict", current,
reason, conflicts }` for concurrency conflicts, and `-32601` for unsupported
methods. Inaccessible resources use the same not-found shape as nonexistent ones.

The implementing draft proves real authenticated WSS requests for every method,
post-commit events, two clients converging, cross-person/workspace denial, access
increase acceptance, optimistic conflicts, record schema failures, durable retry
and selective Undo. Restart on the isolated data file and verify persisted
revisions/receipts. Keep the legacy database unchanged and prove an older daemon
still starts. No tests or manual build may use a person's live database.

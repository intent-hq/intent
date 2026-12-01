> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.61 Personal state (prepared).

## 5.61 Personal state (prepared)

**Storage isolation:** this additive extension uses a new database file under the
daemon's data directory. It does not migrate, rewrite or import the existing store.
An older daemon continues to start against its existing database. This contract is
prepared for an experimental client; it does not change the existing application's
settings, layout, pins, permissions or readiness.

### Discovery and authority

Require exactly integer `server.capabilities.personalState: 1` from the admitted
connection's hello or `system.capabilities`. Missing, malformed or unknown values
mean unsupported. Clients do not send these methods without support. The capability
is support discovery, never a grant. It is independent of `viewRegistry: 1`.

Only the authenticated person may read or mutate their personal documents. Agents,
app principals and anonymous clients cannot use these methods, including reads and
subscriptions. Never accept a principal, author or owner from request parameters.
Workspace documents additionally require current access to that workspace. Instance
documents require access to the referenced instance and its workspace. Recheck
authority on writes, page reads, event delivery and replayed receipts. Removed
members cannot keep reading through an old cursor or subscription.

An address is `(authenticated principal, scope, key, clientDeviceId?)`. A device
scope is local to this daemon, not a cross-daemon synchronization promise. The same
person's clients connected to this daemon see synchronized keys. `layout/` keys are
the exception: they require a stable `clientDeviceId`, and each client's layout is
independent. Non-layout keys must omit it. Scope and device selectors grant no
authority and must not select another person's data.

### Types and limits

```ts
type Revision = string; // canonical unsigned decimal u64, "0" through "18446744073709551615"
type Id = string; // 1..200 characters; never __proto__, constructor or prototype
type Scope = { kind: "device" } | { kind: "workspace"; workspaceId: Id }
  | { kind: "instance"; instanceId: Id };
interface Address { scope: Scope; key: Id; clientDeviceId?: Id }
interface Entry {
  key: Id;
  schemaVersion: number; // positive integer, owned by the document's client
  value: unknown; // finite JSON, <=256 KiB UTF-8, <=64 nesting levels, <=100000 nodes
  revision: Revision;
  updatedAt: string; // server timestamp
}
```

Revision `"0"` means never written. Deletion retains the address's revision as a
tombstone, so delete/recreate cannot defeat compare-and-set. Revisions never wrap.
An absent value reads as `entry: null` alongside the tombstone revision. Unknown
request fields are rejected, not retained as alternate identity selectors.

### Methods

All methods are scoped by the explicit `scope`; device scope has no `workspaceId`.
The following table lists complete parameter and result shapes. `Address` means
the three address fields above, not a nested `address` object.

| Method | Parameters | Result |
| --- | --- | --- |
| `personal.get` | `Address` | `{ entry: Entry \| null, revision: Revision }` |
| `personal.list` | `{ scope, prefix?: string, limit?: number, nextToken?: string }` | `{ entries: EntrySummary[], nextToken: string \| null }` |
| `personal.set` | `Address & { requestId: Id, schemaVersion: number, value, expectedRevision: Revision }` | `{ entry: Entry, requestId: Id }` |
| `personal.delete` | `Address & { requestId: Id, expectedRevision: Revision }` | `{ deleted: boolean, revision: Revision, requestId: Id }` |
| `personal.initializeLayout` | `Address & { requestId: Id, schemaVersion: number, defaultValue }` | `{ entry: Entry, copiedFrom: Id \| null, requestId: Id }` |
| `personal.subscribe` | `Address` | `{ subscriptionId: Id }` |
| `personal.unsubscribe` | `{ subscriptionId: Id }` | `{ success: boolean }` |

`EntrySummary` omits `value` and may include `clientDeviceId`. Lists never hydrate
document blobs. `prefix` is at most 200 characters; `limit` is 1..200 (bounded server
default when omitted). Cursors are opaque, bind the person, scope, prefix and page
shape, and never skip filtering in SQL. A continuation retains the first page's
snapshot; expiry or a mismatched cursor requires restarting the read. Every JSON-RPC
reply remains within the shared read payload budget, including its envelope.

Set/delete compare `expectedRevision` in the same transaction as the mutation,
revision increment and receipt. A stale revision reports a structured conflict;
it cannot overwrite another client's value. Identical retries with the same person,
address, method and `requestId` return the committed result without another write or
event. Reusing that request ID with different input is rejected. Receipts survive
restart. Do not acknowledge a mutation before both value and receipt are durable.

`personal.initializeLayout` accepts only a `layout/` key. It is atomic put-if-absent:
an existing live destination is returned unchanged. A deleted destination conflicts
with reason `layout-deleted`; initialization cannot resurrect a retained tombstone.
A never-written destination copies an eligible
layout of the same person, scope and key from another client, or uses `defaultValue`
if none exists. `copiedFrom` identifies the source client or is null. Concurrent
initializers cannot replace the chosen destination. It never imports the legacy
application's layout, and never copies another person's document.

### Instance personal document

`key: "view/personal"` is reserved for the host-bound instance document. It requires
instance scope, no `clientDeviceId`, an accepted effective view revision and
`viewRegistry: 1`. Validate against that effective manifest's personal schema before
commit: at most 32 KiB, ten successful writes per second per person and instance.
An upgrade preserves compatible values and resets incompatible fields to their
declared defaults. A schema/effective-revision race fails closed; it cannot commit
data validated against a different revision. Instance deletion purges its reserved
personal state and invalidates related cursors and receipts. Other clients and
agents never receive this person's values through shared view projections.

### Live updates

Subscriptions are connection-owned; unsubscribe cannot name another connection's
subscription. Send the acknowledged subscription's initial snapshot, then ordered
deltas for that exact admitted address. Snapshot and delta use the collection
channel convention: `subscriptionId`, nonnegative integer `seq`, and respectively
`snapshot` or `delta`. A row is `{ id: key, entry: Entry | null, revision,
requestId?, clientDeviceId? }`. Deleted values retain a null row and revision.
Only the owning person's authorized clients receive it. No global event exposes
personal values. A reconnect, gap, expiry or lost authority discards the old stream
and requires fresh authorization and a new snapshot; never silently reuse a stale
subscription ID.

### Errors and compatibility proof

Use the standard [error envelope and codes](../09-error-codes.md): malformed JSON,
oversized/deep values, unexpected selectors and invalid addresses are parameter
errors; authenticated authority failures are permission errors; unavailable
capabilities are unsupported methods; CAS failures carry structured conflict data.
Use `-32602` with `{ code: "invalid-params", path, reason }` for invalid input,
`-32602` with `{ code: "not-found" }` for inaccessible/missing resources,
`-32003` with `{ code: "forbidden", detail }` for a forbidden actor, and `-32005`
with `{ code: "conflict", current, reason, conflicts }` for CAS failure.
No new behavior is added to an existing method. Do not reinterpret a failed write
as success or fall back to mutating the legacy settings database.

The implementing draft must prove over real authenticated WSS: two clients for one
person see committed changes; a different person and an agent cannot read, list,
subscribe or replay them; layout initialization is isolated and atomic; conflicts,
delete/recreate, pagination, durable replay and reconnect work; and a legacy database
is byte-identical before and after the new operations. Restart an older daemon on
that legacy database. Tests use owned temporary databases only, never a live profile.

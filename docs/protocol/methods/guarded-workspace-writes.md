# Guarded workspace writes (prepared)

These are additive, unshipped contracts for new clients. Existing `file.write`,
`git.discard` and `git.agentCommit` keep their behavior. The removed
`git.commit` method stays removed. These additions require implementation and
real-writer WSS tests before a daemon advertises their exact integer capabilities.
Old clients and devices need no changes. No existing database migration is allowed:
any operation journal uses a separate database file under the daemon data directory.

## Discovery and authority

- `conditionalFileWrites: 1` gates `file.writeChecked` and `file.checkedWriteStatus`.
- `reviewedGitWrites: 1` gates all four reviewed Git methods below.
- Both appear in `client.hello.server.capabilities` and `system.capabilities`.
  Missing/other values mean unsupported; clients never fall back to an unchecked write.
- Calls carry `workspaceId` and optional `gitRootId`, resolved against the current
  authenticated workspace's registered roots. Unknown and foreign roots are the same
  invalid-params refusal. Primary and secondary roots have identical write guards.
- Existing transport, membership, person/agent and file-lock authority still apply.
  Recheck them at the writer, including a lock acquired after the review or UI preflight.
  A review is neither permission nor a transferable bearer credential.
- Paths are nonempty literal repository-relative UTF-8 strings. Arrays only; no CSV,
  trimming, whitespace splitting, globs, pathspec magic, directory recursion, absolute
  paths, `..`, or NUL. Preserve leading/trailing spaces and metacharacters in valid names.
  Reject symlinks, directory targets, submodules and unsupported modes explicitly;
  never follow a symlink or substitute another root after validation.

## `file.writeChecked`

Request:

```json
{"workspaceId":"ws-example","path":"notes.txt","content":"new text\n","precondition":{"kind":"sha256","value":"<64 lowercase hex digits>"},"requestId":"<unique id>"}
```

`gitRootId?` is optional. `precondition` is exactly one of:

- `{ "kind": "sha256", "value": "..." }`: the target must exist as a regular file
  whose raw bytes hash to this SHA-256. Hash bytes, not decoded/normalized text.
- `{ "kind": "missing" }`: exclusive creation; an existing file, directory or
  symlink refuses. Never truncate an existing target, including under a creation race.

`content` is UTF-8, capped at 1 MiB encoded bytes. The reply is
`{ ok: true, path, size, sha256, requestId }`; size counts encoded bytes. No implicit
parent-directory creation. Under a per-root mutation lock shared by daemon writers,
the writer rechecks authority and file locks, hashes the current raw bytes immediately
before publication, and replaces the target with a whole-file atomic rename. A hash
mismatch at that check changes nothing; readers never see a partially truncated write.
An uncooperative external writer racing between the final hash check and rename is
not detected and its change can be overwritten. Checked replacement is not
compare-and-swap against external writers.

Exclusive creation uses atomic no-replace publication: an existing target, including
one published by a competing external creator, is never replaced. If a platform cannot
provide that publication primitive, refuse exclusive creation without advertising support.

`file.checkedWriteStatus` accepts `{ workspaceId, gitRootId?, requestId }` and
returns `{ outcome: "applied" | "not-applied" | "uncertain", requestId, path?, sha256? }`.
It is read-only reconciliation for a lost `file.writeChecked` reply; never infer
not-applied merely because a journal entry is not found after a restart.

## Reviewed Git request flow

| Method | Request | Reply |
| --- | --- | --- |
| `git.reviewWrites` | workspaceId, gitRootId?, paths: string[] | `{ review }` |
| `git.discardReviewed` | workspaceId, gitRootId?, review, requestId | `{ outcome: "applied", requestId, paths }` |
| `git.commitReviewed` | workspaceId, gitRootId?, review, message, requestId | `{ outcome: "applied", requestId, hash, paths }` |
| `git.reviewedWriteStatus` | workspaceId, gitRootId?, requestId | `{ outcome: "applied" \| "not-applied" \| "uncertain", requestId, hash?, paths? }` |

A review is a versioned, daemon-authenticated descriptor containing canonical root
identity, HEAD identity (including unborn HEAD), index fingerprint, and selected paths'
reviewed HEAD/index/worktree identities, byte SHA-256 values, modes and existence.
It contains no file contents or secret local absolute paths. The writer rejects altered,
foreign, expired or unknown descriptors. The exact returned descriptor travels with the
write; a fresh status read or matching path membership cannot replace it. Its lifetime
is five minutes and it is bound to authenticated actor, workspace, root and daemon.
`paths` has 1–100 unique entries and descriptors fit the standard read reply budget.
Reviews support regular files and deletions only initially; unsupported cases refuse
rather than silently narrowing the selected set. A tracked rename requires both literal
old and new paths, not an inferred name from diff text.

Discard restores only the reviewed selected paths to the reviewed HEAD state, including
their index entries. A selected untracked regular file is deleted only if its reviewed
bytes/mode still match; no unselected file is removed. Commit records exactly the selected
reviewed worktree state (including reviewed deletions), with the reviewed HEAD as parent.
Unselected staged entries remain staged and are never swept into the commit. No push,
branch switch, hook-driven mutation or automatic retry is part of these operations.

Before any mutation, the writer validates the entire batch under the daemon's per-root
mutation lock: root/authority, HEAD, index, selected files' current byte hashes and active
agent locks. Any mismatch at this check refuses the entire batch with no write. Checks
in the UI or a separate read do not count. The lock serializes cooperating daemon writers;
uncooperative external Git/filesystem writers racing after the final check are not
detected and their changes can be overwritten. These operations do not provide
compare-and-swap against external writers or an atomic filesystem batch.

A batch whose application may already have begun cannot be called cancelled or
not-applied: record and return `uncertain`, keep its reconciliation record, and disable
automatic replay. A platform unable to enforce the stated daemon-writer boundary omits
the gate. Stronger external-writer detection is separate future hardening.

## Outcomes, retries and errors

`requestId` is actor/workspace/root/method/body-bound. Exact replay reconciles the same
operation under current authorization; changed-body reuse is invalid params. The separate
journal durably records intent before mutation and final outcome afterward, including
crash/restart recovery. An indeterminate record stays `uncertain` until authoritative
reconciliation; journal pruning must never make an old id reusable as a fresh write.
A lost reply is not proof that nothing happened. `git.reviewedWriteStatus` performs no
mutation. New clients never retry an unchecked legacy method to resolve uncertainty.

Use existing numeric codes with typed `error.data.code`:

- `-32602`: `invalid-path`, `invalid-precondition`, `unsupported-file-kind`, or
  `request-id-reused` (malformed input; no mutation).
- `-32003`: `forbidden` (current authority refused; disclose no foreign content).
- `-32005`: `stale-content`, `target-exists`, `file-locked`, `scope-changed`, or
  `review-expired`; `paths?` may identify only authorized affected paths. No mutation.
- `-32603`: `write-uncertain`, with requestId and reconciliation instructions when
  publication cannot be disproved. Do not return a synthetic success or claim rollback.

Existing documented success events remain invalidations, not receipts. They are emitted
only for confirmed writes and retain root identity. Failure never claims a commit event.

## Required proof before capability advertisement

Real WSS envelopes, current-authority denial and unsupported negotiation; byte-hash
mismatch; exclusive-create collision/race; literal spaces/commas/glob-like path names;
symlink and root replacement; primary/secondary/foreign roots; HEAD/index/content drift
before the final writer check; serialized competing daemon writers; whole-file replacement
and atomic no-replace creation publication;
a lock acquired between review and writer; unselected staged content; exact replay and
changed-body rejection; disconnect/restart before and after publication; uncertain
reconciliation; zero mutation after every precondition refusal. Tests use temporary
repositories and isolated journals, never a person's worktree or database.

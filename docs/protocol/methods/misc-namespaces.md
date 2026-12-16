> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.11 `crossWorkspace.*`, `primitive.*`, `specialist.*`, `repo.*` · §5.21 `rules.*` · §5.33 `repoConfig.*`.

Routing-only `workspaceId?` additions below are [prepared contract fields](../workspace-routing.md), optional on direct daemons and required for future forwarded workspace calls; existing scope and results are unchanged.

### 5.11 `crossWorkspace.*`, `primitive.*`, `specialist.*`, `repo.*`

| Method | Params | Result |
| --- | --- | --- |
| crossWorkspace.listSiblings | workspaceId (req), includeRetired?: boolean (default false, protocol 15.2) | sibling workspaces of the given workspace; retired workspaces only with `includeRetired: true` ([Retired workspaces](./workspace.md#retired-workspaces)). Siblings are workspaces with the same non-empty GitHub `repositoryOwner`/`repositoryName` (case-insensitive, trailing `.git` tolerated) OR an identical non-empty source `repositoryPath`; a caller with neither errors as not associated with a repository |
| crossWorkspace.readNote | targetWorkspaceId (req), noteId (req), startLine?: int, maxLines?: int, startOffset?: int *(bounded reads)* | `{ id, title, content, numberedContent, sourceWorkspaceId, sourceWorkspaceTitle, branch, lineCount }` for a note in a sibling, [lineage relative](#lineage-access), or (when `agentFeatures.crossWorkspaceSearch` is enabled and the caller workspace has no guest collaborators) any visible non-deleted, non-Assistant, non-home-record workspace; any other target is denied. Bounded: see "Bounded `crossWorkspace.readNote`" below |
| crossWorkspace.listNotes | targetWorkspaceId (req) | notes in a sibling, [lineage relative](#lineage-access), or (when `agentFeatures.crossWorkspaceSearch` is enabled and the caller workspace has no guest collaborators) any visible non-deleted, non-Assistant, non-home-record workspace; any other target is denied |
| primitive.addReference | noteId (req), semanticId (req), description (req), snapshot? | { ok, primitiveId, noteId } |
| primitive.addCli | noteId (req), command (req), description (req), workingDirectory? | { ok, primitiveId, noteId } |
| primitive.addPatch | noteId (req), filePath (req), diff (req), description (req) | { ok, primitiveId, noteId } |
| primitive.addAgentAction | noteId (req), agentId (req), goal (req), description (req) | { ok, primitiveId, noteId } |
| specialist.list | provider?, workspaceId?, includeProject?: boolean, projectOnly?: boolean *(additive; `server.capabilities.specialistProjectOnly: 1`)*, limit? (default and max 500), nextToken? *(paged — see [Catalog list pages](#catalog-list-pages))* | { specialists: SpecialistDef[], importDiagnostics?: ImportDiagnostic[], nextToken: string\|null } (user files override bundled; explicit project scope overrides user; `projectOnly: true` returns only project-tier specialists and project `importDiagnostics`) — each entry may carry the additive `resolvedModel`/`resolvedProvider` preview fields (below); `importDiagnostics` rides the first page only; unknown `provider` or invalid/conflicting flags → -32602 |
| specialist.get | id (req), workspacePath?, provider?, workspaceId? | { specialist: SpecialistDef } — resolved view, with the `resolvedModel`/`resolvedProvider` preview fields when applicable; -32602 if not found; unknown `provider` → -32602 |
| specialist.create | id (req), spec (req): SpecialistDef, workspacePath?, scope?: "project"\|"user" (default "user"), workspaceId? (routing for explicit project scope only) | { specialist: SpecialistDef } |
| specialist.edit | id (req), spec (req): SpecialistDef, workspacePath?, scope (req): "project"\|"user", workspaceId? (routing for explicit project scope only) | { specialist: SpecialistDef } |
| specialist.delete | id (req), scope (req): "project"\|"user", workspacePath?, workspaceId? (routing for explicit project scope only) | { success: true } — `bundled` definitions are read-only |
| repo.list | — (no workspaceId) | { repos: [...] } |
| repo.remove | path (req) — no workspaceId | { removed: bool } — deletes one known-repo registry entry; `false` when the path was not registered (not an error) |
| repo.warmCache *(v6.10)* | githubUrl (req) — no workspaceId | { started: true, owner, repo } — opportunistic **background** refresh of the daemon-managed repo cache (`.repo-cache/<owner>/<repo>`; [intent-hq/intentd#1105](https://github.com/intent-hq/intentd/pull/1105)): the RPC returns immediately while the fetch (the same `ensure_cached_repo` pipeline `workspace.create` hydrates from — fetch + prune + hard reset + recursive submodule sync, self-healing by re-clone; token resolution matching `workspace.create`) runs as a detached task. Deliberately **silent**: no `git:clone:*` frames and no events are emitted — the outcome is only logged daemon-side. **Global single-flight (never queued):** at most one opportunistic warm runs daemon-wide; a second call while one is in flight is rejected with `-32603` (`"repo cache warm already in flight for <owner>/<repo>"`) carrying machine-readable `error.data = { code: "warm-in-flight", owner, repo }` naming the repo currently being warmed, so clients key off `error.data.code` instead of prose. A missing/non-string `githubUrl`, a URL with no owner/repo pair, or an invalid owner/repo path segment (empty, `.`/`..`, leading `-`, separators) is `-32602` and never claims the single-flight slot, so a malformed URL can never block valid warms. **Never blocks `workspace.create`:** the create path is not gated by the in-flight flag — its cache ensure simply serializes behind an in-flight warm for the same repo on the existing per-repo cache lock |

#### Lineage access

*(Additive; `server.capabilities.workspaceLineage: 1`.)* A workspace's direct
[lineage relatives](./workspace.md#workspace-lineage) — its parent and its children —
pass the `crossWorkspace.readNote` / `crossWorkspace.listNotes` target check in any
repository, in both directions. So do its **lineage siblings**: the other children of
the same parent, while that parent is visible (it exists, is not deleted, is not the
virtual Assistant workspace or a home record, and the caller is a member of it). Siblings
of a deleted or invisible parent are not related. Siblings are readable but not
messageable: `send` accepts the parent and children only. Grandparents, cousins and other
workspaces are not relatives (they still pass the note reads when they share the
repository). The caller must be a member of the target, and an id that names no visible
workspace is denied as for any non-sibling. Lineage access is off while the caller's
workspace has guest collaborators (agents act for the owner, so a guest must not reach a
relative through them): lineage reads and sends then fail with `-32003` (forbidden);
same-repository sibling reads are unchanged. `crossWorkspace.listSiblings` is unchanged:
it lists same-repository siblings, not lineage siblings.

Agents also get three binding-only `ws.crossWorkspace` methods (no wire method; they
reuse the Assistant's agent reads and send) that accept lineage relatives. The two reads
also accept lineage siblings and the caller's own workspace (it can already read its own
agents); `send` accepts neither:

- `listAgents(targetWorkspaceId, { includeCompleted? }?)` → `{ workspaceId, workspaceTitle, agents }`:
  the target's top-level and delegated agents (`{ id, name, status, parentAgentId?, taskNoteId?, lastActivity? }`).
- `readConversation(targetWorkspaceId, agentId, { lastN?, startTurn?, endTurn?, includeToolCalls? }?)`
  → the same result as `ws.app.agents.readConversation`.
- `send(targetWorkspaceId, agentId, message, priority?)` → `{ ok, agentId, agentName, workspaceId, ...sendOutcome }`:
  queues (`"queue"`, default) or interrupts (`"interrupt"`) like `ws.agent.send`, with the
  same one-pending-message-per-target refusal (no `replacePending`); the delivery is not
  cancelled by an eval timeout, and the result carries a `messageId`. The
  recipient sees an agent-origin message attributed to the sending agent and its
  workspace: `messageMetadata` `{ type: "lineage_message", fromAgentId,
  fromAgentName: "<agent>, workspace <workspaceId> \"<title>\"", fromWorkspaceId,
  senderVerified: true }`. With `server.capabilities.lineageSenderVerified: 1` only the
  daemon can stamp this type, `fromWorkspaceId` and `senderVerified`
  ([lineage sender capability](client-hello.md#lineage-sender-capability)).

A non-relative target (for `send`, a sibling too), an agent that is not in the target
workspace, or a target the caller cannot see fails with a not-found error naming the
lineage rule. When `agentFeatures.crossWorkspaceSearch` (§5.12, default `false`) is
enabled and the caller's workspace has no guest collaborators, the read-only bindings
(`search`, `listNotes`, `readNote`, `listAgents`, `readConversation`) also accept any
membership-visible non-deleted, non-Assistant, non-home-record workspace in any
repository (`search` adds `repository` and `repositoryPath` to match rows and works even
without a caller repository identity), while `send` remains restricted to direct parent
and child lineage relatives. `send` to a deleted
agent, or from a caller that is not an active agent of this workspace, is an invalid-params
error. `ws.workspace.details()`
adds `parent` (`{ id, title, status, link, markdownLink }` or `null`), `children` (an
array of the same shape, oldest first) and `siblings` (the parent's other children, same
shape, oldest first; empty when the parent is absent or not visible). Deleted relatives,
and siblings the caller is not a member of, are left out.

**Bounded `crossWorkspace.readNote`** *(behaviour change; bounded reads, see §5.2 "Bounded note and comment reads")*. Every read
fits the 500 KiB read payload budget. `content` and `numberedContent` carry a window of the
note's lines (split on `\n`, numbered from 1 like `ws.note.read` and `note.editLines`):
from `startLine` (default 1; resumed at byte `startOffset` of that line when given), at
most `maxLines` lines (default: as many as fit), and
together at most 480,000 JSON-escaped bytes. `lineCount` is always the note's total line
count.

- A note that fits, read without `startLine` / `maxLines` / `startOffset`, answers exactly as before
  (no page fields).
- Otherwise the reply adds `startLine` and `endLine` (the served lines), `truncated`
  (`true` when the page is less than the whole note), `nextStartLine` (the
  `startLine` to read the next page, or `null` at the end) and `nextStartOffset`.
- A line larger than the budget is served in pieces. The page ends inside the line:
  `nextStartLine` is that same line and `nextStartOffset` is the UTF-8 byte offset
  (always on a character boundary) where the rest begins; pass both as `startLine` /
  `startOffset`. `nextStartOffset` is `null` when the page ends at a line end. A page
  read with a `startOffset` echoes it as `startOffset`, and its `numberedContent`
  repeats the line's number.
- Following the cursor rebuilds the note byte for byte: append a page that carries
  `startOffset` directly to the previous page's `content`; join any other page with `\n`.
- `startLine` / `maxLines` / `startOffset` that are not positive integers are `-32602`
  (`<name> must be a positive integer`); a `startLine` past the last line is `-32602`
  (`startLine (<n>) exceeds total lines in note (<total>)`); a `startOffset` that is not
  a character boundary strictly inside the start line is `-32602`
  (`startOffset (<n>) is not a character boundary inside the start line (<len> bytes)`).

```json
// → request — `provider` is the optional resolution context for the preview fields
{ "jsonrpc":"2.0","id":50,"method":"specialist.list","params":{ "provider":"codex" } }
// ← response — resolvedModel/resolvedProvider omitted when the provider CLI default applies
{ "jsonrpc":"2.0","id":50,"result":{ "specialists": [
  { "id":"developer","name":"Developer","description":"...","source":"bundled",
    "reasoningEffort":"high",
    "resolvedModel":"gpt-5.3-codex","resolvedProvider":"codex" } ] } }
```

#### Catalog list pages

**Behaviour change (bounded reads, advertised in the [`client.hello`](./client-hello.md) server capabilities).** `specialist.list`,
`rules.list` and `skill.list` return one **page** of their catalog, sized so no
reply exceeds the 500 KiB read budget (512,000 bytes). Before this change they
returned the whole catalog. A catalog that fits in one page is still returned
whole, with `nextToken: null`.

- `limit?` — rows per page, clamped into `[1, 500]`; default **500** (the maximum).
- **Byte budget** — a page also ends before the row that would take the serialized
  result past **480,000 bytes**, so the frame stays under 512,000. Every page holds
  at least one row.
- `nextToken?` — the opaque token from the previous page; `nextToken: null` marks
  the end. A token is scoped to its method and resource (the workspace for
  `rules.list` and `skill.list`); a malformed token or one from another method or
  resource is `-32602`. Tokens are offsets into the current catalog: a catalog that
  changes between pages can skip or repeat rows, so refetch from the first page on
  the method's changed event.
- **Reply shapes** — `specialist.list` adds `nextToken` and sends
  `importDiagnostics` on the first page only; `rules.list` adds a top-level
  `nextToken` and pages `RuleSet.rules`. `skill.list` keeps its bare array (the
  first page, with no token) when called without paging params; send `limit` or
  `nextToken` to get `{ skills, nextToken }` and continue.
- **Oversized row** — a row that alone is larger than the byte budget is sent
  without its body: the field is removed and replaced with `<field>Omitted: true`
  and `<field>Bytes` (UTF-8 length). The body field is `behaviorPrompt` (and
  `prompt`) for `specialist.list`, `content` for `rules.list`, and `description`
  for `skill.list`. An oversized `specialist.list` row also drops its `bundled`
  baseline and sets `bundledOmitted: true`. Read a specialist body with
  `specialist.get`; a rule file at its `path`.
- **Clients** — follow `nextToken` until it is `null` (send `limit` on
  `skill.list`). A daemon that does not advertise bounded reads ignores both params and returns
  the whole catalog without a token, so the same loop works against both. Older
  clients that do not page see only the first page of a large catalog.

**`specialist.*` full CRUD.** Beyond `specialist.list`, the namespace carries
`get` / `create` / `edit` / `delete`. Definitions resolve in **3 tiers** — **project**
(`.intent/specialists/`) overrides **user** (`~/.intent/specialists/`) overrides **bundled** — and
`scope` selects which tier a write targets (`bundled` is read-only). On the wire,
`specialist.list` defaults to user/bundled definitions; `specialist.get` can
resolve the project tier when given `workspacePath`. On list, `workspaceId`
alone remains routing-only. The additive `includeProject: true` opts into the
project catalog and requires a valid `workspaceId`: the daemon resolves its stored
root (`path`, then `worktreePath`, then `repositoryPath`, skipping empty values).
A workspace without a root adds no project tier. List ignores caller-supplied
`workspacePath`, including with this opt-in. Absent, `null`, or `false`
`includeProject` preserves global behavior; other types are `-32602`, as are a
missing or unknown workspace for `includeProject: true`.

The additive `projectOnly: true` (advertised by
`server.capabilities.specialistProjectOnly: 1` in
[`client.hello`](./client-hello.md) and `system.capabilities`) narrows the
response to project-tier definitions (`source: "project"`) and project-tier
`importDiagnostics` (`source: "project"`, omitted when empty) for the given
`workspaceId`, so clients can cache the global user+bundled catalog once per
connection and fetch only per-workspace project overrides on cold workspace
mounts. It requires a valid `workspaceId` (missing, unknown, or non-member
workspace → `-32602`), resolves the workspace's stored root the same way as
`includeProject: true`, ignores caller-supplied `workspacePath`, and returns
`{ specialists: [], nextToken: null }` when the workspace has no root (parameter
validation — including unknown `provider` and invalid/mismatched `nextToken` —
still runs and returns `-32602`). Absent, `null`, or `false` `projectOnly`
preserves existing behavior; non-boolean values and the conflicting combination
`projectOnly: true` with `includeProject: false` return `-32602`
(`projectOnly: true` with `includeProject: true`, `null`, or omitted is
accepted). Returned project definitions still fold inherited fields from
bundled/user tiers, carry `bundled` baselines and
`resolvedModel`/`resolvedProvider` preview fields, evaluate `missingSkills` on
project Claude imports against the workspace's full skill scope (user + project
skills), exclude the retired `ralph`, and exclude project Claude imports
shadowed by any bundled/user/project native specialist or native alias (emitting
project-tier `shadowed` diagnostics). Because output is restricted to
`source: "project"` rows and diagnostics, `projectOnly: true` omits
`source: "user"` `shadowed` diagnostics when a project specialist, project
native alias, or project Claude import shadows a user Claude import — clients
merging a cached global catalog with `projectOnly: true` apply
`project > user > bundled` precedence and native-alias shadowing locally. It
likewise omits user-tier rows whose workspace-scoped resolution differs from the
global catalog (for example, a user Claude import un-shadowed by a project
override clearing a lower-tier alias, or whose `missingSkills` is satisfied by a
project skill); callers needing exact full-catalog parity for those cases use
`includeProject: true`. Existing `limit` / `nextToken` pagination and byte
budgets apply unchanged. Older daemons without `specialistProjectOnly: 1` ignore
`projectOnly`, so clients must fall back to `includeProject: true`.

`create`/`edit` take a full `spec` body. Malformed params → `-32602`; deleting a
non-existent or `bundled` definition → `-32602`.

For a guest, a project path passed to `specialist.get` (or directly to the list
service, including `projectOnly: true`) must match a checkout or registered git
root of a currently admitted workspace; unrelated paths are refused with `-32003`
before loading definitions. The check uses the existing repository-path
membership rules, including canonical path comparison. Host members retain their
existing host execution authority. Omitting the path preserves the global
user/bundled catalog for standard `list`/`get`, and returns an empty list for
`projectOnly: true`. Specialist mutations remain administrator-only at both the
transport and direct service boundaries.


**Base-tier replacement mode (`INTENTD_SPECIALISTS_DIR` / `intentd serve --specialists-dir`).**
The effective `specialists.dir` setting (§5.12 — the `INTENTD_SPECIALISTS_DIR` startup pin, else
a hand-written `[specialists] dir` in config.toml; the `--specialists-dir` serve flag folds into
the env var pre-runtime, so the flag wins over an inherited env value, and an empty value counts
as unset — no replacement) wholesale-**replaces** the base tier: the embedded bundle and the
on-disk bundled `resources/specialists/` directory are both excluded, and the named directory
becomes the sole base (`bundled`, read-only) tier — shipped ids (`developer`, `pr-reviewer`, …)
resolve only when present there or in the user/project tiers, which fold on top **unchanged**
(same precedence, inherit-on-omit folds, and file watching as below; the replacement directory
itself is static and unwatched, like the bundled tier it replaces). A missing or empty
replacement directory yields an empty base tier. A startup-pinned replacement holds for the
process lifetime, and session bundle pins never bypass a replacement: session-scoped resolution
never resurrects shipped bundles the operator excluded.

- **SpecialistDef** — `{ id, name, description, codingAgent?, model?, reasoningEffort?,
  roleReminder?, agentType?, role?, icon?, prompt?, hidden?: boolean,
  modelOptions?: [{ model, hint, reasoningEffort? }], teamAgents?: [string],
  aliases?: [string], importedFrom?: "claude-code", unsupportedFields?: [string],
  requiredSkills?: [string], missingSkills?: [string],
  source: "project"|"user"|"bundled", path?, resolvedModel?, resolvedProvider?,
  bundled?: SpecialistBaseline, bundledOmitted?: true }`. The optional
  scalars (`codingAgent`, `model`, `reasoningEffort`, `roleReminder`, `agentType`, `role`,
  `icon`) are first-class **string** fields on the wire, not
  frontmatter-only: `list`/`get` emit each one when its resolved value is non-empty, and
  `create`/`edit` accept them in `spec` (they are written to the file's frontmatter). On
  `list`/`get`, `source` is the **winning** tier and `path?` the file it resolved from (omitted
  for `bundled`); on `create`/`edit` the body carries the authored fields and `scope` chooses the
  target tier.
- **`bundled?` baseline (additive)** — `SpecialistBaseline` is `{ name, description,
  behaviorPrompt, roleReminder?, reasoningEffort?, modelOptions? }`: the resolved
  **base-tier** (`bundled`) definition of the same id, read from the embedded bundle and
  bundled directory, or from the replacement directory in replacement mode. `specialist.list`
  and `specialist.get` emit it on a `user` or `project` Intent definition whose id also
  resolves in the base tier, so a client can tell whether an override still matches its
  built-in without its own copy of the bundle. It never carries `model` or `codingAgent`;
  the optional fields are omitted when empty, as on `SpecialistDef`. It is absent on
  `bundled` rows, Claude imports, and ids with no base definition. `create`/`edit` ignore it.
  The Assistant's `ws.app.specialists.list`/`get` omit it.
- **Claude agent discovery (additive)** — user agents in `~/.claude/agents/` and
  project agents in `<workspace>/.claude/agents/` are available as read-only
  specialist definitions. A non-empty `CLAUDE_CONFIG_DIR` in the daemon's environment
  replaces the user `.claude` root for both agents and skills; it does not change
  the project root. Discovery uses the daemon host's filesystem, not another
  connected desktop's files. Global `specialist.list` includes the user imports;
  explicit `specialist.list` with `includeProject: true`, workspace-aware resolution,
  delegation catalogs, and `specialist.get` with `workspacePath` also include project
  imports; `specialist.list` with `projectOnly: true` returns only project-tier
  definitions and project diagnostics. Routing-only `workspaceId` retains its existing meaning. Intent
  definitions, including bundled definitions and their effective aliases, take
  precedence over imports. An import whose id matches an Intent alias is excluded
  with a `shadowed` diagnostic; listing, lookup, and launch use the same rule.
  Explicit native canonical ids still win over native aliases. Clearing an alias
  in a higher Intent tier releases its name for imports in that scope.
  Project Claude definitions take precedence over user
  Claude definitions. Imports do not supply inherited fields to Intent overrides.
  Files are Markdown with YAML frontmatter; `name` supplies the specialist id and
  name, `description` the description, and the body the prompt. `codingAgent` is
  `claude-code`; a bare `model` is preserved, while `inherit` or an empty model
  leaves model selection to the existing default resolver. A `skills` string array
  adds instructions to load those named skills through the available skills catalog;
  it does not preload their contents. The trimmed, deduplicated names are exposed as
  `requiredSkills` in declaration order. `missingSkills` lists names that the same
  scope's skill discovery cannot load; both fields are omitted when empty. Creation,
  delegation, and specialist updates check the actual launch workspace and reject
  unavailable required skills with `-32602`, before persisting a session. A global
  list can report a missing skill that exists in a later launch's project scope.
  Clients refresh dependency information after `skills:changed`; fresh reads also
  detect repairs, removals and normal skill-name precedence. Claude's
  presentation-only `color` is ignored.
  `importedFrom: "claude-code"` identifies an import, `source` remains `user` or
  `project`, `path` points to the original file, and `isCustomized` is false.
  Unsupported frontmatter keys, including tool restrictions, permission modes,
  hooks, memory, isolation, and MCP configuration, are listed in sorted
  `unsupportedFields` (omitted when empty). These definitions remain discoverable,
  but creation/delegation and specialist updates reject them with `-32602` naming
  the fields, before creating a session. Invalid model/skills values are also
  reported there. Malformed YAML, missing required name/description, invalid ids,
  unreadable files, and broken links are skipped with import diagnostics. Native provider subagents stay
  disabled: imports run through Intent delegation.
  Imported definitions reject `specialist.edit` and `specialist.delete` with
  `-32602` and a read-only explanation. `specialist.create` may create an explicit
  Intent override of the same id; deleting that override reveals the import again.
  None of these operations modifies the original Claude file.
  Discovery follows linked roots, subdirectories, and Markdown files, deduplicates
  canonical paths, and stops cycles. Each root is bounded to depth 8, 256 directories,
  512 Markdown files, 4096 entries, 1 MiB per file, and 32 MiB of file content.
  Raw bytes count toward the total even if decoding or parsing fails.
  Same-name definitions within a root use the first encountered file after sorting
  each directory by name.
  A directory that exceeds the remaining entry budget is skipped as a whole, rather
  than selecting an arbitrary subset from filesystem enumeration. A previously
  visited canonical directory can be revisited with a larger remaining depth budget.
  Canonical directories and link parents outside the ordinary tier event stream
  use supplemental non-recursive watches, so external target edits and link
  replacements refresh the affected specialist set. User targets share one set
  of subscriptions across workspaces. Project tiers reuse the workspace stream,
  including creation or replacement of a tier's ancestor folder.
- **Import diagnostics (additive)** — catalog responses include `importDiagnostics`
  only when non-empty. Each `ImportDiagnostic` is `{ path, source: "user"|"project",
  code, message, isDirectory?: boolean, specialistId?, winnerPath? }`. Codes are `invalid`, `unreadable`,
  `broken-link`, `too-large`, `shadowed`, and `scan-limit`. `message` explains the
  reason and corrective action; `path` identifies the source definition or folder.
  `isDirectory: true` marks an existing folder target for Open; absent/false uses
  the file action. A `scan-limit` can identify either kind of target.
  A `shadowed` entry names the losing `specialistId` and, when file-backed, the
  `winnerPath`. Normal missing roots and duplicate aliases of the same canonical
  file do not produce warnings. Diagnostics are capped at 128 entries; the final
  entry reports omitted problems when the cap is reached. Correcting a file clears
  its diagnostic on the next discovery; changes to diagnostics participate in the
  `specialists:changed` fingerprint. Skipped files never appear as launchable agents.
- **`modelTier` is retired** (tolerated-and-ignored): a `modelTier` in a `create`/`edit` `spec` or
  in an existing file's frontmatter never errors, but the key is stripped on parse — never
  echoed by `list`/`get`, never written by `create`/`edit` (an existing frontmatter line is
  dropped on the file's next rewrite) — and never participates in model resolution (§5.5).
- **`resolvedModel?` / `resolvedProvider?` (additive preview, [intent-hq/intentd#852](https://github.com/intent-hq/intentd/pull/852))** —
  on `list`/`get` only, the daemon decorates each definition with the model a **no-model
  `agent.create`** for that specialist would actually pin, computed by the same daemon-side
  resolver as agent creation (§5.5 "Creation-time default-model resolution", steps 2–5 — a
  preview has no client-picked model, so step 1 never applies). The optional `provider`
  request param supplies the resolution context: absent/empty defaults to the
  settings-derived default provider (`model.defaultProvider`, §5.12 — [intent-hq/intentd#1648](https://github.com/intent-hq/intentd/pull/1648); unset means
  no preview provider and no positional fallback, [intent-hq/monorepo#3044](https://github.com/intent-hq/monorepo/issues/3044) — [intent-hq/intentd#922](https://github.com/intent-hq/intentd/pull/922));
  an unknown id is rejected with `-32602` (`unknown provider: <p>`) on both
  methods. **Both fields are omitted** (never `null`) when resolution falls to the provider
  CLI default — clients render "Provider default". A specialist with no model config
  previews the user's `model.providerDefaults` / `model.default` settings chain (the
  quick-action model settings never participate,
  [intent-hq/monorepo#1729](https://github.com/intent-hq/monorepo/issues/1729)). Over the WSS router,
  `specialist.list` previews the global catalog unless `includeProject: true` or
  `projectOnly: true` selects the stored workspace root as above; `specialist.get` passes its `workspacePath?`
  through the project-path permission check to the resolver.
- **`hidden?`** — optional boolean sourced from `hidden:` in the specialist file's
  frontmatter and **inherited across tiers**: a definition resolves `hidden: true` when any
  lower tier (down to the embedded bundled floor) sets `hidden: true`, unless a higher tier
  **explicitly** sets `hidden: false` — a file that omits the key inherits the lower tiers'
  effective value. Emitted on `list`/`get` only when the resolved value is true (absent ⇒ not
  hidden). On `create`/`edit` an explicit `hidden: true`/`false` is written verbatim and an
  omitted `hidden` writes no key (the resolved value then inherits); explicit `hidden: false`
  in a user/project file is the opt-out that unhides.
  Hidden specialists stay in `list`/`get` results — clients filter them out of
  specialist pickers while keeping them visible on editing surfaces (e.g. Settings → AI
  Behavior). The bundled `chief-of-staff` is flagged hidden.
- **Config scalars (`codingAgent` / `model` / `reasoningEffort` / `agentType` / `role` /
  `icon`)** — the six
  optional config frontmatter scalars follow the same **inherit-on-omit** fold as `hidden`, each key
  independently, across the tiers (embedded bundled floor → bundled dir → user → project): a
  file that omits the key inherits the lower tiers' effective value, and an explicit non-empty
  value in a higher tier overrides it. An explicit **empty string** (`""`) clears the inherited
  value — the string analogue of `hidden: false` — and `create`/`edit` write `key: ""` verbatim
  so the explicit clear round-trips losslessly. A bare `key:` with no value (YAML `null`) is
  parsed as an explicit empty string — the frontmatter parser takes the trimmed text after the
  colon — so it **clears** exactly like `key: ""` (it is neither an omit nor an error).
  `roleReminder` intentionally stays
  **winner-takes-all** (not inherited): it is coupled to the prompt body (itself
  winner-takes-all), so the derive-from-body fallback remains correct when a higher tier
  rewrites the body.
  `reasoningEffort` is the specialist's default reasoning level (§5.5) — stored as-is, no
  vocabulary validation at this seam; it is the frontmatter rung of the delegation
  reasoning-effort resolution below. `role` and `icon` are the picker-metadata scalars
  (below) — they follow this fold verbatim, with `role` additionally enum-validated on write
  and read-normalized.
- **`modelOptions?` (additive, [intent-hq/intentd#900](https://github.com/intent-hq/intentd/pull/900) /
  [intent-hq/intentd#908](https://github.com/intent-hq/intentd/pull/908))** — the ordered list of **delegation
  model options** a specialist's author suggests: `[{ provider?, model, hint, reasoningEffort? }]` entries where `model` is a **bare** model
  id ([intent-hq/intentd#1647](https://github.com/intent-hq/intentd/pull/1647)): specialist create/edit writes reject a compound `provider:model` value with
  `-32602` naming the offending entry (`modelOptions[<i>].model`), while legacy compound ids
  already stored in frontmatter still split on read into the `(provider, model)` pair — the
  stored prefix winning over an entry-level `provider` field ([intent-hq/intentd#1654](https://github.com/intent-hq/intentd/pull/1654)) — and `hint` is the author's
  free-text guidance for choosing that option (`""` when none was given). Carried additively on
  `specialist.get`/`list`/`create`/`edit` — emitted when the resolved list is non-empty, omitted
  otherwise (never `null`/`[]` on the wire) — and accepted in `create`/`edit` `spec` bodies. In
  the file it is a frontmatter scalar encoded as a **single-line JSON array**
  (`modelOptions: [{"provider":"opencode","model":"kimi-k3","hint":"cheap"}]`) so it fits the line-based
  frontmatter parser and round-trips parse→write→parse losslessly. Resolution follows the same
  3-tier **inherit-on-omit** fold as the config scalars above, with **`[]` as the explicit
  clear** (the array analogue of `key: ""`): an omitted key inherits the lower tiers' effective
  list, an explicit `[]` clears it, and a non-empty list overrides **wholesale** — entries never
  merge across tiers. Reads are **lenient** (files are never rejected): an unparseable scalar or
  a non-array is treated as an omitted key (inherits), and unusable entries — non-objects, or no
  non-empty string `model` — are skipped individually (a non-string `hint` alone does not make
  an entry unusable on read — it is coerced to `""`); only a **literal `[]`** clears — a
  non-empty array whose entries are ALL unusable is treated as omitted (falls through to
  inheritance), so one bad hand-authored entry never silently drops an inherited list. Writes
  are **strict**: `create`/`edit` validate the `spec` value before writing — it must be a JSON
  array of objects, each with a non-empty string `model`; `hint` must be a string when present
  (defaults to `""`), and `reasoningEffort` must be a string when present — and any invalid
  shape → `-32602` with nothing written. An entry's optional `reasoningEffort` is the effort
  level that option implies; it is carried only when non-empty (omitted otherwise) and is
  rendered in the injected docs block as `effort: <level>` inside the option's parenthetical.
  The list adds
  **no resolver step** (§5.5 "Creation-time default-model resolution"): it is advisory — the
  daemon injects each visible specialist's options into the delegating agent's `workspace_api`
  tool description (the `ws.agent.delegate` docs), and the delegating agent passes its pick as
  the explicit `model` param (resolution step 1).
- **Picker metadata (`role?` / `teamAgents?` / `icon?`) (additive,
  [intent-hq/intentd#1477](https://github.com/intent-hq/intentd/pull/1477))** —
  metadata for client specialist pickers; none of the three fields is ever consulted at
  delegation time.
  - **`role?`** — the picker-orchestration enum: `"orchestrator"` (powers the team-mode card)
    or `"internal"` (excluded from the New Workspace modal's **single-agent** picker only);
    absent ⇒ a standard pickable specialist. An inherited config scalar (the fold above:
    omit inherits, explicit `""` clears). Writes are **strict**: `create`/`edit` reject any
    value other than `"orchestrator"`, `"internal"`, or `""` (including non-strings) with
    `-32602`. Reads are **lenient**: an out-of-enum on-disk value is normalized to an
    **omitted** key (which inherits), like an unparseable `teamAgents` — `list`/`get` never
    serve a value the strict write validation would reject when a client echoes the def back.
    `"orchestrator"` applies the spawn-time file-editing tool restrictions, captured
    in the session's `specialistIsOrchestrator` metadata. Older sessions retain
    their captured role and harness-pinned defaults.
  - **`icon?`** — names a client-side avatar design. An inherited config scalar (omit
    inherits, explicit `""` clears). Icon names are free-form — no enum — but `create`/`edit`
    reject a non-string value with `-32602`.
  - **`teamAgents?`** — the orchestrator's **advisory team roster**: the specialist ids it
    delegates to, used by clients to render the team-mode card; never enforced at delegation
    time. On the wire it is an array of non-empty (non-whitespace) strings — `create`/`edit`
    reject any other shape with `-32602` — emitted on `list`/`get` only when the resolved
    list is non-empty (never `null`/`[]`). In the file it follows the `modelOptions` pattern:
    a frontmatter scalar encoded as a **single-line JSON array**
    (`teamAgents: ["implementor","verifier"]`), resolving through the same 3-tier
    inherit-on-omit fold with **`[]` as the explicit clear** — an omitted key inherits, a
    non-empty list overrides **wholesale** (entries never merge across tiers). Reads are
    **lenient** (files are never rejected): an unparseable scalar or a non-array is treated
    as an omitted key (inherits), unusable entries (non-strings, empty strings) are skipped
    individually, and only a **literal `[]`** clears — a non-empty array whose entries are
    ALL unusable is treated as omitted, so one bad hand-authored entry never silently drops
    an inherited list.
  - The v1.1 bundled specialists seed the metadata: `spec-writer` carries
    `role: "orchestrator"` + `teamAgents: ["implementor","verifier"]`,
    `implementor`/`verifier` carry `role: "internal"`, and every bundled file names an
    `icon`. The picker/routing-metadata keys (including `aliases`, below) are the only
    frontmatter allowed to diverge between the v1 and v1.1 bundled copies (the goldens pin
    every other key to its v1 value).
    Harness 3.8 no longer bundles `spec-writer` (Coordinator/Lead), `implementor`,
    or `verifier`. Neither `coordinator` nor `lead` resolves from the current
    bundled tier. Omit `specialist` when delegating to create a general agent.
    Historical bundles and user/project definitions remain available in their
    existing scopes.
    Harness 3.9 adds the bundled `product-manager` specialist (standard role,
    `icon: "coordinator"`).
- **Specialist aliases (`aliases?`) (additive,
  [intent-hq/intentd#1488](https://github.com/intent-hq/intentd/pull/1488))** — a
  specialist's alternate ids: spawn/delegation callers may address the specialist by any
  listed alias, and resolution maps the alias to the claiming (canonical) definition. On the
  wire and in the file `aliases` follows the `teamAgents` contract exactly: an array of
  non-empty (non-whitespace) strings — `create`/`edit` reject any other shape with `-32602`
  — encoded in frontmatter as a **single-line JSON array** (`aliases: ["coordinator"]`),
  resolving through the same 3-tier inherit-on-omit fold (omit inherits, literal `[]`
  clears, a non-empty list overrides wholesale) with the same lenient reads.
  - **Resolution order** — direct id lookup always runs first; the alias scan only runs on
    a miss, so a **canonical id always beats an alias** with the same spelling. When
    multiple specialists claim the same alias, the **lexicographically smallest canonical
    id** wins (deterministic ascending-id catalog scan). The resolved def is the canonical
    specialist's — its `id` carries the canonical id, never the alias — so `specialist.get`
    on an alias serves the canonical resolved view.
  - **Canonical-id persistence** — `agent.create` (and the seams that funnel through it:
    `agent.delegate`, `agent.wakeOrCreate`, and `workspace.create`'s `initialAgent`, §5.1)
    canonicalizes an alias **before** any downstream resolution runs: display-name
    derivation, model/effort resolution, and the frozen prompt snapshot all see the
    canonical id, and the session persists it — `metadata.specialist` carries
    `"spec-writer"` when the caller spawned with `"coordinator"`, never the alias.
    `agent.update`'s `specialist` change runs the same rewrite, so the invariant holds on
    the update seam too — a wire client cannot persist an alias into
    `metadata.specialist`. Unknown specialist ids are rejected with `-32602` at every
    spawn/update seam (monorepo#3497 — the alias feature initially left them passing
    through verbatim); see "Specialist validation (strict)" on `agent.create` (§5.5).
  - The v1.1 bundled `spec-writer` claims `aliases: ["coordinator"]` (the v1 bundle stays
    frozen), so `coordinator` resolves as a specialist id everywhere specialists are
    accepted.
- **Delegation reasoning-effort resolution (additive)** — `agent.delegate` and
  `agent.wakeOrCreate`'s create branch resolve the child's `reasoningEffort` (§5.5) in this
  order: (1) the caller's explicit `reasoningEffort` param — an empty/whitespace-only value is
  an explicit clear and does **not** fall through; (2) the `reasoningEffort` of the chosen
  specialist model option whose `model` matches the resolved model; (3) the specialist's
  `reasoningEffort` frontmatter scalar; (4) the settings `model.defaultReasoningEffort`
  (§5.12), applied only when the session's model itself resolved from the settings chain;
  (5) unset. The resolved level is then **validated
  against cached-catalog evidence**: when the resolved model has a non-empty `effortLevels`
  list in the daemon's cached model catalog (§5.30 — read-only, never a live probe), a level
  outside that list is rejected with `-32602` naming the valid values, before any side effect
  (no child session is created). Matching is case-insensitive and the caller's spelling is
  what persists. With **no evidence** — no resolved model, no cached row, or a row that
  declares no `effortLevels` — the value passes through unvalidated, mirroring the
  bare-model ownership guard's "absence of evidence is not a mismatch" rule (§5.5). The
  settings rung (4) is the one exception to the rejection: a level the resolved model provably
  does not support is **dropped with a daemon warn log** rather than rejected — only
  caller-supplied and specialist-derived levels raise `-32602`.
  `agent.create` walks the **same chain** against its own resolved model (§5.5
  "Creation-time reasoning-effort resolution"): its `reasoningEffort` param is step (1), a
  `specialistId` it names supplies steps (2)–(3), and the settings default is step (4) — the
  delegate / wakeOrCreate seams simply pre-resolve (2)–(3) and hand the result down as the
  param, so the rungs are resolved exactly once.
- The daemon watches the user (`~/.intent/specialists/`) and project
  (`<workspace>/.intent/specialists/`) tiers (using `notify` watchers, the same infrastructure as
  workspace `file:changed` events); when a specialist file is created/modified/deleted under a
  watched tier, the daemon re-resolves the specialist set for the affected workspace(s) (user-tier
  changes affect all open workspaces; project-tier changes are workspace-scoped), compares the
  newly-resolved set against the cached specialist set, and emits `specialists:changed` (§6.5) only
  if the resolved set actually changed (500ms debounce per workspace). The bundled tier (including
  its compile-time embedded floor) is static and unwatched. Clients should re-fetch via
  `specialist.list` on the event to refresh the specialist roster.

```json
// → request — author a project-scoped specialist
{ "jsonrpc":"2.0","id":51,"method":"specialist.create",
  "params":{ "id":"reviewer","scope":"project",
    "spec":{ "id":"reviewer","name":"Reviewer","description":"Reviews diffs",
      "model":"opus4.5","prompt":"You review code changes…" } } }
// ← response
{ "jsonrpc":"2.0","id":51,"result":{ "specialist":{
  "id":"reviewer","name":"Reviewer","description":"Reviews diffs","model":"opus4.5",
  "source":"project","path":".intent/specialists/reviewer.md" } } }
```

### 5.21 `rules.*`

The backend owns prompt **rules**: the workspace rule files
(`AGENTS.md` / `CLAUDE.md` / `.augment/guidelines.md` / `.augment/rules/*.md`), specialization
rules attached to a specialist, and **user-rule overrides** persisted by the daemon. `list`/`get`
are reads; `update` is the UI-invoked op that edits the **user-override** content. Assembling these
into an agent's system prompt (the **injection pipeline**) runs **internally** as agents start —
there is no wire method for it (§6.8). Every method requires `workspaceId` except where noted.

Within that internal pipeline the **per-agent-type specialization** layer is **not settings-only**:
it resolves through a **3-tier fallback** (highest priority first) — the `endUserRules`
**user-settings override** (edited via `rules.update`) **>** the **workspace file**
`.augment/agent-rules/{agentType}.md` **>** the compiled-in **bundled built-in** template — so a
workspace rule file and a bundled default both back the per-agent-type key when no settings override
exists. The composition (with the agent-id alias map and the utility/background-agent
special-cases) remains internal — no method or shape changes.

| Method | Params | Result |
| --- | --- | --- |
| rules.list | workspaceId?, limit? (default and max 500), nextToken? *(paged — see [Catalog list pages](#catalog-list-pages))* | { rules: RuleSet, nextToken: string\|null } — one page of the rule sources for the workspace (or global when omitted); the page applies to `RuleSet.rules` |
| rules.get | workspaceId (req), ruleType (req): user-override key — "base-system-prompt", a per-agent-type specialization key, "workspace", … | { enabled, content, updatedAt } for that one user-override type |
| rules.update | workspaceId (req), ruleType (req): user-override key (as in rules.get), content (req): string, enabled?: boolean | { rules: RuleSet } — upserts the user-override body (+ enabled) and re-reads the set |

**RuleSet** — `{ workspaceId?, rules: RuleEntry[] }` where **RuleEntry** =
`{ ruleType: string, source: string, path?, content, enabled: boolean, updatedAt: number,
editable: boolean }` (`rules.list` replaces an oversized `content` with `contentOmitted: true`
and `contentBytes`; see [Catalog list pages](#catalog-list-pages)). `ruleType` is the user-override key the entry is stored under (e.g.
`"base-system-prompt"`, a per-agent-type specialization key, or `"workspace"`); `source` names the
origin (e.g. `"AGENTS.md"`, `".augment/guidelines.md"`, a specialist id, or `"user-override"`);
`path?` is the backing file when one exists; `enabled` toggles whether the override is applied and
`updatedAt` is its last-write epoch-ms; only `user-override` entries are `editable` (the target of
`rules.update`). File-sourced entries are read-only over the wire — edit the files directly.

**Shared global instructions.** The existing settings request
`rules.get { workspaceId: "global", ruleType: "base-system-prompt" }` returns only
that global user override, with the same `{ enabled, content, updatedAt }` shape.
The owner, current host members, and guests with a current workspace membership
may read it. Services recheck durable admission on every read; an unknown principal
or a guest with no remaining workspace grant is refused. The `"global"` value is
an exact settings placeholder, not a workspace membership or filesystem path.
This exception does not admit other override keys, `rules.list`, or arbitrary
workspace reads for guests. Existing member workspace reads still require access
to the named workspace. Global settings calls remain direct to the connected
instance, excluded from workspace proxy routing.

**Writes remain administration.** Every `rules.update` changes instance-wide
`endUserRules` storage, even when its `workspaceId` names a real workspace. Only
the daemon administrator (or trusted internal agent/daemon callers) may update
it; host membership or workspace ownership never grants this write. Both the
transport gate and direct service boundary enforce this restriction. Specialist
create/edit/delete retain the same administrator-only restriction.


```json
// → request — set the user-rule override for a workspace
{ "jsonrpc":"2.0","id":60,"method":"rules.update",
  "params":{ "workspaceId":"ws-abc","ruleType":"workspace","enabled":true,
    "content":"Always run the linter before committing." } }
// ← response
{ "jsonrpc":"2.0","id":60,"result":{ "rules":{ "workspaceId":"ws-abc","rules":[
  { "ruleType":"base-system-prompt","source":"user-override","content":"…",
    "enabled":false,"updatedAt":1750000000000,"editable":true },
  { "ruleType":"workspace","source":"user-override",
    "content":"Always run the linter before committing.","enabled":true,
    "updatedAt":1750000000000,"editable":true } ] } } }
```

### 5.33 `repoConfig.*` — per-repository configuration

Four JSON-RPC methods for managing per-repository configuration (`.intent/config.json`) at the
repository root. Each workspace lives in a git worktree; these methods resolve the **repository**
root (via `worktreePath` → `repositoryPath` → `git_ops::worktree_path`) and read/write/check the
shared `.intent/config.json` that sits at that root. The config carries project-wide settings
(branch naming prefix, default setup script, agent instructions, repo scripts) that apply to all
workspaces cloned from the same repo.

All methods require `workspaceId` and map `Error::NotFound` to `-32602 "Workspace not found"`.

| Method | Params | Result |
| --- | --- | --- |
| repoConfig.get | workspaceId (req) | { config: RepoConfig } — reads the config from the repo root; returns default empty config if the file is absent or contains invalid JSON |
| repoConfig.save | workspaceId (req), config (req): RepoConfig | { config: RepoConfig } — writes the config, ensures `.intent/.gitignore`, and returns the persisted record |
| repoConfig.has | workspaceId (req) | { exists: boolean } — checks whether `.intent/config.json` exists at the repo root |
| repoConfig.ensureDir | workspaceId (req) | { ok: true } — creates the `.intent/` directory at the repo root if missing |

**RepoConfig** — all fields are optional; absent fields have no effect on the workspace (fallback to workspace-level or global settings):

- `branchPrefix?: string` — string prefix (e.g. `"feat/"`, `"aw/"`) prepended to auto-generated branch names in `workspace.create` (§5.1)
- `setupScript?: string` — default setup script used when `workspace.create` omits `setupScript`
- `instructions?: string` — repo-level instructions injected into agent prompts
- `runScript?: string` — optional run script (reserved, no consumer in v1)
- `archiveScript?: string` — cleanup script run once when a workspace leaves Active: on `workspace.archive` (manual or automatic), and on `workspace.delete` / `workspace.retire` of a workspace that is still Active (§5.1). Deleting or retiring an already archived workspace does not run it again; it waits for a run still in progress. `workspace.unarchive` / `workspace.restore` and the turn-start auto-unarchive also wait for a run still in progress (up to the 10-minute limit) before the workspace becomes Active, so agents never resume during cleanup; the run is never cancelled. Read from the workspace folder's `.intent/config.json`; runs in the workspace folder, before the folder is removed, with the setup script's environment (`MAIN_CHECKOUT`, `WORKTREE_PATH`, `BRANCH_NAME`, `SOURCE_BRANCH`) and a 10-minute limit. Skipped for plain-folder, skip-worktree and remote workspaces. A failure never blocks the lifecycle step; after an archive or retire the workspace `statusMessage` is set to `Archive script failed (exit code N).`, `Archive script timed out after 10 minutes.`, or `Archive script could not start.` (a `workspace:updated` delta). After a run at archive or retire, each agent of the workspace gets a one-time `[SYSTEM NOTICE]` on its next turn (which starts only after unarchive) saying the script ran, with its outcome, and pointing to `.intent/config.json` in case the workspace must be set up again (setup does not rerun on unarchive). The daemon logs `executing archive script` and `archive script finished` with the exit code.
- `cacheWarmScript?: string` — command the daemon runs in a fresh clone of its cached copy of the repository (the copy new workspaces are created from), to download dependencies or run a baseline build. Every `workspace.repoCacheRefreshHours` (default 24; `0` = off) an hourly upkeep pass re-clones each cached repository that a live (non-archived) workspace uses and whose default branch sets this key, runs the script there (working directory = the clone root, `INTENT_REPO_CACHE_WARM=1`, a 1-hour limit, the setup script's shell), and on exit code 0 swaps the clone in under the cache lock; on failure the previous copy stays and the next attempt waits a full interval. A warmed copy keeps its git-ignored files when a later `workspace.create` refreshes it, and copy-on-write (`cow`) checkouts copy them; `direct` checkouts do not. The same pass deletes cached repositories no live workspace uses (not one used in the last hour). Not run on orchestrators or node-mode daemons. The daemon logs `executing repo cache warm script`, `repo cache warmed`, and `repo cache warm script failed` with the exit code and output tail.
- `scripts?: Array<{ id, name, command, mode, cwd?, env?, category?, autoStart? }>` — repo script definitions used to bootstrap workspace scripts when none exist

The `defaultAutoCommit` field mentioned in early drafts was **not implemented** in the initial port.

```json
// → request — read the config
{ "jsonrpc":"2.0","id":90,"method":"repoConfig.get","params":{ "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":90,"result":{ "config":{ "branchPrefix":"feature/","setupScript":"npm install","instructions":"Use TypeScript strict mode" } } }

// → request — write/update the config
{ "jsonrpc":"2.0","id":91,"method":"repoConfig.save",
  "params":{ "workspaceId":"ws-abc","config":{ "branchPrefix":"feat/","setupScript":"pnpm install" } } }
// ← response
{ "jsonrpc":"2.0","id":91,"result":{ "config":{ "branchPrefix":"feat/","setupScript":"pnpm install" } } }

// → request — check existence
{ "jsonrpc":"2.0","id":92,"method":"repoConfig.has","params":{ "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":92,"result":{ "exists":true } }

// → request — ensure the .intent directory exists
{ "jsonrpc":"2.0","id":93,"method":"repoConfig.ensureDir","params":{ "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":93,"result":{ "ok":true } }
```

### Prepared specialist platform default (11.2)

The [platform contract](../model-platform-routing.md#placement-input-and-propagation)
defines optional structured runsOn on specialist create/edit/list/get and the
single-line JSON-object frontmatter encoding, whole-object tier inheritance and
clear semantics. This execution constraint is separate from codingAgent/model
provider selection. Validation and propagation require agentPlatformRouting 1;
an ignored unknown frontmatter key is not support.

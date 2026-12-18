> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.26 Future integrations & observability · §5.27 `github.*` · §5.28 `linear.*` · §5.29 `sentry.*`.

Routing-only `workspaceId?` additions below are [prepared contract fields](../workspace-routing.md), optional on direct daemons and required for future forwarded workspace calls; existing scope and results are unchanged.

### 5.26 Future integrations & observability *(design notes — NOT v1 wire surface)*

> **Future integrations (design stubs — NOT v1).** Of the original design stubs, **Sandbox /
> DevContainer** workspace configuration remains a future per-workspace execution-environment
> surface — anticipated but **not** exposed over the protocol in v1, folded into the same future
> track.
>
> **Linear** (issue tracking) is re-implemented daemon-owned against Linear's GraphQL API
> (**no Augment proxy**) as the `linear.*` namespace — **specified as a TARGET contract — see §5.28**.
>
> **Sentry** (error tracking) is re-implemented daemon-owned against Sentry's REST API
> (**no Augment proxy**) as the `sentry.*` namespace — **specified as a TARGET contract — see §5.29**.
>
> These are documented so the surface is anticipated.

> **Observability is internal, not wire.** Tracing, structured logging, and log files are
> **daemon-internal** operational concerns — there is **no** `logging.*` / `telemetry.*` wire
> surface, and none is planned for v1. Clients observe backend work through domain **events** (§6.5),
> not through a logging API.

### 5.27 `github.*` namespace

> The `github.*` namespace is served **daemon-owned** against `api.github.com` — 25 methods (24 network reads/writes plus the cached-first `github.branches.listCached` — one-shot ls-remote fallback on a miss — v6.2), with real `nextToken`/`limit` pagination on the list reads (the uniform-pagination contract described in the conventions below), reusing the `intent-sourcecontrol` **octocrab** engine — the same engine that already backs `pr.*`. The auth trio (`connect` / `cancelAuth` / `revoke`) drives a daemon-owned **OAuth device flow** (see the auth-model note below). The field names and shapes here are the source of truth for both sides.
>
> **Namespace split.** Local git operations stay on `git.*` (§5.6). Everything
> that hits `api.github.com` — repo/PR/issue browse, PR review comments + threads — plus GitHub
> **auth** and GitHub-**derived identity** live on `github.*`. The surviving `pr.refresh` method (§5.7) is deliberately **workspace scoped**
> and discovers or repairs the workspace’s PR link;
> `github.*` is the **explicit-addressing** surface — every data method takes `(owner, repo[, number])`
> rather than resolving from the workspace.
>
> **Provider-generic auth (v10.5).** The auth & identity quintet — `github.authStatus` /
> `github.connect` / `github.cancelAuth` / `github.revoke` / `github.getUser` — is served as
> **aliases** of the provider-generic `sourceControl.*` auth methods with `provider: "github"`
> pinned (see "Provider-generic auth — `sourceControl.*`" below). The `github.*` names, params and
> result shapes are unchanged **byte-for-byte** (golden-tested); the `sourceControl.*` surface is
> where a second forge (GitLab, self-hosted included) connects with the same device-flow / PAT model.

> **Auth model — OAuth device flow, daemon-owned (with env-PAT fallbacks).** `github.connect`
> starts GitHub's **OAuth device flow** (no client secret, no callback URL — only a public OAuth
> App client id, `sourceControl.github.oauthClientId`): the daemon requests a `user_code`, hands it
> to the client, and **polls GitHub in the background** until the user authorizes at
> `github.com/login/device` (or the codes expire / the user denies). On authorize the access token
> is persisted server-side under `sourceControl.github.token` — the **first slot** of the existing
> `intent-sourcecontrol` resolution chain, ahead of the `GITHUB_TOKEN` / `GH_TOKEN` env vars and
> the `gh auth token` fallback (§5.12) — so every `github.*` / `pr.*` consumer picks it up with
> zero resolution changes. Because the daemon owns the poll loop, the flow **survives client
> refreshes**: a reconnecting client re-reads the in-flight state from `github.authStatus`.
> On authorize the daemon also **best-effort** authenticates a locally installed `gh` CLI with the
> stored token (piped via stdin only, never argv or logs; skipped when `gh` is absent or already
> logged in — an existing `gh` login is never overwritten; a sync failure never affects the device
> flow — behavior-only, no wire-shape change).
>
> - `github.authStatus` validates the resolved token via `GET /user` and reports connection state,
>   plus the in-flight device flow (if any) under `deviceFlow`.
> - `github.connect` starts the flow (or returns the **same codes** — and the same `flowId` — while
>   one is still pending — idempotent); terminal transitions are pushed as `github:auth-changed`
>   events (§6.5).
> - `github.cancelAuth` aborts a pending flow — **scoped to a flow** when the caller passes the
>   `flowId` its `github.connect` returned (a stale id is a no-op, so a caller cannot cancel a
>   *newer* flow it did not start; the omitted-`flowId` form is the legacy unscoped call, kept for
>   compatibility); `github.revoke` deletes the **stored** token (env / `gh` fallbacks are
>   untouched — they re-resolve on the next probe).
> - **Identity** is GitHub-derived: `github.getUser` returns the authenticated user from `GET /user`.
>
> **🔒 Secret guardrail.** The PAT is a secret: it is **never logged, echoed, or returned** over the
> wire. Only **derived identity** fields (login, avatar, profile URL) and the boolean
> connection state cross the wire — never the token itself.

**Field naming.** The DTOs below mirror the FE `shared/types.ts` GitHub shapes
(`GithubRepo` / `GithubUser` / `GithubPullRequest` / `GithubIssue`, and the review-comment /
review-thread shapes) **field-for-field**, rendered in this protocol's **camelCase** convention
(serde `rename_all = "camelCase"`, matching `pr.*` in §5.7 and the rest of the catalog). The FE's
Augment-proxy passthrough exposed GitHub-native **snake_case**; on the `github.*` wire those keys
are normalized to camelCase: `html_url → htmlUrl`, `created_at → createdAt`, `updated_at → updatedAt`,
`merged_at → mergedAt`, `closed_at → closedAt`, `default_branch → defaultBranch`, `head_ref → headRef`,
`base_ref → baseRef`, `head_sha → headSha`, `base_sha → baseSha`, `mergeable_state → mergeableState`,
`review_comments → reviewComments`, `changed_files → changedFiles`, `avatar_url → avatarUrl`,
`in_reply_to_id → inReplyToId`. The set of fields is otherwise identical to the FE types.

**Conventions.** Unless noted, `owner` + `repo` are **(req)** string params (and `number` is the
**(req)** PR/issue number where applicable). Reads that paginate follow the uniform pagination
contract: an optional `limit` (default **50**, max **100** — GitHub's own `per_page` maximum; larger
values are clamped, values below 1 become 1) plus an opaque `nextToken` cursor echoed
in the result (`nextToken: null` when there are no further pages). See **Byte-budgeted pages** below
for the reads that can stop short of `limit`. Errors reuse the §9 conventions:
missing/invalid params and "not found" (404) lookups → `-32602` **unless a method row documents a
graceful null/exists result** (e.g. `github.repos.get` → `{ repo: null }`, `github.repoConfig.get`
→ `{ config: null, exists: false }`); a token that is absent or fails `GET /user`, and any other
GitHub/service failure → `-32603` with a descriptive `message`
(e.g. `"GitHub is not configured."`). There are **no** custom numeric codes.

**Byte-budgeted pages (behaviour change, every client).** Applies to every client unconditionally — no opt-in, and no
capability check is needed (it does not depend on `server.capabilities.boundedReads`). Before: `limit` up
to 200 (GitHub served at most 100; Linear issue reads at most 250) and no byte limit, so a page of
long bodies reached 1.7 MB (GitHub) or 4.3 MB (Linear). After: the limits below. The reads whose items carry long free text — `github.pulls.list`,
`github.pulls.search` (repo and `org` forms), `github.pulls.files`, `github.pulls.reviews`,
`github.issues.list`, `github.issues.search`, `github.listReviewComments`,
`github.getReviewThreads` (and `linear.listIssues` / `linear.searchIssues`, §5.28) — keep one
reply under the 500 KiB read payload budget without cutting data that has no other read path:

- Items are served in forge order until the next one would push the page's items past
  **477,952 bytes** of compact JSON, so the whole result stays under **480,000 bytes**. A page can therefore hold **fewer items than `limit`** while
  `nextToken` is non-null; clients MUST page on `nextToken`, never on `items.length < limit`.
- When a page stops short, its `nextToken` resumes **inside the same forge page**, so every item is
  served exactly once and in order. A resume token also fixes the page size it was cut from: a
  `limit` sent alongside it is ignored until the forge page is exhausted.
- The first item of a page is always served. If that one item alone exceeds the budget (for
  example a review thread with many long comments or a huge patch), its longest strings are cut
  to a common length on a UTF-8 boundary and the item gains **`contentTruncated: true`** (absent
  otherwise). `github.pulls.get` / `github.issues.get` / `linear.getIssue` still return the full
  body of a single PR or issue.
- Older tokens (from a daemon without byte budgets) still decode. Clients that already follow
  `nextToken` need no change.

#### Repos & branches

| Method | Params | Result |
| --- | --- | --- |
| github.repos.list | limit?, nextToken?, workspaceId? | { repos: GithubRepo[], nextToken? } — the authenticated user's repositories (`GET /user/repos`) |
| github.repos.search | query (req), limit?, nextToken?, workspaceId? | { repos: GithubRepo[], nextToken? } — `GET /search/repositories` (FE rewrites `owner/name` → `name user:owner`, sorted by stars) |
| github.repos.get | owner (req), repo (req), workspaceId? | { repo: GithubRepo \| null } — `GET /repos/{owner}/{repo}` (repo metadata incl. `defaultBranch`) |
| github.repos.owners | workspaceId? | { owners: GithubRepoOwner[] } — the accounts a new repository can be created under: the authenticated user first (`GET /user`), then the user's organizations (`GET /user/orgs`, every page) in forge order. Requires `repoCreate: 1` ([creating repositories](#creating-repositories)) |
| github.repos.create | owner (req), name (req), private? (default `true`), description?, workspaceId? | { repo: GithubRepo } — creates a repository with an initial README commit; see [creating repositories](#creating-repositories). Requires `repoCreate: 1` |
| github.branches.list | owner (req), repo (req), prefix?, limit?, nextToken?, workspaceId? | { branches: string[], nextToken? } — **remote** branch names. Absent or blank `prefix` → the unfiltered listing (`GET /repos/{owner}/{repo}/branches`), paged upstream exactly as before. A non-blank `prefix` → server-side prefix search via the git refs API (`GET /repos/{owner}/{repo}/git/matching-refs/heads/{prefix}`; slashes in the prefix preserved as path separators, other characters percent-encoded), mapping `refs/heads/<name>` onto branch names — GitHub ignores `per_page`/`page` on that endpoint and returns the entire match set, so the daemon applies the `(limit, nextToken)` window client-side (an exactly-full final page ends with no `nextToken`; pages past the end are empty). Response shape is unchanged either way (prefix intentd#1081) |
| github.branches.listCached | owner (req), repo (req), workspaceId? | { cached: boolean, source?: "cache" \| "ls-remote", branches: string[], defaultBranch? } — **cached-first with a one-shot ls-remote fallback**: a warm cache serves branch names from the daemon's local repo cache (`.repo-cache/{owner}/{repo}`) with no network I/O — remote-tracking names (`refs/remotes/origin/*`, the `HEAD` symref excluded), sorted, as `{ cached: true, source: "cache", … }`; `defaultBranch` derives from the `origin/HEAD` symref — recorded at clone time and re-resolved on every cache refresh (`git remote set-head origin --auto`), so it tracks upstream default-branch changes — and is **omitted when unresolvable**. A cold cache or foreign-origin repo falls back to a single `git ls-remote --symref` against the GitHub remote (token offered via env like the clone pipeline, never argv; intentd#1072) → `{ cached: false, source: "ls-remote", branches, defaultBranch? }` — branch short names sorted, `defaultBranch` from the remote `HEAD` symref (omitted when not advertised). A failed fallback (offline, missing repo, no access) → `{ cached: false, branches: [] }` with `source` omitted — graceful, **never an error** (an explicit exception to the namespace's error conventions above, like `github.repoConfig.get`); invalid `owner`/`repo` path segments → `-32602`. FE consumption is cached-first: the branch picker renders a warm-cache result instantly, and the fallback means a cold cache still paints real branches; `github.branches.list` (and the repo's `defaultBranch`) remain the paged authoritative read (v6.2; fallback + additive `source` field intentd#1072) |
| github.repoConfig.get | owner (req), repo (req), ref?, workspaceId? | { config: RepoConfig \| null, exists: boolean } — the repo's `.intent/config.json` fetched via the contents API (`GET /repos/{owner}/{repo}/contents/.intent/config.json`, no clone; `ref` defaults to the default branch). A missing file (or missing repo/ref) → `{ config: null, exists: false }` — an **explicit exception** to the namespace's 404→`-32602` convention above: all 404s are graceful "no config" outcomes, never errors (transport/auth failures still surface as `-32603` like the other `github.*` methods). A present but invalid/mis-shaped file folds **tolerantly** to `{ config: {}, exists: true }` (mirrors the `repoConfig.get` §5.33 parse semantics). Same camelCase `RepoConfig` shape as §5.33, unknown keys preserved (v2.4) |
| github.relatedRepos.list | owner (req), repo (req), ref?, workspaceId? | { repos: { owner: string, repo: string, path: string }[] } — `owner` / `repo` must be GitHub slugs (owner `[A-Za-z0-9-]` ≤ 39 chars; repo `[A-Za-z0-9._-]` ≤ 100 chars, not `.` / `..`), else `-32602` naming the param — the same rule as the `github.*.search` methods. Returns the GitHub repositories the repo's `.gitmodules` references, fetched via the contents API (`GET /repos/{owner}/{repo}/contents/.gitmodules`, no clone; `ref` defaults to the default branch). One entry per `[submodule]` section carrying both a `path` and a GitHub `url` — accepted forms: `https://github.com/o/r(.git)`, `git@github.com:o/r(.git)`, `ssh://git@github.com/o/r(.git)`, bare `github.com/o/r`; non-GitHub hosts and relative `./` / `../` URLs are skipped — in `.gitmodules` order, deduplicated by case-insensitive repo identity (first occurrence wins), the parent `{ owner, repo }` itself excluded (case-insensitive), **capped at 5**; `owner` / `repo` keep the casing written in the URL and `path` is the submodule path verbatim. A missing `.gitmodules` (or missing repo/ref) or unparsable/mis-shaped content → `{ repos: [] }` — never an error, the same **explicit exception** to the namespace's 404→`-32602` convention as `github.repoConfig.get` (transport/auth failures still surface as `-32603`). Backs the FE's context-search widening without any client-side git/GitHub parsing (v10.1) |

#### Creating repositories

*(Additive, capability-gated: `server.capabilities.repoCreate: 1`.)* The app's
"Add GitHub repo → Create" form uses three calls:

1. `github.repos.owners` fills the owner picker.
2. `github.repos.get { owner, repo: name }` checks the name while the user types.
   `{ repo: null }` means "available" for the caller. It is a hint only: a private
   repository the caller cannot see also reads as `null`.
3. `github.repos.create` creates the repository.

`github.repos.create` rules:

- `owner` and `name` use the same slug rules as the `github.*.search` methods
  (owner `[A-Za-z0-9-]` ≤ 39 chars; name `[A-Za-z0-9._-]` ≤ 100 chars, not `.` / `..`),
  else `-32602` naming the param. Both are validated before any forge request.
- An `owner` equal (case-insensitive) to the authenticated login creates with
  `POST /user/repos`; any other owner uses `POST /orgs/{owner}/repos`.
- The daemon always sends `auto_init: true`, so the new repository has its default
  branch and one README commit, and a workspace can be created from it at once.
  `private` defaults to `true`; `description` is passed through when non-blank.
- A GitHub `422` is `repo-name-taken` only when a follow-up `GET /repos/{owner}/{name}`
  then finds the repository: `-32602` with `data: { code: "repo-name-taken" }`. The
  daemon does not parse GitHub's error text. Any other `422`, a missing `repo` scope,
  or an organization that does not let the user create repositories is `-32603` with
  GitHub's message.
- Only a `422` is checked this way; other statuses are never read as a taken name.
- The result is the created repository (`defaultBranch` set). The daemon does not
  clone it; the client creates the workspace from `owner/name` as for any GitHub pick.

**Authority.** Both methods are **host Owner only**: they act with the owner's
GitHub credential. A host Member is refused with `-32003`
`data: { code: "forbidden", detail: "repo-create-owner-only" }`; a collaborator
(guest) connection is refused by the allowlist like every other `github.*` method.
Agents cannot call them either: both are in `AGENT_FORBIDDEN_METHODS`, so `ws.rpc`
gets `-32003` `data: { code: "forbidden-to-agent" }` like other credential
administration, and a direct agent binding gets `repo-create-owner-only`. Creating a
repository is a user action. Clients
offer Create only to the host owner.

These calls start no provider process, so an
[orchestrator](./nodes.md#orchestrator-mode) serves them like a regular daemon.
Daemons without `repoCreate: 1` answer both methods with `-32601`. GitLab creation
is [`sourceControl.checkout.createProject`](./repository-checkout.md#creating-a-project).

#### Auth & identity

| Method | Params | Result |
| --- | --- | --- |
| github.authStatus | workspaceId? | { isConfigured, oauthUrl, configuredButNeedsUpdate, updatedScopes, deviceFlow } — `isConfigured` = a token resolves **and** `GET /user` succeeds. `deviceFlow` is `null` when no flow is in flight, else `{ status: "pending"\|"expired"\|"denied"\|"error", userCode, verificationUri, expiresIn, interval }`; while a flow is live `oauthUrl` carries the `verificationUri` (FE shape parity). `configuredButNeedsUpdate` is `false` and `updatedScopes` is `""` (kept for FE shape parity) |
| github.connect | — | { ok: true, userCode, verificationUri, expiresIn, interval, flowId } — starts the OAuth **device flow** (or returns the SAME codes while one is pending — idempotent). `flowId` is an **opaque string** identifying the **flow, not the caller**: unique per started flow within the daemon process (it is not a device code and never sensitive — administrator-only surface). The daemon holds a single flow, so a concurrent connect that adopts the resident live flow **shares** it — same codes, same `flowId` — and can therefore cancel it too. Callers SHOULD hand the id back to `github.cancelAuth { flowId }`: what it prevents is a caller cancelling a *newer* flow it did not start (the late-cleanup case of cloudlands-fe#2794). The daemon polls GitHub in the background; terminal transitions arrive as `github:auth-changed` events (§6.5). A missing/empty `sourceControl.github.oauthClientId` or an unreachable login host → `-32603` |
| github.cancelAuth | flowId? | { ok: true, cancelled } — aborts a pending device flow (`cancelled: true` iff one was pending; idempotent no-op otherwise). **Flow-scoped when `flowId` is present**: the pending flow is aborted only if its id equals the `flowId` a `github.connect` returned; a stale or unknown id ⇒ `{ ok: true, cancelled: false }` and nothing else is touched — the pending flow keeps polling and `github.authStatus` still reports it. The id identifies the flow, not the caller: every client whose connect returned that id (including one that adopted the live flow) can cancel it; what a scoped cancel cannot do is abort a *newer* flow the caller did not start. An **omitted** `flowId` is the **legacy unscoped call** (aborts whatever flow is pending), kept for compatibility; clients SHOULD pass the `flowId` they received — the no-stale-cancel guarantee holds among clients that do. A non-string `flowId` → `-32602`; "nothing pending" is never an error |
| github.revoke | — | { ok: true } — deletes the **stored** `sourceControl.github.token` and aborts any in-flight flow; emits `github:auth-changed { status: "revoked" }`. Idempotent; env / `gh` fallbacks are untouched. Also best-effort logs a locally installed `gh` out of github.com, but **only** when gh's active token exactly matches the token being revoked — i.e. the login the authorize-side sync created; any other gh login is never touched, and a logout failure never affects the revoke (behavior-only, no wire-shape change) |
| github.getUser | workspaceId? | { user: GithubUser \| null } — authenticated identity from `GET /user`; never includes the token. A GitHub **rate limit** on the probe (primary quota exhausted or a secondary limit — any cause the daemon classifies as `RateLimited`) is `-32603 { code: "rate-limited" }` (§9): the stored token is present and valid, so clients wait for the limit to lift and retry after a backoff instead of treating it as "not connected" or prompting a reconnect |
| github.users.search | query (req), limit?, workspaceId? | { users: { id, login, avatarUrl, htmlUrl }[] } — **administrator-only** login-prefix user search over `GET /search/users` for the collaborator picker (v10.3). Missing `query` → `-32602`; a blank query, or one with no leading run of login characters (ASCII alphanumerics and `-`), answers `{ users: [] }` without a forge call — only that leading run reaches GitHub's search parser, so qualifiers / booleans typed after it are dropped. `limit` defaults to **8** and is clamped into `[1, 10]` |
| github.identityProof.create | nonce (req), hostLabel (req) | { gistId, login } — the **guest half** of the invite identity proof (§5.48 "The identity proof"; [intent-hq/intentd#1965](https://github.com/intent-hq/intentd/pull/1965), within v10.3): publishes the host-issued `nonce` in a **secret gist** created with the **stored** device-flow token (env / `gh` fallbacks do not count) — one file `intent-join-proof.txt` whose first line is the nonce and second names `hostLabel` — and returns the gist id and the account's `login` for the guest's `invite.prove`. Both params are trimmed, non-empty, free of control characters (`-32602`). **Administrator-only** (the guest's own daemon). Typed refusals `-32603 { code: "github-not-connected" \| "github-scope-missing" \| "github-unreachable" \| "rate-limited" }` (no stored token or GitHub rejected it; the token lacks the `gist` scope — re-run `github.connect`; transport failure; the guest's **own** daemon is rate-limited by GitHub — primary quota or secondary limit, §9 — the remedy is to wait for the limit to lift and retry after a backoff, not to sign in again). Never returns the token. Since v10.8 an alias of `sourceControl.identityProof.create { provider: "github" }` (below) |
| github.identityProof.delete | gistId (req) | { ok: true } — deletes a proof gist `create` made; **idempotent** (an already-deleted gist is `ok`). The gist is read back first and must be a proof gist (exactly one file, `intent-join-proof.txt`) — any other gist of the account is refused `-32602` and nothing is deleted. Same typed refusals as `create`, the `gist`-scope check included. **Administrator-only**. Since v10.8 an alias of `sourceControl.identityProof.delete { provider: "github" }` |

Since v10.5 each of the five auth rows above is an **alias**: `github.<name>` ≡ `sourceControl.<name>`
with `provider: "github"` (any `provider` / `host` / `method` / `token` param on a `github.*` alias is
ignored — the only param an alias reads is `github.cancelAuth`'s optional `flowId`, above). The alias
result is the **projection** documented in the
row — the additive `sourceControl.*` fields (`provider`, `host`, `method`, `user`,
`deviceGrantSupported`) are stripped so the `github.*` shapes stay byte-identical. Since v10.8 the two
`github.identityProof.*` rows are aliases of `sourceControl.identityProof.*` the same way (params
forwarded with `provider: "github"`; the result projected to the documented `github.*` shape).

#### Provider-generic auth — `sourceControl.*` *(v10.5)*

The [GitLab checkout surface (§5.53)](repository-checkout.md) uses the
selected destination's repository connection before a workspace exists. Its
full instance identity, original host/caller/socket authority and cache rules
are distinct from the `github.*` browse contracts and collaboration identity
proof. It does not add another simultaneously connected GitLab account or infer
repository access from a guest's identity.

> **Auth model.** One connection model for every forge: an **OAuth device grant** run by the daemon
> (GitHub's device flow; GitLab's device authorization grant — introduced in GitLab 17.2 behind a
> feature flag, enabled by default from 17.3, GA in 17.9 — scope `api`) and, where the grant is
> unavailable, a **personal access token** handed over in-band. The stored credential
> lives in the secret store under `sourceControl.<provider>.token` — the **first slot** of each
> provider's resolution chain, ahead of the env-var fallback (`GITHUB_TOKEN` / `GH_TOKEN` and the `gh`
> CLI for GitHub; `GITLAB_TOKEN` for GitLab). GitLab connections are **host-bound**: `host` selects the
> instance (default `sourceControl.gitlab.host`, itself defaulting to `gitlab.com`) and a successful
> connect persists it to `sourceControl.gitlab.host`. Device grants need a public OAuth client id for
> the host — `sourceControl.<provider>.oauthClientId`, or, for `gitlab.com` only, the public client
> id of the registered Intent application compiled into the daemon, so `gitlab.com` is
> **device-first by default**; a self-managed instance without a configured client id reports
> `deviceGrantSupported: false` and takes the PAT path. No code path on the GitLab side shells out to
> `gh` or `glab`.
>
> **🔒 Secret guardrail.** A PAT travels **once**, as the `token` param over the authenticated RPC
> channel, is persisted immediately and is **never logged, echoed or returned**. No `sourceControl.*`
> result, event or error ever carries a token, device code or client secret — only derived identity
> (`user`) and connection state cross the wire.

**Conventions.** `provider` is **(req)** on every method: `"github"` | `"gitlab"`; any other value
→ `-32602`. `host` is optional and **gitlab-only** (a non-empty `host` with `provider: "github"` →
`-32602`); it is a bare host name or `host[:port]` (no scheme, no path). `sourceControl.gitlab.apiBaseUrl`
(§5.12) overrides the API origin for that host (test seam); it never changes the reported `host`.
Beyond the typed errors below, error conventions match `github.*` (§9): missing/invalid params →
`-32602`; an unreachable host, a missing client id, or any other forge/service failure → `-32603`
with a descriptive `message`.

**Typed errors (stable `error.data.code` contract, §9 style).** Clients exact-match `data.code`:

| Code (`error.data.code`) | Numeric | When |
| --- | --- | --- |
| device-grant-unsupported | -32603 | `sourceControl.connect` with `method: "device"` (or `method` absent) against a host that cannot run a device grant. Exactly three conditions map here: no client id resolves for the host; the instance answers `/oauth/authorize_device` with **HTTP 404** (no device-grant endpoint — GitLab < 17.2, or the flag off on 17.2); or it answers with the OAuth error **`unauthorized_client`** (the application lacks the `device_code` grant type). Any other grant failure (network error, `access_denied`, `expired_token`, a 5xx) is **not** this code — it surfaces as a plain `-32603` or as the `denied` / `expired` / `error` event status. `error.data = { code: "device-grant-unsupported", provider, host }`. The FE keys its PAT fallback on this code (and pre-empts it via `authStatus.deviceGrantSupported`). |
| source-control-unauthorized | -32603 | The credential was **rejected** by the forge: a `token` offered to `connect { method: "pat" }` that fails the host's user probe (nothing is stored), or a stored/env credential that the host rejects on `getUser`. `error.data = { code: "source-control-unauthorized", provider, host }`. A merely *absent* credential is not an error — `authStatus` reports `isConfigured: false` and `getUser` returns `{ user: null }`. |
| rate-limited | -32603 | The forge **rate-limited** the read — the daemon's `RateLimited` source-control error for every cause its classifier maps there: a REST 403/429 with an exhausted primary quota, a secondary-limit (abuse / backoff) 403, or a GraphQL HTTP-200 `RATE_LIMIT` envelope (§9; [intent-hq/intent#5627](https://github.com/intent-hq/intent/issues/5627)): `getUser` (`github.getUser` included), the identity-proof methods below, and the PR reads. The credential is present and was not rejected, so this is **not** `source-control-unauthorized` / `github-not-connected` — the remedy is to wait for the limit to lift and retry after a backoff, and re-running `connect` does not help. `error.data = { code: "rate-limited" }` (no `provider` / `host`); the human message is `source control rate limited: <detail>`. Additive — an older daemon surfaces the same failure as a bare `-32603` with no `data`. |

| Method | Params | Result |
| --- | --- | --- |
| sourceControl.authStatus | provider (req), host?, workspaceId? | { isConfigured, oauthUrl, configuredButNeedsUpdate, updatedScopes, deviceFlow, provider, host, method, user?, deviceGrantSupported } — the `github.authStatus` shape **plus** additive fields. `isConfigured` = a credential resolves for `(provider, host)` **and** the host's user probe succeeds (`GET /user` on GitHub, `GET /api/v4/user` on GitLab); `deviceFlow` / `oauthUrl` / `configuredButNeedsUpdate` / `updatedScopes` exactly as the `github.authStatus` row (device-grant state of *this* provider+host). `provider` echoes the param; `host` is the resolved host (`"github.com"` for github; the requested or configured instance for gitlab). `method` is the provenance of the credential in use — `"device"` (device grant), `"pat"` (in-band PAT, or a token written straight to `sourceControl.<provider>.token` / stored before v10.5), `"env"` (env-var / CLI fallback, nothing stored) — or `null` when not configured. `user` is present **iff** `isConfigured`: `SourceControlUser` (below). `deviceGrantSupported` is `true` when a device-grant client id resolves for the host and the host has not reported the grant unsupported; the FE renders device-first when `true`, PAT-first when `false` |
| sourceControl.connect | provider (req), host?, method? ("device" \| "pat", default "device"), token? | `method: "device"` → { ok: true, userCode, verificationUri, expiresIn, interval } — starts the device grant for `(provider, host)` (or returns the SAME codes while one is pending — idempotent, like `github.connect`); the daemon polls the host in the background and terminal transitions arrive as `sourceControl:auth-changed` (§6.5). A host without device support → `device-grant-unsupported`. `method: "pat"` (`token` **req**, non-empty; `token` with `method: "device"` → `-32602`) → { ok: true, method: "pat" } — validates the token against the host's user probe, persists it under `sourceControl.<provider>.token` (and the host under `sourceControl.gitlab.host`), emits `sourceControl:auth-changed { status: "authorized" }` and returns; a rejected token → `source-control-unauthorized` and nothing is stored. In v10.5 the PAT method is accepted for `gitlab` only — `provider: "github", method: "pat"` → `-32602` (`settings.update` on `sourceControl.github.token` remains the GitHub PAT path, §5.12). A PAT connect also aborts any pending device grant for the same provider+host |
| sourceControl.cancelAuth | provider (req), host? | { ok: true, cancelled } — aborts the pending device grant for exactly `(provider, host)` (`cancelled: true` iff one was pending). **Host-scoped and idempotent**: no pending flow for that pair ⇒ `{ ok: true, cancelled: false }`, nothing else is touched. `-32602` only for malformed params (invalid `host` syntax), never for "nothing pending" |
| sourceControl.revoke | provider (req), host? | { ok: true } — **host-scoped and idempotent.** When a connection is bound for `(provider, host)` (for gitlab: `host` equals the bound `sourceControl.gitlab.host`), deletes the **stored** `sourceControl.<provider>.token` and emits `sourceControl:auth-changed { status: "revoked" }` for that host (plus `github:auth-changed` for github). When **no** connection is bound for `(provider, host)` it is a **successful no-op**: it never deletes another host's token and never emits `revoked` for a host that was not connected. Independently, a device grant pending for exactly that `(provider, host)` is aborted (same effect as `cancelAuth`) and the resulting status change is published as usual. `-32602` is reserved for malformed params (invalid `host` syntax), not for "not connected". Env / CLI fallbacks are untouched. The github alias keeps its best-effort `gh` logout behavior |
| sourceControl.getUser | provider (req), host?, workspaceId? | { user: SourceControlUser \| null } — the authenticated identity from the host's user probe; `null` when no credential resolves; a rejected credential → `source-control-unauthorized`. Never includes the token |

```ts
interface SourceControlUser {  // derived identity — never carries a token
  id: string;                  // the forge's user id, rendered as a string (GitLab numeric ids included)
  login: string;               // GitHub `login` / GitLab `username`
  displayName?: string;        // GitHub `name` / GitLab `name` — omitted when the forge returns none
  avatarUrl?: string;          // omitted when the forge returns none
}
```

`SourceControlUser` is deliberately narrower than `GithubUser` (no `htmlUrl`); `github.getUser` keeps
returning `GithubUser`.

#### Full-instance GitLab authentication (v13.5)

This extension accompanies [GitLab checkout](repository-checkout.md);
older daemons do not accept the new field. It keeps
the existing host-only request forms above and adds optional `instanceBaseUrl`
to `sourceControl.authStatus`, `sourceControl.connect`, `sourceControl.cancelAuth`,
`sourceControl.revoke` and `sourceControl.getUser` for `provider: "gitlab"`.
These public auth operations require administrator permission; checkout browsing
by a host member does not grant credential-management permission.

Before sending `instanceBaseUrl`, require exactly integer
`server.capabilities.gitlabCheckout: 1` in the original connection's
`client.hello` result. This includes auth-status reads and connection setup.
Without that capability, retain only the daemon's historical bare-host behavior;
do not send the new field to an older parser or strip a requested prefix and
treat success as full-instance authorization.

`instanceBaseUrl` is the canonical HTTPS logical root, including any port and
case-sensitive installation prefix. `host` remains an optional bare authority;
when both fields are supplied, their authorities must agree. The root rejects
userinfo, query strings, fragments, traversal and non-HTTPS schemes. Invalid
roots, mismatched authorities or the new field with `provider: "github"` are
invalid params (`-32602`). Omitting the new field preserves existing host
resolution, including the configured full root when the requested host is the
configured authority. `sourceControl.gitlab.apiBaseUrl` remains a transport
override and cannot change logical identity.

```json
{"jsonrpc":"2.0","id":311,"method":"sourceControl.authStatus","params":{"provider":"gitlab","host":"gitlab.example:8443","instanceBaseUrl":"https://gitlab.example:8443/Forge"}}
```

The GitLab auth-status result adds `instanceBaseUrl` for the resolved full root;
`host` still reports only its authority. Successful PAT or device connection
publishes the selected `sourceControl.gitlab.host` and
`sourceControl.gitlab.instanceBaseUrl` together through the original connection
operation. A client must not split this transition into independent settings
writes or replace a prefix-bearing identity with a bare host.

Cancellation uses the same full root as connection setup. Its result remains
`{ok: true, cancelled: boolean}`. `cancelled: true` includes an original pending
PAT reservation retired before its first credential effect, as well as pending
device startup or polling. If PAT validation is still awaiting HTTP when its
reservation is cancelled, a late validation response cannot install that PAT.
Once PAT persistence has begun or settled, that PAT is no longer cancellable:
with no other pending auth work, the result is `cancelled: false`. A false result
also covers nothing pending; it does not identify success, failure or rollback.
Keep the actual connect result and connection status visible instead of treating
closing a dialog or a successful cancel RPC as proof that no credential changed.

```json
{"jsonrpc":"2.0","id":312,"method":"sourceControl.cancelAuth","params":{"provider":"gitlab","instanceBaseUrl":"https://gitlab.example:8443/Forge"}}
```

Cancellation for another prefix on the same authority does not retire this
operation. Revoke and identity reads also resolve the selected full root; they
must not borrow a different instance's credential. Reconnection requires a fresh
checkout capture; it cannot revive a reference held by an earlier auth flow.

The existing `sourceControl:auth-changed` event data remains
`{provider, host, status}`. `host` is only the bare authority; there is no
`instanceBaseUrl` in this event. Treat a matching event as invalidation, not
authorization for `/Forge`, `/forge` or any other prefix. In an authorized auth
view, re-read `sourceControl.authStatus` for the originally selected full
`instanceBaseUrl` on its original connection, and discard the result if that
context changed while awaiting it. The event cannot choose a new instance or
revive a checkout reference.

The [child Git credential policy](settings.md#gitlab-child-git-credential-policy)
is a separate owner-controlled grant for the current account and full instance.
A successful connection, status read or native checkout does not enable it.
Credential refresh for the same identity preserves the explicit choice;
replacement identity cannot inherit it. The bare-host auth event remains an
invalidation signal, not proof that a particular prefix's helper grant is on or
off. Retain the actual policy operation result rather than interpreting auth
cancellation, revocation or a closed dialog as a successful policy update.

#### Identity proof — `sourceControl.identityProof.*` *(v10.8)*

The **guest half** of the invite identity proof (§5.48 "The identity proof"), generalized over the
provider seam: a guest publishes the nonce an `invite.challenge` issued under its own forge account,
using the credential its **own** daemon stores for `(provider, host)`, and hands the proof's id to
`invite.prove { provider, host, proofId }` on the host. The host's verification side is §5.48; nothing
here talks to the host daemon. Same conventions as the `sourceControl.*` table above (`provider`
**req**, `host` gitlab-only, `-32602` on malformed params); **administrator-only** like the `github.*`
rows they generalize. Never returns a token.

| Method | Params | Result |
| --- | --- | --- |
| sourceControl.identityProof.create | provider (req), host?, nonce (req), hostLabel (req) | { proofId, login, provider, host, externalUserId, avatarUrl, gistId? } — details below the table. |
| sourceControl.identityProof.delete | provider (req), host?, proofId (req) | { ok: true } — deletes the proof `create` published; **idempotent** (a proof already gone — GitHub 404, GitLab 404 — is `ok`). The proof is read back first and must be a proof of this shape (GitHub: exactly one file `intent-join-proof.txt`; GitLab: a snippet whose single file is the proof file) — anything else of the account is refused `-32602` and nothing is deleted. Same per-provider typed refusals as `create` |

**`sourceControl.identityProof.create` details.**

- publishes `nonce` (first line of the proof file; `hostLabel` names the inviting host on the second, as `github.identityProof.create`) under the stored credential for `(provider, host)`.
- **github**: a **secret gist** with the single file `intent-join-proof.txt`, exactly the `github.identityProof.create` gist; the result also carries `gistId` (= `proofId`) for compatibility.
- **gitlab**: a **public personal snippet** (`POST /api/v4/snippets`, `visibility: "public"`, title naming Intent, one file whose first line is the nonce) — public because the host verifies it by an anonymous read; the guest's token must carry the `api` scope (the device grant requests it; PAT instructions say so).
  `login` is the account's GitHub `login` / GitLab `username`, the value the guest passes as `invite.prove.login`; `externalUserId` is **always present**, `string | null`: for **gitlab** the snippet author's account id as a string (the `externalUserId` of the identity triple the host keys the guest by, §5.48); for **github** `null` — the gist engine is unchanged and the host resolves the GitHub identity server-side from `gistId` / `login` during `invite.prove`, so clients must not depend on it for GitHub.
  `avatarUrl` is **always present**, `string | null` (`null` when the forge reports none).
  Typed refusals are `-32603 { code }`, keyed **per provider**: **github** keeps `"github-not-connected"` | `"github-scope-missing"` | `"github-unreachable"`; **gitlab** answers `"gitlab-not-connected"` | `"gitlab-scope-missing"` | `"gitlab-unreachable"` (no stored credential for `(provider, host)`; the credential lacks the scope the proof needs — `gist` on GitHub, `api` on GitLab; the forge unreachable); either provider additionally answers the provider-neutral `"rate-limited"` (the guest's **own** daemon is rate-limited by the forge — primary quota or secondary limit, §9 — wait for the limit to lift and retry after a backoff; signing in again does not help)

`github.identityProof.create { nonce, hostLabel }` ≡ `sourceControl.identityProof.create { provider: "github", nonce, hostLabel }` projected to `{ gistId, login }` (the alias does **not** gain `externalUserId` / `avatarUrl`), and `github.identityProof.delete { gistId }` ≡ `sourceControl.identityProof.delete { provider: "github", proofId: gistId }` — the aliases keep their documented shapes byte-identical (§5.48 flow, step 2 and 4).

#### Pulls

`createPullRequest` sends `head` **verbatim** (no `owner:branch` login prefix) — preserving the
FE's "bypass the buggy backend" behavior for same-repo branches.

| Method | Params | Result |
| --- | --- | --- |
| github.pulls.create | owner (req), repo (req), title (req), body (req), head (req), base (req), draft?, workspaceId? | { pull: GithubPullRequest \| null } — `POST /repos/{owner}/{repo}/pulls` (head verbatim) |
| github.pulls.checks | owner (req), repo (req), number (req), workspaceId? | { headSha: string, checks: CheckRun[] } — read the current PR head, then its complete bounded check-run collection. `CheckRun = { name: string, state: "pending" ∣ "success" ∣ "failure" ∣ "neutral" ∣ "cancelled", url: string ∣ null }`. The returned SHA identifies the check snapshot; a missing SHA or incomplete/unreadable provider collection fails rather than reporting success/empty checks. No PR cache fold or workspace mutation. |
| github.pulls.reviews | owner (req), repo (req), number (req), limit?, nextToken?, workspaceId? | { reviews: PullRequestReview[], nextToken: string ∣ null } — one bounded forge page. `PullRequestReview = { id: number, author: string, state: string, body: string ∣ null, submittedAt: string ∣ null, url: string ∣ null }`. Preserve forge states including `PENDING` and `DISMISSED`; author is empty when the account is absent. |
| github.pulls.files | owner (req), repo (req), number (req), limit?, nextToken?, expectedHeadSha?, workspaceId? | { headSha: string, truncated: boolean, files: PullRequestFile[], nextToken: string ∣ null } — one bounded forge page. `PullRequestFile = { filename: string, previousFilename: string ∣ null, status: string, additions: number, deletions: number, changes: number, patch: string ∣ null, url: string ∣ null }`. Missing/binary/forge-omitted patches stay null; an available patch may still be truncated by the forge. `url` is the forge blob URL when available. GitHub limits this endpoint to 3,000 files; reaching that boundary conservatively returns `truncated: true` and `nextToken: null` rather than claiming completeness. |
| github.pulls.get | owner (req), repo (req), number (req), workspaceId? | { pull: GithubPullRequest \| null } — details below the table. |
| github.pulls.list | owner (req), repo (req), state?: "open"\|"closed"\|"all", head?, base?, sort?: "created"\|"updated"\|"popularity"\|"long-running", direction?: "asc"\|"desc", limit?, nextToken?, workspaceId? | { pulls: GithubPullRequest[], nextToken? } — `GET /repos/{owner}/{repo}/pulls` |
| github.pulls.search | org? (exclusive with owner/repo/repos), owner (req unless org), repo (req unless org), filter?: "all"\|"assigned"\|"created"\|"review-requested"\|"involves", state?: "open"\|"closed", query?, repos?: { owner, repo }[], limit?, nextToken?, workspaceId? | { pulls: (GithubPullRequest & { owner, repo })[], nextToken? } — details below the table. |
| github.pulls.merge | owner (req), repo (req), number (req), mergeMethod?: "merge"\|"squash"\|"rebase", commitTitle?, commitMessage?, workspaceId? | { merged, message, sha? } — `PUT /repos/{owner}/{repo}/pulls/{number}/merge` |
| github.pulls.updateBranch | owner (req), repo (req), number (req), expectedHeadSha?, workspaceId? | { message, url? } — `PUT /repos/{owner}/{repo}/pulls/{number}/update-branch` |

**`github.pulls.get` details.**

- `GET /repos/{owner}/{repo}/pulls/{number}`.
  **Served from the shared daemon PR cache** ([intent-hq/intent#5610](https://github.com/intent-hq/intent/issues/5610)): the daemon keeps one in-memory PR cache — keyed by `(owner, repo, number)`, holding each PR's last full read — that this method, `ws.pr.snapshot` (§5.7) and the §5.42 monitor loop all read from and write to.
  When the cached entry is younger than `prCache.maxAgeSeconds` (§5.12, default 60s) the response is answered from it with **no forge call**; otherwise the PR is refreshed from the forge — **one folded read** (the GraphQL PR observation of §5.42 "Per-poll forge cost", falling back to the REST per-signal reads), the same read the monitor performs — and the result is cached.
  A monitor poll therefore refreshes what the next hover-card read serves, and a read of an unmonitored PR seeds the entry the next read (and a later `ws.pr.snapshot`) serves.
  The `pull` carries the additive `isInMergeQueue?` (below) when that read reported the merge-queue state; on the REST-only fallback the key is absent and `mergeableState` reads `"clean"` for a queued PR.
- **Side effect (behavior only, no wire-shape change; [intent-hq/intentd#1923](https://github.com/intent-hq/intentd/pull/1923))**: the served snapshot is also folded into the daemon-owned PR state of every **non-archived, non-remote** workspace, and every secondary git root belonging to such a workspace (§5.1 / §5.6), that already references the PR **by URL** — the linked `prUrl` or a `pullRequests` pool entry (archived and remote workspaces, and their roots, are never touched).
  The two write sets differ: a referencing **workspace** gets its `pullRequests` pool entry upserted (added when absent — a workspace referencing the PR only through its linked `prUrl` gains the entry) and, when the PR is the linked one, its `prStatus` / `prUrl` / `activePullRequest` scalars updated; a referencing **git root** only updates a pool entry that **already exists** (no entry is created when absent) and, when the PR is the linked one, its `prStatus` / `prUrl` (roots carry no `activePullRequest`).
  Either way a hover-card read after a merge refreshes the sidebar without waiting for the next background sweep.
  **The fold runs on every serve, cache hit or miss** ([intent-hq/intent#5654](https://github.com/intent-hq/intent/issues/5654)) — the same fold `ws.pr.snapshot` (§5.7) performs, since both read through the shared cache: a read that reached the forge folds the fresh record; a cache hit is a **projection**: it writes **only** `isInMergeQueue`, onto a referencing row's persisted copy that is on the **same known `headSha`** as the served snapshot and whose signal differs (so a queue signal seeded into the cache by a snapshot or a monitor poll lands on the pool at the next hover instead of being skipped as a hit), and it never writes anything else — a REST sweep may have refreshed the pool between the cache fill and the hit, so a hit never re-persists the older cached REST-only fields (title, `updatedAt`, `mergeableState`, status); a hit whose signal agrees with the persisted copy writes nothing, a hit whose head differs from the persisted copy (or is unknown on either side) writes nothing, and a hit never costs a forge call.
  Persisted deltas emit the ordinary `pr:updated` (workspace) / `gitRoot:updated` (git root) plus a `workspace:displayStatus-changed` recompute (§6.5); nothing changed means nothing persisted and nothing emitted.
  The fold is **passive** — no relink discovery, no stale-unlink, no PR-monitor baseline write, no extra forge call (the one serve answers both the response and the fold) — and **fail-soft**: a fold failure is logged and never fails the RPC, which still answers `{ pull }`

**`github.pulls.search` details.**

- `GET /search/issues?q=is:pr repo:{o}/{r} is:{state} {author|assignee|review-requested|involves}:@me {query}`; `query` is free text (trimmed; blank == absent; qualifier/boolean tokens are quoted into literals so the `repo:` scope cannot widen); `filter:"all"`+`state:"open"` with no `query` delegates to `github.pulls.list`.
- **`repos` (v10.1, multi-repo search)**: optional extra repositories to search alongside the addressed one, each entry an object whose `owner` and `repo` are GitHub slugs — owner `[A-Za-z0-9-]` (≤ 39 chars), repo `[A-Za-z0-9._-]` (≤ 100 chars, not `.` / `..`), the same rule enforced on the addressed `owner` / `repo` so no value can smuggle extra qualifiers into `q` (any other shape → `-32602` naming the offending `repos[{i}].owner` / `.repo`); entries naming the addressed repo and repeats are dropped (case-insensitive repo identity, first occurrence wins, order kept), and the whole search may span **at most 6** repositories — addressed + extras — else `-32602`, engine untouched.
  A non-empty `repos` always routes through the search API as ONE request whose `q` carries one `repo:` qualifier per repository (`repo:{o}/{r} repo:{o2}/{r2} …`, no per-repo fan-out) with `sort=updated`, so the page is a single updated-desc blend across repos, and every item's `owner` / `repo` names ITS OWN hit's repository (derived from the hit's `html_url` and echoed with the caller's casing for a scoped repo) rather than the request params.
  A multi-repo scope naming a repo the token cannot read (GitHub rejects the whole search with 422 "… cannot be searched …"; other 422s surface as-is) is tolerated: each scoped repo is probed once (`GET /repos/{o}/{r}`), the not-found/forbidden ones are dropped, and the search is retried once over the readable remainder — a scope with nothing droppable surfaces the original `-32603`.
- **Quota**: a non-empty `repos` always routes through `GET /search/issues` — including the blank-query listing the single-repo path serves from `/pulls` — which draws on GitHub's search-API limit (30 requests/min per token) rather than the 5000/h REST budget, so clients should debounce and cache multi-repo calls.
  Absent/empty `repos` keeps the pre-10.1 single-repo routing unchanged; the only shape change is that every item now carries the additive `owner` / `repo` keys (echoing the addressed repo on the single-repo path)

PR detail reads are read-only and use the same owner/host authorization boundary as
`github.pulls.get`. Review and file pages default to 50 entries, capped at 100,
with opaque `nextToken` cursors. `expectedHeadSha` on files rejects a stale head
with `-32005` (`current.headSha`); a head change during the file read also rejects
the page. Unsupported providers fail explicitly. These additions require the
13.2 backend; documentation does not establish a shipped release.

#### Issues

| Method | Params | Result |
| --- | --- | --- |
| github.issues.get | owner (req), repo (req), number (req), workspaceId? | { issue: GithubIssue } — `GET /repos/{owner}/{repo}/issues/{number}` (v9.6; the issue counterpart of `github.pulls.get`, backing the FE's GitHub link hover card). Missing `number` → `-32602` per the namespace conventions above. **Served from a daemon issue cache** ([intent-hq/intent#5610](https://github.com/intent-hq/intent/issues/5610)): the daemon keeps an in-memory issue cache next to the shared PR cache — keyed by `(owner, repo, number)`, holding each issue's last read — governed by the same `prCache.maxAgeSeconds` (§5.12, default 60s): a cached entry younger than that answers the response with **no forge call**; otherwise the issue is fetched once and the result is cached for the next read. Errors (quota exhaustion included) propagate as before and are never cached. Retention mirrors the PR cache's unmonitored policy (10 minutes idle expiry, 256-entry cap, oldest fetch evicted, enforced on every write); in-memory only — a restart starts cold. Result shape unchanged |
| github.issues.list | owner (req), repo (req), state?: "open"\|"closed"\|"all", assignee?, creator?, labels?, sort?: "created"\|"updated"\|"comments", direction?: "asc"\|"desc", limit?, nextToken?, workspaceId? | { issues: GithubIssue[], nextToken? } — `GET /repos/{owner}/{repo}/issues` (items carrying `pull_request` are filtered out) |
| github.issues.search | owner (req), repo (req), filter?: "all"\|"assigned"\|"created"\|"involves", state?: "open"\|"closed", query?, repos?: { owner, repo }[], limit?, nextToken?, workspaceId? | { issues: GithubIssue[], nextToken? } — `GET /search/issues?q=is:issue repo:{o}/{r} [state:{state}] {query}`; `query` is free text (trimmed; blank == absent; qualifier/boolean tokens are quoted into literals so the `repo:` scope cannot widen); `filter` is validated (invalid → `-32603`) but — unlike `github.pulls.search` — adds **no** `@me` qualifier yet (v1 limitation: the engine cannot express issue involvement), so only a non-blank `query` **or a non-empty `repos`** routes through `GET /search/issues`; without either the method delegates to the repo-issue listing (`GET /repos/{o}/{r}/issues`) filtered by state, regardless of `filter`. **`repos` (v10.1)**: the same multi-repo contract as `github.pulls.search` — `[{ owner, repo }]` extras (each a GitHub slug pair; malformed entry → `-32602`), addressed repo and repeats dropped, **at most 6** repositories in total (else `-32602`), ONE search request with one `repo:` qualifier per repository and `sort=updated`, unreadable scoped repos probed-and-dropped with one retry, and each item's `owner` / `repo` names its own hit's repository (from `html_url`); the same **search-API quota** caveat applies — a non-empty `repos` turns even the blank-query listing into a `GET /search/issues` call (30 requests/min per token), so clients should debounce and cache; absent/empty `repos` keeps the single-repo behavior byte-identical |

#### Review comments & threads

**Owner-wide PR search (additive, presence-selected).**
`github.pulls.search({ org: "intent-hq", query?, filter?, state?, limit?, nextToken?, workspaceId? })`
searches across all repositories owned by that login and visible to the authenticated
GitHub account, including repositories absent from Home's sidebar and all workspace
records. The `org` parameter names a Home owner group: it accepts both organization
accounts (for example `intent-hq`) and personal accounts (for example `Wattenberger`).
It issues **one** `GET /search/issues` request per page with `is:pr user:intent-hq`,
`sort=updated`, and `order=desc`; it never enumerates local repositories or falls back
to a single repository, even with a blank query. The normal involvement filters and
free-text sanitization apply. State defaults to `open`; `closed`, `merged`, and `all`
are also accepted (`all` omits the state qualifier). Each returned PR's `owner` / `repo`
comes from its own URL, and `nextToken` uses the existing opaque cursor contract.

`org` must be a nonempty GitHub owner slug (`[A-Za-z0-9-]`, at most 39 characters).
If the key is present, null/non-string/invalid values or **any** simultaneous
`owner`, `repo`, or `repos` key (even null/empty) return `-32602` before the forge call.
Omitting `org` preserves the existing repository-scoped contract above exactly.
An older daemon rejects the org-only form for missing `owner`; clients must expose
unsupported owner-wide search rather than quietly searching only sidebar repos.
`github.repos.search({ query: "user:intent-hq", ... })` is an older-API enumeration
alternative, but it still needs explicit per-repo search batching and a client-side
merged pagination strategy; it is not equivalent to one owner-wide PR page.

Owner-wide search uses GitHub's search quota and visibility/indexing rules. GitHub
limits each query to 1,000 retrievable hits and up to 4,000 searched repositories;
a page outside that window surfaces GitHub's error. A response marked
`incomplete_results` is rejected with `-32603` asking the caller to retry or narrow
the query, instead of presenting the partial page as complete. Clients should debounce,
cache, and describe these as GitHub search results, not an exhaustive inventory.
See [GitHub's search limits](https://docs.github.com/en/rest/search/search#about-search).

Review **comments** are the REST inline comments (`/pulls/{n}/comments`); review **threads** are the
GraphQL `pullRequest.reviewThreads` with resolve state — `resolveThread` / `unresolveThread` map to
the GraphQL `resolveReviewThread` / `unresolveReviewThread` mutations (parity with the FE's
`pr-comment.service.ts`).

| Method | Params | Result |
| --- | --- | --- |
| github.listReviewComments | owner (req), repo (req), number (req), limit?, nextToken?, workspaceId? | { comments: ReviewComment[], nextToken? } — `GET /repos/{owner}/{repo}/pulls/{number}/comments` |
| github.replyReviewComment | owner (req), repo (req), number (req), commentId (req), body (req), workspaceId? | { comment: ReviewComment } — `POST /repos/{owner}/{repo}/pulls/{number}/comments` (`inReplyToId = commentId`) |
| github.getReviewThreads | owner (req), repo (req), number (req), limit?, nextToken?, workspaceId? | { threads: ReviewThread[], nextToken? } — GraphQL `pullRequest.reviewThreads` |
| github.resolveThread | threadId (req), workspaceId? | { isResolved: true } — GraphQL `resolveReviewThread` |
| github.unresolveThread | threadId (req), workspaceId? | { isResolved: false } — GraphQL `unresolveReviewThread` |

#### DTO schemas

```ts
interface GithubRepo {
  owner: string;
  name: string;
  htmlUrl?: string;
  createdAt?: string;     // ISO 8601
  updatedAt?: string;     // ISO 8601
  defaultBranch?: string;
}

interface GithubRepoOwner { // github.repos.owners
  login: string;
  kind: "user" | "organization";
  avatarUrl?: string;
}

interface GithubUser {     // derived identity — never carries the PAT
  login: string;
  avatarUrl: string;
  htmlUrl: string;
}

interface GithubPullRequest {
  number: number;
  title: string;
  body: string;
  state: string;
  htmlUrl: string;
  createdAt: string;
  updatedAt: string;
  mergedAt?: string;
  closedAt?: string;
  user: GithubUser;
  headRef: string;
  baseRef: string;
  headSha: string;
  baseSha: string;
  merged: boolean;
  draft: boolean;
  mergeable?: boolean | null;
  mergeableState?: string;  // the forge's raw merge-state word; a merge-queued PR reads `"clean"` here (REST never reports `"queued"`) — read `isInMergeQueue` instead
  isInMergeQueue?: boolean; // present only when the host reported the merge-queue state (GitHub GraphQL `isInMergeQueue`); absent (never `null`) when unknown — REST-only fallback, older GHES
  mergeQueue?: MergeQueueEntry; // additive, presence-detected: the PR's place in the host's merge queue — present only alongside `isInMergeQueue: true` when the host reported the entry (GitHub GraphQL `PullRequest.mergeQueueEntry`); absent (never `null`) otherwise
  labels: string[];
  assignees?: GithubUser[];
  comments: number;
  reviewComments: number;
  commits: number;
  additions: number;
  deletions: number;
  changedFiles: number;
  owner?: string;          // repository owner — present on `github.pulls.search` items (v10.1); names the hit's own repo
  repo?: string;           // repository name — present on `github.pulls.search` items (v10.1)
}

interface MergeQueueEntry { // shared with the §5.42 `MergeRequirements.mergeQueue`; every key but `position` is presence-detected (omitted, never `null`)
  position: number;         // 1-based place in the queue (GitHub GraphQL `MergeQueueEntry.position`); 1 = next to merge
  queueSize?: number;       // entries currently in the queue, this one included (`mergeQueue.entries.totalCount`)
  state?: string;           // the host's raw entry state word, lowercased — GitHub: `queued` | `awaiting_checks` | `mergeable` | `unmergeable` | `locked`
  enqueuedAt?: string;      // RFC 3339 — when the PR entered the queue
  estimatedTimeToMerge?: number; // the host's estimate, in whole seconds, of how long until this entry merges (GitHub GraphQL `MergeQueueEntry.estimatedTimeToMerge`), passed through as reported — GitHub recomputes it on queue events rather than counting it down, so it is a duration estimate, not a deadline; omitted while the host has no estimate
  failedCheck?: {           // the first check that failed on the entry's merge-group commit (GitHub GraphQL `MergeQueueEntry.headCommit.statusCheckRollup`): of the checks with a failing conclusion, the one that finished first; omitted while none has failed (15.5, additive)
    name: string;           // check-run name, or the status context
    conclusion: string;     // lowercased — `failure` | `timed_out` | `cancelled` | `startup_failure` | `action_required` | `error`
    url?: string;           // the check's details link (a GitHub Actions job URL)
  };
}

interface GithubIssue {
  number: number;
  title: string;
  body?: string;
  state: "open" | "closed";
  htmlUrl: string;
  createdAt: string;       // ISO 8601 — populated from the GitHub payload since v9.6 (was "" before)
  updatedAt: string;       // ISO 8601 — populated since v9.6 (was "" before)
  closedAt?: string;
  user: GithubUser;        // `login` populated since v9.6 (was "" before); `avatarUrl` / `htmlUrl` still ""
  labels: string[];        // shape-preserving default: always [] today
  comments: number;        // shape-preserving default: always 0 today
  owner?: string;          // repository owner (echoed for convenience; on a multi-repo `github.issues.search` names the hit's own repo, v10.1)
  repo?: string;           // repository name
}

interface ReviewComment {  // REST inline review comment
  id: number;
  body: string;
  path: string;
  line: number | null;
  user: { login: string; avatarUrl?: string };
  createdAt: string;
  updatedAt: string;
  inReplyToId?: number;
  htmlUrl: string;
}

interface ReviewThread {   // GraphQL review thread
  id: string;
  isResolved: boolean;
  comments: ReviewThreadComment[];
}

interface ReviewThreadComment {
  id: string;
  body: string;
  author: { login: string };
  path: string;
  line: number | null;
  createdAt: string;
}
```

#### Examples

```json
// → check GitHub auth (validates the resolved token via GET /user)
{ "jsonrpc":"2.0","id":50,"method":"github.authStatus","params":{} }
// ← response (token present and valid, no flow in flight)
{ "jsonrpc":"2.0","id":50,"result":{
  "isConfigured": true, "oauthUrl": "", "configuredButNeedsUpdate": false, "updatedScopes": "",
  "deviceFlow": null } }
```

```json
// → derived identity (no token ever returned)
{ "jsonrpc":"2.0","id":51,"method":"github.getUser","params":{} }
// ← response
{ "jsonrpc":"2.0","id":51,"result":{ "user":{
  "login":"octocat","avatarUrl":"https://avatars.githubusercontent.com/u/1","htmlUrl":"https://github.com/octocat" } } }
```

```json
// → create a PR with the head ref sent verbatim (no login prefix)
{ "jsonrpc":"2.0","id":52,"method":"github.pulls.create",
  "params":{ "owner":"octocat","repo":"hello","title":"Add feature","body":"…",
    "head":"feature/x","base":"main","draft":false } }
// ← response
{ "jsonrpc":"2.0","id":52,"result":{ "pull":{
  "number":42,"title":"Add feature","state":"open","htmlUrl":"https://github.com/octocat/hello/pull/42",
  "headRef":"feature/x","baseRef":"main","draft":false,"merged":false,
  "user":{ "login":"octocat","avatarUrl":"…","htmlUrl":"…" } } } }
```

```json
// → start the OAuth device flow (daemon polls GitHub in the background)
{ "jsonrpc":"2.0","id":53,"method":"github.connect","params":{} }
// ← response — the user enters userCode at verificationUri; flowId identifies THIS flow —
//   pass it to github.cancelAuth { flowId } so a late cancel never aborts a newer flow
{ "jsonrpc":"2.0","id":53,"result":{
  "ok": true, "userCode": "ABCD-1234", "verificationUri": "https://github.com/login/device",
  "expiresIn": 900, "interval": 5, "flowId": "7" } }
// … the user authorizes on github.com; the daemon's background poll persists
//   the token server-side and pushes the terminal transition:
{ "jsonrpc":"2.0","method":"events.event","params":{ "subscriptionId":"…","event":{
  "type":"github:auth-changed", "data":{ "status":"authorized" }, "…":"…" } } }
```

### 5.28 `linear.*` namespace

> The full `linear.*` read surface — `linear.authStatus`, `linear.listIssues`, `linear.searchIssues`, `linear.getIssue`, `linear.viewer`, `linear.listTeams`, `linear.listWorkflowStates`, `linear.listProjects`, `linear.listLabels` — plus the issue-write methods `linear.createIssue` / `linear.updateIssue` are served **daemon-owned** against Linear's GraphQL API (`POST https://api.linear.app/graphql`) via the `intent-linear` crate. The `filter` values map to **typed Linear GraphQL filters server-side**. Only the `linear.listComments` / `linear.createComment` comment surface (no FE shape) remains out of scope — see "Deferred — comments" below. The field names and shapes here are the source of truth for both sides.

> **Auth model — personal API key (no OAuth/device flow).** A local
> daemon has no hosted OAuth callback, so v1 authenticates with a **Linear personal API key**: the
> default `auto` resolution tries the secret-store account `linear.token` first (the daemon's
> file-backed secret store; settable via `settings.update { path: "linear.token" }`, §5.12), then falls back to the
> `LINEAR_API_KEY` environment variable. Linear is GraphQL-only; the key is sent as the **`Authorization: <key>` header
> with NO `Bearer` prefix** for `lin_api_…` personal keys (a future OAuth access token would use
> `Authorization: Bearer <token>` — the prefix differs by credential type).
>
> - `linear.authStatus` validates the resolved key via the GraphQL `viewer` probe and reports
>   connection state.
> - **There is no `linear.connect` / `linear.revoke` / `cancelAuth` wire method.** Unlike `github.*`
>   (which keeps inert no-op `connect`/`revoke` for FE shape parity), Linear exposes **nothing**
>   here: "connect" is `settings.update` on the `linear.token` catalog entry (§5.12) — or set
>   `LINEAR_API_KEY` — "revoke/logout" is `settings.reset { path: "linear.token" }`, and
>   `cancelAuth` was always a pure client-side no-op.
>
> **🔒 Secret guardrail.** The API key is a secret: it is **never logged, echoed, or returned** over
> the wire. Only **derived identity** (the `login` from `viewer`) and the boolean connection state
> cross the wire — never the key itself.

**Field naming.** The DTOs below mirror the FE `src/features/linear-auth/types.ts` shapes
**field-for-field** in this protocol's **camelCase** convention (serde `rename_all = "camelCase"`,
matching `github.*` §5.27 and the rest of the catalog). The wire returns the **flattened
`LinearIssueResult`** — the exact shape the FE's `fetchMyIssues` / `searchIssues` already consume —
so the rewire is zero-FE-change: nested Linear relations (`team` / `state` / `assignee` / `creator`
/ `project` / `labels`) are pre-flattened to scalar / `string[]` fields server-side. Absent
(`None`) optional fields are **omitted** from the JSON.

**Conventions.** All list-style reads take an optional `limit` (a cap on the number of items
returned). For `linear.listIssues`, `linear.searchIssues` and `linear.listProjects` the `limit`
defaults to **50** and is clamped to **[1, 100]** (Linear itself allows 250). The two issue reads
are also **byte-budgeted** like the `github.*` list reads (§5.27 "Byte-budgeted pages"): a page
can hold fewer issues than `limit` with a non-null `nextToken` that resumes inside the same
Linear page, and an issue too large to fit alone is served with its long strings cut and
`contentTruncated: true` (`linear.getIssue` returns it whole). The two issue reads — `linear.listIssues` and `linear.searchIssues` — are
**cursor-paginated** per the §5.5 conventions: they accept an optional **opaque base64**
`nextToken` (the token echoed by a previous page; a malformed token degrades to the first
page, matching the `github.*` reads) and return a
`{ issues: LinearIssueResult[], nextToken: string|null }` envelope where `nextToken` is an
opaque base64 string when another page exists and an explicit `null` on the last page. The
underlying Linear GraphQL `pageInfo.endCursor` / `after` cursor is a server-side detail
clients MUST treat as opaque. Every other Linear arm returns a **bare result** — either a
bare object (`linear.authStatus`, `linear.viewer`, `linear.getIssue`) or a bare array
(`linear.listTeams`, `linear.listWorkflowStates`, `linear.listProjects`,
`linear.listLabels`) — with **no envelope and no cursor** (those catalogs are small and
bounded). Absent (`None`) optional fields are **omitted** from the JSON. Errors reuse the §9
conventions: missing/invalid params → `-32602` (`data.code: "invalid-params"`, e.g. `linear.getIssue`
requires `id` **or** `identifier`, otherwise `Missing required parameter: id`); typed Linear
failures attach machine-readable `error.data.code` values (`not-configured`, `rate-limited`,
`unauthorized` on `-32603`, and `not-found` on `-32602` — see **Errors** below); other
Linear/service failures remain untyped `-32603` internal errors. There are **no** custom numeric
codes.

#### Auth & identity

| Method | Params | Result |
| --- | --- | --- |
| linear.authStatus | workspaceId? | { authenticated, login?, scopes } — `authenticated` = env key resolves **and** the GraphQL `viewer { id name email }` probe succeeds; `login` is the viewer's name/email; `scopes` is always `[]` (Linear's `viewer` returns no key scopes). Never includes the key. |

#### Issues

`filter` maps to a typed Linear GraphQL filter **server-side**.
`linear.listIssues` backs the FE's `fetchMyIssues`; `linear.searchIssues`
backs the FE's `searchIssues`. Both return the paginated `{ issues, nextToken }` envelope
(see Conventions above): pass the returned `nextToken` back as a param to fetch the next page.
`linear.getIssue` resolves a single flattened `LinearIssueResult` by UUID `id` **or** `ENG-123`-style
`identifier` (the engine picks the lookup mode by string shape); it is not consumed by the FE today
but completes the read surface.

| Method | Params | Result |
| --- | --- | --- |
| linear.listIssues | filter?: "assigned"\|"created"\|"subscribed"\|"team"\|"all" (default "assigned"), limit?, nextToken?, workspaceId? | { issues: LinearIssueResult[], nextToken } — the authenticated viewer's issues for the typed `filter`; `nextToken` is an opaque base64 string when another page exists, else `null` |
| linear.searchIssues | query (req), limit?, nextToken?, workspaceId? | { issues: LinearIssueResult[], nextToken } — full-text issue search, same cursor semantics |
| linear.getIssue | id \| identifier (one required — UUID `id` or `ENG-123`-style `identifier`), workspaceId? | LinearIssueResult — one flattened issue |

#### Viewer & catalogs

`linear.viewer` returns the authenticated user as a bare `LinearUser`; the four list methods return
small bounded catalogs (teams, workflow states, projects, labels) as bare DTO arrays. All four
lists accept an optional `limit`. None of these reads are currently consumed by the FE — they are
forward-looking surface for a future create/edit UI.

| Method | Params | Result |
| --- | --- | --- |
| linear.viewer | workspaceId? | LinearUser — the authenticated user |
| linear.listTeams | limit?, workspaceId? | LinearTeam[] |
| linear.listWorkflowStates | limit?, workspaceId? | LinearWorkflowState[] |
| linear.listProjects | limit?, workspaceId? | LinearProject[] — `limit` default **50**, max **100** (clamped; values below 1 become 1). No cursor. |
| linear.listLabels | limit?, workspaceId? | LinearLabel[] |

#### DTO schemas

```ts
interface AuthStatus {          // shared with the auth probe; never carries the API key
  authenticated: boolean;
  login?: string;               // viewer name or email
  scopes: string[];             // always [] — Linear's viewer returns no key scopes
}

interface LinearIssueResult {   // flattened UI shape — matches the FE verbatim
  id: string;
  identifier: string;           // e.g. "ENG-123"
  title: string;
  description?: string;
  url?: string;
  teamName?: string;
  teamKey?: string;             // e.g. "ENG"
  state?: string;               // workflow-state name
  priority?: number;            // Linear priority 0–4
  assignee?: string;            // assignee display name
  labels?: string[];            // label names
  project?: string;             // project name
  creator?: string;             // creator name
  createdAt?: string;           // ISO 8601
  updatedAt?: string;           // ISO 8601
}

interface LinearUser {          // linear.viewer
  id: string;
  name: string;
  displayName?: string;
  email?: string;
  avatarUrl?: string;
}

interface LinearTeam {          // linear.listTeams entry
  id: string;
  key: string;                  // e.g. "ENG"
  name: string;
  description?: string;
}

interface LinearWorkflowState { // linear.listWorkflowStates entry
  id: string;
  name: string;
  type: string;                 // "backlog" | "unstarted" | "started" | "completed" | "canceled"
  description?: string;
  color?: string;
}

interface LinearProject {       // linear.listProjects entry
  id: string;
  name: string;
  description?: string;
  state: string;                // "backlog" | "planned" | "started" | "paused" | "completed" | "canceled"
  url?: string;
}

interface LinearLabel {         // linear.listLabels entry
  id: string;
  name: string;
  description?: string;
  color?: string;
}
```

#### Examples

```json
// → check Linear auth (validates the env key via the GraphQL viewer probe)
{ "jsonrpc":"2.0","id":54,"method":"linear.authStatus","params":{} }
// ← response (LINEAR_API_KEY present and valid)
{ "jsonrpc":"2.0","id":54,"result":{ "authenticated": true, "login": "Ada Lovelace", "scopes": [] } }
```

```json
// → issues assigned to the authenticated viewer (typed filter, no NL prompt)
{ "jsonrpc":"2.0","id":55,"method":"linear.listIssues","params":{ "filter":"assigned","limit":50 } }
// ← response ({ issues, nextToken }; absent optionals omitted; `nextToken` is an
//   opaque base64 string when another page exists — pass it back to fetch the next page)
{ "jsonrpc":"2.0","id":55,"result":{ "issues":[
  { "id":"a1b2","identifier":"ENG-123","title":"Fix the widget","state":"In Progress",
    "teamName":"Engineering","teamKey":"ENG","priority":2,"assignee":"Ada Lovelace",
    "labels":["bug"],"url":"https://linear.app/acme/issue/ENG-123" } ],
  "nextToken":"eyJjIjoiY3Vyc29yLTIifQ" } }
```

```json
// → full-text issue search (next page via the returned token)
{ "jsonrpc":"2.0","id":56,"method":"linear.searchIssues","params":{ "query":"widget","limit":20,"nextToken":"eyJjIjoiY3Vyc29yLTIifQ" } }
// ← response (last page → explicit `nextToken: null`)
{ "jsonrpc":"2.0","id":56,"result":{ "issues":[
  { "id":"a1b2","identifier":"ENG-123","title":"Fix the widget","teamKey":"ENG",
    "url":"https://linear.app/acme/issue/ENG-123" } ], "nextToken":null } }
```

```json
// → one issue by ENG-123 identifier (or pass `id` for a UUID)
{ "jsonrpc":"2.0","id":57,"method":"linear.getIssue","params":{ "identifier":"ENG-123" } }
// ← response (single flattened LinearIssueResult; absent optionals omitted)
{ "jsonrpc":"2.0","id":57,"result":
  { "id":"a1b2","identifier":"ENG-123","title":"Fix the widget","state":"In Progress",
    "teamKey":"ENG","url":"https://linear.app/acme/issue/ENG-123" } }
```

```json
// → the authenticated user
{ "jsonrpc":"2.0","id":58,"method":"linear.viewer","params":{} }
// ← response (bare LinearUser; absent optionals omitted)
{ "jsonrpc":"2.0","id":58,"result":
  { "id":"u1","name":"Ada Lovelace","displayName":"ada","email":"ada@example.com" } }
```

```json
// → list teams (bare array; optional limit caps the result)
{ "jsonrpc":"2.0","id":59,"method":"linear.listTeams","params":{ "limit":50 } }
// ← response (bare LinearTeam[])
{ "jsonrpc":"2.0","id":59,"result":[
  { "id":"t1","key":"ENG","name":"Engineering" } ] }
```

#### Writes — P2 (createIssue / updateIssue)

`linear.createIssue` runs the `issueCreate` GraphQL mutation; `linear.updateIssue` runs
`issueUpdate`. The router validates the required wire fields up front — `createIssue` requires a
non-empty `title` **and** `teamId`, `updateIssue` requires a non-empty `issueId` (otherwise
`-32602` `Missing required parameter: <field>`) — and forwards only the fields present. Both return
the **flattened `LinearIssueResult`** (the same shape as the reads). Typed Linear failures carry
the structured `error.data.code` values below (and any other Linear/service failure remains `-32603`).
🔒 The API key is never logged, echoed, or returned.

| Method | Params | Result |
| --- | --- | --- |
| linear.createIssue | title (req), teamId (req), description?, assigneeId?, stateId?, priority?, labelIds?, workspaceId? | LinearIssueResult — the created issue, flattened |
| linear.updateIssue | issueId (req), title?, description?, assigneeId?, stateId?, priority?, workspaceId? | LinearIssueResult — the updated issue, flattened |

##### DTO schemas

```ts
interface CreateIssueRequest {  // linear.createIssue — `title` + `teamId` required
  title: string;
  teamId: string;
  description?: string;
  assigneeId?: string;
  stateId?: string;
  priority?: number;            // Linear priority 0–4
  labelIds?: string[];
}

interface UpdateIssueRequest {  // linear.updateIssue — `issueId` required; rest optional
  issueId: string;
  title?: string;
  description?: string;
  assigneeId?: string;
  stateId?: string;
  priority?: number;            // Linear priority 0–4
}
```

##### Examples

```json
// → create an issue (title + teamId required)
{ "jsonrpc":"2.0","id":60,"method":"linear.createIssue",
  "params":{ "title":"New issue","teamId":"team-uuid","priority":2,"labelIds":["l1"] } }
// ← response (flattened LinearIssueResult; absent optionals omitted)
{ "jsonrpc":"2.0","id":60,"result":
  { "id":"a1b2","identifier":"ENG-200","title":"New issue","teamKey":"ENG","priority":2,
    "url":"https://linear.app/acme/issue/ENG-200" } }
```

```json
// → missing required `teamId` → -32602
{ "jsonrpc":"2.0","id":61,"method":"linear.createIssue","params":{ "title":"X" } }
// ← error
{ "jsonrpc":"2.0","id":61,"error":{ "code":-32602,"message":"Missing required parameter: teamId" } }
```

```json
// → update an issue (issueId required; only present fields are sent through IssueUpdateInput)
{ "jsonrpc":"2.0","id":62,"method":"linear.updateIssue",
  "params":{ "issueId":"uuid-1","title":"Updated","stateId":"s1" } }
// ← response (flattened LinearIssueResult)
{ "jsonrpc":"2.0","id":62,"result":
  { "id":"uuid-1","identifier":"ENG-123","title":"Updated","state":"Done",
    "url":"https://linear.app/acme/issue/ENG-123" } }
```

```json
// → not-configured (no linear.token or LINEAR_API_KEY) → -32603 with error.data.code
{ "jsonrpc":"2.0","id":63,"method":"linear.createIssue","params":{ "title":"X","teamId":"t1" } }
// ← error
{ "jsonrpc":"2.0","id":63,"error":{
  "code":-32603,
  "message":"linear not configured: linear: no API key found (set linear.token or LINEAR_API_KEY)",
  "data":{ "code":"not-configured" } } }
```

#### Errors

All `linear.*` methods map typed Linear failure categories onto structured `error.data = { code }`
fields using standard JSON-RPC numeric codes (§9), preserving the descriptive human `error.message`:

| Code (`error.data.code`) | Numeric code | When / client action |
| --- | --- | --- |
| `not-configured` | `-32603` | No Linear API key is configured (`linear.token` or `LINEAR_API_KEY` missing). Prompt the user to connect Linear in Settings. |
| `rate-limited` | `-32603` | Linear rate-limited the request (HTTP 429 or GraphQL `RATELIMITED`). Back off and retry; do not treat as unconfigured. |
| `unauthorized` | `-32603` | Linear rejected the configured API key (HTTP 401/403 or GraphQL `AUTHENTICATION_ERROR`). Note: `linear.authStatus` folds rejected credentials into `{ authenticated: false, scopes: [] }` instead of erroring. |
| `not-found` | `-32602` | The requested Linear entity (such as an issue on `linear.getIssue` or `viewer`) does not exist. |

Invalid or missing request parameters return `-32602` with `error.data = { code: "invalid-params" }`.
Other Linear API, configuration, or decode errors surface as untyped `-32603` internal errors with
the descriptive detail in `error.data`. Additive: older daemons flattened all Linear failures into
untyped `-32603` internal errors, so clients that need backward compatibility check
`error.data.code` first and fall back to the legacy message text.

#### Deferred — comments (NOT in this phase)

The read surface (P0 + P1) and the P2 issue writes ship now (above). Only the comment surface
remains **out of scope** and is listed so it is anticipated:

- **Comments (no FE shape):** `linear.listComments` / `linear.createComment` — comments are not
  modeled in the FE at all. Do **not** build unless a feature requires them.

When built, the comment methods extend this `linear.*` namespace additively (with their own §9
error rows and any events) and do not change the contract above.

### 5.29 `sentry.*` namespace

> The full `sentry.*` surface — the reads
> `sentry.authStatus`, `sentry.listIssues`, `sentry.searchIssues`,
> `sentry.listProjects`, `sentry.getIssue`; and the writes `sentry.resolveIssue`,
> `sentry.ignoreIssue`, `sentry.assignIssue` — is served **daemon-owned** against Sentry's REST
> API (`GET https://sentry.io/api/0/organizations/{org}/issues/`) via the `intent-sentry`
> crate (wire arm: `intent-services` `sentry_ops` → `intent-transport` router). The `status`
> filter maps to a **typed `is:<status>` clause** server-side, and `query` is forwarded
> verbatim as the Sentry search string. The field names and shapes here are the source of
> truth for both sides.

> **Auth model — saved token + org (no OAuth/device flow, no `connect`/`revoke`).** A local
> daemon has no hosted OAuth callback, so v1 authenticates with a **Sentry
> user/internal-integration auth token + organization slug**. The daemon reads the saved
> account settings on each call: `accounts.sentry.organization` (organization slug) and the
> `accounts.sentry.token` secret, both written through `settings.update`. Only a half that is
> unset falls back to `SENTRY_ORG` / `SENTRY_API_TOKEN`; a saved token that cannot be read
> fails the call with `-32603`. Sentry is REST-only; the token is sent as the
> **`Authorization: Bearer <token>`** header.
>
> - `sentry.authStatus` validates the resolved pair via `GET /organizations/{org}/` and reports
>   connection state.
> - **There is no `sentry.connect` / `sentry.revoke` / `cancelAuth` wire method.** As with
>   `linear.*`, Sentry exposes **nothing** here: "connect" saves the token + org through
>   `settings.update` (no restart needed), "revoke/logout" is a local "forget token" action,
>   and `cancelAuth` was always a pure client-side no-op.
>
> **🔒 Secret guardrail.** The auth token is a secret: it is **never logged, echoed, or returned**
> over the wire. Only **derived identity** (the `organization` slug) and the boolean connection
> state cross the wire — never the token itself.

**Field naming.** The DTOs below mirror the FE `src/features/sentry-auth/types.ts` shapes
**field-for-field** in this protocol's **camelCase** convention (serde `rename_all =
"camelCase"`, matching `github.*` §5.27 / `linear.*` §5.28 and the rest of the catalog). The
wire returns the **flattened `SentryIssueResult`** — the exact shape the FE's `fetchIssues` /
`searchIssues` already consume — so the rewire is zero-FE-change: nested Sentry relations
(`project` → `projectName`/`projectSlug`, `metadata` → `type`/`value`/`filename`/`function`,
`permalink` → `url`) are pre-flattened to scalar fields server-side. Absent (`None`) optional
fields are **omitted** from the JSON.

**Conventions.** All list-style reads take an optional `limit` (a cap on the number of items
returned). The two issue reads — `sentry.listIssues` and `sentry.searchIssues` — are
**cursor-paginated** per the §5.5 conventions (parity with `linear.listIssues` /
`linear.searchIssues`, §5.28): they accept an optional **opaque base64** `nextToken` (the
token echoed by a previous page; a malformed token degrades to the first page, matching the
`github.*` reads) and return a `{ issues: SentryIssueResult[], nextToken: string|null }`
envelope where `nextToken` is an opaque base64 string when another page exists and an
explicit `null` on the last page. The underlying Sentry `Link`-header page cursor is a
server-side detail clients MUST treat as opaque. Every other Sentry arm returns a **bare
result** — either a bare object (`sentry.authStatus`, `sentry.getIssue`, the P2 writes) or a
bare array (`sentry.listProjects`) — with **no envelope and no cursor**. Absent (`None`)
optional fields are **omitted** from the JSON.
Errors reuse the §9 conventions: missing/invalid params → `-32602` (e.g. `sentry.searchIssues`
requires `query`, otherwise `Missing required parameter: query`; an invalid `status` not in
`unresolved`|`resolved`|`ignored`|`all` → `Invalid params: status must be one of: unresolved,
resolved, ignored, all`); a credential pair that is **absent or fails the org probe** ("not
configured"), and any other Sentry/service failure → `-32603` with a descriptive `message`
(e.g. `"Sentry is not configured."`). There are **no** custom numeric codes.

#### Auth & identity

| Method | Params | Result |
| --- | --- | --- |
| sentry.authStatus | workspaceId? | { authenticated, organization?, error? } — `authenticated` = env credential pair resolves **and** the `GET /organizations/{org}/` probe succeeds; `organization` is the resolved org slug (derived identity only — never the token); `error` is a descriptive failure string when the probe fails. Never includes the token. |

#### Issues

`status` maps to a typed `is:<status>` clause **server-side**;
`query` is forwarded verbatim as the Sentry search string.
`sentry.listIssues` backs the FE's `fetchIssues`; `sentry.searchIssues` backs the FE's
`searchIssues`. Both return the paginated `{ issues, nextToken }` envelope (see Conventions
above): pass the returned `nextToken` back as a param to fetch the next page.

| Method | Params | Result |
| --- | --- | --- |
| sentry.listIssues | project?, status?: "unresolved"\|"resolved"\|"ignored"\|"all" (default "unresolved"; any other value → `-32602`), query?, limit?, nextToken?, workspaceId? | { issues: SentryIssueResult[], nextToken } — issues matching the typed `is:<status>` clause (combined with optional `project` slug and free-text `query`); `nextToken` is an opaque base64 string when another page exists, else `null` |
| sentry.searchIssues | query (req — missing → `-32602`), project?, limit?, nextToken?, workspaceId? | { issues: SentryIssueResult[], nextToken } — full-text issue search, same cursor semantics |
| sentry.getIssue | id \| shortId (one required — UUID/numeric `id` or `WEB-1`-style `shortId`; both missing → `-32602`), workspaceId? | SentryIssueResult — one flattened issue |

#### Projects (P1)

`sentry.listProjects` returns the configured organization's projects as a bare `SentryProject[]`
(parity with `linear.listTeams` / `linear.listProjects`); it accepts an optional `limit`. Not
consumed by the FE today — forward-looking surface for a future project picker.

| Method | Params | Result |
| --- | --- | --- |
| sentry.listProjects | limit?, workspaceId? | SentryProject[] |

#### Writes — P2 (resolve / ignore / assign)

`sentry.resolveIssue` / `sentry.ignoreIssue` mutate the issue's status (`resolved` / `ignored`);
`sentry.assignIssue` sets the assignee. All three require a **non-empty `id`** (otherwise `-32602`
`Missing required parameter: id`); `assignIssue`'s `assignedTo` is **optional — an absent value
unassigns** the issue. Each returns the updated flattened `SentryIssueResult`. A credential pair
that is **absent or fails the org probe** ("not configured"), and any other Sentry/service failure
→ `-32603`. 🔒 The auth token is never logged, echoed, or returned.

| Method | Params | Result |
| --- | --- | --- |
| sentry.resolveIssue | id (req), workspaceId? | SentryIssueResult — the issue with `status: "resolved"` |
| sentry.ignoreIssue | id (req), workspaceId? | SentryIssueResult — the issue with `status: "ignored"` |
| sentry.assignIssue | id (req), assignedTo? (absent = unassign), workspaceId? | SentryIssueResult — the issue after (un)assignment |

#### DTO schemas

```ts
interface SentryAuthState {       // shared with the auth probe; never carries the token
  authenticated: boolean;
  organization?: string;          // resolved org slug (derived identity only)
  error?: string;                 // descriptive failure when the probe fails
}

interface SentryProject {         // sentry.listProjects entry
  id: string;
  slug: string;
  name: string;
  platform?: string;
  isMember?: boolean;
}

interface SentryIssueResult {     // flattened UI shape — matches the FE verbatim
  id: string;
  shortId: string;                // e.g. "PROJ-1"
  title: string;
  culprit?: string;
  status: "unresolved" | "resolved" | "ignored";
  level: "error" | "warning" | "info" | "fatal" | "debug";
  count: string;                  // total event count (Sentry returns a string)
  userCount: number;
  firstSeen: string;              // RFC-3339
  lastSeen: string;               // RFC-3339
  projectName: string;
  projectSlug: string;
  url?: string;                   // Sentry `permalink`
  type?: string;                  // metadata.type, e.g. "TypeError"
  value?: string;                 // metadata.value
  filename?: string;              // metadata.filename
  function?: string;              // metadata.function
}
```

#### Examples

```json
// → check Sentry auth (validates the resolved credential pair via the GET /organizations/{org}/ probe)
{ "jsonrpc":"2.0","id":70,"method":"sentry.authStatus","params":{} }
// ← response (token + org resolved and valid)
{ "jsonrpc":"2.0","id":70,"result":{ "authenticated": true, "organization": "acme" } }
```

```json
// → unresolved issues across the org (typed `is:unresolved` clause, no NL prompt)
{ "jsonrpc":"2.0","id":71,"method":"sentry.listIssues","params":{ "status":"unresolved","limit":50 } }
// ← response ({ issues, nextToken }; absent optionals omitted; `nextToken` is an
//   opaque base64 string when another page exists — pass it back to fetch the next page)
{ "jsonrpc":"2.0","id":71,"result":{ "issues":[
  { "id":"1","shortId":"WEB-1","title":"TypeError: foo is not a function","status":"unresolved",
    "level":"error","count":"12","userCount":3,"firstSeen":"2026-01-01T00:00:00Z",
    "lastSeen":"2026-01-02T00:00:00Z","projectName":"Web","projectSlug":"web",
    "type":"TypeError","filename":"src/app.ts",
    "url":"https://sentry.io/organizations/acme/issues/1/" } ],
  "nextToken":"eyJjIjoiMDoxMDA6MCJ9" } }
```

```json
// → full-text issue search (next page via the returned token)
{ "jsonrpc":"2.0","id":72,"method":"sentry.searchIssues","params":{ "query":"TypeError","limit":20,"nextToken":"eyJjIjoiMDoxMDA6MCJ9" } }
// ← response (last page → explicit `nextToken: null`)
{ "jsonrpc":"2.0","id":72,"result":{ "issues":[
  { "id":"1","shortId":"WEB-1","title":"TypeError: foo is not a function","status":"unresolved",
    "level":"error","count":"12","userCount":3,"firstSeen":"2026-01-01T00:00:00Z",
    "lastSeen":"2026-01-02T00:00:00Z","projectName":"Web","projectSlug":"web",
    "url":"https://sentry.io/organizations/acme/issues/1/" } ], "nextToken":null } }
```

```json
// → missing required `query` → -32602
{ "jsonrpc":"2.0","id":73,"method":"sentry.searchIssues","params":{} }
// ← error
{ "jsonrpc":"2.0","id":73,"error":{ "code":-32602,"message":"Missing required parameter: query" } }
```

```json
// → invalid `status` → -32602 (verbatim message)
{ "jsonrpc":"2.0","id":74,"method":"sentry.listIssues","params":{ "status":"bogus" } }
// ← error
{ "jsonrpc":"2.0","id":74,"error":{
  "code":-32602,"message":"status must be one of: unresolved, resolved, ignored, all" } }
```

```json
// → not-configured (no token + org pair resolved, or org probe fails) → -32603
{ "jsonrpc":"2.0","id":75,"method":"sentry.listIssues","params":{} }
// ← error
{ "jsonrpc":"2.0","id":75,"error":{ "code":-32603,"message":"Sentry is not configured." } }
```

```json
// → one issue by shortId (or pass `id` for a UUID/numeric id)
{ "jsonrpc":"2.0","id":76,"method":"sentry.getIssue","params":{ "shortId":"WEB-1" } }
// ← response (single flattened SentryIssueResult; absent optionals omitted)
{ "jsonrpc":"2.0","id":76,"result":
  { "id":"1","shortId":"WEB-1","title":"TypeError: foo is not a function","status":"unresolved",
    "level":"error","count":"12","userCount":3,"firstSeen":"2026-01-01T00:00:00Z",
    "lastSeen":"2026-01-02T00:00:00Z","projectName":"Web","projectSlug":"web",
    "url":"https://sentry.io/organizations/acme/issues/1/" } }
```

```json
// → getIssue with neither `id` nor `shortId` → -32602
{ "jsonrpc":"2.0","id":77,"method":"sentry.getIssue","params":{} }
// ← error
{ "jsonrpc":"2.0","id":77,"error":{ "code":-32602,"message":"Missing required parameter: id" } }
```

```json
// → list the org's projects (bare SentryProject[]; optional limit caps the result)
{ "jsonrpc":"2.0","id":78,"method":"sentry.listProjects","params":{ "limit":25 } }
// ← response (bare SentryProject[]; absent optionals omitted)
{ "jsonrpc":"2.0","id":78,"result":[
  { "id":"1","slug":"web","name":"Web","platform":"javascript","isMember":true } ] }
```

```json
// → resolve an issue (id required) → updated flattened issue with status "resolved"
{ "jsonrpc":"2.0","id":79,"method":"sentry.resolveIssue","params":{ "id":"1" } }
// ← response
{ "jsonrpc":"2.0","id":79,"result":
  { "id":"1","shortId":"WEB-1","title":"TypeError: foo is not a function","status":"resolved",
    "level":"error","count":"12","userCount":3,"firstSeen":"2026-01-01T00:00:00Z",
    "lastSeen":"2026-01-02T00:00:00Z","projectName":"Web","projectSlug":"web",
    "url":"https://sentry.io/organizations/acme/issues/1/" } }
```

```json
// → assign an issue; omit `assignedTo` to unassign
{ "jsonrpc":"2.0","id":80,"method":"sentry.assignIssue","params":{ "id":"1","assignedTo":"user-1" } }
// ← response (updated flattened SentryIssueResult)
{ "jsonrpc":"2.0","id":80,"result":
  { "id":"1","shortId":"WEB-1","title":"TypeError: foo is not a function","status":"unresolved",
    "level":"error","count":"12","userCount":3,"firstSeen":"2026-01-01T00:00:00Z",
    "lastSeen":"2026-01-02T00:00:00Z","projectName":"Web","projectSlug":"web",
    "url":"https://sentry.io/organizations/acme/issues/1/" } }
```

```json
// → a write with a missing/empty `id` → -32602
{ "jsonrpc":"2.0","id":81,"method":"sentry.resolveIssue","params":{} }
// ← error
{ "jsonrpc":"2.0","id":81,"error":{ "code":-32602,"message":"Missing required parameter: id" } }
```

### Collaboration-only identity credentials *(10.9)*

[§5.49](./shared-host-membership.md#collaboration-credential-purpose) defines the
separate `identity.authStatus`, `identity.connect`, `identity.cancelAuth`,
`identity.revoke`, `identity.getUser` and `identity.select` methods. They reuse the
forge engines above with an isolated collaboration credential purpose; they never
write repository tokens or feed Git/child-process credential resolution. The old
`sourceControl.*` auth methods and GitHub aliases retain their repository purpose.

The generic proof methods above accept optional `purpose: "repository" |
"collaboration"` (default repository); collaboration creation also requires
`expectedIdentity` with the exact provider/instance/stable-ID triple. Results and
legacy aliases retain their shapes. Send the new purpose only after the local
daemon advertises `collaborationIdentity: 1`; do not send it optimistically to an
older daemon that might ignore it. GitHub collaboration authorization requests
gist permission, not repo/workflow merely for a join; GitLab public-snippet proof
still requires api. Report actual granted scopes, including unknown, accurately.

Repository connect/revoke and ordinary profile refresh no longer re-key or unlink
an established person under this contract. Explicit selection remains fenced
against stale credential/identity work, and stored Intent membership/sessions
survive repository account changes. Invite issuance uses Intent owner/member
authority without a working-forge/profile prerequisite; restricted pin/proof reads
still fail with the existing actionable `identity-unverifiable` discriminator.

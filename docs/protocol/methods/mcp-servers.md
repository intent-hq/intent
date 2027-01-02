> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.22 `mcp.servers.*`.

Routing-only `workspaceId?` additions below are [prepared contract fields](../workspace-routing.md), optional on direct daemons and required for future forwarded workspace calls; existing scope and results are unchanged.

### 5.22 `mcp.servers.*`

The **external** MCP-server lifecycle/config surface, backed by the `mcp.servers` setting
(**sensitive** — §5.12; secrets in `env`/`headers` are redacted on the wire). This is the
**user-facing** management surface: register, edit,
enable/disable, and restart MCP servers the daemon hosts. It is **distinct** from the **agent→BE
MCP callback**, which lets a running agent reach BE-hosted MCP tools
and surfaces as the `mcp:notification` event — that callback has no `mcp.servers.*` method. Health
and lifecycle transitions are pushed via `mcp.servers:status-changed` (§6.5).

> **`workspace_api` output shaping (agent callback, new in intentd).** Two `workspaceApi.*`
> settings (§5.12) shape the plain success body of the agent-facing MCP `workspace_api` tool;
> both are read live per invocation (a settings-read failure falls back to the catalog
> defaults). **TOON encoding** (`workspaceApi.toonOutput`, default `true`): object/array JS
> results are TOON-encoded (token-efficient) instead of pretty JSON; scalars, strings,
> booleans, numbers, and `null` keep pretty JSON, a value the TOON encoder rejects falls
> back to pretty JSON, and setting the knob `false` restores pretty JSON for everything.
> **Oversized-output redirect** (`workspaceApi.maxOutputChars`, default `25000`, `0` =
> unlimited): when the final rendered text body (post-TOON) exceeds the limit, the FULL
> output is written to `<workspace-folder>/tool-outputs/<utc-timestamp>-<short-id>.<toon|json>`
> — the workspace's own folder (today's layout: `<workspaces-root>/<workspace-name>/tool-outputs/`),
> a **sibling of the repo checkout**, never inside the git tree, so it needs no git
> exclusion and the worktree-rooted `ws.file.*` surface cannot reach it — and the tool
> returns a pointer message instead, carrying the total character count, the configured
> limit, the absolute file path, a **2,000-char head preview**, and inspection hints
> (grep/head/tail/ranged reads rather than reading the file whole). Error results and the
> `__mcpContentItems` resource pass-through are exempt from both knobs, and a redirect
> that cannot be written (e.g. no resolvable workspace directory) returns the untruncated
> output — the tool call never fails because of the redirect.
> **Reduced images:** the image an agent sees from `ws.note.readAsset` and
> `ws.desktop.screenshot` is at most 1280 px on its long edge (`maxEdge` asks for another
> size, up to 2000) and re-encoded as JPEG when it is larger than that or than 200 KB. The
> stored asset, `note.readAsset` over RPC and the `data` a script reads keep the original.
> `ws.browser.exec` screenshots a client returns inline are stored as assets, and the result
> carries `assetUrl` instead of the bytes.

| Method | Params | Result |
| --- | --- | --- |
| mcp.servers.list | workspaceId? | { servers: McpServerConfig[] } — sensitive `env`/`headers` redacted; with `workspaceId` every entry adds `workspaceDisabled: boolean` (see "Per-workspace disable") |
| mcp.servers.create | config (req): McpServerConfig | { server: McpServerConfig } |
| mcp.servers.update | serverId (req), config (req): McpServerConfig | { server: McpServerConfig } |
| mcp.servers.delete | serverId (req) | { success: true } |
| mcp.servers.toggle | serverId (req), enabled (req): boolean, workspaceId? | { status: McpServerStatus } — enable starts the server, disable stops it (replaces start/stop). With `workspaceId` the toggle is workspace-scoped instead and returns { status, workspaceDisabled } (see "Per-workspace disable") |
| mcp.servers.restart | serverId (req) | { status: McpServerStatus } — authoritative stop-then-start: reset the current connection/session, then perform a fresh launch or remote probe |
| mcp.servers.getStatus | serverId (req), workspaceId? | { status: McpServerStatus } — optional point read; live updates arrive via `mcp.servers:status-changed` |

- **McpServerConfig** — `{ id, name, transport: "stdio"|"http"|"sse", command?, args?: string[],
  env?: object, url?, headers?: object, enabled: boolean, scope?: "user"|"workspace", plugin? }`. `command`
  / `args` / `env` apply to `stdio`; `url` / `headers` describe `http`/`sse`. All three
  transports are supported: `stdio` servers are spawned as daemon child processes, while
  `http`/`sse` servers are **probed from the daemon host** (see "Remote transports" below) —
  the daemon never proxies agent traffic to them through this surface; it verifies and reports
  their health. Sensitive `env` and
  `headers` values are **redacted** (presence/placeholder only) on `list`/`create`/`update`
  responses, mirroring `settings.*` (§5.12).
- **Plugin servers** ([§5.57](./plugins.md)) — when `agentPlugins: 1` is advertised, the
  servers of enabled Agent Plugins are listed with the user's servers. Their `id` is
  `plugin:<plugin>/<server>`, `name` is `<plugin>-<server>`, and `plugin` names the plugin;
  user servers never carry `plugin`. Their definitions are derived from the plugin on every
  read and never stored: `update` and `delete` refuse them with `-32602`, and `create`
  refuses any `id` that starts with `plugin:`. Everything else is the same as for a user
  server: `toggle` (global, through `mcp.disabledServers`, and per workspace), `restart`,
  `getStatus`, status events, OAuth sign-in, `ws.mcp.*` and the agent session MCP set. A
  plugin server whose `name` matches a user server's is skipped.
- **Placeholder-preserve on write** ([intent-hq/intentd#1730](https://github.com/intent-hq/intentd/pull/1730),
  fixes [intent-hq/intent#1181](https://github.com/intent-hq/intent/issues/1181)) — because
  reads are redacted, the natural `list` → edit → `update` round trip echoes the `********`
  placeholder back; `mcp.servers.update` therefore merges the incoming `env`/`headers` over
  the stored config **per key**: a placeholder value **keeps the stored value** (dropped when
  the stored config has no such key), any other literal **sets/replaces** it, and an absent
  key **deletes** it. The merged config is what is persisted and what the restart (above)
  probes with. `mcp.servers.create` **rejects** a placeholder value with `-32602` — there is
  no stored secret to resolve it against. Responses stay redacted; no wire-shape change.
- **McpServerStatus** — `{ serverId, state: "stopped"|"starting"|"running"|"auth_required"|"error", pid?,
  toolCount?, lastError?, startedAt?, protocolVersion?, extensions?, requiredScopes? }`. `toolCount` is the number of tools the server advertised
  once connected. `pid` is stdio-only (remote servers have no process). `protocolVersion` (additive, optional) is the
  negotiated MCP revision (e.g. `"2026-07-28"` or `"2025-11-25"`). `extensions` (additive, optional `string[]`) lists
  advertised server extension IDs such as `"io.modelcontextprotocol/events"`. `requiredScopes` (additive, optional
  `string[]`) is present on `auth_required` when an HTTP 403 `WWW-Authenticate: Bearer error="insufficient_scope"`
  challenge specified step-up scopes. For remote servers,
  `state: "running"` means the probe succeeded, `state: "auth_required"` means the endpoint
  rejected credentials with HTTP 401/403, `state: "error"` carries any other probe failure in
  `lastError`, and `startedAt` is the first successful probe time — preserved across consecutive
  `running` re-probes, so it reads as "reachable since".
- **MCP 2026-07-28 dual-era negotiation** — the daemon client speaks **MCP `2026-07-28`**
  (stateless per-request `_meta`, `server/discover`, `resultType`, `Mcp-Method`/`Mcp-Name`/`Mcp-Param-*`
  headers with Base64 sentinel encoding, `subscriptions/listen`, `ttlMs`/`cacheScope` caching,
  empty-string pagination cursors, JSON Schema 2020-12, and non-`ping` `server/discover` health checks)
  and automatically falls back to legacy `initialize` handshakes (`2025-11-25` down to `2024-11-05`)
  for older stdio and Streamable HTTP servers.
- **Remote transports (`http`/`sse`)** — starting a remote config (via `toggle`/`restart`/boot
  autostart) runs a network probe from the daemon host instead of spawning a process:
  - `http` probes with `server/discover` (stateless `2026-07-28` POST) first and falls back to the
    legacy `initialize` → `notifications/initialized` → `tools/list` → `DELETE` sequence when the
    endpoint returns a non-modern error. For modern servers, no `Mcp-Session-Id` or `DELETE` is used;
    `tools/list` populates `toolCount` and honors `ttlMs`/`cacheScope` caching plus
    `subscriptions/listen` `list_changed` invalidations.
  - `sse` is a **reachability probe only**: a GET with `Accept: text/event-stream` must answer
    2xx (the stream body is never read; full SSE sessions are out of scope), so an `sse`
    server's `running` status never carries `toolCount`.
  - Authentication: the client runs the initial OAuth flow and saves its token bag through
    `mcp.oauth.*`; the daemon owns later persistence, refresh, injection, and lifecycle status.
    When configured `headers` do not contain `Authorization`, the daemon reads
    the saved server id's `mcp.oauth.*` bag, refreshes it when required (§5.22.1), and attaches
    the resulting header to probes and forwarded `tools/list`/`tools/call` requests. An explicit
    configured header always wins. Token material never appears in status, events, logs, or tool
    errors. A 401/403 during either a probe or forwarded HTTP tool request moves the tracked remote
    server to `auth_required`; a successful restart/re-probe moves it back to `running`.
  - Bounds and failure shaping: each request is bounded at 10 s and the whole probe at 15 s;
    redirects are **never followed** (configured `headers` may carry credentials that would
    otherwise be forwarded cross-host); failures map to actionable `lastError` strings —
    connect failure → "unreachable from daemon host: <url>", timeout → "timed out connecting
    to <url>", HTTP 401/403 → `auth_required` with "authentication failed (HTTP <code>) —
    authenticate or check configured credentials", 5xx → "server error (HTTP <code>)".
  - Lifecycle differences from stdio: a **failed probe keeps the entry tracked in `error` or
    `auth_required`**
    (unlike a failed stdio spawn, which drops back to `stopped`), so the health sweep re-probes
    it; the periodic health sweep (30 s cadence) **re-probes** remote servers concurrently
    (each bounded by the 15 s probe timeout, so a slow endpoint cannot starve the stdio pings)
    and flips status on transition — remote servers are **never auto-restarted** and have no
    consecutive-failure count (there is no process to restart, only status to flip);
    `mcp.servers:status-changed` (§6.5) is emitted only on an actual state transition, with
    `startedAt` preserved across consecutive `running` probes. `mcp.servers.update` restarts
    an **eligible enabled** server, including one without a tracked runtime after creation or a
    failed launch, so the saved URL/credentials are applied immediately. Eligibility requires
    `config.enabled`, `mcp.enableUserServers`, and absence from `mcp.disabledServers`; a save
    stops any tracked runtime when one of those gates disables it. The saved definition and
    server id are preserved even if the new endpoint fails its probe. This governs the daemon
    connection, not provider-native MCP sessions configured at agent launch. `restart` remains
    an authoritative reset before a fresh probe. No method names or wire fields change.

```json
// → request — enable (start) an MCP server
{ "jsonrpc":"2.0","id":61,"method":"mcp.servers.toggle",
  "params":{ "serverId":"srv-fs","enabled":true } }
// ← response (emits mcp.servers:status-changed)
{ "jsonrpc":"2.0","id":61,"result":{ "status":{
  "serverId":"srv-fs","state":"running","pid":4821,"toolCount":7,"startedAt":1750000000000 } } }
```

- **Per-workspace disable** — a second, workspace-scoped disabled layer sits over the global
  setting: **a global disable always wins; the workspace layer only narrows an
  otherwise-enabled server.**
  - `mcp.servers.toggle` with `workspaceId` sets (`enabled: false`) or clears
    (`enabled: true`) the per-workspace disabled marker for that server **only** — the
    global config's `enabled` flag, `mcp.disabledServers`, and the hub lifecycle are
    untouched (the hub is one shared runtime; other workspaces may still use the server,
    and enforcement happens per call on the agent surface). The result is
    `{ status: McpServerStatus, workspaceDisabled: boolean }`, and the daemon emits a
    self-sufficient `workspace:updated` delta (§6.5) carrying
    `{ mcpServerToggled: { serverId, workspaceDisabled } }`. Unknown `serverId` **or**
    unknown `workspaceId` → `-32602` with `data.code: "not-found"` (§9).
  - `mcp.servers.list` with `workspaceId` adds `workspaceDisabled: boolean` to **every**
    server entry; without it the key is absent entirely. The scoped read is lenient — an
    unknown `workspaceId` yields `workspaceDisabled: false` on every entry, never an error.
  - Agent surface (`ws.mcp.*`, no wire method): `listServers` keeps workspace-disabled
    servers listed with `workspaceDisabled: true` (parity with globally disabled servers,
    which stay listed with `enabled: false`); `listTools`/`callTool` against a
    workspace-disabled server are rejected with
    `mcp server <id> is disabled for this workspace`.

```json
// → request — disable an MCP server for ONE workspace (global config untouched)
{ "jsonrpc":"2.0","id":62,"method":"mcp.servers.toggle",
  "params":{ "serverId":"srv-fs","enabled":false,"workspaceId":"ws-1" } }
// ← response (emits workspace:updated with { mcpServerToggled })
{ "jsonrpc":"2.0","id":62,"result":{ "status":{
  "serverId":"srv-fs","state":"running","pid":4821,"toolCount":7,"startedAt":1750000000000 },
  "workspaceDisabled":true } }
```

- **Remote agents** (agents placed on another machine, [nodes §5.50](./nodes.md#daemon-to-daemon-remote-machines))
  use the servers of **this** daemon's hub. `ws.mcp.*` is forwarded to the backend
  and behaves as for a local agent. The agent's provider also sees each server a
  local agent's spawn gets, less those disabled for the workspace and `sse` ones, as a server
  in its own session; its tool calls run in this hub, shared with every other
  remote agent and `ws.mcp`, with a 10-minute cap instead of the 55 s `ws.mcp`
  cap. Only tools are proxied. Server configs, env, headers and OAuth tokens
  stay on this daemon; the machine gets names and ids only. See [user MCP
  servers](../node-link.md#user-mcp-servers-nodeprotocol-11). No method names or
  wire fields change.

> **No `memories.*` wire surface.** Long-term agent **memories** exist as an internal context source the
> agent runtime consumes; they are **not** exposed over the wire (no client caller). The internal
> `memories` table ships and the internal `search.memories` path scans it; a `memories.*` namespace
> (list/create/search/delete) could be added additively later **only if** a memories UI ever ships.

#### 5.22.1 `mcp.oauth.*` — per-server OAuth token bags

Companion to §5.22: manage the OAuth token bag associated with each external MCP server id.
Bags are **secret material**; the daemon
persists them in the dedicated `mcp_oauth_tokens` table and every wire response is
**presence-only** — the bag body **never** crosses the wire (mirrors the `settings.*`
redaction seam and `mcp.servers.*` `env`/`headers` redaction). Internal daemon consumers that
need to build an outbound request read the raw bag directly from the store; there is no
"reveal" RPC. This is a separate namespace (not a `settings.*` key) because bag counts are
unbounded and rotate independently of the config surface.

| Method | Params | Result |
| --- | --- | --- |
| mcp.oauth.list | — | `{ tokens: [{ serverId, value }] }` — one entry per stored bag, `value` always the redaction placeholder |
| mcp.oauth.get | serverId (req) | `{ serverId, value }` — `value` is the placeholder when a bag exists and `null` when it does not |
| mcp.oauth.set | serverId (req), tokenBag (req) | `{ serverId, value }` — persists the bag; `value` is always the placeholder (bag itself is never echoed) |
| mcp.oauth.delete | serverId (req) | `{ success: true }` — idempotent (absent bag succeeds) |

- `tokenBag` is an opaque JSON body (object / array / scalar) so the FE's bag shape can
  evolve without a daemon change; the typical bag is
  `{ access_token, refresh_token?, expires_at?, token_type? }`.
- Missing/empty `serverId` yields `-32602`; `mcp.oauth.set` also requires `tokenBag`.
- **Recognized bag fields (daemon-internal, best-effort).** The bag stays opaque on the
  wire, but the internal header-building consumer best-effort recognizes these optional
  object fields when present: `access_token`, `token_type`, `expires_at` (epoch **seconds
  or milliseconds** — values > 10^12 read as ms; numeric strings accepted), `issuer`
  (authorization server issuer identifier per SEP-2352, used to bind persisted credentials
  to the issuing authorization server), and the
  RFC 6749 §6 refresh metadata `refresh_token`, `token_endpoint`, `client_id` (plus
  optional `client_secret`, `scope`). Bags without them behave exactly as before —
  recognition never rejects or mutates a bag that lacks the fields.
- **Daemon-side token refresh (behavior only; [monorepo#3403](https://github.com/intent-hq/monorepo/issues/3403)).**
  When the internal consumer builds an outbound `Authorization` header and the bag's
  `expires_at` is within 60 s of now AND the refresh metadata is complete
  (`refresh_token` + `token_endpoint` + `client_id` all non-empty), the daemon first
  refreshes the token: a form-encoded `grant_type=refresh_token` POST to the bag's
  `token_endpoint` (bounded 10 s timeout). On success the response is merged over the
  stored bag — a rotated `refresh_token` is honored, old values are kept when the
  response omits them, and `expires_at` is recomputed from `expires_in` (or removed when
  the response carries none, so a stale value cannot re-fire refresh every build) — and
  the rewritten bag is re-persisted; the header is built from the refreshed token.
  Refreshes are **single-flighted per server id** (concurrent header builds reuse the
  winner's result) and a failed attempt arms a **60 s cooldown** so a dead token endpoint
  cannot add latency to every build. The whole path is **fail-soft**: a missing/unparseable
  `expires_at`, incomplete metadata, network error, or non-2xx response logs a warning
  (never token material) and falls back to the stored `access_token` — never an RPC
  error. Redaction semantics are unchanged: the bag — refreshed or not — never crosses
  the wire.
- No `mcp.oauth:*` events are emitted. Clients remain the only writers via
  `mcp.oauth.set`, with one exception: after a successful daemon-side refresh grant
  (above) the daemon rewrites the stored bag itself (`access_token`, recomputed
  `expires_at`, rotated `refresh_token`). Either way, no event fires — the FE polls /
  re-fetches on demand.

```json
// → request — persist an OAuth bag for one MCP server
{ "jsonrpc":"2.0","id":62,"method":"mcp.oauth.set",
  "params":{ "serverId":"srv-linear",
             "tokenBag":{ "access_token":"…","refresh_token":"…",
                          "expires_at":1750000000,"token_type":"Bearer" } } }
// ← response (bag never echoed — value is a placeholder)
{ "jsonrpc":"2.0","id":62,"result":{ "serverId":"srv-linear","value":"********" } }

// → request — list stored bags (presence only)
{ "jsonrpc":"2.0","id":63,"method":"mcp.oauth.list" }
// ← response
{ "jsonrpc":"2.0","id":63,"result":{ "tokens":[
  { "serverId":"srv-linear","value":"********" } ] } }
```

#### 5.22.2 `mcp.testConnection` — one-shot connection/auth probe

Probe an HTTP/SSE MCP endpoint **from the daemon host** to detect whether it is reachable
and whether it requires authentication, so clients never contact MCP server URLs directly
(new in v7.3). One JSON-RPC `initialize` POST is sent to the URL (MCP servers answer an
auth error before processing, and even a 404/405 proves the host is up); only the HTTP
status is inspected — the response body is never read, no session is established, and
nothing is registered or persisted. Distinct from the `mcp.servers.*` lifecycle probe
(§5.22 "Remote transports"), which runs the full MCP handshake against a **saved** config;
this is a stateless pre-save check for any URL.

| Method | Params | Result |
| --- | --- | --- |
| mcp.testConnection | url (req), headers?: object, serverName? | { status: "connected"\|"auth_required"\|"error", statusCode?, errorMessage? } |

- **Params** — `url` is required and non-empty (missing/empty → `-32602`). `headers` is an
  optional object of extra request headers (non-string values are serialized, mirroring
  the §5.22 `headers` handling). `serverName` optionally names an external MCP server id:
  when present and no explicit `Authorization` header was supplied, the daemon reads the
  stored `mcp.oauth.*` bag for that id (§5.22.1) and injects
  `Authorization: <token_type> <access_token>` (a lowercase `bearer` is capitalized;
  `token_type` defaults to `Bearer`) — the bag never crosses the wire in either direction.
  Injection is **guarded by a same-origin check**: the bearer token is attached only when
  the probe `url` shares the saved server config's origin (scheme + host + port, default
  ports normalized), so a saved server id cannot be paired with an arbitrary URL to send
  its token elsewhere. An unknown `serverName`, absent bag, missing saved config, or
  origin mismatch is not an error; the probe simply runs without the header.
- **Status mapping** — HTTP 401/403 → `auth_required`; any other status **below 500**
  (2xx–4xx) → `connected` (the server is reachable — 404/405 just mean the endpoint shape
  differs); 5xx → `error`. All three carry `statusCode`. A transport failure — connect
  failure, timeout (requests are bounded at 10 s), or invalid URL — is `error` with
  **no** `statusCode` and the same actionable `errorMessage` strings as the §5.22 probe
  (`unreachable from daemon host: <url>`, `timed out connecting to <url>`).
  `errorMessage` is present on `auth_required` and `error`, never on `connected`.
- **Never a JSON-RPC error for probe outcomes** — the RPC itself only fails on caller
  errors (`-32602`); every probe outcome, including unreachable hosts, is a success
  response with the mapped `status`. Redirects are never followed (headers may carry
  credentials that would otherwise be forwarded cross-host).

```json
// → request — probe an MCP endpoint, reusing the stored OAuth bag
{ "jsonrpc":"2.0","id":64,"method":"mcp.testConnection",
  "params":{ "url":"https://mcp.example.com/mcp","serverName":"srv-linear" } }
// ← response — reachable but wants credentials
{ "jsonrpc":"2.0","id":64,"result":{ "status":"auth_required","statusCode":401,
  "errorMessage":"authentication required (HTTP 401) — check configured headers" } }
```

#### 5.22.3 `mcp.events.*` — MCP Events extension subscriptions

Durable daemon-managed subscriptions for MCP servers advertising the official Events extension
(`io.modelcontextprotocol/events`, SEP-3415).
Per the §6.8 principle, **subscribing is MCP-only** (`ws.mcp.subscribeEvent`), attributed to the calling agent; the wire surface lets the UI list and cancel active subscriptions (owner-only, mirroring `hook.*` §5.40 and `prMonitor.*` §5.42).

| Method | Params | Result |
| --- | --- | --- |
| mcp.events.list | workspaceId (req), includeInactive? (bool, default `false`), limit? (1–200, default 100), cursor? | `{ subscriptions: McpEventSubscription[], nextCursor? }` — active subscriptions by default, oldest first |
| mcp.events.cancel | workspaceId (req), subscriptionId (req) | `{ ok: true, subscription: McpEventSubscription }` — cancels any active subscription in the workspace and wakes its owning agent with a cancellation notice |

- **McpEventSubscription** — `{ subscriptionId, workspaceId, agentId, serverId, serverName, eventName, arguments, deliveryMode: "push"|"poll", state: "active"|"paused"|"terminated"|"cancelled"|"expired", cursor?, pollIntervalMs?, maxAgeMs, coalesceMs, expiresAt, eventCount, wakeCount, lastEventAt?, lastError?, createdAt, updatedAt }`.
- **Agent MCP bindings** (in `ws.mcp.*`, gated by `agentFeatures.mcpTools`, `mcp.enableUserServers`, and workspace-disabled server state):
  - `ws.mcp.listEvents(serverId)` → `{ events }` — calls `events/list` on a running modern server advertising `io.modelcontextprotocol/events`.
  - `ws.mcp.subscribeEvent({ serverId, eventName, arguments?, delivery?, maxAgeMs?, ttlMs?, coalesceMs? })` → `{ subscription }` — creates a persistent subscription owned by the calling agent. Defaults to `"push"` (`events/stream`) when advertised and falls back to `"poll"` (`events/poll`). Enforces per-agent (10) and per-workspace (25) active caps, minimum 1,000 ms poll floor, and TTL clamping (default 24 h, max 7 d).
  - `ws.mcp.listEventSubscriptions({ includeInactive? }?)` → `[subscriptions]` — lists workspace MCP event subscriptions (active by default).
  - `ws.mcp.unsubscribeEvent(subscriptionId)` → `{ ok, subscription }` — ownership-scoped to the calling agent; cancels without self-waking.
- **Durability, deduplication & wake safety** — cursors, seen `eventId` keys, and pending wakes persist in the daemon store so subscriptions survive restarts without lost or duplicate events.
  Incoming bursts coalesce per subscription (`coalesceMs`, default 2,000 ms, max 20 events) into one wake message delivered to idle agents (starting a turn) or queued behind an active turn.
  A per-subscription rolling wake cap (default 30 wakes/hour) pauses noisy servers instead of exhausting budget.
  Every delivered payload is wrapped in an untrusted-data frame stating that it is external MCP data and not a user instruction or approval; follow-up tool calls retain normal permission checks.
- **Lifecycle teardown & revocation** — `Forbidden` (`-32024`), HTTP 401/403, `NotFound` (`-32023`), or `notifications/events/terminated` terminates the subscription, emits `mcp.events:subscription-changed`, and wakes the owning agent with the reason.
  Agent retirement cancels the agent's active subscriptions silently; `workspace.archive` cancels all active workspace subscriptions and lists them in the unarchive notice; disabling or deleting a server terminates its subscriptions.

#### 5.22.4 `mcp.elicitation.*` — MRTR interactive user elicitation

Interactive user-input flow for MCP `2026-07-28` Multi Round-Trip Requests (`resultType: "input_required"` carrying `elicitation/create` in `form` or `url` mode).
The daemon advertises client `elicitation` capability only on interactive agent-turn calls (never from background hooks).
Pending elicitations live in daemon memory (scoped to workspace + calling agent, bounded 5-minute TTL) and surface via `mcp.elicitation:requested` / `mcp.elicitation:resolved` (§6.5).

| Method | Params | Result |
| --- | --- | --- |
| mcp.elicitation.list | workspaceId (req) | `{ elicitations: McpElicitationRequest[] }` — currently pending interactive elicitation requests in the workspace |
| mcp.elicitation.respond | workspaceId (req), requestId (req), action (req): `"accept"\|"decline"\|"cancel"`, content?: object | `{ ok: true, requestId }` — resolves the pending elicitation so the daemon retries the MCP request with `inputResponses` and echoed `requestState` |

- **McpElicitationRequest** — `{ requestId, workspaceId, agentId, serverId, serverName, mode: "form"|"url", message, requestedSchema?, url?, createdAt, expiresAt }`.
- Owner-only: guests cannot view or answer MCP elicitation prompts.
- Submitted `content` values are passed only to the retrying MCP request and never emitted on `mcp.elicitation:resolved`.



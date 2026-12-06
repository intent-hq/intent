> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.62 Guided provider auth flow (`providers.authFlow.*`).

### 5.62 Guided provider auth flow — `providers.authFlow.*`

Daemon-owned guided sign-in for installed provider CLIs (currently `claude-code`). The daemon
spawns the official provider CLI inside a private, non-broadcast PTY, captures its authorization
URLs and state transitions internally, and drives browser sign-in, callback delivery, code
submission, and credential persistence without opening a user-visible terminal drawer or exposing
any secret token on the wire.

All methods are **daemon-global** (no `workspaceId`) and **owner-only** (administrator-only).
Support is gated by exact integer `server.capabilities.providerAuthFlow: 1` (§5.17); `regular`
daemons advertise it, while `orchestrator` and `node` daemons omit it (`orchestrator` refuses
`providers.authFlow.start` with `-32003` `{ code: "orchestrator-mode" }`, and `node` refuses all
`providers.authFlow.*` methods with `-32003` `{ code: "node-mode" }`).

| Method | Params | Result |
| --- | --- | --- |
| providers.authFlow.start | `{ providerId, mode, profileId?, profileName?, backup?, remoteCompatible?, email?, sso? }` | `ProviderAuthFlowSnapshot` |
| providers.authFlow.status | `{ flowId? }` | `{ flow: ProviderAuthFlowSnapshot \| null }` |
| providers.authFlow.submitCode | `{ flowId, code }` | `{ ok: true, accepted: boolean }` |
| providers.authFlow.deliverCallback | `{ flowId, query }` | `{ ok: true, delivered: boolean }` |
| providers.authFlow.cancel | `{ flowId? }` | `{ ok: true, cancelled: boolean }` |

#### Snapshot shape

```ts
type ProviderAuthFlowMode = "authLogin" | "setupToken";

type ProviderAuthFlowPhase =
  | "preparing"
  | "awaiting_browser"
  | "verifying"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "timed_out";

interface ProviderAuthFlowIdentity {
  email?: string;
  orgName?: string;
  subscriptionType?: string;
}

interface ProviderAuthFlowError {
  code:
    | "cli-unavailable"
    | "subscription-required"
    | "auth-failed"
    | "timed-out"
    | "profile-save-failed";
  message: string;
  diagnostic?: string; // redacted non-secret excerpt, bounded <= 512 chars
}

interface ProviderAuthFlowSnapshot {
  flowId: string;              // opaque generation id (never a token or OAuth code)
  providerId: string;          // canonical base id ("claude-code")
  mode: ProviderAuthFlowMode;
  phase: ProviderAuthFlowPhase;
  /** Full loopback OAuth URL captured from the daemon's $BROWSER shim. */
  browserAuthUrl?: string;
  /** Shortened manual-code URL printed on stdout (no localhost redirect). */
  manualAuthUrl?: string;
  /** Ephemeral 127.0.0.1 callback port parsed from browserAuthUrl's redirect_uri. */
  callbackPort?: number;
  /** True once the CLI accepts a pasted verification code on stdin. */
  acceptsCode: boolean;
  /** Target profile id (existing or newly created) when flow targets a profile. */
  profileId?: string;
  /** Qualified ref (`<base>@<profileId>`) or bare base id (`claude-code`) for Default. */
  providerRef?: string;
  /** Verified account metadata reported after completion. */
  identity?: ProviderAuthFlowIdentity;
  error?: ProviderAuthFlowError;
}
```

#### Modes

- **`authLogin`** — runs the official `claude auth login --claudeai` command (adding `--email` and
  `--sso` when requested).
  - Without `profileId`, signs into the host's Default Claude Code configuration (unsetting
    `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and `CLAUDE_CODE_OAUTH_TOKEN` in the child env
    so the CLI writes the subscription login cleanly).
  - With `profileId`, validates that the named profile exists under `claude-code` and carries a
    `CLAUDE_CONFIG_DIR` folder (a Different-login profile, §5.54), ensures that directory exists,
    and runs with `CLAUDE_CONFIG_DIR` set to it.
  - On exit 0, the daemon runs a forced `host.providerAuthStatus` probe for the target
    `providerRef`, refreshes its cached auth verdict, and transitions to `succeeded` with any
    reported `identity`.
- **`setupToken`** — runs the official `claude setup-token` command inside an isolated temporary
  `CLAUDE_CONFIG_DIR` (removed on exit) so an existing Default sign-in is untouched.
  - When the CLI emits a `sk-ant-oat…` token, the daemon captures it into memory (`SecretString`),
    scrubs it from the internal parser buffer, and persists it directly into `ProviderProfileStore`
    (`CLAUDE_CODE_OAUTH_TOKEN` set; `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` unset):
    - If `profileId` is given, updates that profile's saved token in place (preserving its name,
      backup flag, and remote choice unless `remoteCompatible` is explicitly supplied).
    - Otherwise creates a new profile under `claude-code` using `profileName` (defaulting to
      `"Claude subscription"`), `backup` (default `false`), and `remoteCompatible` (default
      `true`, matching the credential auto-mark rule in §5.54).
  - Runs a forced `host.providerAuthStatus` probe on the saved profile (warming the auth cache
    and capturing any `identity` metadata without leaking the token) and transitions to
    `succeeded` with `profileId` and `providerRef`.

#### Dual-URL & callback handling

The daemon injects a private `$BROWSER` capture shim when spawning the CLI. When the CLI invokes
`$BROWSER`, the daemon validates that the URL uses `https:` on an allowlisted Anthropic auth host
(`claude.ai`, `claude.com`, `platform.claude.com`, `console.anthropic.com`) with an `/oauth/`
path, exposes it as `browserAuthUrl`, and parses `callbackPort` from its `localhost` /
`127.0.0.1` `redirect_uri` query parameter when present. Separately, the daemon parses the
shortened manual-code URL printed on stdout into `manualAuthUrl`.

- **Local daemon:** Clients open `browserAuthUrl`; the browser redirects directly to the CLI's
  `localhost:<callbackPort>/callback` listener.
- **Remote daemon with Electron forwarder:** The client binds a temporary single-request listener
  on `127.0.0.1:<callbackPort>`, opens `browserAuthUrl`, and forwards the resulting query string
  via `providers.authFlow.deliverCallback { flowId, query }`. The daemon validates `query`
  (requiring `code` and `state`, rejecting control characters, paths, or fragments) and sends one
  loopback `GET /callback?<query>` request to `127.0.0.1:<callbackPort>` on the daemon host.
- **Manual code fallback:** Clients without loopback forwarding open `manualAuthUrl` (so the
  browser displays a copyable code instead of an unreachable `localhost` page) and submit the
  user's pasted value via `providers.authFlow.submitCode { flowId, code }`. If `code` is a full
  `http://localhost:<port>/callback?...` URL, the daemon replays its query string to the active
  `callbackPort` (or extracts `code#state`); otherwise it writes the sanitized code + newline to
  the private PTY stdin.

#### Concurrency, lifecycle, and secret hygiene

- At most one active auth flow runs at a time. Calling `providers.authFlow.start` while a prior
  flow is active cooperatively cancels the prior flow and reaps its PTY process group before
  starting the new one.
- Unfinished flows time out after 10 minutes (`timed_out`), killing the PTY process group and
  deleting any temporary shim or config directory. Daemon shutdown reaps any active flow.
- `providers.authFlow.cancel` with `flowId` cancels only if the active flow matches `flowId`
  (stale ids return `{ ok: true, cancelled: false }`); omitting `flowId` cancels any active flow.
- **Secret hygiene:** `sk-ant-oat…` tokens, inbound callback `code` / `state` query parameters,
  and raw `submitCode` / `deliverCallback` inputs are never logged, never echoed back in RPC
  responses or error diagnostics, and never included in `providers:auth-flow-changed` events.
  Validated outbound authorization URLs (`browserAuthUrl` and `manualAuthUrl`, allowlisted HTTPS
  Anthropic `/oauth/` URLs) intentionally carry their outbound OAuth `state` parameter in
  `ProviderAuthFlowSnapshot` responses and events so the browser round trip correlates with the
  CLI's callback listener, and are never written to daemon logs or `error.diagnostic`.

#### Events

Every phase transition and URL/code-prompt discovery emits a global (no `workspaceId`),
administrator-only `providers:auth-flow-changed` event (§6.5) whose `data` is the
`ProviderAuthFlowSnapshot` object above.

#### Errors

- Missing/unsupported `providerId`, invalid `mode`, invalid `email` (whitespace/control chars),
  or empty `code`/`query` → `-32602`.
- Unknown or incompatible `profileId` (wrong base provider, or missing `CLAUDE_CONFIG_DIR` for
  `authLogin`) → `-32602`.
- Orchestrator daemon (`daemon.mode = orchestrator`) on `providers.authFlow.start` → `-32003`
  `{ code: "orchestrator-mode" }`.
- Node daemon (`daemon.mode = node`) on any `providers.authFlow.*` method → `-32003`
  `{ code: "node-mode" }`.
- `submitCode` / `deliverCallback` for a non-active or non-waiting `flowId` → `-32602`
  `{ code: "flow-not-waiting" }`.
- Non-administrator caller → `-32003`.

#### Compatibility

Clients detect support by exact integer `server.capabilities.providerAuthFlow: 1` (§5.17).
Older daemons omit the capability and reject `providers.authFlow.*` with `-32601`; clients fall
back to launching `claude auth login` in the terminal drawer and manual `claude setup-token` paste.

> Part of the [Intent JSON-RPC protocol docs](./README.md) — §1 Transport.

## 1. Transport

### 1.1 Connection URL

When the WS API is enabled (`server.wsApi.enabled` — see the §1.1 UDS note below), the backend runs a dedicated **HTTPS server bound to the address(es) configured by `server.bindAddress`** (default `127.0.0.1`, loopback-only; a single IP or a list of IPs — one listener per entry on the same port, see the `server.bindAddress` entry in [§4 settings](./methods/settings.md); LAN reachability requires configuring a non-loopback address such as a LAN/tailnet IP or `0.0.0.0`) **plus IPv4 loopback, which is always bound** ([intent-hq/intentd#1695](https://github.com/intent-hq/intentd/pull/1695)): `127.0.0.1` is appended to the effective bind set unless the configured set already covers it (a `127.0.0.1` entry, or an unspecified `0.0.0.0` / `::` bind), so clients on the daemon host and the tailcat tunnel sidecar (which forwards to `127.0.0.1:<port>`) always reach the daemon regardless of the configured set; the persisted `server.bindAddress` value itself is left untouched. The listener exposes the JSON-RPC WebSocket endpoint:

```
wss://<host>:<port>/ws
```

- **Port selection:** an installation without `server.wsApi.port` selects a port once, on its first actual WSS start, then persists that number. It tries `5181`, `5182`, `5183`, and each consecutive port through `65535`, advancing only on address-in-use. A candidate must bind on every required address, including the effective loopback bind; partial binds are released before trying the next number. Other errors or range exhaustion fail immediately, without wrapping or choosing a random port. The daemon retains the successfully bound sockets while atomically saving `server.wsApi.port` in its per-user config, and advertises no readiness until that write succeeds. Failed persistence or cancellation releases the sockets; assignment rejects stale settings snapshots and detected external edits, subject to the [external-editor race limitation](./methods/settings.md#wss-port-assignment).
- **Fixed after assignment:** every later WSS start binds exactly the saved port, including after a runtime disable/enable or sitter restart. It never reselects because that port is occupied or `5181` becomes free. Existing numeric config values (including `5181`) and nonzero `INTENTD_TCP_PORT` overrides are explicit choices from the outset, with the startup override taking precedence over the file. `INTENTD_TCP_PORT=0` retains the existing ephemeral-port test behavior; insecure development behavior is unchanged. See [WSS port settings](./methods/settings.md#wss-port-assignment) for deliberate reset and manual port changes.
- **Startup failure:** when WSS is enabled at daemon boot, a bind or initial-assignment persistence failure exits the daemon nonzero with a clear error and listener cleanup; it does not continue serving only UDS. Enabling WSS on an already-running daemon instead returns a `settings.update` error on failure without terminating that daemon. WSS is disabled by default, and a local-only startup neither probes nor assigns a TCP port.
- **Discovery:** clients SHOULD obtain the actual listening port from the QR/manual pairing payload (rendered on the daemon host via the local-only `pairing.getInfo`, §5, or `intentd pair`) rather than hard-coding `5181`. Status, pairing/invites, tunnel forwarding, and connection publication use the successfully selected listening port.
- **Scheme:** `wss://` (TLS) in the default secure posture — there is no plaintext `ws://` listener unless insecure dev mode is opted into. With `serve --insecure` (or `INTENTD_INSECURE=1`) the daemon serves plain `ws://` with TLS and bearer-token enforcement skipped; this is a development-only posture (`make dev-daemon` uses it) and logs a prominent startup warning.
- The prepared [startup contract](./startup-readiness.md) uses the same protected endpoints with restricted dispatch before readiness; `/health` then returns 503, and `/invite` and `/tunnel` upgrades are unavailable.
- A plain HTTPS `GET /health` returns `{"status":"ok","clients":<n>}` for liveness probing.
- The same listener also serves the non-JSON-RPC `/tunnel` WebSocket endpoint — the binary loopback port-forwarding surface (§1.4).
- Any path other than `/ws`, `/tunnel`, `/invite` (§2.4; the unauthenticated invite-join endpoint, within 10.3), `/media/<ticket>` (§1.5; binary HTTP `Range` media streaming), and the `/node/*` paths below is rejected with `404` (socket destroyed).
- The listener also serves `/node/link`, `/node/git`, and `/node/media` (§1.5), the [executor link](./node-link.md#endpoint-on-the-daemon-listener) a backend daemon dials to run agents and stream remote workspace media on this machine (daemon-to-daemon remote agents). They admit only executor credentials (§2.6), so a machine whose owner minted none refuses every request with `401`, and carry no JSON-RPC.

> Local transport (UDS / Windows named pipe): A successfully started daemon **always** serves a local transport as the local-first default — a **Unix-domain socket** on Unix, a **named pipe** on Windows (where UDS is unavailable); the TCP/WSS listener is optional and toggled at runtime by the `server.wsApi.enabled` setting (the former `server.listenMode` setting and `--listen` serve flag are retired). This does not make an enabled-WSS boot failure recoverable as a UDS-only start. The JSON-RPC envelope, method catalog, event semantics, and the newline-delimited framing are **identical** across UDS, the named pipe, and TCP/TLS — only the listener differs; everywhere this document says "UDS" the Windows named pipe is implied. For `server.capabilities.mediaStream: 1` (§1.5), the local listener peeks the first byte of each accepted connection: connections starting with `G` or `H` (`GET ` / `HEAD `) are dispatched to the HTTP/1.1 `/media/<ticket>` handler, while all other connections run the newline-delimited JSON-RPC loop unchanged. `system.status` reports a derived `listenMode` field (`"both"` while the WSS listener is up, `"uds"` otherwise) reflecting the live listener state.
>
> **Windows pipe-name contract:** the pipe name is derived from the resolved socket path, so every data dir (prod vs dev vs tests) gets its own isolated pipe with no extra coordination state: `\\.\pipe\intentd-<hash16>`, where `<hash16>` = the first 16 hex chars of the SHA-256 over the UTF-8 bytes of the socket path normalized as absolute form, backslash separators, lowercased. Both sides implement the derivation independently and must agree byte-for-byte: `intent-transport`'s `pipe_name_for_socket_path` (daemon + `intentd` CLI client) and cloudlands-fe's `intentd-pipe-name.ts` (FE local connect), each pinned by mirrored unit-test vectors.

### 1.2 TLS & fingerprint pinning

The server generates a **self-signed** EC (P-256) certificate on first start, persists it under the app's data directory (`ws-cert.pem` / `ws-key.pem`), and reuses it across restarts (10-year validity). Because it is self-signed, **clients pin the certificate** rather than relying on a CA:

- The server exposes a **SHA-256 fingerprint**, colon-separated uppercase hex (e.g. `AB:CD:EF:...`), computed over the DER body of the cert.
- Certificate SANs include `localhost`, `127.0.0.1`, `::1`, and every non-internal IPv4 address on the host (LAN, Tailscale, etc.), so connecting by hostname or LAN IP validates against the SAN.
- Clients should **pin the fingerprint** (obtained out-of-band during pairing — the pairing payload carries it as `fp=`) and reject any cert whose fingerprint does not match.

### 1.3 Message size limit

Inbound JSON-RPC messages are capped at **40 MiB** (`MAX_INBOUND_MESSAGE_BYTES = 40 * 1024 * 1024` in `intent-transport`). The limit is the same on both transports; the behavior on violation differs by framing:

- **WSS:** the limit is enforced on both the WebSocket frame size and the total message size, and the connection is closed on violation. The daemon attempts to send a close frame with code **1009 (Message Too Big)** before terminating. Delivery of the close frame is best-effort: a single over-limit frame fails fast on the frame header (its payload is not buffered), and the connection teardown may race with the client's in-flight write, so the client may not observe the close frame; a fragmented message is rejected once its accumulated fragments exceed the cap (so up to the limit may be buffered before rejection), and in that case the client typically does receive the 1009 close frame.
- **UDS / named pipe:** the daemon replies with a `-32600` error (`id: null`, since the request was never parsed) and then closes the connection, without draining the rest of the oversized line.

Outbound (server→client) messages are capped at the same size (`MAX_OUTBOUND_MESSAGE_BYTES = MAX_INBOUND_MESSAGE_BYTES`, 40 MiB — intentd#743; an unscoped `git.diffs` on a huge dirty worktree once produced a 277 MiB message that HOL'd the connection writer for ~38s). Like the inbound cap, the limit applies to the **serialized JSON-RPC message**, before any WebSocket fragmentation — fragmenting a message cannot bypass it. The cap is enforced at two layers:

- **RPC responses** are checked at router serialization time, where the request id is known: an over-cap response is replaced with a **`-32010`** error echoing the request id, so the client fails fast instead of hitting its RPC timeout on a silently dropped message (§9).
- **Non-response messages** (subscription pushes, `events.event` notifications) are dropped by the connection writer task with an error log — a last-resort backstop, identical on UDS and WSS.

### 1.4 `/tunnel` — loopback port-forwarding endpoint

Beside `/ws`, the same WSS listener exposes a second WebSocket endpoint ([intent-hq/monorepo#2323](https://github.com/intent-hq/monorepo/issues/2323); [intent-hq/intentd#1205](https://github.com/intent-hq/intentd/pull/1205)):

```
wss://<host>:<port>/tunnel
```

`/tunnel` is the **loopback port-forwarding** surface: a remote client that cannot reach a daemon-host port directly (server bound to `127.0.0.1`, firewall) opens **one** `/tunnel` connection and multiplexes TCP streams over it. It is **not** a JSON-RPC transport — frames are **binary** mux frames, and a text frame is a protocol violation (`1002` close).

- **Auth & upgrade gate — identical to `/ws` (§2):** the enable flag (`403` when the WS API is disabled), the Origin allow-list (`403`), then the same bearer token (`Authorization: Bearer <token>` header or `?token=` query parameter; timing-safe compare; `401` on failure) — all checked before the WebSocket handshake completes. Insecure dev mode (`--insecure`) serves it as plain `ws://` with TLS and auth skipped, like `/ws`.
- **Shared connection lifecycle (§4):** tunnel connections live in the same client registry as `/ws` connections — the 30s-ping / 60s-pong-timeout heartbeat reaps them, graceful shutdown closes them with `1001` (`"Server shutting down"`), and they count toward the `/health` `clients` number.

**Frame format.** Each WebSocket **binary message** carries exactly one mux frame — the WebSocket provides message boundaries, so there is no length prefix:

```
[opcode u8][streamId u32 BE][payload...]
```

| Opcode | Name | Payload | Direction |
| --- | --- | --- | --- |
| `0x01` | `OPEN` | port `u16` BE | client → daemon |
| `0x02` | `OPEN_OK` | (empty) | daemon → client |
| `0x03` | `OPEN_ERR` | UTF-8 message | daemon → client |
| `0x04` | `DATA` | raw bytes (may be empty) | both |
| `0x05` | `EOF` | (empty) | both |
| `0x06` | `CLOSE` | (empty) | both |
| `0x07` | `CREDIT` | credit `u32` BE, non-zero | client → daemon |

Malformed frames — shorter than the 5-byte header, an unknown opcode, an `OPEN` payload that is not exactly 2 bytes, a `CREDIT` payload that is not exactly 4 bytes or grants `0` bytes, a payload on a payload-less opcode (`OPEN_OK` / `EOF` / `CLOSE`), or a non-UTF-8 `OPEN_ERR` message — and the daemon-only opcodes (`OPEN_OK` / `OPEN_ERR`) arriving from the client end the whole **connection** with a `1002 Protocol Error` close naming the violation. `CREDIT` is client-only in the same sense: a client treats a daemon→client `CREDIT` as a protocol violation.

**Stream lifecycle** (`OPEN → OPEN_OK | OPEN_ERR → DATA* / EOF → CLOSE`). The client picks a `streamId` and sends `OPEN` with the target port; the daemon TCP-connects `127.0.0.1:<port>` and answers `OPEN_OK` (data may now flow both ways) or `OPEN_ERR` carrying the connect error:

- **Loopback-only connect policy.** Connect targets are hard-limited to the daemon's IPv4 loopback (`127.0.0.1:<port>`) by construction — the client supplies only a port, never a host. A service bound only to `::1` is intentionally out of scope.
- **`OPEN_ERR` is terminal** for an `OPEN` that never produced a stream (connect refused/failed, connect timeout, duplicate `streamId`, stream cap exceeded) — no `CLOSE` follows. A failed connect leaves the id free for reuse; a **duplicate-id** rejection frees nothing — the already-open stream keeps owning that id until its own final `CLOSE`.
- **`EOF` half-closes one direction:** client `EOF` ⇒ the daemon shuts down the TCP write side; TCP read EOF (or a read error, e.g. RST) ⇒ the daemon sends `EOF`. The other direction keeps flowing until it too ends. `DATA` after the sender's own `EOF` is a client error and is dropped.
- **`CLOSE` tears the stream down fully** (both directions), and the daemon **always sends a final `CLOSE` when an established stream ends for any reason** — including confirming a client `CLOSE` — after which the `streamId` may be reused. A daemon-side teardown can race the client's frames, so frames for unknown stream ids are **ignored** (a duplicate `CLOSE` is harmless).
- Client `CLOSE` is handled **out-of-band** — never queued behind pending `DATA` — so it is the client's escape hatch for a stream wedged on a stalled consumer.

**Caps & timeouts** (per connection unless noted):

| Limit | Value | On violation / expiry |
| --- | --- | --- |
| Concurrent streams | 256 total; 32 per remote port | further `OPEN`s answered with capacity `OPEN_ERR` until a stream closes |
| Inbound queued/in-progress payload bytes | 64 MiB shared | offending stream closed; sibling streams continue |
| `DATA` payload (client → daemon) | 1 MiB | `1002` protocol close (whole connection) |
| Inbound WebSocket message | 5-byte header + 1 MiB | `1009 Message Too Big` close — tunnel-specific cap, **not** the 40 MiB JSON-RPC cap (§1.3) |
| TCP connect deadline | 10 s | `OPEN_ERR` naming the timeout |
| Idle stream (no data either way; also bounds one blocked TCP write) | 300 s | stream torn down (final `CLOSE`) |
| Per-stream inbound queue | 32 frames, also subject to shared byte budget | full queue closes only that stream immediately; the mux never waits on its consumer |
| Daemon → client credit window (per stream) | 1 MiB initial, replenished by client `CREDIT` | at zero credit only that stream's loopback read pauses; a stream starved of credit while loopback output is waiting is torn down after the idle timeout (final `CLOSE`) |

Admission counts connecting and established streams. The per-port cap prevents one forward from consuming the entire connection; the total budget accommodates eight full port budgets. This is bounded capacity, not a promise of progress under unlimited indefinitely held streams. The tunnel carries raw TCP: it cannot identify completed HTTP exchanges or reclaim arbitrary WebSockets safely, so idle expiry remains unchanged.

Capacity rejection uses `too many concurrent streams (max N)` or `too many concurrent streams for port P (max N)`. A client may queue/retry only an unopened stream, before `OPEN_OK` and before sending application data. Refused ports, malformed frames and established-stream failures are not replayable. The desktop pauses local sockets in a bounded queue (256 pending total, 64 per port, 30-second admission deadline), schedules eligible ports round-robin, and bounds capacity retry backoff. Older daemons with a 32-total cap can still reject; retries remain bounded until they are upgraded.

Inbound byte permits remain held through a blocked TCP write and are released on completion, cancellation or teardown. Full stream queues or exhausted shared bytes close only the offending stream without parking the shared reader. Daemon-side TCP reads produce at most 16 KiB per frame; the outbound queue holds 64 frames. Generation identity prevents stale output/cleanup from crossing a reused stream ID. Desktop diagnostics report configured limits, active/pending counts, port, generation and last admission failure/wait; no application payload is recorded.

**Per-stream flow control (daemon → client `DATA`)** ([intent-hq/intent#5482](https://github.com/intent-hq/intent/issues/5482); [intent-hq/intentd#2022](https://github.com/intent-hq/intentd/pull/2022)). Daemon→client `DATA` is credit-bounded per stream so that one client-side consumer that stops draining cannot park the connection's single WebSocket write for every sibling stream and the heartbeat:

- **Initial window.** Every stream starts with **1 MiB** of credit at `OPEN_OK`, granted without any client action. Each daemon→client `DATA` payload consumes its length; the daemon reads its loopback socket in at most `min(16 KiB, credit)` chunks and never sends a `DATA` byte it has no credit for.
- **`CREDIT` replenishes.** The client sends `CREDIT` with the number of additional payload bytes the daemon may send on that stream — the bytes it has actually flushed to its local socket, not bytes merely received. The payload is exactly 4 bytes and must be non-zero (`1002` otherwise); grants accumulate and **saturate at `u32::MAX`**. A `CREDIT` for an unknown stream id is ignored, like any other frame racing a teardown. The desktop client coalesces grants (one `CREDIT` per 64 KiB flushed, or per flush of a backlog, whichever comes first).
- **Zero credit pauses only that stream's loopback read.** The TCP socket stays open, the stream's client→daemon direction keeps relaying, and sibling streams and the heartbeat keep flowing. Because the loopback read is what observes the peer's end of stream, a peer `EOF` (or read error) reaches the client only once the stream holds credit again — a client should keep granting flushed bytes to the end of a reply.
- **Credit-exhausted close.** A stream whose credit stays at zero for the idle timeout **while loopback payload is waiting behind it** (the daemon observes this with a non-consuming peek) is torn down with the final `CLOSE` (the daemon logs a warning naming `credit_exhausted_for_ms`). A zero-credit stream with nothing waiting is *not* closed by this rule — it lives or dies by the ordinary idle timeout like any other stream — and a client `CREDIT` cancels the pending deadline. A peer half-close seen while the window is empty is not waiting output: it is remembered and forwarded as `EOF` by the first credited read, so a peer that sends exactly the window and half-closes while the client's upload continues keeps its stream.
- **Compatibility.** `CREDIT` ships with protocol version **10.4** (additive minor bump; see [versioning](./versioning.md)). The window is a fixed daemon default, not negotiated at `OPEN`, and `OPEN_OK` is unchanged — the version is the capability signal: a client sends `CREDIT` **only when the daemon's `client.hello` `protocolVersion` is ≥ 10.4** (numeric major.minor comparison — 10.10 and any major > 10 qualify; a missing or unparsable version does not) and otherwise behaves exactly as a pre-credit client, tracking flushed bytes but sending nothing. Pre-credit clients (any build that never sends `CREDIT`) keep working unchanged against a 10.4 daemon for the first 1 MiB per stream and then stall only that stream. A daemon that predates 10.4 treats `CREDIT` as an unknown opcode and closes the whole connection with `1002`, which the version gate prevents; the daemon side still ships first.
- **Scope of the guarantee.** It holds for a credit-aware client that keeps reading the WebSocket and merely stops flushing one local socket. The initial window is fixed, not negotiated, so a peer that stops reading the WebSocket altogether can still block the connection write before its window is spent; a bounded connection write for that case is a separate follow-up.

**FE fallback usage (Electron only).** The intended consumer is the `browser.exec` loopback-rewrite **tunnel fallback** (§5.9, §5.14; monorepo#2323): when a remote-rewritten `navigate` / `openTab` reachability probe fails, the Electron FE forwards the daemon port over `/tunnel` — a local TCP listener on the client machine relays to a tunnel stream — and navigates to `http://127.0.0.1:<localPort>` instead, echoing `tunneled: true` in the action result. Web builds cannot host a local TCP listener and keep the explanatory probe error.

### Shared-host tunnel admission *(10.9)*

Under [§5.49](./methods/shared-host-membership.md#member-execution-and-safe-host-reads),
`/tunnel` accepts active host-member credentials as well as the owner. Workspace
guests still receive HTTP 403. Recheck current credentials/role at admission and
close affected tunnels on removal/revocation; a concurrent upgrade cannot outlive
that boundary. The existing loopback target restriction, frame protocol, credits,
TLS fingerprint pinning and stream limits are unchanged. Invitation envelopes stay
tunnel-only; personal `intent://pair` payloads retain direct/tunnel route support.

### Guest service preview tunnel *(additive, `guestServicePreview: 1`)*

A workspace guest (Manager or Participant) may reach the servers of that
workspace's running service scripts. No sharing step exists: a port is
reachable while a running service of the workspace serves it.

- **Upgrade.** A workspace guest connects to `/tunnel?workspaceId=<id>`. Without
  `workspaceId`, the upgrade stays `403`. With it, the daemon admits the guest
  only if the guest is a current member of that workspace; otherwise `403`.
  The connection is bound to that workspace for its lifetime.
- **Every `OPEN` is checked fresh.** The daemon accepts the port only when the
  guest is still a member, the workspace is not archived, and a running service
  script of that workspace owns the socket that accepts `127.0.0.1:<port>`, by
  the [`servedPorts`](./methods/scripts.md#served-ports-additive-guestservicepreview-1)
  ownership rule evaluated at that `OPEN`. A
  refused port answers `OPEN_ERR` with the message `not-shared`; the connection
  stays open.
- **Revocation.** When a service stops or exits, or a port leaves its
  `servedPorts`, the daemon closes established guest streams on that port with
  the final `CLOSE`. Member removal or credential revocation closes the whole
  connection, as for host members.
- **Owner and host members** are unchanged: they keep unrestricted loopback
  reach and ignore `workspaceId`.
- **Unchanged limits.** The IPv4 loopback target, frame protocol, credits, stream
  caps and per-guest connection seats apply as above.

Clients require exact integer `server.capabilities.guestServicePreview: 1`
(also returned by `system.capabilities`) before they send `workspaceId`. Without
it, a guest receives the existing `403` and the client shows the
owner-or-host-member message.

### 1.5 `/media/<ticket>` — binary HTTP `Range` media streaming *(additive, `mediaStream: 1`)*

Beside `/ws` and `/tunnel`, the HTTPS listener — and the local UDS / Windows named pipe via first-byte dispatch (§1.1) — serves a plain HTTP/1.1 binary media endpoint gated by exact integer `server.capabilities.mediaStream: 1` (also returned by `system.capabilities`):

```
GET  /media/<ticket>
HEAD /media/<ticket>
```

Clients mint `<ticket>` over an already-authenticated JSON-RPC session via `media.mintTicket` ([§5.9](./methods/files-terminal-browser.md#binary-media-streaming-additive-mediastream-1)), then stream raw binary bytes without base64 inflation or JSON-RPC framing overhead. Older daemons omit `mediaStream: 1`, and clients fall back to `file.readChunk` / `note.readAssetChunk`.

- **Methods and status codes:** Only `GET` and `HEAD` are accepted (`405 Method Not Allowed` with `Allow: GET, HEAD` for any other method). Invalid, expired, forged, or revoked tickets return `401 Unauthorized`; unauthorized workspace membership or disallowed `Origin` returns `403 Forbidden`; missing resources or path escapes return `404 Not Found`; disallowed MIME types or active-content signatures return `415 Unsupported Media Type`; exhausted stream concurrency returns `503 Service Unavailable` with `Retry-After`.
- **HTTP `Range` and `If-Range` (RFC 9110):** Single byte ranges (`bytes=start-end`, `bytes=start-`, `bytes=-suffix`) return `206 Partial Content` with `Content-Range: bytes start-end/total` and `Content-Length`. Unsatisfiable ranges return `416 Range Not Satisfiable` with `Content-Range: bytes */total`. Multi-range headers fall back to a `200 OK` full response. When `If-Range` carries an `ETag` that no longer matches the resource, the daemon returns `200 OK` with the full current representation so clients never splice bytes from two file versions.
- **Persistent connections (`keep-alive`):** The media handler supports HTTP/1.1 `Connection: keep-alive` (bounded idle timeout and per-connection request cap) so consecutive seeks reuse one pinned TLS or UDS stream.
- **Security headers:** Every `200` and `206` response carries `Content-Type` from the strict allowlist (`image/png`, `image/jpeg`, `image/gif`, `image/webp`, `video/mp4`, `video/webm`), `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Referrer-Policy: no-referrer`, `Accept-Ranges: bytes`, and `Cache-Control: private, max-age=31536000, immutable` (note assets) or `private, no-cache` with `ETag` (workspace files). Leading bytes matching active-content signatures (`<svg`, `<!doctype html`, `<html`, `<?xml`) are rejected with `415` even when the extension is allowlisted.
- **Concurrency and log hygiene:** Concurrent media streams are bounded by a dedicated media semaphore independent of `server.maxOutstandingRpcs` so bulk playback never starves control RPCs. Server and router logs MUST redact ticket values as `/media/<redacted>`.
- **Cloud router mTLS hop:** `intentd-router` proxies `GET` and `HEAD /media/<ticket>` to the tenant holder over internal mTLS (`X-Intent-Tenant`, `X-Forwarded-For`, `X-Intent-Router-Protocol`). On cloud hosts, the router verifies the ticket signature, expiry, tenant binding, and live revocation set at the edge before dialing upstream, and aborts active streams immediately on revocation or holder loss.
- **Remote executor binary streaming (`/node/media`):** When a workspace file lives on a remote `workspace.home` executor (and is not mirrored locally or in S3), the head daemon proxies `GET` / `HEAD /node/media` over the executor's pinned TLS/tailcat link using the executor credential (§2.6), `X-Intent-Home-Id`, `X-Intent-Path`, optional `X-Intent-Git-Root`, and forwarded `Range` / `If-Range` headers. If an older executor answers `404` on `/node/media`, the head falls back transparently to bounded `homeCall("file.readChunk")` streaming. Public router listeners reject `/node/*` with `404`.

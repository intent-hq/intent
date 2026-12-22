> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.60 Intent apps.

## 5.60 Intent apps — app library, app principal, `app.*` *(prepared)*

This is an **additive contract**, documented ahead of the implementation (docs lead
the pin). An agent builds a small static web app in a workspace. The user installs it
into the daemon's **app library**, approves its permissions, and opens it in its own
top-level window. The window talks to the daemon only through the desktop host's
`window.intent` bridge, on a connection bound to an **app principal** that has a
default-deny method allowlist per permission level.

The feature is a Labs feature. Milestone 1 covers the format, the library, approval,
app sessions, per-app storage, notifications and quick model calls. Milestone 2
([Workspace read](#appworkspaces)) adds Level 2 read-only workspace metadata
(`workspaceRead`). Milestone 3
([Privileged capabilities](#privileged-capabilities-m3)) adds Level 3: network, command
line, file system, clipboard, secrets and OS integration, each behind a scope that the
user approves in the install approval dialog and that intentd enforces. Agent tasks and
MCP connectors (remaining M2) and streaming calls (M4) are **not** part of this
contract; their methods are added by a later docs change.

### Status and discovery

The daemon advertises exactly integer `server.capabilities.intentApps: 1`
([client.hello](./client-hello.md)) when it implements this section. Missing or other
values mean unsupported, and the client hides the app library. The flag grants no
permission. Catalog presence is not a support probe.

The daemon advertises exactly integer `server.capabilities.intentAppPackages: 1` when
it also implements [App packages](#app-packages): the `app-package` upload and the
`uploadId` arm of `app.install`. Without it, a client offers only the workspace
install. `intentAppPackages` is never present without `intentApps: 1`.

The daemon advertises exactly integer `server.capabilities.intentAppsWorkspaceRead: 1`
when it also implements the M2 `workspaceRead` feature: `app.workspaces.list` and
`app.workspaces.get`. Without it, `workspaceRead` in a manifest is `invalid-manifest`
(field `/permissions/features/<i>`) and neither method is on the app allowlist.
`intentAppsWorkspaceRead` is never present without `intentApps: 1`.

The daemon advertises exactly integer `server.capabilities.intentAppsPrivileged: 1`
when it also implements [Privileged capabilities (M3)](#privileged-capabilities-m3):
the Level 3 install and approval, `permissions.scopes`, the M3 features, the M3
methods and events. Without it, a level 3 manifest stays `level-unavailable` at install
and approval, an M3 feature or a `scopes` key is `invalid-manifest`, and the client
hides every M3 surface. `intentAppsPrivileged` is never present without `intentApps: 1`.
A macOS, Linux or Windows daemon advertises it. On Windows, `app.exec.run` contains
each call in a Job Object and `app.fs.*` opens every path one component at a time
from a handle ([Windows paths](#windows-paths)).

### Cloud tenants *(prepared)*

On a [cloud tenant](../cloud-accounts.md#7-tenant-connections-prepared) the
installed bundle files are stored in object storage (see
[Tenant object storage](../../ARCHITECTURE.md#tenant-object-storage-cloud-tenants)),
not in a library folder on the server, so an installed app survives the tenant
moving to another server. `app.install` with `uploadId` works as described
here. `app.install` with `workspaceId` + `path` answers `-32003`
`data.code: "cloud-managed"` ([§9](../09-error-codes.md#cloud-tenant-refusals-prepared)):
the server has no checkout to read it from. A server without object storage
configured refuses `app.install` with `cloud-managed` too. Storage failures use
`storage-unavailable`, `storage-quota` and `storage-busy`
([§9](../09-error-codes.md#tenant-object-storage-errors-prepared)).
Self-hosted tenants and the desktop are unchanged.

### Roles

| Party | Connection | What it does |
| --- | --- | --- |
| Library owner | Administrator connection (local UDS seat or the legacy owner token) | Installs, approves, revokes, uninstalls; opens app sessions; reads bundle files for the `intent-app://` scheme |
| Agent | MCP / `ws.rpc` (acts as the primary principal) | May call `app.install` from a workspace (including `dryRun`), `app.list`, `app.get`. Refused for the user-only methods and the package install below |
| App host | The desktop main process (cloudlands-fe) | Owns the app window, the `intent-app://` scheme, the preload bridge and one app connection per open app |
| App | Renderer of the app window | Calls `window.intent` only. It never sees a token and never connects to the daemon itself |

**User-only methods.** `app.approve`, `app.session.open`, `app.install` with
`uploadId`, `file.attachmentUpload.begin` with `purpose: "app-package"`, and the M3
methods `app.session.grantPath`, `app.secrets.provide` and `app.respondPermission` are refused
with `-32003 { code: "forbidden", detail: "user-only" }` when the call comes from an
agent (an MCP tool or a `ws.rpc` proxy call). An agent can therefore never approve an
app, obtain a session token or install a package; it installs from its workspace. All
other `app.*` library methods are administrator methods that agents may call.

**Guests and host members.** No `app.*` method is on the collaborator allowlist
([§5.48](./multiplayer.md#the-collaborator-allowlist--methods-default-deny)) or the
host member allowlist ([§5.49](./shared-host-membership.md)). They get the
connection-level `-32003` without `data`. The app library is daemon-global and
owner-only.

### App format

A bundle is a directory. It contains `intent-app.json` (the manifest) at its root,
plus static files, plus an optional detached signature file `intent-app.sig` at its
root ([Publisher and signature](#publisher-and-signature-reserved)). The daemon reads a
bundle from a directory inside a workspace, or from an uploaded
[app package](#app-packages) (a zip of the bundle directory).

#### Manifest file (intent-app.json)

```jsonc
{
  "manifestVersion": 1,                 // required, exactly 1
  "id": "pomodoro-timer",               // required, ^[a-z0-9](?:[a-z0-9-]{1,62})[a-z0-9]$ (3–64 chars)
  "name": "Pomodoro Timer",             // required, 1–64 chars after trim, no control chars
  "version": "1.0.0",                   // required, SemVer 2.0.0, ≤ 64 chars
  "description": "A focus timer.",      // optional, ≤ 280 chars
  "icon": "icon.png",                   // optional, bundle path of a PNG (square, 256 px or more recommended)
  "entry": "index.html",                // optional, bundle path of an .html file; default "index.html"
  "permissions": {                      // required
    "level": 2,                         // required: 1 | 2 | 3
    "features": ["models", "notifications"], // optional, default []; unique values
    "scopes": { }                       // optional (intentAppsPrivileged: 1), default {}; see Permission scopes
  },
  "window": {                           // optional
    "width": 960,                       // 320–4096, default 960
    "height": 640,                      // 240–4096, default 640
    "minWidth": 320,                    // optional, 320–width
    "minHeight": 240,                   // optional, 240–height
    "resizable": true,                  // default true
    "alwaysOnTop": false                // default false; true needs the "alwaysOnTop" feature
  },
  "publisher": {                        // optional, reserved (stored, not verified in M1)
    "name": "Example Labs",             // required in the object, 1–128 chars after trim, no control chars
    "url": "https://example.com",       // optional, absolute https URL, ≤ 2048 chars
    "keyId": "ed25519:Rk9P…"            // optional, 1–256 printable ASCII chars, opaque; names the signing key
  },
  "updateUrl": "https://example.com/apps/pomodoro-timer"   // optional, reserved: absolute https URL, ≤ 2048 chars; M1 never fetches it
}
```

Unknown top-level keys, unknown keys in `permissions`, `window` or `publisher`, and
wrong types are `invalid-manifest`. A manifest without `publisher` and `updateUrl`
stays valid. A bundle path is a relative path with `/` separators, no `..`
segment, no leading `/`, no `\`, no NUL, at most 512 UTF-8 bytes, and it must name a
regular file of the bundle.

#### Validation rules

These rules apply to every limit in this section; intentd, the SDK validator and the
mock bridge must agree:

- **chars** counts Unicode code points (not UTF-16 units, not bytes). **bytes** counts
  UTF-8 bytes. "After trim" removes leading and trailing Unicode `White_Space`.
- **Control characters** are C0 (U+0000–U+001F), DEL (U+007F) and C1 (U+0080–U+009F).
  "No control chars" and the storage key rule both use this set.
- **Printable ASCII** is U+0021–U+007E (no space).
- **https URL**: printable ASCII only, at most 2048 chars, starts with the lowercase
  prefix `https://`, contains no `\`, has a character other than `/` right after the
  prefix, and parses as an absolute URL (WHATWG URL) with a non-empty host. The two
  extra rules refuse forms the parser repairs, such as `https:///path` (read as host
  `path`) and `https://\path`.
- **`intent-app.sig` limits**: at most 16384 bytes. It counts toward the 2000-file and
  64 MiB limits, but not toward `fileCount` / `sizeBytes`.
- **`signature` value**: checked only against `^[A-Za-z0-9_-]{1,1024}$`; the base64url
  length modulo 4 is not checked in M1.

#### Features

| Feature | Level | Grants | Enforced by |
| --- | --- | --- | --- |
| `notifications` | 2 | `app.notify` | intentd (service level) |
| `models` | 2 | `app.models.list`, `app.complete` | intentd (service level) |
| `workspaceRead` | 2 | `app.workspaces.list`, `app.workspaces.get` | intentd (service level, M2) |
| `globalShortcuts` | 2 | `intent.shortcuts.*` | App host |
| `alwaysOnTop` | 2 | `intent.window.setAlwaysOnTop`, `window.alwaysOnTop: true` | App host |
| `clipboardWrite` | 2 | `intent.clipboard.writeText` | App host (M3) |
| `openExternal` | 2 | `intent.os.openExternal` | App host (M3), scope `openExternal` |
| `tray` | 2 | `intent.tray.set`, `intent.on("tray-action")` | App host (M3) |
| `network` | 3 | `app.network.fetch` | intentd (M3), scope `network` |
| `exec` | 3 | `app.exec.run` | intentd (M3), scope `exec` |
| `fsRead` | 3 | `app.fs.stat`, `app.fs.list`, `app.fs.read`, `intent.fs.pickDirectory`, `intent.fs.pickFiles` | intentd (M3), scope `fs.read` |
| `fsWrite` | 3 | `app.fs.write`, `app.fs.mkdir`, `app.fs.delete`, `intent.fs.pickDirectory` | intentd (M3), scope `fs.write` |
| `clipboardRead` | 3 | `intent.clipboard.readText` (focused window only) | App host (M3) |
| `secrets` | 3 | `app.secrets.list`, `app.secrets.request`, `secretHeaders`, `secretEnv` | intentd (M3), scope `secrets` |

A level 1 manifest must have `features: []`. A level 2 manifest may list the level 2
features; a level 3 manifest may list every feature. A level 3 feature in a level 2
manifest and any other value are `invalid-manifest`. The names `mcp` and `agentTasks`
are reserved for M2 and are `invalid-manifest` until a docs change defines them.
`workspaceRead` needs `intentAppsWorkspaceRead: 1`; a daemon without it refuses
`workspaceRead` with `invalid-manifest` (field `/permissions/features/<i>`). The M3
features (from `clipboardWrite` down) need `intentAppsPrivileged: 1`. A daemon without
it refuses an M3 feature with `invalid-manifest` (field `/permissions/features/<i>`),
and then a level 3 manifest with `level-unavailable`. The feature check runs first.

#### Bundle limits

At most 2000 regular files, each at most 16 MiB, at most 64 MiB in total. Symlinks,
device files and sockets anywhere under the bundle root are `invalid-bundle`. Empty
directories are ignored. `intent-app.json` must be at most 64 KiB. `intent-app.sig`
must be at most 16 KiB and counts toward the file limits.

#### Bundle hash

The hash is computed over every regular file under the bundle root, the manifest
included, **except** the one root path `intent-app.sig` (a file of that name in a
subdirectory is hashed like any other). intentd, the SDK and the mock bridge must
produce the same bytes:

1. Collect each file's bundle path (relative, `/` separators, UTF-8 as stored on disk,
   no normalization).
2. Sort the paths by their UTF-8 bytes (ascending, bytewise).
3. Feed SHA-256, for each file in order: the path bytes, one `0x00` byte, the file
   length as ASCII decimal digits, one `0x00` byte, the file content bytes.
4. The hash is the string `"sha256:"` followed by the 64-char lowercase hex digest.

Approval is bound to this hash. Any change to any hashed file gives a new hash. A
change to `intent-app.sig` alone does not, so a replace install that only adds or
changes the signature keeps the approval.

#### Publisher and signature (reserved)

M1 **stores and returns** publisher and signature data, **checks only their shape**,
and **never verifies** them. Verification arrives with a later milestone (package
signatures); until then no client may show a publisher as confirmed or treat a signature as trust.

- `publisher` is part of the manifest, so it is covered by the bundle hash.
- `intent-app.sig` is a detached signature over the bundle hash, so it does not change
  the hash it signs. It is UTF-8 JSON:

```jsonc
// intent-app.sig — every key required, no other keys
{
  "sigVersion": 1,                     // exactly 1
  "algorithm": "ed25519",              // reserved: 1–32 chars of [a-z0-9-]; "ed25519" is the only value defined
  "keyId": "ed25519:Rk9P…",            // 1–256 printable ASCII chars; should equal manifest publisher.keyId
  "bundleHash": "sha256:9f2c…",        // the bundle hash that was signed
  "signature": "q83v…"                 // base64url without padding, 1–1024 chars
}
```

- Reserved signed message (for the later milestone): the UTF-8 bytes of
  `"intent-app-sig-v1\n"` followed by the `bundleHash` string.
- A malformed `intent-app.sig` (not JSON, too large, a missing, extra or wrong-typed
  key) is `invalid-bundle` with `path: "intent-app.sig"`. A well-formed file whose
  `bundleHash` or `keyId` does not match is **not** an error in M1: it is stored and
  returned as `status: "unverified"`.
- `intent-app.sig` is stored with the app but is not a bundle file: `app.readBundle`
  answers `file-not-found` for it, and `fileCount` / `sizeBytes` exclude it.

#### App packages

An app package is one file that holds a bundle: a ZIP archive (PKWARE APPNOTE) of the
bundle directory. The suggested extension is `.intentapp`; the daemon ignores the file
name and reads the content. A plain `.zip` of the bundle folder is a valid package.

**Layout.** `intent-app.json` is either at the archive root, or inside exactly one
top-level folder (`<folder>/intent-app.json`), which is the layout that "Compress" in
macOS Finder and "Send to → Compressed folder" in Windows Explorer give for a folder.
In the second case the daemon removes the `<folder>/` prefix from every entry, and every
other entry must be inside that folder too. Entries under a root `__MACOSX/` folder
(macOS resource forks) are skipped before the layout check. Directory entries (names
that end in `/`) are skipped; empty directories are ignored, as in a directory bundle.

**Same hash.** The daemon writes the entries to a private scratch directory and then
reads that directory with the same validation and the same
[bundle hash](#bundle-hash) as a workspace install. A package of a folder and a
workspace install of the same folder give the same `bundleHash`, so one approval
applies to both. Zip metadata (timestamps, permissions, comments, compression, entry
order) does not change the hash.

**Refusals.** The daemon checks the whole central directory before it decompresses any
entry. These are `invalid-package` (`detail` names the rule, `entry` names the raw entry
or `null`):

- Not a ZIP archive, a damaged archive, or a split or multi-disk archive.
- An encrypted entry (traditional PKWARE or AES), or a compression method other than
  0 (stored) and 8 (deflate).
- An entry name that is not valid UTF-8 (raw name bytes; the language-encoding flag is
  not required), or that contains `\`, NUL or a control character, starts with `/`,
  has a drive prefix (`C:`), or has an empty, `.` or `..` segment. These are path
  escapes; the daemon never writes such an entry.
- Two entries with the same name, a file entry that is also a folder of another entry
  (`a` and `a/b`), or two names that the daemon's file system treats as the same name
  (for example letter case on macOS and Windows).
- No `intent-app.json` at the root and not exactly one top-level folder that contains it.
- More than 10000 entries in the central directory (skipped entries included).
- An entry that decompresses to more bytes than its declared size, or whose CRC-32 does
  not match. The daemon stops reading the entry at the declared size plus one byte.

These are `invalid-bundle` with the bundle `path` (after the prefix is removed), the
same as for a directory bundle:

- A symlink entry (Unix mode `S_IFLNK` in the external attributes) or any other
  non-regular entry (device, FIFO, socket).
- More than 2000 files, a declared or decompressed file larger than 16 MiB, a declared
  or decompressed total larger than 64 MiB, `intent-app.sig` larger than 16 KiB, or a
  bundle path longer than 512 bytes. Declared sizes are checked before decompression and
  actual sizes while decompressing, so a small archive that inflates beyond the limits
  (a zip bomb) stops at the limit.

An `intent-app.json` larger than 64 KiB is `invalid-manifest` with `field: ""`, the same
as for a directory bundle; the daemon checks its declared size before decompression.

A package is at most **80 MiB** (`83886080` bytes) as uploaded. Every other manifest and
bundle rule applies unchanged after unpacking. The scratch directory is private to the
daemon (mode `0700` on Unix), files are created with no-follow, create-new opens, and the
directory is deleted when the install ends, on success or failure.

#### Serving and isolation

- The daemon copies the bundle into its library at install, so later edits in the
  workspace do not change the installed app. Only a new `app.install` does.
- The app host serves the installed files from a main-owned `intent-app://<appId>/`
  scheme through `app.readBundle`. It never loads an app from a remote URL, a
  `file://` path or the Vite dev origin.
- Every response from the scheme carries this Content-Security-Policy:
  `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' data: blob:; connect-src 'none'; object-src 'none'; frame-src 'none'; worker-src 'self'; base-uri 'none'; form-action 'none'`.
  An app has no network access of its own. All daemon access goes through the bridge.
- Each app has its own persistent session partition `persist:intent-app-<appId>`
  (browser storage, IndexedDB). Uninstall clears it.

### Shapes

```jsonc
// App — app.list rows, app.get, app.install. Every key is always present.
{
  "id": "pomodoro-timer",
  "name": "Pomodoro Timer",
  "version": "1.0.0",
  "description": "A focus timer.",           // string | null
  "icon": "icon.png",                        // bundle path | null
  "entry": "index.html",
  "bundleHash": "sha256:9f2c…",              // the installed bundle
  "fileCount": 4,
  "sizeBytes": 18234,
  "permissions": { "level": 2, "features": ["models", "notifications"], "scopes": {} },   // requested, from the manifest; scopes {} without intentAppsPrivileged
  // permissions.scopes is the manifest scopes with the defaults of Permission scopes applied
  "risk": { "tier": "standard", "flags": [] },   // M3: computed from permissions (see Risk tiers); { "standard", [] } without intentAppsPrivileged
  "window": { "width": 960, "height": 640, "minWidth": null, "minHeight": null, "resizable": true, "alwaysOnTop": false },
  "approval": {
    "status": "approved",                    // "pending" | "approved" | "revoked"
    "level": 2,                              // 1 | 2 | null (null unless approved or revoked)
    "features": ["models"],                  // granted subset of permissions.features; [] unless approved or revoked
    "bundleHash": "sha256:9f2c…",            // the hash the user approved | null
    "approvedAt": "2026-11-26T12:00:00.000Z", // | null
    "grantedScopes": null,                   // M3: GrantedScopes | null (null unless approved or revoked, or nothing scoped granted)
    "executionPolicy": null                  // M3: { "exec": "auto" | "prompt-each-time" } | null (null unless exec is granted)
  },
  "secrets": [],                             // M3: [{ "name": "GITHUB_TOKEN", "provided": false, "persisted": false, "requestId": null }] for granted secret names; never a value
  "source": { "workspaceId": "ws-1", "path": "apps/pomodoro" },   // the workspace install source | null for a package install or when the workspace is gone
  "installedAt": "2026-11-26T11:59:00.000Z", // first install of this id
  "updatedAt": "2026-11-26T11:59:00.000Z",   // last install, approval or revoke
  "open": false,                             // a session is live for this app
  "publisher": {                             // manifest publisher as stored | null
    "name": "Example Labs", "url": "https://example.com", "keyId": "ed25519:Rk9P…",   // url, keyId: string | null
    "verified": false                        // always false in M1
  },
  "updateUrl": "https://example.com/apps/pomodoro-timer",   // manifest updateUrl | null; reserved, never fetched in M1
  "signature": {                             // intent-app.sig as stored | null when the bundle has none
    "sigVersion": 1, "algorithm": "ed25519", "keyId": "ed25519:Rk9P…",
    "bundleHash": "sha256:9f2c…", "signature": "q83v…",
    "status": "unverified",                  // M1: always "unverified". Reserved later: "valid" | "invalid" | "untrusted-key"
    "verified": false                        // true only when status is "valid"; always false in M1
  }
}

// AppSession — app.session.open result (token only here), app.session.attach result (no token)
{
  "sessionId": "as_7d1e…",
  "token": "<64 hex chars>",                 // app.session.open only
  "appId": "pomodoro-timer",
  "bundleHash": "sha256:9f2c…",
  "level": 2,
  "features": ["models"],                    // the approved features
  "grantedScopes": null,                     // M3: as App.approval.grantedScopes
  "executionPolicy": null,                   // M3: as App.approval.executionPolicy
  "entry": "index.html",
  "window": { "width": 960, "height": 640, "minWidth": null, "minHeight": null, "resizable": true, "alwaysOnTop": false }
}
```

`approval.status` rules: a new install and a replace with a new hash set `pending`
(all other approval keys reset to `null` / `[]`). A replace with the same hash keeps
the approval. `app.approve` sets `approved`. `app.revoke` sets `revoked` and keeps the
last level, features, granted scopes, execution policy and hash for display; a later
`app.approve` can approve again. A reset to `pending` also clears `grantedScopes`,
`executionPolicy`, every session-only path grant and every provided secret value of the
app, and ends every session. A revoke drops the provided secret values too.

### Library methods (administrator)

| Method | Params | Result |
| --- | --- | --- |
| `app.install` | Exactly one source: `workspaceId` + `path`, or `uploadId` (`intentAppPackages: 1`). Plus `replace?: boolean` (default false), `dryRun?: boolean` (default false), `previewGrant?` (M3, only with `dryRun: true`) | `{ app: App, replaced: boolean, approvalReset: boolean, dryRun: boolean }`; with `previewGrant` also `risk: { tier, flags }` |
| `app.uninstall` | `appId` (req) | `{ removed: boolean }` |
| `app.list` | none | `{ apps: App[] }` |
| `app.get` | `appId` (req) | `{ app: App }` |
| `app.approve` | `appId` (req), `bundleHash` (req), `level` (req), `features` (req, may be `[]`), `grantedScopes?` (M3), `executionPolicy?` (M3), `riskAcknowledged?` (M3), `dryRun?` (M3, default false) | `{ app: App }`; with `dryRun: true` `{ app: App, dryRun: true, risk: { tier, flags } }` |
| `app.revoke` | `appId` (req) | `{ app: App, revoked: boolean }` |
| `app.readBundle` | `appId` (req), `path` (req), `bundleHash?` | `{ path, mimeType, sizeBytes, contentBase64 }` |

- **`app.install`.** `path` is the bundle directory relative to the workspace root
  (`""` or `"."` is the root). After symlinks resolve, it must stay inside the root,
  else `path-not-found`. The daemon reads and validates the manifest, checks the
  limits, computes the hash and copies the files. An existing `id` without
  `replace: true` is `app-exists`. With `replace: true` the new bundle replaces the old
  one (storage is kept), every open session of the app ends, and `approvalReset` is
  true when the hash changed. `dryRun: true` validates and returns the would-be `App`
  (`approval.status: "pending"`, `open: false`) and stores nothing, ends nothing and
  publishes nothing; `app-exists` still applies so an agent learns about the conflict.
  Publishes `app:installed`, then `app:approval-changed` when `approvalReset`.
  Both sources, neither source, `uploadId` together with `workspaceId` or `path`, or
  `path` without `workspaceId` is `invalid-params`.
- **`app.install` from a package.** User-only. `uploadId` names an upload that was
  opened with `file.attachmentUpload.begin { purpose: "app-package" }` and has all its
  chunks ([Package upload](#package-upload)). The daemon verifies the staged bytes as
  `file.attachmentUpload.commit` does (the declared size, gap-free `seq` from 0, the
  declared SHA-256), unpacks the [app package](#app-packages), and then runs the same
  install as the workspace arm: same checks, same `replace` / `dryRun` rules, same
  result and events. `App.source` is `null`. An unknown, expired or already used
  `uploadId`, an upload with a different `purpose`, an incomplete upload, a SHA-256
  mismatch, or an upload that is busy with a chunk or another install is
  `upload-invalid` with a `detail`. A successful install that is not `dryRun` ends the
  upload and deletes its staged bytes. A `dryRun` and every failure keep the upload, so
  the client can call `app.install` again (for example with `replace: true` after
  `app-exists`, or without `dryRun` after a preview); the client calls
  `file.attachmentUpload.abort` when it does not install. An abort after a successful
  install answers `{ aborted: false }`.
- **`app.uninstall`.** Ends every session, deletes the installed files, the approval and
  the app's `app.storage` data. The host clears the session partition when it sees
  `app:removed`. An unknown `appId` answers `{ removed: false }` and publishes nothing.
- **`app.list`.** Sorted by `name` (case-insensitive), then `id`.
- **`app.approve`.** User-only. `bundleHash` must equal the installed hash, else
  `hash-mismatch` (the user approved what they saw). `level` must equal
  `permissions.level`, else `invalid-params`. `features` must be a subset of
  `permissions.features`, else `invalid-params`; the user may decline features.
  `level: 3` is `level-unavailable` without `intentAppsPrivileged: 1`. The M3 params
  follow [Approving scopes](#approving-scopes). Approving an approved app with the same
  values is a no-op that publishes nothing; otherwise it publishes `app:approval-changed`.
  A change of granted features, granted scopes or execution policy ends every open
  session of the app, so the host reopens it with the new grant.
- **`app.revoke`.** Ends every session and publishes `app:approval-changed`.
  `revoked: false` (no event) when the app was not approved.
- **`app.readBundle`.** `path` is a bundle path (`""`, `/`, a directory or an unknown
  file is `file-not-found`). With `bundleHash`, a different installed hash is
  `hash-mismatch`, so the host never mixes files of two versions in one window.
  `mimeType` comes from the extension: `.html` `text/html`, `.js` / `.mjs`
  `text/javascript`, `.css` `text/css`, `.json` / `.map` `application/json`, `.svg`
  `image/svg+xml`, `.png` `image/png`, `.jpg` / `.jpeg` `image/jpeg`, `.gif`
  `image/gif`, `.webp` `image/webp`, `.ico` `image/x-icon`, `.woff` `font/woff`,
  `.woff2` `font/woff2`, `.ttf` `font/ttf`, `.otf` `font/otf`, `.wasm`
  `application/wasm`, `.txt` `text/plain`, `.mp3` `audio/mpeg`, `.mp4` `video/mp4`,
  `.webm` `video/webm`, else `application/octet-stream`. Text types carry no charset
  parameter; the host adds `; charset=utf-8` for `text/*`. It returns a whole file
  (up to 16 MiB before base64), so intentd classifies it as `BulkTransfer` in
  `PAYLOAD_CLASSES`. Over a remote (WSS) connection the host sends it on a
  [transfer connection](./files-terminal-browser.md) and lists it in the app's
  `TRANSFER_METHODS`; over the local socket it uses its one administrator connection.

### Package upload

A client sends a package to the daemon with the existing staged upload of
[§5.9](./files-terminal-browser.md) (`file.attachmentUpload.begin` / `.chunk` /
`.abort`), with the additive `begin` param `purpose: "app-package"`. The package does
not need a workspace, and the client uses the same chunk loop and the same transfer
connection rules as for an attachment. `app.install { uploadId }` takes the place of
`file.attachmentUpload.commit`:

```jsonc
// 1. begin — no workspaceId
{ "method": "file.attachmentUpload.begin",
  "params": { "purpose": "app-package", "fileName": "pomodoro-timer.intentapp",
              "sizeBytes": 18734, "sha256": "<64 hex chars of the whole file>" } }
// → { "uploadId": "upload-…", "maxChunkBytes": 16777216 }

// 2. chunk — unchanged (seq from 0, base64, any order, a retry of a seq is idempotent)
{ "method": "file.attachmentUpload.chunk",
  "params": { "uploadId": "upload-…", "seq": 0, "data": "<base64>" } }
// → { "uploadId": "upload-…", "seq": 0, "receivedBytes": 18734 }

// 3. install — in place of commit
{ "method": "app.install", "params": { "uploadId": "upload-…", "replace": false, "dryRun": false } }
// → { "app": App, "replaced": false, "approvalReset": false, "dryRun": false }

// On cancel, or after a failure the client does not retry:
{ "method": "file.attachmentUpload.abort", "params": { "uploadId": "upload-…" } }
// → { "uploadId": "upload-…", "aborted": true }
```

Rules for an `app-package` upload, in addition to the §5.9 rules:

- **Who.** An administrator connection that is not an agent. An agent is
  `-32003 { code: "forbidden", detail: "user-only" }`. `file.attachmentUpload.begin`
  is on the collaborator allowlist for attachments, so for a guest or host member the
  daemon checks the `purpose` itself and answers `-32003` (Forbidden). An app
  connection never reaches `file.*`. `chunk` and `abort` of an `app-package` upload
  from any other caller answer as for an unknown `uploadId`, so the upload cannot be
  probed.
- **Params.** `purpose` is `"attachment"` (the default, today's behavior) or
  `"app-package"`; any other value is `-32602`. With `"app-package"`, `workspaceId` and
  `idempotencyKey` must be absent (`-32602`), `mimeType` is ignored, `fileName` passes
  the same basename check, and `sizeBytes` is at most 83886080 (80 MiB), else `-32602`
  naming the limit.
- **Bounds.** At most **2** live `app-package` uploads per daemon (a `begin` at the cap
  is `-32602` naming the live count); the same 15-minute idle TTL. They do not count
  toward the per-workspace attachment cap.
- **Commit.** `file.attachmentUpload.commit` of an `app-package` upload is `-32602`
  ("use app.install") and keeps the upload.
- **Locality.** An `app-package` upload belongs to the contacted daemon: it carries no
  `workspaceId`, so it is never routed to a workspace home, and `app.install` with that
  `uploadId` must go to the same daemon. Uploads live in memory only; a daemon restart
  drops them.
- **Calls on another connection.** As for attachments, the upload is not bound to the
  connection that began it. The client may send `app.install` on its main connection
  while the chunks go on a transfer connection.

### Sessions and the app principal

| Method | Params | Result |
| --- | --- | --- |
| `app.session.open` | `appId` (req), `hostBlockedPaths?` (M3) | `AppSession` (with `token`) |
| `app.session.close` | `sessionId` (req) | `{ closed: boolean }` |
| `app.session.attach` | `token` (req) | `AppSession` (without `token`) |
| `app.session.grantPath` | `sessionId` (req), `path` (req), `access` (req), `riskAcknowledged?` (default false) | `{ path }` (M3, user-only; see [Session path grants](#session-path-grants)) |

**Open.** User-only, on an administrator connection. The app must be `approved` for
its installed hash, else `not-approved`. The token is 32 random bytes, hex-encoded. The
daemon keeps only its SHA-256, in memory; tokens do not survive a daemon restart. An
app has at most one session: opening a new one ends the old one first.

**Attach.** The host opens a **new** connection to the daemon (the same transport it
uses for its administrator connection: local UDS / named pipe, or WSS with the owner
token) and sends `app.session.attach { token }` as the **first** request, before
`client.hello` and before anything else. On success the connection is bound to the
app principal for the rest of its life. This is a one-way narrowing of an
administrator connection; nothing can widen it again. Rules:

- The connection must be admitted as administrator. A guest or host member
  connection gets `-32003` (the method is on no non-administrator allowlist).
- Any earlier request on the connection makes attach fail with `attach-not-first`.
- An unknown, ended or wrong token is `session-invalid`.
- On every attach failure the daemon sends the error response and then closes the
  connection.
- More than one connection may attach with the same token (a reconnect). All of them
  close when the session ends.
- `app.session.attach` is a fast-path method: it acts on per-connection state.

**Session end.** A session ends on `app.session.close`, a new `app.session.open` for
the app, `app.revoke`, `app.uninstall`, `app.install` with `replace: true`, an
`app.approve` that changes the granted features, a daemon restart, and when the
administrator connection that opened it closes. On end the daemon forgets the token and
closes every attached connection: WSS close code **1008** with reason
`app session ended`, UDS / named pipe EOF. `app.session.close` of an unknown or ended
session answers `{ closed: false }`.

**The app principal.** An attached connection is bound to
`{ kind: "app", appId, bundleHash, level, features, sessionId }`. It is a
non-administrator principal, but the collaborator allowlist does not apply: the
level allowlist below replaces it. Agents, notes and other principals never see app
connections as members or presence. `principal.me` on an app connection answers:

```jsonc
{ "kind": "app", "id": "app:pomodoro-timer", "appId": "pomodoro-timer", "bundleHash": "sha256:9f2c…",
  "level": 2, "features": ["models"], "sessionId": "as_7d1e…",
  "isAdministrator": false, "login": null, "displayName": "Pomodoro Timer", "avatarUrl": null }
```

On daemons that advertise `intentApps: 1`, `principal.me` on a person connection also
carries the additive `kind: "person"`. A missing `kind` means `"person"`.

App connections never send `client.hello`, receive no events (`events.subscribe` is
not allowlisted, and the daemon fans no event out to them) and are not counted in
`client.list`.

### The app allowlists — methods (default-deny)

The connection's single inbound chokepoint
([§5.48](./multiplayer.md#the-collaborator-allowlist--methods-default-deny)) checks an
app connection against the list for its approved `level` **before every classify and
dispatch path**. A miss, unknown names included, is `-32003 "Forbidden"` without
`data`. The lists are exact; intentd freezes them in golden tests
(`APP_LEVEL1_METHODS`, `APP_LEVEL2_METHODS`, `APP_LEVEL3_METHODS`).

**Level 1 — Default (5 methods)**

| Namespace | Allowed methods |
| --- | --- |
| app (4) | storage.delete, storage.get, storage.list, storage.set |
| principal (1) | me |

**Level 2 — App features (10 methods)**: Level 1 plus:

| Namespace | Allowed methods |
| --- | --- |
| app (5) | complete, models.list, notify, workspaces.get, workspaces.list |

**Level 3 — Full access (20 methods)**: Level 2 plus:

| Namespace | Allowed methods |
| --- | --- |
| app (10) | exec.run, fs.delete, fs.list, fs.mkdir, fs.read, fs.stat, fs.write, network.fetch, secrets.list, secrets.request |

Without `intentAppsWorkspaceRead: 1`, `app.workspaces.get` and `app.workspaces.list`
are not on the allowlist. Without `intentAppsPrivileged: 1` no connection is bound at
level 3. Inside the list, each M3 method also needs its feature and its granted scope
([Privileged capabilities](#privileged-capabilities-m3)).

Everything else is refused, including `client.hello`, `events.*`, `event.*`,
`agent.*` (also `agent.completeOnce`), `models.list`, `file.*`, `host.*`, `mcp.*`,
`settings.*`, the library methods and every `app.session.*` method.

**Feature checks (service level).** Inside the allowed set, a method whose feature is
not in the session's `features` is `-32003 { code: "forbidden", detail: "feature <name> not approved" }`:
`app.notify` needs `notifications`; `app.models.list` and `app.complete` need `models`;
`app.workspaces.list` and `app.workspaces.get` need `workspaceRead`;
`app.network.fetch` needs `network`; `app.exec.run` needs `exec`; `app.fs.stat`,
`app.fs.list` and `app.fs.read` need `fsRead`; `app.fs.write`, `app.fs.mkdir` and
`app.fs.delete` need `fsWrite`; `app.secrets.*` need `secrets`.

**Event types.** None. The app event allowlist is empty in M1.

### App methods (app principal)

These methods take the app from the bound principal. No method takes an `appId`. Any
caller that is not an app principal (the administrator included) gets
`-32003 { code: "forbidden", detail: "app principal required" }`.

| Method | Params | Result |
| --- | --- | --- |
| `app.storage.get` | `key` (req) | `{ found: boolean, value: JSON \| null }` |
| `app.storage.set` | `key` (req), `value` (req, any JSON) | `{ usedBytes: number }` |
| `app.storage.delete` | `key` (req) | `{ deleted: boolean }` |
| `app.storage.list` | `prefix?` (default `""`), `cursor?`, `limit?` (1–1000, default 100) | `{ keys: string[], nextCursor: string \| null }` |
| `app.notify` | `title` (req), `body?`, `tag?` | `{ notificationId: string }` |
| `app.models.list` | none | `{ defaultProvider: string \| null, providers: AppModelProvider[] }` |
| `app.complete` | `prompt` (req), `system?`, `provider?`, `model?`, `reasoningEffort?`, `timeoutMs?`, `tools?` | `{ available: true, text, provider, model, tools?, toolUses? }` or `{ available: false, reason }` |
| `app.workspaces.list` | `includeArchived?` (default false), `includeRetired?` (default false), `cursor?`, `limit?` (1–200, default 50) | `{ workspaces: AppWorkspace[], nextCursor: string \| null }` |
| `app.workspaces.get` | `workspaceId` (req) | `{ workspace: AppWorkspace }` |

**Storage.** A durable key-value store per app id, in the daemon database. It is kept
across `replace` installs and revokes and deleted by uninstall.

- `key`: 1–256 UTF-8 bytes, no control characters (C0, DEL, C1; see Validation rules), else
  `invalid-key`.
- `value`: any JSON value, `null` included. Its compact serialized form is at most
  256 KiB, else `value-too-large`.
- Quota: the sum of key bytes plus serialized value bytes is at most 10 MiB per app.
  A `set` that would exceed it is `quota-exceeded` with `{ limitBytes, usedBytes }` and
  changes nothing. `usedBytes` in the result is the total after the write.
- `list` returns keys that start with `prefix`, sorted by UTF-8 bytes. `cursor` is the
  opaque `nextCursor` of the previous page; an invalid cursor is `invalid-params`.
  `nextCursor` is `null` on the last page.

**`app.notify`.** `title`: 1–128 chars after trim. `body`: at most 1024 chars. `tag`:
1–64 chars; a later notification with the same tag replaces the earlier one. The daemon
validates, applies a limit of 10 calls per app per rolling 60 s (`rate-limited` with
`retryAfterMs`), and returns an id. **The calling app host shows the OS notification**
after a success; the daemon publishes no event and sends no push in M1. A click on the
notification focuses the app window.

**`app.models.list`.** The providers that `app.complete` can use: auggie, claude-code,
codex and pi (a subset of the providers `agent.completeOnce` serves,
[§5.32](./agent-aux.md#532-agentcompleteonce--one-shot-promptcompletion)) that are
registered on this daemon.

```jsonc
// AppModelProvider
{ "providerId": "claude-code", "displayName": "Claude Code",
  "available": true,                    // false when the adapter cannot run
  "reason": null,                       // string when available is false (display only, never parse)
  "defaultModel": "claude-opus-5-5",    // string | null (provider default)
  "models": [ { "id": "claude-opus-5-5", "displayName": "Claude Opus 5.5" } ],
  "webTools": true }                    // app.complete can run web search + web fetch
```

`webTools` is `true` for claude-code and its profiles when the call runs on this daemon.
It is `false` for every other provider and on an orchestrator (the call runs on a
machine without tools). Older daemons omit it; treat a missing value as `false`.

`defaultProvider` is the effective default provider of `agent.completeOnce`, or `null`
when it has none or `app.complete` cannot use it. Models come from the `models.list`
cache (§5.30); no refresh is forced.

**`app.complete`.** A one-shot model call on the same executors as
`agent.completeOnce` (the auggie print route or an ephemeral ACP session; no agent
session, no workspace; the daemon uses a private temporary directory as the working
directory). It is a **separate entry point** with **explicit provider routing**: it
does not call `agent.completeOnce` and does not change §5.32.

- `provider` selects the provider directly. When it is omitted, `defaultProvider` from
  `app.models.list` is used. An id not in `app.models.list` is `provider-unknown`. The
  effective default provider never overrides an explicit `provider`.
- `model` is a model id of the selected provider, resolved against that provider only
  (never against the default provider). When it is omitted, the provider's
  `defaultModel` is used. An id not in that provider's `models` is `model-unknown`.
- completeOnce's `type` (a quick-action preference key such as `commit` or `review`)
  is not used and not set by `app.complete`.
- `prompt`: 1–200000 chars. `system`: at most 50000 chars; it is the system prompt.
  `reasoningEffort` has the completeOnce meaning.
- `timeoutMs`: 1000–300000, default 120000 (240000 when web tools run); expiry is
  `-32603 { code: "timeout" }` and the provider process is reaped.
- `tools`: an allowlist of tool groups. `"web"` is the only name: the provider's web
  search and web fetch tools. Any other name, or a value that is not an array of
  strings, is `invalid-params`. When omitted (or `[]`), the call has no tools, as before.
  With `["web"]` on a provider whose `webTools` is `true`, the session enables only
  those two tools: no file, shell or edit tools and no MCP servers. claude-code gets
  `_meta.claudeCode.options.tools` and `allowedTools` of `["WebSearch", "WebFetch"]`,
  and the daemon approves (`allow_once`) only a permission request for those two tools;
  it denies every other request. On a provider without web tools the call runs without
  tools.
- When the call sends `tools`, the result also has `tools` (the tool groups the call
  could use: `["web"]`, or `[]` when the provider has no web tools) and `toolUses`
  (the tool calls of the turn, in order: `{ name: string | null, title: string }`, where
  `name` is the provider's tool name such as `"WebSearch"` and `title` is its display
  text, such as the query or URL). Without `tools`, the result is unchanged.
- At most 2 calls per app are in flight; a third is `rate-limited` with
  `retryAfterMs: 1000`.
- A selected provider whose adapter cannot run (`available: false` in
  `app.models.list`), or no provider at all (`provider` omitted and `defaultProvider`
  is `null`), is the typed `{ available: false, reason }` result, not an error.
- The result echoes the `provider` and `model` that ran. Model calls use the owner's
  provider sign-in; the daemon logs each call with `appId` for audit, and logs the
  tool names and count of a call that used tools.

#### `app.workspaces.*`

Needs `intentAppsWorkspaceRead: 1` and the level 2 `workspaceRead` feature (a standard
boolean toggle in the install approval dialog, with no `permissions.scopes` key and no
effect on `App.risk`). Exposes live, read-only workspace metadata from the daemon's
store—never notes, tasks, conversations, daemon tokens, internal DB paths or mutations.

```jsonc
// AppWorkspace — every key is always present.
{
  "id": "workspaceread-implement",
  "title": "Implement M2 workspaceRead for Intent apps",
  "hasTitle": true,                            // true when trimmed title is non-empty and differs from id
  "status": "Active",                          // "Active" | "Inactive" | "Archived" | "Retired"
  "archived": false,                           // true for Archived and Retired
  "statusMessage": null,                       // trimmed non-empty string | null
  "branch": "feat/intent-apps-workspace-read", // string ("" for plain-folder workspaces)
  "repositoryName": "intent",                  // string | null
  "worktreePath": "/Users/me/intent/workspaces/workspaceread-implement/intent", // string | null
  "createdAt": "2026-12-07T06:11:34.000Z",     // ISO 8601 UTC
  "updatedAt": "2026-12-07T06:15:00.000Z",     // ISO 8601 UTC
  "lastActivity": "2026-12-07T06:15:00.000Z",  // ISO 8601 UTC | null
  "tags": []                                   // string[]
}
```

- **`worktreePath`.** Always returned as read-only metadata (`worktree_path`, else
  `path`, else `repository_path`, when non-empty), or `null` when the workspace is
  remote (`is_remote`), retired (`status: "Retired"`), or has no local folder. Seeing a
  `worktreePath` never grants `fsRead` or `exec` access: apps still need explicit level
  3 grants covering that path to read files or run commands there.
- **`app.workspaces.list`.** Returns non-deleted user workspaces ordered by
  `(createdAt, id)` ascending (matching `workspace.list`). Excludes deleted workspaces,
  the internal virtual Chief workspace (`__chief__`) and internal home records
  (`__home__:*`). `includeArchived` defaults to `false`; `includeRetired` defaults to
  `false` (`includeArchived: true` alone never returns `Retired` rows). `limit` is
  1–200 (default 50). `cursor` is the opaque `nextCursor` from the previous page and is
  bound to `(includeArchived, includeRetired)`; an invalid or filter-mismatched cursor
  is `invalid-params`. `nextCursor` is `null` on the last page.
- **`app.workspaces.get`.** `workspaceId` must be a non-empty string, else
  `invalid-params`. Returns `{ workspace: AppWorkspace }` for any live active, inactive,
  archived or retired workspace. Unknown, deleted, virtual Chief (`__chief__`) and
  internal home (`__home__:*`) ids are `-32602 { code: "not-found" }`.
- **Limits & audit.** At most 4 `app.workspaces.*` calls per app are in flight and at
  most 60 start per rolling 60 s; over either is `-32603 { code: "rate-limited", retryAfterMs }`.
  Every `app.workspaces.list` and `app.workspaces.get` call (allowed or refused) appends
  an audit row to `app.audit.list`.

### Privileged capabilities (M3)

Needs `intentAppsPrivileged: 1`. These rules hold for every M3 capability:

- The CSP of [Serving and isolation](#serving-and-isolation) does not change. An app
  renderer never gets network, Node or file access of its own. Each privileged call
  goes `window.intent` → host preload → host main (IPC) → the app connection →
  intentd, which checks it against the app principal. OS UI actions (clipboard, open
  external, tray, file pickers) are host-local and the host checks them.
- `app.approve` stays user-only. An agent can install a level 3 app from a workspace
  but can never approve it, grant a path, provide a secret or answer a prompt.
- Approval stays bound to `bundleHash`. A change to any hashed file resets the
  approval to `pending`, clears the granted scopes, the path grants and the secret
  values, and ends every session ([Shapes](#shapes)).
- A dangerous feature (`network`, `exec`, `fsRead`, `fsWrite`, `secrets`) needs an
  explicit scope in the manifest. The user can narrow or decline each scope during
  approval, and intentd enforces only the granted subset.
- intentd hard-blocks its own state, even at level 3 with `cwdMode: "any"` or a root of
  `/` ([Blocked paths](#blocked-paths)).

#### Permission scopes

`permissions.scopes` is an object with the optional keys below. Unknown keys, wrong
types and the rules below broken are `invalid-manifest` with the JSON pointer in
`field`. A scope whose feature is not in `features` is `invalid-manifest`, and so is a
feature from the table that has no scope (`openExternal` excepted, its scope is
optional). A level 1 or 2 manifest may have only the `openExternal` scope.

```jsonc
"scopes": {
  "network": {
    "origins": ["https://api.github.com", "https://*.example.com"],  // req, 1–64 unique entries
    "methods": ["GET", "POST"],         // optional, default ["GET", "HEAD"]; 1–7 unique, from GET HEAD POST PUT PATCH DELETE OPTIONS
    "allowPrivateNet": false            // optional, default false
  },
  "exec": {
    "commands": ["git", "/usr/local/bin/ffmpeg"],   // req, 1–64 unique entries
    "allowShell": false,                // optional, default false
    "cwdMode": "temp"                   // optional, default "temp": "temp" | "approved-dirs" | "any"
  },
  "fs": {
    "read": ["~/Documents/Notes", "$USER_PICK"],     // req with fsRead, else absent; 1–32 unique entries
    "write": ["$USER_PICK"]             // req with fsWrite, else absent; 1–32 unique entries
  },
  "secrets": {
    "names": ["GITHUB_TOKEN"],          // req, 1–16 unique names
    "bindings": {                       // optional; default: every name is bound to every origin and command
      "GITHUB_TOKEN": { "origins": ["https://api.github.com"], "commands": [] }
    }
  },
  "openExternal": { "schemes": ["https", "mailto"] }   // optional; without the object the default is ["https"]; in the object schemes is req, 1–2 entries
}
```

- **Origin.** `"*"` (alone in the list) or `<scheme>://<host>[:<port>]` with scheme
  `https` or `http`, a lowercase ASCII host (IDNA A-labels) or an IP literal (IPv6 in
  brackets), no userinfo, path, query or fragment, at most 253 chars of host. A default
  port is not written (`https://a.com:443` is invalid). The written origin must equal
  its WHATWG URL origin serialization (so no trailing dot, upper case, non-canonical
  IPv6 or IPv4 forms), and each DNS label is `[a-z0-9-]` (no `_`). `*.` as the first host label
  matches every subdomain of the rest, not the rest itself; it cannot be followed by a
  public suffix of one label (`https://*.com` is invalid).
- **Command.** `"*"` (alone in the list), a program name (1–255 chars of
  `[A-Za-z0-9._+-]`, not `.` or `..`, resolved on the sanitized `PATH` at call time),
  or an absolute path of at most 4096 bytes without NUL.
- **fs entry.** `"$USER_PICK"` (at most once per list), an absolute path, or a path
  that starts with `~/` (the home directory of the daemon user). At most 4096 bytes, no
  NUL, no `..` segment. Path checks happen at approval and at each call, not at install.
  The syntax does not depend on the daemon platform: an absolute path is `/…` or a drive
  form `X:\…` / `X:/…` on every platform (and for absolute commands too); a path that
  does not exist on the daemon host fails at approval or call time.
- **Secret name.** The [§5.56 name rule](./secrets.md#names). A binding key must be
  in `names`. A binding `origins` entry must be in `network.origins`; a `commands` entry
  must be in `exec.commands` or be `"$SHELL"` (shell calls, see
  [`app.exec.run`](#appexecrun)). A name without a binding is bound to every granted
  origin and every granted command, never to `"$SHELL"`. In a binding, a missing
  `origins` or `commands` list is `[]`: the name is bound to nothing of that kind.
- **Schemes.** A unique subset of `"https"` and `"mailto"`. `file`, `javascript`,
  `data` and every other value are `invalid-manifest`.

#### Risk tiers

The daemon computes `App.risk` from the requested permissions and the host shows it.
`tier` is `"critical"` when any critical flag is present, else `"scoped"` when any
level 3 feature or a non-default `openExternal` scope is requested, else `"standard"`.
`flags` lists the critical flags, sorted:

| Flag | When |
| --- | --- |
| `network-any-origin` | `network.origins` is `["*"]` |
| `network-private` | `network.allowPrivateNet` is true |
| `exec-any-command` | `exec.commands` is `["*"]` |
| `exec-shell` | `exec.allowShell` is true |
| `exec-cwd-any` | `exec.cwdMode` is `"any"` |
| `fs-write-broad` | an `fs.write` entry (after `~` expands) is the home directory, an ancestor of it, or `/` (on Windows a drive root) |
| `fs-sensitive` | an `fs.read` or `fs.write` entry is a [sensitive path](#blocked-paths) or inside one |

`app.approve` computes the same flags from the **granted** scopes. When any is present,
`riskAcknowledged: true` is required, else `risk-not-acknowledged`.

#### Approving scopes

`app.approve` takes four M3 params:

- `grantedScopes` (object, required when a granted feature has a scope, else absent):
  the granted subset, in the manifest shape, with these rules. A granted feature without
  its scope, a scope for a feature that is not granted, or a value outside the request
  is `invalid-params` (`detail` names the key).
  - `network`: `origins` a non-empty subset of the requested origins; `methods` a
    non-empty subset of the requested methods; `allowPrivateNet` true only when
    requested.
  - `exec`: `commands` a non-empty subset; `allowShell` true only when requested;
    `cwdMode` the requested mode or a narrower one (`temp` < `approved-dirs` < `any`).
  - `fs`: `read` and `write` are lists of paths. Each is a requested literal entry as
    written in the manifest (intentd expands `~/` with the home directory of the daemon
    user, so a host never needs that directory), its expanded absolute form, or a folder
    the user chose in the host's native folder picker for a `$USER_PICK` entry of the
    same list (at most 8 picks per list).
    The daemon canonicalizes each path (`realpath`); a missing path, a non-directory,
    or a path that is or is inside a [blocked path](#blocked-paths) is
    `path-outside-root`. A list may be empty when its feature is not granted, or when
    the requested list contains `$USER_PICK` (the app then gets folders only from the
    runtime pickers through [session path grants](#session-path-grants)).
  - `secrets`: `names` a non-empty subset. `bindings` is optional: intentd computes
    it from the requested bindings, restricted to the granted names, origins and
    commands; `"$SHELL"` stays only when `allowShell: true` is granted. A given
    `bindings` must equal that result.
  - `openExternal`: `schemes` a non-empty subset of the requested (or default) schemes.
    With `openExternal` granted and no manifest scope, the host may send
    `{ "schemes": ["https"] }` or omit the scope (both mean the default).
- `executionPolicy` (object, only when `exec` is granted): `{ "exec": "auto" |
  "prompt-each-time" }`. Default `"prompt-each-time"` when the granted exec scope has
  `exec-any-command` or `exec-shell`, else `"auto"`.
- `riskAcknowledged` (boolean, default false): see [Risk tiers](#risk-tiers).
- **Preview before install.** `app.install { dryRun: true, previewGrant }` checks a
  proposed grant against the staged source before anything is installed. `previewGrant`
  is `{ level, features, grantedScopes?, executionPolicy? }` with the `app.approve`
  rules (no `bundleHash`, no `riskAcknowledged`). The result adds `risk` for the
  proposed grant, and `app.approval` shows it as `approved` with the canonical values. It
  is user-only (an agent gets `-32003 { code: "forbidden", detail: "user-only" }`) and,
  like every `dryRun`, stores nothing and keeps the upload.
- `dryRun` (boolean, default false): validate the whole call, then answer with the
  would-be `App` (`approval.status: "approved"`, with the canonical `grantedScopes`
  and the effective `executionPolicy`) and the `risk` of the **proposed grant**, and
  store, end and publish nothing. The `riskAcknowledged` check is skipped, so a host
  calls it while the user changes the selection and gets the critical flags it must
  show (`fs-write-broad` and `fs-sensitive` depend on the daemon host's home
  directory). It is user-only like every `app.approve`.

The stored `grantedScopes` holds canonical paths. A `$USER_PICK` entry is never stored;
the picked paths are.

#### Blocked paths

intentd refuses these paths for every `app.fs.*` call, every `cwd`, every granted fs
root and every session path grant, with `path-outside-root` and `reason: "blocked"`:
the daemon data directory (the app library included), its config and state
directories, its socket and named pipe paths, the owner token file and every auth
token or credential file of the daemon, and the desktop host's profile directory when
the host reports it in `app.session.open { hostBlockedPaths }` (at most 8 absolute
paths of the host's own state, such as its profile directory; they apply to that
session only and only when the daemon runs on the same machine). A root that contains a blocked path stays valid at
call time, but the blocked subtree is cut out of it (`list` omits it, other calls
refuse it). At approval a root that *is* or is *inside* a blocked path is refused.

**Sensitive paths** are `~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube`, `~/.azure`,
`~/.docker`, `~/.config/gcloud`, `~/.netrc`, `~/.git-credentials`, `~/.npmrc`,
`~/.pypirc`, on macOS `~/Library/Keychains`, and on Windows the Credential Manager and
DPAPI stores: `%APPDATA%\Microsoft\Credentials`, `%APPDATA%\Microsoft\Protect`,
`%APPDATA%\Microsoft\Vault`, `%LOCALAPPDATA%\Microsoft\Credentials` and
`%LOCALAPPDATA%\Microsoft\Vault`. A broader root does not reach them
(they are cut out like blocked paths, with `reason: "blocked"`). Only a root that is at or inside a sensitive
path reaches it, and such a root is flagged `fs-sensitive`; the host shows it in the
critical tier.

#### Path resolution

Every `path` and `cwd` param is an absolute path (at most 4096 bytes, no NUL). The
daemon resolves it with `realpath`; for a path that does not exist yet (`write`,
`mkdir`) it resolves the nearest existing ancestor and appends the rest, whose segments
must not be `.` or `..`. The resolved path must be inside a root of the needed access
(the granted `fs.read` or `fs.write` roots, or a session path grant), else
`path-outside-root` with `reason: "outside-root"`. A symlink inside a root whose target
is outside every root is therefore refused. File opens use no-follow flags on the
resolved path, so a symlink swapped in after the check is refused, not followed. Read
access needs a read root; write access needs a write root. A write root does not give
read access.

##### Windows paths

On Windows, `realpath` is the final path of an open handle, and the result `path`, the
stored roots and session grants use the drive-letter form (`C:\…`, or `\\server\share\…`),
not `\\?\`. Every comparison with a root, a blocked path or a sensitive path ignores letter
case. A segment that names an alternate data stream (it holds `:`), ends with a dot or a
space, or is a reserved device name (`CON`, `NUL`, `COM1`, …) is `invalid-params`. A
symlink is any reparse point that redirects a name (a symbolic link, a junction or a mount
point); other reparse points (cloud placeholders, deduplicated files) are ordinary files and
directories. Every open runs relative to its parent directory's handle with
`FILE_OPEN_REPARSE_POINT`, from the volume root down, so a link swapped in after the check is
refused, not followed.

#### `app.network.fetch`

| Params | Result |
| --- | --- |
| `url` (req), `method?` (default `"GET"`), `headers?`, `bodyText?` \| `bodyBase64?`, `secretHeaders?`, `timeoutMs?`, `maxResponseBytes?` | `{ status, statusText, headers, bodyBase64, truncated, finalUrl }` |

- `url`: an absolute `http` or `https` URL of at most 8192 chars with no userinfo. Its
  origin must match a granted origin (`"*"` matches all), else `scope-denied`.
  `method` must be in the granted methods, else `scope-denied`.
- `headers`: at most 64 entries, at most 32 KiB in total, names are HTTP tokens and
  values have no CR, LF or NUL. `Host`, `Content-Length`, `Connection`, `Keep-Alive`,
  `Transfer-Encoding`, `TE`, `Upgrade`, `Trailer` and any `Proxy-*` name are
  `invalid-params`. The daemon sends no cookies of its own and keeps no cookie jar or
  HTTP cache. A missing `User-Agent` is `IntentApp/<appId>`.
- `bodyText` (UTF-8) or `bodyBase64`, not both, at most 16 MiB decoded. A body with
  `GET` or `HEAD` is `invalid-params`.
- `secretHeaders`: `{ "<header name>": "<template>" }`, at most 16 entries. Each
  `{{NAME}}` in a template is replaced in intentd with the value of secret `NAME`. The
  name must be granted and bound to the request origin, else `secret-not-bound`; a
  granted name with no provided value is `secret-missing`. A header in both `headers`
  and `secretHeaders` is `invalid-params`.
- **Private networks.** Unless the grant has `allowPrivateNet: true`, the daemon
  resolves the host itself and refuses with `private-network-blocked` when **any**
  resolved address (or an IP literal host) is loopback (`127.0.0.0/8`, `::1`),
  unspecified (`0.0.0.0/8`, `::`), private (`10.0.0.0/8`, `172.16.0.0/12`,
  `192.168.0.0/16`, `fc00::/7`), shared (`100.64.0.0/10`), link-local
  (`169.254.0.0/16`, `fe80::/10`), deprecated site-local (`fec0::/10`), multicast,
  broadcast, or an IPv6 form that embeds a blocked IPv4 address: IPv4-mapped,
  IPv4-compatible, NAT64 `64:ff9b::/96` and 6to4 (`2002::/16`). The local-use NAT64
  prefix `64:ff9b:1::/48` is always blocked (RFC 8215 leaves its layout open). It then connects only to a checked address, so DNS
  rebinding cannot reach a blocked one. The daemon never uses a proxy for app fetches.
- **Redirects.** The daemon follows at most 5 redirects. It checks each hop like the
  first request (origin, method, private networks). A `303`, and a `301` or `302` for a
  `POST`, change the method to `GET` and drop the body. A hop to another origin drops
  `Authorization`, `Cookie` and every secret header, and computes the secret headers
  again only for secrets bound to the new origin. A hop out of scope is `scope-denied`;
  a sixth redirect is `network-error` with `detail: "too many redirects"`. `finalUrl` is
  the URL of the last response.
- **Response.** `headers` has lowercase names; repeated headers are joined with `", "`
  (`set-cookie` values with `"\n"`). intentd sets `Accept-Encoding: gzip, deflate` itself (an app value is replaced) and
  decodes those two; any other `Content-Encoding` is `network-error`.
  `maxResponseBytes` is 1–16777216 (default 16777216); a longer body is cut at the limit
  and `truncated` is true. TLS certificates are always verified.
- **Limits.** `timeoutMs` 1000–60000 (default 30000) covers the whole call, redirects
  included; expiry is `timeout`. At most 4 calls per app are in flight and at most 60
  start per rolling 60 s; over either is `rate-limited` with `retryAfterMs`. A DNS,
  connect or TLS failure is `network-error` with a `detail`. An HTTP error status is a
  normal result.

#### `app.exec.run`

| Params | Result |
| --- | --- |
| `command` (req), `args?`, `shell?` (default false), `cwd?`, `env?`, `secretEnv?`, `stdin?`, `timeoutMs?`, `maxOutputBytes?` | `{ exitCode, signal, stdout, stderr, timedOut, truncated, durationMs }` |

- **No shell by default.** With `shell: false`, `command` must equal a granted
  `commands` entry (or the grant is `["*"]`), else `scope-denied`. A program name is
  resolved on the sanitized `PATH`, an absolute path must name an executable regular
  file; else `command-not-found`. The daemon spawns the file directly with `args` (no
  shell, like `execFile`). `args`: at most 1024 strings, each at most 32 KiB, no NUL.
- **Shell.** `shell: true` needs a granted `allowShell: true`, else `scope-denied`.
  `command` is then a script for `/bin/sh -c` (Windows `cmd.exe /d /s /c`), `args`
  must be absent, and the `commands` list does not restrict it.
- **cwd.** `temp` (the default mode): `cwd` must be absent; the daemon creates a
  private temporary directory (mode `0700`; on Windows inside the daemon user's own
  temp directory, with its access rules) and deletes it after the call.
  `approved-dirs`: `cwd` absent means a temporary directory, else it must resolve inside
  a granted fs root or a session path grant (read or write), else `path-outside-root`.
  `any`: any existing directory that is not a [blocked path](#blocked-paths). A `cwd`
  with mode `temp` is `scope-denied`.
- **Environment.** The child does not inherit the daemon environment. It gets `PATH`,
  `HOME`, `USER`, `LOGNAME`, `SHELL`, `LANG`, `LC_*`, `TZ` and `TMPDIR` from the daemon
  (on Windows also `SystemRoot`, `ComSpec`, `PATHEXT`, `USERPROFILE`, `TEMP`, `TMP`),
  `TERM=dumb`, then `env`, then `secretEnv`. `env`: at most 128 entries, names
  `^[A-Za-z_][A-Za-z0-9_]{0,127}$`, values at most 32 KiB without NUL. These names are
  `invalid-params` in `env` and `secretEnv`, and are never set from the daemon:
  `LD_PRELOAD`, `LD_LIBRARY_PATH`, `LD_AUDIT`, every `DYLD_*`, `NODE_OPTIONS`,
  `ELECTRON_RUN_AS_NODE`, every `INTENTD_*` and every `INTENT_*`.
- **secretEnv.** `{ "<env name>": "<secret name>" }`, at most 16 entries. The secret
  must be granted and bound to `command` (the matching `commands` entry, or `"$SHELL"`
  for a shell call), else `secret-not-bound`; a missing value is `secret-missing`.
- **Output.** `stdin`: at most 1 MiB of UTF-8, written then closed (no `stdin` means
  an empty stdin). `stdout` and `stderr` are decoded as UTF-8 with replacement
  characters. `maxOutputBytes` is 1–1048576 (default 1048576) per stream; the daemon
  keeps reading past it but keeps no more bytes, and sets `truncated`. Before the
  result is sent, every provided secret value of the app is replaced by
  `[REDACTED:<NAME>]` in `stdout` and `stderr`.
- **Limits.** `timeoutMs` 1000–120000 (default 30000), counted from the spawn (after a
  prompt). On expiry the daemon sends `SIGTERM` to the process group, `SIGKILL` 2 s
  later (Windows: the call's Job Object is terminated at once, with no grace period), and
  answers with `timedOut: true`.
  At most 2 calls per app are in flight; a third is `rate-limited` with
  `retryAfterMs: 1000`. When the session ends (or the daemon stops) during a call, the
  daemon kills the process group the same way and answers `process-killed` if the
  connection is still open. `signal` is the name of the signal that ended the process
  (`"SIGTERM"`, or `"SIGKILL"` after the grace period; Windows `null`) or `null`;
  `exitCode` is `null` when a signal ended the process (Windows: when the daemon
  terminated the Job Object).
- **Windows.** The process group is a Job Object created for the call with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` and no breakaway. The child starts suspended and
  runs only after it is in the job, so every descendant is in the job too; a daemon that
  exits for any reason closes the job and Windows kills them. A program name also matches
  `<name>.exe`, `.cmd`, `.bat` or `.com` in each `PATH` directory, in that order. A `.cmd`
  or `.bat` program runs through `cmd.exe` with its `args` escaped; an argument that
  `cmd.exe` cannot receive unchanged is `invalid-params`.
- **Prompt each time.** With `executionPolicy.exec: "prompt-each-time"`, each call
  first waits for a user answer through [App permission prompts](#app-permission-prompts).
  A reject, a cancel or the 5-minute timeout is `user-denied` and nothing runs.

#### `app.fs.*`

| Method | Params | Result |
| --- | --- | --- |
| `app.fs.stat` | `path` (req) | `{ path, type, sizeBytes, modifiedAt, createdAt }` |
| `app.fs.list` | `path` (req), `cursor?`, `limit?` (1–1000, default 200), `includeHidden?` (default true) | `{ entries: [{ name, type, sizeBytes, modifiedAt }], nextCursor }` |
| `app.fs.read` | `path` (req), `offset?` (default 0), `length?` (1–16777216, default 16777216) | `{ contentBase64, sizeBytes, offset, bytesRead, eof }` |
| `app.fs.write` | `path` (req), `contentBase64` (req, ≤ 16 MiB decoded), `mode?` (`"overwrite"` default \| `"create"` \| `"append"`), `createParents?` (default false) | `{ sizeBytes }` |
| `app.fs.mkdir` | `path` (req), `recursive?` (default false) | `{ created: boolean }` |
| `app.fs.delete` | `path` (req), `recursive?` (default false) | `{ deleted: boolean }` |

- `path` is the resolved path in results. `type` is `"file"`, `"directory"`,
  `"symlink"` or `"other"`; `stat` follows symlinks (the target must be in a root),
  `list` reports a symlink entry as `"symlink"` and does not follow it. Times are ISO
  8601 UTC; `createdAt` is `null` when the file system has none. `list` sorts by name
  (UTF-8 bytes) and omits blocked and sensitive subtrees as above.
- A missing file or directory is `file-not-found`; a directory where a file is needed
  (or the reverse) is `invalid-params`. `write` with `mode: "create"` on an existing
  path is `file-exists`. `overwrite` writes a temporary file in the same directory and
  renames it. `mkdir` of an existing directory answers `{ created: false }`; `mkdir`
  of an existing file is `invalid-params`.
  `delete` of a missing path answers `{ deleted: false }`; a non-empty directory
  without `recursive` is `invalid-params`; a recursive delete never follows symlinks.
  `delete` is the one exception to realpath resolution: intentd resolves the parent
  directory and removes the last entry itself, so deleting a symlink removes the link
  and never touches its target.
  Deleting a granted root itself is `path-outside-root`.
- At most 8 `app.fs.*` calls per app are in flight; more is `rate-limited` with
  `retryAfterMs: 100`.

#### Session path grants

`app.session.grantPath { sessionId, path, access }` (user-only) → `{ path }`. The host
calls it after the user chose a folder or files in the native picker of
`intent.fs.pickDirectory` / `intent.fs.pickFiles`. `access` is `"read"` or `"write"`;
it needs the `fsRead` or `fsWrite` feature granted and a `$USER_PICK` entry in the
manifest's `fs.read` or `fs.write` list, else `scope-denied`. `path` is canonicalized
and checked against [blocked paths](#blocked-paths) like an approval root. A file path
grants that one file. The grant lasts until the session ends, is not stored, and is
returned resolved. An unknown or ended session is `session-invalid`. At most 64 grants
per session; a 65th is `invalid-params`.

A session grant gets the same critical flags as an approval root: `fs-sensitive` when
the resolved path is or is inside a [sensitive path](#blocked-paths), and
`fs-write-broad` for a write grant of the home directory, an ancestor of it, or `/`.
With either flag, `riskAcknowledged: true` is required, else `risk-not-acknowledged`
with `flags` and nothing is granted. The host asks for it in host-owned UI after the
picker (a critical confirmation naming the folder), never in the app window.

#### Secrets

intentd keeps app secret values in the **OS credential store of the daemon host**
([Secret storage](#secret-storage)), so they survive a daemon restart. A value is never
in SQLite, settings, the app library directory, logs, tracing, Sentry, events, audit rows
or any result. An app never reads a value. intentd injects a value only into a bound
`secretHeaders` or `secretEnv`. This differs from agent secrets
([§5.56](./secrets.md#storage-and-lifetime)), which stay memory-only.

| Method | Caller | Params | Result |
| --- | --- | --- | --- |
| `app.secrets.list` | app | none | `{ secrets: [{ name, provided, persisted, origins, commands }] }` (granted names; the effective bindings) |
| `app.secrets.request` | app | `name` (req), `reason?` (≤ 280 chars) | `{ provided: boolean, requestId: string \| null }` |
| `app.secrets.provide` | user-only | `appId` (req), `name` (req), `value` (req, 1–8192 UTF-8 bytes, no NUL), `requestId?` | `{ provided: true, persisted: boolean }` |
| `app.secrets.forget` | administrator | `appId` (req), `name?` (all names when absent) | `{ forgotten: number }` |
| `app.secrets.dismiss` | administrator | `appId` (req), `requestId` (req) | `{ dismissed: boolean }` |

- `request` for a name that is not granted is `secret-not-bound`. When the value is
  provided it answers `{ provided: true, requestId: null }`. Otherwise it creates (or
  reuses, per name) a pending request and publishes `app:secret-requested`; the host
  shows a masked input in host-owned UI, never in the app window. At most 4 pending
  requests per app; a 5th is `rate-limited` with `retryAfterMs: 1000`.
- `provide` needs a granted name, else `secret-not-bound`, and an approved app, else
  `not-approved`. It resolves the pending request for the name, replaces any earlier
  value and publishes `app:secrets-changed` when the `provided`, `persisted` or
  `requestId` of the name changed (a re-provide that only moves a value between the
  store and memory publishes it too). `forget` publishes it when it dropped a value.
- intentd deletes the stored value (from memory and from the credential store) on
  `forget`, `app.revoke`, `app.uninstall`, an approval reset (a new bundle hash), and a
  new approval that removes the name. A daemon restart keeps a persisted value; a value
  that is not persisted is lost. Pending requests end with the session or with
  `app.secrets.dismiss`.
- `dismiss` ends a pending request when the user closes the masked input without a
  value. An unknown or ended `requestId` answers `{ dismissed: false }`. A later
  `request` for the name creates a new request.
- `App.secrets[].requestId` is the pending request of the name or `null`, so a host
  that reconnects can show the open inputs again. A new or ended request publishes
  `app:secrets-changed`.

#### Secret storage

| Host OS | Store | Item identity |
| --- | --- | --- |
| macOS | Login Keychain, generic password | service `dev.intentapp.intentd.app-secrets`, account `<appId>/<name>` |
| Windows | Credential Manager, generic credential (DPAPI, user scope) | target `intentd:app-secrets:<appId>/<name>` |
| Linux, Intent OS | Secret Service (D-Bus `org.freedesktop.secrets`, the default collection) | attributes `{ service: "dev.intentapp.intentd.app-secrets", appId, name }`, label `Intent app <appId>: <name>` |

- **No UI from the daemon.** intentd never lets the store show a prompt (macOS: no
  authentication UI). On Linux it does not unlock a locked collection, create a
  collection or answer a prompt, and it does not start a Secret Service through D-Bus
  activation: with no owner of `org.freedesktop.secrets` or no default collection, the
  store is unavailable. A store that is missing, locked or refuses the call is
  *unavailable* for that call.
- **Fallback.** When the store is unavailable at `provide`, intentd keeps the value in
  memory only (like §5.56) and answers `persisted: false`; the host tells the user that
  the value lasts until the daemon restarts. A headless remote daemon often has no
  store. `persisted` in `app.secrets.list` and `App.secrets` says where each value is.
- **Reads.** intentd reads a persisted value when it injects it and may cache it in
  memory for the daemon's life. A value it cannot read (store unavailable, item deleted
  outside Intent, or access denied, for example after the daemon binary changed its
  code signature) is `secret-missing`, and `provided` turns false; the app asks again.
- **Index.** intentd keeps a non-secret index of `(appId, name)` pairs in its database
  so it can answer `provided` without a store read and delete every item on uninstall.
  At start it deletes store items of its service whose app is uninstalled, not approved
  for the installed hash, or does not grant the name (for example after a crash during
  an uninstall).
- **Deletes that cannot finish.** Every delete (forget, revoke, uninstall, approval
  reset, a grant that drops the name) first drops the memory copy and writes a durable
  *pending delete* marker for the item in the index, then deletes the store item. When
  the store is unavailable, the marker stays: the name is `provided: false`, every use
  is `secret-missing`, and intentd never reads or injects that store item again. intentd
  retries the delete at start and before each later store call, and removes the marker
  only after the store confirms. A later `provide` for the name writes a new item and
  clears the marker only after the old item is gone. The result of the call does not
  wait for the store: `forget` counts a name with a marker as forgotten.
- Store items are written with the daemon user's default access rules and are not
  synchronized (macOS: not iCloud Keychain, `kSecAttrSynchronizable` false; Windows:
  `CRED_PERSIST_LOCAL_MACHINE`, never a roaming profile).
- **Size.** A Windows credential holds at most 2560 bytes. A longer value is
  unavailable for that `provide`: intentd keeps it in memory only and answers
  `persisted: false`, as in the fallback above.

#### App permission prompts

The [§8](../08-permission-flow.md) prompt shape, on its own methods for app sessions:

| Method | Caller | Params | Result |
| --- | --- | --- | --- |
| `app.pendingPermissions` | administrator | `appId?` | `{ requests: AppPermissionRequest[] }` |
| `app.respondPermission` | user-only | `requestId` (req), `outcome` (req) | `{ resolved: boolean }` |

```jsonc
// AppPermissionRequest — the §8 normalized request plus appId
{ "requestId": "aperm_1718600000000_1", "appId": "repo-tools", "sessionId": "as_7d1e…",
  "title": "Run command", "description": "git status --short (cwd /Users/me/src/app)",
  "options": [
    { "id": "allow_once", "label": "Allow", "description": null, "destructive": false, "kind": "allow_once" },
    { "id": "reject_once", "label": "Deny", "description": null, "destructive": true, "kind": "reject_once" }
  ],
  "agentName": null, "riskLevel": "high", "timestamp": 1718600000000 }
```

`description` shows the command, the args, the `cwd` and the secret names (never
values), at most 2048 chars. `outcome` is the §8 shape. `allow_once` runs the call;
`reject_once`, `{ "outcome": "cancelled" }`, an unanswered prompt after 5 minutes and
a session end answer the app with `user-denied`. Each request publishes
`app:permission-request` and its end publishes `app:permission-resolved`. A late or
repeated answer is `{ resolved: false }`. At most 2 prompts per app are open (the
in-flight cap of `app.exec.run`).

#### Audit log

intentd appends an audit row for each M3 app method call and each M2
`app.workspaces.*` call (allowed or refused), each prompt answer, each path grant, each
secret `provide` / `forget` (name only), and each `app.approve`, `app.revoke` and
approval reset. Rows are kept for 30 days and at most 10000 per app (oldest first out),
and `app.uninstall` deletes them.

| Method | Params | Result |
| --- | --- | --- |
| `app.audit.list` | `appId` (req), `cursor?`, `limit?` (1–500, default 100) | `{ entries: AppAuditEntry[], nextCursor }` |

```jsonc
// AppAuditEntry — newest first
{ "id": "aud_01J…", "appId": "repo-tools", "at": "2026-11-28T12:00:00.000Z",
  "sessionId": "as_7d1e…",              // | null for library actions
  "action": "app.exec.run",             // the method, or "approve" | "revoke" | "approval-reset" | "grant-path" | "secret-provide" | "secret-forget" | "prompt-answer"
  "outcome": "ok",                      // "ok" | "denied" | "error"
  "code": null,                         // the error data.code | null
  "summary": "git status --short",      // ≤ 1024 chars; URL without query, command and args, path; secret values redacted
  "durationMs": 41 }                    // | null
```

An administrator connection may call it; agents may too. It publishes nothing.

### Errors

All `app.*` refusals that a user can act on are `-32602` with `data.code`; transient or
service failures are `-32603`. `data.detail` (a string) may add context; never parse it.

| Code | `error.data` | When |
| --- | --- | --- |
| -32003 Forbidden | none | Connection-level allowlist refusal: an app connection called a method outside its level list; a guest or host member called any `app.*` method |
| -32003 Forbidden | `{ code: "forbidden", detail }` | User-only method from an agent (`detail: "user-only"`); app-principal method from another principal (`"app principal required"`); feature not approved (`"feature <name> not approved"`) |
| -32602 | `{ code: "app-not-found" }` | Unknown `appId` (every method with `appId` except `app.uninstall`) |
| -32602 | `{ code: "app-exists" }` | `app.install` of an installed `id` without `replace: true` (also on `dryRun`) |
| -32602 | `{ code: "path-not-found", detail }` | `app.install` path missing, not a directory, without `intent-app.json`, or outside the workspace root |
| -32602 | `{ code: "upload-invalid", detail }` | `app.install` with an `uploadId` that is unknown, expired, used, not an `app-package` upload, incomplete, busy, or whose bytes do not match the declared SHA-256 |
| -32602 | `{ code: "invalid-package", detail, entry }` | The package is not a usable ZIP archive or breaks a [package rule](#app-packages); `entry` is the raw entry name or `null` |
| -32602 | `{ code: "invalid-manifest", detail, field }` | Manifest is not JSON, too large, or breaks a field rule; `field` is a JSON pointer such as `/permissions/features/0` |
| -32602 | `{ code: "invalid-bundle", detail, path }` | Symlink or special file, too many files, a file or the total too large, a bad path (also inside a package); `path` is the bundle path or `null` |
| -32602 | `{ code: "level-unavailable" }` | Level 3 in `app.install` or `app.approve` without `intentAppsPrivileged: 1` |
| -32602 | `{ code: "hash-mismatch", bundleHash }` | `app.approve` / `app.readBundle` with a hash other than the installed one; `bundleHash` is the installed hash |
| -32602 | `{ code: "not-approved" }` | `app.session.open` for an app that is not approved for its installed hash |
| -32602 | `{ code: "file-not-found" }` | `app.readBundle` path that names no file of the bundle |
| -32602 | `{ code: "session-invalid" }` | `app.session.attach` with an unknown or ended token (connection then closed) |
| -32602 | `{ code: "attach-not-first" }` | `app.session.attach` after another request on the connection (connection then closed) |
| -32602 | `{ code: "invalid-key" }` / `{ code: "value-too-large" }` | Storage key or value rule broken |
| -32602 | `{ code: "quota-exceeded", limitBytes, usedBytes }` | `app.storage.set` over the per-app quota |
| -32602 | `{ code: "provider-unknown" }` / `{ code: "model-unknown" }` | `app.complete` with a provider or model not in `app.models.list` |
| -32602 | `{ code: "not-found" }` | `app.workspaces.get` for an unknown, deleted, virtual Chief or internal workspace id |
| -32602 | `{ code: "invalid-params", detail }` | Any other param rule (types, ranges, `level` mismatch, `features` not a subset, bad cursor) |
| -32602 | `{ code: "scope-denied", detail }` | M3: an origin, method, command, shell, `cwd` mode or picker access outside the granted scope |
| -32602 | `{ code: "private-network-blocked", address }` | M3: `app.network.fetch` reached a loopback, private, link-local or other blocked address without `allowPrivateNet` |
| -32602 | `{ code: "path-outside-root", reason, path }` | M3: a path outside every granted root (`reason: "outside-root"`) or a blocked path (`"blocked"`); also an approval root that is missing, not a directory or blocked |
| -32602 | `{ code: "secret-not-bound", name }` | M3: a secret name that is not granted, or not bound to the origin or command |
| -32602 | `{ code: "secret-missing", name }` | M3: a granted secret with no provided value |
| -32602 | `{ code: "command-not-found", command }` | M3: `app.exec.run` program not found on the sanitized `PATH`, or not an executable file |
| -32602 | `{ code: "file-exists" }` | M3: `app.fs.write` with `mode: "create"` on an existing path |
| -32602 | `{ code: "risk-not-acknowledged", flags }` | M3: `app.approve` of critical scopes without `riskAcknowledged: true` |
| -32602 | `{ code: "user-denied" }` | M3: the user rejected an `app.exec.run` prompt, or it timed out or was cancelled |
| -32603 | `{ code: "rate-limited", retryAfterMs }` | `app.notify` over 10 per 60 s; a third concurrent `app.complete`; `app.workspaces.*` in-flight (4) and rate (60 per 60 s) caps; M3 in-flight and rate caps |
| -32603 | `{ code: "timeout" }` | `app.complete` exceeded `timeoutMs`; `app.network.fetch` exceeded `timeoutMs` |
| -32603 | `{ code: "network-error", detail }` | M3: DNS, connect, TLS or redirect-limit failure of `app.network.fetch` |
| -32603 | `{ code: "process-killed" }` | M3: the daemon killed an `app.exec.run` process because the session ended or the daemon stopped |

### Events

All of them are **daemon-global** (no `workspaceId`), persisted like other lifecycle
rows (except as noted below), and delivered to administrator connections only. They are not on the
collaborator or host member event allowlists, and app connections receive no events.
They are unrelated to the existing `app:ui-*` / `app:workspace-open` UI events.

| Type | `data` | Published by |
| --- | --- | --- |
| `app:installed` | `{ appId, version, bundleHash, replaced: boolean }` | `app.install` (not `dryRun`) |
| `app:removed` | `{ appId }` | `app.uninstall` that removed an app |
| `app:approval-changed` | `{ appId, bundleHash, status, level, features }` — the new `App.approval` values plus the installed hash | `app.approve` (when something changed), `app.revoke` (when it revoked), `app.install` with `approvalReset` |
| `app:secret-requested` | `{ appId, requestId, name, reason }` (M3; `reason` string \| null) | `app.secrets.request` that created a pending request |
| `app:secrets-changed` | `{ appId, names }` (M3; the names whose `provided`, `persisted` or `requestId` changed) | `app.secrets.provide`, `app.secrets.forget` that dropped a value, and the drops listed in [Secrets](#secrets) |
| `app:permission-request` | `AppPermissionRequest` (M3) | `app.exec.run` under `prompt-each-time` |
| `app:permission-resolved` | `{ appId, requestId, outcome }` (M3; `outcome` `"allowed"` \| `"denied"`) | Each end of an app permission prompt |

Clients re-read `app.list` / `app.get` on the library events. `App.open` changes
publish nothing; the host knows its own windows. The M3 prompt and secret events are
not persisted as history rows. After a reconnect the host reads open prompts with
`app.pendingPermissions` and the provided state of secrets from `App.secrets`.

### The app bridge (window.intent)

The app host injects `window.intent` into each app window with a preload script
(`contextBridge`, context isolation on, Node integration off, sandbox on). Each call
goes over IPC to the host main process, which forwards it on the app's attached
connection or handles it locally. The host maps only the names below; any other name
is `not-supported`. The SDK (`intent-hq/intent-apps`) wraps this object and its mock
bridge implements the same names, results and error codes.

```ts
interface IntentBridge {
  readonly bridgeVersion: 1;
  app: { info(): Promise<AppInfo> };
  storage: {
    get(key: string): Promise<unknown | undefined>;        // undefined when not found
    set(key: string, value: unknown): Promise<void>;
    delete(key: string): Promise<boolean>;
    list(opts?: { prefix?: string; cursor?: string; limit?: number }): Promise<{ keys: string[]; nextCursor: string | null }>;
  };
  notifications: { show(n: { title: string; body?: string; tag?: string }): Promise<{ notificationId: string }> };
  models: {
    list(): Promise<{ defaultProvider: string | null; providers: AppModelProvider[] }>;
    complete(req: { prompt: string; system?: string; provider?: string; model?: string; reasoningEffort?: string; timeoutMs?: number }):
      Promise<{ text: string; provider: string; model: string }>;
  };
  // M2 (intentAppsWorkspaceRead: 1)
  workspaces: {
    list(opts?: { includeArchived?: boolean; includeRetired?: boolean; cursor?: string; limit?: number }):
      Promise<{ workspaces: AppWorkspace[]; nextCursor: string | null }>;
    get(workspaceId: string): Promise<AppWorkspace>;
  };
  window: { setAlwaysOnTop(on: boolean): Promise<void>; close(): Promise<void> };
  shortcuts: { register(accelerator: string): Promise<void>; unregister(accelerator: string): Promise<boolean>; unregisterAll(): Promise<void> };
  // M3 (intentAppsPrivileged: 1)
  network: { fetch(req: NetworkFetchRequest): Promise<NetworkFetchResult> };
  exec: { run(req: ExecRunRequest): Promise<ExecRunResult> };
  fs: {
    stat(path: string): Promise<FsStat>;
    list(path: string, opts?: { cursor?: string; limit?: number; includeHidden?: boolean }): Promise<{ entries: FsEntry[]; nextCursor: string | null }>;
    read(path: string, opts?: { offset?: number; length?: number }): Promise<FsReadResult>;
    write(path: string, contentBase64: string, opts?: { mode?: "overwrite" | "create" | "append"; createParents?: boolean }): Promise<{ sizeBytes: number }>;
    mkdir(path: string, opts?: { recursive?: boolean }): Promise<{ created: boolean }>;
    delete(path: string, opts?: { recursive?: boolean }): Promise<{ deleted: boolean }>;
    pickDirectory(opts?: { access?: "read" | "write"; title?: string }): Promise<{ path: string } | null>;   // null when the user cancels
    pickFiles(opts?: { multiple?: boolean; title?: string }): Promise<{ paths: string[] } | null>;
  };
  clipboard: { writeText(text: string): Promise<void>; readText(): Promise<string> };
  secrets: { list(): Promise<{ secrets: AppSecretInfo[] }>; request(name: string, opts?: { reason?: string }): Promise<{ provided: boolean; requestId: string | null }> };
  os: { openExternal(url: string): Promise<void> };
  tray: { set(spec: TraySpec | null): Promise<void> };
  on(type: "shortcut" | "session-ended" | "tray-action" | "secrets-changed", listener: (data: any) => void): () => void;   // returns an unsubscribe function
}

interface TraySpec {
  icon?: string;            // bundle path of a PNG; icon or title required
  title?: string;           // 1–32 chars (macOS menu bar text; ignored where unsupported)
  tooltip?: string;         // ≤ 128 chars
  menu?: Array<{ id: string; label: string; type?: "normal" | "checkbox" | "separator"; enabled?: boolean; checked?: boolean }>;   // ≤ 32 items; id 1–64 chars, unique
}

interface AppWorkspace {
  id: string;
  title: string;
  hasTitle: boolean;
  status: "Active" | "Inactive" | "Archived" | "Retired";
  archived: boolean;
  statusMessage: string | null;
  branch: string;
  repositoryName: string | null;
  worktreePath: string | null;
  createdAt: string;
  updatedAt: string;
  lastActivity: string | null;
  tags: string[];
}

interface AppInfo {
  appId: string; name: string; version: string; bundleHash: string;
  level: 1 | 2 | 3; features: string[];
  grantedScopes: object | null;               // M3: as AppSession.grantedScopes (session path grants not included)
  executionPolicy: { exec: "auto" | "prompt-each-time" } | null;   // M3
  platform: "mac" | "windows" | "linux" | "intent-os";
  bridgeVersion: 1;
}
```

| Daemon method | Bridge call | Level / feature | Notes |
| --- | --- | --- | --- |
| `app.storage.get` | `intent.storage.get(key)` | 1 | Resolves `value`, or `undefined` when `found` is false |
| `app.storage.set` | `intent.storage.set(key, value)` | 1 | Resolves `undefined` |
| `app.storage.delete` | `intent.storage.delete(key)` | 1 | Resolves `deleted` |
| `app.storage.list` | `intent.storage.list(opts)` | 1 | Resolves the result unchanged |
| `app.notify` | `intent.notifications.show(n)` | 2 `notifications` | Host shows the OS notification after the daemon answers |
| `app.models.list` | `intent.models.list()` | 2 `models` | Resolves the result unchanged |
| `app.complete` | `intent.models.complete(req)` | 2 `models` | `{ available: false, reason }` rejects with `unavailable` (`message` = `reason`) |
| `app.workspaces.list` | `intent.workspaces.list(opts)` | 2 `workspaceRead` | Resolves `{ workspaces, nextCursor }` unchanged |
| `app.workspaces.get` | `intent.workspaces.get(workspaceId)` | 2 `workspaceRead` | Resolves `result.workspace` (`AppWorkspace`) |
| host-local | `intent.app.info()` | 1 | From the `AppSession`; no daemon call |
| host-local | `intent.window.setAlwaysOnTop(on)` | 2 `alwaysOnTop` | |
| host-local | `intent.window.close()` | 1 | Closes the window; the host closes the session |
| host-local | `intent.shortcuts.register(acc)` | 2 `globalShortcuts` | Electron accelerator syntax. Registering an accelerator the app already holds resolves (no-op). An 11th distinct accelerator: `invalid-params`. Taken by the OS or another app: `shortcut-unavailable` |
| host-local | `intent.shortcuts.unregister(acc)` / `unregisterAll()` | 2 `globalShortcuts` | All are released when the window closes |
| host-local | `intent.on("shortcut", fn)` | 2 `globalShortcuts` | `data = { accelerator }` |
| host-local | `intent.on("session-ended", fn)` | 1 | `data = { reason: "closed" \| "revoked" \| "uninstalled" \| "updated" \| "disconnected" }`; the window closes after the listeners run. `"disconnected"` only when a reopen failed (below) |
| `app.network.fetch` | `intent.network.fetch(req)` | 3 `network` | Resolves the result unchanged |
| `app.exec.run` | `intent.exec.run(req)` | 3 `exec` | Resolves the result unchanged; a non-zero `exitCode` or `timedOut` is not a rejection |
| `app.fs.stat` / `list` / `read` | `intent.fs.stat` / `list` / `read` | 3 `fsRead` | Resolves the result unchanged |
| `app.fs.write` / `mkdir` / `delete` | `intent.fs.write` / `mkdir` / `delete` | 3 `fsWrite` | Resolves the result unchanged |
| `app.session.grantPath` | `intent.fs.pickDirectory(opts)` | 3 `fsRead` (`access: "read"`, default) or `fsWrite` (`"write"`) | Host shows the native folder picker, then grants the folder on its administrator connection; resolves `null` on cancel. The manifest list needs `$USER_PICK`, else `scope-denied` without a picker |
| `app.session.grantPath` | `intent.fs.pickFiles(opts)` | 3 `fsRead` | Native file picker; read grant per file; more than 64 picked files is `invalid-params` and grants nothing |
| `app.secrets.list` / `request` | `intent.secrets.list()` / `request(name, opts)` | 3 `secrets` | Host shows the masked input for a new request in host-owned UI |
| host-local | `intent.on("secrets-changed", fn)` | 3 `secrets` | `data = { names }`, from `app:secrets-changed` of this app |
| host-local | `intent.clipboard.writeText(text)` | 2 `clipboardWrite` | `text` at most 1 MiB, else `invalid-params` |
| host-local | `intent.clipboard.readText()` | 3 `clipboardRead` | Only while the app window has focus, else `forbidden` (`message` says why) |
| host-local | `intent.os.openExternal(url)` | 2 `openExternal` | Scheme in the granted `schemes` (default `https`), else `scope-denied`. An `https` URL follows the https URL rule; a `mailto:` URL is at most 2048 printable ASCII chars. At most 10 per 60 s (`rate-limited`) |
| host-local | `intent.tray.set(spec)` | 2 `tray` | `null` removes it. A bad spec is `invalid-params`. The tray item goes away when the window closes |
| host-local | `intent.on("tray-action", fn)` | 2 `tray` | `data = { itemId }`; `itemId` is `null` for a click on the tray icon itself |

`principal.me` has no bridge call; `intent.app.info()` covers it.

**Reconnect.** When the host's administrator connection drops, the daemon ends the
host's sessions. After it reconnects, the host calls `app.session.open` again for each
open window and attaches a new app connection; when the new `AppSession` has the same
`bundleHash`, `level`, `features`, `grantedScopes` and `executionPolicy`, the window stays open and only calls made during
the gap reject with `disconnected`. Otherwise (or when open fails) the host emits
`session-ended` and closes the window. The reasons map from the cause of the end:
`closed` (the user or `intent.window.close()`), `revoked` (`app.revoke`), `uninstalled`
(`app.uninstall`), `updated` (a replace install or a changed feature grant),
`disconnected` (reopen failed).

**Remote libraries.** The native pickers choose paths on the host computer. When the
app library is on a daemon of another machine, `intent.fs.pickDirectory` and
`intent.fs.pickFiles` reject with `not-supported`, and the approval dialog offers no
**Choose folder…** (a `$USER_PICK` list is then granted empty, or the user declines the
feature). Literal `~/` entries still work, because intentd expands them.

**Links.** A link that leaves the app (`window.open`, a `target` link, a navigation or
redirect away from `intent-app://<appId>/`) is handled like `intent.os.openExternal`:
it needs the `openExternal` feature, a granted scheme and a free slot of the same rate
limit, else the host drops it without a message. With `intentAppsPrivileged: 1` this
holds at every level, because a link can carry app data out of the sandbox. On a daemon
without it (no app can list `openExternal`), the host opens only `https` links in the
browser, as before M3. The app never navigates its own window away.

**Host-local feature checks.** The host checks host-local calls against the session's
`level`, `features` and `grantedScopes` and rejects a miss with `forbidden` (a scope
miss with `scope-denied`). Daemon calls are checked by
the daemon; the host does not pre-filter them.

**IPC.** Renderer to main: `ipcRenderer.invoke("intent-app:invoke", { call, args })`,
where `call` is the bridge name without `intent.` (for example `"storage.get"`) and
`args` is the argument array. Main answers `{ ok: true, result }` or
`{ ok: false, error: { code, message, data? } }`. Main to renderer:
`"intent-app:event"` with `{ type, data }`. The host accepts these messages only from
the app window's own `webContents` and frame `intent-app://<appId>/`.

**`on()` is synchronous.** It returns the unsubscribe function. An unknown event type
throws `not-supported` synchronously; `on("shortcut", …)` without the `globalShortcuts`
feature, `on("tray-action", …)` without `tray` and `on("secrets-changed", …)` without
`secrets` throw `forbidden` synchronously.

**Rejection shape.** The raw `window.intent` rejects with a plain object
`{ code, message, data? }` (`data` omitted when empty), not an `Error` instance,
because only plain objects survive `contextBridge` intact. The SDK turns it into an
`IntentError`.

**Errors seen by the app.** Calls reject with `IntentError { code, message, data? }`:

| `code` | From |
| --- | --- |
| `forbidden` | Any `-32003`, or a host-local feature miss |
| the daemon `data.code` | Any `-32602` / `-32603` with a `data.code` above (`invalid-key`, `value-too-large`, `quota-exceeded`, `rate-limited`, `provider-unknown`, `model-unknown`, `not-found`, `timeout`, `invalid-params`, …); `data` is the daemon `error.data` without `code` |
| `unavailable` | `app.complete` answered `{ available: false, reason }` |
| `scope-denied`, `private-network-blocked`, `path-outside-root`, `secret-not-bound`, `secret-missing`, `user-denied`, `process-killed`, `network-error`, … | M3 daemon `data.code` values, mapped like the others |
| `shortcut-unavailable` | Host could not register the accelerator |
| `not-supported` | Unknown bridge call, or the daemon lacks `intentApps: 1` |
| `disconnected` | The app connection closed or the session ended before the answer |
| `internal` | Anything else |

### Install approval dialog (host contract)

Not wire surface; recorded so the desktop, Intent OS and the SDK mock agree.

- **When.** A user-started install calls `app.install { dryRun: true }` and opens the
  dialog at once with the would-be `App`. On **Approve & Install** the host calls
  `app.install` (not `dryRun`) and then `app.approve` with the returned `bundleHash`.
  When that hash differs from the dry-run hash (the source changed), the host does not
  approve: it shows the dialog again for the new bundle. An agent install (an agent calls `app.install` from its workspace,
  seen as `app:installed` with a `pending` app) never steals focus: the App Library shows
  a pending badge and a **Review & Approve** action that opens the dialog.
- **Header.** Icon, name, version, the source (workspace and path, or "Package"), the
  `bundleHash` (short form, copyable) and an **Unverified publisher** badge (always in
  M1–M3, as `publisher.verified` is false).
- **Three tiers**, from `App.risk` and the requested permissions:
  1. *Standard*: one toggle per level 2 feature.
  2. *Scoped external* (amber): one checkbox per network origin (and the methods),
     the read and write folder lists with **Choose folder…** for each `$USER_PICK`
     (the native picker; the result goes into `grantedScopes.fs`), clipboard read, and
     the secret names with their bindings.
  3. *Critical* (red): the exec commands, shell and `cwd` mode, and every critical
     flag. **Ask before each command** (`executionPolicy.exec`) defaults on when the
     exec grant has `exec-any-command` or `exec-shell`.
- **Friction.** The host gets the flags of the current selection from
  `app.install { dryRun: true, previewGrant }` before the install, and from
  `app.approve { dryRun: true }` for an installed app (Review & Approve). While the current selection has a critical flag, **Approve & Install**
  stays disabled until the user ticks a risk acknowledgement checkbox; the host then
  sends `riskAcknowledged: true`. A declined feature or scope is left out of
  `features` / `grantedScopes`.
- **Window chrome.** An open level 3 window shows host-owned UI outside the app's web
  contents (the app cannot draw over it or remove it): a permission pill with the
  granted classes (`NET`, `CLI`, `FS`) and **Revoke & Close**, which asks the user to
  confirm in a host-owned sheet (hiding the app view at once) and then calls
  `app.revoke` and closes the window. When `app.revoke` fails, the window still closes
  and the host shows the failure in the App Library, so the user can revoke again. The
  manifest `window` size is the app area; the host adds the chrome to the window
  size. App permission prompts and secret inputs also show in host-owned UI, attached
  to the app window.
- **Audit log.** The App Library shows `app.audit.list` for each app.

### Window identity and open entry (host contract)

Not wire surface; recorded here so the desktop and Intent OS sides agree.

- Window title `Intent App: <name>`. Wayland `app_id` / X11 `WM_CLASS`
  `intent-app-<appId>` where the platform allows it. One window per app; a second open
  focuses the open window.
- Open entry: `intent --open-app <appId>` and `intent://app/<appId>`, handled by the
  first instance. Launchers send the one-token form `--open-app=<appId>`: Chromium can
  insert its own switches between separate arguments of a forwarded command line.
- Launcher entry: `intent --open-app-launcher` opens the desktop's Apps launcher in the
  most recently focused window, handled by the first instance. Older builds ignore the
  argument and only bring a window forward.
- On Intent OS the host writes `$XDG_STATE_HOME/intent/apps.json` atomically (write a
  temp file, then rename) after each library change:
  `{ "version": 1, "launcher": true, "apps": [{ "id", "name", "icon": "<absolute PNG path>" | null, "windowTitle": "Intent App: <name>" }] }`,
  listing approved apps sorted like `app.list`. The top bar reads only this file.
  `launcher: true` says the host takes the launcher entry, so the top bar shows one Apps
  button; without it (an older host, or Intent apps off) the top bar keeps one button per
  app.

### Storage (intentd)

Informative. Package uploads are staged like attachment uploads; the unpack scratch
directory is a private temporary directory of the daemon. Installed files live under `<data dir>/apps/<appId>/<hash hex>/`; the
previous hash directory is deleted after a successful replace. App records, approvals
and `app.storage` rows are in intent-store tables keyed by `appId`. Session tokens are
memory-only. M3 adds the granted scopes and execution policy to the approval row and an
audit table keyed by `appId`, and an index of provided secret names. Secret values are in
the OS credential store ([Secret storage](#secret-storage)), or in memory when it is
unavailable. Session path grants and pending prompts are memory-only.

### Capability probe

`intentApps: 1` in `client.hello` is the probe; `intentAppsWorkspaceRead: 1` is the M2
`workspaceRead` probe; `intentAppsPrivileged: 1` is the M3 probe. A daemon without this
section answers `-32601` to `app.*` methods on an administrator connection.

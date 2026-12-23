> Part of the [Intent JSON-RPC protocol docs](./README.md) — cloud accounts and desktop sign-in.

# Cloud accounts and desktop sign-in (prepared)

**Status:** prepared. Cloud tenants are not live. The account API
(intentd's `intent-accounts` crate, binary `intentd-accounts`) and the router
and server sides of cloud tenants are built but not deployed, and they are not
part of the desktop daemon. The desktop sign-in that
uses the account API is a Labs switch, off by default, and is not a
user-facing option yet.
Nothing here changes the daemon JSON-RPC surface or the self-hosted, paired and
desktop connections in [§2](./02-authentication.md).

This file is the HTTP contract between Intent clients and the **account API**:
sign-in with GitHub or Google, the three kinds of token, refresh rotation, the
error codes, and the rules a desktop client must follow.

## 1. Service

| Item | Value |
|---|---|
| Base URL | `https://accounts.intentapp.dev` in production (never under `*.cloud.intentapp.dev`, where every label is a tenant). Other deployments, such as staging, use their own account host and tenant domain; clients take tenant hosts from the `host` field, never build them |
| Transport | HTTPS, normal certificate checking. TLS ends at the load balancer |
| Bodies | JSON. Requests with a body need `Content-Type: application/json` and at most 64 KiB |
| Caching | Every answer carries `Cache-Control: no-store` |
| Errors | `{"error": <code>, "error_description": <text>}` with the status in [§6](#6-error-codes). Clients match on `error`, never on the text |
| `401` | Carries `WWW-Authenticate: Bearer`, or `Bearer error="invalid_token"` when a token was presented (RFC 6750 §3) |
| Unknown path | `404` `not_found`. A known path with another method is `405` `method_not_allowed` with `Allow` |
| Health | `GET`/`HEAD /healthz` (process up), `/readyz` (`200` when the account database answers, else `503`) |

## 2. Credentials

A signed-in client holds at most three kinds of credential. Each goes to exactly
one place; sending one anywhere else is refused.

| Credential | Form | Lifetime | Sent to | Never |
|---|---|---|---|---|
| **Refresh token** | Opaque: `irt_` followed by 32 random bytes in base64url. Clients treat it as an opaque string. The server keeps only its SHA-256 | 30 days idle, rolling on each use; 180 days absolute per session | The `refresh_token` field of `POST /v1/session/refresh`, nothing else | In a header, a URL or a log. As a bearer anywhere (`401 invalid_token`) |
| **Account access token** | JWT (ES256, header `kid`), `iss=https://accounts.intentapp.dev`, `aud=accounts`, `sub`=user id, `sid`=session id | 15 minutes | `Authorization: Bearer` on the account API endpoints in [§4](#4-endpoints) | To a tenant host (its `aud` is refused there) |
| **Tenant access token** | JWT (ES256, `kid`), `aud=tenant:<tenant id>`, plus `tid`, `role` (`admin`/`member`), `sid`, `gen` | 24 hours, checked only at the WebSocket upgrade | The tenant host `<tenant id>.cloud.intentapp.dev`, [§7](#7-tenant-connections-prepared) | To the account API (`401 invalid_token`) or another tenant |

Public signing keys are at `GET /.well-known/jwks.json` (the `next`, `active`
and recently retired keys). Clients do not verify tokens; they read the
`*_expires_at` fields instead of decoding the JWT.

## 3. Sign-in (loopback PKCE)

Sign-in follows RFC 8252 with PKCE (RFC 7636, `S256` only). The account API is
the OAuth client of GitHub and Google and holds their client secrets; the
desktop never sees a provider token. Provider scopes are sign-in only (GitHub
`read:user user:email`, Google `openid email profile`) and never become
repository credentials: repository and forge connections stay separate.

1. The client starts a listener on `127.0.0.1`, port chosen by the OS, path
   `/callback`. It makes a fresh `code_verifier` (32 random bytes, base64url)
   and `state` (at least 16 random bytes, base64url) for this attempt.
2. It opens the **system browser** (never an embedded view) at
   `GET /v1/auth/{provider}/start` with `provider` = `github` or `google` and
   the query parameters below. The account API answers `302` to the provider.

   | Parameter | Required | Value |
   |---|---|---|
   | `code_challenge` | yes | base64url(SHA-256(`code_verifier`)) |
   | `code_challenge_method` | no | `S256` (the only value accepted) |
   | `state` | yes | the client's `state`, echoed back unchanged |
   | `redirect_uri` | yes | exactly `http://127.0.0.1:<port>/callback` in canonical form: no query, fragment, other host, `localhost` or port `0`. `[::1]` is also accepted |
   | `device_name` | no | shown in the user's session list, e.g. the computer name |

   An invalid parameter answers `400 invalid_request` in the browser.
3. After the provider step the account API redirects the browser to
   `redirect_uri` with either
   - `code=<one-time code>&state=<state>`, or
   - `error=<code>&state=<state>`, plus `existing_provider=<github|google>`
     when `error=link_required`.

   The one-time code lives 60 seconds and works once.
4. The listener **must refuse** a callback whose `state` differs from the
   attempt's, that has neither `code` nor `error`, or that has both: it answers
   `400`, ends the attempt and exchanges nothing. It accepts only
   `GET /callback`, and its pages are fixed text that never reflect query
   values.
5. The client exchanges the code:

   ```http
   POST /v1/auth/token
   Content-Type: application/json

   {"code": "<one-time code>", "code_verifier": "<code_verifier>"}
   ```

   `200` answers the [token grant](#token-grant). A wrong verifier, a used or
   expired code: `400 invalid_grant`; a wrong verifier also spends the code.
   The exchange re-checks the account in its transaction, so it can also
   answer `account_disabled`, `link_required`, `identity_in_use` or
   `provider_already_linked` ([§6](#6-error-codes)).
6. The client closes the listener after one accepted or refused callback, when
   the user cancels in the app, or after 10 minutes (as long as the account API
   keeps a pending sign-in). An invalid start request fails only in the
   browser, so cancel and the timeout are the app's only way out of it.

If the user cancels at the provider the callback carries
`error=access_denied`. The callback page the account API serves when it has no
client to return to (an expired or reused `state`) is plain text and asks the
user to start again from the app.

### Token grant

`POST /v1/auth/token` (sign-in) and `POST /v1/session/refresh` answer:

```json
{
  "refresh_token": "Qm9i…",
  "session_id": "01JF…",
  "refresh_expires_at": "2027-01-19T11:00:00Z",
  "access_token": "eyJhbGciOiJFUzI1NiIsImtpZCI6…",
  "access_token_expires_at": "2026-12-20T11:15:00Z",
  "token_type": "Bearer",
  "user": {
    "id": "01JF…",
    "display_name": "Ada Lovelace",
    "avatar_url": "https://avatars.githubusercontent.com/u/1?v=4",
    "primary_email": "ada@example.com",
    "identities": [
      {"provider": "github", "login": "ada", "email": "ada@example.com", "email_verified": true, "linked_at": "2026-12-20T11:00:00Z"}
    ]
  }
}
```

`avatar_url` and `primary_email` may be `null`; an identity's `login` and
`email` may be `null`. Timestamps are RFC 3339 UTC.

### Linking a second provider

A signed-in user adds a provider with
`POST /v1/me/identities/{provider}/link` (account bearer), whose JSON body
carries the [start parameters](#3-sign-in-loopback-pkce) and whose answer is
`{"authorize_url": "<url>"}`. The client opens that URL in the system browser
and runs steps 3 to 6; the exchange answers `{"linked": true, "user": <user>}`
instead of a grant, and the session's tokens are unchanged.

**No automatic linking by email.** A new provider identity whose verified email
belongs to an existing user fails with `link_required` and
`existing_provider`: the user signs in with that provider and links from there.

## 4. Endpoints

"Account bearer" means `Authorization: Bearer <account access token>`.

| Method and path | Auth | Body | Answer |
|---|---|---|---|
| `GET /v1/auth/{provider}/start` | — | query, [§3](#3-sign-in-loopback-pkce) | `302` to the provider |
| `GET /v1/auth/{provider}/callback` | — | from the provider | `302` to the client's `redirect_uri` |
| `POST /v1/auth/token` | — | `{code, code_verifier}` | `200` grant, or `{linked: true, user}` for a link |
| `POST /v1/session/refresh` | — | `{refresh_token}` | `200` grant with a **new** refresh token ([§5](#5-refresh-rotation)) |
| `POST /v1/session/logout` | account bearer | — | `204`; revokes the bearer's session (`sid`) |
| `GET /v1/me` | account bearer | — | `200` user |
| `POST /v1/me/identities/{provider}/link` | account bearer | start parameters | `200 {authorize_url}` |
| `DELETE /v1/me/identities/{provider}` | account bearer | — | `200` user; `400 last_identity` for the only one |
| `GET /v1/tenants` | account bearer | — | `200 {"tenants": [<tenant>]}` |
| `POST /v1/tenants/{id}/token` | account bearer | — | `200 {"access_token", "expires_at", "tenant": <tenant>}`; `403 forbidden`; `409 tenant_unavailable` |
| `GET /.well-known/jwks.json` | — | — | `200` JWKS |

A `<tenant>` is `{"id", "org_id", "name", "status", "host", "role"}`: `status` is
`provisioning`, `active` or `suspended`; `host` is `<id>.cloud.intentapp.dev`;
`role` is `admin` or `member`. A tenant token lives 24 hours with
`aud=tenant:<id>`. A user who is not a member and an unknown tenant id get the
same `403 forbidden`, so tenant ids do not leak; a tenant that is not `active`
answers `409 tenant_unavailable`.

Org, member and tenant-lifecycle endpoints (`/v1/orgs…`,
`/v1/tenants/{id}/members…`, `POST`/`PATCH`/`DELETE /v1/tenants…`) take the
account bearer and are documented here when a client uses them.

### Suspending and resuming a tenant

No desktop client calls these yet.

| Method and path | Auth | Body | Answer |
|---|---|---|---|
| `DELETE /v1/tenants/{id}` | account bearer (org owner or admin) | — | `204`; suspends it; `403 forbidden` |
| `POST /v1/tenants/{id}/resume` | account bearer (org owner or admin) | — | `204`; `403 forbidden`; `409 tenant_deleted` |

Suspending a tenant revokes every token for it (open sockets close with
`1008`), refuses new ones, and stops servers serving it. Resuming it opens it
again: its members can get tokens at once, and a server serves it again
within a few seconds. Tokens from before the suspension stay revoked, so a
client gets a new one. A tenant suspended before it was ever set up goes back
to `provisioning` and becomes `active` once it is set up. Resuming a tenant
that is `active` or `provisioning` succeeds and changes nothing. A deleted
tenant answers `409 tenant_deleted`. A caller who is not an owner or admin of
the tenant's org, and an unknown tenant id, get `403 forbidden`.

### Org invites

An org owner or admin makes an invite; anyone signed in who presents its code
joins the org. The code is a credential: it travels only in JSON bodies,
never in a URL.

| Method and path | Auth | Body | Answer |
|---|---|---|---|
| `POST /v1/orgs/{org}/invites` | account bearer (org owner or admin) | `{role, tenants?, expires_in_days?}` | `200 {"code", "invite": <invite>}`; `400 invalid_request`; `403 forbidden` |
| `GET /v1/orgs/{org}/invites` | account bearer (org owner or admin) | — | `200 {"invites": [<invite>]}`: pending invites only; `403 forbidden` |
| `DELETE /v1/orgs/{org}/invites/{invite}` | account bearer (org owner or admin) | — | `204`; `404 not_found` when it is not pending; `403 forbidden` |
| `POST /v1/invites/accept` | account bearer | `{code}` | `200 {"org": <org>, "tenants": [<tenant>]}`; `400 invite_invalid`; `409 already_member` |

- `role` is the org role the invite grants: `member` or `admin`. Ownership is
  never granted by a code: an owner promotes a member after they join.
- `tenants` (only with `role: "member"`) is a list of
  `{"tenant_id", "role"}` with tenant role `admin` or `member`; each tenant
  belongs to the org. An org admin already administers every tenant, so an
  admin invite takes no `tenants`.
- `expires_in_days` is 1 to 30; the default is 7.
- An `<invite>` is `{"id", "org_id", "role", "tenants", "created_by",
  "created_at", "expires_at"}`. The `code` (`iinv_` and 43 base64url
  characters) appears only in the create answer; the server keeps its
  SHA-256 alone, so a lost code cannot be shown again: revoke it and make a
  new one.
- A code works once. Accepting adds the caller to the org with `role` and to
  each listed tenant that still exists, and answers the org (`<org>` is
  `{"id", "name", "role", "created_at"}`) with the org's tenants the caller
  can now open. An unknown, used, expired or revoked code, or one whose org
  is gone, answers the same `400 invite_invalid`. A caller already in the
  org gets `409 already_member` and the code stays unused.
- An invite lasts only while its maker still runs the org: when the maker
  leaves or is removed from the org, or drops to `member`, their pending
  invites are revoked. An org holds at most 200 pending invites.

An expired or revoked account access token, a refresh token or a tenant token
on any account-bearer endpoint answers `401 invalid_token` and leaves the
session as it was: presenting a refresh token there neither rotates nor revokes
it. Logout, refresh-reuse revocation and disabling the account
end the account access token at once. A disabled account answers
`403 account_disabled` on every account-bearer endpoint.

## 5. Refresh rotation

Every successful refresh rotates: the answer carries a new refresh token and
the presented one stops working at once. There is **no grace window**:
presenting a rotated refresh token again answers `400 refresh_reused` and
revokes the whole session family, closing that session's tenant sockets with
`1008`.

A client therefore must:

1. **Single-flight per signed-in identity.** At most one refresh request is in
   flight for a session, shared by every window and every caller that needs an
   access token. Callers that need a token while a refresh runs wait for its
   result.
2. **Persist before use.** Write the new refresh token to durable storage
   before handing out the new access token or starting another refresh. If the
   write fails, call `POST /v1/session/logout` with the new access token (best
   effort) and treat the session as signed out.
3. **Refresh ahead of expiry.** Mint a new account access token when the held
   one has less than 60 seconds left, and once on a `401 invalid_token` from an
   account-bearer endpoint, then retry that request once.
4. **Sign out on a terminal answer.** `invalid_grant`, `refresh_reused`,
   `invalid_token` and `account_disabled` delete the stored refresh token and
   every access token. Every other answer keeps them: `429` from the load
   balancer's rate limit (honor `Retry-After`), any other `4xx`, `5xx`, a
   timeout or a network error. Retry later with backoff.

A refresh whose answer was lost after the server committed it cannot be
recovered: the retry presents the rotated token and ends the session
(`refresh_reused`). The server finishes requests in flight on shutdown to make
this rare.

## 6. Error codes

| `error` | Status | Meaning | Desktop handling |
|---|---|---|---|
| `invalid_request` | 400 | A parameter is missing or malformed | Show a generic failure |
| `invalid_grant` | 400 | The code or refresh token is unknown, used, expired, or fails PKCE | On refresh: signed out. On exchange: sign-in failed, try again |
| `refresh_reused` | 400 | A rotated refresh token came back; the session is revoked | Signed out |
| `access_denied` | — | The user cancelled at the provider. Only on the callback redirect, never an HTTP answer | Back to signed out, no error banner |
| `last_identity` | 400 | Unlinking would leave no way to sign in | Explain |
| `not_linked` | 400 | No identity from that provider | Explain |
| `invalid_token` | 401 | The bearer is missing, expired, revoked or the wrong kind | Refresh once and retry; then signed out |
| `account_disabled` | 403 | The account is disabled | Signed out, say the account is disabled |
| `forbidden` | 403 | Not a member of that tenant, or no such tenant | Remove the tenant from the list |
| `link_required` | 409 | A verified email of this new identity belongs to a user who signs in with `existing_provider` | "Sign in with {existing_provider}, then link {provider} from your account" |
| `email_in_use` | 409 | The email belongs to another account, and linking cannot fix it (for example the same provider account was recreated with a new id) | "This email is already used by another Intent account. Contact support." |
| `identity_in_use` | 409 | That provider account is linked to another user | Explain |
| `provider_already_linked` | 409 | The user already has an identity from that provider | Explain |
| `tenant_unavailable` | 409 | The tenant is provisioning or suspended | Show it as unavailable; try again later |
| `tenant_deleted` | 409 | The tenant was deleted, so it cannot be resumed | Remove the tenant from the list |
| `invite_invalid` | 400 | The invite code is unknown, used, expired or revoked, or its org is gone | "This invite is no longer valid. Ask for a new one." |
| `already_member` | 409 | The caller is already in the invite's org | Say so; open the org's tenants |
| `provider_error` | 502 | The provider refused or answered badly | Try again later |
| `server_error` | 500 | Internal failure | Try again later |
| `not_found` / `method_not_allowed` | 404 / 405 | No such endpoint or method | Client bug |

The callback redirect ([§3](#3-sign-in-loopback-pkce) step 3) carries the same
codes in `error`.

## 7. Tenant connections (prepared)

A cloud tenant is reached at `wss://<tenant id>.cloud.intentapp.dev/ws` with
normal certificate checking (a public wildcard certificate, no fingerprint pin).
The client presents a tenant access token at the upgrade as
`Authorization: Bearer <jwt>` or, where it cannot set headers, as the
WebSocket subprotocol `intent.bearer.<jwt>` next to `intent.v1` (the server
selects `intent.v1` and never echoes the bearer). A `?token=` query is refused
for cloud hosts. Two bearers, a bearer
subprotocol without `intent.v1`, or a bearer in both places is refused with
`400`. A token for another tenant, an expired token or a revoked one is
refused with `401` and no body detail. An unknown tenant answers `401`
without a token and `404` with a valid one. While the router or server has
not yet loaded the account API's keys and revocations, the upgrade answers
`503` (the router adds `Retry-After: 5`); retry. Revocation (sign-out, removal
from the tenant or its org, a role change, a disabled account, refresh reuse,
a suspended tenant) closes open sockets with `1008` (the router's reason is
`access revoked`), as in §2.4. Token expiry closes nothing.

On a cloud tenant, `/invite` answers `404` and `/tunnel` answers `403`.
Methods for membership, invites, pairing, server tokens, plugin changes and
work on the server host answer `-32003` with `data.code: "cloud-managed"`
([§9](./09-error-codes.md#cloud-tenant-refusals-prepared)); terminals, scripts and
`host.exec` work only in a workspace with a machine home. A repository
workspace needs a machine or sandbox home: the server makes no head checkout
for a cloud tenant without one, and `sourceControl.checkout.warm` fills no
cache ahead of the create (it answers `cached: false`). With the central
repository service (see
[The home checkout](./methods/nodes.md#the-home-checkout) and
[Repository service errors](./09-error-codes.md#repository-service-errors)),
the hub for a workspace with a home is the repository service and the server
keeps no repository cache or read-only mirror on its disk (a cloud server
without `INTENTD_REPOS_URL` fails closed with `cloud-managed`, with no local
disk fallback).
Attachments, note assets, published files, app bundles and script output
snapshots are stored in object storage, not on the server's disk (prepared; see
[Cloud tenant storage](./methods/files-terminal-browser.md#cloud-tenant-storage-prepared)
and [Tenant object storage errors](./09-error-codes.md#tenant-object-storage-errors-prepared)).

The desktop mints a tenant token with `POST /v1/tenants/{id}/token` before each
connect when the held one has less than an hour left, and once more on a `401`
at upgrade. In the desktop, cloud tenant records on the machine rail and these
connections are a Labs feature, off by default; older versions may not have
them.

A client that gets a `1008` close asks `GET /v1/tenants` again. A tenant no
longer listed is removed. A tenant still listed is reconnected once with a
new token; a second `1008` leaves it in an access-removed state that mints no
token and dials nothing until the user retries, signs in again, or (on the
desktop) turns the Labs switch off and on.

## 8. Desktop client rules

- **One account per app install.** Sign-in runs in the Electron main process;
  renderers see only the signed-in user and the state, never a token.
- **Storage.** The refresh token is stored only encrypted with Electron
  `safeStorage`. When encryption is unavailable the client does not sign in.
  Access tokens live in main-process memory only.
- **Sign-out** gets a current account access token (refreshing once, through
  the shared single-flight refresh, when the held one is missing or about to
  expire), deletes every stored token, then calls `POST /v1/session/logout`
  with that token. A failed refresh or logout still leaves the app signed out;
  the server session then ends on its own idle expiry.
- **Labs, off by default.** Settings → Labs → Intent account. While it is off
  the desktop shows no account UI, loads no session and makes no account API
  request. The base URL comes from `INTENT_ACCOUNTS_URL` when set (for
  development against a local account API).

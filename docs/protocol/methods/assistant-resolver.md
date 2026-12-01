# Assistant resolver (prepared)

`assistantResolver: 1` on `client.hello.server.capabilities` and
`system.capabilities` gates a new read-only `assistant.resolve` method. This is a
prepared, unshipped extension, not evidence of an installed daemon's support.
It changes neither existing Assistant threads nor existing clients' selection.
No existing database migration, provider start, new thread, stored preference,
conversation read, seen-marker write or other mutation occurs during resolution.

## Request and result

Request: `{ agentId?: string }`. Identity comes from the authenticated person and
connected daemon; callers cannot supply a person/backend identity to inspect another
person's Assistant. This is a person-facing method, not available to agent callers.
Omit `agentId` for absence/uniqueness detection. Explicit `null`, an empty string or
a value of another type is invalid and returns `-32602`.

Result is one of:

- `{ state: "ready", workspaceId, agentId }`: an explicitly selected eligible
  Assistant thread, or the only eligible thread when `agentId` is absent.
- `{ state: "unconfigured", workspaceId }`: no eligible thread exists.
- `{ state: "selection-required", workspaceId }`: several eligible threads exist
  and no selection was supplied. Do not pick the first, newest, display name or a
  host-supplied arbitrary id. The client can use existing bounded `agent.list` for
  this returned workspace, then resolve the person's explicit selected id.
- `{ state: "unavailable", workspaceId }`: a supplied id no longer identifies an
  eligible thread visible to the person. Deleted, foreign and unknown ids share
  this result; no details about a foreign thread are exposed.

The daemon returns its canonical Assistant workspace identity (currently the virtual
chief workspace), so clients do not construct a sentinel or hard-code an agent id.
Eligibility means a non-deleted, top-level session in that workspace that the person
may access and whose persisted creation identity designates the Assistant specialist.
Do not infer identity from its editable display name or most recent conversation text.
Existing Assistant metadata is read as-is, without rewriting it. Multiple legitimate
Assistant conversations remain multiple; resolution does not elect a new default.
The implementation must use bounded store projections (at most two eligible ids for
absence/uniqueness detection), not hydrate every transcript or spawn a provider.

Authentication/authorization failures use the existing `-32001` / `-32003` envelopes.
Malformed `agentId` is `-32602`. A missing capability means unsupported: the client
keeps Assistant optional and does not silently create or substitute an agent. Resolve
again after reconnect or a person/daemon change; drop a pending result if its scope
changed. A successful resolution is a lookup, not permission for future messages.
Every subsequent `agent.*` call rechecks its normal current authority.

## Required proof

These are acceptance requirements before advertising support, not a claim that this
draft or its companion implementation has passed every check. Test reports must list
their actual WSS coverage separately; agent-caller and provider-process assertions
remain required even when the person-facing lookup cases pass.

WSS capability and response-envelope tests; no-thread, one-thread and multiple-thread
results; explicit selection; rename does not change identity; child/non-Assistant and
deleted sessions excluded; cross-person/foreign-id non-disclosure; agent caller refused;
reconnect/deletion races; no provider process, new session, seen write or existing-store
migration caused by a lookup. Existing clients' Assistant selection remains unchanged.

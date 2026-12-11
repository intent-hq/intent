# Condensed timeline classification cases (prepared)

Daemon-side condensed timeline pagination ([§5.5](./methods/agents.md#condensed-timeline-pagination-prepared),
gated by `condensedTimeline: 1`) moves timeline grouping, `turn-failure` echo folding,
`unansweredHuman` breakout, bookkeeping wake exclusion, structured wake failure counts,
and closing/standout reply surfacing into `intentd`, while `cloudlands-fe` retains its
client-side projector as a fallback for older daemons and `packages/ios` consumes the
projected items directly.

[`fixtures/condensed-timeline/v1/cases.json`](./fixtures/condensed-timeline/v1/cases.json)
pins the shared canonical behavior across `intentd`, `cloudlands-fe`, and `ios`. This is
a test contract, not a wire format.

## Case format

Each case has a kebab-case `id`, a concise `origin` explaining the rule, an `input`
object (`session` context plus ordered `messages` with dense `seq`), and `expect`
(`items`, the expected chronological condensed timeline projection):

| Field | Meaning |
|-------|---------|
| `input.session` | Session context owned canonically by `intentd`: `agentId`, `parentAgentId`, `provider`, `promotedMessageIds`, and optional `streaming`. |
| `input.messages` | Chronological `agent_message` rows (`id`, `seq`, `role`, `contentBlocks`, `timestamp`, optional `metadata`). |
| `input.budget` | Optional byte-budget and partial-window simulation: `maxBytes`, `mode` (`"page"` or `"timeline_delta"`), optional `replaceFromSeq`, optional `initialPageLimit` and `initialEndSeq` (for partial initial page -> delta -> older-page cursor reconciliation), and `simulatedMessageBytes` (`{ [messageId]: byteLength }`). |
| `expect.items` | Expected visual timeline items (`kind`: `"request" \| "reply" \| "updates" \| "notice"`, `id`, `startSeq`, `endSeq`, plus kind-specific assertions including optional `omittedActivity`, `omittedMessages`, and `surfacedTruncated`). |
| `expect.delivery` | Optional delivery assertion for `input.budget.mode === "timeline_delta"`: `{ frameKind: "timeline_delta" \| "snapshot", resumed?: false, replaceFromSeq?: number, hasOlder: boolean, nextCursorBeforeSeq?: number }` verifying atomic tail replacement, cursor reconciliation, or bounded reset/repage recovery. |
| `expect.olderPageItems` | Optional expected items returned when fetching the next older page using the reconciled cursor (`nextCursorBeforeSeq`), verifying zero duplication or regression against `expect.items`. |

Required coverage in `v1`:

1. `unanswered-human-tool-only-stays-grouped` — interrupting tool-only automatic wakes stay inside `updates`; the first authored assistant answer breaks out as a top-level `reply`.
2. `parent-agent-messages-are-requests` — `agent_message` / `chief_message` rows from `session.parentAgentId` project as `request` (`fromAgent: true`), not `updates`.
3. `promoted-message-splits-runs` — active `promotedMessageIds` (pending questions/proposals) break surrounding `updates` and `reply` runs.
4. `closing-answer-skips-no-change-note` — a trailing short `noChange` update reply falls back to the last substantive written update reply in the same request scope.
5. `all-no-change-surfaces-nothing` — when every written update reply in scope is `noChange`, no reply lifts out of `updates`.
6. `standout-rich-and-question-surface-mid-request` — rich media (image/file/markdown media/`intent://local/file/`) and user-addressed questions lift even mid-request; suggested-prompt chips prevent `noChange`.
7. `bookkeeping-wakes-excluded-unless-failed-or-replied` — pure `agent:idle` / `agent:completed` wakes are excluded from `visibleUpdateCount` unless they failed or have follow-up assistant/tool messages.
8. `structured-failure-counts-and-senders` — structured wake failures (`exitCode != 0`, failure `status`/`reason`/`outcome`, `error`, `:failed` event suffix) increment `failureCount`, and `recentSenders` are deduplicated newest-first.
9. `turn-failure-run-and-echo-folding` — an adjacent text-only assistant error echo at `seq - 1` folds into its `turn-failure` notice, and contiguous `turn-failure` notices collapse into one `notice` item with `failureRun`.
10. `reasoning-as-text-claude-code` — `thinking` blocks count as answer prose when `provider` base ID is `claude-code`, surfacing the closing reply.
11. `reasoning-as-text-claude-code-vs-other` — the identical `thinking`-only reply stays folded inside `updates` when `provider` is not `claude-code`.
12. `explicit-human-metadata-overrides-automatic-block` — explicit human metadata (`fromPrincipalId` or `question_answers`) takes precedence over stale automatic block metadata.
13. `direct-reply-after-updates-suppresses-closing-lift` — a later direct top-level `reply` in the same request scope closes the scope and suppresses lifting an earlier update reply.
14. `oversized-authored-reply-omits-prefix` — multiple individually under-budget authored assistant rows whose combined reply exceeds `SLIM_PAGE_BUDGET_BYTES` fold their earliest rows into `omittedMessages` (retrievable via `agent.getCondensedGroup` `detail: "messages"`) while retaining the closing message inline.
15. `oversized-timeline-delta-resets-tail-window` — an oversized multi-item tail replacement suffix compacts older surfaced replies via `omittedMessages`, evicts older whole atomic units from the newest anchor, and falls back to a bounded `kind: "snapshot"` (`resumed: false`, `hasOlder: true`) with a fresh cursor instead of an oversized or gapped `timeline_delta`.
16. `partial-initial-page-fitting-delta-reconciles-cursor` — a count-limited initial page (`limit: 1`) starting inside the current request scope receives a fitting `timeline_delta` whose `replaceFromSeq` precedes the oldest resident item, adopts the delta's reconciled `hasOlder` / `nextToken` (`beforeSeq: replaceFromSeq`), and fetches the subsequent older page strictly before `replaceFromSeq` with zero duplicated or regressed items.

## Distribution

Component copies use the shared fixture-copy tool with `commit` provenance (see
[Copied fixtures](./README.md#copied-fixtures)).
`scripts/condensed-timeline-contract.mjs` validates the canonical file and manages copies:

- `validate`: checks the canonical cases and invariants.
- `check`: validates the canonical file plus every adopted component copy against its lock;
  `make check-condensed-timeline-contract` runs this inside `make consumer-checks`.
- `export`: writes a component copy plus a lock naming the monorepo commit.
- `verify`: component CI checks the copy byte-for-byte against the monorepo at the locked commit.

| Component | Copy | Lock |
|-----------|------|------|
| intentd | `crates/intent-services/tests/fixtures/condensed-timeline/v1/cases.json` | `crates/intent-services/tests/fixtures/condensed-timeline.lock.json` |
| cloudlands-fe | `tests/fixtures/condensed-timeline/v1/cases.json` | `tests/fixtures/condensed-timeline.lock.json` |
| ios | `IntentTests/Fixtures/condensed-timeline/v1/cases.json` | `IntentTests/Fixtures/condensed-timeline.lock.json` |

To export a copy after a monorepo merge:

```bash
node scripts/condensed-timeline-contract.mjs export --source-root . \
  --source-commit "$(git rev-parse HEAD)" --component intentd \
  --component-root packages/intentd
```

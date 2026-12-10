# Release Engineering

Deep-detail reference for the Intent release pipeline: workflows, secrets, dispatch
types, fail-soft semantics, and guardrails. For the agent-facing rules (what you must
and must not do around releases), see the root [AGENTS.md](../AGENTS.md) → Release
Process.

Releases are per-component and channel-based: merging a release PR publishes to the
rolling **alpha** channel; **beta** and **stable** are promotions of existing releases (no new build),
each triggered by a manual workflow dispatch (`promote-beta.yml` /
`promote-stable.yml` on intentd, `promote-beta.yml` / `release-stable.yml` on
cloudlands-fe).

## Where to look

| Question | Run |
|---|---|
| Where is the release train? Latest tags and ages, alpha/beta/stable versions, the fe daemon pin, open Release and pin-bump PRs with CI Gate state and merge queue position, what the merge queue head is waiting on, unshipped commits, the last auto-cut decision line, the last auto-pin-intentd run and its failure reason, the `@intent-hq/web` npm dist-tags with drift from the fe channels, runner maintenance overrides | `make release-status` (`STATUS_JSON=1` for JSON; `NO_LOGS=1` skips the run-log fetch) |
| Which `@intent-hq/web` version does each npm dist-tag (`alpha`, `beta`, `latest`) point at? | `npm view @intent-hq/web dist-tags --json` |
| Which alpha carries my commit? | `make shipped-in COMPONENT=<intentd\|cloudlands-fe> SHA=<sha>` (hooks call `scripts/shipped-in.sh` for its exit codes) |
| Does the monorepo main pin include my component commit yet (so a monorepo PR that calls it can merge)? | `make pin-includes COMPONENT=<intentd\|cloudlands-fe> SHA=<merge-sha>` (hooks call `scripts/pin-includes.sh`: 0 = pinned, 3 = not yet, 4 = transient gh failure) |

## Guarded direct release merges

Both components' `auto-cut-alpha.yml` workflows can squash-merge a verified
release metadata PR directly, avoiding a second CI run in the merge queue.
cloudlands-fe's `auto-pin-intentd.yml` merges a verified sidecar pin PR directly
the same way ([Direct sidecar pin merges](#direct-sidecar-pin-merges)). Ordinary
PRs and monorepo submodule bump PRs continue through the queue. A release or pin
PR whose diff does not match its verified shape uses the ordinary guarded queue
path too.

Direct merging requires the existing release guards to pass: the expected
same-repository release branch and author, no draft or `hold-release`, acceptable
mergeability and freshness, a successful `CI Gate` on the assessed head, and no
blocking human review threads. Existing throttle, dry-run, frontend daemon
freshness and in-flight sidecar checks still apply, including their documented
manual-dispatch overrides. Release automation does not refresh the PR branch;
release-plz or release-please owns that content.

The workflow uses the classifier from its trusted workflow revision, never a
script from the PR head, to inspect the diff. Scheduled and main-push runs use
`main`; manual dispatch uses the selected workflow ref. Only release metadata qualifies:
intentd permits independent crate version changes, matching local dependency
requirements and workspace-package lockfile versions, plus harmless TOML
formatting/comments; cloudlands-fe permits the package version and matching
release-please manifest update. Source, workflow, external dependency and sidecar
pin changes do not qualify for this release route. A classification failure cannot
enable direct merging.
The merge uses `--squash --admin --match-head-commit <assessed-head-sha>`; the
head match prevents a refreshed, unchecked PR head from being merged using the
earlier decision. Queue submission is not evidence of a completed merge or a
published alpha; confirm the PR's merged state and the release artifacts.

In intentd, every auto-cut run (cron, manual dispatch and push) also reads
main's live tip right before merging. It requires the release PR head to contain
that tip, for both the direct merge and the queue path, and the classifier diffs
against that tip. GitHub's `baseRefOid` and `mergeStateStatus` are only the PR's
last-synced view of main, and `--admin` bypasses the ruleset's strict
up-to-date rule. Cron run 39234998462 saw a stale base (b4349bb0) while main was
at 2d7c7bb0, and cut v0.11.10 (intentd#2506) one commit behind main. A change
landing in that window ships without its changelog entry or version bump. A head
that is behind, or a tip or comparison that cannot be read, never merges: push
runs retry within their polling budget. Cron and dispatch runs skip, because the
push run for the newer main commit is queued behind them and handles the wait.
release-plz rebuilds the PR on current main after every successful run, so a PR
that is behind catches up on the next refresh. In v0.11.10 that refresh never
happened because the release-plz run for 2d7c7bb0 failed on a network error.
After a failed refresh the cut now waits for the next push to main.
One race remains: main can move in the seconds between this check and the
merge, because `--match-head-commit` pins only the head.

In intentd, release CI is shortened the same way. The `release-fast-path` job
classifies the diff on `release-plz-*` PRs and on pushes to main. It accepts
only `CHANGELOG.md`, `Cargo.lock` and version fields in `crates/*/Cargo.toml`,
and rejects a version bump whose `Cargo.lock` does not carry the new version.
When it reports a metadata-only diff, CI skips these jobs:

- On the release PR: `check`, `coverage-changed`, `windows-cross-lint`,
  `macos-cross-lint` and `release-scripts`.
- On the release push to main: the macOS `build`, the native `windows` job and
  `release-scripts`. The tag's release workflow still builds every target.

CI Gate accepts a skip only when the classifier succeeded and reported a
metadata-only diff; a classifier failure falls back to full CI. The diff adds
only release metadata to a commit that CI already validated. No other PR, push
or merge-queue run skips a job because of the classifier.
Without this, each release-plz refresh needed about 8 minutes plus 14 minutes of
CI. Main merged about every 15 minutes, so the v0.11.9 release PR (intentd#2493,
2026-10-19) went through 13 CI runs over 4 hours and was never green on current
main. Auto-cut also waits out two transient states on every run, cron included:
it re-reads `mergeable=UNKNOWN` every 30 seconds for up to 2 minutes per
episode. It also treats a missing CI Gate as running CI, with the full
`AUTO_CUT_CI_WAIT_MINUTES` budget, while other CI jobs on the head are still
queued or in progress and none has failed. CI Gate only reports after every
other CI job finishes.

### Direct sidecar pin merges

The cloudlands-fe merge queue builds up to five entries at once, and an ordinary entry
takes about 45 minutes. On 2026-10-19 pin PR cloudlands-fe#3535 waited more than
3 hours behind other entries, and auto-cut deferred the alpha the whole time.
A plain pin bump already takes the CI fast path, so the queue only added wait.
`auto-pin-intentd.yml` therefore waits up to 10 minutes for `CI Gate` on the head
it pushed. `scripts/auto-pin-merge-route.mjs`, run from the workflow's trusted
checkout of main, then allows a direct merge only when all of these hold:

- `CI Gate` succeeded on that exact head, with no change request and no
  unresolved review thread (`--admin` would otherwise skip them).
- The PR's own diff matches `release-pr-fast-path.mjs --pin-only`: only
  `intentd.version` and the regenerated `source-pin` line, with regular file modes.
  A `CURRENT_PROTOCOL_VERSION` change is a protocol bump, so it takes the queue.
- Main has not changed either pin file since the PR's base. Main may otherwise
  have moved: the cloudlands-fe ruleset does not require up-to-date branches, and
  a queued pin takes the same CI fast path, so the queue would not retest it.

The merge uses `--squash --admin --match-head-commit <tested-head-sha>`. Any failed,
timed-out or unreadable guard arms auto-merge through the queue instead. A rolling
PR already in the queue locks its branch, so the run skips with a notice; the next
run after it lands advances the pin. A direct merge moves main under the queue, so
GitHub rebuilds the entry being tested at that moment, as release direct merges do.

The direct path uses the existing `intent-hq-ci` account exemption: User
`335379076`, mode `always`, on the repository **Default** ruleset in intentd and
cloudlands-fe only. The committed allowlists are
`.github/rulesets/intentd.bypass.json` and
`.github/rulesets/cloudlands-fe.bypass.json`. The organization **Default Branch**
ruleset has no exemption and continues enforcing its PR and thread-resolution
requirements; the monorepo intent ruleset has no exemption either. The live
repository exemption applies to the account, while the workflow's metadata
check limits when release automation exercises it. Main-branch rules and other
actors are unchanged.

The merge credentials must authenticate as that CI account: `RELEASE_PLZ_TOKEN`
for intentd and `RELEASE_PAT` for cloudlands-fe. Their identity is also checked
against the release PR author. Read-only CI and PR queries use the workflow's
`GITHUB_TOKEN`; the merge uses the PAT so its push triggers the downstream
release workflows. Rotating either PAT must preserve the intended identity and
repository permissions; a token with a similar name does not inherit the user's
exemption. `RULESET_ADMIN_TOKEN` is a separate administration-read credential
for drift inspection, not a release-merge credential. To record an intentional
ruleset change, run `make check-rulesets UPDATE=1` with that credential and review
the generated diff; this reads live rules and writes local snapshots only.

### Ruleset snapshots and drift

Main rules are committed in `.github/rulesets/*.main.json`; the bypass contract in
`.github/rulesets/*.bypass.json` allows `intent-hq-ci` on the two component Default
rulesets only (none for the monorepo or organization). The `ruleset-check` CI job and
the daily `ruleset-drift.yml` compare them with the live configuration; after an
intended change, run `make check-rulesets UPDATE=1` and commit the result in the same
PR. The bypass half needs `RULESET_ADMIN_TOKEN` (a fine-grained PAT with administration
read on intent, intentd and cloudlands-fe — GitHub returns `bypass_actors` only to such
a caller) and is fail-soft: without it the bypass actors are skipped with a warning, so
set it locally too when running `UPDATE=1` for a bypass change. The bypass-actor
comparison is confined to `ruleset-drift.yml`, which runs main's code; `ruleset-check`
runs the script from the PR head or merged tree, so it never receives the token and
skips the bypass actors.

## Landing a security fix

A privately reported vulnerability is discussed in private, but its fix lands on `main`
like any other change. Plan for that from the start: a pull request opened in a GitHub
Security Advisory's temporary private fork **cannot be merged**. The `main` rules of
intent, intentd and cloudlands-fe (`.github/rulesets/*.main.json`) require the merge
queue and required status checks, and the only bypass actor is the `intent-hq-ci`
release account on the two component rulesets (`.github/rulesets/*.bypass.json`). An
advisory merge is therefore always refused by the repository rules, which keep CI on
`main` on purpose. Discovering that at merge time means rebasing the work and reopening
it as ordinary PRs.

| Stage | Where | Notes |
|---|---|---|
| Report, triage, impact, severity, credit | The draft advisory on [intent-hq/intent](https://github.com/intent-hq/intent/security/advisories) ([SECURITY.md](../SECURITY.md)), or on the affected component repo | Keep reproduction details and exploit discussion here only. |
| Draft and private review of the fix | The advisory's temporary private fork | Private forks run **no CI** and accept **reviews only, no PR comments**: leave feedback as a review, and run the gates locally (`make gate`, `make fe-verify-changed`). |
| Land the fix | An ordinary PR on the component repo, through the merge queue | See the neutral-wording rules below. Merging still needs explicit human permission. |
| Ship | The normal alpha train | Track it with `make shipped-in` like any fix ([AGENTS.md](../AGENTS.md#release-process)). |
| Disclose | Publish the advisory | Only after the fixed build is released; name the fixed version and link the fix PRs. |

Rules for the public PR, until the advisory is published:

- Branch from the component's `origin/main` under a neutral branch name (if the fix
  was drafted in the private fork, push its commits to a new neutral branch rather than
  reusing the fork's branch name), and file the PR on the component repo.
- Use a neutral conventional-commit title, PR body and commit messages that describe
  the behavior change (for example `fix: validate request parameters`), not the
  attack. Do not mention the vulnerability, its impact, an exploit, the advisory or
  its GHSA ID.
- Do not add a regression test or fixture that is a working exploit; test the
  corrected behavior instead.
- There is no public issue to close, so the `Fixes intent-hq/intent#N` rule does not
  apply. Do not file one.
- Cross-component fixes follow the usual
  [ordering](../AGENTS.md#cross-component-features-intentd--cloudlands-fe): open the
  intentd and cloudlands-fe PRs in parallel and land intentd first when the protocol
  changes.

After the fix ships in an alpha, publish the advisory with the carrying cloudlands-fe
version as the first patched release. The fix PRs and their commits can then be linked
from the advisory.

## Intel Mac release policy — pending rollout

The approved policy builds Intel Mac binaries only for actual tagged daemon,
sitter and desktop releases (including reruns of those releases). Intel is
optional: failed or incomplete Intel outputs are omitted without user-facing
failure notices or dangling downloads, checksums or feed entries. Apple Silicon,
Linux and Windows remain required. An optional job that is still queued can
still delay publication; this policy does not cancel jobs or change runner limits.

**Rollout status:** this monorepo change prepares cleanup and documents the
companion implementation; it does not enable optional Intel in published builds.
The existing desktop workflow requires both Mac architectures and uses one shared
Mac feed. Until both component changes ship, use the existing release procedures
below. The following behavior applies only after the coordinated rollout:

- Daemon cargo-dist planning removes Intel from PR, branch, merge-queue, cache,
  schedule and manual-test plans, including generated cross-compilation matrices.
  Tagged daemon and sitter releases may build Intel. Channel manifests and mirrors
  include only validated archives with matching checksums; an installed Intel
  daemon stays on its current version if its exact target is absent. Sitter
  `sitter-latest` and Homebrew may retain a verified older Intel archive/checksum
  pair with its actual version, never relabel it as the new release. With no valid
  prior pair, Intel is absent.
- Desktop release planning admits Intel only when the exact pinned intentd release
  contains its archive and checksum. Each included Mac build still signs,
  notarizes and validates normally; incomplete Intel output is omitted as a unit.
  Manual PR/test builds use Apple Silicon (`macos_arch=arm64`); `x64`, `both` and
  universal manual selections are rejected. Linux/Windows x64 are unaffected.
- New native ARM clients read `latest-arm64-mac.yml`. The legacy `latest-mac.yml`
  advances on a complete dual-CPU release; otherwise it retains that destination
  channel's own last compatible dual-CPU release using immutable versioned URLs.
  Alpha, beta and stable each keep their own history. Promotions advance the ARM
  feed to the selected release without borrowing alpha's legacy feed. Existing
  shared-feed ARM clients wait for a successful dual release carrying the routing
  change or install an ARM build manually; optional Intel does not wait for a
  prerequisite migration release.
- Only confirmed lack of compatible channel history permits the exact legacy
  sentinel mapping `version: 0.0.0` and `files: []`, with no other keys. It offers
  no update with downgrades disabled. Already-deployed clients can display `0.0.0`
  in a manual-check toast in that case; new clients display their installed
  version. Unreadable or malformed history stops publication. Never advertise a
  missing Intel asset as a new-version download.

**Required order:** land this cleanup compatibility change with human approval
first. Then both component owners update their `.github/workflows/cleanup-prereleases.yml`
cleanup-source pins (and intentd's exact-pin test) to the actual merged monorepo
SHA before the new feeds publish. These are script-source pins, not submodule
gitlinks; do not guess a future SHA or bypass consumer checks. Review and release
the companion intentd and cloudlands-fe changes together. The companion bundled
assistant guide section is **Mac update availability**. Record component PR links
and carrying versions at rollout; none are established by this documentation.

Enforcement lives with the implementations: intentd's
`scripts/test-optional-intel-release.py` exercises event gating, cross-target
matrix filtering and workflow restrictions; `scripts/test-optional-intel-dist.py`
tests real cargo-dist output. Desktop's `scripts/mac-release-workflows.test.ts`
executes dynamic release/manual selectors and rejects non-release Intel inputs.
Run these component gates with their companion changes; the monorepo's older
component pins do not yet contain the new policy. Cleanup's offline regression
suite is `python3 -S -B -m unittest -v scripts.test_cleanup_prereleases`.

## intentd

- release-plz maintains a release PR on `main`. Merging it cuts the `vX.Y.Z` tag,
  cargo-dist builds the artifacts, and the alpha channel manifest (`alpha.json` on the
  `channel-alpha` release) publishes automatically. Right after the alpha manifest
  publishes (source + mirror), `publish-channel-manifest.yml` sends a
  `repository_dispatch` of type `intentd-alpha-published` (`client_payload.version` =
  the released version, no leading v) to `intent-hq/cloudlands-fe`, which kicks off
  the event-chained fe pin bump + cut (see cloudlands-fe below). The dispatch
  authenticates with the `FE_DISPATCH_TOKEN` secret (fine-grained PAT with
  contents:write on `intent-hq/cloudlands-fe`) and is fail-soft: a missing secret or
  failed dispatch logs a warning and never fails the publish — the fe crons then act
  as the backstop.
- Windows and macOS lint run on PRs and in the merge queue on routed self-hosted
  Linux slots (`intent-cache`, bursting to WarpBuild 8x when full):
  `windows-cross-lint` runs `cargo check` and Clippy for `x86_64-pc-windows-gnu`
  (`make check-windows` locally) and `macos-cross-lint` runs `cargo check` and
  Clippy for `aarch64-apple-darwin` through a stub C compiler (`make check-macos`
  locally), so platform-only compile and lint errors fail before landing without
  spending paid Windows or macOS minutes. The merge queue's native macOS `build`
  leg runs the macOS runtime and lifecycle proofs against the real SDK (and the
  opt-in `macos-preflight.yml` workflow stays available via `ci:macos` for native
  C/-sys checks). The rest of Windows validation is post-merge only:
  every push to `main` runs the Windows runtime and lifecycle proofs, release build,
  `install-ps1` and Windows Pi legs, and that push run's CI Gate requires them. A
  Windows-only runtime regression therefore lands on `main` and holds releases instead
  of merges. Before merging the Release PR,
  `auto-cut-alpha.yml` reads the latest push-event `ci.yml` run on `main`'s live tip,
  which the Release PR head must contain (see
  [Guarded direct release merges](#guarded-direct-release-merges)). A green run proceeds. A queued or running
  one waits within the CI budget, then the hourly cron retries. Any other conclusion
  (failed, cancelled, timed out) skips the cut. To unblock, re-run the
  failed jobs on that `main` run or land a fix; the next attempt cuts. A human
  merging the Release PR by hand bypasses this gate on purpose.
- Stable is promotion-only and beta-first: dispatch `promote-stable.yml` with the
  `version` input, then verify `stable.json` on the `channel-stable` release. A guard
  checks the current beta channel version (`beta.json` on the fixed `channel-beta`
  release) is >= the promoted version — the invariant is that the beta channel can
  never be behind stable — and fails fast before any channel asset is touched when
  `beta.json` is missing/unparseable or the beta version is behind the promoted one.
  (Note this enforces the beta-not-behind invariant, not that the promoted version
  itself ever occupied beta — e.g. beta 2.0.2 still permits promoting stable 2.0.1.)
  The optional `skip_beta_check` boolean dispatch input (default `false`) bypasses
  the guard as an emergency escape hatch, logged as a warning.
- Daemon archives and channel manifests are **mirrored** to the public
  [intent-hq/intentd-releases](https://github.com/intent-hq/intentd-releases) repo
  (`INTENTD_RELEASES_TOKEN` secret; mirror steps are skipped with a warning if it is
  absent). Manifests are dual-published — the mirror's copy points at the mirrored
  assets, the intentd repo's copy is unchanged — and the sitter fetches the mirror
  first with a coded fallback to intentd. Daemon release notes are mirrored too
  (source changelog with download URLs rewritten to the mirror; sitter releases
  keep their purpose-written notes). `mirror-release.yml` (manual dispatch)
  backfills older releases. The `-releases` repos ([intent-hq/intentd-releases](https://github.com/intent-hq/intentd-releases)
  and [intent-hq/cloudlands-releases](https://github.com/intent-hq/cloudlands-releases))
  are the **permanent** public distribution channels — manifests, download URLs, and
  the Homebrew formula keep pointing at them even after the source repos go public.
  Sitter installers (Homebrew, `.deb`, `sitter-latest`) are also mirrored to
  intentd-releases by `release-sitter.yml`, and the published install URLs (Homebrew
  formula, README curl commands) point at the mirror.
- **E2B node templates.** After each successful Release run, intentd's
  `e2b-template.yml` (`workflow_run` on Release) builds one E2B template per sandbox
  size from `packaging/e2b`, in parallel: `intent-node-2x4` (2 vCPU / 4 GiB),
  `intent-node-4x8` (4 vCPU / 8 GiB, the default), `intent-node-8x16` (8 vCPU /
  16 GiB) and `intent-node-16x32` (16 vCPU / 32 GiB). It tags each `<version>` and `latest`, makes it public
  (`<E2B project slug>/intent-node-<size>:<version>`), and smoke-tests the new tag
  (create a sandbox, check `intentd --version`, the tools and the size, kill it).
  E2B's Hobby plan caps sandboxes at 8 vCPU / 8 GiB, and Pro goes higher only after
  E2B support raises the project's limits
  ([billing](https://docs.e2b.dev/billing.md)), so `8x16` and `16x32` need Pro with
  raised limits, for two E2B projects. Intent's publishing project (the one that owns
  `E2B_API_KEY`) needs them to build those templates: a build E2B refuses over the
  project's vCPU or memory limits is skipped with a warning (the rest of the run
  continues), so that size has no tag for the version, and the backend lists only
  sizes whose `<version>` tag exists. The `E2B_TEMPLATE_SIZES` repository variable
  (for example `2x4,4x8`) narrows what is built. A user whose own E2B project lacks the
  limits is refused by E2B when starting a big size; the backend reports that as
  `cloud-quota` (limit `plan`), never a silent downgrade. The templates download the mirrored
  `x86_64-unknown-linux-musl` archive, so they build after the mirror step. They have
  no start command: each sandbox starts its own `intentd` after create, so no daemon
  identity is snapshotted. The workflow authenticates with the `E2B_API_KEY` secret
  (an API key for Intent's publishing E2B project) and is fail-soft: without the secret it logs a warning and
  succeeds. To rebuild or backfill one version, dispatch it by hand
  (`gh workflow run e2b-template.yml --repo intent-hq/intentd -f version=X.Y.Z`; add
  `-f latest=true` to move `latest`). PRs that change `packaging/e2b` build and
  smoke-test private `pr-<n>` tags from the newest release. Sizes and pinned provider
  CLI versions live in `packaging/e2b/intent-node.mjs`.
- **Intent node container image.** After each successful Release run, intentd's
  `intent-node-image.yml` builds `ghcr.io/intent-hq/intent-node:<version>`
  (linux/amd64, one image for every size) and moves `latest`, for clouds that run
  containers (Northflank). Its Dockerfile is rendered from the same template
  definition in `packaging/e2b`, so it carries the same tools. Its default command
  idles (`sleep infinity`); the backend starts `intentd` itself. The image is
  smoke-tested (`intentd --version`, the tools, gh, no running `intentd`) before it
  is pushed with the workflow's `GITHUB_TOKEN` (`packages: write`). Fail-soft: when
  GHCR refuses the push it logs a warning and succeeds. GHCR creates the package
  private, so an organization owner makes it public once: allow public packages
  (organization **Settings → Packages → Package creation → Public**), then open the
  `intent-node` package, **Package settings → Danger Zone → Change visibility →
  Public**. A public package cannot be made private again. To rebuild or backfill a
  version, dispatch it by hand
  (`gh workflow run intent-node-image.yml --repo intent-hq/intentd -f version=X.Y.Z`;
  add `-f latest=true` to move `latest`). PRs that change `packaging/e2b` build and
  smoke-test a local `pr-<n>` image without pushing it.
- **Intent node image on Vercel.** After a GHCR push succeeds, the same job copies
  the linux/amd64 image to Vercel Container Registry for Vercel Sandbox
  (`packaging/e2b/vcr.mjs`), as `vcr.vercel.com/sutterhill/intent-images/intent-node:<version>`
  (team sutterhill, project `intent-images`). It is a registry-to-registry copy
  (`skopeo copy --preserve-digests`), so the VCR digest must equal the GHCR amd64
  digest, and the run waits (up to 20 minutes) until VCR reports the image **Ready**;
  `errored`, `unoptimized` or a timeout fails the run. Only the exact version tag is
  written: never `latest`, `alpha` or `beta`, even when the GHCR run moves `latest`.
  An existing VCR version tag is never moved or deleted (sandboxes pin by digest). A
  re-run rebuilds the GHCR image with a new digest, so a version already on VCR keeps
  its earlier build (the run warns) and only waits for it to be Ready. If that kept
  image is `errored` or `unoptimized`, the run fails with the
  `vercel vcr image delete` command to run before re-running.
  Configuration, in intent-hq/intentd **Settings → Secrets and variables → Actions**:
  - Variables `VERCEL_TEAM_ID` (`team_3FDuuIrwFJKvP0TFkb69Hd4z`) and
    `VCR_INTENT_NODE_IMAGE` (`vcr.vercel.com/sutterhill/intent-images/intent-node`).
    Without them the copy logs a warning and the run succeeds.
  - Credential, one of:
    - **`VERCEL_TOKEN` secret** (the path in use). A Vercel access token
      (**Account Settings → Tokens**) whose scope is the sutterhill team (a token
      limited to the `intent-images` project can read VCR but its pushes get HTTP
      403); the job logs
      in to `vcr.vercel.com` with the team ID as user name and calls the VCR API with
      it. When it is set it is used, and a refused token fails the run. Rotate it
      before its expiry.
    - **Vercel OIDC policy** (no stored secret), if the team can add one: a VCR OIDC
      policy (team **Settings → Build and Deployment**) with read-write Container
      Registry access to `intent-images`, matching repository `intent-hq/intentd`. To
      narrow it to the workflow, note that the step runs in the reusable
      `intent-node-image-build.yml`: the token's `workflow_ref` names the caller
      `intent-node-image.yml`, its `job_workflow_ref` names the build file. The
      release job has `id-token: write`; without `VERCEL_TOKEN`, the run exchanges its
      GitHub OIDC token for a short-lived Vercel token and revokes it at the end.
  While Vercel refuses the OIDC exchange (no policy yet) the copy also only warns.
  Once a credential works, a failed copy, digest check or Ready wait fails the run,
  and so does a refused `VERCEL_TOKEN`.
  The `intent-node` repository must be public so other teams can start sandboxes
  from it; the run warns if it is not but does not change it
  (`vercel vcr update intent-node --public --project intent-images`). To backfill a
  version, dispatch the image workflow for it as above.

### When a published daemon reaches running installs

A sitter-supervised daemon (`intentd serve`) picks up a channel publish on a
schedule that depends on its channel. The sitter re-reads the channel at every tick
and idle request, so `intentd sitter channel` switches the schedule on a running
service.

**Stable — at most one automatic check per UTC day.** The sitter records the UTC
date of its last *successful* automatic check (`last_check_at` in `state.json`) and
makes a network check only when none is recorded for today:

- **Startup** checks only when due; when it has already checked today, the
  installed version starts with no request.
- **While running**, a local tick every 50–70 min makes the check once the UTC day
  rolls over, so rollover checks spread over the first hour after midnight UTC. A
  failed check (offline, every source down) is not recorded, so the next tick
  retries.
- A newer version is **staged** and handed to the daemon through the idle-restart
  handshake: once no agent has had a turn in flight for `updates.idleGraceSeconds`
  (default 120 s), the daemon signals the sitter (`SIGUSR2`, at most every
  `updates.idleCheckIntervalMinutes`, default 60) and restarts into the staged
  version the next moment no turn is in flight. That idle request makes no
  network check unless one is due. If the staged version is still not running,
  the first tick after it has waited 24 h forces a graceful restart.

A new stable release therefore reaches a running install in two separate steps.
**Discovery** can take up to about a day: an install that checked just before a
publish does not look again until the next UTC day, and the 50–70 min tick jitter
adds up to about an hour after the rollover. **Activation** of the staged version
then happens at the next idle moment, so an idle install switches within about an
hour; a continuously busy daemon waits for the forced restart on the first tick
after the staged version has waited 24 h (up to roughly another hour). In the worst case a busy install runs the new stable release about two
days after it is published.

**Alpha and beta — unchanged.**

- **Opportunistic, idle-triggered** — once no agent has had a turn in flight for
  `updates.idleGraceSeconds` (default 120 s), the daemon asks its sitter to check
  now (`SIGUSR2`), at most every `updates.idleCheckIntervalMinutes` (default 60).
  The sitter stages any newer version and the daemon restarts into it the next
  moment no turn is in flight, so an idle install updates within about an hour of
  the publish without interrupting a running agent.
- **Forced, periodic** — the sitter's randomized 12–24 h check: it installs a newer
  version (or one already staged) and restarts the daemon whether or not a turn is
  in flight. This is the fallback for continuously busy installs and the only path
  when `checkOnIdle` is off.

On every channel, `updates.checkOnIdle=false` (live setting, no restart; see
[protocol/methods/settings.md](./protocol/methods/settings.md)) stops the daemon's
idle requests. `intentd update` (`system.requestUpdate`, "Update now") always checks
and restarts immediately, and a manual check never counts as the day's check.
Failed-start re-checks still run on every channel.

The desktop app follows the same rule for its own updates: on **stable** it checks
at startup (10 s after launch) only if no check has succeeded that UTC day, and
its hourly tick and focus/resume checks run only once the day has rolled over.
Alpha and beta keep the startup check, the hourly check, and focus/resume checks
after 4 h. "Check for updates" and channel switches always check immediately. A
failed stable check is not recorded, so the app tries again, but automatic retries
are throttled: startup, the hourly tick and focus/resume share one limit of one
failed automatic attempt per hour, so the next focus after a failure does not
necessarily retry at once. Manual checks and channel switches bypass this limit.

### Update-check statistics (`updates.intentapp.dev`)

Both the sitter and the desktop app fetch their update feeds through
`https://updates.intentapp.dev`, a separate Vercel project
([intent-hq/intent-updates](https://github.com/intent-hq/intent-updates)). It
counts the request and answers with a `302` to the same GitHub asset as before; it
never serves a manifest or a feed itself, so GitHub stays the only source of
updates.

| | Sitter (standalone intentd) | Desktop app |
|---|---|---|
| Request | `/channel/<ch>.json` → `github.com/intent-hq/intentd-releases/releases/download/channel-<ch>/<ch>.json` | `/desktop/<ch>/<feed>.yml` and the installers it lists → `github.com/intent-hq/cloudlands-releases/releases/download/<ch>/<file>` |
| `p` platform | target triple | `<platform>-<arch>` |
| `v` version | sitter version | app version |
| `src` install source | `brew`, `deb`, `script`, `windows`, `unknown` | `dmg`, `nsis`, `appimage`, `deb`, `unknown` |
| `k` trigger | `startup`, `daily`, `idle`, `manual` | `startup`, `daily`, `periodic`, `focus`, `manual`, `channel` |
| `d` daily flag | `1` while no check has *succeeded* this UTC day (from a date in `state.json`) | same (from the `lastUpdateCheckDay` local pref) |
| `w` weekly flag | `1` while no check has succeeded this UTC ISO week (weeks start Monday; `last_week` in `state.json`) | same (`lastUpdateWeek` local pref) |
| `m` monthly flag | `1` while no check has succeeded this UTC calendar month (`last_month`) | same (`lastUpdateMonth` local pref) |
| `i` install flag | `1` until the first successful check of a fresh install; never for an estimated install | same |
| `a` install age | whole UTC days since the first-seen day: `0d`, `1-7d`, `8-30d`, `31-90d`, `91-365d`, `365d+`, or `unknown` (`first_seen_day` / `first_seen_estimated`) | same (`firstSeenDay` / `firstSeenEstimated` local prefs) |
| Opt-out | `DO_NOT_TRACK=1`, `INTENTD_DISABLE_TELEMETRY=1`, or `telemetry = false` in `<data-dir>/sitter/config.toml` (re-read on every check, kept when `intentd sitter channel` rewrites the file); `INTENTD_SITTER_MANIFEST_BASE_URL` also skips the endpoint | **Settings → General → Updates → Share anonymous update statistics** (on by default, `shareUpdateStatistics` local pref), `DO_NOT_TRACK=1`, or a custom `AUTO_UPDATE_URL` |

No IDs, hostnames, usernames or paths are sent; the sitter's User-Agent is
`intentd-sitter/<ver> (<triple>)`. The service allowlists every value (anything
else is counted as `other`, and a flag is set only by exactly `1`), passes Vercel only `user-agent` and `x-forwarded-for`
so Vercel can derive the country, and never logs or stores the IP. With any opt-out
the request goes straight to GitHub.

**Weekly, monthly and new installs.** Like `d`, the stored week and month advance
only after a successful check, so a failed check is retried with the same flags (and
can be counted again). Only dates are stored locally, and none of them is sent: the
request carries just the `0`/`1` flags and the age bucket. The first-seen day is
decided once per install:

- **Fresh install:** today's date is recorded and `i=1` is sent until a check
  succeeds. The sitter treats an install as fresh when `state.json` has no
  installed version or recorded check and `<data-dir>/sitter/versions/` is empty,
  and records the date before its first endpoint request, so a failed first check
  that falls back to GitHub still leaves it fresh. The desktop app treats an install
  as fresh when there are no earlier update-check prefs and the `userData` folder
  was created during the current run.
- **Existing install (upgraded into this change):** the date is estimated from the
  creation time of the data folder (sitter: `<data-dir>/sitter`; desktop: Electron
  `userData`), falling back to the oldest file mtime in it (the sitter also looks a few
  levels into subfolders; the desktop app checks only top-level entries). It is marked
  estimated and never sends `i=1`. With no usable timestamp the age is `unknown`,
  and that result is stored so it is not estimated again.

The sitter resolves the first-seen day and advances these dates only on endpoint
checks, so an opted-out sitter stores nothing new. The desktop app resolves the
first-seen day at startup and advances the dates after any successful check,
including one made with the toggle off.

**Fallback.** Any failure of the endpoint (down, 404, slow, or an unexpected
redirect) falls back to GitHub. The endpoint records its events *before* it
returns the redirect, so a check whose GitHub fetch then fails (or that the client
retries on GitHub) may already have been counted. Counting is best effort: a
request that never reached the service, an event the service failed to record, an
opted-out install and a version older than this change are not counted:

- The sitter gives the endpoint its own 10 s timeout, then tries the existing
  `intent-hq/intentd-releases` → `intent-hq/intentd` GitHub bases.
- The desktop app retries a failed or hung check once against the GitHub feed with
  no user-visible error, then stays on GitHub for the rest of the session; a failed
  download through the endpoint also moves the session to GitHub.

**Redirect and host allowlists.**

- The sitter's endpoint client accepts a first redirect only to exactly
  `https://github.com/intent-hq/{intentd-releases,intentd}/releases/download/channel-<ch>/<ch>.json`
  for the requested channel (no query, port or userinfo), then only https hops on
  `*.githubusercontent.com`, at most 5 hops. A response that never left the endpoint
  is refused, so a compromised Vercel project cannot serve a manifest.
- The desktop app's updater session (`electron-updater` partition) cancels any
  request outside `updates.intentapp.dev/desktop/`,
  `github.com/intent-hq/cloudlands-releases/releases/download/` and
  `*.githubusercontent.com` (plus a custom `AUTO_UPDATE_URL` prefix). The macOS
  code-signature and Windows publisher checks remain the main protection.
- electron-updater attaches its persistent per-installation `.updaterId` as an
  `x-user-staging-id` header to feed requests. The app strips that header
  (case-insensitively) from every request to `updates.intentapp.dev`, including
  redirect hops back to it, so the endpoint never receives an installation ID.
  Direct GitHub requests keep it, since staged rollouts are decided locally.

**Reading the data.** Open the `updates.intentapp.dev` Vercel project →
**Analytics → Events**. The Pro plan allows two properties per event:

| Event | Properties |
|---|---|
| `intentd_update_check` / `desktop_update_check` | `platform`, `context` = `<ch>/<src>/<k>` (e.g. `stable/brew/idle`) |
| `intentd_daily_active` / `desktop_daily_active` | `platform`, `version`; fired for every request with `d=1`. The day is recorded only after a successful fetch, so an install whose checks keep failing sends `d=1` (and is counted again) on each retry that day. Treat the count as an approximation of daily active installs: retries can overcount it, and missing or opted-out telemetry undercounts it |
| `intentd_weekly_active` / `desktop_weekly_active` | `platform`, `channel`; fired for every feed request with `w=1`. Approximates weekly active installs, with the same retry and opt-out caveats as the daily count |
| `intentd_monthly_active` / `desktop_monthly_active` | `platform`, `age` (the `a` bucket); fired for every feed request with `m=1`. Approximates monthly active installs, broken down by install age |
| `intentd_install` / `desktop_install` | `platform`, `channel`; fired for every feed request with `i=1`. Counts new installs; installs that predate this change are never counted, and a fresh install whose first checks fail is counted on each retry |
| `desktop_update_download` | `platform`, `version`, parsed from the artifact name; `.blockmap` files and range continuations are redirected but not counted |

Country comes from Vercel's lookup of the forwarded IP. Only sitter and desktop versions
released after this change go through the endpoint, and the desktop app's bundled
daemon does not use the sitter, so the two sources never count the same install
twice.

### Cutting a sitter release

The sitter (`crates/intentd-sitter`, installed as `intentd`) is `dist = false`: the
daemon's cargo-dist pipeline (`release.yml`) never builds it and release-plz never tags
it. It ships through its own hand-written pipeline,
[`release-sitter.yml`](../packages/intentd/.github/workflows/release-sitter.yml)
([on GitHub](https://github.com/intent-hq/intentd/blob/main/.github/workflows/release-sitter.yml)),
triggered by a `sitter-vX.Y.Z` tag that intentd's Release-plz release job pushes
(`scripts/sitter-release-tag.py`).

- **Versioning** — the sitter keeps an independent `0.1.x` line. release-plz advances
  `crates/intentd-sitter/Cargo.toml` in the ordinary intentd Release PR whenever files
  under `crates/intentd-sitter` changed since the last daemon tag (see the
  `intentd-sitter` entry in [`release-plz.toml`](../packages/intentd/release-plz.toml)
  ([on GitHub](https://github.com/intent-hq/intentd/blob/main/release-plz.toml))),
  so no manual bump is needed for crate changes. The repo-root `scripts/install.sh` /
  `scripts/install.ps1` (republished on `sitter-latest`) are outside the crate and NOT
  detected: an installer-script-only change needs a manual
  `chore(sitter): bump intentd-sitter to X.Y.Z` PR, and then a hand-pushed tag (below).
  The workflow fails if the tag does not match the crate version.
- **Procedure** — automatic. On every push to intentd `main`, the Release-plz release
  job pushes `sitter-v<Cargo.toml version>` at the Release-PR merge that introduced that
  version when the tag is missing, so a missed run is repaired by the next push. It
  never moves a tag. A version raised outside a Release PR gets a workflow warning and
  no tag; push it by hand only when that bump is intended:

  ```bash
  cd packages/intentd && git fetch origin
  git tag sitter-v<version> <main-commit> && git push origin sitter-v<version>
  ```

  Before this, tags were pushed by hand, and releases stalled at `sitter-v0.1.24` while
  `main` reached 0.1.51 (intentd#4072's fix did not reach installs).

- **What the run does** — builds the sitter for the same 5 targets as the daemon,
  packages archives named like daemon archives, publishes a GitHub Release on the tag
  (never marked "latest"), refreshes the fixed `sitter-latest` release (archives,
  `install.sh` / `install.ps1`), builds `.deb`s, mirrors everything to
  [intent-hq/intentd-releases](https://github.com/intent-hq/intentd-releases) (skipped
  with a warning without `INTENTD_RELEASES_TOKEN`), and pushes the Homebrew formula
  to `intent-hq/homebrew-tap` (skipped on prereleases). With `sitter-latest` it also
  publishes `sitter-latest/sitter.json`, the manifest installed sitters read to update
  themselves (so, like `sitter-latest`, never for a prerelease tag); the mirror gets its
  own copy, with mirror URLs.
- **Sitter self-update** — on each update check, a sitter installed by script or direct
  download fetches `sitter.json`, verifies the archive, and replaces its own binary; the
  new sitter runs from the next service restart (intentd#4132). The binary's directory
  must be writable by the service user: otherwise the check is skipped without a log
  line (`install.sh` always picks a writable directory; a binary copied by hand into a
  root-owned one never updates). Homebrew and `.deb` installs only log the upgrade
  command, and dev builds are skipped. Opt out with
  `INTENTD_SITTER_SELF_UPDATE=0` or `self_update = false` in the sitter config. Sitters
  older than this feature still need one reinstall (`install.sh` one-liner, `brew
  upgrade`, `.deb`), and every install needs a restart: until then, daemon work that
  needs a newer sitter — e.g. the idle-triggered handshake above, which requires the
  sitter to advertise the capability — is inert. Incident: the sitter changes merged in
  intentd #1920 were assumed covered by the last sitter release (`sitter-v0.1.8`, cut
  before them), and `sitter-v0.1.14` had to be cut afterwards.
- **Has a sitter change shipped?** — for an intentd commit touching
  `crates/intentd-sitter/` or `scripts/install.*`, `scripts/shipped-in.sh intentd <sha>`
  also requires a `sitter-v` tag that carries it, whose Release sitter run succeeded
  (the run creates the release before it uploads assets and refreshes `sitter-latest`),
  and whose `intent-hq/intentd-releases` mirror has assets (the run skips the mirror
  without `INTENTD_RELEASES_TOKEN`), and prints it as `sitterVersion=`. A commit touching only those paths needs no
  cloudlands-fe alpha. Workspace dependency bumps (root `Cargo.toml` / `Cargo.lock`)
  change the sitter binary too but are not detected.
- **Is a sitter release pending?** — a non-empty
  `git log sitter-v<last>..origin/main -- crates/intentd-sitter scripts/install.sh scripts/install.ps1`
  (ignoring `chore: release` commits) means unreleased sitter work.

## cloudlands-fe

- The intentd sidecar version is pinned in `intentd.version` at the cloudlands-fe repo
  root (`packages/cloudlands-fe/` in this monorepo). The pin advances automatically
  and event-driven: `auto-pin-intentd.yml` runs on the `intentd-alpha-published`
  repository_dispatch from intentd (so the pin bumps minutes after an alpha
  publishes), with an hourly cron at :15 as the backstop when the dispatch is missed.
  Each run follows the intentd alpha channel and lands the bump via a rolling PR.
  In normal day-to-day operations everyone relies on this automated train (intentd
  alpha publish → dispatch → auto pin bump → chained fe cut; crons as backstop) and
  manual pin-bump PRs are not filed. A manual pin bump is the **emergency release**
  path, used when an intentd fix must ship immediately rather than waiting on the
  event chain / cron retries: the operator lands the fix in intentd, cuts the intentd
  release, then immediately pin-bumps `intentd.version` in cloudlands-fe via a manual
  PR (verify with `node scripts/fetch-sidecar.cjs` from that directory) and cuts the
  cloudlands-fe release.
- release-please maintains a release PR. Merging it cuts the tag and `release-alpha.yml`
  publishes to `intent-hq/cloudlands-releases`. All release assets — installers,
  update feeds, and `release-manifest.json` — live **only** on the
  [intent-hq/cloudlands-releases](https://github.com/intent-hq/cloudlands-releases)
  distribution repo (same `vX.Y.Z` tag); the release on the `cloudlands-fe` source
  repo carries the changelog but **no assets**. Anything polling for release assets
  (e.g. checking `intentdVersion` in `release-manifest.json`) must query the
  distribution repo, not the source repo. (intentd differs: cargo-dist publishes
  daemon archives to the source repo's releases, and its channel manifests are
  dual-published — see the intentd section above.)
- The Release PR merge is automated by `auto-cut-alpha.yml`, which triggers
  on **any push to main**, including frontend changes and the pin-bump squash merge
  made with `RELEASE_PAT`. The cut's own `chore(release):` merge push skips the job.
  A ten-minute cron (`*/10 * * * *`) retries deferred or missed attempts. Every
  run type (push, cron, and manual dispatch) evaluates readiness once and exits
  if it is not ready, without sleeping or polling. No open Release PR means no
  cut; release-please owns the PR for unshipped releasable changes. Pushes with
  releasable changes require a refreshed Release PR head, and a push touching
  `intentd.version` requires that head to carry the pushed pin. Scheduled retries
  require the Release PR pin to match current main and its head to be at least
  as recent as the newest unshipped releasable commit. The latter check scans
  every page of the latest-release-to-main comparison, so later docs or CI
  commits do not hide a pending release-worthy change. Manual-dispatch and
  lookup-failure policies remain unchanged. A deferred run leaves the next
  attempt to a later push or cron tick. GitHub scheduling, queue
  backlog, readiness, and the subsequent alpha build and publication still
  determine when binaries ship; the ten-minute schedule is an attempt cadence.
- All automated push and cron runs defer when the latest frontend `vX.Y.Z` tag
  is less than 60 minutes old, including automated sidecar-pin updates. Pin
  advances do not bypass this hourly floor. At 60 minutes the cut is eligible
  only if the remaining readiness guards pass. Immediately before merge, the
  workflow reads the latest tag again and defers if it changed during the run.
  Existing tag/date lookup fail-open behavior remains unchanged. An explicit
  `workflow_dispatch` retains the manual throttle bypass; it does not bypass
  the Release PR readiness checks.
- All cut attempts share the `auto-cut-alpha` concurrency group with
  `cancel-in-progress: false` and `queue: max`: one runs at a time, and later
  ordinary pushes retain pending pin attempts. GitHub allows at most 100 pending
  runs and cancels additional arrivals when the queue is full; a backlog can delay
  a cut, and the ten-minute cron remains the fallback. See
  [GitHub concurrency controls](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).
- Every attempt preserves the existing dependency and readiness checks:
  in-flight intentd builds, backend freshness, open pin-bump PRs, `hold-release`,
  Release PR identity and pin/head freshness, draft and mergeability checks,
  CI Gate on the current head, and unresolved review threads with human
  participation. An open pin-bump PR (branch
  `auto/intentd-pin`) defers the cut — the pin must land first so the alpha carries
  the new sidecar, and its merge push then chains into a cut. In-flight guardrail: when
  `intent-hq/intentd` has a semver tag newer than the published alpha manifest and
  the tag is younger than 90 minutes (an intentd release build is running and a pin
  bump is imminent), the cut defers instead of shipping a stale-sidecar alpha; a
  finished, unsuccessful `v-release.yml` run for the tag ends the deferral at once,
  the age bound covers an unreadable run, and the
  check fails open on any lookup error (missing `INTENTD_READ_PAT`, unreachable
  manifest, unreadable tags) so an unreadable intentd never blocks fe releases.
  BE-dependency freshness guardrail (intent-hq/monorepo#2985): the intentd-first
  rule orders merges, not releases, so an fe commit can merge after its intentd
  counterpart and still ship in an alpha whose pinned sidecar predates that BE
  work. Before merging, the cut resolves the pin from `intentd.version` on fe
  main and compares `v<pin>...main` on `intent-hq/intentd`: when intentd main has
  no commits after the pinned tag (the expected common case, one cheap API
  comparison) the cut proceeds unrestricted. When intentd main is ahead and the
  cut would ship fe commits merged after that tag was cut, time overlap alone is
  not treated as a dependency (both repos merge all day, so it held fe alphas for
  hours on 2026-11-09). cloudlands-fe's `intentd-skew-evidence.mjs` helper defers only on
  evidence: a fresh fe commit or its PR body names an intentd PR that is merged,
  missing from the pinned tag, and changes runtime files (Markdown, docs, tests
  and CI do not count); or a fresh fe commit adds a quoted, non-test use of an
  intentd method or event (`method_catalog.txt` / `event_types.json` goldens)
  that the pin lacks. The
  defer notice names the fe and intentd PRs, and the next intentd alpha's
  pin-bump push or a later cron tick re-evaluates readiness. Unreadable evidence
  keeps the deferral. An fe change that reads a new field of an existing method
  is caught only when its PR names the companion intentd PR.
  A confirmed release-plz no-op also exempts this freshness deferral
  (intent-hq/intent#6045): the latest
  `release-plz.yml` main-push run must succeed for the **exact current intentd
  main SHA**, with a successful job named
  `Release-plz no release needed: <baseline-tag>@<baseline-commit-sha>` in its
  latest attempt. The producer emits that job only after the real release-pr
  action succeeds with `prs: []` and resolves the checked-out daemon package
  version to an existing ancestor release tag. The consumer requires no open
  same-repository `release-plz-*` PR and both baseline tag and commit to match
  the sidecar pin on fe main; it rechecks run, PR, tag, pin, and main identities
  before accepting proof. An absent or manually closed PR alone is insufficient.
  Pending, failed, skipped, stale, malformed, or unreadable proof retains the
  existing deferral, as do newer releases not yet pinned and release merges
  awaiting their tag. This exemption does not bypass in-flight builds, pin-bump
  PRs, holds, CI, review, or throttle guards. `workflow_dispatch` retains its
  explicit freshness override. Automation commits (the sidecar pin-bump itself,
  `chore(release):` merges) remain exempt, and the original pin, tag, comparison,
  and frontend-commit lookups still fail open — only reads of the no-op proof
  and the dependency evidence fail closed for their exemptions. Public intentd reads
  use the existing token permissions; no new secret is needed.
- Stable: dispatch `release-stable.yml` with the `version` input. The same beta-first
  guard applies: the workflow checks the current beta channel version (the `beta`
  release's `latest-mac.yml` feed on `intent-hq/cloudlands-releases`) is >= the
  promoted version — beta can never be behind stable — and fails fast before any
  channel asset is downloaded or uploaded: a missing/unparseable beta feed or a beta
  version behind the promoted one aborts while the live stable channel is still
  untouched (same caveat as intentd: the guard enforces the beta-not-behind
  invariant, not that the promoted version itself ever occupied beta). The optional
  `skip_beta_check` boolean dispatch input (default `false`) bypasses the guard for
  emergencies, logged as a warning. After the stable feed is verified, propose the
  website release notes PR on `intent-hq/intentapp.dev` for human review (see
  [fe/RELEASING.md § Promoting to Stable](./fe/RELEASING.md#promoting-to-stable)).
- npm package: `publish-intent-web.yml` publishes `@intent-hq/web` (the standalone
  browser server) at the cloudlands-fe version after each successful tag-push
  Release Alpha, under the `alpha` dist-tag (a publish never sets `beta` or
  `latest`). After a successful Promote Beta / Release Stable, its `sync-channel`
  job moves `beta` / `latest` to the version the beta / stable feed on
  `intent-hq/cloudlands-releases` serves, so each dist-tag follows its channel
  (`latest` = stable). No dist-tag moves backwards, so `latest` stays on the
  first published alpha until stable serves a newer version. `make release-status`
  shows each tag behind, ahead of or missing from its channel (a package not on
  npm yet is its own state, not an error). Verify with
  `npm view @intent-hq/web dist-tags --json`. If `beta` or `latest` lags, sync it
  by hand with
  `gh workflow run publish-intent-web.yml --repo intent-hq/cloudlands-fe -f channel=<beta|stable>`.
  If `alpha` lags (a publish failed or was skipped), publish the tag again with
  `gh workflow run publish-intent-web.yml --repo intent-hq/cloudlands-fe -f tag=v<version>`.
  If npm rejects the move (the trusted publisher's dist-tag permission, announced
  as ["Allow npm dist-tag"](https://github.blog/changelog/2026-09-30-opt-in-dist-tag-permissions-for-npm-trusted-publishing),
  is off), an `@intent-hq` npm owner runs
  `npm dist-tag add @intent-hq/web@<version> <beta|latest>`. Setup and the full
  dist-tag model:
  [cloudlands-fe docs/intent-web-package.md](https://github.com/intent-hq/cloudlands-fe/blob/main/docs/intent-web-package.md).

## Release notifier

- Both component repos run `scripts/notify-fixed-issues.sh` from their release (tag
  build) workflows only — promotion workflows post nothing. Each release scans for
  `intent-hq/intent#N` / full issue URL references (commit messages plus
  squash-merged PR bodies, resolved via the `(#N)` subject suffix): intentd scans its
  released tag range; cloudlands-fe scans its own range plus the bundled intentd
  delta `v{prev pin}..v{new pin}`, so an fe release that merely bumps the sidecar
  still comments on intentd-fixed issues.
- Comments never name a channel and there are no beta/stable promotion comments.
  Promotions are announced only in the community Discord, by cloudlands-fe's
  `announce-promotion.yml` after each successful Promote Beta or Release Stable run
  (see [fe/RELEASING.md § Discord announcements](./fe/RELEASING.md#discord-announcements)).
  intentd posts "This fix is included in intentd vX.Y.Z."; cloudlands-fe posts
  "This fix is included in cloudlands-fe vX.Y.Z (bundles intentd vA.B.C)."
- Completeness gate ("stay silent until complete"): the range scan is only a cheap
  pre-filter that nominates candidates; the gate decides. A comment is posted only
  when **both** hold: (1) at least one PR linked to the issue via a GitHub closing
  keyword (`Fixes intent-hq/intent#N` — what `closedByPullRequestsReferences`
  reports) is merged and contained in the release, no in-scope linked fix PR is
  still open, and every merged in-scope linked fix PR is contained (linked PRs that
  were closed without merging are abandoned and ignored); and (2) the issue is
  closed at release time. A PR or commit that merely *mentions* the issue is not
  evidence of a fix — the notifier stays silent on mention-only references, and an
  open issue never gets a comment even when a linked PR is delivered. The gates
  differ in scope: intentd's gate is component-scoped — it checks only
  intentd-linked fix PRs against the released intentd tag (an intentd release still
  comments while an fe-side fix PR is open); cloudlands-fe's gate is cross-repo — fe
  PRs must be contained in the fe tag AND intentd PRs in the bundled intentd tag,
  making the fe comment the user-facing availability signal. Any in-scope open or
  not-yet-contained linked fix PR → skip; a later release whose scan re-references
  the issue picks it up. When completeness cannot be determined (API error, token
  cannot see a repo), the notifier skips with a warning rather than post a
  possibly-false claim.
- How to link a multi-PR fix: put `Fixes intent-hq/intent#N` on **every** PR of the fix
  (intentd and cloudlands-fe alike). GitHub auto-closes the issue when the first PR
  merges; that early close is expected, because the completeness gate above holds the
  cloudlands-fe comment — the user-facing signal — until every linked fix PR is merged
  and contained (the component-scoped intentd notifier may comment earlier, as the gate
  bullet describes). Do not downgrade the other PRs to `Refs` / `Part of` to avoid the
  early close: mention-only references are invisible to the gate. All-mention-only
  linkage → no auto-close and no comment at all
  ([intent-hq/intent#5383](https://github.com/intent-hq/intent/issues/5383)); mixed
  linkage (one `Fixes`, one `Refs`) → the gate cannot account for the unlinked PR and
  may post the comment before the fix has fully shipped.
- Comments embed a hidden per-component/version marker, so tag rebuilds and workflow
  re-runs never double-post. `--dry-run` prints intended comments without posting.
- Posting uses the `MONOREPO_ISSUES_TOKEN` secret (issues:write on
  `intent-hq/intent` plus pull-requests:read on `intent-hq/intentd` and
  `intent-hq/cloudlands-fe` — the PR reads power the completeness gate) in both
  component repos. Notifier steps are fail-soft (`continue-on-error`; skipped with a
  warning when the secret is absent) — they never block a release.

## Submodule pin auto-bump

`auto-bump-submodules.yml` detects submodule tips ahead of the recorded pins and lands
the bump via a single rolling PR on `auto/submodule-bump` with auto-merge armed; repeat
runs update that PR instead of opening new ones. Each submodule repo triggers it via
`repository_dispatch` (`submodule-update`) on push to its `main`, using the
`MONOREPO_DISPATCH_TOKEN` secret stored in each submodule repo (a fine-grained PAT with
contents:write on `intent-hq/intent`). Monorepo `main` pushes that change submodule
gitlinks trigger a continuation to pick up deferred tips after a queued bump merges. A
cron run every 30 minutes is the backstop and picks up Android changes.
`workflow_dispatch` handles urgent bumps.

The workflow authenticates with `SUBMODULE_BUMP_TOKEN` — a fine-grained PAT with
contents:read on `intent-hq/intentd`, `intent-hq/cloudlands-fe`, `intent-hq/ios`,
`intent-hq/intent-apps`, and `intent-hq/intent-os`,
plus contents:write and pull-requests:write on `intent-hq/intent`. Like
`MONOREPO_DISPATCH_TOKEN`, `INTENTD_RELEASES_TOKEN` and `MONOREPO_ISSUES_TOKEN`, it is
fail-soft: when the secret is absent the step logs a warning and exits successfully (the
cron backstop still advances the pins when dispatch is skipped). The private
`packages/ios` submodule is best-effort — if its tip cannot be read, it is skipped with
a warning and never fails the run. The public `packages/intent-apps` and `packages/intent-os`
submodules are not best-effort: an unreadable tip fails the run like intentd. Neither is
part of the cloudlands-fe release train, so their pin bumps ship nothing to a channel.

## Coordinated Release Ordering

The pipeline is event-chained, with cron retries as backstops: intentd release PR
merge → tag + cargo-dist build → alpha manifest publish →
`intentd-alpha-published` dispatch → cloudlands-fe pin bump
(`auto-pin-intentd.yml`) → pin push to `main` → chained cloudlands-fe cut
(`auto-cut-alpha.yml` push trigger) → `@intent-hq/web` npm publish under `alpha`
(`publish-intent-web.yml`) → promote each component's beta and stable (the fe
promotions also move the npm `beta` / `latest` dist-tags) → monorepo
pins advance automatically via the auto-bump workflow (no manual bump PR). Every
link is fail-soft: when one is missing (e.g. `FE_DISPATCH_TOKEN` unset on intentd),
the crons (hourly at :15 for pin bumps, every ten minutes for frontend cut
attempts) retry, with automated cuts still subject to the hourly floor. A
cloudlands-fe stable promotion is followed by a website release notes PR on
`intent-hq/intentapp.dev`, proposed for human review and outside the pipeline (see
[fe/RELEASING.md § Promoting to Stable](./fe/RELEASING.md#promoting-to-stable)).

## Prerelease retention

The shared command, [`scripts/cleanup_prereleases.py`](../scripts/cleanup_prereleases.py),
removes older GitHub **release records and their assets**, preserving Git tags.
Each component owns `.github/workflows/cleanup-prereleases.yml` in its source
repository and cleans its source/mirror pair. There is no monorepo cleanup schedule.

### Policy and protected downloads

The fixed policy keeps every versioned prerelease published within the last
**30 days**, including the boundary, and at least the **newest 20 prereleases per
repository**, ordered by `published_at` (release ID breaks ties). GitHub's
`prerelease` flag determines eligibility, not a version suffix. Stable releases,
drafts, rolling channels, `sitter-*` releases and unrecognized tags are retained.
A version retained by the age/count policy or stable/draft metadata in either
source or mirror protects its counterpart too.

Protection also includes daemon channel manifests, frontend platform update
feeds, the daemon pin on frontend `main`, and daemon pins referenced by **every
extant frontend release record**, even frontend records eligible for deletion.
Channel references protect both source and mirror. Modern frontend manifests use
`intentdVersion`; when a release has no manifest, its source tag resolves to an
immutable commit whose `intentd.version` is read. Historical source-built frontend
releases are accepted only through the script's reviewed exact release/build
commit and workflow-blob identities; legacy `intentdSha` manifests also require
verified daemon commit metadata. A missing pin, unknown legacy identity or
malformed manifest is not permission to ignore a dependency. Retained Git tags
without release records are not enumerated as live dependencies.

Both `latest-mac.yml` and `latest-arm64-mac.yml` protect their independently
referenced immutable frontend versions and daemon dependencies. The ARM feed is
optional for older releases; an existing channel must still have the legacy Mac
feed. Only the exact two-key empty legacy sentinel described above has no release
dependency. Extra sentinel fields, unknown versions whose dependencies cannot be
resolved, and failed feed reads abort cleanup before deletion. Every feed must
match the supported electron-builder block mapping: scalar metadata and a `files`
list of scalar mappings (or the older `path`/`sha512` pair). Duplicate keys,
aliases, multiple documents, invalid controls and unsupported fields/shapes abort
cleanup. Local asset names are accepted; absolute `files[].url` and `path` values
must point to the same immutable frontend release version the feed declares.
Path/checksum metadata must agree with its file entry. The dependency-free parser
is deliberately limited to the emitted format; changes to that format require
new compatibility fixtures before cleanup can accept them.
Quoted strings and numeric scalars retain their types: download references must
be strings, sizes positive integers, and `stagingPercentage` a number from 0 to
100. Supported optional metadata includes single-line `releaseName`, `releaseNotes`
and `minimumSystemVersion` strings, root/file `sha2`, and file `blockMapSize`.
Multiline/structured notes and other unsupported YAML forms stop cleanup until
explicitly covered by compatibility tests.

`--max-delete` defaults to **20 release deletion attempts per invocation across
the selected pair**, not 20 versions per repository. This batch limit is separate
from the newest-20 retention floor; deleting source and mirror records consumes
two attempts. Preview lists all candidates regardless of this limit. Later runs
replan from live data and work through deferred candidates. The 30-day/newest-20
policy is not a CLI or workflow input; changing it requires a reviewed code change.

### Schedules and writer exclusion

| Source workflow repository | Daily UTC schedule | Deletion scope | Shared concurrency group |
| --- | --- | --- | --- |
| `intent-hq/cloudlands-fe` | `17 2 * * *` (02:17) | `cloudlands-fe`, `cloudlands-releases` | `cloudlands-release` |
| `intent-hq/intentd` | `17 3 * * *` (03:17) | `intentd`, `intentd-releases` | `intentd-release-writers` |

The earlier frontend run can release unused daemon pins sooner; correctness does
not depend on schedule order or punctual execution. Both workflows run only in
their canonical source repository on `refs/heads/main`; manual tag/feature-branch
dispatches skip cleanup. Manual dispatch has a `mode` choice that defaults to
`preview`. Schedules also preview until repository variable
`PRERELEASE_CLEANUP_ENABLED` is exactly `true`, then schedules apply. Manual
`mode=apply` is refused until that same activation variable is true.

Both groups use `cancel-in-progress: false` and `queue: max`. GitHub permits up to
100 pending jobs/runs per group and cancels overflow; monitor queue depth and
cancelled publishers. Queue order follows arrival at the concurrency group, not
necessarily dispatch order. See [GitHub concurrency controls](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).

The lock spans inventory, protection discovery, rechecks and deletion. Daemon
`v-release.yml` holds it from dist planning through source/mirror and alpha
publication; `publish-channel-manifest.yml` inherits its caller's lock and must
not reacquire it. `mirror-release.yml`, `promote-beta.yml` and
`promote-stable.yml` hold the same group for their entire workflows. PR-only dist
plans have separate run-specific groups. After `dist generate`, run daemon
`python3 scripts/configure-release-concurrency.py` to restore the generated
workflow's lock, then `python3 scripts/configure-runner-routing.py` to restore
self-hosted-first routing. Daemon CI tests both contracts. Sitter publication only writes
excluded sitter releases and is outside this daemon-version lock.

Frontend `release-alpha.yml`, `promote-beta.yml`, `release-stable.yml` and
`release-please.yml` share the frontend group with cleanup. Including
release-please protects source release creation as well as mirror publishing.
There is no nested acquisition. The shared command's Actions/repository checks
are misuse guards, not proof of lock ownership; use the component workflows for
apply, never a stand-alone process with spoofed Actions variables.

These locks are repository-local. Before each daemon deletion the command
rereads frontend release inventories and the current main pin; changed inventory
stops the batch. Preserving all extant frontend dependencies also covers their
concurrent promotions. **Arbitrary future frontend repins or builds targeting an
old daemon are outside the guarantee**, including a new cross-repository pin
change after the last recheck. There is no cross-repository transaction. Coordinate
such repins with cleanup and verify the required assets still exist first.

### Credentials

Set a dedicated `PRERELEASE_CLEANUP_TOKEN` secret in each component repository.
Both wrappers use it for authenticated `gh` reads/deletes and the pinned
`intent-hq/intent` checkout, with `persist-credentials: false` and no submodule
checkout. There is no fallback to `GITHUB_TOKEN`. Required **effective** access:

| Component credential | Contents read/write | Contents read |
| --- | --- | --- |
| Daemon cleanup | `intent-hq/intentd`, `intent-hq/intentd-releases` | `intent-hq/cloudlands-fe`, `intent-hq/cloudlands-releases`, `intent-hq/intent` |
| Frontend cleanup | `intent-hq/cloudlands-fe`, `intent-hq/cloudlands-releases` | `intent-hq/intentd`, `intent-hq/intentd-releases`, `intent-hq/intent` |

Each invocation reads protection data from all four release repositories even
when it only deletes from one pair. Read access includes releases/assets, Git
tags/commits, workflow file contents used for historical provenance, and frontend
pins. Metadata read is implicit; no Actions, Issues, Pull requests or Workflows
write permission is needed. Missing credentials visibly fail the workflow;
denied/incomplete reads stop the script without a destructive plan.

A fine-grained PAT has **one repository permission set for all selected
repositories**; it cannot assign Contents write to two selected repositories and
Contents read to the other three. Use a dedicated identity whose underlying
repository grants limit write access to its component pair and permit reads on
the other repositories; the token cannot exceed that identity's grants. Selecting
all five repositories with Contents write on an identity that can write all five
grants broader access than this table requires. Do not describe that token as
read-only on the other three, or grant monorepo/opposite-component writes merely
to enable cleanup. Repository selection, identity grants, expiration and any
organization approval must be reviewed together. See [GitHub token permissions](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
and [REST permission requirements](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens).

### Deployment and activation

1. Obtain human permission and merge the monorepo script/tests/docs PR first.
2. Replace the temporary validation SHA in **both** component cleanup wrappers
   with the final merged monorepo commit SHA. Rerun checks and review that affected
   delta. Obtain separate human authorization for each component PR merge; do not
   deploy a dependency on an unmerged monorepo branch commit. Normal automation
   advances monorepo submodule pins afterward.
3. Merge all component writer-lock changes while activation remains unset. Drain
   every running or queued publisher, mirror, promotion and cleanup run using
   older workflow definitions. Old-tag runs and reruns retain old definitions:
   **do not rerun pre-lock revisions after activation**. Frontend old-tag rebuilds
   can dispatch `release-alpha.yml` from `main` with its `tag` input. Any other old
   revision requires an explicitly coordinated maintenance window with cleanup
   disabled and drained; retaining the Git tag alone does not make a rerun safe.
4. Provision the reviewed credentials, dispatch a preview on `main` for each
   component, and inspect its audit and permission failures before enabling
   deletion. For example:

   ```bash
   gh workflow run cleanup-prereleases.yml --repo intent-hq/cloudlands-fe --ref main -f mode=preview
   gh workflow run cleanup-prereleases.yml --repo intent-hq/intentd --ref main -f mode=preview
   ```

5. Only after the old writers drain and an operator approves the preview, set
   `PRERELEASE_CLEANUP_ENABLED=true` separately in each source repository. Subsequent
   schedules apply; explicit manual `mode=apply` is now permitted on `main` under
   the same lock. Monitor initial batches and queued publishers.

### Audit, API cost and recovery

For read-only local inspection, use `python3 -S -B scripts/cleanup_prereleases.py`
(all four repositories) or add `--component intentd` / `--component cloudlands-fe`.
Python 3.11+ and authenticated `gh` are sufficient. `--component all --apply` is
rejected. CI and `make test-scripts` run offline unit and mocked functional tests;
they do not need cleanup credentials or contact live release APIs.

Daemon runs upload `cleanup-report.json` as
`intentd-prerelease-cleanup-<run_id>-<run_attempt>`; frontend runs upload
`cleanup-audit.json` as `prerelease-cleanup-<run_id>-<run_attempt>`. Both artifact
retentions are 30 days. Control/checkout failures can occur before an audit file
exists; inspect the failed step logs in that case. JSON `releases` rows identify
repository, release ID, tag, planned action and retention reasons. `action=delete`
is a candidate, not evidence of deletion. Apply adds `outcomes`: `deleted`,
`already-removed` (confirmed absent), `retained-on-recheck`, or `failed`, plus the
number `deferred`. `source_built_frontend` lists validated historical exceptions.
Exit 0 and `ok=true` mean that invocation succeeded, not that every candidate was
deleted; exit 1 indicates a failed read or partial apply, and exit 2 invalid CLI
use. Apply also flushes per-attempt JSON to stderr, including `deleting` before
the request. If interrupted, consult these logs: a pending/uncertain request is
not proof of either success or failure, and prior deletions are not rolled back.

Reads paginate completely and fail closed on malformed data or errors. A GET or
DELETE 404 counts as absence only after a successful authorized inventory proves
the release ID absent. API failures, including rate limits, stop without retry;
recheck credentials/quota and rerun later to replan. There is no automatic quota
reservation or wait-for-reset loop. Preview itself can consume substantial quota:
the offline 1,600-record fixture uses 1,122 `gh` requests for planning plus a
20-attempt daemon apply batch (400 manifest reads; test ceiling 1,150 requests).
This is a regression budget for that fixture, not a production upper bound.
Immutable pin/asset caching reduces repeated reads, but rolling assets and
frontend inventories are refreshed. Avoid overlapping full previews on the same
credential; inspect `gh api rate_limit` and wait for reset after exhaustion.

Clear or set `PRERELEASE_CLEANUP_ENABLED=false` to return future schedules to
preview and reject future manual applies; disabling the cleanup workflow stops
future scheduled runs. These controls do not stop a job that already selected
apply. Inspect running and queued cleanup runs and cancel/drain them if needed
before maintenance or reverting writer locks. Cancelling can leave a partial
batch; use the audit and a new preview to reconcile it. Never remove exclusion
while cleanup can still run. Reverting code, disabling cleanup or keeping Git
tags **cannot restore deleted binaries or release records**. Recovery requires
separately republishing known artifacts or rebuilding through a coordinated
workflow, and release IDs/metadata may differ. Old direct asset URLs and future
promotions of deleted prereleases are not preserved by this retention policy.

## Gotchas

- release-please does **not** refresh the release PR for `chore` commits (their changelog
  sections are hidden), so a sidecar pin bump never appears in the release PR
  diff/changelog. The tag is cut on the merge commit whose tree contains the pin; the
  authoritative check is `intentdVersion` in the published release's
  `release-manifest.json` on the
  [intent-hq/cloudlands-releases](https://github.com/intent-hq/cloudlands-releases)
  distribution repo (same tag) — cloudlands-fe source-repo releases carry no assets.
  `scripts/shipped-in.sh intentd <sha>` (`make shipped-in`) performs this lookup and
  prints the first cloudlands-releases tag whose pin carries the commit; given several
  `<component> <sha>` pairs (`make shipped-in PAIRS="intentd:<sha> cloudlands-fe:<sha>"`)
  it prints the first tag carrying all of them. It exits 3 while a commit is uncarried,
  4 on a transient GitHub failure, and 5 when a human must act on the workflow run
  named on stderr: intentd's Release-plz run for main HEAD failed, intentd's
  Release (cargo-dist, `v-release.yml`) run for the newest tag failed while that
  tag carries an uncarried commit, or the
  active cloudlands-fe Release Alpha run has a job queued longer than 30 min
  (`SHIPPED_IN_STALL_MINUTES` overrides the threshold; `0` disables the probe).
  A failed Release-plz job asks for a re-run unless the same final log error also
  failed it on an earlier main commit (consecutive failed runs, back to the last
  success; timeouts, cancellations and network errors never count): then stderr says a
  re-run will not help, names the first failing run and lists open intentd PRs that
  name a failing run, or mention release-plz and were opened since the failures began.
  A failed Release run follows the same rule across tags (open PRs that mention
  cargo-dist or the Release workflow are listed instead). It
  exits 6 when every uncarried pair is an intentd commit on main that release-plz's
  "Release-plz no release needed" job confirms changed no package since the tag
  stderr names: it rides the next intentd release (a pending cloudlands-fe pair keeps
  exit 3, with a note). Release-plz decides by
  package files, not commit type — test-only ranges have shipped (v0.11.59).
- Commits merged after the release PR was cut ride the next release PR (e.g. intentd#517
  landed via follow-up release PR intentd#520).

## CI runner routing

intent, intentd and cloudlands-fe are public, so GitHub's standard runners are free
there. Jobs that ask for a free standard label (`ubuntu-22.04`, `ubuntu-24.04`,
`ubuntu-latest`, `ubuntu-24.04-arm`, `windows-2022`, `windows-2025`) always run on
GitHub. Jobs that ask for a paid label prefer a compatible self-hosted runner and
burst to [WarpBuild](./GITHUB_RUNNERS.md#burst-to-warpbuild) when none is free.

All three repositories run the same probe: each has a reusable `runner-route.yml`,
and the route jobs in intentd's `ci.yml` and cloudlands-fe's `intent-pr.yml` are
inline copies (`runner-policy.test.cjs` keeps them identical). The probe runs on
GitHub-hosted `ubuntu-24.04` without checkout, so it stays available during a
self-hosted outage. intentd and cloudlands-fe pull requests also run intent's probe
through `consumer-checks.yml`. Jobs read one of three outputs, keyed by the
GitHub label they would otherwise ask for:

| Output | Gives | Used by |
|---|---|---|
| `slots[key]` | a self-hosted slot for listed jobs while the pool has one free, else the burst runner | pooled jobs that start together (`slot_jobs`) |
| `runners[label]` | the self-hosted fleet while it has room, else the burst runner | other routed jobs and matrices |
| `cloud[label]` | the burst runner only, never self-hosted | jobs that need sudo or Docker, and cloudlands-fe's Mac/Windows and release-signing jobs |

The burst runner for a paid label is its WarpBuild equivalent (`gh-linux-8x` →
`warp-ubuntu-2404-x64-8x`, `gh-linux-16x` → `-16x`, `gh-linux-arm64-8x` →
`warp-ubuntu-2404-arm64-8x`, `gh-windows-8x` → `warp-windows-2022-x64-8x`,
`gh-windows-16x` → `warp-windows-2022-x64-16x`, `macos-26-xlarge` →
`warp-macos-26-arm64-6x`, `macos-15-xlarge` → `warp-macos-15-arm64-6x`).
GitHub's larger runners are off, so there is no GitHub fallback: fork pull requests
get the free standard runner of the same OS, a WarpBuild platform with a job queued
over 10 minutes only logs a warning, and a job that runs after a failed route job
falls back to the WarpBuild label. cloudlands-fe's signed desktop Mac builds keep `macos-15-xlarge` as their
key (not `macos-26-xlarge`), because electron-builder's keychain step fails on
macOS 26 images.

The self-hosted Linux x64 fleet is pools of runner slots on the cache box and on
runner-only hosts ([GITHUB_RUNNERS.md](./GITHUB_RUNNERS.md)), all
unprivileged ephemeral containers (no sudo, no Docker socket):

| Pool | Labels | Slots | Takes jobs that ask for |
|---|---|---|---|
| heavy | `[self-hosted, linux, x64, intent-cache]` | 2 by default (`CI_LINUX_HEAVY_SLOTS`), 8 CPUs each | `gh-linux-8x`, `gh-linux-16x` |
| xl | `[self-hosted, linux, x64, intent-cache-xl]` | 0 by default (`CI_LINUX_XL_SLOTS`), 16 CPUs each | `gh-linux-16x` only |

No host runs `intent-cache-small` slots any more; free jobs run on GitHub.
A job asks for a larger-runner label when it compiles Rust or its recent median
duration is over about 5 minutes; that cut-off is a tunable choice. No other
self-hosted Linux runner carries these labels. Jobs that need sudo, Docker, or more
than a slot offers read `cloud`, and the policy tests list each with its reason.

The shared probe checks online runners and paginated queued/running jobs across all
three repositories. Each Linux pool bursts once its queued plus running jobs reach
the smaller of its slot count (the organization or repository variables
`CI_LINUX_HEAVY_SLOTS`, `CI_LINUX_XL_SLOTS` and `CI_LINUX_BIGMEM_SLOTS`, defaults
2, 0 and 0; raise them when slots are added) and its online slot count. A
`gh-linux-16x` job takes a free xl slot first, then a free `intent-cache-bigmem`
heavy slot (30 GB or more), then bursts; a `gh-linux-8x` job takes any heavy slot
and never an xl slot. Other platforms require explicitly idle runners with room for queued demand.
Queued jobs older than 15 minutes, missing compatible runners, unreadable capacity
(including sibling queues), or [maintenance overrides](#maintenance-overrides)
select the burst runner; each platform logs its reason. An unreadable queue keeps
WarpBuild as the burst runner. Fork PRs never select persistent runners or WarpBuild.

`CI_QUEUE_READ_TOKEN` needs organization Self-hosted runners read and Actions read
on all three repositories. The probe falls back to repository runner listing if
organization listing fails, and to burst runners when it cannot establish capacity. Keep
matching organization runner groups accessible to all three repositories; the
label probe does not prove group access. Reusable callers explicitly pass the
queue token and Actions read permission through each level. A probe-runner outage
can still fail routing itself; affected workflows require a rerun.

Infrastructure exceptions are mechanically allowlisted: routing probes run on
GitHub-hosted Linux, and the packaged smoke journeys require a fresh VM per job
(GitHub-hosted or WarpBuild, never an intent-cache slot). The frontend and intentd queue-retirement
cleanup jobs and intentd read-only credential probe remain on independent GitHub-hosted
Linux, preserving their upstream queue-recovery contract. Host maintenance stays bound
to the machine it maintains. A platform without a compatible self-hosted runner
uses its burst runner.
Browser shards retain their worker counts and browser identities, with per-runner
browser caches and dependency installation for persistent machines.

Run `python3 -S -B scripts/test_runner_policy.py` in intent and intentd to exercise
routing fixtures and reject accidental cloud pins. The frontend's existing
hosted-runner Vitest suite and backend/monorepo runner tests invoke it in CI, and
`scripts/test_hosted_runners.py` rejects any reintroduced `depot-*` label.

### Maintenance overrides

Each override is an Actions variable. Setting it to `true` sends that platform's
routed jobs to their burst runner (WarpBuild for paid labels), whatever the machine's state. Any other value, or no
variable, restores self-hosted preference. The shared probe reads the variables of
the repository whose workflow run is executing. For a called workflow, that is the
caller: consumer checks on a cloudlands-fe pull request read cloudlands-fe's
variables. So when a machine is unhealthy, set the override in intent, intentd and
cloudlands-fe; cloudlands-fe's own `intent-pr.yml` routing reads the same Linux override.

| Variable | Runner labels covered | Route log reason when set |
|---|---|---|
| `CI_LINUX_RUNNER_DISABLED` | the heavy and xl intent-cache pools and `self-hosted, Linux, ARM64` | `linux routing: burst=true (disabled for maintenance)`; xl logs as `xl routing`, ARM64 as `arm routing` |
| `CI_WINDOWS_RUNNER_DISABLED` | `self-hosted, Windows, X64` | `windows routing: burst=true (disabled for maintenance)` |
| `CI_MACOS_RUNNER_DISABLED` | `self-hosted, macOS, ARM64` and `self-hosted, macOS, X64` | `macos routing: burst=true (disabled for maintenance)`; X64 logs as `intel routing` |

When the probe itself fails (fork PRs, or runner or job listing errors), every
platform instead logs `burst=true (probe failed (...))`, with or without an
override. Read the reason from a same-repository run.

Overrides only affect routed jobs. Workflows that name a machine directly keep
targeting it: intentd's `macos-prune.yml`, `m1mac-smoke.yml`
and `provision-m1mac.yml`. `windows-prune.yml` is mixed: its `prune` job names
5090pc, but it needs the `safety-tests` job to pass first. That job asks for the free
`windows-2022` label, so it always runs on GitHub-hosted Windows: it proves the cleanup
script's Windows lock and deletion semantics, not 5090pc's state.

Turning an override on: in each repository it should cover, set the variable and
`CI_<PLATFORM>_RUNNER_DISABLED_REASON`. The reason is one line with the UTC date,
what is wrong and an evidence link (a failed run or PR). GitHub variables have no
description field, so `gh variable list` showing the two together is the only record
of why a platform is on the hosted fallback:

```bash
gh variable set CI_LINUX_RUNNER_DISABLED --repo intent-hq/<repo> --body true
gh variable set CI_LINUX_RUNNER_DISABLED_REASON --repo intent-hq/<repo> \
  --body "<YYYY-MM-DD>: <what is wrong>; see <run or PR URL>"
```

Turning it off:
1. Check the requirements below on the machine itself. Maintenance workflows may run
   their checks on GitHub-hosted runners while the override is on.
2. Delete both variables in every repository where they are set.
3. Watch the next pull request and merge-queue runs:
   - The route log reason must no longer be `disabled for maintenance`.
   - Routed jobs must land on the machine and pass.
   - Linux shows `burst=false` when the queue has room. Windows and macOS still show
     `burst=true` with a queue-depth reason whenever their single slot is busy.
4. Restore the override at the first runner-caused failure.

#### Self-hosted machine requirements

These are lasting facts about each machine. Current reasons belong in the
`*_REASON` variables, not here.

| Machine | Slots | Requirements and known limits |
|---|---|---|
| intent-cache (Linux x64) | 2 heavy (`intent-cache`, 8 CPUs / 36 GB) ephemeral containers, shared by all three repositories; 1-CPU jobs run on free GitHub-hosted `ubuntu-24.04` runners | A fresh container per job: no state survives between jobs, so per-job caches come from the compiler cache and `actions/cache`. Runs as `runner` with no sudo or Docker; the runner image carries the build tools, OpenSSL headers, shellcheck, bison, Python 3, Node, `gh` and PowerShell. |
| 5090pc (Windows x64) | 1 | `windows-prune.yml` keeps 40 GiB free; a full disk failed Rust toolchain installs (`os error 112`). Its safety tests need PowerShell 7 (`pwsh`); without it they fail with `pwsh: command not found` and the cleanup is skipped ([run 38896319862](https://github.com/intent-hq/intentd/actions/runs/38896319862)). |
| m1mac (macOS ARM64) | 1 | Too slow for intentd's merge-queue `build (aarch64-apple-darwin)` job, even with the compiler cache: over 60 minutes cold and over 26 minutes on an unchanged rerun, against about 8 minutes on a Depot Mac with Depot's managed cache, before the move to GitHub-hosted runners ([run 39120530357](https://github.com/intent-hq/intentd/actions/runs/39120530357), [run 39124725329](https://github.com/intent-hq/intentd/actions/runs/39124725329)). Clippy compiles are not cacheable by sccache, and cache keys include the checkout path, so hosted runners' entries do not match. `actions/setup-python` cannot install there (`mkdir: /Users/runner: Permission denied`); the system Python is 3.9.6. |

A single-slot machine runs its routed jobs one after another, so the combined time
of a run's jobs on that platform must fit the merge-queue timeout.

Rust compiler caching uses the self-hosted sccache WebDAV cache
([runbook](SCCACHE_SERVER.md)) when the organization Actions variable
`INTENT_SCCACHE_ENDPOINT` (an `https://` URL) is set.
`packages/intentd/scripts/setup-sccache.py` (the monorepo keeps no copy; its workflows
run it from the intentd checkout) installs checksum-verified sccache directly (no Rust cache actions remain), then
uses the `INTENT_SCCACHE_TOKEN` secret and the optional `INTENT_SCCACHE_MODE`
variable (`READ_WRITE` by default, or `READ_ONLY`), overwriting any
`SCCACHE_WEBDAV_*` values the runner already carries. Every run that receives
secrets (main, releases, the cache producer and same-repo pull requests) writes.
Without the variable, or when the token is empty as in fork pull requests,
compilation is uncached. When the sccache download still fails after its
retries (a GitHub 5xx or network outage), or the job's server cannot start, the
script exports `INTENT_SCCACHE_DISABLED=1` and the job compiles uncached instead
of failing. Compiler hit statistics, rather than a restored Actions
archive, are the evidence of reuse. The job log names the chosen backend and
mode, never the token. Reusable workflows such as `consumer-checks.yml` accept
`INTENT_SCCACHE_TOKEN` as an optional secret. Local build configuration is in
[CONTRIBUTING.md](../CONTRIBUTING.md#local-rust-compiler-cache).

# GitHub runner slots runbook

Org-wide GitHub Actions Linux runners for `intent-hq` run on a small fleet of
hosts. The `intent-cache` box (see [SCCACHE_SERVER.md](./SCCACHE_SERVER.md#the-box))
runs them next to the sccache server; runner-only hosts run nothing else. All
of them register into one runner group and share the pool labels, so a job
targeting a label runs on whichever host has a free slot. Each slot also
registers a host label, `intent-host-<name prefix>` (for example
`intent-host-intent-ci1`), which nothing routes on; the smoke workflow's `host`
input uses it to test one host.

| Host | Location | Hardware | Pools (slots) | Labels | Name prefix | Config |
|---|---|---|---|---|---|---|
| intent-cache | ReliableSite, Los Angeles | Ryzen 9 3900X, 12 cores / 24 threads, 128 GB | heavy (2) | `intent-cache` + `intent-cache-bigmem` | `intent-cache` | [`runners.env`](../infra/runners/runners.env) |
| intent-ci1 | ReliableSite, Los Angeles | EPYC 4545P, 16 cores / 32 threads, 128 GB | xl (1), heavy (2) | `intent-cache-xl`, `intent-cache` + `intent-cache-bigmem` | `intent-ci1` | [`hosts/intent-ci1.env`](../infra/runners/hosts/intent-ci1.env) |
| intent-ci2 | ReliableSite, Los Angeles | EPYC 4545P, 16 cores / 32 threads, 128 GB | xl (1), heavy (2) | `intent-cache-xl`, `intent-cache` + `intent-cache-bigmem` | `intent-ci2` | [`hosts/intent-ci2.env`](../infra/runners/hosts/intent-ci2.env) |
| intent-ci3 | ReliableSite, Los Angeles | EPYC 4545P, 16 cores / 32 threads, 128 GB | xl (1), heavy (2) | `intent-cache-xl`, `intent-cache` + `intent-cache-bigmem` | `intent-ci3` | [`hosts/intent-ci3.env`](../infra/runners/hosts/intent-ci3.env) |
| intent-ci4 | ReliableSite, Los Angeles | EPYC 4545P, 16 cores / 32 threads, 128 GB | xl (1), heavy (2) | `intent-cache-xl`, `intent-cache` + `intent-cache-bigmem` | `intent-ci4` | [`hosts/intent-ci4.env`](../infra/runners/hosts/intent-ci4.env) |
| intent-ci5 | ReliableSite, Los Angeles | EPYC 4545P, 16 cores / 32 threads, 128 GB | xl (1), heavy (2) | `intent-cache-xl`, `intent-cache` + `intent-cache-bigmem` | `intent-ci5` | [`hosts/intent-ci5.env`](../infra/runners/hosts/intent-ci5.env) |

| Pool | Label | Serves jobs asking for | Bursts to | Per slot |
|---|---|---|---|---|
| heavy | `intent-cache` | `gh-linux-8x` | `warp-ubuntu-2404-x64-8x` | 8 CPUs = 4 whole cores; 36 GB on intent-cache, 30 GB on every intent-ci host, 32 GB in the three-heavy EPYC layout, 12 GB in the 64 GB layout |
| bigmem | `intent-cache` + `intent-cache-bigmem` | `gh-linux-16x` when no xl slot is free | `warp-ubuntu-2404-x64-16x` | heavy slots with 30 GB or more |
| xl | `intent-cache-xl` | `gh-linux-16x` | `warp-ubuntu-2404-x64-16x` | 16 CPUs = 8 whole cores (one CCD), 52 GB |
| small | `intent-cache-small` | nothing routed (free `ubuntu-*` jobs run on GitHub) | — | no slots on any host |

On intent-cache the two heavy slots are pinned to 0-3,12-15 and 4-7,16-19;
cores 8-11 (CPUs 8-11,20-23) stay unpinned for the cache and the system, which
also win contention on the slots' CPUs by cgroup weight (see Pinned CPUs and
limits). There is no small pool: the repositories are public, so jobs that
fit in 1 CPU run free on GitHub's standard `ubuntu-24.04` runners and
self-hosting them saved nothing; `runner-route` never routes them to a slot.
On every intent-ci host (same layout; `test_runners.py` keeps each
`hosts/intent-ci*.env` identical to intent-ci1 but the name) the xl slot owns cores 0-7
(CPUs 0-7,16-23, 52 GB) and the two heavy slots split CCD 1: cores 8-11
(8-11,24-27) and 12-15 (12-15,28-31), 30 GB each. Every core is pinned; about
13 GB stays with the system and Docker. Two other EPYC layouts are kept as
templates: [`hosts/epyc-4545p-3heavy.env`](../infra/runners/hosts/epyc-4545p-3heavy.env)
has three heavy slots (cores 0-3, 4-7, 8-11), 32 GB each, and
[`hosts/epyc-4545p-64g-4heavy.env`](../infra/runners/hosts/epyc-4545p-64g-4heavy.env)
has four 12 GB heavy slots for a 64 GB box, 48 GB under its 51G slice cap. The
first, 64 GB intent-ci3 ran that layout until a 128 GB box replaced it. The
64 GB layout's slots do not carry `intent-cache-bigmem`: one rustc in intentd's 16-core `check` and
`coverage-changed` passed 12 GB and was OOM-killed there when those jobs
overflowed from busy xl slots. Prefer 128 GB for a new EPYC host.

The routing probe (`runner-route.yml`) caps how many jobs it sends to each
pool with GitHub Actions variables (repository overrides organization), so a
new host only adds capacity once its variable is raised:

| Variable | Default | Pool |
|---|---|---|
| `CI_LINUX_HEAVY_SLOTS` | 2 | heavy |
| `CI_LINUX_XL_SLOTS` | 0 (xl off) | xl |
| `CI_LINUX_BIGMEM_SLOTS` | 0 (16-core overflow bursts) | bigmem; its slots also count against `CI_LINUX_HEAVY_SLOTS` |
| `CI_LINUX_RUNNER_DISABLED` | unset | `true` sends every job, xl and bigmem included, to its burst runner |

`CI_WARPBUILD_DISABLED` is no longer read: GitHub's larger runners are off, so
there is nothing to switch bursts back to (see [Burst to WarpBuild](#burst-to-warpbuild)).
`CI_LINUX_SMALL_SLOTS` is no longer read: jobs on free standard labels always run
on GitHub, and no host runs `intent-cache-small` slots any more.

Each slot runs one job in a fresh Docker container, then starts another. Everything needed to
rebuild them lives in [`infra/runners/`](../infra/runners/).

```
github-runner@<pool>-<n>.service ─ supervisor.sh <pool>-<n> ─┬─ GitHub API: JIT registration (one job)
                                                            ├─ docker run intent-gh-runner:current
                                                            │    └─ actions runner ─ job ─ exits
                                                            └─ container removed
```

| File | Installed as | Role |
|---|---|---|
| `Dockerfile`, `entrypoint.sh`, `fetch-release.sh` | image `intent-gh-runner:current` | One image for both pools: Ubuntu 24.04, build tools, pinned and checksummed runner, rustup, gh, Node, PowerShell, and tool-cache Python and Node; Rust toolchain baked; user `runner` (uid 1001); no sudo |
| `supervisor.sh` | `/usr/local/lib/github-runners/` | One slot, one job: JIT-register, run the pinned container, drain on stop, deregister; `--plan` validates the config and lists the slots; `--host-check` checks the CPU sets against the host's cores and the slots' total memory against the `runners.slice` cap; `--memory-cap` prints that cap |
| `runners.env` | `/etc/github-runners/runners.env` (once, or `install.sh --replace-config`) | intent-cache's pools, slot counts, labels, CPU sets, memory (not secret) |
| `hosts/*.env` | `/etc/github-runners/runners.env` (once, `install.sh --config`; or with `--replace-config`) | The same for runner-only hosts, one file per layout |
| `github-runner@.service` | `/etc/systemd/system/` | One instance per slot (`heavy-1`, `xl-1`, …); restarts the supervisor after every job |
| `runners.slice` | `/etc/systemd/system/` | Parent cgroup of the containers at the cgroup root: CPU and IO weight 10 (`system.slice`: 100); `runners.slice.d/memory.conf` caps it at the host's RAM minus 9 GiB (116G on a 128 GB box) |
| `cache-priority.conf` | `/etc/systemd/system/{caddy,sccache-webdav}.service.d/runners-priority.conf` | CPU and IO weight 1000 for the cache services (skipped where a service is not installed) |
| `egress.sh`, `github-runners-egress.service` | `/usr/local/lib/github-runners/`, `/etc/systemd/system/` | Blocks containers from private, tailnet and link-local addresses |
| `daemon.json` | `/etc/docker/daemon.json` | User-namespace remapping, journald logs, no inter-container traffic, no-new-privileges, three public DNS resolvers |
| `install.sh` | — | Idempotent installer for all of the above and the slot count |
| `test_runners.py` | — | Supervisor and installer tests with stubbed system commands (monorepo CI `shell-tests`) |

Run the whole suite after every change to these files, as CI does. It takes
seconds, one test per CPU (`-j N` to change), so no `-k` filter is needed:

```bash
python3 -S -B infra/runners/test_runners.py        # add -v to list each test
```

`-S` keeps a host's `sitecustomize` out of the runner itself (Datadog's APM
injector loads one, and its unittest hook crashes the run).
`python3 -m unittest test_runners` runs the same tests one at a time.

Logs go to journald: `journalctl -u 'github-runner@*' -f` (supervisor and the
runner output, tagged `github-runner-<pool>-<n>`).

The supervisor removes the container when the job ends and on every exit,
including a fatal signal; `ExecStopPost` and the next start remove it if the
supervisor is killed outright.

## Design

- **Ephemeral.** Every job gets a new just-in-time runner registration and a new
  container, removed when the job ends, so jobs never see another job's files. Nothing persists
  between jobs, not even download caches: a shared cargo registry or rustup
  directory could be poisoned by one job for the next. The pinned Rust toolchain
  and the Python versions workflows ask `setup-python` for are baked into the
  image instead, so the common case downloads nothing.
- **Same paths as GitHub-hosted runners.** `HOME=/home/runner`, work directory
  `/home/runner/work` (so `GITHUB_WORKSPACE=/home/runner/work/<repo>/<repo>`),
  `CARGO_HOME=/home/runner/.cargo`, `RUSTUP_HOME=/home/runner/.rustup`, tool cache
  `/opt/hostedtoolcache`. sccache keys include these paths, so builds here hit
  entries written on hosted runners and vice versa. The
  [smoke workflow](../.github/workflows/intent-cache-smoke.yml) checks this.
- **Isolated.** Jobs run as `runner` with no capabilities, `no-new-privileges`,
  no sudo, no Docker socket and no host network; Docker's user-namespace remap
  maps even container root to an unprivileged host uid. They cannot see
  `/etc/sccache` or `/srv/sccache` and reach the cache only through
  `https://172.96.141.217` with the CI token, like any other runner. Containers
  use the `gh-runners` bridge (`gh-runners0`, 172.30.250.0/24) with
  inter-container traffic off; the egress filter drops traffic to
  10/8, 172.16/12, 192.168/16, 100.64/10 (tailnet), 169.254/16 and IPv6 ULA and
  link-local in the `raw` table, which Docker, Tailscale and ufw never reorder.
  Docker's embedded DNS forwards container lookups to three public resolvers
  (1.1.1.1, 8.8.8.8, 9.9.9.9, set in `daemon.json`) rather than the host's
  single link resolver, so one resolver miss does not fail a job.
  The supervisor refuses to start a job if those rules are missing. No container
  publishes a port, so Docker never opens anything past ufw.
- **Pinned CPUs and limits.** Each slot is pinned to its own CPU set
  (`--cpuset-cpus`) with a matching CPU quota, so `nproc` and Node's
  `os.availableParallelism()` report 8 on a heavy slot. On intent-cache
  memory has no swap: 36 GB per heavy slot, 2 × 36 = 72 GB, under the 116G
  `runners.slice` cap and leaving about 53 GB of the 125 GB for the system and
  page cache (measured heavy working memory is at most 25 GiB). Processes:
  16384; `/dev/shm`: 1 GB. The box has 12 cores with two threads each (CPU *n*
  and *n*+12 share a core), so the CPU sets follow sibling pairs: each heavy
  slot owns 4 whole cores and no slot shares a core with another. Cores 8-11
  stay unpinned. Caddy, rclone and the system are not pinned, so they run
  there and on the slots' CPUs; they win CPU and IO contention by weight:
  the installer gives `caddy.service` and `sccache-webdav.service` CPUWeight and IOWeight 1000
  ([`cache-priority.conf`](../infra/runners/cache-priority.conf)) against 10
  for `runners.slice`, so a busy slot yields to cache requests. Check
  siblings with `cat /sys/devices/system/cpu/cpu*/topology/thread_siblings_list`
  before changing the sets on other hardware; the installer runs
  `supervisor.sh --host-check`, which refuses a slot whose CPUs do not exist or
  that splits a core with another slot, and a layout whose total memory is
  over the `runners.slice` cap. On the EPYC 4545P CPU *n* and *n*+16
  share a core. Job disk lives in the container layer on the
  root NVMe (`/var/lib/docker`), separate from the cache disk, and disappears
  with the container.
- **Labels.** `self-hosted`, `Linux`, `X64` (GitHub adds these itself) plus
  `intent-cache` (heavy) or `intent-cache-xl` (xl), whichever host the slot
  is on. Heavy slots with 30 GB or more also carry `intent-cache-bigmem`. Target a pool explicitly, e.g. `runs-on: [self-hosted, intent-cache]`.
  No host serves `intent-cache-small` any more. The
  `runner-route` probe also counts every online `self-hosted`/`Linux`/`X64`
  runner, from any pool, as Linux fleet capacity unless the variable
  `CI_LINUX_RUNNER_DISABLED` is `true`. A `gh-linux-16x` job takes a free xl
  slot first, then a free bigmem heavy slot, then bursts; it never takes a
  heavy slot without `intent-cache-bigmem`. A `gh-linux-8x` job takes any
  heavy slot, bigmem included, and never an xl slot. A bigmem grant needs a
  free slot in both the bigmem and the heavy count and uses one of each, plus
  an idle bigmem runner that no queued bigmem job has claimed: `gh-linux-8x`
  jobs run on bigmem runners without counting as bigmem demand. A bigmem job
  queued over 15 minutes stalls only the bigmem pool.
- **Slot fitting.** The probe hands out at most as many slots per run as a
  pool has free: online slots (capped by the organization or repository
  variables `CI_LINUX_HEAVY_SLOTS` / `CI_LINUX_XL_SLOTS` /
  `CI_LINUX_BIGMEM_SLOTS`, defaults 2 / 0 / 0)
  minus jobs queued or running on
  that pool. A workflow lists the pooled jobs
  that start together (`slot_jobs` input of `runner-route.yml`, or `SLOT_JOBS`
  in an inline probe); each reads `outputs.slots[key]`. Free slots go to
  Rust-compiling jobs first (`"rust": true`, they reuse the slot's local
  cache), then the longest (`minutes`), then list order; `shards: N` or
  `legs: [a, b]` gives each matrix leg its own key (`key-1`..`key-N`, or
  `key-a`, `key-b`) and `events` keeps a job that skips the event from holding
  a slot. `burst: "gh-linux-16x"` on a `gh-linux-8x` entry keeps the job on
  the heavy pool but sends it to the 16-core burst runner when it gets no slot
  (intentd's CPU-bound `check`); `test_runner_policy.py` rejects any other
  `burst` pairing, so it can never turn a free label paid. Every other listed job gets its burst runner, and unlisted jobs use
  the pool only while a slot is still free. Any unreadable runner list or job
  count sends every job to its burst runner. `scripts/test_runner_policy.py` fails a
  workflow whose unlisted pooled jobs (or matrix legs) can run at the same
  time, so they must be listed.
  Two runs probing at the same moment can claim the same free slot, so a pool
  may briefly run a job or two past its slot count; that job waits for the
  next free slot.

## Burst to WarpBuild

When no self-hosted slot is free, jobs on a paid size run on the matching
[WarpBuild](https://www.warpbuild.com/docs/ci/cloud-runners) runner (the
`warpbuildbot` app is installed on the org). GitHub's larger runners are off, so a
paid size never runs on GitHub. Jobs on free
standard labels (`ubuntu-22.04`, `ubuntu-24.04`, `ubuntu-latest`, `ubuntu-24.04-arm`,
`windows-2022`, `windows-2025`) always run on GitHub: the three repositories are
public, so those runners cost nothing.

| Size label | WarpBuild runner | Notes |
|---|---|---|
| `gh-linux-8x` | `warp-ubuntu-2404-x64-8x` | 8 vCPU / 32 GB |
| `gh-linux-16x` | `warp-ubuntu-2404-x64-16x` | 16 vCPU / 64 GB |
| `gh-linux-arm64-8x` | `warp-ubuntu-2404-arm64-8x` | |
| `gh-windows-8x` | `warp-windows-2022-x64-8x` | cloudlands-fe Windows builds (about a third of 16 CPUs, 12.4 GB at most) |
| `gh-windows-16x` | `warp-windows-2022-x64-16x` | Server 2022: node-gyp fails on 2025 |
| `macos-26-xlarge` | `warp-macos-26-arm64-6x` | M4 Pro, 6 vCPU: 12x cost twice as much for 1.0–1.25x faster jobs |
| `macos-15-xlarge` | `warp-macos-15-arm64-6x` | 6 vCPU; signed desktop builds (keychain unlock fails on macOS 26) |

Exceptions and edge cases:

- A fork pull request runs each paid size on the free standard runner of its OS
  (`ubuntu-24.04`, `ubuntu-24.04-arm`, `windows-2022`, `macos-15` for
  `macos-15-xlarge`, `macos-latest` for `macos-26-xlarge`): no WarpBuild
  spend from outside contributors. intentd and cloudlands-fe close fork PRs anyway.
- While a self-hosted runner is online (the probe reads the queues only then), a
  WarpBuild OS and architecture (`ubuntu-x64`, `ubuntu-arm64`, `windows-x64` or
  `macos-arm64`, read from its `warp-*` label) with a job queued for over 10 minutes
  in any of the three repositories logs a warning
  (`warpbuild <os>-<arch>: jobs queued over 10 minutes; bursts still go to WarpBuild`).
  Bursts still go there; there is no other burst runner.
- A job that still runs after its route job failed uses its `runs-on` fallback,
  which names the WarpBuild label (`fromJSON('["warp-…"]')`, or `matrix.warp` in
  cloudlands-fe's release matrices). `scripts/test_runner_policy.py` in each
  repository rejects a paid size label in any fallback or direct `runs-on`.

Jobs that may not use a self-hosted runner (they need sudo or Docker, they sign
releases on Mac/Windows, or they need a fresh VM per job) read the probe's `cloud`
output instead of `runners`: the WarpBuild runner for a paid size, never a
self-hosted fleet. The packaged smoke scripts accept a GitHub-hosted or WarpBuild
VM (WarpBuild reports `self-hosted` with `WARPBUILD_RUNNER_VERIFICATION_TOKEN` set)
and refuse an intent-cache slot.

## Preinstalled tools

Routed jobs call these without a setup step, as they would on GitHub-hosted
`ubuntu-24.04`: bash, git, git-lfs, curl, jq, gh, make, cmake, gcc/g++
(build-essential), the MinGW-w64 x86_64 C compiler (`x86_64-w64-mingw32-gcc`,
for Windows GNU cross lint), bison/yacc, procps (ps, pgrep, pkill), iproute2 (ss), lsof, pkg-config, libssl-dev, shellcheck, tar, zip,
unzip, xz, zstd, rsync, file, dpkg-deb, python3 with pip and venv, Node with
npm and corepack (`/opt/node`, a link to its tool-cache directory owned by
`runner`, so `corepack enable` and `npm install -g` work without sudo), PowerShell (`pwsh`), and rustup with the
pinned Rust toolchain, and Chromium's shared libraries plus `xvfb` (the
Playwright `install-deps` list for Ubuntu 24.04, unchanged from 1.58 through
1.63, without fonts), so a browser job needs no `apt-get`. They grow the
image (`xvfb` brings the X server and Mesa).

The toolchain carries `llvm-tools-preview` plus the `x86_64-pc-windows-gnu` and
`aarch64-apple-darwin` targets (for intentd's cross-lint jobs), and `~/.cargo/bin` holds pinned
`cargo-nextest`, `cargo-llvm-cov` and `cargo-shear` (`CARGO_*_VERSION` and
`_SHA256` `ARG`s, the builds `taiki-e/install-action` picks). That action
downloads on every run even when a tool is present, so intentd's `check` and
coverage jobs install through its cargo-tools composite action
([intentd#3191](https://github.com/intent-hq/intentd/pull/3191)), which calls it
only for tools the runner lacks: these slots use the baked versions, burst
runners the latest. Bump a pin by taking the asset `digest` from
`gh api repos/<repo>/releases/tags/<tag>`.

Python 3.11 and 3.12 sit in the tool cache (`/opt/hostedtoolcache/Python/<version>/x64`)
as `actions/python-versions` builds installed by their own `setup.sh`, as on
hosted runners, so `actions/setup-python` with `python-version: '3.11'` or
`'3.12'` uses them and downloads nothing. Without them every job downloaded
Python from a GitHub release, and a 504 there failed the job
([cloudlands-fe run 42578945801](https://github.com/intent-hq/cloudlands-fe/actions/runs/42578945801)).
`test_runners.py` fails when a workflow asks `setup-python` for a minor the
image does not bake. It reads the monorepo's workflows and those of every
checked-out submodule. The monorepo CI `shell-tests` job checks out intentd
and cloudlands-fe at their pins, and in CI (`GITHUB_ACTIONS=true`) the test
fails when either `.github` is missing, so a version a component newly
requests fails before the bump merges. Add a missing minor as `PYTHON_<major>_<minor>_*`
`ARG`s (version and build number from the release tag `<version>-<build>`,
SHA-256 from the asset's `digest` in
`gh api repos/actions/python-versions/releases/tags/<tag>`) and to the smoke
workflow's list.

Node sits in the tool cache too (`/opt/hostedtoolcache/node/<version>/x64`):
`NODE_VERSION` (on `PATH` as `/opt/node`) and each `<version>=<SHA-256>` in
`NODE_TOOLCACHE` (22.23.4, and 24.21.0 for intentd's exact pin), so
`actions/setup-node` finds every version the workflows ask for. The same test,
with the same component checkout, fails when a workflow asks `setup-node` for a
version none of them satisfies;
add it to `NODE_TOOLCACHE` with the checksum from the release's
`SHASUMS256.txt` on nodejs.org, and to the smoke workflow's list.

The image fetches GitHub release assets (runner, gh, PowerShell, Python) with
[`fetch-release.sh`](../infra/runners/fetch-release.sh): the
`github.com/<repo>/releases/download` URL can answer 504 for hours for one
asset while the API serves the same file, so it retries, then falls back to
the API asset URL. Other versions of Node, Python and Rust come from the usual setup actions. The apt package lists are kept, as on hosted runners, so
`apt-get install -s` (for example `playwright install-deps --dry-run`) works.
Core dumps are off (`--ulimit core=0:0`): the host's relative `core_pattern`
would otherwise write multi-GB core files into the checkout. Pins and checksums are the `ARG`s at the top of the
`Dockerfile`; add a tool there when a routed job needs it.

## Kernel limits

`install.sh` installs `sysctl.conf` as `/etc/sysctl.d/90-github-runners.conf`
and reloads it on every run. `fs.inotify.*` is not namespaced: with
user-namespace remapping, every slot's inotify instances are charged to the
namespaces' owner (root) on the host, so the default of 128 is shared by all
slots and the host's own daemons (a runner container got 106). The drop-in
raises `fs.inotify.max_user_instances` to 32768 (4096 for each heavy or xl
slot that can run intentd's coverage suites, at most 3 per host, with more than
half left for the small slots and host daemons) and
`fs.inotify.max_user_watches` to 1048576. The limit is the host's and applies
at once, also inside running containers; after an install, dispatch the smoke
workflow with `chromium` set to check it.

## Not supported in jobs

No `sudo` (install packages in the `Dockerfile` instead), no Docker
(`container:` jobs, service containers and Docker actions fail), no access to
private or tailnet addresses.

## Runner group

Every slot registers into the org runner group named by `RUNNER_GROUP`
(`intent-cache`), never into Default. The group may be used only by the
repositories in `RUNNER_GROUP_REPOS` (`intent,intentd,cloudlands-fe`), so other
org repositories cannot target these runners. "Allow public repositories" is on
because those three are public. Workflows from forks of them can still request
the labels, so keep fork pull-request workflows behind maintainer approval in
the repository settings. If the group is missing, slots stop registering rather
than fall back to Default.

The installer applies the group (creates it, or resets its visibility,
public-repository setting, workflow restriction and repository list) before it
enables any slot. To apply or audit it by hand:

```bash
ssh root@intent-cache
/usr/local/lib/github-runners/supervisor.sh --group-apply
/usr/local/lib/github-runners/supervisor.sh --group-check   # JSON; exit 1 on drift
```

`--group-check` prints the group's visibility, settings and repositories, plus
every fleet runner that is outside the group. Fleet runners are the ones named
`<prefix>-<pool>-<n>-<time>` where the prefix starts with `RUNNER_FLEET_PREFIX`
(`intent-`), so the check on any host covers every host. It never prints the
credential. To change the repositories, edit `RUNNER_GROUP_REPOS` and re-run the
installer.

## Credential

The supervisor registers runners through the org API, which needs a credential
with the organization permission **Self-hosted runners: read and write**:

- a fine-grained personal access token with resource owner `intent-hq` and that
  permission (an org owner may need to approve it), or
- a GitHub App installed on `intent-hq` with that permission.

Put it on the box, root-only. Never commit, print or paste it into notes:

```bash
ssh root@intent-cache
install -d -m 700 /etc/github-runners
( umask 077; cat > /etc/github-runners/credentials )   # paste, then Ctrl-D
```

The file holds either the bare token on one line, `GITHUB_TOKEN=<token>`, or
for an App:

```
GITHUB_APP_ID=<app id>
GITHUB_APP_INSTALLATION_ID=<installation id>
GITHUB_APP_PRIVATE_KEY_FILE=/etc/github-runners/app.pem
```

Both the supervisor and the installer refuse a credential file that is not
root-owned with mode 600.

**Rotate:** write the new credential to the same path. Each slot reads it at
the start of every job, so no restart is needed; revoke the old one once
`journalctl -u 'github-runner@*'` shows new registrations.

## Install or update

From a checkout of this repository on your machine, with root SSH to the hosts:

```bash
make runner-rollout                                # every host, intent-cache first
make runner-rollout HOSTS="intent-ci1 intent-ci2"  # some hosts, in this order
make runner-rollout REPLACE_CONFIG=1 HOSTS=intent-cache  # also apply the committed slot layout
```

[`rollout.sh`](../infra/runners/rollout.sh) takes the hosts from the committed
fleet (as `fleet_slots.py` reads it) and, one host at a time:

1. copies `infra/runners` to `/root/infra/runners` (replacing the old copy);
2. runs `install.sh` (with `--config hosts/<host>.env` on a runner-only host),
   which builds the image and checks it before tagging it
   `intent-gh-runner:current` (see below). A host whose
   `/etc/github-runners/runners.env` differs from its committed file keeps
   its own; the installer prints the diff and the rollout ends with a warning
   that names those hosts. `--replace-config` applies the committed file (see
   Add or remove slots);
3. restarts the idle slots on an old image: a `gh-runner-<slot>` container
   whose image is not `intent-gh-runner:current` and whose log has no
   `Running job`, with `systemctl restart --no-block github-runner@<slot>`. A
   busy slot takes the new image after its job.

The first failure stops the rollout and prints the command that resumes it
from the failed host (for example after an SSH timeout). SSH retries the
connection three times. It runs under Bash 3.2 (stock macOS). Tailscale SSH may print an approval link and wait;
open it and the step continues.

**Order for an image change in a PR:** roll out from the PR branch first, then
let the PR's smoke workflow run (re-run it if it already ran). The smoke test
checks the image the hosts run, not the one in the PR, so before the rollout
it fails on any host that lacks the change (as on intent-ci3 for
[#8903](https://github.com/intent-hq/intent/pull/8903)). Hosts keep the PR's
image until the next rollout, so land the PR or roll out `main` again.

To install one host by hand:

```bash
scp -r infra/runners root@intent-cache:/root/infra/
ssh root@intent-cache /root/infra/runners/install.sh
```

The installer is idempotent. It rebuilds the image on every run and runs
[`check-image.sh`](../infra/runners/check-image.sh) on it: the baked Python and
Node versions the `Dockerfile` pins, `gh`, `pwsh`, the cargo tools and
`llvm-tools`. Only an image that passes is tagged `intent-gh-runner:current`;
a failed check stops the installer and the slots keep the previous image. A
running job keeps its image and the next job uses the new one. Without a credential it
installs everything and leaves the slots off. `--no-build` skips the image
build for configuration-only changes.

Slot settings live in `/etc/github-runners/runners.env` (not secret; the
installer copies [`runners.env`](../infra/runners/runners.env) once and
overwrites it only with `--replace-config`; `--config FILE` seeds it from another file, such as one under
`hosts/`): `GITHUB_ORG`, `RUNNER_GROUP` (name, default `intent-cache`), `RUNNER_GROUP_REPOS`,
`RUNNER_NAME_PREFIX` (default `intent-cache`; unique per host),
`RUNNER_FLEET_PREFIX` (default `intent-`; every host's prefix starts with it), `RUNNER_POOLS`,
and per pool `<POOL>_SLOTS`, `_LABELS`, `_CPUSETS` (one entry per slot,
space-separated), `_MEMORY`, `_PIDS`, `_SHM`. Limits apply from each slot's
next job.

## Add or remove slots

Change the host's committed file (`infra/runners/runners.env` for
intent-cache, `infra/runners/hosts/<host>.env` otherwise; for example
`HEAVY_SLOTS=2`, or a new pool added to `RUNNER_POOLS` with its own keys) in a
PR. Once it merges, apply it from `main`:

```bash
make runner-rollout REPLACE_CONFIG=1 HOSTS=intent-cache
```

A plain rollout keeps the host's old file and only warns, because the
installer never overwrites `/etc/github-runners/runners.env` on its own.
`--replace-config` (`rollout.sh --replace-config HOST`, or
`install.sh --replace-config` on the host) checks the committed file with
`supervisor.sh --plan` and `--host-check` first, then saves the old file as
`/etc/github-runners/runners.env.bak-<UTC time>` and installs the new one. A
file that fails either check stops the install with the host's file and
slots unchanged. The installer then enables exactly the planned slots and
drains and disables the rest.

In an emergency you can edit `/etc/github-runners/runners.env` on the host,
check it with `/usr/local/lib/github-runners/supervisor.sh --plan` and
`--host-check`, and apply it with `/root/infra/runners/install.sh --no-build`.
Commit the same change afterwards: until then every rollout warns that the
host differs.
Keep CPU sets disjoint and the total memory (each pool's slots × its memory)
at or under the `runners.slice` cap (the host's RAM in whole GiB minus 9 GiB:
116G on a 128 GB box, 51G on a 64 GB box); `--host-check` enforces both.
intent-cache leaves cores 8-11 unpinned for the cache and also relies on its
cgroup weights; on a runner-only host, leaving a core or two unpinned is optional.

## Add a runner host

1. **Provision** an Ubuntu 24.04 box and pick its name (`intent-ci2`, …). Note
   its cores, threads and RAM, and read its SMT layout:
   `cat /sys/devices/system/cpu/cpu*/topology/thread_siblings_list`.
2. **Lock down SSH to Tailscale.** Join the tailnet (`tailscale up --ssh`
   with a tagged auth key), then close public SSH: `apt-get install -y ufw`
   (a minimal image may not ship it), `ufw default deny incoming`,
   `ufw allow in on tailscale0 to any port 22 proto tcp`, `ufw enable`, and confirm
   `ssh root@<host>` works over the tailnet before ending the provider's
   console session. Runner jobs never reach the tailnet (the egress filter
   drops 100.64/10). The installer (step 5) checks this before it changes
   anything: it stops unless `ufw status verbose` shows ufw active, incoming
   denied (or rejected) by default, an SSH allow rule on `tailscale0`, and no
   rule admitting port 22 anywhere else (a 22, `OpenSSH` or port-range rule,
   or an every-port rule from an address). The error names the rule to fix.
   `--skip-lockdown-check` overrides it for a host firewalled some other
   way; say why in the fleet table.
3. **Write its config.** Copy the closest file in `infra/runners/hosts/`, set
   `RUNNER_NAME_PREFIX` to the host's name (it must start with `intent-` and be
   unique in the fleet), and fit the CPU sets and memory to the host: whole
   cores per multi-CPU slot, a few cores unpinned, total memory under the
   host's RAM minus 9 GiB (`/proc/meminfo` MemTotal in whole GiB, which is
   below the label: 64 GB is 60 GiB). Give heavy slots with 30 GiB or more
   the `intent-cache-bigmem` label after `intent-cache` (16-core overflow
   runs only there) and smaller ones not; `--plan` refuses a smaller slot
   with it. Check it with
   `RUNNERS_CONFIG=<file> infra/runners/supervisor.sh --plan`; the installer
   checks the CPUs and memory on the host itself (step 5). A copy of
   intent-ci1 named `hosts/intent-ci<N>.env` needs no test edits:
   `test_runners.py` finds it and checks it as a twin. Add a test case there
   for a new layout (under another file name), and land it with a row in the
   fleet table above.
4. **Place the credential** at `/etc/github-runners/credentials` (see
   Credential). Each host may use the same App or token; slots on every host
   register into the `intent-cache` group.
5. **Install:**

   ```bash
   scp -r infra/runners root@<host>:/root/infra/
   ssh root@<host> /root/infra/runners/install.sh --config /root/infra/runners/hosts/<host>.env
   ```

   On a host without the cache services the installer skips their drop-ins.
   It refuses a host that is not locked down (step 2) before installing
   anything. It runs `supervisor.sh --host-check` and changes no slot if the
   CPU sets or the total memory do not fit the host.
6. **Smoke test** right after installing: an online slot takes any queued job
   carrying its labels, whatever the variables in step 7 say (they only cap how
   many jobs `runner-route` sends to a pool), so if this fails, stop the slots
   (`systemctl stop 'github-runner@*'`) until it passes. Run
   `supervisor.sh --group-check` (every fleet runner in the group), then dispatch the
   [smoke workflow](../.github/workflows/intent-cache-smoke.yml)
   on the new host:
   `gh workflow run intent-cache-smoke.yml --repo intent-hq/intent -f host=<host>`.
   With `host` set, every self-hosted job targets `intent-host-<host>`, the
   isolation check runs once per slot of the host (each on whichever of its
   slots is free, so usually all of them) with CPUs and memory matched exactly
   against the host's committed config, and each job fails unless it ran on a
   slot of that host. The plan job fails at once if no online runner carries
   the label (host down, or its `supervisor.sh` predates host labels). Use the
   same dispatch after resizing a host. Without `host`, jobs land on any host
   with a free slot and each pool's limits are checked against the span of
   every host's slots (add `-f xl=true` to include the xl pool).
7. **Route jobs to it** by raising `CI_LINUX_HEAVY_SLOTS` / `CI_LINUX_XL_SLOTS`
   / `CI_LINUX_BIGMEM_SLOTS` to the fleet's total slots per pool (see the
   variables above). `infra/runners/fleet_slots.py` prints the totals from the
   committed configs (bigmem counts the heavy slots labeled
   `intent-cache-bigmem`); with `--apply` it also sets the three variables in
   every repository of `RUNNER_GROUP_REPOS` (intent, intentd, cloudlands-fe)
   with `gh`. Run it from `main` once the host's config has landed.
8. **Enable host monitoring** with Grafana Alloy (see [MONITORING.md](./MONITORING.md)):
   `make monitoring-rollout HOSTS=<host> CREDENTIALS_FILE=<path>`. Do not install
   Datadog's default agent on runner hosts.

## Retire a runner host

To take a host out of the fleet (for example to replace it with a larger box
under the same name):

1. **Stop routing to it.** Lower `CI_LINUX_HEAVY_SLOTS`, `CI_LINUX_XL_SLOTS`
   and `CI_LINUX_BIGMEM_SLOTS` by the host's slots in each pool (a bigmem slot
   counts in both the heavy and the bigmem variable), so the other hosts are
   not overcommitted: `infra/runners/fleet_slots.py --without <host> --apply`
   sets all three in `intent`, `intentd` and `cloudlands-fe`. A repository
   variable overrides the organization one, so set it wherever it is defined
   (`gh variable list --repo intent-hq/<repo>`); by hand:
   `gh variable set CI_LINUX_HEAVY_SLOTS --repo intent-hq/<repo> --body <n>`.
   For the organization default add `--org intent-hq --visibility all`:
   `gh` otherwise makes it private, hiding it from these public repositories.
2. **Drain it and remove its credential** with one command on the host:

   ```bash
   ssh root@<host>
   cd <checkout> && infra/runners/install.sh --retire
   ```

   It disables every slot at once (busy ones finish their job first, idle
   ones deregister at once; see Drain and stop), waits until none is
   running, then deletes `/etc/github-runners/credentials` and the GitHub
   App key it names. If a job outlasts the wait (6 hours and 10 minutes) it
   exits non-zero and keeps the credential, which a draining slot needs to
   deregister; re-run it to resume. If the box cannot be wiped before the
   provider reclaims it, rotate the credential as well (see Credential).
3. **Only then remove its config.** Merge the PR that deletes
   `infra/runners/hosts/<host>.env`, its row in the fleet table, any mention
   in the pool table and its cases in `test_runners.py` (none for an
   intent-ci twin) only after
   `--retire` prints `drained`. Until then the box still takes jobs, and the
   PR's own checks can land on it and fail against its old layout (PR #8293:
   "Isolation and paths" failed on `intent-ci3-heavy-1` until the drain).
   The smoke workflow then rejects `-f host=<host>`.
4. **Check that no runner is left** under its prefix, and delete leftovers
   (offline runners from a crash or reboot). `--retire` prints these
   commands with the host's prefix filled in:

   ```bash
   gh api --paginate orgs/intent-hq/actions/runners \
     -q '.runners[] | select(.name | startswith("<host>-")) | "\(.id) \(.name) \(.status)"'
   gh api -X DELETE orgs/intent-hq/actions/runners/<id>
   ```

5. **Leave the tailnet,** last, since SSH reaches the box only over Tailscale:
   `nohup sh -c 'sleep 2; tailscale logout' >/dev/null 2>&1 &`, then delete
   the machine in the Tailscale admin console, so a replacement can take the
   name (Tailscale renames a duplicate to `<host>-1`).
6. **Cancel the server** with the provider.

A replacement under the same name then follows Add a runner host.

## Drain and stop

```bash
systemctl stop github-runner@heavy-2    # one slot
systemctl stop 'github-runner@*'        # all slots
```

An idle slot deregisters and stops within seconds. A slot running a job waits
for that job (up to 6 hours, `TimeoutStopSec`), then exits. If the job runs
longer, systemd kills the supervisor and `ExecStopPost` removes the container
and its disk (the container lives in `runners.slice`, outside the unit's
cgroup); the next start deletes the leftover registration. A job assigned in
the second between the idle check and the stop fails and must be re-run.
`systemctl start` brings a slot back; `systemctl disable --now` keeps it off
across reboots.

Re-running the installer never restarts a slot: new limits and a new image
apply from each slot's next job (`make runner-rollout` restarts the idle
slots on an old image for you). To apply them at once, restart the slots
(busy ones drain first). Restart them one at a time (`systemctl restart
github-runner@heavy-1`, then the next), because one `systemctl restart` across
several units holds the idle ones down until the busy ones finish.

## Upgrade the runner

GitHub stops sending jobs to runners more than 30 days behind the latest
release, so bump the pin at least monthly:

1. Take the version and the `linux-x64` SHA-256 from the
   [release notes](https://github.com/actions/runner/releases/latest).
2. Update `RUNNER_VERSION` and `RUNNER_SHA256` in `infra/runners/Dockerfile`
   (likewise `RUSTUP_*` and `RUST_TOOLCHAIN` when they change) and open the PR.
3. From the PR branch, run `make runner-rollout` (see Install or update).
4. Then let the PR's smoke workflow run; it runs when `infra/runners/`
   changes, and checks the image the hosts now run. Re-run it if it ran
   before the rollout. Land the PR once it passes.

## Troubleshoot

| Symptom | Check |
|---|---|
| Slot restarts every few seconds | `journalctl -u github-runner@heavy-1 -n 50`: credential missing or not 600, egress rules missing (`systemctl restart github-runners-egress`), image missing (re-run the installer) |
| `JIT registration failed (HTTP 401/403)` | The credential expired or lacks **Self-hosted runners: read and write** on the org |
| `JIT registration failed (HTTP 409/422)` | Name conflict or bad labels in `runners.env` |
| `runner group 'intent-cache' not found` | The group was renamed or deleted; recreate it (see Runner group) or fix `RUNNER_GROUP` |
| `is not a configured slot` | The unit's instance is not in `supervisor.sh --plan`; re-run the installer |
| Jobs stay queued | `gh api orgs/intent-hq/actions/runners` (needs the same permission): runners online with the expected labels; the `intent-cache` runner group lists the repository; `docker ps` shows `gh-runner-<pool>-<n>` |
| Offline `<prefix>-<pool>-<n>-*` runners in the org list | Left by a crash or reboot; the slot deletes its own (same prefix and slot only) on its next start |
| `does not fit this host's CPUs or memory` | `supervisor.sh --host-check` says why. A slot named: a CPU the host lacks, or a slot that splits a core; fix the CPU sets for this host's `thread_siblings_list`. `slots need N GiB in total`: lower `<POOL>_MEMORY` or `<POOL>_SLOTS` until the total is at most the cap it names (RAM minus 9 GiB; `supervisor.sh --memory-cap`) |
| A job cannot reach a host | Private and tailnet addresses are blocked on purpose; `iptables -t raw -S GH-RUNNERS-EGRESS` lists them |
| Cache slow while jobs run | `cat /sys/fs/cgroup/runners.slice/cpu.weight` (10) and `/sys/fs/cgroup/system.slice/caddy.service/cpu.weight` (1000); fewer slots or smaller CPU sets |

Health at a glance:

```bash
systemctl status 'github-runner@*' github-runners-egress --no-pager
docker ps --format '{{.Names}} {{.Status}}'
systemd-cgtop -1 runners.slice
```

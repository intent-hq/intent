#!/usr/bin/env bash
# JSON schema:
# {"setup":{"running":bool,"markers":[string]},
#  "host":{"doctorOk":bool,"gaps":[string],
#  "coverageTooling":{"ready":bool,"detail":string},
#  "github":{"state":string,"rest":{},"graphql":{},"prReady":bool}},"ports":{},"sandboxes":[],
#  "repos":{"monorepo":{"gitState":"readable"|"error",
#  "gitErrors":[{"probe":string,"detail":string}],"branch":string|null,
#  "dirty":bool|null,"ahead":int|null,"behind":int|null,
#  "behindOriginMain":int|null,"protocolDocsStale":bool|null,
#  "protocolDocsChanged":[string],"overlappingPrs":[OVERLAP]|null},
#  "name":{"gitState":"absent"|"readable"|"error",
#  "gitErrors":[{"probe":string,"detail":string}],"initialized":bool|null,
#  "branch":string|null,"dirty":bool|null,"ahead":int|null,
#  "behind":int|null,"pin":string|null,"gitlinkDirty":bool|null,
#  "behindOriginMain":int|null,"overlappingPrs":[OVERLAP]|null,
#  "pr?":{"number":int,"url":string,"state":string,
#  "checks":{"total":int,"passing":int,"failing":int,"pending":int}}}},
#  "docs":{"remoteHost":"AGENTS.md#developing-on-a-remote-host"}}
# OVERLAP = {"number":int,"title":string,"url":string,"files":[string],
# "isInMergeQueue":bool|null,"mergeQueuePosition":int|null}: an open PR into
# main, other than this branch's, editing a file this branch changes versus
# origin/main (commits, worktree edits and untracked files).
# overlappingPrs is null when not checked (gh not ready, no origin/main, or the
# gh call failed) and [] when checked with no overlap.
# Knobs: STATUS_JSON=1 (or --json) emits JSON; DEV_STATUS_PORT_TIMEOUT=<seconds>
# bounds the scripts/dev-ports.sh probe behind "ports" (default 10, fractional ok);
# DEV_STATUS_PROBE_TIMEOUT=<seconds> bounds every other probe (doctor, sandbox
# status and health, git, gh; default 10, fractional ok). Either knob is ignored
# with a warning unless it is a positive number of at most 86400 seconds.
# GitHub identity probes additionally obey GITHUB_READINESS_TIMEOUT (3s per
# API by default, maximum 10s); two calls total, shared with the doctor report.

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
json_output=${STATUS_JSON:-0}
if [[ ${1:-} == --json ]]; then
  json_output=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--json]" >&2
  exit 2
fi

exec python3 - "$repo_root" "$json_output" <<'PY'
import sys

# Check before importing helpers or probing the host: removeprefix needs 3.9.
if sys.version_info < (3, 9):
    sys.exit(
        "dev-status: Python 3.9+ required; found {}. "
        "Install a newer python3 and put it on PATH, then run make doctor.".format(
            ".".join(map(str, sys.version_info[:3]))
        )
    )

import functools
import json
import math
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

root, json_output = sys.argv[1], sys.argv[2] == "1"
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(root, "scripts"))
from github_readiness import readiness, describe

# subprocess/socket timeouts overflow their C representation for huge finite
# values (1e20 raised OverflowError instead of degrading), so one day is the
# ceiling either knob accepts.
TIMEOUT_MAX = 86400.0


def timeout_from_env(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = None
    if value is None or not math.isfinite(value) or value <= 0 or value > TIMEOUT_MAX:
        print(
            f"dev-status: ignoring {name}={raw!r} "
            f"(expected a positive number of seconds, at most {TIMEOUT_MAX:g}); "
            f"using {default:g}",
            file=sys.stderr,
        )
        return default
    return value


# One scripts/dev-ports.sh run costs at least one python3 startup per candidate
# port block (~0.8 s each on a loaded host, more when explicit ports are set or
# the preferred block is busy); the former 2 s budget emptied "ports" under
# load, and 10 s keeps generous headroom for loaded hosts while still bounding
# the report.
PORT_TIMEOUT_DEFAULT = 10.0

# The doctor (bootstrap-dev-host.sh --check) and dev-sandbox.sh status each
# cost ~0.9 s on a 32-core host at load average 16 and exceeded the former 3 s
# budget at load ~50, emptying "sandboxes"; 10 s matches the port knob's
# headroom. Every non-port probe (doctor, sandbox status and health, git, gh)
# shares this budget.
PROBE_TIMEOUT_DEFAULT = 10.0


@functools.lru_cache(maxsize=None)
def port_timeout():
    return timeout_from_env("DEV_STATUS_PORT_TIMEOUT", PORT_TIMEOUT_DEFAULT)


@functools.lru_cache(maxsize=None)
def probe_timeout():
    return timeout_from_env("DEV_STATUS_PROBE_TIMEOUT", PROBE_TIMEOUT_DEFAULT)


def run(command, *, cwd=root, env=None, timeout=None):
    if timeout is None:
        timeout = probe_timeout()
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


# The daemon writes the workspace setup script to <worktree>/.intent/setup-<uuid>.sh
# while it runs and removes it on exit, so a matching file means the worktree is
# still being provisioned and everything below is provisional.
SETUP_MARKER = re.compile(r"^setup-[0-9a-f]{32}\.sh$")


def setup_status():
    intent_dir = os.path.join(root, ".intent")
    try:
        names = os.listdir(intent_dir)
    except OSError:
        names = []
    markers = sorted(
        os.path.join(".intent", name) for name in names if SETUP_MARKER.match(name)
    )
    return {"running": bool(markers), "markers": markers}


COVERAGE_UNKNOWN = {"ready": False, "detail": "unknown"}


def coverage_tooling(lines):
    # Derived from the doctor's "[optional] cargo-llvm-cov: ..." row; ready only
    # when both cargo-llvm-cov and llvm-tools-preview are present.
    for line in lines:
        detail = line.removeprefix("[optional] ").strip()
        if line.startswith("[optional] ") and detail.startswith("cargo-llvm-cov:"):
            return {"ready": "with llvm-tools-preview" in detail, "detail": detail}
    return dict(COVERAGE_UNKNOWN)


def doctor_status():
    env = os.environ.copy()
    env["DEV_STATUS_SKIP_GITHUB"] = "1"
    result = run([os.path.join(root, "scripts/bootstrap-dev-host.sh"), "--check"], env=env)
    if result is None:
        return {
            "doctorOk": False,
            "gaps": ["doctor check could not complete"],
            "coverageTooling": dict(COVERAGE_UNKNOWN),
        }
    lines = result.stdout.splitlines()
    gaps = []
    for line in lines:
        if line.startswith("[missing]  "):
            gaps.append(line.removeprefix("[missing]  ").strip())
    return {
        "doctorOk": result.returncode == 0,
        "gaps": gaps,
        "coverageTooling": coverage_tooling(lines),
    }


def port_status():
    result = run([os.path.join(root, "scripts/dev-ports.sh")], timeout=port_timeout())
    ports = {}
    if result is None or result.returncode != 0:
        return ports
    for line in result.stdout.splitlines():
        name, separator, value = line.partition("=")
        if separator and value.isdigit():
            ports[name] = int(value)
    return ports


def sandbox_status():
    env = os.environ.copy()
    env["SANDBOX_JSON"] = "1"
    env["SANDBOX_STATUS_READ_ONLY"] = "1"
    result = run([os.path.join(root, "scripts/dev-sandbox.sh"), "status"], env=env)
    if result is None:
        return []
    try:
        states = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(states, list):
        return []
    for state in states:
        if isinstance(state, dict):
            state["health"] = sandbox_health(state.get("url"))
    return states


def sandbox_health(url):
    if not isinstance(url, str) or not url:
        return None
    health_url = urllib.parse.urljoin(url.rstrip("/") + "/", "__sandbox/health")
    try:
        with urllib.request.urlopen(health_url, timeout=probe_timeout()) as response:
            payload = json.load(response)
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


# Terminal escapes and control characters in Git diagnostics (including paths)
# must not become terminal instructions or additional report lines.
ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])")
GIT_DETAIL_LIMIT = 240


def printable(text):
    text = ANSI_ESCAPE.sub("", text)
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def git_error(errors, probe, detail):
    if errors is not None:
        detail = printable(detail)
        if len(detail) > GIT_DETAIL_LIMIT:
            detail = detail[:GIT_DETAIL_LIMIT - 3] + "..."
        errors.append({"probe": probe, "detail": detail or "Git probe failed"})


def git_output(path, *arguments, errors=None, probe=None):
    env = os.environ.copy()
    # git status otherwise refreshes the index even though this is a report.
    env["GIT_OPTIONAL_LOCKS"] = "0"
    # Pin repository discovery to this marker. Git can otherwise ignore an
    # invalid .git directory and report the containing monorepo as the component.
    env["GIT_DIR"] = os.path.join(path, ".git")
    try:
        result = subprocess.run(
            ["git", "-C", path, *arguments], cwd=root, env=env,
            capture_output=True, text=True, errors="replace",
            timeout=probe_timeout(), check=False,
        )
    except subprocess.TimeoutExpired:
        git_error(errors, probe, f"Git probe timed out after {probe_timeout():g}s")
        return None
    except OSError as error:
        git_error(errors, probe, str(error))
        return None
    if result.returncode != 0:
        git_error(errors, probe, result.stderr or f"Git exited with status {result.returncode}")
        return None
    return result.stdout.strip()


def check_summary(rollup):
    summary = {"total": 0, "passing": 0, "failing": 0, "pending": 0}
    failure_states = {"ACTION_REQUIRED", "CANCELLED", "FAILURE", "STALE", "TIMED_OUT"}
    for check in rollup if isinstance(rollup, list) else []:
        if not isinstance(check, dict):
            continue
        summary["total"] += 1
        status = str(check.get("status") or "").upper()
        conclusion = str(check.get("conclusion") or "").upper()
        state = str(check.get("state") or "").upper()
        if conclusion in failure_states or state in failure_states:
            summary["failing"] += 1
        elif status not in {"", "COMPLETED"} or state in {"EXPECTED", "PENDING", "QUEUED"}:
            summary["pending"] += 1
        elif conclusion or state:
            summary["passing"] += 1
        else:
            summary["pending"] += 1
    return summary


# Intent remote workspaces check out a local branch (intent/agent-<uuid>) that
# tracks a differently named remote branch, and the PR's headRefName is the
# remote one (runner-test listed its own intent#11347 as an overlap).
def head_branches(path, branch):
    if not branch:
        return []
    names = [branch]
    # gh queries the origin repo; a fork upstream or a branch cut from
    # origin/main (merge = main) names someone else's PR.
    if git_output(path, "config", "--get", f"branch.{branch}.remote") != "origin":
        return names
    merge = git_output(path, "config", "--get", f"branch.{branch}.merge") or ""
    upstream = merge[len("refs/heads/"):] if merge.startswith("refs/heads/") else ""
    if upstream and upstream != "main" and upstream not in names:
        names.append(upstream)
    return names


BRANCH_PR_LIMIT = "20"


def branch_pr(path, branch):
    row = None
    for head in head_branches(path, branch):
        # --head matches the branch name in any fork, so read past fork PRs.
        result = run(
            ["gh", "pr", "list", "--head", head, "--state", "open", "--limit", BRANCH_PR_LIMIT,
             "--json", "number,url,state,isCrossRepository,statusCheckRollup"],
            cwd=path,
        )
        if result is None or result.returncode != 0:
            return None
        try:
            rows = json.loads(result.stdout)
        except json.JSONDecodeError:
            return None
        if not isinstance(rows, list):
            return None
        row = next((candidate for candidate in rows
                    if isinstance(candidate, dict) and isinstance(candidate.get("number"), int)
                    and not candidate.get("isCrossRepository")), None)
        if row is not None:
            break
    if row is None:
        return None
    return {
        "number": row["number"],
        "url": row["url"],
        "state": row["state"],
        "checks": check_summary(row.get("statusCheckRollup")),
    }


# Two sibling PRs edited the same eslint-rules files and the merge queue
# rejected the second (cloudlands-fe#5331 behind #5332, ~77 min to recover), and
# intentd#4757 entered UNMERGEABLE behind queued #4759 because standard gh CLI
# --json fields omit merge-queue membership. One GraphQL query reads the 100
# most recently updated open PRs into main, their first 100 files, and each PR's
# merge-queue membership and 1-based position.
OVERLAP_FILE_EXAMPLES = 3
OVERLAP_PR_MERGE_QUEUE_SELECTION = " isInMergeQueue mergeQueueEntry { position }"
OVERLAP_PR_QUERY = (
    "query ListOpenPrFiles($owner: String!, $name: String!) {"
    " repository(owner: $owner, name: $name) {"
    ' pullRequests(states: OPEN, baseRefName: "main", first: 100,'
    " orderBy: {field: UPDATED_AT, direction: DESC}) {"
    " nodes { number title url headRefName isCrossRepository"
    + OVERLAP_PR_MERGE_QUEUE_SELECTION
    + " files(first: 100) { nodes { path } } }"
    " } } }"
)


def merge_queue_schema_unsupported(result):
    combined = ((result.stderr or "") + "\n" + (result.stdout or "")).lower()
    return "mergequeue" in combined or "merge_queue" in combined


def query_open_prs(path):
    args = [
        "gh", "api", "graphql",
        "-F", "owner={owner}", "-F", "name={repo}",
        "-f", f"query={OVERLAP_PR_QUERY}",
    ]
    result = run(args, cwd=path)
    if result is None:
        return None
    if result.returncode != 0 and merge_queue_schema_unsupported(result):
        fallback_query = OVERLAP_PR_QUERY.replace(OVERLAP_PR_MERGE_QUEUE_SELECTION, "")
        result = run(
            [
                "gh", "api", "graphql",
                "-F", "owner={owner}", "-F", "name={repo}",
                "-f", f"query={fallback_query}",
            ],
            cwd=path,
        )
    if result is None or result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("errors"):
        return None
    data = payload.get("data")
    repo = data.get("repository") if isinstance(data, dict) else None
    pulls = repo.get("pullRequests") if isinstance(repo, dict) else None
    nodes = pulls.get("nodes") if isinstance(pulls, dict) else None
    return nodes if isinstance(nodes, list) else None


def changed_files(path):
    base = git_output(path, "merge-base", "HEAD", "refs/remotes/origin/main")
    if not base:
        return None
    # Gitlinks are reported by gitlinkDirty; auto-bump PRs touch them all.
    diff = git_output(path, "-c", "core.quotePath=false", "diff", "--name-only",
                      "--no-ext-diff", "--ignore-submodules=all", "--no-renames", base)
    untracked = git_output(path, "-c", "core.quotePath=false", "ls-files", "--others",
                           "--exclude-standard")
    if diff is None or untracked is None:
        return None
    return {line for line in (diff + "\n" + untracked).splitlines() if line.strip()}


def overlapping_prs(path, branch):
    changed = changed_files(path)
    if changed is None:
        return None
    if not changed:
        return []
    rows = query_open_prs(path)
    if rows is None:
        return None
    own_heads = set(head_branches(path, branch))
    overlaps = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("number"), int) or isinstance(row.get("number"), bool):
            continue
        if row.get("headRefName") in own_heads and not row.get("isCrossRepository"):
            continue
        files = row.get("files")
        file_nodes = files.get("nodes") if isinstance(files, dict) else None
        paths = {item.get("path") for item in file_nodes
                 if isinstance(item, dict) and isinstance(item.get("path"), str)} \
            if isinstance(file_nodes, list) else set()
        shared = sorted(changed & paths)
        if shared:
            queued_raw = row.get("isInMergeQueue")
            in_queue = queued_raw if isinstance(queued_raw, bool) else None
            entry = row.get("mergeQueueEntry")
            pos_raw = entry.get("position") if isinstance(entry, dict) else None
            position = (
                pos_raw
                if in_queue is True
                and isinstance(pos_raw, int)
                and not isinstance(pos_raw, bool)
                and pos_raw > 0
                else None
            )
            overlaps.append({
                "number": row["number"],
                "title": printable(str(row.get("title") or "")),
                "url": str(row.get("url") or ""),
                "files": [printable(name) for name in shared],
                "isInMergeQueue": in_queue,
                "mergeQueuePosition": position,
            })
    return sorted(overlaps, key=lambda overlap: overlap["number"])


def print_overlaps(repo, gh_ready):
    overlaps = repo.get("overlappingPrs")
    if overlaps is None:
        if gh_ready and repo.get("behindOriginMain") is not None:
            print("           overlapping open PRs: check failed (no merge-base with origin/main, or gh query failed)")
        return
    if not overlaps:
        return
    print(
        f"           OVERLAP: {len(overlaps)} open PR(s) edit files this branch changes — "
        "rebase onto them, coordinate, or wait before enqueueing:"
    )
    for overlap in overlaps:
        files = overlap["files"]
        examples = ", ".join(files[:OVERLAP_FILE_EXAMPLES])
        if len(files) > OVERLAP_FILE_EXAMPLES:
            examples += f", +{len(files) - OVERLAP_FILE_EXAMPLES} more"
        title = overlap["title"]
        if len(title) > 80:
            title = title[:77] + "..."
        queue = ""
        if overlap.get("isInMergeQueue") is True:
            pos = overlap.get("mergeQueuePosition")
            queue = f" [in merge queue at position {pos}]" if pos is not None else " [in merge queue]"
        print(f"             #{overlap['number']}{queue} {title} ({len(files)} shared: {examples})")


def recorded_pin(relative_path, errors):
    entry = git_output(root, "ls-tree", "HEAD", "--", relative_path, errors=errors, probe="pin")
    if not entry:
        return None
    fields = entry.split(None, 3)
    if len(fields) < 3 or fields[0] != "160000":
        return None
    return fields[2]


def behind_origin_main(path):
    # Counts the checked-out HEAD against the already-fetched remote-tracking
    # ref only; no fetch. A missing ref fails the call and maps to None.
    count = git_output(path, "rev-list", "--count", "HEAD..refs/remotes/origin/main")
    try:
        return int(count)
    except (TypeError, ValueError):
        return None


def upstream_counts(path):
    # The upstream ref is optional; a missing one leaves both counts null
    # without marking the repo's Git state as an error.
    counts = git_output(path, "rev-list", "--left-right", "--count", "@{upstream}...HEAD")
    try:
        behind, ahead = (int(value) for value in counts.split())
    except (AttributeError, TypeError, ValueError):
        return None, None
    return ahead, behind


def repo_status(relative_path, gh_ready):
    path = os.path.join(root, relative_path)
    errors = []
    pin = recorded_pin(relative_path, errors)
    pin_known = not errors
    repo = {
        "gitState": "absent",
        "gitErrors": errors,
        "initialized": False,
        "branch": None,
        "dirty": False,
        "ahead": None,
        "behind": None,
        "pin": pin[:7] if pin else None,
        "gitlinkDirty": False if pin_known else None,
        "behindOriginMain": None,
        "overlappingPrs": None,
    }
    git_marker = os.path.join(path, ".git")
    try:
        # lstat observes dangling symlinks and distinguishes unreadable markers
        # from absence. Never let Git discover the containing monorepo instead.
        os.lstat(git_marker)
        marker_present = True
    except FileNotFoundError:
        marker_present = False
    except OSError as error:
        git_error(errors, "initialization", str(error))
        marker_present = None

    if marker_present is not False:
        repo.update(initialized=None, dirty=None, gitlinkDirty=None)
        inside = git_output(path, "rev-parse", "--is-inside-work-tree",
                            errors=errors, probe="initialization") if marker_present else None
        if inside == "true":
            repo["initialized"] = True
            repo["gitState"] = "readable"
        elif inside is not None:
            git_error(errors, "initialization", "Git did not confirm a worktree")

    if repo["initialized"] is True:
        branch = git_output(path, "branch", "--show-current", errors=errors, probe="branch")
        repo["branch"] = branch or None
        porcelain = git_output(path, "status", "--short", "--untracked-files=normal",
                               errors=errors, probe="status")
        head = git_output(path, "rev-parse", "--verify", "HEAD", errors=errors, probe="head")
        repo["dirty"] = bool(porcelain) if porcelain is not None else None
        if pin_known and head is not None:
            repo["gitlinkDirty"] = bool(pin and head != pin)
        repo["behindOriginMain"] = behind_origin_main(path)
        if branch == "" and head is not None:
            repo["head"] = git_output(path, "rev-parse", "--short", "HEAD") or head[:7]

        repo["ahead"], repo["behind"] = upstream_counts(path)

        if gh_ready and branch:
            pr = branch_pr(path, branch)
            if pr is not None:
                repo["pr"] = pr
        if gh_ready and repo["behindOriginMain"] is not None:
            repo["overlappingPrs"] = overlapping_prs(path, branch)
    if errors:
        repo["gitState"] = "error"
    return repo


# The contract the components are checked against lives in the monorepo, so a
# root checkout behind origin/main can make agents and reviewers read stale
# protocol docs as the truth (workspace any-detect: a review of cloudlands-fe#3572
# cited a pre-intent#7447 agent-workers.md). Only paths main changed since the
# merge-base count; the branch's own protocol edits are intentional.
PROTOCOL_DOCS = "docs/protocol"


def monorepo_status(gh_ready):
    errors = []
    repo = {
        "gitState": "readable",
        "gitErrors": errors,
        "branch": None,
        "dirty": None,
        "ahead": None,
        "behind": None,
        "behindOriginMain": None,
        "protocolDocsStale": None,
        "protocolDocsChanged": [],
        "overlappingPrs": None,
    }
    branch = git_output(root, "branch", "--show-current", errors=errors, probe="branch")
    repo["branch"] = branch or None
    if branch == "":
        head = git_output(root, "rev-parse", "--short", "HEAD", errors=errors, probe="head")
        if head:
            repo["head"] = head
    # Component rows report their own worktrees; a moved gitlink still counts.
    porcelain = git_output(root, "status", "--short", "--untracked-files=normal",
                           "--ignore-submodules=dirty", errors=errors, probe="status")
    repo["dirty"] = bool(porcelain) if porcelain is not None else None
    repo["ahead"], repo["behind"] = upstream_counts(root)
    # The comparison is optional like the component lag: a missing ref, or a
    # diff without a merge-base (shallow clone, unrelated history), leaves
    # protocolDocsStale null and the human hint says the docs were not compared.
    lag = behind_origin_main(root)
    repo["behindOriginMain"] = lag
    if lag == 0:
        repo["protocolDocsStale"] = False
    elif lag is not None:
        changed = git_output(root, "-c", "core.quotePath=false", "diff", "--name-only",
                             "--no-ext-diff", "HEAD...refs/remotes/origin/main",
                             "--", PROTOCOL_DOCS)
        if changed is not None:
            paths = [printable(line) for line in changed.splitlines() if line.strip()]
            repo["protocolDocsStale"] = bool(paths)
            repo["protocolDocsChanged"] = paths
    if gh_ready and lag is not None:
        repo["overlappingPrs"] = overlapping_prs(root, branch)
    if errors:
        repo["gitState"] = "error"
    return repo


def print_monorepo(repo):
    lag = repo["behindOriginMain"]
    stale = repo["protocolDocsStale"]
    docs = {True: "stale", False: "current", None: "-"}[stale]
    lag_text = f"behind-origin/main={'-' if lag is None else lag} protocol-docs={docs}"
    if repo["gitState"] == "error":
        # A failed branch/status probe must not hide the protocol-docs result.
        print(f"Repo       monorepo: Git state unavailable {lag_text}")
        for error in repo["gitErrors"]:
            print(f"           {error['probe']}: {error['detail']}")
    else:
        branch = repo["branch"] or f"detached@{repo.get('head') or '?'}"
        tracking = "-/-" if repo["ahead"] is None else f"+{repo['ahead']}/-{repo['behind']}"
        dirty = {True: "dirty", False: "clean", None: "unknown"}[repo["dirty"]]
        print(f"Repo       monorepo: {branch} {dirty} ahead/behind={tracking} {lag_text}")
    if stale:
        paths = repo["protocolDocsChanged"]
        examples = ", ".join(paths[:3]) + (", ..." if len(paths) > 3 else "")
        print(
            f"           WARNING: {PROTOCOL_DOCS} changed on origin/main since this checkout "
            f"({len(paths)} file(s): {examples}) — read the contract with "
            f"'git show origin/main:{PROTOCOL_DOCS}/<file>' or update the branch "
            "('git merge origin/main')"
        )
    elif lag and stale is None:
        print(
            f"           monorepo checkout is {lag} commit(s) behind origin/main and "
            f"{PROTOCOL_DOCS} could not be compared — read the contract with "
            f"'git show origin/main:{PROTOCOL_DOCS}/<file>' or update the branch"
        )
    elif lag:
        print(
            f"           monorepo checkout is {lag} commit(s) behind origin/main — read docs "
            "from origin/main ('git show origin/main:<path>') or update the branch"
        )
    print_overlaps(repo, gh_ready)


github = readiness(timeout=probe_timeout())
gh_ready = github["prReady"]
report = {
    "setup": setup_status(),
    "host": doctor_status(),
    "ports": port_status(),
    "sandboxes": sandbox_status(),
    "repos": {
        "monorepo": monorepo_status(gh_ready),
        "intentd": repo_status("packages/intentd", gh_ready),
        "cloudlands-fe": repo_status("packages/cloudlands-fe", gh_ready),
        "intent-apps": repo_status("packages/intent-apps", gh_ready),
        "intent-os": repo_status("packages/intent-os", gh_ready),
    },
    "docs": {"remoteHost": "AGENTS.md#developing-on-a-remote-host"},
}
report["host"]["github"] = github

if json_output:
    json.dump(report, sys.stdout, separators=(",", ":"))
    print()
    raise SystemExit(0)

if report["setup"]["running"]:
    print(
        "SETUP SCRIPT STILL RUNNING — status below is provisional "
        f"({', '.join(report['setup']['markers'])})"
    )
print("Intent worktree status")
print(f"Host       doctor {'ok' if report['host']['doctorOk'] else 'has gaps'}")
print(f"GitHub     {describe(github)}")
for gap in report["host"]["gaps"]:
    print(f"           gap: {gap}")
coverage = report["host"]["coverageTooling"]
if coverage["ready"]:
    coverage_text = "cargo-llvm-cov ready"
elif coverage["detail"] == "unknown":
    coverage_text = "cargo-llvm-cov unknown"
elif coverage["detail"].startswith("cargo-llvm-cov: not installed"):
    coverage_text = "cargo-llvm-cov not installed"
else:
    coverage_text = "cargo-llvm-cov installed, llvm-tools-preview missing"
print(f"Coverage   {coverage_text}")
ports = report["ports"]
print("Ports      " + "  ".join(f"{name}={value}" for name, value in ports.items()))
if report["sandboxes"]:
    for state in report["sandboxes"]:
        health = state.get("health")
        health_text = "ok" if isinstance(health, dict) and health.get("ok") else "unavailable"
        supervisor = state.get("supervisor")
        supervisor_text = f" supervisor={supervisor}" if supervisor is not None else ""
        print(f"Sandbox    {state.get('mode', '?')} {state.get('url', '-')} health={health_text}{supervisor_text}")
else:
    print("Sandboxes  none")
for name, repo in report["repos"].items():
    if name == "monorepo":
        print_monorepo(repo)
        continue
    if repo["gitState"] == "error":
        dirty = {True: "dirty", False: "clean", None: "unknown"}[repo["dirty"]]
        gitlink = {True: "moved", False: "unchanged", None: "unknown"}[repo["gitlinkDirty"]]
        print(f"Repo       {name}: Git state unavailable (worktree={dirty}, gitlink={gitlink})")
        for error in repo["gitErrors"]:
            print(f"           {error['probe']}: {error['detail']}")
        continue
    if not repo["initialized"]:
        print(f"Repo       {name}: uninitialized")
        continue
    branch = repo["branch"] or f"detached@{repo.get('head') or '?'}"
    tracking = "-/-" if repo["ahead"] is None else f"+{repo['ahead']}/-{repo['behind']}"
    dirty = "dirty" if repo["dirty"] else "clean"
    gitlink_text = f" gitlink=moved(pin {repo['pin'] or '?'})" if repo["gitlinkDirty"] else ""
    pr = repo.get("pr")
    pr_text = ""
    if pr:
        checks = pr["checks"]
        pr_text = (
            f" PR #{pr['number']} checks={checks['passing']} pass/"
            f"{checks['pending']} pending/{checks['failing']} fail"
        )
    lag = repo["behindOriginMain"]
    lag_text = f" behind-origin/main={'-' if lag is None else lag}"
    print(f"Repo       {name}: {branch} {dirty} ahead/behind={tracking}{gitlink_text}{lag_text}{pr_text}")
    if lag:
        print(
            f"           checked-out HEAD is {lag} commit(s) behind origin/main — branch component "
            "work from origin/main; auto-bump-submodules will advance the pin"
        )
    print_overlaps(repo, gh_ready)
print(f"Docs       {report['docs']['remoteHost']}")
PY
